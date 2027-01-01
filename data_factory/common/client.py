"""OpenAI-compatible Chat Completions transport using httpx.

All response modes use the same local JSON Schema. Credentials stay in memory.
"""
import copy
import os
import time
import threading
import contextlib
import fcntl
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft202012Validator

from .schema import canonical, digest, parse, prompt, schema, validate
from .repair_json import adapt_mechanical_json
from ..trace_capture import TraceScanError, redact_payload
from .teacher_input import validate_live_teacher_input

MODES = ("json_schema", "function", "json")
ACTION_TASKS = {"reasoning_action", "workspace_action_v012", "protocol_action_v012", "teacher_exploration_v012", "repair_candidate_v013"}


def provider_model(provider):
    """Resolve model precedence: literal > model env > configured default."""
    if not isinstance(provider, dict):
        return "UNKNOWN"
    model = provider.get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    env_name = provider.get("model_env", "")
    if isinstance(env_name, str) and env_name:
        configured = os.environ.get(env_name, "")
        if configured.strip():
            return configured.strip()
    default = provider.get("default_model")
    if isinstance(default, str) and default.strip():
        return default.strip()
    return "UNKNOWN"


class ClientError(RuntimeError):
    def __init__(self, reason):
        super().__init__(reason)
        blocked = reason in {'network disabled', 'credential missing', 'call budget exhausted',
                             'paid budget exhausted', 'paid routing requires explicit opt-in',
                             'paid calls require a positive conservative cost reservation',
                             'HTTPS endpoint required', 'unsupported response mode'}
        self.feedback = dict(stage='client.request', reason=reason, error_type='ClientError',
                             category='CONFIGURATION_BLOCKED' if blocked else 'INFRASTRUCTURE_ERROR')


class Client:
    def __init__(self, config, store, *, transport=None, sleep=time.sleep, ledger_kind='original'):
        if ledger_kind not in {'original', 'repair'}:
            raise ValueError('ledger kind must be original or repair')
        self.config, self.store, self.transport, self.sleep = config, store, transport, sleep
        self.ledger_kind = ledger_kind
        self.local_lock = threading.Lock()

    @contextlib.contextmanager
    def endpoint_slot(self, endpoint, credential_env, interval, *, deadline=None):
        slot = self.store.root / ("endpoint-" + digest([endpoint, credential_env]) + ".lock")
        with slot.open("a+") as handle:
            if deadline is None:
                fcntl.flock(handle, fcntl.LOCK_EX)
            else:
                while True:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        self._wait(0.05, deadline)
            handle.seek(0)
            text = handle.read()
            if text:
                delay = float(text) + interval - time.time()
                if delay > 0:
                    self._wait(delay, deadline)
            try:
                yield
            finally:
                handle.seek(0)
                handle.truncate()
                handle.write(str(time.time()))
                handle.flush()
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _wait(self, delay, deadline):
        if deadline is not None and time.monotonic() + delay >= deadline:
            raise ClientError("time budget exhausted")
        self.sleep(delay)

    def request(self, route, task, visible, *, sample_id, dry_run=False, seed=None, tool_definitions=None,
                response_schema=None, recursive=None):
        if not isinstance(sample_id, str) or not sample_id:
            raise ClientError("independent sample ID required")
        if task == "reasoning_action":
            validate_live_teacher_input(visible)
        elif task == "workspace_action_v012":
            validate("workspace_context_v012", visible)
            from .teacher_input import _contains_evaluator_fields
            if _contains_evaluator_fields(visible):
                raise ClientError("evaluator fields present in live workspace input")
        if task in {"protocol_action_v012", "teacher_exploration_v012", "repair_candidate_v013"}:
            from .teacher_input import _contains_evaluator_fields
            if _contains_evaluator_fields(visible):
                raise ClientError("evaluator fields present in live protocol input")
        provider_id = self.config["routing"][route]
        provider = self.config["providers"][provider_id]
        if recursive is not None:
            if task != "recursive_decision" or provider.get("paid") is not False:
                raise ClientError("recursive decisions require the configured free route")
            from .teacher_input import _contains_evaluator_fields
            if _contains_evaluator_fields(visible):
                raise ClientError("evaluator fields present in recursive input")
            spec = recursive.schema
        elif task == 'repair_candidate_v013':
            if not isinstance(response_schema, dict):
                raise ClientError('repair response schema required')
            try:
                Draft202012Validator.check_schema(response_schema)
                canonical(response_schema)
            except Exception:
                raise ClientError('invalid repair response schema') from None
            spec = copy.deepcopy(response_schema)
        else:
            spec = schema(task)
        if task == 'teacher_exploration_v012':
            from ..teacher_schema import exploration_schema
            from ..teacher_candidates import available_candidate_ids, CANDIDATE_REFERENCE_GUIDANCE
            permitted = [row['function']['name'] for row in visible['exploration']['tools']]
            suggested = visible['exploration'].get('response_schema', {})
            allow_suggestions = 'response_schema' not in visible['exploration'] or any(branch.get('properties', {}).get('kind', {}).get('const') == 'primitive_suggestion'
                                    for branch in suggested.get('oneOf', []))
            spec = exploration_schema(permitted, allow_suggestions=allow_suggestions,
                commit=visible['exploration'].get('mode') == 'COMMIT',
                candidate_ids=available_candidate_ids(visible['exploration'].get('candidates', []), visible.get('active_target') or visible.get('root')))
            if suggested and spec != suggested:
                raise ClientError('exploration response schema does not match the enabled tool menu')
        system = recursive.prompt if recursive is not None else prompt(task)
        if task == 'teacher_exploration_v012' and available_candidate_ids(visible['exploration'].get('candidates', []), visible.get('active_target') or visible.get('root')):
            system += '\n' + CANDIDATE_REFERENCE_GUIDANCE
        transport_kind = "http" if self.transport is None else "http_fixture"
        endpoint = provider.get("base_url") or os.environ.get(provider.get("base_url_env", ""), "")
        model = provider_model(provider)
        if recursive is not None and model != recursive.expected_model:
            raise ClientError("configured model mismatch")
        temperature = provider.get("temperature", 0)
        if recursive is not None and getattr(recursive, "temperature", None) is not None:
            temperature = recursive.temperature
        signature = {"response_contract_version": 2, "task": task, "visible": visible, "prompt": system, "schema": spec,
                     "transport": transport_kind,
                     "endpoint": endpoint, "model": model, "sample_id": sample_id,
                     "seed": seed, "tools": tool_definitions, "generation": {"temperature": temperature,
                     "response_mode": provider.get("response_mode", "auto"),
                     "max_output_tokens": provider.get("max_output_tokens")}, "versions": self.config["versions"], "provider": provider_id}
        if task == 'teacher_exploration_v012':
            signature['wire_input_version'] = 2
        from .storage import safe
        safe(signature)
        key = digest(signature)
        if dry_run:
            return {"status": "DRY_RUN", "request_hash": key, "network_calls": 0}
        if not self.config.get("network_enabled", False):
            raise ClientError("network disabled")
        if provider.get("paid", False) and not self.config.get("paid_provider_enabled", False):
            raise ClientError("paid routing requires explicit opt-in")
        with self.store.connect() as db:
            cached = db.execute("SELECT payload FROM cache WHERE key=?", (key,)).fetchone()
        if cached and recursive is None:
            cached_result = parse(cached[0])
            legacy_json = (task in ACTION_TASKS and cached_result.get("attempts", [])
                           and cached_result["attempts"][-1].get("mode") == "json"
                           and not cached_result.get("json_schema_in_prompt"))
            if legacy_json:
                raise ClientError("cached teacher response predates schema-in-prompt; use a new sample ID")
            return dict(cached_result, replay=True)
        parsed_url = urlsplit(endpoint)
        if parsed_url.username or parsed_url.password or parsed_url.query or parsed_url.fragment:
            raise ClientError("endpoint must not contain credentials or query parameters")
        api_key = ("" if recursive is not None and self.transport is not None
                   else os.environ.get(provider.get("api_key_env", ""), ""))
        if not api_key and not self.config.get("fixture_transport", False):
            raise ClientError("credential missing")
        if not endpoint.startswith("https://") and not self.config.get("fixture_transport", False):
            raise ClientError("HTTPS endpoint required")
        requested_mode = provider.get("response_mode", "auto")
        if requested_mode == 'native_tools' and task == 'teacher_exploration_v012' and not tool_definitions:
            requested_mode = 'json'  # an all-tools-disabled ablation still supports formal actions
        modes = MODES if requested_mode == "auto" else (requested_mode,)
        if any(mode not in (*MODES, "native_tools") for mode in modes):
            raise ClientError("unsupported response mode")
        if requested_mode == 'native_tools' and (task != 'teacher_exploration_v012' or not tool_definitions):
            raise ClientError('native tools require the exploration schema and registered definitions')
        if tool_definitions is not None:
            if task != 'teacher_exploration_v012':
                raise ClientError('tool definitions are reserved for teacher exploration')
            from ..teacher_schema import native_definitions
            registered = {row['function']['name']: row for row in native_definitions()}
            if any(row != registered.get(row.get('function', {}).get('name')) for row in tool_definitions):
                raise ClientError('native tool definition differs from the registered schema')
        attempts = []
        # Persist consumed attempts before HTTP. Crashes never refund budget.
        for mode in modes:
            for retry in range(self.config.get("max_retries", 2) + 1):
                deadline = recursive.deadline if recursive is not None else None
                if deadline is not None and time.monotonic() >= deadline:
                    raise ClientError("time budget exhausted")
                body = {"model": model, "messages": [{"role": "system", "content": system},
                                                      {"role": "user", "content": canonical(visible)}],
                        "temperature": temperature, "stream": False}
                if task in {'teacher_exploration_v012', 'repair_candidate_v013'}:
                    body['max_tokens'] = provider.get('max_output_tokens', 4096)
                if recursive is not None:
                    body["max_tokens"] = recursive.max_output_tokens
                    body["messages"][1:] = recursive.messages(visible)
                if seed is not None:
                    body["seed"] = seed
                if mode == 'native_tools':
                    from ..teacher_client import native_history
                    value = dict(visible, exploration=dict(visible['exploration'], history=[]))
                    body['messages'][1]['content'] = canonical(value)
                    body['messages'].extend(native_history(visible['exploration']['history']))
                    body.update(tools=tool_definitions, tool_choice='auto', parallel_tool_calls=False)
                elif mode == "json_schema":
                    body["response_format"] = {"type": "json_schema", "json_schema": {
                        "name": task, "strict": True, "schema": spec}}
                elif mode == "function":
                    body["tools"] = [{"type": "function", "function": {"name": task, "parameters": spec}}]
                    body["tool_choice"] = {"type": "function", "function": {"name": task}}
                else:
                    body["response_format"] = {"type": "json_object"}
                    if task in ACTION_TASKS or recursive is not None:
                        body["messages"][0]["content"] += "\nRequired JSON Schema:\n" + canonical(spec)
                if task == 'teacher_exploration_v012':
                    value = dict(visible, exploration=dict(visible['exploration']))
                    value['exploration'].pop('response_schema', None)
                    value['exploration'].pop('tools', None)
                    value['exploration']['enabled_tools'] = permitted
                    value['exploration']['mode'] = visible['exploration'].get('mode', 'EXPLORE')
                    if mode == 'native_tools':
                        value['exploration']['history'] = []
                        envelopes = dict(spec, oneOf=[branch for branch in spec['oneOf'] if 'kind' in branch.get('properties', {})])
                        body['messages'][0]['content'] += '\nNon-tool response JSON Schema:\n' + canonical(envelopes)
                    body['messages'][1]['content'] = canonical(value)
                cost = provider.get("max_cost_per_call", 0)
                if provider.get("paid") and cost <= 0:
                    raise ClientError("paid calls require a positive conservative cost reservation")
                request_ref = recursive.prepare_http(body) if recursive is not None else None
                with self.store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    calls, spent = db.execute("SELECT COUNT(*), COALESCE(SUM(cost),0) FROM ledger").fetchone()
                    if calls >= self.config.get("max_total_calls", 20):
                        raise ClientError("call budget exhausted")
                    if spent + cost > self.config.get("max_paid_budget", 0):
                        raise ClientError("paid budget exhausted")
                    attempt_number = db.execute(
                        "INSERT INTO ledger(endpoint,cost,kind) VALUES(?,?,?)",
                        (digest(endpoint), cost, self.ledger_kind)).lastrowid
                    if recursive is not None:
                        recursive.reserve_http(db, attempt_number, request_ref)
                started = time.monotonic()
                attempt_id = key + f":attempt:{attempt_number}"
                if task == 'teacher_exploration_v012':
                    self.store.append('raw', attempt_id + ':input', dict(kind='teacher-wire-input',
                        request_hash=key, sample_id=sample_id, http_reservation=attempt_number, body_ref=self.store.artifact(body), endpoint=endpoint,
                        transport=transport_kind, training_eligible=False))
                try:
                    # Per-client serialization is conservative. Budget is shared across processes.
                    endpoint_scope = (contextlib.nullcontext() if recursive is not None
                                      else self.local_lock)
                    with endpoint_scope, self.endpoint_slot(
                        endpoint, "" if recursive is not None else provider.get("api_key_env", ""),
                        provider.get("min_interval_seconds", 0), deadline=deadline,
                    ):
                        timeout = self.config.get("timeout_seconds", 30)
                        if deadline is not None:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise ClientError("time budget exhausted")
                            timeout = min(timeout, remaining)
                        with httpx.Client(transport=self.transport, timeout=timeout,
                                          follow_redirects=False, trust_env=False) as http:
                            if task == 'teacher_exploration_v012':
                                self.store.append('raw', attempt_id + ':http-start', dict(kind='teacher-http-attempt',
                                    request_hash=key, sample_id=sample_id, http_reservation=attempt_number, transport=transport_kind, training_eligible=False))
                            if recursive is not None:
                                recursive.start_http(attempt_number)
                            response = http.post(endpoint.rstrip("/") + "/chat/completions", json=body,
                                                 headers={"Authorization": "Bearer " + api_key})
                    elapsed = time.monotonic() - started
                except httpx.TransportError:
                    if recursive is not None:
                        recursive.settle_http(attempt_number, status="TRANSPORT_UNKNOWN")
                        raise ClientError("HTTP attempt outcome unknown") from None
                    attempts.append({"mode": mode, "status": "TIMEOUT"})
                    attempt_record = {"request": signature, "attempt": attempts[-1]}
                    if task == 'repair_candidate_v013':
                        attempt_record["training_eligible"] = False
                    self.store.append("raw", attempt_id, attempt_record)
                    if retry == self.config.get("max_retries", 2):
                        raise ClientError("request timeout") from None
                    self._wait(min(2 ** retry, 30), deadline)
                    continue
                if recursive is not None:
                    recursive.settle_http(attempt_number, status=response.status_code, response=response)
                attempts.append({"mode": mode, "status": response.status_code, "seconds": elapsed})
                attempt_record = {"request": signature, "attempt": attempts[-1]}
                if task == 'repair_candidate_v013':
                    attempt_record["training_eligible"] = False
                self.store.append("raw", attempt_id, attempt_record)
                if response.status_code in (400, 404, 422) and requested_mode == "auto" and mode != modes[-1]:
                    break
                if response.status_code in (429, 500, 502, 503, 504):
                    if retry == self.config.get("max_retries", 2):
                        raise ClientError("retry budget exhausted")
                    try:
                        delay = max(0, min(float(response.headers.get("Retry-After", 2 ** retry)), 30))
                    except ValueError:
                        delay = min(2 ** retry, 30)
                    self._wait(delay, deadline)
                    continue
                if response.status_code != 200:
                    raise ClientError(f"HTTP {response.status_code}")
                raw = None
                try:
                    raw = response.json()
                    if recursive is not None:
                        if not isinstance(raw, dict) or not recursive.accepts_model(raw.get("model")):
                            raise ClientError("served model mismatch or missing")
                        if not isinstance(raw.get("choices"), list) or len(raw["choices"]) != 1:
                            raise ClientError("recursive entry requires one response choice")
                    choice = raw["choices"][0]
                    message = choice["message"]
                    if recursive is not None:
                        if choice.get("finish_reason") != "stop" or message.get("refusal"):
                            raise ClientError("truncated or refused recursive response")
                        return {"data": parse(message["content"])}
                    public = {key: message[key] for key in ('content', 'refusal') if key in message}
                    if task == 'repair_candidate_v013':
                        for field in ('content', 'refusal'):
                            if isinstance(public.get(field), str):
                                try:
                                    # Redact parsed JSON so a credential-shaped
                                    # value cannot corrupt surrounding JSON syntax.
                                    try:
                                        parsed_value = adapt_mechanical_json(public[field])['value']
                                        redacted_value, text_redactions, text_replay_exact = redact_payload(parsed_value)
                                        public[field] = canonical(redacted_value)
                                    except (ValueError, TypeError):
                                        redacted_text, text_redactions, text_replay_exact = redact_payload(public[field])
                                        public[field] = redacted_text
                                    public[field + '_redactions'] = text_redactions
                                    public[field + '_replay_exact'] = text_replay_exact
                                except TraceScanError:
                                    public[field + '_scan_failed'] = True
                                    public.pop(field, None)
                    if isinstance(message.get('tool_calls'), list):
                        public['tool_calls'] = [dict(id=call.get('id'), type=call.get('type'), function={key: call.get('function', {}).get(key)
                            for key in ('name', 'arguments')}) for call in message['tool_calls'] if isinstance(call, dict)]
                    reasoning = message.get('reasoning_content')
                    if not isinstance(reasoning, str):
                        reasoning = message.get('reasoning')
                    if isinstance(reasoning, str):
                        try:
                            redacted_field, reasoning_redactions, replay_exact = redact_payload({'reasoning': reasoning})
                            public['reasoning'] = redacted_field['reasoning']
                            public['reasoning_redactions'] = reasoning_redactions
                            public['replay_exact'] = replay_exact
                        except TraceScanError:
                            public['reasoning_scan_failed'] = True
                    public.update(model=raw.get('model', 'UNKNOWN'), usage=raw.get('usage'),
                                  finish_reason=choice.get('finish_reason'))
                    if task == 'repair_candidate_v013':
                        public['training_eligible'] = False
                    try:
                        self.store.append('raw', attempt_id + ':public', public)
                    except ValueError:
                        if not any(key in public for key in ('reasoning', 'reasoning_redactions', 'replay_exact')):
                            raise
                        fallback = dict(public)
                        for key in ('reasoning', 'reasoning_redactions', 'replay_exact'):
                            fallback.pop(key, None)
                        fallback['reasoning_scan_failed'] = True
                        self.store.append('raw', attempt_id + ':public', fallback)
                    if choice.get("finish_reason") not in ("stop", "tool_calls") or message.get("refusal"):
                        raise ValueError("truncated or refused output")
                    native = mode == 'native_tools' and bool(message.get('tool_calls'))
                    if native:
                        calls = message['tool_calls']
                        allowed = {row['function']['name'] for row in tool_definitions}
                        if len(calls) != 1 or calls[0]['function']['name'] not in allowed:
                            raise ValueError('exactly one registered native tool call is required')
                        data = dict(kind='tool_call', call_id=calls[0]['id'],
                            tool=calls[0]['function']['name'], arguments=parse(calls[0]['function']['arguments']))
                        content = None
                    elif mode == "function":
                        calls = message["tool_calls"]
                        if len(calls) != 1 or calls[0]["function"]["name"] != task:
                            raise ValueError("unexpected tool")
                        content = calls[0]["function"]["arguments"]
                    else:
                        content = message["content"]
                    if task == 'repair_candidate_v013':
                        if public.get('content_scan_failed'):
                            raise ValueError('repair content redaction scan failed')
                        repaired_content = public.get('content')
                        if not isinstance(repaired_content, str):
                            raise ValueError("missing public content")
                        # Keep the redacted wire text for deterministic mechanical
                        # adaptation and outer original-schema validation.
                        data = repaired_content
                    elif not native:
                        if not isinstance(content, str):
                            raise ValueError("missing public content")
                        data = parse(content) if task == 'teacher_exploration_v012' else validate(task, parse(content))
                    if task == 'teacher_exploration_v012':
                        from ..teacher_schema import validate_exploration
                        validate_exploration(data, spec)
                except (ValueError, KeyError, IndexError, TypeError) as error:
                    from .feedback import failure
                    details = failure(error, 'client.response', 'PROTOCOL_ERROR')
                    details.update(request_id=key, public_response_id=attempt_id + ':public')
                    if task == 'repair_candidate_v013':
                        details['training_eligible'] = False
                    self.store.append('raw', attempt_id + ':error', details)
                    exception = ClientError('invalid structured response: ' + details['reason'])
                    exception.feedback = details
                    usage = raw.get('usage') if isinstance(raw, dict) else None
                    if isinstance(usage, dict) and type(usage.get('total_tokens')) is int and usage['total_tokens'] >= 0:
                        exception.usage = {'total_tokens': usage['total_tokens']}
                    raise exception from error
                result = {"data": data, "request_hash": key, "sample_id": sample_id,
                          "provider": provider_id, "model": raw.get("model", "UNKNOWN"),
                          "usage": raw.get("usage"), "attempts": attempts, "replay": False,
                          "visible_ref": self.store.artifact(visible), "prompt_sha256": digest(system),
                          "transport": transport_kind}
                if task in ACTION_TASKS and mode == "json":
                    result["json_schema_in_prompt"] = True
                if task == 'repair_candidate_v013':
                    result["training_eligible"] = False
                    if 'content_redactions' in public:
                        result["content_redactions"] = copy.deepcopy(public['content_redactions'])
                        result["content_replay_exact"] = public.get('content_replay_exact', False)
                # Persist public output plus provider-explicit reasoning after redaction;
                # internal/undisclosed reasoning is not captured.
                self.store.append("raw", key + ":result", result)
                with self.store.connect() as db:
                    db.execute("INSERT OR IGNORE INTO cache VALUES(?,?)", (key, canonical(result)))
                return result
        raise ClientError("endpoint has no supported structured mode")
