"""RD-09 small-batch real trial on node-level recursive decomposition.

This module is an isolated trial runner only.  It keeps every record at
``training_eligible=False`` and ``production_enabled=False``; it does not open
formal export or change any frozen BIR/BCS/Primitive contract.  School teacher
calls go only to the ``UNIVERSITY_*`` provider (expected model ``qwen3.8-27b``)
and are capped by a persisted, counted SQLite ledger.  Secret values are read
into memory only and are never printed or persisted.
"""

from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import httpx
from jsonschema import Draft202012Validator

from .common.repair_json import adapt_mechanical_json
from .common.schema import ROOT, canonical, digest, parse
from .common.storage import Store, safe
from .l0_recovery import L0NodeQueue, L0Recovery, L0RecoveryError
from .l1_decomposer import DecompositionRejected, L1Decomposer
from .l2_reasoner import L2Rejected, L2Reasoner
from .l3_composition import (
    CompositionConflict,
    L3Authorization,
    L3Composition,
    L3CompositionError,
)
from .node_graph import Atomicity, Node, NodeEvidence, Obligation, Port, Scope
from .node_rounds import NodeRounds, RoundBudget

EXPECTED_SCHOOL_MODEL = "qwen3.8-27b"
MAX_SCHOOL_CALLS = 60
DEFAULT_RUN_ID = "rd09-trial-20261229"
DEFAULT_STORE_ROOT = ROOT / "reports" / "data_factory" / "runs" / DEFAULT_RUN_ID
DEFAULT_CONFIG_PATH = ROOT / "configs" / "data_factory.json"
BOUNDARY = {"training_eligible": False, "production_enabled": False,
            "source_kind": "fixed_template_control", "formal_export": False}
_ATOMICITY_FIELDS = (
    "local_responsibility", "bounded_context",
    "separable_contract", "independently_verifiable",
)
_ATOMICITY_FILL_FIX = (
    "fill all four atomicity fields (local_responsibility, bounded_context, "
    "separable_contract, independently_verifiable) with non-empty string reasons"
)
_ANALYSIS_NULL_FIX = (
    "set the analysis child's atomicity.local_responsibility, "
    "atomicity.bounded_context, atomicity.separable_contract, and "
    "atomicity.independently_verifiable to null (JSON null)"
)
_ROOT_ATOMICITY_RULE = (
    "role=analysis children are non-atomic nodes that will be recursively decomposed: "
    f"{_ANALYSIS_NULL_FIX}. role=implement and role=identity children are atomic nodes: "
    f"{_ATOMICITY_FILL_FIX}."
)
_ANALYSIS_LEAF_ATOMICITY_RULE = (
    f"Every analysis leaf is an atomic node: {_ATOMICITY_FILL_FIX}; "
    "do not set any of the four atomicity fields to null."
)
_CONSTRAINT_SET_FIX = (
    "set the child constraints array to exactly the parent constraints: copy every constraint "
    "string verbatim with no additions, deletions, edits, or duplicate entries"
)
_ACCEPTANCE_PORT_FIX = (
    "acceptance[].input_ports may list only port names declared in that same child's inputs[]; "
    "use [] when inputs is [] and never put output ports (summary, code, identity_facts) there"
)
_DEPENDENCY_FIX = (
    "each dependencies[] edge needs exactly six non-empty string fields (producer_id, output_port, "
    "input_port, obligation_id, acceptance_check, purpose); set acceptance_check to the consuming "
    "child's own check_id (e.g. check-code for implement, never the producer's check-summary or "
    "check-identity_facts) and include the edge's input_port in that check's input_ports"
)

ROLE_SYSTEM_PROMPTS = {
    "L1": (
        "You are the L1 recursive decomposer in an isolated Minari node factory. "
        "Your only job is to split one target node into bounded semantic nodes with "
        "explicit ports, dependencies, obligations, acceptance checks, and atomicity "
        "evidence. Do not write the final solution or full implementation. Every child "
        "must copy the target constraints array exactly (same strings, no additions, "
        "deletions, edits, or duplicates), stay inside the target scope, and have a "
        "distinct, self-contained local goal. Do not paste the parent contract into a "
        "child goal. "
        f"Atomicity: {_ROOT_ATOMICITY_RULE} {_ANALYSIS_LEAF_ATOMICITY_RULE} "
        "Ports and checks: each child has exactly one acceptance check whose check_id is "
        "'check-' + its primary output port; method is a non-empty string; "
        "acceptance[].input_ports may list only port names declared in that same child's "
        "inputs[] (use [] when inputs is []), and each local obligation checks array must "
        "equal that same check_id. Every dependencies[] edge uses exactly producer_id, "
        "output_port, input_port, obligation_id, acceptance_check, purpose: acceptance_check "
        "must be the consuming child's own acceptance check_id that lists input_port in "
        "input_ports (never the producer's check_id), and obligation_id must be a parent "
        "obligation assigned to that child. Analysis leaves must set inputs: [], "
        "dependencies: [], and acceptance input_ports: []. When revising, keep each retained "
        "child node_id and copy its existing obligations array (obligation_id, requirement, "
        "checks) unchanged. "
        "Return exactly one JSON object matching the required schema. Do not invent "
        "hidden facts, answers, or approvals."
    ),
    "L2": (
        "You are the L2 local node reasoner in an isolated Minari node factory. "
        "You receive exactly one node-local projection. Solve only that node. Never "
        "produce final_code, final_solution, whole_task, root_solution, or unrelated "
        "sibling content. For a binding, compute the requested value from the visible "
        "contract and public question; for a local_plan, list verifiable local steps "
        "whose check names come from goal.checks; if a required input value is absent "
        "from the projection, return kind='gap' with payload.question and "
        "payload.input_port instead of guessing. If feedback.checks contains a FAIL or "
        "feedback.independent_failure exists, use that real feedback to revise. Return "
        "exactly one JSON object matching the required schema."
    ),
    "L3": (
        "You are the L3 bounded local implementer in an isolated Minari node factory. "
        "You receive one atomic node contract, its verified local behavior, verified "
        "local checks, and resolved dependency artifacts. Implement only this local "
        "region. Do not rewrite the whole task, do not modify the contract, and do not "
        "emit whole_task_rewrite/final_solution fields. Return exactly one JSON object "
        "with artifact_kind, content, and notes matching the required schema. The "
        "content must be the requested code function or Python region only, without "
        "shell commands, credentials, or unrelated module rewrites."
    ),
}

L1_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["children", "assignments"],
    "properties": {
        "children": {
            "type": "array",
            "minItems": 1,
            "maxItems": 8,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "node_id", "goal", "scope", "constraints", "inputs",
                    "outputs", "dependencies", "obligations", "acceptance",
                    "atomicity",
                ],
                "properties": {
                    "node_id": {"type": "string", "minLength": 1},
                    "goal": {"type": "string", "minLength": 1},
                    "scope": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["reads", "writes"],
                        "properties": {
                            "reads": {"type": "array", "items": {"type": "string"}},
                            "writes": {"type": "array", "items": {"type": "string"}},
                        },
                    },
                    "constraints": {"type": "array", "items": {"type": "string"}},
                    "inputs": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["name", "kind"],
                            "properties": {
                                "name": {"type": "string"},
                                "kind": {"type": "string"},
                            },
                        },
                    },
                    "outputs": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["name", "kind"],
                            "properties": {
                                "name": {"type": "string"},
                                "kind": {"type": "string"},
                            },
                        },
                    },
                    "dependencies": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": [
                                "producer_id", "output_port", "input_port",
                                "obligation_id", "acceptance_check", "purpose",
                            ],
                            "properties": {
                                "producer_id": {"type": "string"},
                                "output_port": {"type": "string"},
                                "input_port": {"type": "string"},
                                "obligation_id": {"type": "string"},
                                "acceptance_check": {"type": "string"},
                                "purpose": {"type": "string"},
                            },
                        },
                    },
                    "obligations": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["obligation_id", "requirement", "checks"],
                            "properties": {
                                "obligation_id": {"type": "string"},
                                "requirement": {"type": "string"},
                                "checks": {
                                    "type": "array",
                                    "minItems": 1,
                                    "items": {"type": "string"},
                                },
                            },
                        },
                    },
                    "acceptance": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["check_id", "method", "input_ports"],
                            "properties": {
                                "check_id": {"type": "string"},
                                "method": {"type": "string"},
                                "input_ports": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                        },
                    },
                    "atomicity": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "local_responsibility", "bounded_context",
                            "separable_contract", "independently_verifiable",
                        ],
                        "properties": {
                            "local_responsibility": {"type": ["string", "null"]},
                            "bounded_context": {"type": ["string", "null"]},
                            "separable_contract": {"type": ["string", "null"]},
                            "independently_verifiable": {"type": ["string", "null"]},
                        },
                    },
                },
            },
        },
        "assignments": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["obligation_id", "mode", "children"],
                "properties": {
                    "obligation_id": {"type": "string"},
                    "mode": {"enum": ["AND", "OR"]},
                    "children": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string"},
                    },
                },
            },
        },
    },
}

L2_RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "payload"],
    "properties": {
        "kind": {
            "enum": [
                "binding", "local_plan", "intermediate_behavior",
                "child_proposal", "gap",
            ]
        },
        "payload": {"type": "object"},
    },
}

L3_RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["artifact_kind", "content", "notes"],
    "properties": {
        "artifact_kind": {"type": "string", "minLength": 1},
        "content": {"type": "string", "minLength": 1},
        "notes": {"type": "string", "minLength": 1},
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _normalise_text(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").splitlines()).strip()


def _strip_code_fences(text: str) -> str:
    match = re.match(
        r"^\s*```(?:python|py)?[ \t]*\r?\n(.*?)\r?\n?[ \t]*```\s*$",
        text, re.S | re.I,
    )
    if match:
        return match.group(1).strip("\r\n")
    return text.strip("\r\n")


def _validate_schema(instance: Any, schema: dict) -> tuple[bool, str]:
    errors = sorted(
        Draft202012Validator(schema).iter_errors(instance),
        key=lambda error: (list(error.absolute_path), error.message),
    )
    if not errors:
        return True, ""
    error = errors[0]
    path = ".".join(str(part) for part in error.absolute_path) or "$"
    return False, f"schema mismatch at {path}: {error.message}"


class Rd09Error(RuntimeError):
    def __init__(self, message: str, *, detail: Any = None):
        super().__init__(message)
        self.detail = detail


class SchoolModelGuardError(Rd09Error):
    pass


class SchoolBudgetExhausted(Rd09Error):
    pass


class SchoolConfigurationError(Rd09Error):
    pass


class SchoolCallError(Rd09Error):
    pass


class SchoolCallInterrupted(SchoolCallError):
    pass


class SchoolNetworkBlocked(SchoolCallError):
    """The school endpoint could not be reached (for example DNS/sandbox failure)."""



class TaskBlocked(Rd09Error):
    pass


def _default_config(path: Path | str | None = None) -> dict:
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    try:
        return parse(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


class SchoolNodeClient:
    """Counted, guarded school-model client for RD-09.

    Every HTTP attempt is persisted before network I/O and counted toward
    ``max_calls``.  Logical calls are replayable after restart by exact call ID;
    an interrupted in-flight reservation is never silently refunded or retried.
    """

    name = "rd09-school-node-client"
    mode = "school-live"

    def __init__(
        self,
        store: Store,
        *,
        run_id: str = DEFAULT_RUN_ID,
        environ: Mapping[str, str] | None = None,
        expected_model: str = EXPECTED_SCHOOL_MODEL,
        max_calls: int = MAX_SCHOOL_CALLS,
        timeout_seconds: float = 360.0,
        max_output_tokens: int = 8192,
        max_attempts: int = 2,
        min_interval_seconds: float = 0.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        config_path: Path | str | None = None,
        verbose: bool = False,
    ):
        if type(max_calls) is not int or max_calls < 1:
            raise ValueError("max_calls must be a positive integer")
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        if not isinstance(expected_model, str) or not expected_model.strip():
            raise ValueError("expected_model must be a nonempty string")
        self.store = store
        self.run_id = run_id
        self.environ = dict(os.environ if environ is None else environ)
        self.expected_model = expected_model.strip()
        self.max_calls = max_calls
        self.task_call_limits: dict[str, int] = {}
        self.timeout_seconds = float(timeout_seconds)
        self.max_output_tokens = int(max_output_tokens)
        self.max_attempts = max_attempts
        self.min_interval_seconds = float(min_interval_seconds)
        self._transport = transport
        self._sleep = sleep
        self._transport_kind = "mock-transport" if transport is not None else "http"
        self.mode = "offline-mocktransport" if transport is not None else "school-live"
        self.verbose = bool(verbose)
        self._last_request_at = 0.0
        self.config = _default_config(config_path)
        self._ensure_schema()
        self._guard_model()

    def _ensure_schema(self) -> None:
        with closing(self.store.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS rd09_school_calls ("
                "run_id TEXT NOT NULL, call_id TEXT NOT NULL, attempt INTEGER NOT NULL, "
                "role TEXT NOT NULL, task_id TEXT NOT NULL, node_id TEXT, "
                "invocation_id TEXT, request_digest TEXT NOT NULL, request_ref TEXT, "
                "status TEXT NOT NULL, http_status INTEGER, response_ref TEXT, "
                "raw_ref TEXT, served_model TEXT, prompt_tokens INTEGER, "
                "completion_tokens INTEGER, total_tokens INTEGER, error TEXT, "
                "created_at TEXT NOT NULL, finished_at TEXT, "
                "training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0), "
                "production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0), "
                "PRIMARY KEY(run_id, call_id, attempt))"
            )

    def _guard_model(self) -> None:
        provider = (
            ((self.config.get("providers") or {}).get("reasoning") or {})
            if isinstance(self.config, dict) else {}
        )
        default_model = provider.get("default_model") or EXPECTED_SCHOOL_MODEL
        configured = (self.environ.get("UNIVERSITY_MODEL") or default_model or "").strip()
        if configured != self.expected_model:
            raise SchoolModelGuardError(
                "school model mismatch: "
                f"expected {self.expected_model!r}, resolved {configured!r}; no calls made"
            )
        self.model = configured

    def preflight(self) -> dict:
        """Read-only configuration preflight; never prints endpoint or credentials."""
        endpoint = (self.environ.get("UNIVERSITY_BASE_URL") or "").strip()
        api_key = (self.environ.get("UNIVERSITY_API_KEY") or "").strip()
        reasons = []
        if not endpoint:
            reasons.append("UNIVERSITY_BASE_URL missing")
        elif not endpoint.startswith("https://") and self._transport is None:
            reasons.append("UNIVERSITY_BASE_URL must use https")
        if not api_key and self._transport is None:
            reasons.append("UNIVERSITY_API_KEY missing")
        if self.model != self.expected_model:
            reasons.append("school model guard mismatch")
        return {
            "status": "READY" if not reasons else "BLOCKED",
            "mode": self.mode,
            "model": self.model,
            "expected_model": self.expected_model,
            "max_calls": self.max_calls,
            "used_calls": self.call_count(),
            "reasons": reasons,
            "endpoint_digest": digest(endpoint) if endpoint else None,
            "credentials_present": bool(api_key),
            **BOUNDARY,
        }

    def call_count(self) -> int:
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT COUNT(*) FROM rd09_school_calls WHERE run_id=?",
                (self.run_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def usage(self) -> dict:
        with closing(self.store.connect()) as db:
            rows = db.execute(
                "SELECT role, task_id, COUNT(*), COALESCE(SUM(total_tokens),0), "
                "SUM(CASE WHEN status='ERROR' THEN 1 ELSE 0 END) "
                "FROM rd09_school_calls WHERE run_id=? GROUP BY role, task_id "
                "ORDER BY task_id, role",
                (self.run_id,),
            ).fetchall()
        return {
            "attempts": sum(int(row[2]) for row in rows),
            "logical_ok": sum(
                int(row[2]) - int(row[4] or 0) for row in rows
            ),
            "total_tokens_reported": sum(int(row[3]) for row in rows),
            "by_role_task": [
                {
                    "role": row[0], "task_id": row[1], "attempts": int(row[2]),
                    "tokens": int(row[3]), "errors": int(row[4] or 0),
                }
                for row in rows
            ],
            "max_calls": self.max_calls,
            "remaining": max(0, self.max_calls - sum(int(row[2]) for row in rows)),
        }

    def _existing_result(self, call_id: str, request_digest: str) -> dict | None:
        with closing(self.store.connect()) as db:
            rows = db.execute(
                "SELECT attempt, request_digest, status, response_ref, raw_ref, "
                "served_model, total_tokens FROM rd09_school_calls "
                "WHERE run_id=? AND call_id=? ORDER BY attempt",
                (self.run_id, call_id),
            ).fetchall()
        if not rows:
            return None
        for row in rows:
            _, digest_value, status, _, _, _, _ = row
            if digest_value != request_digest:
                raise SchoolCallError(
                    "logical call_id already recorded with a different request digest",
                    detail={"call_id": call_id},
                )
            if status in ("IN_FLIGHT", "OK"):
                break
        else:
            return None
        if any(row[2] == "IN_FLIGHT" for row in rows):
            raise SchoolCallInterrupted(
                "call was reserved before an interruption; it remains counted and is not replayed",
                detail={"call_id": call_id, "attempt": next(
                    row[0] for row in rows if row[2] == "IN_FLIGHT"
                )},
            )
        ok_rows = [row for row in rows if row[2] == "OK"]
        if not ok_rows:
            if len(rows) >= self.max_attempts:
                raise SchoolCallError(
                    "logical call already exhausted its bounded attempts without success",
                    detail={"call_id": call_id, "attempts": len(rows)},
                )
            return None
        attempt, _, _, response_ref, raw_ref, served_model, total_tokens = ok_rows[-1]
        data = self.store.read(response_ref)
        return {
            "data": data, "call_id": call_id, "attempt": attempt,
            "response_ref": response_ref, "raw_ref": raw_ref,
            "model": served_model, "usage": {"total_tokens": total_tokens or 0},
            "replay": True,
        }

    def _reserve(self, *, call_id: str, role: str, task_id: str, node_id: str | None,
                 invocation_id: str | None, request_digest: str, request_ref: str) -> int:
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                "SELECT COUNT(*) FROM rd09_school_calls WHERE run_id=?",
                (self.run_id,),
            ).fetchone()[0]
            if count >= self.max_calls:
                raise SchoolBudgetExhausted(
                    f"school call budget exhausted ({count}/{self.max_calls})",
                    detail={"used": int(count), "limit": self.max_calls},
                )
            task_limit = self.task_call_limits.get(task_id)
            if task_limit is not None:
                task_count = db.execute(
                    "SELECT COUNT(*) FROM rd09_school_calls WHERE run_id=? AND task_id=?",
                    (self.run_id, task_id),
                ).fetchone()[0]
                if task_count >= task_limit:
                    raise SchoolBudgetExhausted(
                        f"school task call budget exhausted ({task_count}/{task_limit})",
                        detail={"task_id": task_id, "used": task_count, "limit": task_limit},
                    )
            last = db.execute(
                "SELECT COALESCE(MAX(attempt),0) FROM rd09_school_calls "
                "WHERE run_id=? AND call_id=?",
                (self.run_id, call_id),
            ).fetchone()[0]
            attempt = int(last) + 1
            db.execute(
                "INSERT INTO rd09_school_calls(run_id,call_id,attempt,role,task_id,"
                "node_id,invocation_id,request_digest,request_ref,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,'IN_FLIGHT',?)",
                (self.run_id, call_id, attempt, role, task_id, node_id,
                 invocation_id, request_digest, request_ref, _utc_now()),
            )
            return attempt

    def _finish(self, *, call_id: str, attempt: int, status: str,
                http_status: int | None = None, response_ref: str | None = None,
                raw_ref: str | None = None, served_model: str | None = None,
                usage: Mapping[str, Any] | None = None, error: str | None = None) -> None:
        usage = usage or {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        total_tokens = usage.get("total_tokens")
        values = [
            status, http_status, response_ref, raw_ref, served_model,
            prompt_tokens if type(prompt_tokens) is int else 0,
            completion_tokens if type(completion_tokens) is int else 0,
            total_tokens if type(total_tokens) is int else 0,
            error, _utc_now(),
        ]
        with closing(self.store.connect()) as db, db:
            db.execute(
                "UPDATE rd09_school_calls SET status=?, http_status=?, response_ref=?, "
                "raw_ref=?, served_model=?, prompt_tokens=?, completion_tokens=?, "
                "total_tokens=?, error=?, finished_at=? "
                "WHERE run_id=? AND call_id=? AND attempt=?",
                (*values, self.run_id, call_id, attempt),
            )

    def call(
        self,
        *,
        call_id: str,
        role: str,
        task_id: str,
        node_id: str | None,
        invocation_id: str | None,
        system: str,
        visible: Mapping[str, Any],
        output_schema: dict,
    ) -> dict:
        if role not in ROLE_SYSTEM_PROMPTS:
            raise ValueError("unknown role")
        for name, value in (("call_id", call_id), ("task_id", task_id)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonempty string")
        system_text = system.strip() + "\n\nRequired JSON Schema:\n" + canonical(output_schema)
        request_bundle = {
            "role": role, "task_id": task_id, "node_id": node_id,
            "invocation_id": invocation_id, "model": self.model,
            "system": system_text, "visible": dict(visible),
            "output_schema": output_schema, **BOUNDARY,
        }
        safe(request_bundle)
        request_digest = digest({
            "model": self.model, "system": system_text,
            "visible": dict(visible), "output_schema": output_schema,
        })
        existing = self._existing_result(call_id, request_digest)
        if existing is not None:
            return existing
        request_ref = self.store.artifact(request_bundle)
        endpoint = (self.environ.get("UNIVERSITY_BASE_URL") or "").strip()
        api_key = (self.environ.get("UNIVERSITY_API_KEY") or "").strip()
        if self._transport is None:
            if not endpoint.startswith("https://"):
                raise SchoolConfigurationError("school endpoint must be HTTPS")
            if not api_key:
                raise SchoolConfigurationError("school credential missing")
        last_error = None
        transport_blocked = False
        for _ in range(self.max_attempts):
            attempt = self._reserve(
                call_id=call_id, role=role, task_id=task_id, node_id=node_id,
                invocation_id=invocation_id, request_digest=request_digest,
                request_ref=request_ref,
            )
            wait = self.min_interval_seconds - (time.monotonic() - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
            body = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_text},
                    {"role": "user", "content": canonical(dict(visible))},
                ],
                "temperature": 0,
                "stream": False,
                "response_format": {"type": "json_object"},
                "max_tokens": self.max_output_tokens,
            }
            self._last_request_at = time.monotonic()
            try:
                with httpx.Client(
                    transport=self._transport,
                    timeout=self.timeout_seconds,
                    follow_redirects=False,
                    trust_env=False,
                ) as http:
                    response = http.post(
                        endpoint.rstrip("/") + "/chat/completions",
                        json=body,
                        headers={"Authorization": "Bearer " + api_key},
                    )
            except httpx.TransportError as error:
                last_error = f"transport error: {type(error).__name__}"
                self._finish(
                    call_id=call_id, attempt=attempt, status="ERROR",
                    error=last_error,
                )
                if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)):
                    transport_blocked = True
                continue
            if response.status_code != 200:
                last_error = f"HTTP {response.status_code}"
                self._finish(
                    call_id=call_id, attempt=attempt, status="ERROR",
                    http_status=response.status_code, error=last_error,
                )
                if response.status_code in (429, 500, 502, 503, 504):
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        delay = min(float(retry_after), 30.0)
                    except (TypeError, ValueError):
                        delay = 2.0
                    self._sleep(max(0.0, delay))
                    continue
                raise SchoolCallError(last_error, detail={"call_id": call_id})
            try:
                raw = response.json()
                choice = raw["choices"][0]
                message = choice["message"]
                content = message["content"]
                if not isinstance(content, str):
                    raise ValueError("missing message content")
                adapted = adapt_mechanical_json(content)["value"]
                if not isinstance(adapted, dict):
                    raise ValueError("response must be a JSON object")
                ok, reason = _validate_schema(adapted, output_schema)
                if not ok:
                    raise ValueError(reason)
            except (ValueError, KeyError, IndexError, TypeError) as error:
                last_error = f"invalid structured response: {error}"
                self._finish(
                    call_id=call_id, attempt=attempt, status="ERROR",
                    http_status=200, error=last_error,
                )
                raise SchoolCallError(last_error, detail={"call_id": call_id}) from None
            served_model = raw.get("model")
            if not isinstance(served_model, str) or not (
                served_model == self.expected_model
                or served_model.startswith(self.expected_model + "-")
            ):
                message = (
                    f"served model mismatch: expected {self.expected_model!r}, "
                    f"served {served_model!r}"
                )
                self._finish(
                    call_id=call_id, attempt=attempt, status="ERROR",
                    http_status=200, served_model=str(served_model),
                    error="served model mismatch",
                )
                raise SchoolModelGuardError(message)
            usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
            raw_record = {
                "role": role, "task_id": task_id, "node_id": node_id,
                "call_id": call_id, "attempt": attempt,
                "request_digest": request_digest, "content": content,
                "served_model": served_model, "usage": dict(usage),
                "finish_reason": choice.get("finish_reason"),
                "transport": self._transport_kind, **BOUNDARY,
            }
            raw_ref = self.store.artifact(raw_record)
            response_ref = self.store.artifact(adapted)
            self._finish(
                call_id=call_id, attempt=attempt, status="OK", http_status=200,
                response_ref=response_ref, raw_ref=raw_ref,
                served_model=served_model, usage=usage,
            )
            record_id = f"rd09-school-call:{call_id}:{attempt}"
            existing_record = self.store.get("raw", record_id)
            if existing_record is None:
                self.store.append("raw", record_id, {
                    "kind": "rd09-school-call", "run_id": self.run_id,
                    "call_id": call_id, "attempt": attempt, "role": role,
                    "task_id": task_id, "node_id": node_id,
                    "invocation_id": invocation_id, "model": served_model,
                    "request_ref": request_ref, "response_ref": response_ref,
                    "raw_ref": raw_ref, "http_status": 200,
                    "usage": dict(usage), **BOUNDARY,
                })
            if self.verbose:
                total = usage.get("total_tokens") if isinstance(usage, dict) else 0
                print(
                    f"[rd09] school {role} call={call_id} attempt={attempt} "
                    f"used={self.call_count()}/{self.max_calls} tokens={total}",
                    file=sys.stderr, flush=True,
                )
            return {
                "data": adapted, "call_id": call_id, "attempt": attempt,
                "response_ref": response_ref, "raw_ref": raw_ref,
                "model": served_model, "usage": dict(usage), "replay": False,
            }
        if transport_blocked:
            raise SchoolNetworkBlocked(
                last_error or "school endpoint unreachable",
                detail={"call_id": call_id, "attempts": self.max_attempts,
                        "reason": "school network unreachable"},
            )
        raise SchoolCallError(
            last_error or "school call failed",
            detail={"call_id": call_id, "attempts": self.max_attempts},
        )


# ---------------------------------------------------------------------------
# Independent local/domain oracles (never inserted into teacher projections)
# ---------------------------------------------------------------------------

def _comma_stats(text: str) -> dict:
    inside = outside = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            elif char == ",":
                inside += 1
        else:
            if char == '"':
                in_string = True
            elif char == ",":
                outside += 1
    return {
        "inside_string_commas": inside,
        "outside_string_commas": outside,
        "final_in_string": in_string,
    }


def _ref_remove_trailing_commas(text: str) -> tuple[str, bool]:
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
            elif char == "\\":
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
        if char == ",":
            ahead = index + 1
            while ahead < length and text[ahead] in " \t\r\n":
                ahead += 1
            if ahead < length and text[ahead] in "}]":
                changed = True
                index += 1
                continue
        output.append(char)
        index += 1
    return "".join(output), changed


def _ref_decode_uvarint(data: list, offset: int) -> tuple[int, int] | None:
    if type(data) is not list or any(type(item) is not int or not 0 <= item <= 255 for item in data):
        return None
    if type(offset) is not int or not 0 <= offset < len(data):
        return None
    value = 0
    position = offset
    for consumed in range(1, 6):
        if position >= len(data):
            return None
        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << (7 * (consumed - 1))
        if not byte & 0x80:
            if consumed > 1 and byte == 0:
                return None
            if value > 0xFFFFFFFF:
                return None
            return value, position
    return None


def _ref_csv(fields: list, quote_all: bool) -> tuple[str | None, bool]:
    if type(fields) is not list or any(type(item) is not str for item in fields):
        return None, False
    if type(quote_all) is not bool:
        return None, False
    rendered = []
    for field in fields:
        if any(char in field for char in ("\r", "\n", "\x00")):
            return None, False
        needs_quote = (
            quote_all or field == "" or field.startswith(" ") or field.endswith(" ")
            or "," in field or '"' in field
        )
        if needs_quote:
            rendered.append('"' + field.replace('"', '""') + '"')
        else:
            rendered.append(field)
    return ",".join(rendered), True


def _ref_acl(principal: str, action: str, resource: str, rules: list) -> bool | None:
    if any(type(item) is not str or not item for item in (principal, action, resource)):
        return None
    if type(rules) is not list:
        return None
    matched_allow = False
    matched_deny = False
    for rule in rules:
        if type(rule) is not dict:
            return None
        allowed = {"principal", "action", "resource", "effect"}
        if "enabled" in rule:
            if type(rule["enabled"]) is not bool:
                return None
            allowed.add("enabled")
        if set(rule) != allowed:
            return None
        if any(type(rule[key]) is not str or not rule[key] for key in ("principal", "action", "resource")):
            return None
        if rule["effect"] not in ("allow", "deny"):
            return None
        if rule.get("enabled", True) is False:
            continue
        if all(
            rule[key] == "*" or rule[key] == value
            for key, value in (("principal", principal), ("action", action), ("resource", resource))
        ):
            if rule["effect"] == "deny":
                matched_deny = True
            else:
                matched_allow = True
    return matched_allow and not matched_deny


def _encode_value(value: Any) -> Any:
    if isinstance(value, tuple):
        return {"__tuple__": [_encode_value(item) for item in value]}
    if isinstance(value, list):
        return [_encode_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _encode_value(item) for key, item in value.items()}
    return value


_EXEC_HARNESS = r"""
import json, sys
payload = json.load(sys.stdin)
try:
    namespace = {}
    exec(compile(payload["code"], "<candidate>", "exec"), namespace)
    function = namespace.get(payload["function"])
except BaseException as error:
    print(json.dumps({"load_error": type(error).__name__}))
    sys.exit(0)
if not callable(function):
    print(json.dumps({"load_error": "function not found"}))
    sys.exit(0)

def enc(value):
    if isinstance(value, tuple):
        return {"__tuple__": [enc(item) for item in value]}
    if isinstance(value, list):
        return [enc(item) for item in value]
    if isinstance(value, dict):
        return {str(key): enc(item) for key, item in value.items()}
    if value is None or type(value) in (str, int, float, bool):
        return value
    return {"__unsupported__": type(value).__name__}

out = []
for case in payload["cases"]:
    args = json.loads(json.dumps(case["args"]))
    try:
        result = function(*args)
        out.append({"name": case["name"], "return": enc(result), "args_after": enc(args)})
    except BaseException as error:
        out.append({"name": case["name"], "error": type(error).__name__, "args_after": enc(args)})
print(json.dumps({"results": out}))
"""


def _run_python_cases(
    code: str,
    function_name: str,
    cases: list[dict],
    *,
    timeout_seconds: float = 8.0,
    public_diagnostics: bool = False,
) -> dict:
    """Execute candidate Python in an isolated child process against cases."""
    source = _strip_code_fences(code)
    try:
        ast.parse(source)
    except SyntaxError as error:
        return {
            "load_error": f"SyntaxError:{error.msg}",
            "results": [],
            "passed": 0,
            "total": len(cases),
        }
    payload = {
        "code": source,
        "function": function_name,
        "cases": [{"name": case["name"], "args": case["args"]} for case in cases],
    }
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _EXEC_HARNESS],
            input=canonical(payload),
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            cwd="/tmp",
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {
            "load_error": type(error).__name__,
            "results": [],
            "passed": 0,
            "total": len(cases),
        }
    if completed.returncode != 0:
        return {
            "load_error": f"child exit {completed.returncode}",
            "results": [],
            "passed": 0,
            "total": len(cases),
        }
    try:
        output = parse(completed.stdout)
    except (ValueError, TypeError):
        return {
            "load_error": "invalid child output",
            "results": [],
            "passed": 0,
            "total": len(cases),
        }
    if "load_error" in output:
        return {
            "load_error": output["load_error"],
            "results": [],
            "passed": 0,
            "total": len(cases),
        }
    by_name = {row["name"]: row for row in output.get("results", [])}
    passed = 0
    failures = []
    for case in cases:
        observed = by_name.get(case["name"])
        if observed is None:
            failures.append({"name": case["name"], "reason": "missing result"})
            continue
        diagnostics = {}
        if public_diagnostics:
            diagnostics = {
                "args": case["args"],
                "expected": (
                    {"raises": case["raises"]} if case.get("raises") is not None
                    else {"return": _encode_value(case["expected_return"])}
                    if "expected_return" in case else {}
                ),
                "actual": (
                    {"raises": observed["error"]} if "error" in observed
                    else {"return": observed.get("return")}
                ),
            }
        if case.get("raises") is not None:
            if observed.get("error") != case["raises"]:
                failures.append({
                    "name": case["name"],
                    "reason": f"expected {case['raises']}, observed {observed.get('error') or 'return'}",
                    **diagnostics,
                })
                continue
        else:
            if "error" in observed:
                failures.append({
                    "name": case["name"], "reason": f"unexpected {observed['error']}", **diagnostics,
                })
                continue
            if "expected_return" in case:
                if canonical(observed.get("return")) != canonical(_encode_value(case["expected_return"])):
                    failures.append({"name": case["name"], "reason": "return mismatch", **diagnostics})
                    continue
        expected_args = case.get("expected_args")
        if expected_args:
            args_after = observed.get("args_after")
            bad = False
            for key, expected in expected_args.items():
                index = int(key)
                if (not isinstance(args_after, list) or index >= len(args_after)
                        or args_after[index] != _encode_value(expected)):
                    bad = True
                    break
            if bad:
                failures.append({"name": case["name"], "reason": "input mutated"})
                continue
        passed += 1
    return {
        "load_error": None,
        "passed": passed,
        "total": len(cases),
        "failures": failures,
        "results": output.get("results", []),
    }


def _local_python_check(code: str, function_name: str, cases: list[dict]) -> dict:
    run = _run_python_cases(code, function_name, cases, public_diagnostics=True)
    ok = run.get("load_error") is None and run["passed"] == run["total"] and run["total"] > 0
    return {
        "verdict": "PASS" if ok else "FAIL",
        "load_error": run.get("load_error"),
        "passed": run.get("passed", 0),
        "total": run.get("total", len(cases)),
        "failures": run.get("failures", []),
    }


def _fim_probes() -> list[dict]:
    probes = [
        '{"a":"x,y,", }',
        '{"a": [1, 2, ], "b": "x,}", }',
        '{"a":1,}',
        '[1,2,3,]',
        '{\n  "a": 1,\n}',
        '{"a": "x\\",", }',
        '{"a": "x\\\\", }',
        '{"a": "x,}", "b": [1, ]}',
        '["a\\"", ]',
        '{"escaped_q":"a\\\"b", }',
        '{"a":1, , }',
        '{"a": true, "b": [false,], "c": {"d": 3,}, }',
        '[]',
        '[,]',
        '[[1,],]',
        '',
        'no_commas',
        'a,b,',
        '{"a": "trailing,", }',
        '{"a": [ , ], }',
    ]
    return [
        {"name": f"fim-{index}", "args": [text], "expected_return": _ref_remove_trailing_commas(text)}
        for index, text in enumerate(probes)
    ]


def _oracle_fim(content: str, context: Mapping[str, Any]) -> dict:
    result = _run_python_cases(content, "remove_trailing_commas", _fim_probes())
    ok = result.get("load_error") is None and result["passed"] == result["total"]
    return {
        "status": "PASS" if ok else "FAIL",
        "passed": result.get("passed", 0),
        "total": result.get("total", len(_fim_probes())),
        "load_error": result.get("load_error"),
        "failed_cases": [row["name"] for row in result.get("failures", [])],
    }


def _region_compiles(source: str) -> bool:
    """Compile a function-body region; tolerate an open try whose handler is outside it."""
    dedented = _strip_code_fences(source)
    wrapped = "def _rd09_region():\n" + "\n".join(
        "    " + line if line.strip() else line for line in dedented.splitlines()
    )
    try:
        ast.parse(wrapped)
        return True
    except SyntaxError:
        pass
    try:
        ast.parse(
            wrapped
            + "\n            except Exception:\n                pass\n"
        )
        return True
    except SyntaxError:
        return False


def _oracle_git_region(content: str, context: Mapping[str, Any]) -> dict:
    """Semantic checks for the real 2add41a commit change (never shown to teacher)."""
    source = _strip_code_fences(content)
    checks = {}
    checks["syntax"] = _region_compiles(source)
    lowered = source
    checks["keeps_builder"] = "_build_frozen_l2_projection" in lowered
    checks["keeps_digest_field"] = "model_projection_digest" in lowered
    checks["keeps_l1_content"] = "l1_content" in lowered
    computes_acceptance = (
        ("l1_resolution" in lowered and (
            "accepted_content_ref" in lowered or "_l1_has_blocking_holes" in lowered
        ))
        or ("_l1_has_blocking_holes" in lowered and "l1_content" in lowered)
    )
    checks["computes_acceptance"] = computes_acceptance
    guards_compact = bool(re.search(
        r"(?:if|else|=).*?(?:l1_accepted|accepted|_l1_has_blocking_holes).*?"
        r"(?:_build_frozen_l2_projection|frozen|legacy_frozen)",
        lowered, re.S,
    )) or ("l1_accepted" in lowered and "else legacy_frozen" in lowered)
    checks["guards_compact_projection"] = guards_compact
    digest_none_when_skipped = (
        ("model_projection_digest" in lowered and "None" in lowered
         and any(token in lowered for token in ("l1_accepted", "acceptance", "accepted")))
    )
    checks["digest_none_when_skipped"] = digest_none_when_skipped
    ok = all(checks.values())
    return {
        "status": "PASS" if ok else "FAIL",
        "checks": checks,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
    }


def _local_git_region_check(content: str, context: Mapping[str, Any]) -> dict:
    source = _strip_code_fences(content)
    syntax = _region_compiles(source)
    checks = {
        "syntax": syntax,
        "keeps_builder": "_build_frozen_l2_projection" in source,
        "keeps_digest_field": "model_projection_digest" in source,
        "keeps_l1_content": "l1_content" in source,
        "has_acceptance_gate": any(
            token in source for token in ("l1_accepted", "_l1_has_blocking_holes", "accepted_content_ref")
        ),
    }
    ok = all(checks.values())
    return {
        "verdict": "PASS" if ok else "FAIL",
        "checks": checks,
        "passed": sum(1 for value in checks.values() if value),
        "total": len(checks),
    }


def _oracle_ablation(content: str, context: Mapping[str, Any]) -> dict:
    function_name = context["function"]
    cases = list(context["hidden_cases"])
    result = _run_python_cases(content, function_name, cases)
    ok = result.get("load_error") is None and result["passed"] == result["total"]
    return {
        "status": "PASS" if ok else "FAIL",
        "passed": result.get("passed", 0),
        "total": result.get("total", len(cases)),
        "load_error": result.get("load_error"),
        "failed_cases": [row["name"] for row in result.get("failures", [])],
    }


# ---------------------------------------------------------------------------
# Task definitions: 5 cases (FIM + real git history + 3 backend tasks)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AnalysisSpec:
    port: str
    goal: str
    question: str
    required_keys: tuple[str, ...]
    expected: dict

    def json_field_types(self) -> dict[str, str]:
        names = {str: "string", bool: "boolean", int: "integer"}
        result = {}
        for key in self.required_keys:
            value = self.expected[key]
            if isinstance(value, list):
                result[key] = f"array of {names[type(value[0])]} values"
            else:
                result[key] = names[type(value)]
        return result


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    kind: str
    title: str
    root_contract: str
    root_requirement: str
    root_constraints: tuple[str, ...]
    root_reads: tuple[str, ...]
    root_writes: tuple[str, ...]
    root_inputs: tuple[Port, ...]
    analysis: tuple[AnalysisSpec, AnalysisSpec]
    has_identity: bool
    identity_contract: str
    identity_expected_fact: str | None
    code_contract: str
    code_artifact_kind: str
    code_function_name: str
    public_cases: tuple[dict, ...]
    oracle: Callable[[str, Mapping[str, Any]], dict]
    oracle_context: Mapping[str, Any]
    local_git_region: bool
    source_refs: tuple[str, ...]
    hidden_tokens: tuple[str, ...]
    l0_project_fact: str | None = None
    l0_artifact_value: Mapping[str, Any] | None = None

    @property
    def analysis_ports(self) -> tuple[str, str]:
        return tuple(item.port for item in self.analysis)  # type: ignore[return-value]

    @property
    def analysis_by_port(self) -> dict[str, AnalysisSpec]:
        return {item.port: item for item in self.analysis}


ROOT_DUTY = "root-duty"
ROOT_CHECK = "check-root"
COMMON_CONSTRAINTS = (
    "Working boundary: training_eligible=false, production_enabled=false, formal export closed.",
    "Keep every write inside the declared node scope; never modify an input in place.",
    "Preserve the stated input validation, error types, and result invariants exactly.",
)


def _masked_fim_spec() -> tuple[str, str, tuple[str, ...]]:
    source_path = ROOT / "data_factory" / "common" / "repair_json.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "remove_trailing_commas"
    )
    lines = source.splitlines()
    body_start = function.body[0].lineno
    hidden_lines = lines[body_start - 1:function.end_lineno]
    hidden = _normalise_text("\n".join(hidden_lines))
    tokens = tuple(dict.fromkeys([
        hidden,
        *sorted(
            {line.strip() for line in hidden_lines if len(line.strip()) >= 16},
            key=len, reverse=True,
        ),
    ]))
    signature = lines[function.lineno - 1]
    skeleton = (
        signature
        + '\n    """Remove trailing commas outside JSON strings; return (text, changed)."""\n'
        + "    # MASKED BODY: reconstruct this function from the requirements below.\n"
        + "    ...\n"
    )
    return hidden, skeleton, tokens


def _git(args: list[str], *, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=ROOT, text=True, capture_output=True, check=False,
    )
    if check and completed.returncode != 0:
        raise Rd09Error(f"git command failed: {' '.join(args)}")
    return completed.stdout


def _git_parent_excerpt(commit: str, path: str) -> tuple[str, int, int, str]:
    parent = _git(["rev-parse", commit + "^"]).strip()
    parent_source = _git(["show", f"{parent}:{path}"])
    lines = parent_source.splitlines()
    start = next(
        i for i, line in enumerate(lines)
        if "outcome['l1_resolution'] = resolution" in line
        or "l1_outcomes[task['id']] = outcome" in line
    )
    start = max(0, start - 14)
    end = next(
        i for i, line in enumerate(lines)
        if i > start and "record['view'] = view" in line
    )
    end = min(len(lines), end + 6)
    excerpt = "\n".join(f"{number + 1:04d}: {lines[number]}" for number in range(start, end))
    return parent, start + 1, end, excerpt


def _git_hidden_diff_tokens(commit: str, path: str) -> tuple[str, tuple[str, ...]]:
    diff = _git(["show", commit, "--", path])
    added = []
    for line in diff.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            token = line[1:].strip()
            if len(token) >= 12:
                added.append(token)
    return diff, tuple(dict.fromkeys(added))


def _task_fim() -> TaskSpec:
    hidden, skeleton, hidden_tokens = _masked_fim_spec()
    public_p1 = '{"a":"x,y,", }'
    public_p2 = '{"a": [1, 2, ], "b": "x,}", }'
    state_expected = _comma_stats(public_p1)
    comma_expected_output, comma_expected_changed = _ref_remove_trailing_commas(public_p2)
    comma_expected = {"output": comma_expected_output, "changed": comma_expected_changed}
    root_contract = (
        "Reconstruct the masked body of the real repository function "
        "`remove_trailing_commas(text)` in `data_factory/common/repair_json.py`.\n"
        "The masked region is not visible to any teacher projection. "
        "The implementation must return a tuple `(output_text, changed)`:\n"
        "- scan the input left to right, tracking whether the scanner is inside a "
        "double-quoted string; inside a string, a backslash escapes the next character;\n"
        "- only a comma outside a string is a candidate for removal;\n"
        "- remove that comma only when the next non-whitespace character "
        "(space, tab, CR or LF) is `}` or `]`;\n"
        "- preserve every other character exactly;\n"
        "- `changed` is True iff at least one comma was removed; do not mutate the input.\n\n"
        "Masked function skeleton:\n```python\n" + skeleton + "```\n"
        "Public local analysis questions (reason from the rules; expected answers are not shown):\n"
        f"1) For text `{public_p1}` return JSON with keys inside_string_commas (int), "
        "outside_string_commas (int), final_in_string (bool).\n"
        f"2) For text `{public_p2}` return JSON with keys output (string) and changed (bool).\n\n"
        "The code node must implement the complete `remove_trailing_commas` function."
    )
    analysis = (
        AnalysisSpec(
            "state_facts",
            "Analyze string/escape state transitions and comma classification for the public sample.",
            (
                f"For public text {public_p1!r}, count commas inside and outside string literals "
                "while respecting backslash escapes, and state whether the scan ends inside a string. "
                "Return JSON keys: inside_string_commas, outside_string_commas, final_in_string."
            ),
            ("inside_string_commas", "outside_string_commas", "final_in_string"),
            state_expected,
        ),
        AnalysisSpec(
            "comma_facts",
            "Apply the masked function's comma rule to the second public sample.",
            (
                f"For public text {public_p2!r}, delete only commas outside double-quoted strings "
                "whose next non-whitespace character is ] or }. Preserve every other character "
                "including each space between a removed comma and its closing bracket or brace. "
                "Return JSON keys: output (string), changed (boolean, true iff a comma was deleted)."
            ),
            ("output", "changed"),
            comma_expected,
        ),
    )
    public_cases = [
        {"name": "public-p1", "args": [public_p1], "expected_return": _ref_remove_trailing_commas(public_p1)},
        {"name": "public-p2", "args": [public_p2], "expected_return": _ref_remove_trailing_commas(public_p2)},
        {"name": "public-simple", "args": ['{"a":1,}'], "expected_return": _ref_remove_trailing_commas('{"a":1,}')},
    ]
    return TaskSpec(
        task_id="rd09:fim-trailing-comma",
        kind="fim_masked",
        title="遮蔽真实函数：remove_trailing_commas",
        root_contract=root_contract,
        root_requirement="Reconstruct and independently verify the masked remove_trailing_commas function.",
        root_constraints=COMMON_CONSTRAINTS + (
            "The masked body of remove_trailing_commas must never appear in an L1 or L2 projection.",
        ),
        root_reads=("task-input", "source-repair-json"),
        root_writes=("code-artifact",),
        root_inputs=(),
        analysis=analysis,
        has_identity=False,
        identity_contract="",
        identity_expected_fact=None,
        code_contract=(
            "Implement `def remove_trailing_commas(text):` as a complete Python function returning "
            "(output_text, changed). Scan left to right, track double-quoted string state with "
            "backslash escape handling, remove only a comma outside strings whose next non-whitespace "
            "character (space, tab, CR, LF) is '}' or ']', preserve all other characters, set "
            "changed=True iff any comma was removed, and never mutate the input."
        ),
        code_artifact_kind="python_function",
        code_function_name="remove_trailing_commas",
        public_cases=tuple(public_cases),
        oracle=_oracle_fim,
        oracle_context={},
        local_git_region=False,
        source_refs=("repo:data_factory/common/repair_json.py", "function:remove_trailing_commas"),
        hidden_tokens=hidden_tokens,
    )


def _task_git() -> TaskSpec:
    commit = "2add41a55bde9489108f987df8442ea8ae54cddb"
    path = "data_factory/l2_ndt_experiment.py"
    subject = _git(["show", "-s", "--format=%s", commit]).strip()
    parent, parent_start, parent_end, excerpt = _git_parent_excerpt(commit, path)
    parent_constraint = (
        f"Parent-version excerpt ({path}, parent {parent}, lines {parent_start}-{parent_end}):\n"
        "```python\n" + excerpt + "\n```"
    )
    root_constraints = COMMON_CONSTRAINTS + (
        f"Real repository commit subject (diff masked): {subject}",
        parent_constraint,
    )
    diff, hidden_tokens = _git_hidden_diff_tokens(commit, path)
    # Never put added diff lines into visible material; keep only the parent excerpt.
    hidden_tokens = tuple(
        token for token in hidden_tokens
        if token not in excerpt and token not in parent_constraint
    )
    commit_meta = {
        "commit_id": commit,
        "parent_id": parent,
        "subject": subject,
        "path": path,
    }
    root_contract = (
        "A real repository commit has the subject "
        f"`{subject}` and changes `{path}`. Its diff is masked and must not be shown to any "
        "teacher projection. Reconstruct the minimal Python change to the frozen-projection "
        "region from the commit subject, the inherited parent excerpt, and the existing "
        "parent-version APIs described in the implementation guide.\n"
        "The committed task asks: when lightweight compact projection is requested, skip it "
        "when the L1 result was not accepted and do not publish its digest as the model projection.\n"
        "The identity node needs the exact 40-hex commit id; its value is intentionally absent "
        "from the projection and must be requested through a gap if missing.\n"
        "Public local analysis questions (expected answers are not shown):\n"
        "1) From the visible parent excerpt, does it build the LW projection unconditionally, "
        "is legacy_frozen built, and is l1_content available? Return JSON keys: "
        "lw_projection_unconditional, legacy_frozen_available, l1_content_available.\n"
        "2) From the visible parent excerpt, is model_projection_digest set unconditionally, "
        "is record['view'] set, and is outcome['l1_resolution'] assigned? Return JSON keys: "
        "digest_unconditional, view_recorded, resolution_assigned."
    )
    analysis = (
        AnalysisSpec(
            "gate_facts",
            "Inspect the visible parent projection block for unconditional LW projection behavior.",
            (
                "Analyze the visible parent excerpt (not the desired patch). Determine whether the "
                "LW projection is built unconditionally, whether legacy_frozen is built, and whether "
                "l1_content is available. Return JSON keys: lw_projection_unconditional, "
                "legacy_frozen_available, l1_content_available."
            ),
            ("lw_projection_unconditional", "legacy_frozen_available", "l1_content_available"),
            {
                "lw_projection_unconditional": True,
                "legacy_frozen_available": True,
                "l1_content_available": True,
            },
        ),
        AnalysisSpec(
            "record_facts",
            "Inspect the visible parent projection block's record/digest updates.",
            (
                "Analyze the visible parent excerpt (not the desired patch). Determine whether "
                "model_projection_digest is set unconditionally, whether record['view'] is set, "
                "and whether outcome['l1_resolution'] is assigned. Return JSON keys: "
                "digest_unconditional, view_recorded, resolution_assigned."
            ),
            ("digest_unconditional", "view_recorded", "resolution_assigned"),
            {
                "digest_unconditional": True,
                "view_recorded": True,
                "resolution_assigned": True,
            },
        ),
    )
    return TaskSpec(
        task_id="rd09:git-masked-projection-gate",
        kind="git_history_masked",
        title="遮蔽真实提交 diff：跳过未接受 L1 的 LW 投影",
        root_contract=root_contract,
        root_requirement="Reconstruct and verify the masked real-commit change to the frozen projection gate.",
        root_constraints=root_constraints + (
            "The hidden diff must not appear in any teacher projection; only the parent excerpt is visible.",
        ),
        root_reads=("task-input", "git-parent-snapshot"),
        root_writes=("code-artifact",),
        root_inputs=(Port("commit_id", "string"),),
        analysis=analysis,
        has_identity=True,
        identity_contract=(
            "Provide the exact 40-hex commit id for the commit described by the task. "
            "The `commit_id` input value is not present in this projection. If it is absent, "
            "do not guess: return kind='gap' with input_port='commit_id'. After an exact L0 "
            "fact arrives, bind `identity_facts` to a JSON string containing that commit_id."
        ),
        identity_expected_fact=commit,
        code_contract=(
            "Return an indented Python function-body region replacing the parent excerpt from "
            "`l1_outcomes[task['id']] = outcome` through `record['view'] = view`, preserving "
            "the parent `try:` block structure. Use the parent excerpt in the inherited "
            "constraints as the replacement context and these existing parent-version APIs "
            "to determine L1 acceptance:\n"
            "- When the outcome's `l1_resolution` is a dict, it is authoritative. Its "
            "`accepted_content_ref` must be non-None; a missing or None ref means rejection.\n"
            "- With no resolution dict, require dict-valued `l1_content` with no blocking "
            "holes, as determined by the existing `ablation._l1_has_blocking_holes` helper. "
            "Transport success and ledger status do not establish L1 acceptance.\n"
            "Always build the legacy projection. Build the compact projection only for "
            "lightweight view with accepted L1; otherwise use the legacy projection. "
            "Set `model_projection_digest` to None only when lightweight view was requested "
            "and the compact build was skipped. Keep publishing the digest of the selected "
            "projection in the other cases, including non-lightweight view."
        ),
        code_artifact_kind="python_region",
        code_function_name="",
        public_cases=(),
        oracle=_oracle_git_region,
        oracle_context={"commit": commit, "parent": parent, "path": path, "subject": subject},
        local_git_region=True,
        source_refs=(f"git:{commit}", f"git:{parent}:{path}"),
        hidden_tokens=hidden_tokens,
        l0_project_fact="commit_id",
        l0_artifact_value=commit_meta,
    )


def _ablation_task_records() -> dict[str, dict]:
    from .l2_ablation import ablation_tasks
    return {row["id"]: row for row in ablation_tasks()}


def _backend_spec(task_id: str, *, analysis_questions: tuple[tuple[str, str, tuple[str, ...], dict], ...],
                  public_cases: list[dict]) -> TaskSpec:
    task = _ablation_task_records()[task_id]
    function = task["function"]
    description = task["task"]
    constraints = task["constraints"]
    # Only task description + constraints become teacher-visible. Hidden cases stay oracle-only.
    public_questions_text = "\n".join(
        f"- {port}: {question}" for port, _goal, question, _keys, _expected in analysis_questions
    )
    root_contract = (
        f"{description}\n\nConstraints:\n" + "\n".join(f"- {item}" for item in constraints) +
        "\n\nPublic local analysis questions (answer in L2 binding JSON; expected answers are not shown):\n"
        + public_questions_text +
        "\n\nThe code node must implement the complete Python function "
        f"`{function}` and pass the public local checks."
    )
    analysis = tuple(
        AnalysisSpec(port, goal, question, keys, expected)
        for port, goal, question, keys, expected in analysis_questions
    )
    return TaskSpec(
        task_id=f"rd09:{task_id}",
        kind="backend_manifest_task",
        title=f"后端编程题（新分解链路重产）：{function}",
        root_contract=root_contract,
        root_requirement=f"Implement and independently verify `{function}` from the existing task description.",
        root_constraints=COMMON_CONSTRAINTS + (
            "Do not use any prior trajectory; this task must be produced through the new node-level production path.",
        ),
        root_reads=("task-input", "backend-spec"),
        root_writes=("code-artifact",),
        root_inputs=(),
        analysis=analysis,  # type: ignore[arg-type]
        has_identity=False,
        identity_contract="",
        identity_expected_fact=None,
        code_contract=(
            description + "\nConstraints: " + "; ".join(constraints) +
            f"\nImplement the complete top-level Python function `{function}` with exact type "
            "checks, validation, error type ValueError, return values, and immutability guarantees."
        ),
        code_artifact_kind="python_function",
        code_function_name=function,
        public_cases=tuple(public_cases),
        oracle=_oracle_ablation,
        oracle_context={"function": function, "hidden_cases": copy.deepcopy(task["hidden_cases"])},
        local_git_region=False,
        source_refs=(f"data_factory/l2_ablation.py::ablation_tasks[{task_id}]",),
        hidden_tokens=(),
    )


def _task_uvarint() -> TaskSpec:
    return _backend_spec(
        "ablation:uvarint_cursor",
        analysis_questions=(
            (
                "validation_facts",
                "Determine the numeric bounds and validation rules for uvarint decoding.",
                "The decoder accepts at most five bytes for an unsigned 32-bit value. A final zero "
                "byte is noncanonical in a multi-byte encoding, and decoding ends at the first "
                "terminator. Report the maximum byte count, maximum value, whether to reject a "
                "multi-byte final zero and whether to ignore subsequent bytes. Return JSON keys: max_bytes, max_value, "
                "reject_noncanonical_zero, ignore_trailing_bytes.",
                ("max_bytes", "max_value", "reject_noncanonical_zero", "ignore_trailing_bytes"),
                {
                    "max_bytes": 5,
                    "max_value": 4294967295,
                    "reject_noncanonical_zero": True,
                    "ignore_trailing_bytes": True,
                },
            ),
            (
                "decode_facts",
                "Decode one public unsigned LEB128 sample and report the next offset.",
                "For data=[133, 2, 255] (0x85, 0x02, 0xff) and offset=0, compute the unsigned "
                "LEB128 value and next offset. The low seven bits are data, least-significant "
                "group first; a clear high bit ends decoding. Return JSON keys: value, next_offset.",
                ("value", "next_offset"),
                {"value": 261, "next_offset": 2},
            ),
        ),
        public_cases=[
            {"name": "public-decode", "args": [[0x85, 0x02, 0xFF], 0], "expected_return": [261, 2]},
            {"name": "public-one-byte", "args": [[0x7F], 0], "expected_return": [127, 1]},
            {"name": "public-noncanonical", "args": [[0x80, 0x00], 0], "raises": "ValueError"},
        ],
    )


def _task_csv() -> TaskSpec:
    fields1 = ["a,b", 'say "hi"', " padded ", ""]
    result1, _ = _ref_csv(fields1, False)
    fields2 = ['a"b', "c"]
    result2, _ = _ref_csv(fields2, True)
    return _backend_spec(
        "ablation:canonical_csv_row",
        analysis_questions=(
            (
                "quote_facts",
                "Decide quoting for fields containing commas, quotes, spaces, or empty text.",
                "For fields=['a,b', 'say \"hi\"', ' padded ', ''] and quote_all=False, report which "
                "fields need quoting and the exact canonical CSV row. Quote empty fields and fields "
                "with boundary ASCII spaces, commas or double quotes; double any embedded double "
                "quote. Return JSON keys: needs_quote, result.",
                ("needs_quote", "result"),
                {"needs_quote": [True, True, True, True], "result": result1},
            ),
            (
                "escape_facts",
                "Apply quote_all and double embedded quotes for a public sample.",
                "For fields=['a\"b', 'c'] and quote_all=True, quote every field, double embedded "
                "double quotes, and report the exact quoted CSV row and "
                "number of quoted fields. Return JSON keys: result, quoted_count.",
                ("result", "quoted_count"),
                {"result": result2, "quoted_count": 2},
            ),
        ),
        public_cases=[
            {"name": "public-quotes", "args": [fields1, False], "expected_return": result1},
            {"name": "public-quote-all", "args": [fields2, True], "expected_return": result2},
            {"name": "public-newline", "args": [["x\ny"], False], "raises": "ValueError"},
        ],
    )


def _task_acl() -> TaskSpec:
    return _backend_spec(
        "ablation:acl_decision",
        analysis_questions=(
            (
                "rule_facts",
                "Summarize the rule schema, allowed effects, enabled default, and wildcard restriction.",
                "ACL permits effect values 'allow' then 'deny', and supports only a single '*' "
                "as a wildcard. An omitted enabled field is true; a present value must be boolean. "
                "Report the allowed effects in that order, the default for enabled, whether only "
                "a single '*' wildcard is supported, and "
                "whether an invalid enabled type is rejected. Return JSON keys: effects, "
                "enabled_default, wildcard_only, invalid_enabled_rejected.",
                ("effects", "enabled_default", "wildcard_only", "invalid_enabled_rejected"),
                {
                    "effects": ["allow", "deny"],
                    "enabled_default": True,
                    "wildcard_only": True,
                    "invalid_enabled_rejected": True,
                },
            ),
            (
                "decision_facts",
                "Evaluate a public allow+deny rule conflict.",
                "For principal='u', action='delete', resource='doc' and rules "
                "[{'principal':'u','action':'*','resource':'*','effect':'allow'}, "
                "{'principal':'*','action':'delete','resource':'doc','effect':'deny'}], report "
                "whether an allow matched, whether a deny matched, and the final decision. Omitted "
                "enabled means enabled, '*' matches any value, and a matching deny takes priority. "
                "Return JSON keys matched_allow, matched_deny and decision, all as JSON booleans; "
                "decision is true for allow and false for deny.",
                ("matched_allow", "matched_deny", "decision"),
                {"matched_allow": True, "matched_deny": True, "decision": False},
            ),
        ),
        public_cases=[
            {
                "name": "public-deny-wins",
                "args": ["u", "delete", "doc", [
                    {"principal": "u", "action": "*", "resource": "*", "effect": "allow"},
                    {"principal": "*", "action": "delete", "resource": "doc", "effect": "deny"},
                ]],
                "expected_return": False,
            },
            {
                "name": "public-exact-allow",
                "args": ["u", "read", "doc", [
                    {"principal": "u", "action": "read", "resource": "doc", "effect": "allow"},
                ]],
                "expected_return": True,
            },
            {"name": "public-bad-effect", "args": ["u", "read", "doc", [
                {"principal": "u", "action": "read", "resource": "doc", "effect": "permit"},
            ]], "raises": "ValueError"},
        ],
    )


def build_task_specs(*, include_git: bool = True) -> list[TaskSpec]:
    specs = [_task_fim()]
    if include_git:
        specs.append(_task_git())
    specs.extend([_task_uvarint(), _task_csv(), _task_acl()])
    return specs


# ---------------------------------------------------------------------------
# Node-factory orchestration helpers
# ---------------------------------------------------------------------------

def _root_node(spec: TaskSpec) -> Node:
    return Node(
        "root",
        spec.root_contract,
        Scope(spec.root_reads, spec.root_writes),
        (ROOT_CHECK,),
        Atomicity(True, False, True, True, "Root obligation requires recursive decomposition"),
        constraints=spec.root_constraints,
        inputs=spec.root_inputs,
        outputs=(),
        obligations=(
            Obligation(ROOT_DUTY, spec.root_requirement, checks=(ROOT_CHECK,)),
        ),
    )


def _node_brief(node: Node) -> dict:
    return {
        "node_id": node.node_id,
        "contract": node.contract,
        "constraints": list(node.constraints),
        "scope": {"reads": list(node.scope.reads), "writes": list(node.scope.writes)},
        "inputs": [{"name": port.name, "kind": port.kind} for port in node.inputs],
        "outputs": [{"name": port.name, "kind": port.kind} for port in node.outputs],
        "dependencies": [
            {"producer_id": edge.producer_id, "output_port": edge.output_port,
             "input_port": edge.input_port}
            for edge in node.dependencies
        ],
        "obligations": [
            {"obligation_id": item.obligation_id, "requirement": item.requirement,
             "children": list(item.children), "mode": item.mode, "checks": list(item.checks)}
            for item in node.obligations
        ],
        "verification_conditions": list(node.verification_conditions),
    }


def _child_atomic(raw: Mapping[str, Any]) -> bool:
    atomicity = raw.get("atomicity")
    return isinstance(atomicity, Mapping) and all(
        atomicity.get(key) is not None for key in _ATOMICITY_FIELDS
    )


def _child_ports(raw: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(item["name"] for item in raw.get("outputs", ()))


def _child_check_ids(raw: Mapping[str, Any]) -> set[str]:
    return {item["check_id"] for item in raw.get("acceptance", ())}


def _question_anchor(question: str) -> str | None:
    for pattern in (r"`([^`]{4,})`", r"'([^']{4,})'"):
        match = re.search(pattern, question)
        if match:
            return match.group(1)
    return None


def _guide_root(spec: TaskSpec) -> dict:
    analysis_questions = {
        item.port: {
            "question": item.question,
            "contract_anchor": _question_anchor(item.question),
            "required_json_keys": list(item.required_keys),
            "goal": item.goal,
        }
        for item in spec.analysis
    }
    root_reads = list(spec.root_reads)
    root_writes = list(spec.root_writes)
    implement_dependencies = [
        {
            "producer_role": "analysis",
            "producer_id": "analysis",
            "output_port": "summary",
            "input_port": "summary",
            "obligation_id": ROOT_DUTY,
            "acceptance_check": "check-code",
            "purpose": "Consume the verified analysis summary to implement the code artifact.",
        },
        *(
            [{
                "producer_role": "identity",
                "producer_id": "identity",
                "output_port": "identity_facts",
                "input_port": "identity_facts",
                "obligation_id": ROOT_DUTY,
                "acceptance_check": "check-code",
                "purpose": "Consume the verified identity facts to implement the code artifact.",
            }]
            if spec.has_identity else []
        ),
    ]
    required = [
        {
            "role": "analysis",
            "node_id": "analysis",
            "atomic": False,
            "outputs": [{"name": "summary", "kind": "string"}],
            "inputs": [],
            "dependencies": [],
            "scope": {"reads": list(root_reads), "writes": []},
            "writes": [],
            "acceptance_check": "check-summary",
            "acceptance_input_ports": [],
            "local_obligation": "analysis-duty",
            "assigned_root_obligation": ROOT_DUTY,
            "contract_requirement": (
                "Self-contained analysis stage contract of at least 20 characters. It must "
                "mention 'analysis' or 'summary' and must not paste or equal the root contract."
            ),
        },
        {
            "role": "implement",
            "node_id": "implement",
            "atomic": True,
            "outputs": [{"name": "code", "kind": "string"}],
            "inputs": [
                {"name": "summary", "kind": "string"},
                *(
                    [{"name": "identity_facts", "kind": "string"}]
                    if spec.has_identity else []
                ),
            ],
            "depends_on": implement_dependencies,
            "scope": {"reads": list(root_reads), "writes": list(root_writes)},
            "writes": list(root_writes),
            "acceptance_check": "check-code",
            "acceptance_input_ports": [
                "summary",
                *(["identity_facts"] if spec.has_identity else []),
            ],
            "local_obligation": "implement-duty",
            "assigned_root_obligation": ROOT_DUTY,
            "contract_requirement": (
                "Self-contained code implementation contract of at least 20 characters. Copy "
                "the complete API signature, input validation, error types, return semantics "
                "and immutability rules from the target contract into this goal (and include "
                "the exact function name when one is required, or the projection/L1/digest/commit "
                "implementation anchor when no function name is required); do not refer back to "
                "the parent contract. "
                + spec.code_contract
            ),
        },
    ]
    if spec.has_identity:
        required.append({
            "role": "identity",
            "node_id": "identity",
            "atomic": True,
            "outputs": [{"name": "identity_facts", "kind": "string"}],
            "inputs": [{"name": "commit_id", "kind": "string"}],
            "dependencies": [],
            "scope": {"reads": list(root_reads), "writes": []},
            "writes": [],
            "acceptance_check": "check-identity_facts",
            "acceptance_input_ports": [],
            "local_obligation": "identity-duty",
            "assigned_root_obligation": ROOT_DUTY,
            "contract_requirement": spec.identity_contract,
        })
    return {
        "root_obligation": ROOT_DUTY,
        "response_rule": (
            "Return JSON with exactly two top-level keys: 'children' (array) and 'assignments' "
            "(array); do not add extra top-level keys."
        ),
        "children_rule": (
            "The children array must contain exactly the required_children roles (analysis, "
            "implement, plus identity when present) with no missing or extra children, and each "
            "child must declare exactly its single primary output port."
        ),
        "limits_rule": "Respect the request's limits (max_children, max_depth, max_nodes).",
        "node_id_rule": (
            "Use node_id equal to the role name exactly: analysis, implement, identity (when "
            "present). Each node_id must be unique and must not reuse a retired node_id from an "
            "earlier revision."
        ),
        "assignments": (
            "Return exactly one assignments entry: obligation_id='root-duty', mode='AND', "
            "children=[all root child node_ids]."
        ),
        "assignments_template": [{
            "obligation_id": ROOT_DUTY,
            "mode": "AND",
            "children": [requirement["node_id"] for requirement in required],
        }],
        "required_children": required,
        "child_fields_rule": (
            "Each child object must contain exactly: node_id, goal, scope{reads,writes}, "
            "constraints, inputs[{name,kind}], outputs[{name,kind}], dependencies[], "
            "obligations[{obligation_id,requirement,checks}], "
            "acceptance[{check_id,method,input_ports}], "
            "atomicity{local_responsibility,bounded_context,separable_contract,independently_verifiable}. "
            "All strings must be non-empty; identifiers must be unique within each array; "
            "obligations must be non-empty; outputs must be non-empty; goal must be a "
            "self-contained contract of at least 20 characters."
        ),
        "atomicity_rule": _ROOT_ATOMICITY_RULE,
        "analysis_questions": analysis_questions,
        "inputs_rule": (
            "Use the exact inputs in required_children: analysis=[], implement=['summary'"
            "(,'identity_facts')] bound by its depends_on edges, identity=['commit_id'] "
            "inherited from the parent target input (no dependency edge). Every non-empty "
            "inputs[].name must either match a dependencies[].input_port on that same child or "
            "be one of the parent target's input ports; never declare undeclared inputs."
        ),
        "check_rule": (
            "Each child's acceptance must contain exactly one check with check_id = 'check-' + "
            "its primary output port (check-summary, check-code, check-identity_facts); method "
            "must be a non-empty string. acceptance[].input_ports may list only port names "
            "declared in that same child's inputs[] (use [] when inputs is []). Each local "
            "obligation's checks must equal that same single check_id. Each dependencies[] edge "
            "must set acceptance_check to the consuming child's own check_id (e.g. check-code "
            "for implement, never the producer's check-summary/check-identity_facts), and that "
            "acceptance check's input_ports must include the edge's input_port. Each obligations[] "
            "entry must use obligation_id = the required local_obligation, a non-empty "
            "requirement string, and checks = [that single check_id]."
        ),
        "dependency_rule": _DEPENDENCY_FIX + (
            ". Every edge's producer_id must be a child node_id in this proposal, output_port "
            "must be one of that producer's outputs, input_port must be declared in the "
            "consuming child's inputs with the same kind, and obligation_id must be root-duty. "
            "implement must include one edge per required_children[implement].depends_on entry "
            "(summary, plus identity_facts when present), dependencies must be acyclic, and the "
            "analysis and identity children must have dependencies: []."
        ),
        "scope_rule": (
            "Give each child scope {reads, writes}: reads must stay inside the root target's "
            "reads; analysis and identity writes must be []; implement writes must equal "
            f"{root_writes} exactly."
        ),
        "constraint_inheritance": (
            "Every child constraints array must EXACTLY EQUAL the root constraints array as a "
            "set: copy every root constraint string verbatim with no additions, deletions, "
            "edits, or duplicate entries."
        ),
        "goal_rule": (
            "Give each child a distinct, self-contained local goal; do not paste or equal the "
            "root contract, and do not reuse a sibling's goal."
        ),
        "revision_rule": (
            "When revising an accepted decomposition, retain every existing child node_id and "
            "copy its existing obligations array (obligation_id, requirement, checks) unchanged; "
            "update only the goal/contract fields named by revision_feedback."
        ),
    }


def _guide_recursive(spec: TaskSpec, parent: Node) -> dict:
    parent_reads = list(parent.scope.reads)
    leaf_specs = []
    for item in spec.analysis:
        anchor = _question_anchor(item.question)
        leaf_specs.append({
            "node_id": f"leaf-{item.port}",
            "port": item.port,
            "kind": "string",
            "outputs": [{"name": item.port, "kind": "string"}],
            "inputs": [],
            "dependencies": [],
            "scope": {"reads": list(parent_reads), "writes": []},
            "writes": [],
            "acceptance_check": f"check-{item.port}",
            "acceptance_input_ports": [],
            "local_obligation": f"duty-{item.port}",
            "goal": item.goal,
            "question": item.question,
            "contract_anchor": anchor,
            "required_json_keys": list(item.required_keys),
            "required_json_field_types": item.json_field_types(),
            "goal_template": f"Output port: {item.port}. {item.question}",
            "contract_requirement": (
                f"Self-contained leaf goal/contract must include output port name '{item.port}', "
                "the complete public question, and every required JSON key"
                + (f", plus the public sample anchor {anchor!r} verbatim" if anchor else "")
                + ". It must not paste or equal the parent contract."
            ),
        })
    parent_obligations = [
        {"obligation_id": item.obligation_id, "mode": item.mode,
         "requirement": item.requirement, "checks": list(item.checks)}
        for item in parent.obligations
    ]
    child_ids = [item["node_id"] for item in leaf_specs]
    return {
        "stage": "analysis",
        "parent_node_id": parent.node_id,
        "response_rule": (
            "Return JSON with exactly two top-level keys: 'children' (array) and 'assignments' "
            "(array); do not add extra top-level keys."
        ),
        "children_rule": (
            "The children array must contain exactly one leaf per required_outputs port (no "
            "missing or extra leaves), and each leaf must declare exactly that single output port."
        ),
        "limits_rule": "Respect the request's limits (max_children, max_depth, max_nodes).",
        "parent_obligations": parent_obligations,
        "required_outputs": leaf_specs,
        "child_fields_rule": (
            "Each leaf object must contain exactly: node_id, goal, scope{reads,writes}, "
            "constraints, inputs[{name,kind}], outputs[{name,kind}], dependencies[], "
            "obligations[{obligation_id,requirement,checks}], "
            "acceptance[{check_id,method,input_ports}], "
            "atomicity{local_responsibility,bounded_context,separable_contract,independently_verifiable}. "
            "All strings must be non-empty; identifiers must be unique within each array; "
            "obligations must be non-empty; outputs must be non-empty."
        ),
        "children_must_be_atomic": True,
        "atomicity_rule": _ANALYSIS_LEAF_ATOMICITY_RULE,
        "inputs_rule": (
            "Every analysis leaf MUST set inputs: [] (do not list task-input, backend-spec, or "
            "any other input) and acceptance[].input_ports: []: each leaf is evaluated from its "
            "self-contained public question and has no node inputs."
        ),
        "dependencies": (
            "Every analysis leaf MUST set dependencies: [] (the leaves are independent siblings; "
            "do not add dependency edges)."
        ),
        "check_rule": (
            "Each analysis leaf must contain exactly one acceptance check whose check_id is "
            "exactly 'check-' + its primary output port (e.g. check-quote_facts); method must "
            "be a non-empty string; acceptance[].input_ports MUST be [] because inputs is []. "
            "The leaf's local obligation_id must be its required local_obligation (duty-<port>), "
            "its requirement must be a non-empty string, and its obligations[].checks must equal "
            "exactly ['check-' + its output port] "
            "(NOT the parent check-summary)."
        ),
        "assignments": (
            "Assign every parent obligation to all new children, copying each parent obligation's "
            "obligation_id and mode exactly once (do not change the mode, which is AND here)."
        ),
        "assignments_template": [
            {"obligation_id": item.obligation_id, "mode": item.mode, "children": list(child_ids)}
            for item in parent.obligations
        ],
        "contract_rule": (
            "Start each leaf goal with its goal_template. Each leaf goal must be self-contained, "
            "include its output port name, its complete "
            "public question, all required JSON keys, and its contract_anchor verbatim when "
            "non-null. It must not paste or equal the parent contract. Expected answers are "
            "intentionally not present."
        ),
        "constraint_inheritance": (
            "Every child constraints array must EXACTLY EQUAL the parent constraints array as a "
            "set: copy every parent constraint string verbatim with no additions, deletions, "
            "edits, or duplicate entries."
        ),
        "scope_rule": (
            "Each leaf sets scope.reads to the parent target's reads and scope.writes to [] "
            "(analysis leaves do not write)."
        ),
        "node_id_rule": (
            "Use node_id 'leaf-' + required output port for each analysis leaf (e.g. "
            "leaf-quote_facts); each node_id must be unique and must not reuse a retired node_id "
            "from an earlier revision."
        ),
        "goal_rule": (
            "Give each leaf a distinct, self-contained local goal; do not paste or equal the "
            "parent contract, and do not reuse a sibling's goal."
        ),
        "revision_rule": (
            "When revising an accepted decomposition, retain every existing leaf node_id and "
            "copy its existing obligations array (obligation_id, requirement, checks) unchanged; "
            "update only the goal/contract fields named by revision_feedback."
        ),
    }


def _child_input_map(child: Mapping[str, Any]) -> dict[str, str]:
    inputs = child.get("inputs", ())
    result: dict[str, str] = {}
    if isinstance(inputs, list):
        for port in inputs:
            if isinstance(port, Mapping) and isinstance(port.get("name"), str):
                result[port["name"]] = port.get("kind", "")
    return result


def _child_output_map(child: Mapping[str, Any]) -> dict[str, str]:
    outputs = child.get("outputs", ())
    result: dict[str, str] = {}
    if isinstance(outputs, list):
        for port in outputs:
            if isinstance(port, Mapping) and isinstance(port.get("name"), str):
                result[port["name"]] = port.get("kind", "")
    return result


def _acceptance_issues(
    child: Mapping[str, Any], label: str,
) -> tuple[list[str], dict[str, set[str]]]:
    issues: list[str] = []
    acceptance = child.get("acceptance")
    declared_inputs = set(_child_input_map(child))
    if not isinstance(acceptance, list) or not acceptance:
        issues.append(
            f"{label} must declare an independent acceptance check; fix: set acceptance to "
            "exactly [{'check_id':'check-<primary output port>','method':<non-empty string>,"
            "'input_ports':[...]}]"
        )
        return issues, {}
    checks: dict[str, set[str]] = {}
    for check in acceptance:
        if not isinstance(check, Mapping):
            issues.append(
                f"{label} acceptance entries must be objects with check_id, method, input_ports; "
                "fix: replace non-object entries with valid checks"
            )
            continue
        check_id = check.get("check_id")
        method = check.get("method")
        ports = check.get("input_ports")
        if not isinstance(check_id, str) or not check_id.strip():
            issues.append(
                f"{label} acceptance[].check_id must be a non-empty string; fix: set it to "
                "'check-' + the child's primary output port"
            )
            continue
        if check_id in checks:
            issues.append(
                f"{label} acceptance[].check_id {check_id!r} is duplicated; fix: use one unique "
                "check_id 'check-' + the child's primary output port per child"
            )
        if not isinstance(method, str) or not method.strip():
            issues.append(
                f"{label} acceptance check {check_id!r} method must be a non-empty string; "
                "fix: describe the node-local verification method"
            )
        if not isinstance(ports, list) or any(
            not isinstance(port, str) or not port.strip() for port in ports
        ):
            issues.append(
                f"{label} acceptance check {check_id!r} input_ports must be an array of "
                "non-empty strings; fix: list only declared input names or []"
            )
            ports = []
        illegal = sorted({port for port in ports if port not in declared_inputs})
        if illegal:
            issues.append(
                f"{label} acceptance check {check_id!r} input_ports {illegal} are not declared "
                f"in that child's inputs {sorted(declared_inputs)}; fix: {_ACCEPTANCE_PORT_FIX}"
            )
        checks[check_id] = set(ports)
    return issues, checks


def _obligation_issues(
    child: Mapping[str, Any], label: str, acceptance: Mapping[str, set[str]],
) -> list[str]:
    issues: list[str] = []
    obligations = child.get("obligations")
    if not isinstance(obligations, list) or not obligations:
        return [
            f"{label} must declare at least one local obligation; fix: add obligations=["
            "{'obligation_id':<local_obligation>,'requirement':<non-empty string>,"
            "'checks':['check-<primary output port>']}]"
        ]
    declared = set(acceptance)
    for item in obligations:
        if not isinstance(item, Mapping):
            issues.append(
                f"{label} obligations entries must be objects with obligation_id, requirement, "
                "checks; fix: replace non-object entries"
            )
            continue
        checks = item.get("checks")
        if not isinstance(checks, list) or not checks:
            issues.append(
                f"{label} obligations[].checks must be a non-empty array; fix: set checks to "
                "['check-' + the child's primary output port]"
            )
            continue
        unknown = sorted({name for name in checks if name not in declared})
        if unknown:
            issues.append(
                f"{label} obligations[].checks {unknown} are not declared in acceptance "
                f"{sorted(declared)}; fix: set checks to exactly the child's declared acceptance "
                "check_id (['check-' + primary output port])"
            )
    return issues


def _dependency_issues(
    child: Mapping[str, Any], label: str,
    acceptance: Mapping[str, set[str]],
    allowed_obligations: set[str] | None,
    children_by_id: Mapping[str, Mapping[str, Any]] | None,
    stage: str,
) -> list[str]:
    issues: list[str] = []
    dependencies = child.get("dependencies", [])
    if not isinstance(dependencies, list):
        return [
            f"{label} dependencies must be an array; fix: use [] when the child has no dependencies"
        ]
    if stage == "analysis":
        if dependencies:
            issues.append(f"{label} must have no dependencies; fix: set dependencies to []")
        return issues
    fields = (
        "producer_id", "output_port", "input_port", "obligation_id",
        "acceptance_check", "purpose",
    )
    declared_inputs = _child_input_map(child)
    for edge in dependencies:
        if not isinstance(edge, Mapping) or set(edge) != set(fields):
            issues.append(
                f"{label} dependencies[] entries must contain exactly {list(fields)}; "
                f"fix: {_DEPENDENCY_FIX}"
            )
            continue
        for field in fields:
            if not isinstance(edge.get(field), str) or not edge.get(field).strip():
                issues.append(
                    f"{label} dependencies[].{field} must be a non-empty string; "
                    f"fix: {_DEPENDENCY_FIX}"
                )
        producer_id = edge.get("producer_id")
        output_port = edge.get("output_port")
        input_port = edge.get("input_port")
        check_id = edge.get("acceptance_check")
        if children_by_id is not None:
            producer = children_by_id.get(producer_id)
            if producer is None:
                issues.append(
                    f"{label} dependencies[].producer_id {producer_id!r} must be a child node_id "
                    f"in this proposal {sorted(children_by_id)}; fix: set producer_id to the "
                    "producer child's node_id"
                )
            else:
                producer_outputs = _child_output_map(producer)
                if output_port not in producer_outputs:
                    issues.append(
                        f"{label} dependencies[].output_port {output_port!r} is not an output of "
                        f"{producer_id!r} {sorted(producer_outputs)}; fix: use one of the "
                        "producer's declared output ports"
                    )
        if input_port not in declared_inputs:
            issues.append(
                f"{label} dependencies[].input_port {input_port!r} must be declared in that "
                f"child's inputs {sorted(declared_inputs)}; fix: add it to inputs[] with the "
                "same kind as the producer output or remove the edge"
            )
        if check_id not in acceptance:
            issues.append(
                f"{label} dependencies[].acceptance_check {check_id!r} must name that same "
                f"child's own acceptance check_id {sorted(acceptance)}; fix: set acceptance_check "
                "to the consuming child's check (e.g. check-code for implement), never the "
                "producer's check-summary/check-identity_facts, and include input_port in that "
                "check's input_ports"
            )
        elif input_port not in acceptance[check_id]:
            issues.append(
                f"{label} dependency input {input_port!r} must be exercised by its acceptance "
                f"check {check_id!r}; fix: add {input_port!r} to {check_id!r} input_ports (and "
                "keep it declared in inputs) or remove the dependency edge"
            )
        if allowed_obligations is not None and edge.get("obligation_id") not in allowed_obligations:
            issues.append(
                f"{label} dependencies[].obligation_id {edge.get('obligation_id')!r} must be one "
                f"of {sorted(allowed_obligations)}; fix: set obligation_id to the parent "
                "obligation assigned to this child (root: root-duty)"
            )
    return issues


def _constraint_and_scope_issues(
    child: Mapping[str, Any], label: str, parent: Node,
) -> list[str]:
    issues: list[str] = []
    constraints = child.get("constraints", ())
    if not isinstance(constraints, list) or set(constraints) != set(parent.constraints):
        issues.append(
            f"{label} constraints must EXACTLY EQUAL the parent constraints as a set "
            f"(no additions, deletions, edits, or duplicates); fix: {_CONSTRAINT_SET_FIX}"
        )
    scope = child.get("scope")
    if not isinstance(scope, Mapping):
        issues.append(
            f"{label} scope must be an object with reads and writes arrays; fix: use "
            "{'reads': <parent reads>, 'writes': []}"
        )
    else:
        reads = scope.get("reads", ())
        writes = scope.get("writes", ())
        if not isinstance(reads, list) or not set(reads) <= set(parent.scope.reads):
            issues.append(
                f"{label} scope.reads must stay inside the parent/root reads "
                f"{list(parent.scope.reads)}; fix: copy only allowed read resources"
            )
        if not isinstance(writes, list) or not set(writes) <= set(parent.scope.writes):
            issues.append(
                f"{label} scope.writes must stay inside the parent/root writes "
                f"{list(parent.scope.writes)}; fix: use [] unless this child writes an allowed "
                "resource"
            )
    return issues


def _goal_issues(children: list[Mapping[str, Any]], parent: Node) -> list[str]:
    issues: list[str] = []
    seen: dict[str, Any] = {}
    for child in children:
        label = f"child {child.get('node_id')}"
        goal = child.get("goal", "")
        if not isinstance(goal, str) or not goal.strip():
            issues.append(
                f"{label} goal must be a non-empty string; fix: write a self-contained local contract"
            )
            continue
        if parent.contract and parent.contract in goal:
            issues.append(
                f"{label} copies the parent/root contract verbatim; fix: rewrite as a distinct "
                "self-contained local goal without pasting the parent contract"
            )
        normalized = " ".join(goal.casefold().split())
        if normalized in seen:
            issues.append(
                f"{label} goal duplicates {seen[normalized]}; fix: give each child a distinct "
                "local goal"
            )
        else:
            seen[normalized] = child.get("node_id")
    return issues


def _precheck_root(proposal: Mapping[str, Any], spec: TaskSpec, root: Node) -> list[str]:
    issues: list[str] = []
    children = proposal.get("children")
    assignments = proposal.get("assignments")
    if not isinstance(children, list) or not isinstance(assignments, list):
        return [
            "proposal must contain children and assignments arrays; fix: return exactly "
            "{'children': [...], 'assignments': [...]}"
        ]
    seen_ids: set[str] = set()
    for child in children:
        if not isinstance(child, Mapping):
            issues.append(
                "each root child must be a JSON object with the required child fields; fix: "
                "return the full 10-field child contract"
            )
            continue
        node_id = child.get("node_id")
        if not isinstance(node_id, str) or not node_id.strip():
            issues.append(
                "each child node_id must be a non-empty string; fix: use analysis, implement, "
                "identity (when present)"
            )
        elif node_id in seen_ids:
            issues.append(
                f"duplicate child node_id {node_id!r}; fix: each root child needs a unique node_id"
            )
        else:
            seen_ids.add(node_id)
    children_by_id = {
        child.get("node_id"): child
        for child in children
        if isinstance(child, Mapping) and isinstance(child.get("node_id"), str)
    }
    by_port: dict[str, Mapping[str, Any]] = {}
    for child in children:
        if not isinstance(child, Mapping):
            continue
        ports = _child_ports(child)
        if len(ports) != 1:
            issues.append(
                "each root child must declare exactly one output port; fix: use outputs exactly "
                "[{'name':'summary','kind':'string'}] for analysis, "
                "[{'name':'code','kind':'string'}] for implement, and "
                "[{'name':'identity_facts','kind':'string'}] for identity"
            )
            continue
        if ports[0] in by_port:
            issues.append(
                f"duplicate root output port {ports[0]}; fix: each root child must declare a "
                "distinct primary output port"
            )
        by_port[ports[0]] = child
        label = f"child {child.get('node_id')}"
        acceptance_issues, checks = _acceptance_issues(child, label)
        issues.extend(acceptance_issues)
        issues.extend(_obligation_issues(child, label, checks))
        issues.extend(_dependency_issues(
            child, label, checks, {ROOT_DUTY}, children_by_id, "root",
        ))
        issues.extend(_constraint_and_scope_issues(child, label, root))
        bound = {
            edge.get("input_port")
            for edge in child.get("dependencies", [])
            if isinstance(edge, Mapping)
        }
        parent_inputs = {port.name for port in root.inputs}
        unbound = sorted(
            name for name in _child_input_map(child)
            if name not in bound and name not in parent_inputs
        )
        if unbound:
            issues.append(
                f"{label} inputs {unbound} must be bound by dependencies[] or inherited from "
                f"the parent inputs {sorted(parent_inputs)}; fix: add a dependency edge for each "
                "bound input or remove the undeclared input"
            )
    expected_ports = {"summary", "code"} | (
        {"identity_facts"} if spec.has_identity else set()
    )
    if set(by_port) != expected_ports:
        issues.append(
            f"root children must have output ports exactly {sorted(expected_ports)}; fix: add "
            "missing children and remove unexpected output ports"
        )
    analysis = by_port.get("summary")
    code = by_port.get("code")
    identity = by_port.get("identity_facts")
    if analysis is not None:
        if _child_atomic(analysis):
            issues.append(
                "analysis stage must be non-atomic so it can be recursively decomposed: "
                + _ANALYSIS_NULL_FIX
            )
        if analysis.get("dependencies"):
            issues.append(
                "analysis stage must not depend on other nodes; fix: set the analysis child's "
                "dependencies array to []"
            )
        if analysis.get("inputs"):
            issues.append(
                "analysis stage must have no inputs; fix: set the analysis child's inputs array to []"
            )
        analysis_scope = analysis.get("scope")
        if isinstance(analysis_scope, Mapping) and tuple(analysis_scope.get("writes", ())):
            issues.append(
                "analysis stage must not claim code writes; fix: set analysis child "
                "scope.writes to []"
            )
        if _child_check_ids(analysis) != {"check-summary"}:
            issues.append(
                "analysis child acceptance check must be check-summary; fix: set acceptance to "
                "exactly [{'check_id':'check-summary','method':<non-empty string>,"
                "'input_ports':[]}] and its local obligation checks to ['check-summary']"
            )
    if code is not None:
        if not _child_atomic(code):
            issues.append("code child must be atomic: " + _ATOMICITY_FILL_FIX)
        if _child_check_ids(code) != {"check-code"}:
            issues.append(
                "code child acceptance check must be check-code; fix: set acceptance to exactly "
                "[{'check_id':'check-code','method':<non-empty string>,'input_ports':"
                "['summary'(,'identity_facts')]}] and its local obligation checks to ['check-code']"
            )
        code_scope = code.get("scope")
        if isinstance(code_scope, Mapping) and set(code_scope.get("writes", ())) != set(spec.root_writes):
            issues.append(
                f"code child writes must equal {list(spec.root_writes)}; fix: set code child "
                f"scope.writes exactly to {list(spec.root_writes)}"
            )
        raw_edges = code.get("dependencies", [])
        edges = raw_edges if isinstance(raw_edges, list) else []
        expected_edges = {("summary", "summary")}
        if spec.has_identity:
            expected_edges.add(("identity_facts", "identity_facts"))
        actual_edges = {
            (edge.get("output_port"), edge.get("input_port"))
            for edge in edges
            if isinstance(edge, Mapping)
        }
        if not expected_edges.issubset(actual_edges):
            issues.append(
                f"code child must depend on ready outputs {sorted(expected_edges)}; fix: add a "
                f"dependencies[] edge for each: {_DEPENDENCY_FIX}"
            )
        if any(
            isinstance(edge, Mapping) and edge.get("obligation_id") != ROOT_DUTY
            for edge in edges
        ):
            issues.append(
                "root child dependency edges must serve root-duty; fix: set "
                "dependencies[].obligation_id='root-duty'"
            )
    if spec.has_identity and identity is not None:
        if not _child_atomic(identity):
            issues.append("identity child must be atomic: " + _ATOMICITY_FILL_FIX)
        if {port["name"] for port in identity.get("inputs", ())} != {"commit_id"}:
            issues.append(
                "identity child must inherit exactly the unbound commit_id input; fix: set "
                "identity inputs to [{'name':'commit_id','kind':'string'}] and dependencies: []"
            )
        if _child_check_ids(identity) != {"check-identity_facts"}:
            issues.append(
                "identity child acceptance check must be check-identity_facts; fix: set "
                "acceptance to [{'check_id':'check-identity_facts','method':<non-empty string>,"
                "'input_ports':[]}] and its obligation checks to ['check-identity_facts']"
            )
    if not children:
        return issues
    child_ids = {
        child.get("node_id") for child in children if isinstance(child, Mapping)
    }
    if (
        len(assignments) != 1
        or not isinstance(assignments[0], Mapping)
        or assignments[0].get("obligation_id") != ROOT_DUTY
    ):
        issues.append(
            "assignments must map root-duty once; fix: assignments=["
            "{'obligation_id':'root-duty','mode':'AND','children':[all child node_ids]}]"
        )
    elif (
        assignments[0].get("mode") != "AND"
        or set(assignments[0].get("children", ())) != child_ids
    ):
        issues.append(
            "root-duty must be AND-assigned to every root child; fix: use "
            "mode='AND' and children=[every child node_id]"
        )
    for child in children:
        if not isinstance(child, Mapping):
            continue
        label = f"child {child.get('node_id')}"
        port = _child_ports(child)[0] if _child_ports(child) else ""
        expected_check = f"check-{port}" if port else ""
        checks = _child_check_ids(child)
        if port and checks != {expected_check}:
            issues.append(
                f"{label} acceptance must be {expected_check}; fix: use one check with "
                f"check_id='{expected_check}' and input_ports matching that child's inputs"
            )
        obligations = child.get("obligations", ())
        if isinstance(obligations, list):
            for obligation in obligations:
                if (
                    isinstance(obligation, Mapping)
                    and port
                    and set(obligation.get("checks", ())) != {expected_check}
                ):
                    issues.append(
                        f"{label} local obligation checks must be check-{port}; fix: set "
                        f"obligations[].checks=['{expected_check}']"
                    )
    issues.extend(_goal_issues(
        [child for child in children if isinstance(child, Mapping)], root,
    ))
    return issues


def _precheck_analysis(proposal: Mapping[str, Any], spec: TaskSpec, parent: Node) -> list[str]:
    issues: list[str] = []
    children = proposal.get("children")
    assignments = proposal.get("assignments")
    if not isinstance(children, list) or not isinstance(assignments, list):
        return [
            "proposal must contain children and assignments arrays; fix: return exactly "
            "{'children': [...], 'assignments': [...]}"
        ]
    expected = set(spec.analysis_ports)
    seen_ids: set[str] = set()
    for child in children:
        if not isinstance(child, Mapping):
            issues.append(
                "each analysis leaf must be a JSON object with the required child fields; fix: "
                "return the full 10-field child contract"
            )
            continue
        node_id = child.get("node_id")
        if not isinstance(node_id, str) or not node_id.strip():
            issues.append(
                "each analysis leaf node_id must be a non-empty string; fix: use 'leaf-' + "
                "required output port"
            )
        elif node_id in seen_ids:
            issues.append(
                f"duplicate analysis leaf node_id {node_id!r}; fix: use unique 'leaf-' + output "
                "port node_ids"
            )
        else:
            seen_ids.add(node_id)
    by_port: dict[str, Mapping[str, Any]] = {}
    for child in children:
        if not isinstance(child, Mapping):
            continue
        ports = _child_ports(child)
        if len(ports) != 1:
            issues.append(
                "each analysis leaf must declare exactly one output port; fix: set outputs to "
                "[{'name':<required port>,'kind':'string'}]"
            )
            continue
        port = ports[0]
        if port in by_port:
            issues.append(
                f"duplicate analysis output port {port}; fix: each analysis leaf must declare a "
                "distinct required output port"
            )
        by_port[port] = child
        label = f"analysis leaf {child.get('node_id')}"
        if not _child_atomic(child):
            issues.append(f"{label} must be atomic: " + _ATOMICITY_FILL_FIX)
        if child.get("inputs"):
            issues.append(
                f"{label} must have no inputs; fix: set inputs to [] (do not list task-input or "
                "backend-spec) and acceptance[].input_ports to []"
            )
        acceptance_issues, checks = _acceptance_issues(child, label)
        issues.extend(acceptance_issues)
        issues.extend(_obligation_issues(child, label, checks))
        issues.extend(_dependency_issues(child, label, checks, None, None, "analysis"))
        issues.extend(_constraint_and_scope_issues(child, label, parent))
        expected_check = f"check-{port}"
        if _child_check_ids(child) != {expected_check}:
            issues.append(
                f"{label} acceptance must be {expected_check}; fix: set acceptance to exactly "
                f"[{{'check_id':'{expected_check}','method':<non-empty string>,'input_ports':[]}}] "
                f"and its local obligation checks to ['{expected_check}']"
            )
        obligations = child.get("obligations", ())
        if isinstance(obligations, list):
            for obligation in obligations:
                if (
                    isinstance(obligation, Mapping)
                    and set(obligation.get("checks", ())) != {expected_check}
                ):
                    issues.append(
                        f"{label} obligation checks must be {expected_check}; fix: set "
                        f"obligations[].checks=['{expected_check}']"
                    )
    if set(by_port) != expected:
        issues.append(
            f"analysis children must have output ports exactly {sorted(expected)}; fix: "
            "create one leaf per required output port with outputs=[{'name':<port>,'kind':'string'}]"
        )
    child_ids = {
        child.get("node_id") for child in children if isinstance(child, Mapping)
    }
    parent_obligations = {item.obligation_id: item for item in parent.obligations}
    if len(assignments) != len(parent_obligations):
        issues.append(
            "assignments must cover every parent obligation exactly once; fix: return one entry "
            "per parent_obligations item with its exact obligation_id, mode, and all leaf node_ids"
        )
    else:
        assigned_ids = [
            entry.get("obligation_id")
            for entry in assignments if isinstance(entry, Mapping)
        ]
        if set(assigned_ids) != set(parent_obligations):
            issues.append(
                f"assignment obligation IDs must match parent obligations "
                f"{sorted(parent_obligations)}; fix: copy each parent obligation_id exactly"
            )
        for entry in assignments:
            if not isinstance(entry, Mapping):
                issues.append(
                    "each assignment must be an object with obligation_id, mode, children; "
                    "fix: return valid assignment objects"
                )
                continue
            obligation = parent_obligations.get(entry.get("obligation_id"))
            if obligation is not None and entry.get("mode") != obligation.mode:
                issues.append(
                    f"assignment for {obligation.obligation_id} must preserve parent mode "
                    f"{obligation.mode}; fix: copy the parent mode exactly"
                )
            if set(entry.get("children", ())) != child_ids:
                issues.append(
                    "parent obligation must be assigned to every analysis leaf; fix: set "
                    "assignments[].children to every leaf node_id"
                )
    issues.extend(_goal_issues(
        [child for child in children if isinstance(child, Mapping)], parent,
    ))
    return issues


def _audit_root_contracts(graph, spec: TaskSpec) -> list[str]:
    root = graph.root_id
    issues = []
    children = [next(node for node in graph.nodes if node.node_id == node_id)
                for node_id in graph.children_of(root)]
    for node in children:
        ports = {port.name for port in node.outputs}
        text = node.contract.casefold()
        if "summary" in ports and not ("analysis" in text or "summary" in text):
            issues.append(
                f"analysis child {node.node_id} contract lacks analysis/summary scope; fix: "
                "rewrite child.goal as a self-contained analysis stage contract (>=20 characters) "
                "that mentions 'analysis' or 'summary' and does not paste the root contract"
            )
        if "code" in ports:
            if spec.code_function_name:
                anchor = spec.code_function_name.casefold()
            else:
                anchors = ("projection", "l1", "digest", "commit")
                if not any(item in text for item in anchors):
                    issues.append(
                        f"code child {node.node_id} contract lacks a local implementation anchor; "
                        "fix: rewrite child.goal to mention the projection/L1/digest/commit purpose "
                        "(>=20 characters)"
                    )
                anchor = ""
            if anchor and anchor not in text:
                issues.append(
                    f"code child {node.node_id} contract lacks function name "
                    f"{spec.code_function_name}; fix: include the exact function name "
                    f"'{spec.code_function_name}' and its full API contract in child.goal"
                )
        if "identity_facts" in ports:
            if "commit" not in text or "id" not in text:
                issues.append(
                    f"identity child {node.node_id} contract lacks commit-id purpose; fix: rewrite "
                    "child.goal to mention 'commit' and 'id' and require returning the exact "
                    "40-hex commit_id as identity_facts (>=20 characters)"
                )
        if len(node.contract.strip()) < 20:
            issues.append(
                f"child {node.node_id} contract is too short to be self-contained; fix: expand "
                "child.goal to a self-contained local contract of at least 20 characters"
            )
    return issues


def _audit_analysis_contracts(graph, spec: TaskSpec, analysis_id: str) -> list[str]:
    issues = []
    by_port = spec.analysis_by_port
    for child_id in graph.children_of(analysis_id):
        node = next(node for node in graph.nodes if node.node_id == child_id)
        ports = [port.name for port in node.outputs]
        if len(ports) != 1 or ports[0] not in by_port:
            continue
        leaf = by_port[ports[0]]
        text = node.contract
        if leaf.port not in text:
            issues.append(
                f"analysis leaf {node.node_id} contract does not name output port {leaf.port}; "
                f"fix: include the exact output port name '{leaf.port}' in the leaf goal"
            )
        for key in leaf.required_keys:
            if key not in text:
                issues.append(
                    f"analysis leaf {node.node_id} contract lacks required key {key}; fix: "
                    f"include the required JSON key '{key}' in the leaf goal"
                )
        anchor = _question_anchor(leaf.question)
        if anchor and anchor not in text:
            issues.append(
                f"analysis leaf {node.node_id} contract lacks public sample anchor {anchor!r}; "
                f"fix: include the public sample anchor {anchor!r} verbatim in the leaf goal"
            )
    return issues


def _validator_correction(error: str, stage: str) -> str:
    text = str(error).strip()
    if "dependency input must be exercised by its acceptance check" in text:
        if stage == "analysis":
            return (
                "fix: analysis leaves must set dependencies to [] and acceptance[].input_ports "
                "to []; remove the dependency edge"
            )
        return (
            "fix: on the dependent child, set dependencies[].acceptance_check to that same "
            "child's own acceptance check_id (for implement use 'check-code', NOT the producer's "
            "'check-summary' or 'check-identity_facts'), and include the edge's input_port in "
            "that check's acceptance[].input_ports (for implement: inputs=['summary'(,'identity_facts')] "
            "and acceptance=[{'check_id':'check-code','method':<non-empty string>,"
            "'input_ports':['summary'(,'identity_facts')]}])"
        )
    if "acceptance checks need unique IDs and declared input ports" in text:
        if stage == "analysis":
            return (
                "fix: each leaf acceptance[].check_id must be unique ('check-' + its output port) "
                "and every acceptance[].input_ports must be [] because leaf inputs is [] "
                "(never list the output port itself in input_ports)"
            )
        return (
            "fix: acceptance[].check_id must be unique and non-empty, and acceptance[].input_ports "
            "may contain ONLY names declared in that same child's inputs[].name. Root analysis "
            "child has inputs=[] so check-summary.input_ports must be []; root identity has "
            "inputs=['commit_id'] so check-identity_facts.input_ports must be []; root implement "
            "declares inputs ['summary'(,'identity_facts')] and check-code.input_ports must match "
            "those exact inputs (never put output ports like 'code' in input_ports)"
        )
    if "child must have an independent acceptance check" in text:
        return (
            "fix: give the child acceptance=[{'check_id':'check-' + its primary output port,"
            "'method':<non-empty string>,'input_ports':[declared input names or []]}]"
        )
    if "child must have an output port contract" in text:
        return (
            "fix: child outputs must be a non-empty array of {'name','kind'} ports: summary, "
            "code, identity_facts at root; the required port on each analysis leaf"
        )
    if "child obligations must have declared acceptance checks" in text:
        return (
            "fix: obligations must be non-empty and every obligations[].checks entry must equal "
            "an acceptance[].check_id declared on that same child (use ['check-' + primary output "
            "port])"
        )
    if "a retained child must preserve its original obligations" in text:
        return (
            "fix: when revising, copy each retained child's existing obligations array "
            "(obligation_id, requirement, checks) unchanged from current_children/target; do not "
            "rewrite obligation text or check IDs"
        )
    if "unbound child input must inherit a parent input contract" in text:
        return (
            "fix: every child inputs[].name must appear as input_port on one of that child's "
            "dependencies[] edges or be a declared input of the parent target (e.g. commit_id on "
            "identity); add the matching dependency edge or remove the input"
        )
    if "dependency must serve an owned obligation" in text:
        return (
            "fix: each dependencies[].obligation_id must be a parent obligation assigned to that "
            "child in assignments (root: 'root-duty')"
        )
    if "each child must have a distinct local goal" in text:
        return (
            "fix: write a different self-contained goal for each child; do not duplicate the "
            "parent contract or a sibling's goal"
        )
    if any(needle in text for needle in (
        "unknown or duplicate parent obligation",
        "every original parent obligation needs an assignment",
        "parent obligation needs responsible children",
        "every child must own a parent obligation",
        "assignment must preserve parent AND/OR mode",
    )):
        return (
            "fix: assignments must contain exactly one entry per parent obligation, copying its "
            "obligation_id and mode exactly, with children listing all child node_ids; every "
            "child must appear in at least one assignment"
        )
    if "has missing or unsupported fields" in text:
        if text.startswith("proposal"):
            return (
                "fix: top-level JSON must contain exactly keys 'children' and 'assignments'"
            )
        return (
            "fix: return exactly these child fields: node_id, goal, scope{reads,writes}, "
            "constraints, inputs[{name,kind}], outputs[{name,kind}], "
            "dependencies[{producer_id,output_port,input_port,obligation_id,acceptance_check,purpose}], "
            "obligations[{obligation_id,requirement,checks}], "
            "acceptance[{check_id,method,input_ports}], "
            "atomicity{local_responsibility,bounded_context,separable_contract,independently_verifiable}"
        )
    if "identifiers must be nonempty strings" in text or "duplicate identifier" in text:
        return (
            "fix: all port names, node IDs, scope resources, obligation IDs and check IDs must be "
            "non-empty strings and unique within their array; remove empty or duplicate entries"
        )
    if "must be a nonempty string" in text:
        return (
            "fix: replace the empty or non-string value with a non-empty string; atomicity fields "
            "must be non-empty strings except the root analysis child's four fields, which must be JSON null"
        )
    if "must be an array" in text:
        return (
            "fix: send that value as a JSON array (use [] when empty, e.g. analysis leaf "
            "inputs=[], dependencies=[], acceptance[].input_ports=[])"
        )
    if "duplicate child ID or ID belongs to another branch" in text or "retired node ID cannot be reused" in text:
        return (
            "fix: use unique node_ids that do not reuse a retired or other-branch ID; root: "
            "analysis/implement/identity; analysis leaves: leaf-<port>"
        )
    if "decomposition must have children" in text:
        return "fix: return at least one child in the children array"
    if "maximum child count exceeded" in text:
        return "fix: use at most 4 children (one per required role or analysis leaf)"
    if "maximum task node count exceeded" in text or "maximum decomposition depth exceeded" in text:
        return "fix: keep the decomposition within max_children=4, max_depth=4, max_nodes=24"
    if "decomposition has no graph changes" in text:
        return (
            "fix: apply the concrete changes named in revision_feedback to child goals/contracts "
            "and resubmit the complete proposal"
        )
    if "dependency ports must exist and have matching kinds" in text:
        return (
            "fix: set each consumer input port kind equal to its producer output port kind "
            "(all ports in this task use kind 'string'), and keep producer_id/output_port "
            "matching a real child output"
        )
    if "dependency producer must belong to the task" in text or "dependency cycle" in text:
        return (
            "fix: use producer_id values from the child node_ids in this proposal and keep "
            "dependencies acyclic (implement depends on analysis/identity; analysis and identity "
            "have dependencies: [])"
        )
    if "obligations must cover exactly the direct children" in text:
        return (
            "fix: make assignments[].children equal every child node_id (each child must be "
            "assigned a parent obligation)"
        )
    if "child must inherit constraints and stay within parent scope" in text:
        return (
            "fix: copy the parent constraints array exactly and keep child scope.reads/writes "
            "subsets of the parent scope (root analysis/identity writes=[], implement writes="
            "[code-artifact] when declared)"
        )
    if "atomic nodes cannot have decomposition children" in text:
        return (
            "fix: set the analysis child's four atomicity fields "
            "(local_responsibility, bounded_context, separable_contract, "
            "independently_verifiable) to JSON null so it is non-atomic and can be decomposed"
        )
    if "local obligations require evidence checks" in text:
        return (
            "fix: each obligations[] entry must have a non-empty checks array containing the "
            "child's acceptance check_id (e.g. ['check-code'])"
        )
    if "no-progress cycle between dependencies and obligations" in text:
        return (
            "fix: assign the parent obligation with mode='AND' to all children and keep "
            "dependencies acyclic (no child may depend on itself or on a descendant)"
        )
    return (
        "fix: return only the required JSON object; every child must have the exact 10 fields, "
        "one acceptance check 'check-<primary output port>' whose input_ports are declared in "
        "that same child's inputs, dependency edges whose acceptance_check is the consuming "
        "child's own check and includes input_port, obligations whose checks match those check "
        "IDs, and constraints exactly equal to the parent constraints"
    )


def _public_binding_difference(observed: Any, parsed: Any, expected: dict) -> str:
    if not isinstance(parsed, dict):
        return (
            "value must be a serialized JSON object. "
            f"Actual: {observed!r}; public expected object: {canonical(expected)}."
        )
    differences = []
    for key, value in expected.items():
        if key not in parsed:
            differences.append(f"{key}: missing; expected {canonical(value)}")
        elif parsed[key] != value:
            actual = parsed[key]
            # JSON decoding can admit values such as NaN or lone surrogates.
            # Display them safely so diagnostics cannot interrupt the rejection.
            difference = f"{key}: expected {canonical(value)}; actual {json.dumps(actual)}"
            if isinstance(value, str) and isinstance(actual, str):
                position = next(
                    (i for i, (left, right) in enumerate(zip(value, actual)) if left != right),
                    min(len(value), len(actual)),
                )
                difference += (
                    f"; first differing character at index {position} (zero-based): "
                    f"expected {value[position:position + 1]!r}, actual {actual[position:position + 1]!r}"
                )
            differences.append(difference)
    extra = sorted(parsed.keys() - expected.keys())
    if extra:
        differences.append(f"remove unexpected keys {json.dumps(extra)}")
    return "Public binding differences: " + "; ".join(differences)


class TrialRunner:
    """Drive one isolated RD-09 trial over a shared Store and added school ledger."""

    def __init__(
        self,
        store: Store,
        *,
        run_id: str = DEFAULT_RUN_ID,
        teacher: SchoolNodeClient,
        round_budget: RoundBudget | None = None,
    ):
        self.store = store
        self.run_id = run_id
        self.teacher = teacher
        self.budget = round_budget or RoundBudget(
            max_invocations=24, max_tokens=800_000,
            max_node_rounds=8, max_no_progress_rounds=3,
        )
        self.l1 = L1Decomposer(
            store, run_id=run_id, max_depth=4, max_children=4, max_nodes=24,
            round_budget=self.budget,
        )
        self.rounds = self.l1.rounds
        self.queue = L0NodeQueue(store, run_id=run_id, graphs=self.l1.graphs, max_claims=5)
        self.l0 = L0Recovery(store, run_id=run_id, queue=self.queue)
        self.l2 = L2Reasoner(self.rounds, checker=self._check_l2)
        self.l3 = L3Composition(
            store, run_id=run_id, queue=self.queue, rounds=self.rounds,
        )
        self.specs: dict[str, TaskSpec] = {}
        self._ensure_event_table()

    def _ensure_event_table(self) -> None:
        with closing(self.store.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS rd09_events ("
                "event_id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, "
                "task_id TEXT, node_id TEXT, event TEXT NOT NULL, detail TEXT NOT NULL, "
                "created_at TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS rd09_school_calls ("
                "run_id TEXT NOT NULL, call_id TEXT NOT NULL, attempt INTEGER NOT NULL, "
                "role TEXT NOT NULL, task_id TEXT NOT NULL, node_id TEXT, "
                "invocation_id TEXT, request_digest TEXT NOT NULL, request_ref TEXT, "
                "status TEXT NOT NULL, http_status INTEGER, response_ref TEXT, "
                "raw_ref TEXT, served_model TEXT, prompt_tokens INTEGER, "
                "completion_tokens INTEGER, total_tokens INTEGER, error TEXT, "
                "created_at TEXT NOT NULL, finished_at TEXT, "
                "training_eligible INTEGER NOT NULL DEFAULT 0 CHECK(training_eligible=0), "
                "production_enabled INTEGER NOT NULL DEFAULT 0 CHECK(production_enabled=0), "
                "PRIMARY KEY(run_id, call_id, attempt))"
            )

    def _event(self, task_id: str | None, event: str, detail: Any, *, node_id: str | None = None) -> None:
        payload = safe({"detail": detail, **BOUNDARY})
        with closing(self.store.connect()) as db, db:
            db.execute(
                "INSERT INTO rd09_events(run_id,task_id,node_id,event,detail,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (self.run_id, task_id, node_id, event, canonical(payload), _utc_now()),
            )

    def _read_ref_content(self, ref: str) -> Any:
        if isinstance(ref, str) and ref.startswith("l2:"):
            return self.l2.read_artifact(ref)
        if isinstance(ref, str) and re.fullmatch(r"[a-f0-9]{64}", ref):
            try:
                return self.store.read(ref)
            except (OSError, ValueError):
                return {"unresolved_ref": ref}
        return {"unresolved_ref": ref}

    def _code_node_id(self, graph) -> str | None:
        for node in graph.nodes:
            if any(port.name == "code" for port in node.outputs):
                return node.node_id
        return None

    def _identity_node_id(self, graph) -> str | None:
        for node in graph.nodes:
            if any(port.name == "identity_facts" for port in node.outputs):
                return node.node_id
        return None

    def _analysis_node_id(self, graph) -> str | None:
        for child_id in graph.children_of(graph.root_id):
            node = next(item for item in graph.nodes if item.node_id == child_id)
            if any(port.name == "summary" for port in node.outputs):
                return child_id
        return None

    def _leaf_nodes(self, graph) -> list[Node]:
        return [node for node in graph.nodes if not graph.children_of(node.node_id)]

    def _required_checks(self, node: Node) -> tuple[str, ...]:
        values = [*node.verification_conditions]
        for obligation in node.obligations:
            values.extend(obligation.checks)
        return tuple(dict.fromkeys(values))

    def _l1_visible_root(self, spec: TaskSpec, graph, *, feedback_ref: str | None = None) -> dict:
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        visible = {
            "role": "L1",
            "stage": "root",
            "task_id": spec.task_id,
            "target": _node_brief(root),
            "required_structure": _guide_root(spec),
            "limits": {
                "max_children": self.l1.max_children,
                "max_depth": self.l1.max_depth,
                "max_nodes": self.l1.max_nodes,
            },
        }
        if feedback_ref is not None:
            visible["revision_feedback_ref"] = feedback_ref
            visible["revision_feedback"] = self.store.read(feedback_ref)
            visible["revision_hint"] = (
                "Apply every fix in revision_feedback findings. Retain every existing child "
                "node_id and copy its existing obligations array (obligation_id, requirement, "
                "checks) unchanged; update the named goal/contract fields and keep the required "
                "ports and node_ids unchanged."
            )
            visible["current_children"] = [
                _node_brief(next(node for node in graph.nodes if node.node_id == child_id))
                for child_id in graph.children_of(root.node_id)
            ]
        return visible

    def _l1_visible_recursive(self, spec: TaskSpec, graph, parent: Node, *, feedback_ref: str | None = None) -> dict:
        visible = {
            "role": "L1",
            "stage": "analysis",
            "task_id": spec.task_id,
            "target_revision": graph.revision,
            "target": _node_brief(parent),
            "required_structure": _guide_recursive(spec, parent),
            "limits": {
                "max_children": self.l1.max_children,
                "max_depth": self.l1.max_depth,
                "max_nodes": self.l1.max_nodes,
            },
        }
        if feedback_ref is not None:
            visible["revision_feedback_ref"] = feedback_ref
            visible["revision_feedback"] = self.store.read(feedback_ref)
            visible["revision_hint"] = (
                "Apply every fix in revision_feedback findings. Retain every existing leaf "
                "node_id and copy its existing obligations array (obligation_id, requirement, "
                "checks) unchanged; update the named goal/contract fields and keep the required "
                "ports and node_ids unchanged."
            )
            visible["current_children"] = [
                _node_brief(next(node for node in graph.nodes if node.node_id == child_id))
                for child_id in graph.children_of(parent.node_id)
            ]
        return visible

    def _call_l1(self, spec: TaskSpec, graph, parent: Node, *, stage: str,
                 feedback_ref: str | None = None) -> tuple[dict, object]:
        visible = (
            self._l1_visible_root(spec, graph, feedback_ref=feedback_ref) if stage == "root"
            else self._l1_visible_recursive(spec, graph, parent, feedback_ref=feedback_ref)
        )
        last_error = None
        for attempt in range(1, 3):
            call_id = (
                f"{spec.task_id}:L1:{stage}:{parent.node_id}:r{graph.revision}"
                f":f{1 if feedback_ref else 0}:a{attempt}"
            )
            try:
                response = self.teacher.call(
                    call_id=call_id, role="L1", task_id=spec.task_id,
                    node_id=parent.node_id, invocation_id=call_id, system=ROLE_SYSTEM_PROMPTS["L1"],
                    visible=visible, output_schema=L1_SCHEMA,
                )
            except SchoolNetworkBlocked:
                raise
            except SchoolCallError as error:
                if "budget exhausted" in str(error).lower():
                    raise
                last_error = f"L1 response invalid: {error}"
                self._event(spec.task_id, "L1_RESPONSE_INVALID", {
                    "stage": stage, "node_id": parent.node_id, "attempt": attempt,
                    "reason": str(error),
                }, node_id=parent.node_id)
                visible = {**visible, "previous_rejection": last_error}
                continue
            proposal = response["data"]
            issues = (
                _precheck_root(proposal, spec, parent) if stage == "root"
                else _precheck_analysis(proposal, spec, parent)
            )
            if issues:
                last_error = "L1 decomposition rejected: " + "; ".join(issues)
                self._event(spec.task_id, "L1_PROPOSAL_REJECTED", {
                    "stage": stage, "node_id": parent.node_id, "attempt": attempt,
                    "issues": issues,
                }, node_id=parent.node_id)
                visible = {**visible, "previous_rejection": last_error}
                continue
            invitation = f"{spec.task_id}:L1:{stage}:{parent.node_id}:r{graph.revision}:a{attempt}"
            try:
                receipt = self.l1.submit(
                    task_id=spec.task_id, node_id=parent.node_id,
                    expected_revision=graph.revision, invocation_id=invitation,
                    candidate_id=f"candidate-{invitation}", proposal=proposal,
                    feedback_ref=feedback_ref,
                )
                self.queue.sync(spec.task_id)
                self._event(spec.task_id, "L1_ACCEPTED", {
                    "stage": stage, "node_id": parent.node_id,
                    "revision": receipt["output_revision"],
                    "work_item_id": receipt["work_item_id"],
                    "artifact_ref": receipt["artifact_ref"],
                }, node_id=parent.node_id)
                return receipt, proposal
            except (DecompositionRejected, ValueError) as error:
                raw_error = str(error)
                correction = _validator_correction(raw_error, stage)
                message = f"{raw_error}; {correction}"
                last_error = f"L1 validator rejected: {message}"
                self._event(spec.task_id, "L1_PROPOSAL_REJECTED", {
                    "stage": stage, "node_id": parent.node_id, "attempt": attempt,
                    "issues": [message],
                }, node_id=parent.node_id)
                visible = {**visible, "previous_rejection": last_error}
        raise TaskBlocked(last_error or "L1 decomposition failed")

    def _record_decomposition_feedback(self, spec: TaskSpec, graph, node_id: str, issues: list[str],
                                       label: str) -> str:
        node = next(item for item in graph.nodes if item.node_id == node_id)
        artifact = {
            "kind": "rd09-decomposition-audit",
            "task_id": spec.task_id,
            "node_id": node_id,
            "revision": graph.revision,
            "label": label,
            "findings": list(issues),
            "node_contract_digest": digest(node.contract),
            **BOUNDARY,
        }
        ref = self.store.artifact(artifact)
        self.l1.record_feedback(
            task_id=spec.task_id, node_id=node_id,
            expected_revision=graph.revision, ref=ref,
            summary="; ".join(issues),
        )
        self._event(spec.task_id, "L1_FEEDBACK_RECORDED", {
            "node_id": node_id, "revision": graph.revision, "ref": ref,
            "findings": issues,
        }, node_id=node_id)
        return ref

    def _revise_root_for_audit(self, spec: TaskSpec, graph, issues: list[str]) -> None:
        ref = self._record_decomposition_feedback(spec, graph, graph.root_id, issues, "root-contract-audit")
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        self._call_l1(spec, graph, root, stage="root", feedback_ref=ref)

    def _revise_analysis_for_audit(self, spec: TaskSpec, graph, analysis_id: str, issues: list[str]) -> None:
        ref = self._record_decomposition_feedback(spec, graph, analysis_id, issues, "analysis-contract-audit")
        parent = next(node for node in graph.nodes if node.node_id == analysis_id)
        self._call_l1(spec, graph, parent, stage="analysis", feedback_ref=ref)

    def _ensure_decomposition(self, spec: TaskSpec) -> None:
        graph = self.queue.graphs.load(spec.task_id)
        if graph is None:
            root = _root_node(spec)
            self.queue.create_graph(spec.task_id, (root,))
            self._event(spec.task_id, "ROOT_CREATED", {"root_id": "root", "revision": 1})
            graph = self.queue.graphs.load(spec.task_id)
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        if not graph.children_of(root.node_id):
            self._call_l1(spec, graph, root, stage="root")
            graph = self.queue.graphs.load(spec.task_id)
        issues = _audit_root_contracts(graph, spec)
        if issues:
            self._revise_root_for_audit(spec, graph, issues)
            graph = self.queue.graphs.load(spec.task_id)
            issues = _audit_root_contracts(graph, spec)
            if issues:
                raise TaskBlocked("root decomposition audit still fails: " + "; ".join(issues))
        analysis_id = self._analysis_node_id(graph)
        if analysis_id is None:
            raise TaskBlocked("root decomposition lacks the required analysis stage")
        analysis = next(node for node in graph.nodes if node.node_id == analysis_id)
        if not graph.children_of(analysis_id):
            feedback_ref = None
            if analysis.atomicity.is_atomic:
                feedback_ref = self._record_decomposition_feedback(
                    spec, graph, analysis_id,
                    [
                        "analysis stage was atomic and must be decomposed recursively: "
                        + _ANALYSIS_NULL_FIX
                    ],
                    "analysis-atomic-audit",
                )
                graph = self.queue.graphs.load(spec.task_id)
                analysis = next(node for node in graph.nodes if node.node_id == analysis_id)
            self._call_l1(spec, graph, analysis, stage="analysis", feedback_ref=feedback_ref)
            graph = self.queue.graphs.load(spec.task_id)
            analysis = next(node for node in graph.nodes if node.node_id == analysis_id)
        issues = _audit_analysis_contracts(graph, spec, analysis_id)
        if issues:
            self._revise_analysis_for_audit(spec, graph, analysis_id, issues)
            graph = self.queue.graphs.load(spec.task_id)
            issues = _audit_analysis_contracts(graph, spec, analysis_id)
            if issues:
                raise TaskBlocked("analysis decomposition audit still fails: " + "; ".join(issues))
        # Structural postconditions.
        graph = self.queue.graphs.load(spec.task_id)
        if self._code_node_id(graph) is None:
            raise TaskBlocked("decomposition lacks a code leaf")
        if len(graph.children_of(self._analysis_node_id(graph))) < 2:
            raise TaskBlocked("analysis stage was not recursively decomposed")
        if spec.has_identity and self._identity_node_id(graph) is None:
            raise TaskBlocked("decomposition lacks the identity leaf")
        self.queue.sync(spec.task_id)

    def _check_l2(self, visible: Mapping[str, Any], output: Mapping[str, Any]) -> dict:
        """Side-effect-free independent local L2 checker for the trial."""
        target = visible["target"]
        task_id = target["task_id"]
        node_id = target["node_id"]
        spec = self.specs[task_id]
        checks = list(visible["goal"]["checks"])
        kind = output.get("kind")
        evidence_ref = "local-l2:" + digest([
            task_id, node_id, target["revision"], target["node_version"],
            visible.get("feedback"), output.get("payload"),
        ])
        if not checks:
            checks = ["l2-structure"]
        if kind == "gap":
            verdict = "UNKNOWN"
            observation = "node requires an exact L0 fact"
        elif kind == "local_plan":
            steps = output.get("payload", {}).get("steps", [])
            ok = (
                isinstance(steps, list) and bool(steps)
                and all(
                    isinstance(step, dict)
                    and set(step) == {"action", "check"}
                    and isinstance(step.get("action"), str) and step["action"].strip()
                    and step.get("check") in visible["goal"]["checks"]
                    for step in steps
                )
            )
            verdict = "PASS" if ok else "FAIL"
            observation = f"local plan steps={len(steps) if isinstance(steps, list) else 0}"
        elif kind == "binding":
            ports = visible["goal"]["outputs"]
            values = output.get("payload", {}).get("outputs", {})
            ok = isinstance(values, dict) and set(values) == set(ports)
            observed_values = {}
            if ok:
                for port in ports:
                    binding = values.get(port)
                    if not isinstance(binding, dict) or binding.get("kind") != ports[port]:
                        ok = False
                        break
                    observed_values[port] = binding.get("value")
            if not ok:
                verdict = "FAIL"
                observation = "binding does not cover the declared local output ports"
            elif len(ports) == 1 and next(iter(ports)) == "identity_facts":
                gap = (visible.get("feedback") or {}).get("gap_response")
                observed = observed_values.get("identity_facts")
                expected = None
                if isinstance(observed, str):
                    try:
                        parsed = json.loads(observed)
                        if isinstance(parsed, dict):
                            expected = parsed.get("commit_id")
                    except ValueError:
                        expected = None
                fact = (gap or {}).get("facts", {}).get("commit_id") if isinstance(gap, dict) else None
                ok = isinstance(fact, str) and expected == fact
                verdict = "PASS" if ok else "FAIL"
                observation = "commit_id matches exact L0 fact" if ok else "commit_id missing or does not match exact L0 fact"
            else:
                port = next(iter(ports))
                leaf = spec.analysis_by_port.get(port)
                observed = observed_values.get(port)
                expected = leaf.expected if leaf is not None else None
                if leaf is None or not isinstance(observed, str):
                    ok = False
                    parsed = None
                else:
                    try:
                        parsed = json.loads(observed)
                        ok = parsed == expected
                    except ValueError:
                        parsed = None
                        ok = False
                verdict = "PASS" if ok else "FAIL"
                if ok:
                    observation = f"local binding matches public check for {port}"
                elif leaf is None:
                    observation = f"no public check defined for output port {port}"
                else:
                    observation = _public_binding_difference(observed, parsed, expected)
        elif kind == "intermediate_behavior":
            behavior = output.get("payload", {}).get("behavior")
            ok = isinstance(behavior, str) and len(behavior.strip()) >= 8
            verdict = "PASS" if ok else "FAIL"
            observation = "local behavior is present" if ok else "local behavior is missing"
        else:
            verdict = "UNKNOWN"
            observation = "no local verdict for this output kind"
        return {
            check_id: {
                "verdict": verdict,
                "observation": observation,
                "evidence_ref": evidence_ref,
            }
            for check_id in checks
        }

    def _l2_visible_for_call(self, projected: Mapping[str, Any], *, note: str | None = None) -> dict:
        # The projection is sent verbatim; a repair note, if any, goes in the system prompt.
        return dict(projected["input"])

    def _call_l2_once(self, spec: TaskSpec, node_id: str, projected: Mapping[str, Any],
                      *, round_number: int, attempt: int = 1,
                      repair_note: str | None = None) -> dict:
        call_id = (
            f"{spec.task_id}:L2:{node_id}:r{round_number}"
            + (f":a{attempt}" if attempt > 1 else "")
        )
        system = ROLE_SYSTEM_PROMPTS["L2"]
        visible = projected["input"]
        ports = visible["goal"]["outputs"]
        checks = visible["goal"]["checks"]
        feedback = visible.get("feedback") or {}
        if "code" in ports:
            system += (
                " For this code-planning node return kind='local_plan' and payload exactly "
                '{"steps":[{"action":"...", "check":"<one of goal.checks>"}]}. '
                "The dependency values in the projection are verified artifact references. "
                "Their contents are supplied to L3. Plan from the node requirements and the "
                "trial implementation contract below. Do not request a gap for a bound input "
                "or output code in L2. If feedback.independent_failure is present, revise the "
                "plan using its public check evidence.\nTrial implementation contract: "
                + spec.code_contract
            )
        elif spec.l0_project_fact and spec.l0_project_fact in visible["goal"]["inputs"] and not feedback.get("gap_response"):
            system += (
                " This node has an unbound required input port "
                f"{spec.l0_project_fact!r}; it is not present in the projection. Return kind='gap' "
                'and payload exactly {"question":"...", "input_port":"'
                + spec.l0_project_fact + '"} instead of guessing.'
            )
        else:
            first_port = next(iter(ports)) if ports else "output"
            system += (
                " For this local analysis node return kind='binding' and payload exactly "
                '{"outputs":{"' + first_port + '":{"kind":"' + str(ports.get(first_port, "string"))
                + '","value":"<JSON object serialized as a string>"}}}. '
                "The JSON value must include exactly the required keys named in the node contract, "
                "with no markdown fences. If feedback.checks has FAIL, read the concrete observation "
                "and revise."
            )
            if feedback.get("gap_response"):
                system += " Use the exact facts in feedback.gap_response rather than guessing."
            leaf = spec.analysis_by_port.get(first_port)
            if leaf is not None:
                system += (
                    "\nPublic question: " + leaf.question
                    + "\nExact JSON fields and types: " + canonical(leaf.json_field_types())
                )
        if repair_note:
            system += "\nRepair note from the local interface: " + repair_note
        response = self.teacher.call(
            call_id=call_id, role="L2", task_id=spec.task_id, node_id=node_id,
            invocation_id=call_id, system=system,
            visible=self._l2_visible_for_call(projected),
            output_schema=L2_RESPONSE_SCHEMA,
        )
        data = response["data"]
        visible = projected["input"]
        kind = data["kind"]
        payload = data["payload"]
        if "code" in ports and kind != "local_plan":
            raise SchoolCallError(
                f"code-planning node requires kind=local_plan; received {kind!r}. "
                "Projected dependency references are already bound; plan from the contract. "
                "L3 receives the referenced contents."
            )
        requires_gap_fact = (
            spec.l0_project_fact
            and spec.l0_project_fact in visible["goal"]["inputs"]
            and not (visible.get("feedback") or {}).get("gap_response")
        )
        if requires_gap_fact and kind != "gap":
            raise SchoolCallError(
                "missing required input fact was ignored; L2 must emit kind=gap"
            )
        output = {
            "target": copy.deepcopy(visible["target"]),
            "kind": kind,
            "dependencies": copy.deepcopy(visible["dependencies"]),
            "payload": payload,
        }
        graph = self.queue.graphs.load(spec.task_id)
        node = next(item for item in graph.nodes if item.node_id == node_id)
        preview = self._check_l2(visible, output)
        all_pass = bool(preview) and all(item["verdict"] == "PASS" for item in preview.values())
        can_close = (
            node.atomicity.is_atomic
            and kind in ("binding", "intermediate_behavior")
            and not any(port.name == "code" for port in node.outputs)
            and all_pass
        )
        tokens = response.get("usage", {}).get("total_tokens", 0)
        tokens = int(tokens) if isinstance(tokens, int) and tokens >= 0 else 0
        try:
            receipt = self.l2.submit(
                spec.task_id, node_id,
                projection_ref=projected["projection_ref"],
                invocation_id=call_id,
                candidate_id=f"candidate-{call_id}",
                output=output, close=can_close, tokens_used=tokens,
            )
        except L2Rejected as error:
            raise SchoolCallError(f"L2 local admission rejected output: {error}") from None
        self._event(spec.task_id, "L2_ROUND_ACCEPTED", {
            "node_id": node_id, "call_id": call_id,
            "round": receipt["round"]["round"],
            "work_item_id": receipt["round"]["work_item_id"],
            "business_status": receipt["business_status"],
            "output_refs": receipt["round"]["output_refs"],
            "validator_refs": receipt["round"]["validator_refs"],
        }, node_id=node_id)
        return receipt

    def _l2_with_projection(self, spec: TaskSpec, node_id: str, projected: Mapping[str, Any],
                            *, round_number: int) -> dict:
        repair_note = None
        for attempt in (1, 2):
            try:
                return self._call_l2_once(
                    spec, node_id, projected, round_number=round_number,
                    attempt=attempt, repair_note=repair_note,
                )
            except SchoolNetworkBlocked:
                raise
            except SchoolCallError as error:
                if "budget exhausted" in str(error).lower():
                    raise
                repair_note = str(error)
                self._event(spec.task_id, "L2_REPAIR_ATTEMPT", {
                    "node_id": node_id, "attempt": attempt, "reason": str(error),
                }, node_id=node_id)
        raise TaskBlocked("L2 response could not be admitted after repair")

    def _last_round(self, task_id: str, node_id: str, role: str | None = None) -> dict | None:
        items = self.rounds.rounds(task_id, node_id)
        if role is not None:
            items = [item for item in items if item["role"] == role]
        return items[-1] if items else None

    def _l2_checks_pass(self, receipt: Mapping[str, Any]) -> bool:
        validator_ref = receipt["round"]["validator_refs"][0]
        validation = self.l2.read_artifact(validator_ref)
        checks = validation.get("checks", {})
        return bool(checks) and all(item.get("verdict") == "PASS" for item in checks.values())

    def _gap_receipt(self, task_id: str, node_id: str, request_id: str) -> dict | None:
        items = self.rounds.rounds(task_id, node_id)
        for item in reversed(items):
            if item["role"] != "L2":
                continue
            receipt = self.l2.get_by_invocation(item["invocation_id"])
            if receipt and receipt.get("request", {}).get("request_id") == request_id:
                return receipt
        return None

    def _l0_request_for_gap(self, task_id: str, node_id: str, gap_key: str) -> dict | None:
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT request_id, status FROM l0_rec_requests "
                "WHERE run_id=? AND task_id=? AND node_id=? AND gap_key=? ORDER BY rowid DESC LIMIT 1",
                (self.run_id, task_id, node_id, gap_key),
            ).fetchone()
        return None if row is None else {"request_id": row[0], "status": row[1]}

    def _complete_l2_node(self, spec: TaskSpec, node_id: str, queue_work_id: str, receipt: Mapping[str, Any]) -> None:
        graph = self.queue.graphs.load(spec.task_id)
        node = next(item for item in graph.nodes if item.node_id == node_id)
        round_item = receipt["round"]
        validation = self.l2.read_artifact(round_item["validator_refs"][0])
        passed = {
            check: result["evidence_ref"] for check, result in validation["checks"].items()
            if result["verdict"] == "PASS"
        }
        required = self._required_checks(node)
        if not set(required).issubset(passed):
            raise TaskBlocked(f"L2 local checks incomplete for {node_id}: missing {sorted(set(required) - set(passed))}")
        evidence = NodeEvidence(
            spec.task_id, node_id, graph.revision,
            tuple((port.name, validation["output_ref"]) for port in node.outputs),
            tuple((check, passed[check]) for check in required),
        )
        self.queue.complete(queue_work_id, result_ref=validation["output_ref"], evidence=evidence)
        self._event(spec.task_id, "NODE_VERIFIED_BY_L2", {
            "node_id": node_id, "output_ref": validation["output_ref"],
            "passed_checks": list(required),
        }, node_id=node_id)

    def _claim_leaf(self, spec: TaskSpec, node_id: str) -> dict | None:
        info = self.queue.get_node(spec.task_id, node_id)
        if info is None or info["status"] != "READY":
            return None
        return self.queue.claim(worker="rd09-worker", task_id=spec.task_id, node_id=node_id)

    def _process_l2_leaf(self, spec: TaskSpec, node_id: str, work: dict) -> str:
        graph = self.queue.graphs.load(spec.task_id)
        node = next(item for item in graph.nodes if item.node_id == node_id)
        prior_l2 = [item for item in self.rounds.rounds(spec.task_id, node_id) if item["role"] == "L2"]
        pending_requests = self.l2.requests(spec.task_id, node_id)
        resolved_request = None
        for request in pending_requests:
            l0_request = self._l0_request_for_gap(spec.task_id, node_id, request["request_id"])
            if l0_request is not None and self.l0.response_for_request(l0_request["request_id"]) is not None:
                resolved_request = request
                break
        if resolved_request is not None:
            gap_receipt = self._gap_receipt(spec.task_id, node_id, resolved_request["request_id"])
            if gap_receipt is None:
                raise TaskBlocked("resolved L0 request has no matching L2 gap round")
            feedback_ref = gap_receipt["round"]["validator_refs"][0]
            projected = self.l2.project(
                spec.task_id, node_id, change_kind="gap", feedback_ref=feedback_ref,
            )
            receipt = self._l2_with_projection(
                spec, node_id, projected, round_number=len(prior_l2) + 1,
            )
        else:
            projected = self.l2.project(spec.task_id, node_id)
            receipt = self._l2_with_projection(
                spec, node_id, projected, round_number=len(prior_l2) + 1,
            )
        if receipt.get("request") is not None:
            pending = receipt["request"]
            request = self.l0.request_gap(
                task_id=spec.task_id, node_id=node_id,
                work_item_id=pending["work_item_id"],
                graph_revision=pending["revision"],
                gap_key=pending["request_id"],
                description=pending["question"],
                invocation_id=f"{spec.task_id}:L0:request:{node_id}:{pending['round_work_item_id']}",
                requested_fact=(
                    pending.get("input_port") or spec.l0_project_fact or "missing_fact"
                ),
            )
            self._event(spec.task_id, "NODE_WAITING_L0", {
                "node_id": node_id, "request_id": request["request_id"],
                "work_item_id": request["work_item_id"],
                "gap_key": request["gap_key"],
            }, node_id=node_id)
            return "WAITING_L0"
        # Bounded genuine feedback rounds for a failed local check.
        for retry in range(2):
            if self._l2_checks_pass(receipt):
                break
            validator_ref = receipt["round"]["validator_refs"][0]
            self._event(spec.task_id, "L2_FEEDBACK_ROUND", {
                "node_id": node_id, "feedback_ref": validator_ref,
                "previous_round": receipt["round"]["round"],
            }, node_id=node_id)
            projected = self.l2.project(
                spec.task_id, node_id, change_kind="feedback", feedback_ref=validator_ref,
            )
            receipt = self._l2_with_projection(
                spec, node_id, projected, round_number=len(prior_l2) + 1 + retry + 1,
            )
            if receipt.get("request") is not None:
                break
        if not self._l2_checks_pass(receipt):
            self.queue.fail(work["work_item_id"], error="L2 local checks failed", retryable=False)
            raise TaskBlocked(f"L2 node {node_id} ended FAIL after bounded retries")
        if "code" in {port.name for port in node.outputs}:
            return "READY_FOR_L3"
        self._complete_l2_node(spec, node_id, work["work_item_id"], receipt)
        return "DONE"

    def _run_l3(self, spec: TaskSpec, node_id: str, l2_receipt: Mapping[str, Any],
                queue_work_id: str, *, attempt_no: int, public_failure_ref: str | None = None) -> str:
        graph = self.queue.graphs.load(spec.task_id)
        node = next(item for item in graph.nodes if item.node_id == node_id)
        behavior_ref = l2_receipt["round"]["output_refs"][0]
        l2_validator_ref = l2_receipt["round"]["validator_refs"][0]
        l3_invocation = f"{spec.task_id}:{node_id}:L3:attempt-{attempt_no}"
        work = self.l3.claim_implementation(
            worker="rd09-l3", task_id=spec.task_id, node_id=node_id,
            invocation_id=l3_invocation, behavior_ref=behavior_ref,
            behavior_verified=True, behavior_evidence_refs=(l2_validator_ref,),
            authorization=L3Authorization(
                f"rd09-auth:{spec.task_id}:{node_id}",
                reads=node.scope.reads, writes=node.scope.writes,
            ),
            expected_graph_revision=l2_receipt["round"]["graph_revision"],
        )
        dependency_artifacts = {
            port: self._read_ref_content(ref)
            for port, ref in sorted(work["dependency_bindings"].items())
        }
        public_l3 = (
            [
                {"check": "syntax", "requirement": "valid Python region when indented in a function"},
                {"check": "keeps_builder", "requirement": "preserves _build_frozen_l2_projection"},
                {"check": "keeps_digest_field", "requirement": "preserves model_projection_digest"},
                {"check": "keeps_l1_content", "requirement": "preserves l1_content"},
                {"check": "has_acceptance_gate", "requirement": "gates on accepted L1"},
            ]
            if spec.local_git_region else list(spec.public_cases)
        )
        visible = {
            "role": "L3",
            "task_id": spec.task_id,
            "node": _node_brief(node),
            "verified_behavior": self.l2.read_artifact(behavior_ref),
            "verified_checks": self.l2.read_artifact(l2_validator_ref)["checks"],
            "dependency_artifacts": dependency_artifacts,
            "public_local_cases": public_l3,
            "artifact_kind_required": spec.code_artifact_kind,
            "trial_implementation_contract": spec.code_contract,
        }
        if public_failure_ref is not None:
            failure = self.store.read(public_failure_ref)
            if (failure.get("public_check") is True
                    and (failure.get("task_id"), failure.get("node_id")) == (spec.task_id, node_id)):
                visible["previous_public_check"] = failure["result"]
        call_id = f"{spec.task_id}:L3:{node_id}:attempt-{attempt_no}"
        system = ROLE_SYSTEM_PROMPTS["L3"]
        system += (
            " Follow trial_implementation_contract and public_local_cases if the L2 plan paraphrases "
            "them incompletely or differently. Use previous_public_check, when present, to fix the "
            "specific public failures and preserve behavior for the other public cases."
        )
        if spec.code_artifact_kind == "python_function":
            system += (
                " Return artifact_kind='python_function' and content as the complete top-level "
                f"Python function `def {spec.code_function_name}(...):` only (no markdown fences)."
            )
        else:
            system += (
                " Return artifact_kind='python_region' and content as the indented replacement "
                "function-body region requested by the node contract (no markdown fences)."
            )
        try:
            response = self.teacher.call(
                call_id=call_id, role="L3", task_id=spec.task_id, node_id=node_id,
                invocation_id=call_id, system=system,
                visible=visible, output_schema=L3_RESPONSE_SCHEMA,
            )
        except SchoolNetworkBlocked:
            raise
        except SchoolCallError as first_error:
            if "budget exhausted" in str(first_error).lower():
                raise
            self._event(spec.task_id, "L3_PARSE_RETRY", {
                "node_id": node_id, "reason": str(first_error),
            }, node_id=node_id)
            retry_call_id = call_id + ":retry"
            response = self.teacher.call(
                call_id=retry_call_id, role="L3", task_id=spec.task_id, node_id=node_id,
                invocation_id=retry_call_id,
                system=system + " Your previous response was not valid JSON/schema: " + str(first_error),
                visible=visible, output_schema=L3_RESPONSE_SCHEMA,
            )
        data = response["data"]
        candidate = {
            "kind": "rd09-l3-candidate",
            "task_id": spec.task_id,
            "node_id": node_id,
            "artifact_kind": data["artifact_kind"],
            "content": data["content"],
            "notes": data["notes"],
            "call_id": call_id,
            "training_attempt": attempt_no,
            **BOUNDARY,
        }
        candidate_ref = self.store.artifact(candidate)
        local_result = (
            _local_git_region_check(data["content"], spec.oracle_context)
            if spec.local_git_region else
            _local_python_check(data["content"], spec.code_function_name, list(spec.public_cases))
        )
        local_result["artifact_kind"] = data["artifact_kind"]
        local_result["artifact_kind_matches"] = data["artifact_kind"] == spec.code_artifact_kind
        if not local_result["artifact_kind_matches"]:
            local_result["verdict"] = "FAIL"
        local_passed = local_result.get("verdict") == "PASS"
        check_refs: dict[str, str] = {}
        for check_id in self._required_checks(node):
            check_refs[check_id] = self.store.artifact({
                "kind": "rd09-public-local-check",
                "task_id": spec.task_id,
                "node_id": node_id,
                "check_id": check_id,
                "candidate_ref": candidate_ref,
                "attempt": attempt_no,
                "result": local_result,
                "public_check": True,
                **BOUNDARY,
            })
        primary_check_ref = check_refs[self._required_checks(node)[0]]
        tokens = response.get("usage", {}).get("total_tokens", 0)
        tokens = int(tokens) if isinstance(tokens, int) and tokens >= 0 else 0
        if local_passed:
            implementation = {
                "writes": tuple(node.scope.writes),
                "patch_refs": (candidate_ref,),
                "artifact_refs": (),
                "local_checks": check_refs,
                "local_passed": True,
                "reason": "public local check passed",
                "tokens_used": tokens,
                "candidate_id": f"candidate-{call_id}",
            }
            self.l3.submit_implementation(
                work["work_item_id"], implementation,
                change_kind="feedback", change_ref=l2_validator_ref,
                feedback_ref=l2_validator_ref,
            )
            graph = self.queue.graphs.load(spec.task_id)
            node = next(item for item in graph.nodes if item.node_id == node_id)
            evidence = NodeEvidence(
                spec.task_id, node_id, graph.revision,
                tuple((port.name, candidate_ref) for port in node.outputs),
                tuple((check_id, check_refs[check_id]) for check_id in self._required_checks(node)),
            )
            self.queue.complete(queue_work_id, result_ref=candidate_ref, evidence=evidence)
            self._event(spec.task_id, "NODE_VERIFIED_BY_L3", {
                "node_id": node_id, "candidate_ref": candidate_ref,
                "local_check_ref": primary_check_ref,
                "passed": local_result.get("passed"),
                "total": local_result.get("total"),
            }, node_id=node_id)
            return "DONE"
        implementation = {
            "writes": tuple(node.scope.writes),
            "patch_refs": (candidate_ref,),
            "artifact_refs": (),
            "local_checks": check_refs,
            "local_passed": False,
            "failure_class": "behavior",
            "failure_evidence_refs": (primary_check_ref,),
            "responsible_node_id": node_id,
            "reason": "public local check failed",
            "tokens_used": tokens,
            "candidate_id": f"candidate-{call_id}",
        }
        failed = self.l3.submit_implementation(
            work["work_item_id"], implementation,
            change_kind="feedback", change_ref=l2_validator_ref,
            feedback_ref=l2_validator_ref,
        )
        self._event(spec.task_id, "L3_LOCAL_FAILURE_FLOWBACK", {
            "node_id": node_id, "work_item_id": failed["work_item_id"],
            "flowback_id": failed["flowback_id"],
            "check_ref": primary_check_ref,
            "result": local_result,
        }, node_id=node_id)
        return "L3_FAILED"

    def _l2_code_plan(self, spec: TaskSpec, node_id: str, projected: Mapping[str, Any],
                      round_start: int) -> dict:
        receipt = self._l2_with_projection(
            spec, node_id, projected, round_number=round_start,
        )
        for retry in range(2):
            if self._l2_checks_pass(receipt):
                return receipt
            validator_ref = receipt["round"]["validator_refs"][0]
            self._event(spec.task_id, "L2_FEEDBACK_ROUND", {
                "node_id": node_id, "feedback_ref": validator_ref,
                "previous_round": receipt["round"]["round"],
            }, node_id=node_id)
            projected = self.l2.project(
                spec.task_id, node_id, change_kind="feedback", feedback_ref=validator_ref,
            )
            receipt = self._l2_with_projection(
                spec, node_id, projected, round_number=round_start + retry + 1,
            )
        if not self._l2_checks_pass(receipt):
            raise TaskBlocked("code node L2 plan did not pass local checks")
        return receipt

    def _process_code_leaf(self, spec: TaskSpec, node_id: str, work: dict) -> str:
        prior_rounds = self.rounds.rounds(spec.task_id, node_id)
        l2_rounds = [item for item in prior_rounds if item["role"] == "L2"]
        l3_rounds = [item for item in prior_rounds if item["role"] == "L3"]
        failure_ref = None
        if not l2_rounds:
            projected = self.l2.project(spec.task_id, node_id)
            receipt = self._l2_code_plan(spec, node_id, projected, 1)
        else:
            last = l2_rounds[-1]
            receipt = self.l2.get_by_invocation(last["invocation_id"])
            if receipt is None or not self._l2_checks_pass(receipt):
                raise TaskBlocked("code node has no passing L2 plan")
            if l3_rounds and l3_rounds[-1]["round"] > l2_rounds[-1]["round"]:
                failed_round = l3_rounds[-1]
                failed_works = [item for item in self.l3.works(spec.task_id, node_id) if item["status"] == "FAILED"]
                if failed_works and failed_works[-1].get("flowback_id"):
                    flow = self.l3.get_flowback(failed_works[-1]["flowback_id"])
                    failure_ref = flow["evidence_refs"][0]
                else:
                    failure_ref = failed_round["validator_refs"][0]
                projected = self.l2.project(
                    spec.task_id, node_id,
                    change_kind="independent_failure", feedback_ref=failure_ref,
                )
                receipt = self._l2_code_plan(
                    spec, node_id, projected, len(l2_rounds) + 1,
                )
        outcome = self._run_l3(
            spec, node_id, receipt, work["work_item_id"], attempt_no=1,
            public_failure_ref=failure_ref,
        )
        if outcome == "DONE":
            return "DONE"
        failed_works = [item for item in self.l3.works(spec.task_id, node_id) if item["status"] == "FAILED"]
        if not failed_works or not failed_works[-1].get("flowback_id"):
            raise TaskBlocked("L3 failure did not record a flowback")
        flow = self.l3.get_flowback(failed_works[-1]["flowback_id"])
        if not flow or not flow.get("evidence_refs"):
            raise TaskBlocked("L3 failure flowback has no evidence reference")
        failure_ref = flow["evidence_refs"][0]
        projected = self.l2.project(
            spec.task_id, node_id,
            change_kind="independent_failure", feedback_ref=failure_ref,
        )
        revised = self._l2_code_plan(spec, node_id, projected, len(l2_rounds) + 2)
        second = self._run_l3(
            spec, node_id, revised, work["work_item_id"], attempt_no=2,
            public_failure_ref=failure_ref,
        )
        if second == "DONE":
            return "DONE"
        self.queue.fail(work["work_item_id"], error="L3 public local check failed twice", retryable=False)
        raise TaskBlocked("code node failed L3 public local checks after one feedback revision")

    def _complete_ready_composites(self, spec: TaskSpec) -> bool:
        graph = self.queue.graphs.load(spec.task_id)
        changed = False
        # Process lowest composites first by checking all children verified.
        composites = [node for node in graph.nodes if graph.children_of(node.node_id)]
        composites.sort(key=lambda node: len(graph.children_of(node.node_id)))
        for node in composites:
            graph = self.queue.graphs.load(spec.task_id)
            if node.node_id == graph.root_id or graph.evidence_for(node.node_id) is not None:
                continue
            children = [graph.evidence_for(child_id) for child_id in graph.children_of(node.node_id)]
            if not children or any(item is None for item in children):
                continue
            info = self.queue.get_node(spec.task_id, node.node_id)
            if info is None or info["status"] != "READY":
                continue
            work = self.queue.claim(worker="rd09-composer", task_id=spec.task_id, node_id=node.node_id)
            child_summaries = []
            for child_id in graph.children_of(node.node_id):
                evidence = graph.evidence_for(child_id)
                child_summaries.append({
                    "node_id": child_id,
                    "outputs": {
                        port: {"ref": ref, "value": self._read_ref_content(ref)}
                        for port, ref in evidence.outputs
                    },
                })
            summary = {
                "kind": "rd09-composite-summary",
                "task_id": spec.task_id,
                "node_id": node.node_id,
                "graph_revision": graph.revision,
                "children": child_summaries,
                **BOUNDARY,
            }
            summary_ref = self.store.artifact(summary)
            checks = self._required_checks(node)
            check_ref = self.store.artifact({
                "kind": "rd09-composite-check",
                "task_id": spec.task_id,
                "node_id": node.node_id,
                "children": list(graph.children_of(node.node_id)),
                "passed": True,
                "summary_ref": summary_ref,
                **BOUNDARY,
            })
            evidence = NodeEvidence(
                spec.task_id, node.node_id, graph.revision,
                tuple((port.name, summary_ref) for port in node.outputs),
                tuple((check_id, check_ref) for check_id in checks),
            )
            self.queue.complete(work["work_item_id"], result_ref=summary_ref, evidence=evidence)
            self._event(spec.task_id, "COMPOSITE_VERIFIED", {
                "node_id": node.node_id, "summary_ref": summary_ref,
                "children": list(graph.children_of(node.node_id)),
            }, node_id=node.node_id)
            changed = True
            break
        return changed

    def _resolve_pending_l0(self, spec: TaskSpec) -> bool:
        pending = self.l0.pending_requests(spec.task_id)
        if not pending:
            return False
        resolved = False
        for request in pending:
            if not spec.l0_project_fact or spec.l0_artifact_value is None:
                continue
            artifact_ref = self.store.artifact({
                "kind": "rd09-project-artifact",
                "task_id": spec.task_id,
                "fact": spec.l0_project_fact,
                "value": copy.deepcopy(dict(spec.l0_artifact_value)),
                **BOUNDARY,
            })
            lookup_invocation = f"{spec.task_id}:L0:lookup:{request['request_id']}"
            self.l0.record_project_artifact_lookup(
                request["request_id"], invocation_id=lookup_invocation,
                outcome="found", source_refs=("repo:git:commit-meta",),
                artifact_refs=(artifact_ref,),
                payload={"project": "data_factory", "fact": spec.l0_project_fact},
            )
            facts = {spec.l0_project_fact: spec.l0_artifact_value[spec.l0_project_fact]}
            response = self.l0.respond(
                request["request_id"],
                invocation_id=f"{spec.task_id}:L0:response:{request['request_id']}",
                task_id=request["task_id"], node_id=request["node_id"],
                work_item_id=request["work_item_id"],
                graph_revision=request["graph_revision"],
                facts=facts, source_refs=("repo:git:commit-meta",),
            )
            self._event(spec.task_id, "L0_RESPONSE_WOKE_NODE", {
                "request_id": request["request_id"],
                "node_id": request["node_id"],
                "response_id": response["response_id"],
                "facts": facts,
            }, node_id=request["node_id"])
            resolved = True
        return resolved

    def _artifacts(self, graph) -> list[dict]:
        result = []
        for node in graph.nodes:
            evidence = graph.evidence_for(node.node_id)
            if evidence is None:
                continue
            for port, ref in evidence.outputs:
                result.append({
                    "node_id": node.node_id,
                    "port": port,
                    "artifact_ref": ref,
                    "port_version": graph.node_version(node.node_id),
                    "graph_revision": graph.revision,
                })
        return result

    def _finalize_root_and_compose(self, spec: TaskSpec) -> tuple[str, dict | None, dict]:
        graph = self.queue.graphs.load(spec.task_id)
        code_id = self._code_node_id(graph)
        if code_id is None:
            raise TaskBlocked("no code node for final oracle")
        code_evidence = graph.evidence_for(code_id)
        if code_evidence is None:
            raise TaskBlocked("code node has no verified output")
        code_ref = dict(code_evidence.outputs)["code"]
        code_artifact = self.store.read(code_ref)
        oracle = spec.oracle(code_artifact["content"], spec.oracle_context)
        oracle_ref = self.store.artifact({
            "kind": "rd09-independent-hidden-oracle",
            "task_id": spec.task_id,
            "oracle": oracle,
            "code_ref": code_ref,
            **BOUNDARY,
        })
        root_info = self.queue.get_node(spec.task_id, graph.root_id)
        if root_info is None or root_info["status"] != "READY":
            raise TaskBlocked("root is not READY after all children verified")
        root_work = self.queue.claim(worker="rd09-root", task_id=spec.task_id, node_id=graph.root_id)
        root = next(node for node in graph.nodes if node.node_id == graph.root_id)
        if oracle["status"] == "PASS":
            checks = self._required_checks(root)
            evidence = NodeEvidence(
                spec.task_id, graph.root_id, graph.revision, (),
                tuple((check_id, oracle_ref) for check_id in checks),
            )
            self.queue.complete(root_work["work_item_id"], result_ref=oracle_ref, evidence=evidence)
            final_state = "PASS"
        else:
            self.queue.fail(
                root_work["work_item_id"],
                error=f"independent hidden oracle failed: {oracle.get('passed', 0)}/{oracle.get('total', 0)}",
                retryable=False,
            )
            final_state = "FAIL"
        graph = self.queue.graphs.load(spec.task_id)
        artifacts = self._artifacts(graph)
        order = None
        try:
            order = self.l3.create_composition_order(
                task_id=spec.task_id,
                invocation_id=f"{spec.task_id}:composition:r{graph.revision}",
                artifacts=artifacts,
                graph_revision=graph.revision,
                original_obligations=(spec.root_requirement,),
                global_verification={
                    "passed": oracle["status"] == "PASS",
                    "check_refs": (oracle_ref,),
                    "responsible_node_id": graph.root_id,
                },
            )
            self._event(spec.task_id, "COMPOSITION_RECORDED", {
                "order_id": order["order_id"], "status": order["status"],
                "oracle_status": oracle["status"],
            })
        except (CompositionConflict, L3CompositionError) as error:
            self._event(spec.task_id, "COMPOSITION_REJECTED", {
                "error": str(error), "oracle_status": oracle["status"],
            })
            if isinstance(error, CompositionConflict):
                order = {
                    "status": "FAIL",
                    "conflict_type": error.conflict_type,
                    "responsible_node_id": error.responsible_node_id,
                    "error": str(error),
                    **BOUNDARY,
                }
            else:
                order = {"status": "FAIL", "error": str(error), **BOUNDARY}
            final_state = "FAIL"
        return final_state, order, {"oracle": oracle, "oracle_ref": oracle_ref, "code_ref": code_ref}

    def _visibility_audit(self, spec: TaskSpec) -> dict:
        """Audit every teacher-visible artifact for hidden masked/diff material."""
        tokens = [token for token in spec.hidden_tokens if token.strip()]
        if not tokens:
            return {
                "status": "PASS", "checked_tokens": 0, "checked_payloads": 0,
                "matches": [], **BOUNDARY,
            }
        with closing(self.store.connect()) as db:
            request_rows = db.execute(
                "SELECT request_ref, call_id, role FROM rd09_school_calls "
                "WHERE run_id=? AND task_id=? AND request_ref IS NOT NULL",
                (self.run_id, spec.task_id),
            ).fetchall()
            projection_rows = db.execute(
                "SELECT ref, payload FROM l2_reason_artifacts "
                "WHERE run_id=? AND kind='projection' AND json_extract(payload, '$.input.target.task_id')=?",
                (self.run_id, spec.task_id),
            ).fetchall()
        payloads: list[tuple[str, str]] = []
        for request_ref, call_id, role in request_rows:
            payloads.append((f"teacher-request:{call_id}:{role}", canonical(self.store.read(request_ref))))
        for ref, payload in projection_rows:
            payloads.append((f"l2-projection:{ref}", payload))
        matches = []
        for label, text in payloads:
            for token in tokens:
                if token and token in text:
                    matches.append({"payload": label, "token_digest": digest(token)})
        return {
            "status": "FAIL" if matches else "PASS",
            "checked_tokens": len(tokens),
            "checked_payloads": len(payloads),
            "matches": matches,
            **BOUNDARY,
        }

    def _query_task_metrics(self, spec: TaskSpec) -> dict:
        graph = self.queue.graphs.load(spec.task_id)
        if graph is None:
            return {}
        with closing(self.store.connect()) as db:
            l1_events = db.execute(
                "SELECT payload FROM l1_decomp_events WHERE run_id=? AND task_id=? ORDER BY rowid",
                (self.run_id, spec.task_id),
            ).fetchall()
            l0_requests = db.execute(
                "SELECT request_id, node_id, work_item_id, gap_key, status FROM l0_rec_requests "
                "WHERE run_id=? AND task_id=? ORDER BY rowid",
                (self.run_id, spec.task_id),
            ).fetchall()
            l0_responses = db.execute(
                "SELECT response_id, request_id, node_id, facts FROM l0_rec_responses "
                "WHERE run_id=? AND task_id=? ORDER BY rowid",
                (self.run_id, spec.task_id),
            ).fetchall()
            l3_works = db.execute(
                "SELECT work_item_id, node_id, status, local_verification, flowback_id, "
                "round_work_item_id FROM l3_comp_work WHERE run_id=? AND task_id=? ORDER BY rowid",
                (self.run_id, spec.task_id),
            ).fetchall()
            l3_flows = db.execute(
                "SELECT flowback_id, node_id, failure_class, target_role, status, order_id "
                "FROM l3_comp_flows WHERE run_id=? AND task_id=? ORDER BY rowid",
                (self.run_id, spec.task_id),
            ).fetchall()
            l3_orders = db.execute(
                "SELECT order_id, status, root_closed, root_business_pass, payload, result "
                "FROM l3_comp_orders WHERE run_id=? AND task_id=? ORDER BY rowid",
                (self.run_id, spec.task_id),
            ).fetchall()
            call_rows = db.execute(
                "SELECT role, COUNT(*), COALESCE(SUM(total_tokens),0) FROM rd09_school_calls "
                "WHERE run_id=? AND task_id=? GROUP BY role ORDER BY role",
                (self.run_id, spec.task_id),
            ).fetchall()
        rounds = self.rounds.rounds(spec.task_id)
        by_node: dict[str, dict] = {}
        for item in rounds:
            entry = by_node.setdefault(item["node_id"], {
                "L1": 0, "L2": 0, "L3": 0, "L2_feedback_refs": [],
                "L1_feedback_refs": [], "roles": [],
            })
            entry[item["role"]] = entry.get(item["role"], 0) + 1
            entry["roles"].append(item["role"])
            if item["role"] == "L2" and item["feedback_ref"]:
                entry["L2_feedback_refs"].append(item["feedback_ref"])
            if item["role"] == "L1" and item["feedback_ref"]:
                entry["L1_feedback_refs"].append(item["feedback_ref"])
        # Largest depth from root.
        def depth(node_id: str) -> int:
            value = 0
            current = next(node for node in graph.nodes if node.node_id == node_id)
            while current.parent_id is not None:
                value += 1
                current = next(node for node in graph.nodes if node.node_id == current.parent_id)
            return value
        max_depth = max((depth(node.node_id) for node in graph.nodes), default=0)
        l1_revisions = []
        for (payload,) in l1_events:
            value = json.loads(payload)
            if value.get("feedback_ref"):
                l1_revisions.append({
                    "node_id": value.get("node_id"),
                    "feedback_ref": value.get("feedback_ref"),
                    "output_revision": value.get("output_revision"),
                })
        return {
            "task_id": spec.task_id,
            "kind": spec.kind,
            "title": spec.title,
            "graph_revision": graph.revision,
            "nodes": [
                {
                    "node_id": node.node_id, "parent_id": node.parent_id,
                    "atomic": node.atomicity.is_atomic,
                    "outputs": [port.name for port in node.outputs],
                    "status": graph.status(node.node_id),
                }
                for node in graph.nodes
            ],
            "node_count": len(graph.nodes),
            "leaf_count": len([node for node in graph.nodes if not graph.children_of(node.node_id)]),
            "max_depth": max_depth,
            "has_second_level_recursion": max_depth >= 2,
            "rounds_by_node": by_node,
            "l2_multi_round_nodes": [
                {"node_id": node_id, "rounds": data["L2"],
                 "feedback_refs": data["L2_feedback_refs"]}
                for node_id, data in by_node.items()
                if data["L2"] >= 2 and data["L2_feedback_refs"]
            ],
            "l1_revisions": l1_revisions,
            "l0_requests": [
                {"request_id": row[0], "node_id": row[1], "work_item_id": row[2],
                 "gap_key": row[3], "status": row[4]}
                for row in l0_requests
            ],
            "l0_responses": [
                {"response_id": row[0], "request_id": row[1], "node_id": row[2],
                 "facts": json.loads(row[3])}
                for row in l0_responses
            ],
            "l3_works": [
                {"work_item_id": row[0], "node_id": row[1], "status": row[2],
                 "local_verification": row[3], "flowback_id": row[4],
                 "round_work_item_id": row[5]}
                for row in l3_works
            ],
            "l3_flowbacks": [
                {"flowback_id": row[0], "node_id": row[1], "failure_class": row[2],
                 "target_role": row[3], "status": row[4], "order_id": row[5]}
                for row in l3_flows
            ],
            "composition_orders": [
                {"order_id": row[0], "status": row[1], "root_closed": bool(row[2]),
                 "root_business_pass": bool(row[3]),
                 "payload": json.loads(row[4]), "result": json.loads(row[5])}
                for row in l3_orders
            ],
            "school_calls": [
                {"role": row[0], "attempts": int(row[1]), "tokens": int(row[2])}
                for row in call_rows
            ],
            "visibility_audit": self._visibility_audit(spec),
        }

    def run_task(self, spec: TaskSpec) -> dict:
        self.specs[spec.task_id] = spec
        summary = {
            "task_id": spec.task_id, "kind": spec.kind, "title": spec.title,
            "final_state": "RUNNING", "error": None, **BOUNDARY,
        }
        try:
            self._ensure_decomposition(spec)
            # Main loop: nodes, L0 wait, composites, root.
            for _iteration in range(80):
                graph = self.queue.graphs.load(spec.task_id)
                # Prefer an unprocessed identity leaf first so a real gap is raised.
                leaves = self._leaf_nodes(graph)
                ordered = sorted(
                    leaves,
                    key=lambda node: 0 if self._identity_node_id(graph) == node.node_id else 1,
                )
                progressed = False
                for node in ordered:
                    if graph.evidence_for(node.node_id) is not None:
                        continue
                    info = self.queue.get_node(spec.task_id, node.node_id)
                    if info is None or info["status"] != "READY":
                        continue
                    # Do not claim a code node until all its dependencies are ready.
                    work = self._claim_leaf(spec, node.node_id)
                    if work is None:
                        continue
                    progressed = True
                    if any(port.name == "code" for port in node.outputs):
                        outcome = self._process_code_leaf(spec, node.node_id, work)
                    else:
                        outcome = self._process_l2_leaf(spec, node.node_id, work)
                    self._event(spec.task_id, "LEAF_PROCESSED", {
                        "node_id": node.node_id, "worker_id": work["work_item_id"],
                        "outcome": outcome,
                    }, node_id=node.node_id)
                    break
                if progressed:
                    continue
                if self._complete_ready_composites(spec):
                    continue
                graph = self.queue.graphs.load(spec.task_id)
                # Root closes only after all children are verified.
                root = next(node for node in graph.nodes if node.node_id == graph.root_id)
                root_children = graph.children_of(root.node_id)
                if root_children and all(graph.evidence_for(child) is not None for child in root_children):
                    root_info = self.queue.get_node(spec.task_id, graph.root_id)
                    if root_info and root_info["status"] == "READY":
                        final_state, order, extra = self._finalize_root_and_compose(spec)
                        summary["final_state"] = final_state
                        summary["composition"] = order
                        summary["oracle"] = extra["oracle"]
                        summary["oracle_ref"] = extra["oracle_ref"]
                        summary["code_ref"] = extra["code_ref"]
                        break
                # If a real L0 gap is pending, resolve it only after other ready nodes
                # and ready composites have had a chance to complete.
                if self._resolve_pending_l0(spec):
                    continue
                break
            else:
                raise TaskBlocked("task did not reach a terminal state within the bound")
            if summary["final_state"] == "RUNNING":
                graph = self.queue.graphs.load(spec.task_id)
                pending = self.l0.pending_requests(spec.task_id)
                if pending:
                    summary["final_state"] = "WAITING_L0"
                    summary["error"] = "pending L0 request was not resolved"
                else:
                    summary["final_state"] = "UNKNOWN"
                    summary["error"] = "root did not close"
            metrics = self._query_task_metrics(spec)
            summary.update(metrics)
            self._event(spec.task_id, "TASK_TERMINAL", {
                "final_state": summary["final_state"], "error": summary.get("error"),
            })
        except SchoolBudgetExhausted as error:
            summary.update(final_state="NOT_RUN_BUDGET", error=str(error))
            self._event(spec.task_id, "TASK_TERMINAL", {"final_state": "NOT_RUN_BUDGET", "error": str(error)})
        except SchoolNetworkBlocked as error:
            summary.update(final_state="BLOCKED_INFRASTRUCTURE", error=str(error))
            self._event(spec.task_id, "TASK_TERMINAL", {
                "final_state": "BLOCKED_INFRASTRUCTURE", "error": str(error),
            })
        except (Rd09Error, SchoolCallError, L0RecoveryError, L2Rejected,
                L3CompositionError, ValueError, KeyError) as error:
            summary.update(final_state="FAILED", error=f"{type(error).__name__}: {error}")
            self._event(spec.task_id, "TASK_TERMINAL", {
                "final_state": "FAILED", "error": summary["error"],
            })
        summary["training_eligible"] = False
        summary["production_enabled"] = False
        return summary

    def run_all(self, specs: list[TaskSpec]) -> dict:
        results = []
        infrastructure_blocked = False
        for index, spec in enumerate(specs):
            if infrastructure_blocked:
                results.append({
                    "task_id": spec.task_id, "kind": spec.kind, "title": spec.title,
                    "final_state": "BLOCKED_INFRASTRUCTURE",
                    "error": "school endpoint unreachable; remaining tasks not started",
                    **BOUNDARY,
                })
                continue
            allocation = None
            if isinstance(self.teacher, SchoolNodeClient):
                usage = self.teacher.usage()
                remaining = usage["remaining"]
                pending = specs[index:]
                # A standard path costs six calls. The identity path additionally
                # needs an L2 gap and another L2 call after the local L0 response.
                # Split scarce budgets evenly before reserving those extra calls.
                identity_allowance = 2 if remaining >= 6 * len(pending) + 2 * sum(
                    item.has_identity for item in pending
                ) else 0
                shared = remaining - identity_allowance * sum(item.has_identity for item in pending)
                share, remainder = divmod(shared, len(pending))
                allocation = share + int(remainder > 0) + identity_allowance * spec.has_identity
                used = sum(
                    row["attempts"] for row in usage["by_role_task"] if row["task_id"] == spec.task_id
                )
                self.teacher.task_call_limits[spec.task_id] = used + allocation
            try:
                result = self.run_task(spec)
            finally:
                if allocation is not None:
                    self.teacher.task_call_limits.pop(spec.task_id)
            if allocation is not None:
                result["school_call_allocation"] = allocation
            results.append(result)
            if result["final_state"] == "BLOCKED_INFRASTRUCTURE":
                infrastructure_blocked = True
        return {
            "run_id": self.run_id,
            "store_root": str(self.store.root),
            "teacher_mode": self.teacher.mode,
            "model": self.teacher.model,
            "expected_model": self.teacher.expected_model,
            "school_usage": self.teacher.usage(),
            "tasks": results,
            **BOUNDARY,
        }


# ---------------------------------------------------------------------------
# Public entry point and CLI
# ---------------------------------------------------------------------------

def run_trial(
    *,
    store_root: Path | str = DEFAULT_STORE_ROOT,
    run_id: str = DEFAULT_RUN_ID,
    config_path: Path | str = DEFAULT_CONFIG_PATH,
    environ: Mapping[str, str] | None = None,
    expected_model: str = EXPECTED_SCHOOL_MODEL,
    max_school_calls: int = MAX_SCHOOL_CALLS,
    timeout_seconds: float | None = None,
    max_output_tokens: int = 8192,
    min_interval_seconds: float = 6.8,
    transport: httpx.BaseTransport | None = None,
    verbose: bool = False,
    preflight_only: bool = False,
    production: bool = False,
    include_git: bool = True,
) -> dict:
    if production:
        from .recursive_production import reject_legacy_production
        reject_legacy_production(Store(store_root), "rd09_trial")
    config = _default_config(config_path)
    timeout = float(
        timeout_seconds if timeout_seconds is not None
        else config.get("timeout_seconds", 360.0)
    )
    store = Store(store_root)
    teacher = SchoolNodeClient(
        store, run_id=run_id, environ=environ, expected_model=expected_model,
        max_calls=max_school_calls, timeout_seconds=timeout,
        max_output_tokens=max_output_tokens, min_interval_seconds=min_interval_seconds,
        transport=transport, config_path=config_path, verbose=verbose,
    )
    preflight = teacher.preflight()
    if preflight_only:
        return {
            "run_id": run_id, "store_root": str(store.root),
            "preflight": preflight, **BOUNDARY,
        }
    if preflight["status"] != "READY":
        raise SchoolConfigurationError(
            "preflight blocked: " + "; ".join(preflight["reasons"]),
            detail=preflight,
        )
    specs = build_task_specs(include_git=include_git)
    runner = TrialRunner(store, run_id=run_id, teacher=teacher)
    summary = runner.run_all(specs)
    summary["preflight"] = preflight
    summary["run_id"] = run_id
    summary["store_root"] = str(store.root)
    summary["training_eligible"] = False
    summary["production_enabled"] = False
    summary["formal_export_allowed"] = False
    return summary


def main(argv: list[str] | None = None) -> int:
    from .legacy_entries import ensure_not_production
    ensure_not_production("rd09_trial", argv)
    parser = argparse.ArgumentParser(
        description="RD-09 isolated node-level school trial (training_eligible=false)"
    )
    parser.add_argument("--store-root", type=Path, default=DEFAULT_STORE_ROOT)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--expected-school-model", default=EXPECTED_SCHOOL_MODEL)
    parser.add_argument("--max-school-calls", type=int, default=MAX_SCHOOL_CALLS)
    parser.add_argument("--timeout-seconds", type=float, default=None)
    parser.add_argument("--max-output-tokens", type=int, default=8192)
    parser.add_argument("--min-interval-seconds", type=float, default=6.8)
    parser.add_argument("--summary-out", type=Path, default=None)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--no-git-task", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    summary = run_trial(
        store_root=args.store_root, run_id=args.run_id, config_path=args.config,
        expected_model=args.expected_school_model,
        max_school_calls=args.max_school_calls,
        timeout_seconds=args.timeout_seconds,
        max_output_tokens=args.max_output_tokens,
        min_interval_seconds=args.min_interval_seconds,
        verbose=args.verbose, preflight_only=args.preflight_only,
        include_git=not args.no_git_task,
    )
    if args.summary_out is not None:
        summary_path = args.summary_out
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    compact = {
        "run_id": summary.get("run_id"),
        "status": summary.get("preflight", {}).get("status", "COMPLETED"),
        "model": summary.get("model"),
        "school_attempts": summary.get("school_usage", {}).get("attempts", 0),
        "max_calls": summary.get("school_usage", {}).get("max_calls", args.max_school_calls),
        "tasks": [
            {
                "task_id": task.get("task_id"),
                "final_state": task.get("final_state"),
                "nodes": task.get("node_count"),
                "max_depth": task.get("max_depth"),
                "error": task.get("error"),
            }
            for task in summary.get("tasks", [])
        ],
        "training_eligible": False,
        "production_enabled": False,
    }
    print(canonical(compact))
    return 0 if all(
        task.get("final_state") in ("PASS", "FAIL")
        for task in summary.get("tasks", [])
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
