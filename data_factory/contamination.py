"""Read the frozen contamination table and refuse explicit benchmark sources."""
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
import re

from .common.schema import ROOT, digest

DEFAULT_EXCLUSION_PATH = ROOT / "reports/data_factory/EXCLUSION_v0.1.md"
_TOKEN = re.compile(r"[a-z0-9+-]+")
_BULLET_NAME = re.compile(r"^([A-Za-z][A-Za-z0-9+_.-]*)\b")
_COMMIT = re.compile(r"^[0-9a-f]{7,64}$", re.IGNORECASE)


def _normalize(name):
    value = str(name).strip().lower().rstrip("/")
    value = value.removesuffix(".git")
    return value.rstrip("+")


def _tokens(value):
    normalized = _normalize(value)
    return {token.rstrip("+") for token in _TOKEN.findall(normalized) if token.rstrip("+")}


def _names_from_text(text):
    names = set()
    in_exclusion = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            in_exclusion = line.startswith("## 排除")
            continue
        if not in_exclusion:
            continue
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if not cells:
                continue
            first = re.split(r"[（(]", cells[0], maxsplit=1)[0].strip(" `*_")
            if re.search(r"[A-Za-z]", first):
                names.add(_normalize(first))
            continue
        if line.startswith(("* ", "- ")):
            for part in re.split(r"[/、，,]", line[2:].strip()):
                match = _BULLET_NAME.match(part.strip())
                if match:
                    names.add(_normalize(match.group(1)))
    names.discard("")
    return tuple(sorted(names))


def _commits_from_text(text):
    commits = set()
    in_exclusion = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            in_exclusion = line.startswith("## 排除")
            continue
        if not in_exclusion or not line.startswith("|"):
            continue
        for cell in (item.strip(" `*_") for item in line.strip("|").split("|")):
            if _COMMIT.fullmatch(cell):
                commits.add(cell.lower())
    return tuple(sorted(commits))


@dataclass(frozen=True)
class ExclusionTable:
    """Content-addressed view of the human-owned exclusion list."""

    names: tuple
    sha256: str
    path: str
    commits: tuple = ()

    @classmethod
    def load(cls, path=DEFAULT_EXCLUSION_PATH):
        path = Path(path)
        text = path.read_text(encoding="utf-8")
        return cls(_names_from_text(text), digest(text), str(path), _commits_from_text(text))

    @classmethod
    def from_text(cls, text, *, path="<memory>", sha256=None):
        return cls(_names_from_text(text), sha256 or digest(text), str(path), _commits_from_text(text))

    def matches(self, values):
        found = set()
        for value in values:
            if not isinstance(value, str) or not value.strip():
                continue
            tokens = _tokens(value)
            normalized = _normalize(value)
            for name in self.names:
                if name in tokens or normalized == name or normalized.endswith("/" + name):
                    found.add(name)
            for commit in self.commits:
                if commit == normalized.lower() or commit in tokens:
                    found.add(commit)
        return sorted(found)

    def evidence(self):
        return {"path": self.path, "sha256": self.sha256, "names": list(self.names),
                "commits": list(self.commits)}

    def training_retrieval_gate(self, values: Sequence[Any] = (), *,
                                usage_class: str = "internal",
                                lineage_status: str = "verified",
                                provenance_class: str | None = None,
                                derived_from: Sequence[Any] = ()) -> dict[str, Any]:
        """Fail-closed prefilter for training retrieval.

        This gate is not a formal training permission.  It only rejects known
        exclusions, non-internal classes, benchmark/reserved derivations,
        quarantined lineage and controlled stand-ins before any consumer reads
        candidates.  ``training_eligible`` remains false in every branch.
        """
        reasons: set[str] = set()
        check_values = [item for item in list(values) + list(derived_from)
                        if isinstance(item, str) and item.strip()]
        matched = self.matches(check_values)
        if matched:
            reasons.add("exclusion_table_match")
        if lineage_status != "verified":
            reasons.add("lineage_status_" + str(lineage_status or "unverified"))
        if usage_class != "internal":
            reasons.add("usage_class_not_internal")
            if usage_class == "benchmark_only":
                reasons.add("benchmark_only_training_prohibited")
            elif usage_class == "reserved":
                reasons.add("reserved_training_prohibited")
            elif usage_class in ("quarantine", "unknown"):
                reasons.add("quarantine_or_unknown_training_prohibited")
        if provenance_class:
            tokens = {item.strip().lower() for item in str(provenance_class).split(",") if item.strip()}
            if tokens & {"controlled_standin", "fixture", "mock", "synthetic_standin",
                         "controlled_substitute"}:
                reasons.add("controlled_standin_training_prohibited")
        for item in derived_from:
            if isinstance(item, dict):
                derived_class = item.get("usage_class")
                if derived_class not in (None, "internal"):
                    reasons.add("benchmark_or_reserved_derived_training_prohibited")
                    break
        reason_codes = sorted(reasons)
        return {
            "schema": "minari.contamination-gate/1",
            "scope": "training_retrieval",
            "allowed": not reason_codes,
            "reason_codes": reason_codes,
            "matched_exclusions": matched,
            "exclusion_table_sha256": self.sha256,
            "exclusion_table_ref": "exclusion-table:" + self.sha256,
            "usage_class": usage_class,
            "lineage_status": lineage_status,
            "requires_explicit_authority": True,
            "training_eligible": False,
            "production_enabled": False,
            "formal_export": False,
        }

    def blocks_training_retrieval(self, values: Sequence[Any] = (), *,
                                  usage_class: str = "internal",
                                  lineage_status: str = "verified",
                                  provenance_class: str | None = None,
                                  derived_from: Sequence[Any] = ()) -> bool:
        return not self.training_retrieval_gate(
            values, usage_class=usage_class, lineage_status=lineage_status,
            provenance_class=provenance_class, derived_from=derived_from,
        )["allowed"]


def structured_identities(*values):
    """Collect only caller-selected provenance fields, never free-form rationale text."""
    result = []
    for value in values:
        if isinstance(value, str):
            result.append(value)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                result.extend(structured_identities(item))
        elif isinstance(value, dict):
            for key in ("repo", "commit", "path", "source", "id", "candidate_ref", "target_ref",
                        "lineage", "clone_hashes", "task_family"):
                if key in value:
                    result.extend(structured_identities(value[key]))
    return result
