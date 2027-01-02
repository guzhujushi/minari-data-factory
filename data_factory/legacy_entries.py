"""Central isolation labels and production refusal for legacy entries.

The C1 fixed-template/research entry points remain useful as historical or
research controls.  They are not production or training entries.  This module
centralises the uniform ``fixed_template_control`` boundary and refuses a
production invocation before any store/network side effect.
"""

import sys

from .common.schema import digest

FIXED_TEMPLATE_ENTRIES = (
    "rd09_trial",
    "expansion_trial",
    "trial7_runner",
    "trial7_supplement",
    "lw_d_batch",
    "teacher_batch",
    "l2_ndt_experiment",
    "l2_gap_experiment",
    "l2_ablation",
    "bidirectional_experiment",
    "layered_contrast",
    "layered_contrast_expand",
    "reasoning_teacher",
    "d2_pilot",
    "teacher_experiment_v013",
    "real_repo_teacher",
    "repair_teacher",
    "workspace_batch",
    "workspace_experiment",
    "core02a_smoke",
    "teacher_trials",
)

BOUNDARY = {
    "source_kind": "fixed_template_control",
    "training_eligible": False,
    "production_enabled": False,
    "formal_export": False,
}


def legacy_boundary(entry):
    """Return the closed boundary for one isolated legacy entry."""
    if entry not in FIXED_TEMPLATE_ENTRIES:
        raise ValueError("unknown legacy entry")
    return {**BOUNDARY, "entry_source": entry}


def reject_production(entry, *, store=None, argv=None):
    """Refuse a production attempt with a durable quarantine receipt when possible."""
    if entry not in FIXED_TEMPLATE_ENTRIES:
        raise ValueError("unknown legacy entry")
    if store is not None:
        store.append("quarantine", "entry-refusal:" + digest(["fixed_template_control", entry]), {
            **legacy_boundary(entry), "reason": "legacy_entry_isolated",
        })
    raise ValueError("fixed template entry is quarantined")


def ensure_not_production(entry, argv=None, *, production=False, store=None):
    """Reject explicit production flags before the legacy body executes."""
    args = list(argv) if argv is not None else list(sys.argv[1:])
    if production or "--production" in args or "--formal-export" in args:
        reject_production(entry, store=store, argv=args)
    return False
