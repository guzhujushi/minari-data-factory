"""C7 factory-teacher proposal and offline construction Runtime."""

import ast
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
import importlib.util
from pathlib import Path
import re
import symtable
import textwrap
from typing import Mapping, Protocol

from jsonschema import Draft202012Validator, ValidationError

from . import incompleteness as c6
from . import real_repo_fim as fim
from .common.schema import ROOT, canonical, digest, parse
from .common.storage import safe
from .contamination import ExclusionTable
from .real_repo_teacher import guard_public_projection
from .recursive_production import SourceGrant

VERSION = "minari.task-constructor/1"
RULES = (c6.VERSION, VERSION)
MARKER = "Implement the requested behavior."
KEY = {"type": "string", "pattern": r"^[A-Za-z_]\w*$"}
COMMIT = {"type": "string", "pattern": "^[0-9a-f]{40}$"}
LINE = {"type": "integer", "minimum": 1}
SPLITS = ("train", "validation", "test")
SHAPES = c6.SHAPES[:-1]
RULES_SCHEMA = {"type": "array", "items": {"enum": list(RULES)}, "minItems": 2, "maxItems": 2,
                "uniqueItems": True}
VERSION_SCHEMA = {"const": VERSION}


def checked_rules(value, *, entry, required=False):
    """Validate inbound rule/version fields instead of trusting self-stamped output."""
    if not isinstance(value, Mapping):
        if required:
            raise CannotConstruct(f"{entry} requires inbound rules and version")
        return
    has_any = "rules" in value or "version" in value
    if required and not has_any:
        raise CannotConstruct(f"{entry} requires inbound rules and version")
    if "rules" in value:
        try:
            checked(RULES_SCHEMA, value["rules"])
        except ValidationError as error:
            raise CannotConstruct(f"{entry} rules fail the inbound schema gate") from error
        if list(value["rules"]) != list(RULES):
            raise CannotConstruct(f"{entry} rules do not match the frozen constructor rules")
    if "version" in value:
        try:
            checked(VERSION_SCHEMA, value["version"])
        except ValidationError as error:
            raise CannotConstruct(f"{entry} version fails the inbound schema gate") from error
        if value["version"] != VERSION:
            raise CannotConstruct(f"{entry} version is not the active constructor version")
    if required and ("rules" not in value or "version" not in value):
        raise CannotConstruct(f"{entry} requires both rules and version")


def array(items, **options):
    return {"type": "array", "items": items, "uniqueItems": True, **options}


LOCATOR = c6.closed({"module": c6.TEXT, "symbol": KEY})
EDGE = c6.closed({"caller": LOCATOR, "callee": LOCATOR})
REGION_BASE = LOCATOR["properties"]
REGION = {"oneOf": [
    c6.closed({**REGION_BASE, "scope": {"const": "micro_region"}, "start_line": LINE, "end_line": LINE}),
    c6.closed({**REGION_BASE, "scope": {"const": "function_body"}}),
    c6.closed({**REGION_BASE, "scope": {"const": "function_body"},
               "history": c6.closed({"parent_commit": COMMIT})}),
]}
PROPOSAL = {"oneOf": [
    c6.closed({"status": c6.choice("REFUSED", c6.UNKNOWN), "reason": c6.TEXT}),
    c6.closed({"status": {"const": "PROPOSED"}, "objective": c6.TEXT,
               "workspace_modules": array(c6.TEXT, minItems=1),
               "regions": array(REGION, minItems=1), "dependencies": array(EDGE)}),
]}
SOURCE = c6.closed({
    "repo": c6.TEXT, "lineage_repo": c6.TEXT, "commit": COMMIT, "language": c6.TEXT, "license": c6.TEXT,
    "modules": array(c6.TEXT, minItems=1), "review_note": c6.TEXT,
})
CHECK = c6.closed({"verdict": c6.choice("PASS", "FAIL", c6.UNKNOWN),
                   "observations": c6.TEXT}, required=["verdict"])
CHECK["allOf"] = [{
    "if": {"properties": {"verdict": {"enum": ["PASS", "FAIL"]}}},
    "then": {"required": ["observations"]},
}]
REVIEW = {"oneOf": [
    c6.closed({"status": c6.choice("REFUSED", c6.UNKNOWN), "reason": c6.TEXT}),
    c6.closed({
        "status": {"const": "APPROVED"}, "requirements": c6.TEXT,
        "semantic": c6.choice("local_contract", "needs_formalization"),
        "context": c6.choice("sufficient", "missing", c6.UNKNOWN),
        "atomicity": c6.choice("atomic", "non_atomic", c6.UNKNOWN),
        "reason": c6.TEXT, "requested_fact": c6.TEXT,
    }, required=["status", "requirements", "semantic", "context", "atomicity", "reason"]),
]}
REVIEW["oneOf"][1]["allOf"] = [{
    "if": {"properties": {"context": {"const": "missing"}}},
    "then": {"required": ["requested_fact"]},
    "else": {"not": {"required": ["requested_fact"]}},
}]
ESTIMATE = c6.or_unknown(c6.closed({"value": c6.choice(*c6.LEVELS), "rubric": c6.TEXT}))
MEASUREMENT = c6.or_unknown(c6.closed({
    "run_ref": c6.REF, "rubric_ref": c6.REF, "evidence_ref": c6.REF,
    "value": c6.choice(*c6.LEVELS, c6.UNKNOWN),
    "result": c6.choice("PASS", "FAIL", c6.UNKNOWN),
    "elapsed_seconds": {"type": "number", "minimum": 0},
    "provider_usage": c6.or_unknown(c6.closed({
        "input_tokens": {"type": "integer", "minimum": 0},
        "output_tokens": {"type": "integer", "minimum": 0},
    })),
}))
PUBLIC = c6.closed({"requirements": c6.TEXT, "files": {
    "type": "object", "minProperties": 1, "additionalProperties": {"type": "string"},
}})


class ConstructorTeacher(Protocol):
    """Factory-side API adapter contract. This Runtime accepts an offline substitute."""

    def __call__(self, request: dict, *, response_schema: dict) -> dict: ...


class CannotConstruct(ValueError):
    """A proposed construction failed a mechanical check."""


def checked(schema, value):
    Draft202012Validator(schema).validate(value)
    return value


def _location(location):
    return location["module"], location["symbol"]


def _read_source(repo_root, commit, path):
    fim._safe_relative(path)
    parts = Path(path).parts
    if (Path(path).suffix != ".py" or not all(part.isidentifier() for part in (*parts[:-1], Path(path).stem))
            or any(
        part.startswith(".") or part.casefold() in {"test", "tests", "fixtures", "__pycache__"}
        or re.search(r"credential|secret|password|token|oracle|^test_|_test[.]py$", part, re.I)
        for part in parts
    )):
        raise CannotConstruct("module outside the reviewed Python source boundary")
    entry = fim._git_text(repo_root, "ls-tree", commit, "--", path)
    if not entry.startswith(("100644 blob ", "100755 blob ")):
        raise CannotConstruct("source must be a regular tracked file")
    return safe(fim.cp.git_show(repo_root, commit, path))


def _history_inventory(repo_root, commit, files, exclusion):
    try:
        parent = fim._direct_parent(repo_root, commit)
    except fim.FIMReject as error:
        if error.code == "missing_parent_commit":
            return []
        raise
    if exclusion.matches([parent]):
        return []
    changed = fim._git_bytes(repo_root, "diff-tree", "--no-commit-id", "-r", "--name-only", "-z",
                             parent, commit, "--", *files).decode("utf-8").split("\0")
    return [{"parent_commit": parent, "changed_modules": sorted(path for path in changed if path in files)}]


def _identity(entry):
    return _location(entry["caller"]), _location(entry["callee"])


def _local_calls(body):
    pending = list(body)
    while pending:
        node = pending.pop()
        # Nested scopes and comprehensions have their own name resolution.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                             ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            yield node
        pending.extend(ast.iter_child_nodes(node))


def _observed_edges(files):
    """Resolve direct calls in unambiguous module and function bindings."""
    trees = {path: ast.parse(code) for path, code in files.items()}
    modules = {}
    for path in files:
        name = path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
        if name in modules:
            raise CannotConstruct("ambiguous module identity")
        modules[name] = path
    known = {(path, name) for path, tree in trees.items()
             for name, node in fim.cp._walk_functions(tree)
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and "." not in name}
    edges = set()
    for path, tree in trees.items():
        table = symtable.symtable(files[path], path, "exec")
        counts = Counter(name for statement in tree.body for name in _bindings(statement))
        bindings = {name: (path, name) for file, name in known if file == path}
        package = path.removesuffix(".py").replace("/", ".").rpartition(".")[0]
        for statement in tree.body:
            if isinstance(statement, ast.ImportFrom):
                try:
                    module = importlib.util.resolve_name("." * statement.level + (statement.module or ""), package)
                except ImportError:
                    continue
                if module in modules:
                    for alias in statement.names:
                        bindings[alias.asname or alias.name] = (modules[module], alias.name)
        for name, node in fim.cp._walk_functions(tree):
            if "." in name or counts[name] != 1:
                continue
            scope, = [child for child in table.get_children()
                      if child.get_name() == name and child.get_lineno() == node.lineno]
            for call in _local_calls(node.body):
                called = call.func.id
                if (called in bindings and counts[called] == 1 and called in scope.get_identifiers()
                        and scope.lookup(called).is_global() and bindings[called] in known):
                    edges.add(((path, name), bindings[called]))
    return edges


def _bindings(statement):
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [statement.name]
    return [child.id for child in ast.walk(statement)
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store)] + [
        alias.asname or alias.name.split(".")[0] for child in ast.walk(statement)
        if isinstance(child, (ast.Import, ast.ImportFrom)) for alias in child.names
    ]


def _restore(files, regions):
    restored = dict(files)
    for entry in reversed(regions):
        path = entry["module"]
        restored[path] = fim.restore_masked_region(restored[path], entry["patch"])
    return restored


def _mask(repo_root, repo, commit, files, proposal, *, lineage=True):
    masked = dict(files)
    regions = []
    occupied = set()
    for region in proposal["regions"]:
        path, symbol = _location(region)
        if path not in masked or (path, symbol) in occupied:
            raise CannotConstruct("unreviewed module or repeated symbol")
        occupied.add((path, symbol))
        original, current = files[path], masked[path]
        _, source_node = fim.cp.find_definition(original, symbol)
        _, node = fim.cp.find_definition(current, symbol)
        first = fim._docstring_node(node)
        body = node.body[1:] if first else node.body
        if not body or body[0].lineno <= node.lineno:
            raise CannotConstruct("mask must preserve the definition and its contract")
        pair = None
        if any(isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                 ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal))
               for stmt in body for item in ast.walk(stmt)):
            raise CannotConstruct("function contains definitions or structural bindings")
        if "history" in region:
            parent = region["history"]["parent_commit"]
            previous = _read_source(repo_root, parent, path)
            pair = fim._history_pair(repo_root, parent, commit, path, symbol=symbol)
            _, old_node = fim.cp.find_definition(previous, symbol)
            _, old_patch, _, _ = fim._mask_function_body(previous, symbol, MARKER)
            _, patch, _, _ = fim._mask_function_body(current, symbol, MARKER)
            if (pair["status"] != "paired" or fim.cp.function_signature(node) != fim.cp.function_signature(old_node)
                    or patch["target"] == old_patch["target"]):
                raise CannotConstruct("history does not supply a compatible changed body")
            if ast.dump(fim._docstring_node(node) or ast.Constant(None)) != ast.dump(
                fim._docstring_node(old_node) or ast.Constant(None)
            ):
                raise CannotConstruct("history changed the documented contract")
            patch["marker"] = old_patch["target"]
            patch["masked"] = patch["prefix"] + patch["marker"] + patch["suffix"]
            span = [body[0].lineno, node.end_lineno]
        elif region["scope"] == "function_body":
            _, patch, _, _ = fim._mask_function_body(current, symbol, MARKER)
            span = [body[0].lineno, node.end_lineno]
        else:
            start = region["start_line"] + node.lineno - source_node.lineno
            end = region["end_line"] + node.lineno - source_node.lineno
            indexes = [i for i, stmt in enumerate(body) if stmt.lineno == start]
            ends = [i for i, stmt in enumerate(body) if stmt.end_lineno == end]
            if not indexes or not ends or indexes[0] > ends[-1] or (start, end) == (
                body[0].lineno, node.end_lineno
            ):
                raise CannotConstruct("micro mask must select a proper sequence of complete body statements")
            patch = fim.mask_region(current, start, end, MARKER,
                                    replacement_prefix=f"raise NotImplementedError({MARKER!r})")
            span = [start, end]
        if patch["masked"] == current or not patch["target"].strip():
            raise CannotConstruct("mask has no effective edit")
        _, masked_node = fim.cp.find_definition(patch["masked"], symbol)
        if fim.cp.function_signature(masked_node) != fim.cp.function_signature(source_node):
            raise CannotConstruct("mask changed function signature")
        original_span = [line - node.lineno + source_node.lineno for line in span]
        regions.append({**region, "span": original_span, "patch": patch, "history_pair": pair,
                        "lineage": fim._lineage_group_id(repo_root, repo, commit, path, symbol) if lineage else None})
        masked[path] = patch["masked"]
    if _restore(masked, regions) != files:
        raise CannotConstruct("restored files differ from pinned source")
    for path, source in masked.items():
        compile(source, path, "exec")
    return masked, regions


def _tokens(source):
    # Match formatting-insensitive fragments in paths, comments and documentation too.
    return re.findall(r"\w+|[^\w\s]", source.casefold())


def _guard(public, expected, regions):
    checked(PUBLIC, public)
    if public != expected:
        raise CannotConstruct("public projection differs from reviewed masked workspace")
    visible = [_tokens(value) for value in (
        public["requirements"], *public["files"], *public["files"].values(),
    )]
    for region in regions:
        patch = region["patch"]
        old = set(textwrap.dedent(patch["marker"]).splitlines()) if region["history_pair"] else set()
        if not region["history_pair"]:
            guard_public_projection(public, {"task_id": "c7", "task_kind": "completion"},
                                    {"target_text": patch["target"]})
        for line in textwrap.dedent(patch["target"]).splitlines():
            needle = _tokens(line)
            if not needle or line in old:
                continue
            for tokens in visible:
                if any(tokens[index:index + len(needle)] == needle
                       for index in range(len(tokens) - len(needle) + 1)):
                    raise CannotConstruct("concealed source fragment appears in public projection")


def _dependency_receipt(files, proposal):
    observed = _observed_edges(files)
    if {_identity(edge) for edge in proposal["dependencies"]} - observed:
        raise CannotConstruct("claimed dependency is absent from pinned source")
    locations = {_location(region) for region in proposal["regions"]}
    connected = {min(locations)}
    while True:
        neighbors = {end for edge in observed for start, end in (edge, edge[::-1])
                     if start in connected and end in locations}
        if neighbors <= connected:
            break
        connected.update(neighbors)
    if connected != locations:
        raise CannotConstruct("selected symbols have no verified connected dependency")
    return {"observed_direct_calls": sorted(observed), "claimed": proposal["dependencies"]}


class TaskConstructor:
    """Execute one isolated factory proposal and retain its audit trail."""

    def __init__(self, audit_store, *, offline_teacher: ConstructorTeacher, evaluate, review, estimate=None,
                 review_requirements=None):
        self.audit = audit_store
        self.teacher = offline_teacher
        self.evaluate = evaluate
        self.review = review
        self.estimate = estimate
        if review_requirements is not None and (review_requirements is review or review_requirements is offline_teacher):
            raise ValueError("requirement review must be separate from construction")
        self.review_requirements = review_requirements

    def construct(self, attempt_id, *, repo_root, source, target, training_role, distribution,
                  existing_assignments=(), rules=None, version=None):
        checked(SOURCE, source)
        inbound = {}
        if isinstance(distribution, Mapping):
            for key in ("rules", "version"):
                if key in distribution:
                    inbound[key] = distribution[key]
        if rules is not None:
            inbound["rules"] = rules
        if version is not None:
            inbound["version"] = version
        if inbound:
            checked_rules(inbound, entry="construct.distribution", required=False)
            if "rules" in inbound and "version" not in inbound:
                raise CannotConstruct("construct distribution supplies rules without version")
            if "version" in inbound and "rules" not in inbound:
                raise CannotConstruct("construct distribution supplies version without rules")
        checked(c6.choice(*c6.LEVELS, c6.UNKNOWN), target)
        checked(c6.choice(*c6.ROLES, "Retriever", "Quality", "Alignment"), training_role)
        repo = fim._normalized_repo(source["repo"])
        lineage_repo = fim._normalized_repo(source["lineage_repo"])
        if any(not re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", name)
               for name in (repo, lineage_repo)):
            raise CannotConstruct("canonical reviewed repository identity required")
        key = "c7:" + digest(attempt_id)
        exclusion = ExclusionTable.load()
        license_policy = parse((ROOT / "configs/real_repo_fim_20261226.json").read_text())
        license_result = fim.classify_license(
            source["license"], allowed_spdx=license_policy["allowed_spdx"],
            hard_block_terms=license_policy["hard_block_terms"],
            blocked_decisions=license_policy["blocked_license_decisions"],
        )
        common = {"version": VERSION, "rules": list(RULES), "attempt_id": attempt_id,
                  "source_kind": "offline_fixture", "source_ref": self.audit.artifact(source),
                  "source_screen_ref": self.audit.artifact({
                      "license_result": license_result, "exclusion_digest": exclusion.sha256,
                  }), **c6.BOUNDARY}
        if self.audit.append("quarantine", key, {**common, "stage": "started"}) == "duplicate":
            raise CannotConstruct("attempt identity already used")
        evidence = {}

        def finish(status, reason):
            result = {**common, **evidence, "stage": "finished", "status": status, "reason": reason}
            result_ref = self.audit.artifact(result)
            self.audit.append("quarantine", key + ":result", {"result_ref": result_ref, **c6.BOUNDARY})
            return result_ref

        if (license_result["decision"] != "allowed" or exclusion.matches(
            [repo, lineage_repo, source["commit"], *source["modules"]]
        )):
            return finish("REFUSED", "source_permission_or_exclusion")
        if source["language"].casefold() != "python":
            return finish(c6.UNKNOWN, "language_builder_unavailable")

        try:
            commit = source["commit"]
            inventory = {path: _read_source(repo_root, commit, path) for path in source["modules"]}
            history_candidates = _history_inventory(repo_root, commit, inventory, exclusion)
            request = {
                "role": "factory_task_constructor", "version": VERSION, "rules": list(RULES),
                "instructions": (
                    "Propose edits against the reviewed source inventory and an engineering objective. "
                    "Use original locators and actual dependencies. History must name the real first parent. "
                    "Distribution is advisory. Refuse or return UNKNOWN if evidence is insufficient."
                ),
                "target_difficulty": target, "training_role": training_role,
                "distribution": distribution, "source": source, "original_files": inventory,
                "history_candidates": history_candidates,
            }
            evidence["request_ref"] = self.audit.artifact(request)
            proposal = self.teacher(deepcopy(request), response_schema=deepcopy(PROPOSAL))
            evidence["proposal_ref"] = self.audit.artifact(proposal)
            checked(PROPOSAL, proposal)
            if proposal["status"] != "PROPOSED":
                return finish(proposal["status"], "teacher_declined")
            parents = [region["history"]["parent_commit"] for region in proposal["regions"] if "history" in region]
            if exclusion.matches(parents):
                return finish("REFUSED", "history_source_excluded")
            if set(proposal["workspace_modules"]) - inventory.keys():
                raise CannotConstruct("workspace includes an unreviewed module")
            files = {path: inventory[path] for path in proposal["workspace_modules"]}
            dependencies = _dependency_receipt(files, proposal)
            masked, regions = _mask(repo_root, repo, commit, files, proposal)
            scope = [{"module": row["module"], "symbol": row["symbol"], "scope": row["scope"]}
                     for row in regions]
            pair = next((row["history_pair"] for row in regions if row["history_pair"]), {})
            evidence["construction_ref"] = self.audit.artifact({
                "regions": regions, "source_metadata": [
                    fim._source_metadata(repo_root, repo, commit, path, content) for path, content in files.items()
                ], "dependencies": dependencies, "pair": pair, "restored_exactly": True,
                "masked_digests": {path: digest(code) for path, code in masked.items()},
            })
            fingerprints = {name: digest(code) for name, code in files.items()}
            review = checked(REVIEW, self.review(deepcopy({
                "proposal": proposal, "masked_files": masked, "original_files": inventory,
                "dependencies": dependencies,
            })))
            evidence["review_ref"] = self.audit.artifact(review)
            if review["status"] != "APPROVED":
                return finish(review["status"], "independent_review_declined")
            public = {"requirements": review["requirements"], "files": masked}
            _guard(public, {"requirements": review["requirements"], "files": masked}, regions)
            if self.review_requirements is not None:
                from .requirement_origin import REVIEW_CHECKS
                requirement_review = checked(c6.closed({
                    "reviewer": c6.TEXT, "checks": c6.closed({key: CHECK for key in REVIEW_CHECKS}),
                }), self.review_requirements(deepcopy({
                    "public": public, "source": source, "original_files": files,
                })))
                evidence["requirement_review_ref"] = self.audit.artifact({
                    **requirement_review, "requirements_ref": digest(public["requirements"]),
                    "source_ref": common["source_ref"],
                })
                if (requirement_review["reviewer"] == "c7_requirement_originator" or any(
                        check["verdict"] != "PASS" for check in requirement_review["checks"].values()
                )):
                    return finish("REFUSED", "independent_requirements_not_established")
            estimate = c6.UNKNOWN if self.estimate is None else checked(ESTIMATE, self.estimate(deepcopy(public)))
            evidence["estimate_ref"] = self.audit.artifact({"subject": digest(public), "estimate": estimate})
            checks = {}
            workspaces = {"original": files, "masked": masked, "restored": _restore(masked, regions)}
            if len(regions) > 1:
                for index, region in enumerate(proposal["regions"]):
                    isolated, _ = _mask(repo_root, repo, commit, files, {"regions": [region]}, lineage=False)
                    workspaces[f"isolated_region_{index}"] = isolated
            for stage, workspace in workspaces.items():
                result = checked(CHECK, self.evaluate(deepcopy(workspace)))
                checks[stage] = {"input_digests": {name: digest(code) for name, code in workspace.items()},
                                 **result}
            evidence["verification_ref"] = self.audit.artifact({
                "checks": checks, "original_digests": fingerprints, "source_kind": "offline_fixture",
            })
            if any(check["verdict"] == c6.UNKNOWN for check in checks.values()):
                return finish(c6.UNKNOWN, "independent_check_inconclusive")
            if any(check["verdict"] != ("PASS" if stage in ("original", "restored") else "FAIL")
                   for stage, check in checks.items()):
                return finish("REFUSED", "expected_behavior_not_demonstrated")
            group = digest({"repository_lineage": lineage_repo})
            self.audit.append("quarantine", "c7-lineage:" + digest(repo),
                              {"repo": repo, "lineage_group": group, **c6.BOUNDARY})
            prior = set()
            for row in existing_assignments:
                if row["lineage_group"] == group:
                    checked(c6.choice(*SPLITS), row["split"])
                    prior.add(row["split"])
            if len(prior) > 1:
                return finish("REFUSED", "historical_lineage_split_conflict")
            assignment = fim.assign_groups([{
                "record_id": attempt_id, "source_group_id": group, "split": next(iter(prior), None),
            }])["records"][attempt_id]
            self.audit.append("quarantine", "c7-split:" + group,
                              {"lineage_group": group, "split": assignment["split"], **c6.BOUNDARY})
            mask_receipt = {"regions": scope, "pair": {
                key: pair[key] for key in ("status", "actual_modification", "direct_parent") if key in pair
            }}
            assessment, route_evidence = self._assess(
                mask_receipt, review, target, estimate, all(row["scope"] == "function_body" and "history" not in row
                                                  for row in regions),
            )
            evidence.update(language=source["language"], public_ref=self.audit.artifact(public),
                            mask_receipt=mask_receipt, route_evidence=route_evidence, assessment=assessment,
                            shape=c6.mask_observation(mask_receipt, digest(mask_receipt)),
                            scope_shape=c6.mask_observation({"regions": scope}, digest(mask_receipt)),
                            history=bool(pair), lineage_group=group, split=assignment["split"],
                            measurements={key: checked(MEASUREMENT, c6.UNKNOWN)
                                          for key in ("teacher_measured", "student_measured")})
            return finish("CONSTRUCTED", "offline_checks_complete")
        except (ValidationError, ValueError, OSError, SyntaxError) as error:
            reason = "proposal_or_evidence_invalid"
            if isinstance(error, CannotConstruct):
                reason = str(error)
            return finish("REFUSED", reason)

    def _assess(self, mask, review, target, estimate, body_missing):
        def item(value, source, evidence, **extra):
            return {"value": value, "source": source, "evidence_ref": digest(evidence), **extra}

        observations = {}
        pieces = {}

        def add(field, value, source, note, **extra):
            if value != c6.UNKNOWN:
                pieces[field] = note
                observations[field] = item(value, source, note, **extra)

        add("completion", "implementation_missing" if body_missing else "partial", "mask_scope", mask)
        add("semantic", review["semantic"], "reviewed_contract", {"review": "offline"},
            requirement_origin=c6.UNKNOWN)
        context = review["context"]
        add("context", context, "context_inventory", {"review": "offline"},
            **({"requested_fact": review["requested_fact"]} if context == "missing" else {}))
        # The checked behavioral pair exercises the reviewed workspace. An
        # independent context review is needed before calling its scope closed.
        add("dependency", "closed" if context == "sufficient" else c6.UNKNOWN,
            "dependency_graph", {"review": "offline", "behavior_probe": "PASS_FAIL_PASS"})
        add("atomicity", review["atomicity"], "atomicity_check", {"review": "offline"})
        add("target", target, "operator_target", {"target": target})
        if estimate != c6.UNKNOWN:
            rubric = {"rubric": estimate["rubric"]}
            pieces["rubric"] = rubric
            add("estimated", estimate["value"], "difficulty_rubric", {"review": "offline"},
                rubric_ref=digest(rubric))
        return c6.assess(observations), pieces

    def start_offline(self, runtime, result_ref, *, task_id, root):
        """Bind checked public files to C2 and audit-only observations to C6."""
        peer = runtime.store.root
        if (runtime.source_kind != "offline_http_fixture" or self.audit.root == peer
                or self.audit.root in peer.parents or peer in self.audit.root.parents):
            raise CannotConstruct("separate stores and offline Runtime required")
        result = self.audit.read(result_ref)
        checked_rules(result, entry="start_offline.result", required=True)
        if result.get("version") != VERSION or list(result.get("rules", ())) != list(RULES):
            raise CannotConstruct("construction result rules/version differ from active contract")
        link = self.audit.get("quarantine", "c7:" + digest(result["attempt_id"]) + ":result")
        if link is None or link["result_ref"] != result_ref or result["status"] != "CONSTRUCTED":
            raise CannotConstruct("no accepted construction receipt")
        public = self.audit.read(result["public_ref"])
        construction = self.audit.read(result["construction_ref"])
        if {path: digest(code) for path, code in public["files"].items()} != construction["masked_digests"]:
            raise CannotConstruct("public files differ from verified masked digests")
        review = self.audit.read(result["review_ref"])
        _guard(public, {"requirements": review["requirements"], "files": public["files"]},
               construction["regions"])
        # Root prose and caller-selected task identity also reach the role wire.
        root_snapshot = asdict(root)
        extra = canonical([root_snapshot, task_id])
        root_projection = {**public, "requirements": public["requirements"] + "\n" + extra}
        _guard(root_projection, root_projection, construction["regions"])
        if result["assessment"]["context"] != c6.UNKNOWN:
            fact = result["assessment"]["context"].get("requested_fact")
            if fact:
                fact_projection = {**public, "requirements": public["requirements"] + "\n" + fact}
                _guard(fact_projection, fact_projection, construction["regions"])
        for evidence in result["route_evidence"].values():
            runtime.store.artifact(evidence)
        observations = {key: item for key, item in result["assessment"].items()
                        if key != "difficulty" and item != c6.UNKNOWN}
        observations.update({key: result["assessment"]["difficulty"][key] for key in ("target", "estimated")
                             if result["assessment"]["difficulty"][key] != c6.UNKNOWN})
        packet = checked(c6.PACKET, {
            "task_id": task_id, "root_ref": digest(root_snapshot),
            "requirements_ref": digest(public["requirements"]), "language": result["language"],
            "shape": result["shape"], "observations": observations, "l0_advice": c6.UNKNOWN,
        })
        runtime.store.artifact(result["mask_receipt"])
        source = self.audit.read(result["source_ref"])
        if "requirement_review_ref" in result:
            from . import requirement_origin
            independent = self.audit.read(result["requirement_review_ref"])
            if (independent["requirements_ref"] != digest(public["requirements"])
                    or independent["source_ref"] != result["source_ref"]):
                raise CannotConstruct("requirement review is for a different source version")
            runtime.store.artifact(source)
            review_ref = requirement_origin.record_review(
                runtime.store, reviewer=independent["reviewer"], requirements_ref=independent["requirements_ref"],
                source_ref=independent["source_ref"], checks={
                    key: {"verdict": item["verdict"], "observation": "C7 audit evidence " + digest(item)}
                    for key, item in independent["checks"].items()
                },
            )
            origin, observations = requirement_origin.freeze(
                runtime.store, task_id=task_id, language=result["language"],
                requirements=public["requirements"], level="R2", purpose="synthetic_task",
                source_ref=result["source_ref"], source_kind="offline_fixture",
                originator="c7_requirement_originator", review_ref=review_ref,
                construction_ref=runtime.store.artifact({
                    "audit_store_result_digest": result_ref,
                    "audit_trace_digests": {key: result[key] for key in (
                        "request_ref", "proposal_ref", "construction_ref", "review_ref",
                        "requirement_review_ref", "verification_ref",
                    )}, **c6.BOUNDARY,
                }), observations=observations,
            )
            packet.update(requirement_record_ref=origin, observations=observations)

        def grant(content, roles):
            ref = runtime.store.artifact(content)
            identities = sorted({source["repo"], source["lineage_repo"], source["commit"]})
            license_evidence_ref = runtime.store.artifact({
                "kind": "source_license_evidence", "content_ref": ref,
                "license": source["license"], "decision": "allowed", "identities": identities,
            })
            contamination_evidence_ref = runtime.store.artifact({
                "kind": "source_contamination_evidence", "content_ref": ref, "status": "clean",
                "matches": [], "exclusion_table_sha256": ExclusionTable.load().sha256,
                "identities": identities,
            })
            permission_receipt_ref = runtime.store.artifact({
                "kind": "source_permission_receipt", "task_id": task_id, "content_ref": ref,
                "permission": "teacher_context", "resource": "project", "roles": list(roles),
            })
            review_ref = runtime.store.artifact({
                "task_id": task_id, "content_ref": ref, "identities": identities,
                "license": source["license"], "license_evidence_ref": license_evidence_ref,
                "contamination": "clean", "contamination_evidence_ref": contamination_evidence_ref,
                "permission": "teacher_context", "permission_receipt_ref": permission_receipt_ref,
                "roles": list(roles), "resource": "project",
            })
            return SourceGrant(ref, review_ref)

        runtime.start(task_id, root, requirements=public["requirements"],
                      task_source=grant(public["requirements"], c6.ROLES),
                      artifact_grants=(grant({"files": public["files"]}, ("L1", "L2", "L3")),),
                      routing_source=grant(packet, c6.ROLES))
        self.audit.append("quarantine", "c7-handoff:" + digest([runtime.run_id, task_id]), {
            "result_ref": result_ref, "task_id": task_id, "run_id": runtime.run_id,
            "packet_digest": digest(packet), **c6.BOUNDARY,
        })


def reassess_targets(manifests, assessments):
    """Reconcile the historical plans against the immutable C6 assessment batch."""
    manifests = list(manifests)
    current = c6.backfill(manifests)
    saved = [parse(line) for line in Path(assessments).read_text().splitlines()]
    if current != saved:
        raise CannotConstruct("C6 historical assessment differs from its source targets")
    by_id = {}
    for manifest in manifests:
        document = parse(Path(manifest).read_text())
        for row in document["targets"]:
            by_id[document["language"], row["id"]] = row
    return [{
        **row, "historical_source": {
            "repo": by_id[row["language"], row["task_id"]]["repo"],
            "target_record_digest": digest(by_id[row["language"], row["task_id"]]),
        }, "status": "PRESERVED_TARGET",
        "actual_shape": c6.UNKNOWN, "split": c6.UNKNOWN,
        "missing": ["reviewed_mask", "dependency_receipt", "behavioral_verification", "lineage_split"],
        "rules": list(RULES),
    } for row in current]


def distribution_report(results, *, languages, soft_targets=None, joint_targets=None):
    """Keep history overlap and scope visible; weights never decide construction."""
    languages = sorted({language.casefold() for language in languages})
    targets = {language: {} for language in languages}
    for language, weights in (joint_targets or {}).items():
        language = language.casefold()
        if language not in targets:
            raise ValueError("joint target language must be monitored")
        c6.distribution([], soft_targets=weights)
        targets[language] = weights
    rows = [row for row in results if row["status"] == "CONSTRUCTED"]
    scope = c6.distribution([{"language": row["language"].casefold(), "shape": row["scope_shape"]}
                             for row in rows])
    primary = c6.distribution([{"language": row["language"].casefold(), "shape": row["shape"]}
                               for row in rows], soft_targets=soft_targets)
    languages = sorted(set(languages) | {row["language"].casefold() for row in rows})
    actual, joint_bias, missing, dimensions = {}, {}, {}, {}
    for language in languages:
        base = scope["shape_by_language"].get(language, dict.fromkeys((*c6.SHAPES, c6.UNKNOWN), 0))
        matching = [row for row in rows if row["language"].casefold() == language]
        actual[language] = {**base, "git_revert": sum(row["history"] for row in matching)}
        missing[language] = [shape for shape in c6.SHAPES if not actual[language][shape]]
        joint_bias[language] = {
            shape: actual[language][shape] / len(matching) - target
            for shape, target in targets.get(language, {}).items()
        } if matching else {shape: c6.UNKNOWN for shape in targets.get(language, {})}
        dimensions[language] = {
            key: dict(Counter(c6.value(row["assessment"][key]) for row in matching))
            for key in c6.DIMENSIONS[:-1]
        }
        dimensions[language]["difficulty"] = {
            key: dict(Counter(c6.value(row["assessment"]["difficulty"][key]) for row in matching))
            for key in c6.DIFFICULTIES
        }
    # Per-scope share and history incidence use unique constructed tasks as the denominator.
    target_delta = {shape: sum(cells[shape] for cells in actual.values()) / len(rows) - target
                    if rows else c6.UNKNOWN for shape, target in (soft_targets or {}).items()}
    return {"version": VERSION, "rules": list(RULES), "total": len(rows), "primary_c6": primary,
            "statuses": dict(Counter(row["status"] for row in results)),
            "shape_by_language": actual, "missing_cells": missing, "joint_targets": targets,
            "joint_share_minus_target": joint_bias, "share_minus_target": target_delta,
            "history_by_scope": {language: dict(Counter(c6.value(row["scope_shape"]) for row in rows
                                 if row["history"] and row["language"].casefold() == language))
                                 for language in languages},
            "dimensions_by_language": dimensions, **c6.BOUNDARY}


def expansion_plan(report, *, supported_languages):
    """Present real gaps to an operator even when no corresponding adapter exists."""
    if not isinstance(report, Mapping):
        raise CannotConstruct("expansion report must be an object")
    checked_rules(report, entry="expansion_plan.report", required=True)
    if report.get("version") != VERSION or list(report.get("rules", ())) != list(RULES):
        raise CannotConstruct("expansion report rules/version differ from active contract")
    supported = {language.casefold() for language in supported_languages}
    return {"rules": list(RULES), "requests": [{
        "language": language, "seek_shapes": shapes, "builder_available": language in supported,
        "joint_share_minus_target": report["joint_share_minus_target"][language],
    } for language, shapes in report["missing_cells"].items() if shapes], **c6.BOUNDARY}
