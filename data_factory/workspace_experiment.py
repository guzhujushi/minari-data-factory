"""Canonical incremental experiment entry: Workspace/SearchRunner only.

No teacher/network CLI is exposed. An authorized caller may inject a policy via
build_runner; the CLI delegates to the offline manifest/resume implementation.
"""
from .runner_v012 import SearchRunner
from .workspace_v012 import QueryRegistry
from .adapters.execution_v012 import PureExecution, D2QuerySource
from .adapters.d2 import D2Runner


def build_runner(store, job, policy, *, limits=None, run_id='workspace',
                 allow_execution=False, spec_level=0):
    sources = dict(job.get('trusted_sources', {}))
    for key, adapter in job.get('source_adapters', {}).items():
        if adapter['kind'] != 'd2-policy' or key in sources:
            raise ValueError('unknown/conflicting registered source adapter')
        kwargs = {'source_root': adapter['source_root']} if 'source_root' in adapter else {}
        sources[key] = D2QuerySource(D2Runner(store, **kwargs))
    cases = dict(job.get('oracle_cases', {}))
    from .adapters.execution_v012 import d1_cases, d2_cases
    source = job.get('case_source')
    if source:
        if source not in {'d1', 'd2'}:
            raise ValueError('unknown independent case source')
        target = job['task']['target']
        suite = (d1_cases if source == 'd1' else d2_cases)(job['task'].get('obligations', ['root']))
        suite.update({key: value for key, value in cases.get(target, {}).items() if key in {'fact_values', 'fact_revisions'}})
        cases[target] = suite
    executor = PureExecution(store, job.get('trusted_contracts', {}), cases, allow_execution=allow_execution)
    queries = QueryRegistry(sources, job.get('source_aliases', {}))
    return SearchRunner(store, job['task'], job['base_revision'], policy, executor=executor,
                        queries=queries, slicing=job.get('slicing'), config=limits,
                        run_id=run_id, spec_level=spec_level)


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("workspace_experiment", argv)
    from .workspace_batch import main as batch_main
    return batch_main(argv)


if __name__ == '__main__':
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("workspace_experiment")
