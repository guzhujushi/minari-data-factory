"""Optional authorized Client adapter; CLI never constructs it or calls an API."""
import copy
import os
from .common.client import Client, provider_model
from .common.schema import digest, schema
from .common.storage import safe


class ProtocolTeacher:
    mode = 'real'
    name = 'injected-protocol-teacher'

    def __init__(self, client, *, allow_network=False):
        if not allow_network:
            raise ValueError('teacher API disabled; future explicit authorization required')
        config = copy.deepcopy(client.config)
        provider_id = config['routing']['high_level_decomposition']
        provider = config['providers'][provider_id]
        if provider.get('paid') or config.get('paid_provider_enabled'):
            raise ValueError('paid teacher route not permitted')
        config['max_retries'] = 0
        provider['response_mode'] = 'json'
        self.client = Client(config, client.store, transport=client.transport)
        self.mode = 'real' if client.transport is None else 'http-fixture'
        self.requests = {}
        self.fingerprint = digest(dict(provider=provider_id,
            model=provider_model(provider),
            endpoint=provider.get('base_url') or os.environ.get(provider.get('base_url_env', ''), ''),
            temperature=provider.get('temperature', 0), schema=schema('protocol_action_v012')))

    def propose(self, visible, *, sample_id, candidate_index, call_index):
        safe(visible)
        value = copy.deepcopy(visible)
        # JSON mode receives the complete grammar without changing frozen Client.
        value['protocol']['response_schema'] = schema('protocol_action_v012')
        preview = self.client.request('high_level_decomposition', 'protocol_action_v012', value, sample_id=sample_id, dry_run=True)
        self.requests[sample_id] = dict(request_hash=preview['request_hash'], context_ref=self.client.store.artifact(value))
        return self.client.request('high_level_decomposition', 'protocol_action_v012', value, sample_id=sample_id)

    def receipt(self, sample_id):
        value = dict(self.requests.get(sample_id, {}))
        if value:
            with self.client.store.connect() as db:
                value['public_records'] = [row[0] for row in db.execute(
                    "SELECT id FROM records WHERE channel='raw' AND id LIKE ?", (value['request_hash'] + ':attempt:%:public',))]
        return value
