"""Behavior-family / variant sidecar for Primitive candidates.

The frozen Primitive wire schema and catalog are not changed.  A closed
sidecar record captures family/variant relationships, semantic/environment/
implementation differences, parent Primitive provenance and review status.

Similarity is discovery evidence only: it never hard-rejects a candidate,
never proves equivalence, and never merges, binds, installs or promotes a
Primitive.  The existing exclusion/contamination gates remain authoritative.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping

from jsonschema import Draft202012Validator

from .common.schema import canonical, digest, validate
from .common.storage import safe
from .primitive_ingest import ingest
from .teacher_tools import public

SIDECAR_SCHEMA = 'primitive_family_sidecar_v1'
LINK_KIND = 'primitive-family-sidecar-link'
RELATION_KINDS = (
    'duplicate',
    'implementation_variant',
    'semantic_variant',
    'environment_variant',
    'fim_adaptation',
    'ungrouped',
)
RELATION_REVIEW_STATUSES = ('UNGROUPED', 'PENDING_REVIEW', 'REVIEWED', 'REJECTED')
DERIVATION_KINDS = ('fim', 'manual', 'mined', 'teacher')
MAX_TEXT = 4000


class SidecarError(ValueError):
    """Structural or relational inconsistency in a family/variant sidecar."""

    def __init__(self, reason, *, code='PRIMITIVE_SIDECAR_INVALID', **details):
        self.code = code
        self.details = dict(details, code=code)
        super().__init__(reason)


def _obj(properties, required=None):
    return dict(type='object', additionalProperties=False, properties=properties,
                required=list(properties) if required is None else list(required))


def _arr(items, limit=64):
    return dict(type='array', items=items, maxItems=limit)


def _nullable_schema(value):
    return {'anyOf': [copy.deepcopy(value), {'type': 'null'}]}


def _text(min_length=0):
    return {'type': 'string', 'minLength': min_length, 'maxLength': MAX_TEXT}


def _identifier():
    return {'type': 'string', 'minLength': 1, 'maxLength': 256}


def _revision():
    return {'oneOf': [
        {'type': 'integer', 'minimum': 0},
        {'type': 'string', 'minLength': 1, 'maxLength': 64},
    ]}


def _source_ref():
    return {'anyOf': [
        {'type': 'string', 'minLength': 1, 'maxLength': 1024},
        {'type': 'object', 'additionalProperties': True, 'maxProperties': 16},
    ]}


def _derivation_schema():
    return _obj({
        'kind': {'enum': list(DERIVATION_KINDS)},
        'parent_primitive_id': _identifier(),
        'parent_revision': _revision(),
        'changed_region': _text(1),
        'diff': _text(1),
        'patch_digest': {'type': 'string', 'pattern': '^[a-f0-9]{64}$'},
        'applicability': _text(1),
        'test_refs': _arr(_source_ref(), 32),
        'source_refs': _arr(_source_ref(), 64),
    }, ['kind'])


def sidecar_schema():
    """Return the closed JSON Schema for ``primitive_family_sidecar_v1``."""
    hash_text = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    return dict(
        _obj({
            'schema_version': {'const': SIDECAR_SCHEMA},
            'primitive_id': _identifier(),
            'revision': _revision(),
            'family_id': _nullable_schema(_identifier()),
            'variant_id': _identifier(),
            'parent_primitive_id': _nullable_schema(_identifier()),
            'parent_revision': _nullable_schema(_revision()),
            'semantic_difference': _text(0),
            'environment_difference': _text(0),
            'implementation_difference': _text(0),
            'source_refs': _arr(_source_ref(), 64),
            'relation': {'enum': list(RELATION_KINDS)},
            'relation_review_status': {'enum': list(RELATION_REVIEW_STATUSES)},
            'contract_digest': _nullable_schema(hash_text),
            'implementation_digest': _nullable_schema(hash_text),
            'environment_digest': _nullable_schema(hash_text),
            'derivation': _nullable_schema(_derivation_schema()),
            'notes': _text(0),
            'training_eligible': {'const': False},
            'available_for_bind': {'const': False},
            'approval': {'const': 'pending'},
        }, [
            'schema_version', 'primitive_id', 'revision', 'family_id', 'variant_id',
            'parent_primitive_id', 'parent_revision', 'semantic_difference',
            'environment_difference', 'implementation_difference', 'source_refs',
            'relation', 'relation_review_status', 'training_eligible',
            'available_for_bind',
        ]),
        **{'$schema': 'https://json-schema.org/draft/2020-12/schema'},
    )


def _semantic_record(record):
    if not isinstance(record, Mapping):
        raise TypeError('candidate record must be a mapping')
    semantic = record.get('semantic_record')
    return semantic if isinstance(semantic, Mapping) else record


def _record_id(record):
    if isinstance(record, Mapping):
        semantic = record.get('semantic_record')
        for key in ('id', 'primitive_id', 'name', 'candidate_ref'):
            value = record.get(key)
            if isinstance(value, str) and value:
                return value
        if isinstance(semantic, Mapping):
            for key in ('id', 'name', 'candidate_ref'):
                value = semantic.get(key)
                if isinstance(value, str) and value:
                    return value
    raise ValueError('candidate record has no usable identity')


def _record_revision(record):
    if isinstance(record, Mapping):
        if record.get('revision') is not None:
            return copy.deepcopy(record['revision'])
        semantic = record.get('semantic_record')
        if isinstance(semantic, Mapping) and semantic.get('revision') is not None:
            return copy.deepcopy(semantic['revision'])
    return 0


def contract_identity(record):
    """Normalize the semantic contract/state for deterministic comparison."""
    semantic = _semantic_record(record)
    contracts = semantic.get('contracts') if isinstance(semantic.get('contracts'), Mapping) else {}
    state = semantic.get('state') if isinstance(semantic.get('state'), Mapping) else None
    return {
        'inputs': copy.deepcopy(semantic.get('inputs') or []),
        'output': copy.deepcopy(semantic.get('output') or {}),
        'requires': list(contracts.get('requires') or semantic.get('requires') or []),
        'ensures': list(contracts.get('ensures') or semantic.get('ensures') or []),
        'effects': list(semantic.get('effects') or contracts.get('effects') or []),
        'errors': list(semantic.get('errors') or []),
        'state': copy.deepcopy(state),
    }


def _has_contract_identity(record):
    semantic = _semantic_record(record)
    return any(key in semantic for key in
               ('inputs', 'output', 'contracts', 'requires', 'ensures', 'effects', 'state'))


def implementation_identity(record):
    if not isinstance(record, Mapping):
        return None
    for key in ('implementation', 'provider_proposal', 'provider', 'provenance'):
        value = record.get(key)
        if value is not None:
            return copy.deepcopy(value)
    return None


def environment_identity(record):
    if not isinstance(record, Mapping):
        return None
    if record.get('environment') is not None:
        return copy.deepcopy(record['environment'])
    provider = record.get('provider')
    if isinstance(provider, Mapping):
        env = {key: copy.deepcopy(provider[key])
               for key in ('python', 'implementation', 'dependencies', 'runtime')
               if key in provider}
        if env:
            return env
    return None


def contract_digest(record):
    return digest(contract_identity(record))


def _digest_or_none(value):
    return digest(value) if value is not None else None


def implementation_digest(record):
    return _digest_or_none(implementation_identity(record))


def environment_digest(record):
    return _digest_or_none(environment_identity(record))


def validate_sidecar(record):
    """Validate a closed sidecar and its relational consistency."""
    public(record)
    if not isinstance(record, Mapping):
        raise SidecarError('sidecar must be an object')
    errors = sorted(Draft202012Validator(sidecar_schema()).iter_errors(record),
                    key=lambda error: (str(error.path), error.message))
    if errors:
        first = errors[0]
        raise SidecarError(
            f'{SIDECAR_SCHEMA}: {first.json_path}: {first.message}',
            code='PRIMITIVE_SIDECAR_SCHEMA', field=first.json_path,
            constraint=first.validator, expected=first.validator_value,
            actual=first.instance)
    safe(record)
    if record['training_eligible'] is not False:
        raise SidecarError('sidecar training_eligible must remain False')
    if record['available_for_bind'] is not False:
        raise SidecarError('sidecar available_for_bind must remain False')
    relation = record['relation']
    status = record['relation_review_status']
    family = record['family_id']
    if relation == 'ungrouped':
        if family is None and status != 'UNGROUPED':
            raise SidecarError('ungrouped candidate without a family must have UNGROUPED review status',
                               code='PRIMITIVE_SIDECAR_STATUS')
        if family is not None and status == 'UNGROUPED':
            raise SidecarError('declared family with no compared relation must stay PENDING_REVIEW',
                               code='PRIMITIVE_SIDECAR_STATUS')
    else:
        if not family:
            raise SidecarError('a known relation requires a nonnull family_id',
                               code='PRIMITIVE_SIDECAR_FAMILY')
        if status == 'UNGROUPED':
            raise SidecarError('a known relation cannot be marked UNGROUPED',
                               code='PRIMITIVE_SIDECAR_STATUS')
    if relation == 'semantic_variant' and not record['semantic_difference'].strip():
        raise SidecarError('semantic_variant requires a nonempty semantic_difference',
                           code='PRIMITIVE_SIDECAR_SEMANTIC_DIFFERENCE')
    if relation == 'environment_variant' and not record['environment_difference'].strip():
        raise SidecarError('environment_variant requires a nonempty environment_difference',
                           code='PRIMITIVE_SIDECAR_ENVIRONMENT_DIFFERENCE')
    if relation == 'implementation_variant' and not record['implementation_difference'].strip():
        raise SidecarError('implementation_variant requires a nonempty implementation_difference',
                           code='PRIMITIVE_SIDECAR_IMPLEMENTATION_DIFFERENCE')
    derivation = record.get('derivation')
    if derivation is not None and derivation.get('kind') == 'fim':
        for field in ('parent_primitive_id', 'parent_revision', 'changed_region',
                      'diff', 'applicability'):
            if derivation.get(field) in (None, ''):
                raise SidecarError('FIM derivation requires ' + field,
                                   code='PRIMITIVE_SIDECAR_FIM_DERIVATION')
        if not derivation.get('test_refs'):
            raise SidecarError('FIM derivation requires test_refs',
                               code='PRIMITIVE_SIDECAR_FIM_TESTS')
        if not derivation.get('source_refs'):
            raise SidecarError('FIM derivation requires source_refs',
                               code='PRIMITIVE_SIDECAR_FIM_SOURCES')
        if not record.get('parent_primitive_id') or record.get('parent_revision') is None:
            raise SidecarError('FIM sidecar requires parent Primitive ID and revision',
                               code='PRIMITIVE_SIDECAR_PARENT')
        if (record['parent_primitive_id'] != derivation['parent_primitive_id']
                or record['parent_revision'] != derivation['parent_revision']):
            raise SidecarError('FIM sidecar parent must match its derivation parent',
                               code='PRIMITIVE_SIDECAR_PARENT_MISMATCH')
    if relation == 'fim_adaptation' and (derivation is None or derivation.get('kind') != 'fim'):
        raise SidecarError('fim_adaptation requires a FIM derivation record',
                           code='PRIMITIVE_SIDECAR_FIM_DERIVATION')
    return record


def _combined_sources(*groups):
    result = []
    seen = set()
    for group in groups:
        if group is None:
            continue
        items = [group] if isinstance(group, (str, Mapping)) else list(group)
        for item in items:
            if isinstance(item, str) and not item.strip():
                continue
            if not isinstance(item, (str, Mapping)):
                continue
            key = canonical(item)
            if key in seen:
                continue
            seen.add(key)
            result.append(copy.deepcopy(item))
    return result


def _changed_keys(left, right, keys):
    return [key for key in keys if left.get(key) != right.get(key)]


def _variant_id(subject, subject_id, relation, existing=None, explicit=None):
    if explicit:
        return explicit
    if isinstance(subject.get('variant_id'), str) and subject['variant_id']:
        return subject['variant_id']
    if relation == 'duplicate' and isinstance(existing, Mapping):
        value = existing.get('variant_id')
        if isinstance(value, str) and value:
            return value
        return 'default'
    if relation == 'fim_adaptation':
        return 'fim:' + digest([subject_id, subject.get('parent_primitive_id'),
                                subject.get('parent_revision')])[:16]
    return 'variant:' + digest([
        subject_id, contract_digest(subject), implementation_digest(subject),
        environment_digest(subject), relation,
    ])[:16]


def build_family_sidecar(subject, existing=None, *, family_id=None, variant_id=None,
                         relation_review_status=None, source_refs=None, derivation=None,
                         semantic_difference=None, environment_difference=None,
                         implementation_difference=None, notes=None):
    """Derive a sidecar relationship record from deterministic evidence.

    ``existing`` is an optional similarity candidate.  When the relation cannot
    be established from contract/implementation/environment evidence, the
    record stays ungrouped and never assumes equivalence.
    """
    if not isinstance(subject, Mapping):
        raise TypeError('subject must be a candidate mapping')
    if existing is not None and not isinstance(existing, Mapping):
        raise TypeError('existing must be a candidate mapping or None')
    subject_id = _record_id(subject)
    existing_id = _record_id(existing) if existing is not None else None
    explicit_family = family_id or subject.get('family_id')
    if explicit_family is None and isinstance(existing, Mapping):
        explicit_family = existing.get('family_id')

    subject_contract = contract_identity(subject)
    subject_contract_digest = digest(subject_contract)
    subject_impl = implementation_identity(subject)
    subject_impl_digest = _digest_or_none(subject_impl)
    subject_env = environment_identity(subject)
    subject_env_digest = _digest_or_none(subject_env)

    parent_id = subject.get('parent_primitive_id') or None
    parent_revision = subject.get('parent_revision')
    derivation_copy = copy.deepcopy(dict(derivation)) if isinstance(derivation, Mapping) else None
    if derivation_copy is not None:
        parent_id = derivation_copy.get('parent_primitive_id', parent_id)
        parent_revision = derivation_copy.get('parent_revision', parent_revision)

    if derivation_copy is not None and derivation_copy.get('kind') == 'fim':
        if not isinstance(derivation_copy.get('diff'), str) or not derivation_copy['diff']:
            raise SidecarError('FIM derivation requires diff')
        actual_patch_digest = digest(derivation_copy['diff'])
        if derivation_copy.get('patch_digest') not in (None, actual_patch_digest):
            raise SidecarError('FIM patch digest differs from diff')
        derivation_copy['patch_digest'] = actual_patch_digest
        if existing is not None and contract_digest(existing) != subject_contract_digest:
            raise SidecarError('FIM contract changed; independent contract review is required')
        relation = 'fim_adaptation'
        family = explicit_family or parent_id
        variant = variant_id or (
            'fim:' + digest([subject_id, parent_id, parent_revision])[:16])
        semantic_difference = semantic_difference or ''
        environment_difference = environment_difference or ''
        implementation_difference = implementation_difference or (
            'FIM derivation from parent ' + str(parent_id) + ': '
            + str(derivation_copy.get('changed_region') or 'changed region'))
        status = relation_review_status or 'PENDING_REVIEW'
    elif existing is None:
        relation = 'ungrouped'
        family = explicit_family
        variant = _variant_id(subject, subject_id, relation, existing, variant_id)
        semantic_difference = semantic_difference or ''
        environment_difference = environment_difference or ''
        implementation_difference = implementation_difference or ''
        status = relation_review_status or ('PENDING_REVIEW' if family else 'UNGROUPED')
    else:
        existing_is_sidecar = existing.get('schema_version') == SIDECAR_SCHEMA
        if existing_is_sidecar:
            existing_contract = None
            existing_contract_digest = existing.get('contract_digest')
            existing_impl = None
            existing_impl_digest = existing.get('implementation_digest')
            existing_env = None
            existing_env_digest = existing.get('environment_digest')
            both_contracts = _has_contract_identity(subject) and existing_contract_digest is not None
        else:
            existing_contract = contract_identity(existing)
            existing_contract_digest = digest(existing_contract)
            existing_impl = implementation_identity(existing)
            existing_impl_digest = _digest_or_none(existing_impl)
            existing_env = environment_identity(existing)
            existing_env_digest = _digest_or_none(existing_env)
            both_contracts = _has_contract_identity(subject) and _has_contract_identity(existing)
        env_known = (subject_env is None and existing_env is None) or (
            subject_env is not None and existing_env is not None)
        if existing_is_sidecar:
            env_known = bool(subject_env_digest is not None and existing_env_digest is not None)
        env_diff = env_known and subject_env_digest != existing_env_digest

        if not both_contracts:
            relation = 'ungrouped'
            family = explicit_family
            semantic_difference = semantic_difference or ''
            environment_difference = environment_difference or ''
            implementation_difference = implementation_difference or ''
            status = relation_review_status or ('PENDING_REVIEW' if family else 'UNGROUPED')
        elif subject_contract_digest != existing_contract_digest:
            relation = 'semantic_variant'
            family = explicit_family or ('family:' + existing_id)
            if isinstance(existing_contract, Mapping):
                changed = _changed_keys(subject_contract, existing_contract,
                                        ('inputs', 'output', 'requires', 'ensures',
                                         'effects', 'errors', 'state'))
                computed_difference = ('contract differs in: ' + ', '.join(changed)
                                       if changed else 'contract digest differs; independent semantic state')
            else:
                computed_difference = 'contract digest differs; independent semantic state'
            semantic_difference = semantic_difference or computed_difference
            environment_difference = environment_difference or ''
            implementation_difference = implementation_difference or ''
            status = relation_review_status or 'PENDING_REVIEW'
        elif not env_known:
            relation = 'ungrouped'
            family = None
            semantic_difference = semantic_difference or ''
            environment_difference = environment_difference or ''
            implementation_difference = implementation_difference or ''
            status = relation_review_status or 'UNGROUPED'
        elif env_diff:
            relation = 'environment_variant'
            family = explicit_family or ('family:' + existing_id)
            if isinstance(subject_env, Mapping) and isinstance(existing_env, Mapping):
                changed_env = _changed_keys(
                    subject_env, existing_env,
                    set(subject_env.keys()) | set(existing_env.keys()))
            else:
                changed_env = []
            environment_difference = environment_difference or (
                'environment differs in: ' + ', '.join(sorted(changed_env))
                if changed_env else 'environment digest differs; environment-adapted variant')
            semantic_difference = semantic_difference or ''
            implementation_difference = implementation_difference or ''
            status = relation_review_status or 'PENDING_REVIEW'
        elif subject_impl_digest is None or existing_impl_digest is None:
            relation = 'ungrouped'
            family = explicit_family
            semantic_difference = semantic_difference or ''
            environment_difference = environment_difference or ''
            implementation_difference = implementation_difference or ''
            status = relation_review_status or ('PENDING_REVIEW' if family else 'UNGROUPED')
        elif subject_impl_digest != existing_impl_digest:
            relation = 'implementation_variant'
            family = explicit_family or ('family:' + existing_id)
            implementation_difference = implementation_difference or (
                'implementation digest differs; same contract allows implementation variant')
            semantic_difference = semantic_difference or ''
            environment_difference = environment_difference or ''
            status = relation_review_status or 'PENDING_REVIEW'
        else:
            relation = 'duplicate'
            family = explicit_family or ('family:' + existing_id)
            semantic_difference = semantic_difference or ''
            environment_difference = environment_difference or ''
            implementation_difference = implementation_difference or ''
            status = relation_review_status or 'PENDING_REVIEW'
        variant = _variant_id(subject, subject_id, relation, existing, variant_id)
        if (existing is not None and relation in
                ('semantic_variant', 'implementation_variant', 'environment_variant')
                and variant == existing.get('variant_id')):
            variant = variant + ':' + digest([subject_id, relation])[:8]

    revision = _record_revision(subject)
    if parent_revision is None and parent_id is None:
        parent_id = None
    record = {
        'schema_version': SIDECAR_SCHEMA,
        'primitive_id': subject_id,
        'revision': revision,
        'family_id': copy.deepcopy(family),
        'variant_id': variant,
        'parent_primitive_id': copy.deepcopy(parent_id),
        'parent_revision': copy.deepcopy(parent_revision),
        'semantic_difference': semantic_difference,
        'environment_difference': environment_difference,
        'implementation_difference': implementation_difference,
        'source_refs': _combined_sources(
            subject.get('source_refs'), existing.get('source_refs') if isinstance(existing, Mapping) else None,
            source_refs, derivation_copy.get('source_refs') if derivation_copy else None),
        'relation': relation,
        'relation_review_status': status,
        'contract_digest': subject_contract_digest,
        'implementation_digest': subject_impl_digest,
        'environment_digest': subject_env_digest,
        'derivation': derivation_copy,
        'notes': notes or '',
        'training_eligible': False,
        'available_for_bind': False,
        'approval': 'pending',
    }
    return validate_sidecar(record)


def stage_variant_candidate(store, proposal, subject=None, existing=None, **sidecar_kwargs):
    """Ingest one candidate and attach a family/variant sidecar if admitted.

    Hard gates run first exactly as in ``ingest``.  An Excluded or unsupported
    suggestion receives no family/equivalence sidecar, preserving the original
    gate outcome.
    """
    if store is None:
        raise ValueError('a Store is required to stage a variant candidate')
    outcome = ingest(copy.deepcopy(proposal), store)
    if outcome.get('state') != 'Candidate' or not outcome.get('stored'):
        return {
            'ingest': outcome,
            'sidecar': None,
            'sidecar_result': None,
            'hard_gate_preserved': True,
        }
    semantic = proposal['semantic_record']
    subject_record = copy.deepcopy(dict(subject)) if isinstance(subject, Mapping) else {}
    subject_record.setdefault('id', semantic['id'])
    subject_record['id'] = semantic['id']
    subject_record.setdefault('revision', semantic['revision'])
    subject_record.setdefault('inputs', copy.deepcopy(semantic['inputs']))
    subject_record.setdefault('output', copy.deepcopy(semantic['output']))
    subject_record.setdefault('effects', copy.deepcopy(semantic['effects']))
    subject_record.setdefault('contracts', copy.deepcopy(semantic['contracts']))
    subject_record.setdefault('source_refs', copy.deepcopy(proposal.get('source_refs') or []))
    sidecar = build_family_sidecar(subject_record, existing, **sidecar_kwargs)
    attached = attach_candidate_sidecar(store, outcome['candidate_id'], sidecar)
    return {
        'ingest': outcome,
        'sidecar': sidecar,
        'sidecar_result': attached,
        'hard_gate_preserved': False,
    }


def attach_candidate_sidecar(store, candidate_id, sidecar):
    """Persist a sidecar link without changing the candidate or trusted catalog."""
    if store is None:
        raise ValueError('a Store is required')
    validate_sidecar(sidecar)
    candidate = store.get('primitives', candidate_id)
    if candidate is None:
        raise ValueError('unknown Primitive candidate for sidecar: ' + str(candidate_id))
    semantic = candidate.get('proposal', {}).get('semantic_record') if isinstance(candidate.get('proposal'), Mapping) else None
    if isinstance(semantic, Mapping) and semantic.get('id') != sidecar['primitive_id']:
        raise SidecarError('sidecar primitive_id differs from candidate semantic_record.id',
                           code='PRIMITIVE_SIDECAR_ID_MISMATCH')
    sidecar_ref = store.artifact(sidecar)
    link = {
        'schema_version': SIDECAR_SCHEMA,
        'kind': LINK_KIND,
        'candidate_id': candidate_id,
        'sidecar_ref': sidecar_ref,
        'sidecar_digest': digest(sidecar),
        'primitive_id': sidecar['primitive_id'],
        'family_id': sidecar['family_id'],
        'variant_id': sidecar['variant_id'],
        'relation': sidecar['relation'],
        'relation_review_status': sidecar['relation_review_status'],
        'approval': 'pending',
        'available_for_bind': False,
        'training_eligible': False,
    }
    public(link)
    safe(link)
    record_id = 'primitive-family-sidecar:' + digest(
        [candidate_id, sidecar['primitive_id'], sidecar['variant_id']])
    stored = store.append('raw', record_id, link)
    return {
        'candidate_id': candidate_id,
        'record_id': record_id,
        'sidecar_ref': sidecar_ref,
        'sidecar_digest': digest(sidecar),
        'stored': stored,
        'approval': 'pending',
        'available_for_bind': False,
        'training_eligible': False,
    }


def family_sidecars(store, family_id=None):
    """List persisted family sidecars, optionally filtered by family_id."""
    if store is None:
        raise ValueError('a Store is required')
    result = []
    for row in store.records('raw'):
        if not isinstance(row, Mapping) or row.get('kind') != LINK_KIND:
            continue
        if family_id is not None and row.get('family_id') != family_id:
            continue
        sidecar = store.read(row['sidecar_ref'])
        result.append({
            'candidate_id': row.get('candidate_id'),
            'sidecar_ref': row.get('sidecar_ref'),
            'family_id': row.get('family_id'),
            'variant_id': row.get('variant_id'),
            'relation': row.get('relation'),
            'relation_review_status': row.get('relation_review_status'),
            'sidecar': sidecar,
        })
    return result
