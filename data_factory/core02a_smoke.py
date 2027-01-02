"""Run the role/1 interface against a fresh offline Store and emit replay evidence."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator, ValidationError

from .common.schema import canonical, digest
from .common.storage import Store
from .l0_recovery import L0Recovery
from .l1_decomposer import CRITERIA, L1Decomposer
from .l2_reasoner import L2Reasoner, L2Rejected
from .l3_composition import L3Authorization, L3Composition
from .node_graph import Atomicity, Node, NodeEvidence, Obligation, Port, Scope
from .node_queue import NodeQueue
from .role_schema import (
    OUTPUT_SCHEMAS, VERSION, l0_answer, l0_input, l1_child_evidence_key, l1_input, l1_proposal,
    l2_input, l2_output, l3_candidate, l3_input, validate_output,
)

TASK = "synthetic-multiply"
RUN = "core02a-offline"
BOUNDARY = {"training_eligible": False, "production_enabled": False}
CHECKS = {
    "Select the multiplier from the project configuration": (
        "The selected local factor equals the configured integer.",
        "Only the selected integer is needed.",
        "The node produces a standalone integer.",
        "Run the local factor check against the fixture.",
    ),
    "Produce an arithmetic rule using the selected multiplier": (
        "The editing order is confined to the arithmetic rule.",
        "The local contract and verified factor suffice.",
        "The rule has a separate typed output port.",
        "Run the local arithmetic rule check against representative operands.",
    ),
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def rejected(action, error_type):
    try:
        action()
    except error_type as error:
        return str(error)
    raise RuntimeError("negative probe unexpectedly accepted")


class ScriptedTeacher:
    def __init__(self, store):
        self.store = store
        self.exchanges = []

    def call(self, role, visible, response, adapt, *, node_id, task_id=TASK):
        invocation = f"{RUN}:{role}:{len(self.exchanges) + 1}"
        candidate = "candidate:" + digest(invocation)
        raw = {
            "schema": VERSION, "role": role, "task_id": task_id, "node_id": node_id,
            "invocation_id": invocation, "candidate_id": candidate,
            "request": visible, "response": response, **BOUNDARY,
        }
        raw_ref = self.store.artifact(raw)
        adapted = adapt(response)
        self.exchanges.append({**raw, "raw_ref": raw_ref, "adapted": adapted,
                               "adapted_ref": self.store.artifact(adapted)})
        return invocation, candidate, adapted


def evaluate_rule(content, operand):
    operator, multiplier = content.split()
    require(operator == "multiply", "unexpected fixture rule operator")
    return operand * int(multiplier)


def exercise(directory):
    store = Store(directory)
    teacher = ScriptedTeacher(store)
    l1 = L1Decomposer(store, run_id=RUN)
    recovery = L0Recovery(store, run_id=RUN)
    queue = recovery.queue
    l3 = L3Composition(store, run_id=RUN, queue=queue, rounds=l1.rounds)
    fact = "multiplier"
    known_facts = {fact: 3}
    source_ref = store.artifact({"kind": "synthetic-project-config", "facts": known_facts})

    staged_checks = {}

    def check_l2(visible, output):
        kind, payload = output["kind"], output["payload"]
        if kind == "binding":
            verdict = "PASS" if payload["outputs"]["factor"]["value"] == known_facts[fact] else "FAIL"
        elif kind == "local_plan":
            dependency = store.read(visible["dependencies"]["factor"])["value"]
            expected_action = f"Multiply the operand by {dependency}."
            verdict = "PASS" if any(step["action"] == expected_action for step in payload["steps"]) else "FAIL"
        else:
            verdict = "UNKNOWN"
        checks = {}
        for key in visible["goal"]["checks"]:
            evidence = {"kind": "synthetic-local-l2-check", "check": key, "verdict": verdict,
                        "candidate_digest": digest(output)}
            ref = digest(evidence)
            staged_checks[ref] = evidence
            checks[key] = {"verdict": verdict, "evidence_ref": ref}
        return checks

    l2 = L2Reasoner(l1.rounds, checker=check_l2)
    root = Node(
        "root", "Provide a rule for scaling integer inputs by the configured multiplier.",
        Scope(writes=("rule",)), ("root-arithmetic",), Atomicity(
            False, False, True, True, "Separate the configuration read from rule implementation.",
        ), inputs=(Port(fact, "integer"),),
        constraints=("Use only the authorized project configuration.",),
        obligations=(Obligation("scaled", "Use the configured factor to scale an operand.",
                                checks=("root-arithmetic",)),),
    )
    initial = queue.create_graph(TASK, (root,))
    split = {"split": {
        "configuration": {
            "goal": "Select the multiplier from the project configuration",
            "inherits": [fact], "outputs": {"factor": "integer"},
            "duties": {"scaled": [{"requirement": "Resolve the local scaling factor.",
                                  "checks": [{"method": "Compare factor with the configuration.",
                                              "uses": [fact]}]}]},
        },
        "rule": {
            "goal": "Produce an arithmetic rule using the selected multiplier",
            "scope": {"writes": ["rule"]}, "outputs": {"rule": "arithmetic-rule"},
            "inputs": {"factor": {
                "from_child": "configuration", "output": "factor", "duty": "scaled",
                "purpose": "Use the verified factor as the multiplier in the rule.",
            }},
            "duties": {"scaled": [{"requirement": "Implement the checked scaling rule.",
                                  "checks": [{"method": "Apply the rule to representative operands.",
                                              "uses": ["factor"]}]}]},
        },
    }}
    trusted_atomicity = {
        l1_child_evidence_key(initial, label, split["split"]): dict(zip(CRITERIA, CHECKS[child["goal"]]))
        for label, child in split["split"].items()
    }
    invoke, candidate, proposal = teacher.call(
        "L1", l1_input(root, requirements=root.contract), split,
        lambda raw: l1_proposal(raw, initial, atomicity_evidence=trusted_atomicity), node_id="root",
    )
    l1_receipt = l1.submit(task_id=TASK, node_id="root", expected_revision=initial.revision,
                           invocation_id=invoke, candidate_id=candidate, proposal=proposal)
    graph = queue.graphs.load(TASK)
    by_goal = {node.contract: node for node in graph.nodes}
    config = by_goal[split["split"]["configuration"]["goal"]]
    rule = by_goal[split["split"]["rule"]["goal"]]
    require(graph.dependencies_ready(config.node_id) and not graph.dependencies_ready(rule.node_id),
            "dependency did not block the consumer")

    def submit_l2(node, respond, *, task_id=TASK, feedback=None, change_kind=None, close=False):
        projected = l2.project(task_id, node.node_id, feedback_ref=feedback, change_kind=change_kind)
        projection = projected["input"]
        visible = l2_input(projection)
        invoke, candidate, output = teacher.call(
            "L2", visible, respond(visible),
            lambda raw: l2_output(raw, projection), node_id=node.node_id, task_id=task_id,
        )
        receipt = l2.submit(task_id, node.node_id, projection_ref=projected["projection_ref"],
                            invocation_id=invoke, candidate_id=candidate, output=output, close=close)
        for ref, evidence in staged_checks.items():
            require(store.artifact(evidence) == ref, "wrong local evidence reference")
        staged_checks.clear()
        return receipt

    config_work = queue.claim(worker="fixture", task_id=TASK, node_id=config.node_id)
    gap = submit_l2(config, lambda _: {"ask": {"question": "Which integer factor is configured?",
                                               "input_port": fact}})
    pending = gap["request"]
    request = recovery.request_gap(
        task_id=TASK, node_id=config.node_id, work_item_id=config_work["work_item_id"],
        graph_revision=pending["revision"], gap_key=pending["request_id"],
        description=pending["question"], requested_fact=pending["input_port"],
        invocation_id=f"{RUN}:request",
    )
    waiting = recovery.queue.get_node(TASK, config.node_id)
    require(waiting["status"] == "WAITING" and
            not queue.graphs.load(TASK).dependencies_ready(rule.node_id), "gap did not wait safely")
    lookup = recovery.record_project_artifact_lookup(
        request["request_id"], invocation_id=f"{RUN}:lookup", outcome="found",
        source_refs=(source_ref,), artifact_refs=(source_ref,),
    )
    observation = store.read(lookup["payload"]["artifact_refs"][0])["facts"]
    visible = l0_input(request, observation=observation[fact])
    invoke, _, answer = teacher.call(
        "L0", visible, {"fact": visible["observation"]},
        lambda raw: l0_answer(raw, request, observed_facts=observation,
                              source_refs=tuple(lookup["source_refs"])), node_id=config.node_id,
    )
    recovered = recovery.respond(request["request_id"], invocation_id=invoke, **answer)
    ready = recovery.queue.get_node(TASK, config.node_id)
    require(ready["status"] == "READY", "fact did not wake the exact node")

    config_work = queue.claim(worker="fixture", task_id=TASK, node_id=config.node_id)
    bound = submit_l2(
        config, lambda visible: {"bind": {"factor": visible["feedback"]["gap_response"]["facts"][fact]}},
        feedback=gap["round"]["validator_refs"][0], change_kind="gap", close=True,
    )
    require(bound["node_closed"] and bound["business_status"] == "PASS", "local factor did not close")
    binding = l2.read_artifact(bound["round"]["output_refs"][0])["payload"]["outputs"]["factor"]
    factor_ref = store.artifact({"kind": "integer-binding", **binding})
    checks = l2.read_artifact(bound["round"]["validator_refs"][0])["checks"]
    queue.complete(
        config_work["work_item_id"], result_ref=factor_ref,
        evidence=NodeEvidence(TASK, config.node_id, graph.revision, (("factor", factor_ref),),
                              tuple((check, item["evidence_ref"]) for check, item in checks.items())),
    )
    rule_work = queue.claim(worker="fixture", task_id=TASK, node_id=rule.node_id)
    require(rule_work is not None, "verified binding did not unlock rule")

    def plan(visible):
        factor = store.read(visible["dependencies"]["factor"])["value"]
        return {"plan": [{"action": f"Multiply the operand by {factor}.",
                          "check": visible["goal"]["checks"][0]}], "uses": ["factor"]}

    planned = submit_l2(rule, plan)
    validator_ref = planned["round"]["validator_refs"][0]
    behavior_ref = planned["round"]["output_refs"][0]
    verified_behavior = l2.read_artifact(validator_ref)["checks"]
    require({item["verdict"] for item in verified_behavior.values()} == {"PASS"},
            "L2 plan has no verified local behavior")
    behavior = l2.read_artifact(behavior_ref)["payload"]
    work = l3.claim_implementation(
        worker="fixture", task_id=TASK, node_id=rule.node_id, invocation_id=f"{RUN}:implement",
        behavior_ref=behavior_ref, behavior_verified=True, behavior_evidence_refs=(validator_ref,),
        authorization=L3Authorization("fixture-rule-scope", writes=("rule",)),
    )
    visible = l3_input(
        goal=rule.contract, behavior=behavior, boundary={"writes": list(work["authorized_writes"])},
        artifact_kind=rule.outputs[0].kind,
        dependencies={name: store.read(ref)["value"] for name, ref in work["dependency_bindings"].items()},
    )
    _, candidate, artifact = teacher.call(
        "L3", visible, {"implement": f"multiply {visible['dependencies']['factor']}"},
        lambda raw: l3_candidate(raw, artifact_kind=visible["artifact_kind"]), node_id=rule.node_id,
    )
    artifact_ref = store.artifact(artifact)
    local_passed = evaluate_rule(artifact["content"], 2) == 6
    check_ref = store.artifact({"kind": "synthetic-rule-check", "passed": local_passed,
                                "artifact_ref": artifact_ref})
    implementation = l3.submit_implementation(work["work_item_id"], {
        "writes": tuple(rule.scope.writes), "patch_refs": (artifact_ref,),
        "local_checks": {rule.verification_conditions[0]: check_ref},
        "local_passed": local_passed, "candidate_id": candidate,
    }, change_kind="feedback", change_ref=validator_ref, feedback_ref=validator_ref)
    require(implementation["local_verification"] == "PASS", "L3 local check failed")
    queue.complete(rule_work["work_item_id"], result_ref=artifact_ref, evidence=NodeEvidence(
        TASK, rule.node_id, graph.revision, (("rule", artifact_ref),),
        ((rule.verification_conditions[0], check_ref),),
    ))
    root_work = queue.claim(worker="fixture", task_id=TASK, node_id="root")
    passed = all(evaluate_rule(store.read(artifact_ref)["content"], value) == expected
                 for value, expected in ((-4, -12), (0, 0), (7, 21)))
    require(passed, "root arithmetic fixture check failed")
    root_ref = store.artifact({"kind": "synthetic-root-check", "passed": passed,
                               "artifact_ref": artifact_ref})
    queue.complete(root_work["work_item_id"], result_ref=root_ref, evidence=NodeEvidence(
        TASK, "root", graph.revision, (), (("root-arithmetic", root_ref),),
    ))
    graph = queue.graphs.load(TASK)
    order = l3.create_composition_order(
        task_id=TASK, invocation_id=f"{RUN}:compose", graph_revision=graph.revision,
        artifacts=[{"node_id": node.node_id, "port": port, "artifact_ref": ref,
                    "port_version": graph.node_version(node.node_id), "graph_revision": graph.revision}
                   for node in (config, rule) for port, ref in graph.evidence_for(node.node_id).outputs],
        original_obligations=(root.obligations[0].requirement,),
        global_verification={"passed": passed, "check_refs": (root_ref,),
                             "responsible_node_id": "root"},
    )
    require(order["status"] == "PASS" and graph.status("root") == "VERIFIED", "root did not complete")

    probe_states = probe_local_states(queue, submit_l2)
    reopened = NodeQueue(Store(directory), run_id=RUN)
    require(reopened.graphs.load(TASK).status("root") == "VERIFIED", "Store readback failed")
    for exchange in teacher.exchanges:
        raw = store.read(exchange["raw_ref"])
        require(raw["response"] == exchange["response"] and raw["request"] == exchange["request"] and
                canonical(store.read(exchange["adapted_ref"])) == canonical(exchange["adapted"]),
                "role exchange readback failed")
    return {
        "schema": VERSION, "evidence_class": "scripted_interface_fixture",
        "real_teacher_calls": 0, **BOUNDARY, "exchanges": teacher.exchanges,
        "l1": l1_receipt, "l2_rounds": l1.rounds.rounds(TASK),
        "recovery": {"waiting": waiting, "ready": ready, "request": request, "lookup": lookup,
                     "response": recovered, "events": recovery.events(TASK)},
        "queue_events": reopened.events(TASK), "implementation": implementation,
        "composition": order, "root": {"status": graph.status("root"), "check_ref": root_ref,
                                       "check": store.read(root_ref)},
        "probes": {**action_probes(initial, split, request), **probe_states},
    }


def probe_local_states(queue, submit_l2):
    """Exercise local proposals, UNKNOWN, and independently observed failure."""
    probe = Node("probe", "Evaluate the supplied local factor.", Scope(), ("factor-check",),
                 Atomicity(True, True, True, True, "Trusted fixture for a local factor."),
                 outputs=(Port("factor", "integer"),))
    task = "synthetic-local-decisions"
    queue.create_graph(task, (probe,))
    behavior = submit_l2(probe, lambda _: {"behavior": "Check the locally supplied integer."},
                         task_id=task)
    proposed = submit_l2(probe, lambda _: {"propose": {
        "goal": "Obtain the authorized operand.", "checks": ["Verify its provenance."],
        "contract_change": "Allow an input from the project configuration.",
    }}, task_id=task, feedback=behavior["round"]["validator_refs"][0], change_kind="feedback")
    require(proposed["proposal"]["status"] == "NEEDS_L1_CONFIRMATION" and
            queue.graphs.load(task).revision == 1, "L2 proposal unexpectedly changed the contract")
    feedback = proposed["round"]["validator_refs"][0]
    reject_close = rejected(lambda: submit_l2(
        probe, lambda _: {"stop": "The authorized operand is unavailable."},
        task_id=task, feedback=feedback, change_kind="feedback", close=True,
    ), L2Rejected)
    stopped = submit_l2(probe, lambda _: {"stop": "The authorized operand is unavailable."},
                        task_id=task, feedback=feedback, change_kind="feedback")
    require(stopped["business_status"] == "UNKNOWN" and not stopped["node_closed"],
            "a stop decision closed the node or claimed a verdict")

    task = "synthetic-invalid-binding"
    queue.create_graph(task, (probe,))
    work = queue.claim(worker="fixture", task_id=task, node_id=probe.node_id)
    failed = submit_l2(probe, lambda _: {"bind": {"factor": 4}}, task_id=task)
    require(failed["business_status"] == "FAIL" and not failed["node_closed"],
            "independent failure did not retain its business verdict")
    queue.fail(work["work_item_id"], error="independent fixture check failed", retryable=False)
    final = queue.get_node(task, probe.node_id)
    require(final["status"] == "FAILED_TERMINAL", "the queue did not persist terminal failure")
    return {"L2_behavior_receipt": behavior, "L2_proposal_receipt": proposed,
            "L2_stop_receipt": stopped, "reject_stop_closure": reject_close,
            "invalid_binding": {"receipt": failed, "node": final}}


def action_probes(graph, split, request):
    """Check the remaining action variants and malformed/mismatched model output."""
    for schema in OUTPUT_SCHEMAS.values():
        Draft202012Validator.check_schema(schema)
    broken = json.loads(canonical(split))
    broken["split"]["rule"]["duties"]["scaled"][0]["checks"][0].pop("uses")
    no_evidence = l1_proposal(split, graph)
    changed = json.loads(canonical(split))
    changed["split"]["configuration"]["outputs"]["factor"] = "number"
    stale_key = l1_child_evidence_key(graph, "rule", split["split"])
    stale = l1_proposal(changed, graph, atomicity_evidence={
        stale_key: dict(zip(CRITERIA, CHECKS[split["split"]["rule"]["goal"]])),
    })
    require(all(not any(node["atomicity"].values()) for node in stale["children"]),
            "atomicity evidence survived a producer contract change")
    require(all(not any(node["atomicity"].values()) for node in no_evidence["children"]),
            "atomicity was inferred from shape")
    require(l1_proposal({"direct": "The request has a bounded local contract."}, graph) is None,
            "direct intent unexpectedly produced a split")
    return {
        "L1_direct": "intent only",
        "L3_stop": l3_candidate({"stop": "The behavior needed for implementation is absent."},
                                artifact_kind="arithmetic-rule"),
        "L0_clarify": l0_answer({"clarify": "Which value is authorized?"}, request,
                                observed_facts={}, source_refs=()),
        "L0_stop": l0_answer({"stop": "No factual source is available."}, request,
                             observed_facts={}, source_refs=()),
        "reject_model_node_id": rejected(
            lambda: validate_output("L1", {"split": split["split"], "node_id": "spoof"}), ValidationError,
        ).splitlines()[0],
        "reject_uncovered_edge": rejected(lambda: l1_proposal(broken, graph), ValueError),
        "reject_fabricated_fact": rejected(
            lambda: l0_answer({"fact": 4}, request, observed_facts={"multiplier": 3},
                              source_refs=("fixture",)), ValueError,
        ),
        "no_shape_only_atomicity": True,
        "no_stale_atomicity_after_producer_contract_change": True,
    }


def main():
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("core02a_smoke", __import__("sys").argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, help="Use a new directory and retain the raw Store.")
    args = parser.parse_args()
    if args.store:
        args.store.mkdir(parents=True, exist_ok=False)
        evidence = exercise(args.store)
    else:
        with TemporaryDirectory(prefix="core02a-") as directory:
            evidence = exercise(directory)
    print(json.dumps(evidence, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("core02a_smoke")
