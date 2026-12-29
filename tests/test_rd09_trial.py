"""Offline acceptance for the RD-09 trial runner and school-client guards.

No real network calls are made here.  The scripted teacher is test-only and
exercises the real RD-09 orchestration, RD-01..07 public interfaces, visibility
checks, L0 recovery, L3 flowback, and deterministic composition.
"""

from __future__ import annotations

import ast
import copy
import inspect
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import httpx

from data_factory.common.schema import ROOT, canonical, digest, parse
from data_factory.common.storage import Store
from data_factory.rd09_trial import (
    EXPECTED_SCHOOL_MODEL,
    ROLE_SYSTEM_PROMPTS,
    SchoolNetworkBlocked,
    L1_SCHEMA,
    L3_RESPONSE_SCHEMA,
    SchoolBudgetExhausted,
    SchoolCallError,
    SchoolModelGuardError,
    SchoolNodeClient,
    TrialRunner,
    _guide_recursive,
    _guide_root,
    _local_git_region_check,
    _oracle_fim,
    _oracle_git_region,
    _precheck_analysis,
    _precheck_root,
    _root_node,
    _validator_correction,
    build_task_specs,
)
from data_factory.node_graph import Atomicity, Node, Obligation, Scope


def _original_remove_trailing_commas_source() -> str:
    source = (ROOT / "data_factory" / "common" / "repair_json.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    node = next(
        item for item in tree.body
        if isinstance(item, ast.FunctionDef) and item.name == "remove_trailing_commas"
    )
    return "\n".join(source.splitlines()[node.lineno - 1:node.end_lineno])


def _committed_git_region() -> str:
    commit = "2add41a55bde9489108f987df8442ea8ae54cddb"
    source = subprocess.check_output(
        ["git", "show", f"{commit}:data_factory/l2_ndt_experiment.py"],
        cwd=ROOT, text=True,
    )
    lines = source.splitlines()
    start = next(i for i, line in enumerate(lines) if "l1_outcomes[task['id']] = outcome" in line)
    end = next(i for i, line in enumerate(lines) if i > start and "record['view'] = view" in line)
    return "\n".join(lines[start:end + 1])


# Test-only reference implementations for the three reused backend sources.
def ref_decode_uvarint_cursor(data, offset):
    if type(data) is not list:
        raise ValueError("data must be list")
    for item in data:
        if type(item) is not int or not 0 <= item <= 255:
            raise ValueError("bad byte")
    if type(offset) is not int or not 0 <= offset < len(data):
        raise ValueError("bad offset")
    value = 0
    position = offset
    for consumed in range(1, 6):
        if position >= len(data):
            raise ValueError("truncated")
        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << (7 * (consumed - 1))
        if not byte & 0x80:
            if consumed > 1 and byte == 0:
                raise ValueError("noncanonical")
            if value > 0xFFFFFFFF:
                raise ValueError("overflow")
            return [value, position]
    raise ValueError("too long")


def ref_build_canonical_csv_row(fields, quote_all):
    if type(fields) is not list or any(type(item) is not str for item in fields):
        raise ValueError("fields must be list[str]")
    if type(quote_all) is not bool:
        raise ValueError("quote_all must be bool")
    out = []
    for field in fields:
        if any(ch in field for ch in "\r\n\x00"):
            raise ValueError("forbidden control character")
        quoted = (
            quote_all or field == "" or field.startswith(" ") or field.endswith(" ")
            or "," in field or '"' in field
        )
        out.append('"' + field.replace('"', '""') + '"' if quoted else field)
    return ",".join(out)


def ref_acl_decision(principal, action, resource, rules):
    if any(type(value) is not str or not value for value in (principal, action, resource)):
        raise ValueError("principal/action/resource must be nonempty str")
    if type(rules) is not list:
        raise ValueError("rules must be list")
    allowed = False
    denied = False
    for rule in rules:
        if type(rule) is not dict:
            raise ValueError("rule must be dict")
        keys = {"principal", "action", "resource", "effect"}
        if "enabled" in rule:
            if type(rule["enabled"]) is not bool:
                raise ValueError("enabled must be bool")
            keys.add("enabled")
        if set(rule) != keys:
            raise ValueError("bad rule keys")
        for key in ("principal", "action", "resource"):
            if type(rule[key]) is not str or not rule[key]:
                raise ValueError("bad rule field")
        if rule["effect"] not in ("allow", "deny"):
            raise ValueError("bad effect")
        if rule.get("enabled", True) is False:
            continue
        if all(
            rule[key] == "*" or rule[key] == value
            for key, value in (("principal", principal), ("action", action), ("resource", resource))
        ):
            if rule["effect"] == "deny":
                denied = True
            else:
                allowed = True
    return allowed and not denied


REFERENCE_SOURCES = {
    "decode_uvarint_cursor": inspect.getsource(ref_decode_uvarint_cursor),
    "build_canonical_csv_row": inspect.getsource(ref_build_canonical_csv_row),
    "acl_decision": inspect.getsource(ref_acl_decision),
}


class ScriptedTeacher:
    """Deterministic test-only teacher used to drive the public runner offline."""

    mode = "offline-fixture"
    model = EXPECTED_SCHOOL_MODEL
    expected_model = EXPECTED_SCHOOL_MODEL

    def __init__(self, specs, *, bad_l1_tasks=(), wrong_l2_tasks=(), wrong_l3_tasks=(),
                 filled_analysis_atomicity_tasks=()):
        self.specs = {spec.task_id: spec for spec in specs}
        self.bad_l1_tasks = set(bad_l1_tasks)
        self.wrong_l2_tasks = set(wrong_l2_tasks)
        self.wrong_l3_tasks = set(wrong_l3_tasks)
        self.filled_analysis_atomicity_tasks = set(filled_analysis_atomicity_tasks)
        self.calls = []

    def usage(self):
        by_role = {}
        for call in self.calls:
            by_role[call["role"]] = by_role.get(call["role"], 0) + 1
        return {
            "attempts": len(self.calls),
            "logical_ok": len(self.calls),
            "total_tokens_reported": 0,
            "by_role_task": [
                {"role": role, "task_id": "*", "attempts": count, "tokens": 0, "errors": 0}
                for role, count in sorted(by_role.items())
            ],
            "max_calls": 60,
            "remaining": 60 - len(self.calls),
        }

    def call(self, *, call_id, role, task_id, node_id, invocation_id,
             system, visible, output_schema):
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
        elif role == "L3":
            data = self._l3(spec, visible, call_id)
        else:
            raise AssertionError("unknown role")
        call["response"] = copy.deepcopy(data)
        return {"data": data, "usage": {"total_tokens": 10}}

    @staticmethod
    def _has_analysis_null_fix(visible):
        text = str(visible.get("previous_rejection", ""))
        return (
            "null" in text
            and all(
                f"atomicity.{field}" in text
                for field in (
                    "local_responsibility", "bounded_context",
                    "separable_contract", "independently_verifiable",
                )
            )
        )

    def _atomic(self, flag):
        if flag:
            return {
                "local_responsibility": "One local responsibility",
                "bounded_context": "Bounded by the node contract",
                "separable_contract": "Explicit input/output contract",
                "independently_verifiable": "Checked by a local check",
            }
        return {
            "local_responsibility": None, "bounded_context": None,
            "separable_contract": None, "independently_verifiable": None,
        }

    def _l1(self, spec, visible, call_id):
        if visible["stage"] == "root":
            target = visible["target"]
            guide = visible["required_structure"]
            children = []
            ids = {req["role"]: req["role"] for req in guide["required_children"]}
            for requirement in guide["required_children"]:
                role = requirement["role"]
                node_id = role
                goal = {
                    "analysis": "Self-contained analysis stage that produces summary for the local task.",
                    "implement": (
                        f"Implement {spec.code_function_name} and produce code."
                        if spec.code_function_name else
                        "Reconstruct the projection gate using the visible parent L1 and digest context."
                    ),
                    "identity": "Obtain the exact commit_id fact and return identity_facts.",
                }[role]
                if (task_id_or(spec) in self.bad_l1_tasks and role == "analysis"
                        and not visible.get("revision_feedback")):
                    goal = "stage"
                dependencies = []
                for dep in requirement.get("depends_on", []):
                    dependencies.append({
                        "producer_id": ids[dep["producer_role"]],
                        "output_port": dep["output_port"],
                        "input_port": dep["input_port"],
                        "obligation_id": dep["obligation_id"],
                        "acceptance_check": dep.get(
                            "acceptance_check", requirement["acceptance_check"],
                        ),
                        "purpose": dep.get("purpose", "consume the verified local output"),
                    })
                fill_atomicity = bool(requirement["atomic"])
                if (role == "analysis"
                        and task_id_or(spec) in self.filled_analysis_atomicity_tasks):
                    fill_atomicity = not self._has_analysis_null_fix(visible)
                children.append({
                    "node_id": node_id,
                    "goal": goal,
                    "scope": {
                        "reads": list(target["scope"]["reads"]),
                        "writes": list(requirement["writes"]),
                    },
                    "constraints": list(target["constraints"]),
                    "inputs": copy.deepcopy(requirement["inputs"]),
                    "outputs": copy.deepcopy(requirement["outputs"]),
                    "dependencies": dependencies,
                    "obligations": [{
                        "obligation_id": requirement["local_obligation"],
                        "requirement": "Verify the local output for " + role,
                        "checks": [requirement["acceptance_check"]],
                    }],
                    "acceptance": [{
                        "check_id": requirement["acceptance_check"],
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
        # Recursive analysis stage.
        target = visible["target"]
        guide = visible["required_structure"]
        children = []
        for requirement in guide["required_outputs"]:
            port = requirement["port"]
            goal = (
                f"Compute output port `{port}`. {requirement['goal']} "
                f"{requirement['question']} Return JSON with keys exactly: "
                + ", ".join(requirement["required_json_keys"]) + "."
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
                    "obligation_id": requirement["local_obligation"],
                    "requirement": f"Verify {port} against its independent public check",
                    "checks": [requirement["acceptance_check"]],
                }],
                "acceptance": [{
                    "check_id": requirement["acceptance_check"],
                    "method": "Evaluate the public question independently",
                    "input_ports": [],
                }],
                "atomicity": self._atomic(True),
            })
        child_ids = [child["node_id"] for child in children]
        assignments = [
            {
                "obligation_id": obligation["obligation_id"],
                "mode": obligation["mode"],
                "children": list(child_ids),
            }
            for obligation in guide["parent_obligations"]
        ]
        return {"children": children, "assignments": assignments}

    def _l2(self, spec, visible, call_id):
        ports = visible["goal"]["outputs"]
        checks = visible["goal"]["checks"]
        feedback = visible.get("feedback") or {}
        if "code" in ports:
            return {
                "kind": "local_plan",
                "payload": {
                    "steps": [{
                        "action": f"Implement {spec.code_function_name or 'the local region'} from the verified input.",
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
            value = json.dumps({"commit_id": fact}, sort_keys=True)
            return {"kind": "binding", "payload": {
                "outputs": {port: {"kind": "string", "value": value}}
            }}
        leaf = spec.analysis_by_port[port]
        expected = copy.deepcopy(leaf.expected)
        if (task_id_or(spec) in self.wrong_l2_tasks
                and not (feedback.get("checks"))):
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
        wrong = task_id_or(spec) in self.wrong_l3_tasks and call_id.endswith("attempt-1")
        if spec.kind == "fim_masked":
            source = _original_remove_trailing_commas_source()
            if wrong:
                source = "def remove_trailing_commas(text):\n    return text, False\n"
        elif spec.kind == "git_history_masked":
            source = _committed_git_region()
            if wrong:
                source = "        l1_outcomes[task['id']] = outcome\n        record['view'] = view\n"
        else:
            source = REFERENCE_SOURCES[spec.code_function_name].replace("def ref_", "def ", 1)
            if wrong:
                source = f"def {spec.code_function_name}(*args, **kwargs):\n    return None\n"
        return {
            "artifact_kind": spec.code_artifact_kind,
            "content": source,
            "notes": "scripted offline candidate",
        }


def task_id_or(spec) -> str:
    return spec.task_id


def _r3_implement_goal(spec) -> str:
    if spec.code_function_name:
        return (
            f"Implement the complete top-level Python function `{spec.code_function_name}` "
            "with exact type checks, validation, error types, return values and immutability. "
            + spec.code_contract
        )
    return (
        "Reconstruct the minimal change to the frozen projection region using the visible "
        "parent excerpt; decide whether the L1 result was accepted and publish the digest only "
        "for a real accepted LW projection (record['view'] = view)."
    )


def _r3_root_proposal(spec, *, dependency_check="check-summary",
                      identity_dependency_check="check-identity_facts",
                      analysis_input_ports=(), implement_input_ports=None,
                      extra_constraint=None):
    """Build the exact root proposal shape observed in the r3 Store."""
    constraints = list(spec.root_constraints)
    if extra_constraint:
        constraints.append(extra_constraint)
    implement_inputs = [
        {"name": "summary", "kind": "string"},
        *([{"name": "identity_facts", "kind": "string"}] if spec.has_identity else []),
    ]
    if implement_input_ports is None:
        implement_input_ports = [item["name"] for item in implement_inputs]
    dependencies = [{
        "producer_id": "analysis",
        "output_port": "summary",
        "input_port": "summary",
        "obligation_id": "root-duty",
        "acceptance_check": dependency_check,
        "purpose": "Use the verified analysis summary in implementation.",
    }]
    child_ids = ["analysis", "implement"]
    children = [
        {
            "node_id": "analysis",
            "goal": (
                "Analyze the task requirements and produce a self-contained summary for "
                "implementation."
            ),
            "scope": {"reads": list(spec.root_reads), "writes": []},
            "constraints": list(constraints),
            "inputs": [],
            "outputs": [{"name": "summary", "kind": "string"}],
            "dependencies": [],
            "obligations": [{
                "obligation_id": "analysis-duty",
                "requirement": "Produce a self-contained analysis summary.",
                "checks": ["check-summary"],
            }],
            "acceptance": [{
                "check_id": "check-summary",
                "method": "Verify the summary output locally.",
                "input_ports": list(analysis_input_ports),
            }],
            "atomicity": {
                "local_responsibility": None, "bounded_context": None,
                "separable_contract": None, "independently_verifiable": None,
            },
        },
        {
            "node_id": "implement",
            "goal": _r3_implement_goal(spec),
            "scope": {"reads": list(spec.root_reads), "writes": list(spec.root_writes)},
            "constraints": list(constraints),
            "inputs": implement_inputs,
            "outputs": [{"name": "code", "kind": "string"}],
            "dependencies": dependencies,
            "obligations": [{
                "obligation_id": "implement-duty",
                "requirement": "Implement and verify the code artifact.",
                "checks": ["check-code"],
            }],
            "acceptance": [{
                "check_id": "check-code",
                "method": "Run independent unit tests on the code.",
                "input_ports": list(implement_input_ports),
            }],
            "atomicity": {
                "local_responsibility": "Implement one code artifact",
                "bounded_context": "Task code contract",
                "separable_contract": "Declared function signature and behavior",
                "independently_verifiable": "Public independent unit tests",
            },
        },
    ]
    if spec.has_identity:
        child_ids.append("identity")
        dependencies.append({
            "producer_id": "identity",
            "output_port": "identity_facts",
            "input_port": "identity_facts",
            "obligation_id": "root-duty",
            "acceptance_check": identity_dependency_check,
            "purpose": "Use the exact commit_id fact in implementation.",
        })
        children.append({
            "node_id": "identity",
            "goal": (
                "Resolve the exact commit id (commit_id) for the commit described by the task "
                "and return it as identity_facts."
            ),
            "scope": {"reads": list(spec.root_reads), "writes": []},
            "constraints": list(constraints),
            "inputs": [{"name": "commit_id", "kind": "string"}],
            "outputs": [{"name": "identity_facts", "kind": "string"}],
            "dependencies": [],
            "obligations": [{
                "obligation_id": "identity-duty",
                "requirement": "Resolve the exact commit_id or report a gap.",
                "checks": ["check-identity_facts"],
            }],
            "acceptance": [{
                "check_id": "check-identity_facts",
                "method": "Verify the commit_id format or gap marker.",
                "input_ports": [],
            }],
            "atomicity": {
                "local_responsibility": "Resolve one commit id",
                "bounded_context": "Commit identity fact",
                "separable_contract": "Returns exact 40-hex commit_id JSON",
                "independently_verifiable": "Checked by identity check",
            },
        })
    return {
        "children": children,
        "assignments": [{
            "obligation_id": "root-duty",
            "mode": "AND",
            "children": list(child_ids),
        }],
    }


def _analysis_parent_node(spec) -> Node:
    return Node(
        "analysis",
        "Analyze the canonical CSV row generation requirements to produce a summary of "
        "quoting and escaping rules.",
        Scope(spec.root_reads, ()),
        ("check-summary",),
        Atomicity(False, False, False, False, "pending recursive decomposition"),
        parent_id="root",
        constraints=spec.root_constraints,
        obligations=(Obligation(
            "analysis-duty", "Produce a summary of the analysis.",
            checks=("check-summary",),
        ),),
    )


def _r3_analysis_proposal(spec, *, leaf_inputs=None, acceptance_port_mode="output"):
    """Build the exact recursive proposal shape observed in the r3 Store."""
    parent = _analysis_parent_node(spec)
    children = []
    for item in spec.analysis:
        port = item.port
        goal = (
            f"Compute output port `{port}`. {item.goal} {item.question} "
            "Return JSON with keys exactly: " + ", ".join(item.required_keys) + "."
        )
        acceptance_ports = [port] if acceptance_port_mode == "output" else []
        children.append({
            "node_id": f"leaf-{port}",
            "goal": goal,
            "scope": {"reads": list(parent.scope.reads), "writes": []},
            "constraints": list(parent.constraints),
            "inputs": copy.deepcopy(leaf_inputs or []),
            "outputs": [{"name": port, "kind": "string"}],
            "dependencies": [],
            "obligations": [{
                "obligation_id": f"duty-{port}",
                "requirement": f"Verify {port} against its public question.",
                "checks": [f"check-{port}"],
            }],
            "acceptance": [{
                "check_id": f"check-{port}",
                "method": "Verify the JSON keys and values independently.",
                "input_ports": acceptance_ports,
            }],
            "atomicity": {
                "local_responsibility": f"Answer {port}",
                "bounded_context": f"Public question for {port}",
                "separable_contract": f"Return JSON with {', '.join(item.required_keys)}",
                "independently_verifiable": f"Checked with check-{port}",
            },
        })
    return {
        "children": children,
        "assignments": [{
            "obligation_id": "analysis-duty",
            "mode": "AND",
            "children": [child["node_id"] for child in children],
        }],
    }


class _RevisingTeacher:
    mode = "offline-fixture"
    model = EXPECTED_SCHOOL_MODEL
    expected_model = EXPECTED_SCHOOL_MODEL

    def __init__(self, proposals):
        self.proposals = copy.deepcopy(proposals)
        self.calls = []

    def usage(self):
        return {
            "attempts": len(self.calls),
            "logical_ok": len(self.calls),
            "total_tokens_reported": 0,
            "by_role_task": [],
            "max_calls": 60,
            "remaining": 60 - len(self.calls),
        }

    def call(self, *, call_id, role, task_id, node_id, invocation_id,
             system, visible, output_schema):
        self.calls.append({
            "call_id": call_id, "role": role, "task_id": task_id,
            "node_id": node_id, "system": system,
            "visible": copy.deepcopy(visible),
        })
        index = min(len(self.calls) - 1, len(self.proposals) - 1)
        return {"data": copy.deepcopy(self.proposals[index]), "usage": {"total_tokens": 1}}


class _BadLeafContractTeacher(ScriptedTeacher):
    def _l1(self, spec, visible, call_id):
        proposal = super()._l1(spec, visible, call_id)
        if visible["stage"] == "analysis" and not visible.get("revision_feedback"):
            for child in proposal["children"]:
                child["goal"] = f"Compute {child['node_id']}."
        return proposal


# Exact r4 L3 source content, indexed by attempt (response_ref prefixes 4ead65b20206, 2f465a675ce5).
_R4_CSV_CANDIDATES = (
    (
        'def build_canonical_csv_row(fields: list, quote_all: bool) -> str:\n'
        '    if not isinstance(fields, list):\n'
        '        raise TypeError("fields must be a list")\n'
        '    if not isinstance(quote_all, bool):\n'
        '        raise TypeError("quote_all must be a bool")\n'
        '    \n'
        '    for i, field in enumerate(fields):\n'
        '        if not isinstance(field, str):\n'
        '            raise ValueError(f"All elements in fields must be strings, but element at index {i} is {type(field).__name__}")\n'
        "        if '\\n' in field or '\\r' in field:\n"
        '            raise ValueError("Fields must not contain newline characters")\n'
        '\n'
        '    def needs_quoting(s: str) -> bool:\n'
        '        return (\',\' in s) or (\'"\' in s) or (s != s.strip())\n'
        '\n'
        '    def escape_field(s: str) -> str:\n'
        '        return s.replace(\'"\', \'""\')\n'
        '\n'
        '    parts = []\n'
        '    for field in fields:\n'
        '        if quote_all or needs_quoting(field):\n'
        '            parts.append(\'"\' + escape_field(field) + \'"\')\n'
        '        else:\n'
        '            parts.append(field)\n'
        '    \n'
        "    return ','.join(parts)"
    ),
    (
        'def build_canonical_csv_row(fields: list, quote_all: bool) -> str:\n'
        '    if not isinstance(fields, list):\n'
        '        raise TypeError("fields must be a list")\n'
        '    if not isinstance(quote_all, bool):\n'
        '        raise TypeError("quote_all must be a bool")\n'
        '    \n'
        '    for field in fields:\n'
        '        if not isinstance(field, str):\n'
        '            raise ValueError("all fields must be strings")\n'
        '    \n'
        '    def needs_quoting(s: str) -> bool:\n'
        '        return \',\' in s or \'"\' in s or \'\\n\' in s or \'\\r\' in s\n'
        '    \n'
        '    processed = []\n'
        '    for field in fields:\n'
        '        if quote_all or needs_quoting(field):\n'
        '            escaped = field.replace(\'"\', \'""\')\n'
        '            processed.append(f\'"{escaped}"\')\n'
        '        else:\n'
        '            processed.append(field)\n'
        '    \n'
        "    return ','.join(processed)"
    ),
)


# Exact r5 Git candidate content (response_ref caa61435b5ac).
_R5_GIT_CANDIDATE = """        l1_outcomes[task['id']] = outcome
        # ---- frozen retrieval projection (same for N/D/T) ----
        l1_content = ((outcome.get('message') or {}).get('content')
                      if isinstance(outcome.get('message'), dict) else None)
        frozen = None
        legacy_frozen = None
        l1_accepted = (outcome.get('error') is None and
                       (outcome.get('ledger_row') or {}).get('status') != 'INFRASTRUCTURE_ERROR')
        try:
            legacy_frozen = _build_frozen_l2_projection(
                task, l1_content=l1_content, retrieval_top_n=retrieval_top_n,
                retrieval_max_chars=retrieval_max_chars,
                retrieval_policy=retrieval_policy)
            if view == layered.LIGHTWEIGHT_VIEW and l1_accepted:
                frozen = _build_frozen_l2_projection(
                    task, l1_content=l1_content, retrieval_top_n=retrieval_top_n,
                    retrieval_max_chars=retrieval_max_chars,
                    retrieval_policy=retrieval_policy, view=view)
            else:
                frozen = legacy_frozen
            record = _freeze_projection_record(
                task, legacy_frozen, l1_digest=(digest(l1_content) if isinstance(l1_content, dict) else None))
            if view == layered.LIGHTWEIGHT_VIEW and l1_accepted:
                record['model_projection_digest'] = digest(frozen)
            else:
                record['model_projection_digest'] = None
            record['view'] = view"""


class _RecordedResponseTeacher(ScriptedTeacher):
    """Replay recorded responses inside an otherwise deterministic node chain."""

    def __init__(self, specs, responses):
        super().__init__(specs)
        self.responses = responses

    def _l2(self, spec, visible, call_id):
        if call_id in self.responses:
            return copy.deepcopy(self.responses[call_id])
        return super()._l2(spec, visible, call_id)

    def _l3(self, spec, visible, call_id):
        if call_id in self.responses:
            return copy.deepcopy(self.responses[call_id])
        return super()._l3(spec, visible, call_id)


class Rd09TrialRunnerTests(unittest.TestCase):
    def test_r5_git_replay_preserves_failure_and_projects_parent_acceptance_contract(self):
        spec = next(spec for spec in build_task_specs() if spec.has_identity)
        plan_id = f"{spec.task_id}:L2:implement:r1"
        candidate_id = f"{spec.task_id}:L3:implement:attempt-1"
        # The acceptance step from r5 L2 response_ref e95af22e40c5.
        recorded_step = (
            "Determine the condition for L1 acceptance based on the `outcome` object "
            "(e.g., checking for absence of errors or specific status flags) to decide "
            "whether to proceed with the Lightweight (LW) projection."
        )
        responses = {
            plan_id: {"kind": "local_plan", "payload": {
                "steps": [{"action": recorded_step, "check": "check-code"}],
            }},
            candidate_id: {
                "artifact_kind": "python_region", "content": _R5_GIT_CANDIDATE, "notes": "",
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            teacher = _RecordedResponseTeacher([spec], responses)
            runner = TrialRunner(Store(directory), run_id="r5-git", teacher=teacher)
            summary = runner.run_all([spec])
        result = summary["tasks"][0]
        self.assertFalse(summary["training_eligible"])
        self.assertFalse(result["training_eligible"])
        self.assertEqual(result["final_state"], "FAIL")
        self.assertEqual((result["oracle"]["passed"], result["oracle"]["total"]), (6, 7))
        self.assertEqual(
            [name for name, passed in result["oracle"]["checks"].items() if not passed],
            ["computes_acceptance"],
        )
        public = _local_git_region_check(_R5_GIT_CANDIDATE, {})
        self.assertEqual((public["verdict"], public["passed"], public["total"]), ("PASS", 5, 5))
        self.assertEqual(result["l3_flowbacks"], [])

        calls = {call["call_id"]: call for call in teacher.calls}
        l3_visible = json.loads(calls[candidate_id]["visible"])
        self.assertEqual(
            l3_visible["verified_behavior"]["payload"]["steps"][0]["action"], recorded_step,
        )
        self.assertIn(spec.code_contract, calls[plan_id]["system"])
        self.assertEqual(l3_visible["trial_implementation_contract"], spec.code_contract)
        for clause in (
            "outcome's `l1_resolution` is a dict, it is authoritative",
            "`accepted_content_ref` must be non-None",
            "dict-valued `l1_content` with no blocking holes",
            "`ablation._l1_has_blocking_holes`",
            "Transport success and ledger status do not establish L1 acceptance",
            "including non-lightweight view",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, spec.code_contract)
        for call in teacher.calls:
            self.assertFalse(any(
                token in call["visible"] or token in call["system"]
                for token in spec.hidden_tokens
            ), call["call_id"])
            self.assertNotIn("computes_acceptance", call["visible"] + call["system"])

    def test_r4_public_binding_feedback_pinpoints_space_and_boolean(self):
        specs = [spec for spec in build_task_specs(include_git=False)
                 if spec.task_id.endswith(("fim-trailing-comma", "acl_decision"))]
        responses = {}
        samples = (
            (specs[0], "comma_facts", (
                r'{"output": "{\"a\": [1, 2], \"b\": \"x,}\"}", "changed": true}',
                r'{"output": "{\"a\": [1, 2 ], \"b\": \"x,}\"}", "changed": true}',
                r'{"output": "{\"a\": [1, 2 ], \"b\": \"x,}\"}", "changed": true}',
            )),
            (specs[1], "decision_facts", (
                '{"matched_allow": true, "matched_deny": true, "decision": "deny"}',
            ) * 2),
        )
        for spec, port, values in samples:
            for index, value in enumerate(values, 1):
                responses[f"{spec.task_id}:L2:leaf-{port}:r{index}"] = {
                    "kind": "binding",
                    "payload": {"outputs": {port: {"kind": "string", "value": value}}},
                }
        with tempfile.TemporaryDirectory() as directory:
            teacher = _RecordedResponseTeacher(specs, responses)
            runner = TrialRunner(Store(directory), run_id="r4-binding", teacher=teacher)
            results = runner.run_all(specs)["tasks"]
        self.assertIn("bounded retries", results[0]["error"])
        self.assertEqual(results[1]["final_state"], "PASS")
        by_id = {call["call_id"]: call for call in teacher.calls}
        for spec, port, _ in samples:
            retry = by_id[f"{spec.task_id}:L2:leaf-{port}:r3"]
            observation = next(iter(json.loads(retry["visible"])["feedback"]["checks"].values()))[
                "observation"
            ]
            if port == "comma_facts":
                self.assertIn("expected ' ', actual '}'", observation)
                self.assertIn("Preserve every other character", retry["system"])
            else:
                self.assertIn('decision: expected false; actual "deny"', observation)
                self.assertIn('"decision":"boolean"', retry["system"])

    def test_r4_git_code_gap_gets_repair_without_second_l0_request(self):
        spec = next(spec for spec in build_task_specs() if spec.has_identity)
        call_id = f"{spec.task_id}:L2:implement:r1"
        response = {"kind": "gap", "payload": {
            "input_port": "summary",
            "question": "What is the exact content of the 'summary' and 'identity_facts' inputs required to implement the code change?",
        }}
        with tempfile.TemporaryDirectory() as directory:
            teacher = _RecordedResponseTeacher([spec], {call_id: response})
            runner = TrialRunner(Store(directory), run_id="r4-code-gap", teacher=teacher)
            result = runner.run_all([spec])["tasks"][0]
        self.assertEqual(result["final_state"], "PASS", result["error"])
        self.assertEqual(len(result["l0_requests"]), 1)
        self.assertEqual(result["l0_requests"][0]["node_id"], "identity")
        retries = [call for call in teacher.calls if call["call_id"] == call_id + ":a2"]
        self.assertEqual(len(retries), 1)
        self.assertIn("received 'gap'", retries[0]["system"])
        self.assertIn("Projected dependency references are already bound", retries[0]["system"])
        self.assertEqual(set(json.loads(retries[0]["visible"])["dependencies"]),
                         {"summary", "identity_facts"})

    def test_r4_csv_replay_exposes_public_failure_to_l2_and_l3(self):
        spec = next(spec for spec in build_task_specs(include_git=False)
                    if spec.task_id.endswith("canonical_csv_row"))
        responses = {
            f"{spec.task_id}:L3:implement:attempt-{attempt}": {
                "artifact_kind": "python_function", "content": source, "notes": "r4 candidate",
            }
            for attempt, source in enumerate(_R4_CSV_CANDIDATES, 1)
        }
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            teacher = _RecordedResponseTeacher([spec], responses)
            runner = TrialRunner(store, run_id="r4-csv", teacher=teacher)
            result = runner.run_all([spec])["tasks"][0]
            with store.connect() as db:
                checks = [
                    json.loads(detail)["detail"]["result"]
                    for (detail,) in db.execute(
                        "SELECT detail FROM rd09_events WHERE event='L3_LOCAL_FAILURE_FLOWBACK' "
                        "ORDER BY event_id"
                    )
                ]
        self.assertIn("after one feedback revision", result["error"])
        first, second = checks
        self.assertEqual((first["passed"], second["passed"]), (2, 1))
        failure = first["failures"][0]
        self.assertEqual(failure["name"], "public-quotes")
        self.assertEqual(failure["expected"]["return"], '"a,b","say ""hi"""," padded ",""')
        self.assertEqual(failure["actual"]["return"], '"a,b","say ""hi"""," padded ",')
        newline = second["failures"][1]
        self.assertEqual(newline["name"], "public-newline")
        self.assertEqual(newline["expected"], {"raises": "ValueError"})
        self.assertEqual(newline["actual"], {"return": '"x\ny"'})
        before, after = [
            json.loads(call["visible"]) for call in teacher.calls if call["role"] == "L3"
        ]
        self.assertNotIn("previous_public_check", before)
        self.assertEqual(after["previous_public_check"], first)
        self.assertEqual(after["trial_implementation_contract"], spec.code_contract)
        l2_revision = next(
            json.loads(call["visible"]) for call in teacher.calls
            if call["call_id"] == f"{spec.task_id}:L2:implement:r2"
        )
        self.assertEqual(l2_revision["feedback"]["independent_failure"]["facts"]["result"], first)
        self.assertNotIn("hidden_cases", canonical(after))

    def test_r4_call_budget_rolls_forward_and_preserves_later_tasks(self):
        specs = build_task_specs()
        reply = {"artifact_kind": "python_function", "content": "def f(): pass", "notes": "mock"}

        def handler(request):
            return httpx.Response(200, json={
                "model": EXPECTED_SCHOOL_MODEL,
                "choices": [{"message": {"content": canonical(reply)}}],
            })

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            client = SchoolNodeClient(
                store, run_id="r4-budget", max_calls=38,
                environ={"UNIVERSITY_BASE_URL": "https://rd09.invalid"},
                transport=httpx.MockTransport(handler),
            )
            runner = TrialRunner(store, run_id="r4-budget", teacher=client)

            def run_task(spec):
                desired = 7 if spec is specs[0] else 12
                try:
                    for index in range(desired):
                        client.call(
                            call_id=f"{spec.task_id}:{index}", task_id=spec.task_id,
                            role="L3", node_id=None, invocation_id=None, system="offline",
                            visible={}, output_schema=L3_RESPONSE_SCHEMA,
                        )
                except SchoolBudgetExhausted:
                    return {"final_state": "NOT_RUN_BUDGET"}
                return {"final_state": "PASS"}

            runner.run_task = run_task
            result = runner.run_all(specs)
            self.assertEqual(client.call_count(), 38)
            self.assertEqual(client.task_call_limits, {})
        self.assertEqual([item["school_call_allocation"] for item in result["tasks"]],
                         [8, 10, 7, 7, 7])
        self.assertEqual([item["final_state"] for item in result["tasks"]],
                         ["PASS"] + ["NOT_RUN_BUDGET"] * 4)
        self.assertEqual(
            {item["task_id"]: item["attempts"] for item in result["school_usage"]["by_role_task"]},
            dict(zip((spec.task_id for spec in specs), [7, 10, 7, 7, 7])),
        )

    def test_offline_five_real_specs_drive_real_public_interfaces(self):
        specs = build_task_specs()
        self.assertEqual(len(specs), 5)
        self.assertEqual(
            [spec.kind for spec in specs],
            ["fim_masked", "git_history_masked", "backend_manifest_task",
             "backend_manifest_task", "backend_manifest_task"],
        )
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "store")
            teacher = ScriptedTeacher(
                specs,
                bad_l1_tasks={"rd09:fim-trailing-comma"},
                wrong_l2_tasks={"rd09:ablation:uvarint_cursor"},
                wrong_l3_tasks={"rd09:ablation:canonical_csv_row"},
            )
            runner = TrialRunner(store, run_id="rd09-offline-test", teacher=teacher)
            summary = runner.run_all(specs)
            results = {row["task_id"]: row for row in summary["tasks"]}
            for spec in specs:
                result = results[spec.task_id]
                self.assertEqual(result["final_state"], "PASS", result.get("error"))
                self.assertGreaterEqual(result["node_count"], 5)
                self.assertGreaterEqual(result["max_depth"], 2)
                self.assertTrue(result["has_second_level_recursion"])
                self.assertEqual(result["visibility_audit"]["status"], "PASS")
                self.assertTrue(result["composition_orders"])
                self.assertEqual(result["composition_orders"][-1]["status"], "PASS")
                self.assertFalse(result["training_eligible"])
                self.assertFalse(result["production_enabled"])
            fim = results["rd09:fim-trailing-comma"]
            self.assertTrue(fim["l1_revisions"], "L1 audit revision was not recorded")
            varint = results["rd09:ablation:uvarint_cursor"]
            self.assertTrue(varint["l2_multi_round_nodes"], "L2 feedback round was not recorded")
            csv_task = results["rd09:ablation:canonical_csv_row"]
            self.assertTrue(any(
                work["status"] == "FAILED" and work["local_verification"] == "FAIL"
                for work in csv_task["l3_works"]
            ))
            self.assertTrue(any(
                flow["target_role"] == "L2" and flow["node_id"] == "implement"
                for flow in csv_task["l3_flowbacks"]
            ))
            git_task = results["rd09:git-masked-projection-gate"]
            self.assertEqual(len(git_task["l0_requests"]), 1)
            self.assertEqual(git_task["l0_requests"][0]["status"], "WOKEN")
            self.assertEqual(len(git_task["l0_responses"]), 1)
            # A ready analysis sibling completed between the L0 wait and wake.
            with store.connect() as db:
                events = [
                    row[0] for row in db.execute(
                        "SELECT event FROM rd09_events WHERE run_id=? AND task_id=? ORDER BY event_id",
                        ("rd09-offline-test", "rd09:git-masked-projection-gate"),
                    ).fetchall()
                ]
            wait_index = events.index("NODE_WAITING_L0")
            wake_index = events.index("L0_RESPONSE_WOKE_NODE")
            between = events[wait_index + 1:wake_index]
            self.assertIn("COMPOSITE_VERIFIED", between)
            # No live network was used.
            self.assertEqual(teacher.mode, "offline-fixture")
            self.assertEqual(summary["teacher_mode"], "offline-fixture")
            self.assertFalse(summary["training_eligible"])

    def test_l1_guides_and_precheck_cover_r2_atomicity_defect(self):
        spec = {
            item.task_id: item for item in build_task_specs()
        }["rd09:git-masked-projection-gate"]
        fields = (
            "local_responsibility", "bounded_context",
            "separable_contract", "independently_verifiable",
        )
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "store")
            teacher = ScriptedTeacher(
                [spec], filled_analysis_atomicity_tasks={spec.task_id},
            )
            runner = TrialRunner(store, run_id="rd09-atomicity-guide", teacher=teacher)
            summary = runner.run_all([spec])
            result = summary["tasks"][0]
            self.assertEqual(result["final_state"], "PASS", result.get("error"))
            self.assertFalse(result["training_eligible"])
            self.assertFalse(result["production_enabled"])
            self.assertFalse(summary["training_eligible"])
            self.assertFalse(summary["production_enabled"])

            l1_calls = [call for call in teacher.calls if call["role"] == "L1"]
            self.assertTrue(l1_calls)
            system = l1_calls[0]["system"]
            self.assertIn("null", system)
            self.assertIn("non-empty string", system)
            for field in fields:
                self.assertIn(field, system)
            for token in ("role=analysis", "non-atomic", "role=implement", "role=identity"):
                self.assertIn(token, ROLE_SYSTEM_PROMPTS["L1"])

            root_calls = [
                call for call in l1_calls
                if json.loads(call["visible"])["stage"] == "root"
            ]
            self.assertEqual(len(root_calls), 2)
            first_visible = json.loads(root_calls[0]["visible"])
            self.assertNotIn("previous_rejection", first_visible)
            root_rule = first_visible["required_structure"]["atomicity_rule"]
            self.assertIn("role=analysis", root_rule)
            self.assertIn("non-atomic", root_rule)
            self.assertIn("role=implement", root_rule)
            self.assertIn("role=identity", root_rule)
            self.assertIn("null", root_rule)
            self.assertIn("non-empty string", root_rule)
            for field in fields:
                self.assertIn(field, root_rule)

            first_proposal = copy.deepcopy(root_calls[0]["response"])
            analysis_child = next(
                child for child in first_proposal["children"]
                if child["node_id"] == "analysis"
            )
            for field in fields:
                self.assertIsInstance(analysis_child["atomicity"][field], str)
                self.assertTrue(analysis_child["atomicity"][field].strip())

            graph = runner.queue.graphs.load(spec.task_id)
            root_node = next(
                node for node in graph.nodes if node.node_id == graph.root_id
            )
            issues = _precheck_root(first_proposal, spec, root_node)
            self.assertTrue(any(
                "analysis stage must be non-atomic" in issue
                and "null" in issue
                and all(f"atomicity.{field}" in issue for field in fields)
                for issue in issues
            ))
            for field in fields:
                analysis_child["atomicity"][field] = None
            self.assertEqual(_precheck_root(first_proposal, spec, root_node), [])

            second_visible = json.loads(root_calls[1]["visible"])
            rejection = second_visible["previous_rejection"]
            self.assertIn("analysis stage must be non-atomic", rejection)
            self.assertIn("null", rejection)
            for field in fields:
                self.assertIn(f"atomicity.{field}", rejection)
            second_analysis = next(
                child for child in root_calls[1]["response"]["children"]
                if child["node_id"] == "analysis"
            )
            for field in fields:
                self.assertIsNone(second_analysis["atomicity"][field])

            analysis_calls = [
                call for call in l1_calls
                if json.loads(call["visible"])["stage"] == "analysis"
            ]
            self.assertTrue(analysis_calls)
            recursive_guide = json.loads(
                analysis_calls[0]["visible"]
            )["required_structure"]
            self.assertTrue(recursive_guide["children_must_be_atomic"])
            leaf_rule = recursive_guide["atomicity_rule"]
            self.assertIn("analysis leaf", leaf_rule)
            self.assertIn("atomic node", leaf_rule)
            self.assertIn("non-empty string", leaf_rule)
            self.assertIn("null", leaf_rule)
            for field in fields:
                self.assertIn(field, leaf_rule)

    def test_atomic_analysis_audit_feedback_names_null_fix(self):
        spec = {
            item.task_id: item for item in build_task_specs()
        }["rd09:ablation:uvarint_cursor"]
        fields = (
            "local_responsibility", "bounded_context",
            "separable_contract", "independently_verifiable",
        )
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "store")
            teacher = ScriptedTeacher([spec])
            runner = TrialRunner(store, run_id="rd09-atomic-audit", teacher=teacher)
            runner.specs[spec.task_id] = spec
            from data_factory.rd09_trial import _root_node
            runner.queue.create_graph(spec.task_id, (_root_node(spec),))
            graph = runner.queue.graphs.load(spec.task_id)
            proposal = teacher._l1(
                spec, runner._l1_visible_root(spec, graph), "test-root-atomicity",
            )
            analysis_child = next(
                child for child in proposal["children"]
                if child["node_id"] == "analysis"
            )
            for field in fields:
                analysis_child["atomicity"][field] = "reason reproducing r2"
            runner.l1.submit(
                task_id=spec.task_id, node_id=graph.root_id,
                expected_revision=graph.revision,
                invocation_id="test-root-atomicity-submit",
                candidate_id="test-root-atomicity-candidate",
                proposal=proposal, feedback_ref=None,
            )
            runner._ensure_decomposition(spec)
            analysis_visibles = [
                json.loads(call["visible"])
                for call in teacher.calls
                if call["role"] == "L1"
                and json.loads(call["visible"])["stage"] == "analysis"
            ]
            self.assertEqual(len(analysis_visibles), 1)
            feedback = analysis_visibles[0]["revision_feedback"]
            self.assertEqual(feedback["kind"], "rd09-decomposition-audit")
            self.assertFalse(feedback["training_eligible"])
            self.assertFalse(feedback["production_enabled"])
            self.assertTrue(any(
                "atomic" in finding and "null" in finding
                and all(f"atomicity.{field}" in finding for field in fields)
                for finding in feedback["findings"]
            ))
            final_graph = runner.queue.graphs.load(spec.task_id)
            analysis_id = runner._analysis_node_id(final_graph)
            self.assertGreaterEqual(len(final_graph.children_of(analysis_id)), 2)

    def test_l1_guides_cover_r3_dependency_and_acceptance_port_rules(self):
        specs = {spec.task_id: spec for spec in build_task_specs()}
        csv_spec = specs["rd09:ablation:canonical_csv_row"]
        git_spec = specs["rd09:git-masked-projection-gate"]
        system = ROLE_SYSTEM_PROMPTS["L1"]
        for token in (
            "copy the target constraints array exactly",
            "no additions",
            "acceptance[].input_ports may list only port names declared",
            "use [] when inputs is []",
            "acceptance_check",
            "consuming child's own acceptance check_id",
            "Analysis leaves must set inputs: []",
            "dependencies: []",
            "copy its existing obligations array",
        ):
            self.assertIn(token, system)
        for spec in (csv_spec, git_spec):
            guide = _guide_root(spec)
            self.assertIn("exactly", guide["children_rule"])
            self.assertIn("limits", guide["limits_rule"])
            self.assertIn("at least 20 characters", guide["child_fields_rule"])
            inheritance = guide["constraint_inheritance"]
            for token in (
                "EXACTLY EQUAL", "no additions", "deletions", "edits", "duplicate",
            ):
                self.assertIn(token, inheritance)
            check_rule = guide["check_rule"]
            for token in (
                "consuming child's own check_id", "check-code", "input_ports",
                "declared in that same child's inputs",
            ):
                self.assertIn(token, check_rule)
            dependency_rule = guide["dependency_rule"]
            for token in (
                "producer_id", "output_port", "input_port", "obligation_id",
                "acceptance_check", "purpose", "root-duty",
            ):
                self.assertIn(token, dependency_rule)
            required = {item["role"]: item for item in guide["required_children"]}
            analysis = required["analysis"]
            self.assertEqual(analysis["inputs"], [])
            self.assertEqual(analysis["dependencies"], [])
            self.assertEqual(analysis["acceptance_input_ports"], [])
            self.assertEqual(analysis["acceptance_check"], "check-summary")
            self.assertEqual(analysis["local_obligation"], "analysis-duty")
            implement = required["implement"]
            self.assertEqual(
                implement["acceptance_input_ports"],
                [item["name"] for item in implement["inputs"]],
            )
            self.assertTrue(implement["depends_on"])
            for edge in implement["depends_on"]:
                self.assertTrue({
                    "producer_id", "output_port", "input_port",
                    "obligation_id", "acceptance_check", "purpose",
                } <= set(edge))
                self.assertEqual(edge["acceptance_check"], "check-code")
                self.assertTrue(edge["purpose"].strip())
            for token in ("retain", "obligations", "unchanged"):
                self.assertIn(token, guide["revision_rule"])
            self.assertIn("parent target's input ports", guide["inputs_rule"])
            self.assertIn("distinct", guide["goal_rule"])
            template = guide["assignments_template"]
            self.assertEqual(len(template), 1)
            self.assertEqual(template[0]["obligation_id"], "root-duty")
            self.assertEqual(template[0]["mode"], "AND")
            self.assertEqual(
                set(template[0]["children"]),
                {item["node_id"] for item in guide["required_children"]},
            )
            if spec.has_identity:
                identity = required["identity"]
                self.assertEqual(
                    identity["inputs"], [{"name": "commit_id", "kind": "string"}],
                )
                self.assertEqual(identity["dependencies"], [])
                self.assertEqual(identity["acceptance_input_ports"], [])
        parent = _analysis_parent_node(csv_spec)
        recursive = _guide_recursive(csv_spec, parent)
        self.assertIn("exactly one leaf", recursive["children_rule"])
        self.assertIn("leaf object", recursive["child_fields_rule"])
        self.assertIn("limits", recursive["limits_rule"])
        for token in ("inputs: []", "acceptance[].input_ports: []"):
            self.assertIn(token, recursive["inputs_rule"])
        self.assertIn("dependencies: []", recursive["dependencies"])
        for token in ("EXACTLY EQUAL", "no additions", "deletions", "edits"):
            self.assertIn(token, recursive["constraint_inheritance"])
        self.assertIn("check-' + its primary output port", recursive["check_rule"])
        self.assertIn("NOT the parent check-summary", recursive["check_rule"])
        self.assertIn("mode exactly", recursive["assignments"])
        self.assertEqual(
            recursive["assignments_template"][0]["mode"],
            recursive["parent_obligations"][0]["mode"],
        )
        for item in recursive["required_outputs"]:
            self.assertEqual(item["inputs"], [])
            self.assertEqual(item["dependencies"], [])
            self.assertEqual(item["acceptance_input_ports"], [])
            self.assertEqual(item["acceptance_check"], f"check-{item['port']}")
            self.assertEqual(
                item["outputs"], [{"name": item["port"], "kind": "string"}],
            )
            self.assertEqual(item["scope"]["writes"], [])

    def test_r3_dependency_acceptance_mistake_feedback_and_precheck_revision(self):
        spec = {
            item.task_id: item for item in build_task_specs()
        }["rd09:ablation:acl_decision"]
        root_node = _root_node(spec)
        # r3 a1 shape: implement dependency names the producer's check-summary.
        first = _r3_root_proposal(spec, dependency_check="check-summary")
        joined = "; ".join(_precheck_root(first, spec, root_node))
        for token in (
            "dependencies[].acceptance_check", "check-summary", "check-code",
            "input_ports", "fix:",
        ):
            self.assertIn(token, joined)
        # r3 a2 shape: analysis acceptance input_ports lists summary although inputs is [].
        second_r3 = _r3_root_proposal(
            spec, dependency_check="check-summary",
            analysis_input_ports=("summary",),
        )
        joined = "; ".join(_precheck_root(second_r3, spec, root_node))
        self.assertIn(
            "child analysis acceptance check 'check-summary' input_ports ['summary']",
            joined,
        )
        self.assertIn("not declared in that child's inputs []", joined)
        self.assertIn("use [] when inputs is []", joined)
        self.assertIn("fix:", joined)
        # Applying the feedback fixes both defects and passes precheck.
        revised = copy.deepcopy(second_r3)
        revised["children"][1]["dependencies"][0]["acceptance_check"] = "check-code"
        revised["children"][0]["acceptance"][0]["input_ports"] = []
        self.assertEqual(_precheck_root(revised, spec, root_node), [])
        correction = _validator_correction(
            "dependency input must be exercised by its acceptance check", "root",
        )
        for token in (
            "fix:", "dependencies[].acceptance_check", "check-code",
            "check-summary", "input_ports",
        ):
            self.assertIn(token, correction)
        # Verify the runner feeds the actionable rejection back before accepting revision.
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "store")
            teacher = _RevisingTeacher([second_r3, revised])
            runner = TrialRunner(
                store, run_id="rd09-r3-dep-feedback", teacher=teacher,
            )
            runner.specs[spec.task_id] = spec
            runner.queue.create_graph(spec.task_id, (_root_node(spec),))
            graph = runner.queue.graphs.load(spec.task_id)
            root = next(node for node in graph.nodes if node.node_id == graph.root_id)
            receipt, _proposal = runner._call_l1(spec, graph, root, stage="root")
            self.assertEqual(receipt["status"], "ACCEPTED")
            self.assertEqual(len(teacher.calls), 2)
            self.assertNotIn("previous_rejection", teacher.calls[0]["visible"])
            rejection = teacher.calls[1]["visible"]["previous_rejection"]
            self.assertIn("fix:", rejection)
            self.assertIn("acceptance_check", rejection)
            self.assertIn("check-code", rejection)
            final_graph = runner.queue.graphs.load(spec.task_id)
            self.assertEqual(
                set(final_graph.children_of("root")), {"analysis", "implement"},
            )

    def test_r3_recursive_leaf_inputs_and_acceptance_ports_feedback(self):
        spec = {
            item.task_id: item for item in build_task_specs()
        }["rd09:ablation:canonical_csv_row"]
        parent = _analysis_parent_node(spec)
        # r3 analysis a1: leaves declared task-input/backend-spec and output names as inputs.
        first = _r3_analysis_proposal(
            spec,
            leaf_inputs=[
                {"name": "task-input", "kind": "string"},
                {"name": "backend-spec", "kind": "string"},
            ],
            acceptance_port_mode="output",
        )
        joined = "; ".join(_precheck_analysis(first, spec, parent))
        for token in (
            "must have no inputs", "set inputs to []", "input_ports", "fix:",
        ):
            self.assertIn(token, joined)
        # r3 analysis a2: inputs are [], but acceptance input_ports still lists output ports.
        second_r3 = _r3_analysis_proposal(
            spec, acceptance_port_mode="output",
        )
        joined = "; ".join(_precheck_analysis(second_r3, spec, parent))
        self.assertIn(
            "analysis leaf leaf-quote_facts acceptance check 'check-quote_facts' "
            "input_ports ['quote_facts']",
            joined,
        )
        self.assertIn(
            "analysis leaf leaf-escape_facts acceptance check 'check-escape_facts' "
            "input_ports ['escape_facts']",
            joined,
        )
        self.assertIn("not declared in that child's inputs []", joined)
        self.assertIn("use [] when inputs is []", joined)
        self.assertIn("fix:", joined)
        revised = _r3_analysis_proposal(spec, acceptance_port_mode="none")
        self.assertEqual(_precheck_analysis(revised, spec, parent), [])
        correction = _validator_correction(
            "acceptance checks need unique IDs and declared input ports", "analysis",
        )
        for token in ("fix:", "input_ports", "[]", "inputs is []", "output port"):
            self.assertIn(token, correction)

    def test_r3_git_acceptance_ports_exact_constraints_and_guide_rule(self):
        spec = {
            item.task_id: item for item in build_task_specs()
        }["rd09:git-masked-projection-gate"]
        root_node = _root_node(spec)
        proposal = _r3_root_proposal(spec, dependency_check="check-summary")
        by_id = {child["node_id"]: child for child in proposal["children"]}
        # r3 a2 shape: acceptance input_ports include undeclared outputs.
        by_id["analysis"]["acceptance"][0]["input_ports"] = ["summary"]
        by_id["identity"]["acceptance"][0]["input_ports"] = ["identity_facts"]
        by_id["implement"]["acceptance"][0]["input_ports"] = [
            "code", "summary", "identity_facts",
        ]
        joined = "; ".join(_precheck_root(proposal, spec, root_node))
        self.assertIn(
            "child analysis acceptance check 'check-summary' input_ports ['summary']",
            joined,
        )
        self.assertIn(
            "child identity acceptance check 'check-identity_facts' "
            "input_ports ['identity_facts']",
            joined,
        )
        self.assertIn(
            "child implement acceptance check 'check-code' input_ports ['code']",
            joined,
        )
        self.assertIn("dependencies[].acceptance_check 'check-summary'", joined)
        self.assertIn(
            "dependencies[].acceptance_check 'check-identity_facts'", joined,
        )
        by_id["analysis"]["acceptance"][0]["input_ports"] = []
        by_id["identity"]["acceptance"][0]["input_ports"] = []
        by_id["implement"]["acceptance"][0]["input_ports"] = [
            "summary", "identity_facts",
        ]
        for edge in by_id["implement"]["dependencies"]:
            edge["acceptance_check"] = "check-code"
        self.assertEqual(_precheck_root(proposal, spec, root_node), [])
        by_id["analysis"]["constraints"].append("extra constraint not in root")
        joined = "; ".join(_precheck_root(proposal, spec, root_node))
        self.assertIn("constraints must EXACTLY EQUAL", joined)
        self.assertIn("no additions", joined)
        self.assertIn("fix:", joined)

    def test_decomposition_audit_feedback_names_fields_and_fixes(self):
        spec = {
            item.task_id: item for item in build_task_specs()
        }["rd09:ablation:canonical_csv_row"]
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "store")
            teacher = _BadLeafContractTeacher(
                [spec], bad_l1_tasks={spec.task_id},
            )
            runner = TrialRunner(
                store, run_id="rd09-r3-audit-feedback", teacher=teacher,
            )
            runner.specs[spec.task_id] = spec
            runner._ensure_decomposition(spec)
            root_calls = [
                call for call in teacher.calls
                if call["role"] == "L1"
                and json.loads(call["visible"])["stage"] == "root"
            ]
            self.assertEqual(len(root_calls), 2)
            root_visible = json.loads(root_calls[1]["visible"])
            root_feedback = root_visible["revision_feedback"]
            self.assertEqual(
                root_feedback["kind"], "rd09-decomposition-audit",
            )
            self.assertFalse(root_feedback["training_eligible"])
            self.assertFalse(root_feedback["production_enabled"])
            root_findings = "; ".join(root_feedback["findings"])
            self.assertIn("lacks analysis/summary scope", root_findings)
            self.assertIn("child.goal", root_findings)
            self.assertIn("fix:", root_findings)
            self.assertIn(">=20 characters", root_findings)
            root_hint = root_visible["revision_hint"]
            for token in ("Retain every existing child", "obligations", "unchanged"):
                self.assertIn(token, root_hint)
            analysis_calls = [
                call for call in teacher.calls
                if call["role"] == "L1"
                and json.loads(call["visible"])["stage"] == "analysis"
            ]
            self.assertEqual(len(analysis_calls), 2)
            analysis_visible = json.loads(analysis_calls[1]["visible"])
            analysis_feedback = analysis_visible["revision_feedback"]
            self.assertEqual(
                analysis_feedback["kind"], "rd09-decomposition-audit",
            )
            self.assertFalse(analysis_feedback["training_eligible"])
            self.assertFalse(analysis_feedback["production_enabled"])
            analysis_findings = "; ".join(analysis_feedback["findings"])
            self.assertIn("contract lacks required key needs_quote", analysis_findings)
            self.assertIn(
                "include the required JSON key 'needs_quote' in the leaf goal",
                analysis_findings,
            )
            self.assertIn("lacks public sample anchor", analysis_findings)
            self.assertIn('say "hi"', analysis_findings)
            self.assertIn("verbatim in the leaf goal", analysis_findings)
            self.assertIn("fix:", analysis_findings)
            analysis_hint = analysis_visible["revision_hint"]
            for token in ("Retain every existing leaf", "obligations", "unchanged"):
                self.assertIn(token, analysis_hint)
            final_graph = runner.queue.graphs.load(spec.task_id)
            analysis_id = runner._analysis_node_id(final_graph)
            self.assertGreaterEqual(len(final_graph.children_of(analysis_id)), 2)

    def test_school_client_guard_budget_replay_and_no_secret_persistence(self):
        secret = "fixture-secret-value-not-persisted"
        payload = {
            "model": EXPECTED_SCHOOL_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"content": canonical({"ok": True})},
            }],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }

        def handler(request):
            return httpx.Response(200, json=payload)

        with tempfile.TemporaryDirectory() as directory:
            correct = {
                "UNIVERSITY_MODEL": EXPECTED_SCHOOL_MODEL,
                "UNIVERSITY_BASE_URL": "https://school.invalid/v1",
                "UNIVERSITY_API_KEY": secret,
            }
            wrong = dict(correct, UNIVERSITY_MODEL="other-model")
            store = Store(Path(directory) / "store")
            with self.assertRaises(SchoolModelGuardError):
                SchoolNodeClient(store, environ=wrong, transport=httpx.MockTransport(handler))
            client = SchoolNodeClient(
                store, environ=correct, max_calls=1,
                transport=httpx.MockTransport(handler), max_attempts=1,
            )
            schema = {"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
            first = client.call(
                call_id="one", role="L1", task_id="t", node_id="root",
                invocation_id="one", system="system", visible={"x": 1},
                output_schema=schema,
            )
            self.assertEqual(first["data"], {"ok": True})
            self.assertEqual(client.call_count(), 1)
            replay = client.call(
                call_id="one", role="L1", task_id="t", node_id="root",
                invocation_id="one", system="system", visible={"x": 1},
                output_schema=schema,
            )
            self.assertTrue(replay["replay"])
            self.assertEqual(client.call_count(), 1)
            with self.assertRaises(SchoolBudgetExhausted):
                client.call(
                    call_id="two", role="L1", task_id="t", node_id="root",
                    invocation_id="two", system="system", visible={"x": 2},
                    output_schema=schema,
                )
            # Credential value must not appear in Store artifacts or records.
            for path in store.root.rglob("*"):
                if path.is_file() and path.name != "index.sqlite":
                    self.assertNotIn(secret, path.read_text(encoding="utf-8", errors="ignore"))
            with store.connect() as db:
                rows = db.execute("SELECT payload FROM records").fetchall()
                self.assertTrue(rows)
                for (payload_text,) in rows:
                    self.assertNotIn(secret, payload_text)
                self.assertEqual(
                    db.execute("SELECT COUNT(*) FROM rd09_school_calls").fetchone()[0], 1
                )

    def test_transport_failure_is_explicit_infrastructure_block(self):
        def handler(request):
            raise httpx.ConnectError("dns blocked", request=request)

        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            client = SchoolNodeClient(
                store,
                environ={
                    "UNIVERSITY_MODEL": EXPECTED_SCHOOL_MODEL,
                    "UNIVERSITY_BASE_URL": "https://school.invalid/v1",
                    "UNIVERSITY_API_KEY": "fixture",
                },
                transport=httpx.MockTransport(handler),
                max_attempts=1,
            )
            with self.assertRaises(SchoolNetworkBlocked):
                client.call(
                    call_id="network-blocked", role="L1", task_id="t", node_id="root",
                    invocation_id="network-blocked", system="system", visible={},
                    output_schema={"type": "object"},
                )
            self.assertEqual(client.call_count(), 1)

    def test_served_model_mismatch_is_rejected_after_counting_attempt(self):
        payload = {
            "model": "unexpected-model",
            "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
            "usage": {"total_tokens": 1},
        }
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            client = SchoolNodeClient(
                store,
                environ={
                    "UNIVERSITY_MODEL": EXPECTED_SCHOOL_MODEL,
                    "UNIVERSITY_BASE_URL": "https://school.invalid/v1",
                    "UNIVERSITY_API_KEY": "fixture",
                },
                transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
                max_attempts=1,
            )
            with self.assertRaises(SchoolModelGuardError):
                client.call(
                    call_id="served-mismatch", role="L1", task_id="t", node_id="root",
                    invocation_id="served-mismatch", system="system", visible={},
                    output_schema={"type": "object"},
                )
            self.assertEqual(client.call_count(), 1)

    def test_real_oracles_and_visibility_are_intact(self):
        specs = {spec.task_id: spec for spec in build_task_specs()}
        fim = specs["rd09:fim-trailing-comma"]
        self.assertTrue(fim.hidden_tokens)
        self.assertTrue(all(token not in fim.root_contract for token in fim.hidden_tokens))
        source = _original_remove_trailing_commas_source()
        self.assertEqual(_oracle_fim(source, {})["status"], "PASS")
        self.assertEqual(
            _oracle_fim("def remove_trailing_commas(text):\n    return text, False\n", {})["status"],
            "FAIL",
        )
        git_spec = specs["rd09:git-masked-projection-gate"]
        self.assertTrue(git_spec.hidden_tokens)
        self.assertTrue(all(token not in git_spec.root_contract for token in git_spec.hidden_tokens))
        region = _committed_git_region()
        self.assertEqual(_oracle_git_region(region, {})["status"], "PASS")
        self.assertEqual(
            _oracle_git_region(
                "        l1_outcomes[task['id']] = outcome\n"
                "        record['view'] = view\n",
                {},
            )["status"],
            "FAIL",
        )
        # Root L1 projections must also be clean of masked/diff material.
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            teacher = ScriptedTeacher(list(specs.values()))
            runner = TrialRunner(store, run_id="rd09-visibility", teacher=teacher)
            for spec in specs.values():
                runner.specs[spec.task_id] = spec
                from data_factory.rd09_trial import _root_node
                graph = runner.queue.graphs.load(spec.task_id)
                if graph is None:
                    graph = runner.queue.create_graph(spec.task_id, (_root_node(spec),))
                visible = canonical(runner._l1_visible_root(spec, graph))
                for token in spec.hidden_tokens:
                    self.assertNotIn(token, visible)


if __name__ == "__main__":
    unittest.main()
