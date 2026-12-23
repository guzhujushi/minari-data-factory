"""Language boundary views for the Lightweight BIR/BCS v0.1 proposal.

The view interprets a language profile without extending its frozen capability
table.  ``Python312View`` is a read-only adapter over
``behavior_proto.profile`` and ``behavior_proto/data/python-3.12.json``.
It never modifies those files, never executes candidate code, and never emits
a strict body unless every mapping is supplied by an approved template.
"""
from __future__ import annotations

import ast
import builtins
import collections.abc
import copy
import typing
from collections.abc import Mapping
from typing import Literal, Protocol, runtime_checkable

from behavior_proto import profile as python_profile

LANGUAGE_PROFILE_ID = str(python_profile.PROFILE.get('id') or 'python-3.12')
LANGUAGE_PROFILE_REVISION = python_profile.PROFILE.get('revision')
DOMAIN_PREFIX = f'{LANGUAGE_PROFILE_ID}:r{LANGUAGE_PROFILE_REVISION}'
PROFILE_DEFAULTS = copy.deepcopy(python_profile.PROFILE.get('defaults') or {})
PROFILE_INTRINSIC = copy.deepcopy(python_profile.PROFILE.get('intrinsic') or {})
EVALUATION = str(PROFILE_DEFAULTS.get('evaluation') or 'ordered')
SCOPE_MODEL = str(PROFILE_INTRINSIC.get('scope_model') or 'python-function-lexical')
SHORT_CIRCUIT = str(PROFILE_INTRINSIC.get('short_circuit') or 'operand')

MATCH_KINDS = ('exact', 'subtype', 'protocol', 'dynamic')
SUPPORT_KINDS = ('strict', 'local', 'unknown')
_ACTIVE_SCORES = ('PASS', 'FAIL', 'UNKNOWN')


@runtime_checkable
class LanguageView(Protocol):
    """Language-facing projection boundary from proposal §4."""

    def describe(self, type_ref: str, scope: dict) -> dict:
        ...

    def supports(self, step: dict, scope: dict) -> Literal['strict', 'local', 'unknown']:
        ...

    def to_body(self, plan: dict, approved: dict) -> list | None:
        ...


def _mapping(value, name):
    if not isinstance(value, Mapping):
        raise TypeError(name + ' must be an object')
    return value


def _resolve_annotation(node):
    """Resolve only a small whitelist of annotation names without execution."""
    if isinstance(node, ast.Name):
        if node.id in {'int', 'bool', 'str', 'None'}:
            return getattr(builtins, node.id, None)
        if node.id == 'list':
            return list
        return getattr(typing, node.id, None)
    if isinstance(node, ast.Attribute):
        root = node.value
        if isinstance(root, ast.Name):
            if root.id == 'typing':
                return getattr(typing, node.attr, None)
            if root.id == 'collections' and node.attr == 'abc':
                return collections.abc
        if (isinstance(root, ast.Attribute) and root.attr == 'abc'
                and isinstance(root.value, ast.Name) and root.value.id == 'collections'):
            return getattr(collections.abc, node.attr, None)
    return None


def _parse_type_expression(text):
    normalized = text.strip()
    if not normalized:
        raise ValueError('type_ref must be nonempty')
    if normalized.lower() == 'none':
        return {'builtin': 'none'}
    compact_refs = {
        'ty_int': 'int', 'ty_bool': 'bool', 'ty_str': 'str', 'ty_none': 'none',
        'ty_unknown': 'unknown',
    }
    if normalized in compact_refs:
        target_name = compact_refs[normalized]
        return ({'unknown': True} if target_name == 'unknown'
                else {'builtin': target_name})
    if normalized.startswith('ty_list_'):
        inner = normalized[len('ty_list_'):]
        parsed = _parse_type_expression(inner)
        return {'list': parsed} if parsed is not None else None
    if normalized.startswith('ty_optional_'):
        inner = normalized[len('ty_optional_'):]
        parsed = _parse_type_expression(inner)
        return {'optional': parsed} if parsed is not None else None
    try:
        expression = ast.parse(normalized, mode='eval')
    except (SyntaxError, ValueError, RecursionError):
        return None
    kind = python_profile.annotation_type(expression.body, resolver=_resolve_annotation)
    if kind == python_profile.UNKNOWN or not python_profile.valid_type(kind, references=True):
        return None
    return copy.deepcopy(kind)


def _split_domain_items(text):
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char in '[<':
            depth += 1
        elif char in ']>':
            depth = max(0, depth - 1)
        elif char == ',' and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return [part for part in parts if part]


def _kind_from_domain(domain):
    """Reverse the versioned domain key only for types frozen in profile.py."""
    if not isinstance(domain, str) or not domain.startswith(DOMAIN_PREFIX + ':'):
        return None
    rest = domain[len(DOMAIN_PREFIX) + 1:]
    if rest in {'int', 'bool', 'str', 'none'}:
        return {'builtin': rest}
    if rest == 'dynamic':
        return None
    for wrapper in ('list', 'optional'):
        prefix = wrapper + '['
        if rest.startswith(prefix) and rest.endswith(']'):
            inner = _kind_from_domain(rest[len(prefix):-1])
            return {wrapper: inner} if inner is not None else None
    if rest.startswith('union[') and rest.endswith(']'):
        rows = [_kind_from_domain(row) for row in _split_domain_items(rest[6:-1])]
        if rows and all(row is not None for row in rows):
            return python_profile.union_type(*rows)
    for key in ('iterator', 'iterable', 'generator'):
        prefix = key + '<'
        if rest.startswith(prefix) and rest.endswith('>'):
            fields = {}
            for row in _split_domain_items(rest[len(prefix):-1]):
                if '=' not in row:
                    return None
                name, value = row.split('=', 1)
                kind = _kind_from_domain(value)
                if kind is None:
                    return None
                fields[name] = kind
            expected = {'yield', 'send', 'return'} if key == 'generator' else {'element'}
            if set(fields) == expected:
                return {key: fields}
    if rest.startswith('named:'):
        body = rest[len('named:'):]
        if '<' in body and body.endswith('>'):
            name, base = body[:-1].split('<', 1)
            kind = _kind_from_domain(base)
            if kind is not None:
                return {'named': {'id': name, 'base': kind}}
    return None


def _scope_type_maps(scope):
    maps = []
    for key in ('types', 'type_descriptions', 'profile_types', 'scope_types'):
        value = scope.get(key)
        if isinstance(value, Mapping):
            maps.append(value)
    nested_scope = scope.get('scope')
    if isinstance(nested_scope, Mapping):
        for key in ('types', 'type_descriptions'):
            value = nested_scope.get(key)
            if isinstance(value, Mapping):
                maps.append(value)
    return maps


def _scope_entry(scope, type_ref):
    for mapping in _scope_type_maps(scope):
        if type_ref in mapping:
            return copy.deepcopy(mapping[type_ref])
    return None


def _kind_from_scope_entry(entry):
    if entry is None:
        return None, {}
    if isinstance(entry, str):
        return _parse_type_expression(entry), {}
    if not isinstance(entry, Mapping):
        return None, {}
    meta = dict(entry)
    for key in ('type', 'profile_type', 'kind', 'base', 'value'):
        candidate = entry.get(key)
        if isinstance(candidate, Mapping):
            # A bare free-form description is not a profile type.
            if python_profile.valid_type(candidate, references=True):
                return copy.deepcopy(candidate), meta
        elif isinstance(candidate, str) and candidate.strip():
            parsed = _parse_type_expression(candidate)
            if parsed is not None:
                return parsed, meta
    # A scope entry may itself be a profile type object.
    if python_profile.valid_type(dict(entry), references=True):
        return copy.deepcopy(dict(entry)), meta
    # Or a runtime snapshot description carrying a versioned domain key.
    if isinstance(entry.get('domain'), str):
        kind = _kind_from_domain(entry['domain'])
        if kind is not None:
            return kind, meta
    return None, meta


def _domain(kind):
    if not isinstance(kind, Mapping):
        return DOMAIN_PREFIX + ':dynamic'
    if 'builtin' in kind:
        return DOMAIN_PREFIX + ':' + str(kind['builtin'])
    if 'list' in kind:
        return DOMAIN_PREFIX + ':list[' + _domain(kind['list']) + ']'
    if 'optional' in kind:
        return DOMAIN_PREFIX + ':optional[' + _domain(kind['optional']) + ']'
    if 'union' in kind:
        return DOMAIN_PREFIX + ':union[' + ','.join(_domain(row) for row in kind['union']) + ']'
    for key in ('iterator', 'iterable', 'generator'):
        if key in kind:
            arg = kind[key]
            if isinstance(arg, Mapping):
                if key == 'generator':
                    parts = ['yield=' + _domain(arg.get('yield')),
                             'send=' + _domain(arg.get('send')),
                             'return=' + _domain(arg.get('return'))]
                else:
                    parts = ['element=' + _domain(arg.get('element'))]
                return DOMAIN_PREFIX + ':' + key + '<' + ','.join(parts) + '>'
            return DOMAIN_PREFIX + ':' + key
    if 'named' in kind and isinstance(kind['named'], Mapping):
        name = kind['named'].get('id') or 'named'
        return DOMAIN_PREFIX + ':named:' + str(name) + '<' + _domain(kind['named'].get('base')) + '>'
    return DOMAIN_PREFIX + ':dynamic'


def _nullable(kind):
    if not isinstance(kind, Mapping):
        return True
    if kind.get('builtin') == 'none' or 'optional' in kind or 'unknown' in kind:
        return True
    if 'union' in kind:
        return any(_nullable(row) for row in kind['union'])
    return False


def _traits(kind):
    """Return only traits supported by the frozen profile, never extras."""
    if not isinstance(kind, Mapping):
        return ['dynamic']
    if 'unknown' in kind or 'type_var' in kind or 'type_ref' in kind:
        return ['dynamic']
    if 'builtin' in kind:
        return {
            'int': ['numeric_exact'],
            'bool': ['boolean_exact'],
            'str': ['string_exact'],
            'none': ['unit_value'],
        }.get(kind['builtin'], ['dynamic'])
    if 'list' in kind:
        return ['mutable', 'ordered', 'sequence_exact']
    if 'optional' in kind:
        return sorted(set(['nullable'] + _traits(kind['optional'])))
    if 'union' in kind:
        traits = set()
        for row in kind['union']:
            traits.update(_traits(row))
        return sorted(traits)
    if any(key in kind for key in ('iterator', 'iterable', 'generator')):
        return ['protocol']
    if 'named' in kind and isinstance(kind['named'], Mapping):
        return _traits(kind['named'].get('base'))
    return ['dynamic']


def _match(kind, meta):
    if not isinstance(kind, Mapping) or 'unknown' in kind or 'type_var' in kind:
        return 'dynamic'
    if 'type_ref' in kind:
        return 'dynamic'
    if any(key in kind for key in ('iterator', 'iterable', 'generator')):
        base_match = 'protocol'
    elif 'named' in kind:
        base_match = 'subtype' if isinstance(kind['named'], Mapping) and python_profile.valid_type(
            kind['named'].get('base'), references=True) else 'dynamic'
    else:
        base_match = 'exact'
    declared = meta.get('match') if isinstance(meta, Mapping) else None
    evidence = bool(meta.get('project_evidence') or meta.get('applicability') or meta.get('evidence')) if isinstance(meta, Mapping) else False
    if declared in MATCH_KINDS and base_match != 'dynamic':
        if declared == 'subtype':
            return 'subtype' if evidence else base_match
        if declared == 'protocol':
            return 'protocol' if base_match in ('protocol', 'subtype') else base_match
        if declared == 'dynamic':
            return 'dynamic'
        if declared == 'exact':
            return 'exact' if base_match == 'exact' else base_match
    return base_match


def _candidate_table(scope):
    for key in ('approved', 'approved_interfaces', 'candidates', 'primitives', 'uses'):
        value = scope.get(key)
        if isinstance(value, Mapping):
            return value
    if any(isinstance(value, Mapping) and (
            'permission' in value or 'candidate_class' in value or 'revision' in value)
           for value in scope.values()):
        return scope
    return {}


def _lookup_type(name, scope):
    if not isinstance(name, str) or not name:
        return None
    maps = {
        'inputs': scope.get('inputs'),
        'input_types': scope.get('input_types'),
        'out_types': scope.get('out_types'),
        'outputs': scope.get('outputs'),
        'types': scope.get('types'),
        'type_descriptions': scope.get('type_descriptions'),
    }
    for value in maps.values():
        if isinstance(value, Mapping) and name in value:
            kind, _ = _kind_from_scope_entry(value[name])
            if kind is not None:
                return kind
    return None


def _effect_list(value):
    if not isinstance(value, (list, tuple)):
        return None
    return sorted({str(item) for item in value})


def _strict_template(entry):
    if not isinstance(entry, Mapping):
        return False
    if entry.get('strict_eligible') is True:
        return True
    for key in ('template', 'formal_template', 'approved_template'):
        if entry.get(key):
            return True
    for key in ('body', 'bir_body', 'statements', 'approved_body'):
        if isinstance(entry.get(key), list):
            return True
    return False


def _entry_permission(entry):
    if not isinstance(entry, Mapping):
        return dict(formal_candidate=False, reference_only=True,
                    plan_reference_allowed=False, binding_authorized=False,
                    executable=False, conflict=False)
    permission = entry.get('permission') if isinstance(entry.get('permission'), Mapping) else {}
    candidate_class = entry.get('candidate_class')
    formal = permission.get('formal_candidate') is True or candidate_class == 'formal_candidate'
    reference_only = permission.get('reference_only') is True or candidate_class == 'reference_candidate'
    allowed = permission.get('plan_reference_allowed') is True
    conflict = formal and reference_only
    if not permission and candidate_class == 'formal_candidate':
        allowed = True
    if entry.get('binding_authorized') is True or entry.get('executable') is True:
        conflict = True
    return dict(formal_candidate=bool(formal and not conflict),
                reference_only=bool(reference_only or not formal),
                plan_reference_allowed=bool(allowed and formal and not reference_only and not conflict),
                binding_authorized=False, executable=False, conflict=conflict)


def _describe_kind(kind, view):
    """Describe an already-parsed profile kind without reparsing a domain."""
    if kind is None or not python_profile.valid_type(kind, references=True):
        return dict(domain=DOMAIN_PREFIX + ':dynamic', match='dynamic',
                    nullable=True, traits=['dynamic'])
    return dict(domain=_domain(kind), match=_match(kind, {}),
                nullable=bool(_nullable(kind)), traits=_traits(kind))


def _ref_expr(value, bindings):
    if isinstance(value, dict):
        if '$in' in value and isinstance(value['$in'], int):
            index = value['$in']
            if 0 <= index < len(bindings):
                return copy.deepcopy(bindings[index])
            return None
        if '$param' in value and isinstance(value['$param'], int):
            index = value['$param']
            if 0 <= index < len(bindings):
                return copy.deepcopy(bindings[index])
            return None
        if set(value) == {'ref'} and isinstance(value['ref'], str):
            ref = value['ref']
            if ref.startswith('$in:') and ref[4:].isdigit():
                index = int(ref[4:])
                return copy.deepcopy(bindings[index]) if 0 <= index < len(bindings) else None
            if ref.startswith('$in') and ref[3:].isdigit():
                index = int(ref[3:])
                return copy.deepcopy(bindings[index]) if 0 <= index < len(bindings) else None
            if ref.startswith('$param:') and ref[7:].isdigit():
                index = int(ref[7:])
                return copy.deepcopy(bindings[index]) if 0 <= index < len(bindings) else None
            if ref.startswith('$'):
                return None
        out = {}
        for key, child in value.items():
            resolved = _ref_expr(child, bindings)
            if resolved is None and isinstance(child, (dict, list)):
                return None
            if isinstance(child, str) and child.startswith('$') and resolved is None:
                return None
            out[key] = copy.deepcopy(child) if resolved is None else resolved
        return out
    if isinstance(value, list):
        out = []
        for child in value:
            resolved = _ref_expr(child, bindings)
            if resolved is None and isinstance(child, (dict, list)):
                return None
            if isinstance(child, str) and child.startswith('$') and resolved is None:
                return None
            out.append(copy.deepcopy(child) if resolved is None else resolved)
        return out
    if isinstance(value, str) and value.startswith('$'):
        if value.startswith('$in:') and value[4:].isdigit():
            index = int(value[4:])
            return copy.deepcopy(bindings[index]) if 0 <= index < len(bindings) else None
        if value.startswith('$in') and value[3:].isdigit():
            index = int(value[3:])
            return copy.deepcopy(bindings[index]) if 0 <= index < len(bindings) else None
        if value.startswith('$param:') and value[7:].isdigit():
            index = int(value[7:])
            return copy.deepcopy(bindings[index]) if 0 <= index < len(bindings) else None
        return None
    return copy.deepcopy(value)


def _body_has_unresolved(value):
    if isinstance(value, str):
        return value.startswith('$')
    if isinstance(value, Mapping):
        return any(_body_has_unresolved(child) for child in value.values())
    if isinstance(value, list):
        return any(_body_has_unresolved(child) for child in value)
    return False


class Python312View:
    """Read-only Python 3.12 view over the frozen semantic profile."""

    profile_id = LANGUAGE_PROFILE_ID
    profile_revision = LANGUAGE_PROFILE_REVISION

    def describe(self, type_ref: str, scope: dict) -> dict:
        _mapping(scope, 'scope')
        if not isinstance(type_ref, str) or not type_ref.strip():
            raise ValueError('type_ref must be a nonempty string')
        if len(type_ref) > 256:
            raise ValueError('type_ref exceeds 256 characters')
        entry = _scope_entry(scope, type_ref)
        kind, meta = _kind_from_scope_entry(entry)
        if kind is None and isinstance(type_ref, str) and type_ref.startswith(DOMAIN_PREFIX + ':'):
            kind = _kind_from_domain(type_ref)
        if kind is None:
            kind = _parse_type_expression(type_ref)
        if kind is None or not python_profile.valid_type(kind, references=True):
            return dict(domain=DOMAIN_PREFIX + ':dynamic', match='dynamic',
                        nullable=True, traits=['dynamic'])
        match = _match(kind, meta)
        traits = _traits(kind)
        if match != 'dynamic':
            # These three traits come directly from data/python-3.12.json;
            # nothing outside the frozen profile is inferred.
            traits = sorted(set(traits) | {EVALUATION, SCOPE_MODEL, SHORT_CIRCUIT})
        # Project evidence may annotate an already-supported type with a
        # closed trait key, but it can never add capabilities outside profile.
        if isinstance(meta, Mapping) and isinstance(meta.get('traits'), list):
            allowed = set(traits) | {'nullable', 'protocol', 'dynamic'}
            confirmed = [row for row in meta['traits'] if isinstance(row, str) and row in allowed]
            traits = sorted(set(traits) | set(confirmed))
        return dict(domain=_domain(kind), match=match,
                    nullable=bool(_nullable(kind)), traits=traits)

    def supports(self, step: dict, scope: dict) -> Literal['strict', 'local', 'unknown']:
        _mapping(step, 'step')
        _mapping(scope, 'scope')
        has_use = isinstance(step.get('use'), str) and bool(step['use'])
        has_do = isinstance(step.get('do'), str) and bool(step['do'])
        if has_use == has_do:
            return 'unknown'
        if step.get('async') is True or step.get('sync') is False:
            return 'unknown'
        if any(flag in step for flag in ('when', 'otherwise')) and has_use:
            return 'unknown'
        if step.get('state') is not None or step.get('variant') is not None:
            return 'unknown'

        input_refs = step.get('in') if isinstance(step.get('in'), list) else []
        input_kinds = []
        for ref in input_refs:
            if not isinstance(ref, str):
                return 'unknown'
            kind = _lookup_type(ref, scope)
            if kind is not None:
                input_kinds.append(kind)
        output_kind = _lookup_type(step.get('out'), scope)
        if has_use:
            entry = _candidate_table(scope).get(step['use'])
            if not isinstance(entry, Mapping):
                return 'unknown'
            if len(input_kinds) != len(input_refs):
                candidate_inputs = entry.get('inputs') if isinstance(entry.get('inputs'), list) else []
                input_kinds = []
                for index, ref in enumerate(input_refs):
                    kind = _lookup_type(ref, scope)
                    if kind is None and index < len(candidate_inputs):
                        raw_type = candidate_inputs[index]
                        if isinstance(raw_type, Mapping):
                            kind, _ = _kind_from_scope_entry({'type': raw_type})
                    if kind is None:
                        return 'unknown'
                    input_kinds.append(kind)
            permission = _entry_permission(entry)
            if permission['conflict'] or not permission['formal_candidate']:
                return 'unknown'
            if permission['reference_only'] or not permission['plan_reference_allowed']:
                return 'unknown'
            if not _strict_template(entry):
                return 'unknown'
            compatibility = entry.get('compatibility')
            if isinstance(compatibility, Mapping):
                status = compatibility.get('status')
                if status in {'FAIL', 'UNKNOWN'} or (status is not None and status not in _ACTIVE_SCORES):
                    return 'unknown'
            for kind in input_kinds:
                info = _describe_kind(kind, self)
                if info['match'] != 'exact':
                    return 'unknown'
            if output_kind is None and isinstance(entry.get('output'), Mapping):
                candidate_output = entry.get('output')
                if python_profile.valid_type(candidate_output, references=True):
                    output_kind = candidate_output
            if output_kind is None:
                return 'unknown'
            if _describe_kind(output_kind, self)['match'] != 'exact':
                return 'unknown'
            candidate_effects = _effect_list(entry.get('effects'))
            step_effects = _effect_list(step.get('effects')) or []
            if candidate_effects is not None:
                if set(step_effects) != set(candidate_effects):
                    return 'unknown'
            return 'strict'

        # Local implementation: synchronous, non-dynamic, explicitly checked.
        if not step.get('checks'):
            return 'unknown'
        if len(input_kinds) != len(input_refs):
            return 'unknown'
        for kind in input_kinds:
            info = _describe_kind(kind, self)
            if info['match'] in {'dynamic', 'protocol'} or 'dynamic' in info['traits']:
                return 'unknown'
        if output_kind is not None:
            out_info = _describe_kind(output_kind, self)
            if out_info['match'] in {'dynamic', 'protocol'} or 'dynamic' in out_info['traits']:
                return 'unknown'
        step_effects = _effect_list(step.get('effects')) or []
        allowed_effects = _effect_list(scope.get('allowed_effects'))
        if allowed_effects is None and step_effects:
            return 'unknown'
        if allowed_effects is not None and not set(step_effects) <= set(allowed_effects):
            return 'unknown'
        if scope.get('dynamic_binding') is True or scope.get('custom_protocol') is True:
            return 'unknown'
        return 'local'

    def to_body(self, plan: dict, approved: dict) -> list | None:
        _mapping(plan, 'plan')
        _mapping(approved, 'approved')
        if plan.get('kind') not in (None, 'l2_behavior_plan_v2'):
            return None
        steps = plan.get('steps')
        if not isinstance(steps, list) or not steps:
            return None
        table = approved
        for key in ('primitives', 'approved', 'uses', 'templates'):
            if isinstance(approved.get(key), Mapping):
                table = approved[key]
                break
        symbol_map = approved.get('symbol_map') if isinstance(approved.get('symbol_map'), Mapping) else {}
        if len(steps) > 1 and not symbol_map:
            return None
        body = []
        produced = {}
        for step in steps:
            if not isinstance(step, Mapping) or not isinstance(step.get('use'), str):
                return None
            if step.get('do') is not None or step.get('when') is not None or step.get('otherwise') is not None:
                return None
            if step.get('state') is not None or step.get('variant') is not None or step.get('suggest') is not None:
                return None
            if step.get('effects') not in (None, []):
                return None
            entry = table.get(step['use'])
            if isinstance(entry, list):
                entry = {'body': entry}
            if not isinstance(entry, Mapping):
                return None
            if 'permission' in entry or 'candidate_class' in entry:
                permission = _entry_permission(entry)
                if permission['conflict'] or not permission['formal_candidate']:
                    return None
                if permission['reference_only'] or not permission['plan_reference_allowed']:
                    return None
            compatibility = entry.get('compatibility')
            if isinstance(compatibility, Mapping) and compatibility.get('status') in {'FAIL', 'UNKNOWN'}:
                return None
            if 'effects' in entry or step.get('effects'):
                candidate_effects = _effect_list(entry.get('effects')) or []
                step_effects = _effect_list(step.get('effects')) or []
                if set(candidate_effects) != set(step_effects):
                    return None
            statements = None
            for key in ('body', 'bir_body', 'statements', 'approved_body'):
                if isinstance(entry.get(key), list):
                    statements = entry[key]
                    break
            if statements is None and not _strict_template(entry):
                return None
            # An approved formal template may supply a callable instead of an
            # inline body; still require it to return a concrete list.
            if statements is None and callable(entry.get('template')):
                statements = entry['template'](copy.deepcopy(step))
            if not isinstance(statements, list) or not statements:
                return None
            inputs = step.get('in') if isinstance(step.get('in'), list) else []
            bindings = []
            explicit = entry.get('bindings') if isinstance(entry.get('bindings'), Mapping) else {}
            input_refs = entry.get('input_refs') if isinstance(entry.get('input_refs'), list) else None
            for index, ref in enumerate(inputs):
                if input_refs is not None and index < len(input_refs) and isinstance(input_refs[index], Mapping):
                    bindings.append(copy.deepcopy(dict(input_refs[index])))
                elif ref in explicit and isinstance(explicit[ref], Mapping):
                    bindings.append(copy.deepcopy(dict(explicit[ref])))
                elif ref in symbol_map and isinstance(symbol_map[ref], Mapping):
                    bindings.append(copy.deepcopy(dict(symbol_map[ref])))
                elif isinstance(ref, str) and '/sym:' in ref:
                    bindings.append({'ref': ref})
                else:
                    bindings.append({'ref': ref})
            rendered = _ref_expr(copy.deepcopy(statements), bindings)
            if rendered is None or _body_has_unresolved(rendered):
                return None
            allowed_refs = entry.get('allowed_refs')
            if isinstance(allowed_refs, list):
                allowed = {row for row in allowed_refs if isinstance(row, str)}
                for ref in _walk_refs(rendered):
                    if ref not in allowed:
                        return None
            body_schema = entry.get('body_schema') or approved.get('body_schema')
            if isinstance(body_schema, Mapping):
                from jsonschema import Draft202012Validator
                try:
                    errors = list(Draft202012Validator(body_schema).iter_errors(rendered))
                except Exception:
                    return None
                if errors:
                    return None
            validate = entry.get('validate') or approved.get('validate')
            if callable(validate):
                try:
                    if validate(copy.deepcopy(rendered)) is False:
                        return None
                except Exception:
                    return None
            # When the caller supplies the formal contract, use the unchanged
            # protocol assembly and, if present, ValidatorAdapter.check.  Any
            # missing/failed mapping returns None rather than half a body.
            contract = approved.get('contract')
            function = approved.get('function')
            if isinstance(contract, Mapping) and isinstance(function, str):
                try:
                    from .protocol_assembly import assemble
                    bundle = assemble(contract, function, rendered)
                except Exception:
                    return None
                validator_obj = approved.get('validator')
                if validator_obj is not None:
                    check = getattr(validator_obj, 'check', None)
                    if callable(check):
                        try:
                            report = check(bundle)
                        except Exception:
                            return None
                        gates = report.get('gates') if isinstance(report, Mapping) else None
                        if not isinstance(gates, Mapping) or gates.get('enter_behavior') != 'PASS':
                            return None
                    elif callable(validator_obj):
                        try:
                            if validator_obj(bundle) is False:
                                return None
                        except Exception:
                            return None
                bodies = bundle.get('bir') if isinstance(bundle, Mapping) else None
                if not isinstance(bodies, Mapping) or len(bodies) != 1:
                    return None
                rendered = copy.deepcopy(next(iter(bodies.values())))
            body.extend(copy.deepcopy(rendered))
            out = step.get('out')
            if isinstance(out, str):
                if out in symbol_map:
                    produced[out] = copy.deepcopy(symbol_map[out])
                elif len(steps) == 1:
                    produced[out] = None
                else:
                    return None
        return body if body else None


def _walk_refs(value):
    if isinstance(value, Mapping):
        if set(value) == {'ref'} and isinstance(value['ref'], str):
            yield value['ref']
            return
        for child in value.values():
            yield from _walk_refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_refs(child)


__all__ = [
    'LanguageView', 'Python312View', 'LANGUAGE_PROFILE_ID',
    'LANGUAGE_PROFILE_REVISION', 'DOMAIN_PREFIX', 'MATCH_KINDS',
    'SUPPORT_KINDS',
]
