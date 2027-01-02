"""Primitive evidence and governance handoff for recursive role calls."""

from difflib import unified_diff

from .common.schema import digest, parse
from .layered_harness import L3PatchSnapshot, _patched_l3_text
from .l2_behavior_plan import normalize_plan_proposal, record_verified_local_implementation
from .primitive_ingest import HumanReviewer, primitive_status, promote
from .supervisor_review import review_candidate
from .teacher_suggestions import stage_suggestion

BOUNDARY = {"training_eligible": False, "formal_export": False}
PRIMITIVE_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"enum": ["PASS", "FAIL", "UNKNOWN"]},
        "summary": {"type": "string", "pattern": r"\S"},
        "findings": {"type": "array", "items": {"type": "string", "pattern": r"\S"}},
        "requires_human_signoff": {"const": True},
    },
    "required": ["status", "summary", "requires_human_signoff"],
    "additionalProperties": False,
}
PRIMITIVE_REVIEW_PROMPT = (
    "You are the advisory Primitive review reviewer. Review only the supplied "
    "candidate and public evidence. Return status PASS, FAIL or UNKNOWN with a "
    "concise summary and findings. Your decision is advisory: it never grants "
    "G4 admission, installation or visibility; requires_human_signoff is true."
)


def retrieve(store, projector, graph, node, work, grants):
    snapshot = {
        "catalog": projector.executor.catalog, "providers": projector.executor.providers,
        "executor": projector.executor.snapshot,
    }
    conditions = {
        "goal": node.contract, "inputs": {port.name: port.kind for port in node.inputs},
        "outputs": {port.name: port.kind for port in node.outputs},
        "constraints": list(node.constraints), "effects": sorted(projector.allowed_effects),
        "scope": {"reads": list(node.scope.reads), "writes": list(node.scope.writes)},
        "preauthorized_ids": sorted(grants),
    }
    audit = {}
    projection = projector.project(task_node=node.node_id,
                                   task=node.contract, policy="core_v1", audit=audit)
    displayed = {row["id"]: row for key in ("formal_candidates", "reference_candidates")
                 for row in projection[key]}
    visible = [
        {key: row[key] for key in ("id", "revision", "rank", "description", "candidate_class",
                                   "inputs", "output", "preconditions", "postconditions")}
        | {"applicability": row["compatibility"]["status"]}
        for item in projection["evidence"]["injection"]["injected_ids"]
        for row in (displayed[item],)
    ]
    allowed = sorted(row["id"] for row in projection["formal_candidates"]
                     if row["id"] in grants and row["compatibility"]["status"] == "PASS")
    identity = {"task_id": graph.task_id, "node_id": node.node_id,
                **{key: work[key] for key in ("work_item_id", "graph_revision", "node_version")}}
    ref = store.artifact({
        "schema": "recursive.primitive-retrieval/1", **identity, **BOUNDARY, **audit,
        "conditions": conditions, "snapshot_ref": store.artifact(snapshot),
        "visible_candidates": visible, "selectable_ids": allowed,
        "routes": {"R0": "NOT_RUN", "R1": "CHECK_ON_RECALL", "R2": "BM25",
                   "R3": "NOT_RUN", "R4": "NOT_RUN"},
    })
    return tuple(allowed), visible, ref


def nomination_input(raw, visible):
    proposal = raw.get("primitive_nomination")
    if proposal and "parent_ref" in proposal:
        displayed = {row["id"] for row in visible.get("primitive_candidates", ())}
        if proposal["parent_ref"] not in displayed:
            raise ValueError("nomination parent must be visible in this decision")


def stage_nomination(runtime, task_id, node_id, invocation, raw):
    proposal = raw.get("primitive_nomination")
    if proposal is None:
        return None
    events = runtime.events(task_id)
    decision = next(event for event in events if event["event"] == "DECISION"
                    and event["invocation_id"] == invocation)
    envelope = runtime.store.read(decision["raw_ref"])
    request = envelope["request"]
    suggestion, _ = normalize_plan_proposal({
        **{key: value for key, value in proposal.items()
           if key not in {"proposed_state", "parent_ref", "reuse_reason"}},
        "kind": "primitive_suggestion", "use_case": proposal["reuse_reason"],
    }, target=node_id)
    outcome = stage_suggestion(
        runtime.store, suggestion, scope=runtime.run_id, occurrence_id=invocation,
        visible={"nodes": {node_id: True}},
    )
    nomination_ref = runtime.store.artifact({
        "task_id": task_id, "node_id": node_id, "invocation_id": invocation,
        "role": envelope["role"], "raw_ref": decision["raw_ref"],
        "graph_revision": envelope["graph_revision"], "node_version": envelope["node_version"],
        "work_item_id": envelope["work_item_id"],
        "visible_goal": request.get("goal", request.get("requirements")),
        "source_refs": envelope.get("source_refs", []),
        "permission_ref": envelope.get("permission_ref"),
        "proposal": proposal, "suggestion": suggestion, "outcome": {**outcome, "installed": False}, **BOUNDARY,
    })
    review_ref = queue_review(runtime.store, nomination_ref, outcome.get("candidate_id"))
    runtime._event(task_id, node_id, "PRIMITIVE_NOMINATION_STAGED",
                   invocation_id=invocation, nomination_ref=nomination_ref, review_ref=review_ref)
    if getattr(runtime, "ai_review_enabled", False) and hasattr(runtime, "_call"):
        ai_review_candidate(
            runtime, review_ref, task_id=task_id, node_id=node_id, invocation=invocation,
            packet={"nomination_ref": nomination_ref},
        )
    return nomination_ref


def queue_review(store, origin_ref, candidate_id, *, packet=None, diagnose_fn=None):
    """Run advisory review and persist a request even when ingest has no Candidate."""
    candidate = store.get("primitives", candidate_id) if candidate_id else None
    packet = dict(packet or {})
    if packet and candidate is None:
        raise ValueError("review packet requires a staged Candidate")
    if candidate is not None:
        if packet.get("candidate_id", candidate_id) != candidate_id:
            raise ValueError("review packet belongs to another candidate")
        sha = digest(candidate)
        if packet.get("candidate_sha256", sha) != sha:
            raise ValueError("review packet candidate digest differs")
        packet.update(candidate_id=candidate_id, candidate_sha256=sha)
    record = {
        "kind": "recursive-primitive-review", "origin_ref": origin_ref,
        "candidate_id": candidate_id, "disposition": "pending_human_review",
        "review": review_candidate(packet, diagnose_fn=diagnose_fn), **BOUNDARY,
    }
    store.read(origin_ref)
    ref = store.artifact(record)
    store.append("review", ref, record)
    return ref


def promote_reviewed(store, review_ref, target, *, authority, evidence, reason,
                     ai_review_ref=None):
    """Explicit operator handoff to the established candidate promotion gates."""
    review = store.get("review", review_ref)
    if not review or review.get("kind") != "recursive-primitive-review":
        raise ValueError("promotion requires a persisted review")
    if not isinstance(authority, HumanReviewer) or not review["candidate_id"]:
        raise ValueError("promotion requires a HumanReviewer and staged candidate")
    candidate_id = review["candidate_id"]
    if primitive_status(store, candidate_id) is None:
        raise ValueError("reviewed candidate is unavailable")
    evidence = list(evidence)
    if ai_review_ref is not None:
        ai_review = store.get("review", ai_review_ref)
        if (not ai_review or ai_review.get("kind") != "recursive-primitive-ai-review"
                or ai_review.get("candidate_id") != candidate_id
                or ai_review.get("review_ref") != review_ref):
            raise ValueError("AI Review does not match the candidate review record")
        history_refs = {ref for row in store.records("primitive_promotions")
                        if row.get("candidate_id") == candidate_id
                        for ref in row.get("evidence_refs", [])}
        if ai_review_ref not in history_refs:
            evidence.append(ai_review_ref)
    promoted = promote(store, candidate_id, target, authority=authority, evidence=evidence, reason=reason)
    if promoted["to_state"] == "Reusable":
        handoff = {
            "kind": "recursive-primitive-admission-handoff", "candidate_id": candidate_id,
            "candidate_sha256": promoted["candidate_sha256"], "promotion_id": promoted["promotion_id"],
            "review_ref": review_ref, "formal_admission": "AWAITING_EXTERNAL_APPROVAL",
            "installation": "NOT_RUN", "retrieval_visibility": "NOT_PUBLISHED",
            "execution": "NOT_RUN",
            **({"ai_review_ref": ai_review_ref} if ai_review_ref else {}), **BOUNDARY,
        }
        handoff_ref = store.artifact(handoff)
        store.append("review", handoff_ref, handoff)
        promoted["admission_handoff_ref"] = handoff_ref
    return promoted


def implementation_feedback(runtime, graph, node, invocation, order, artifact_ref, checks,
                            nomination_ref, *, verified_writes, root_check=None):
    """Use the old verified-edit lane when an authorized adapter supplies an edit."""
    feedback = order.get("primitive_feedback")
    if feedback is None:
        return
    # This callback belongs to the trusted implementation adapter. The actual
    # artifact is read by reference after the existing L3 gate has passed.
    artifact = runtime.store.read(artifact_ref)
    data = feedback(artifact)
    if data is None:
        return
    source_context = (runtime.fim_source_context(graph)
                      if hasattr(runtime, "fim_source_context") else {})
    if source_context:
        source = dict(data.get("source") or {"path": data["edit"].get("path")})
        inherited = list(source.get("source_refs") or [])
        for item in source_context.get("sources", ()):
            inherited.append({k: item[k] for k in (
                "source_ref", "source_snapshot_ref", "license", "license_status",
                "permissions", "contamination_status", "training_prohibited",
                "source_admission_ref",
            ) if k in item})
        source["source_refs"] = inherited
        source["source_inheritance_ref"] = source_context.get("source_inheritance_ref")
        source["permission_ref"] = source_context.get("permission_ref")
        source["license"] = source_context.get("license")
        source["exclusion_matches"] = source_context.get("exclusion_matches", [])
        data["source"] = source
    edit = data["edit"]
    if (edit["target"] != node.node_id or data["plan"]["target"] != node.node_id
            or edit["path"] not in node.scope.writes or edit["path"] not in verified_writes):
        raise ValueError("Primitive feedback edit is outside the verified local write scope")
    base_ref = data.get("base_snapshot_ref")
    behavior_evidence = dict(data.get("behavior_evidence") or {})
    if edit["mode"] == "fim":
        if parse(artifact["content"]) != edit or base_ref != edit.get("base_hash") or base_ref is None:
            raise ValueError("FIM feedback differs from the verified edit or input snapshot")
        snapshot = L3PatchSnapshot(runtime.store.read(base_ref))
        before = snapshot.files[edit["path"]]
        after = _patched_l3_text(snapshot, edit)
        if snapshot.base_hash != base_ref or after == before:
            raise ValueError("FIM feedback requires a changed region in the exact snapshot")
        patch = "".join(unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                     fromfile=edit["path"], tofile=edit["path"], n=0))
        for key, item in behavior_evidence.items():
            parent = item.get("parent_primitive_id")
            if not parent:
                continue
            parent_revision = item["parent_revision"]
            behavior_evidence[key] = {
                **item,
                "variant_id": "fim:" + digest([parent, parent_revision, artifact_ref, key]),
                "derivation": {
                    "kind": "fim", "diff": patch, "parent_primitive_id": parent,
                    "parent_revision": parent_revision,
                    "applicability": "Verified local edit scope only; reuse pending review.",
                    "source_refs": [base_ref],
                    "test_refs": [check["evidence_ref"] for check in checks.values()],
                    "changed_region": f'{edit["path"]}:{edit["start_line"]}-{edit["end_line"]}',
                },
            }
    elif artifact["content"] != edit["replacement"]:
        raise ValueError("implementation feedback differs from the verified artifact")
    hidden_oracle = {"status": "NOT_RUN", "reason": "hidden_oracle_not_configured"}
    if edit["mode"] == "fim" and getattr(runtime, "fim_oracle", None) is not None:
        observed = runtime.fim_oracle(
            artifact_ref, base_snapshot_ref=base_ref, edit=edit, node_id=node.node_id,
        )
        if not isinstance(observed, dict) or observed.get("status") not in (
            "PASS", "FAIL", "UNKNOWN",
        ):
            raise ValueError("hidden FIM oracle returned an invalid result")
        evidence_ref = observed.get("evidence_ref")
        if not isinstance(evidence_ref, str):
            raise ValueError("hidden FIM oracle lacks evidence")
        runtime.store.read(evidence_ref)
        hidden_oracle = {
            "status": observed["status"], "evidence_ref": evidence_ref,
            "result_digest": digest(observed), "training_eligible": False,
        }
        if observed["status"] != "PASS":
            raise ValueError("FIM hidden oracle did not pass")
    nomination = runtime.store.read(nomination_ref) if nomination_ref else None
    suggestion_outcomes = [] if nomination is None else [
        {"proposal_name": nomination["suggestion"]["name"], **nomination["outcome"]},
    ]
    result = record_verified_local_implementation(
        runtime.store, data["plan"], l3_message=edit,
        suggestion_outcomes=suggestion_outcomes,
        verification={"status": "PASS", "attempt_id": invocation,
                      "check_refs": [check["evidence_ref"] for check in checks.values()]},
        source=data["source"], task_id=graph.task_id, trajectory_id=invocation,
        reuse_value=data["reuse_value"], behavior_evidence=behavior_evidence,
        projection=data.get("projection"),
    )
    ref = runtime.store.artifact({
        "task_id": graph.task_id, "node_id": node.node_id, "graph_revision": graph.revision,
        "node_version": graph.node_version(node.node_id), "invocation_id": invocation,
        "artifact_ref": artifact_ref, "base_snapshot_ref": base_ref,
        "check_refs": [check["evidence_ref"] for check in checks.values()],
        "nomination_ref": nomination_ref, "result": result,
        "hidden_oracle": hidden_oracle, "root_check": root_check,
        "source_inheritance_ref": source_context.get("source_inheritance_ref"),
        "source_refs": source_context.get("sources", []),
        "exclusion_matches": source_context.get("exclusion_matches", []),
        **BOUNDARY,
    })
    review_refs = [queue_review(runtime.store, ref, candidate.get("candidate_id"))
                   for candidate in result["candidate_records"]]
    runtime._event(graph.task_id, node.node_id, "PRIMITIVE_IMPLEMENTATION_FEEDBACK",
                   invocation_id=invocation, feedback_ref=ref, review_refs=review_refs)


def ai_review_candidate(runtime, review_ref, *, task_id, node_id, invocation, packet=None):
    """Run one guarded advisory AI Review call and close its evidence link."""
    review = runtime.store.get("review", review_ref)
    if not review or review.get("kind") != "recursive-primitive-review":
        raise ValueError("AI Review requires a persisted nomination review")
    visible = {
        "review_ref": review_ref, "candidate_id": review.get("candidate_id"),
        "origin_ref": review["origin_ref"], "disposition": review.get("disposition"),
        "advisory_review": review.get("review"), "packet": packet or {},
    }
    from jsonschema import Draft202012Validator
    nomination = {}
    try:
        nomination = runtime.store.read(review["origin_ref"])
    except (KeyError, OSError, TypeError, ValueError):
        nomination = {}
    work = {
        "work_item_id": nomination.get("work_item_id") or "ai-review:" + digest(review_ref),
        "node_version": nomination.get("node_version") or 1,
        "graph_revision": nomination.get("graph_revision") or 1,
    }
    raw, _adapted, actual_invocation, _candidate, _tokens = runtime._call(
        task_id, node_id, "AIReview", visible, work=work,
        adapt=lambda response: response, purpose="primitive_review",
    )
    Draft202012Validator(PRIMITIVE_REVIEW_SCHEMA).validate(raw)
    record = {
        "kind": "recursive-primitive-ai-review", "review_ref": review_ref,
        "candidate_id": review.get("candidate_id"), "origin_ref": review["origin_ref"],
        "task_id": task_id, "node_id": node_id, "invocation_id": actual_invocation,
        "decision": raw, "raw_response_ref": runtime.store.artifact(raw),
        "advisory_only": True, "requires_human_signoff": True,
        "formal_admission": "AWAITING_EXTERNAL_APPROVAL",
        "installation": "NOT_RUN", "retrieval_visibility": "NOT_PUBLISHED",
        "execution": "NOT_RUN", **BOUNDARY,
    }
    ref = runtime.store.artifact(record)
    runtime.store.append("review", ref, record)
    runtime._event(task_id, node_id, "PRIMITIVE_AI_REVIEW", invocation_id=actual_invocation,
                   review_ref=review_ref, ai_review_ref=ref, status=raw["status"])
    return ref


def call_links(read, events, invoked, invocation, request, returned, decision):
    retrieval_ref = invoked.get("retrieval_evidence_ref")
    if retrieval_ref:
        retrieval = read(retrieval_ref)
        if not any(event["event"] == "PRIMITIVE_RETRIEVED"
                   and event["retrieval_evidence_ref"] == retrieval_ref for event in events):
            raise ValueError("invocation has no durable retrieval event")
        if (any(retrieval[key] != invoked[key]
                for key in ("node_id", "work_item_id", "graph_revision", "node_version"))
                or request.get("primitive_candidates") != retrieval["visible_candidates"]
                or request.get("primitive_refs") != retrieval["selectable_ids"]):
            raise ValueError("retrieval exposure differs from the actual request")
    nominations = []
    for event in events:
        if (event["event"] != "PRIMITIVE_NOMINATION_STAGED"
                or event["invocation_id"] != invocation):
            continue
        nomination = read(event["nomination_ref"])
        review = read(event["review_ref"])
        if (not returned or not decision or nomination["invocation_id"] != invocation
                or nomination["raw_ref"] != returned["raw_ref"]
                or review["origin_ref"] != event["nomination_ref"]
                or nomination["proposal"] != read(returned["raw_ref"])["response"].get("primitive_nomination")):
            raise ValueError("nomination differs from the admitted decision or review")
        nominations.append(event["nomination_ref"])
    return {"retrieval_evidence_ref": retrieval_ref, "nomination_event_refs": nominations}


def research_rows(read, events, calls, *, run_id, task_id, source_kind):
    calls_by_ref = {}
    for call in calls:
        ref = call["extensions"]["C5"]["retrieval_evidence_ref"]
        if ref:
            calls_by_ref.setdefault(ref, []).append(call)
    for event in events:
        if event["event"] != "PRIMITIVE_RETRIEVED":
            continue
        ref = event["retrieval_evidence_ref"]
        data = read(ref)
        snapshot = read(data["snapshot_ref"])
        evidence = data["projection_evidence"]
        if (data["task_id"] != task_id or data["node_id"] != event["node_id"]
                or digest(snapshot["catalog"]) != evidence["catalog"]["digest"]
                or digest(snapshot["providers"]) != evidence["providers"]["digest"]
                or len(data["candidates"]) != data["recall_count"]
                or len({row["id"] for row in data["candidates"]}) != data["recall_count"]):
            raise ValueError("retrieval evidence or catalog snapshot does not reconcile")
        for call in calls_by_ref.get(ref, [None]):
            invocation = call["invocation_id"] if call else None
            raw = read(call["raw_ref"]) if call and call["raw_ref"] else None
            response = raw["response"] if raw else {}
            reported = set(response.get("primitives", ())) if call and call["adapted_ref"] else set()
            local = next((item for item in events if item["event"] == "LOCAL_CHECKED"
                          and item["invocation_id"] == invocation), None)
            checks = []
            if local:
                checks.append(local["receipt_ref"])
                if local.get("semantic_ref"):
                    checks.append(local["semantic_ref"])
            for check_ref in checks:
                read(check_ref)
            sent = bool(call and any(attempt["started"] for attempt in call["http_attempts"]))
            exposed = {row["id"] for row in data["visible_candidates"]} if sent else set()
            yield {
                "view": "primitive_retrieval_research", "run_id": run_id, "task_id": task_id,
                "node_id": data["node_id"], "graph_revision": data["graph_revision"],
                "node_version": data["node_version"], "work_item_id": data["work_item_id"],
                "invocation_id": invocation, "retrieval_evidence_ref": ref, "source_kind": source_kind,
                "query": data["query"], "conditions": data["conditions"],
                "catalog_snapshot_ref": data["snapshot_ref"], "ranking_evidence": evidence,
                "routes": {**data["routes"], "R3": "L2_DECISION" if call and call["adapted_ref"] else "NOT_RUN",
                           "R4": "LOCAL_CHECK" if local else "NOT_RUN"},
                "exposed_ids": sorted(exposed), "teacher_decision_ref": call["raw_ref"] if call else None,
                "nomination_event_refs": (
                    list(call["extensions"]["C5"]["nomination_event_refs"])
                    if call and call.get("extensions", {}).get("C5") else []
                ),
                "teacher_call": call, "behavior_evidence_refs": checks,
                "candidates": [
                    {**row, "exposed": row["id"] in exposed, "labels": {
                        "applicability": row.get("candidate", {}).get("compatibility", {}).get("status", "UNKNOWN"),
                        "evidence_state": row.get("candidate", {}).get("state", {}).get("evidence_status", "NOT_RUN"),
                        "permission": "selectable" if row["id"] in data["selectable_ids"] else "ungranted",
                        "license": (snapshot["catalog"].get(row["id"], {}).get("provenance") or {}).get(
                            "license", "UNKNOWN"),
                        "teacher_selection": ("SELECTED" if row["id"] in reported else "NO_SELECTION_RECORDED")
                                             if row["id"] in exposed else "NOT_EXPOSED",
                        "reuse_cost": "NOT_RUN", "training_admission": "QUARANTINE",
                        "positive_sample": False, "negative_sample": False,
                    }}
                    for row in data["candidates"]
                ], **BOUNDARY,
            }
