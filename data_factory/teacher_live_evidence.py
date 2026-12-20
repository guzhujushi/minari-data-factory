"""Read-only evidence summary for ONE isolated live group Store.

No model call, validation re-run, business execution, label or export. Existing
trial Stores remain immutable. Old missing instrumentation is reported as null.
"""
from collections import Counter


def summarize_live_store(store):
    raw = store.records('raw')
    with store.connect() as db:
        ledger = db.execute('SELECT COUNT(*) FROM ledger').fetchone()[0]
        ledger_by_kind = {str(kind or 'original'): dict(calls=int(count), cost=float(cost))
                          for kind, count, cost in db.execute(
                              "SELECT COALESCE(kind,'original'), COUNT(*), COALESCE(SUM(cost),0) FROM ledger GROUP BY COALESCE(kind,'original')")}
        public_count = db.execute("SELECT COUNT(*) FROM records WHERE channel='raw' AND id LIKE '%:public'").fetchone()[0]
    starts = [row for row in raw if row.get('kind') == 'teacher-http-attempt']
    passes = [row for row in raw if row.get('kind') == 'teacher-protocol-pass']
    errors = [row['error'] for row in raw if row.get('kind') == 'teacher-model-error']
    formal = [row for row in store.records('workspace_events') if 'after_ref' in row]
    formal.sort(key=lambda row: len(store.read(row['before_ref'])['history']))
    known, reserved, missing, model_calls = 0, 0, 0, 0
    automatic, budget_stops = 0, []
    business = False
    for row in formal:
        counts = row.get('exploration_counts') or {}
        known += counts.get('known_tokens', 0)
        reserved += counts.get('tokens', 0)
        missing += counts.get('missing_usage', 0)
        model_calls += counts.get('model_calls', 0)
        proposal = store.get('raw', 'protocol-proposal:' + row['id']) or {}
        response = store.read(proposal['response_ref']) if proposal.get('response_ref') else {}
        automatic += response.get('generated_by') in {'harness', 'harness-prerequisite'}
        if response.get('budget_stop'):
            budget_stops.append(response['budget_stop'])
        if row.get('terminal') == 'PASS' and row.get('verification_mode') == 'independent-local-cases':
            after = store.read(row['after_ref'])
            root = after['nodes'][after['root']]
            evidence = root.get('verification') or {}
            business |= bool(root.get('implementation') and root['status'] == 'CLOSED'
                             and evidence.get('executed') and evidence.get('status') == 'PASS')
    stop = None
    if budget_stops:
        stop = dict(stage='global-model-budget', detail=budget_stops[-1])
    elif formal:
        last = formal[-1]
        feedback = last.get('feedback') or {}
        stop = dict(action=(last.get('action') or {}).get('action'), gate=last.get('gate'),
                    stage=feedback.get('stage'), reason=feedback.get('reason'), category=feedback.get('category'))
    # Ledger reservations do not prove HTTP entered: an outer timeout can fire
    # while waiting for endpoint_slot. Starts are recorded immediately before post.
    instrumented = bool(starts) or any(isinstance(row.get('request'), dict) and 'wire_input_version' in row['request'] and
        row['request']['wire_input_version'] >= 2 for row in raw)
    return dict(scope='single-isolated-group-store; stored-evidence-only',
        modes=sorted({row.get('mode', 'unknown') for row in passes}),
        model_calls=model_calls, model_reservations=sum(row.get('kind') == 'teacher-global-model-reservation' for row in raw),
        public_model_responses=public_count,
        protocol_passes=len(passes) if instrumented or passes else None,
        workspace_gate_passes=sum(row.get('gate') == 'PASS' for row in formal),
        business_successes=int(business), business_verified=business,
        ledger_reservations=ledger,
        ledger_by_kind=ledger_by_kind,
        real_http_started=sum(row.get('transport') == 'http' for row in starts) if instrumented or starts else None,
        fixture_http_started=sum(row.get('transport') == 'http_fixture' for row in starts),
        http_count_scope='post-entry attempts; not confirmed billing or server receipt',
        automatic_formal_actions=automatic, known_tokens=known, reserved_tokens=reserved, missing_usage=missing,
        errors_by_category=dict(Counter(row.get('category', 'UNATTRIBUTED') for row in errors)),
        errors_by_stage=dict(Counter(row.get('stage', 'unknown') for row in errors)),
        major_errors=[dict(stage=key[0], category=key[1], error_type=key[2], reason=key[3], count=count)
            for key, count in Counter((row.get('stage'), row.get('category'), row.get('error_type'),
                                       (row.get('reason') or '')[:400]) for row in errors).most_common()],
        recursion_errors=sum(row.get('error_type') == 'RecursionError' for row in errors),
        last_stop=stop, training_eligible=False)
