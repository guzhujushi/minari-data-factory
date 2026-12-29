"""Offline Rust acceptance fixtures for the six rows of the proposal's §8 table.

Rust drivers observe candidates independently. Behavior variants must build and
run; compiler rejections are separate probes. Public handoffs carry obligations,
while drivers, expected observations, and build evidence stay on the verifier side.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from . import lightweight as lw
from .l3_plan_handoff import build_view_handoff

PROPOSAL = 'docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md §8 Rust'
CRATE = 'rs6_fixture'
SYMBOL = f'{CRATE}::completion::marker'
PASS = 'PASS'
FAIL = 'FAIL'
PENDING = 'PENDING'


@dataclass(frozen=True)
class Evidence:
    kind: str
    name: str


@dataclass(frozen=True)
class CaseSpec:
    title: str
    evidence: Evidence
    inputs: tuple[tuple[str, str, str], ...]
    output: tuple[str, str]
    requires: tuple[str, ...]
    ensures: tuple[str, ...]
    effects: tuple[str, ...]
    driver: str
    reference: str
    alternative: str
    variant: str
    expected: tuple[tuple[str, object], ...]

    @property
    def obligations(self):
        return self.requires + self.ensures + self.effects


@dataclass(frozen=True)
class CaseResult:
    status: str
    obligations: tuple[str, ...]
    handoff: dict | None = None
    missing: Evidence | None = None
    positive_violations: tuple[tuple[str, tuple[str, ...]], ...] = ()
    variant_violations: tuple[str, ...] = ()
    training_eligible: bool = False


RS1_DRIVER = """
fn main() {
    let max = std::hint::black_box(i32::MAX);
    println!("overflow={:?}", match add(max, 1) {
        Err(()) => String::from("Err"), Ok(value) => format!("Ok({value})"),
    });
}
"""

RS2_DRIVER = r"""
fn report(name: &str, bytes: &[u8], n: usize) {
    match prefix(bytes, n) {
        Ok(part) => println!("{name}=[{},{}]", part.len(),
                            std::ptr::eq(part.as_ptr(), bytes.as_ptr())),
        Err(error) => println!("{name}=\"{error}\""),
    }
}
fn main() {
    report("split", "é".as_bytes(), 1);
    report("whole", "é".as_bytes(), 2);
    report("invalid_tail", b"\xc3\xa9\xff", 2);
}
"""

RS3_DRIVER = """
use std::cell::RefCell;

struct Owned<'a> {
    events: &'a RefCell<Vec<&'static str>>,
}

impl<'a> Owned<'a> {
    fn new(events: &'a RefCell<Vec<&'static str>>) -> Self {
        events.borrow_mut().push("open");
        Self { events }
    }
}

impl Drop for Owned<'_> {
    fn drop(&mut self) {
        self.events.borrow_mut().push("drop");
    }
}

fn main() {
    let events = RefCell::new(Vec::new());
    let owned = Owned::new(&events);
    consume(owned);
    println!("events={:?}", events.borrow());
}
"""

RS4_DRIVER = """
fn main() {
    for (name, input) in [("missing", None), ("null", Some(None)),
                          ("zero", Some(Some(0)))] {
        let (tag, value) = classify(input);
        match value {
            Some(value) => println!("{name}=[{tag:?},{value}]"),
            None => println!("{name}={tag:?}"),
        }
    }
}
"""

RS5_DRIVER = r"""
use std::cell::Cell;

struct Writer<'a> {
    writes: &'a mut Vec<i32>,
    drops: &'a Cell<u32>,
}

impl Drop for Writer<'_> {
    fn drop(&mut self) {
        self.drops.set(self.drops.get() + 1);
    }
}

fn main() {
    let mut writes = Vec::new();
    let drops = Cell::new(0);
    let result = write_until_error(Writer { writes: &mut writes, drops: &drops },
                                   &[1, -1, 2, -2]);
    match result {
        Ok(()) => println!("outcome=\"Ok\""),
        Err(value) => println!("outcome=[\"Err\",{value}]"),
    }
    println!("writes={writes:?}");
    println!("drops={}", drops.get());
}
"""

RS6_DRIVER = f"""
use {SYMBOL};
fn main() {{
    println!("selected={{:?}}", cfg!(feature = "alternate"));
    println!("marker={{:?}}", marker());
}}
"""

CASES = {
    'RS1': CaseSpec(
        '受检加法', Evidence('T', 'toolchain'),
        (('left', 'I32', 'i32'), ('right', 'I32', 'i32')),
        ('AddResult', 'Result<i32, Overflow>'),
        ('输入为有符号 32 位整数',),
        ('精确和溢出时走 Err 分支，两种溢出检查配置结果一致',), (),
        RS1_DRIVER,
        'fn add(a: i32, b: i32) -> Result<i32, ()> { a.checked_add(b).ok_or(()) }',
        'fn add(a: i32, b: i32) -> Result<i32, ()> { i32::try_from(i64::from(a) + i64::from(b)).map_err(|_| ()) }',
        'fn add(a: i32, b: i32) -> Result<i32, ()> { Ok(a.wrapping_add(b)) }',
        (('checks_on.overflow', 'Err'), ('checks_off.overflow', 'Err')),
    ),
    'RS2': CaseSpec(
        '借用前缀', Evidence('R', 'offset_unit'),
        (('bytes', 'Bytes', '&[u8]'), ('offset', 'Offset', 'usize')),
        ('PrefixResult', 'Result<&[u8], TextError>'),
        ('偏移量按 UTF-8 字节计',),
        ('先验证整个输入，非法 UTF-8 返回 Invalid',
         '非字符边界返回 Boundary，成功时返回源输入的借用片'), (),
        RS2_DRIVER,
        """
fn prefix(bytes: &[u8], n: usize) -> Result<&[u8], &'static str> {
    let text = std::str::from_utf8(bytes).map_err(|_| "Invalid")?;
    text.get(..n).map(str::as_bytes).ok_or("Boundary")
}
""",
        """
fn prefix(bytes: &[u8], n: usize) -> Result<&[u8], &'static str> {
    let text = std::str::from_utf8(bytes).map_err(|_| "Invalid")?;
    if !text.is_char_boundary(n) { return Err("Boundary"); }
    Ok(&bytes[..n])
}
""",
        """
fn prefix(bytes: &[u8], n: usize) -> Result<&[u8], &'static str> {
    let part = bytes.get(..n).ok_or("Boundary")?;
    std::str::from_utf8(part).map_err(|_| "Invalid")?;
    Ok(part)
}
""",
        (('split', 'Boundary'), ('whole', (2, True)), ('invalid_tail', 'Invalid')),
    ),
    'RS3': CaseSpec(
        '移动与状态', Evidence('F', 'copy_type'),
        (('owned', 'Owned', 'Owned'),), ('Unit', '()'),
        ('拥有值的类型不实现 Copy',), ('拥有状态转为 consumed，只消费一次',),
        ('同一资源执行一次 Drop',),
        RS3_DRIVER,
        'fn consume(owned: Owned) { drop(owned); }',
        'fn consume(_owned: Owned) {}',
        'fn consume(owned: Owned) { let duplicate = Owned::new(owned.events); drop(owned); drop(duplicate); }',
        (('events', ('open', 'drop')),),
    ),
    'RS4': CaseSpec(
        '嵌套空值', Evidence('R', 'business_mapping'),
        (('input', 'NestedOption', 'Option<Option<i32>>'),), ('Slot', 'Slot'),
        (),
        ('None 映射 Missing，Some(None) 映射 Null，Some(Some(v)) 映射 Value(v)',), (),
        RS4_DRIVER,
        """
fn classify(input: Option<Option<i32>>) -> (&'static str, Option<i32>) {
    match input {
        None => ("Missing", None),
        Some(None) => ("Null", None),
        Some(Some(value)) => ("Value", Some(value)),
    }
}
""",
        """
fn classify(input: Option<Option<i32>>) -> (&'static str, Option<i32>) {
    input.map_or(("Missing", None), |inner| {
        inner.map_or(("Null", None), |value| ("Value", Some(value)))
    })
}
""",
        """
fn classify(input: Option<Option<i32>>) -> (&'static str, Option<i32>) {
    input.flatten().map_or(("Missing", None), |value| ("Value", Some(value)))
}
""",
        (('missing', 'Missing'), ('null', 'Null'), ('zero', ('Value', 0))),
    ),
    'RS5': CaseSpec(
        '首错及 Drop', Evidence('F', 'resource_ownership'),
        (('writer', 'Writer', 'Writer'), ('values', 'Values', '&[i32]')),
        ('WriteResult', 'Result<(), i32>'),
        ('调用接收 Writer 的所有权',), ('遇首负立即返回 Err，携带该负值',),
        ('保留首错前的成功写入', 'Writer 在退出时释放一次'),
        RS5_DRIVER,
        """
fn write_until_error(writer: Writer, values: &[i32]) -> Result<(), i32> {
    for &value in values {
        if value < 0 { return Err(value); }
        writer.writes.push(value);
    }
    Ok(())
}
""",
        """
fn write_until_error(writer: Writer, values: &[i32]) -> Result<(), i32> {
    values.iter().try_for_each(|&value| {
        if value < 0 { return Err(value); }
        writer.writes.push(value);
        Ok(())
    })
}
""",
        """
fn write_until_error(writer: Writer, values: &[i32]) -> Result<(), i32> {
    for &value in values {
        if value >= 0 { writer.writes.push(value); }
    }
    Ok(())
}
""",
        (('outcome', ('Err', -1)), ('writes', (1,)), ('drops', 1)),
    ),
    'RS6': CaseSpec(
        'crate 内补全', Evidence('F', 'features'),
        (), ('Marker', "&'static str"),
        (f'使用目标 crate {CRATE}、符号 {SYMBOL} 及实际构建的 feature 配置',),
        ('默认配置与启用 alternate 分别由同名函数返回各自标记',), (),
        RS6_DRIVER,
        """
pub mod completion {
    #[cfg(not(feature = "alternate"))]
    pub fn marker() -> &'static str { "default" }
    #[cfg(feature = "alternate")]
    pub fn marker() -> &'static str { "alternate" }
}
""",
        """
pub mod completion {
    pub fn marker() -> &'static str {
        if cfg!(feature = "alternate") { "alternate" } else { "default" }
    }
}
""",
        """
pub mod completion {
    pub fn marker() -> &'static str { "default" }
}
""",
        (('default.selected', False), ('default.marker', 'default'),
         ('alternate.selected', True), ('alternate.marker', 'alternate')),
    ),
}

COMPILE_REJECTIONS = {
    'RS2': (
        'fn prefix(_: &[u8]) -> &[u8] { let local = [0_u8]; &local }',
        'E0515',
    ),
    'RS3': (
        RS3_DRIVER.replace('    consume(owned);',
                           '    consume(owned);\n    println!("{:?}", owned.events);')
        + 'fn consume(owned: Owned) { drop(owned); }',
        'E0382',
    ),
}


def _rustc_args(source, output):
    return ['rustc', '--edition=2021', str(source), '-o', str(output)]


def _run(args, *, cwd, env=None, check=True):
    try:
        return subprocess.run(args, cwd=cwd, env=env, check=check, timeout=60,
                              capture_output=True, text=True, encoding='utf-8')
    except subprocess.CalledProcessError as error:
        error.add_note(error.stderr)
        raise


def _compile_outputs(root, source, case_id):
    path = root / 'main.rs'
    path.write_text(source, encoding='utf-8')
    executable = root / 'probe'
    configs = (('checks_on', 'yes'), ('checks_off', 'no')) if case_id == 'RS1' else (('', None),)
    for label, overflow_checks in configs:
        args = _rustc_args(path, executable)
        if overflow_checks is not None:
            args.extend(['-C', f'overflow-checks={overflow_checks}'])
        _run(args, cwd=root)
        yield label, _run([str(executable)], cwd=root).stdout


def _cargo_outputs(root, candidate, driver):
    (root / 'src').mkdir()
    (root / 'Cargo.toml').write_text(
        f'[package]\nname = "{CRATE}"\nversion = "0.0.0"\nedition = "2021"\n'
        '[features]\ndefault = []\nalternate = []\n', encoding='utf-8')
    (root / 'src/lib.rs').write_text(candidate, encoding='utf-8')
    (root / 'src/main.rs').write_text(driver, encoding='utf-8')
    env = {**os.environ, 'CARGO_HOME': str(root / 'cargo-home')}
    args = ['cargo', 'run', '--offline', '--quiet']
    yield 'default', _run(args, cwd=root, env=env).stdout
    yield 'alternate', _run(args + ['--features', 'alternate'], cwd=root, env=env).stdout


def observe(case_id, candidate):
    """Compile and execute a reference, equivalent alternative, or behavior variant."""
    spec = CASES[case_id]
    sources = {'reference': spec.reference, 'alternative': spec.alternative, 'variant': spec.variant}
    source = sources[candidate]
    observations = {}
    with TemporaryDirectory(prefix='rs-acceptance-') as temp:
        root = Path(temp)
        outputs = (_cargo_outputs(root, source, spec.driver) if case_id == 'RS6'
                   else _compile_outputs(root, source + '\n' + spec.driver, case_id))
        for label, stdout in outputs:
            for line in stdout.splitlines():
                key, encoded = line.split('=', 1)
                probe = f'{label}.{key}' if label else key
                if probe in observations:
                    raise ValueError(f'duplicate observation: {probe}')
                value = json.loads(encoded)
                observations[probe] = tuple(value) if isinstance(value, list) else value
    return observations


def assess(case_id, observation):
    """Report every wrong, missing, or unexpected probe."""
    expected = dict(CASES[case_id].expected)
    wrong = tuple(key for key, value in expected.items()
                  if key not in observation or observation[key] != value)
    return wrong + tuple(sorted(observation.keys() - expected.keys()))


def compile_rejection(case_id):
    """Return actual rustc error codes; an unrelated diagnostic cannot satisfy the probe."""
    source, _ = COMPILE_REJECTIONS[case_id]
    with TemporaryDirectory(prefix='rs-rejection-') as temp:
        root = Path(temp)
        path = root / 'reject.rs'
        path.write_text(source, encoding='utf-8')
        result = _run(_rustc_args(path, root / 'reject') +
                      ['--crate-type=lib', '--error-format=json'], cwd=root, check=False)
        codes = []
        for line in result.stderr.splitlines():
            diagnostic = json.loads(line)
            if diagnostic.get('level') == 'error' and diagnostic.get('code'):
                codes.append(diagnostic['code']['code'])
        return result.returncode, tuple(codes)


def _handoff(case_id, spec):
    inputs = {name: {'type_ref': ref} for name, ref, _ in spec.inputs}
    output_ref, output_rust = spec.output
    scope = {
        'scope': case_id, 'profile': 'rustAcceptance',
        'types': {ref: {'domain': f'rust2021:{rust}'} for _, ref, rust in spec.inputs},
    }
    scope['types'][output_ref] = {'domain': f'rust2021:{output_rust}'}
    l1 = {
        'goal': spec.title,
        'contract': {'inputs': inputs, 'output': {'type_ref': output_ref},
                     'requires': list(spec.requires), 'ensures': list(spec.ensures),
                     'effects': list(spec.effects)},
    }
    bcs = lw.project_bcs(l1, scope)
    step = {'in': list(bcs['inputs']), 'out': 'result', 'do': spec.title,
            'rules': bcs['requires'], 'checks': bcs['ensures'] + bcs['effects'],
            'effects': bcs['effects']}
    plan = {'kind': lw.PLAN_KIND, 'steps': [step], 'return': 'result'}
    lw.validate_links(plan, {'bcs': bcs, 'snapshot': scope, 'candidates': {}})
    return build_view_handoff(plan, bcs)


def check_acceptance(case_id, *, removed_evidence=()):
    """Gate L3 and verification on required evidence and keep the draft obligations."""
    spec = CASES[case_id]
    removed = set(removed_evidence)
    if removed - {spec.evidence.name}:
        raise ValueError(f'unrecognized evidence for {case_id}: {sorted(removed)}')
    if removed:
        return CaseResult(PENDING, spec.obligations, missing=spec.evidence)

    handoff = _handoff(case_id, spec)
    positives = tuple((key, assess(case_id, observe(case_id, key)))
                      for key in ('reference', 'alternative'))
    variant = assess(case_id, observe(case_id, 'variant'))
    if case_id in COMPILE_REJECTIONS:
        code = COMPILE_REJECTIONS[case_id][1]
        returncode, diagnostics = compile_rejection(case_id)
        rejected = returncode != 0 and diagnostics == (code,)
    else:
        rejected = True
    passed = variant and rejected and all(not wrong for _, wrong in positives)
    return CaseResult(PASS if passed else FAIL, spec.obligations, handoff=handoff,
                      positive_violations=positives, variant_violations=variant)
