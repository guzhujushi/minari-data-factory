"""Offline deterministic tests for P0-04a L0 boundary and L1 ref backfill audit.

These tests never touch the network, model/teacher APIs, ``.env``, secrets, or
``reports/data_factory/runs/``.  They only exercise the additive audit layer and
document existing raw ``layered_harness`` behavior gaps without modifying it.
Every result is asserted ``training_eligible=False``.
"""
from __future__ import annotations

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_factory import layered_harness as layered
from data_factory import role_boundary_audit as rba
from data_factory.common.schema import digest
from data_factory.layered_harness import (
    L0_TOOL_NAMES,
    L0ReadOnlyTools,
    _l0_tool_argument_schemas,
    resolve_limits,
)

SAMPLE_REPO = {
    'pkg/a.py': 'def helper():\n    return 1\n\n\ndef solo():\n    return helper()\n',
    'pkg/b.py': 'X = 1\n\n\ndef helper():\n    return 2\n\n\ndef uses_solo():\n    return solo()\n',
    'README.md': '# docs\nhelper is public\n',
    'hidden_tests/test_hidden_helper.py': 'def helper():\n    return "HIDDEN_ANSWER"\n',
    'private/answers/candidate.json': '{"answer": "SECRET"}\n',
    '.env': 'TOKEN=abc\n',
    'secrets/token.json': '{"token": "SECRET_TOKEN"}\n',
}
INT = {'builtin': 'int'}
LIST_INT = {'list': INT}


def l1_message(target='node-1'):
    return {
        'kind': 'l1_formal_goal_contract', 'target': target,
        'goal': {'statement': 'Remove target from items preserving order.',
                 'obligations': ['preserve order']},
        'contract': {
            'inputs': [{'name': 'items', 'type': LIST_INT}, {'name': 'target', 'type': INT}],
            'output': LIST_INT,
            'requires': [{'predicate': 'items is a list of ints'}],
            'ensures': [{'predicate': 'target removed'}, {'predicate': 'order preserved'}],
            'effects': [],
        },
        'holes': [],
    }


def proposal():
    return {
        'kind': 'primitive_suggestion', 'name': 'collection.remove_preserve_order',
        'needed_function': 'Remove target from an integer list preserving order',
        'use_case': 'Reusable local removal behavior', 'inputs': [LIST_INT, INT],
        'output': LIST_INT, 'requires': ['target occurs at most once'],
        'ensures': ['target absent', 'order preserved'], 'effects': [],
        'applicability': 'flat integer list', 'gap_reason': 'no local primitive',
        'possible_providers': ['local L3 implementation'],
        'validation_plan': 'Unit and boundary tests for removal and order',
        'related_task': 'node-1', 'related_failures': [],
    }


def l2_plan(**changes):
    value = {
        'kind': 'l2_behavior_plan', 'schema_version': 'l2_behavior_plan_v1',
        'target': 'node-1', 'goal_ref': 'L1:goal', 'contract_ref': 'L1:contract',
        'steps': [{'id': 'remove', 'kind': 'implementation_obligation',
                   'proposal_ref': 'proposal:collection.remove_preserve_order',
                   'inputs': ['fn:demo/sym:items', 'fn:demo/sym:target'],
                   'output': 'result', 'constraints': ['preserve item order'],
                   'allowed_effects': [],
                   'verification_obligations': ['remove target preserving order']}],
        'proposals': [proposal()], 'return': 'result',
    }
    value.update(changes)
    return value


def l2_projection(l1=None):
    symbols = ['fn:demo/sym:items', 'fn:demo/sym:target']
    value = {
        'node_id': 'node-1', 'task': 'Remove target from items while preserving order.',
        'bcs': {'function': 'demo', 'symbols': symbols}, 'primitives': [],
        'symbol_scope': layered.external_symbol_scope(symbols, evidence='task_signature'),
    }
    if l1 is not None:
        value['upstream'] = {'from_role': 'L1', 'message': l1}
    return value


def training_flags(value):
    found = []
    if isinstance(value, dict):
        if 'training_eligible' in value:
            found.append(value['training_eligible'])
        for child in value.values():
            found.extend(training_flags(child))
    elif isinstance(value, (list, tuple)):
        for child in value:
            found.extend(training_flags(child))
    return found


class L0PathBoundaryTests(unittest.TestCase):
    def test_path_boundary_rejections_use_specific_codes(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        cases = [
            ('/etc/passwd', 'L0_PATH_ABSOLUTE'),
            ('pkg/../../etc/passwd', 'L0_PATH_TRAVERSAL'),
            ('../outside.py', 'L0_PATH_TRAVERSAL'),
            ('.env', 'L0_PATH_SECRET'),
            ('secrets/token.json', 'L0_PATH_SECRET'),
            ('certs/key.pem', 'L0_PATH_SECRET'),
            ('hidden_tests/test_hidden_helper.py', 'L0_PATH_HIDDEN_TEST'),
            ('private/answers/candidate.json', 'L0_PATH_CANDIDATE_ANSWER'),
            ('answers/question.md', 'L0_PATH_CANDIDATE_ANSWER'),
        ]
        for path, code in cases:
            with self.subTest(path=path):
                result = audit.call('read_region', {'path': path, 'start_line': 1, 'end_line': 1})
                self.assertEqual(result['status'], 'REJECTED')
                self.assertEqual(result['code'], code)
                self.assertIsNone(result['data'])
                rendered = str(result)
                self.assertNotIn('HIDDEN_ANSWER', rendered)
                self.assertNotIn('SECRET_TOKEN', rendered)

    def test_public_read_returns_traceable_ref_and_overview_filters_private_files(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        overview = audit.call('repo_overview', {})
        self.assertEqual(overview['status'], 'OK')
        paths = [row['path'] for row in overview['data']['files']]
        self.assertEqual(paths, ['README.md', 'pkg/a.py', 'pkg/b.py'])
        read = audit.call('read_region', {'path': 'pkg/a.py', 'start_line': 1, 'end_line': 2})
        self.assertEqual(read['status'], 'OK')
        self.assertIn('def helper', read['data']['text'])
        self.assertEqual(read['refs'][0]['path'], 'pkg/a.py')
        self.assertEqual(read['refs'][0]['content_digest'], digest(SAMPLE_REPO['pkg/a.py']))
        self.assertEqual(overview['data']['snapshot_digest'], audit.snapshot_digest)

    def test_valid_path_not_in_snapshot_is_not_found_not_rejected(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        result = audit.call('read_region',
                            {'path': 'pkg/missing.py', 'start_line': 1, 'end_line': 1})
        self.assertEqual(result['status'], 'NOT_FOUND')
        self.assertEqual(result['code'], 'L0_PATH_NOT_FOUND')

    def test_directory_snapshot_filters_hidden_and_answer_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'pkg').mkdir()
            (root / 'hidden_tests').mkdir()
            (root / 'pkg' / 'a.py').write_text('def helper():\n    return 1\n', encoding='utf-8')
            (root / 'hidden_tests' / 'h.py').write_text('HIDDEN_ANSWER = 1\n', encoding='utf-8')
            (root / '.env').write_text('TOKEN=abc\n', encoding='utf-8')
            audit = rba.L0BoundaryAudit(root)
            overview = audit.call('repo_overview', {})
            self.assertEqual([row['path'] for row in overview['data']['files']], ['pkg/a.py'])
            hidden = audit.call('read_region',
                                {'path': 'hidden_tests/h.py', 'start_line': 1, 'end_line': 1})
            self.assertEqual(hidden['status'], 'REJECTED')
            self.assertEqual(hidden['code'], 'L0_PATH_HIDDEN_TEST')
            self.assertNotIn('HIDDEN_ANSWER', str(hidden))


class L0SymbolAndReferenceTests(unittest.TestCase):
    def test_qualified_symbol_hits_correct_declaration_across_modules(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        first = audit.call('find_symbol', {'symbol': 'pkg.a::helper'})
        second = audit.call('find_symbol', {'symbol': 'pkg.b::helper'})
        self.assertEqual(first['status'], 'OK')
        self.assertEqual(second['status'], 'OK')
        self.assertEqual(first['data']['matches'][0]['path'], 'pkg/a.py')
        self.assertEqual(first['data']['matches'][0]['line'], 1)
        self.assertEqual(second['data']['matches'][0]['path'], 'pkg/b.py')
        self.assertEqual(second['data']['matches'][0]['line'], 4)
        self.assertEqual(first['data']['qualified_name'], 'pkg.a::helper')
        self.assertEqual(second['data']['qualified_name'], 'pkg.b::helper')
        path_form = audit.call('find_symbol', {'symbol': 'pkg/a.py::helper'})
        self.assertEqual(path_form['data']['matches'][0]['path'], 'pkg/a.py')

    def test_bare_symbol_with_multiple_declarations_reports_ambiguity(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        result = audit.call('find_symbol', {'symbol': 'helper'})
        self.assertEqual(result['status'], 'AMBIGUOUS')
        self.assertEqual(result['code'], 'L0_SYMBOL_AMBIGUOUS')
        self.assertTrue(result['data']['ambiguous'])
        self.assertNotIn('matches', result['data'])
        paths = {row['path'] for row in result['data']['candidates']}
        self.assertEqual(paths, {'pkg/a.py', 'pkg/b.py'})
        refs = audit.call('find_references', {'symbol': 'helper'})
        self.assertEqual(refs['status'], 'AMBIGUOUS')
        self.assertEqual(refs['code'], 'L0_SYMBOL_AMBIGUOUS')

    def test_absent_symbol_vs_unavailable_snapshot(self):
        present = rba.L0BoundaryAudit(SAMPLE_REPO)
        empty = rba.L0BoundaryAudit({})
        unavailable = rba.L0BoundaryAudit(None)
        for symbol in ('missing_fn', 'pkg.a::missing_fn'):
            result = present.call('find_symbol', {'symbol': symbol})
            self.assertEqual(result['status'], 'NOT_FOUND')
            self.assertEqual(result['code'], 'L0_SYMBOL_NOT_FOUND')
        self.assertEqual(empty.call('find_symbol', {'symbol': 'helper'})['status'], 'NOT_FOUND')
        for tool, arguments in (
                ('find_symbol', {'symbol': 'helper'}),
                ('find_references', {'symbol': 'helper'}),
                ('repo_overview', {}),
                ('read_region', {'path': 'pkg/a.py', 'start_line': 1, 'end_line': 1})):
            result = unavailable.call(tool, arguments)
            self.assertEqual(result['status'], 'UNKNOWN')
            self.assertEqual(result['code'], 'L0_SNAPSHOT_UNAVAILABLE')
            self.assertNotEqual(result['code'], 'L0_SYMBOL_NOT_FOUND')

    def test_qualified_hidden_or_answer_symbol_paths_are_rejected(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        for symbol, code in (
                ('hidden_tests/test_hidden_helper.py::helper', 'L0_PATH_HIDDEN_TEST'),
                ('hidden_tests.test_hidden_helper::helper', 'L0_PATH_HIDDEN_TEST'),
                ('private.answers.candidate::x', 'L0_PATH_CANDIDATE_ANSWER'),
                ('../pkg/a.py::helper', 'L0_PATH_TRAVERSAL')):
            with self.subTest(symbol=symbol):
                result = audit.call('find_symbol', {'symbol': symbol})
                self.assertEqual(result['status'], 'REJECTED')
                self.assertEqual(result['code'], code)
                self.assertNotIn('HIDDEN_ANSWER', str(result))

    def test_find_references_scopes_qualified_and_filters_hidden(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        bare = audit.call('find_references', {'symbol': 'solo'})
        self.assertEqual(bare['status'], 'OK')
        self.assertEqual({row['path'] for row in bare['data']['references']},
                         {'pkg/a.py', 'pkg/b.py'})
        scoped = audit.call('find_references', {'symbol': 'pkg.a::solo'})
        self.assertEqual(scoped['status'], 'OK')
        self.assertEqual({row['path'] for row in scoped['data']['references']}, {'pkg/a.py'})
        blocked = audit.call('find_references',
                             {'symbol': 'hidden_tests/test_hidden_helper.py::helper'})
        self.assertEqual(blocked['status'], 'REJECTED')
        self.assertEqual(blocked['code'], 'L0_PATH_HIDDEN_TEST')
        self.assertNotIn('hidden_tests', str(bare))


class L0DiagnosticsTests(unittest.TestCase):
    def test_diagnostics_keep_warning_and_error_only(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        result = audit.query_diagnostics([
            {'severity': 'warning', 'code': 'W1', 'target': 'pkg/a.py', 'line': 2,
             'message': 'unused symbol'},
            {'severity': 'error', 'code': 'E1', 'target': {'path': 'pkg/b.py', 'column': 3},
             'message': 'type mismatch'},
            {'severity': 'info', 'code': 'I1', 'target': 'pkg/a.py',
             'message': 'informational noise'},
            {'severity': 'debug', 'code': 'D1', 'message': 'debug noise'},
            {'code': 'MISSING', 'message': 'no severity'},
        ])
        self.assertEqual(result['status'], 'OK')
        data = result['data']
        self.assertEqual(data['kept'], 2)
        self.assertEqual(data['filtered_info'], 3)
        self.assertEqual([row['code'] for row in data['diagnostics']], ['W1', 'E1'])
        self.assertEqual(data['diagnostics'][0]['target'], 'pkg/a.py')
        self.assertEqual(data['diagnostics'][0]['line'], 2)
        self.assertEqual(data['diagnostics'][1]['target'], {'path': 'pkg/b.py', 'column': 3})
        self.assertNotIn('informational noise', str(result))
        self.assertNotIn('debug noise', str(result))

    def test_diagnostics_redact_secret_like_values(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        records = [
            {'severity': 'warning', 'code': 'W1', 'target': 'pkg/a.py',
             'message': 'token=SUPERSECRET failed'},
            {'severity': 'error', 'code': 'E1', 'target': 'pkg/a.py',
             'message': 'api_key: mykey123 invalid'},
            {'severity': 'error', 'code': 'E2', 'target': 'pkg/a.py',
             'message': 'Authorization: Bearer abcd.efgh'},
            {'severity': 'warning', 'code': 'W2', 'target': 'pkg/a.py',
             'message': 'password=hunter2'},
            {'severity': 'warning', 'code': 'W3', 'target': 'pkg/a.py',
             'message': 'key sk-SECRETTOKEN123'},
        ]
        result = audit.query_diagnostics(records)
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['data']['kept'], 5)
        self.assertEqual(result['data']['redacted'], 5)
        rendered = str(result)
        for secret in ('SUPERSECRET', 'mykey123', 'abcd.efgh', 'hunter2', 'sk-SECRETTOKEN123'):
            self.assertNotIn(secret, rendered)
        self.assertIn('[REDACTED]', rendered)
        self.assertTrue(all(row['redacted'] for row in result['data']['diagnostics']))
        self.assertEqual([row['code'] for row in result['data']['diagnostics']],
                         ['W1', 'E1', 'E2', 'W2', 'W3'])

    def test_diagnostics_drop_hidden_test_and_answer_targets(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        result = audit.query_diagnostics([
            {'severity': 'error', 'code': 'H1',
             'target': 'hidden_tests/test_hidden_helper.py', 'message': 'HIDDEN_ANSWER'},
            {'severity': 'warning', 'code': 'A1',
             'target': 'private/answers/candidate.json', 'message': 'SECRET'},
        ])
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['data']['kept'], 0)
        self.assertEqual(result['data']['filtered_blocked_path'], 2)
        rendered = str(result)
        self.assertNotIn('HIDDEN_ANSWER', rendered)
        self.assertNotIn('hidden_tests', rendered)
        self.assertNotIn('candidate.json', rendered)

    def test_diagnostics_unavailable_and_invalid_source(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        missing = audit.query_diagnostics()
        self.assertEqual(missing['status'], 'UNKNOWN')
        self.assertEqual(missing['code'], 'L0_DIAGNOSTICS_UNAVAILABLE')
        invalid = audit.query_diagnostics({'not': 'a list'})
        self.assertEqual(invalid['status'], 'REJECTED')
        self.assertEqual(invalid['code'], 'L0_DIAGNOSTIC_INVALID')


class L0ToolArgumentSchemaTests(unittest.TestCase):
    def test_unknown_and_malformed_arguments_rejected_by_existing_schema(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        self.assertEqual(audit.call('edit_file', {})['code'], 'L0_UNKNOWN_TOOL')
        self.assertEqual(audit.call('diagnostics', {})['code'], 'L0_UNKNOWN_TOOL')
        missing = audit.call('read_region', {'path': 'pkg/a.py', 'start_line': 1})
        self.assertEqual(missing['status'], 'REJECTED')
        self.assertEqual(missing['code'], 'L0_ARGUMENT_MISSING')
        extra = audit.call('find_symbol', {'symbol': 'helper', 'api_key': 'x'})
        self.assertEqual(extra['status'], 'REJECTED')
        self.assertEqual(extra['code'], 'L0_ARGUMENT_UNKNOWN')
        wrong = audit.call('find_symbol', {'symbol': 123})
        self.assertEqual(wrong['status'], 'REJECTED')
        self.assertEqual(wrong['code'], 'L0_ARGUMENT_TYPE')
        bad_kind = audit.call('find_symbol', {'symbol': 'helper', 'kind': 'bogus'})
        self.assertEqual(bad_kind['status'], 'REJECTED')
        self.assertEqual(bad_kind['code'], 'L0_ARGUMENT_INVALID')
        self.assertEqual(audit.call('find_symbol', ['not', 'object'])['code'],
                         'L0_ARGUMENT_INVALID')

    def test_region_and_existing_schema_limits_not_loosened(self):
        limits = resolve_limits()
        audit = rba.L0BoundaryAudit(SAMPLE_REPO, limits=limits)
        schemas = _l0_tool_argument_schemas(limits)
        self.assertEqual(set(schemas), set(L0_TOOL_NAMES))
        self.assertIn('additionalProperties', schemas['find_symbol'])
        self.assertFalse(schemas['find_symbol']['additionalProperties'])
        too_wide = audit.call('read_region', {
            'path': 'pkg/a.py', 'start_line': 1,
            'end_line': limits['max_tool_region_lines'] + 1})
        self.assertEqual(too_wide['status'], 'REJECTED')
        self.assertEqual(too_wide['code'], 'L0_REGION_TOO_LARGE')
        reversed_range = audit.call('read_region',
                                    {'path': 'pkg/a.py', 'start_line': 3, 'end_line': 2})
        self.assertEqual(reversed_range['status'], 'REJECTED')
        self.assertEqual(reversed_range['code'], 'L0_REGION_INVALID')
        too_many = audit.call('repo_overview', {'max_files': limits['max_scan_files'] + 1})
        self.assertEqual(too_many['status'], 'REJECTED')
        self.assertEqual(too_many['code'], 'L0_ARGUMENT_INVALID')

    def test_ask_user_and_tool_surface_unchanged(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        self.assertEqual(audit.tool_names(), L0_TOOL_NAMES)
        self.assertEqual(L0_TOOL_NAMES, ('repo_overview', 'find_symbol', 'read_region',
                                         'find_references', 'ask_user'))
        asked = audit.call('ask_user', {'question': 'Which?', 'options': ['A', 'B']})
        self.assertEqual(asked['status'], 'OK')
        self.assertEqual(asked['data']['status'], 'AWAITING_USER')
        self.assertTrue(asked['read_only'])
        self.assertFalse(asked['training_eligible'])


class L1ReferenceBackfillTests(unittest.TestCase):
    def test_runtime_allocates_l1_refs_with_provenance(self):
        projection = l2_projection(l1=l1_message())
        allocation = rba.allocate_l1_short_refs(projection)
        registry = allocation['registry']
        self.assertEqual(registry['goal_ref']['status'], 'ALLOCATED')
        self.assertEqual(registry['goal_ref']['ref'], 'L1:goal')
        self.assertEqual(registry['goal_ref']['allocator'], 'runtime')
        self.assertEqual(registry['goal_ref']['projection_field'], '$.upstream.message.goal')
        self.assertIn('projection_upstream_l1_goal', registry['goal_ref']['basis'])
        self.assertEqual(registry['contract_ref']['ref'], 'L1:contract')
        self.assertEqual(registry['contract_ref']['allocator'], 'runtime')
        self.assertFalse(allocation['training_eligible'])
        self.assertFalse(any(training_flags(allocation)))
        for record in allocation['records']:
            self.assertEqual(rba.verify_audit_record(record), record)
            self.assertFalse(record['training_eligible'])

    def test_missing_refs_backfilled_with_audit_records_and_supervision_exclusion(self):
        projection = l2_projection(l1=l1_message())
        plan = l2_plan()
        del plan['goal_ref']
        del plan['contract_ref']
        before = copy.deepcopy(plan)
        result = rba.audit_l1_reference_backfill('L2', plan, projection)
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(plan, before)
        self.assertEqual(result['value']['goal_ref'], 'L1:goal')
        self.assertEqual(result['value']['contract_ref'], 'L1:contract')
        self.assertEqual(result['auto_filled_fields'], ['contract_ref', 'goal_ref'])
        backfilled = {row['field']: row for row in result['records']
                      if row['decision'] == 'BACKFILLED'}
        self.assertEqual(set(backfilled), {'goal_ref', 'contract_ref'})
        for field, record in backfilled.items():
            self.assertTrue(record['auto_filled'])
            self.assertEqual(record['value'], 'L1:' + field[:-4])
            self.assertIn('allocator=runtime', record['basis'])
            self.assertIn('projection_field=', record['basis'])
            self.assertEqual(record['role'], 'L2')
            self.assertEqual(record['input_digest'], digest(before))
            self.assertEqual(rba.verify_audit_record(record), record)
        self.assertEqual(result['supervision_excluded_fields'],
                         ['goal_ref', 'contract_ref', 'contract.inputs'])
        self.assertEqual(result['supervision']['excluded_auto_filled'],
                         ['contract_ref', 'goal_ref'])
        self.assertEqual(result['supervision']['counted_as_supervision'], [])
        self.assertFalse(result['training_eligible'])
        self.assertFalse(any(training_flags(result)))
        self.assertEqual(result['records_digest'], digest(result['records']))

    def test_explicit_correct_refs_preserved_without_auto_filled(self):
        projection = l2_projection(l1=l1_message())
        plan = l2_plan()
        before = copy.deepcopy(plan)
        result = rba.audit_l1_reference_backfill('L2', plan, projection)
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['value'], before)
        self.assertEqual(result['auto_filled_fields'], [])
        preserved = [row for row in result['records'] if row['decision'] == 'PRESERVED']
        self.assertEqual({row['field'] for row in preserved}, {'goal_ref', 'contract_ref'})
        self.assertTrue(all(not row['auto_filled'] for row in preserved))
        self.assertFalse(any(row['auto_filled'] for row in result['records']))
        self.assertEqual(result['supervision']['counted_as_supervision'], [])

    def test_explicit_wrong_goal_ref_rejected_and_not_rewritten(self):
        projection = l2_projection(l1=l1_message())
        for bad, code in (('root', 'L1_REF_INVALID'),
                          ('L1:other', 'L1_REF_MISMATCH'), (7, 'L1_REF_INVALID')):
            with self.subTest(goal_ref=bad):
                plan = l2_plan(goal_ref=bad)
                result = rba.audit_l1_reference_backfill('L2', plan, projection)
                self.assertEqual(result['status'], 'REJECTED')
                self.assertEqual(result['code'], code)
                self.assertEqual(result['value']['goal_ref'], bad)
                self.assertFalse(any(row['decision'] == 'BACKFILLED'
                                     for row in result['records']))
                self.assertFalse(any(row['auto_filled'] for row in result['records']))

    def test_ambiguous_and_unavailable_backfill_rejected(self):
        projection = l2_projection(l1=l1_message())
        ambiguous = copy.deepcopy(projection)
        ambiguous['ref_candidates'] = {'goal_ref': ['L1:goal', 'L1:other']}
        plan = l2_plan()
        del plan['goal_ref']
        result = rba.audit_l1_reference_backfill('L2', plan, ambiguous)
        self.assertEqual(result['status'], 'REJECTED')
        self.assertEqual(result['code'], 'L1_REF_BACKFILL_AMBIGUOUS')
        self.assertNotIn('goal_ref', result['value'])
        self.assertFalse(any(row['auto_filled'] for row in result['records']))
        for explicit, code in (('L1:goal', 'L1_REF_BACKFILL_AMBIGUOUS'),
                               ('L1:third', 'L1_REF_UNKNOWN')):
            explicit_result = rba.audit_l1_reference_backfill(
                'L2', l2_plan(goal_ref=explicit), ambiguous)
            self.assertEqual(explicit_result['status'], 'REJECTED')
            self.assertEqual(explicit_result['code'], code)
        unavailable = l2_plan()
        del unavailable['goal_ref']
        del unavailable['contract_ref']
        missing = rba.audit_l1_reference_backfill('L2', unavailable, {})
        self.assertEqual(missing['status'], 'REJECTED')
        self.assertEqual(missing['code'], 'L1_REF_BACKFILL_UNAVAILABLE')

    def test_optional_contract_ref_absent_and_invalid_requests(self):
        plan = l2_plan()
        del plan['contract_ref']
        result = rba.audit_l1_reference_backfill('L2', plan, {'goal_ref': 'L1:goal'},
                                                 validate=False)
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['auto_filled_fields'], [])
        self.assertNotIn('contract_ref', result['value'])
        absent = [row for row in result['records'] if row['field'] == 'contract_ref'
                  and row['decision'] == 'ABSENT']
        self.assertEqual(len(absent), 1)
        self.assertEqual(rba.audit_l1_reference_backfill('L9', {}, {})['code'],
                         'L1_ROLE_UNSUPPORTED')
        self.assertEqual(rba.audit_l1_reference_backfill('L2', ['bad'], {})['code'],
                         'L1_OUTPUT_INVALID')


class L1SignatureProvenanceTests(unittest.TestCase):
    def test_engineering_signature_recorded_and_allows_inputs_backfill(self):
        l1 = l1_message()
        l1['contract'].pop('inputs')
        signature = {'text': 'items: list[int], target: int', 'source': 'engineering_signature'}
        result = rba.audit_l1_reference_backfill('L1', l1, {}, signature=signature)
        self.assertEqual(result['status'], 'OK')
        self.assertEqual(result['auto_filled_fields'], ['contract.inputs'])
        self.assertEqual(result['value']['contract']['inputs'],
                         [{'name': 'items', 'type': {'unknown': True}},
                          {'name': 'target', 'type': {'unknown': True}}])
        self.assertNotIn('inputs', l1['contract'])
        self.assertEqual(result['signature']['parameters'], ['items', 'target'])
        self.assertEqual(result['signature']['parameter_source'], 'engineering_signature')
        self.assertTrue(result['signature']['engineering'])
        record = next(row for row in result['records']
                      if row['field'] == 'contract.inputs')
        self.assertEqual(record['decision'], 'BACKFILLED')
        self.assertTrue(record['auto_filled'])
        self.assertIn('engineering_signature', record['basis'])
        self.assertFalse(record['training_eligible'])
        self.assertEqual(result['supervision']['excluded_auto_filled'], ['contract.inputs'])
        self.assertEqual(result['supervision']['counted_as_supervision'], [])
        self.assertFalse(any(training_flags(result)))

    def test_simulated_python_def_cannot_backfill_inputs(self):
        l1 = l1_message()
        l1['contract'].pop('inputs')
        signature = {'text': 'int items, int target', 'source': 'simulated_python_def'}
        result = rba.audit_l1_reference_backfill('L1', l1, {}, signature=signature)
        self.assertEqual(result['status'], 'REJECTED')
        self.assertEqual(result['code'], 'L1_SIGNATURE_NOT_ENGINEERING')
        self.assertEqual(result['auto_filled_fields'], [])
        self.assertNotIn('inputs', result['value']['contract'])
        self.assertEqual(result['signature']['parameters'], ['int items', 'int target'])
        self.assertEqual(result['signature']['parameter_source'], 'simulated_python_def')
        self.assertFalse(result['signature']['engineering'])
        self.assertTrue(result['signature']['simulated'])
        self.assertTrue(any(row['code'] == 'L1_SIGNATURE_NOT_ENGINEERING'
                            for row in result['records']))

    def test_string_signature_never_claimed_as_engineering(self):
        simulated = rba.signature_provenance('def _probe(a, b):\n    pass')
        self.assertEqual(simulated['parameter_source'], 'simulated_python_def')
        self.assertFalse(simulated['engineering'])
        unknown = rba.signature_provenance('a: int, b: str')
        self.assertEqual(unknown['parameters'], ['a', 'b'])
        self.assertEqual(unknown['parameter_source'], 'unknown_signature')
        self.assertFalse(unknown['engineering'])
        l1 = l1_message()
        l1['contract'].pop('inputs')
        result = rba.audit_l1_reference_backfill('L1', l1, {}, signature='a: int, b: str')
        self.assertEqual(result['status'], 'REJECTED')
        self.assertEqual(result['code'], 'L1_SIGNATURE_NOT_ENGINEERING')
        self.assertNotIn('inputs', result['value']['contract'])

    def test_missing_engineering_signature_rejects_backfill(self):
        l1 = l1_message()
        l1['contract'].pop('inputs')
        missing = rba.audit_l1_reference_backfill('L1', l1, {})
        self.assertEqual(missing['status'], 'REJECTED')
        self.assertEqual(missing['code'], 'L1_SIGNATURE_UNAVAILABLE')
        self.assertEqual(missing['signature']['parameter_source'], 'missing')
        self.assertNotIn('inputs', missing['value']['contract'])
        conflict = rba.audit_l1_reference_backfill(
            'L1', l1_message(),
            {'signature': {'text': 'a: int', 'source': 'simulated_python_def'}},
            signature={'text': 'a: int', 'source': 'engineering_signature'})
        self.assertEqual(conflict['status'], 'REJECTED')
        self.assertEqual(conflict['code'], 'L1_SIGNATURE_CONFLICT')

    def test_explicit_refs_in_l1_wire_rejected_without_strip(self):
        target = {'goal_ref': 'L1:goal'}
        ok_result = rba.audit_l1_reference_backfill('L1', l1_message(), target)
        self.assertEqual(ok_result['status'], 'OK')
        self.assertEqual(ok_result['auto_filled_fields'], [])
        wrong = rba.audit_l1_reference_backfill(
            'L1', dict(l1_message(), goal_ref='root'), target)
        self.assertEqual(wrong['status'], 'REJECTED')
        self.assertEqual(wrong['code'], 'L1_REF_INVALID')
        self.assertEqual(wrong['value']['goal_ref'], 'root')
        mismatch = rba.audit_l1_reference_backfill(
            'L1', dict(l1_message(), goal_ref='L1:other'), target)
        self.assertEqual(mismatch['status'], 'REJECTED')
        self.assertEqual(mismatch['code'], 'L1_REF_MISMATCH')
        correct = rba.audit_l1_reference_backfill(
            'L1', dict(l1_message(), goal_ref='L1:goal'), target)
        self.assertEqual(correct['status'], 'REJECTED')
        self.assertEqual(correct['code'], 'L1_REF_WIRE_UNSUPPORTED')
        self.assertEqual(correct['value']['goal_ref'], 'L1:goal')

    def test_existing_l1_fill_defaults_is_noop(self):
        l1 = l1_message()
        filled, fills = layered.fill_role_context_defaults('L1', l1, {'goal_ref': 'L1:goal'})
        self.assertEqual(fills, [])
        self.assertEqual(filled, l1)


class AuditIntegrityAndEvidenceTests(unittest.TestCase):
    def test_audit_record_required_fields_and_tamper_rejection(self):
        result = rba.audit_l1_reference_backfill(
            'L2', l2_plan(goal_ref='L1:goal'), l2_projection(l1=l1_message()))
        self.assertEqual(result['status'], 'OK')
        record = next(row for row in result['records'] if row['decision'] == 'PRESERVED')
        for key in ('role', 'field', 'decision', 'code', 'basis', 'value',
                    'auto_filled', 'input_digest', 'value_digest',
                    'training_eligible', 'record_digest'):
            self.assertIn(key, record)
        self.assertEqual(rba.verify_audit_record(record), record)
        for key, replacement in (('decision', 'BACKFILLED'), ('value', 'L1:other'),
                                 ('auto_filled', True), ('input_digest', '0' * 64),
                                 ('record_digest', '0' * 64)):
            tampered = copy.deepcopy(record)
            tampered[key] = replacement
            with self.assertRaises(rba.RoleBoundaryError) as caught:
                rba.verify_audit_record(tampered)
            self.assertEqual(caught.exception.code, 'AUDIT_RECORD_TAMPERED')
        tampered_training = copy.deepcopy(record)
        tampered_training['training_eligible'] = True
        with self.assertRaises(rba.RoleBoundaryError) as caught:
            rba.verify_audit_record(tampered_training)
        self.assertEqual(caught.exception.code, 'AUDIT_RECORD_INVALID')
        with self.assertRaises(rba.RoleBoundaryError) as caught:
            rba.RoleAuditRecord(role='L2', field='goal_ref', decision='BACKFILLED',
                                basis='x', training_eligible=True)
        self.assertEqual(caught.exception.code, 'AUDIT_TRAINING_FLAG')
        missing = dict(record)
        del missing['basis']
        with self.assertRaises(rba.RoleBoundaryError) as caught:
            rba.verify_audit_record(missing)
        self.assertEqual(caught.exception.code, 'AUDIT_RECORD_INVALID')

    def test_training_eligible_false_everywhere(self):
        audit = rba.L0BoundaryAudit(SAMPLE_REPO, diagnostics=[
            {'severity': 'warning', 'code': 'W1', 'target': 'pkg/a.py',
             'message': 'token=x'}])
        l0_results = [
            audit.call('repo_overview', {}),
            audit.call('find_symbol', {'symbol': 'pkg.a::helper'}),
            audit.call('find_symbol', {'symbol': 'helper'}),
            audit.call('read_region', {'path': '.env', 'start_line': 1, 'end_line': 1}),
            audit.call('find_references', {'symbol': 'solo'}),
            audit.query_diagnostics(),
            rba.L0BoundaryAudit(None).call('find_symbol', {'symbol': 'x'}),
        ]
        for result in l0_results:
            self.assertIs(result['training_eligible'], False)
            self.assertFalse(any(training_flags(result)))
        projection = l2_projection(l1=l1_message())
        l1_result = rba.audit_l1_reference_backfill('L2', l2_plan(), projection)
        allocation = rba.allocate_l1_short_refs(projection)
        for payload in (l1_result, allocation):
            self.assertIs(payload['training_eligible'], False)
            self.assertFalse(any(training_flags(payload)))
        self.assertEqual(l1_result['kind'], 'l1_reference_audit_result')
        self.assertEqual(l1_result['records_digest'], digest(l1_result['records']))

    def test_existing_raw_l0_and_l1_gaps_are_documented_not_hidden(self):
        raw = L0ReadOnlyTools(SAMPLE_REPO)
        raw_found = raw.call('find_symbol', {'symbol': 'helper', 'kind': 'function'})['data']
        self.assertTrue(any(row['path'] == 'hidden_tests/test_hidden_helper.py'
                            for row in raw_found['matches']))
        self.assertEqual(raw_found['total'], 3)
        self.assertFalse(hasattr(raw, 'query_diagnostics'))
        self.assertEqual(L0_TOOL_NAMES, ('repo_overview', 'find_symbol', 'read_region',
                                         'find_references', 'ask_user'))
        empty_raw = L0ReadOnlyTools(None).call('find_symbol', {'symbol': 'helper'})
        self.assertEqual(empty_raw['data']['total'], 0)
        empty_audit = rba.L0BoundaryAudit(None).call('find_symbol', {'symbol': 'helper'})
        self.assertEqual(empty_audit['status'], 'UNKNOWN')
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        audited = audit.call('find_symbol', {'symbol': 'helper'})
        self.assertEqual(audited['status'], 'AMBIGUOUS')
        self.assertNotIn('hidden_tests', str(audited))
        with self.assertRaises(ValueError):
            layered.validate_role_output('L1', dict(l1_message(), goal_ref='root'))

    def test_audit_does_not_mutate_inputs_or_harness_snapshot(self):
        repo_before = copy.deepcopy(SAMPLE_REPO)
        projection = l2_projection(l1=l1_message())
        projection_before = copy.deepcopy(projection)
        plan = l2_plan()
        del plan['goal_ref']
        plan_before = copy.deepcopy(plan)
        rba.audit_l1_reference_backfill('L2', plan, projection)
        self.assertEqual(projection, projection_before)
        self.assertEqual(plan, plan_before)
        audit = rba.L0BoundaryAudit(SAMPLE_REPO)
        digest_before = audit.snapshot_digest
        audit.call('read_region', {'path': 'pkg/a.py', 'start_line': 1, 'end_line': 2})
        audit.call('find_symbol', {'symbol': 'pkg.a::helper'})
        audit.call('find_references', {'symbol': 'solo'})
        self.assertEqual(audit.snapshot_digest, digest_before)
        self.assertEqual(SAMPLE_REPO, repo_before)


if __name__ == '__main__':
    unittest.main()
