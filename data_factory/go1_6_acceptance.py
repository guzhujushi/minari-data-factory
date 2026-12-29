"""Offline GO1–GO6 acceptance fixtures from the Go table in proposal §8."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory

from data_factory import lightweight as lw
from data_factory.l3_plan_handoff import build_view_handoff


PROPOSAL_PATH = 'docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md'
PASS = 'pass'
FAIL = 'fail'
PENDING = 'pending'
TRAINING_ELIGIBLE = False
_TARGETS = ('accept_alpha', 'accept_beta')
_TAG_CLAUSE = '按构建目标使用 Go 标签 '


@dataclass(frozen=True)
class Evidence:
    kind: str
    name: str
    statement: str


@dataclass(frozen=True)
class Clause:
    name: str
    group: str
    text: str


@dataclass(frozen=True)
class CaseSpec:
    case_id: str
    title: str
    inputs: tuple[str, ...]
    expected: dict
    variants: tuple[str, ...]
    evidence: Evidence
    obligations: tuple[Clause, ...]


CASES = {
    'GO1': CaseSpec(
        'GO1', 'map 查找', ('mapping', 'key'),
        {'missing': [0, False], 'stored_zero': [0, True]},
        ('zero_means_missing',),
        Evidence('R', 'two-return-contract', '缺键返回零值和 false，已存零返回零值和 true'),
        (Clause('returnOrder', 'ensures', '两个返回值按数值、存在标记的顺序交接'),),
    ),
    'GO2': CaseSpec(
        'GO2', 'slice 写回', ('slice', 'target'),
        {'tight': {'length': 2, 'returned': [1, 3], 'alias_prefix': [1, 3], 'alias_length': 4},
         'spare': {'length': 2, 'returned': [1, 3], 'alias_prefix': [1, 3], 'alias_length': 4}},
        ('new_slice', 'local_truncate'),
        Evidence('F', 'slice-signature', '签名为 func([]int, int) []int'),
        (Clause('returnLength', 'ensures', '返回删除后的短片，长度为保留元素数'),
         Clause('sharedPrefix', 'effects', '把保留元素写入原底层数组，第二别名可见相同前缀')),
    ),
    'GO3': CaseSpec(
        'GO3', 'typed nil', ('err',),
        {'interface_is_nil': False, 'dynamic_type': '*main.E'},
        ('reflect_nil',),
        Evidence('F', 'interface-definition', 'error 接口要求 Error() string，*E 实现该方法'),
        (Clause('dynamicType', 'ensures', '接口持有 nil 的 *E，动态类型仍为 *E，普通接口比较为非 nil'),),
    ),
    'GO4': CaseSpec(
        'GO4', 'defer 与首错', ('values', 'writer'),
        {'written': [1], 'error_index': 1, 'close_count': 1},
        ('write_before_check', 'omit_close'),
        Evidence('R', 'cleanup-responsibility', '写入过程负责关闭 writer 一次'),
        (Clause('firstError', 'ensures', '在首个负值处返回其索引'),
         Clause('writtenPrefix', 'effects', '只保留首错前已成功写入的前缀'),
         Clause('closeOnce', 'effects', '退出时关闭一次，包括首错退出')),
    ),
    'GO5': CaseSpec(
        'GO5', '确定顺序', ('mapping',),
        {'bac': ['a', 'b', 'c'], 'cba': ['a', 'b', 'c'], 'acb': ['a', 'b', 'c']},
        ('reverse_order',),
        Evidence('R', 'sort-requirement', '键必须按字典升序输出'),
        (Clause('mapOrder', 'ensures', '每种插入顺序都按升序返回键，map 直接遍历无法保证排序'),),
    ),
    'GO6': CaseSpec(
        'GO6', '构建标签续写', ('target',),
        {'baseline': 'alpha', 'alternate_target': 'beta'},
        ('hardcode_other_target',),
        Evidence('F', 'build-tags', '同包两套实现由构建标签选择，结果分歧'),
        (Clause('targetSelection', 'requires', 'L0 查回构建目标后交由 L1 恢复'),
         Clause('activeImplementation', 'ensures', 'L3 使用明确标签选中的同包实现')),
    ),
}
CASE_ORDER = tuple(CASES)


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    status: str
    removed_evidence: tuple[str, ...]
    handoff_obligations: tuple[str, ...]
    positive_violations: tuple[tuple[str, tuple[str, ...]], ...] = ()
    variant_violations: tuple[tuple[str, tuple[str, ...]], ...] = ()
    handoff: dict | None = None
    training_eligible: bool = TRAINING_ELIGIBLE


def case_spec(case_id: str) -> CaseSpec:
    return CASES[case_id]


def assess(case_id: str, observation: dict) -> tuple[str, ...]:
    """Compare actual observations to the independent fixed oracle."""
    return tuple(
        name for name, expected in case_spec(case_id).expected.items()
        if name not in observation or (
            json.dumps(observation[name], sort_keys=True) != json.dumps(expected, sort_keys=True)
        )
    )


def _project_l1(spec: CaseSpec, tags: tuple[str, ...]) -> dict:
    clauses = (Clause('sourceEvidence', 'requires', spec.evidence.statement), *spec.obligations)
    if spec.case_id == 'GO6':
        clauses += (Clause('baselineTag', 'requires', _TAG_CLAUSE + tags[0]),
                    Clause('alternateTag', 'requires', _TAG_CLAUSE + tags[1]))
    return {
        'goal': spec.title, 'inputs': dict.fromkeys(spec.inputs, 'Value'), 'result': 'Value',
        'terms': {clause.name: clause.text for clause in clauses},
        **{group: [clause.name for clause in clauses if clause.group == group]
           for group in ('requires', 'ensures', 'effects')},
        'facts': {}, 'scope': 'goAcceptance', 'profile': 'goAcceptance',
    }


def _plan_l2(spec: CaseSpec, bcs: dict) -> dict:
    inputs = list(bcs['inputs'])
    steps = []
    if spec.case_id == 'GO1':
        steps = [
            {'in': inputs, 'do': '读取 map 数值', 'out': 'value', 'checks': bcs['requires']},
            {'in': inputs, 'do': '读取 map 存在标记', 'out': 'present', 'checks': bcs['requires']},
        ]
        inputs = ['value', 'present']
    steps.append({
        'in': inputs, 'do': spec.title, 'out': 'result',
        'rules': bcs['requires'], 'checks': bcs['ensures'], 'effects': bcs['effects'],
    })
    return {'kind': lw.PLAN_KIND, 'steps': steps, 'return': 'result'}


_GO_BEHAVIOR = r'''
package main

import (
    "encoding/json"
    "fmt"
    "os"
    "reflect"
    "sort"
)

type lookup func(map[string]int, string) (int, bool)

func lookupRef(m map[string]int, k string) (int, bool) {
    value, found := m[k]
    return value, found
}

func lookupAlt(m map[string]int, k string) (int, bool) {
    if value, found := m[k]; found {
        return value, true
    }
    return 0, false
}

func lookupZero(m map[string]int, k string) (int, bool) {
    value := m[k]
    return value, value != 0
}

func probeLookup(candidate lookup) any {
    missing, missingOK := candidate(map[string]int{"other": 0}, "k")
    zero, zeroOK := candidate(map[string]int{"k": 0}, "k")
    return map[string]any{"missing": []any{missing, missingOK}, "stored_zero": []any{zero, zeroOK}}
}

type remove func([]int, int) []int

func removeRef(values []int, target int) []int {
    out := values[:0]
    for _, value := range values {
        if value != target {
            out = append(out, value)
        }
    }
    return out
}

func removeAlt(values []int, target int) []int {
    next := 0
    for _, value := range values {
        if value != target {
            values[next] = value
            next++
        }
    }
    return values[:next]
}

func removeCopy(values []int, target int) []int {
    return removeRef(append([]int(nil), values...), target)
}

func removeTruncate(values []int, target int) []int {
    size := len(values)
    for _, value := range values {
        if value == target {
            size--
        }
    }
    return values[:size]
}

func probeSlice(candidate remove) any {
    observe := func(capacity int) any {
        values := make([]int, 4, capacity)
        copy(values, []int{2, 1, 2, 3})
        alias := values[:]
        out := candidate(values, 2)
        return map[string]any{
            "length": len(out), "returned": out, "alias_prefix": alias[:2], "alias_length": len(alias),
        }
    }
    return map[string]any{"tight": observe(4), "spare": observe(8)}
}

type E struct{}

func (*E) Error() string { return "E" }

func nilRef(err error) bool { return err == nil }

func nilAlt(err error) bool {
    switch err {
    case nil:
        return true
    default:
        return false
    }
}

func nilReflect(err error) bool {
    if err == nil {
        return true
    }
    return reflect.ValueOf(err).IsNil()
}

func probeNil(candidate func(error) bool) any {
    var err error = (*E)(nil)
    return map[string]any{"interface_is_nil": candidate(err), "dynamic_type": fmt.Sprintf("%T", err)}
}

type recorder struct {
    values []int
    closes int
}

func (r *recorder) write(value int) { r.values = append(r.values, value) }
func (r *recorder) close() { r.closes++ }

type write func([]int, *recorder) int

func writeRef(values []int, r *recorder) int {
    defer r.close()
    return writeWithoutClose(values, r)
}

func writeAlt(values []int, r *recorder) int {
    defer func() { r.close() }()
    for index := 0; index < len(values); index++ {
        value := values[index]
        if value < 0 {
            return index
        }
        r.write(value)
    }
    return -1
}

func writeBeforeCheck(values []int, r *recorder) int {
    defer r.close()
    for index, value := range values {
        r.write(value)
        if value < 0 {
            return index
        }
    }
    return -1
}

func writeWithoutClose(values []int, r *recorder) int {
    for index, value := range values {
        if value < 0 {
            return index
        }
        r.write(value)
    }
    return -1
}

func probeWrite(candidate write) any {
    r := &recorder{values: []int{}}
    index := candidate([]int{1, -1, 2}, r)
    return map[string]any{"written": r.values, "error_index": index, "close_count": r.closes}
}

type keyOrder func(map[string]int) []string

func rangeKeys(m map[string]int) []string {
    keys := make([]string, 0, len(m))
    for key := range m {
        keys = append(keys, key)
    }
    return keys
}

func orderRef(m map[string]int) []string {
    keys := rangeKeys(m)
    sort.Strings(keys)
    return keys
}

func orderAlt(m map[string]int) []string {
    keys := make([]string, 0, len(m))
    for key := range m {
        at := sort.SearchStrings(keys, key)
        keys = append(keys, "")
        copy(keys[at+1:], keys[at:])
        keys[at] = key
    }
    return keys
}

func orderReverse(m map[string]int) []string {
    keys := rangeKeys(m)
    sort.Sort(sort.Reverse(sort.StringSlice(keys)))
    return keys
}

func probeOrder(candidate keyOrder) any {
    observations := make(map[string][]string)
    for _, insertion := range []string{"bac", "cba", "acb"} {
        m := make(map[string]int)
        for index, key := range insertion {
            m[string(key)] = index
        }
        observations[insertion] = candidate(m)
    }
    return observations
}

func main() {
    candidates := map[string]func() any{
        "GO1/reference": func() any { return probeLookup(lookupRef) },
        "GO1/alternative": func() any { return probeLookup(lookupAlt) },
        "GO1/zero_means_missing": func() any { return probeLookup(lookupZero) },
        "GO2/reference": func() any { return probeSlice(removeRef) },
        "GO2/alternative": func() any { return probeSlice(removeAlt) },
        "GO2/new_slice": func() any { return probeSlice(removeCopy) },
        "GO2/local_truncate": func() any { return probeSlice(removeTruncate) },
        "GO3/reference": func() any { return probeNil(nilRef) },
        "GO3/alternative": func() any { return probeNil(nilAlt) },
        "GO3/reflect_nil": func() any { return probeNil(nilReflect) },
        "GO4/reference": func() any { return probeWrite(writeRef) },
        "GO4/alternative": func() any { return probeWrite(writeAlt) },
        "GO4/write_before_check": func() any { return probeWrite(writeBeforeCheck) },
        "GO4/omit_close": func() any { return probeWrite(writeWithoutClose) },
        "GO5/reference": func() any { return probeOrder(orderRef) },
        "GO5/alternative": func() any { return probeOrder(orderAlt) },
        "GO5/reverse_order": func() any { return probeOrder(orderReverse) },
        "GO5/direct_range": func() any { return probeOrder(rangeKeys) },
    }
    if err := json.NewEncoder(os.Stdout).Encode(candidates[os.Args[1]]()); err != nil {
        panic(err)
    }
}
'''

_GO_TAG_MAIN = r'''
package main

import (
    "encoding/json"
    "os"
)

func reference() string { return selected() }

func alternative() string {
    value := selected()
    return value
}

func hardcoded() string { return "beta" }

func main() {
    candidates := map[string]func() string{
        "reference": reference, "alternative": alternative, "hardcode_other_target": hardcoded,
    }
    if err := json.NewEncoder(os.Stdout).Encode(candidates[os.Args[1]]()); err != nil {
        panic(err)
    }
}
'''


class GoAcceptance:
    """Build and run the fixture with the local Go toolchain in a temporary workspace."""

    def __enter__(self) -> GoAcceptance:
        self._go = which('go')
        if self._go is None:
            raise RuntimeError('GO1–GO6 acceptance requires a local Go toolchain')
        self._workspace = TemporaryDirectory(prefix='go1-6-')
        self.root = Path(self._workspace.name)
        self.behavior = self.root / 'behavior'
        self.tagged = self.root / 'tagged'
        self.behavior.mkdir()
        self.tagged.mkdir()
        (self.behavior / 'main.go').write_text(_GO_BEHAVIOR, encoding='utf-8')
        (self.tagged / 'main.go').write_text(_GO_TAG_MAIN, encoding='utf-8')
        for tag, marker in zip(_TARGETS, ('alpha', 'beta'), strict=True):
            (self.tagged / (tag + '.go')).write_text(
                f'//go:build {tag}\n\npackage main\n\nfunc selected() string {{ return "{marker}" }}\n',
                encoding='utf-8',
            )
        self.target_record = self.root / 'build-target.json'
        self.target_record.write_text(json.dumps({'tags': _TARGETS}), encoding='utf-8')
        self._binaries: dict[str, Path] = {}
        self._go_env = {
            'GO111MODULE': 'off', 'GOTOOLCHAIN': 'local', 'GOENV': 'off', 'GOWORK': 'off',
            'GOPROXY': 'off', 'GOSUMDB': 'off', 'CGO_ENABLED': '0',
            'GOPATH': str(self.root / 'gopath'), 'GOCACHE': str(self.root / 'gocache'),
        }
        return self

    def __exit__(self, *_exc) -> None:
        self._workspace.cleanup()

    def recover_build_target(self) -> tuple[str, ...]:
        """L0 recovery reads the fixture's recorded build target."""
        record = json.loads(self.target_record.read_text(encoding='utf-8'))
        return self._validate_target(record['tags'])

    @staticmethod
    def _validate_target(tags) -> tuple[str, ...]:
        if not isinstance(tags, (list, tuple)) or tuple(tags) != _TARGETS:
            raise ValueError('GO6 requires the recorded baseline and alternate build tags')
        return tuple(tags)

    def _binary(self, key: str, directory: Path, flags: tuple[str, ...] = ()) -> Path:
        if key not in self._binaries:
            binary = self.root / key
            subprocess.run(
                [self._go, 'build', *flags, '-o', str(binary), '.'],
                cwd=directory, env=self._go_env, check=True, timeout=120,
            )
            self._binaries[key] = binary
        return self._binaries[key]

    def _run(self, binary: Path, key: str):
        completed = subprocess.run(
            [str(binary), key], cwd=self.root, env={}, check=True, timeout=15,
            stdout=subprocess.PIPE,
        )
        return json.loads(completed.stdout)

    def observe(self, case_id: str, key: str, handoff: dict) -> dict:
        """L3 executes the candidate with the obligations and target supplied by handoff."""
        spec = case_spec(case_id)
        allowed = ('reference', 'alternative', *spec.variants)
        if spec.case_id == 'GO5':
            allowed += ('direct_range',)
        if key not in allowed:
            raise ValueError(f'{case_id}: unknown candidate {key!r}')
        terms = handoff['terms']
        expected_terms = {item.name: item.text for item in spec.obligations}
        expected_terms['sourceEvidence'] = spec.evidence.statement
        if any(terms.get(name) != text for name, text in expected_terms.items()):
            raise ValueError(f'{case_id}: L3 handoff lost required clauses')
        if case_id == 'GO1' and handoff['steps'][-1]['in'] != ['value', 'present']:
            raise ValueError('GO1: L3 handoff changed return order')
        if case_id != 'GO6':
            return self._run(self._binary('go-behavior', self.behavior), f'{case_id}/{key}')

        tag_clauses = (terms['baselineTag'], terms['alternateTag'])
        tags = self._validate_target(tuple(text.removeprefix(_TAG_CLAUSE) for text in tag_clauses))
        return {
            probe: self._run(self._binary(tag, self.tagged, ('-tags', tag)), key)
            for probe, tag in zip(('baseline', 'alternate_target'), tags, strict=True)
        }


def check_acceptance(
    runner: GoAcceptance, case_id: str, *, removed_evidence=(), recovered_target=None,
) -> CaseResult:
    """Run L1 → L2 → build_view_handoff → L3, or report pending on missing evidence."""
    spec = case_spec(case_id)
    removed = frozenset(removed_evidence)
    if removed - {spec.evidence.name}:
        raise ValueError(f'{case_id}: unrecognized evidence removal: {sorted(removed)}')
    obligations = tuple(item.text for item in spec.obligations)
    if recovered_target is not None:
        if case_id != 'GO6' or removed != {'build-tags'}:
            raise ValueError('recovered target requires a pending GO6 build-tags fact')
        tags = runner._validate_target(recovered_target)
    elif removed:
        return CaseResult(case_id, PENDING, (spec.evidence.name,), obligations)
    elif case_id == 'GO6':
        tags = runner.recover_build_target()
    else:
        tags = ()

    bcs = _project_l1(spec, tags)
    handoff = build_view_handoff(_plan_l2(spec, bcs), bcs)
    positives = tuple(
        (key, assess(case_id, runner.observe(case_id, key, handoff)))
        for key in ('reference', 'alternative')
    )
    variants = tuple(
        (key, assess(case_id, runner.observe(case_id, key, handoff))) for key in spec.variants
    )
    status = PASS if not any(bad for _, bad in positives) and all(bad for _, bad in variants) else FAIL
    return CaseResult(case_id, status, (), obligations, positives, variants, handoff)
