"""Stateless four-layer demonstration-model harness skeleton.

Offline fixture-oriented: no network client and no live model call are created
here, and nothing in this module mutates a Workspace. It coexists with
TeacherHarness and reuses the frozen BIR/BCS/Primitive/Validator surfaces
without changing them.

Layers:
  L0 language       read-only repository comprehension / user clarification
  L1 translation    formal goal/contract with explicit structured holes
  L2 reasoning      strict BIR/BCS+Primitive actions only
  L3 implementation one bounded local patch or FIM replacement

Each invocation carries exactly one role, that role's injected template, that
layer's narrow output schema and the current node's closed local projection.
No previous-layer conversation is inherited: cross-layer transfer is a
Runtime-built structured message and is validated before the next call. Every
trajectory record is role-annotated and training_eligible is always False.
"""
from __future__ import annotations

import ast
import copy
import io
import os
import re
import tempfile
import time
import tokenize
import uuid
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from jsonschema import Draft202012Validator

from behavior_proto.profile import BUILTINS

from .common.feedback import failure
from .common.schema import ROOT, SchemaError, canonical, digest, parse
from .common.storage import Store, safe
from .teacher_schema import bir_body, core_defs
from . import lightweight as lw
from .l2_behavior_plan import (
    BEHAVIOR_PLAN_KIND,
    behavior_plan_branch,
    fill_behavior_plan_context,
    stage_plan_proposals,
    validate_behavior_plan,
)
from .l3_plan_handoff import (
    HANDOFF_SCHEMA as L3_PLAN_HANDOFF_SCHEMA,
    VIEW_HANDOFF_SCHEMA as LW_HANDOFF_SCHEMA,
    PlanFidelityError,
    accountability as handoff_accountability,
    audit_l3_plan_fidelity,
    build_view_handoff,
    l3_plan_handoff_schema,
    plan_fidelity_schema,
    plan_handoff_report,
    validate_plan_fidelity,
    view_handoff_schema,
)
from . import gap_compensation as gaps
from .teacher_tools import public
from .repair_teacher import is_repairable_failure
from .repair_wiring import RepairBridge, failure_for_repair
from .trace_ledger import (
    FAILURE_BUSINESS_SEMANTIC,
    FAILURE_ENVIRONMENT_INFRASTRUCTURE,
    FAILURE_SCHEMA_FORMAT,
    FAILURE_UNKNOWN_INSUFFICIENT_INFO,
    ROUTE_ENVIRONMENT_REPORT_ONLY,
    ROUTE_REPAIR_BUSINESS,
    ROUTE_REPAIR_FORMAT,
    ROUTE_UPWARD_NO_REPAIR,
    TraceLedger,
    classify_failure,
    is_unknown_outcome,
    utc_now,
)
from .trace_capture import record_view as record_view_record
from .candidate_history import extract_candidate_history

record_view = record_view_record
from .language_view import LANGUAGE_PROFILE_ID, LANGUAGE_PROFILE_REVISION

LAYERED_VERSION = 'layered-demo-harness-0.1'
LAYERED_CODE_DIGEST = digest({'file': Path(__file__).read_text(encoding='utf-8')})
LEGACY_VIEW = 'legacy'
LIGHTWEIGHT_VIEW = lw.LIGHTWEIGHT_VIEW
SUPPORTED_VIEWS = (LEGACY_VIEW, LIGHTWEIGHT_VIEW)
ROLE_IDS = ('L0', 'L1', 'L2', 'L3')
L0_TOOL_NAMES = ('repo_overview', 'find_symbol', 'read_region', 'find_references', 'ask_user')
DEFAULT_TEMPLATE_DIR = ROOT / 'prompts' / 'layered_harness'
DOWNWARD_HANDOFFS = (('L0', 'L1'), ('L1', 'L2'), ('L2', 'L3'))
UPWARD_HANDOFFS = (('L3', 'L2'), ('L2', 'L1'), ('L1', 'L0'))
ALLOWED_HANDOFFS = DOWNWARD_HANDOFFS + UPWARD_HANDOFFS
UPWARD_TARGETS = {'L3': 'L2', 'L2': 'L1', 'L1': 'L0'}
L0_INTERACTION_KINDS = ('l0_reply', 'l0_triage', 'l0_final_delivery')
L0_TERMINAL_KINDS = L0_INTERACTION_KINDS
GAP_STATUSES = ('UNKNOWN', 'NEED_CONTEXT')
GAP_CATEGORIES = {
    'L2': ('CONTRACT', 'INFORMATION', 'VERIFICATION'),
    'L3': ('IMPLEMENTATION', 'CONTEXT', 'VERIFICATION'),
}

DEFAULT_LIMITS = {
    'max_text_chars': 8000,
    'max_code_chars': 65536,
    'max_path_chars': 512,
    'max_array_items': 64,
    'max_hole_defs': 32,
    'max_edit_region_lines': 80,
    'max_tool_region_lines': 400,
    'max_tool_result_chars': 131072,
    'max_file_bytes': 524288,
    'max_scan_files': 500,
    'max_projection_chars': 131072,
}

ROLE_DEFINITIONS = {
    'L0': dict(
        id='L0', name='language', display_name='L0 语言层', layer_index=0,
        description='Read-only repository comprehension, lightweight replies, non-programming triage and final delivery; no edits or execution.',
        template_file='L0.md', output_schema='layered_l0_output_v1',
        projection_schema='layered_l0_projection_v1',
        allowed_tools=L0_TOOL_NAMES, can_edit=False, can_execute=False,
    ),
    'L1': dict(
        id='L1', name='translation', display_name='L1 转译层', layer_index=1,
        description='Formalize the current node into a goal/contract; unresolved external information remains explicit structured holes and may route upward.',
        template_file='L1.md', output_schema='layered_l1_output_v1',
        projection_schema='layered_l1_projection_v1',
        allowed_tools=(), can_edit=False, can_execute=False,
    ),
    'L2': dict(
        id='L2', name='reasoning', display_name='L2 推理层', layer_index=2,
        description='Emit BIR bodies over projected BCS symbols, Primitive bind/plan actions, a lightweight l2_behavior_plan, or an explicit UNKNOWN/NEED_CONTEXT gap; never edits BCS.',
        template_file='L2.md', output_schema='layered_l2_output_v1',
        projection_schema='layered_l2_projection_v1',
        allowed_tools=(), can_edit=False, can_execute=False,
    ),
    'L3': dict(
        id='L3', name='implementation', display_name='L3 实现层', layer_index=3,
        description='Emit one bounded local patch/FIM replacement or an explicit implementation/verification gap; no execution and no whole-repository edits.',
        template_file='L3.md', output_schema='layered_l3_output_v1',
        projection_schema='layered_l3_projection_v1',
        allowed_tools=(), can_edit=True, can_execute=False,
    ),
}

_TEXT_SUFFIXES = {'.py', '.md', '.txt', '.rst', '.json', '.toml', '.yaml', '.yml', '.cfg', '.ini'}
_SKIP_DIRS = {'.git', '.venv', '.venv-df', '__pycache__', 'node_modules', '.mypy_cache', '.pytest_cache'}
_FENCE_RE = re.compile(r'^```[ \t]*(?:[Jj][Ss][Oo][Nn])?[ \t]*\r?\n(.*?)\r?\n?[ \t]*```$', re.DOTALL)
_IDENTIFIER_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


class LayeredSchemaError(ValueError):
    """Layer-specific structural or referential constraint failure."""

    def __init__(self, role_id, reason, *, code=None, field=None, error_class=None, **details):
        self.code = code or 'LAYERED_SCHEMA'
        self.field = field
        self.error_class = error_class or 'FORMAT'
        payload = dict(details, role=role_id, reason=reason,
                       code=self.code, error_class=self.error_class)
        if field is not None:
            payload['field'] = field
        self.details = payload
        super().__init__(f'{role_id}: {reason}')


class LayeredAdaptationError(ValueError):
    """Mechanical format adaptation failed; no semantic guess is attempted."""


def normalize_view(view=None):
    """Select an explicit wire view; never guess from parse failure."""
    if view is None:
        return LEGACY_VIEW
    if not isinstance(view, str) or view not in SUPPORTED_VIEWS:
        raise ValueError('unknown layered harness view: ' + str(view))
    return view


def resolve_limits(limits=None):
    result = dict(DEFAULT_LIMITS)
    if limits is not None:
        unknown = set(limits) - set(result)
        if unknown:
            raise ValueError('unknown layered harness limit: ' + ', '.join(sorted(unknown)))
        for key, value in limits.items():
            if isinstance(value, bool) or type(value) is not int or value <= 0:
                raise ValueError('positive integer limit required: ' + key)
            result[key] = value
    return result


def role_definition(role_id):
    if role_id not in ROLE_DEFINITIONS:
        raise ValueError('unknown layered role: ' + str(role_id))
    return copy.deepcopy(ROLE_DEFINITIONS[role_id])


def _schema_document(value):
    return dict(value, **{'$schema': 'https://json-schema.org/draft/2020-12/schema'})


def _obj(properties, required=None):
    return dict(type='object', additionalProperties=False, properties=properties,
                required=list(properties) if required is None else list(required))


def _arr(items, limit):
    return dict(type='array', items=items, maxItems=limit)


def _text(limits, min_length=1, max_chars=None):
    return dict(type='string', minLength=min_length,
                maxLength=limits['max_text_chars'] if max_chars is None else max_chars)


def _identifier():
    return {'type': 'string', 'minLength': 1, 'maxLength': 128,
            'pattern': '^[A-Za-z0-9][A-Za-z0-9_.:-]*$'}


def _target():
    return {'type': 'string', 'minLength': 1, 'maxLength': 1024}


def _relpath(limits):
    return {'type': 'string', 'minLength': 1, 'maxLength': limits['max_path_chars'],
            'pattern': r'^(?!/)(?!.*\\)[^\x00]+$'}


def _is_sensitive_path(path):
    parts = str(path).split('/')
    name = parts[-1].lower()
    if any(part == '.git' for part in parts):
        return True
    if name == '.env' or name.startswith('.env.'):
        return True
    if name.endswith(('.pem', '.key', '.p12', '.pfx')) or name in {'id_rsa', 'id_ed25519', 'credentials', 'credentials.json'}:
        return True
    return False


def _safe_path(path, limits, role='path'):
    if not isinstance(path, str) or not path or len(path) > limits['max_path_chars']:
        raise LayeredSchemaError(role, 'relative path must be a bounded nonempty string')
    if '\x00' in path or '\\' in path or path.startswith('/'):
        raise LayeredSchemaError(role, 'relative POSIX path required', path=path)
    parts = path.split('/')
    if any(part in {'', '.', '..'} for part in parts):
        raise LayeredSchemaError(role, 'dot, empty or traversal path segment is not allowed', path=path)
    if _is_sensitive_path(path):
        raise PermissionError('sensitive path is not accessible to layered roles: ' + path)
    return path


def _jsonschema_error(schema_name, error):
    return SchemaError(schema_name, error)


def _selected_kind_branch(document, value):
    """Select one oneOf branch by its kind const for concrete diagnostics."""
    if not isinstance(document, Mapping) or not isinstance(value, Mapping):
        return document
    branches = document.get('oneOf')
    if not isinstance(branches, list):
        return document
    kind = value.get('kind')
    if not isinstance(kind, str):
        return document
    matched = []
    for branch in branches:
        if not isinstance(branch, Mapping):
            continue
        kind_schema = ((branch.get('properties') or {}).get('kind') or {})
        if kind_schema.get('const') == kind or (
                isinstance(kind_schema.get('enum'), list) and kind in kind_schema['enum']):
            matched.append(branch)
    if len(matched) != 1:
        return document
    selected = copy.deepcopy(matched[0])
    if '$defs' in document:
        selected.setdefault('$defs', copy.deepcopy(document['$defs']))
    return selected


def _validate_against(schema_name, document, value):
    selected = _selected_kind_branch(document, value)
    errors = sorted(
        Draft202012Validator(selected).iter_errors(value),
        key=lambda e: (-len(list(e.absolute_path)), str(e.path), e.message),
    )
    if errors:
        raise _jsonschema_error(schema_name, errors[0])


def _digest_or_none(value):
    if value is None:
        return None
    try:
        return digest(value)
    except (TypeError, ValueError):
        return None


def _context_fill_record(field, action, value, previous=None):
    row = {'field': field, 'action': action, 'value_digest': digest(value)}
    if previous is not None:
        row['previous_digest'] = digest(previous)
    return row


def _set_echo_field(container, key, value, field, fills, *, replace_conflict=True):
    present = key in container
    current = container.get(key)
    if present and current == value:
        return False
    if present and not replace_conflict:
        return False
    action = 'replaced_context_owned_conflict' if present else 'filled_missing'
    container[key] = copy.deepcopy(value)
    fills.append(_context_fill_record(field, action, value,
                                     current if present else None))
    return True


def fill_role_context_defaults(role_id, value, projection=None, limits=None,
                               view='legacy'):
    """Fill deterministic, context-owned echo fields before validation.

    Returns ``(filled_value, fills)``.  Semantic choices are never repaired.
    In legacy mode existing replacement behaviour is retained byte-for-byte; in
    lw/0.1 mode only missing deterministic echo fields are filled and any
    conflicting echo is rejected instead of silently rewritten.
    """
    view = normalize_view(view)
    projection = projection if isinstance(projection, Mapping) else {}
    if not isinstance(value, Mapping):
        return copy.deepcopy(value), []
    kind = value.get('kind')
    if role_id == 'L2' and kind == BEHAVIOR_PLAN_KIND:
        if view != LEGACY_VIEW:
            # A v1 plan under lw/0.1 is a version switch; do not fill or repair it.
            return copy.deepcopy(dict(value)), []
        return fill_behavior_plan_context(value, projection=projection, limits=limits)
    filled = copy.deepcopy(dict(value))
    fills = []
    node_id = (projection.get('node_id')
               if isinstance(projection.get('node_id'), str) else None)

    def echo(container, key, expected, field):
        present = key in container
        current = container.get(key)
        if present and current == expected:
            return
        if present and view == LIGHTWEIGHT_VIEW:
            raise LayeredSchemaError(
                role_id, 'echo field conflicts with projection: ' + key,
                code='LAYERED_ECHO_CONFLICT', field=field,
                expected=expected, actual=current)
        _set_echo_field(container, key, expected, field, fills,
                        replace_conflict=True)

    if role_id in ('L2', 'L3') and node_id and kind in {
            'l2_natural_plan', 'l2_need_context', 'l3_local_edit', 'l3_need_context'}:
        echo(filled, 'target', node_id, '$.target')
    if role_id == 'L2' and kind == 'l2_natural_plan':
        echo(filled, 'schema_version', 'l2_natural_plan_v1', '$.schema_version')
    if role_id == 'L3' and kind == 'l3_local_edit':
        path = projection.get('path') if isinstance(projection.get('path'), str) else None
        base_hash = (projection.get('base_hash')
                     if isinstance(projection.get('base_hash'), str) else None)
        if base_hash is None:
            handoff = projection.get('plan_handoff')
            boundary = handoff.get('edit_boundary') if isinstance(handoff, Mapping) else None
            if isinstance(boundary, Mapping) and isinstance(boundary.get('base_hash'), str):
                base_hash = boundary['base_hash']
        if path:
            echo(filled, 'path', path, '$.path')
        if base_hash:
            echo(filled, 'base_hash', base_hash, '$.base_hash')
    return filled, fills

def _context_fill_summary(fills):
    if not fills:
        return None
    return {
        'applied': copy.deepcopy(list(fills)),
        'count': len(fills),
        'traceable': True,
        'training_eligible': False,
    }


# ---------------------------------------------------------------------------
# Narrow per-layer schemas


def _l0_tool_argument_schemas(limits):
    return {
        'repo_overview': _obj({'max_files': {'type': 'integer', 'minimum': 1,
                                             'maximum': limits['max_scan_files']}}, []),
        'find_symbol': _obj({
            'symbol': {'type': 'string', 'minLength': 1, 'maxLength': 256},
            'kind': {'enum': ['any', 'function', 'class', 'method', 'text']},
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': limits['max_array_items']},
        }, ['symbol']),
        'read_region': _obj({
            'path': _relpath(limits),
            'start_line': {'type': 'integer', 'minimum': 1},
            'end_line': {'type': 'integer', 'minimum': 1},
        }, ['path', 'start_line', 'end_line']),
        'find_references': _obj({
            'symbol': {'type': 'string', 'minLength': 1, 'maxLength': 256},
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': limits['max_array_items']},
        }, ['symbol']),
        'ask_user': _obj({
            'question': _text(limits),
            'options': _arr(_text(limits), limits['max_array_items']),
        }, ['question']),
    }


def _l0_output_schema(limits=None):
    limits = resolve_limits(limits)
    args = _l0_tool_argument_schemas(limits)
    branches = [
        _obj({'kind': {'const': 'l0_tool_call'}, 'call_id': _identifier(), 'tool': {'const': name},
              'arguments': args[name]}, ['kind', 'call_id', 'tool', 'arguments'])
        for name in L0_TOOL_NAMES
    ]
    finding = _obj({
        'path': _relpath(limits),
        'line': {'type': 'integer', 'minimum': 1},
        'symbol': {'type': 'string', 'minLength': 1, 'maxLength': 256},
        'note': _text(limits),
    }, ['path', 'note'])
    branches.append(_obj({
        'kind': {'const': 'l0_handoff'}, 'target': _target(),
        'summary': _text(limits), 'findings': _arr(finding, limits['max_array_items']),
    }, ['kind', 'target', 'summary', 'findings']))
    # Lightweight L0 interaction terminals. They never add or change the five tools.
    branches.append(_obj({
        'kind': {'const': 'l0_reply'}, 'target': _target(), 'reply': _text(limits),
    }, ['kind', 'target', 'reply']))
    branches.append(_obj({
        'kind': {'const': 'l0_triage'}, 'target': _target(),
        'request_class': {'const': 'NON_PROGRAMMING'},
        'route': {'enum': ['ANSWER_IN_L0', 'ASK_USER', 'DECLINE']},
        'reason': _text(limits), 'response': _text(limits),
    }, ['kind', 'target', 'request_class', 'route', 'reason', 'response']))
    branches.append(_obj({
        'kind': {'const': 'l0_final_delivery'}, 'target': _target(),
        'status': {'enum': ['DELIVERED', 'PARTIAL', 'BLOCKED']},
        'summary': _text(limits), 'result': _text(limits),
        'limitations': _arr(_text(limits), limits['max_array_items']),
    }, ['kind', 'target', 'status', 'summary', 'result']))
    return _schema_document({'oneOf': branches})


def _l1_output_schema(limits=None):
    limits = resolve_limits(limits)
    text = _text(limits)
    defs = {
        'hole_id': {'type': 'string', 'minLength': 1, 'maxLength': 64,
                    'pattern': '^[A-Za-z][A-Za-z0-9_-]*$'},
        'hole_ref': _obj({'hole': {'$ref': '#/$defs/hole_id'}}),
        'l1_type': {'oneOf': [
            _obj({'builtin': {'enum': sorted(BUILTINS)}}),
            _obj({'unknown': {'const': True}}),
            _obj({'list': {'$ref': '#/$defs/l1_type'}}),
            _obj({'optional': {'$ref': '#/$defs/l1_type'}}),
            _obj({'type_ref': {'type': 'string', 'minLength': 1, 'maxLength': 256}}),
            {'$ref': '#/$defs/hole_ref'},
        ]},
        'predicate': {'oneOf': [
            _obj({'predicate': text,
                  'refs': _arr({'type': 'string', 'minLength': 1, 'maxLength': 256}, limits['max_array_items'])},
                 ['predicate']),
            {'$ref': '#/$defs/hole_ref'},
        ]},
        'effect': {'oneOf': [
            _obj({'effect': text, 'target': {'type': 'string', 'minLength': 1, 'maxLength': 512}}, ['effect']),
            {'$ref': '#/$defs/hole_ref'},
        ]},
        'goal': {'oneOf': [
            _obj({'statement': text, 'obligations': _arr(text, limits['max_array_items'])}, ['statement']),
            {'$ref': '#/$defs/hole_ref'},
        ]},
        'input': _obj({'name': {'type': 'string', 'minLength': 1, 'maxLength': 128},
                       'type': {'$ref': '#/$defs/l1_type'}}, ['name', 'type']),
        'contract': _obj({
            'inputs': {'oneOf': [_arr({'$ref': '#/$defs/input'}, limits['max_array_items']),
                                 {'$ref': '#/$defs/hole_ref'}]},
            'output': {'$ref': '#/$defs/l1_type'},
            'requires': {'oneOf': [_arr({'$ref': '#/$defs/predicate'}, limits['max_array_items']),
                                   {'$ref': '#/$defs/hole_ref'}]},
            'ensures': {'oneOf': [_arr({'$ref': '#/$defs/predicate'}, limits['max_array_items']),
                                  {'$ref': '#/$defs/hole_ref'}]},
            'effects': {'oneOf': [_arr({'$ref': '#/$defs/effect'}, limits['max_array_items']),
                                  {'$ref': '#/$defs/hole_ref'}]},
        }, ['inputs', 'output', 'requires', 'ensures', 'effects']),
        'hole_def': _obj({
            'id': {'$ref': '#/$defs/hole_id'},
            'kind': {'enum': ['goal', 'contract', 'input', 'output', 'type', 'precondition',
                              'postcondition', 'effect', 'operation', 'implementation', 'decision', 'unknown']},
            'description': text,
            'question': text,
            'blocking': {'type': 'boolean'},
            'acceptance': text,
        }, ['id', 'kind', 'description', 'blocking']),
    }
    return _schema_document({
        'type': 'object', 'additionalProperties': False,
        'required': ['kind', 'target', 'goal', 'contract', 'holes'],
        'properties': {
            'kind': {'const': 'l1_formal_goal_contract'},
            'target': _target(),
            'goal': {'$ref': '#/$defs/goal'},
            'contract': {'oneOf': [{'$ref': '#/$defs/contract'}, {'$ref': '#/$defs/hole_ref'}]},
            'holes': _arr({'$ref': '#/$defs/hole_def'}, limits['max_hole_defs']),
            'assumptions': _arr(text, limits['max_array_items']),
        },
        '$defs': defs,
    })


def _workspace_plan_schema(allowed_primitives=None):
    workspace = parse((ROOT / 'schemas/workspace_action_v012.schema.json').read_text())
    implement = next(rule['then']['properties']['params'] for rule in workspace['allOf']
                     if rule['if']['properties']['action'].get('const') == 'IMPLEMENT')
    plan = next(copy.deepcopy(branch) for branch in implement['properties']['plan']['oneOf']
                if branch['properties']['kind'].get('const') == 'primitives')
    if allowed_primitives is not None:
        enum = sorted(set(allowed_primitives))
        plan['properties']['steps']['items']['properties']['primitive'] = {'type': 'string', 'enum': enum}
    return plan, copy.deepcopy(workspace.get('$defs', {}))


def _gap_schema(limits, categories):
    return _obj({
        'category': {'enum': list(categories)},
        'description': _text(limits),
        'missing': _arr(_text(limits), limits['max_array_items']),
        'needed_from': {'enum': ['L0', 'L1', 'L2', 'L3', 'user', 'runtime', 'external']},
        'evidence': _arr(_text(limits), limits['max_array_items']),
    }, ['category', 'description'])


def _gap_message_schema(role_id, target_schema, limits):
    return _obj({
        'kind': {'const': role_id.lower() + '_need_context'},
        'target': copy.deepcopy(target_schema),
        'status': {'enum': list(GAP_STATUSES)},
        'gap': _gap_schema(limits, GAP_CATEGORIES[role_id]),
    }, ['kind', 'target', 'status', 'gap'])


def _lightweight_candidate_ids(projection):
    if not isinstance(projection, Mapping):
        return None
    candidates = projection.get('candidates')
    if not isinstance(candidates, Mapping):
        return None
    ids = []
    for row in candidates.values():
        if not isinstance(row, Mapping):
            continue
        permission = lw._permission_for(row)
        if permission is None:
            continue
        if (permission['formal_candidate'] and not permission['reference_only']
                and permission['plan_reference_allowed'] and not permission['conflict']):
            identifier = row.get('id')
            if isinstance(identifier, str) and identifier and identifier not in ids:
                ids.append(identifier)
    return ids


def _l2_lightweight_output_schema(projection=None, limits=None):
    limits = resolve_limits(limits)
    has_projection = isinstance(projection, Mapping)
    projection = projection if has_projection else {}
    node_id = (projection.get('node_id')
               if isinstance(projection.get('node_id'), str) and projection.get('node_id') else None)
    symbol_scope = projection.get('symbol_scope') if isinstance(projection.get('symbol_scope'), Mapping) else None
    bcs = projection.get('bcs') if isinstance(projection.get('bcs'), Mapping) else None
    symbols = None
    if symbol_scope is not None:
        symbols = [row.get('id') for row in (symbol_scope.get('external') or [])
                   if isinstance(row, Mapping) and isinstance(row.get('id'), str)]
    elif bcs is not None and isinstance(bcs.get('inputs'), Mapping):
        symbols = list(bcs['inputs'].keys())

    bir = bir_body(symbols)
    defs = bir.pop('$defs')
    primitive_ids = _lightweight_candidate_ids(projection)
    plan, workspace_defs = _workspace_plan_schema(primitive_ids)
    for key, value in workspace_defs.items():
        if key in defs and defs[key] != value:
            raise RuntimeError('incompatible frozen schema definition: ' + key)
        defs[key] = value
    for key, value in lw.schema_defs(limits).items():
        if key in defs and defs[key] != value:
            raise RuntimeError('incompatible lightweight schema definition: ' + key)
        defs[key] = value
    profile_type = core_defs()['profile_type']
    if 'profile_type' in defs and defs['profile_type'] != profile_type:
        raise RuntimeError('incompatible frozen schema definition: profile_type')
    defs.setdefault('profile_type', profile_type)

    if node_id is not None:
        bir['properties']['target'] = {'const': node_id}
    if bcs is not None and isinstance(bcs.get('goal'), str) and bcs.get('goal'):
        # Compact BCS carries the goal; no BIR function is inferred from it.
        pass
    target_schema = {'const': node_id} if node_id is not None else _target()
    primitive_schema = ({'type': 'string', 'enum': sorted(set(primitive_ids))}
                        if primitive_ids is not None
                        else {'type': 'string', 'minLength': 1, 'maxLength': 256})
    bind = _obj({
        'kind': {'const': 'l2_primitive_bind'},
        'target': copy.deepcopy(target_schema),
        'primitive': copy.deepcopy(primitive_schema),
    }, ['kind', 'target', 'primitive'])
    plan_message = _obj({
        'kind': {'const': 'l2_primitive_plan'},
        'candidate_id': _identifier(),
        'target': copy.deepcopy(target_schema),
        'plan': plan,
    }, ['kind', 'candidate_id', 'target', 'plan'])
    compact_plan = lw.plan_branch(limits=limits)
    gap_message = _gap_message_schema('L2', target_schema, limits)
    return _schema_document({'oneOf': [bir, bind, plan_message, compact_plan, gap_message],
                             '$defs': defs})


def _l2_output_schema(projection=None, limits=None, view='legacy'):
    view = normalize_view(view)
    if view == LIGHTWEIGHT_VIEW:
        return _l2_lightweight_output_schema(projection, limits)
    limits = resolve_limits(limits)
    has_projection = isinstance(projection, dict)
    projection = projection if has_projection else {}
    node_id = projection.get('node_id') if isinstance(projection.get('node_id'), str) and projection.get('node_id') else None
    bcs = projection.get('bcs') if isinstance(projection.get('bcs'), dict) else None
    symbols = None
    if bcs is not None and 'symbols' in bcs:
        symbols = list(bcs.get('symbols') or [])
    primitives = (list(projection.get('primitives') or [])
                  if 'primitives' in projection else None)

    bir = bir_body(symbols)
    defs = bir.pop('$defs')
    plan, workspace_defs = _workspace_plan_schema(primitives)
    for key, value in workspace_defs.items():
        if key in defs and defs[key] != value:
            raise RuntimeError('incompatible frozen schema definition: ' + key)
        defs[key] = value
    # ``bir_body`` already supplies the frozen core profile_type definition
    # reused by primitive_suggestion items inside a lightweight behavior plan.
    profile_type = core_defs()['profile_type']
    if 'profile_type' in defs and defs['profile_type'] != profile_type:
        raise RuntimeError('incompatible frozen schema definition: profile_type')
    defs.setdefault('profile_type', profile_type)

    if node_id is not None:
        bir['properties']['target'] = {'const': node_id}
    if bcs is not None and isinstance(bcs.get('function'), str) and bcs.get('function'):
        bir['properties']['function'] = {'const': bcs['function']}

    target_schema = {'const': node_id} if node_id is not None else _target()
    primitive_schema = ({'type': 'string', 'enum': sorted(set(primitives))} if primitives is not None
                        else {'type': 'string', 'minLength': 1, 'maxLength': 256})
    bind = _obj({
        'kind': {'const': 'l2_primitive_bind'},
        'target': copy.deepcopy(target_schema),
        'primitive': copy.deepcopy(primitive_schema),
    }, ['kind', 'target', 'primitive'])
    plan_message = _obj({
        'kind': {'const': 'l2_primitive_plan'},
        'candidate_id': _identifier(),
        'target': copy.deepcopy(target_schema),
        'plan': plan,
    }, ['kind', 'candidate_id', 'target', 'plan'])
    allowed_for_plan = (sorted(set(primitives)) if primitives is not None
                        else ([] if has_projection else None))
    behavior_plan = behavior_plan_branch(
        target=node_id, allowed_primitives=allowed_for_plan, limits=limits)
    gap_message = _gap_message_schema('L2', target_schema, limits)
    return _schema_document({'oneOf': [bir, bind, plan_message, behavior_plan, gap_message],
                             '$defs': defs})


def _l3_output_schema(projection=None, limits=None, view='legacy'):
    view = normalize_view(view)
    limits = resolve_limits(limits)
    projection = projection if isinstance(projection, dict) else {}
    node_id = projection.get('node_id') if isinstance(projection.get('node_id'), str) and projection.get('node_id') else None
    target_schema = {'const': node_id} if node_id is not None else _target()
    path_schema = _relpath(limits)
    if isinstance(projection.get('path'), str) and projection.get('path'):
        path_schema = {'const': projection['path']}
    region = projection.get('region') if isinstance(projection.get('region'), dict) else None
    start_min = 1
    end_max = None
    if region and type(region.get('start_line')) is int and type(region.get('end_line')) is int:
        start_min = region['start_line']
        end_max = region['end_line']
    start_schema = {'type': 'integer', 'minimum': start_min}
    end_schema = {'type': 'integer', 'minimum': start_min}
    if end_max is not None:
        end_schema['maximum'] = end_max
    code = {'type': 'string', 'maxLength': limits['max_code_chars']}
    nonempty_code = {'type': 'string', 'minLength': 1, 'maxLength': limits['max_code_chars']}
    base_hash = projection.get('base_hash') if isinstance(projection.get('base_hash'), str) else None
    common = {
        'kind': {'const': 'l3_local_edit'},
        'target': copy.deepcopy(target_schema),
        'path': path_schema,
        'start_line': start_schema,
        'end_line': end_schema,
        'replacement': code,
        'base_hash': ({'const': base_hash} if base_hash is not None
                      else {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}),
        'plan_fidelity': plan_fidelity_schema(limits),
    }
    patch_required = ['kind', 'target', 'path', 'mode', 'start_line', 'end_line', 'original', 'replacement']
    fim_required = ['kind', 'target', 'path', 'mode', 'start_line', 'end_line', 'prefix', 'suffix', 'replacement']
    plan_handoff = projection.get('plan_handoff')
    require_fidelity = (isinstance(plan_handoff, dict) and plan_handoff.get('require_fidelity') is True)
    if view == LIGHTWEIGHT_VIEW:
        require_fidelity = require_fidelity or projection.get('require_fidelity') is True
    if require_fidelity:
        patch_required.append('plan_fidelity')
        fim_required.append('plan_fidelity')
    accountability_ids = projection.get('accountability_ids')
    if (view == LIGHTWEIGHT_VIEW and isinstance(accountability_ids, list)
            and accountability_ids):
        for field in ('adopted', 'adapted', 'not_adopted'):
            common['plan_fidelity']['properties'][field]['items']['properties']['id'] = {
                'enum': copy.deepcopy(accountability_ids)}
    if base_hash is not None:
        patch_required.append('base_hash')
        fim_required.append('base_hash')
    patch = _obj(dict(copy.deepcopy(common), mode={'const': 'patch'}, original=copy.deepcopy(nonempty_code)),
                 patch_required)
    fim = _obj(dict(copy.deepcopy(common), mode={'const': 'fim'},
                    prefix=copy.deepcopy(nonempty_code), suffix=copy.deepcopy(nonempty_code)),
               fim_required)
    gap_message = _gap_message_schema('L3', target_schema, limits)
    return _schema_document({'oneOf': [patch, fim, gap_message]})

def _upstream_schema(source_role, limits):
    roles = (source_role,) if isinstance(source_role, str) else tuple(source_role)
    if not roles:
        raise ValueError('upstream schema requires at least one role')
    from_role = {'const': roles[0]} if len(roles) == 1 else {'enum': list(roles)}
    return _obj({
        'from_role': from_role,
        'message': {'type': 'object', 'additionalProperties': True, 'maxProperties': limits['max_array_items']},
    }, ['from_role', 'message'])


def _feedback_schema(limits):
    return _arr(_obj({
        'code': {'type': 'string', 'minLength': 1, 'maxLength': 128},
        'message': _text(limits),
    }, []), limits['max_array_items'])


def _nullable(schema):
    value = copy.deepcopy(schema)
    if isinstance(value.get('type'), str):
        value['type'] = [value['type'], 'null']
    elif isinstance(value.get('type'), list) and 'null' not in value['type']:
        value['type'] = value['type'] + ['null']
    return value


def _primitive_compat_entry_schema(limits, *, sub_behavior=False):
    text = _text(limits)
    properties = {
        'scope': {'enum': ['whole_task', 'sub_behavior']},
        'status': {'enum': ['PASS', 'FAIL', 'UNKNOWN']},
        'reason_code': _text(limits, max_chars=128),
        'reason': _text(limits, min_length=0),
        'contract_available': {'type': 'boolean'},
        'authority': {'enum': ['executor_contract', 'executor_bind', 'declared_types', 'none']},
        'binding_authorized': {'const': False},
        'executable': {'const': False},
    }
    if sub_behavior:
        properties.update({
            'behavior_id': _text(limits, max_chars=256),
            'matched_terms': _arr(text, limits['max_array_items']),
            'lexical_overlap': {'type': 'boolean'},
            'compatibility_basis': {'enum': ['executor_contract', 'declared_types', 'none']},
        })
    return _obj(properties)


def _primitive_candidate_schema(limits):
    text = _text(limits)
    hash_text = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    object_any = {'type': 'object', 'additionalProperties': True}
    schema = _obj({
        'id': text,
        'rank': {'type': 'integer', 'minimum': 1},
        'retriever': text,
        'score': {'type': 'number'},
        'matched_terms': _arr(text, limits['max_array_items']),
        # Optional core_v1 cache identity; absent on legacy projections.
        'cache_identity': hash_text,
        'revision': {'type': ['integer', 'string']},
        'description': _text(limits, min_length=0),
        'description_truncated': {'type': 'boolean'},
        'inputs': _arr(object_any, limits['max_array_items']),
        'output': copy.deepcopy(object_any),
        'preconditions': _arr(text, limits['max_array_items']),
        'postconditions': _arr(text, limits['max_array_items']),
        'contracts': copy.deepcopy(object_any),
        'effects': _arr(text, limits['max_array_items']),
        'obligations': _arr(text, limits['max_array_items']),
        'tags': _arr(text, limits['max_array_items']),
        'environment': copy.deepcopy(object_any),
        'state': copy.deepcopy(object_any),
        'variant': copy.deepcopy(object_any),
        'candidate_class': {'enum': ['formal_candidate', 'reference_candidate', 'suggestion']},
        'permission': _obj({
            'formal_candidate': {'type': 'boolean'},
            'reference_only': {'type': 'boolean'},
            'plan_reference_allowed': {'type': 'boolean'},
            'binding_authorized': {'const': False},
            'executable': {'const': False},
            'mutually_exclusive': {'const': True},
        }, ['formal_candidate', 'reference_only', 'plan_reference_allowed',
            'binding_authorized', 'executable', 'mutually_exclusive']),
        'binding_authorized': {'const': False},
        'executable': {'const': False},
        'runtime_revalidation_required': {'const': True},
        'compatibility': _obj({
            'status': {'enum': ['PASS', 'FAIL', 'UNKNOWN']},
            'scope': {'enum': ['whole_task', 'sub_behavior', 'execution_gate']},
            'whole_task': _primitive_compat_entry_schema(limits),
            'sub_behaviors': _arr(_primitive_compat_entry_schema(limits, sub_behavior=True),
                                  limits['max_array_items']),
            'hard_blockers': _arr(_obj({'code': _text(limits, max_chars=128), 'detail': text}), limits['max_array_items']),
        }),
    })
    # core_v1 adds this optional identity; legacy projections omit it.
    schema['required'] = [key for key in schema['required'] if key != 'cache_identity']
    return schema


def _retrieval_snapshot_schema(limits):
    hash_text = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    return _obj({
        'digest': hash_text,
        'count': {'type': 'integer', 'minimum': 0},
        'expected_digest': _nullable(copy.deepcopy(hash_text)),
        'snapshot_matches_expected': {'type': ['boolean', 'null']},
    }, ['digest', 'count'])


def _primitive_retrieval_evidence_schema(limits):
    text = _text(limits)
    hash_text = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    string_list = _arr(text, limits['max_array_items'])
    query = _obj({
        'text': _text(limits, min_length=0),
        'digest': hash_text,
        'length': {'type': 'integer', 'minimum': 0},
        'truncated': {'type': 'boolean'},
        'expanded_digest': hash_text,
        # D core_v1 query metadata; absent on legacy evidence blobs.
        'policy': {'enum': ['legacy', 'core_v1']},
        'core_terms': string_list,
        'expansions': _arr(_obj({'phrase': text, 'terms': _arr(text, limits['max_array_items'])}),
                           limits['max_array_items']),
        'sources': _arr(_obj({
            'kind': text,
            'length': {'type': 'integer', 'minimum': 0},
            'original_length': {'type': 'integer', 'minimum': 0},
            'truncated': {'type': 'boolean'},
        }), limits['max_array_items']),
    })
    query['required'] = [key for key in query['required']
                         if key not in {'policy', 'core_terms'}]
    ranking = _obj({
        'lexical_matches': {'type': 'integer', 'minimum': 0},
        'raw_count': {'type': 'integer', 'minimum': 0},
        'ranked_ids': string_list,
        'filtered': _arr(_obj({
            'id': text,
            'rank': {'type': 'integer', 'minimum': 1},
            'revision': _nullable({'type': ['integer', 'string']}),
            'reasons': _arr(_text(limits, max_chars=128), limits['max_array_items']),
        }), limits['max_array_items']),
        'filtered_reasons': {
            'type': 'object',
            'propertyNames': _text(limits, max_chars=128),
            'additionalProperties': {'type': 'integer', 'minimum': 0},
            'maxProperties': limits['max_array_items'],
        },
        'kept_count': {'type': 'integer', 'minimum': 0},
    })
    ranking['required'] = [key for key in ranking['required']
                           if key not in {'raw_count', 'filtered_reasons'}]
    injection = _obj({
        'requested_top_n': {'type': 'integer', 'minimum': 1, 'maximum': 64},
        'injected_ids': string_list,
        'formal_ids': string_list,
        'reference_ids': string_list,
        'reference_count': {'type': 'integer', 'minimum': 0},
        'plan_ref_count': {'type': 'integer', 'minimum': 0},
        'suggestions': {'type': 'integer', 'minimum': 0},
        'returned_count': {'type': 'integer', 'minimum': 0},
        'truncated': {'type': 'boolean'},
        'truncation_reason': _nullable({'type': 'string'}),
        'top_n_omitted_count': {'type': 'integer', 'minimum': 0},
        'context_omitted_count': {'type': 'integer', 'minimum': 0},
        'omitted_count': {'type': 'integer', 'minimum': 0},
        'omitted_ids': string_list,
        'abstained': {'type': 'boolean'},
        'abstain_reason_code': _nullable({'type': 'string'}),
        'abstain_reason': _nullable({'type': 'string'}),
    })
    injection['required'] = [key for key in injection['required']
                             if key not in {'reference_count', 'plan_ref_count'}]
    return _obj({
        'schema': text,
        'retriever': text,
        'top_n': {'type': 'integer', 'minimum': 1, 'maximum': 64},
        'max_chars': {'type': 'integer', 'minimum': 1024},
        'min_score': {'type': 'number', 'minimum': 0},
        'query': query,
        'catalog': _retrieval_snapshot_schema(limits),
        'providers': _retrieval_snapshot_schema(limits),
        'executor': _obj({'snapshot_digest': _nullable(copy.deepcopy(hash_text))}),
        'ranking': ranking,
        'injection': injection,
        'binding_authorized': {'const': False},
        'execution_eligible': {'const': False},
        'training_eligible': {'const': False},
        'score_is_evidence': {'const': False},
    })


def _primitive_projection_schema(limits):
    return _obj({
        'schema': {'const': 'primitive_projection_v1'},
        'formal_candidates': _arr(_primitive_candidate_schema(limits), limits['max_array_items']),
        'reference_candidates': _arr(_primitive_candidate_schema(limits), limits['max_array_items']),
        'suggestions': _arr({'type': 'object', 'additionalProperties': True}, limits['max_array_items']),
        'evidence': _primitive_retrieval_evidence_schema(limits),
    })


def _symbol_scope_schema(limits):
    text = _text(limits)
    return _obj({
        'external': _arr(_obj({
            'id': text,
            'name': text,
            'evidence': text,
        }), limits['max_array_items']),
        'local_policy': _obj({
            'behavior_output_ids': {'const': 'l2_may_introduce'},
            'strict_bir': {'const': 'bcs_external_only'},
            'l3_implementation_locals': {'const': 'l3_owned'},
        }),
    })


def external_symbol_scope(symbols, *, evidence='bcs'):
    """Describe external symbols separately from L2/L3 internal local IDs."""
    if not isinstance(symbols, (list, tuple)):
        raise TypeError('external symbols must be a list or tuple')
    external = []
    seen = set()
    for symbol in symbols:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError('external symbol IDs must be non-empty strings')
        symbol = symbol.strip()
        if symbol in seen:
            continue
        seen.add(symbol)
        name = symbol.rsplit('/sym:', 1)[-1] if '/sym:' in symbol else symbol.rsplit(':', 1)[-1]
        external.append(dict(id=symbol, name=name or symbol, evidence=evidence))
    return dict(
        external=external,
        local_policy=dict(
            behavior_output_ids='l2_may_introduce',
            strict_bir='bcs_external_only',
            l3_implementation_locals='l3_owned',
        ),
    )


def signature_parameters(signature):
    """Extract external parameter names from a Python-style signature.

    Task fixtures use Python-compatible annotations; parsing with ``ast``
    avoids mistaking commas inside ``dict[str, int]`` for parameter boundaries.
    """
    if not isinstance(signature, str) or not signature.strip():
        return []
    try:
        tree = ast.parse('def _signature_probe(' + signature + '):\n    pass\n')
    except SyntaxError:
        names, depth, start = [], 0, 0
        for index, char in enumerate(signature + ','):
            if char in '[({':
                depth += 1
            elif char in '])}':
                depth = max(0, depth - 1)
            elif char == ',' and depth == 0:
                name = signature[start:index].split(':', 1)[0].strip()
                if name:
                    names.append(name)
                start = index + 1
        return names
    function = tree.body[0]
    return [argument.arg for argument in function.args.args]


def _lightweight_candidates_schema(limits):
    candidate = _primitive_candidate_schema(limits)
    # Reuse the exact restricted field set from the retrieval projection, but
    # only id is structurally mandatory; absent optional fields stay absent.
    candidate['required'] = ['id']
    return {
        'type': 'object',
        'propertyNames': lw.id_schema(),
        'additionalProperties': candidate,
        'maxProperties': min(64, limits['max_array_items']),
    }


def _lightweight_region_schema():
    return _obj({
        'start_line': {'type': 'integer', 'minimum': 1},
        'end_line': {'type': 'integer', 'minimum': 1},
    }, ['start_line', 'end_line'])


def _projection_schema(role_id, limits, view='legacy'):
    limits = resolve_limits(limits)
    view = normalize_view(view)
    # L0/L1 input shapes are unchanged in both views.
    if view == LIGHTWEIGHT_VIEW and role_id in ('L0', 'L1'):
        view = LEGACY_VIEW
    if view == LIGHTWEIGHT_VIEW and role_id == 'L2':
        return _schema_document({
            'type': 'object', 'additionalProperties': False,
            'required': ['node_id', 'bcs', 'symbol_scope', 'candidates'],
            'properties': {
                'node_id': _target(),
                'bcs': lw.bcs_branch(limits=limits),
                'symbol_scope': _symbol_scope_schema(limits),
                'candidates': _lightweight_candidates_schema(limits),
                'feedback': _feedback_schema(limits),
            },
            '$defs': lw.schema_defs(limits),
        })
    if view == LIGHTWEIGHT_VIEW and role_id == 'L3':
        return _schema_document({
            'type': 'object', 'additionalProperties': False,
            'required': ['node_id', 'bcs', 'plan'],
            'properties': {
                'node_id': _target(),
                'task': _text(limits),
                'source_context': _text(limits),
                'bcs': lw.bcs_branch(limits=limits),
                'plan': lw.plan_branch(limits=limits),
                'symbol_scope': _symbol_scope_schema(limits),
                'candidates': _lightweight_candidates_schema(limits),
                'feedback': _feedback_schema(limits),
                'path': _relpath(limits),
                'region': _lightweight_region_schema(),
                'base_hash': {'type': 'string', 'pattern': '^[a-f0-9]{64}$'},
                'require_fidelity': {'type': 'boolean'},
                'accountability_ids': _arr(lw.id_schema(), limits['max_array_items']),
                'plan_handoff': {'oneOf': [
                    l3_plan_handoff_schema(limits),
                    view_handoff_schema(limits),
                ]},
            },
            '$defs': lw.schema_defs(limits),
        })
    text = _text(limits)
    constraints = _arr(text, limits['max_array_items'])
    if role_id == 'L0':
        repo = _obj({'label': text, 'files': _arr(_relpath(limits), limits['max_array_items'])}, ['label'])
        return _schema_document({
            'type': 'object', 'additionalProperties': False,
            'required': ['node_id', 'request'],
            'properties': {
                'node_id': _target(), 'request': text, 'constraints': constraints, 'repo': repo,
                'upstream': _upstream_schema('L1', limits),
            },
        })
    if role_id == 'L1':
        return _schema_document({
            'type': 'object', 'additionalProperties': False,
            'required': ['node_id', 'task'],
            'properties': {
                'node_id': _target(), 'task': text, 'constraints': constraints,
                'context': text, 'upstream': _upstream_schema(('L0', 'L2'), limits),
            },
        })
    if role_id == 'L2':
        bcs = _obj({
            'function': {'type': 'string', 'minLength': 1, 'maxLength': 256},
            'symbols': _arr({'type': 'string', 'minLength': 1, 'maxLength': 256}, limits['max_array_items']),
        }, [])
        primitive_permissions = _obj({
            'authorized_plan_refs': _arr({'type': 'string', 'minLength': 1, 'maxLength': 256}, limits['max_array_items']),
            'formal_candidate_ids': _arr({'type': 'string', 'minLength': 1, 'maxLength': 256}, limits['max_array_items']),
            'reference_only_ids': _arr({'type': 'string', 'minLength': 1, 'maxLength': 256}, limits['max_array_items']),
            'plan_reference_allowed_ids': _arr({'type': 'string', 'minLength': 1, 'maxLength': 256}, limits['max_array_items']),
            'binding_authorized': {'const': False},
            'executable': {'const': False},
            'mutually_exclusive': {'const': True},
            'training_eligible': {'const': False},
        }, ['authorized_plan_refs', 'formal_candidate_ids', 'reference_only_ids',
            'plan_reference_allowed_ids', 'binding_authorized', 'executable',
            'mutually_exclusive', 'training_eligible'])
        return _schema_document({
            'type': 'object', 'additionalProperties': False,
            'required': ['node_id', 'task'],
            'properties': {
                'node_id': _target(), 'task': text, 'constraints': constraints,
                'upstream': _upstream_schema(('L1', 'L3'), limits), 'bcs': bcs,
                'primitives': _arr({'type': 'string', 'minLength': 1, 'maxLength': 256}, limits['max_array_items']),
                'primitive_projection': _primitive_projection_schema(limits),
                'primitive_permissions': primitive_permissions,
                'symbol_scope': _symbol_scope_schema(limits),
                'feedback': _feedback_schema(limits),
            },
        })
    if role_id == 'L3':
        region = _obj({
            'start_line': {'type': 'integer', 'minimum': 1},
            'end_line': {'type': 'integer', 'minimum': 1},
        }, ['start_line', 'end_line'])
        return _schema_document({
            'type': 'object', 'additionalProperties': False,
            'required': ['node_id', 'task'],
            'properties': {
                'node_id': _target(), 'task': text, 'constraints': constraints,
                'upstream': _upstream_schema('L2', limits), 'path': _relpath(limits),
                'region': region,
                'base_hash': {'type': 'string', 'pattern': '^[a-f0-9]{64}$'},
                'feedback': _feedback_schema(limits),
                'plan_handoff': l3_plan_handoff_schema(limits),
            },
        })
    raise ValueError('unknown layered role: ' + str(role_id))

def _role_output_schema(role_id, projection, limits, view='legacy'):
    view = normalize_view(view)
    if role_id == 'L0':
        return _l0_output_schema(limits)
    if role_id == 'L1':
        return _l1_output_schema(limits)
    if role_id == 'L2':
        return _l2_output_schema(projection, limits, view=view)
    if role_id == 'L3':
        return _l3_output_schema(projection, limits, view=view)
    raise ValueError('unknown layered role: ' + str(role_id))


def role_output_schema(role_id, *, projection=None, limits=None, view='legacy'):
    """Return the narrow Draft 2020-12 schema for one role's structured output."""
    role_definition(role_id)
    view = normalize_view(view)
    resolved = resolve_limits(limits)
    if projection is not None:
        validate_role_projection(role_id, projection, limits=resolved, view=view)
    return copy.deepcopy(_role_output_schema(role_id, projection, resolved, view=view))


def role_projection_schema(role_id, *, limits=None, view='legacy'):
    """Return the closed local-projection schema for one role and view."""
    role_definition(role_id)
    return copy.deepcopy(_projection_schema(role_id, resolve_limits(limits), view=view))


# ---------------------------------------------------------------------------
# Gap helpers, L1 hole integrity and L0 tool-call checks


def is_gap_output(role_id, value):
    """Return True when a role output is its explicit insufficient-information branch."""
    if not isinstance(value, dict):
        return False
    return (role_id == 'L2' and value.get('kind') == 'l2_need_context') or (
        role_id == 'L3' and value.get('kind') == 'l3_need_context')


def l0_is_terminal(value):
    """Return True for L0 lightweight interaction terminals that bypass professional layers."""
    return isinstance(value, dict) and value.get('kind') in L0_TERMINAL_KINDS


def _collect_hole_refs(node, refs):
    if isinstance(node, dict):
        if set(node.keys()) == {'hole'} and isinstance(node['hole'], str):
            refs.append(node['hole'])
            return
        for child in node.values():
            _collect_hole_refs(child, refs)
    elif isinstance(node, list):
        for child in node:
            _collect_hole_refs(child, refs)


def _validate_l1_holes(value):
    declared = [row['id'] for row in value['holes']]
    if len(declared) != len(set(declared)):
        raise LayeredSchemaError('L1', 'hole declarations must have unique IDs')
    refs = []
    _collect_hole_refs(value['goal'], refs)
    _collect_hole_refs(value['contract'], refs)
    missing = sorted(set(refs) - set(declared))
    if missing:
        raise LayeredSchemaError('L1', 'hole reference is not declared in holes', missing=missing)


def _validate_l0_tool_call(tool, arguments, limits):
    if tool not in L0_TOOL_NAMES:
        raise PermissionError('tool is not in the L0 read-only tool set: ' + str(tool))
    if tool == 'read_region':
        _safe_path(arguments['path'], limits, 'L0')
        start, end = arguments['start_line'], arguments['end_line']
        if start > end:
            raise LayeredSchemaError('L0', 'read_region start_line must not exceed end_line')
        if end - start + 1 > limits['max_tool_region_lines']:
            raise LayeredSchemaError('L0', 'read_region span exceeds max_tool_region_lines')
        if type(start) is not int or type(end) is not int:
            raise LayeredSchemaError('L0', 'read_region line numbers must be integers')


def validate_role_projection(role_id, projection, *, limits=None, view='legacy'):
    """Validate one closed local projection and any upstream structured message."""
    profile = role_definition(role_id)
    resolved = resolve_limits(limits)
    view = normalize_view(view)
    if not isinstance(projection, dict):
        raise LayeredSchemaError(role_id, 'local projection must be an object')
    public(projection)
    _validate_against(profile['projection_schema'], _projection_schema(role_id, resolved, view=view), projection)
    if len(canonical(projection).encode('utf-8')) > resolved['max_projection_chars']:
        raise LayeredSchemaError(role_id, 'local projection exceeds max_projection_chars')
    if isinstance(projection.get('upstream'), dict):
        upstream = projection['upstream']
        source = upstream.get('from_role')
        validate_role_output(source, upstream.get('message'), limits=resolved, view=view)
    if view == LIGHTWEIGHT_VIEW and role_id in ('L2', 'L3'):
        snapshot = lw._projection_snapshot(projection)
        lw.validate_links(projection['bcs'], snapshot)
        if role_id == 'L3' and 'plan' in projection:
            lw.validate_links(projection['plan'], snapshot)
        if role_id == 'L3' and projection.get('plan_handoff') is not None:
            try:
                report = handoff_accountability(
                    projection['plan_handoff'], plan=projection.get('plan'),
                    bcs=projection.get('bcs'))
            except PlanFidelityError as error:
                raise LayeredSchemaError(
                    'L3', str(error), code=error.code, error_class='SEMANTIC') from error
            if not report.get('valid'):
                first = (report.get('violations') or [{}])[0]
                raise LayeredSchemaError(
                    'L3', 'plan_handoff accountability failed: ' + str(first.get('code') or 'INVALID'),
                    code=first.get('code') or 'HANDOFF_ACCOUNTABILITY_INVALID',
                    error_class='SEMANTIC', details=report)
    if role_id == 'L0':
        for path in (projection.get('repo') or {}).get('files', []):
            _safe_path(path, resolved, 'L0')
    if role_id == 'L3':
        if 'path' in projection:
            _safe_path(projection['path'], resolved, 'L3')
        region = projection.get('region')
        if region:
            if region['start_line'] > region['end_line']:
                raise LayeredSchemaError('L3', 'projection region start_line must not exceed end_line')
            if region['end_line'] - region['start_line'] + 1 > resolved['max_edit_region_lines']:
                raise LayeredSchemaError('L3', 'projection region exceeds max_edit_region_lines')
    return projection


def validate_role_output(role_id, value, *, projection=None, limits=None, view='legacy'):
    """Validate a structured output against one layer's narrow schema only.

    This is a shape/formal-structure gate, not business verification and not a
    replacement for the frozen BIR/BCS/Primitive Validator.
    """
    profile = role_definition(role_id)
    resolved = resolve_limits(limits)
    view = normalize_view(view)
    if projection is not None:
        validate_role_projection(role_id, projection, limits=resolved, view=view)
    public(value)
    document = _role_output_schema(role_id, projection, resolved, view=view)
    # Behavior plans have a richer deterministic validator below that preserves
    # concrete field/error codes; do not collapse that into a generic oneOf.
    legacy_plan = (view == LEGACY_VIEW and role_id == 'L2'
                   and isinstance(value, Mapping) and value.get('kind') == BEHAVIOR_PLAN_KIND)
    if not legacy_plan:
        _validate_against(profile['output_schema'], document, value)
    compact_plan = (view == LIGHTWEIGHT_VIEW and role_id == 'L2'
                    and isinstance(value, Mapping) and value.get('kind') == lw.PLAN_KIND)
    if projection is not None and value.get('kind') != 'l0_tool_call' and not compact_plan:
        if value.get('target') != projection['node_id']:
            raise LayeredSchemaError(role_id, 'output target differs from projected node_id')
    if role_id == 'L0':
        kind = value['kind']
        if kind == 'l0_tool_call':
            _validate_l0_tool_call(value['tool'], value['arguments'], resolved)
        elif kind == 'l0_handoff':
            for finding in value['findings']:
                _safe_path(finding['path'], resolved, 'L0')
        elif kind in L0_INTERACTION_KINDS:
            pass
        else:
            raise LayeredSchemaError('L0', 'unknown L0 output kind')
    elif role_id == 'L1':
        _validate_l1_holes(value)
    elif role_id == 'L2':
        if legacy_plan:
            try:
                validate_behavior_plan(value, projection=projection, limits=resolved)
            except ValueError as error:
                if isinstance(error, LayeredSchemaError):
                    raise
                details = copy.deepcopy(getattr(error, 'details', {}) or {})
                code = details.pop('code', None) or getattr(error, 'code', 'BEHAVIOR_PLAN_INVALID')
                field = details.pop('field', None) or getattr(error, 'field', None)
                error_class = details.pop('error_class', None) or getattr(error, 'error_class', 'FORMAT')
                details.pop('role', None)
                details.pop('reason', None)
                raise LayeredSchemaError(
                    'L2', str(error), code=code, field=field,
                    error_class=error_class, **details) from error
        elif compact_plan and projection is not None:
            # First wire validation happened above; now expand and check all
            # cross-object links.  A Plan is never passed to the strict BIR
            # Validator or presented as a formal proof.
            try:
                lw.expand_plan(value, projection)
            except ValueError as error:
                details = copy.deepcopy(getattr(error, 'details', {}) or {})
                code = details.pop('code', None) or getattr(error, 'code', 'LIGHTWEIGHT_INVALID')
                field = details.pop('field', None) or getattr(error, 'field', None)
                details.pop('role', None)
                details.pop('reason', None)
                raise LayeredSchemaError('L2', str(error), code=code, field=field,
                                         error_class='FORMAT', **details) from error
    elif role_id == 'L3':
        if value['kind'] == 'l3_need_context':
            return value
        _safe_path(value['path'], resolved, 'L3')
        start, end = value['start_line'], value['end_line']
        if start > end:
            raise LayeredSchemaError('L3', 'start_line must not exceed end_line')
        if end - start + 1 > resolved['max_edit_region_lines']:
            raise LayeredSchemaError('L3', 'edit span exceeds max_edit_region_lines')
        plan_handoff = projection.get('plan_handoff') if isinstance(projection, dict) else None
        require_fidelity = (
            (isinstance(plan_handoff, dict) and plan_handoff.get('require_fidelity') is True)
            or (view == LIGHTWEIGHT_VIEW and isinstance(projection, dict)
                and projection.get('require_fidelity') is True)
        )
        if view == LIGHTWEIGHT_VIEW and require_fidelity and plan_handoff is None:
            if (isinstance(projection, dict) and isinstance(projection.get('plan'), dict)
                    and isinstance(projection.get('bcs'), dict)):
                try:
                    plan_handoff = build_view_handoff(projection['plan'], projection['bcs'])
                except PlanFidelityError as error:
                    raise LayeredSchemaError(
                        'L3', str(error), code=error.code, error_class='SEMANTIC') from error
            else:
                plan_handoff = {'require_fidelity': True}
        if require_fidelity and 'plan_fidelity' not in value:
            raise LayeredSchemaError('L3', 'plan_fidelity is required by plan_handoff')
        if 'plan_fidelity' in value:
            try:
                validate_plan_fidelity(value.get('plan_fidelity'),
                                       handoff=plan_handoff,
                                       limits=resolved, enforce=True)
            except PlanFidelityError as error:
                details = copy.deepcopy(error.details or {})
                details.pop('code', None)
                details.pop('role', None)
                details.pop('reason', None)
                error_class = ('FORMAT' if error.code in {'PLAN_FIDELITY_SCHEMA', 'PLAN_FIDELITY_SHAPE'}
                               else 'SEMANTIC')
                raise LayeredSchemaError('L3', str(error), code=error.code,
                                         error_class=error_class, **details) from error
        if projection is not None:
            if 'path' in projection and value['path'] != projection['path']:
                raise LayeredSchemaError('L3', 'edit path differs from projected path')
            region = projection.get('region')
            if region and (start < region['start_line'] or end > region['end_line']):
                raise LayeredSchemaError('L3', 'edit lies outside projected region')
    return value


# ---------------------------------------------------------------------------
# Gap helpers, L1 hole integrity and L0 tool-call checks


def is_gap_output(role_id, value):
    """Return True when a role output is its explicit insufficient-information branch."""
    if not isinstance(value, dict):
        return False
    return (role_id == 'L2' and value.get('kind') == 'l2_need_context') or (
        role_id == 'L3' and value.get('kind') == 'l3_need_context')


def l0_is_terminal(value):
    """Return True for L0 lightweight interaction terminals that bypass professional layers."""
    return isinstance(value, dict) and value.get('kind') in L0_TERMINAL_KINDS


def _collect_hole_refs(node, refs):
    if isinstance(node, dict):
        if set(node.keys()) == {'hole'} and isinstance(node['hole'], str):
            refs.append(node['hole'])
            return
        for child in node.values():
            _collect_hole_refs(child, refs)
    elif isinstance(node, list):
        for child in node:
            _collect_hole_refs(child, refs)


def _validate_l1_holes(value):
    declared = [row['id'] for row in value['holes']]
    if len(declared) != len(set(declared)):
        raise LayeredSchemaError('L1', 'hole declarations must have unique IDs')
    refs = []
    _collect_hole_refs(value['goal'], refs)
    _collect_hole_refs(value['contract'], refs)
    missing = sorted(set(refs) - set(declared))
    if missing:
        raise LayeredSchemaError('L1', 'hole reference is not declared in holes', missing=missing)


def _validate_l0_tool_call(tool, arguments, limits):
    if tool not in L0_TOOL_NAMES:
        raise PermissionError('tool is not in the L0 read-only tool set: ' + str(tool))
    if tool == 'read_region':
        _safe_path(arguments['path'], limits, 'L0')
        start, end = arguments['start_line'], arguments['end_line']
        if start > end:
            raise LayeredSchemaError('L0', 'read_region start_line must not exceed end_line')
        if end - start + 1 > limits['max_tool_region_lines']:
            raise LayeredSchemaError('L0', 'read_region span exceeds max_tool_region_lines')
        if type(start) is not int or type(end) is not int:
            raise LayeredSchemaError('L0', 'read_region line numbers must be integers')


# ---------------------------------------------------------------------------
# Deterministic mechanical adaptation


def _remove_trailing_commas(text):
    output = []
    in_string = False
    escaped = False
    changed = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if in_string:
            output.append(char)
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            output.append(char)
            index += 1
            continue
        if char == ',':
            ahead = index + 1
            while ahead < length and text[ahead] in ' \t\r\n':
                ahead += 1
            if ahead < length and text[ahead] in '}]':
                changed = True
                index += 1
                continue
        output.append(char)
        index += 1
    return ''.join(output), changed


def adapt_role_output(raw, *, max_bytes=None, max_depth=None):
    """Mechanically normalize JSON transport format; never change semantics.

    Allowed repairs: BOM removal, outer whitespace trim, one outer Markdown JSON
    fence, and trailing commas before a closing object/array outside strings.
    Field names, values, symbols, holes and types are never rewritten.
    """
    applied = []

    def note(step):
        if step not in applied:
            applied.append(step)

    bounded = max_bytes is not None or max_depth is not None
    if bounded and isinstance(raw, (str, bytes)):
        raw_bytes = raw if isinstance(raw, bytes) else raw.encode('utf-8')
        limit = max_bytes if max_bytes is not None else lw.DEFAULT_JSON_MAX_BYTES
        if len(raw_bytes) > limit:
            raise LayeredAdaptationError('mechanical JSON parse failed: JSON exceeds byte limit before decode')
    if isinstance(raw, dict):
        value = copy.deepcopy(raw)
        if bounded:
            try:
                lw.validate_json_limits(
                    value,
                    max_bytes=(max_bytes if max_bytes is not None else lw.DEFAULT_JSON_MAX_BYTES),
                    max_depth=(max_depth if max_depth is not None else lw.DEFAULT_JSON_MAX_DEPTH))
            except (ValueError, TypeError) as error:
                raise LayeredAdaptationError('mechanical JSON parse failed: ' + str(error)) from error
    elif isinstance(raw, str):
        text = raw
        if text.startswith('\ufeff'):
            text = text[1:]
            note('strip_bom')
        stripped = text.strip()
        if stripped != text:
            text = stripped
            note('trim_whitespace')
        match = _FENCE_RE.match(text)
        if match:
            text = match.group(1)
            note('strip_markdown_fence')
            stripped = text.strip()
            if stripped != text:
                text = stripped
                note('trim_whitespace')
        repaired, changed = _remove_trailing_commas(text)
        if changed:
            text = repaired
            note('remove_trailing_commas')
        try:
            if bounded:
                value = lw.parse_json(
                    text,
                    max_bytes=(max_bytes if max_bytes is not None else lw.DEFAULT_JSON_MAX_BYTES),
                    max_depth=(max_depth if max_depth is not None else lw.DEFAULT_JSON_MAX_DEPTH))
            else:
                value = parse(text)
        except (ValueError, TypeError) as error:
            raise LayeredAdaptationError('mechanical JSON parse failed: ' + str(error)) from error
    else:
        raise LayeredAdaptationError('role output must be a JSON object or JSON text')

    try:
        raw_digest = digest(raw)
        adapted_digest = digest(value)
    except (TypeError, ValueError) as error:
        raise LayeredAdaptationError('role output is not JSON-compatible') from error
    report = dict(applied=applied, semantic_repairs=False,
                  raw_digest=raw_digest, adapted_digest=adapted_digest)
    return dict(value=value, report=report)


# ---------------------------------------------------------------------------
# Role prompt templates


def _select_prompt_view(text, view):
    """Select legacy or explicit lw/0.1 section from a versioned template.

    Legacy selection removes all ``<!-- minari:view ... begin/end -->`` blocks;
    because the blocks are appended after the original prompt, the legacy text
    (and its digest) stays identical to the pre-versioned file.
    """
    view = normalize_view(view)
    pattern = re.compile(
        r'<!--\s*minari:view\s+([^\s]+)\s+begin\s*-->(.*?)<!--\s*minari:view\s+\1\s+end\s*-->\n?',
        re.DOTALL)

    def replace(match):
        if match.group(1) == view:
            return match.group(2)
        return ''
    return pattern.sub(replace, text)


def load_role_template(role_id, *, template_dir=None, templates=None, view='legacy'):
    """Load one injectable role template for the explicitly selected view."""
    profile = role_definition(role_id)
    view = normalize_view(view)
    if templates is not None and role_id in templates:
        text = templates[role_id]
        if not isinstance(text, str) or not text.strip():
            raise ValueError('injected role template must be nonempty text: ' + role_id)
        return _select_prompt_view(text, view)
    directory = Path(template_dir) if template_dir is not None else DEFAULT_TEMPLATE_DIR
    path = directory / profile['template_file']
    if not path.is_file():
        raise FileNotFoundError('role template missing: ' + str(path))
    text = path.read_text(encoding='utf-8')
    if not text.strip():
        raise ValueError('role template is empty: ' + str(path))
    return _select_prompt_view(text, view)

def _load_templates(role_templates=None, template_dir=None, view='legacy'):
    overrides = dict(role_templates or {})
    unknown = set(overrides) - set(ROLE_IDS)
    if unknown:
        raise ValueError('unknown role template override: ' + ', '.join(sorted(unknown)))
    return {role: load_role_template(role, template_dir=template_dir, templates=overrides,
                                     view=view) for role in ROLE_IDS}


# ---------------------------------------------------------------------------
# L0 minimal read-only tools


class ReadOnlyRepoSnapshot:
    """Bounded read-only text snapshot; never opens sensitive paths or executes."""

    def __init__(self, source=None, *, limits=None, label=None):
        self.limits = resolve_limits(limits)
        self.label = label or 'in-memory-snapshot'
        self.files = {}
        self.truncated = False
        if source is None:
            return
        if isinstance(source, ReadOnlyRepoSnapshot):
            self.label = label or source.label
            for path, text in source.files.items():
                if len(self.files) >= self.limits['max_scan_files']:
                    self.truncated = True
                    break
                if not _is_sensitive_path(path):
                    self.files[path] = text
            return
        if isinstance(source, Mapping):
            for raw_path, text in source.items():
                if not isinstance(raw_path, str) or not isinstance(text, str):
                    raise TypeError('file snapshot mapping must contain string paths and texts')
                if _is_sensitive_path(raw_path):
                    continue
                path = _safe_path(raw_path, self.limits)
                if len(self.files) >= self.limits['max_scan_files']:
                    self.truncated = True
                    break
                if len(text.encode('utf-8')) > self.limits['max_file_bytes'] or '\x00' in text:
                    self.truncated = True
                    continue
                self.files[path] = text
            return
        root = Path(source).resolve()
        if not root.is_dir():
            raise ValueError('repo snapshot root must be a directory')
        self.label = label or root.name
        for directory, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(name for name in dirnames if name not in _SKIP_DIRS)
            rel_dir = Path(directory).relative_to(root)
            for filename in sorted(filenames):
                if len(self.files) >= self.limits['max_scan_files']:
                    self.truncated = True
                    break
                rel = (rel_dir / filename).as_posix()
                if rel.startswith('./'):
                    rel = rel[2:]
                if _is_sensitive_path(rel):
                    continue
                full = Path(directory) / filename
                if full.suffix.lower() not in _TEXT_SUFFIXES:
                    continue
                try:
                    if full.is_symlink():
                        continue
                    if full.stat().st_size > self.limits['max_file_bytes']:
                        self.truncated = True
                        continue
                    data = full.read_bytes()
                except OSError:
                    continue
                if b'\x00' in data:
                    continue
                try:
                    self.files[rel] = data.decode('utf-8')
                except UnicodeDecodeError:
                    continue
            if self.truncated:
                break

    def overview(self, max_files=None):
        limit = self.limits['max_scan_files'] if max_files is None else min(int(max_files), self.limits['max_scan_files'])
        paths = sorted(self.files)
        rows = []
        for path in paths[:limit]:
            text = self.files[path]
            rows.append(dict(path=path, lines=len(text.splitlines()),
                             bytes=len(text.encode('utf-8')), language=Path(path).suffix.lstrip('.') or 'text'))
        return dict(label=self.label, total_files=len(paths), returned_files=len(rows),
                    truncated=self.truncated or len(paths) > limit, files=rows)

    @staticmethod
    def _python_symbols(path, text):
        class Visitor(ast.NodeVisitor):
            def __init__(self):
                self.class_depth = 0
                self.rows = []

            def visit_ClassDef(self, node):
                self.rows.append(dict(path=path, name=node.name, kind='class',
                                      line=node.lineno, end_line=getattr(node, 'end_lineno', node.lineno)))
                self.class_depth += 1
                self.generic_visit(node)
                self.class_depth -= 1

            def visit_FunctionDef(self, node):
                self.rows.append(dict(path=path, name=node.name,
                                      kind='method' if self.class_depth else 'function',
                                      line=node.lineno, end_line=getattr(node, 'end_lineno', node.lineno)))
                self.generic_visit(node)

            visit_AsyncFunctionDef = visit_FunctionDef

        try:
            tree = ast.parse(text, filename=path)
        except (SyntaxError, ValueError):
            return []
        visitor = Visitor()
        visitor.visit(tree)
        return visitor.rows

    def find_symbol(self, symbol, kind='any', limit=None):
        if not isinstance(symbol, str) or not symbol:
            raise ValueError('symbol must be a nonempty string')
        if kind not in {'any', 'function', 'class', 'method', 'text'}:
            raise ValueError('unknown symbol kind: ' + str(kind))
        limit = self.limits['max_array_items'] if limit is None else min(int(limit), self.limits['max_array_items'])
        matches = []
        for path in sorted(self.files):
            text = self.files[path]
            if path.endswith('.py'):
                for row in self._python_symbols(path, text):
                    if row['name'] == symbol and (kind == 'any' or row['kind'] == kind):
                        matches.append(row)
            elif kind in {'any', 'text'}:
                pattern = re.compile(r'\b' + re.escape(symbol) + r'\b')
                for number, line in enumerate(text.splitlines(), 1):
                    if pattern.search(line):
                        matches.append(dict(path=path, name=symbol, kind='text', line=number, end_line=number))
        matches.sort(key=lambda row: (row['path'], row['line'], row['kind']))
        return dict(symbol=symbol, kind=kind, total=len(matches), returned=min(len(matches), limit),
                    truncated=len(matches) > limit, matches=matches[:limit])

    def read_region(self, path, start_line, end_line):
        _safe_path(path, self.limits, 'L0')
        if path not in self.files:
            raise KeyError('path is not in the read-only snapshot: ' + str(path))
        if type(start_line) is not int or type(end_line) is not int or start_line < 1 or end_line < 1:
            raise ValueError('line numbers must be positive integers')
        if start_line > end_line:
            raise ValueError('start_line must not exceed end_line')
        if end_line - start_line + 1 > self.limits['max_tool_region_lines']:
            raise ValueError('read region exceeds max_tool_region_lines')
        lines = self.files[path].splitlines()
        if end_line > len(lines):
            raise ValueError('end_line exceeds file line count')
        return dict(path=path, start_line=start_line, end_line=end_line, total_lines=len(lines),
                    text='\n'.join(lines[start_line - 1:end_line]))

    def find_references(self, symbol, limit=None):
        if not isinstance(symbol, str) or not symbol:
            raise ValueError('symbol must be a nonempty string')
        limit = self.limits['max_array_items'] if limit is None else min(int(limit), self.limits['max_array_items'])
        rows = []
        pattern = re.compile(r'\b' + re.escape(symbol) + r'\b')
        for path in sorted(self.files):
            text = self.files[path]
            lines = text.splitlines()
            if path.endswith('.py') and _IDENTIFIER_RE.match(symbol):
                found = []
                try:
                    for token in tokenize.generate_tokens(io.StringIO(text).readline):
                        if token.type == tokenize.NAME and token.string == symbol:
                            line_no = token.start[0]
                            line_text = lines[line_no - 1] if 0 < line_no <= len(lines) else ''
                            found.append(dict(path=path, line=line_no, column=token.start[1] + 1, text=line_text))
                except (tokenize.TokenError, IndentationError):
                    found = []
                if found:
                    rows.extend(found)
                    continue
            for number, line in enumerate(lines, 1):
                match = pattern.search(line)
                if match:
                    rows.append(dict(path=path, line=number, column=match.start() + 1, text=line))
        rows.sort(key=lambda row: (row['path'], row['line'], row['column']))
        return dict(symbol=symbol, total=len(rows), returned=min(len(rows), limit),
                    truncated=len(rows) > limit, references=rows[:limit])

    def ask_user(self, question, options=None):
        if not isinstance(question, str) or not question.strip():
            raise ValueError('question must be a nonempty string')
        options = list(options or [])
        if len(options) > self.limits['max_array_items']:
            raise ValueError('too many user options')
        return dict(status='AWAITING_USER', question=question, options=options)


class L0ReadOnlyTools:
    """Minimal L0 read-only tool surface; editing and execution are absent."""

    DESCRIPTIONS = {
        'repo_overview': 'List bounded text files in the read-only repository snapshot.',
        'find_symbol': 'Find a function, method, class or text symbol in the snapshot.',
        'read_region': 'Read a bounded line range from one snapshot file.',
        'find_references': 'Find bounded identifier occurrences in the snapshot.',
        'ask_user': 'Emit a structured clarification request; never contacts a live user.',
    }

    def __init__(self, repo=None, *, limits=None, label=None):
        self.limits = resolve_limits(limits)
        if isinstance(repo, ReadOnlyRepoSnapshot):
            self.repo = ReadOnlyRepoSnapshot(repo, limits=self.limits, label=label)
        else:
            self.repo = ReadOnlyRepoSnapshot(repo, limits=self.limits, label=label)

    def tool_names(self):
        return L0_TOOL_NAMES

    def definitions(self):
        arguments = _l0_tool_argument_schemas(self.limits)
        return [dict(type='function',
                     function=dict(name=name, description=self.DESCRIPTIONS[name],
                                   parameters=copy.deepcopy(arguments[name])),
                     policy=dict(permission='l0:read-only', read_only=True, mutates=False, executes=False))
                for name in L0_TOOL_NAMES]

    def _dispatch(self, name, arguments):
        if name == 'repo_overview':
            return self.repo.overview(arguments.get('max_files'))
        if name == 'find_symbol':
            return self.repo.find_symbol(arguments['symbol'], arguments.get('kind', 'any'), arguments.get('limit'))
        if name == 'read_region':
            return self.repo.read_region(arguments['path'], arguments['start_line'], arguments['end_line'])
        if name == 'find_references':
            return self.repo.find_references(arguments['symbol'], arguments.get('limit'))
        if name == 'ask_user':
            return self.repo.ask_user(arguments['question'], arguments.get('options'))
        raise KeyError('tool is not registered: ' + str(name))

    def call(self, name, arguments):
        if name not in L0_TOOL_NAMES:
            raise PermissionError('tool is not in the L0 read-only tool set: ' + str(name))
        if not isinstance(arguments, dict):
            raise TypeError('L0 tool arguments must be an object')
        public(arguments)
        _validate_against('layered_l0_tool_arguments_v1', _l0_tool_argument_schemas(self.limits)[name], arguments)
        _validate_l0_tool_call(name, arguments, self.limits)
        data = public(self._dispatch(name, arguments))
        result = dict(kind='l0_tool_observation', tool=name, status='OK', read_only=True,
                      authority='observation-only', data=data, training_eligible=False)
        public(result)
        if len(canonical(result).encode('utf-8')) > self.limits['max_tool_result_chars']:
            raise ValueError('L0 tool result exceeds max_tool_result_chars')
        return result


# ---------------------------------------------------------------------------
# Role-annotated trajectory and stateless invocation


def _trajectory_error(error):
    category = ('PERMISSION_DENIED' if isinstance(error, PermissionError) else
                'ADAPTATION_ERROR' if isinstance(error, LayeredAdaptationError) else
                'SCHEMA_ERROR' if isinstance(error, (SchemaError, LayeredSchemaError)) else
                'PROTOCOL_ERROR')
    try:
        detail = failure(error, 'layered.invoke', category)
        public(detail)
        return detail
    except (ValueError, TypeError):
        return dict(stage='layered.invoke', category=category,
                    reason='sensitive or private diagnostic withheld', error_type=type(error).__name__)


def _handoff_gap_metadata(from_role, content, *, trusted_event=None, require_event=False):
    """Return handoff gap metadata.

    In evidence-routing mode the Runtime supplies a validated trusted Event;
    model-authored holes or gap prose never establish a gap by themselves.
    The legacy hole heuristic remains only when ``require_event`` is False.
    """
    if trusted_event is not None:
        event = gaps._decision_event(trusted_event)
        ready = (event.get('route') == 'NEXT' and event.get('category') is None
                 and event.get('blocked') is False
                 and event.get('reason') in {'ready', 'boundedGap', 'readyForVerification'})
        if ready:
            return None
        return dict(
            status='BLOCKED' if event.get('blocked') else 'EVENT',
            category=event.get('category') or 'MODEL_CORRECTION',
            description=event.get('reason'),
            missing=[],
            needed_from=event.get('to'),
            route=event.get('route'),
            blocked=event.get('blocked'),
            event_origin=event.get('origin'),
            event_node=event.get('node'),
            event_resume=event.get('resume'),
        )
    if require_event:
        # No trusted Event means no routing decision, even if model content
        # happens to contain blocking holes or l2_need_context/l3_need_context.
        return None
    if from_role in ('L2', 'L3') and is_gap_output(from_role, content):
        gap = content['gap']
        return dict(
            status=content['status'], category=gap['category'],
            description=gap['description'], missing=list(gap.get('missing', [])),
            needed_from=gap.get('needed_from'),
        )
    if from_role == 'L1' and isinstance(content, dict):
        blocking = [row for row in content.get('holes', []) if row.get('blocking') is True]
        if blocking:
            descriptions = [row.get('question') or row['description'] for row in blocking]
            return dict(
                status='NEED_CONTEXT', category='EXTERNAL_INFORMATION',
                description='; '.join(descriptions), missing=descriptions,
                needed_from='L0', hole_ids=[row['id'] for row in blocking],
            )
    return None


class LayeredTrajectory:
    """Append-only trajectory records; every role invocation is role-annotated."""

    def __init__(self, store=None, *, purpose='layered_trace', arm='layered',
                 versions=None, limits=None, routing_mode=None):
        self.store = store
        self.records = []
        self.handoffs = []
        self.verifications = []
        self.views = []
        self._record_ids = set()
        self._record_by_id = {}
        self._view_ids = set()
        self.purpose = str(purpose)
        self.arm = str(arm)
        self._version_overrides = copy.deepcopy(versions or {})
        self.limits = copy.deepcopy(limits) if isinstance(limits, dict) else {}
        self.routing_mode = str(routing_mode or 'legacy')

    def _artifact(self, value):
        if self.store is None or value is None:
            return None
        try:
            public(value)
        except (ValueError, TypeError):
            return None
        return self.store.artifact(value)

    def _store_artifact_safe(self, value):
        if self.store is None or value is None:
            return None
        try:
            public(value)
            return self.store.artifact(value)
        except (ValueError, TypeError):
            return None

    def _persist_and_index(self, record_id, entry):
        """Persist idempotently and return True only when newly seen in memory.

        A resumed process re-opens the same Store and replays identical
        deterministic records.  Existing identical records are loaded into
        memory (for runtime inspection) without writing a duplicate or
        clobbering the append-only history.  A conflicting payload for the
        same record ID is rejected.
        """
        if record_id in self._record_ids:
            if self._record_by_id.get(record_id) != entry:
                raise ValueError('conflicting layered trajectory record ID: ' + record_id)
            return False
        if self.store is not None:
            existing = self.store.get('raw', record_id)
            if existing is None:
                self.store.append('raw', record_id, entry)
            elif existing != entry:
                raise ValueError('conflicting layered trajectory record ID: ' + record_id)
        self._record_ids.add(record_id)
        self._record_by_id[record_id] = copy.deepcopy(entry)
        return True

    def record(self, entry):
        entry = copy.deepcopy(entry)
        if entry.get('training_eligible') is True:
            raise ValueError('training_eligible must remain False')
        role_id = entry.get('role')
        if role_id in ROLE_IDS:
            profile = role_definition(role_id)
            entry.setdefault('role_name', profile['name'])
            entry.setdefault('layer_index', profile['layer_index'])
        entry['training_eligible'] = False
        entry.setdefault('version', LAYERED_VERSION)
        entry.setdefault('kind', 'layered-role-trajectory')
        public(entry)
        record_id = 'layered-record:' + digest([entry.get('trajectory_id'), entry.get('invocation_id'),
                                                entry.get('role'), entry.get('kind')])
        if self._persist_and_index(record_id, entry):
            self.records.append(copy.deepcopy(entry))
        return copy.deepcopy(entry)

    def _view_versions(self, entry):
        mode = entry.get('view') or entry.get('mode') or LEGACY_VIEW
        profile = f'{LANGUAGE_PROFILE_ID}:r{LANGUAGE_PROFILE_REVISION}'
        template = entry.get('template_digest')
        if not isinstance(template, str) or not template:
            template = digest({'role': entry.get('role'), 'version': LAYERED_VERSION})
        policy = digest({'routing_mode': self.routing_mode, 'limits': self.limits,
                         'version': LAYERED_VERSION})
        catalog = entry.get('catalog_digest')
        if not isinstance(catalog, str) or not catalog:
            catalog = digest({'catalog': 'layered-harness', 'version': LAYERED_VERSION})
        versions = {
            'mode': str(mode),
            'profile': str(profile),
            'template': str(template),
            'policy': str(policy),
            'catalog': str(catalog),
            'code': LAYERED_CODE_DIGEST,
            'code_digest': LAYERED_CODE_DIGEST,
        }
        for key, value in self._version_overrides.items():
            if isinstance(value, str) and value.strip():
                versions[key] = value
        return versions

    def view_versions(self, entry=None):
        """Return canonical version fields used by lw-view-record rows."""
        return self._view_versions(entry or {})

    def find_view(self, invocation):
        """Return the stored view record for an invocation, if present."""
        return self._find_view_record(invocation)

    def _find_view_record(self, invocation):
        target = str(invocation)
        for row in self.views:
            if (isinstance(row, dict) and row.get('kind') == 'lw-view-record'
                    and str(row.get('invocation')) == target):
                return row
        if self.store is not None:
            try:
                for row in self.store.records('raw'):
                    if (isinstance(row, dict) and row.get('kind') == 'lw-view-record'
                            and str(row.get('invocation')) == target):
                        return row
            except Exception:
                return None
        return None

    def record_view(self, row):
        """Persist one redacted view-lineage association record via Store."""
        if self.store is None:
            raise ValueError('a Store is required to record a view')
        record_id = record_view_record(self.store, row)
        stored = None
        try:
            stored = self.store.get('raw', record_id)
            if stored is None:
                stored = self.store.get('quarantine', record_id)
        except Exception:
            stored = None
        if stored is not None and record_id not in self._view_ids:
            self._view_ids.add(record_id)
            self.views.append(copy.deepcopy(stored))
        return record_id

    def _record_invocation_view(self, entry):
        if self.store is None:
            return None
        run = entry.get('run_id') or entry.get('trajectory_id') or 'unknown'
        node = entry.get('node_id') or 'root'
        origin = entry.get('origin') or node
        arm = entry.get('arm') or self.arm
        invocation = entry.get('invocation_id') or entry.get('attempt_id') or 'unknown'
        projection_ref = entry.get('projection_ref')
        raw_ref = entry.get('raw_ref')
        expanded_ref = entry.get('expanded_ref') or entry.get('adapted_ref')
        if expanded_ref is None and isinstance(entry.get('expanded_summary'), dict):
            expanded_ref = self._store_artifact_safe(entry['expanded_summary'])
        event_ref = entry.get('event_ref') or entry.get('event_id')
        check_refs = list(entry.get('check_refs') or [])
        source_refs = list(entry.get('source_refs') or [])
        reasons = {}
        if entry.get('parent') is None:
            reasons['parent'] = 'root'
        if projection_ref is None:
            reasons['projection_ref'] = (
                'rejected_before_projection' if entry.get('status') == 'REJECTED'
                else 'not_produced')
        if raw_ref is None:
            reasons['raw_ref'] = 'no_raw_response'
        if expanded_ref is None:
            reasons['expanded_ref'] = 'not_produced'
        if event_ref is None:
            reasons['event_ref'] = 'not_event_routed'
        if not check_refs:
            reasons['check_refs'] = 'not_applicable'
        if not source_refs:
            reasons['source_refs'] = 'not_applicable'
        parent = entry.get('parent')
        parent_refs = list(entry.get('parent_refs') or [])
        if parent is not None and parent not in parent_refs:
            parent_refs.insert(0, parent)
        row = dict(
            run=str(run), node=str(node), origin=str(origin),
            parent=parent, arm=str(arm), invocation=str(invocation),
            projection_ref=projection_ref, raw_ref=raw_ref,
            expanded_ref=expanded_ref, event_ref=event_ref,
            check_refs=check_refs, source_refs=source_refs,
            versions=self._view_versions(entry),
            purpose=str(entry.get('purpose') or self.purpose),
            training_eligible=False, null_reasons=reasons,
        )
        row['parent_refs'] = parent_refs
        for key in ('role', 'status', 'call_kind', 'attempt', 'model_generated',
                    'transport', 'template_digest', 'schema_digest',
                    'projection_digest', 'raw_digest', 'message_digest',
                    'input_ref', 'sampling', 'model_version',
                    'model_version_source', 'provider', 'model', 'view_extra'):
            value = entry.get(key)
            if value is not None:
                row[key] = copy.deepcopy(value)
        return self.record_view(row)

    def record_invocation(self, *, role_id, trajectory_id, invocation_id, node_id, status,
                          projection=None, raw=None, adapted=None, message=None,
                          adaptation=None, transport=None, template_digest=None,
                          schema_digest=None, error=None, repair=None,
                          harness_context_fill=None,
                          run_id=None, attempt=None, call_kind=None,
                          view=None, expanded_summary=None, parent=None,
                          parent_refs=None, model_generated=None, input_ref=None,
                          sampling=None, model_version=None,
                          model_version_source=None, provider=None, model=None,
                          source_refs=None, check_refs=None, view_extra=None):
        profile = role_definition(role_id)
        entry = dict(
            version=LAYERED_VERSION, kind='layered-role-trajectory',
            trajectory_id=trajectory_id, invocation_id=invocation_id,
            role=role_id, role_name=profile['name'], layer_index=profile['layer_index'],
            node_id=node_id, status=status, transport=transport or 'unspecified',
            session_policy='stateless-single-role',
            projection_digest=_digest_or_none(projection),
            raw_digest=_digest_or_none(raw),
            adapted_digest=_digest_or_none(adapted),
            message_digest=_digest_or_none(message),
            template_digest=template_digest, schema_digest=schema_digest,
            adaptation=copy.deepcopy(adaptation or {'applied': [], 'semantic_repairs': False}),
            training_eligible=False,
        )
        if run_id is not None:
            entry['run_id'] = str(run_id)
        if attempt is not None:
            entry['attempt'] = int(attempt)
        if call_kind is not None:
            entry['call_kind'] = str(call_kind)
        if view is not None:
            entry['view'] = str(view)
        if expanded_summary is not None:
            entry['expanded_summary'] = copy.deepcopy(expanded_summary)
            if isinstance(expanded_summary.get('original_digest'), str):
                entry.setdefault('original_digest', expanded_summary['original_digest'])
            if isinstance(expanded_summary.get('expanded_digest'), str):
                entry.setdefault('expanded_digest', expanded_summary['expanded_digest'])
        if error is not None:
            entry['error'] = _trajectory_error(error)
        if repair is not None:
            entry['repair'] = copy.deepcopy(repair)
        if harness_context_fill is not None:
            entry['harness_context_fill'] = copy.deepcopy(harness_context_fill)
        if parent is not None:
            entry['parent'] = parent
        if parent_refs:
            entry['parent_refs'] = list(parent_refs)
        if model_generated is not None:
            entry['model_generated'] = bool(model_generated)
        for field, value in (('input_ref', input_ref), ('sampling', sampling),
                             ('model_version', model_version),
                             ('model_version_source', model_version_source),
                             ('provider', provider), ('model', model),
                             ('view_extra', view_extra)):
            if value is not None:
                entry[field] = copy.deepcopy(value)
        if source_refs:
            entry['source_refs'] = copy.deepcopy(list(source_refs))
        if check_refs:
            entry['check_refs'] = copy.deepcopy(list(check_refs))
        for field, value in (('projection_ref', projection), ('raw_ref', raw),
                             ('adapted_ref', adapted), ('message_ref', message)):
            ref = self._artifact(value)
            if ref is not None:
                entry[field] = ref
        public(entry)
        identity = [trajectory_id, invocation_id]
        if run_id is not None:
            identity.append(str(run_id))
        record_id = 'layered-trajectory:' + digest(identity)
        if self._persist_and_index(record_id, entry):
            self.records.append(copy.deepcopy(entry))
        self._record_invocation_view(entry)
        return copy.deepcopy(entry)

    def _record_handoff_view(self, entry):
        if self.store is None:
            return None
        run = entry.get('run_id') or entry.get('trajectory_id') or 'unknown'
        node = entry.get('node_id') or 'root'
        origin = entry.get('origin') or node
        arm = entry.get('arm') or self.arm
        from_invocation = entry.get('from_invocation_id')
        invocation = '{from_role}->{to_role}:{suffix}'.format(
            from_role=entry.get('from_role'), to_role=entry.get('to_role'),
            suffix=from_invocation or entry.get('message_digest') or 'handoff')
        parent = None
        if from_invocation:
            parent_view = self._find_view_record(from_invocation)
            if parent_view is not None:
                parent = parent_view.get('record_id')
                run = parent_view.get('run', run)
        event_ref = entry.get('event_id')
        reasons = {
            'parent': ('no_invocation_parent' if from_invocation else 'root')
            if parent is None else None,
            'projection_ref': 'not_produced',
            'raw_ref': 'handoff_message_not_raw_response',
            'expanded_ref': 'not_produced',
            'event_ref': 'not_event_routed' if event_ref is None else None,
            'check_refs': 'not_applicable',
            'source_refs': 'not_applicable',
        }
        reasons = {key: value for key, value in reasons.items() if value is not None}
        return self.record_view(dict(
            run=str(run), node=str(node), origin=str(origin), parent=parent,
            parent_refs=[parent] if parent is not None else [],
            arm=str(arm), invocation=invocation, projection_ref=None,
            raw_ref=None, expanded_ref=None, event_ref=event_ref,
            check_refs=[], source_refs=[],
            versions=self._view_versions(entry),
            purpose=str(entry.get('purpose') or self.purpose),
            training_eligible=False, null_reasons=reasons,
            from_role=entry.get('from_role'), to_role=entry.get('to_role'),
            direction=entry.get('direction'), handoff_kind=entry.get('handoff_kind'),
            message_digest=entry.get('message_digest'),
            model_generated=False, runtime_assembled=True,
        ))

    def record_handoff(self, *, trajectory_id, from_role, to_role, message, node_id,
                       trusted_event=None, require_event=False, event_id=None):
        profile = role_definition(from_role)
        direction = 'upward' if (from_role, to_role) in UPWARD_HANDOFFS else 'downward'
        gap = _handoff_gap_metadata(
            from_role, message.get('content'), trusted_event=trusted_event,
            require_event=require_event)
        entry = dict(
            version=LAYERED_VERSION, kind='layered-handoff',
            trajectory_id=trajectory_id, from_role=from_role, to_role=to_role,
            direction=direction, handoff_kind='gap' if gap is not None else 'forward',
            role=from_role, role_name=profile['name'], layer_index=profile['layer_index'],
            from_invocation_id=message.get('invocation_id'), node_id=node_id,
            message_digest=digest(message['content']),
            session_policy='runtime-structured-message', training_eligible=False,
        )
        if gap is not None:
            entry['gap'] = gap
        if trusted_event is not None:
            entry['trusted_event'] = copy.deepcopy(gaps._decision_event(trusted_event))
            entry['event_id'] = event_id or gaps.event_identity(
                trusted_event, run_id=message.get('run_id'), node_id=node_id)
        public(entry)
        record_id = 'layered-handoff:' + digest([trajectory_id, from_role, to_role, entry['message_digest']])
        if self._persist_and_index(record_id, entry):
            self.handoffs.append(copy.deepcopy(entry))
        self._record_handoff_view(entry)
        return copy.deepcopy(entry)

    def _record_verification_view(self, entry):
        if self.store is None:
            return None
        run = entry.get('run_id') or entry.get('trajectory_id') or 'unknown'
        node = entry.get('target') or entry.get('node_id') or 'root'
        origin = entry.get('origin') or node
        arm = entry.get('arm') or self.arm
        invocation = entry.get('attempt_id') or entry.get('invocation_id') or str(
            entry.get('patch_digest') or 'verify')
        raw_ref = self._store_artifact_safe(entry)
        check_refs = []
        if isinstance(entry.get('test_result'), dict):
            test_ref = self._store_artifact_safe(entry['test_result'])
            if test_ref is not None:
                check_refs.append(test_ref)
        event_ref = entry.get('event_id')
        reasons = {
            'parent': 'root',
            'projection_ref': 'not_produced',
            'raw_ref': 'verification_result_not_raw',
            'expanded_ref': 'not_produced',
            'event_ref': 'not_event_routed' if event_ref is None else None,
            'check_refs': 'no_independent_checks' if not check_refs else None,
            'source_refs': 'not_applicable',
        }
        reasons = {key: value for key, value in reasons.items() if value is not None}
        parent = entry.get('parent')
        parent_refs = list(entry.get('parent_refs') or [])
        if parent is not None and parent not in parent_refs:
            parent_refs.insert(0, parent)
        if parent is not None:
            reasons.pop('parent', None)
        row = dict(
            run=str(run), node=str(node), origin=str(origin), parent=parent,
            arm=str(arm), invocation=str(invocation), projection_ref=None,
            raw_ref=raw_ref, expanded_ref=None, event_ref=event_ref,
            check_refs=check_refs, source_refs=[],
            versions=self._view_versions(entry),
            purpose=str(entry.get('purpose') or self.purpose),
            training_eligible=False, null_reasons=reasons,
            model_generated=False, runtime_assembled=True,
            status=entry.get('status'), stage=entry.get('stage'),
            role=entry.get('role'), patch_digest=entry.get('patch_digest'),
        )
        row['parent_refs'] = parent_refs
        return self.record_view(row)

    def record_verification(self, result):
        """Append a sanitized L3 verification result; never formal training evidence."""
        entry = copy.deepcopy(result)
        if entry.get('training_eligible') is True:
            raise ValueError('training_eligible must remain False')
        entry['training_eligible'] = False
        entry.setdefault('version', LAYERED_VERSION)
        entry.setdefault('kind', 'layered-verification-result')
        entry.setdefault('role', 'L3')
        profile = role_definition(entry['role'])
        entry.setdefault('role_name', profile['name'])
        entry.setdefault('layer_index', profile['layer_index'])
        public(entry)
        identity = [entry.get('trajectory_id'), entry.get('attempt_id'), entry.get('patch_digest'),
                    entry.get('status'), entry.get('stage'), entry.get('error_code'),
                    entry.get('test_result')]
        record_id = 'layered-verification:' + digest(identity)
        if self._persist_and_index(record_id, entry):
            self.verifications.append(copy.deepcopy(entry))
        self._record_verification_view(entry)
        return copy.deepcopy(entry)


def _producer_identity(producer):
    provider = (getattr(producer, 'provider', None)
                or getattr(producer, 'provider_name', None)
                or 'unknown')
    model = (getattr(producer, 'model', None)
             or getattr(producer, '_model', None)
             or 'unknown')
    return str(provider), str(model)


class StatelessRoleInvoker:
    """Invoke one role at a time with a fresh request; keep no conversation history."""

    def __init__(self, producer, *, template_dir=None, role_templates=None, limits=None,
                 trajectory=None, repair_adapter=None, store=None, run_id=None, ledger=None,
                 view='legacy'):
        if not (callable(getattr(producer, 'propose', None)) or callable(producer)):
            raise TypeError('producer must provide propose(request) or be callable')
        self.producer = producer
        self.limits = resolve_limits(limits)
        self.view = normalize_view(view)
        self.templates = _load_templates(role_templates=role_templates,
                                         template_dir=template_dir, view=self.view)
        self.trajectory = trajectory
        self.repair_adapter = repair_adapter
        self._repair_bridge = None
        self.store = store if store is not None else (getattr(trajectory, 'store', None) if trajectory is not None else None)
        self.run_id = run_id
        self.ledger = ledger if ledger is not None else (TraceLedger(self.store) if self.store is not None else None)
        self.last_call_reused = False

    def _get_repair_bridge(self):
        if self.repair_adapter is False or self.store is None:
            return None
        if self._repair_bridge is None:
            self._repair_bridge = RepairBridge(self.store, self.repair_adapter)
        return self._repair_bridge

    @staticmethod
    def _repair_summary(outcome, item):
        keys = ('status', 'verified', 'reason', 'reasons', 'item_id', 'operation_id',
                'repair_trace_ref', 'candidate_ref', 'candidate_event_id', 'transport', 'error_type')
        summary = {key: copy.deepcopy(outcome[key]) for key in keys if key in outcome}
        summary.setdefault('item_id', item['item_id'])
        summary['training_eligible'] = False
        return summary

    @staticmethod
    def _prompt_material(request):
        visible_request = {key: value for key, value in request.items() if key != 'system_prompt'}
        return request.get('system_prompt', '') + '\n' + canonical(visible_request)

    @staticmethod
    def _completion_material(raw):
        if raw is None:
            return ''
        return raw if isinstance(raw, str) else canonical(raw)

    def template(self, role_id):
        role_definition(role_id)
        return self.templates[role_id]

    def build_request(self, role_id, projection, *, response_schema=None, system_prompt=None):
        profile = role_definition(role_id)
        validate_role_projection(role_id, projection, limits=self.limits, view=self.view)
        projection_copy = copy.deepcopy(projection)
        schema = (copy.deepcopy(response_schema) if response_schema is not None
                  else _role_output_schema(role_id, projection_copy, self.limits, view=self.view))
        request = dict(
            version=LAYERED_VERSION,
            role=dict((key, copy.deepcopy(list(profile[key]) if key == 'allowed_tools' else profile[key])) for key in
                      ('id', 'name', 'display_name', 'layer_index', 'description', 'allowed_tools', 'can_edit', 'can_execute')),
            system_prompt=(system_prompt if isinstance(system_prompt, str)
                           else self.templates[role_id]),
            response_schema=copy.deepcopy(schema),
            projection=projection_copy,
            session_policy=dict(stateless=True, single_role=True, conversation_history=False,
                                cross_layer_transport='runtime-structured-message'),
        )
        # The operator-injected prompt is trusted config and is never persisted;
        # scan only the structured payload/schema/projection for private fields.
        public({key: value for key, value in request.items() if key != 'system_prompt'})
        return request

    def _expanded_summary(self, role_id, message, projection):
        if self.view != LIGHTWEIGHT_VIEW or role_id != 'L2':
            return None
        if not isinstance(message, Mapping) or message.get('kind') != lw.PLAN_KIND:
            return None
        expanded = lw.expand_plan(message, projection)
        return dict(
            view=LIGHTWEIGHT_VIEW,
            original_digest=digest(message),
            expanded_digest=digest(expanded),
            lossless_v1=bool(expanded.get('lossless_v1')),
            non_lossless_reasons=list(expanded.get('non_lossless_reasons') or []),
            strict_validation='NOT_APPLIED',
            formal_pass=False,
            binding_authorized=False,
            executable=False,
            training_eligible=False,
        )

    def _call_producer(self, request):
        method = getattr(self.producer, 'propose', None)
        if not callable(method):
            method = self.producer
        return method(copy.deepcopy(request))

    @staticmethod
    def _unwrap(response):
        if isinstance(response, dict) and 'data' in response and 'kind' not in response:
            transport = response.get('transport')
            return (response.get('data'),
                    (transport if isinstance(transport, str) and transport else 'unspecified'),
                    response.get('usage'))
        return response, 'unspecified', None

    def _remember(self, **kwargs):
        if self.trajectory is not None:
            return self.trajectory.record_invocation(**kwargs)
        return None

    def invoke(self, role_id, projection, *, trajectory_id=None, invocation_id=None,
               run_id=None, task_id=None, attempt=1, call_kind='original',
               response_schema=None, system_prompt=None, validator=None,
               parent=None, parent_refs=None):
        profile = role_definition(role_id)
        trajectory_id = trajectory_id or ('trajectory-' + uuid.uuid4().hex)
        invocation_id = invocation_id or ('inv-' + uuid.uuid4().hex)
        node_id = projection.get('node_id') if isinstance(projection, dict) and isinstance(projection.get('node_id'), str) else None
        template_digest = digest(system_prompt if isinstance(system_prompt, str) else self.templates[role_id])
        effective_run_id = run_id if run_id is not None else self.run_id
        effective_task_id = task_id if task_id is not None else node_id
        self.last_call_reused = False
        ledger_active = bool(effective_run_id and effective_task_id and self.ledger and call_kind in {'original', 'compensation'})
        call_key = None
        cached_call = None
        if ledger_active:
            call_key = self.ledger.idempotency_key(
                effective_run_id, effective_task_id, role_id, attempt, call_kind
            )
            cached_call = self.ledger.get(call_key)
            if cached_call and not cached_call.get('completed'):
                raise RuntimeError('trace call is in flight; refusing to duplicate model call')

        input_ref = None
        call_input_digest = None
        call_meta = {}
        candidate_batch_ref = None
        selected_candidate_id = None
        actual_candidate_count = None
        try:
            request = self.build_request(role_id, projection,
                                         response_schema=response_schema,
                                         system_prompt=system_prompt)
        except Exception as error:
            safe_projection = projection
            try:
                public(projection)
            except (ValueError, TypeError):
                safe_projection = None
            try:
                self._remember(role_id=role_id, trajectory_id=trajectory_id, invocation_id=invocation_id,
                               node_id=node_id, status='REJECTED', projection=safe_projection,
                               template_digest=template_digest, error=error,
                               run_id=effective_run_id, attempt=attempt, call_kind=call_kind,
                               parent=parent, parent_refs=parent_refs)
            except Exception:
                pass
            raise

        schema_digest = digest(request['response_schema'])
        prompt_material = self._prompt_material(request)
        provider_name, model_name = _producer_identity(self.producer)
        call_input = dict(
            kind='layered-call-input', version=LAYERED_VERSION, role=role_id,
            template_digest=template_digest, schema_digest=schema_digest,
            projection=copy.deepcopy(request['projection']),
            response_schema=copy.deepcopy(request['response_schema']),
            role_definition=copy.deepcopy(request['role']),
            session_policy=copy.deepcopy(request['session_policy']),
            system_prompt_digest=digest(request['system_prompt']),
            training_eligible=False,
        )
        try:
            public(call_input)
            if self.store is not None:
                input_ref = self.store.artifact(call_input)
                call_input_digest = digest(call_input)
        except (ValueError, TypeError, OSError):
            input_ref, call_input_digest = None, None

        def _remember_ctx(**kwargs):
            kwargs.setdefault('parent', parent)
            kwargs.setdefault('parent_refs', parent_refs)
            kwargs.setdefault('provider', provider_name)
            kwargs.setdefault('model', model_name)
            if input_ref is not None:
                kwargs.setdefault('input_ref', input_ref)
            for meta_key in ('sampling', 'model_version', 'model_version_source'):
                if call_meta.get(meta_key) is not None:
                    kwargs.setdefault(meta_key, copy.deepcopy(call_meta[meta_key]))
            return self._remember(**kwargs)
        raw = None
        raw_safe = False
        adapted = None
        context_fills = []
        repair_context_fills = []
        transport = 'unspecified'
        usage = None
        recorded = False
        ledger_already_recorded = False
        started_at = utc_now()
        started_monotonic = time.monotonic()

        replay_call = cached_call if (cached_call and cached_call.get('completed')) else None
        if ledger_active and replay_call is None:
            claimed = self.ledger.claim(
                run_id=effective_run_id, task_id=effective_task_id,
                layer=role_id, attempt=attempt, call_kind=call_kind,
                provider=provider_name, model=model_name,
                started_at=started_at,
            )
            if claimed['state'] == 'completed':
                replay_call = claimed['call']
            elif claimed['state'] == 'in_flight':
                raise RuntimeError('trace call is in flight; refusing to duplicate model call')

        if replay_call is not None:
            self.last_call_reused = True
            ledger_already_recorded = True
            if replay_call.get('status') == 'INFRASTRUCTURE_ERROR' and not replay_call.get('raw_ref'):
                reason = ((replay_call.get('error') or {}).get('reason')
                          or 'recorded infrastructure failure')
                # Replayed infrastructure failures do not issue a second call.
                raise RuntimeError(str(reason))
            raw_ref = replay_call.get('raw_ref')
            if not raw_ref:
                raise ValueError('completed ledger call has no raw response artifact')
            raw = self.store.read(raw_ref)
            transport = replay_call.get('transport') or 'ledger-replay'
            for meta_key in ('sampling', 'model_version', 'model_version_source'):
                if replay_call.get(meta_key) is not None:
                    call_meta[meta_key] = copy.deepcopy(replay_call[meta_key])
            candidate_batch_ref = replay_call.get('candidate_batch_ref')
            selected_candidate_id = replay_call.get('selected_candidate_id')
            actual_candidate_count = replay_call.get('candidate_count')

        if not ledger_already_recorded:
            try:
                response = self._call_producer(request)
                if isinstance(response, dict):
                    for meta_key in ('sampling', 'model_version',
                                     'model_version_source'):
                        if response.get(meta_key) is not None:
                            call_meta[meta_key] = copy.deepcopy(response[meta_key])
            except Exception as error:
                attempted_sampling = getattr(self.producer, 'last_attempt_sampling', None)
                if isinstance(attempted_sampling, dict) and call_meta.get('sampling') is None:
                    call_meta['sampling'] = copy.deepcopy(attempted_sampling)
                if type(error).__name__ == 'CallCapReached':
                    # No model call was issued.  With an active ledger this is a
                    # resumable budget block, not a completed invocation record.
                    if ledger_active and call_key is not None:
                        try:
                            self.ledger.abandon(call_key)
                        except Exception:
                            pass
                    if not ledger_active:
                        try:
                            _remember_ctx(
                                role_id=role_id, trajectory_id=trajectory_id,
                                invocation_id=invocation_id, node_id=node_id,
                                status='REJECTED', projection=request['projection'],
                                template_digest=template_digest,
                                schema_digest=schema_digest, error=error,
                                run_id=effective_run_id, attempt=attempt,
                                call_kind=call_kind,
                            )
                        except Exception:
                            pass
                    raise
                if ledger_active:
                    try:
                        self.ledger.finish(
                            call_key, status='INFRASTRUCTURE_ERROR', completed=True,
                            provider=provider_name, model=model_name, usage=None,
                            prompt_text=prompt_material, completion_text='',
                            transport=transport, error=error,
                            outcome='ENVIRONMENT_INFRASTRUCTURE',
                            started_at=started_at,
                            duration_ms=int((time.monotonic() - started_monotonic) * 1000),
                            sampling=call_meta.get('sampling'),
                            model_version=call_meta.get('model_version'),
                            model_version_source=call_meta.get('model_version_source'),
                            input_ref=input_ref, input_digest=call_input_digest,
                            template_digest=template_digest,
                            schema_digest=schema_digest,
                        )
                        self.ledger.record_route(
                            run_id=effective_run_id, task_id=effective_task_id,
                            layer=role_id, attempt=attempt,
                            category=FAILURE_ENVIRONMENT_INFRASTRUCTURE,
                            route=ROUTE_ENVIRONMENT_REPORT_ONLY,
                            repair_allowed=False, repair_attempted=False,
                            outcome_status='INFRASTRUCTURE_ERROR', failure=error,
                            original_call_key=call_key,
                            provider=provider_name, model=model_name,
                        )
                    except Exception:
                        pass
                try:
                    _remember_ctx(
                        role_id=role_id, trajectory_id=trajectory_id,
                        invocation_id=invocation_id, node_id=node_id,
                        status='REJECTED', projection=request['projection'],
                        transport=transport, template_digest=template_digest,
                        schema_digest=schema_digest, error=error,
                        run_id=effective_run_id, attempt=attempt,
                        call_kind=call_kind,
                    )
                except Exception:
                    pass
                raise
            raw, transport, usage = self._unwrap(response)
            choices = response.get('candidates') if isinstance(response, dict) else None
            if isinstance(choices, list) and choices and self.store is not None:
                candidate_rows = []
                first_valid = None
                for index, choice in enumerate(choices):
                    candidate_raw = choice.get('content') if isinstance(choice, dict) else None
                    candidate_adapted = None
                    candidate_public = False
                    candidate_raw_public = False
                    candidate_id = 'lw-decision-candidate:' + digest([
                        effective_run_id, effective_task_id, role_id, attempt,
                        call_kind, invocation_id, index])
                    verdict = dict(status='REJECTED', reason='unvalidated')
                    try:
                        safe(candidate_raw)
                        public(candidate_raw)
                        candidate_raw_public = True
                        candidate_adapted = adapt_role_output(
                            candidate_raw, max_bytes=self.limits['max_projection_chars'],
                            max_depth=lw.DEFAULT_JSON_MAX_DEPTH) if self.view == LIGHTWEIGHT_VIEW else adapt_role_output(candidate_raw)
                        candidate_value, _ = fill_role_context_defaults(
                            role_id, candidate_adapted['value'], request['projection'],
                            self.limits, view=self.view)
                        public(candidate_value)
                        candidate_public = True
                        if validator is not None:
                            candidate_message = validator(candidate_value)
                        else:
                            candidate_message = validate_role_output(
                                role_id, candidate_value, projection=request['projection'],
                                limits=self.limits, view=self.view)
                        verdict = dict(status='VALID',
                                       honest_unknown=is_unknown_outcome(candidate_message))
                        if first_valid is None:
                            first_valid = (candidate_id, candidate_raw)
                    except Exception as candidate_error:
                        if candidate_adapted is not None and not candidate_public:
                            try:
                                public(candidate_adapted['value'])
                                candidate_public = True
                            except (ValueError, TypeError):
                                pass
                        elif candidate_adapted is None:
                            candidate_public = candidate_raw_public
                        verdict = dict(status='REJECTED',
                                       error_type=type(candidate_error).__name__,
                                       reason=str(candidate_error)[:512])
                    raw_ref = self.store.artifact(candidate_raw) if candidate_public else None
                    row = dict(
                        kind='lw-decision-candidate', version='0.1',
                        candidate_id=candidate_id, run_id=effective_run_id,
                        task_id=effective_task_id, role=role_id,
                        invocation_id=invocation_id, attempt=attempt,
                        call_kind=call_kind, choice_index=index,
                        parent_refs=list(parent_refs or ()),
                        input_ref=input_ref, raw_ref=raw_ref,
                        raw_output=candidate_raw if candidate_public else None,
                        raw_withheld=not candidate_public,
                        finish_reason=choice.get('finish_reason') if isinstance(choice, dict) else None,
                        sampling=copy.deepcopy(call_meta.get('sampling')),
                        validation=verdict, selected=False,
                        negative_control=False, training_eligible=False,
                        evaluation_input=dict(public_input_ref=input_ref,
                                              candidate_raw_ref=raw_ref,
                                              validator_result=verdict,
                                              private_evidence_included=False),
                        evaluation=dict(status='UNSCORED'),
                        decision_history=(extract_candidate_history(role_id, candidate_adapted['value'])
                                          if verdict['status'] == 'VALID' else None),
                        primitive_decisions=(copy.deepcopy(candidate_adapted['value'])
                                             if verdict['status'] == 'VALID' and role_id == 'L2'
                                             else None),
                        local_implementation=(copy.deepcopy(candidate_adapted['value'])
                                              if verdict['status'] == 'VALID' and role_id == 'L3'
                                              else None),
                        admission=dict(status='NOT_ADMITTED', install=False,
                                       training_eligible=False),
                    )
                    candidate_rows.append(row)
                if first_valid is not None:
                    selected_candidate_id, raw = first_valid
                else:
                    selected_candidate_id = candidate_rows[0]['candidate_id']
                    raw = candidate_rows[0]['raw_output']
                for row in candidate_rows:
                    row['selected'] = row['candidate_id'] == selected_candidate_id
                    self.store.append('raw', row['candidate_id'], row)
                candidate_batch_ref = self.store.artifact(dict(
                    kind='lw-candidate-batch', candidate_ids=[r['candidate_id'] for r in candidate_rows],
                    selected_candidate_id=selected_candidate_id,
                    model_request_count=1, mode='best_of_n', training_eligible=False))
                actual_candidate_count = len(candidate_rows)

        try:
            safe(raw)
            public(raw)
            raw_safe = True
            if self.view == LIGHTWEIGHT_VIEW:
                adapted = adapt_role_output(
                    raw, max_bytes=self.limits['max_projection_chars'],
                    max_depth=lw.DEFAULT_JSON_MAX_DEPTH)
            else:
                adapted = adapt_role_output(raw)
            filled_value, context_fills = fill_role_context_defaults(
                role_id, adapted['value'], request['projection'], self.limits,
                view=self.view)
            adapted = copy.deepcopy(adapted)
            adapted['value'] = filled_value
            public(adapted['value'])
            if validator is not None:
                message = validator(adapted['value'])
            else:
                message = validate_role_output(role_id, adapted['value'],
                                               projection=request['projection'],
                                               limits=self.limits, view=self.view)
        except Exception as error:
            decision = classify_failure(error)
            if ledger_active and not ledger_already_recorded:
                initial_status = {
                    FAILURE_SCHEMA_FORMAT: 'SCHEMA_ERROR',
                    FAILURE_BUSINESS_SEMANTIC: 'BUSINESS_ERROR',
                    FAILURE_ENVIRONMENT_INFRASTRUCTURE: 'INFRASTRUCTURE_ERROR',
                    FAILURE_UNKNOWN_INSUFFICIENT_INFO: 'UNKNOWN_INSUFFICIENT_INFO',
                }.get(decision['category'], 'INFRASTRUCTURE_ERROR')
                try:
                    self.ledger.finish(
                        call_key, status=initial_status, completed=True,
                        provider=provider_name, model=model_name, usage=usage,
                        prompt_text=prompt_material,
                        completion_text=self._completion_material(raw),
                        transport=transport, raw=raw if raw_safe else None,
                        error=error, outcome=decision['category'],
                        started_at=started_at,
                        duration_ms=int((time.monotonic() - started_monotonic) * 1000),
                        sampling=call_meta.get('sampling'),
                        model_version=call_meta.get('model_version'),
                        model_version_source=call_meta.get('model_version_source'),
                        input_ref=input_ref, input_digest=call_input_digest,
                        template_digest=template_digest,
                        schema_digest=schema_digest,
                        candidate_batch_ref=candidate_batch_ref,
                        candidate_count=actual_candidate_count,
                        selected_candidate_id=selected_candidate_id,
                    )
                except Exception:
                    pass

            repair_summary = None
            repair_call_key = None
            if decision['repair_allowed'] and self.store is not None:
                bridge = self._get_repair_bridge()
                if bridge is not None:
                    try:
                        context = dict(role=role_id, projection=copy.deepcopy(request['projection']),
                                       response_schema=copy.deepcopy(request['response_schema']),
                                       validation_profile='layered_role_output', limits=copy.deepcopy(self.limits))
                        candidate = adapted['value'] if adapted and adapted.get('value') is not None else (raw if raw_safe else None)
                        item = bridge.enqueue_failure(
                            run_id=effective_run_id or trajectory_id,
                            task_id=effective_task_id or invocation_id,
                            target=request['projection'].get('node_id') or role_id,
                            failure_id=invocation_id, failure=failure_for_repair(error, 'layered.invoke'),
                            before=context, after=context, context=context, candidate=candidate,
                            mode=getattr(self.producer, 'mode', 'unknown'), source_record_id=invocation_id)

                        def validate_repaired(value):
                            repaired_filled, fills = fill_role_context_defaults(
                                role_id, value, request['projection'], self.limits,
                                view=self.view)
                            repair_context_fills.extend(fills)
                            public(repaired_filled)
                            if validator is not None:
                                return validator(repaired_filled)
                            return validate_role_output(role_id, repaired_filled,
                                                        projection=request['projection'],
                                                        limits=self.limits, view=self.view)

                        ledger_context = None
                        if ledger_active:
                            repair_attempt = int(attempt) + 1
                            repair_call_key = self.ledger.idempotency_key(
                                effective_run_id, effective_task_id, role_id,
                                repair_attempt, 'repair'
                            )
                            ledger_context = dict(
                                run_id=effective_run_id, task_id=effective_task_id,
                                layer=role_id, attempt=repair_attempt,
                                call_kind='repair', route=decision['route'],
                                original_call_key=call_key,
                            )
                        outcome = bridge.maybe_repair(
                            item, operation_id='layered-repair:' + invocation_id,
                            response_schema=request['response_schema'],
                            validate=validate_repaired,
                            validate_label='layered_role_output:' + role_id,
                            ledger_context=ledger_context,
                        )
                        repair_summary = self._repair_summary(outcome, item)
                        if ledger_active:
                            attempted = outcome.get('status') in {'VERIFIED', 'REJECTED', 'PROVIDER_ERROR'}
                            self.ledger.record_route(
                                run_id=effective_run_id, task_id=effective_task_id,
                                layer=role_id, attempt=attempt,
                                category=decision['category'], route=decision['route'],
                                repair_allowed=True, repair_attempted=attempted,
                                repair_status=outcome.get('status'),
                                revalidated=outcome.get('status') in {'VERIFIED', 'REJECTED'},
                                original_call_key=call_key,
                                repair_call_key=repair_call_key if attempted else None,
                                outcome_status=outcome.get('status'), failure=error,
                                provider=provider_name, model=model_name,
                            )
                        if outcome.get('verified') and outcome.get('output') is not None:
                            repaired_value, extra_fills = fill_role_context_defaults(
                                role_id, outcome['output'], request['projection'], self.limits,
                                view=self.view)
                            if extra_fills:
                                repair_context_fills.extend(extra_fills)
                            if validator is not None:
                                message = validator(repaired_value)
                            else:
                                message = validate_role_output(role_id, repaired_value,
                                                               projection=request['projection'],
                                                               limits=self.limits, view=self.view)
                            adaptation_report = copy.deepcopy(outcome.get('adaptation') or {'applied': [], 'semantic_repairs': False})
                            repair_fill_summary = _context_fill_summary(
                                list(context_fills) + list(repair_context_fills))
                            envelope = dict(
                                version=LAYERED_VERSION, kind='layered_role_message',
                                role=role_id, role_name=profile['name'], layer_index=profile['layer_index'],
                                node_id=request['projection']['node_id'],
                                invocation_id=invocation_id, trajectory_id=trajectory_id,
                                content=copy.deepcopy(message), adaptation=adaptation_report,
                                transport='repair', repair=copy.deepcopy(repair_summary), training_eligible=False,
                            )
                            if repair_fill_summary is not None:
                                envelope['harness_context_fill'] = copy.deepcopy(repair_fill_summary)
                            expanded_summary = self._expanded_summary(
                                role_id, message, request['projection'])
                            if self.view != LEGACY_VIEW:
                                envelope['view'] = self.view
                            if expanded_summary is not None:
                                envelope['expanded_summary'] = copy.deepcopy(expanded_summary)
                            public(envelope)
                            _remember_ctx(role_id=role_id, trajectory_id=trajectory_id, invocation_id=invocation_id,
                                           node_id=node_id, status='ACCEPTED', projection=request['projection'],
                                           raw=raw if raw_safe else None, adapted=repaired_value, message=message,
                                           adaptation=adaptation_report, transport='repair',
                                           template_digest=template_digest, schema_digest=schema_digest,
                                           repair=copy.deepcopy(repair_summary),
                                           harness_context_fill=repair_fill_summary,
                                           run_id=effective_run_id, attempt=attempt, call_kind=call_kind,
                                           view=(self.view if self.view != LEGACY_VIEW else None),
                                           expanded_summary=expanded_summary,
                                           model_generated=True)
                            return envelope
                    except Exception as repair_error:
                        repair_summary = dict(status='REPAIR_ERROR', verified=False,
                            reason='sensitive or unreadable repair failure withheld',
                            error_type=type(repair_error).__name__, training_eligible=False)
                        if ledger_active:
                            try:
                                self.ledger.record_route(
                                    run_id=effective_run_id, task_id=effective_task_id,
                                    layer=role_id, attempt=attempt,
                                    category=decision['category'], route=decision['route'],
                                    repair_allowed=True, repair_attempted=False,
                                    repair_status='REPAIR_ERROR', revalidated=False,
                                    original_call_key=call_key, outcome_status='REPAIR_ERROR',
                                    failure=error, provider=provider_name, model=model_name,
                                )
                            except Exception:
                                pass
            elif ledger_active:
                try:
                    self.ledger.record_route(
                        run_id=effective_run_id, task_id=effective_task_id,
                        layer=role_id, attempt=attempt,
                        category=decision['category'], route=decision['route'],
                        repair_allowed=False, repair_attempted=False,
                        revalidated=False, original_call_key=call_key,
                        outcome_status=type(error).__name__, failure=error,
                        provider=provider_name, model=model_name,
                    )
                except Exception:
                    pass

            if not recorded:
                try:
                    remember = dict(role_id=role_id, trajectory_id=trajectory_id, invocation_id=invocation_id,
                                    node_id=node_id, status='REJECTED', projection=request['projection'],
                                    raw=raw if raw_safe else None, adapted=(adapted['value'] if adapted else None),
                                    adaptation=(adapted['report'] if adapted else None), transport=transport,
                                    template_digest=template_digest, schema_digest=schema_digest, error=error,
                                    harness_context_fill=_context_fill_summary(context_fills),
                                    run_id=effective_run_id, attempt=attempt, call_kind=call_kind)
                    if repair_summary is not None:
                        remember['repair'] = copy.deepcopy(repair_summary)
                    remember['model_generated'] = bool(raw_safe)
                    _remember_ctx(**remember)
                except Exception:
                    pass
            raise

        unknown_output = is_unknown_outcome(message)
        if ledger_active and not ledger_already_recorded:
            try:
                self.ledger.finish(
                    call_key, status='ACCEPTED', completed=True,
                    provider=provider_name, model=model_name, usage=usage,
                    prompt_text=prompt_material,
                    completion_text=self._completion_material(raw),
                    transport=transport, raw=raw if raw_safe else None,
                    outcome=('UNKNOWN_INSUFFICIENT_INFO' if unknown_output else 'VALID'),
                    started_at=started_at,
                    duration_ms=int((time.monotonic() - started_monotonic) * 1000),
                    sampling=call_meta.get('sampling'),
                    model_version=call_meta.get('model_version'),
                    model_version_source=call_meta.get('model_version_source'),
                    input_ref=input_ref, input_digest=call_input_digest,
                    template_digest=template_digest,
                    schema_digest=schema_digest,
                    candidate_batch_ref=candidate_batch_ref,
                    candidate_count=actual_candidate_count,
                    selected_candidate_id=selected_candidate_id,
                )
            except Exception:
                pass
        if ledger_active and unknown_output:
            try:
                self.ledger.record_route(
                    run_id=effective_run_id, task_id=effective_task_id,
                    layer=role_id, attempt=attempt,
                    category=FAILURE_UNKNOWN_INSUFFICIENT_INFO,
                    route=ROUTE_UPWARD_NO_REPAIR,
                    repair_allowed=False, repair_attempted=False, revalidated=False,
                    original_call_key=call_key,
                    outcome_status=message.get('status') or 'UNKNOWN',
                    provider=provider_name, model=model_name,
                )
            except Exception:
                pass

        fill_summary = _context_fill_summary(context_fills)
        envelope = dict(
            version=LAYERED_VERSION, kind='layered_role_message',
            role=role_id, role_name=profile['name'], layer_index=profile['layer_index'],
            node_id=request['projection']['node_id'],
            invocation_id=invocation_id, trajectory_id=trajectory_id,
            content=copy.deepcopy(message), adaptation=copy.deepcopy(adapted['report']),
            transport=transport, training_eligible=False,
        )
        if fill_summary is not None:
            envelope['harness_context_fill'] = copy.deepcopy(fill_summary)
        expanded_summary = self._expanded_summary(role_id, message, request['projection'])
        if self.view != LEGACY_VIEW:
            envelope['view'] = self.view
        if expanded_summary is not None:
            envelope['expanded_summary'] = copy.deepcopy(expanded_summary)
        public(envelope)
        _remember_ctx(role_id=role_id, trajectory_id=trajectory_id, invocation_id=invocation_id,
                       node_id=node_id, status='ACCEPTED', projection=request['projection'],
                       raw=raw if raw_safe else None, adapted=adapted['value'], message=message,
                       adaptation=adapted['report'], transport=transport,
                       template_digest=template_digest, schema_digest=schema_digest,
                       harness_context_fill=fill_summary,
                       run_id=effective_run_id, attempt=attempt, call_kind=call_kind,
                       view=(self.view if self.view != LEGACY_VIEW else None),
                       expanded_summary=expanded_summary,
                       model_generated=bool(raw_safe))
        recorded = True
        return envelope


class PatchVerificationError(ValueError):
    """A proposed L3 edit does not match the snapshot or cannot be applied."""

    def __init__(self, code, reason, *, stage='patch-match', **details):
        self.code = code
        self.stage = stage
        self.details = dict(details)
        super().__init__(reason)


class L3PatchSnapshot:
    """Bounded immutable text snapshot with a deterministic base hash.

    The base hash is ``digest({relative_path: exact_text})``. Reading from a
    directory reuses the bounded, sensitive-path-skipping ReadOnlyRepoSnapshot;
    no original repository file is ever modified by this module.
    """

    def __init__(self, source, *, limits=None):
        self.limits = resolve_limits(limits)
        if isinstance(source, L3PatchSnapshot):
            files = copy.deepcopy(dict(source.files))
        elif isinstance(source, ReadOnlyRepoSnapshot):
            files = copy.deepcopy(source.files)
        elif isinstance(source, Mapping):
            files = dict(ReadOnlyRepoSnapshot(source, limits=self.limits).files)
        elif isinstance(source, os.PathLike):
            files = dict(ReadOnlyRepoSnapshot(Path(source), limits=self.limits).files)
        else:
            raise TypeError('L3 patch snapshot requires a mapping, ReadOnlyRepoSnapshot or PathLike')
        self.base_hash = digest(files)
        self.files = MappingProxyType(files)

    def as_dict(self):
        return copy.deepcopy(dict(self.files))


class IndependentTestRunner:
    """Fixture-level independent test execution interface.

    Callers must explicitly inject an implementation. The runner receives only
    a private temporary copy and sanitized context. This harness never starts a
    shell, network client or original-repository write. Fixture cases are
    trusted operator-provided callables, so this is explicit fixture isolation,
    not an OS sandbox.
    """

    mode = 'offline-fixture'
    isolation_boundary = 'temporary-copy-only; operator-injected fixture tests; not an OS sandbox'
    network_enabled = False
    os_sandbox = False

    def run(self, root, *, context):
        raise NotImplementedError


class FixtureTestRunner(IndependentTestRunner):
    """Offline fixture runner: named operator checks over a temporary copy."""

    def __init__(self, cases, *, name='fixture-tests', limits=None):
        self.limits = resolve_limits(limits)
        self.name = str(name)
        if isinstance(cases, Mapping):
            rows = list(cases.items())
        else:
            rows = list(cases)
        if len(rows) > self.limits['max_array_items']:
            raise ValueError('too many fixture test cases')
        normalized = []
        for row in rows:
            if isinstance(row, Mapping):
                case_name, check = row.get('name'), row.get('check')
            else:
                try:
                    case_name, check = row
                except (TypeError, ValueError) as error:
                    raise ValueError('fixture case must be a (name, callable) pair') from error
            if not isinstance(case_name, str) or not case_name.strip():
                raise ValueError('fixture case name must be nonempty text')
            if not callable(check):
                raise ValueError('fixture case check must be callable')
            normalized.append((case_name, check))
        self.cases = tuple(normalized)

    def run(self, root, *, context=None):
        root = Path(root)
        context = copy.deepcopy(context or {})
        results = []
        for case_name, check in self.cases:
            entry = dict(name=case_name)
            try:
                observed = check(root, copy.deepcopy(context))
                if isinstance(observed, bool):
                    status = 'PASS' if observed else 'FAIL'
                elif isinstance(observed, Mapping):
                    status = str(observed.get('status', 'UNKNOWN')).upper()
                    if status not in {'PASS', 'FAIL', 'UNKNOWN'}:
                        status = 'UNKNOWN'
                        entry['reason'] = 'fixture returned an unsupported status'
                    elif observed.get('reason') is not None:
                        entry['reason'] = _sanitized_reason(observed.get('reason'), self.limits)
                else:
                    status = 'UNKNOWN'
                    entry['reason'] = 'fixture must return bool or mapping'
            except Exception as error:
                status = 'FAIL'
                detail = failure(error, 'layered.l3.fixture', 'TEST_ERROR')
                entry['reason'] = _sanitized_reason(detail['reason'], self.limits)
                entry['error_type'] = detail['error_type']
            entry['status'] = status
            results.append(entry)
        if any(row['status'] == 'FAIL' for row in results):
            status = 'FAIL'
        elif not results or any(row['status'] == 'UNKNOWN' for row in results):
            status = 'UNKNOWN'
        else:
            status = 'PASS'
        payload = dict(
            kind='l3_fixture_test_result', mode=self.mode, name=self.name, status=status,
            cases=results, isolation_boundary=self.isolation_boundary,
            network_enabled=False, os_sandbox=False, training_eligible=False,
        )
        public(payload)
        return copy.deepcopy(payload)


def _sanitized_reason(value, limits):
    text = str(value).strip() if value is not None else ''
    if not text:
        text = 'unspecified'
    try:
        safe(text)
    except ValueError:
        text = 'sensitive diagnostic withheld'
    return text[:limits['max_text_chars']]


def _line_selection(text, start_line, end_line):
    raw = text.splitlines(keepends=True)
    if start_line < 1 or end_line < start_line or end_line > len(raw):
        raise PatchVerificationError(
            'LINE_RANGE_OUT_OF_BOUNDS', 'line range lies outside the snapshot file',
            details=dict(start_line=start_line, end_line=end_line, available_lines=len(raw)))
    selected_raw = ''.join(raw[start_line - 1:end_line])
    if selected_raw.endswith('\r\n'):
        body, terminator = selected_raw[:-2], '\r\n'
    elif selected_raw.endswith('\n'):
        body, terminator = selected_raw[:-1], '\n'
    elif selected_raw.endswith('\r'):
        body, terminator = selected_raw[:-1], '\r'
    else:
        body, terminator = selected_raw, ''
    return raw, body, terminator


def _patched_l3_text(snapshot, edit):
    path = edit['path']
    if path not in snapshot.files:
        raise PatchVerificationError('FILE_NOT_IN_SNAPSHOT', 'target path is absent from the base snapshot',
                                     details=dict(path=path))
    text = snapshot.files[path]
    start, end = edit['start_line'], edit['end_line']
    raw, selected_body, terminator = _line_selection(text, start, end)
    prefix_file = ''.join(raw[:start - 1])
    suffix_file = ''.join(raw[end:])
    if edit['mode'] == 'patch':
        if edit['original'] != selected_body:
            raise PatchVerificationError(
                'ORIGINAL_MISMATCH',
                'patch original text does not exactly match the selected snapshot lines',
                details=dict(path=path, start_line=start, end_line=end,
                             expected_digest=digest(edit['original']),
                             actual_digest=digest(selected_body)))
        new_body = edit['replacement']
    else:
        prefix = edit['prefix']
        suffix = edit['suffix']
        if (len(prefix) + len(suffix) > len(selected_body)
                or not selected_body.startswith(prefix) or not selected_body.endswith(suffix)):
            raise PatchVerificationError(
                'FIM_CONTEXT_MISMATCH',
                'FIM prefix/suffix do not exactly anchor the selected snapshot lines',
                details=dict(path=path, start_line=start, end_line=end,
                             actual_digest=digest(selected_body)))
        new_body = prefix + edit['replacement'] + suffix
    return prefix_file + new_body + (terminator if new_body else '') + suffix_file


def _materialize_snapshot(files, root, limits):
    for rel in sorted(files):
        _safe_path(rel, limits, 'L3')
        destination = root / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(files[rel].encode('utf-8'))


def _atomic_write_bytes(path, content):
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('wb') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _normalize_runner_result(value, limits):
    if not isinstance(value, Mapping):
        return dict(status='UNKNOWN', cases=[], reason='test runner must return a mapping')
    raw_status = value.get('status')
    status = str(raw_status).upper() if isinstance(raw_status, str) else 'UNKNOWN'
    reason = ''
    if status not in {'PASS', 'FAIL', 'UNKNOWN'}:
        status = 'UNKNOWN'
        reason = 'test runner returned an unsupported status'
    elif value.get('reason') is not None:
        reason = _sanitized_reason(value.get('reason'), limits)
    rows = value.get('cases') if isinstance(value.get('cases'), list) else []
    cases = []
    for row in rows[:limits['max_array_items']]:
        if not isinstance(row, Mapping):
            continue
        case_status = str(row.get('status', 'UNKNOWN')).upper()
        if case_status not in {'PASS', 'FAIL', 'UNKNOWN'}:
            case_status = 'UNKNOWN'
        case = dict(name=_sanitized_reason(row.get('name') or 'unnamed', limits), status=case_status)
        if row.get('reason') is not None:
            case['reason'] = _sanitized_reason(row.get('reason'), limits)
        if row.get('error_type') is not None:
            case['error_type'] = _sanitized_reason(row.get('error_type'), limits)
        cases.append(case)
    return dict(status=status, cases=cases, reason=reason or None)


def _counterexample_categories(test_result=None, *, status=None, error_code=None):
    """Return only sanitized failure categories; never case names or payloads."""
    categories = []

    def add(value):
        text = str(value).strip()
        if text and text not in categories:
            categories.append(text)

    if isinstance(error_code, str) and error_code:
        add(error_code)
    if isinstance(test_result, Mapping):
        for case in test_result.get('cases') or []:
            if not isinstance(case, Mapping):
                continue
            case_status = str(case.get('status') or 'UNKNOWN').upper()
            if case_status == 'FAIL':
                add('ASSERTION_FAILED')
            elif case_status == 'UNKNOWN':
                add('ASSERTION_UNKNOWN')
            if case.get('error_type'):
                add('CASE_EXCEPTION')
        runner_status = str(test_result.get('status') or status or '').upper()
        if runner_status == 'FAIL' and 'ASSERTION_FAILED' not in categories:
            add('ASSERTION_FAILED')
        elif runner_status == 'UNKNOWN' and not categories:
            add('INCONCLUSIVE')
    elif status is not None and str(status).upper() != 'PASS':
        add(str(status).upper())
    return categories


def _sanitized_test_result(value):
    """Strip hidden case names, input payloads and reasons before returning."""
    if not isinstance(value, Mapping):
        return value
    cases = []
    for position, row in enumerate(value.get('cases') or [], 1):
        if not isinstance(row, Mapping):
            continue
        case = {
            'name': 'case_' + str(position),
            'status': row.get('status') if row.get('status') in {'PASS', 'FAIL', 'UNKNOWN'} else 'UNKNOWN',
        }
        if row.get('error_type'):
            case['error_type'] = str(row.get('error_type'))[:64]
        cases.append(case)
    return {
        'status': value.get('status') if value.get('status') in {'PASS', 'FAIL', 'UNKNOWN'} else 'UNKNOWN',
        'cases': cases,
        'reason': None,
    }


class L3PatchVerifier:
    """Match, atomically apply and independently fixture-test an L3 edit.

    No test verdict is inferred from JSON validity. A patch must match the
    snapshot base hash when supplied, match the exact original/context text,
    apply atomically inside a private temporary copy, and receive a PASS from
    an explicitly injected fixture-level test runner. Any rejection, failure or
    UNKNOWN produces an upward L3 gap message for L2.
    """

    def __init__(self, snapshot, *, limits=None):
        self.limits = resolve_limits(limits)
        self.snapshot = L3PatchSnapshot(snapshot, limits=self.limits)

    def _wrap_gap(self, content, *, trajectory_id, attempt_id):
        envelope = dict(
            version=LAYERED_VERSION, kind='layered_role_message',
            role='L3', role_name=role_definition('L3')['name'], layer_index=3,
            node_id=content['target'], invocation_id=attempt_id, trajectory_id=trajectory_id,
            content=copy.deepcopy(content), adaptation={'applied': [], 'semantic_repairs': False},
            transport='runtime-verification', training_eligible=False,
        )
        public(envelope)
        return envelope

    def _upward_gap(self, *, target, status, category, description, missing,
                    trajectory_id, attempt_id):
        if not isinstance(target, str) or not target:
            return None
        content = {
            'kind': 'l3_need_context', 'target': target,
            'status': 'UNKNOWN' if status == 'UNKNOWN' else 'NEED_CONTEXT',
            'gap': {
                'category': category,
                'description': _sanitized_reason(description, self.limits),
                'missing': [_sanitized_reason(item, self.limits) for item in missing
                            if isinstance(item, str) and item.strip()][:self.limits['max_array_items']],
                'needed_from': 'L2',
            },
        }
        validate_role_output('L3', content, limits=self.limits)
        return self._wrap_gap(content, trajectory_id=trajectory_id, attempt_id=attempt_id)

    def _result(self, *, target, edit, status, stage, reason, error_code=None,
                test_result=None, upward_message=None, trajectory_id=None, attempt_id=None):
        accepted = status == 'PASS'
        reason = _sanitized_reason(reason, self.limits)
        categories = _counterexample_categories(
            test_result, status=status, error_code=error_code)
        result = dict(
            version=LAYERED_VERSION, kind='layered-verification-result',
            trajectory_id=trajectory_id, attempt_id=attempt_id,
            role='L3', role_name=role_definition('L3')['name'], layer_index=3,
            target=target, status=status, accepted=accepted, rejected=not accepted,
            stage=stage, reason=reason, error_code=error_code,
            snapshot_digest=self.snapshot.base_hash, patch_digest=_digest_or_none(edit),
            isolation=dict(
                mode='offline-fixture', boundary='temporary-copy-only',
                original_snapshot_mutated=False, original_workspace_mutated=False,
                network_enabled=False, os_sandbox=False, formal_evidence=False,
            ),
            test_result=copy.deepcopy(test_result),
            counterexample_categories=categories,
            feedback=([] if accepted else [dict(code=error_code or 'VERIFICATION_FAILED', message=reason)]),
            upward_message=copy.deepcopy(upward_message), training_eligible=False,
        )
        public(result)
        return result

    def verify(self, edit, *, projection=None, base_hash=None, test_runner=None,
               trajectory_id=None, attempt_id=None, view='legacy'):
        trajectory_id = trajectory_id or ('trajectory-' + uuid.uuid4().hex)
        attempt_id = attempt_id or ('verify-' + uuid.uuid4().hex)
        target = projection.get('node_id') if isinstance(projection, dict) else None
        if target is None and isinstance(edit, dict) and isinstance(edit.get('target'), str):
            target = edit['target']
        try:
            validate_role_output('L3', edit, projection=projection,
                                 limits=self.limits, view=view)
        except Exception as error:
            detail = failure(error, 'layered.l3.verify', 'SCHEMA_ERROR')
            reason = detail['reason']
            upward = self._upward_gap(
                target=target, status='NEED_CONTEXT', category='IMPLEMENTATION',
                description='L3 output is not a valid bounded local edit: ' + reason,
                missing=['valid L3 local edit matching response_schema'],
                trajectory_id=trajectory_id, attempt_id=attempt_id)
            return self._result(
                target=target, edit=edit, status='FAIL', stage='input', reason=reason,
                error_code='INVALID_L3_OUTPUT', upward_message=upward,
                trajectory_id=trajectory_id, attempt_id=attempt_id)

        target = edit['target']
        if is_gap_output('L3', edit):
            reason = 'L3 output is an explicit gap, not an executable patch: ' + edit['gap']['description']
            upward = self._wrap_gap(edit, trajectory_id=trajectory_id, attempt_id=attempt_id)
            return self._result(
                target=target, edit=edit, status='UNKNOWN', stage='input', reason=reason,
                error_code='L3_GAP_NOT_IMPLEMENTATION', upward_message=upward,
                trajectory_id=trajectory_id, attempt_id=attempt_id)

        expected_base = base_hash
        if expected_base is None and isinstance(projection, dict):
            expected_base = projection.get('base_hash')
        if expected_base is not None and expected_base != self.snapshot.base_hash:
            reason = 'L3 edit base hash does not match the verification snapshot base hash'
            upward = self._upward_gap(
                target=target, status='NEED_CONTEXT', category='IMPLEMENTATION',
                description=reason, missing=['patch matched to base hash ' + self.snapshot.base_hash],
                trajectory_id=trajectory_id, attempt_id=attempt_id)
            return self._result(
                target=target, edit=edit, status='FAIL', stage='snapshot-match', reason=reason,
                error_code='BASE_HASH_MISMATCH', upward_message=upward,
                trajectory_id=trajectory_id, attempt_id=attempt_id)
        if edit.get('base_hash') is not None and edit['base_hash'] != self.snapshot.base_hash:
            reason = 'L3 edit base hash does not match the verification snapshot base hash'
            upward = self._upward_gap(
                target=target, status='NEED_CONTEXT', category='IMPLEMENTATION',
                description=reason, missing=['patch matched to base hash ' + self.snapshot.base_hash],
                trajectory_id=trajectory_id, attempt_id=attempt_id)
            return self._result(
                target=target, edit=edit, status='FAIL', stage='snapshot-match', reason=reason,
                error_code='BASE_HASH_MISMATCH', upward_message=upward,
                trajectory_id=trajectory_id, attempt_id=attempt_id)

        try:
            patched = _patched_l3_text(self.snapshot, edit)
        except PatchVerificationError as error:
            reason = _sanitized_reason(error, self.limits)
            upward = self._upward_gap(
                target=target, status='NEED_CONTEXT', category='IMPLEMENTATION',
                description=reason,
                missing=[f'exact snapshot match for {edit["path"]} lines {edit["start_line"]}-{edit["end_line"]}'],
                trajectory_id=trajectory_id, attempt_id=attempt_id)
            return self._result(
                target=target, edit=edit, status='FAIL', stage=error.stage, reason=reason,
                error_code=error.code, upward_message=upward,
                trajectory_id=trajectory_id, attempt_id=attempt_id)

        context = dict(
            node_id=target, path=edit['path'], start_line=edit['start_line'],
            end_line=edit['end_line'], mode=edit['mode'],
            base_hash=self.snapshot.base_hash, patch_digest=digest(edit),
            isolation_mode='offline-fixture', training_eligible=False,
        )
        try:
            with tempfile.TemporaryDirectory(prefix='minari-l3-verify-') as directory:
                temp_root = Path(directory)
                _materialize_snapshot(self.snapshot.files, temp_root, self.limits)
                destination = temp_root / edit['path']
                _atomic_write_bytes(destination, patched.encode('utf-8'))
                if test_runner is None:
                    reason = 'patch matched and applied to a temporary copy, but no independent fixture test runner was supplied'
                    upward = self._upward_gap(
                        target=target, status='UNKNOWN', category='VERIFICATION',
                        description=reason, missing=['independent fixture test runner'],
                        trajectory_id=trajectory_id, attempt_id=attempt_id)
                    return self._result(
                        target=target, edit=edit, status='UNKNOWN', stage='test', reason=reason,
                        error_code='NO_TEST_RUNNER', upward_message=upward,
                        trajectory_id=trajectory_id, attempt_id=attempt_id)
                try:
                    runner_method = getattr(test_runner, 'run', None)
                    if callable(runner_method):
                        raw_test_result = runner_method(temp_root, context=copy.deepcopy(context))
                    elif callable(test_runner):
                        raw_test_result = test_runner(temp_root, copy.deepcopy(context))
                    else:
                        raise TypeError('test_runner must provide run(root, context=...) or be callable')
                except Exception as error:
                    detail = failure(error, 'layered.l3.test', 'INFRASTRUCTURE_ERROR')
                    reason = 'independent fixture test runner failed: ' + detail['reason']
                    upward = self._upward_gap(
                        target=target, status='UNKNOWN', category='VERIFICATION',
                        description=reason, missing=['working independent fixture test runner'],
                        trajectory_id=trajectory_id, attempt_id=attempt_id)
                    return self._result(
                        target=target, edit=edit, status='UNKNOWN', stage='test', reason=reason,
                        error_code='TEST_RUNNER_ERROR', upward_message=upward,
                        trajectory_id=trajectory_id, attempt_id=attempt_id)
        except Exception as error:
            detail = failure(error, 'layered.l3.apply', 'INFRASTRUCTURE_ERROR')
            reason = 'temporary copy or atomic patch application failed: ' + detail['reason']
            upward = self._upward_gap(
                target=target, status='UNKNOWN', category='VERIFICATION',
                description=reason, missing=['writable temporary snapshot copy'],
                trajectory_id=trajectory_id, attempt_id=attempt_id)
            return self._result(
                target=target, edit=edit, status='UNKNOWN', stage='apply', reason=reason,
                error_code='TEMP_APPLY_FAILED', upward_message=upward,
                trajectory_id=trajectory_id, attempt_id=attempt_id)

        raw_test_result = _normalize_runner_result(raw_test_result, self.limits)
        test_result = (_sanitized_test_result(raw_test_result)
                       if view == LIGHTWEIGHT_VIEW else raw_test_result)
        if test_result['status'] == 'PASS':
            return self._result(
                target=target, edit=edit, status='PASS', stage='test',
                reason='patch matched, applied atomically to a temporary copy, and passed independent fixture tests',
                test_result=test_result, trajectory_id=trajectory_id, attempt_id=attempt_id)
        failed_cases = [row['name'] for row in raw_test_result['cases'] if row['status'] != 'PASS']
        if test_result['status'] == 'FAIL':
            reason = 'independent fixture tests failed'
            if view == LIGHTWEIGHT_VIEW:
                categories = _counterexample_categories(
                    raw_test_result, status='FAIL', error_code='TEST_FAILED')
                if categories:
                    reason += ': ' + ', '.join(categories)
            elif failed_cases:
                reason += ': ' + ', '.join(failed_cases)
            error_code = 'TEST_FAILED'
            upward = self._upward_gap(
                target=target, status='NEED_CONTEXT', category='VERIFICATION',
                description=reason,
                missing=['implementation satisfying independent fixture tests'],
                trajectory_id=trajectory_id, attempt_id=attempt_id)
            return self._result(
                target=target, edit=edit, status='FAIL', stage='test', reason=reason,
                error_code=error_code, test_result=test_result, upward_message=upward,
                trajectory_id=trajectory_id, attempt_id=attempt_id)
        reason = raw_test_result.get('reason') or 'independent fixture tests reported UNKNOWN'
        if view == LIGHTWEIGHT_VIEW:
            categories = _counterexample_categories(
                raw_test_result, status='UNKNOWN', error_code='TEST_UNKNOWN')
            reason = 'independent fixture tests reported UNKNOWN'
            if categories:
                reason += ': ' + ', '.join(categories)
        upward = self._upward_gap(
            target=target, status='UNKNOWN', category='VERIFICATION',
            description=reason, missing=['conclusive independent fixture test result'],
            trajectory_id=trajectory_id, attempt_id=attempt_id)
        return self._result(
            target=target, edit=edit, status='UNKNOWN', stage='test', reason=reason,
            error_code='TEST_UNKNOWN', test_result=test_result, upward_message=upward,
            trajectory_id=trajectory_id, attempt_id=attempt_id)


class LayeredRuntime:
    """Offline coordinator: stateless invocations + bidirectional structured handoffs.

    ``routing_mode='legacy'`` preserves historical experiment behavior.  In
    ``routing_mode='evidence'`` upward handoffs and gap metadata are driven by
    trusted Runtime Events (``resolve_l1`` / ``resolve_gap``), never by
    model-authored blocking holes or gap prose.  L0 read-only tool calls remain
    on their original path in both modes.
    """

    def __init__(self, producer, *, store=None, store_path=None, run_id=None,
                 template_dir=None, role_templates=None, limits=None, repo=None,
                 repair_adapter=None, ledger=None, routing_mode='legacy',
                 evidence_routing=None, view='legacy', purpose='layered_trace',
                 arm='layered', versions=None):
        self.limits = resolve_limits(limits)
        self.view = normalize_view(view)
        if store is None and store_path is not None:
            store = Store(store_path)
        self.store = store
        self.run_id = run_id
        self.routing_mode = gaps.normalize_routing_mode(
            routing_mode, evidence_routing=evidence_routing)
        self.ledger = ledger if ledger is not None else (TraceLedger(store) if store is not None else None)
        self.trajectory = LayeredTrajectory(
            store, purpose=purpose, arm=arm, versions=versions,
            limits=self.limits, routing_mode=self.routing_mode)
        self.l0_tools = L0ReadOnlyTools(repo, limits=self.limits)
        self.trusted_events = {}
        self._load_trusted_events()
        self.invoker = StatelessRoleInvoker(producer, template_dir=template_dir,
                                            role_templates=role_templates,
                                            limits=self.limits, trajectory=self.trajectory,
                                            repair_adapter=repair_adapter, store=store,
                                            run_id=run_id, ledger=self.ledger,
                                            view=self.view)

    def _artifact_ref(self, content):
        if self.store is not None:
            try:
                return self.store.artifact(content)
            except Exception:
                pass
        return digest(content)

    def _load_trusted_events(self):
        if self.store is None:
            return
        try:
            for row in self.store.records('raw'):
                if (isinstance(row, dict) and row.get('kind') == 'layered-trusted-event'
                        and isinstance(row.get('event_id'), str)
                        and isinstance(row.get('event'), dict)):
                    self.trusted_events[row['event_id']] = copy.deepcopy(row)
        except Exception:
            pass

    def register_trusted_event(self, event, content=None, *, event_id=None, context=None):
        """Register a Runtime-authored Event; return its idempotency key."""
        validated = gaps._decision_event(event)
        context = context if isinstance(context, dict) else {}
        node_id = context.get('node_id') or validated.get('node')
        effective_id = event_id or gaps.event_identity(
            validated, run_id=self.run_id, node_id=node_id)
        content_digest = digest(content) if isinstance(content, dict) else None
        record = dict(
            kind='layered-trusted-event', event_id=effective_id,
            event=validated, content_digest=content_digest,
            run_id=self.run_id, node_id=node_id, training_eligible=False,
        )
        public(record)
        if self.store is not None:
            record_id = 'layered-trusted-event:' + effective_id
            try:
                self.store.append('raw', record_id, record)
            except Exception:
                pass
        self.trusted_events[effective_id] = copy.deepcopy(record)
        return effective_id

    def _event_for_message(self, message, trusted_event=None, to_role=None):
        """Validate a trusted Event against one Runtime message.

        An Event passed explicitly by Runtime (not by model output) is accepted
        after structural/content checks and registered.  An Event looked up via
        ``trusted_event_id`` must already be in the trusted registry.  Model
        content never creates routing by itself.
        """
        if not isinstance(message, dict):
            return None, None
        content = message.get('content')
        content_digest = digest(content) if content is not None else None
        role = message.get('role')
        message_node = message.get('node_id')
        if trusted_event is not None:
            validated = gaps._decision_event(trusted_event)
            if message_node and validated.get('origin') != message_node:
                raise PermissionError('trusted Event origin does not match message node')
            if to_role is not None and validated.get('to') not in {to_role, 'Runtime'}:
                raise PermissionError('trusted Event target differs from handoff target')
            for existing_id, row in self.trusted_events.items():
                if row.get('event') != validated:
                    continue
                recorded_content = row.get('content_digest')
                if recorded_content is None or content_digest is None or recorded_content == content_digest:
                    return copy.deepcopy(validated), existing_id
                raise PermissionError('trusted Event content digest does not match this message')
            event_id = self.register_trusted_event(
                validated, content, context={'node_id': message.get('node_id')})
            return copy.deepcopy(validated), event_id
        trusted_id = message.get('trusted_event_id')
        if trusted_id is not None:
            row = self.trusted_events.get(trusted_id)
            if not isinstance(row, dict):
                raise PermissionError('trusted_event_id is not registered by Runtime')
            validated = gaps._decision_event(row.get('event'))
            recorded_content = row.get('content_digest')
            if recorded_content is not None and content_digest is not None and recorded_content != content_digest:
                raise PermissionError('trusted_event_id does not match message content digest')
            if message_node and validated.get('origin') != message_node:
                raise PermissionError('trusted Event origin does not match message node')
            if to_role is not None and validated.get('to') not in {to_role, 'Runtime'}:
                raise PermissionError('trusted Event target differs from handoff target')
            return validated, trusted_id
        if content_digest is not None:
            matches = []
            for event_id, row in self.trusted_events.items():
                validated = row.get('event') if isinstance(row.get('event'), dict) else {}
                if row.get('content_digest') != content_digest:
                    continue
                if message_node and validated.get('origin') != message_node:
                    continue
                if to_role is not None and validated.get('to') not in {to_role, 'Runtime'}:
                    continue
                matches.append((event_id, validated))
            if len(matches) == 1:
                return copy.deepcopy(matches[0][1]), matches[0][0]
        if any(key in message for key in ('event', 'route', 'routing', 'routing_event')):
            raise PermissionError('untrusted model-supplied routing metadata is rejected')
        return None, None

    def resolve_l1(self, content: dict, context: dict) -> dict:
        """Resolve one L1 output into a trusted Event and accepted content ref.

        Returns exactly ``{event, accepted_content_ref}``.  A paused/blocking
        Event or a model-correction Event yields ``accepted_content_ref=None``;
        only an accepted NEXT Event produces an artifact reference.  The
        resolver reads only public context fields and never scoring truth.
        """
        if not isinstance(content, dict):
            raise TypeError('resolve_l1 content must be an object')
        if not isinstance(context, dict):
            raise TypeError('resolve_l1 context must be an object')
        return self._resolve_content('L1', content, context)

    def resolve_gap(self, role_id: str, content: dict, context: dict) -> dict:
        """Resolve an L2/L3 gap output (or a ready layer output) to a trusted Event."""
        if role_id not in ('L2', 'L3'):
            raise ValueError('resolve_gap supports L2 or L3')
        if not isinstance(content, dict):
            raise TypeError('resolve_gap content must be an object')
        if not isinstance(context, dict):
            raise TypeError('resolve_gap context must be an object')
        return self._resolve_content(role_id, content, context)

    def _resolve_content(self, role_id, content, context):
        projection = context.get('projection') if isinstance(context.get('projection'), dict) else {}
        raw_meta = context.get('task_meta') if isinstance(context.get('task_meta'), dict) else context
        allowed_meta = {
            'specified', 'requirement_complete', 'requirement_incomplete',
            'missing_facts', 'missing_requirements', 'required_external_symbols',
            'required_slots', 'evidence_refs', 'rules', 'conflicts',
            'verification_required', 'verification_obligations',
            'verification_obligations_unmet', 'tool_required', 'tool_available',
            'tool_authorized', 'can_fetch', 'authorized', 'permission_denied',
            'project_authority_available', 'authority_available',
            'different_choices_change_output', 'choices_change_output',
            'mapping_out_of_domain', 'out_of_domain', 'local_implementation_allowed',
            'business_slot', 'business_decision', 'contract_conflict', 'contract_mismatch',
        }
        task_meta = {key: copy.deepcopy(raw_meta[key]) for key in allowed_meta if key in raw_meta}
        for key in allowed_meta:
            if key not in task_meta and key in context:
                task_meta[key] = copy.deepcopy(context[key])
        evidence_index = context.get('evidence_index')
        if not isinstance(evidence_index, dict):
            evidence_index = None
        verification = context.get('verification') if isinstance(context.get('verification'), dict) else None
        l1_content = content if role_id == 'L1' else context.get('l1_content')
        evidence = gaps.gather_runtime_evidence(
            role_id=role_id, projection=projection, l1_content=l1_content,
            task_meta=task_meta, verification=verification,
            runtime_error=context.get('runtime_error'),
            retry_evidence=context.get('retry_evidence'),
            evidence_index=evidence_index,
        )
        claim = context.get('claim')
        if isinstance(claim, dict):
            claim = copy.deepcopy(claim)
            if not claim.get('target') and not claim.get('node'):
                claim['target'] = content.get('target') or context.get('node_id')
        if claim is None:
            if role_id == 'L1':
                blocking = [row for row in content.get('holes', [])
                            if isinstance(row, dict) and row.get('blocking') is True]
                if blocking:
                    descriptions = []
                    for row in blocking:
                        parts = [row.get('description'), row.get('question')]
                        text_value = ' '.join(str(part) for part in parts if isinstance(part, str) and part.strip())
                        descriptions.append(text_value or row.get('id') or 'missing')
                    claim = dict(target=content.get('target') or context.get('node_id'),
                                 category='CONTRACT',
                                 description='; '.join(descriptions), missing=descriptions,
                                 needed_from='L0')
                else:
                    claim = dict(target=content.get('target'), description='ready')
            else:
                claim = content
        event = gaps.decide_gap(evidence, claim)
        node_id = context.get('node_id') or event.get('node')
        event_id = context.get('event_id') or gaps.event_identity(
            event, run_id=self.run_id, node_id=node_id)
        kind = 'layered-l1-resolution' if role_id == 'L1' else 'layered-gap-resolution'
        resolution_id = kind + ':' + digest([self.run_id, node_id, event_id, digest(content)])
        if self.store is not None:
            try:
                existing = self.store.get('raw', resolution_id)
                if isinstance(existing, dict) and isinstance(existing.get('event'), dict):
                    return dict(event=copy.deepcopy(existing['event']),
                                accepted_content_ref=existing.get('accepted_content_ref'))
            except Exception:
                pass
        accepted_ref = None
        if (event.get('route') == 'NEXT' and event.get('category') is None
                and event.get('blocked') is False
                and event.get('reason') in {'ready', 'boundedGap', 'readyForVerification'}):
            accepted_ref = self._artifact_ref(content)
        self.register_trusted_event(event, content, event_id=event_id,
                                    context={'node_id': node_id})
        record = dict(
            kind=kind, event_id=event_id, event=copy.deepcopy(event),
            accepted_content_ref=accepted_ref, node_id=node_id,
            origin=event.get('origin'), role_id=role_id,
            content_digest=digest(content), run_id=self.run_id,
            routing_mode=self.routing_mode, training_eligible=False,
        )
        public(record)
        if self.store is not None:
            try:
                self.store.append('raw', resolution_id, record)
            except Exception:
                pass
        return dict(event=copy.deepcopy(event), accepted_content_ref=accepted_ref)

    def invoke(self, role_id, projection, *, trajectory_id=None, invocation_id=None,
               run_id=None, task_id=None, attempt=1, call_kind='original',
               response_schema=None, system_prompt=None, validator=None,
               parent=None, parent_refs=None):
        return self.invoker.invoke(role_id, projection, trajectory_id=trajectory_id,
                                   invocation_id=invocation_id, run_id=run_id,
                                   task_id=task_id, attempt=attempt, call_kind=call_kind,
                                   response_schema=response_schema,
                                   system_prompt=system_prompt, validator=validator,
                                   parent=parent, parent_refs=parent_refs)

    def request_information(self, message, **details):
        from .bidirectional_recovery import request
        return request(self, message, **details)

    def resume_information(self, recovery, projection, **details):
        from .bidirectional_recovery import resume
        return resume(self, recovery, projection, **details)

    def cache_information(self, key, value, **details):
        from .bidirectional_recovery import put_cache
        return put_cache(self, key, value, **details)

    def record_information_delivery(self, message, **details):
        from .bidirectional_recovery import record_delivery
        return record_delivery(self, message, **details)

    def inspect_information_lineage(self, **details):
        from .bidirectional_recovery import inspect_delivery_lineage
        return inspect_delivery_lineage(self, **details)

    def stage_behavior_plan_proposals(self, message, *, trajectory_id=None, scope=None,
                                      failure_ids=(), visible=None, projection=None):
        """Stage L2 plan suggestions through the existing review lane only.

        No proposal is bound, installed, promoted or written into the trusted
        catalog; every staged record remains pending with training_eligible=False.
        """
        if not isinstance(message, dict) or message.get('kind') != 'layered_role_message':
            raise ValueError('requires a layered_role_message envelope')
        if message.get('role') != 'L2':
            raise PermissionError('only L2 behavior plans may stage capability suggestions')
        content = message.get('content')
        if not isinstance(content, dict):
            raise ValueError('L2 message lacks content')
        compact = self.view == LIGHTWEIGHT_VIEW and content.get('kind') == lw.PLAN_KIND
        if not compact and content.get('kind') != BEHAVIOR_PLAN_KIND:
            raise ValueError('L2 message is not a lightweight behavior plan')
        if projection is not None:
            validation_projection = projection
            if compact and isinstance(projection, Mapping):
                # Staging may receive an internal projection carrying proposals
                # or a snapshot; the model-facing wire remains the closed five
                # field lw projection.
                allowed = ('node_id', 'bcs', 'symbol_scope', 'candidates', 'feedback')
                if set(projection) - set(allowed):
                    validation_projection = {key: copy.deepcopy(projection[key])
                                             for key in allowed if key in projection}
            validate_role_output('L2', content, projection=validation_projection,
                                 limits=self.limits, view=self.view)
        else:
            validate_role_output('L2', content, limits=self.limits, view=self.view)
        if self.store is None:
            raise ValueError('a Store is required to stage behavior-plan proposals')
        if compact and projection is None:
            raise ValueError('lw/0.1 staging requires the compact projection/snapshot')
        effective_trajectory = trajectory_id or message.get('trajectory_id')
        return stage_plan_proposals(
            self.store, content, projection=projection,
            scope=scope or self.run_id or effective_trajectory or 'layered-behavior-plan',
            occurrence_id=effective_trajectory or message.get('invocation_id') or 'behavior-plan',
            visible=visible, failure_ids=failure_ids, trajectory_id=effective_trajectory)

    def handoff(self, message, to_role, *, local_projection, trajectory_id=None,
                trusted_event=None):
        if not isinstance(message, dict) or message.get('kind') != 'layered_role_message':
            raise ValueError('Runtime handoff requires a layered_role_message envelope')
        origin = message.get('role')
        if origin not in ROLE_IDS:
            raise ValueError('message lacks a valid role annotation')
        if message.get('training_eligible') is not False:
            raise ValueError('training_eligible must always be False')
        if (origin, to_role) not in ALLOWED_HANDOFFS:
            raise PermissionError('role handoff is not allowed: ' + str(origin) + ' -> ' + str(to_role))
        content = validate_role_output(origin, message.get('content'),
                                       limits=self.limits, view=self.view)
        direction = 'upward' if (origin, to_role) in UPWARD_HANDOFFS else 'downward'
        evidence_mode = self.routing_mode == gaps.ROUTING_MODE_EVIDENCE
        event = None
        event_id = None
        if evidence_mode or trusted_event is not None:
            event, event_id = self._event_for_message(message, trusted_event, to_role=to_role)
        if direction == 'downward':
            if origin == 'L0' and content.get('kind') != 'l0_handoff':
                raise ValueError('L0 interaction/tool outputs are terminal; only l0_handoff may enter L1')
            if origin in ('L2', 'L3') and is_gap_output(origin, content):
                raise ValueError('an information gap must be routed upward, not forced into the next professional layer')
            if evidence_mode and origin == 'L1' and to_role == 'L2' and any(
                    row.get('blocking') is True for row in content.get('holes', [])):
                if (event is None or event.get('route') != 'NEXT' or event.get('blocked')
                        or event.get('category') is not None or event.get('to') != 'L2'):
                    raise PermissionError(
                        'L1 blocking holes require an accepted trusted Event before handoff to L2')
        else:
            if origin == 'L3' and content.get('kind') != 'l3_need_context':
                raise ValueError('L3 upward handoff requires l3_need_context')
            if origin == 'L2' and content.get('kind') != 'l2_need_context':
                raise ValueError('L2 upward handoff requires l2_need_context')
            if evidence_mode:
                if event is None:
                    raise PermissionError('upward handoff requires a trusted Runtime Event')
                if event.get('to') != to_role:
                    raise PermissionError('trusted Event target differs from upward handoff target')
                if (event.get('route') == 'NEXT' and event.get('category') is None
                        and not event.get('blocked')):
                    raise ValueError('a ready Event cannot be handed off upward')
            else:
                if origin == 'L1' and not any(row.get('blocking') is True for row in content.get('holes', [])):
                    raise ValueError('L1 upward handoff requires at least one blocking hole for external information')
        if not isinstance(local_projection, dict):
            raise ValueError('local_projection must be an object')
        forbidden = {'upstream', 'history', 'messages', 'conversation', 'conversation_history',
                     'system_prompt', 'response_schema', 'role'}
        leaked = sorted(forbidden.intersection(local_projection))
        if leaked:
            raise ValueError('Runtime owns structured handoff fields; remove: ' + ', '.join(leaked))
        projection = copy.deepcopy(local_projection)
        projection.setdefault('node_id', message.get('node_id'))
        if projection.get('node_id') != message.get('node_id'):
            raise ValueError('handoff node_id differs from the structured message node_id')
        if self.view == LIGHTWEIGHT_VIEW and to_role in ('L2', 'L3'):
            # The compact projection replaces the full upstream/handoff blob.
            # L2->L3 carries the compact Plan itself; BCS/candidates/region are
            # supplied by the Runtime's compact local projection.
            if to_role == 'L3' and isinstance(content, Mapping) and content.get('kind') == lw.PLAN_KIND:
                existing = projection.get('plan')
                if existing is None:
                    projection['plan'] = copy.deepcopy(content)
                elif existing != content:
                    raise ValueError('L3 projection plan differs from the L2 compact Plan')
                plan = projection.get('plan')
                bcs = projection.get('bcs')
                if isinstance(plan, dict) and isinstance(bcs, dict):
                    handoff = projection.get('plan_handoff')
                    if handoff is None:
                        try:
                            projection['plan_handoff'] = build_view_handoff(plan, bcs)
                        except PlanFidelityError as error:
                            raise ValueError(str(error)) from error
                    else:
                        try:
                            report = handoff_accountability(handoff, plan=plan, bcs=bcs)
                        except PlanFidelityError as error:
                            raise ValueError(str(error)) from error
                        if not report.get('valid'):
                            first = (report.get('violations') or [{}])[0]
                            raise ValueError('L3 plan_handoff is invalid: ' + str(first.get('code')))
                    projection.setdefault('require_fidelity', True)
        else:
            projection['upstream'] = dict(from_role=origin, message=copy.deepcopy(content))
        validate_role_projection(to_role, projection, limits=self.limits, view=self.view)
        trajectory_id = trajectory_id or message.get('trajectory_id') or ('trajectory-' + uuid.uuid4().hex)
        self.trajectory.record_handoff(
            trajectory_id=trajectory_id, from_role=origin, to_role=to_role,
            message=message, node_id=projection['node_id'],
            trusted_event=event, require_event=evidence_mode, event_id=event_id)
        return projection

    def _default_upward_projection(self, message, to_role, *, trusted_event=None):
        origin, content = message['role'], message['content']
        target = content.get('target') or message.get('node_id')
        if not isinstance(target, str) or not target:
            raise ValueError('upward message lacks a node target')
        gap = _handoff_gap_metadata(
            origin, content, trusted_event=trusted_event,
            require_event=self.routing_mode == gaps.ROUTING_MODE_EVIDENCE) or {}
        description = _sanitized_reason(
            gap.get('description') or 'upstream feedback requires revision', self.limits)
        if to_role == 'L0':
            event_text = (gap.get('route') + ':' + str(gap.get('category') or 'EVENT')
                          if gap.get('route') else 'resolve upstream L1 blocking information only')
            return dict(node_id=target, request=description,
                        constraints=['read-only', 'upstream trusted event: ' + event_text][:2])
        if to_role == 'L1':
            return dict(node_id=target, task=description, context=description)
        if to_role in ('L2', 'L3'):
            return dict(node_id=target, task=description)
        raise ValueError('unsupported upward target: ' + str(to_role))

    def route_upward(self, message, *, local_projection=None, trajectory_id=None,
                     feedback=None, trusted_event=None):
        """Route a validated L1/L2/L3 gap message one layer upward and record it.

        In evidence mode the route must be justified by a trusted Runtime Event
        registered by ``resolve_l1``/``resolve_gap`` (or explicitly passed by
        Runtime).  Model-authored gap prose/blocking holes cannot choose a route.
        """
        if not isinstance(message, dict) or message.get('kind') != 'layered_role_message':
            raise ValueError('upward routing requires a layered_role_message envelope')
        origin = message.get('role')
        if origin not in UPWARD_TARGETS:
            raise PermissionError('only L1, L2 or L3 may route a gap upward: ' + str(origin))
        to_role = UPWARD_TARGETS[origin]
        evidence_mode = self.routing_mode == gaps.ROUTING_MODE_EVIDENCE
        event = None
        if evidence_mode or trusted_event is not None:
            if evidence_mode and any(key in message for key in (
                    'event', 'route', 'routing', 'routing_event')) and not message.get('trusted_event_id'):
                raise PermissionError('untrusted model-supplied routing metadata is rejected')
            event, _ = self._event_for_message(message, trusted_event, to_role=to_role)
            if evidence_mode:
                if event is None:
                    raise PermissionError('upward routing requires a trusted Runtime Event')
                if event.get('to') != to_role:
                    raise PermissionError('trusted Event target differs from upward layer')
                if (event.get('route') == 'NEXT' and event.get('category') is None
                        and not event.get('blocked')):
                    raise ValueError('a ready Event cannot be routed upward')
        if local_projection is None:
            local_projection = self._default_upward_projection(
                message, to_role, trusted_event=event)
        else:
            if not isinstance(local_projection, dict):
                raise ValueError('local_projection must be an object')
            local_projection = copy.deepcopy(local_projection)
        if feedback:
            if to_role not in ('L2', 'L3'):
                raise ValueError('structured feedback arrays are only accepted by L2/L3 projections')
            if not isinstance(feedback, list):
                raise ValueError('feedback must be a list of {code, message} objects')
            existing = list(local_projection.get('feedback') or [])
            known = {canonical(row) for row in existing}
            for row in feedback:
                marker = canonical(row)
                if marker not in known:
                    existing.append(copy.deepcopy(row))
                    known.add(marker)
            if len(existing) > self.limits['max_array_items']:
                raise LayeredSchemaError(to_role, 'feedback exceeds max_array_items')
            local_projection['feedback'] = existing
        return self.handoff(
            message, to_role, local_projection=local_projection,
            trajectory_id=trajectory_id, trusted_event=event)

    def call_l0_tool(self, message):
        if not isinstance(message, dict) or message.get('role') != 'L0':
            raise PermissionError('only L0 may call L0 read-only tools')
        if message.get('kind') != 'layered_role_message':
            raise ValueError('L0 tool call requires a layered_role_message envelope')
        content = message.get('content')
        validate_role_output('L0', content, limits=self.limits, view=self.view)
        if content.get('kind') != 'l0_tool_call':
            raise ValueError('L0 message is not an l0_tool_call')
        return self.l0_tools.call(content['tool'], content['arguments'])

    def verify_l3(self, message, snapshot, *, test_runner=None, base_hash=None,
                  projection=None, trajectory_id=None, attempt_id=None):
        """Verify one L3 envelope in a temporary copy and record the result."""
        if not isinstance(message, dict) or message.get('kind') != 'layered_role_message':
            raise ValueError('L3 verification requires a layered_role_message envelope')
        if message.get('role') != 'L3':
            raise PermissionError('only L3 implementation output may enter L3 verification')
        if message.get('training_eligible') is not False:
            raise ValueError('training_eligible must always be False')
        public(message)
        trajectory_id = trajectory_id or message.get('trajectory_id') or ('trajectory-' + uuid.uuid4().hex)
        attempt_id = attempt_id or ('verify-' + (message.get('invocation_id') or uuid.uuid4().hex))
        verifier = L3PatchVerifier(snapshot, limits=self.limits)
        result = verifier.verify(
            message.get('content'), projection=projection, base_hash=base_hash,
            test_runner=test_runner, trajectory_id=trajectory_id, attempt_id=attempt_id,
            view=self.view)
        return self.trajectory.record_verification(result)

    def return_verification_to_l2(self, verification, *, local_projection=None, trajectory_id=None):
        """Return a non-PASS verification result to L2 as an upward L3 gap + feedback."""
        if not isinstance(verification, dict) or verification.get('kind') != 'layered-verification-result':
            raise ValueError('requires a layered-verification-result record')
        if verification.get('training_eligible') is not False:
            raise ValueError('training_eligible must always be False')
        if verification.get('status') == 'PASS':
            return None
        upward = verification.get('upward_message')
        if not isinstance(upward, dict):
            raise ValueError('failed L3 verification lacks an upward gap message')
        target = verification.get('target') or upward.get('node_id')
        if not isinstance(target, str) or not target:
            raise ValueError('verification result lacks a node target')
        if local_projection is None:
            local_projection = dict(node_id=target,
                                    task='Resolve L3 verification gap: ' + verification.get('reason', 'unspecified'))
        trusted_event = None
        if self.routing_mode == gaps.ROUTING_MODE_EVIDENCE:
            stage = verification.get('stage') or 'verification'
            reason = 'contractMismatch' if stage in {'patch-match', 'snapshot-match'} else 'counterexample'
            trusted_event = gaps._make_event(
                origin='L3', node=target, resume=target, to='L2',
                category=gaps.GAP_VERIFICATION_GAP, reason=reason,
                blocked=True,
                refs=[verification.get('patch_digest') or ('verification_' + digest(verification)[:16]),
                      'verification_' + str(verification.get('status') or 'FAIL').lower()],
                rules=[], route='REPLAN')
            self.register_trusted_event(trusted_event, upward.get('content'),
                                        context={'node_id': target})
        return self.route_upward(
            upward, local_projection=local_projection,
            trajectory_id=trajectory_id or verification.get('trajectory_id'),
            feedback=verification.get('feedback') or [], trusted_event=trusted_event)

    def verify_and_return_l3(self, message, snapshot, *, test_runner=None, base_hash=None,
                             projection=None, local_projection=None, trajectory_id=None,
                             attempt_id=None):
        """Convenience flow: verify L3, and on non-PASS return the gap to L2."""
        verification = self.verify_l3(
            message, snapshot, test_runner=test_runner, base_hash=base_hash,
            projection=projection, trajectory_id=trajectory_id, attempt_id=attempt_id)
        l2_projection = None
        if verification['status'] != 'PASS':
            l2_projection = self.return_verification_to_l2(
                verification, local_projection=local_projection,
                trajectory_id=verification.get('trajectory_id'))
        return dict(verification=verification, l2_projection=l2_projection)

    def record_l3_plan_consumption(self, message, *, handoff, verification=None,
                                   trajectory_id=None, invocation_id=None):
        """Audit and persist actual L3 consumption of one structured plan handoff."""
        if not isinstance(message, dict) or message.get('kind') != 'layered_role_message':
            raise ValueError('requires a layered_role_message envelope')
        if message.get('role') != 'L3':
            raise PermissionError('only L3 output may record plan consumption')
        if message.get('training_eligible') is not False:
            raise ValueError('training_eligible must always be False')
        content = message.get('content')
        if not isinstance(content, dict):
            raise ValueError('L3 message lacks content')
        effective_trajectory = trajectory_id or message.get('trajectory_id')
        effective_invocation = invocation_id or message.get('invocation_id')
        consumption = audit_l3_plan_fidelity(
            handoff, content, verification=verification,
            trajectory_id=effective_trajectory, invocation_id=effective_invocation,
        )
        if self.store is not None:
            handoff_schema = handoff.get('schema')
            handoff_digest = (handoff.get('handoff_digest')
                              if handoff_schema == L3_PLAN_HANDOFF_SCHEMA
                              else digest(handoff))
            arrival = dict(
                version=LAYERED_VERSION, kind='l3-plan-arrival',
                schema=handoff_schema,
                trajectory_id=effective_trajectory,
                invocation_id=effective_invocation,
                handoff_digest=handoff_digest,
                l3_message_digest=consumption['l3_message_digest'],
                l3_arrived=True, training_eligible=False,
            )
            public(arrival)
            try:
                arrival_id = 'l3-plan-arrival:' + digest([
                    effective_trajectory, effective_invocation,
                    handoff_digest, consumption['l3_message_digest']])
                self.store.append('raw', arrival_id, arrival)
            except Exception:
                pass
            try:
                record_id = 'l3-plan-consumption:' + digest([
                    effective_trajectory, effective_invocation,
                    handoff_digest, consumption['l3_message_digest']])
                self.store.append('raw', record_id, consumption)
            except Exception:
                pass
        return consumption

    def plan_handoff_status(self, handoff, *, trajectory_id=None):
        """Report whether an L3 arrival/consumption record exists for this handoff."""
        if (not isinstance(handoff, dict)
                or handoff.get('schema') not in (L3_PLAN_HANDOFF_SCHEMA, LW_HANDOFF_SCHEMA)):
            return plan_handoff_report(handoff, None)
        consumption = None
        if self.store is not None:
            digest_value = (handoff.get('handoff_digest')
                            if handoff.get('schema') == L3_PLAN_HANDOFF_SCHEMA
                            else digest(handoff))
            for row in self.store.records('raw'):
                if row.get('kind') != 'l3-plan-consumption':
                    continue
                if row.get('handoff_digest') != digest_value:
                    continue
                if trajectory_id is not None and row.get('trajectory_id') != trajectory_id:
                    continue
                consumption = row
        return plan_handoff_report(handoff, consumption)


# The architecture documents call this coordinator "Runtime"; keep one obvious
# alias while preserving the historical LayeredRuntime class name.
Runtime = LayeredRuntime
