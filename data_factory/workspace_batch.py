"""Offline batch CLI for versioned Workspace experiments; no live teacher route."""
import argparse
import hashlib
from collections import Counter
from pathlib import Path

from .adapters.execution_v012 import PureExecution, d1_cases, d2_cases
from .common.schema import ROOT, canonical, digest, parse
from .common.storage import Store, safe
from .runner_v012 import SearchRunner, ScriptedPolicy, audit_checkpoint
from .workspace_v012 import QueryRegistry


def head(store, name):
    with store.connect() as db:
        row = db.execute('SELECT revision FROM heads WHERE name=?', (name,)).fetchone()
    return (row[0], store.read(row[0])) if row else (None, None)


def runtime_identity():
    paths = [ROOT / 'data_factory' / name for name in
             ('workspace_v012.py', 'runner_v012.py', 'scorer.py', 'workspace_batch.py',
              'adapters/execution_v012.py', 'adapters/execution_worker_v012.py')]
    paths += [ROOT / 'data_factory' / name for name in
              ('workspace_experiment.py', 'spec_levels.py', 'retrieval_v012.py', 'adapters/stdlib_v012.py')]
    paths += [ROOT / 'schemas' / (name + '.schema.json') for name in
              ('workspace_action_v012', 'workspace_context_v012')]
    paths.append(ROOT / 'prompts/workspace_action_v012.md')
    return digest({str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths})


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("workspace_batch", argv)
    parser = argparse.ArgumentParser(description='Offline Mock/replay batch; never exports training rows')
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/workspace_v012.json')
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--spec-level', type=int, choices=(0, 1, 2), default=0)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--allow-execution', action='store_true', help='future authorized verification only; also requires execution_enabled in config')
    parser.add_argument('--inspect', action='store_true', help='audit existing checkpoints without invoking a policy or evaluator')
    args = parser.parse_args(argv)
    if args.inspect:
        store = Store(args.root)
        prefix = args.run_id + ':'
        with store.connect() as db:
            pointers = [row[0] for row in db.execute("SELECT revision FROM heads WHERE name LIKE 'workspace-v012:%'")]
        results = []
        for pointer in pointers:
            checkpoint = store.read(pointer)
            if checkpoint['run_id'].startswith(prefix):
                results.append(dict(run_id=checkpoint['run_id'], status=checkpoint['status'],
                                    audit=audit_checkpoint(store, checkpoint)))
        print(canonical(dict(mode='stored-evidence-audit', executed=False, results=results)))
        return 0
    if args.manifest is None:
        parser.error('--manifest is required except with --inspect')
    config = parse(args.config.read_text())
    manifest = parse(args.manifest.read_text())
    if config.get('version') != 'workspace-0.1.2' or config.get('network_enabled') is not False or config.get('formal_export_enabled') is not False:
        parser.error('this CLI requires versioned offline configuration and export disabled')
    if type(config.get('batch_max_calls')) is not int or config['batch_max_calls'] <= 0:
        parser.error('positive batch_max_calls required')
    jobs = manifest['jobs']
    if not jobs or len({job['id'] for job in jobs}) != len(jobs):
        parser.error('jobs require unique stable IDs')
    if args.allow_execution and config.get('execution_enabled') is not True:
        parser.error('execution requires both operator config and --allow-execution')
    safe(manifest)
    from .spec_levels import specification
    for job in jobs:
        specification(job['task'], args.spec_level)
    if args.dry_run:
        print(canonical(dict(mode='mock-plan-only', tasks=len(jobs), network_calls=0,
                             executed=False, runtime_class='SearchRunner/Workspace', spec_level=args.spec_level,
                             export_enabled=False, batch_call_limit=config['batch_max_calls'])))
        return 0
    store = Store(args.root)
    batch_name = 'workspace-batch-v012:' + digest(args.run_id)
    pointer, batch = head(store, batch_name)
    signature = digest(dict(manifest=manifest, config=config, execution=args.allow_execution,
                            runtime=runtime_identity(), spec_level=args.spec_level))
    if batch is None:
        batch = dict(signature=signature, results={})
    elif batch['signature'] != signature:
        parser.error('batch inputs/config/runtime changed; preserve evidence and choose a new run ID')
    for job in jobs:
        if job['id'] in batch['results']:
            continue
        spent = 0
        existing = None
        for candidate in jobs:
            run_id = args.run_id + ':' + candidate['id']
            _, data = head(store, 'workspace-v012:' + digest(run_id))
            if data:
                spent += data['calls']
                if candidate['id'] == job['id']:
                    existing = data
        remaining = config['batch_max_calls'] - spent
        if remaining <= 0 and existing is None:
            break  # Remaining jobs are UNEXPLORED, never negative examples.
        limits = existing['limits'] if existing else dict(config['search'], max_total_calls=min(remaining, config['search']['max_total_calls']))
        policy = ScriptedPolicy(job.get('mock_actions', []))
        from .workspace_experiment import build_runner
        runner = build_runner(store, job, policy,
                              allow_execution=args.allow_execution, limits=limits,
                              run_id=args.run_id + ':' + job['id'], spec_level=args.spec_level)
        result = runner.run()
        batch['results'][job['id']] = result
        pointer = store.commit(batch_name, pointer, batch)
        print(canonical(dict(job=job['id'], status=result['status'], mode=result['mode'])), flush=True)
    results = list(batch['results'].values())
    summary = dict(mode='offline-scripted-mock', jobs=len(jobs), completed=len(results),
                   unexplored=len(jobs) - len(results), statuses=dict(Counter(r['status'] for r in results)),
                   policy_calls=sum(r['calls'] for r in results), network_calls=0,
                   training_rows=0, formal_export_enabled=False, automatic_negative_labels=0,
                   execution_opt_in=args.allow_execution, tested_during_development=False)
    summary.update(runtime_class='SearchRunner/Workspace', spec_level=args.spec_level,
                   retrieval_top_k=config['search'].get('retrieval_top_k', 5),
                   best_of_n=config['search']['candidates_per_state'], selection_gap=None)
    directory = args.root / 'workspace-batch-reports'
    directory.mkdir(exist_ok=True)
    path = directory / (digest(args.run_id) + '.json')
    temporary = path.with_suffix('.tmp')
    temporary.write_text(canonical(summary) + '\n')
    temporary.replace(path)
    print(canonical(summary))
    return 0 if len(results) == len(jobs) and all(r['status'] == 'PASS' for r in results) else 2


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("workspace_batch")
