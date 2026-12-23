"""Read-only synthetic language mapping for the six offline protocol probes."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from data_factory.language_view import LanguageView

_CASES = {row['id']: row for row in json.loads(Path(__file__).with_name('cases.json').read_text())['cases']}
_DOMAINS = {
    'I32': ('i32', ['checked_integer']),
    'SeqI32': ('Vec<i32>', ['ordered', 'mutable']),
    'Count': ('usize', ['bounded']),
    'Outcome': ('Result', ['tagged_error']),
    'NestedOptionalI32': ('Option<Option<i32>>', ['nested_optional']),
    'Slot': ('Slot', ['tagged_missing']),
    'IteratorI32': ('Iterator<Item=i32>', ['single_pass']),
    'OptionalI32': ('Option<i32>', ['optional']),
    'Bytes': ('[u8]', ['utf8_bytes']),
    'BytesOutcome': ('Result<&[u8],TextError>', ['tagged_error', 'borrowed']),
    'Request': ('Request', ['synthetic']),
    'Session': ('Session', ['resource', 'borrowed_until_finish']),
    'Bool': ('bool', ['boolean_guard']),
}
_SESSION_SIGNATURES = {
    'open': (['Request'], 'Session', ['a']),
    'ready': (['Session'], 'Bool', []),
    'seed': (['Session'], 'Outcome', []),
    'write': (['Session'], 'Outcome', ['w']),
    'ok': (['Outcome'], 'Bool', []),
    'publish': (['Session', 'Outcome'], 'Outcome', ['p']),
    'finish': (['Session', 'Outcome'], 'Outcome', ['r']),
}


def resolve_signature(key: str, scope: dict) -> dict:
    """Resolve only reviewed synthetic §11.1 positions; never bind code."""
    if scope.get('case_id') != 'session' or scope.get('profile') != 'rustProbe':
        raise ValueError('unreviewed scope')
    if key not in _SESSION_SIGNATURES:
        raise ValueError('unreviewed signature')
    inputs, result, effects = _SESSION_SIGNATURES[key]
    if scope.get('signatures', {}).get(key) != {
            'inputs': inputs, 'result': result, 'effects': effects}:
        raise ValueError('signature differs from reviewed fixture')
    return {'key': key, 'inputs': list(inputs), 'result': result,
            'effects': list(effects), 'language': 'rust',
            'training_eligible': False}


class RustProbeView(LanguageView):
    """Only the reviewed signatures and traits are local; no body or binding."""

    def describe(self, type_ref: str, scope: dict) -> dict:
        if scope.get('profile') != 'rustProbe' or type_ref not in _DOMAINS:
            return {'domain': 'rustProbe:unknown', 'match': 'dynamic',
                    'nullable': False, 'traits': []}
        domain, traits = _DOMAINS[type_ref]
        return {'domain': 'rustProbe:2021:' + domain, 'match': 'exact',
                'nullable': type_ref in {'NestedOptionalI32', 'OptionalI32'},
                'traits': list(traits)}

    def supports(self, step: dict, scope: dict) -> str:
        case_id = scope.get('case_id')
        if case_id == 'session' and scope.get('profile') == 'rustProbe':
            key = step.get('use')
            if key in _SESSION_SIGNATURES:
                try:
                    signature = resolve_signature(key, scope)
                except ValueError:
                    return 'unknown'
                if (len(step.get('in', [])) == len(signature['inputs'])
                        and [scope.get('symbols', {}).get(ref) for ref in step.get('in', [])]
                        == signature['inputs']
                        and step.get('effects', []) == signature['effects']
                        and step.get('checks')):
                    return 'local'
            return 'unknown'
        case = _CASES.get(case_id)
        if (case is None or scope.get('profile') != 'rustProbe'
                or scope.get('signature') != case['signature']['rust']
                or step.get('do') != case['do']
                or step.get('in') != list(case['inputs'])
                or step.get('checks') != case['ensures'] + case['effects']):
            return 'unknown'
        if any(self.describe(ref, scope)['match'] != 'exact'
               for ref in [*case['inputs'].values(), case['result']]):
            return 'unknown'
        return 'local'

    def to_body(self, plan: dict, approved: dict) -> None:
        return None


def materialize(case: dict, language: str) -> tuple[dict, dict, dict]:
    if case.get('id') not in _CASES or case != _CASES[case['id']]:
        raise ValueError('unreviewed case')
    if language not in {'python', 'rust'}:
        raise ValueError('unsupported language')
    scope_id, profile = (('projectPy', 'py312r3') if language == 'python'
                         else ('projectRs', 'rustProbe'))
    bcs = {key: copy.deepcopy(case[key]) for key in
           ('goal', 'inputs', 'result', 'terms', 'requires', 'ensures', 'effects')}
    bcs.update(facts={}, scope=scope_id, profile=profile)
    step = {'in': list(case['inputs']), 'out': case['out'], 'do': case['do'],
            'rules': list(case['requires']), 'checks': case['ensures'] + case['effects'],
            'effects': list(case['effects'])}
    plan = {'kind': 'l2_behavior_plan_v2', 'steps': [step], 'return': case['out']}
    scope = {'scope': scope_id, 'profile': profile, 'case_id': case['id'],
             'signature': case['signature'][language],
             'types': {key: {'domain': ('rustProbe:2021:' + value[0]) if language == 'rust'
                            else ('python-3.12:r3:' + key), 'traits': value[1]}
                       for key, value in _DOMAINS.items()},
             'terms': copy.deepcopy(case['terms']),
             'purpose': 'cross_language_probe', 'training_eligible': False}
    return bcs, plan, scope


def observe(case_id: str, receipt: dict) -> dict:
    if case_id not in _CASES or not isinstance(receipt, dict):
        raise ValueError('unknown case or receipt')
    fields = ('outcome', 'payload', 'error_index', 'post_state',
              'pull_count', 'remaining')
    return {key: copy.deepcopy(receipt[key]) for key in fields if key in receipt}


def check_path(plan: dict, case: dict, path: str) -> list[str]:
    """Compare §11.1 enumerated call effects with an independent event table."""
    if case.get('id') != 'session' or path not in case.get('events', {}):
        raise ValueError('unreviewed structure path')
    ready = path != 'open_fail'
    committed = path in {'publish_fail', 'success'}
    events = []
    for step in plan['steps']:
        key = step.get('use')
        guard = step.get('when')
        active = (guard is None or guard == 'b' and ready
                  or guard == 'c' and committed)
        if not active:
            continue
        if key in {'open', 'write', 'publish'}:
            events.append(key)
        if key == 'finish' and ready:
            events.append('release')
    expected = case['events'][path]
    return [] if events == expected else [f'events:{events!r}!={expected!r}']
