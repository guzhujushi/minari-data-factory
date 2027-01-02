"""Independent evidence checks for a revision-scoped recursive root receipt."""

from dataclasses import asdict

from .common.schema import digest
from .node_graph import atomicity_credential_errors, validate_atomicity_assessment
from .or_selection import validate_selection_credential


def verify_root(graph, original, evidence, *, read, atomicity_credential=None,
                selections=None):
    """Verify coverage and the actual dependency and evidence closure."""
    root = graph.root_id
    if evidence.node_id != root or evidence.revision != graph.revision:
        raise ValueError("root evidence is not bound to the current graph")
    if original.task_id != graph.task_id:
        raise ValueError("original graph belongs to a different task")
    root_node = next((node for node in graph.nodes if node.node_id == root), None)
    if root_node is None:
        raise ValueError("current graph lacks the original root node")
    if atomicity_credential is not None:
        errors = atomicity_credential_errors(
            atomicity_credential, run_id=graph.run_id, task_id=graph.task_id,
            node=root_node, node_version=graph.node_version(root),
            graph_revision=graph.revision,
            require_assessment=not root_node.atomicity.is_atomic,
        )
        if errors:
            raise ValueError("atomicity credential is stale or mismatched")
        if not root_node.atomicity.is_atomic:
            validate_atomicity_assessment(
                read, atomicity_credential, run_id=graph.run_id, task_id=graph.task_id,
                node_id=root, node_version=graph.node_version(root),
                graph_revision=graph.revision,
            )
    checked = graph.with_evidence(evidence, atomicity_credential=atomicity_credential)
    nodes = {node.node_id: node for node in graph.nodes}
    initial = next((node for node in original.nodes if node.node_id == root), None)
    if initial is None:
        raise ValueError("original graph lacks the root node")
    if not set(initial.constraints) <= set(nodes[root].constraints):
        raise ValueError("current root contract dropped an original constraint")
    duties = {duty.obligation_id: duty for duty in nodes[root].obligations}
    original_status = {}
    for duty in initial.obligations:
        current = duties.get(duty.obligation_id)
        reasons = []
        if current is None:
            reasons.append("original obligation ID is absent")
        else:
            if (current.requirement, current.mode) != (duty.requirement, duty.mode):
                reasons.append("original requirement or AND/OR mode changed")
            if not set(duty.checks) <= set(current.checks):
                reasons.append("original obligation check is missing")
        original_status[duty.obligation_id] = {
            "obligation_id": duty.obligation_id, "requirement": duty.requirement,
            "mode": duty.mode, "checks": sorted(duty.checks),
            "current_requirement": current.requirement if current is not None else None,
            "current_mode": current.mode if current is not None else None,
            "contributing_children": list(current.children) if current is not None else [],
            "status": "FAIL" if reasons else "UNKNOWN",
            "reason": reasons[0] if reasons else "not yet aggregated",
        }

    if selections is not None and not isinstance(selections, dict):
        raise ValueError("OR selection credentials must be a mapping")
    selection_credentials = selections or {}
    closure = {}
    pending = [root]
    while pending:
        node_id = pending.pop()
        if node_id in closure:
            continue
        node = nodes[node_id]
        proof = checked.evidence_for(node_id)
        bindings = checked.dependency_outputs(node_id)
        if (proof is None or bindings is None
                or dict(proof.outputs).keys() != {port.name for port in node.outputs}
                or not set(node.verification_conditions) <= dict(proof.passed_checks).keys()
                or not all(checked.obligation_closed(node_id, duty.obligation_id)
                           for duty in node.obligations)):
            raise ValueError("root contribution evidence is incomplete")
        refs = [*bindings.values(), *(ref for _, ref in (*proof.outputs, *proof.passed_checks))]
        for ref in refs:
            read(ref)
        closure[node_id] = {
            "node_version": checked.node_version(node_id), "evidence": asdict(proof),
            "dependencies": bindings,
        }
        choices = dict(proof.choices)
        for duty in node.obligations:
            if duty.mode == "OR":
                verified = [child for child in duty.children
                            if checked.evidence_for(child) is not None]
                if not verified:
                    raise ValueError("root verification has no verified OR contribution")
                selected = choices.get(duty.obligation_id)
                if selected not in verified:
                    raise ValueError("root verification OR choice is not a verified contribution")
                credential = selection_credentials.get((node_id, duty.obligation_id))
                if credential is None:
                    raise ValueError("root verification OR selection credential is missing")
                validate_selection_credential(
                    checked, node, duty, credential, run_id=graph.run_id, read=read,
                )
                if credential.get("selected_node_id") != selected:
                    raise ValueError("root verification OR selection credential differs from choice")
                closure[node_id].setdefault("or_selections", {})[duty.obligation_id] = {
                    "selected_node_id": selected,
                    "unselected_node_ids": list(credential.get("unselected_node_ids") or []),
                    "decided_by": credential.get("decided_by"),
                    "policy": credential.get("policy"),
                    "policy_version": credential.get("policy_version"),
                    "credential_digest": digest(credential),
                }
                pending.append(selected)
            else:
                pending.extend(duty.children)
        pending.extend(edge.producer_id for edge in node.dependencies)
    for duty in initial.obligations:
        record = original_status[duty.obligation_id]
        if record["status"] == "FAIL":
            continue
        current = duties[duty.obligation_id]
        verified_children = [child for child in current.children
                             if checked.evidence_for(child) is not None]
        closed = checked.obligation_closed(root, duty.obligation_id)
        if current.mode == "OR":
            selected = dict(evidence.choices).get(duty.obligation_id)
            credential = selection_credentials.get((root, duty.obligation_id))
            if selected in verified_children and closed and credential is not None:
                record["status"] = "PASS"
                record["selected_child"] = selected
                record["contributing_nodes"] = [selected]
                record["selection"] = {
                    "decided_by": credential.get("decided_by"),
                    "decision_owner": credential.get("decision_owner"),
                    "decision_evidence_kind": credential.get("decision_evidence_kind"),
                    "policy": credential.get("policy"),
                    "policy_version": credential.get("policy_version"),
                    "credential_digest": digest(credential),
                    "unselected_node_ids": list(credential.get("unselected_node_ids") or []),
                }
            elif len(verified_children) > 1:
                record["status"] = "FAIL"
                record["reason"] = "multiple verified OR alternatives without one accepted selection"
            else:
                record["status"] = "UNKNOWN"
                record["reason"] = "OR obligation lacks one accepted verified contribution"
        else:
            if not current.children:
                if closed:
                    record["status"] = "PASS"
                    record["reason"] = "local obligation checks independently verified"
                else:
                    record["status"] = "UNKNOWN"
                    record["reason"] = "local obligation checks are incomplete"
            elif all(
                child in verified_children and checked.evidence_for(child) is not None
                for child in current.children
            ) and closed:
                record["status"] = "PASS"
                record["reason"] = "all AND children independently verified"
            else:
                record["status"] = "UNKNOWN"
                record["reason"] = "AND obligation has an unverified or missing child"
        if current.mode != "OR":
            record["contributing_nodes"] = sorted({
                child for child in record["contributing_children"]
                if checked.evidence_for(child) is not None
            })
    statuses = {item["status"] for item in original_status.values()}
    aggregate_status = "FAIL" if "FAIL" in statuses else (
        "VERIFIED" if statuses <= {"PASS"} else "UNKNOWN"
    )
    return {
        "kind": "root_verification", "status": aggregate_status, "task_id": graph.task_id,
        "graph_revision": graph.revision, "node_id": root,
        "graph_digest": digest([asdict(node) for node in graph.nodes]),
        "original_obligations": sorted(duty.obligation_id for duty in initial.obligations),
        "root_obligations": [original_status[key] for key in sorted(original_status)],
        "closure": closure,
    }
