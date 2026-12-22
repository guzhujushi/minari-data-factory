"""Stage Primitive proposals and apply trusted Candidate -> Verified -> Reusable promotion."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

from behavior_proto.primitive import (
    CATALOG,
    PROVIDERS,
    get_summary,
    link_primitives,
)
from behavior_proto.profile import valid_type

from .common.schema import digest, validate
from .common.storage import Store
from .contamination import ExclusionTable, structured_identities

PROMOTION_STATES = ("Verified", "Reusable")
_PROMOTION_CHANNEL = "primitive_promotions"


@dataclass(frozen=True)
class TrustedProgram:
    """Identity supplied only by trusted application code, never by a model."""

    name: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("trusted program name must be nonempty")


@dataclass(frozen=True)
class HumanReviewer:
    """Identity supplied only by a trusted operator-review interface."""

    name: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("human reviewer name must be nonempty")


def _snapshot():
    return digest({"catalog": CATALOG, "providers": PROVIDERS})


def _proposal_identities(proposal):
    semantic = proposal.get("semantic_record", {})
    provider = proposal.get("provider_proposal") or {}
    return structured_identities(
        proposal.get("candidate_ref"),
        proposal.get("target_ref"),
        proposal.get("optional_body_ref"),
        proposal.get("source_refs"),
        semantic.get("id"),
        semantic.get("provenance"),
        provider.get("source_refs"),
    )


def _quarantine(store, proposal, table, matches):
    record = {
        "schema_version": "df-0.1",
        "kind": "primitive-candidate",
        "proposal_sha256": digest(proposal),
        "reason": "frozen exclusion table match",
        "matches": list(matches),
        "exclusion": table.evidence(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "proposal": proposal,
    }
    record_id = "primitive:" + digest(record)[:32]
    store.append("quarantine", record_id, record)
    return record_id


def ingest(proposal, store, *, exclusion_table=None):
    """Validate and stage exactly one Candidate; a proposal can never promote itself."""
    validate("primitive_proposal", proposal)
    semantic = proposal["semantic_record"]
    if not all(valid_type(t) for t in [*semantic["inputs"], semantic["output"]]):
        raise ValueError("unsupported semantic type")

    table = exclusion_table or ExclusionTable.load()
    matches = table.matches(_proposal_identities(proposal))
    ref = proposal["target_ref"]
    snapshot = _snapshot()
    status, reason, provider = "UNKNOWN", "candidate registry requires M2", None
    if proposal["operation"] == "reuse" and ref in CATALOG:
        if semantic != CATALOG[ref]:
            status, reason = "FAIL", "same identity with different semantics"
        else:
            status, reason, provider = link_primitives(ref, semantic["inputs"])
    if proposal["provider_proposal"]:
        pp = proposal["provider_proposal"]
        if pp["semantic_revision"] != semantic["revision"] or pp["python"] != "3.12.*":
            status, reason = "FAIL", "incompatible proposed provider"
        else:
            status, reason = "UNKNOWN", "proposed provider has no trusted evidence"
    common = {
        "proposal": proposal,
        "snapshot": snapshot,
        "compatibility": status,
        "reason": reason,
        "matches": [row["id"] for row in get_summary(semantic["id"].split(".")[0])],
        "exclusion": table.evidence(),
    }
    if matches:
        record_id = _quarantine(store, proposal, table, matches)
        return dict(common, state="Excluded", stored=False, excluded=matches,
                    quarantine_id=record_id,
                    reason="source identity matches the frozen exclusion table")

    candidate_id = digest(proposal)
    result = dict(common, state="Candidate", stored=True, candidate_id=candidate_id,
                  exclusion_matches=[])
    store.append("primitives", candidate_id, result)
    return result


def _authority_record(authority):
    if isinstance(authority, TrustedProgram):
        return {"kind": "trusted-program", "id": authority.name}
    if isinstance(authority, HumanReviewer):
        return {"kind": "human-reviewer", "id": authority.name}
    raise TypeError("promotion requires TrustedProgram or HumanReviewer; model input cannot promote")


def _history(store, candidate_id):
    rows = [row for row in store.records(_PROMOTION_CHANNEL)
            if row.get("candidate_id") == candidate_id]
    rows.sort(key=lambda row: (row.get("sequence", -1), row.get("created_at", ""),
                               row.get("promotion_id", "")))
    previous = None
    for index, row in enumerate(rows):
        validate("primitive_promotion", row)
        if row["sequence"] != index:
            raise ValueError("primitive promotion history has a sequence gap")
        if (row["from_state"], row["to_state"]) not in {
                ("Candidate", "Verified"), ("Verified", "Reusable")}:
            raise ValueError("primitive promotion must advance Candidate -> Verified -> Reusable")
        if index == 0 and row["previous_promotion_sha256"] is not None:
            raise ValueError("first primitive promotion cannot have a predecessor")
        if index and (row["from_state"] != previous["to_state"]
                      or row["previous_promotion_sha256"] != previous["promotion_id"]
                      or row["candidate_sha256"] != previous["candidate_sha256"]):
            raise ValueError("primitive promotion history is not a valid chain")
        expected_id = digest(["primitive-promotion", candidate_id, index,
                              row["from_state"], row["to_state"]])
        if row["promotion_id"] != expected_id:
            raise ValueError("primitive promotion ID does not match its sequence")
        previous = row
    return rows


def _current_state(history):
    return history[-1]["to_state"] if history else "Candidate"


def _evidence_refs(history):
    refs = []
    for row in history:
        refs.extend(row["evidence_refs"])
    return refs


def _read_evidence(store, refs):
    if not isinstance(refs, (list, tuple)) or not refs:
        raise ValueError("promotion requires nonempty evidence artifact references")
    if len(set(refs)) != len(refs):
        raise ValueError("promotion evidence references must be unique")
    result = []
    for ref in refs:
        if not isinstance(ref, str):
            raise ValueError("promotion evidence reference must be an artifact ID")
        result.append({"ref": ref, "payload": store.read(ref)})
    return result


def _payloads(evidence, kind):
    return [item["payload"] for item in evidence
            if isinstance(item["payload"], Mapping) and item["payload"].get("kind") == kind]


@dataclass(frozen=True)
class BoundedContaminationApproval:
    """Out-of-band review supplied by trusted code, never decoded from evidence.

    The authority must review the complete payload (including decision reference,
    scope, gaps and referenced artifact hashes) before constructing this object.
    Reusable promotion requires supplying the approval again.
    """

    authority: object
    evidence_sha256: str

    def __post_init__(self):
        _authority_record(self.authority)
        if not _sha256(self.evidence_sha256):
            raise ValueError("approval requires the reviewed evidence SHA256")


def _sha256(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _bounded_contamination_ok(payload, *, candidate_id, candidate_sha256,
                              table_sha256, approvals, evidence):
    if not (payload.get("status") == "SATISFIED_BOUNDED_STANDARD"
            and payload.get("candidate_id") == candidate_id
            and _sha256(candidate_sha256)
            and payload.get("candidate_sha256") == candidate_sha256
            and payload.get("exclusion_table_sha256") == table_sha256
            and payload.get("matches") == []):
        return False
    gaps = payload.get("gaps")
    if not (isinstance(gaps, list) and gaps
            and all(isinstance(g, str) and g.strip() for g in gaps)):
        return False
    if not all(isinstance(payload.get(k), str) and payload[k].strip()
               for k in ("scope", "method")):
        return False
    # References must be content-addressed artifacts actually loaded and checked
    # by Store.read, not unauthenticated path strings or accepted=True flags.
    loaded = {item["ref"]: item["payload"] for item in evidence}
    for key in ("result_ref", "decision_ref"):
        ref = payload.get(key)
        if not _sha256(ref) or ref not in loaded or digest(loaded[ref]) != ref:
            return False
    decision = loaded[payload["decision_ref"]]
    if not isinstance(decision, Mapping) or any(
            decision.get(k) != payload.get(k) for k in
            ("candidate_id", "candidate_sha256", "exclusion_table_sha256",
             "scope", "gaps", "method", "result_ref")):
        return False
    return any(isinstance(a, BoundedContaminationApproval)
               and a.evidence_sha256 == digest(payload)
               and isinstance(a.authority, (TrustedProgram, HumanReviewer))
               for a in approvals)


def _verified_evidence_problem(evidence, *, candidate_id, table_sha256,
                               candidate_sha256=None, bounded_approvals=()):
    tests = _payloads(evidence, "test")
    licenses = _payloads(evidence, "license")
    contamination = _payloads(evidence, "contamination")
    if not any(payload.get("status") == "PASS"
               and payload.get("independent") is True
               and payload.get("candidate_id") == candidate_id for payload in tests):
        return "Verified promotion requires an independent PASS test artifact for this candidate"
    if not any(payload.get("status") == "allowed"
               and payload.get("candidate_id") == candidate_id for payload in licenses):
        return "Verified promotion requires allowed license evidence for this candidate"
    if not any(payload.get("status") == "clean"
               and payload.get("candidate_id") == candidate_id
               and payload.get("exclusion_table_sha256") == table_sha256
               and payload.get("matches", []) == [] for payload in contamination) and not any(
                   _bounded_contamination_ok(
                       payload, candidate_id=candidate_id,
                       candidate_sha256=candidate_sha256, table_sha256=table_sha256,
                       approvals=bounded_approvals, evidence=evidence)
                   for payload in contamination):
        return "Verified promotion requires current clean contamination evidence for this candidate"
    return None


def _reuse_evidence_problem(evidence, *, candidate_id):
    reuse = _payloads(evidence, "reuse")
    if not any(payload.get("status") == "PASS"
               and payload.get("independent") is True
               and payload.get("candidate_id") == candidate_id for payload in reuse):
        return "Reusable promotion requires independent PASS reuse evidence for this candidate"
    return None


def promote(store, candidate_id, target_state, *, authority, evidence, reason, at=None,
            bounded_approvals=()):
    """Apply one audited promotion using only explicit trusted authority and evidence."""
    if not isinstance(store, Store):
        raise TypeError("store must be a Store")
    if target_state not in PROMOTION_STATES:
        raise ValueError("target_state must be Verified or Reusable")
    actor = _authority_record(authority)
    if not isinstance(candidate_id, str) or not candidate_id:
        raise ValueError("candidate_id must be nonempty")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("promotion reason must be nonempty")
    if at is not None and (not isinstance(at, str) or not at.strip()):
        raise ValueError("promotion timestamp must be a nonempty string or None")
    candidate = store.get("primitives", candidate_id)
    if candidate is None:
        raise ValueError("unknown Primitive candidate")
    history = _history(store, candidate_id)
    current = _current_state(history)
    expected = {"Verified": "Candidate", "Reusable": "Verified"}
    if current != expected[target_state]:
        raise ValueError(f"cannot promote Primitive from {current} to {target_state}")
    if any(row["candidate_sha256"] != digest(candidate) for row in history):
        raise ValueError("Primitive candidate changed after promotion")
    if candidate.get("compatibility") == "FAIL":
        raise ValueError("semantically failed candidate cannot be promoted")
    snapshot = _snapshot()
    if candidate.get("snapshot") != snapshot:
        raise ValueError("catalog/provider snapshot changed since Candidate ingestion")

    proposal = candidate.get("proposal") if isinstance(candidate.get("proposal"), Mapping) else {}
    provenance = proposal.get("source_provenance") if isinstance(proposal, Mapping) else None
    if isinstance(provenance, Mapping) and provenance.get("promotion_eligible") is not True:
        raise ValueError(
            "candidate source provenance is pending review or experiment-only; promotion is blocked: "
            + str(provenance.get("status") or "PENDING_REVIEW")
        )
    source_refs = proposal.get("source_refs") if isinstance(proposal, Mapping) else None
    if isinstance(source_refs, list) and any(
            isinstance(row, Mapping) and (row.get("experiment_source") is True
                                          or row.get("source_kind") == "synthetic_experiment")
            for row in source_refs):
        raise ValueError("experimental or synthetic source candidate cannot be promoted")

    table = ExclusionTable.load()
    matches = table.matches(_proposal_identities(candidate["proposal"]))
    if matches:
        raise ValueError("candidate source now matches the frozen exclusion table")
    evidence_refs = list(evidence)
    new_evidence = _read_evidence(store, evidence_refs)
    if target_state == "Reusable":
        all_evidence = _read_evidence(store, [*_evidence_refs(history), *evidence_refs])
    else:
        all_evidence = new_evidence
    problem = _verified_evidence_problem(all_evidence, candidate_id=candidate_id,
                                         table_sha256=table.sha256,
                                         candidate_sha256=digest(candidate),
                                         bounded_approvals=bounded_approvals)
    if problem is None and target_state == "Reusable":
        problem = _reuse_evidence_problem(new_evidence, candidate_id=candidate_id)
    if problem:
        raise ValueError(problem)

    previous = history[-1]["promotion_id"] if history else None
    promotion_id = digest(["primitive-promotion", candidate_id, len(history), current, target_state])
    record = {
        "schema_version": "df-0.1",
        "promotion_id": promotion_id,
        "candidate_id": candidate_id,
        "candidate_sha256": digest(candidate),
        "sequence": len(history),
        "from_state": current,
        "to_state": target_state,
        "authority": actor,
        "created_at": at or datetime.now(timezone.utc).isoformat(),
        "reason": reason.strip(),
        "evidence_refs": list(evidence),
        "catalog_sha256": snapshot,
        "exclusion_sha256": table.sha256,
        "previous_promotion_sha256": previous,
    }
    validate("primitive_promotion", record)
    stored = store.append(_PROMOTION_CHANNEL, promotion_id, record)
    return dict(record, stored=stored == "saved", evidence=new_evidence)


def primitive_status(store, candidate_id):
    """Return the current state plus the immutable who/when/why/evidence history."""
    if not isinstance(store, Store):
        raise TypeError("store must be a Store")
    candidate = store.get("primitives", candidate_id)
    if candidate is None:
        return None
    history = _history(store, candidate_id)
    rows = []
    for item in history:
        rows.append(dict(item, evidence=_read_evidence(store, item["evidence_refs"])))
    return {
        "candidate_id": candidate_id,
        "state": _current_state(history),
        "candidate_sha256": digest(candidate),
        "compatibility": candidate.get("compatibility"),
        "snapshot": candidate.get("snapshot"),
        "history": rows,
    }


def main():
    from .cli import run
    run("ingest")


if __name__ == "__main__":
    main()
