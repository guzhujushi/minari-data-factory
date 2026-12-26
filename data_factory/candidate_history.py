"""Public, non-admitting decision history for generated role candidates."""
from __future__ import annotations

import copy


def extract_candidate_history(role, value):
    """Keep each proposal and stateful step as its own occurrence, without merging."""
    if not isinstance(value, dict):
        return dict(primitive_steps=[], primitive_proposals=[],
                    decision_events=[], local_implementation=None,
                    training_eligible=False)
    steps = []
    proposals = []
    events = []
    if role == 'L2':
        for index, step in enumerate(value.get('steps') or []):
            if isinstance(step, dict):
                steps.append(dict(index=index, action=step.get('kind') or step.get('do'),
                                  state=copy.deepcopy(step.get('state')),
                                  variant=copy.deepcopy(step.get('variant')),
                                  condition=copy.deepcopy(step.get('when')),
                                  alternative=copy.deepcopy(step.get('otherwise')),
                                  effect=copy.deepcopy(step.get('effects')),
                                  proposal_ref=step.get('proposal_ref') or step.get('suggest'),
                                  full_step=copy.deepcopy(step)))
                if step.get('kind') == 'primitive_ref':
                    events.append(dict(kind='selection', step_index=index,
                                       primitive_id=step.get('primitive_id'),
                                       revision=step.get('revision'),
                                       state=copy.deepcopy(step.get('state')),
                                       variant=copy.deepcopy(step.get('variant'))))
        if sum(row.get('kind') == 'selection' for row in events) > 1:
            events.append(dict(kind='composition',
                               selected_step_indices=[row['step_index'] for row in events]))
        for index, proposal in enumerate(value.get('proposals') or []):
            proposals.append(dict(index=index, proposal=copy.deepcopy(proposal),
                                  review_status='PROPOSED_UNREVIEWED',
                                  installation_authorized=False))
            events.append(dict(kind='new_proposal', proposal_index=index,
                               proposal_name=proposal.get('name') if isinstance(proposal, dict) else None))
    implementation = copy.deepcopy(value) if role == 'L3' and value.get('kind') == 'l3_local_edit' else None
    if implementation is not None:
        events.append(dict(kind='local_implementation',
                           mode=value.get('mode'), path=value.get('path')))
        fidelity = value.get('plan_fidelity') or {}
        if isinstance(fidelity, dict):
            for row in fidelity.get('not_adopted') or []:
                events.append(dict(kind='rejection', evidence=copy.deepcopy(row)))
            for row in fidelity.get('adapted') or []:
                events.append(dict(kind='modification', evidence=copy.deepcopy(row)))
    return dict(primitive_steps=steps, primitive_proposals=proposals,
                decision_events=events, local_implementation=implementation,
                training_eligible=False)
