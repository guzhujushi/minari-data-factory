"""One-step Policy, Mock replay and the scoped real D2 pilot."""
import sys

from .adapters.workspace import MockRunner, visible_slice
from .common.client import provider_model
from .common.schema import digest, validate
from .scorer import rank


class Policy:
    def __init__(self, client):
        self.client = client

    @property
    def fingerprint(self):
        import os
        provider_id = self.client.config['routing']['high_level_decomposition']
        provider = self.client.config['providers'][provider_id]
        return digest(dict(provider=provider_id,
            model=provider_model(provider),
            endpoint=provider.get('base_url') or os.environ.get(provider.get('base_url_env', ''), ''),
            temperature=provider.get('temperature', 0), response_mode=provider.get('response_mode', 'auto')))

    def propose(self, task, *, base_revision, sample_id):
        visible = dict(visible_slice(task), base_revision=base_revision)
        return self.client.request("high_level_decomposition", "reasoning_action",
                                   visible, sample_id=sample_id)


def replay(task, actions, store, max_calls=4):
    state = visible_slice(task)
    runner = MockRunner(state, max_calls=max_calls)
    before_ref = store.artifact(state)
    rows, candidates = [], []
    for index, action in enumerate(actions):
        if runner.calls >= max_calls:
            break
        after, feedback = runner.propose(action)
        candidate = {"id": str(index), "context": {"state": before_ref, "policy": "mock-replay",
                     "catalog": digest(task["catalog"]), "evaluator": "mock-contract",
                     "budget": str(max_calls), "domain": "synthetic"},
                     "gate": feedback["gate"], "terminal": "UNKNOWN", "cost": {"tokens": None, "calls": 1}}
        candidates.append(candidate)
        event = {"schema_version": "df-0.1", "event_id": digest([before_ref, index, action]),
                 "task_id": task["target"], "kind": "candidate", "mode": "mock",
                 "before_ref": before_ref, "slice_ref": before_ref,
                 "candidates_ref": store.artifact(actions), "action_ref": store.artifact(action),
                 "feedback_ref": store.artifact(feedback), "after_ref": store.artifact(after),
                 "cost": {"calls": 1, "tokens": None}, "remaining_calls": max_calls-runner.calls,
                 "terminal": "UNKNOWN"}
        event["event_id"] = digest({k: v for k, v in event.items() if k != "event_id"})
        validate("event_record", event)
        store.append("events", event["event_id"], event)
        rows.append(event)
    ordered = rank(candidates)
    return {"mode": "mock", "events": rows, "candidates": ordered,
            "selected": ordered[0]["id"] if ordered else None, "terminal": "UNKNOWN",
            "consumed_calls": runner.calls, "training_eligible": False}


def main():
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("reasoning_teacher", sys.argv[1:])
    if sys.argv[1:2] == ["d2"]:
        from .d2_pilot import main as run_d2
        return run_d2(sys.argv[2:])
    from .cli import run
    run("teacher")


if __name__ == "__main__":
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("reasoning_teacher")
