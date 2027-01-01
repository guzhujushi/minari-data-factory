"""Compatibility-filtered proposals and evidence-rich retrieval projections.

Retrieval results are observations only: they never authorize binding,
installation or execution.  The trusted runtime must revalidate a selected
candidate against the operator contract.
"""
import copy
from collections.abc import Mapping

from behavior_proto.profile import compatible

from .common.schema import canonical, digest
from .retriever import BM25Retriever, DEFAULT_QUERY_EXPANSIONS, document_tokens, tokenize


PROJECTION_SCHEMA = 'primitive_projection_v1'
PROJECTION_EVIDENCE_SCHEMA = 'primitive_projection_evidence_v1'
DEFAULT_PROJECTION_TOP_K = 10
DEFAULT_PROJECTION_MAX_CHARS = 32000
MAX_QUERY_CHARS = 6000
MAX_DESCRIPTION_CHARS = 400
GENERIC_QUERY_TERMS = frozenset({
    'implement', 'implementation', 'function', 'task', 'write', 'create', 'make',
    'using', 'with', 'from', 'into', 'return', 'returns', 'result', 'input',
    'output', 'value', 'values', 'data', 'code', 'python', 'the', 'and', 'for',
    'this', 'that', 'a', 'an', 'to', 'of', 'in', 'on', 'by', 'is', 'be',
    '实现', '函数', '任务', '输入', '输出', '返回', '代码', '使用',
})


class CompatibleRetriever:
    name = 'workspace-compatible-bm25'

    def __init__(self, executor, *, top_k=5, min_score=0.0):
        if type(top_k) is not int or top_k <= 0 or min_score < 0:
            raise ValueError('invalid retrieval bounds')
        self.executor, self.top_k, self.min_score = executor, top_k, min_score
        self.lexical = BM25Retriever(executor.catalog)

    def for_node(self, node, description):
        accepted, rejected = [], []
        # Filter before top-k: an incompatible high rank cannot hide lower matches.
        for row in self.lexical.retrieve(description, limit=None):
            check = self.executor.bind(node, row['id'])
            if check['status'] != 'PASS' or row['score'] <= self.min_score:
                rejected.append({'id': row['id'], 'status': check['status'], 'reason': check['reason']})
            else:
                accepted.append(dict(row, lifecycle='Retrieved', compatibility='PASS',
                                     compatibility_scope='operator-approved-component-only'))
        selected = accepted[:self.top_k]
        return selected, dict(retrieval_top_k=self.top_k, eligible=len(accepted),
                              returned=len(selected), abstained=not selected,
                              reason='no compatible supported match' if not selected else 'component proposals only',
                              rejected=rejected, best_of_n=None)


def _bounded_text(value, limit):
    text = '' if value is None else str(value)
    return text[:limit], len(text) > limit


def _string_list(value, limit=64):
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value if isinstance(item, str)][:limit]


def _collect_query_text(value, parts):
    if isinstance(value, Mapping):
        for item in value.values():
            _collect_query_text(item, parts)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_query_text(item, parts)
    elif isinstance(value, str) and value.strip():
        parts.append(value.strip())
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        parts.append(str(value))


def _symbol_search_text(symbol):
    return symbol.replace('fn:', ' ').replace('/sym:', ' ')


def permission_flags(candidate_class):
    """Return explicit, mutually exclusive plan/binding permission flags.

    Retrieval itself never grants plan or binding authorization.  Formal
    candidates differ from reference-only candidates; an operator-authorized
    projection may later mark a formal candidate as plan-reference-allowed.
    """
    formal = candidate_class == 'formal_candidate'
    return {
        'formal_candidate': formal,
        'reference_only': not formal,
        'plan_reference_allowed': False,
        'binding_authorized': False,
        'executable': False,
        'mutually_exclusive': True,
    }


def build_retrieval_query(*, task=None, l1=None, sub_behaviors=(), environment=None,
                          symbols=None, explicit_query=None, policy='legacy'):
    """Build one bounded retrieval query from visible upstream structure."""
    if policy not in ('legacy', 'core_v1'):
        raise ValueError('unknown retrieval query policy')
    segments = []

    def add(kind, value, limit=1500):
        parts = []
        _collect_query_text(value, parts)
        if not parts:
            return
        text = ' '.join(parts)
        clipped = text[:limit]
        segments.append(dict(kind=kind, text=clipped, original_length=len(text),
                             truncated=len(text) > limit))

    if policy == 'core_v1':
        # Only public task text and clauses with an explicit verification marker
        # can introduce core words.  Feedback and symbol dumps are never inputs.
        if isinstance(task, str):
            add('task:description', task, 1600)
        elif isinstance(task, Mapping):
            for field in ('core_behavior', 'description', 'task'):
                if isinstance(task.get(field), str):
                    add('task:' + field, task[field], 1600)
            for api in task.get('related_apis', ()):
                if isinstance(api, str):
                    add('task:related_api', api, 400)
        if isinstance(l1, Mapping) and l1.get('verified') is True:
            contract = l1.get('contract')
            if isinstance(contract, Mapping):
                for field in ('requires', 'ensures', 'effects'):
                    for clause in contract.get(field, ()):
                        if isinstance(clause, Mapping) and clause.get('verified') is True:
                            add('l1:contract.' + field, clause.get('text'), 800)
        source_text = ' '.join(s['text'] for s in segments)
        # CJK bigrams from ordinary prose include many accidental cross-word
        # pairs.  Keep only known bilingual retrieval phrases; Latin tokens
        # retain the existing core_v1 generic-word filter.
        core_terms = sorted(
            {term for term in tokenize(source_text)
             if term.isascii() and term not in GENERIC_QUERY_TERMS}
            | {phrase for phrase in DEFAULT_QUERY_EXPANSIONS
               if phrase in source_text and phrase not in GENERIC_QUERY_TERMS})
        segments = [dict(kind='core_terms', text=' '.join(core_terms),
                         original_length=len(' '.join(core_terms)), truncated=False)] if core_terms else []
    elif explicit_query is not None:
        add('explicit_query', explicit_query, MAX_QUERY_CHARS)
    if policy == 'legacy' and isinstance(task, Mapping):
        for field in ('task', 'description', 'function', 'constraints', 'output_type'):
            if field in task:
                add('task:' + field, task[field], 1600)
        if symbols is None:
            symbols = task.get('symbols')
    elif policy == 'legacy' and isinstance(task, str):
        add('task:description', task, 1600)
    if policy == 'legacy' and isinstance(l1, Mapping):
        goal = l1.get('goal')
        contract = l1.get('contract')
        if isinstance(goal, Mapping):
            add('l1:goal.statement', goal.get('statement'), 1200)
            add('l1:goal.obligations', goal.get('obligations'), 1200)
        if isinstance(contract, Mapping):
            for field in ('requires', 'ensures', 'effects'):
                add('l1:contract.' + field, contract.get(field), 800)
    if policy == 'legacy' and environment is not None:
        add('environment', environment, 1000)
    normalized_sub = []
    for index, item in enumerate(sub_behaviors or ()) if policy == 'legacy' else ():
        if isinstance(item, str):
            row = dict(id='sub:' + str(index + 1), description=item)
        elif isinstance(item, Mapping):
            row = dict(item)
            row.setdefault('id', 'sub:' + str(index + 1))
        else:
            raise TypeError('sub-behavior must be a mapping or string')
        text = row.get('description') or row.get('query') or row.get('task')
        add('sub_behavior:' + str(row['id']), text, 1000)
        normalized_sub.append(row)
    if policy == 'legacy' and symbols:
        names = []
        for symbol in symbols:
            if isinstance(symbol, str) and symbol.strip():
                names.append(_symbol_search_text(symbol).strip())
        if names:
            add('symbols', ' '.join(names), 1000)

    # Preserve order while removing exact duplicate segments from overlapping
    # inputs (for example, a task description also repeated in constraints).
    seen = set()
    unique = []
    for segment in segments:
        key = (segment['kind'], segment['text'])
        if key in seen:
            continue
        seen.add(key)
        unique.append(segment)
    combined = ''
    used = []
    total = 0
    for segment in unique:
        chunk = segment['text']
        if not chunk:
            continue
        separator = ' ' if combined else ''
        remaining = MAX_QUERY_CHARS - total
        if remaining <= 0:
            used.append(dict(kind=segment['kind'], length=0, original_length=segment['original_length'],
                             truncated=True))
            continue
        clipped = chunk[:remaining]
        combined += separator + clipped
        total = len(combined)
        used.append(dict(kind=segment['kind'], length=len(clipped),
                         original_length=segment['original_length'],
                         truncated=segment['truncated'] or len(clipped) < len(chunk)))
    query = combined.strip()
    return query, dict(policy=policy, core_terms=core_terms if policy == 'core_v1' else [],
                       segments=used, length=len(query),
                       truncated=total >= MAX_QUERY_CHARS and any(s['truncated'] for s in used))


def _bind_reason_code(status, reason):
    lowered = (reason or '').casefold()
    if 'stale' in lowered:
        return 'STALE_SNAPSHOT'
    if 'contract/exact domain is unavailable' in lowered:
        return 'CONTRACT_UNAVAILABLE'
    if 'no operator evidence' in lowered:
        return 'NOT_ALLOWED_BY_OPERATOR'
    if 'no registered executable seed provider' in lowered:
        return 'NO_REGISTERED_PROVIDER'
    if 'effects or preconditions unresolved' in lowered:
        return 'EFFECTS_OR_PRECONDITIONS_UNRESOLVED'
    if 'output contract differs' in lowered:
        return 'OUTPUT_CONTRACT_MISMATCH'
    if 'provider is not a local registered seed' in lowered:
        return 'PROVIDER_NOT_AUTHORIZED'
    if status == 'PASS':
        return 'COMPATIBLE'
    if status == 'FAIL':
        return 'INCOMPATIBLE'
    return 'UNKNOWN'


def _compat_entry(scope, check, *, contract_available, authority=None):
    status = str((check or {}).get('status') or 'UNKNOWN').upper()
    if status not in {'PASS', 'FAIL', 'UNKNOWN'}:
        status = 'UNKNOWN'
    reason = _bounded_text((check or {}).get('reason') or '', 240)[0]
    reason_code = _bind_reason_code(status, reason)
    if status == 'UNKNOWN' and reason_code == 'CONTRACT_UNAVAILABLE':
        authority = 'none'
    elif authority is None:
        authority = 'executor_contract' if contract_available else (
            'executor_bind' if status == 'PASS' else 'none')
    return dict(scope=scope, status=status, reason_code=reason_code, reason=reason,
                contract_available=bool(contract_available), authority=authority,
                binding_authorized=False, executable=False)


def _static_type_check(row, behavior):
    required_inputs = behavior.get('inputs')
    required_output = behavior.get('output')
    if not isinstance(required_inputs, list) or not isinstance(required_output, Mapping):
        return None
    actual_inputs = row.get('inputs') if isinstance(row.get('inputs'), list) else []
    if len(actual_inputs) != len(required_inputs):
        return dict(status='FAIL', reason='input arity differs from declared sub-behavior contract',
                    reason_code='INPUT_ARITY_MISMATCH')
    statuses = []
    for actual, required in zip(actual_inputs, required_inputs):
        if not isinstance(required, Mapping) or not isinstance(actual, Mapping):
            statuses.append('UNKNOWN')
        else:
            statuses.append(compatible(actual, required))
    actual_output = row.get('output')
    if not isinstance(actual_output, Mapping):
        statuses.append('UNKNOWN')
    else:
        statuses.append(compatible(actual_output, required_output))
    if 'FAIL' in statuses:
        return dict(status='FAIL', reason='static input/output types differ from declared sub-behavior contract',
                    reason_code='TYPE_CONTRACT_MISMATCH')
    if 'UNKNOWN' in statuses:
        return dict(status='UNKNOWN', reason='static type compatibility is unknown',
                    reason_code='TYPE_COMPATIBILITY_UNKNOWN')
    return dict(status='PASS', reason='static input/output types match declared sub-behavior contract',
                reason_code='STATIC_TYPE_MATCH')


class PrimitiveCandidateProjector:
    """Project evidence-rich Top-N Primitive candidates without granting binding.

    ``CompatibleRetriever`` remains the lexical+compatibility owner; this class
    adds whole-task/sub-behavior scope separation, bilingual query evidence,
    version-drift checks, candidate-class separation and context budgeting.
    """

    name = 'primitive-candidate-projector'

    def __init__(self, executor, *, top_k=DEFAULT_PROJECTION_TOP_K,
                 max_chars=DEFAULT_PROJECTION_MAX_CHARS, min_score=0.0,
                 allowed_effects=(), query_expansions=None):
        if type(top_k) is not int or not 0 < top_k <= 64:
            raise ValueError('top_k must be an integer between 1 and 64')
        if type(max_chars) is not int or max_chars < 1024:
            raise ValueError('max_chars must be an integer >= 1024')
        if isinstance(min_score, bool) or not isinstance(min_score, (int, float)) or min_score < 0:
            raise ValueError('min_score must be nonnegative')
        if not isinstance(getattr(executor, 'catalog', None), Mapping):
            raise TypeError('executor.catalog must be a mapping')
        self.executor = executor
        self.top_k = top_k
        self.max_chars = max_chars
        self.min_score = float(min_score)
        if isinstance(allowed_effects, str):
            allowed_effects = (allowed_effects,)
        if not isinstance(allowed_effects, (list, tuple, set, frozenset)):
            raise TypeError('allowed_effects must be a string or a collection of strings')
        self.allowed_effects = set(_string_list(list(allowed_effects)))
        self.compatible = CompatibleRetriever(executor, top_k=top_k, min_score=min_score)
        if query_expansions is not None:
            self.compatible.lexical = BM25Retriever(executor.catalog,
                                                    query_expansions=query_expansions)

    def _catalog_digests(self):
        catalog = self.executor.catalog
        providers = getattr(self.executor, 'providers', {})
        if not isinstance(providers, Mapping):
            providers = {}
        snapshot = getattr(self.executor, 'snapshot', None)
        snapshot_digest = digest(snapshot) if isinstance(snapshot, Mapping) else None
        return (digest(catalog), len(catalog), digest(providers), len(providers),
                snapshot_digest)

    def _contract_available(self, node):
        contracts = getattr(self.executor, 'contracts', None)
        if not isinstance(contracts, Mapping):
            return False
        contract = contracts.get(node)
        if not isinstance(contract, Mapping):
            return False
        if 'exact_domain' in contract and contract.get('exact_domain') is not True:
            return False
        return True

    def _candidate_compatibility(self, *, task_node, row, sub_behaviors, allowed_effects):
        whole_available = self._contract_available(task_node)
        whole_check = self.executor.bind(task_node, row['id'])
        if not isinstance(whole_check, Mapping):
            whole_check = dict(status='UNKNOWN', reason='executor returned no compatibility mapping')
        whole = _compat_entry('whole_task', whole_check,
                              contract_available=whole_available)

        sub_results = []
        doc_tokens = set(document_tokens(row))
        for behavior in sub_behaviors:
            behavior_id = str(behavior.get('id') or 'sub')
            query_text = behavior.get('description') or behavior.get('query') or behavior.get('task') or ''
            expanded, _ = self.compatible.lexical.expand(query_text) if query_text else ('', [])
            sub_tokens = set(tokenize(expanded)) if expanded else set()
            matched = sorted(sub_tokens.intersection(doc_tokens))[:32]
            node = behavior.get('node') or behavior.get('target')
            contract_available = self._contract_available(node) if isinstance(node, str) else False
            if contract_available:
                check = self.executor.bind(node, row['id'])
                entry = _compat_entry('sub_behavior', check,
                                      contract_available=True,
                                      authority='executor_contract')
                basis = 'executor_contract'
            else:
                static = _static_type_check(row, behavior)
                if static is not None:
                    status = static['status']
                    if status == 'PASS' and not set(_string_list(row.get('effects'))) <= allowed_effects:
                        status = 'FAIL'
                    entry = dict(scope='sub_behavior', status=status,
                                 reason_code=static['reason_code'], reason=static['reason'],
                                 contract_available=True, authority='declared_types',
                                 binding_authorized=False, executable=False)
                    basis = 'declared_types'
                else:
                    entry = dict(scope='sub_behavior', status='UNKNOWN',
                                 reason_code='CONTRACT_UNAVAILABLE',
                                 reason='no trusted sub-behavior contract is available',
                                 contract_available=False, authority='none',
                                 binding_authorized=False, executable=False)
                    basis = 'none'
            entry['behavior_id'] = behavior_id
            entry['matched_terms'] = matched
            entry['lexical_overlap'] = bool(matched)
            entry['compatibility_basis'] = basis
            # Keep contracted sub-behaviors and lexically related sub-behaviors;
            # omit unrelated prose to keep the projection compact.
            if contract_available or static_defined(behavior) or matched:
                sub_results.append(entry)
            if len(sub_results) >= 8:
                break
        return whole, sub_results

    def _candidate(self, *, row, rank, task_node, providers, sub_behaviors,
                   allowed_effects, expected_revisions, language, catalog_version, policy):
        identifier = row.get('id')
        provider = providers.get(identifier)
        if not isinstance(provider, Mapping):
            provider = None
        effects = _string_list(row.get('effects'))
        obligations = _string_list(row.get('obligations'))
        evidence_status = row.get('evidence_status') if isinstance(row.get('evidence_status'), str) else None

        hard_blockers = []
        if provider is None:
            hard_blockers.append(dict(code='NO_REGISTERED_PROVIDER',
                                      detail='catalog row has no registered provider'))
        unexpected_effects = sorted(set(effects) - allowed_effects)
        if unexpected_effects:
            hard_blockers.append(dict(code='EFFECT_NOT_ALLOWED',
                                      detail='declared effects are not allowed: ' + ', '.join(unexpected_effects)))

        expected_revision = None
        if isinstance(expected_revisions, Mapping) and identifier in expected_revisions:
            expected = expected_revisions[identifier]
            expected_revision = expected.get('revision') if isinstance(expected, Mapping) else expected
        revision_drift = expected_revision is not None and expected_revision != row.get('revision')

        whole, sub_results = self._candidate_compatibility(
            task_node=task_node, row=row, sub_behaviors=sub_behaviors,
            allowed_effects=allowed_effects)
        if any(entry['reason_code'] == 'STALE_SNAPSHOT' for entry in [whole] + sub_results):
            hard_blockers.append(dict(code='STALE_EXECUTOR_SNAPSHOT',
                                      detail='executor snapshot is stale for this candidate'))
        entries = [whole] + sub_results
        if hard_blockers:
            overall_status, overall_scope = 'FAIL', 'execution_gate'
        elif whole['status'] == 'PASS':
            overall_status, overall_scope = 'PASS', 'whole_task'
        elif any(entry['status'] == 'PASS' for entry in sub_results):
            overall_status, overall_scope = 'PASS', 'sub_behavior'
        elif any(entry['status'] == 'FAIL' for entry in entries):
            overall_status = 'FAIL'
            overall_scope = 'sub_behavior' if any(e['status'] == 'FAIL' for e in sub_results) else 'whole_task'
        else:
            overall_status, overall_scope = 'UNKNOWN', 'whole_task'

        trusted_pass = any(
            entry['status'] == 'PASS' and entry.get('authority') in {'executor_contract', 'executor_bind'}
            for entry in entries
        )
        formal = (trusted_pass and not hard_blockers and provider is not None
                  and evidence_status != 'UNTESTED' and not obligations)
        candidate_class = 'formal_candidate' if formal else 'reference_candidate'

        lifecycle = ('blocked' if hard_blockers else
                     'reference_only' if provider is None else
                     'registered_unverified' if evidence_status == 'UNTESTED' or obligations else
                     'registered_provider')
        contracts = row.get('contracts') if isinstance(row.get('contracts'), Mapping) else {}
        description, description_truncated = _bounded_text(row.get('description') or '', MAX_DESCRIPTION_CHARS)
        candidate = dict(
            id=identifier,
            rank=rank,
            retriever=self.compatible.name,
            score=float(row.get('score', 0.0)),
            matched_terms=_string_list(row.get('matched_terms'), 32),
            revision=row.get('revision'),
            description=description,
            description_truncated=description_truncated,
            inputs=copy.deepcopy(row.get('inputs') or []),
            output=copy.deepcopy(row.get('output') or {}),
            preconditions=_string_list(contracts.get('requires')),
            postconditions=_string_list(contracts.get('ensures')),
            contracts=copy.deepcopy(dict(contracts)),
            effects=effects,
            obligations=obligations,
            tags=_string_list(row.get('tags')),
            environment=dict(
                provider=(provider.get('id') if provider else None),
                implementation=(provider.get('implementation') if provider else None),
                python=(provider.get('python') if provider else None),
                dependencies=(_string_list(provider.get('dependencies')) if provider else []),
                runtime=('local_registered_provider' if provider else 'unavailable'),
                effects=effects,
                effects_allowed=not unexpected_effects,
                tags=_string_list(row.get('tags')),
            ),
            state=dict(
                lifecycle=lifecycle,
                declared=copy.deepcopy(row.get('state')) if isinstance(row.get('state'), Mapping) else None,
                evidence_status=evidence_status or ('catalog_provider' if provider else 'no_provider'),
                provider_present=provider is not None,
                effects_declared=bool(effects),
                hard_blocked=bool(hard_blockers),
            ),
            variant=dict(
                id=str(row.get('variant_id') or row.get('variant') or 'default'),
                semantic_revision=(provider.get('semantic_revision') if provider else row.get('semantic_revision')),
                provider_revision=(provider.get('revision') if provider else None),
            ),
            candidate_class=candidate_class,
            permission=dict(permission_flags(candidate_class),
                            plan_reference_allowed=(policy == 'core_v1' and formal)),
            binding_authorized=False,
            executable=False,
            runtime_revalidation_required=True,
            compatibility=dict(
                status=overall_status,
                scope=overall_scope,
                whole_task=whole,
                sub_behaviors=sub_results,
                hard_blockers=hard_blockers,
            ),
        )
        if policy == 'core_v1':
            candidate['cache_identity'] = digest(dict(
                language=language, catalog_version=catalog_version,
                family=row.get('family_id'), state=row.get('state'),
                signature=dict(inputs=row.get('inputs'), output=row.get('output'),
                               contracts=row.get('contracts')),
                environment_digest=digest(provider) if provider else None))
        return candidate, hard_blockers, revision_drift

    def _project(self, *, included, omitted_top_n, omitted_context, task_node, query_evidence,
                 catalog_digest, catalog_count, provider_digest, provider_count,
                 expected_catalog_digest, expected_provider_digest, snapshot_digest,
                 raw_ranked, filtered, retained_count, drift_reasons, base_abstain, policy):
        formal = [row for row in included if row['candidate_class'] == 'formal_candidate']
        reference = [row for row in included if row['candidate_class'] == 'reference_candidate']
        injected_ids = [row['id'] for row in included]
        omitted_ids = [row['id'] for row in omitted_context] + [row['id'] for row in omitted_top_n]
        omitted_count = len(omitted_ids)
        truncated = bool(omitted_count)
        truncation_reason = ('context_budget' if omitted_context else
                             'top_n' if omitted_top_n else None)
        abstained = not included
        if abstained:
            if drift_reasons:
                abstain_reason_code = drift_reasons[0]
                abstain_reason = 'catalog/provider snapshot differs from the expected digest'
            elif base_abstain:
                abstain_reason_code, abstain_reason = base_abstain
            elif not retained_count:
                abstain_reason_code, abstain_reason = 'ALL_CANDIDATES_FILTERED', 'all lexical matches were filtered'
            else:
                abstain_reason_code, abstain_reason = 'CONTEXT_BUDGET_EXHAUSTED', 'no candidate fits the projection budget'
        else:
            abstain_reason_code = abstain_reason = None
        evidence = dict(
            schema=PROJECTION_EVIDENCE_SCHEMA,
            retriever=self.compatible.name,
            top_n=self.top_k,
            max_chars=self.max_chars,
            min_score=self.min_score,
            query=query_evidence,
            catalog=dict(digest=catalog_digest, count=catalog_count,
                         expected_digest=expected_catalog_digest,
                         snapshot_matches_expected=(None if expected_catalog_digest is None
                                                    else catalog_digest == expected_catalog_digest)),
            providers=dict(digest=provider_digest, count=provider_count,
                           expected_digest=expected_provider_digest,
                           snapshot_matches_expected=(None if expected_provider_digest is None
                                                      else provider_digest == expected_provider_digest)),
            executor=dict(snapshot_digest=snapshot_digest),
            ranking=dict(lexical_matches=len(raw_ranked),
                         ranked_ids=[row['id'] for row in raw_ranked][:64],
                         filtered=filtered[:64],
                         kept_count=retained_count),
            injection=dict(requested_top_n=self.top_k, injected_ids=injected_ids,
                           formal_ids=[row['id'] for row in formal],
                           reference_ids=[row['id'] for row in reference],
                           suggestions=0, returned_count=len(included),
                           truncated=truncated, truncation_reason=truncation_reason,
                           top_n_omitted_count=len(omitted_top_n),
                           context_omitted_count=len(omitted_context),
                           omitted_count=omitted_count, omitted_ids=omitted_ids[:64],
                           abstained=abstained, abstain_reason_code=abstain_reason_code,
                           abstain_reason=abstain_reason),
            binding_authorized=False,
            execution_eligible=False,
            training_eligible=False,
            score_is_evidence=False,
        )
        if policy == 'core_v1':
            evidence['query'].update(policy=policy, core_terms=query_evidence['core_terms'])
            evidence['ranking'].update(
                raw_count=len(raw_ranked),
                filtered_reasons={reason: sum(reason in row['reasons'] for row in filtered)
                                  for reason in sorted({reason for row in filtered
                                                        for reason in row['reasons']})})
            evidence['injection'].update(reference_count=len(reference),
                                         plan_ref_count=len(formal))
        return dict(schema=PROJECTION_SCHEMA, formal_candidates=copy.deepcopy(formal),
                    reference_candidates=copy.deepcopy(reference), suggestions=[],
                    evidence=evidence)

    def project(self, *, task_node='task', task=None, l1=None, sub_behaviors=(),
                environment=None, symbols=None, query=None, expected_revisions=None,
                expected_catalog_digest=None, expected_provider_digest=None,
                policy='legacy', language=None, catalog_version=None,
                expected_language=None, audit=None):
        """Return a bounded primitive_projection object; no binding is performed."""
        query_text, query_meta = build_retrieval_query(
            task=task, l1=l1, sub_behaviors=sub_behaviors, environment=environment,
            symbols=symbols, explicit_query=query, policy=policy)
        expanded_query, expansions = self.compatible.lexical.expand(query_text)
        query_evidence = dict(
            text=query_text, digest=digest(query_text), length=len(query_text),
            truncated=query_meta['truncated'], expanded_digest=digest(expanded_query),
            expansions=expansions, sources=query_meta['segments'])
        if policy == 'core_v1':
            query_evidence.update(policy=policy, core_terms=query_meta['core_terms'])

        catalog_digest, catalog_count, provider_digest, provider_count, snapshot_digest = self._catalog_digests()
        drift_reasons = []
        if expected_catalog_digest is not None and catalog_digest != expected_catalog_digest:
            drift_reasons.append('CATALOG_SNAPSHOT_DRIFT')
        if expected_provider_digest is not None and provider_digest != expected_provider_digest:
            drift_reasons.append('PROVIDER_SNAPSHOT_DRIFT')
        if expected_language is not None and language != expected_language:
            drift_reasons.append('LANGUAGE_DRIFT')

        recalled = self.compatible.lexical.retrieve(expanded_query, limit=None) if query_text else []
        raw_ranked = [row for row in recalled if row.get('score', 0.0) > self.min_score]
        audited = {}
        base_abstain = None
        if not catalog_count:
            base_abstain = ('EMPTY_CATALOG', 'visible catalog has no entries')
        elif not raw_ranked:
            base_abstain = ('NO_LEXICAL_MATCH', 'no catalog entry matched the retrieval query')

        normalized_sub = []
        for index, item in enumerate(sub_behaviors or ()):
            if isinstance(item, str):
                normalized_sub.append(dict(id='sub:' + str(index + 1), description=item))
            elif isinstance(item, Mapping):
                row = dict(item)
                row.setdefault('id', 'sub:' + str(index + 1))
                normalized_sub.append(row)
            else:
                raise TypeError('sub-behavior must be a mapping or string')

        providers = getattr(self.executor, 'providers', {})
        if not isinstance(providers, Mapping):
            providers = {}
        filtered, retained = [], []
        core_expanded = self.compatible.lexical.expand(' '.join(query_meta['core_terms']))[0]
        allowed_core = set(tokenize(core_expanded)) - GENERIC_QUERY_TERMS
        for rank, row in enumerate(raw_ranked, 1):
            if policy == 'core_v1' and not (set(row.get('matched_terms', ())) & allowed_core):
                audited[row['id']] = dict(disposition='filtered', reasons=['NO_CORE_TERM_MATCH'])
                filtered.append(dict(id=row['id'], rank=rank, revision=row.get('revision'),
                                     reasons=['NO_CORE_TERM_MATCH']))
                continue
            candidate, hard_blockers, revision_drift = self._candidate(
                row=row, rank=rank, task_node=task_node, providers=providers,
                sub_behaviors=normalized_sub, allowed_effects=self.allowed_effects,
                expected_revisions=expected_revisions, language=language,
                catalog_version=catalog_version or catalog_digest, policy=policy)
            reasons = list(drift_reasons)
            if revision_drift:
                reasons.append('REVISION_DRIFT')
            reasons.extend(blocker['code'] for blocker in hard_blockers)
            if audit is not None and candidate['compatibility']['status'] == 'FAIL' and not reasons:
                reasons.append('INCOMPATIBLE_CONTRACT')
            audited[row['id']] = dict(candidate=candidate)
            if reasons:
                audited[row['id']].update(disposition='filtered', reasons=sorted(set(reasons)))
                filtered.append(dict(id=row['id'], rank=rank, revision=row.get('revision'),
                                     reasons=sorted(set(reasons))))
            else:
                retained.append(candidate)

        selected = retained[:self.top_k]
        omitted_top_n = retained[self.top_k:]
        evidence_context = dict(task_node=task_node, query_evidence=query_evidence,
                                catalog_digest=catalog_digest, catalog_count=catalog_count,
                                provider_digest=provider_digest, provider_count=provider_count,
                                expected_catalog_digest=expected_catalog_digest,
                                expected_provider_digest=expected_provider_digest,
                                snapshot_digest=snapshot_digest, raw_ranked=raw_ranked,
                                filtered=filtered, retained_count=len(retained),
                                drift_reasons=drift_reasons, base_abstain=base_abstain,
                                policy=policy)

        included = list(selected)
        omitted_context = []
        projection = self._project(included=included, omitted_top_n=omitted_top_n,
                                   omitted_context=omitted_context, **evidence_context)
        if len(canonical(projection).encode('utf-8')) > self.max_chars:
            while included:
                omitted_context.insert(0, included.pop())
                projection = self._project(included=included, omitted_top_n=omitted_top_n,
                                           omitted_context=omitted_context, **evidence_context)
                if len(canonical(projection).encode('utf-8')) <= self.max_chars:
                    break
            if len(canonical(projection).encode('utf-8')) > self.max_chars:
                raise ValueError('max_chars is too small for primitive projection evidence')
        if audit is not None:
            for disposition, rows in (
                ('displayed', included), ('top_n', omitted_top_n),
                ('context_budget', omitted_context),
            ):
                for row in rows:
                    audited[row['id']]['disposition'] = disposition
            audit.update(
                query=projection['evidence']['query'],
                recall_count=len(recalled),
                candidates=[
                    dict(id=row['id'], score=row['score'], rank=rank, **audited.get(
                        row['id'], dict(disposition='filtered', reasons=['SCORE_FLOOR'])))
                    for rank, row in enumerate(recalled, 1)
                ],
                projection_evidence=projection['evidence'],
            )
        return projection


def static_defined(behavior):
    """Return True when a sub-behavior declares explicit static input/output types."""
    return (isinstance(behavior, Mapping) and isinstance(behavior.get('inputs'), list)
            and isinstance(behavior.get('output'), Mapping))


__all__ = [
    'CompatibleRetriever',
    'DEFAULT_PROJECTION_MAX_CHARS',
    'DEFAULT_PROJECTION_TOP_K',
    'PROJECTION_EVIDENCE_SCHEMA',
    'PROJECTION_SCHEMA',
    'PrimitiveCandidateProjector',
    'build_retrieval_query',
    'static_defined',
]
