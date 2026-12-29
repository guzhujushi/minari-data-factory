"""Offline P1-03d fixtures. The Java table in proposal §8 defines JA1–JA6."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from data_factory import lightweight
from data_factory.l3_plan_handoff import build_view_handoff

PROPOSAL_PATH = 'docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md'
CASE_ORDER = ('JA1', 'JA2', 'JA3', 'JA4', 'JA5', 'JA6')
PASS = 'pass'
FAIL = 'fail'
PENDING = 'pending'
TRAINING_ELIGIBLE = False
FORMAL_EXPORT_ENABLED = False


class AcceptanceError(ValueError):
    """An invalid acceptance request or an unavailable observation."""


@dataclass(frozen=True)
class Evidence:
    kind: str
    name: str
    statement: str


@dataclass(frozen=True)
class CaseSpec:
    title: str
    inputs: tuple[tuple[str, str], ...]
    evidence: Evidence
    obligations: tuple[tuple[str, str], ...]
    probe: str
    expected: Mapping[str, str]
    reference: str
    alternative: str
    variant: str
    effects: tuple[str, ...] = ()
    dependency: str = ''


@dataclass(frozen=True)
class CaseResult:
    status: str
    missing_evidence: tuple[str, str] | None
    observations: Mapping[str, Mapping[str, str]]
    violations: Mapping[str, tuple[str, ...]]
    l1_bcs: dict
    l2_plan: dict
    l3_handoff: dict
    training_eligible: bool = TRAINING_ELIGIBLE
    formal_export_enabled: bool = FORMAL_EXPORT_ENABLED


_CASES = {
    'JA1': CaseSpec(
        title='受检加法',
        inputs=(('left', 'Int32'), ('right', 'Int32')),
        evidence=Evidence('R', 'overflowPolicy', 'int 加法越界映射为 Overflow。'),
        obligations=(('overflowLabel', 'int 加法越界使用统一错误标签。'),),
        probe='''
            emit("overflow", Candidate.add(Integer.MAX_VALUE, 1));
            emit("zero", Candidate.add(-1, 1));
        ''',
        expected={'overflow': 'Overflow', 'zero': '0'},
        reference='''
            static String add(int left, int right) {
                try {
                    return Integer.toString(Math.addExact(left, right));
                } catch (ArithmeticException overflow) {
                    return "Overflow";
                }
            }
        ''',
        alternative='''
            static String add(int left, int right) {
                long sum = (long) left + right;
                if (sum < Integer.MIN_VALUE || sum > Integer.MAX_VALUE) {
                    return "Overflow";
                }
                return Long.toString(sum);
            }
        ''',
        variant='''
            static String add(int left, int right) {
                return Integer.toString(left + right);
            }
        ''',
    ),
    'JA2': CaseSpec(
        title='Map 查找',
        inputs=(('map', 'StringIntegerMap'), ('key', 'String')),
        evidence=Evidence('F', 'nullAllowed', 'HashMap 允许键显式映射到 null。'),
        obligations=(('keyPresence', '保留 containsKey 对应的键存在性，允许的值按空值政策解释。'),),
        probe='''
            HashMap<String, Integer> map = new HashMap<>();
            emit("missing", Candidate.lookup(map, "k"));
            map.put("k", null);
            emit("null", Candidate.lookup(map, "k"));
            map.put("k", 0);
            emit("zero", Candidate.lookup(map, "k"));
        ''',
        expected={'missing': 'Missing', 'null': 'Null', 'zero': 'Value:0'},
        reference='''
            static String lookup(HashMap<String, Integer> map, String key) {
                if (!map.containsKey(key)) return "Missing";
                Integer value = map.get(key);
                return value == null ? "Null" : "Value:" + value;
            }
        ''',
        alternative='''
            static String lookup(HashMap<String, Integer> map, String key) {
                for (var entry : map.entrySet()) {
                    if (entry.getKey().equals(key)) {
                        Integer value = entry.getValue();
                        return value == null ? "Null" : "Value:" + value;
                    }
                }
                return "Missing";
            }
        ''',
        variant='''
            static String lookup(HashMap<String, Integer> map, String key) {
                Integer value = map.get(key);
                return value == null ? "Missing" : "Value:" + value;
            }
        ''',
    ),
    'JA3': CaseSpec(
        title='泛型拷贝',
        inputs=(('original', 'ArrayList'),),
        evidence=Evidence('R', 'copyDepth', '容器浅复制，元素引用保持共享。'),
        obligations=(('shallowCopy', '区分浅复制与视图，按复制深度约定验证容器和元素。'),),
        probe='''
            StringBuilder element = new StringBuilder("first");
            ArrayList<StringBuilder> original = new ArrayList<>(
                List.of(element, new StringBuilder("second")));
            List<StringBuilder> copy = Candidate.copy(original);
            emit("elementIdentity", copy.get(0) == element);
            original.set(1, new StringBuilder("replacement"));
            emit("afterOriginalSet", copy);
            element.append("!");
            emit("afterElementChange", copy);
        ''',
        expected={'elementIdentity': 'true', 'afterOriginalSet': '[first, second]',
                  'afterElementChange': '[first!, second]'},
        reference='''
            static <T> List<T> copy(ArrayList<T> original) {
                return new ArrayList<>(original);
            }
        ''',
        alternative='''
            static <T> List<T> copy(ArrayList<T> original) {
                ArrayList<T> result = new ArrayList<>();
                result.addAll(original);
                return result;
            }
        ''',
        variant='''
            static <T> List<T> copy(ArrayList<T> original) {
                return original.subList(0, original.size());
            }
        ''',
    ),
    'JA4': CaseSpec(
        title='资源修复',
        inputs=(('events', 'EventList'), ('primary', 'Exception')),
        evidence=Evidence('R', 'exceptionPolicy', '保留主体异常，将关闭失败按发生顺序附为 suppressed。'),
        obligations=(
            ('primaryError', '按异常政策确定主异常。'),
            ('suppressedOrder', '按异常政策处理 suppressed，保留关闭失败的发生顺序。'),
            ('closeOrder', '按 A、B 打开，退出时按 B、A 各关闭一次。'),
        ),
        effects=('closeOrder',),
        probe='''
            List<String> events = new ArrayList<>();
            Exception primary = new Exception("E");
            try {
                Candidate.run(events, primary);
                emit("primary", "none");
                emit("primaryIsBody", false);
                emit("suppressed", List.of());
            } catch (Exception thrown) {
                emit("primary", thrown.getMessage());
                emit("primaryIsBody", thrown == primary);
                emit("suppressed", Arrays.stream(thrown.getSuppressed())
                    .map(Throwable::getMessage).toList());
            }
            emit("events", events);
        ''',
        expected={'primary': 'E', 'primaryIsBody': 'true', 'suppressed': '[B, A]',
                  'events': '[open A, open B, close B, close A]'},
        reference='''
            static void run(List<String> events, Exception primary) throws Exception {
                try (Resource a = new Resource("A", events);
                     Resource b = new Resource("B", events)) {
                    throw primary;
                }
            }
        ''',
        alternative='''
            static void run(List<String> events, Exception primary) throws Exception {
                Resource a = new Resource("A", events);
                try (a) {
                    Resource b = new Resource("B", events);
                    try (b) {
                        throw primary;
                    }
                }
            }
        ''',
        variant='''
            static void run(List<String> events, Exception primary) throws Exception {
                Resource a = new Resource("A", events);
                Resource b = new Resource("B", events);
                try {
                    throw primary;
                } finally {
                    b.close();
                    a.close();
                }
            }
        ''',
    ),
    'JA5': CaseSpec(
        title='重载续写',
        inputs=(('argument', 'BoxedInteger'),),
        evidence=Evidence('F', 'dependencyClass', '依赖类声明同名 f(int) 与 f(Integer)。'),
        obligations=(('overloadBinding', '从 L1 到 L3 保留编译器为静态 Integer 参数解析的完整调用签名。'),),
        probe='''
            Integer argument = Integer.valueOf(7);
            emit("marker", Candidate.call(argument));
        ''',
        expected={'marker': 'boxed',
                  'resolvedSignature': 'Dependency.f(Ljava/lang/Integer;)Ljava/lang/String;'},
        reference='''
            static String call(Integer argument) {
                return Dependency.f(argument);
            }
        ''',
        alternative='''
            static String call(Integer argument) {
                final Integer boxed = argument;
                return Dependency.f(boxed);
            }
        ''',
        variant='''
            static String call(Integer argument) {
                return Dependency.f(argument.intValue());
            }
        ''',
        dependency='''
            final class Dependency {
                static String f(int value) { return "primitive"; }
                static String f(Integer value) { return "boxed"; }
            }
        ''',
    ),
    'JA6': CaseSpec(
        title='流短路',
        inputs=(('source', 'IntStream'),),
        evidence=Evidence('F', 'orderedSource', '来源流具有 encounter order。'),
        obligations=(
            ('encounterOrder', '按来源流的 encounter order 返回首个正数。'),
            ('shortCircuit', '命中首个正数后停止消费来源流。'),
        ),
        probe='''
            var thirdVisits = new java.util.concurrent.atomic.AtomicInteger();
            IntStream source = Arrays.stream(new int[] {0, 2, 3}).peek(value -> {
                if (value == 3) thirdVisits.incrementAndGet();
            });
            emit("firstPositive", Candidate.first(source));
            emit("thirdVisits", thirdVisits.get());
        ''',
        expected={'firstPositive': '2', 'thirdVisits': '0'},
        reference='''
            static int first(IntStream source) {
                return source.filter(value -> value > 0).findFirst().orElseThrow();
            }
        ''',
        alternative='''
            static int first(IntStream source) {
                var positives = source.filter(value -> value > 0).iterator();
                return positives.nextInt();
            }
        ''',
        variant='''
            static int first(IntStream source) {
                int[] positives = source.filter(value -> value > 0).toArray();
                return positives[0];
            }
        ''',
    ),
}

_JAVA_IMPORTS = 'import java.util.*; import java.util.stream.IntStream;'
_JAVA_RESOURCE = '''
    final class Resource implements AutoCloseable {
        private final String name;
        private final List<String> events;

        Resource(String name, List<String> events) {
            this.name = name;
            this.events = events;
            events.add("open " + name);
        }

        @Override public void close() throws Exception {
            events.add("close " + name);
            throw new Exception(name);
        }
    }
'''
_CANDIDATES = ('reference', 'alternative', 'variant')


def case_spec(case_id: str) -> CaseSpec:
    try:
        return _CASES[case_id]
    except KeyError as exc:
        raise AcceptanceError(f'unknown Java case: {case_id}') from exc


def _run(tool: str, arguments: list[str], workdir: Path) -> str:
    executable = shutil.which(tool)
    if executable is None:
        raise AcceptanceError(f'missing Java tool: {tool}')
    try:
        completed = subprocess.run(
            [executable, *arguments], cwd=workdir, env={'LANG': 'C.UTF-8'},
            encoding='utf-8', capture_output=True, timeout=30, check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise AcceptanceError(f'{tool} exited {exc.returncode}: {exc.stderr.strip()}') from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AcceptanceError(f'{tool} could not complete: {exc}') from exc
    return completed.stdout


def observe(case_id: str, candidate: str, *, release: str = '21') -> dict[str, str]:
    """Compile and execute one Java candidate against the separate fixed probe."""
    spec = case_spec(case_id)
    if candidate not in _CANDIDATES:
        raise AcceptanceError(f'{case_id}: unknown candidate {candidate!r}')
    implementation = getattr(spec, candidate)
    sources = {
        'Candidate.java': f'{_JAVA_IMPORTS}\nfinal class Candidate {{ {implementation} }}',
        'Probe.java': _JAVA_IMPORTS + '''
            public final class Probe {
                static void emit(String key, Object value) {
                    System.out.println(key + "\t" + value);
                }

                public static void main(String[] args) throws Exception {
        ''' + spec.probe + '}}',
    }
    if case_id == 'JA4':
        sources['Resource.java'] = _JAVA_IMPORTS + _JAVA_RESOURCE
    if spec.dependency:
        sources['Dependency.java'] = spec.dependency

    with tempfile.TemporaryDirectory(prefix='ja-acceptance-') as temp:
        workdir = Path(temp)
        for name, source in sources.items():
            (workdir / name).write_text(source, encoding='utf-8')
        _run('javac', ['-proc:none', '--release', release, '-encoding', 'UTF-8',
                       '-classpath', '.', '-d', '.', *sources], workdir)
        output = _run('java', ['-cp', '.', 'Probe'], workdir)
        observation = {}
        for line in output.splitlines():
            key, separator, value = line.partition('\t')
            if not key or not separator or key in observation:
                raise AcceptanceError(f'{case_id}: invalid probe output: {line!r}')
            observation[key] = value
        if spec.dependency:
            bytecode = _run('javap', ['-classpath', '.', '-c', 'Candidate'], workdir)
            calls = re.findall(r'// Method (Dependency\.f):(\S+)', bytecode)
            if len(calls) != 1:
                raise AcceptanceError(f'{case_id}: expected one compiled Dependency.f call')
            owner_and_name, descriptor = calls[0]
            observation['resolvedSignature'] = owner_and_name + descriptor
    return observation


def assess(case_id: str, observation: Mapping[str, str]) -> tuple[str, ...]:
    """Report independent oracle mismatches, including missing or extra observations."""
    expected = case_spec(case_id).expected
    mismatches = tuple(key for key in expected if observation.get(key) != expected[key])
    return mismatches + tuple(sorted(observation.keys() - expected.keys()))


def _handoff(case_id: str, spec: CaseSpec, evidence_present: bool, signature: str | None):
    """Build the fixture L1 BCS, L2 plan and the real L3 view handoff."""
    evidence = spec.evidence
    terms = dict(spec.obligations)
    if signature is not None:
        terms['resolvedDispatch'] = signature
    ensures = [ref for ref in terms if ref not in spec.effects]
    requires = []
    facts = {}
    if evidence_present:
        facts[evidence.name] = {
            'value': evidence.statement, 'knowledge': 'KNOWN',
            'refs': [evidence.name], 'critical': True,
        }
        terms[evidence.name] = evidence.statement
        requires.append(evidence.name)
    if signature is not None:
        facts['resolvedDispatch'] = {
            'value': signature, 'knowledge': 'KNOWN',
            'refs': [evidence.name], 'critical': True,
        }
    bcs = {
        'goal': spec.title, 'inputs': dict(spec.inputs), 'result': 'Outcome',
        'terms': terms, 'requires': requires, 'ensures': ensures, 'effects': list(spec.effects),
        'facts': facts, 'scope': case_id, 'profile': 'java',
    }
    step = {'do': spec.title, 'in': list(bcs['inputs']), 'out': 'outcome', 'checks': ensures}
    if requires:
        step['rules'] = requires
    if spec.effects:
        step['effects'] = list(spec.effects)
    plan = {'kind': lightweight.PLAN_KIND, 'steps': [step], 'return': 'outcome'}
    return bcs, plan, build_view_handoff(plan, bcs)


def check_acceptance(
    case_id: str, *, removed_evidence: frozenset[str] = frozenset(), release: str = '21',
) -> CaseResult:
    """Run all three candidates, or suspend execution if critical R/F evidence is missing."""
    spec = case_spec(case_id)
    evidence = spec.evidence
    unknown = set(removed_evidence) - {evidence.name}
    if unknown:
        raise AcceptanceError(f'{case_id}: unknown evidence {sorted(unknown)}')
    if removed_evidence:
        bcs, plan, handoff = _handoff(case_id, spec, False, None)
        return CaseResult(PENDING, (evidence.kind, evidence.name), {}, {}, bcs, plan, handoff)

    observations = {candidate: observe(case_id, candidate, release=release)
                    for candidate in _CANDIDATES}
    violations = {
        candidate: assess(case_id, observed) for candidate, observed in observations.items()
    }
    positives_passed = not (violations['reference'] or violations['alternative'])
    passed = positives_passed and bool(violations['variant'])
    signature = None
    if not violations['reference']:
        signature = observations['reference'].get('resolvedSignature')
    bcs, plan, handoff = _handoff(case_id, spec, True, signature)
    return CaseResult(PASS if passed else FAIL, None, observations, violations, bcs, plan, handoff)
