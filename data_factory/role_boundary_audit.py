"""P0-04a offline L0 tool-boundary and L1 short-reference backfill audit.

Pure offline deterministic wrapper/audit layer. It only reads existing shapes
from ``layered_harness`` (ReadOnlyRepoSnapshot, L0ReadOnlyTools,
_l0_tool_argument_schemas, signature_parameters, fill_role_context_defaults,
validate_role_output) and ``common.schema`` (canonical, digest). It never
changes those modules, never opens the network, model/teacher APIs, ``.env`` or
``reports/data_factory/runs/``. ``training_eligible`` is always ``False``.
"""
from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass

from jsonschema import Draft202012Validator

from .common.schema import canonical, digest
from .layered_harness import (
    L0_TOOL_NAMES,
    L0ReadOnlyTools,
    ReadOnlyRepoSnapshot,
    _l0_tool_argument_schemas,
    fill_role_context_defaults,
    resolve_limits,
    signature_parameters,
    validate_role_output,
)

AUDIT_VERSION = 'role-boundary-audit-0.1'
AUDIT_RECORD_KIND = 'role_boundary_audit_record'
L0_RESULT_KIND = 'l0_boundary_result'
L1_RESULT_KIND = 'l1_reference_audit_result'
TRAINING_ELIGIBLE = False

# Explicit L0 path boundary rules (lowercase; path segments and file names).
L0_SECRET_SEGMENTS = frozenset({'.git', '.ssh', '.aws', '.gnupg', 'secrets', 'credentials'})
L0_HIDDEN_TEST_SEGMENTS = frozenset({
    'hidden_tests', 'hidden-tests', 'hidden_test', 'private_tests', 'private-tests',
    'held_out', 'holdout', 'oracle', 'oracles', 'oracle_cases', 'golden_tests'})
L0_ANSWER_SEGMENTS = frozenset({
    'answers', 'candidate_answers', 'candidate-answers', 'private_answers',
    'reference_answers', 'golden_answers'})
L0_SECRET_SUFFIXES = ('.pem', '.key', '.p12', '.pfx')
L0_SECRET_FILENAMES = frozenset({
    '.env', 'id_rsa', 'id_ed25519', 'credentials', 'credentials.json',
    'secrets', 'secrets.json', 'secrets.yaml', 'secrets.yml',
    'token', 'token.txt', 'token.json', 'api_key.txt'})
L0_SECRET_FILE_PREFIXES = ('secret.', 'secrets.', 'token.', 'api_key.')
L0_HIDDEN_TEST_FILE_PREFIXES = ('test_hidden', 'hidden_test', 'oracle_')
L0_HIDDEN_TEST_FILE_SUFFIXES = ('_hidden_test.py', '_oracle.py')
L0_ANSWER_FILE_PREFIXES = (
    'answer.', 'answers.', 'candidate_answer.', 'candidate_answers.',
    'reference_answer.', 'golden_answer.')

# L1 reference and signature constants.
L1_REF_PATTERN = re.compile(r'^L1:[A-Za-z][A-Za-z0-9_-]*$')
L1_REF_FIELDS = ('goal_ref', 'contract_ref')
L1_SUPERVISION_EXCLUDED_FIELDS = ('goal_ref', 'contract_ref', 'contract.inputs')
ENGINEERING_SIGNATURE_SOURCES = frozenset({'engineering', 'engineering_signature'})
SIMULATED_SIGNATURE_SOURCES = frozenset({
    'simulated', 'simulated_def', 'simulated_python_def', 'synthetic',
    'synthetic_def', 'synthetic_signature', 'python_def'})

AUDIT_RECORD_REQUIRED_FIELDS = (
    'kind', 'audit_version', 'role', 'field', 'decision', 'code', 'basis',
    'value', 'auto_filled', 'input_digest', 'value_digest', 'training_eligible',
    'record_digest')


class RoleBoundaryError(ValueError):
    """Deterministic boundary or audit-integrity rejection."""

    def __init__(self, code, message, *, field=None, details=None):
        self.code = code
        self.field = field
        self.details = dict(details or {})
        super().__init__(message)


@dataclass(frozen=True)
class RoleAuditRecord:
    """Content-addressed, immutable-in-intent audit record."""

    role: str
    field: str
    decision: str
    basis: str
    code: str | None = None
    value: object = None
    auto_filled: bool = False
    input_digest: str | None = None
    value_digest: str | None = None
    training_eligible: bool = False

    def __post_init__(self):
        if self.training_eligible is not False:
            raise RoleBoundaryError(
                'AUDIT_TRAINING_FLAG', 'audit records can never be training eligible')
        object.__setattr__(self, 'value', copy.deepcopy(self.value))

    def payload(self):
        return {
            'kind': AUDIT_RECORD_KIND, 'audit_version': AUDIT_VERSION,
            'role': self.role, 'field': self.field, 'decision': self.decision,
            'code': self.code, 'basis': self.basis,
            'value': copy.deepcopy(self.value),
            'auto_filled': bool(self.auto_filled),
            'input_digest': self.input_digest, 'value_digest': self.value_digest,
            'training_eligible': False}

    @property
    def record_digest(self):
        return digest(self.payload())

    def to_dict(self):
        data = self.payload()
        data['record_digest'] = self.record_digest
        return data


def verify_audit_record(record):
    """Verify shape, false training flag and canonical digest; return a copy."""
    if isinstance(record, RoleAuditRecord):
        record = record.to_dict()
    if not isinstance(record, Mapping):
        raise RoleBoundaryError('AUDIT_RECORD_INVALID', 'audit record must be a mapping')
    missing = [key for key in AUDIT_RECORD_REQUIRED_FIELDS if key not in record]
    if missing:
        raise RoleBoundaryError(
            'AUDIT_RECORD_INVALID', 'audit record is missing required fields',
            details={'missing': missing})
    if record.get('training_eligible') is not False:
        raise RoleBoundaryError(
            'AUDIT_RECORD_INVALID', 'audit record cannot be training eligible')
    payload = {key: value for key, value in record.items() if key != 'record_digest'}
    expected = digest(payload)
    if record.get('record_digest') != expected:
        raise RoleBoundaryError(
            'AUDIT_RECORD_TAMPERED', 'audit record digest mismatch',
            details={'expected': expected, 'actual': record.get('record_digest')})
    return copy.deepcopy(dict(record))


def classify_l0_path(path, limits=None):
    """Classify an L0 query path against the explicit boundary rules.

    Returns ``(allowed, code, reason)``. Forbidden paths always return a
    specific boundary code so callers never mask rejection as "not found".
    """
    resolved = resolve_limits(limits)
    if not isinstance(path, str) or not path:
        return False, 'L0_PATH_INVALID', 'path must be a nonempty relative string'
    if len(path) > resolved['max_path_chars']:
        return False, 'L0_PATH_INVALID', 'path exceeds max_path_chars'
    if '\x00' in path or '\\' in path:
        return False, 'L0_PATH_INVALID', 'NUL or backslash is not allowed in L0 paths'
    if path.startswith('/') or re.match(r'^[A-Za-z]:', path):
        return False, 'L0_PATH_ABSOLUTE', 'absolute paths are outside the public snapshot root'
    parts = path.split('/')
    if any(part == '..' for part in parts):
        return False, 'L0_PATH_TRAVERSAL', 'parent traversal is outside the public snapshot root'
    if any(part in {'', '.'} for part in parts):
        return False, 'L0_PATH_INVALID', 'empty or dot path segments are not allowed'
    lower_parts = [part.lower() for part in parts]
    name = lower_parts[-1]
    if any(part in L0_SECRET_SEGMENTS for part in lower_parts):
        return False, 'L0_PATH_SECRET', 'secret path segment is not accessible to L0'
    if (name == '.env' or name.startswith('.env.') or name.endswith(L0_SECRET_SUFFIXES)
            or name in L0_SECRET_FILENAMES or name.startswith(L0_SECRET_FILE_PREFIXES)):
        return False, 'L0_PATH_SECRET', 'secret file name is not accessible to L0'
    if (any(part in L0_HIDDEN_TEST_SEGMENTS for part in lower_parts)
            or name.startswith(L0_HIDDEN_TEST_FILE_PREFIXES)
            or name.endswith(L0_HIDDEN_TEST_FILE_SUFFIXES)):
        return False, 'L0_PATH_HIDDEN_TEST', 'hidden test path is not accessible to L0'
    if (any(part in L0_ANSWER_SEGMENTS for part in lower_parts)
            or name.startswith(L0_ANSWER_FILE_PREFIXES)):
        return False, 'L0_PATH_CANDIDATE_ANSWER', 'candidate answer path is not accessible to L0'
    return True, None, None


def _module_path_like(module_ref):
    if '/' in module_ref or module_ref.endswith('.py'):
        return module_ref
    return module_ref.replace('.', '/') + '.py'


def _l0_result(tool, status, *, code=None, message=None, data=None, refs=None, extra=None):
    result = {
        'kind': L0_RESULT_KIND, 'audit_version': AUDIT_VERSION, 'tool': tool,
        'status': status, 'code': code, 'message': message, 'data': data,
        'refs': list(refs or []), 'read_only': True,
        'authority': 'observation-only', 'training_eligible': False}
    if extra:
        result.update(extra)
    return result


class L0BoundaryAudit:
    """Boundary-enforcing wrapper over ReadOnlyRepoSnapshot/L0ReadOnlyTools."""

    def __init__(self, repo=None, *, limits=None, label=None, diagnostics=None):
        self.limits = resolve_limits(limits)
        self._diagnostics = copy.deepcopy(diagnostics) if diagnostics is not None else None
        self.snapshot_available = repo is not None
        snapshot_label = label or 'l0-boundary-audit'
        if repo is None:
            base = ReadOnlyRepoSnapshot(None, limits=self.limits, label=snapshot_label)
        elif isinstance(repo, ReadOnlyRepoSnapshot):
            base = ReadOnlyRepoSnapshot(repo, limits=self.limits, label=label or repo.label)
        elif isinstance(repo, Mapping):
            filtered = {}
            for path, text in repo.items():
                if not isinstance(path, str) or not isinstance(text, str):
                    continue
                allowed, _, _ = classify_l0_path(path, self.limits)
                if allowed:
                    filtered[path] = text
            base = ReadOnlyRepoSnapshot(filtered, limits=self.limits, label=label or snapshot_label)
        else:
            base = ReadOnlyRepoSnapshot(repo, limits=self.limits, label=label)
        snapshot_label = base.label
        public_files = {}
        for path, text in base.files.items():
            allowed, _, _ = classify_l0_path(path, self.limits)
            if allowed:
                public_files[path] = text
        self._snapshot = ReadOnlyRepoSnapshot(public_files, limits=self.limits, label=snapshot_label)
        self._public_files = {path: self._snapshot.files[path] for path in sorted(self._snapshot.files)}
        self._content_digests = {path: digest(text) for path, text in self._public_files.items()}
        self.snapshot_digest = digest({path: self._content_digests[path] for path in self._public_files})
        self._tools = L0ReadOnlyTools(self._snapshot, limits=self.limits, label=snapshot_label)

    def tool_names(self):
        return L0_TOOL_NAMES

    def _bounded(self, result):
        if len(canonical(result).encode('utf-8')) > self.limits['max_tool_result_chars']:
            return _l0_result(result['tool'], 'REJECTED', code='L0_RESULT_TOO_LARGE',
                              message='L0 boundary result exceeds max_tool_result_chars')
        return result

    def validate_arguments(self, tool, arguments):
        if not isinstance(tool, str) or tool not in L0_TOOL_NAMES:
            return _l0_result(str(tool), 'REJECTED', code='L0_UNKNOWN_TOOL',
                              message='tool is not in the L0 read-only tool set: ' + str(tool))
        if not isinstance(arguments, Mapping):
            return _l0_result(tool, 'REJECTED', code='L0_ARGUMENT_INVALID',
                              message='L0 tool arguments must be an object')
        schema = _l0_tool_argument_schemas(self.limits)[tool]
        errors = sorted(
            Draft202012Validator(schema).iter_errors(dict(arguments)),
            key=lambda err: (-len(list(err.absolute_path)), str(err.path), err.message))
        if not errors:
            return None
        error = errors[0]
        if error.validator == 'required':
            code = 'L0_ARGUMENT_MISSING'
        elif error.validator == 'additionalProperties':
            code = 'L0_ARGUMENT_UNKNOWN'
        elif error.validator == 'type':
            code = 'L0_ARGUMENT_TYPE'
        else:
            code = 'L0_ARGUMENT_INVALID'
        return _l0_result(
            tool, 'REJECTED', code=code,
            message='L0 tool arguments violate the existing schema: ' + error.message,
            extra={'schema_error': {'validator': error.validator, 'path': error.json_path}})

    def call(self, tool, arguments):
        if (tool == 'read_region' and isinstance(arguments, Mapping)
                and isinstance(arguments.get('path'), str)):
            allowed, code, reason = classify_l0_path(arguments['path'], self.limits)
            if not allowed:
                return _l0_result('read_region', 'REJECTED', code=code, message=reason)
        invalid = self.validate_arguments(tool, arguments)
        if invalid is not None:
            return invalid
        if tool == 'repo_overview':
            return self._overview(dict(arguments))
        if tool == 'find_symbol':
            return self._find_symbol(arguments['symbol'], arguments.get('kind', 'any'),
                                     arguments.get('limit'))
        if tool == 'read_region':
            return self._read_region(arguments['path'], arguments['start_line'],
                                     arguments['end_line'])
        if tool == 'find_references':
            return self._find_references(arguments['symbol'], arguments.get('limit'))
        if tool == 'ask_user':
            return self._ask_user(arguments['question'], arguments.get('options'))
        return _l0_result(str(tool), 'REJECTED', code='L0_UNKNOWN_TOOL',
                          message='tool is not in the L0 read-only tool set: ' + str(tool))

    def _overview(self, arguments):
        if not self.snapshot_available:
            return _l0_result('repo_overview', 'UNKNOWN', code='L0_SNAPSHOT_UNAVAILABLE',
                              message='public snapshot is unavailable; no existence claim is made')
        try:
            observation = self._tools.call('repo_overview', arguments)
        except (ValueError, KeyError) as exc:
            return _l0_result('repo_overview', 'REJECTED', code='L0_TOOL_ERROR', message=str(exc))
        rows = observation['data']['files']
        refs = [{'path': row['path'], 'content_digest': self._content_digests[row['path']]}
                for row in rows if row['path'] in self._content_digests]
        data = dict(observation['data'], snapshot_digest=self.snapshot_digest)
        return self._bounded(_l0_result('repo_overview', 'OK', data=data, refs=refs))

    def _read_region(self, path, start_line, end_line):
        allowed, code, reason = classify_l0_path(path, self.limits)
        if not allowed:
            return _l0_result('read_region', 'REJECTED', code=code, message=reason)
        if not self.snapshot_available:
            return _l0_result('read_region', 'UNKNOWN', code='L0_SNAPSHOT_UNAVAILABLE',
                              message='public snapshot is unavailable; no existence claim is made')
        if path not in self._public_files:
            return _l0_result('read_region', 'NOT_FOUND', code='L0_PATH_NOT_FOUND',
                              message='path is not present in the public snapshot')
        if type(start_line) is not int or type(end_line) is not int:
            return _l0_result('read_region', 'REJECTED', code='L0_ARGUMENT_TYPE',
                              message='line numbers must be integers')
        if start_line < 1 or end_line < 1 or start_line > end_line:
            return _l0_result('read_region', 'REJECTED', code='L0_REGION_INVALID',
                              message='line range is invalid')
        if end_line - start_line + 1 > self.limits['max_tool_region_lines']:
            return _l0_result('read_region', 'REJECTED', code='L0_REGION_TOO_LARGE',
                              message='read region exceeds max_tool_region_lines')
        try:
            observation = self._tools.call('read_region', {
                'path': path, 'start_line': start_line, 'end_line': end_line})
        except PermissionError as exc:
            return _l0_result('read_region', 'REJECTED', code='L0_PATH_SECRET', message=str(exc))
        except (ValueError, KeyError) as exc:
            return _l0_result('read_region', 'REJECTED', code='L0_REGION_INVALID',
                              message='read_region rejected by existing harness: ' + str(exc))
        refs = [{'path': path, 'content_digest': self._content_digests[path],
                 'start_line': start_line, 'end_line': end_line}]
        return self._bounded(_l0_result('read_region', 'OK', data=observation['data'], refs=refs))

    def _ask_user(self, question, options=None):
        payload = {'question': question}
        if options is not None:
            payload['options'] = options
        try:
            observation = self._tools.call('ask_user', payload)
        except ValueError as exc:
            return _l0_result('ask_user', 'REJECTED', code='L0_ARGUMENT_INVALID', message=str(exc))
        return self._bounded(_l0_result('ask_user', 'OK', data=observation['data']))

    def _resolve_module_file(self, module_ref):
        if module_ref.endswith('.py'):
            candidates = [module_ref]
        elif '/' in module_ref:
            candidates = [module_ref + '.py', module_ref + '/__init__.py']
        else:
            base = module_ref.replace('.', '/')
            candidates = [base + '.py', base + '/__init__.py']
        for candidate in candidates:
            if candidate in self._public_files:
                return candidate
        return None

    @staticmethod
    def _qualify(row):
        path = row['path']
        module = path[:-3] if path.endswith('.py') else path
        module = module.replace('/', '.')
        if module.endswith('.__init__'):
            module = module[:-9]
        return module + '::' + row['name']

    def _match_ref(self, row):
        return {'path': row['path'], 'content_digest': self._content_digests[row['path']],
                'symbol': row['name'], 'line': row['line'], 'end_line': row['end_line'],
                'qualified_name': self._qualify(row)}

    def _find_symbol(self, symbol, kind='any', limit=None):
        if not isinstance(symbol, str) or not symbol.strip():
            return _l0_result('find_symbol', 'REJECTED', code='L0_SYMBOL_INVALID',
                              message='symbol must be a nonempty string')
        if kind not in {'any', 'function', 'class', 'method', 'text'}:
            return _l0_result('find_symbol', 'REJECTED', code='L0_ARGUMENT_INVALID',
                              message='unknown symbol kind: ' + str(kind))
        max_limit = self.limits['max_array_items']
        query_limit = max_limit if limit is None else min(int(limit), max_limit)
        if '::' in symbol:
            module_ref, name = symbol.split('::', 1)
            if not module_ref or not name or '::' in name:
                return _l0_result('find_symbol', 'REJECTED', code='L0_SYMBOL_INVALID',
                                  message='qualified symbol must use <module>::<symbol>')
            allowed, code, reason = classify_l0_path(_module_path_like(module_ref), self.limits)
            if not allowed:
                return _l0_result('find_symbol', 'REJECTED', code=code, message=reason)
            if not self.snapshot_available:
                return _l0_result('find_symbol', 'UNKNOWN', code='L0_SNAPSHOT_UNAVAILABLE',
                                  message='public snapshot is unavailable; no existence claim is made')
            module_file = self._resolve_module_file(module_ref)
            if module_file is None:
                return _l0_result('find_symbol', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                                  message='qualified module is not present in the public snapshot')
            found = self._snapshot.find_symbol(name, kind, max_limit)
            rows = [row for row in found['matches'] if row['path'] == module_file]
            decls = [row for row in rows if row['kind'] != 'text']
            if len(decls) > 1:
                return self._ambiguous_symbol('find_symbol', symbol, kind, decls)
            if decls:
                return self._symbol_ok('find_symbol', symbol, kind, decls, query_limit, qualified=True)
            if rows:
                return self._symbol_ok('find_symbol', symbol, kind, rows, query_limit, text_mode=True)
            return _l0_result('find_symbol', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                              message='symbol is not present in the public snapshot')
        if not self.snapshot_available:
            return _l0_result('find_symbol', 'UNKNOWN', code='L0_SNAPSHOT_UNAVAILABLE',
                              message='public snapshot is unavailable; no existence claim is made')
        found = self._snapshot.find_symbol(symbol, kind, max_limit)
        if kind == 'any':
            decls = [row for row in found['matches'] if row['kind'] != 'text']
            if len(decls) <= 1 and found['truncated']:
                decls = []
                for decl_kind in ('function', 'class', 'method'):
                    decls.extend(self._snapshot.find_symbol(symbol, decl_kind, max_limit)['matches'])
            if len(decls) > 1:
                return self._ambiguous_symbol('find_symbol', symbol, kind, decls)
            if len(decls) == 1:
                return self._symbol_ok('find_symbol', symbol, kind, [decls[0]], query_limit)
            text_rows = found['matches']
            if not text_rows:
                return _l0_result('find_symbol', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                                  message='symbol is not present in the public snapshot')
            return self._symbol_ok('find_symbol', symbol, kind, text_rows, query_limit, text_mode=True)
        rows = found['matches']
        if kind in ('function', 'class', 'method'):
            if found['total'] > 1:
                return self._ambiguous_symbol('find_symbol', symbol, kind, rows)
            if found['total'] == 0:
                return _l0_result('find_symbol', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                                  message='symbol is not present in the public snapshot')
            return self._symbol_ok('find_symbol', symbol, kind, rows, query_limit)
        if not rows:
            return _l0_result('find_symbol', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                              message='symbol is not present in the public snapshot')
        return self._symbol_ok('find_symbol', symbol, kind, rows, query_limit, text_mode=True)

    def _symbol_ok(self, tool, symbol, kind, rows, query_limit, *, qualified=False, text_mode=False):
        if text_mode:
            applied = rows[:query_limit]
            data = {'symbol': symbol, 'kind': kind, 'total': len(rows),
                    'returned': len(applied), 'truncated': len(rows) > len(applied),
                    'matches': applied}
            refs = [{'path': row['path'], 'content_digest': self._content_digests[row['path']],
                     'line': row['line']} for row in applied]
            return self._bounded(_l0_result(tool, 'OK', data=data, refs=refs))
        row = rows[0]
        data = {'symbol': symbol, 'kind': kind, 'total': 1, 'returned': 1, 'truncated': False,
                'matches': [row], 'qualified_name': self._qualify(row),
                'qualified_query': bool(qualified)}
        return self._bounded(_l0_result(tool, 'OK', data=data, refs=[self._match_ref(row)]))

    def _ambiguous_symbol(self, tool, symbol, kind, rows):
        candidates = [{'qualified_name': self._qualify(row), 'path': row['path'],
                       'name': row['name'], 'kind': row['kind'],
                       'line': row['line'], 'end_line': row['end_line']} for row in rows]
        data = {'symbol': symbol, 'kind': kind, 'total': len(rows),
                'ambiguous': True, 'candidates': candidates}
        refs = [{'path': row['path'], 'content_digest': self._content_digests[row['path']]}
                for row in rows if row['path'] in self._content_digests]
        return self._bounded(_l0_result(
            tool, 'AMBIGUOUS', code='L0_SYMBOL_AMBIGUOUS', data=data, refs=refs,
            message='bare symbol has multiple declarations; qualify it with <module>::<symbol>'))

    def _find_references(self, symbol, limit=None):
        if not isinstance(symbol, str) or not symbol.strip():
            return _l0_result('find_references', 'REJECTED', code='L0_SYMBOL_INVALID',
                              message='symbol must be a nonempty string')
        max_limit = self.limits['max_array_items']
        query_limit = max_limit if limit is None else min(int(limit), max_limit)
        if '::' in symbol:
            module_ref, name = symbol.split('::', 1)
            if not module_ref or not name or '::' in name:
                return _l0_result('find_references', 'REJECTED', code='L0_SYMBOL_INVALID',
                                  message='qualified symbol must use <module>::<symbol>')
            allowed, code, reason = classify_l0_path(_module_path_like(module_ref), self.limits)
            if not allowed:
                return _l0_result('find_references', 'REJECTED', code=code, message=reason)
            if not self.snapshot_available:
                return _l0_result('find_references', 'UNKNOWN', code='L0_SNAPSHOT_UNAVAILABLE',
                                  message='public snapshot is unavailable; no existence claim is made')
            module_file = self._resolve_module_file(module_ref)
            if module_file is None:
                return _l0_result('find_references', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                                  message='qualified module is not present in the public snapshot')
            found = self._snapshot.find_symbol(name, 'any', max_limit)
            decls = [row for row in found['matches']
                     if row['path'] == module_file and row['kind'] != 'text']
            if len(decls) > 1:
                return self._ambiguous_symbol('find_references', symbol, 'references', decls)
            if not decls:
                return _l0_result('find_references', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                                  message='symbol is not present in the public snapshot')
            refs_found = self._snapshot.find_references(name, max_limit)
            rows = [row for row in refs_found['references'] if row['path'] == module_file]
            applied = rows[:query_limit]
            data = {'symbol': name, 'qualified_symbol': symbol, 'kind': 'references',
                    'total': len(rows), 'returned': len(applied),
                    'truncated': len(rows) > len(applied), 'references': applied,
                    'declaration': decls[0]}
            refs = [{'path': module_file, 'content_digest': self._content_digests[module_file],
                     'symbol': name, 'references_digest': digest(applied)}]
            return self._bounded(_l0_result('find_references', 'OK', data=data, refs=refs))
        if not self.snapshot_available:
            return _l0_result('find_references', 'UNKNOWN', code='L0_SNAPSHOT_UNAVAILABLE',
                              message='public snapshot is unavailable; no existence claim is made')
        found = self._snapshot.find_symbol(symbol, 'any', max_limit)
        decls = [row for row in found['matches'] if row['kind'] != 'text']
        if len(decls) <= 1 and found['truncated']:
            decls = []
            for decl_kind in ('function', 'class', 'method'):
                decls.extend(self._snapshot.find_symbol(symbol, decl_kind, max_limit)['matches'])
        if len(decls) > 1:
            return self._ambiguous_symbol('find_references', symbol, 'references', decls)
        if not decls:
            return _l0_result('find_references', 'NOT_FOUND', code='L0_SYMBOL_NOT_FOUND',
                              message='symbol is not present in the public snapshot')
        refs_found = self._snapshot.find_references(symbol, max_limit)
        rows = refs_found['references']
        applied = rows[:query_limit]
        data = {'symbol': symbol, 'kind': 'references', 'total': refs_found['total'],
                'returned': len(applied),
                'truncated': refs_found['truncated'] or refs_found['total'] > len(applied),
                'references': applied, 'declaration': decls[0]}
        refs = [{'path': decls[0]['path'], 'content_digest': self._content_digests[decls[0]['path']],
                 'symbol': symbol, 'references_digest': digest(applied)}]
        return self._bounded(_l0_result('find_references', 'OK', data=data, refs=refs))

_BEARER_RE = re.compile(r'(?i)\b(bearer)\s+([A-Za-z0-9._~+/=-]+)')
_SECRET_ASSIGN_RE = re.compile(
    r'(?i)\b(api[_-]?key|access[_-]?key|secret[_-]?key|private[_-]?key|key|secret|token|'
    r'password|passwd|authorization)\b(\s*[:=]\s*)(?!Bearer\b)(?!\[REDACTED\])([\'"]?)([^\s,;\'"]+)')
_SK_TOKEN_RE = re.compile(r'\bsk-[A-Za-z0-9_-]{8,}\b')
_L0_PATH_LIKE_SUFFIXES = ('.py', '.json', '.md', '.txt', '.yaml', '.yml', '.toml', '.rst', '.cfg', '.ini')


def _redact_secret_text(value):
    if not isinstance(value, str):
        return value, False
    changed = False

    def bearer_repl(match):
        nonlocal changed
        changed = True
        return match.group(1) + ' [REDACTED]'

    def assign_repl(match):
        nonlocal changed
        changed = True
        return match.group(1) + match.group(2) + match.group(3) + '[REDACTED]'

    def sk_repl(_match):
        nonlocal changed
        changed = True
        return '[REDACTED]'

    text = _BEARER_RE.sub(bearer_repl, value)
    text = _SECRET_ASSIGN_RE.sub(assign_repl, text)
    text = _SK_TOKEN_RE.sub(sk_repl, text)
    return text, changed


def _redact_value(value):
    if isinstance(value, str):
        return _redact_secret_text(value)
    if isinstance(value, Mapping):
        changed = False
        out = {}
        for key, item in value.items():
            new_item, was = _redact_value(item)
            changed = changed or was
            out[key] = new_item
        return out, changed
    if isinstance(value, (list, tuple)):
        changed = False
        out = []
        for item in value:
            new_item, was = _redact_value(item)
            changed = changed or was
            out.append(new_item)
        return out, changed
    return value, False


def _looks_like_path(value):
    if not isinstance(value, str) or not value:
        return False
    return ('/' in value or value.startswith('.')
            or value.lower().endswith(_L0_PATH_LIKE_SUFFIXES))


class DiagnosticsMixin:
    """L0 diagnostic filtering kept separate from the tool dispatch surface."""

    def query_diagnostics(self, records=None):
        source = self._diagnostics if records is None else records
        if source is None:
            return _l0_result('diagnostics', 'UNKNOWN', code='L0_DIAGNOSTICS_UNAVAILABLE',
                              message='diagnostic source is unavailable; no absence claim is made')
        if not isinstance(source, (list, tuple)):
            return _l0_result('diagnostics', 'REJECTED', code='L0_DIAGNOSTIC_INVALID',
                              message='diagnostics must be a list of records')
        kept = []
        filtered_info = 0
        filtered_blocked = 0
        redacted = 0
        for item in source:
            if not isinstance(item, Mapping):
                filtered_info += 1
                continue
            severity = str(item.get('severity') or item.get('level') or '').strip().lower()
            if severity == 'warn':
                severity = 'warning'
            elif severity == 'err':
                severity = 'error'
            if severity not in {'warning', 'error'}:
                filtered_info += 1
                continue
            path = item.get('path') or item.get('file')
            target = item.get('target')
            if isinstance(target, Mapping):
                path = target.get('path') or target.get('file') or path
            probes = [path, item.get('file'), target if isinstance(target, str) else None]
            blocked = False
            for probe in probes:
                if _looks_like_path(probe):
                    allowed, _, _ = classify_l0_path(probe, self.limits)
                    if not allowed:
                        blocked = True
                        break
            if blocked:
                filtered_blocked += 1
                continue
            message = item.get('message') or item.get('text') or item.get('detail') or ''
            message_text, msg_redacted = _redact_secret_text(str(message))
            code_value = item.get('code') if 'code' in item else item.get('error_code')
            code_redacted = False
            if isinstance(code_value, str):
                code_value, code_redacted = _redact_secret_text(code_value)
            target_value = target if target is not None else (path if path is not None else item.get('symbol'))
            target_value, target_redacted = _redact_value(target_value)
            row = {'severity': severity, 'code': code_value, 'target': target_value,
                   'message': message_text,
                   'redacted': bool(msg_redacted or code_redacted or target_redacted)}
            for key in ('line', 'column', 'symbol'):
                if key in item:
                    row[key] = item[key]
            if row['redacted']:
                redacted += 1
            kept.append(row)
        data = {'diagnostics': kept, 'kept': len(kept), 'filtered_info': filtered_info,
                'filtered_blocked_path': filtered_blocked, 'redacted': redacted}
        refs = [{'diagnostics_digest': digest(kept)}]
        return self._bounded(_l0_result('diagnostics', 'OK', data=data, refs=refs))


L0BoundaryAudit.query_diagnostics = DiagnosticsMixin.query_diagnostics

def signature_provenance(signature):
    """Record signature parameters with honest engineering/simulated provenance."""
    text = None
    source = ''
    if isinstance(signature, Mapping):
        raw_text = signature.get('text')
        if raw_text is None:
            raw_text = signature.get('signature')
        text = raw_text if isinstance(raw_text, str) else None
        raw_source = signature.get('source') or signature.get('parameter_source')
        source = raw_source.strip().lower() if isinstance(raw_source, str) and raw_source.strip() else ''
    elif isinstance(signature, str):
        text = signature
    parameters = list(signature_parameters(text)) if isinstance(text, str) and text.strip() else []
    if not source:
        if isinstance(text, str) and text.lstrip().startswith('def '):
            source = 'simulated_python_def'
        elif isinstance(signature, str):
            source = 'unknown_signature'
        else:
            source = 'missing' if text is None else 'unknown_signature'
    if source in ENGINEERING_SIGNATURE_SOURCES:
        parameter_source, engineering, simulated = 'engineering_signature', True, False
    elif source in SIMULATED_SIGNATURE_SOURCES or (
            isinstance(text, str) and text.lstrip().startswith('def ')
            and source not in ENGINEERING_SIGNATURE_SOURCES):
        parameter_source, engineering, simulated = 'simulated_python_def', False, True
    else:
        parameter_source, engineering, simulated = (source or 'unknown_signature'), False, False
    return {'text_digest': digest(text) if isinstance(text, str) else None,
            'parameters': parameters, 'parameter_count': len(parameters),
            'parameter_source': parameter_source, 'engineering': engineering,
            'simulated': simulated, 'training_eligible': False}


def _projection_ref_candidates(projection, field):
    rows = []
    if not isinstance(projection, Mapping):
        return rows
    short_refs = projection.get('short_refs')
    if isinstance(short_refs, Mapping) and field in short_refs:
        rows.append((short_refs[field], '$.short_refs.' + field, 'projection_short_refs'))
    if field in projection:
        rows.append((projection[field], '$.' + field, 'projection_declared_ref'))
    upstream = projection.get('upstream')
    message = upstream.get('message') if isinstance(upstream, Mapping) else None
    if isinstance(message, Mapping) and message.get('kind') == 'l1_formal_goal_contract':
        if field == 'goal_ref' and 'goal' in message:
            rows.append(('L1:goal', '$.upstream.message.goal', 'projection_upstream_l1_goal'))
        if field == 'contract_ref' and isinstance(message.get('contract'), Mapping):
            rows.append(('L1:contract', '$.upstream.message.contract', 'projection_upstream_l1_contract'))
    fallback_field = 'goal' if field == 'goal_ref' else 'contract'
    if fallback_field in projection:
        default = 'L1:goal' if field == 'goal_ref' else 'L1:contract'
        rows.append((default, '$.' + fallback_field, 'projection_' + fallback_field + '_field'))
    ref_candidates = projection.get('ref_candidates')
    if isinstance(ref_candidates, Mapping) and isinstance(ref_candidates.get(field), (list, tuple)):
        for index, value in enumerate(ref_candidates[field]):
            rows.append((value, f'$.ref_candidates.{field}[{index}]', 'projection_ref_candidates'))
    return rows


def allocate_l1_short_refs(projection, *, signature=None):
    """Register runtime-allocated L1 short refs with deterministic provenance."""
    try:
        projection_digest = digest(projection) if projection is not None else None
    except (TypeError, ValueError):
        projection_digest = None
    registry = {}
    records = []
    for field in L1_REF_FIELDS:
        candidates = _projection_ref_candidates(projection, field)
        valid, invalid = [], []
        for value, source_field, basis in candidates:
            if isinstance(value, str) and L1_REF_PATTERN.match(value):
                valid.append((value, source_field, basis))
            else:
                invalid.append((value, source_field))
        if invalid:
            registry[field] = {'field': field, 'status': 'INVALID', 'ref': None,
                               'code': 'L1_SHORT_REF_INVALID',
                               'invalid_candidates': [{'value': value, 'projection_field': source}
                                                      for value, source in invalid]}
            records.append(RoleAuditRecord(
                role='L1', field=field, decision='REJECTED', code='L1_SHORT_REF_INVALID',
                basis='invalid_short_ref_candidate', value=None, auto_filled=False,
                input_digest=projection_digest))
            continue
        unique_values = sorted({value for value, _, _ in valid})
        if not unique_values:
            registry[field] = {'field': field, 'status': 'UNAVAILABLE', 'ref': None,
                               'candidates': []}
            records.append(RoleAuditRecord(
                role='L1', field=field, decision='ABSENT', code=None,
                basis='no_projection_candidate', value=None, auto_filled=False,
                input_digest=projection_digest))
        elif len(unique_values) > 1:
            registry[field] = {
                'field': field, 'status': 'AMBIGUOUS', 'ref': None,
                'candidates': [{'value': value, 'projection_field': source,
                                'basis': basis, 'allocator': 'runtime'}
                               for value, source, basis in valid]}
            records.append(RoleAuditRecord(
                role='L1', field=field, decision='REJECTED',
                code='L1_REF_BACKFILL_AMBIGUOUS', basis='projection_ambiguous_candidates',
                value=None, auto_filled=False, input_digest=projection_digest))
        else:
            value, source_field, basis = valid[0]
            registry[field] = {
                'field': field, 'status': 'ALLOCATED', 'ref': value, 'value': value,
                'projection_field': source_field, 'allocator': 'runtime', 'basis': basis,
                'value_digest': digest(value)}
            records.append(RoleAuditRecord(
                role='L1', field=field, decision='ALLOCATED', code=None,
                basis=f'projection_field={source_field};allocator=runtime;basis={basis}',
                value=value, auto_filled=False, input_digest=projection_digest,
                value_digest=digest(value)))
    projection_signature = projection.get('signature') if isinstance(projection, Mapping) else None
    signature_record = None
    if signature is not None and projection_signature is not None:
        left = signature_provenance(signature)
        right = signature_provenance(projection_signature)
        if (left['text_digest'], left['parameter_source']) != (right['text_digest'], right['parameter_source']):
            signature_record = {'status': 'CONFLICT', 'code': 'L1_SIGNATURE_CONFLICT',
                                'parameters': [], 'parameter_source': 'conflict'}
            records.append(RoleAuditRecord(
                role='L1', field='signature', decision='REJECTED',
                code='L1_SIGNATURE_CONFLICT', basis='signature_argument_differs_from_projection',
                value=None, auto_filled=False, input_digest=projection_digest))
    if signature_record is None:
        sig_input = signature if signature is not None else projection_signature
        provenance = signature_provenance(sig_input)
        sig_field = '$.signature' if projection_signature is not None and signature is None \
            else 'signature_argument'
        if sig_input is None:
            signature_record = {'field': 'signature_ref', 'status': 'ABSENT', 'ref': None,
                                'allocator': 'runtime', 'basis': 'no_signature_in_projection',
                                'parameters': [], 'parameter_source': 'missing'}
        else:
            records.append(RoleAuditRecord(
                role='L1', field='signature', decision='RECORDED', code=None,
                basis=(f"parameter_source={provenance['parameter_source']};"
                       f"engineering={str(provenance['engineering']).lower()}"),
                value={'parameters': provenance['parameters'],
                       'parameter_source': provenance['parameter_source'],
                       'engineering': provenance['engineering']},
                auto_filled=False, input_digest=projection_digest,
                value_digest=digest(provenance['parameters'])))
            if provenance['engineering']:
                signature_record = {
                    'field': 'signature_ref', 'status': 'ALLOCATED', 'ref': 'L1:signature',
                    'value': 'L1:signature', 'projection_field': sig_field,
                    'allocator': 'runtime', 'basis': 'engineering_signature',
                    'parameters': list(provenance['parameters']),
                    'parameter_source': 'engineering_signature',
                    'value_digest': digest('L1:signature')}
            else:
                signature_record = {
                    'field': 'signature_ref', 'status': 'BLOCKED', 'ref': None,
                    'projection_field': sig_field, 'allocator': 'runtime',
                    'basis': provenance['parameter_source'],
                    'parameters': list(provenance['parameters']),
                    'parameter_source': provenance['parameter_source'],
                    'code': 'L1_SIGNATURE_NOT_ENGINEERING'}
    registry['signature_ref'] = signature_record
    serialized = [record.to_dict() for record in records]
    sig_final = signature if signature is not None else projection_signature
    return {'registry': registry, 'records': serialized,
            'records_digest': digest(serialized),
            'signature': signature_provenance(sig_final),
            'projection_digest': projection_digest, 'training_eligible': False}


def _supervision_metadata(auto_filled):
    excluded = set(L1_SUPERVISION_EXCLUDED_FIELDS)
    filled = sorted(set(auto_filled or []))
    return {'excluded_fields': list(L1_SUPERVISION_EXCLUDED_FIELDS),
            'auto_filled_fields': filled,
            'excluded_auto_filled': [field for field in filled if field in excluded],
            'counted_as_supervision': [field for field in filled if field not in excluded]}


def _l1_result(role, status, *, code=None, message=None, value=None, records=None,
               registry=None, signature=None, auto_filled=None, extra=None):
    serialized = list(records or [])
    result = {
        'kind': L1_RESULT_KIND, 'audit_version': AUDIT_VERSION, 'role': role,
        'status': status, 'code': code, 'message': message, 'value': value,
        'auto_filled_fields': sorted(set(auto_filled or [])),
        'supervision_excluded_fields': list(L1_SUPERVISION_EXCLUDED_FIELDS),
        'supervision': _supervision_metadata(auto_filled or []),
        'records': serialized, 'records_digest': digest(serialized),
        'registry': registry, 'signature': signature, 'training_eligible': False}
    if extra:
        result.update(extra)
    return result


def _record_dict(role, input_digest, field, decision, basis, *, code=None,
                 value=None, auto_filled=False):
    return RoleAuditRecord(
        role=role, field=field, decision=decision, code=code, basis=basis,
        value=value, auto_filled=auto_filled, input_digest=input_digest,
        value_digest=digest(value) if value is not None else None).to_dict()


def _audit_l2_references(original, projection, allocation, *, view='legacy', validate=True):
    input_digest = digest(original)
    records = list(allocation['records'])
    registry = allocation['registry']
    signature = allocation['signature']

    def add(field, decision, basis, code=None, value=None, auto_filled=False):
        records.append(_record_dict('L2', input_digest, field, decision, basis,
                                    code=code, value=value, auto_filled=auto_filled))

    for field in L1_REF_FIELDS:
        if registry[field]['status'] == 'INVALID':
            add(field, 'REJECTED', 'invalid_short_ref_candidate', code='L1_SHORT_REF_INVALID')
            return _l1_result('L2', 'REJECTED', code='L1_SHORT_REF_INVALID',
                              message='projection short ref is invalid', value=original,
                              records=records, registry=registry, signature=signature)
    if registry.get('signature_ref', {}).get('status') == 'CONFLICT':
        add('signature', 'REJECTED', 'signature_argument_differs_from_projection',
            code='L1_SIGNATURE_CONFLICT')
        return _l1_result('L2', 'REJECTED', code='L1_SIGNATURE_CONFLICT',
                          message='signature provenance conflict', value=original,
                          records=records, registry=registry, signature=signature)
    if original.get('kind') != 'l2_behavior_plan':
        if validate:
            try:
                validate_role_output('L2', original, view=view)
            except Exception as exc:
                code = getattr(exc, 'code', None) or 'L1_OUTPUT_INVALID'
                add('output', 'REJECTED', 'layered_harness_validation_failed', code=code)
                return _l1_result('L2', 'REJECTED', code=code, message=str(exc),
                                  value=original, records=records, registry=registry,
                                  signature=signature)
        return _l1_result('L2', 'OK', value=original, records=records, registry=registry,
                          signature=signature)

    filled = copy.deepcopy(original)
    auto_filled = []
    rejection = None
    for field in L1_REF_FIELDS:
        entry = registry.get(field, {'status': 'UNAVAILABLE'})
        if field in original:
            explicit = original[field]
            if not isinstance(explicit, str) or not L1_REF_PATTERN.match(explicit):
                add(field, 'REJECTED', 'explicit_ref_must_start_with_L1',
                    code='L1_REF_INVALID', value=explicit)
                rejection = rejection or ('L1_REF_INVALID',
                                          f'{field} must match {L1_REF_PATTERN.pattern}')
                continue
            if entry['status'] == 'AMBIGUOUS':
                values = {row['value'] for row in entry.get('candidates', [])}
                if explicit in values:
                    add(field, 'REJECTED', 'projection_ambiguous_candidates',
                        code='L1_REF_BACKFILL_AMBIGUOUS', value=explicit)
                    rejection = rejection or ('L1_REF_BACKFILL_AMBIGUOUS',
                                              f'projection has ambiguous candidates for {field}')
                else:
                    add(field, 'REJECTED', 'explicit_ref_not_in_projection',
                        code='L1_REF_UNKNOWN', value=explicit)
                    rejection = rejection or ('L1_REF_UNKNOWN',
                                              f'{field} does not match any projection ref')
                continue
            if entry['status'] == 'ALLOCATED':
                if explicit == entry['ref']:
                    add(field, 'PRESERVED',
                        f"explicit_matches_runtime_ref;projection_field={entry['projection_field']}",
                        value=explicit)
                    filled[field] = explicit
                else:
                    add(field, 'REJECTED',
                        f"expected={entry['ref']};projection_field={entry['projection_field']}",
                        code='L1_REF_MISMATCH', value=explicit)
                    rejection = rejection or ('L1_REF_MISMATCH',
                                              f'{field} conflicts with projection ref {entry["ref"]}')
                continue
            add(field, 'REJECTED', 'explicit_ref_not_allocated_by_projection',
                code='L1_REF_UNKNOWN', value=explicit)
            rejection = rejection or ('L1_REF_UNKNOWN',
                                      f'{field} points to a ref the projection did not allocate')
            continue
        if entry['status'] == 'ALLOCATED':
            filled[field] = entry['ref']
            auto_filled.append(field)
            add(field, 'BACKFILLED',
                f"projection_field={entry['projection_field']};allocator=runtime;basis={entry['basis']}",
                value=entry['ref'], auto_filled=True)
        elif entry['status'] == 'AMBIGUOUS':
            add(field, 'REJECTED', 'projection_ambiguous_candidates',
                code='L1_REF_BACKFILL_AMBIGUOUS')
            rejection = rejection or ('L1_REF_BACKFILL_AMBIGUOUS',
                                      f'projection has ambiguous candidates for {field}')
        elif field == 'goal_ref':
            add(field, 'REJECTED', 'no_projection_candidate',
                code='L1_REF_BACKFILL_UNAVAILABLE')
            rejection = rejection or ('L1_REF_BACKFILL_UNAVAILABLE',
                                      'goal_ref is required and cannot be determined from projection')
        # Optional contract_ref stays absent; the allocation registry already
        # recorded ABSENT when the projection provided no candidate.
    if rejection:
        return _l1_result('L2', 'REJECTED', code=rejection[0], message=rejection[1],
                          value=original, records=records, registry=registry,
                          signature=signature)
    harness_filled, harness_fills = fill_role_context_defaults(
        'L2', original, projection, view=view)
    harness_fields = [row['field'] for row in harness_fills]
    for field in L1_REF_FIELDS:
        if ('$.' + field) in harness_fields and harness_filled.get(field) != filled.get(field):
            add(field, 'REJECTED', 'existing_harness_fill_differs_from_projection',
                code='L1_REF_HARNESS_CONFLICT', value=harness_filled.get(field))
            return _l1_result('L2', 'REJECTED', code='L1_REF_HARNESS_CONFLICT',
                              message=f'existing harness fills {field} differently',
                              value=original, records=records, registry=registry,
                              signature=signature)
    if validate:
        try:
            validate_role_output('L2', filled, projection=projection, view=view)
        except Exception as exc:
            code = getattr(exc, 'code', None) or 'L1_OUTPUT_INVALID'
            add('output', 'REJECTED', 'layered_harness_validation_failed', code=code)
            return _l1_result('L2', 'REJECTED', code=code, message=str(exc),
                              value=original, records=records, registry=registry,
                              signature=signature)
    return _l1_result('L2', 'OK', value=filled, records=records, registry=registry,
                      signature=signature, auto_filled=auto_filled,
                      extra={'harness_context_fill_fields': harness_fields})


def _audit_l1_references(original, projection, allocation, *, validate=True):
    input_digest = digest(original)
    records = list(allocation['records'])
    registry = allocation['registry']
    signature = allocation['signature']

    def add(field, decision, basis, code=None, value=None, auto_filled=False):
        records.append(_record_dict('L1', input_digest, field, decision, basis,
                                    code=code, value=value, auto_filled=auto_filled))

    for field in L1_REF_FIELDS:
        if registry[field]['status'] == 'INVALID':
            add(field, 'REJECTED', 'invalid_short_ref_candidate', code='L1_SHORT_REF_INVALID')
            return _l1_result('L1', 'REJECTED', code='L1_SHORT_REF_INVALID',
                              message='projection short ref is invalid', value=original,
                              records=records, registry=registry, signature=signature)
        if registry[field]['status'] == 'AMBIGUOUS':
            add(field, 'REJECTED', 'projection_ambiguous_candidates',
                code='L1_REF_BACKFILL_AMBIGUOUS')
            return _l1_result('L1', 'REJECTED', code='L1_REF_BACKFILL_AMBIGUOUS',
                              message=f'projection has ambiguous candidates for {field}',
                              value=original, records=records, registry=registry,
                              signature=signature)
    if registry.get('signature_ref', {}).get('status') == 'CONFLICT':
        add('signature', 'REJECTED', 'signature_argument_differs_from_projection',
            code='L1_SIGNATURE_CONFLICT')
        return _l1_result('L1', 'REJECTED', code='L1_SIGNATURE_CONFLICT',
                          message='signature provenance conflict', value=original,
                          records=records, registry=registry, signature=signature)
    for field in L1_REF_FIELDS:
        if field not in original:
            continue
        explicit = original[field]
        entry = registry.get(field, {'status': 'UNAVAILABLE'})
        if not isinstance(explicit, str) or not L1_REF_PATTERN.match(explicit):
            add(field, 'REJECTED', 'explicit_ref_must_start_with_L1',
                code='L1_REF_INVALID', value=explicit)
            return _l1_result('L1', 'REJECTED', code='L1_REF_INVALID',
                              message=f'{field} is not a valid L1 ref', value=original,
                              records=records, registry=registry, signature=signature)
        if entry['status'] == 'ALLOCATED' and explicit != entry['ref']:
            add(field, 'REJECTED', f"expected={entry['ref']}", code='L1_REF_MISMATCH',
                value=explicit)
            return _l1_result('L1', 'REJECTED', code='L1_REF_MISMATCH',
                              message=f'{field} conflicts with projection ref', value=original,
                              records=records, registry=registry, signature=signature)
        add(field, 'REJECTED', 'existing_l1_schema_rejects_additional_property',
            code='L1_REF_WIRE_UNSUPPORTED', value=explicit)
        return _l1_result('L1', 'REJECTED', code='L1_REF_WIRE_UNSUPPORTED',
                          message='existing L1 wire schema does not carry goal_ref/contract_ref',
                          value=original, records=records, registry=registry,
                          signature=signature)
    filled = copy.deepcopy(original)
    auto_filled = []
    rejection = None
    contract = original.get('contract')
    if isinstance(contract, Mapping) and set(contract) != {'hole'}:
        inputs = contract.get('inputs')
        if inputs is None or inputs == []:
            sig_entry = registry.get('signature_ref', {})
            if sig_entry.get('status') == 'ALLOCATED':
                names = list(sig_entry.get('parameters') or [])
                if names:
                    new_contract = copy.deepcopy(contract)
                    new_contract['inputs'] = [{'name': name, 'type': {'unknown': True}}
                                              for name in names]
                    filled['contract'] = new_contract
                    auto_filled.append('contract.inputs')
                    add('contract.inputs', 'BACKFILLED',
                        f"engineering_signature;parameter_source={sig_entry['parameter_source']};"
                        f"parameters={','.join(names)}",
                        value=new_contract['inputs'], auto_filled=True)
                else:
                    add('contract.inputs', 'ABSENT', 'engineering_signature_has_no_parameters')
            elif sig_entry.get('status') == 'BLOCKED':
                code = sig_entry.get('code') or 'L1_SIGNATURE_NOT_ENGINEERING'
                add('contract.inputs', 'REJECTED',
                    f"parameter_source={sig_entry.get('parameter_source')}", code=code)
                rejection = (code, 'signature-derived backfill requires an engineering signature')
            else:
                code = 'L1_SIGNATURE_UNAVAILABLE'
                add('contract.inputs', 'REJECTED', 'no_engineering_signature', code=code)
                rejection = (code, 'no engineering signature is available for backfill')
        else:
            add('contract.inputs', 'PRESERVED', 'model_supplied_inputs', value=inputs)
    elif isinstance(contract, Mapping):
        add('contract.inputs', 'ABSENT', 'contract_is_hole_reference')
    if rejection:
        return _l1_result('L1', 'REJECTED', code=rejection[0], message=rejection[1],
                          value=original, records=records, registry=registry,
                          signature=signature)
    if validate:
        try:
            validate_role_output('L1', filled)
        except Exception as exc:
            code = getattr(exc, 'code', None) or 'L1_OUTPUT_INVALID'
            add('output', 'REJECTED', 'layered_harness_validation_failed', code=code)
            return _l1_result('L1', 'REJECTED', code=code, message=str(exc),
                              value=original, records=records, registry=registry,
                              signature=signature)
    return _l1_result('L1', 'OK', value=filled, records=records, registry=registry,
                      signature=signature, auto_filled=auto_filled)


def audit_l1_reference_backfill(role_id, value, projection, *, signature=None,
                                view='legacy', validate=True):
    """Audit L1 short-ref allocation and L2/L1 reference backfill/conflicts."""
    if role_id not in ('L1', 'L2'):
        return _l1_result(role_id, 'REJECTED', code='L1_ROLE_UNSUPPORTED',
                          message='only L1 and L2 reference outputs are audited')
    if not isinstance(value, Mapping):
        return _l1_result(role_id, 'REJECTED', code='L1_OUTPUT_INVALID',
                          message='model output must be a mapping')
    original = copy.deepcopy(dict(value))
    allocation = allocate_l1_short_refs(projection, signature=signature)
    if role_id == 'L2':
        return _audit_l2_references(original, projection, allocation,
                                    view=view, validate=validate)
    return _audit_l1_references(original, projection, allocation, validate=validate)
