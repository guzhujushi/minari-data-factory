"""Opt-in Client producer with native tools or independent structured envelopes."""
import copy
import os
from .common.client import Client, ClientError, provider_model
from .common.schema import canonical, digest
from .teacher_schema import native_definitions
from .teacher_tools import public


def native_history(history):
    messages = []
    for turn in history:
        output = turn.get('output')
        if not isinstance(output, dict):
            if isinstance(output, str):
                messages.append(dict(role='assistant', content=output))
            if turn.get('error'):
                messages.append(dict(role='user', content=canonical(turn['error'])))
            continue
        if output.get('kind') == 'tool_call' and turn.get('observation', {}).get('kind') == 'tool_result':
            messages.extend([dict(role='assistant', content=None, tool_calls=[dict(id=output['call_id'], type='function',
                function=dict(name=output['tool'], arguments=canonical(output['arguments'])))]),
                dict(role='tool', tool_call_id=output['call_id'], content=canonical(turn['observation']))])
        else:
            messages.append(dict(role='assistant', content=canonical(output)))
            if turn.get('error') or turn.get('observation'):
                messages.append(dict(role='user', content=canonical(turn.get('error') or turn['observation'])))
    return messages


class ExplorationClient:
    name = 'opt-in-exploration-client-v012'

    def __init__(self, client, *, allow_network=False, native_tools=False, structured_fallback=True):
        if not allow_network:
            raise ValueError('teacher API disabled; explicit authorization required')
        config = copy.deepcopy(client.config)
        provider_id = config['routing']['high_level_decomposition']
        provider = config['providers'][provider_id]
        if provider.get('paid') or config.get('paid_provider_enabled'):
            raise ValueError('paid exploration routes are not supported')
        config['max_retries'] = 0
        output_limit = provider.setdefault('max_output_tokens', 4096)
        if type(output_limit) is not int or not 1 <= output_limit <= 16384:
            raise ValueError('exploration output token cap must be between 1 and 16384')
        provider['response_mode'] = 'native_tools' if native_tools else 'json'
        self.client = Client(config, client.store, transport=client.transport)
        self.mode = 'real' if client.transport is None else 'http-fixture'
        self.native, self.fallback, self.native_capable = native_tools, structured_fallback, native_tools
        self.requests = {}
        self.fingerprint = digest(dict(provider=provider_id,
            model=provider_model(provider),
            endpoint=provider.get('base_url') or os.environ.get(provider.get('base_url_env', ''), ''),
            temperature=provider.get('temperature', 0), max_output_tokens=output_limit, native=native_tools, fallback=structured_fallback))

    def receipt(self, sample_id):
        receipt = dict(self.requests.get(sample_id, {}))
        if receipt:
            with self.client.store.connect() as db:
                receipt['public_records'] = [row[0] for row in db.execute(
                    "SELECT id FROM records WHERE channel='raw' AND id LIKE ?", (receipt['request_hash'] + ':attempt:%:public',))]
        return receipt

    def runtime_state(self):
        return dict(native=self.native)

    def restore_runtime_state(self, value):
        if set(value) != {'native'} or type(value['native']) is not bool:
            raise ValueError('invalid exploration transport checkpoint')
        if value['native'] and not self.native_capable:
            raise ValueError('checkpoint cannot enable native tools on a structured-only adapter')
        if not value['native'] and self.native and not self.fallback:
            raise ValueError('checkpoint cannot enable a disabled structured fallback')
        self.native = value['native']
        provider_id = self.client.config['routing']['high_level_decomposition']
        self.client.config['providers'][provider_id]['response_mode'] = 'native_tools' if self.native else 'json'

    def propose(self, visible, *, sample_id, candidate_index, call_index):
        public(visible)
        permitted = {row['function']['name'] for row in visible['exploration']['tools']}
        definitions = [row for row in native_definitions() if row['function']['name'] in permitted]
        args = dict(sample_id=sample_id, tool_definitions=definitions if self.native else None)
        preview = self.client.request('high_level_decomposition', 'teacher_exploration_v012', visible,
                                      dry_run=True, **args)
        self.requests[sample_id] = dict(request_hash=preview['request_hash'])
        try:
            return self.client.request('high_level_decomposition', 'teacher_exploration_v012', visible, **args)
        except ClientError as error:
            if self.native and self.fallback and str(error) in {'HTTP 400', 'HTTP 404', 'HTTP 422'}:
                # No hidden retry: the Harness must reserve another model turn.
                self.native = False
                provider_id = self.client.config['routing']['high_level_decomposition']
                self.client.config['providers'][provider_id]['response_mode'] = 'json'
                error.feedback.update(reason='native tools rejected; next budgeted turn uses structured tool envelopes',
                                      category='INFRASTRUCTURE_ERROR')
            raise
