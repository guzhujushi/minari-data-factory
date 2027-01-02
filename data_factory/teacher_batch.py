"""Run a versioned C1 task manifest with a separate private evaluator Store."""
import argparse
import copy
import fcntl
import hashlib
import os
from pathlib import Path

from .adapters.execution_v012 import PureExecution
from .common.client import provider_model
from .common.schema import ROOT, canonical, digest, parse
from .common.storage import Store
from .trace_capture import build_run_manifest, record_run_manifest
from .protocol_assembly import AssemblyPolicy, capture_feedback
from .runner_v012 import SearchRunner, audit_checkpoint
from .teacher_client import ExplorationClient
from .teacher_harness import TeacherHarness
from .teacher_tools import public
from .workspace_v012 import QueryRegistry


class FixtureTeacher:
    """Explicit offline exploration transcript, consumed in order.

    The Harness restarts its per-sample turn counter for every candidate, so
    transcript position must live here (like a live teacher's session), not
    in call_index; otherwise every candidate replays the first output.
    """
    mode = 'mock'
    name = 'offline-transcript'

    def __init__(self, outputs):
        self.outputs = outputs
        self.index = 0
        self.fingerprint = digest(outputs)

    def runtime_state(self):
        return dict(transcript_index=self.index)

    def restore_runtime_state(self, state):
        self.index = int(state['transcript_index'])

    def propose(self, visible, *, call_index, **kwargs):
        public(visible)
        if self.index >= len(self.outputs):
            raise StopIteration('offline transcript exhausted')
        data = copy.deepcopy(self.outputs[self.index])
        self.index += 1
        # A static transcript cannot precompute the revision chain; stamp the
        # current context revision like a live teacher would see it. Semantic
        # content (action, target, obligations, params) stays as authored.
        if isinstance(data, dict) and isinstance(data.get('action'), dict):
            data['action']['base_revision'] = visible['base_revision']
        return dict(data=data, transport='mock', usage={'total_tokens': 0})


def _private_job(vault, row):
    job = vault.read(row['evaluator_ref'])
    target = row['task']['target']
    contract = job['trusted_contracts'][target]
    suite = job['oracle_cases'][target]
    if (job['id'] != row['id'] or job['base_revision'] != row['base_revision']
            or job['task_digest'] != digest(row['task']) or contract.get('exact_domain') is not True
            or not suite.get('cases') or not row['task'].get('obligations')
            or not set(row['task']['obligations']) <= set(suite.get('covers', ()))):
        raise ValueError('missing or stale private task interface or oracle coverage')
    return job


def _code_version():
    names = ('teacher_batch.py', 'teacher_client.py', 'teacher_harness.py', 'teacher_budget.py',
             'protocol_assembly.py', 'teacher_tools.py', 'runner_v012.py', 'workspace_v012.py',
             'teacher_schema.py', 'teacher_actions.py', 'teacher_candidates.py', 'common/client.py',
             'common/storage.py', 'common/schema.py', 'common/feedback.py')
    return digest([PureExecution._code_versions(),
                   [hashlib.sha256((ROOT / 'data_factory' / n).read_bytes()).hexdigest() for n in names]])


def run_batch(store, vault, manifest, *, run_id, search, harness_limits, transcripts=None,
              teacher=None, repair_teacher=None, approved_manifests=(),
              allow_execution=False, recovery_handler=None, fixture_transport=False):
    """Use offline transcripts or an operator-injected school client.

    The live trust root covers the complete public manifest and its private
    evaluator references. A fixture can never authorize a live run.
    ``lw-d-batch-v1`` manifests dispatch to the real lw/0.1 D-route lane.
    """
    if isinstance(manifest, dict) and manifest.get('version') == 'lw-d-batch-v1':
        from . import lw_d_batch
        return lw_d_batch.run_batch_lane(
            store, vault, manifest, run_id=run_id, search=search,
            harness_limits=harness_limits, transcripts=transcripts,
            teacher=teacher, repair_teacher=repair_teacher,
            approved_manifests=approved_manifests,
            allow_execution=allow_execution, recovery_handler=recovery_handler,
            fixture_transport=fixture_transport)
    if not run_id or store.root.resolve() == vault.root.resolve():
        raise ValueError('a run ID and separate evaluator Store are required')
    if set(manifest) != {'version', 'jobs'} or manifest['version'] != 'c1-batch-v1':
        raise ValueError('unsupported C1 manifest')
    jobs = manifest['jobs']
    if not jobs or len({r['id'] for r in jobs}) != len(jobs):
        raise ValueError('batch requires unique task IDs')
    for row in jobs:
        if (set(row) != {'id', 'task', 'base_revision', 'evaluator_ref'}
                or not all(isinstance(row[k], str) and row[k] for k in ('id', 'base_revision', 'evaluator_ref'))):
            raise ValueError('invalid public manifest entry')
        public(row['task'])
    live = teacher is not None
    if live:
        if (type(teacher) is not ExplorationClient or teacher.mode != 'real' or transcripts is not None
                or digest(manifest) not in approved_manifests or teacher.client.store.root != store.root):
            raise ValueError('live run requires a current reviewed manifest and same-Store free client')
        cfg = teacher.client.config
        provider = cfg['providers'][cfg['routing']['high_level_decomposition']]
        if (cfg.get('network_enabled') is not True or cfg.get('paid_provider_enabled') is not False
                or cfg.get('max_paid_budget') != 0 or provider.get('paid') is not False):
            raise ValueError('only an explicitly enabled free provider is supported')
    elif not isinstance(transcripts, dict):
        raise ValueError('offline mode requires explicit fixture transcripts')
    if search.get('max_money', 0) != 0:
        raise ValueError('positive spending is outside this batch lane')
    provenance = 'school-live' if live else 'offline-fixture'
    batch_key = digest(run_id)
    batch_signature = digest([manifest, search, harness_limits, allow_execution, provenance,
                              teacher.fingerprint if live else transcripts, _code_version()])
    # Serial ownership also covers the interval between a model reservation
    # and checkpoint publication. The Harness separately limits all Store users.
    with (store.root / ('teacher-batch-' + batch_key + '.lock')).open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        store.append('raw', 'teacher-batch-input:' + batch_key,
                     dict(kind='teacher-batch-input', signature=batch_signature, mode=provenance))
        if live:
            provider_id = cfg['routing']['high_level_decomposition']
            model_id = provider_model(provider)
            config_digest = digest(teacher.client.config)
            budget_caps = {'max_total_calls': cfg.get('max_total_calls')}
        else:
            provider_id = None
            model_id = 'offline-fixture'
            config_digest = None
            budget_caps = None
        run_manifest = build_run_manifest(
            run_id=run_id,
            provenance=provenance,
            manifest_digest=digest(manifest),
            search=search,
            harness_limits=harness_limits,
            code_version=_code_version(),
            provider_id=provider_id,
            model_id=model_id,
            config_digest=config_digest,
            budget_caps=budget_caps,
        )
        record_run_manifest(store, run_manifest)
        rows = []
        for row in jobs:
            ref = 'teacher-batch-job:' + digest([batch_signature, batch_key, row['id']])
            previous = store.get('raw', ref)
            if previous:
                if previous.get('checkpoint_ref'):
                    audit_checkpoint(store, store.read(previous['checkpoint_ref']))
                rows.append(previous)
                continue
            summary = dict(job=row['id'], mode=provenance, training_eligible=False)
            try:
                job = _private_job(vault, row)
                if recovery_handler is not None:
                    if not callable(recovery_handler):
                        raise ValueError('recovery_handler must be callable')
                    receipt = recovery_handler(store=store, vault=vault, run_id=run_id,
                                               job=job, row=row)
                    public(receipt)
                    recovery_ref = store.artifact(receipt)
                    recovery_id = 'teacher-batch-recovery:' + digest([
                        batch_signature, batch_key, row['id']])
                    store.append('raw', recovery_id, dict(
                        kind='teacher-batch-recovery', run_id=run_id,
                        job_id=row['id'], receipt_ref=recovery_ref,
                        status=receipt.get('status', 'READY'),
                        training_eligible=False))
                    summary['recovery_ref'] = recovery_ref
                    summary['recovery_status'] = receipt.get('status', 'READY')
                queries = QueryRegistry(job.get('query_sources', {}))
                producer = teacher if live else FixtureTeacher(transcripts[row['id']])
                harness = TeacherHarness(store, producer, job['trusted_contracts'], queries=queries,
                                         limits=harness_limits, run_id=run_id)
                policy = AssemblyPolicy(store, harness, job['trusted_contracts'])
                executor = PureExecution(store, job['trusted_contracts'], job['oracle_cases'],
                                         allow_execution=allow_execution)
                runner = SearchRunner(store, row['task'], row['base_revision'], policy, executor=executor,
                                      queries=queries, config=search, run_id=ref)
                result = runner.run()
                capture_feedback(store, runner.data['records'])
                summary.update(status=result['status'], checkpoint_ref=result['checkpoint_ref'],
                               business_verified=result['business_verified'], result_ref=store.artifact(result))
            except (KeyError, ValueError, TypeError, OSError) as error:
                # Keep exception values private; an invalid case can contain an expected answer.
                summary.update(status='BLOCKED', business_verified=False, error_type=type(error).__name__,
                               category='INFRASTRUCTURE_ERROR' if isinstance(error, OSError)
                               else 'CONFIGURATION_BLOCKED')
            store.append('raw', ref, summary)
            rows.append(summary)
    return dict(run_id=run_id, mode=provenance, jobs=rows, training_eligible=False)


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("teacher_batch", argv)
    parser = argparse.ArgumentParser(description='Offline fixture batch; no network client is created')
    for option in ('manifest', 'private-store', 'output-store', 'transcripts', 'limits'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--allow-execution', action='store_true')
    args = parser.parse_args(argv)
    limits = parse(args.limits.read_text())
    result = run_batch(Store(args.output_store), Store(args.private_store), parse(args.manifest.read_text()),
                       run_id=args.run_id, search=limits['search'], harness_limits=limits['harness'],
                       transcripts=parse(args.transcripts.read_text()), allow_execution=args.allow_execution)
    print(canonical(result))
    return 0 if all(r['status'] != 'BLOCKED' for r in result['jobs']) else 1


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("teacher_batch")
