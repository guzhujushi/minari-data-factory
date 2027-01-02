"""Reversible OR-alternative selection requests, policies, and credentials.

A selection is only produced from legal, current, verified alternatives.  The
credential records who decided (runtime, L2 or L1), the policy and version,
the candidate-set summary, the selected and unselected alternatives, and the
exact graph/obligation/node binding.  Credentials never rebind across graph
revisions, obligation changes, candidate-set changes or version changes.

The module is intentionally storage-light: graph-only consumers can resolve
and validate with ``read=None``, while Runtime/verification/export paths pass
their trusted reader so removed independent evidence and decision receipts are
fail-closed.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
import re

from .common.schema import canonical, digest

SELECTION_SCHEMA = "minari.or-selection/1"
SELECTION_REQUEST_SCHEMA = "minari.or-selection-request/1"
SELECTION_POLICY_VERSION = "or-selection-policy/1"
STRATEGY_UNCOVERED_STATUS = "STRATEGY_UNCOVERED"

POLICY_REGISTRY = {
    "runtime.unique_legal_candidate": {
        "tier": "runtime_unique", "owner": "runtime", "implemented": True,
        "description": "唯一合法候选由 Runtime 确定性选择",
    },
    "runtime.resource_policy": {
        "tier": "runtime_resource", "owner": "runtime", "implemented": True,
        "description": "语义等价候选在成本/延迟字段齐备时按确定性资源策略选择",
    },
    "model.quality_score_assist": {
        "tier": "model_score_assist", "owner": "score_model_assist", "implemented": False,
        "description": "工程质量差异评分模型辅助（接口与责任路由已登记，未接通，记策略未覆盖）",
    },
    "L2.local_behavior_decision": {
        "tier": "L2_local_behavior", "owner": "L2", "implemented": True,
        "description": "局部行为差异交 L2（离线注入决策接口）",
    },
    "L1.global_tradeoff_decision": {
        "tier": "L1_global_tradeoff", "owner": "L1", "implemented": True,
        "description": "全局需求/架构取舍交 L1（离线注入决策接口）",
    },
}

DECISION_OWNER = {"runtime": "runtime", "L2": "L2", "L1": "L1"}
EVIDENCE_KIND = {
    "runtime": "runtime_decision",
    "L1": "L1_role_decision_evidence",
    "L2": "L2_role_decision_evidence",
}
DECIDED_POLICY = {
    "L1": "L1.global_tradeoff_decision",
    "L2": "L2.local_behavior_decision",
}
RUNTIME_POLICIES = frozenset({
    "runtime.unique_legal_candidate", "runtime.resource_policy",
})

BOUNDARY = {
    "training_eligible": False, "production_enabled": False, "formal_export": False,
}

SELECTION_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS recursive_or_selections (
    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, task_id TEXT NOT NULL,
    graph_revision INTEGER NOT NULL, node_id TEXT NOT NULL,
    node_version INTEGER NOT NULL, obligation_id TEXT NOT NULL,
    candidate_set_digest TEXT NOT NULL, credential_ref TEXT NOT NULL,
    recorded_at REAL NOT NULL
);
"""

# Closed credential object.  Adding any second active-selection field or
# dropping a binding field is rejected rather than silently ignored.
SELECTION_CREDENTIAL_FIELDS = frozenset({
    "schema", "kind", "run_id", "task_id", "graph_revision", "node_id",
    "node_version", "obligation_id", "obligation_digest",
    "candidate_set_digest", "candidates", "selected_node_id",
    "selected_node_version", "unselected_node_ids", "decided_by",
    "decision_owner", "decision_evidence_kind", "policy", "policy_version",
    "basis", "basis_digest", "role_supervision_row", "training_supervision",
    "training_eligible", "production_enabled", "formal_export",
})
_CANDIDATE_FIELDS = frozenset({
    "task_id", "node_id", "node_version", "status", "obligation_id",
    "withdrawn", "contract_digest", "evidence_digest",
})
_DECISION_FIELDS = frozenset({
    "decided_by", "selected_node_id", "basis", "decision_ref",
})
_RESOURCE_POLICY_FIELDS = frozenset({
    "policy", "policy_version", "profiles", "approved",
    "equivalent_candidates", "policy_approval_ref", "equivalence_ref",
})
_RESOURCE_BASIS_FIELDS = frozenset({
    "rule", "equivalent_candidates", "resource_profiles",
    "policy_approval_ref", "equivalence_ref", "equivalence_refs",
})
_ROLE_BASIS_FIELDS = frozenset({"decision_basis", "decision_ref"})
_STORE_REF = re.compile(r"[a-f0-9]{64}")


class SelectionRejected(ValueError):
    """An explicit selection input is illegal, stale or bound to other state."""


class SelectionUncovered(ValueError):
    """No authorized policy can justify choosing among multiple verified alternatives."""

    status = STRATEGY_UNCOVERED_STATUS


def _node(graph, node_id):
    for node in graph.nodes:
        if node.node_id == node_id:
            return node
    raise ValueError("unknown node in graph")


def _finite_nonnegative(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _safe_digest(value, message):
    try:
        return digest(value)
    except (TypeError, ValueError, RecursionError, OverflowError) as error:
        raise SelectionRejected(message) from error


def _canonical_equal(left, right):
    try:
        return canonical(left) == canonical(right)
    except (TypeError, ValueError, RecursionError, OverflowError):
        return False


def _ensure_table(db):
    db.execute(SELECTION_TABLE_SQL.strip().rstrip(";"))


def _table_exists(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recursive_or_selections'"
    ).fetchone() is not None


def _evidence_refs_readable(evidence, read):
    """Fail closed for current Store-backed evidence references.

    NodeGraph historically allowed external fixture references (and L2 private
    ``l2:`` references) in direct unit fixtures.  Those do not look like Store
    artifact IDs; 64-hex references are Store artifacts and must stay readable
    when the caller supplies a trusted reader.
    """
    if read is None:
        return True
    for _kind, ref in (*evidence.outputs, *evidence.passed_checks):
        if not isinstance(ref, str) or not _STORE_REF.fullmatch(ref):
            continue
        try:
            read(ref)
        except (OSError, ValueError, TypeError, KeyError):
            return False
    return True


def legal_candidates(graph, obligation, *, read=None, authorize=None):
    """Return current verified alternatives bound to this graph and obligation."""
    candidates = []
    for child_id in obligation.children:
        evidence = graph.evidence_for(child_id)
        if evidence is None:
            continue
        if (getattr(evidence, "task_id", None) != graph.task_id
                or getattr(evidence, "node_id", None) != child_id):
            continue
        if not _evidence_refs_readable(evidence, read):
            continue
        child = _node(graph, child_id)
        if authorize is not None and not authorize(child, evidence):
            continue
        candidates.append({
            "task_id": graph.task_id,
            "node_id": child_id,
            "node_version": graph.node_version(child_id),
            "status": "VERIFIED",
            "obligation_id": obligation.obligation_id,
            "withdrawn": False,
            "contract_digest": digest({
                "node_id": child.node_id, "contract": child.contract,
                "scope": {"reads": list(child.scope.reads), "writes": list(child.scope.writes)},
            }),
            "evidence_digest": digest({
                "task_id": evidence.task_id, "node_id": evidence.node_id,
                "revision": evidence.revision,
                "outputs": [list(item) for item in evidence.outputs],
                "passed_checks": [list(item) for item in evidence.passed_checks],
                "choices": [list(item) for item in evidence.choices],
            }),
        })
    return sorted(candidates, key=lambda item: item["node_id"])


def _obligation_payload(obligation):
    # Alternative order is presentation, not authority: swapping the children
    # list must not alter the obligation digest or the legal conclusion.
    return {
        "obligation_id": obligation.obligation_id,
        "requirement": obligation.requirement,
        "children": sorted(obligation.children),
        "mode": obligation.mode,
        "checks": sorted(obligation.checks),
        "allocation": obligation.allocation,
    }


def selection_request(graph, node, obligation, *, run_id, read=None, authorize=None):
    candidates = legal_candidates(graph, obligation, read=read, authorize=authorize)
    return {
        "schema": SELECTION_REQUEST_SCHEMA, "kind": "or_selection_request",
        "run_id": run_id, "task_id": graph.task_id,
        "graph_revision": graph.revision, "node_id": node.node_id,
        "node_version": graph.node_version(node.node_id),
        "obligation_id": obligation.obligation_id,
        "obligation_mode": obligation.mode,
        "obligation_children": sorted(obligation.children),
        "obligation_digest": digest(_obligation_payload(obligation)),
        "policy_version": SELECTION_POLICY_VERSION,
        "candidates": candidates,
        "candidate_set_digest": digest(candidates),
        "candidate_count": len(candidates),
    }


def _credential(request, *, decided_by, policy, basis, selected_node_id=None):
    candidates = request["candidates"]
    if selected_node_id is None:
        selected_node_id = basis.get("selected_node_id")
    if len(candidates) == 1 and decided_by == "runtime" and policy == "runtime.unique_legal_candidate":
        selected = candidates[0]
    else:
        selected = next((item for item in candidates
                         if item["node_id"] == selected_node_id), None)
    if selected is None:
        raise SelectionRejected("selection policy did not name a legal candidate")
    registered = POLICY_REGISTRY.get(policy)
    if (registered is None or registered.get("implemented") is not True
            or decided_by not in DECISION_OWNER
            or registered.get("owner") != DECISION_OWNER[decided_by]):
        raise SelectionRejected("selection policy is not implemented")
    clean_basis = {key: value for key, value in basis.items() if key != "selected_node_id"}
    try:
        basis_digest = digest(clean_basis)
    except (TypeError, ValueError, RecursionError, OverflowError) as error:
        raise SelectionRejected("selection basis is not canonical JSON") from error
    unselected = sorted(child for child in request["obligation_children"]
                        if child != selected["node_id"])
    return {
        "schema": SELECTION_SCHEMA, "kind": "or_selection_credential",
        "run_id": request["run_id"], "task_id": request["task_id"],
        "graph_revision": request["graph_revision"], "node_id": request["node_id"],
        "node_version": request["node_version"],
        "obligation_id": request["obligation_id"],
        "obligation_digest": request["obligation_digest"],
        "candidate_set_digest": request["candidate_set_digest"],
        "candidates": candidates,
        "selected_node_id": selected["node_id"],
        "selected_node_version": selected["node_version"],
        "unselected_node_ids": unselected,
        "decided_by": decided_by, "decision_owner": DECISION_OWNER[decided_by],
        "decision_evidence_kind": EVIDENCE_KIND[decided_by],
        "policy": policy, "policy_version": SELECTION_POLICY_VERSION,
        "basis": clean_basis, "basis_digest": basis_digest,
        "role_supervision_row": False, "training_supervision": False,
        **BOUNDARY,
    }


def _validate_decision_evidence(read, request, decision_ref):
    if read is None:
        return
    try:
        artifact = read(decision_ref)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise SelectionRejected("or selection decision evidence is unavailable") from error
    if not isinstance(artifact, Mapping):
        raise SelectionRejected("or selection decision evidence must be an object")
    expected = {
        "run_id": request["run_id"], "task_id": request["task_id"],
        "graph_revision": request["graph_revision"],
        "node_id": request["node_id"], "node_version": request["node_version"],
        "obligation_id": request["obligation_id"],
    }
    for field, value in expected.items():
        if field in artifact and artifact[field] != value:
            raise SelectionRejected("or selection decision evidence binding mismatch")


def _decision_selection(request, decision, *, read=None):
    if not isinstance(decision, Mapping):
        raise SelectionRejected("or selection decision must be a mapping")
    if set(decision) - _DECISION_FIELDS:
        raise SelectionRejected("or selection decision has unexpected fields")
    decided_by = decision.get("decided_by")
    if decided_by not in ("L1", "L2"):
        raise SelectionRejected("or selection decision owner must be L1 or L2")
    selected = decision.get("selected_node_id")
    legal = {item["node_id"] for item in request["candidates"]}
    if not isinstance(selected, str) or selected not in legal:
        raise SelectionRejected("injected OR selection names an illegal candidate")
    basis = decision.get("basis")
    if isinstance(basis, str):
        if not basis.strip():
            raise SelectionRejected("injected OR selection basis is empty")
        basis_block = {"decision_basis": basis}
    elif isinstance(basis, Mapping) and basis:
        basis_block = {"decision_basis": dict(basis)}
    else:
        raise SelectionRejected("injected OR selection requires a nonempty basis")
    decision_ref = decision.get("decision_ref")
    if decision_ref is not None:
        if not isinstance(decision_ref, str) or not decision_ref.strip():
            raise SelectionRejected("injected OR selection decision_ref is invalid")
        _validate_decision_evidence(read, request, decision_ref)
        basis_block["decision_ref"] = decision_ref
    return _credential(
        request, decided_by=decided_by, policy=DECIDED_POLICY[decided_by],
        basis=basis_block, selected_node_id=selected,
    )


def _resource_profiles(value, candidate_ids):
    """Normalize plain profile maps and explicit approved-policy envelopes."""
    if not isinstance(value, Mapping):
        return None
    wrapper = any(
        key in value for key in (
            "policy", "policy_version", "approved", "equivalent_candidates",
            "policy_approval_ref", "equivalence_ref",
        )
    ) or (set(value) != set(candidate_ids) and "profiles" in value)
    if wrapper:
        if set(value) - _RESOURCE_POLICY_FIELDS:
            return None
        if value.get("policy") != "runtime.resource_policy":
            return None
        if value.get("policy_version") not in (None, SELECTION_POLICY_VERSION):
            return None
        if "approved" in value and value.get("approved") is not True:
            return None
        if ("equivalent_candidates" in value
                and value.get("equivalent_candidates") is not True):
            return None
        profiles = value.get("profiles")
        approvals = {
            key: value[key] for key in ("policy_approval_ref", "equivalence_ref")
            if key in value
        }
    else:
        profiles = value
        approvals = {}
    if not isinstance(profiles, Mapping) or set(profiles) != set(candidate_ids):
        return None
    normalized, equivalence_refs = {}, {}
    for node_id in sorted(candidate_ids):
        profile = profiles.get(node_id)
        if not isinstance(profile, Mapping):
            return None
        extra = set(profile) - {"cost", "latency", "equivalent", "equivalence_ref"}
        if extra:
            return None
        if "equivalent" in profile and profile.get("equivalent") is not True:
            return None
        cost, latency = profile.get("cost"), profile.get("latency")
        if not (_finite_nonnegative(cost) and _finite_nonnegative(latency)):
            return None
        normalized[node_id] = {"cost": cost, "latency": latency}
        if "equivalence_ref" in profile:
            ref = profile["equivalence_ref"]
            if not isinstance(ref, str) or not ref.strip():
                return None
            equivalence_refs[node_id] = ref
    for key, ref in approvals.items():
        if not isinstance(ref, str) or not ref.strip():
            return None
    result = {"profiles": normalized, **approvals}
    if equivalence_refs:
        result["equivalence_refs"] = equivalence_refs
    return result


def _resource_selection(request, profiles, *, read=None):
    """Deterministic resource policy requiring complete cost/latency per candidate."""
    candidate_ids = [item["node_id"] for item in request["candidates"]]
    normalized = _resource_profiles(profiles, candidate_ids)
    if normalized is None:
        return None
    for ref in (
        *(normalized.get(key) for key in ("policy_approval_ref", "equivalence_ref")
          if key in normalized),
        *normalized.get("equivalence_refs", {}).values(),
    ):
        if read is not None:
            try:
                read(ref)
            except (OSError, ValueError, TypeError, KeyError):
                return None
    profiles_by_node = normalized["profiles"]
    ranked = sorted(request["candidates"], key=lambda item: (
        profiles_by_node[item["node_id"]]["cost"],
        profiles_by_node[item["node_id"]]["latency"],
        item["node_id"],
    ))
    selected = ranked[0]
    basis = {
        "rule": "min_cost_then_latency_then_node_id",
        "equivalent_candidates": True,
        "resource_profiles": profiles_by_node,
        **({key: normalized[key] for key in ("policy_approval_ref", "equivalence_ref")
            if key in normalized}),
        **({"equivalence_refs": normalized["equivalence_refs"]}
           if "equivalence_refs" in normalized else {}),
    }
    return _credential(
        request, decided_by="runtime", policy="runtime.resource_policy",
        basis=basis, selected_node_id=selected["node_id"],
    )


def resolve_selection(graph, node, obligation, *, run_id, decision=None,
                      resource_profiles=None, policy_version=SELECTION_POLICY_VERSION,
                      read=None, authorize=None):
    """Resolve one OR obligation from legal verified candidates or report uncovered."""
    if not isinstance(obligation.mode, str) or obligation.mode != "OR":
        raise ValueError("selection request requires an OR obligation")
    if policy_version != SELECTION_POLICY_VERSION:
        raise SelectionRejected("unknown selection policy version")
    request = selection_request(
        graph, node, obligation, run_id=run_id, read=read, authorize=authorize,
    )
    candidates = request["candidates"]
    if not candidates:
        return {"status": "NO_CANDIDATE", "request": request, "credential": None}
    if len(candidates) == 1:
        credential = _credential(
            request, decided_by="runtime", policy="runtime.unique_legal_candidate",
            basis={"legal_candidate_count": 1, "rule": "unique_legal_candidate"},
            selected_node_id=candidates[0]["node_id"],
        )
        return {"status": "SELECTED", "request": request, "credential": credential}
    if decision is not None:
        credential = _decision_selection(request, decision, read=read)
        return {"status": "SELECTED", "request": request, "credential": credential}
    if resource_profiles is not None:
        credential = _resource_selection(request, resource_profiles, read=read)
        if credential is not None:
            return {"status": "SELECTED", "request": request, "credential": credential}
    return {
        "status": STRATEGY_UNCOVERED_STATUS, "request": request, "credential": None,
        "reason": ("OR selection strategy uncovered: multiple verified alternatives "
                   "require an authorized L1/L2 decision or complete resource profiles"),
        "uncovered_tiers": [
            {"tier": "model_score_assist", "policy": "model.quality_score_assist",
             "implemented": False},
        ],
    }


def _validate_resource_basis(basis, candidates, selected_id, read):
    if set(basis) - _RESOURCE_BASIS_FIELDS:
        raise ValueError("or selection resource basis fields mismatch")
    if basis.get("rule") != "min_cost_then_latency_then_node_id":
        raise ValueError("or selection resource policy rule mismatch")
    if basis.get("equivalent_candidates") is not True:
        raise ValueError("or selection resource equivalence is not established")
    raw_profiles = basis.get("resource_profiles")
    candidate_ids = [item["node_id"] for item in candidates]
    if not isinstance(raw_profiles, Mapping):
        raise ValueError("or selection resource profiles missing")
    profiles = _resource_profiles(raw_profiles, candidate_ids)
    if profiles is None:
        raise ValueError("or selection resource profiles invalid")
    ranked = sorted(candidates, key=lambda item: (
        profiles["profiles"][item["node_id"]]["cost"],
        profiles["profiles"][item["node_id"]]["latency"],
        item["node_id"],
    ))
    if selected_id != ranked[0]["node_id"]:
        raise ValueError("or selection resource choice differs from policy")
    for key in ("policy_approval_ref", "equivalence_ref"):
        if key in basis:
            ref = basis[key]
            if not isinstance(ref, str) or not ref.strip():
                raise ValueError("or selection resource approval reference invalid")
            if read is not None:
                try:
                    read(ref)
                except (OSError, ValueError, TypeError, KeyError) as error:
                    raise ValueError("or selection resource approval is unavailable") from error
    if "equivalence_refs" in basis:
        refs = basis["equivalence_refs"]
        if not isinstance(refs, Mapping) or set(refs) != set(candidate_ids):
            raise ValueError("or selection equivalence references mismatch")
        for ref in refs.values():
            if not isinstance(ref, str) or not ref.strip():
                raise ValueError("or selection equivalence reference invalid")
            if read is not None:
                try:
                    read(ref)
                except (OSError, ValueError, TypeError, KeyError) as error:
                    raise ValueError("or selection equivalence evidence is unavailable") from error


def _validate_role_basis(basis, read):
    if set(basis) - _ROLE_BASIS_FIELDS:
        raise ValueError("or selection role basis fields mismatch")
    decision_basis = basis.get("decision_basis")
    if isinstance(decision_basis, str):
        if not decision_basis.strip():
            raise ValueError("or selection role basis is empty")
    elif not isinstance(decision_basis, Mapping) or not decision_basis:
        raise ValueError("or selection role basis missing")
    if "decision_ref" in basis:
        ref = basis["decision_ref"]
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("or selection role decision_ref is invalid")
        if read is not None:
            try:
                artifact = read(ref)
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise ValueError("or selection decision evidence is unavailable") from error
            if not isinstance(artifact, Mapping):
                raise ValueError("or selection decision evidence must be an object")


def validate_selection_credential(graph, node, obligation, credential, *,
                                  run_id=None, read=None):
    """Reject stale, rebound, duplicated or inconsistent selection credentials."""
    if not isinstance(credential, Mapping):
        raise ValueError("or selection credential is stale or mismatched")
    if set(credential) != SELECTION_CREDENTIAL_FIELDS:
        raise ValueError("or selection credential fields mismatch")
    if graph.run_id is not None:
        if run_id is not None and run_id != graph.run_id:
            raise ValueError("or selection credential run_id mismatch")
        expected_run = graph.run_id
    else:
        expected_run = run_id
    if not isinstance(expected_run, str) or not expected_run.strip():
        raise ValueError("or selection credential requires a run-bound graph")
    if (credential.get("schema") != SELECTION_SCHEMA
            or credential.get("kind") != "or_selection_credential"
            or credential.get("run_id") != expected_run
            or credential.get("task_id") != graph.task_id
            or credential.get("node_id") != node.node_id
            or type(credential.get("graph_revision")) is not int
            or credential.get("graph_revision") != graph.revision
            or type(credential.get("node_version")) is not int
            or credential.get("node_version") != graph.node_version(node.node_id)
            or credential.get("obligation_id") != obligation.obligation_id
            or obligation.mode != "OR"):
        raise ValueError("or selection credential is stale or mismatched")
    if credential.get("obligation_digest") != digest(_obligation_payload(obligation)):
        raise ValueError("or selection credential obligation changed")
    candidates = legal_candidates(graph, obligation, read=read)
    if credential.get("candidate_set_digest") != digest(candidates):
        raise ValueError("or selection credential candidate set changed")
    if credential.get("candidates") != candidates:
        raise ValueError("or selection credential candidate binding changed")
    selected = credential.get("selected_node_id")
    legal_ids = [item["node_id"] for item in candidates]
    if not isinstance(selected, str) or selected not in legal_ids:
        raise ValueError("or selection credential selected candidate is unavailable")
    selected_version = next(item["node_version"] for item in candidates if item["node_id"] == selected)
    if (type(credential.get("selected_node_version")) is not int
            or credential.get("selected_node_version") != selected_version):
        raise ValueError("or selection credential selected version changed")
    expected_unselected = sorted(child for child in obligation.children if child != selected)
    if (not isinstance(credential.get("unselected_node_ids"), list)
            or credential.get("unselected_node_ids") != expected_unselected):
        raise ValueError("or selection credential unselected set mismatch")
    decided_by = credential.get("decided_by")
    policy = credential.get("policy")
    registered = POLICY_REGISTRY.get(policy)
    if (decided_by not in DECISION_OWNER
            or credential.get("decision_owner") != DECISION_OWNER[decided_by]
            or credential.get("decision_evidence_kind") != EVIDENCE_KIND[decided_by]
            or registered is None or registered.get("implemented") is not True
            or registered.get("owner") != DECISION_OWNER[decided_by]):
        raise ValueError("or selection credential decision owner mismatch")
    if decided_by == "runtime" and policy not in RUNTIME_POLICIES:
        raise ValueError("runtime selection credential policy mismatch")
    if decided_by in ("L1", "L2") and policy != DECIDED_POLICY[decided_by]:
        raise ValueError("role selection credential policy mismatch")
    if policy == "runtime.unique_legal_candidate":
        if len(candidates) != 1 or selected != candidates[0]["node_id"]:
            raise ValueError("unique-candidate credential no longer has one legal candidate")
    elif policy == "runtime.resource_policy":
        if len(candidates) < 2:
            raise ValueError("resource policy credential requires multiple legal candidates")
    elif len(candidates) < 2:
        raise ValueError("role selection credential requires multiple legal candidates")
    if credential.get("policy_version") != SELECTION_POLICY_VERSION:
        raise ValueError("or selection credential policy version mismatch")
    basis = credential.get("basis")
    if not isinstance(basis, Mapping) or not basis:
        raise ValueError("or selection credential basis missing")
    try:
        basis_digest = digest(basis)
    except (TypeError, ValueError, RecursionError, OverflowError) as error:
        raise ValueError("or selection credential basis is not canonical JSON") from error
    if credential.get("basis_digest") != basis_digest:
        raise ValueError("or selection credential basis changed")
    if policy == "runtime.unique_legal_candidate":
        if basis != {"legal_candidate_count": 1, "rule": "unique_legal_candidate"}:
            raise ValueError("or selection unique-candidate basis mismatch")
    elif policy == "runtime.resource_policy":
        _validate_resource_basis(basis, candidates, selected, read)
    else:
        _validate_role_basis(basis, read)
    if credential.get("role_supervision_row") is not False:
        raise ValueError("or selection credential cannot be a role supervision row")
    if credential.get("training_supervision") is not False:
        raise ValueError("or selection credential cannot be training supervision")
    for flag in ("training_eligible", "production_enabled", "formal_export"):
        if credential.get(flag) is not False:
            raise ValueError("or selection credential boundary violation: " + flag)
    return credential


def store_selection(store, *, run_id, graph, node, obligation, credential):
    """Persist one verified credential reference for the current binding.

    Same binding + same credential is idempotent; a different credential for
    the same binding is rejected, preserving the original history.
    """
    from contextlib import closing
    from time import time

    validate_selection_credential(
        graph, node, obligation, credential, run_id=run_id, read=store.read,
    )
    binding = (run_id, graph.task_id, graph.revision, node.node_id,
               graph.node_version(node.node_id), obligation.obligation_id,
               credential["candidate_set_digest"])

    def existing_ref(connection):
        _ensure_table(connection)
        rows = connection.execute(
            "SELECT credential_ref FROM recursive_or_selections WHERE run_id=? AND task_id=? "
            "AND graph_revision=? AND node_id=? AND node_version=? AND obligation_id=? "
            "AND candidate_set_digest=? ORDER BY id DESC",
            binding,
        ).fetchall()
        for (ref,) in rows:
            try:
                existing = store.read(ref)
            except (OSError, ValueError, TypeError) as error:
                raise SelectionRejected("stored OR selection credential is unavailable") from error
            if not _canonical_equal(existing, credential):
                raise SelectionRejected("conflicting OR selection credential for current binding")
            return ref
        return None

    # Check/bind under a short index transaction, then materialise the content
    # outside any writer lock, and finally publish the index row atomically.
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        found = existing_ref(connection)
        if found is not None:
            return found
        connection.rollback()
    ref = store.artifact(credential)
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        found = existing_ref(connection)
        if found is not None:
            return found
        connection.execute(
            "INSERT INTO recursive_or_selections(run_id,task_id,graph_revision,node_id,"
            "node_version,obligation_id,candidate_set_digest,credential_ref,recorded_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (*binding, ref, time()),
        )
    return ref

def stored_credentials(db, store, *, run_id, graph, node_id=None, strict=False):
    """Read current verified credentials for a graph revision from the Store."""
    if not _table_exists(db):
        return []
    params = [run_id, graph.task_id, graph.revision]
    sql = ("SELECT id,node_id,node_version,obligation_id,credential_ref,recorded_at "
           "FROM recursive_or_selections WHERE run_id=? AND task_id=? AND graph_revision=?")
    if node_id is not None:
        sql += " AND node_id=?"
        params.append(node_id)
    sql += " ORDER BY id DESC"
    rows = db.execute(sql, params).fetchall()
    grouped = {}
    for row in rows:
        key = (row[1], row[2], row[3])
        grouped.setdefault(key, []).append(row)
    result = []
    for key, items in grouped.items():
        node_id_value, stored_version, obligation_id = key
        node = _node(graph, node_id_value)
        if stored_version != graph.node_version(node.node_id):
            continue
        obligation = next((item for item in node.obligations
                           if item.obligation_id == obligation_id), None)
        if obligation is None or obligation.mode != "OR":
            continue
        valid = []
        latest_invalid = False
        for index, row in enumerate(items):
            try:
                credential = store.read(row[4])
                validate_selection_credential(
                    graph, node, obligation, credential, run_id=run_id, read=store.read,
                )
            except (OSError, ValueError, TypeError):
                if index == 0:
                    latest_invalid = True
                continue
            valid.append((row[4], credential))
        if latest_invalid:
            if strict:
                raise SelectionRejected("stored OR selection credential is invalid")
            continue
        if not valid:
            continue
        distinct = {}
        for ref, credential in valid:
            distinct.setdefault(digest(credential), (ref, credential))
        if len(distinct) > 1:
            raise SelectionRejected("multiple active OR selection credentials")
        ref, credential = valid[0]
        result.append((node_id_value, obligation, ref, credential))
    return result


def node_selections(db, store, *, run_id, graph, node_id):
    """Return {node_id: {obligation_id: selected_node_id}}, rejecting stale rows."""
    if not _table_exists(db):
        return {}
    node = _node(graph, node_id)
    node_version = graph.node_version(node_id)
    selections = {}
    for obligation in node.obligations:
        if obligation.mode != "OR" or not obligation.children:
            continue
        rows = db.execute(
            "SELECT credential_ref FROM recursive_or_selections WHERE run_id=? AND "
            "task_id=? AND graph_revision=? AND node_id=? AND node_version=? AND "
            "obligation_id=? ORDER BY id DESC",
            (run_id, graph.task_id, graph.revision, node_id, node_version,
             obligation.obligation_id),
        ).fetchall()
        if not rows:
            continue
        latest_ref = rows[0][0]
        try:
            credential = store.read(latest_ref)
            validate_selection_credential(
                graph, node, obligation, credential, run_id=run_id, read=store.read,
            )
        except (OSError, ValueError, TypeError) as error:
            raise ValueError("stored OR selection credential is invalid") from error
        distinct = {digest(credential): credential}
        for (other_ref,) in rows[1:]:
            try:
                other = store.read(other_ref)
                validate_selection_credential(
                    graph, node, obligation, other, run_id=run_id, read=store.read,
                )
            except (OSError, ValueError, TypeError):
                continue
            distinct.setdefault(digest(other), other)
        if len(distinct) > 1:
            raise SelectionRejected("multiple active OR selection credentials")
        selections[obligation.obligation_id] = credential["selected_node_id"]
    return {node_id: selections} if selections else {}


def graph_selections(db, store, *, run_id, graph, node_id=None, strict=False):
    """Return {node_id: {obligation_id: selected_node_id}} for current credentials."""
    selections = {}
    for item_node, obligation, _ref, credential in stored_credentials(
            db, store, run_id=run_id, graph=graph, node_id=node_id, strict=strict):
        selections.setdefault(item_node, {})[obligation.obligation_id] = (
            credential["selected_node_id"])
    return selections


def graph_selection_credentials(db, store, *, run_id, graph, node_id=None, strict=False):
    """Return {(node_id, obligation_id): credential} for current credentials."""
    return {
        (item_node, obligation.obligation_id): credential
        for item_node, obligation, _ref, credential in stored_credentials(
            db, store, run_id=run_id, graph=graph, node_id=node_id, strict=strict)
    }


def decision_evidence(db, read, *, run_id, task_id):
    """List stored selection credentials with explicit decision-owner attribution."""
    if not _table_exists(db):
        return []
    rows = db.execute(
        "SELECT credential_ref FROM recursive_or_selections WHERE run_id=? AND task_id=? "
        "ORDER BY id", (run_id, task_id),
    ).fetchall()
    entries = []
    seen = set()
    for (ref,) in rows:
        if ref in seen:
            continue
        seen.add(ref)
        try:
            credential = read(ref)
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(credential, Mapping) or credential.get("kind") != "or_selection_credential":
            continue
        entries.append({
            "credential_ref": ref,
            "credential_digest": digest(credential),
            "task_id": credential.get("task_id"),
            "node_id": credential.get("node_id"),
            "obligation_id": credential.get("obligation_id"),
            "graph_revision": credential.get("graph_revision"),
            "node_version": credential.get("node_version"),
            "candidate_set_digest": credential.get("candidate_set_digest"),
            "selected_node_id": credential.get("selected_node_id"),
            "unselected_node_ids": list(credential.get("unselected_node_ids") or []),
            "decided_by": credential.get("decided_by"),
            "decision_owner": credential.get("decision_owner"),
            "decision_evidence_kind": credential.get("decision_evidence_kind"),
            "policy": credential.get("policy"),
            "policy_version": credential.get("policy_version"),
            "basis": credential.get("basis"),
            "basis_digest": credential.get("basis_digest"),
            "role_supervision_row": False,
            "training_supervision": False,
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        })
    return entries
