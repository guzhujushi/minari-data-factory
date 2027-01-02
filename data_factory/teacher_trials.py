"""Re-run the three Ticket B teacher inputs against their unchanged MockRunner gate."""
import argparse
from copy import deepcopy
import os
from pathlib import Path

from .adapters.workspace import MockRunner
from .common.client import Client, ClientError, MODES
from .common.schema import ROOT, canonical, digest, parse, prompt
from .common.storage import Store
from .common.teacher_input import validate_live_teacher_input

TRIALS = ROOT / "reports" / "data_factory" / "trial-3-units"
ROUTE = "high_level_decomposition"


def trial_inputs():
    for path in sorted(TRIALS.glob("trial2-*.json")):
        item = parse(path.read_text(encoding="utf-8"))
        state, revision = item["task"], item["base_revision"]
        if digest(state) != revision:
            raise ValueError(f"{path.name}: stale trial input")
        yield path.stem, state, validate_live_teacher_input(dict(state, base_revision=revision))


def run_trials(client, run_id):
    rows = []
    for name, state, visible in trial_inputs():
        row = {"trial": name, "base_revision": visible["base_revision"]}
        try:
            response = client.request(ROUTE, "reasoning_action", visible, sample_id=f"{run_id}:{name}")
            _, feedback = MockRunner(state, max_calls=1).propose(response["data"])
            row.update(gate=feedback["gate"], reason=feedback["reason"], request_hash=response["request_hash"],
                       model=response["model"], usage=response["usage"], cache_hit=response["replay"])
        except ClientError as error:
            row.update(gate="NOT_RUN", reason=str(error))
        rows.append(row)
    return {"source": "live_teacher" if client.transport is None else "http_fixture",
            "gate": "mock_workspace", "prompt_sha256": digest(prompt("reasoning_action")),
            "pass": sum(row["gate"] == "PASS" for row in rows), "total": len(rows), "trials": rows}


def _live_config(config, response_mode):
    config = deepcopy(config)
    provider = config["providers"][config["routing"][ROUTE]]
    if provider.get("paid") is not False or config.get("fixture_transport"):
        raise ValueError("Ticket B requires a configured non-paid real endpoint")
    for name in ("base_url", "model"):
        if not (provider.get(name) or os.environ.get(provider.get(f"{name}_env", ""))):
            raise ValueError(f"Ticket B is blocked: missing configured {name}")
    if not os.environ.get(provider.get("api_key_env", "")):
        raise ValueError("Ticket B is blocked: missing configured provider credential")
    provider["response_mode"] = response_mode
    config.update(network_enabled=True, paid_provider_enabled=False, max_paid_budget=0,
                  max_total_calls=min(config["max_total_calls"], 3), max_retries=0)
    return config


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("teacher_trials", argv)
    parser = argparse.ArgumentParser(description="Inspect or re-run Ticket B's three recorded trials")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--config", type=Path, default=ROOT / "configs/data_factory.json")
    parser.add_argument("--root", type=Path, help="dedicated Store for one three-call trial run")
    parser.add_argument("--run-id", help="stable sample prefix for the run")
    parser.add_argument("--response-mode", choices=MODES, default="json_schema")
    args = parser.parse_args(argv)
    if not args.live:
        recorded = parse((TRIALS / "df-trial-2-gates.json").read_text(encoding="utf-8"))
        print(canonical({"source": "historical_report", "gate": "mock_workspace",
                         "pass": sum(row["gate"] == "PASS" for row in recorded.values()),
                         "total": len(recorded), "trials": recorded}))
        return 0
    if args.root is None or not args.run_id:
        parser.error("--live requires --root and --run-id")
    try:
        config = _live_config(parse(args.config.read_text(encoding="utf-8")), args.response_mode)
    except ValueError as error:
        print(canonical({"status": "BLOCKED", "reason": str(error)}))
        return 2
    report = run_trials(Client(config, Store(args.root)), args.run_id)
    print(canonical(report))
    return 0 if report["total"] == report["pass"] == 3 else 1


if __name__ == "__main__":
    raise SystemExit(main())

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("teacher_trials")
