"""Offline P1-04e TypeScript first chains and a rehearsal-only release path."""

from collections.abc import Mapping
from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory

from data_factory import pre_release_rehearsal as rehearsal
from data_factory import production_policy, real_repo_fim as fim, ts1_6_acceptance as acceptance
from data_factory.common.schema import canonical, digest
from data_factory.contamination import ExclusionTable, structured_identities
from data_factory.language_adapters import typescript as ts
from data_factory.profile_registry import ProfileRegistryError, Registry

COMPLETION = "completion"
REPAIR = "repair"
GATE_ORDER = (
    "profile_binding", "chain_criterion", "ts1_6_acceptance",
    "real_repo_validation", "leakage_isolation", "production_policy",
)
_CLOSED = dict(training_eligible=False, production_enabled=False, formal_export_enabled=False)
_CRITERIA = {COMPLETION: "union-label-caller", REPAIR: "preserve-zero-regression"}
_PATH = "src/target.ts"
_BUILD = "ts-single-package"
_REPO = "repo:p1-04e-local-fixture"

_HEADER = {
    COMPLETION: (
        "type Outcome = { ok: true; code: number } | { ok: false; code: number };\n"
        "export function label(outcome: Outcome): string {\n"
    ),
    REPAIR: "export function withDefault(value: number | null | undefined): number {\n",
}
_BODY = {
    COMPLETION: '  return outcome.ok ? "success" : "failure";\n',
    REPAIR: "  return value ?? 9;\n",
}
_REPAIR_BASELINE = _HEADER[REPAIR] + "  return value || 9;\n}\n"
_TESTS = {
    COMPLETION: """
const { label } = require('./emit/target.js');
test('caller distinguishes union branches at code zero', () => {
  strict.equal(label({ok: false, code: 0}), 'failure');
  strict.equal(label({ok: true, code: 0}), 'success');
});
""",
    REPAIR: """
const { withDefault } = require('./emit/target.js');
test('preserve zero and default absent values', () => {
  strict.equal(withDefault(0), 0);
  strict.equal(withDefault(null), 9);
  strict.equal(withDefault(undefined), 9);
});
""",
}
_CONFIG = {
    "compilerOptions": {
        "target": "ES2022", "lib": ["ES2022"], "types": [],
        "module": "Node16", "moduleResolution": "Node16",
        "strictNullChecks": True, "exactOptionalPropertyTypes": True,
        "noUncheckedIndexedAccess": True, "noEmitOnError": True, "rootDir": "src",
    },
    "files": [_PATH],
}
_PACKAGE = {"name": "p1-04e-fixture", "version": "1.0.0", "type": "commonjs"}
_LOCK = {
    "name": _PACKAGE["name"], "version": _PACKAGE["version"], "lockfileVersion": 3,
    "packages": {"": {"name": _PACKAGE["name"], "version": _PACKAGE["version"]}},
}


class FirstChainError(rehearsal.RehearsalError):
    """Explicit rejection of malformed first-chain input."""


def _require_chain(chain):
    if not isinstance(chain, str) or chain not in _CRITERIA:
        raise FirstChainError("UNKNOWN_CHAIN", "unknown TypeScript first chain")


def _mapping(value, code):
    if not isinstance(value, Mapping):
        raise FirstChainError(code, "expected a mapping")
    return value


def _package_files(chain):
    return {
        _PATH: _HEADER[chain] + _BODY[chain] + "}\n",
        "tsconfig.json": canonical(_CONFIG),
        "package.json": canonical(_PACKAGE),
        "package-lock.json": canonical(_LOCK),
        "oracle.test.cjs": (
            "const test = require('node:test');\n"
            "const strict = require('node:assert/strict');\n" + _TESTS[chain]
        ),
    }


def fixture_candidate(chain, *, toolchain_version):
    """Create detached input for the built-in local package and explicit toolchain lock."""
    _require_chain(chain)
    description = ts.typescript_profile_description()
    files = _package_files(chain)
    snapshot = {
        "repo": _REPO,
        "commit": digest({"files": files, "repair_parent": _REPAIR_BASELINE if chain == REPAIR else None}),
        "blobs": {_PATH: fim.sha256_text(files[_PATH])},
        "build_targets": {_BUILD: {
            "paths": [_PATH], "profile_id": description.profile_id, "revision": description.revision,
            "language": description.language, "language_version": description.language_version,
            "rules_digest": description.rules_digest, "toolchain_version": toolchain_version,
            "dependency_digest": fim.sha256_text(files["package-lock.json"]),
            "build_digest": digest({key: text for key, text in files.items() if key != _PATH}),
            "scope_ref": "scope:ts-single-package", "build_ref": "fixture:tsconfig.json",
            "evidence_refs": ["fixture:tsconfig.json", "fixture:package-lock.json"],
            "types": {"Num": {"domain": f"{description.profile_id}:number",
                              "match": "exact", "nullable": False}},
        }},
    }
    return {
        "profile": {"snapshot": snapshot, "target_path": _PATH, "build_target": _BUILD},
        "criteria": dict(_CRITERIA),
        "acceptance": {},
        "leakage": {"context": "Implement the declared TypeScript contract.", "split": "train"},
    }


def _select_profile(profile):
    profile = _mapping(profile, "INVALID_PROFILE_INPUT")
    registry = Registry()
    ts.register_typescript_profile(registry)
    selection = ts.select_typescript(
        registry, profile.get("snapshot"), profile.get("target_path"),
        profile.get("build_target"), requested_language=ts.LANGUAGE,
    )
    if "selection" in profile and profile["selection"] != selection:
        raise FirstChainError("PROFILE_BINDING_MISMATCH", "supplied selection differs from registry")
    row = _mapping(profile.get("row", {}), "INVALID_ROW")
    if "training_eligible" in row and row["training_eligible"] is not False:
        raise FirstChainError("TRAINING_ELIGIBLE_FORBIDDEN", "training eligibility must stay false")
    bound = ts.bind_typescript_row(row, selection)
    ts.validate_typescript_row_binding(bound, selection)
    return selection, bound


def _gate(name, status, code, **details):
    return dict(gate=name, status=status, code=code, details=details)


def _check_criterion(chain, candidate):
    criteria = _mapping(candidate.get("criteria", {}), "INVALID_CRITERIA")
    value = criteria.get(chain)
    if value is None or (isinstance(value, str) and not value.strip()):
        return "PENDING", "CHAIN_CRITERION_MISSING", {}
    if value != _CRITERIA[chain]:
        return "REJECT", "UNKNOWN_CHAIN_CRITERION", {}
    return "PASS", "CHAIN_CRITERION_BOUND", {"criterion": value}


def _check_acceptance(candidate, selection):
    config = _mapping(candidate.get("acceptance", {}), "INVALID_ACCEPTANCE_INPUT")
    if config.keys() - {"candidates", "removed_evidence"}:
        raise FirstChainError("UNKNOWN_EVIDENCE", "unknown acceptance evidence field")
    choices = _mapping(config.get("candidates", {}), "INVALID_ACCEPTANCE_INPUT")
    removed = _mapping(config.get("removed_evidence", {}), "INVALID_ACCEPTANCE_INPUT")
    if (choices.keys() | removed.keys()) - acceptance.CASES.keys():
        raise FirstChainError("UNKNOWN_CASE", "unknown TS acceptance case")
    for name in choices.values():
        if name not in acceptance.CANDIDATES:
            raise FirstChainError("UNKNOWN_TS_CANDIDATE", "unknown TS acceptance candidate")
    for case_id, names in removed.items():
        if (not isinstance(names, (list, tuple))
                or any(name != acceptance.CASES[case_id].evidence.name for name in names)):
            raise FirstChainError("UNKNOWN_EVIDENCE", "unrecognized evidence removal")
    if any(removed.values()):
        missing = {}
        for case_id, names in removed.items():
            if names:
                result = acceptance.check_acceptance(case_id, removed_evidence=names)
                missing[case_id] = {"status": result.status, "removed": list(result.removed_evidence)}
        return "PENDING", "TS_EVIDENCE_MISSING", {"cases": missing}, None

    probe = ts.probe_typescript_toolchain()
    if probe["status"] != "AVAILABLE":
        return "PENDING", "TOOLCHAIN_UNAVAILABLE", {"reasons": probe["reasons"]}, None
    if probe["toolchain_version"] != selection.toolchain_version:
        return "PENDING", "TOOLCHAIN_DRIFT", {"actual": probe["toolchain_version"]}, None
    tools = probe["tools"]
    toolchain = acceptance.Toolchain(tools["typescript"]["binary"], tools["node"]["binary"])
    cases = {}
    for case_id in acceptance.CASE_ORDER:
        selected = choices.get(case_id, "reference")
        result = acceptance.check_acceptance(case_id, toolchain=toolchain)
        violations = result.violations.get(selected, ())
        status = ("PENDING" if result.status == "pending" else
                  "PASS" if result.status == "pass" and not violations else "REJECT")
        cases[case_id] = {
            "status": status, "candidate": selected, "suite_status": result.status,
            "violations": list(violations),
            "wrong_variant_detected": bool(result.violations.get("variant")),
            "execution_failed": result.execution_error is not None,
        }
    if any(case["status"] == "REJECT" for case in cases.values()):
        return "REJECT", "TS_ACCEPTANCE_REJECTED", {"cases": cases}, None
    if any(case["status"] == "PENDING" for case in cases.values()):
        return "PENDING", "TS_ACCEPTANCE_PENDING", {"cases": cases}, None
    return "PASS", "TS1_6_PASSED", {"cases": cases}, probe


def _check_repository(chain, selection, probe):
    files = _package_files(chain)
    fixture_profile = fixture_candidate(chain, toolchain_version=selection.toolchain_version)["profile"]
    expected, _ = _select_profile(fixture_profile)
    if selection != expected:
        raise FirstChainError("REPO_BINDING_MISMATCH", "selection differs from the local package")
    node = probe["tools"]["node"]["binary"]

    def run_local(argv, *, cwd, timeout):
        env = {"PATH": os.pathsep.join((str(Path(node).parent), os.defpath))}
        result = subprocess.run(
            argv, cwd=cwd, timeout=timeout, env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        return {"returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr}

    def validate(package, project_dir):
        root = Path(project_dir)
        for path, contents in package.items():
            destination = root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(contents.encode("utf-8"))
        target_bytes = (root / _PATH).read_bytes()
        if fim.sha256_bytes(target_bytes) != fim.sha256_text(package[_PATH]):
            raise FirstChainError("REPO_BLOB_MISMATCH", "materialized package differs from fixture")
        return ts.run_typescript_validation(
            project_root=root, tsconfig_path=root / "tsconfig.json", out_dir=root / "emit",
            test_command=[node, "--test", "oracle.test.cjs"], probe=probe, runner=run_local,
        )

    def steps(result):
        return {name: result[name]["status"] for name in ("compile", "emit", "test")}

    region_line = _HEADER[chain].count("\n") + 1
    region = fim.mask_region(
        files[_PATH], region_line, region_line, "P1-04e",
        replacement_prefix="// P1-04e masked body",
    )
    if fim.sha256_text(fim.restore_masked_region(region["masked"], region)) != selection.blob:
        raise FirstChainError("REPO_BLOB_MISMATCH", "restored source differs from selected blob")
    details = {
        "fixture_revision": selection.commit, "blob": selection.blob,
        "target_sha256": fim.sha256_text(region["target"]),
        "toolchain_version": selection.toolchain_version,
    }
    with TemporaryDirectory(prefix="p1-04e-ts-") as project:
        if chain == REPAIR:
            baseline = validate({**files, _PATH: _REPAIR_BASELINE}, Path(project) / "baseline")
            details["baseline"] = steps(baseline)
            if baseline["status"] == "UNKNOWN":
                return "PENDING", "REPO_VALIDATION_UNAVAILABLE", details, None
            if details["baseline"] != {"compile": "PASS", "emit": "PASS", "test": "FAIL"}:
                return "REJECT", "REPAIR_BASELINE_NOT_REPRODUCED", details, None
        checked = validate(files, Path(project) / "candidate")
    details["candidate"] = steps(checked)
    if checked["status"] == "UNKNOWN":
        return "PENDING", "REPO_VALIDATION_UNAVAILABLE", details, None
    if checked["status"] != "PASS":
        return "REJECT", "REPO_VALIDATION_FAILED", details, None
    return "PASS", "REPO_FIXTURE_VERIFIED", details, region


def _contains_answer(value, answer):
    if isinstance(value, str):
        return answer in value
    if isinstance(value, Mapping):
        return any(_contains_answer(key, answer) or _contains_answer(item, answer)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_answer(item, answer) for item in value)
    return False


def _check_isolation(candidate, selection, region, exclusion_table):
    evidence = _mapping(candidate.get("leakage"), "LEAKAGE_EVIDENCE_MISSING")
    if evidence.keys() - {"context", "split", "records", "target_sha256", "provenance"}:
        raise FirstChainError("UNKNOWN_LEAKAGE_EVIDENCE", "unknown leakage evidence field")
    context = evidence.get("context")
    if not isinstance(context, (str, Mapping, list, tuple)) or not context:
        raise FirstChainError("LEAKAGE_EVIDENCE_MISSING", "visible context is required")
    answer = region["target"]
    target_sha = fim.sha256_text(answer)
    if evidence.get("target_sha256", target_sha) != target_sha:
        raise FirstChainError("EVIDENCE_BINDING_MISMATCH", "leakage evidence differs from verified source")
    if _contains_answer(context, answer.strip()) or answer.strip() in region["masked"]:
        raise FirstChainError("ANSWER_LEAK", "private target appears in visible input")
    base = {
        "record_id": "p1-04e-local-target", "split": evidence.get("split"),
        "repo": selection.repo, "commit": selection.commit, "path": selection.target_path,
        "source_group_id": digest([selection.repo, selection.target_path]),
        "target_sha256": target_sha, "supervision_key": target_sha,
        "model_visible": {"edit_region": {"original": {
            "start_line": region["start_line"], "end_line": region["end_line"],
        }}},
    }
    extra = evidence.get("records", ())
    if not isinstance(extra, (list, tuple)) or any(not isinstance(row, Mapping) for row in extra):
        raise FirstChainError("INVALID_ISOLATION_RECORDS", "isolation records must be mappings")
    records = [base, *(dict(row) for row in extra)]
    provenance = _mapping(evidence.get("provenance", {}), "INVALID_PROVENANCE")
    table = exclusion_table if exclusion_table is not None else ExclusionTable.load()
    matches = table.matches(structured_identities([*records, dict(provenance)]))
    if matches:
        raise FirstChainError("EXCLUSION_MATCH", "source matches the contamination table")
    splits_by_identity = {}
    for row in records:
        split = row.get("split")
        if split not in fim.ALLOWED_SPLITS:
            raise FirstChainError("INVALID_SPLIT", "every fixture record needs a known split")
        for key in ("supervision_key", "target_sha256", "candidate_ref", "target_ref"):
            value = row.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise FirstChainError("INVALID_ISOLATION_RECORDS", "invalid isolation identity")
            if splits_by_identity.setdefault((key, value), split) != split:
                raise FirstChainError("ISOLATION_CONFLICT", "evidence identity spans dataset splits")
    try:
        groups = fim.assign_groups(records)
    except (fim.FIMReject, ValueError, TypeError, AttributeError) as exc:
        raise FirstChainError("ISOLATION_CONFLICT", "source grouping did not validate") from exc
    return {"counts": groups["counts"], "exclusion_sha256": table.sha256}


def _closed_policy(value):
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in (*_CLOSED, "formal_export") and item is not False:
                raise FirstChainError("FORMAL_SWITCH_FORBIDDEN", "fixture requests a formal switch",
                                      {"field": key})
            _closed_policy(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _closed_policy(item)


def run_chain(chain, candidate, *, exclusion_table=None):
    """Run one built-in TypeScript package through all offline gates."""
    _require_chain(chain)
    candidate = _mapping(candidate, "INVALID_CANDIDATE")
    gates = []
    selection = None
    stage = GATE_ORDER[0]
    try:
        selection, row = _select_profile(candidate.get("profile"))
        gates.append(_gate(stage, "PASS", "PROFILE_BOUND"))
        stage = GATE_ORDER[1]
        status, code, details = _check_criterion(chain, candidate)
        gates.append(_gate(stage, status, code, **details))
        if status == "PASS":
            stage = GATE_ORDER[2]
            status, code, details, probe = _check_acceptance(candidate, selection)
            gates.append(_gate(stage, status, code, **details))
        if status == "PASS":
            stage = GATE_ORDER[3]
            status, code, details, region = _check_repository(chain, selection, probe)
            gates.append(_gate(stage, status, code, **details))
        if status == "PASS":
            stage = GATE_ORDER[4]
            details = _check_isolation(candidate, selection, region, exclusion_table)
            gates.append(_gate(stage, "PASS", "LEAKAGE_ISOLATION_CLEAR", **details))
            stage = GATE_ORDER[5]
            _closed_policy(candidate)
            policy = production_policy.decide(row, selection, None, production_enabled=False)
            if (policy["code"] != "PRODUCTION_CLOSED" or policy["accepted"] is not False
                    or policy["training_eligible"] is not False or policy["manifest"] is not None):
                raise FirstChainError("POLICY_NOT_CLOSED", "production policy did not stay closed")
            gates.append(_gate(stage, "PASS", "PRODUCTION_CLOSED", policy=policy))
    except (FirstChainError, ProfileRegistryError) as exc:
        gates.append(_gate(stage, "REJECT", exc.code, **exc.details))
    except OSError:
        status = "PENDING" if stage == "real_repo_validation" else "REJECT"
        code = "REPO_VALIDATION_UNAVAILABLE" if status == "PENDING" else "EXCLUSION_TABLE_UNAVAILABLE"
        gates.append(_gate(stage, status, code))
    terminal = gates[-1]["status"]
    gates.extend(_gate(name, "NOT_RUN", "PRIOR_GATE_STOPPED") for name in GATE_ORDER[len(gates):])
    return {
        "schema_version": "p1-04e-ts-first-chain-0.1", "chain": chain,
        "terminal": terminal, "gates": gates,
        "profile": selection.to_dict() if selection is not None else None,
        "network_calls": 0, "teacher_calls": 0, **_CLOSED,
    }


def run_completion_chain(candidate, *, exclusion_table=None):
    return run_chain(COMPLETION, candidate, exclusion_table=exclusion_table)


def run_repair_chain(candidate, *, exclusion_table=None):
    return run_chain(REPAIR, candidate, exclusion_table=exclusion_table)


def _rehearsal_selection(profile):
    selection, _ = _select_profile(profile)
    for chain in _CRITERIA:
        fixture = fixture_candidate(chain, toolchain_version=selection.toolchain_version)
        expected, _ = _select_profile(fixture["profile"])
        if selection == expected:
            return selection
    raise FirstChainError("REPO_BINDING_MISMATCH", "rehearsal requires a registered local package")


def migrate_legacy_rows(legacy_rows, *, profile):
    return rehearsal.migrate_legacy_rows(legacy_rows, selection=_rehearsal_selection(profile))


def export_dry_run(derived_rows, *, profile, release_id, previous_release_id=None):
    return rehearsal.build_dry_run_manifest(
        derived_rows, selection=_rehearsal_selection(profile), release_id=release_id,
        previous_release_id=previous_release_id,
    )


def consume_dry_run_jsonl(jsonl_text, *, profile):
    return rehearsal.consume_dry_run_jsonl(jsonl_text, selection=_rehearsal_selection(profile))


def run_rehearsal(
    legacy_rows, *, profile, release_id, cost_items, declared_cost_totals=None,
    human_review=None, previous_release=None, retraction=None,
):
    """Run P0-06 with the TS binding and record idempotence and JSONL replay."""
    selection = _rehearsal_selection(profile)
    result = rehearsal.run_rehearsal(
        legacy_rows, selection=selection, release_id=release_id, cost_items=cost_items,
        declared_cost_totals=declared_cost_totals, human_review=human_review,
        previous_release=previous_release, retraction=retraction,
    )
    result["ticket"] = "P1-04e"
    result["profile"] = selection.to_dict()
    result["migration_replay"] = None
    result["export_roundtrip"] = None
    first_key = result["migration_content_key"]
    if first_key is not None:
        replay = rehearsal.migrate_legacy_rows(legacy_rows, selection=selection)
        matched = replay["content_key"] == first_key
        result["migration_replay"] = {
            "first_content_key": first_key, "second_content_key": replay["content_key"],
            "status": "PASS" if matched else "REJECT",
            "golden_replay": replay["golden_replay"],
        }
        if not matched:
            result["reasons"].append("MIGRATION_CONTENT_KEY_MISMATCH")
    summary = result["manifest_summary"]
    if summary is not None and (
        result["terminal"] != "REJECT" or not result["stage_errors"]
    ):
        # Round-trip the export as it stood at registration. The ledger's
        # consumption field records the state after any requested retraction.
        exported = rehearsal.build_dry_run_manifest(
            replay["derived_rows"], release_id=release_id, selection=selection,
            previous_release_id=summary["previous_release_id"],
        )
        result["export_roundtrip"] = rehearsal.consume_dry_run_jsonl(
            rehearsal.serialize_dry_run_manifest(exported), selection=selection,
        )
        if result["export_roundtrip"]["status"] != "PASS":
            result["reasons"].append("JSONL_ROUNDTRIP_REJECTED")
    if any(code in result["reasons"] for code in (
        "MIGRATION_CONTENT_KEY_MISMATCH", "JSONL_ROUNDTRIP_REJECTED",
    )):
        result["terminal"] = result["conclusion"] = "REJECT"
    return result
