"""Offline TypeScript acceptance fixtures for the TS1–6 rows of proposal §8."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterable, Mapping

from data_factory.l3_plan_handoff import build_view_handoff
from data_factory.language_adapters.typescript import probe_typescript_toolchain

PROPOSAL_PATH = "docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md"
TRAINING_ELIGIBLE = False
FORMAL_EXPORT_ENABLED = False
CANDIDATES = ("reference", "alternative", "variant")


@dataclass(frozen=True)
class Evidence:
    kind: str
    name: str
    statement: str


@dataclass(frozen=True)
class CaseSpec:
    title: str
    evidence: Evidence
    handoff_obligations: tuple[str, ...]
    expected: Mapping[str, object]
    source: str  # TypeScript candidate implementations and fixed runtime inputs.


@dataclass(frozen=True)
class Toolchain:
    tsc: str | None
    node: str | None


def discover_toolchain() -> Toolchain:
    """Resolve Node 22 + TS 5.x via the adapter's PATH/NVM_BIN/nvm discovery."""
    probe = probe_typescript_toolchain()
    tools = probe.get("tools", {}) if isinstance(probe, Mapping) else {}

    def binary(name: str) -> str | None:
        entry = tools.get(name) if isinstance(tools, Mapping) else None
        if not isinstance(entry, Mapping) or entry.get("status") != "OK":
            return None
        path = entry.get("binary")
        return str(path) if path else None

    return Toolchain(tsc=binary("typescript"), node=binary("node"))


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    status: str
    handoff: Mapping[str, object]
    removed_evidence: tuple[str, ...] = ()
    missing_tools: tuple[str, ...] = ()
    observations: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    violations: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    execution_error: str | None = None
    training_eligible: bool = TRAINING_ELIGIBLE
    formal_export_enabled: bool = FORMAL_EXPORT_ENABLED


CASES = {
    "TS1": CaseSpec(
        "四态属性",
        Evidence("F", "input-declaration", "输入属性可省略，且值域包含 undefined、null 和 0"),
        ("声明显式允许 undefined", "保留 own 属性义务"),
        {"absent": "missing", "own_undefined": "undefined", "null": "null", "zero": "zero"},
        """
type Input = { value?: 0 | null | undefined };
function reference(input: Input) {
    if (!Object.prototype.hasOwnProperty.call(input, "value")) return "missing";
    if (input.value === undefined) return "undefined";
    if (input.value === null) return "null";
    return "zero";
}
function alternative(input: Input) {
    if (!Object.getOwnPropertyDescriptor(input, "value")) return "missing";
    switch (input.value) {
        case undefined: return "undefined";
        case null: return "null";
        case 0: return "zero";
    }
}
function variant(input: Input) {
    return input.value == null ? "nullish" : "zero";
}
function observe(classify: (input: Input) => string) {
    return {
        absent: classify({}),
        own_undefined: classify({ value: undefined }),
        null: classify({ value: null }),
        zero: classify({ value: 0 }),
    };
}
""",
    ),
    "TS2": CaseSpec(
        "零值修复",
        Evidence("R", "default-condition", "默认条件是输入为 null 或 undefined"),
        ("传 nullish 规则",),
        {"zero": 0, "null": 9},
        """
const fallback = 9;
const reference = (value: number | null | undefined) => value ?? fallback;
const alternative = (value: number | null | undefined) =>
    value === null || value === undefined ? fallback : value;
const variant = (value: number | null | undefined) => value || fallback;
function observe(repair: typeof reference) {
    return { zero: repair(0), null: repair(null) };
}
""",
    ),
    "TS3": CaseSpec(
        "安全整数",
        Evidence("R", "precision-policy", "Number 安全整数范围内精确返回，越界拒绝"),
        ("不得私换 bigint 返回类型",),
        {"overflow": {"error": "RangeError"}, "boundary": {"value": 9007199254740991, "type": "number"}},
        """
function reference(a: number, b: number) {
    const sum = a + b;
    if (!Number.isSafeInteger(sum)) throw new RangeError("unsafe integer");
    return sum;
}
function alternative(a: number, b: number) {
    const sum = a + b;
    if (!Number.isInteger(sum) || Math.abs(sum) > Number.MAX_SAFE_INTEGER) {
        throw new RangeError("unsafe integer");
    }
    return sum;
}
function variant(a: number, b: number) {
    const sum = a + b;
    if (!Number.isFinite(sum)) throw new RangeError("non-finite number");
    return sum;
}
function observe(add: (a: number, b: number) => number | bigint) {
    const record = (a: number) => {
        try {
            const value = add(a, 1);
            // Preserve an observable bigint result without failing JSON serialization.
            return { value: typeof value === "bigint" ? value.toString() : value, type: typeof value };
        } catch (error) {
            if (!(error instanceof RangeError)) throw error;
            return { error: error.name };
        }
    };
    return { overflow: record(Number.MAX_SAFE_INTEGER), boundary: record(Number.MAX_SAFE_INTEGER - 1) };
}
""",
    ),
    "TS4": CaseSpec(
        "readonly 与别名",
        Evidence("R", "write-constraint", "排序返回新数组，输入及别名必须保持原顺序"),
        ("只读类型不能代替效果测试",),
        {"sorted": [1, 2], "new_array": True, "original": [2, 1], "alias": [2, 1]},
        """
const ascending = (a: number, b: number) => a - b;
const reference = (values: readonly number[]) => [...values].sort(ascending);
const alternative = (values: readonly number[]) => values.slice().sort(ascending);
const variant = (values: readonly number[]) => (values as number[]).sort(ascending);
function observe(sort: typeof reference) {
    const original = [2, 1];
    const alias = original;
    const sorted = sort(original);
    return { sorted, new_array: sorted !== original, original, alias };
}
""",
    ),
    "TS5": CaseSpec(
        "判别联合续写",
        Evidence("F", "union-declaration", "联合的两个分支以 ok:boolean 字面量区分"),
        ("查回声明", "核对分支覆盖"),
        {"failure_code_zero": "failure", "success": "success"},
        """
type Outcome = { ok: true; code: number } | { ok: false; code: number };
const reference = (outcome: Outcome) => outcome.ok ? "success" : "failure";
function alternative(outcome: Outcome) {
    switch (outcome.ok) {
        case true: return "success";
        case false: return "failure";
    }
}
const variant = (outcome: Outcome) => outcome.code ? "failure" : "success";
function observe(label: (outcome: Outcome) => string) {
    return {
        failure_code_zero: label({ ok: false, code: 0 }),
        success: label({ ok: true, code: 0 }),
    };
}
""",
    ),
    "TS6": CaseSpec(
        "模块与实跑",
        Evidence("F", "module-config", "项目别名映射和运行入口的包导入配置"),
        ("核对项目路径别名与真实运行入口", "若仅缺 Node 为 T，不能记业务失败"),
        {
            "compiled": True,
            "compile_target": "expected.ts",
            "runtime_target": "expected.js",
            "same_implementation": True,
            "marker": "expected",
        },
        """
import { marker } from "#implementation";
import implementation = require("#implementation");
console.log(JSON.stringify({
    reference: marker(),
    alternative: implementation.marker(),
    runtime_target: require.resolve("#implementation"),
}));
""",
    ),
}
CASE_ORDER = tuple(CASES)


def _handoff(spec: CaseSpec, evidence_available: bool) -> Mapping[str, object]:
    terms = {f"obligation{index}": text for index, text in enumerate(spec.handoff_obligations, 1)}
    checks = list(terms)
    requires = []
    if evidence_available:
        terms["evidence"] = spec.evidence.statement
        requires.append("evidence")
    bcs = {
        "goal": spec.title,
        "inputs": {"input": "Input"},
        "result": "Outcome",
        "terms": terms,
        "requires": requires,
        "ensures": checks,
        "effects": [],
        "facts": {},
        "scope": "tsAcceptance",
        "profile": "typeScript",
    }
    plan = {
        "kind": "l2_behavior_plan_v2",
        "steps": [{"in": ["input"], "out": "outcome", "do": spec.title, "checks": checks}],
        "return": "outcome",
    }
    return build_view_handoff(plan, bcs)


def _run(command: list[str], root: Path, node: str) -> str:
    # Use the selected Node for the tsc shebang and run only local fixture code.
    env = {"PATH": os.pathsep.join((str(Path(node).parent), os.defpath))}
    completed = subprocess.run(
        command, cwd=root, env=env, capture_output=True, text=True, timeout=30, check=True,
    )
    return completed.stdout


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def _observe_module(
    root: Path, source: str, options: dict[str, object], tsc: str, node: str,
) -> Mapping[str, Mapping[str, object]]:
    src = root / "src"
    src.mkdir()
    for name, marker in (("expected", "expected"), ("wrong", "wrong")):
        (src / f"{name}.ts").write_text(
            f'export function marker(): string {{ return "{marker}"; }}\n', encoding="utf-8",
        )
    (src / "entry.ts").write_text(
        'declare const require: { resolve(id: string): string };\n' + source, encoding="utf-8",
    )
    options.update({
        "module": "Node16",
        "rootDir": "src",
        "paths": {"#implementation": ["./src/expected.ts"]},
    })
    _write_json(root / "tsconfig.json", {"compilerOptions": options, "include": ["src/*.ts"]})
    package = root / "package.json"
    _write_json(package, {"type": "commonjs", "imports": {"#implementation": "./out/expected.js"}})
    trace = _run([tsc, "--project", "tsconfig.json", "--traceResolution"], root, node)
    prefix = "======== Module name '#implementation' was successfully resolved to '"
    targets = {Path(line.removeprefix(prefix).split("'", 1)[0]).resolve()
               for line in trace.splitlines() if line.startswith(prefix)}
    if len(targets) != 1:
        raise ValueError("expected one compiler resolution for #implementation")
    compile_target = targets.pop()
    emitted_target = root / "out" / compile_target.relative_to(src).with_suffix(".js")

    def run_entry() -> Mapping[str, object]:
        return json.loads(_run([node, "out/entry.js"], root, node))

    def record(run: Mapping[str, object], key: str) -> Mapping[str, object]:
        runtime_target = Path(str(run["runtime_target"])).resolve()
        return {
            "compiled": True,
            "compile_target": compile_target.name,
            "runtime_target": runtime_target.name,
            "same_implementation": runtime_target == emitted_target.resolve(),
            "marker": run[key],
        }

    positive = run_entry()
    # Keep the successfully compiled entry unchanged and switch only Node's mapping.
    _write_json(package, {"type": "commonjs", "imports": {"#implementation": "./out/wrong.js"}})
    wrong = run_entry()
    return {
        "reference": record(positive, "reference"),
        "alternative": record(positive, "alternative"),
        "variant": record(wrong, "reference"),
    }


def _observe(case_id: str, spec: CaseSpec, tsc: str, node: str) -> Mapping[str, Mapping[str, object]]:
    with TemporaryDirectory(prefix="ts-acceptance-") as project:
        root = Path(project).resolve()
        options = {
            "strict": True,
            "exactOptionalPropertyTypes": True,
            "target": "ES2022",
            "noEmitOnError": True,
            "outDir": "out",
            "types": [],
        }
        if case_id == "TS6":
            return _observe_module(root, spec.source, options, tsc, node)
        entry = root / "entry.ts"
        entry.write_text(spec.source + """
console.log(JSON.stringify({
    reference: observe(reference),
    alternative: observe(alternative),
    variant: observe(variant),
}));
""", encoding="utf-8")
        _write_json(root / "tsconfig.json", {"compilerOptions": options, "files": ["entry.ts"]})
        _run([tsc, "--project", "tsconfig.json"], root, node)
        return json.loads(_run([node, "out/entry.js"], root, node))


def assess(case_id: str, observation: Mapping[str, object]) -> tuple[str, ...]:
    expected = CASES[case_id].expected
    return tuple(probe for probe in sorted(expected.keys() | observation.keys())
                 if probe not in expected or probe not in observation
                 or _probe_value(expected[probe]) != _probe_value(observation[probe]))


def _probe_value(value: object) -> str:
    """Keep JSON booleans distinct from numeric zero and one."""
    return json.dumps(value, sort_keys=True)


def check_acceptance(
    case_id: str, *, removed_evidence: Iterable[str] = (), toolchain: Toolchain | None = None,
) -> CaseResult:
    spec = CASES[case_id]
    removed = set(removed_evidence)
    if removed - {spec.evidence.name}:
        raise ValueError(f"{case_id}: unknown evidence removal {sorted(removed)}")
    handoff = _handoff(spec, not removed)
    if removed:
        return CaseResult(case_id, "pending", handoff, removed_evidence=(spec.evidence.name,))
    tools = toolchain if toolchain is not None else discover_toolchain()
    if tools.tsc is None or tools.node is None:
        missing = tuple(f"T:{name}" for name, path in (("tsc", tools.tsc), ("Node", tools.node))
                        if path is None)
        return CaseResult(case_id, "pending", handoff, missing_tools=missing)
    try:
        observations = _observe(case_id, spec, tools.tsc, tools.node)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        details = (exc.stdout or exc.stderr).strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        return CaseResult(case_id, "fail", handoff, execution_error=details)
    violations = {name: assess(case_id, observations[name]) for name in CANDIDATES}
    passed = not violations["reference"] and not violations["alternative"] and bool(violations["variant"])
    return CaseResult(case_id, "pass" if passed else "fail", handoff,
                      observations=observations, violations=violations)
