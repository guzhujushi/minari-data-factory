"""Opt-in local experiment orchestration outside Runtime; default is planning."""
import copy
from .common.schema import ROOT, digest, parse, validate
from .protocol_assembly import AssemblyPolicy, capture_feedback
from .adapters.execution_v012 import PureExecution
from .runner_v012 import SearchRunner
from .workspace_v012 import QueryRegistry
from .teacher_harness import TeacherHarness
from .teacher_ablation import permissions
from .teacher_suggestions import stage_suggestion
from .representative_tasks_v013 import build_representative_jobs, RepresentativeReplay
from .repair_queue import RepairQueue
from .experiment_metrics_v013 import summarize


def run_experiment(store, *, config=None, run_id='representative-v013', operator_run=False,
                   allow_execution=False, producer_factory=None, arm='operator-replay',
                   production=False):
    """No network adapter is constructed here. Live producers must be explicitly
    injected by an operator; this entry point rejects network-disabled live arms.
    """
    from .legacy_entries import ensure_not_production
    ensure_not_production("teacher_experiment_v013", production=production)
    c = copy.deepcopy(config if config is not None else parse((ROOT / 'configs/teacher_experiment_v013.json').read_text()))
    validate('teacher_experiment_v013', c)
    allowed = permissions(c['ablation'])
    manifest, jobs = build_representative_jobs()
    if c['formal_export_enabled'] or c['training_enabled']:
        raise ValueError('this experiment lane cannot export or train')
    if allow_execution and (not operator_run or not c['execution_enabled']):
        raise ValueError('execution requires explicit operator run plus enabled configuration')
    if arm != 'operator-replay' and (producer_factory is None or not c['network_enabled']):
        raise ValueError('teacher arm requires an explicit producer and enabled network configuration')
    if arm == 'operator-replay' and producer_factory is not None:
        raise ValueError('injected producers require a distinct teacher arm')
    experiment_identity = digest([run_id, arm, c, manifest])
    store.append('raw', 'teacher-experiment-config:' + experiment_identity, dict(
        kind='teacher-experiment-config', run_id=run_id, arm=arm, config_ref=store.artifact(c),
        manifest_ref=store.artifact(manifest), status='PREPARED', training_eligible=False))
    rows = []
    queue = RepairQueue(store)
    for job in jobs:
        row = dict(job=job['id'], arm=arm, provenance='operator-replay' if arm == 'operator-replay' else 'injected-teacher',
                   ablation_hash=digest(c['ablation']), status='NOT_RUN', training_eligible=False)
        if not operator_run:
            rows.append(row)
            continue
        queries = QueryRegistry(job['query_sources'])
        producer = RepresentativeReplay(job) if producer_factory is None else producer_factory(job)
        if producer_factory is not None:
            row['provenance'] = getattr(producer, 'mode', 'unclassified')
            producer = TeacherHarness(store, producer, job['trusted_contracts'], queries=queries,
                tool_permissions=allowed, allow_suggestions=c['ablation'].get('suggestions_enabled', True),
                exact_fixture_domain=c['trusted_fixture_domain'], run_id=run_id)
            row['provenance'] = producer.mode
        elif job.get('suggestion') and c['ablation'].get('suggestions_enabled', True):
            # Operator-authored boundary fixture, not a model-generated suggestion.
            stage_suggestion(store, job['suggestion'], scope=digest([run_id, job['id'], 'operator-boundary']),
                occurrence_id='operator-boundary', visible={'nodes': {job['task']['target']: {}}})
        policy = AssemblyPolicy(store, producer, job['trusted_contracts'], exact_fixture_domain=c['trusted_fixture_domain'])
        executor = PureExecution(store, job['trusted_contracts'], job['oracle_cases'],
            allow_execution=allow_execution and job['execution_eligible'], exact_fixture_domain=c['trusted_fixture_domain'])
        runner = SearchRunner(store, job['task'], job['base_revision'], policy, executor=executor, queries=queries,
            config=c['search'], run_id=run_id + ':' + digest([job['id'], arm, row['provenance'], c]))
        try:
            result = runner.run()
        finally:
            capture_feedback(store, runner.data['records'])
            items = queue.capture_runner(runner, job['id']) + queue.capture_exploration(runner, job['id'])
            queue.reconcile(items, runner.data['records'])
        row.update(status=result['status'], result=result, record_ids=[record['id'] for record in runner.data['records'] if 'after_ref' in record])
        store.append('raw', 'teacher-experiment-result:' + digest([runner.run_id, result['checkpoint_ref']]), row)
        rows.append(row)
    # Deliberately require callers to summarize heterogeneous teacher provenance
    # separately rather than silently mixing model/mock fixture statistics.
    metrics = summarize(store, rows, configured_executable_ids=[job['id'] for job in jobs if job['execution_eligible']])
    return dict(version=manifest['version'], rows=rows, metrics=metrics, training_eligible=False)

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("teacher_experiment_v013")
