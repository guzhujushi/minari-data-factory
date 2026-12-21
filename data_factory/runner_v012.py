"""Bounded multi-candidate M3 extension with per-proposal durable reservations.

This lane has no training exporter/admission. It reuses Store, slice projection,
BM25, and the legacy Runner metadata adapters, preserving all old M3 replays.
"""
import copy
import fcntl
import hashlib
import os
import time
from collections import Counter
from pathlib import Path

from .common.client import provider_model
from .common.schema import canonical, digest, prompt, schema, validate
from .runner import normalize_slice_context, build_primitive_catalog, _usage, _contains_evaluator_fields
from .scorer import progress_features, rank_progress
from .workspace_v012 import Workspace

VERSION = 'workspace-search-0.1.2'


class ScriptedPolicy:
    """Explicit Mock: actions are evaluator fixtures, never teacher input."""
    mode = 'mock'
    name = 'scripted-workspace-v012'

    def __init__(self, actions):
        self.actions = copy.deepcopy(actions)
        self.fingerprint = digest(self.actions)

    def propose(self, visible, *, sample_id, candidate_index, call_index):
        if call_index >= len(self.actions):
            raise StopIteration('script exhausted')
        action = copy.deepcopy(self.actions[call_index])
        target = action.setdefault('target', visible.get('active_target') or visible['root'])
        action.update(version='workspace-0.1.2', base_revision=visible['base_revision'])
        action.setdefault('obligations', visible['nodes'][target]['obligations'])
        action.setdefault('params', {})
        action.setdefault('rationale', 'Explicit local Mock proposal')
        return dict(data=action, transport='mock', usage={'total_tokens': 0, 'money': 0}, sample_id=sample_id)


class WorkspacePolicy:
    """Optional injected Client adapter; the offline CLI never constructs it."""
    mode = 'real'
    name = 'injected-workspace-policy-v012'

    def __init__(self, client, *, allow_network=False):
        if not allow_network:
            raise ValueError('live policy is disabled; explicit operator authorization required')
        provider = client.config['providers'][client.config['routing']['high_level_decomposition']]
        if provider.get('paid') or client.config.get('paid_provider_enabled'):
            raise ValueError('paid fallback is not supported by this lane')
        # One policy proposal reserves at most one HTTP attempt. No provider,
        # format fallback or retry multiplication behind the search budget.
        from .common.client import Client
        config = copy.deepcopy(client.config)
        config['max_retries'] = 0
        provider_id = config['routing']['high_level_decomposition']
        config['providers'][provider_id]['response_mode'] = 'json'
        self.client = Client(config, client.store, transport=client.transport)
        self.fingerprint = digest(dict(provider=provider_id,
            model=provider_model(provider),
            endpoint=provider.get('base_url') or os.environ.get(provider.get('base_url_env', ''), ''),
            generation=provider.get('temperature', 0)))

    def propose(self, visible, *, sample_id, candidate_index, call_index):
        if _contains_evaluator_fields(visible):
            raise ValueError('evaluator input rejected')
        validate('workspace_context_v012', visible)
        return self.client.request('high_level_decomposition', 'workspace_action_v012',
                                   visible, sample_id=sample_id)


class SearchRunner:
    """Finite beam/rollout. No completeness or global optimality claim.

    Teacher, tool and verifier side effects must be read-only/pure. Only candidate
    structures are copied; immutable evidence artifacts are shared. Pruned and
    failed candidates retain their full snapshots and never become auto-negatives.
    """
    def __init__(self, store, task, base_revision, policy, *, executor, queries=None,
                 slicing=None, retriever=None, config=None, run_id='workspace-local', spec_level=0):
        from .spec_levels import specification
        task = specification(task, spec_level)
        self.store, self.policy, self.executor = store, policy, executor
        if isinstance(policy, WorkspacePolicy) and policy.client.store.root != store.root:
            raise ValueError('policy and search must share one budget/cache Store')
        self.config = {**dict(max_total_calls=20, max_actions=80, max_tokens=100000,
                   token_reservation=4096, max_seconds=600, max_money=0,
                   seconds_reservation=30, money_reservation=0,
                   beam_width=2, candidates_per_state=2, rollout_depth=12, max_verifications=10,
                   retrieval_top_k=5), **(config or {})}
        for key in ('max_total_calls', 'max_actions', 'max_tokens', 'token_reservation',
                    'beam_width', 'candidates_per_state', 'rollout_depth', 'max_verifications'):
            if type(self.config[key]) is not int or self.config[key] <= 0:
                raise ValueError('positive integer budget required: ' + key)
        if self.config['beam_width'] > 16 or self.config['candidates_per_state'] > 16 or self.config['rollout_depth'] > 128:
            raise ValueError('search bounds exceed supported limits')
        if (self.config['max_seconds'] <= 0 or self.config['max_money'] < 0
                or self.config['seconds_reservation'] <= 0 or self.config['money_reservation'] < 0):
            raise ValueError('invalid time/money budget')
        if not run_id or _contains_evaluator_fields(task):
            raise ValueError('invalid task/run identity')
        self.context = normalize_slice_context(task, slicing)
        if hasattr(executor, 'catalog'):
            from .retrieval_v012 import CompatibleRetriever
            retriever = retriever or CompatibleRetriever(executor, top_k=self.config['retrieval_top_k'])
            catalog, self.retrieval = retriever.for_node(task['target'], task['description'])
        else:
            catalog, self.retrieval = build_primitive_catalog(task, self.context, retriever=retriever)
        catalog = [dict(item, lifecycle='Retrieved') if isinstance(item, dict)
                   else dict(id=item, lifecycle='Retrieved') for item in catalog]
        task = dict(task, catalog=catalog)
        self.workspace = Workspace(store, task, base_revision, context=self.context,
                                   executor=executor, queries=queries)
        self.workspace.retriever = retriever if hasattr(retriever, 'for_node') else None
        self.workspace.source_slicing = copy.deepcopy(slicing)
        self.run_id = run_id
        self.head = 'workspace-v012:' + digest(run_id)
        code = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                for name in ('runner_v012.py', 'workspace_v012.py', 'scorer.py')}
        self.signature = digest(dict(version=VERSION, identity_version=2, run_id=run_id, task=task, base_revision=base_revision,
            context=self.context, retrieval=self.retrieval, config=self.config,
            evaluator={key: executor.fingerprint(key) for key in sorted(executor.contracts)},
            query_sources=self.workspace.queries.fingerprint,
            policy=[getattr(policy, 'name', type(policy).__name__), getattr(policy, 'fingerprint', None)],
            schema=schema('workspace_action_v012'), prompt=prompt('workspace_action_v012'), code=code))
        self.pointer = None
        self.data = dict(version=VERSION, signature=self.signature, run_id=run_id, limits=self.config,
            depth=0, calls=0, actions=0, tokens_charged=0, known_tokens=0, missing_usage=0,
            seconds=0.0, actual_seconds=0.0, money=0.0, verifications=0, pending=None, round=None, status='OPEN',
            frontier=[self.workspace.snapshot()], records=[], comparison_groups=[], visited=[],
            training_eligible=False, formal_export_enabled=False)

    def _load(self):
        with self.store.connect() as db:
            row = db.execute('SELECT revision FROM heads WHERE name=?', (self.head,)).fetchone()
        if row:
            self.pointer = row[0]
            value = self.store.read(self.pointer)
            if value['signature'] != self.signature:
                raise ValueError('resume inputs/policy/evaluator/code/config changed; use a new run ID')
            audit_checkpoint(self.store, value)
            self.data = value
            if self.data['status'] == 'PASS':
                fresh = []
                for snapshot in self.data['frontier']:
                    branch = self.workspace.fork()
                    branch.restore(snapshot)
                    branch.refresh()
                    fresh.append(branch.snapshot())
                self.data['frontier'] = fresh
                if not any(s['state']['phase'] == 'closed' for s in fresh):
                    self.data['status'] = 'OPEN'
                    self._save()
            if self.data['pending']:
                # Crash after reservation is never a free resample. Keep the
                # interrupted sample and move to the next unique call index.
                completed = self.store.get('workspace_events', self.data['pending']['sample_id'])
                self.data['records'].append(completed or dict(id=self.data['pending']['sample_id'],
                    status='INTERRUPTED', outcome='unavailable', explored=False,
                    cost=self.data['pending'], automatic_negative=False))
                if completed:
                    cost = completed['features']['cost']
                    self.data['actions'] += 1
                    exploration = completed.get('exploration_counts')
                    self.data['known_tokens'] += exploration.get('known_tokens', 0) if exploration is not None else cost['tokens'] or 0
                    self.data['missing_usage'] += exploration.get('missing_usage', 0) if exploration is not None else int(cost['tokens'] is None)
                    if cost['tokens'] is not None:
                        self.data['tokens_charged'] += cost['tokens'] - self.data['pending']['tokens_reserved']
                    self.data['actual_seconds'] += cost['seconds']
                    self.data['seconds'] += cost['seconds'] - self.data['pending']['seconds_reserved']
                    if cost['money'] is not None:
                        self.data['money'] += cost['money'] - self.data['pending']['money_reserved']
                    self.data['verifications'] += cost.get('verification_calls', 0)
                    if self.data['round'] is not None:
                        self.data['round']['siblings'].append(completed['id'])
                audit_checkpoint(self.store, self.data)
                self.data['pending'] = None
                if self.data['round'] is not None:
                    self.data['round']['candidate_index'] += 1
                self._save()

    def _save(self):
        self.pointer = self.store.commit(self.head, self.pointer, self.data)

    def _available(self):
        d, c = self.data, self.config
        return (d['calls'] < c['max_total_calls'] and d['actions'] < c['max_actions']
                and d['tokens_charged'] + c['token_reservation'] <= c['max_tokens']
                and d['seconds'] + c['seconds_reservation'] <= c['max_seconds']
                and d['money'] + c['money_reservation'] <= c['max_money'])

    def _candidate(self, workspace, candidate_index, comparison):
        call_index = self.data['calls']
        sample_id = 'sample-v2:' + digest(dict(run_id=self.run_id, signature=self.signature,
            parent=workspace.state['revision'], candidate=candidate_index, call=call_index))
        reserve = dict(sample_id=sample_id, calls=1, tokens_reserved=self.config['token_reservation'],
                       seconds_reserved=self.config['seconds_reservation'], money_reserved=self.config['money_reservation'])
        self.data['calls'] += 1
        self.data['tokens_charged'] += reserve['tokens_reserved']
        self.data['seconds'] += reserve['seconds_reserved']
        self.data['money'] += reserve['money_reserved']
        self.data['pending'] = reserve
        self._save()  # before a provider could be called
        started = time.monotonic()
        tokens, money = None, None
        verification_counted = False
        before = copy.deepcopy(workspace.state)
        reads_before = workspace.queries.reads
        action, response = None, None
        phase = 'proposal'
        try:
            visible = workspace.decision()
            visible['budget'] = self.data['round']['decision_budget']
            response = self.policy.propose(visible, sample_id=sample_id,
                                          candidate_index=candidate_index, call_index=call_index)
            action = response['data']
            phase = 'schema'
            validate('workspace_action_v012', action)
            phase = 'transition'
            tokens, _ = _usage(response)
            usage = response.get('usage')
            value = usage.get('money') if isinstance(usage, dict) else None
            money = value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None
            if action['action'] == 'VERIFY':
                if self.data['verifications'] >= self.config['max_verifications']:
                    feedback = dict(gate='UNKNOWN', reason='independent verification budget exhausted')
                else:
                    self.data['verifications'] += 1
                    verification_counted = True
                    feedback = workspace.apply(action)
            else:
                feedback = workspace.apply(action)
            transport = response.get('transport', 'mock')
        except StopIteration:
            feedback = dict(gate='UNKNOWN', reason='policy has no further proposal')
            transport = 'mock'
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            workspace.state = copy.deepcopy(before)
            from .common.feedback import failure
            details = failure(error, phase, 'PROTOCOL_ERROR' if phase == 'schema' else 'INFRASTRUCTURE_ERROR')
            feedback = dict(gate='FAIL' if details['category'] == 'PROTOCOL_ERROR' else 'UNKNOWN', **details)
            feedback['recovery'] = 'repair-proposal-from-diagnostics'
            failed = self.store.read(details['proposal_ref']) if details.get('proposal_ref') else action
            workspace.state['history'].append(dict(action=failed, feedback=copy.deepcopy(feedback)))
            transport = getattr(self.policy, 'mode', 'mock')
        exploration = response.get('exploration_counts') if isinstance(response, dict) else feedback.get('exploration_counts')
        if exploration is not None:
            tokens = exploration.get('tokens')
        elapsed = time.monotonic() - started
        self.data['seconds'] += elapsed - reserve['seconds_reserved']
        self.data['actual_seconds'] += elapsed
        self.data['actions'] += 1
        if tokens is not None:
            self.data['tokens_charged'] += tokens - reserve['tokens_reserved']
            self.data['known_tokens'] += exploration.get('known_tokens', 0) if exploration is not None else tokens
            if exploration is not None:
                self.data['missing_usage'] += exploration.get('missing_usage', 0)
        else:
            self.data['missing_usage'] += 1
        if money is not None:
            self.data['money'] += money - reserve['money_reserved']
        cost = dict(calls=1, tokens=tokens, seconds=elapsed, money=money,
                    query_reads=workspace.queries.reads - reads_before, verification_calls=int(verification_counted))
        terminal = 'PASS' if workspace.state['phase'] == 'closed' else 'UNKNOWN'
        counterexample = bool(feedback.get('verification', {}).get('executed')
                              and feedback.get('verification', {}).get('status') == 'FAIL')
        verification_mode = getattr(self.executor, 'mode', 'unclassified')
        independent = verification_mode == 'independent-local-cases'
        outcome = ('verified_success' if independent else 'mock_success') if terminal == 'PASS' else (
            ('business_counterexample' if independent else 'mock_counterexample') if counterexample else 'pending')
        record = dict(id=sample_id, comparison=comparison, gate=feedback['gate'], terminal=terminal,
            action=action, feedback=feedback, features=progress_features(before, workspace.state, feedback, cost=cost),
            before_ref=self.store.artifact(before), after_ref=self.store.artifact(workspace.state),
            snapshot_ref=self.store.artifact(workspace.snapshot()),
            transport=transport,
            outcome=outcome, verification_mode=verification_mode,
            explored=action is not None, automatic_negative=False,
            mode='real' if transport == 'http' else 'mock' if transport == 'mock' else 'synthetic-fixture',
            training_eligible=False)
        exploration = response.get('exploration_counts') if isinstance(response, dict) else feedback.get('exploration_counts')
        if exploration is not None:
            record['exploration_counts'] = exploration
        record['sha256'] = digest(record)
        self.store.append('workspace_events', sample_id, record)
        self.data['records'].append(record)
        self.data['pending'] = None
        self.data['round']['siblings'].append(sample_id)
        self.data['round']['candidate_index'] += 1
        self._save()
        return record

    def run(self):
        lock = self.store.root / ('workspace-' + digest(self.run_id) + '.lock')
        with lock.open('a+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self._load()
            if self.data['status'] != 'OPEN':
                return self.result(replay=True)
            if self.pointer is None:
                self._save()
            while self.data['depth'] < self.config['rollout_depth'] and (self._available() or self.data['round'] is not None):
                if self.data['round'] is None:
                    self.data['round'] = dict(parent_index=0, candidate_index=0, siblings=[], pool=[],
                                              parent_ref=None, comparison=None, decision_budget=None)
                    self._save()
                current = self.data['round']
                while current['parent_index'] < len(self.data['frontier']):
                    parent = self.workspace.fork()
                    if current['parent_ref'] is None:
                        parent.restore(self.data['frontier'][current['parent_index']])
                        parent.refresh()
                        if parent.task_frontier()['active'] is None:
                            current['parent_index'] += 1
                            self._save()
                            continue
                        current['parent_ref'] = self.store.artifact(parent.snapshot())
                        current['decision_budget'] = {k: self.data[k] for k in ('calls', 'actions', 'tokens_charged')}
                        current['decision_budget'].update(remaining_calls=self.config['max_total_calls'] - self.data['calls'],
                            remaining_tokens=self.config['max_tokens'] - self.data['tokens_charged'],
                            remaining_seconds=self.config['max_seconds'] - self.data['seconds'])
                        current['comparison'] = digest(dict(state=parent.state, signature=self.signature,
                                                            budget=current['decision_budget']))
                        self._save()
                    else:
                        parent.restore(self.store.read(current['parent_ref']))
                        previous_revision = parent.state['revision']
                        parent.refresh()
                        if parent.state['revision'] != previous_revision:
                            self.data['status'] = 'BLOCKED'
                            self.data['blocked_reason'] = 'source changed during a comparison; old candidates retained'
                            self._save()
                            return self.result()
                    while current['candidate_index'] < self.config['candidates_per_state']:
                        if not self._available():
                            break
                        candidate = parent.fork()
                        self._candidate(candidate, current['candidate_index'], current['comparison'])
                    ids = set(current['siblings'])
                    siblings = [r for r in self.data['records'] if r['id'] in ids]
                    ordered = rank_progress(siblings)
                    # Semantic state fingerprints omit budget/history/revision,
                    # so the same failed/pending action cannot fill an entire beam.
                    unique = set()
                    for rank, record in enumerate(ordered):
                        after = self.store.read(record['after_ref'])
                        fingerprint = digest(dict(state={k: after[k] for k in ('nodes', 'facts', 'unknown_records', 'scheduling')},
                            failure=after['history'][-1] if after['history'] and after['history'][-1]['feedback']['gate'] != 'PASS' else None))
                        if fingerprint in unique:
                            continue
                        unique.add(fingerprint)
                        if (fingerprint not in self.data['visited'] and
                                (record['gate'] != 'FAIL' or record['feedback'].get('recovery') or
                                 record['outcome'] in {'business_counterexample', 'mock_counterexample'})):
                            current['pool'].append([record['terminal'] != 'PASS', rank, fingerprint, record])
                    self.data['comparison_groups'].append([r['id'] for r in ordered])
                    current['parent_index'] += 1
                    current['candidate_index'] = 0
                    current['siblings'] = []
                    current['parent_ref'] = None
                    self._save()
                    if not self._available():
                        break
                pool = current['pool']
                pool.sort(key=lambda row: row[:3])
                self.data['depth'] += 1
                self.data['round'] = None
                if not pool:
                    self.data['status'] = 'BLOCKED'
                    self._save()
                    break
                # Never compare local heuristic scores across different states.
                # Cross-state beam selection uses terminal result then sibling rank.
                chosen, seen = [], set()
                for _, _, fingerprint, record in pool:
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    self.data['visited'].append(fingerprint)
                    chosen.append(self.store.read(record['snapshot_ref']))
                    if len(chosen) >= self.config['beam_width']:
                        break
                fresh = []
                for snapshot in chosen:
                    branch = self.workspace.fork()
                    branch.restore(snapshot)
                    branch.refresh()
                    fresh.append(branch.snapshot())
                self.data['frontier'] = fresh
                if any(state['state']['phase'] == 'closed' for state in fresh):
                    self.data['status'] = 'PASS'
                self._save()
                if self.data['status'] == 'PASS':
                    break
            if self.data['status'] == 'OPEN':
                self.data['status'] = 'BUDGET'
                self._save()
            result = self.result()
            self.store.append('workspace_runs', self.signature + ':' + self.pointer, result)
            return result

    def result(self, *, replay=False):
        from .runtime_metrics import binding_counts
        records = [r for r in self.data['records'] if 'gate' in r]
        return dict(version=VERSION, run_id=self.run_id, signature=self.signature,
            status=self.data['status'], replay=replay, checkpoint_ref=self.pointer,
            gate_counts=dict(Counter(r['gate'] for r in records)),
            action_counts=dict(Counter(r['action']['action'] for r in records if r.get('action'))),
            calls=self.data['calls'], actions=self.data['actions'], known_tokens=self.data['known_tokens'],
            network_calls=sum(r['exploration_counts'].get('network_calls', 0) if r.get('exploration_counts') is not None else int(r.get('transport') == 'http') for r in records),
            reserved_tokens=self.data['tokens_charged'], missing_usage=self.data['missing_usage'],
            seconds=self.data['actual_seconds'], seconds_charged=self.data['seconds'], money_charged=self.data['money'],
            exploration_model_calls=sum(r.get('exploration_counts', {}).get('model_calls', 0) for r in records),
            exploration_tool_calls=sum(r.get('exploration_counts', {}).get('tool_calls', 0) for r in records),
            exploration_candidates=sum(r.get('exploration_counts', {}).get('candidates', 0) for r in records),
            candidates=len(records), interrupted=sum(r.get('status') == 'INTERRUPTED' for r in self.data['records']),
            failures=sum(r['gate'] == 'FAIL' for r in records),
            honest_unknowns=sum(r['gate'] == 'UNKNOWN' for r in records),
            training_eligible=False, formal_export_enabled=False, label_scope='unreviewed-workspace-evidence-only',
            verification_mode=getattr(self.executor, 'mode', 'unclassified'),
            business_verified=(self.data['status'] == 'PASS' and
                               getattr(self.executor, 'mode', None) == 'independent-local-cases'),
            context=self.context, retrieval=self.retrieval,
            runtime_class='SearchRunner/Workspace', spec_level=self.workspace.spec_level,
            binding_counts=binding_counts(records),
            mode='mock' if all(r['mode'] == 'mock' for r in records) else 'mixed-or-real')


def audit_checkpoint(store, checkpoint):
    """Hash/state continuity audit, NOT business re-execution or legacy verify_run."""
    for record in checkpoint['records']:
        if 'gate' not in record:
            continue
        body = {k: v for k, v in record.items() if k != 'sha256'}
        if digest(body) != record['sha256'] or store.get('workspace_events', record['id']) != record:
            raise ValueError('candidate evidence hash mismatch')
        before, after = store.read(record['before_ref']), store.read(record['after_ref'])
        snapshot = store.read(record['snapshot_ref'])
        if snapshot['state'] != after or before['root'] != after['root']:
            raise ValueError('candidate snapshots disagree')
        if before['obligations'] != after['obligations']:
            raise ValueError('root obligations changed')
        if record['terminal'] == 'PASS':
            root = after['nodes'][after['root']]
            if (after['phase'] != 'closed' or root['status'] != 'CLOSED'
                    or not root['implementation'] or not root['verification']
                    or root['verification']['status'] != 'PASS' or not root['verification'].get('executed')):
                raise ValueError('terminal PASS lacks implementation/evidence')
    return dict(status='consistent', scope='stored-evidence-only', executed=False)
