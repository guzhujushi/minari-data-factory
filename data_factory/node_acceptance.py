"""Synthetic invoice scenarios for the offline RD-08 acceptance suite."""

from operator import add

from data_factory.common.storage import Store
from data_factory.l0_recovery import L0NodeQueue, L0Recovery
from data_factory.l1_decomposer import L1Decomposer
from data_factory.l2_reasoner import L2Reasoner
from data_factory.l3_composition import L3Authorization, L3Composition
from data_factory.node_graph import Atomicity, Node, NodeEvidence, Obligation, Scope
from data_factory.node_rounds import RoundBudget

TASK = "invoice"
CONSTRAINT = "Read only the synthetic invoice records"
DUTY = "Reconcile the invoice in integer cents"
QUESTION = "What is the service charge in integer cents?"
QUANTITY, UNIT_CENTS, CHARGE_CENTS = 3, 400, 125
TOTAL_PLAN_STEP = "Add the verified base and fee in integer cents"


def check_id(node_id):
    return f"check-{node_id}"


def child(node_id, goal, *, sources=("invoice-record",), writes=(),
          dependencies=(), bounded=True, parent_duty="invoice-duty"):
    check = check_id(node_id)
    return {
        "node_id": node_id, "goal": goal,
        "scope": {"reads": list(sources), "writes": list(writes)},
        "constraints": [CONSTRAINT],
        "inputs": [{"name": port, "kind": "integer"} for port, _ in dependencies],
        "outputs": [{"name": "cents", "kind": "integer"}],
        "dependencies": [
            {"producer_id": producer, "output_port": "cents", "input_port": port,
             "obligation_id": parent_duty, "acceptance_check": check,
             "purpose": f"Use the verified {port} cents as an operand"}
            for port, producer in dependencies
        ],
        "acceptance": [{
            "check_id": check, "method": f"Independently compute expected cents for {node_id}",
            "input_ports": [port for port, _ in dependencies],
        }],
        "obligations": [{"obligation_id": f"duty-{node_id}",
                         "requirement": f"Verify the integer cents at {node_id}",
                         "checks": [check]}],
        "atomicity": {
            "local_responsibility": goal,
            "bounded_context": "One invoice amount" if bounded else None,
            "separable_contract": "Return integer cents",
            "independently_verifiable": f"Run {check} against the fixture",
        },
    }


def proposal(duty, *children):
    return {
        "children": list(children),
        "assignments": [{"obligation_id": duty, "mode": "AND",
                         "children": [item["node_id"] for item in children]}],
    }


def root_proposal():
    return proposal(
        "invoice-duty",
        child("subtotal", "Validate and aggregate the invoice lines",
              sources=("invoice-record", "legacy-price-index"), bounded=False),
        child("charge", "Determine the service charge for one invoice"),
        child("total", "Add the subtotal and service charge",
              writes=("invoice-total",),
              dependencies=(("base", "subtotal"), ("fee", "charge"))),
    )


def subtotal_proposal():
    return proposal(
        "duty-subtotal",
        child("line", "Multiply the invoice line quantity by its unit price",
              parent_duty="duty-subtotal"),
    )


def root():
    return Node(
        "root", "Produce the checked invoice amount",
        Scope(("invoice-record", "legacy-price-index"), ("invoice-total",)),
        (check_id("root"),), Atomicity(True, False, True, True, "Separate fee and amount checks"),
        constraints=(CONSTRAINT,),
        obligations=(Obligation("invoice-duty", DUTY, checks=(check_id("root"),)),),
    )


def binding(projected, cents):
    visible = projected["input"]
    return {"target": visible["target"], "kind": "binding",
            "dependencies": visible["dependencies"],
            "payload": {"outputs": {"cents": {"kind": "integer", "value": cents}}}}


class InvoiceScenario:
    """Drive the public offline interfaces against one temporary Store."""

    run_id = "rd08-invoice"

    def __init__(self, directory, *, budget=None):
        self.directory = directory
        self.budget = budget or RoundBudget(24, 100, 8, 4)
        self.reopen()

    def reopen(self):
        self.store = Store(self.directory)
        self.l1 = L1Decomposer(self.store, run_id=self.run_id, round_budget=self.budget)
        self.rounds = self.l1.rounds
        self.queue = L0NodeQueue(self.store, run_id=self.run_id, graphs=self.l1.graphs)
        self.l0 = L0Recovery(self.store, run_id=self.run_id, queue=self.queue)
        self.l2 = L2Reasoner(self.rounds, checker=self.check_local)
        self.l3 = L3Composition(self.store, run_id=self.run_id, queue=self.queue,
                                rounds=self.rounds)

    def graph(self):
        return self.queue.graphs.load(TASK)

    def split(self, node_id, invocation, value, *, feedback=None):
        receipt = self.l1.submit(
            task_id=TASK, node_id=node_id, expected_revision=self.graph().revision,
            invocation_id=invocation, candidate_id=f"candidate-{invocation}",
            proposal=value, feedback_ref=feedback,
        )
        self.queue.sync(TASK)
        return receipt

    def build(self):
        self.queue.create_graph(TASK, (root(),))
        first = self.split("root", "root-split", root_proposal())
        second = self.split("subtotal", "subtotal-split", subtotal_proposal())
        return first, second

    def claim(self, node_id):
        return self.queue.claim(worker="fixture-worker", task_id=TASK, node_id=node_id)

    def amount(self, ref):
        if ref.startswith("l2:"):
            return self.l2.read_artifact(ref)["payload"]["outputs"]["cents"]["value"]
        return self.store.read(ref)["cents"]

    def check_local(self, visible, output):
        node_id = visible["target"]["node_id"]
        if node_id == "total":
            expected = (self.amount(visible["dependencies"]["base"])
                        + self.amount(visible["dependencies"]["fee"]))
        else:
            expected = {"line": QUANTITY * UNIT_CENTS, "charge": CHARGE_CENTS}[node_id]
        actual = (output["payload"]["outputs"]["cents"]["value"]
                  if output["kind"] == "binding" else None)
        if node_id == "total" and output["kind"] == "local_plan":
            if output["payload"]["steps"] == [{"action": TOTAL_PLAN_STEP, "check": check_id(node_id)}]:
                base, fee = (self.amount(visible["dependencies"][port]) for port in ("base", "fee"))
                actual = add(base, fee)
        verdict = "UNKNOWN" if actual is None else "PASS" if actual == expected else "FAIL"
        return {check_id(node_id): {"verdict": verdict,
                                  "observation": f"observed {actual}, expected {expected}",
                                  "evidence_ref": f"invoice-check:{node_id}:{actual}:{expected}"}}

    def project(self, node_id, **kwargs):
        return self.l2.project(TASK, node_id, **kwargs)

    def submission(self, projected, invocation, output, *, close=False, tokens=1):
        return {
            "projection_ref": projected["projection_ref"], "invocation_id": invocation,
            "candidate_id": f"candidate-{invocation}", "output": output,
            "close": close, "tokens_used": tokens,
        }

    def reason(self, work, cents, *, invocation=None, **projection_cause):
        node_id = work["node_id"]
        projected = self.project(node_id, **projection_cause)
        args = self.submission(projected, invocation or f"reason-{node_id}",
                               binding(projected, cents), close=True)
        receipt = self.l2.submit(TASK, node_id, **args)
        self.publish_local(work, receipt)
        return receipt

    def publish_local(self, work, receipt):
        """Hand verified L2 references to the queue via its public evidence API."""
        item = receipt["round"]
        validator = self.l2.read_artifact(item["validator_refs"][0])
        self.finish(work, validator["output_ref"], {
            check: result["evidence_ref"] for check, result in validator["checks"].items()
            if result["verdict"] == "PASS"
        })

    def finish(self, work, ref, checks):
        outputs = () if ref is None else (("cents", ref),)
        evidence = NodeEvidence(TASK, work["node_id"], self.graph().revision,
                                outputs, tuple(checks.items()))
        return self.queue.complete(work["work_item_id"], result_ref=ref, evidence=evidence)

    def finish_subtotal(self):
        work = self.claim("subtotal")
        ref = dict(self.graph().evidence_for("line").outputs)["cents"]
        observed = self.amount(ref)
        if observed != QUANTITY * UNIT_CENTS:
            raise ValueError("subtotal verification failed")
        check = self.store.artifact({"checked_line_cents": observed, "line_ref": ref})
        self.finish(work, ref, {check_id("subtotal"): check})
        return ref

    def prepare_total(self):
        self.reason(self.claim("line"), QUANTITY * UNIT_CENTS)
        self.finish_subtotal()
        self.reason(self.claim("charge"), CHARGE_CENTS)
        work = self.claim("total")
        projected = self.project("total")
        expected = sum(self.amount(ref) for ref in projected["input"]["dependencies"].values())
        args = self.submission(projected, "total-behavior", binding(projected, expected))
        receipt = self.l2.submit(TASK, "total", **args)
        return work, receipt

    def implement_total(self, receipt, operation, invocation, *, extra_checks=None):
        item = receipt["round"]
        behavior_ref, = item["output_refs"]
        feedback, = item["validator_refs"]
        validation = self.l2.read_artifact(feedback)
        work = self.l3.claim_implementation(
            worker="fixture-lowering", task_id=TASK, node_id="total",
            invocation_id=invocation, behavior_ref=behavior_ref,
            behavior_verified=all(check["verdict"] == "PASS"
                                  for check in validation["checks"].values()),
            behavior_evidence_refs=(feedback,),
            authorization=L3Authorization("fixture-total", reads=("invoice-record",),
                                          writes=("invoice-total",)),
            expected_graph_revision=item["graph_revision"],
        )
        bindings = work["dependency_bindings"]
        base, fee = self.amount(bindings["base"]), self.amount(bindings["fee"])
        if operation is None:
            plan = self.l2.read_artifact(behavior_ref)
            if (plan["kind"] != "local_plan" or plan["payload"]["steps"]
                    != [{"action": TOTAL_PLAN_STEP, "check": check_id("total")}]):
                raise ValueError("unsupported invoice lowering plan")
            operation = add
        actual = operation(base, fee)
        expected = base + fee
        patch = self.store.artifact({"region": "invoice-total", "operation": operation.__name__})
        result = self.store.artifact({"cents": actual})
        check = self.store.artifact({
            "check": check_id("total"), "observed": actual, "expected": expected,
            "patch_ref": patch, "artifact_ref": result, "bindings": bindings,
        })
        payload = {
            "writes": ("invoice-total",), "patch_refs": (patch,), "artifact_refs": (result,),
            "local_checks": {**(extra_checks or {}), check_id("total"): check},
            "local_passed": actual == expected,
        }
        if actual != expected:
            payload.update(failure_class="behavior", failure_evidence_refs=(check,),
                           responsible_node_id="total")
        return self.l3.submit_implementation(
            work["work_item_id"], payload, change_kind="feedback",
            change_ref=feedback, feedback_ref=feedback,
        )

    def artifacts(self):
        graph = self.graph()
        return [
            {"node_id": node.node_id, "port": port, "artifact_ref": ref,
             "port_version": graph.node_version(node.node_id), "graph_revision": graph.revision}
            for node in graph.nodes
            if (evidence := graph.evidence_for(node.node_id)) is not None
            for port, ref in evidence.outputs
        ]

    def order(self, invocation, artifacts, verification=None, **kwargs):
        return self.l3.create_composition_order(
            task_id=TASK, invocation_id=invocation, artifacts=artifacts,
            graph_revision=self.graph().revision, original_obligations=(DUTY,),
            global_verification=verification, **kwargs,
        )
