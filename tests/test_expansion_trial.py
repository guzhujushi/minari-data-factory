"""Offline acceptance for the EXP-10 five-language expansion runner.

No real teacher or network call is made here.  The scripted teacher drives the
real RD-09 node orchestration and real local language toolchains in temporary
directories; reference candidates are test-only fixtures used to prove that
each target-level validator and hidden oracle accepts the correct behavior.
"""

from __future__ import annotations

import copy
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import data_factory.expansion_trial as ex
from data_factory.common.schema import ROOT, canonical
from data_factory.common.storage import Store
from data_factory.node_graph import Atomicity, Node, Obligation, Scope


REFERENCE_CANDIDATES = {
    'GO-01': 'func ExactArgs(n int) PositionalArgs {\n\treturn func(cmd *Command, args []string) error {\n\t\tif len(args) != n {\n\t\t\treturn fmt.Errorf("accepts %d arg(s), received %d", n, len(args))\n\t\t}\n\t\treturn nil\n\t}\n}',
    'GO-02': 'func MaximumNArgs(n int) PositionalArgs {\n\treturn func(cmd *Command, args []string) error {\n\t\tif len(args) > n {\n\t\t\treturn fmt.Errorf("accepts at most %d arg(s), received %d", n, len(args))\n\t\t}\n\t\treturn nil\n\t}\n}',
    'JA01': 'package com.google.gson.internal;\n\nimport java.io.IOException;\nimport java.io.InvalidObjectException;\nimport java.io.ObjectInputStream;\nimport java.math.BigDecimal;\n\n@SuppressWarnings("serial")\npublic final class LazilyParsedNumber extends Number implements Comparable<LazilyParsedNumber> {\n  private final String value;\n  private final boolean guaranteedValidJsonNumber;\n\n  public LazilyParsedNumber(String value, boolean guaranteedValidJsonNumber) {\n    this.value = value;\n    this.guaranteedValidJsonNumber = guaranteedValidJsonNumber;\n  }\n\n  public LazilyParsedNumber(String value) {\n    this(value, false);\n  }\n\n  public boolean isGuaranteedValidJsonNumber() {\n    return guaranteedValidJsonNumber;\n  }\n\n  private BigDecimal asBigDecimal() {\n    return NumberLimits.parseBigDecimal(value);\n  }\n\n  @Override\n  public int intValue() {\n    try {\n      return Integer.parseInt(value);\n    } catch (NumberFormatException e) {\n      try {\n        return (int) Long.parseLong(value);\n      } catch (NumberFormatException nfe) {\n        return asBigDecimal().intValue();\n      }\n    }\n  }\n\n  @Override\n  public long longValue() {\n    try {\n      return Long.parseLong(value);\n    } catch (NumberFormatException e) {\n      return asBigDecimal().longValue();\n    }\n  }\n\n  @Override\n  public float floatValue() {\n    return Float.parseFloat(value);\n  }\n\n  @Override\n  public double doubleValue() {\n    return Double.parseDouble(value);\n  }\n\n  @Override\n  public String toString() {\n    return value;\n  }\n\n  private Object writeReplace() {\n    return asBigDecimal();\n  }\n\n  private void readObject(ObjectInputStream in) throws IOException {\n    throw new InvalidObjectException("Deserialization is unsupported");\n  }\n\n  @Override\n  public int compareTo(LazilyParsedNumber other) {\n    return value.compareTo(other.value);\n  }\n\n  @Override\n  public int hashCode() {\n    return value.hashCode();\n  }\n\n  @Override\n  public boolean equals(Object obj) {\n    if (this == obj) {\n      return true;\n    }\n    if (obj instanceof LazilyParsedNumber) {\n      LazilyParsedNumber other = (LazilyParsedNumber) obj;\n      return value.equals(other.value);\n    }\n    return false;\n  }\n}\n',
    'JA02': 'package com.google.gson.internal;\n\nimport java.math.BigDecimal;\nimport java.math.BigInteger;\n\npublic final class NumberLimits {\n  private NumberLimits() {}\n\n  private static final int MAX_NUMBER_STRING_LENGTH = 10_000;\n\n  private static void checkNumberStringLength(String s) {\n    if (s.length() > MAX_NUMBER_STRING_LENGTH) {\n      throw new NumberFormatException("Number string too large: " + s.substring(0, 30) + "...");\n    }\n  }\n\n  public static BigDecimal parseBigDecimal(String s) throws NumberFormatException {\n    checkNumberStringLength(s);\n    BigDecimal decimal = new BigDecimal(s);\n\n    if (Math.abs((long) decimal.scale()) >= 10_000) {\n      throw new NumberFormatException("Number has unsupported scale: " + s);\n    }\n    return decimal;\n  }\n\n  public static BigInteger parseBigInteger(String s) throws NumberFormatException {\n    checkNumberStringLength(s);\n    return new BigInteger(s);\n  }\n}\n',
    'PY-01': 'def echo(\n    message: object = None,\n    file: t.IO[t.Any] | None = None,\n    nl: bool = True,\n    err: bool = False,\n    color: bool | None = None,\n) -> None:\n    """Print a message and newline to stdout or a file. This should be\n    used instead of :func:`print` because it provides better support\n    for different data, files, and environments.\n\n    Compared to :func:`print`, this does the following:\n\n    -   Ensures that the output encoding is not misconfigured on Linux.\n    -   Supports Unicode in the Windows console.\n    -   Supports writing to binary outputs, and supports writing bytes\n        to text outputs.\n    -   Removes ANSI color and style codes if the output does not look\n        like an interactive terminal.\n    -   Always flushes the output.\n\n    :param message: The string or bytes to output. Other objects are\n        converted to strings.\n    :param file: The file to write to. Defaults to ``stdout``.\n    :param err: Write to ``stderr`` instead of ``stdout``.\n    :param nl: Print a newline after the message. Enabled by default.\n    :param color: Force showing or hiding colors and other styles. By\n        default Click will remove color if the output does not look like\n        an interactive terminal.\n\n    .. versionchanged:: 8.5.0\n        Colorama is no longer used for color on Windows.\n\n    .. versionchanged:: 6.0\n        Support Unicode output on the Windows console. Click does not\n        modify ``sys.stdout``, so ``sys.stdout.write()`` and ``print()``\n        will still not support Unicode.\n\n    .. versionchanged:: 4.0\n        Added the ``color`` parameter.\n\n    .. versionadded:: 3.0\n        Added the ``err`` parameter.\n\n    .. versionchanged:: 2.0\n        Support colors on Windows if colorama is installed.\n    """\n    if file is None:\n        if err:\n            file = _default_text_stderr()\n        else:\n            file = _default_text_stdout()\n\n        # There are no standard streams attached to write to. For example,\n        # pythonw on Windows.\n        if file is None:\n            return\n\n    match message:\n        case str() | bytes() | bytearray():\n            out = message\n        case None:\n            out = ""\n        case _:\n            out = str(message)\n\n    if nl:\n        if isinstance(out, str):\n            out += "\\n"\n        else:\n            out += b"\\n"\n\n    if not out:\n        file.flush()\n        return\n\n    # If there is a message and the value looks like bytes, we manually\n    # need to find the binary stream and write the message in there.\n    # This is done separately so that most stream types will work as you\n    # would expect. Eg: you can write to StringIO for other cases.\n    if isinstance(out, (bytes, bytearray)):\n        binary_file = _find_binary_writer(file)\n        if binary_file is not None:\n            file.flush()\n            binary_file.write(out)\n            binary_file.flush()\n            return\n\n    # ANSI style code support. For no message or bytes, nothing happens.\n    # When outputting to a file instead of a terminal, strip codes.\n    elif should_strip_ansi(file, resolve_color_default(color)):\n        out = strip_ansi(out)\n\n    file.write(out)  # type: ignore\n    file.flush()',
    'PY-02': 'def wrap_text(\n    text: str,\n    width: int = 78,\n    initial_indent: str = "",\n    subsequent_indent: str = "",\n    preserve_paragraphs: bool = False,\n) -> str:\n    """A helper function that intelligently wraps text.  By default, it\n    assumes that it operates on a single paragraph of text but if the\n    `preserve_paragraphs` parameter is provided it will intelligently\n    handle paragraphs (defined by two empty lines).\n\n    If paragraphs are handled, a paragraph can be prefixed with an empty\n    line containing the ``\\\\b`` character (``\\\\x08``) to indicate that\n    no rewrapping should happen in that block.\n\n    :param text: the text that should be rewrapped.\n    :param width: the maximum width for the text. A word wider than that is not cut, and\n                  goes on a line of its own.\n    :param initial_indent: the initial indent that should be placed on the\n                           first line as a string.\n    :param subsequent_indent: the indent string that should be placed on\n                              each consecutive line.\n    :param preserve_paragraphs: if this flag is set then the wrapping will\n                                intelligently handle paragraphs.\n\n    .. versionchanged:: 8.6.0\n        Lines no longer break within a hyphenated word or a long word. A word\n        wider than ``width`` goes on a line of its own.\n\n    .. versionchanged:: 8.4.0\n        Width is measured in visible characters. ANSI escape sequences in\n        ``text``, ``initial_indent``, or ``subsequent_indent`` no longer\n        count toward the width budget, so styled input wraps based on what\n        the user sees instead of raw byte length.\n    """\n    from ._textwrap import TextWrapper\n\n    text = text.expandtabs()\n    # Lines break between words only. A break after a hyphen or inside a long\n    # word would show one term, like an option name, as two.\n    wrapper = TextWrapper(\n        width,\n        initial_indent=initial_indent,\n        subsequent_indent=subsequent_indent,\n        replace_whitespace=False,\n        break_on_hyphens=False,\n        break_long_words=False,\n    )\n    if not preserve_paragraphs:\n        return wrapper.fill(text)\n\n    p: list[tuple[int, bool, str]] = []\n    buf: list[str] = []\n    indent = None\n\n    def _flush_par() -> None:\n        if not buf:\n            return\n        if buf[0].strip() == "\\b":\n            p.append((indent or 0, True, "\\n".join(buf[1:])))\n        else:\n            p.append((indent or 0, False, " ".join(buf)))\n        del buf[:]\n\n    for line in text.splitlines():\n        if not line:\n            _flush_par()\n            indent = None\n        else:\n            if indent is None:\n                orig_len = term_len(line)\n                line = line.lstrip()\n                indent = orig_len - term_len(line)\n            buf.append(line)\n    _flush_par()\n\n    rv = []\n    for indent, raw, text in p:\n        with wrapper.extra_indent(" " * indent):\n            if raw:\n                rv.append(wrapper.indent_only(text))\n            else:\n                rv.append(wrapper.fill(text))\n\n    return "\\n\\n".join(rv)',
    'RS-FD-01': 'pub fn write_sanitized(f: &mut std::fmt::Formatter<\'_>, raw: &str) -> std::fmt::Result {\n    // Would it be faster to do a pass to see if we don\'t need an escape and write\n    // the whole string first? Maybe with a faster check just for non-control ASCII?\n    for c in raw.chars() {\n        if needs_escape(c) {\n            let v = c as u32;\n            if v <= 0xFF {\n                write!(f, "\\\\x{v:02X}")?;\n            } else {\n                write!(f, "\\\\u{{{v:04X}}}")?;\n            }\n        } else {\n            f.write_char(c)?;\n        }\n    }\n    Ok(())\n}',
    'RS-FD-02': 'pub fn basename(path: &Path) -> &OsStr {\n    path.file_name().unwrap_or(path.as_os_str())\n}',
    'TS-ZOD-01': '===SEGMENT nanoidOfLength===\nexport function nanoidOfLength(length: number): RegExp {\n  return new RegExp(`^[a-zA-Z0-9_-]{${length}}$`);\n}\n===END_SEGMENT nanoidOfLength===\n===SEGMENT $ZodNanoID===\nexport const $ZodNanoID: core.$constructor<$ZodNanoID> = /*@__PURE__*/ core.$constructor(\n  "$ZodNanoID",\n  (inst, def): void => {\n    if (def.length !== undefined && (!Number.isInteger(def.length) || def.length < 1))\n      throw new Error(`Invalid nanoid length: ${def.length}`);\n    def.pattern ??= def.length === undefined ? regexes.nanoid : regexes.nanoidOfLength(def.length);\n    $ZodStringFormat.init(inst, def);\n  }\n);\n===END_SEGMENT $ZodNanoID===',
    'TS-ZOD-02': '===SEGMENT $ZodCheckMinLength===\nexport const $ZodCheckMinLength: core.$constructor<$ZodCheckMinLength> = /*@__PURE__*/ core.$constructor(\n  "$ZodCheckMinLength",\n  (inst, def) => {\n    $ZodCheck.init(inst, def);\n\n    inst._zod.def.when ??= _whenHasLength;\n\n    inst._zod.check = (payload) => {\n      const input = payload.value;\n      const units = input.length;\n      // A code point is one or two UTF-16 units, so fewer units than the floor can never reach it and twice the floor always clears it. Only in between is the exact count in doubt.\n      const length =\n        typeof input === "string" && units >= def.minimum && units < def.minimum * 2\n          ? util.codePointLength(input)\n          : units;\n\n      if (length >= def.minimum) return;\n      const origin = util.getLengthableOrigin(input);\n      payload.issues.push({\n        origin,\n        code: "too_small",\n        minimum: def.minimum,\n        inclusive: true,\n        input,\n        inst,\n        continue: !def.abort,\n      });\n    };\n  }\n);\n===END_SEGMENT $ZodCheckMinLength===\n===SEGMENT codePointLength===\nexport function codePointLength(str: string): number {\n  const units = str.length;\n  if (!highSurrogate.test(str)) return units;\n  let count = units;\n  for (let i = 0; i < units - 1; i++) {\n    if ((str.charCodeAt(i) & 0xfc00) === 0xd800 && (str.charCodeAt(i + 1) & 0xfc00) === 0xdc00) {\n      count--;\n      i++;\n    }\n  }\n  return count;\n}\n===END_SEGMENT codePointLength===',
}


class ScriptedExpansionTeacher:
    """Deterministic test-only teacher for the ten approved targets."""

    mode = "offline-fixture"
    model = ex.EXPECTED_SCHOOL_MODEL
    expected_model = ex.EXPECTED_SCHOOL_MODEL

    def __init__(
        self,
        specs,
        *,
        max_calls=120,
        bad_l1_atomicity=(),
        wrong_l2=(),
        wrong_l3=(),
    ):
        self.specs = {spec.task_id: spec for spec in specs}
        self.calls = []
        self.task_call_limits = {}
        self.max_calls = max_calls
        self.bad_l1_atomicity = set(bad_l1_atomicity)
        self.wrong_l2 = set(wrong_l2)
        self.wrong_l3 = set(wrong_l3)

    def task_used(self, task_id):
        return sum(1 for call in self.calls if call["task_id"] == task_id)

    def usage(self):
        by = {}
        for call in self.calls:
            key = (call["role"], call["task_id"])
            by[key] = by.get(key, 0) + 1
        return {
            "attempts": len(self.calls),
            "logical_ok": len(self.calls),
            "total_tokens_reported": 0,
            "by_role_task": [
                {"role": role, "task_id": task_id, "attempts": count,
                 "tokens": 0, "errors": 0}
                for (role, task_id), count in sorted(by.items())
            ],
            "max_calls": self.max_calls,
            "remaining": max(0, self.max_calls - len(self.calls)),
        }

    def call(self, *, call_id, role, task_id, node_id, invocation_id,
             system, visible, output_schema):
        if len(self.calls) >= self.max_calls:
            raise ex.SchoolBudgetExhausted(
                f"school call budget exhausted ({len(self.calls)}/{self.max_calls})"
            )
        limit = self.task_call_limits.get(task_id)
        if limit is not None:
            used = self.task_used(task_id)
            if used >= limit:
                raise ex.SchoolBudgetExhausted(
                    f"school task call budget exhausted ({used}/{limit})"
                )
        call = {
            "call_id": call_id, "role": role, "task_id": task_id,
            "node_id": node_id, "system": system, "visible": canonical(visible),
        }
        self.calls.append(call)
        spec = self.specs[task_id]
        if role == "L1":
            data = self._l1(spec, visible, call_id)
        elif role == "L2":
            data = self._l2(spec, visible, call_id)
        else:
            data = self._l3(spec, visible, call_id)
        call["response"] = copy.deepcopy(data)
        return {"data": data, "usage": {"total_tokens": 10}}

    @staticmethod
    def _atomic(flag):
        if flag:
            return {
                "local_responsibility": "One local responsibility",
                "bounded_context": "Bounded by the node contract",
                "separable_contract": "Explicit input/output contract",
                "independently_verifiable": "Checked by a local public check",
            }
        return {
            "local_responsibility": None, "bounded_context": None,
            "separable_contract": None, "independently_verifiable": None,
        }

    @staticmethod
    def _needs_null_fix(visible):
        text = str(visible.get("previous_rejection", ""))
        return (
            "null" in text
            and all(f"atomicity.{field}" in text for field in (
                "local_responsibility", "bounded_context",
                "separable_contract", "independently_verifiable",
            ))
        )

    def _l1(self, spec, visible, call_id):
        target = visible["target"]
        guide = visible["required_structure"]
        if visible["stage"] == "root":
            children = []
            ids = {req["role"]: req["role"] for req in guide["required_children"]}
            for req in guide["required_children"]:
                role = req["role"]
                node_id = role
                if role == "analysis":
                    goal = "Self-contained analysis stage that produces a summary for the local target."
                elif role == "implement":
                    goal = (
                        f"Implement {spec.code_function_name} and produce the code artifact. "
                        + spec.code_contract
                    )
                else:
                    goal = "Resolve the exact commit_id fact for the target and return identity_facts."
                dependencies = []
                for dep in req.get("depends_on", []):
                    producer_role = dep.get("producer_role", dep.get("producer_id"))
                    dependencies.append({
                        "producer_id": ids[producer_role],
                        "output_port": dep["output_port"],
                        "input_port": dep["input_port"],
                        "obligation_id": dep["obligation_id"],
                        "acceptance_check": dep.get("acceptance_check", req["acceptance_check"]),
                        "purpose": dep.get("purpose", "consume the verified local output"),
                    })
                fill_atomicity = bool(req["atomic"])
                if (role == "analysis" and spec.task_id in self.bad_l1_atomicity
                        and not self._needs_null_fix(visible)):
                    fill_atomicity = True
                children.append({
                    "node_id": node_id,
                    "goal": goal,
                    "scope": {
                        "reads": list(target["scope"]["reads"]),
                        "writes": list(req["writes"]),
                    },
                    "constraints": list(target["constraints"]),
                    "inputs": copy.deepcopy(req["inputs"]),
                    "outputs": copy.deepcopy(req["outputs"]),
                    "dependencies": dependencies,
                    "obligations": [{
                        "obligation_id": req["local_obligation"],
                        "requirement": "Verify the local output for " + role,
                        "checks": [req["acceptance_check"]],
                    }],
                    "acceptance": [{
                        "check_id": req["acceptance_check"],
                        "method": "Run the node-local independent check",
                        "input_ports": [dep["input_port"] for dep in dependencies],
                    }],
                    "atomicity": self._atomic(fill_atomicity),
                })
            return {
                "children": children,
                "assignments": [{
                    "obligation_id": guide["root_obligation"],
                    "mode": "AND",
                    "children": [child["node_id"] for child in children],
                }],
            }
        children = []
        for req in guide["required_outputs"]:
            port = req["port"]
            goal = (
                f"Compute output port `{port}`. {req['goal']} {req['question']} "
                "Return JSON with keys exactly: "
                + ", ".join(req["required_json_keys"]) + "."
            )
            children.append({
                "node_id": "leaf-" + port,
                "goal": goal,
                "scope": {"reads": list(target["scope"]["reads"]), "writes": []},
                "constraints": list(target["constraints"]),
                "inputs": [],
                "outputs": [{"name": port, "kind": "string"}],
                "dependencies": [],
                "obligations": [{
                    "obligation_id": req["local_obligation"],
                    "requirement": f"Verify {port} against its independent public check",
                    "checks": [req["acceptance_check"]],
                }],
                "acceptance": [{
                    "check_id": req["acceptance_check"],
                    "method": "Evaluate the public question independently",
                    "input_ports": [],
                }],
                "atomicity": self._atomic(True),
            })
        child_ids = [child["node_id"] for child in children]
        return {
            "children": children,
            "assignments": [{
                "obligation_id": obligation["obligation_id"],
                "mode": obligation["mode"],
                "children": list(child_ids),
            } for obligation in guide["parent_obligations"]],
        }

    def _l2(self, spec, visible, call_id):
        ports = visible["goal"]["outputs"]
        checks = visible["goal"]["checks"]
        feedback = visible.get("feedback") or {}
        if "code" in ports:
            return {
                "kind": "local_plan",
                "payload": {
                    "steps": [{
                        "action": f"Implement {spec.code_function_name} from verified inputs.",
                        "check": checks[0],
                    }]
                },
            }
        port = next(iter(ports))
        if port == "identity_facts":
            gap = feedback.get("gap_response")
            if not gap:
                return {
                    "kind": "gap",
                    "payload": {
                        "question": "What is the exact full commit id?",
                        "input_port": "commit_id",
                    },
                }
            fact = gap["facts"][spec.l0_project_fact]
            return {
                "kind": "binding",
                "payload": {
                    "outputs": {
                        port: {
                            "kind": "string",
                            "value": json.dumps({"commit_id": fact}, sort_keys=True),
                        }
                    }
                },
            }
        leaf = spec.analysis_by_port[port]
        expected = copy.deepcopy(leaf.expected)
        if spec.task_id in self.wrong_l2 and not feedback.get("checks"):
            expected = {"wrong": True}
        return {
            "kind": "binding",
            "payload": {
                "outputs": {
                    port: {
                        "kind": "string",
                        "value": json.dumps(expected, sort_keys=True, ensure_ascii=False),
                    }
                }
            },
        }

    def _l3(self, spec, visible, call_id):
        if spec.task_id in self.wrong_l3 and call_id.endswith("attempt-1"):
            if spec.target_id == "RS-FD-02":
                content = "pub fn basename(path: &Path) -> &OsStr {\n    path.as_os_str()\n}"
            else:
                content = "broken candidate"
        else:
            content = REFERENCE_CANDIDATES[spec.target_id]
        return {
            "artifact_kind": spec.code_artifact_kind,
            "content": content,
            "notes": "scripted offline candidate",
        }


class BudgetFakeTeacher:
    mode = "offline-budget"
    model = ex.EXPECTED_SCHOOL_MODEL
    expected_model = ex.EXPECTED_SCHOOL_MODEL

    def __init__(self, max_calls):
        self.max_calls = max_calls
        self.calls = []
        self.task_call_limits = {}

    def task_used(self, task_id):
        return sum(1 for item in self.calls if item["task_id"] == task_id)

    def consume(self, task_id, count):
        for index in range(count):
            if len(self.calls) >= self.max_calls:
                raise ex.SchoolBudgetExhausted("global budget exhausted")
            limit = self.task_call_limits.get(task_id)
            if limit is not None and self.task_used(task_id) >= limit:
                raise ex.SchoolBudgetExhausted("task budget exhausted")
            self.calls.append({"task_id": task_id, "role": "L3", "index": index})

    def usage(self):
        by = {}
        for item in self.calls:
            by.setdefault((item["role"], item["task_id"]), 0)
            by[(item["role"], item["task_id"])] += 1
        return {
            "attempts": len(self.calls),
            "logical_ok": len(self.calls),
            "total_tokens_reported": 0,
            "by_role_task": [
                {"role": role, "task_id": task_id, "attempts": count, "tokens": 0, "errors": 0}
                for (role, task_id), count in sorted(by.items())
            ],
            "max_calls": self.max_calls,
            "remaining": max(0, self.max_calls - len(self.calls)),
        }


class Exp10ExpansionTrialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.toolchains = ex.ToolchainRegistry()
        cls.probe = cls.toolchains.probe_all()
        cls.records = ex.load_target_records()
        cls.specs = ex.build_expansion_specs(cls.records, toolchains=cls.toolchains)
        cls.by_id = {spec.target_id: spec for spec in cls.specs}

    def test_lone_surrogate_round_trips_through_school_request_and_store(self):
        spec = self.by_id["TS-ZOD-02"]
        scripted = ScriptedExpansionTeacher([spec])
        original_case = next(
            case for case in spec.public_cases if case["name"] == "codepoint_lone_surrogate"
        )
        self.assertEqual(original_case["text"], "\ud83d")
        self.assertEqual(original_case["expected"], 1)
        notes = "教师诊断：\ud83d；emoji 😀"
        l3_messages = []

        def dispatch(request):
            message = json.loads(request.content.decode("utf-8"))["messages"][1]["content"]
            visible = json.loads(message)
            role = visible.get("role", "L2")
            if role == "L3":
                l3_messages.append(message)
            result = scripted.call(
                call_id=f"fixture:{len(scripted.calls)}", role=role,
                task_id=spec.task_id, node_id=None, invocation_id=None,
                system="", visible=visible, output_schema={},
            )
            if role == "L3":
                result["data"]["notes"] = notes
            return httpx.Response(200, json={
                "model": ex.EXPECTED_SCHOOL_MODEL,
                "choices": [{"message": {"content": json.dumps(result["data"], ensure_ascii=True)}}],
            })

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            with self.assertRaisesRegex(ValueError, "sensitive payload quarantined"):
                store.artifact({"notes": "\ud83d" + "sk-" + "a" * 20})
            teacher = ex.SchoolNodeClient(
                store, run_id="exp10-surrogate", max_calls=12,
                environ={
                    "UNIVERSITY_MODEL": ex.EXPECTED_SCHOOL_MODEL,
                    "UNIVERSITY_BASE_URL": "https://school.example.invalid/v1",
                },
                transport=httpx.MockTransport(dispatch),
            )
            runner = ex.ExpansionRunner(
                store, run_id="exp10-surrogate", teacher=teacher, toolchains=self.toolchains,
            )
            summary = runner.run_all([spec])
            result = summary["tasks"][0]
            self.assertEqual(result["final_state"], "PASS", result.get("error"))
            self.assertEqual(result["oracle"]["status"], "PASS")
            self.assertEqual(len(l3_messages), 1)
            self.assertIn(r"\ud83d", l3_messages[0])
            wire_cases = json.loads(l3_messages[0])["public_local_cases"]
            wire_case = next(case for case in wire_cases if case["name"] == original_case["name"])
            self.assertEqual(wire_case, {
                "name": original_case["name"], "kind": original_case["kind"], "text": "\ud83d",
            })

            call = next(row for row in store.records("raw") if row["role"] == "L3")
            self.assertEqual(store.read(call["request_ref"])["visible"]["public_local_cases"], wire_cases)
            self.assertEqual(store.read(call["response_ref"])["notes"], notes)
            response_path = Path(directory) / "artifacts" / (call["response_ref"] + ".json")
            self.assertIn(r"\ud83d", response_path.read_text(encoding="utf-8"))
            self.assertEqual(store.artifact(store.read(call["response_ref"])), call["response_ref"])
            work = next(work for work in runner.l3.works(spec.task_id) if work["local_verification"] == "PASS")
            candidate = store.read(work["patch_refs"][0])
            self.assertEqual(candidate["notes"], notes)

    def test_public_compile_feedback_reaches_l2_and_l3(self):
        variants = {
            "JA01": (
                "public LazilyParsedNumber(String value, boolean",
                "private LazilyParsedNumber(String value, boolean",
            ),
            "TS-ZOD-01": ("regexes.nanoidOfLength(def.length)", "nanoidOfLength(def.length)"),
            "TS-ZOD-02": ("inst._zod.def.when ??= _whenHasLength;", "_whenHasLength(inst, () => true);"),
        }
        for target_id, (before, after) in variants.items():
            with self.subTest(target=target_id), tempfile.TemporaryDirectory() as directory:
                spec = self.by_id[target_id]
                teacher = ScriptedExpansionTeacher([spec])
                reference = REFERENCE_CANDIDATES[target_id]
                broken = reference.replace(before, after, 1)
                self.assertNotEqual(reference, broken)
                real_l3 = teacher._l3

                def respond(spec, visible, call_id):
                    data = real_l3(spec, visible, call_id)
                    if call_id.endswith("attempt-1"):
                        data["content"] = broken
                    return data

                store = Store(directory)
                runner = ex.ExpansionRunner(
                    store, run_id="exp10-public-feedback", teacher=teacher, toolchains=self.toolchains,
                )
                with patch.object(teacher, "_l3", side_effect=respond):
                    summary = runner.run_all([spec])
                result = summary["tasks"][0]
                self.assertEqual(result["final_state"], "PASS", result.get("error"))
                l3 = [json.loads(call["visible"]) for call in teacher.calls if call["role"] == "L3"]
                self.assertEqual(len(l3), 2)
                self.assertNotIn("previous_public_check", l3[0])
                feedback = l3[1]["previous_public_check"]
                self.assertEqual(feedback["verdict"], "FAIL")
                self.assertEqual(feedback["compile"]["status"], "FAIL")
                self.assertEqual(feedback["total"], len(spec.public_cases))
                self.assertTrue(feedback["failures"])
                l2 = [json.loads(call["visible"]) for call in teacher.calls if call["role"] == "L2"]
                flow = next(call["feedback"]["independent_failure"] for call in l2
                            if "independent_failure" in (call.get("feedback") or {}))
                self.assertEqual(flow["facts"]["result"], feedback)
                shown = canonical(l2 + l3)
                for case in spec.hidden_cases:
                    self.assertNotIn(case["name"], shown)
                for token in spec.hidden_tokens:
                    self.assertNotIn(token, shown)
                if target_id == "JA01":
                    self.assertIn("Generated Java harness could not compile", canonical(feedback))
                    self.assertNotIn("ExpansionHarness.java", shown)
                    self.assertNotIn('new LazilyParsedNumber(\\"42\\", true)', shown)
                    self.assertIn("public constructors", l3[0]["trial_implementation_contract"])
                else:
                    error = next(item for item in feedback["candidate_locations"]
                                 if ("TS2304" if target_id == "TS-ZOD-01" else "TS2554") in item["message"])
                    segment = "$ZodNanoID" if target_id == "TS-ZOD-01" else "$ZodCheckMinLength"
                    self.assertEqual(error["segment"], segment)
                    segments, parse_error = ex._parse_segments(broken, spec.segment_names)
                    self.assertIsNone(parse_error)
                    self.assertIn(after, segments[segment].splitlines()[error["segment_line"] - 1])
                    self.assertIn(after, error["source_line"])
                    self.assertGreater(error["line"], error["segment_line"])
                for case in l3[1]["public_local_cases"]:
                    self.assertFalse({"expected", "pattern", "match", "accept", "expect_issues"} & case.keys())

    def test_near_miss_contracts_and_oracle_rejection(self):
        variants = (
            ("JA02", '"Number has unsupported scale: " + s',
             '"Number scale too large: " + decimal.scale()', "Number has unsupported scale:", 9, 10),
            ("PY-01", "        if file is None:\n            return\n", "",
             "If that helper returns None, return immediately", 12, 13),
        )
        for target_id, before, after, requirement, passed, total in variants:
            with self.subTest(target=target_id):
                spec = self.by_id[target_id]
                self.assertIn(requirement, spec.code_contract)
                implement = next(child for child in ex._expansion_guide_root(spec)["required_children"]
                                 if child["role"] == "implement")
                self.assertIn(requirement, implement["contract_requirement"])
                reference = REFERENCE_CANDIDATES[target_id]
                broken = reference.replace(before, after, 1)
                self.assertNotEqual(reference, broken)
                self.assertEqual(spec.validator.validate(spec, broken, public_only=True)["verdict"], "PASS")
                oracle = spec.oracle(broken, spec.oracle_context)
                self.assertEqual((oracle["status"], oracle["passed"], oracle["total"]), ("FAIL", passed, total))

    def test_public_feedback_reports_observed_value_without_expected_answer(self):
        spec = self.by_id["PY-01"]
        broken = REFERENCE_CANDIDATES["PY-01"].replace("file.write(out)", 'file.write("observed")')
        result = spec.validator.validate(spec, broken, public_only=True)
        result.update({"artifact_kind": spec.code_artifact_kind, "artifact_kind_matches": True})
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("expected=", result["failures"][0]["detail"])
        evidence = ex._public_check_evidence(spec, result)
        self.assertEqual(evidence["failures"][0]["detail"], "got='observed'")
        self.assertNotIn("expected=", canonical(evidence))

    def test_candidate_source_with_raw_surrogate_fails_public_check(self):
        spec = self.by_id["TS-ZOD-02"]
        marker = "===END_SEGMENT codePointLength==="
        content = REFERENCE_CANDIDATES[spec.target_id].replace(marker, "// \ud83d\n" + marker)
        self.assertIn("\ud83d", content)
        result = spec.validator.validate(spec, content, public_only=True)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["passed"], 0)
        self.assertIn("UTF-8", result["failures"][0]["detail"])

    def test_summary_and_stdout_round_trip_surrogate_diagnostic(self):
        diagnostic = "工具诊断：\ud83d"
        summary = {
            "run_id": "exp10-surrogate-summary",
            "tasks": [{"final_state": "FAILED", "error": diagnostic}],
            **ex.BOUNDARY,
        }
        with tempfile.TemporaryDirectory() as directory:
            summary_path = Path(directory) / "summary.json"
            with patch.object(ex, "run_trial", return_value=summary), patch("sys.stdout") as stdout:
                self.assertEqual(ex.main(["--summary-out", str(summary_path)]), 1)
            compact_text = stdout.write.call_args_list[0].args[0]
            compact_text.encode("utf-8")
            self.assertEqual(json.loads(compact_text)["tasks"][0]["error"], diagnostic)
            summary_text = summary_path.read_text(encoding="utf-8")
            self.assertIn(r"\ud83d", summary_text)
            self.assertEqual(json.loads(summary_text), summary)

    def test_target_manifest_selects_first_two_per_language_and_provenance(self):
        expected_ids = [
            "GO-01", "GO-02", "JA01", "JA02", "PY-01", "PY-02",
            "RS-FD-01", "RS-FD-02", "TS-ZOD-01", "TS-ZOD-02",
        ]
        self.assertEqual([record.target_id for record in self.records], expected_ids)
        self.assertEqual(len(self.specs), 10)
        approved = ex.load_approved_sources_text()
        for record, spec in zip(self.records, self.specs):
            with self.subTest(target=record.target_id):
                self.assertEqual(record.priority, 1 if record.target_id in expected_ids[::2] else 2)
                self.assertFalse(spec.task_id == "")
                self.assertEqual(spec.task_id, "exp10:" + record.target_id)
                self.assertIn(record.repo, approved)
                self.assertEqual(len(record.commit), 40)
                self.assertTrue(record.paths)
                self.assertIn(record.repo, spec.root_contract)
                self.assertTrue(spec.has_identity)
                self.assertEqual(spec.l0_project_fact, "commit_id")
                self.assertEqual(spec.l0_artifact_value["commit_id"], record.commit)
                self.assertEqual(len(spec.analysis), 2)
                self.assertTrue(spec.public_cases)
                self.assertTrue(spec.hidden_cases)
                self.assertTrue(spec.hidden_tokens)
                self.assertEqual(spec.training_eligible if hasattr(spec, "training_eligible") else False, False)
                visible_material = "\n".join([
                    spec.root_contract, spec.code_contract, spec.masked_skeleton,
                    canonical(ex._expansion_guide_root(spec)),
                ])
                for token in spec.hidden_tokens:
                    self.assertNotIn(token, visible_material)
                public_names = {case["name"] for case in spec.public_cases}
                hidden_names = {case["name"] for case in spec.hidden_cases}
                self.assertFalse(public_names & hidden_names)
                for name in hidden_names:
                    self.assertNotIn(name, visible_material)
        self.assertFalse(self.probe["training_eligible"])
        self.assertFalse(self.probe["production_enabled"])

    def test_guides_carry_complete_rd09_field_lessons_and_fix_feedback(self):
        for spec in self.specs:
            with self.subTest(target=spec.target_id):
                root_guide = ex._expansion_guide_root(spec)
                parent = Node(
                    "analysis",
                    "Self-contained analysis stage for the local target.",
                    Scope(spec.root_reads, ()),
                    ("check-summary",),
                    Atomicity(False, False, False, False, "pending recursive decomposition"),
                    parent_id="root",
                    constraints=spec.root_constraints,
                    obligations=(Obligation(
                        "analysis-duty", "Analyze the local target.",
                        checks=("check-summary",),
                    ),),
                )
                recursive = ex._expansion_guide_recursive(spec, parent)
                for guide in (root_guide, recursive):
                    types = guide["field_json_types"]
                    self.assertIn("atomicity", types)
                    self.assertIn("acceptance", types)
                    self.assertIn("dependency", types)
                    self.assertIn("assignment", types)
                    self.assertIn("JSON null", types["atomicity"]["local_responsibility"])
                    self.assertIn("JSON null", types["atomicity"]["bounded_context"])
                    self.assertIn("non-empty JSON string", types["atomicity"]["bounded_context"])
                    self.assertIn("ONLY names declared", types["acceptance"]["input_ports"])
                    self.assertIn("use [] when inputs is []", types["acceptance"]["input_ports"])
                    self.assertIn("consumer child's own check_id", types["dependency"]["acceptance_check"])
                    self.assertIn("AND", types["assignment"]["mode"])
                    self.assertIn("OR", types["assignment"]["mode"])
                    self.assertIn("JSON array", types["assignment"]["children"])
                    self.assertIn("unique", guide["acceptance_coverage_rule"])
                    self.assertIn("input_ports", guide["acceptance_coverage_rule"])
                    self.assertIn("subset", guide["acceptance_coverage_rule"])
                    self.assertIn("fix:", guide["feedback_fix_rule"])
                    self.assertIn("exact field", guide["feedback_fix_rule"])
                    self.assertIn("null", guide["atomicity_rule"])
                    self.assertIn("non-empty string", guide["atomicity_rule"])
                    for field in ex._ATOMICITY_FIELDS:
                        self.assertIn(field, guide["atomicity_rule"])
                system = ex.ROLE_SYSTEM_PROMPTS["L1"]
                for token in (
                    "JSON null", "non-empty", "unique", "check_id", "input_ports",
                    "subset of that same child's declared inputs", "fix:", "field_json_types",
                ):
                    self.assertIn(token, system)
        # Field-level corrections are executable, not raw validator echoes.
        explicit_fix = ex._ensure_field_fix(
            "analysis stage must be non-atomic so it can be recursively decomposed: "
            "set the analysis child's atomicity fields to null", stage="root",
        )
        self.assertIn("fix:", explicit_fix)
        self.assertIn("JSON null", explicit_fix)
        self.assertIn("atomicity.local_responsibility", explicit_fix)
        spec = self.by_id["GO-01"]
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            teacher = ScriptedExpansionTeacher(self.specs)
            runner = ex.ExpansionRunner(
                store, run_id="exp10-guide-check", teacher=teacher, toolchains=self.toolchains,
            )
            runner.queue.create_graph(spec.task_id, (ex._root_node(spec),))
            graph = runner.queue.graphs.load(spec.task_id)
            visible = runner._l1_visible_root(spec, graph)
            good = teacher._l1(spec, visible, "guide-root")
            self.assertIsInstance(good, dict)
            bad = copy.deepcopy(good)
            analysis = next(child for child in bad["children"] if child["node_id"] == "analysis")
            implement = next(child for child in bad["children"] if child["node_id"] == "implement")
            analysis["atomicity"] = teacher._atomic(True)
            analysis["acceptance"][0]["input_ports"] = ["summary"]
            implement["dependencies"][0]["acceptance_check"] = "check-summary"
            implement["acceptance"][0]["input_ports"] = ["code", "summary", "identity_facts"]
            root_node = ex._root_node(spec)
            joined = "; ".join(ex.rd09._precheck_root(bad, spec, root_node))
            for token in (
                "fix:", "analysis stage must be non-atomic", "null",
                "atomicity.local_responsibility", "input_ports",
                "not declared in that child's inputs", "dependencies[].acceptance_check",
                "check-summary", "check-code", "never the producer's",
            ):
                self.assertIn(token, joined)
            bad_recursive = teacher._l1(
                spec, {
                    "stage": "analysis", "target": visible["target"],
                    "required_structure": ex._expansion_guide_recursive(spec, parent),
                }, "guide-analysis",
            )
            for child in bad_recursive["children"]:
                child["inputs"] = [{"name": "task-input", "kind": "string"}]
                child["acceptance"][0]["input_ports"] = [child["outputs"][0]["name"]]
            joined_recursive = "; ".join(ex.rd09._precheck_analysis(bad_recursive, spec, parent))
            for token in ("fix:", "must have no inputs", "set inputs to []", "input_ports"):
                self.assertIn(token, joined_recursive)
            for child in bad_recursive["children"]:
                child["inputs"] = []
                child["acceptance"][0]["input_ports"] = [child["outputs"][0]["name"]]
            joined_port = "; ".join(ex.rd09._precheck_analysis(bad_recursive, spec, parent))
            for token in (
                "not declared in that child's inputs []", "use [] when inputs is []", "fix:",
            ):
                self.assertIn(token, joined_port)
            correction = ex.rd09._validator_correction(
                "dependency input must be exercised by its acceptance check", "root",
            )
            for token in ("fix:", "acceptance_check", "check-code", "input_ports"):
                self.assertIn(token, correction)

    def test_reference_candidates_pass_each_language_validator(self):
        for spec in self.specs:
            with self.subTest(target=spec.target_id):
                candidate = REFERENCE_CANDIDATES[spec.target_id]
                public = spec.validator.validate(spec, candidate, public_only=True)
                oracle = spec.validator.validate(spec, candidate, public_only=False)
                self.assertEqual(public["verdict"], "PASS", public)
                self.assertEqual(public["passed"], public["total"])
                self.assertEqual(public["compile"]["status"], "PASS")
                self.assertEqual(public["toolchain"]["status"], "READY")
                self.assertEqual(oracle["verdict"], "PASS", oracle)
                self.assertEqual(oracle["passed"], oracle["total"])
                self.assertGreater(oracle["total"], public["total"])
        broken = {
            "GO-01": "func ExactArgs(n int) PositionalArgs { return nil }",
            "JA01": "package com.google.gson.internal; public final class LazilyParsedNumber {}",
            "PY-01": "def echo(message=None, file=None, nl=True, err=False, color=None):\n    return None\n",
            "RS-FD-02": "pub fn basename(path: &Path) -> &OsStr {\n    path.as_os_str()\n}",
            "TS-ZOD-01": (
                "===SEGMENT nanoidOfLength===\n"
                "export function nanoidOfLength(length: number): RegExp { return /^x$/; }\n"
                "===END_SEGMENT nanoidOfLength===\n"
                "===SEGMENT $ZodNanoID===\n"
                "export const $ZodNanoID: core.$constructor<$ZodNanoID> = "
                "core.$constructor(\"$ZodNanoID\", (inst, def): void => {});\n"
                "===END_SEGMENT $ZodNanoID==="
            ),
        }
        for target_id, candidate in broken.items():
            spec = self.by_id[target_id]
            with self.subTest(broken=target_id):
                result = spec.validator.validate(spec, candidate, public_only=True)
                self.assertEqual(result["verdict"], "FAIL", result)

    def test_ten_target_offline_pipeline_end_to_end(self):
        teacher = ScriptedExpansionTeacher(
            self.specs,
            bad_l1_atomicity={"exp10:GO-02"},
            wrong_l2={"exp10:PY-02"},
            wrong_l3={"exp10:RS-FD-02"},
        )
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "store")
            runner = ex.ExpansionRunner(
                store, run_id="exp10-offline-test", teacher=teacher,
                toolchains=self.toolchains,
            )
            summary = runner.run_all(self.specs)
            with store.connect() as db:
                l3_rows = db.execute(
                    "SELECT training_eligible, production_enabled FROM l3_comp_work"
                ).fetchall()
                l2_rows = db.execute(
                    "SELECT receipt FROM l2_reason_submissions"
                ).fetchall()
        self.assertEqual(len(summary["tasks"]), 10)
        self.assertFalse(summary["training_eligible"])
        self.assertFalse(summary["production_enabled"])
        self.assertFalse(summary["formal_export_allowed"])
        self.assertEqual(summary["max_school_calls"], 120)
        self.assertEqual(summary["per_task_school_call_limit"], 12)
        self.assertTrue(l3_rows)
        self.assertTrue(l2_rows)
        self.assertTrue(all(tuple(row) == (0, 0) for row in l3_rows))
        self.assertTrue(all(
            json.loads(row[0]).get("training_eligible") is False
            and json.loads(row[0]).get("production_enabled") is False
            for row in l2_rows
        ))
        hidden_case_names = {
            case["name"] for spec in self.specs for case in spec.hidden_cases
        }
        for spec in self.specs:
            result = next(row for row in summary["tasks"] if row["task_id"] == spec.task_id)
            with self.subTest(target=spec.target_id):
                self.assertEqual(result["final_state"], "PASS", result.get("error"))
                self.assertIsNone(result.get("error"))
                self.assertEqual(result["oracle"]["status"], "PASS")
                self.assertEqual(result["oracle"]["passed"], result["oracle"]["total"])
                self.assertGreaterEqual(result["node_count"], 6)
                self.assertEqual(result["max_depth"], 2)
                self.assertTrue(result["has_second_level_recursion"])
                self.assertEqual(len(result["l0_requests"]), 1)
                self.assertEqual(result["l0_requests"][0]["status"], "WOKEN")
                self.assertEqual(len(result["l0_responses"]), 1)
                self.assertEqual(result["visibility_audit"]["status"], "PASS")
                self.assertTrue(result["composition_orders"])
                self.assertEqual(result["composition_orders"][-1]["status"], "PASS")
                self.assertLessEqual(teacher.task_used(spec.task_id), 12)
                self.assertLessEqual(result["school_call_allocation"], 12)
        self.assertLessEqual(summary["school_usage"]["attempts"], 120)
        # The scripted teacher also proves the L1 retry, L2 feedback round,
        # L0 wake-up, and L3 public failure flowback paths.
        go02_calls = [call for call in teacher.calls if call["task_id"] == "exp10:GO-02"]
        self.assertEqual(sum(1 for call in go02_calls if call["role"] == "L1"), 3)
        root_calls = [
            call for call in go02_calls
            if call["role"] == "L1" and json.loads(call["visible"])["stage"] == "root"
        ]
        self.assertEqual(len(root_calls), 2)
        self.assertIn("previous_rejection", json.loads(root_calls[1]["visible"]))
        rejection = json.loads(root_calls[1]["visible"])["previous_rejection"]
        self.assertIn("null", rejection)
        self.assertIn("fix:", rejection)
        py02 = next(row for row in summary["tasks"] if row["target_id"] == "PY-02")
        self.assertTrue(any(
            item["node_id"] != "identity" and item["rounds"] >= 2
            for item in py02["l2_multi_round_nodes"]
        ))
        py02_l2_feedback = [
            check["observation"]
            for call in teacher.calls
            if call["task_id"] == "exp10:PY-02" and call["role"] == "L2"
            for check in ((json.loads(call["visible"]).get("feedback") or {}).get("checks") or {}).values()
            if check["verdict"] == "FAIL"
        ]
        self.assertTrue(any("fix: supply missing fields" in observation for observation in py02_l2_feedback))
        self.assertNotIn("one two", " ".join(py02_l2_feedback))
        rs02 = next(row for row in summary["tasks"] if row["target_id"] == "RS-FD-02")
        self.assertTrue(any(
            work["status"] == "FAILED" and work["local_verification"] == "FAIL"
            for work in rs02["l3_works"]
        ))
        self.assertTrue(any(
            flow["target_role"] == "L2" and flow["node_id"] == "implement"
            for flow in rs02["l3_flowbacks"]
        ))
        for call in teacher.calls:
            spec = self.by_id[call["task_id"].split("exp10:", 1)[1]]
            for token in spec.hidden_tokens:
                self.assertNotIn(token, call["visible"])
                self.assertNotIn(token, call["system"])
            for name in hidden_case_names:
                self.assertNotIn(name, call["visible"])
            self.assertNotIn("hidden_cases", call["visible"])
            self.assertNotIn("oracle", call["visible"].lower())

    def test_rolling_budget_reservation_and_per_task_cap_12(self):
        self.assertEqual(ex.plan_task_allocation(120, 10, 0), 12)
        self.assertEqual(ex.plan_task_allocation(100, 10, 0), 10)
        self.assertEqual(ex.plan_task_allocation(93, 9, 0), 12)
        self.assertEqual(ex.plan_task_allocation(80, 10, 0), 8)
        self.assertEqual(ex.plan_task_allocation(60, 10, 0), 6)
        self.assertEqual(ex.plan_task_allocation(120, 10, 10), 2)
        self.assertEqual(ex.plan_task_allocation(120, 10, 12), 0)
        teacher = BudgetFakeTeacher(max_calls=100)
        desired = [5, 5, 5, 5, 5, 5, 5, 5, 12, 12]
        with tempfile.TemporaryDirectory() as directory:
            runner = ex.ExpansionRunner(
                Store(directory), run_id="exp10-budget-test", teacher=teacher,
                toolchains=self.toolchains,
            )

            def fake_run_task(spec):
                target_index = [row.target_id for row in self.records].index(spec.target_id)
                limit = teacher.task_call_limits[spec.task_id]
                room = limit - teacher.task_used(spec.task_id)
                wanted = desired[target_index]
                try:
                    teacher.consume(spec.task_id, min(wanted, room))
                except ex.SchoolBudgetExhausted as error:
                    return {"task_id": spec.task_id, "final_state": "NOT_RUN_BUDGET", "error": str(error)}
                return {"task_id": spec.task_id, "final_state": "PASS", "error": None}

            runner.run_task = fake_run_task
            summary = runner.run_all(self.specs)
        allocations = [row["school_call_allocation"] for row in summary["tasks"]]
        self.assertEqual(allocations[0], 10)
        self.assertTrue(all(value <= 12 for value in allocations))
        self.assertEqual(allocations[1:], [12] * 9)
        self.assertEqual(teacher.task_call_limits, {})
        self.assertEqual([teacher.task_used(row["task_id"]) for row in summary["tasks"]],
                         [5, 5, 5, 5, 5, 5, 5, 5, 12, 12])
        self.assertEqual(teacher.usage()["attempts"], 64)

    def test_toolchain_probe_preflight_and_closed_boundaries(self):
        self.assertEqual(self.probe["status"], "READY")
        tools = self.probe["toolchains"]
        self.assertIn("1.26", tools["go"]["version"])
        self.assertIn("21", tools["java"]["version"])
        self.assertTrue(tools["typescript"]["version"].startswith("v22."))
        self.assertTrue(tools["typescript"]["tsc_version"].startswith("Version 5.9"))
        self.assertTrue(tools["rust"]["version"].startswith("1.75"))
        self.assertTrue(tools["python"]["version"].startswith("3."))
        with tempfile.TemporaryDirectory() as directory:
            summary = ex.run_trial(
                store_root=Path(directory) / "store",
                run_id="exp10-preflight",
                environ={"UNIVERSITY_MODEL": ex.EXPECTED_SCHOOL_MODEL},
                max_school_calls=120,
                preflight_only=True,
            )
        self.assertEqual(summary["toolchains"]["status"], "READY")
        self.assertEqual(len(summary["targets"]), 10)
        self.assertEqual(summary["max_school_calls"], 120)
        self.assertEqual(summary["per_task_school_call_limit"], 12)
        self.assertFalse(summary["training_eligible"])
        self.assertFalse(summary["production_enabled"])
        self.assertFalse(summary["formal_export_allowed"])
        self.assertEqual(summary["preflight"]["status"], "BLOCKED")
        self.assertEqual(summary["preflight"]["mode"], "school-live")

    def test_static_no_network_secret_pilot_names_or_asserts(self):
        source = Path(ex.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\b(flatten|chain|from_iterable)\b", source))
        self.assertIsNone(re.search(r"^[ \t]*assert[ \t]", source, re.M))
        for token in ("UNIVERSITY_", "api_key", "configs/.env", "load_dotenv", "urllib", "socket"):
            self.assertNotIn(token, source)
        self.assertFalse(ex.BOUNDARY["training_eligible"])
        self.assertFalse(ex.BOUNDARY["production_enabled"])
        self.assertFalse(ex.BOUNDARY["formal_export_allowed"])
        self.assertEqual(ex.PER_TASK_SCHOOL_CALL_LIMIT, 12)


if __name__ == "__main__":
    unittest.main()
