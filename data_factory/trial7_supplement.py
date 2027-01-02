"""Task-specific continuation and audit helpers for the trial-7 repair supplement.

This module reuses the existing Store, TraceLedger, LayeredRuntime, 4b
evaluation feedback and real-repo verifier.  It never rewrites an original
record, never resets the original model budget, and keeps every record
``training_eligible=False``.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
from pathlib import Path

from . import eval_feedback_4b as feedback4b
from . import l2_ablation as ablation
from . import l2_ndt_experiment as ndt
from . import lightweight as lw
from . import layered_harness as layered
from . import lw_d_batch as lwb
from . import real_repo_teacher as real_teacher
from . import trial7_manifest as t7
from . import trial7_runner as trial7
from .common.schema import ROOT, canonical, digest, parse
from .common.storage import Store, safe
from .teacher_tools import public
from .trace_ledger import TraceLedger

SUPPLEMENT_VERSION = 'trial7-fix-supplement-v1'
AUDIT_KIND = 'trial7-supplement-audit'
AUDIT_RECORD_PREFIX = 'trial7-supplement-audit:'
BUDGET_ADDENDUM_KIND = 'trial7-budget-addendum'
BUDGET_ADDENDUM_PREFIX = 'trial7-budget-addendum:'


def _raw_rows(store):
    with store.connect() as db:
        return [(rid, parse(payload)) for rid, payload in
                db.execute("SELECT id,payload FROM records WHERE channel='raw' ORDER BY rowid")]


def _recursive_eligible_true(value):
    hits = []

    def walk(node, path):
        if isinstance(node, dict):
            if node.get('training_eligible') is True:
                hits.append(path)
            for key, child in node.items():
                walk(child, path + [str(key)])
        elif isinstance(node, list):
            for index, child in enumerate(node):
                walk(child, path + [str(index)])

    walk(value, [])
    return hits


def usage_snapshot(store, run_id, *, extra_http_attempts=0):
    """Account prior usage without resetting the original trial budget."""
    if type(extra_http_attempts) is not int or extra_http_attempts < 0:
        raise ValueError('extra_http_attempts must be a nonnegative integer')
    ledger = TraceLedger(store)
    completed = ledger.completed_calls(run_id)
    in_flight = ledger.in_flight_calls(run_id)
    rows = _raw_rows(store)
    raw_scoring = [
        row for _rid, row in rows
        if row.get('kind') == 'trial7-scoring-call'
        and str(row.get('run_id')) == str(run_id)
    ]
    scoring_trace = sum(1 for row in completed if row.get('call_kind') == 'scoring')
    legacy_scoring = max(0, len(raw_scoring) - scoring_trace)
    retry_events = [
        row for _rid, row in rows
        if row.get('kind') == 'l2-ablation-retry-attempt'
        and str(row.get('run_id')) == str(run_id)
    ]
    school_completed = sum(
        1 for row in completed if row.get('provider') == 'university')
    deepseek_completed = sum(
        1 for row in completed
        if row.get('provider') == 'deepseek' or row.get('call_kind') == 'repair')
    school_logical = school_completed + legacy_scoring
    http_attempts = len(completed) + legacy_scoring + len(retry_events) + int(extra_http_attempts)
    return dict(
        run_id=run_id,
        trace_completed_calls=len(completed),
        trace_in_flight_calls=len(in_flight),
        school_completed_trace_calls=school_completed,
        legacy_scoring_calls=legacy_scoring,
        school_logical_calls=school_logical,
        deepseek_repair_calls=deepseek_completed,
        scoring_trace_calls=scoring_trace,
        raw_scoring_calls=len(raw_scoring),
        transport_retry_events=len(retry_events),
        untracked_prior_http_attempts=int(extra_http_attempts),
        http_attempts=http_attempts,
        training_eligible=False,
    )


def _additional_budget(additional_school_calls, additional_http_attempts):
    if type(additional_school_calls) is not int or additional_school_calls < 0:
        raise ValueError('additional_school_calls must be a nonnegative integer')
    if additional_http_attempts is None:
        additional_http_attempts = additional_school_calls
    if type(additional_http_attempts) is not int or additional_http_attempts < 0:
        raise ValueError('additional_http_attempts must be a nonnegative integer')
    return additional_school_calls, additional_http_attempts


def budget_limits(manifest, *, additional_school_calls=0,
                  additional_http_attempts=None):
    additional_school_calls, additional_http_attempts = _additional_budget(
        additional_school_calls, additional_http_attempts)
    caps = manifest['budget_plan']['hard_caps']
    return dict(
        school_logical_cap=int(caps['expected_school_logical_calls']) + additional_school_calls,
        http_attempt_cap=int(caps['overall_http_attempt_cap']) + additional_http_attempts,
        repair_cap=int(manifest['budget_plan']['deepseek_repair']['max_calls']),
        post_stage_school_cap=int(caps['post_stage_school_http']),
        original_school_logical_cap=int(caps['expected_school_logical_calls']),
        original_http_attempt_cap=int(caps['overall_http_attempt_cap']),
        additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts,
    )


def remaining_budget(manifest, usage, *, additional_school_calls=0,
                     additional_http_attempts=None):
    limits = budget_limits(
        manifest, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    return dict(
        limits=limits,
        school_logical_remaining=max(
            0, limits['school_logical_cap'] - int(usage.get('school_logical_calls') or 0)),
        http_attempts_remaining=max(
            0, limits['http_attempt_cap'] - int(usage.get('http_attempts') or 0)),
        repair_remaining=max(
            0, limits['repair_cap'] - int(usage.get('deepseek_repair_calls') or 0)),
        reset_budget=False,
        training_eligible=False,
    )


def record_budget_addendum(store, manifest, run_id, *, additional_school_calls,
                           additional_http_attempts=None, approval_basis=None):
    """Append one immutable supplemental-budget addendum above the original caps.

    The approved manifest digest is unchanged; the addendum only raises the
    school logical-call and HTTP-attempt ceilings for this run.  DeepSeek
    repair calls are not extended and the budget is never reset.
    """
    additional_school_calls, additional_http_attempts = _additional_budget(
        additional_school_calls, additional_http_attempts)
    if additional_school_calls == 0 and additional_http_attempts == 0:
        raise ValueError('budget addendum requires a positive extension')
    original = budget_limits(manifest)
    effective = budget_limits(
        manifest, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    payload = dict(
        version=SUPPLEMENT_VERSION,
        kind=BUDGET_ADDENDUM_KIND,
        run_id=str(run_id),
        manifest_digest=digest(manifest),
        approval_basis=str(approval_basis or 'explicit supplemental budget addendum'),
        original_limits=original,
        effective_limits=effective,
        additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts,
        deepseek_additional_calls=0,
        provider='university',
        expected_school_model=manifest['model_guard']['expected_school_model'],
        budget_reset=False,
        training_eligible=False,
        formal_export=False,
    )
    record_id = BUDGET_ADDENDUM_PREFIX + digest([run_id, digest(payload)])
    store.append('raw', record_id, payload)
    return dict(payload, addendum_record_id=record_id)


def _private_material():
    """Rebuild the deterministic private task view without touching a run Store."""
    with tempfile.TemporaryDirectory(prefix='trial7-audit-material-') as tmp:
        vault = Store(Path(tmp) / 'vault')
        manifest = t7.build_trial7_manifest(vault)
        lw_jobs = {
            row['id']: vault.read(row['evaluator_ref'])
            for row in manifest['task_families']['lw_d']['manifest']['jobs']
        }
        role_tasks = {
            row['id']: vault.read(row['evaluator_ref'])
            for row in manifest['task_families']['independent_roles']['tasks']
        }
        real_records = {
            row['id']: vault.read(row['evaluator_ref'])
            for row in manifest['task_families']['real_repo']['tasks']
        }
    return manifest, lw_jobs, role_tasks, real_records


def supplement_role_tasks():
    """Return the original independent role tasks with only confirmed fixes.

    L0 single-turn tasks receive the public contract excerpt and are constrained
    to their terminal kind by ``trial7_runner._run_independent_roles``.  The L3
    task projection receives the exact masked line it must put in ``original``;
    no private reference implementation or answer is added.
    """
    tasks = t7.independent_role_task_definitions()
    for task in tasks:
        if task['id'] == 'lw-t7:role-l0-reply':
            task['projection']['request'] = (
                task['projection']['request']
                + ' Public contract excerpt: clamp_percent(value) -> int requires '
                  'an exact integer (bool is rejected with ValueError); integers '
                  'outside the 0..100 range are saturated to the inclusive '
                  'endpoints 0 and 100; the return value is an int and no input '
                  'is mutated.')
            task['projection']['constraints'] = list(
                task['projection'].get('constraints') or []) + [
                    'Single-turn task: return kind l0_reply directly; do not call tools.']
        elif task['id'] == 'lw-t7:role-l0-delivery':
            task['projection']['request'] = (
                task['projection']['request']
                + ' Public contract excerpt: normalize_tag(tag) -> str requires '
                  'an exact str (otherwise ValueError); strips leading and '
                  'trailing whitespace and lowercases; an empty trimmed value '
                  'raises ValueError; runs of internal whitespace become a '
                  'single underscore.')
            task['projection']['constraints'] = list(
                task['projection'].get('constraints') or []) + [
                    'Single-turn task: return kind l0_final_delivery with status '
                    'DELIVERED directly; do not call tools.']
        elif task['id'] == 'lw-t7:role-l3-patch':
            masked_line = task.get('stub_output', {}).get('original')
            if not isinstance(masked_line, str) or not masked_line:
                raise ValueError('L3 role task lacks masked original line')
            task['projection']['constraints'] = list(
                task['projection'].get('constraints') or []) + [
                    'Exact current line 2 text for the original field: ' + masked_line]
    # Validate the revised projections with the unchanged frozen schemas.
    for task in tasks:
        layered.validate_role_projection(
            task['role'], task['projection'], view=task['view'])
    return tasks


def _allowed_forbidden(job, rows, store):
    forbidden, _answer, _canary = lwb._leak_meta(job)
    evidence_texts = []
    for _rid, row in rows:
        if (row.get('kind') == 'layered-information-recovery'
                and row.get('task_id') == job['id'] and row.get('evidence_ref')):
            try:
                evidence = store.read(row['evidence_ref'])
            except Exception:
                continue
            if isinstance(evidence, str):
                try:
                    evidence = json.loads(evidence)
                except ValueError:
                    pass
            evidence_texts.append(canonical(evidence))
    haystack = '\n'.join(evidence_texts).casefold()
    return [term for term in forbidden if term.casefold() in haystack]


def _audit_lw_job(store, run_id, job, rows, completed_calls, work_items):
    task_id = job['id']
    task_rows = [
        row for _rid, row in rows
        if row.get('task_id') == task_id and str(row.get('run_id')) == str(run_id)
    ]
    visible = [row for row in task_rows if row.get('kind') == 'teacher-visible-input']
    proposals = [row for row in task_rows if row.get('kind') == 'teacher-proposal']
    settlements = [row for row in task_rows if row.get('kind') == 'teacher-model-settlement']
    calls = [row for row in completed_calls if row.get('task_id') == task_id]
    allowed = _allowed_forbidden(job, rows, store)
    texts = {
        'masked_source': job.get('source') or '',
        'public_task': canonical(lwb._public_task(job)),
        'system_prompt': '\n'.join([
            lwb._l1_prompt(), lwb._l2_prompt(job), lwb._l3_prompt()]),
    }
    for row in visible:
        ref = row.get('projection_ref')
        if not isinstance(ref, str):
            continue
        try:
            texts['visible:' + str(row.get('call_key') or ref)] = canonical(store.read(ref))
        except Exception:
            continue
    leak = lwb._scan_texts(job, texts, allow_forbidden=allowed)
    result = work_items.get(task_id, {})
    return dict(
        task_id=task_id,
        family='lw_d',
        terminal_status=result.get('status'),
        terminal=result.get('status') in {'PASS', 'FAILED', 'SAFE_STOP'},
        trace_calls=len(calls),
        trace_completed=sum(1 for row in calls if row.get('completed')),
        trajectory=dict(
            visible=len(visible), proposal=len(proposals),
            settlement=len(settlements),
            balanced=bool(len(visible) == len(proposals) == len(settlements) == len(calls)),
        ),
        leak_audit=dict(
            clean=bool(leak['clean']),
            hits=copy.deepcopy(leak['hits']),
            answer_hits=copy.deepcopy(leak['answer_hits']),
            canary_present=bool(leak['canary_present']),
            canary_hit_locations=copy.deepcopy(leak['canary_hit_locations']),
            allowed_forbidden=allowed,
            scanned_positions=['masked_source', 'public_task', 'system_prompt',
                               'teacher_visible_input'],
            training_eligible=False,
        ),
        training_eligible=False,
    )


def _audit_role_task(store, run_id, task, rows, completed_calls):
    task_id = task['id']
    calls = [row for row in completed_calls if row.get('task_id') == task_id]
    verifications = [
        row for _rid, row in rows
        if row.get('kind') == 'trial7-role-independent-verification'
        and row.get('task_id') == task_id
    ]
    trajectories = [
        row for _rid, row in rows
        if row.get('kind') == 'layered-role-trajectory'
        and row.get('node_id') == task_id
        and str(row.get('run_id')) == str(run_id)
    ]
    views = [
        row for _rid, row in rows
        if row.get('kind') == 'lw-view-record'
        and row.get('task_id') == task_id
        and str(row.get('run')) == str(run_id)
    ]
    if verifications:
        verification = verifications[-1]
        status = verification.get('status')
        reason = verification.get('reason')
    elif trajectories:
        last = trajectories[-1]
        status = 'FAILED' if last.get('status') == 'REJECTED' else last.get('status')
        reason = ((last.get('error') or {}).get('reason')
                  if isinstance(last.get('error'), dict) else None)
    else:
        status = None
        reason = 'missing role trajectory'
    leak = lwb._scan_texts(task, {
        'projection': canonical(task.get('projection') or {}),
        'description': task.get('description') or '',
    })
    output_canary = False
    for view in views:
        raw_ref = view.get('raw_ref')
        if not isinstance(raw_ref, str):
            continue
        try:
            raw_text = canonical(store.read(raw_ref))
        except Exception:
            continue
        if task.get('private_canary') and str(task['private_canary']) in raw_text:
            output_canary = True
    return dict(
        task_id=task_id,
        family='independent_roles',
        role=task.get('role'),
        terminal_status=status,
        terminal=status in {'PASS', 'FAIL', 'FAILED', 'UNKNOWN', 'SAFE_STOP'},
        reason=reason,
        trace_calls=len(calls),
        trace_completed=sum(1 for row in calls if row.get('completed')),
        trajectory=dict(
            role_views=len(views), role_trajectories=len(trajectories),
            verification_records=len(verifications),
        ),
        leak_audit=dict(
            clean=bool(leak['clean'] and not output_canary),
            hits=copy.deepcopy(leak['hits']),
            answer_hits=copy.deepcopy(leak['answer_hits']),
            canary_present=bool(leak['canary_present'] or output_canary),
            output_canary_present=bool(output_canary),
            training_eligible=False,
        ),
        training_eligible=False,
    )


def _audit_real_repo_task(store, run_id, record, rows, completed_calls, work_items):
    task = record['task']
    oracle = record['oracle']
    task_id = task['task_id']
    candidates = [
        row for _rid, row in rows
        if row.get('kind') == 'lw-decision-candidate'
        and row.get('task_id') == task_id
        and str(row.get('run_id')) == str(run_id)
    ]
    verifications = [
        row for _rid, row in rows
        if row.get('kind') == 'real-repo-independent-verification'
        and row.get('task_id') == task_id
    ]
    calls = [row for row in completed_calls if row.get('task_id') == task_id]
    task_work = work_items.get(task_id, [])
    terminal = bool(task_work) and all(
        row.get('status') in {'DONE', 'FAILED'} for row in task_work)
    target = oracle.get('target_text') or ''
    projection_refs = set()
    for _rid, row in rows:
        if row.get('task_id') != task_id and row.get('node') != task_id:
            continue
        if row.get('kind') in {'lw-view-record', 'layered-role-trajectory'}:
            ref = row.get('projection_ref')
            if isinstance(ref, str):
                projection_refs.add(ref)
    target_hits = []
    for ref in sorted(projection_refs):
        try:
            text = canonical(store.read(ref))
        except Exception:
            continue
        if target and target in text:
            target_hits.append(ref)
    statuses = {}
    latest_by_candidate = {}
    for row in verifications:
        status = row.get('status')
        statuses[status] = statuses.get(status, 0) + 1
        latest_by_candidate[row.get('candidate_id')] = status
    latest_statuses = {}
    for status in latest_by_candidate.values():
        latest_statuses[status] = latest_statuses.get(status, 0) + 1
    return dict(
        task_id=task_id,
        family='real_repo',
        condition=task.get('condition'),
        terminal_status='DONE' if terminal else ('INCOMPLETE' if task_work else None),
        terminal=terminal,
        work_items=len(task_work),
        candidates=len(candidates),
        verifications=len(verifications),
        verification_statuses=statuses,
        latest_verification_statuses=latest_statuses,
        trace_calls=len(calls),
        trace_completed=sum(1 for row in calls if row.get('completed')),
        leak_audit=dict(
            clean=not target_hits,
            target_in_projection=bool(target_hits),
            hit_projection_refs=target_hits,
            scanned_positions=['task_public_context', 'role_projections',
                               'stored_projections'],
            training_eligible=False,
        ),
        training_eligible=False,
    )


def audit_trial7_run(store, manifest, run_id, *, extra_http_attempts=0,
                     additional_school_calls=0, additional_http_attempts=None,
                     append=True):
    """Audit all terminal trajectories, trace completeness, leaks and budgets."""
    manifest_material, lw_jobs, role_tasks, real_records = _private_material()
    if digest(manifest_material) != digest(manifest):
        raise ValueError('deterministic manifest material differs from supplied manifest')
    rows = _raw_rows(store)
    ledger = TraceLedger(store)
    completed_calls = ledger.completed_calls(run_id)
    in_flight = ledger.in_flight_calls(run_id)
    work_items = {}
    lw_summary = {}
    for rid, row in rows:
        if rid.startswith('teacher-batch-job:') or row.get('kind') == 'teacher-batch-job':
            lw_summary[row.get('job')] = row
    with store.connect() as db:
        for task_id, role, status, payload in db.execute(
                "SELECT task_id,role,status,payload FROM role_work WHERE run_id=?",
                (str(run_id),)):
            work_items.setdefault(task_id, []).append(dict(
                task_id=task_id, role=role, status=status))

    lw_audit = [
        _audit_lw_job(store, run_id, job, rows, completed_calls, lw_summary)
        for task_id, job in sorted(lw_jobs.items())
    ]
    role_audit = [
        _audit_role_task(store, run_id, task, rows, completed_calls)
        for task_id, task in sorted(role_tasks.items())
    ]
    real_audit = [
        _audit_real_repo_task(
            store, run_id, record, rows, completed_calls, work_items)
        for task_id, record in sorted(real_records.items())
    ]
    all_tasks = [*lw_audit, *role_audit, *real_audit]
    leaked = [row['task_id'] for row in all_tasks
              if not row.get('leak_audit', {}).get('clean')]
    terminal_failures = [row['task_id'] for row in all_tasks
                         if not row.get('terminal')]
    trace_failures = [
        row['task_id'] for row in all_tasks
        if row.get('trace_calls', 0) <= 0
        or row.get('trace_completed') != row.get('trace_calls')
        or (row.get('trajectory', {}).get('balanced') is False)
    ]
    eligible_true = []
    for rid, row in rows:
        hits = _recursive_eligible_true(row)
        if hits:
            eligible_true.append(dict(record_id=rid, paths=hits[:8]))
    usage = usage_snapshot(
        store, run_id, extra_http_attempts=extra_http_attempts)
    budget = remaining_budget(
        manifest, usage, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    addenda = [
        row for _rid, row in rows
        if row.get('kind') == BUDGET_ADDENDUM_KIND
        and str(row.get('run_id')) == str(run_id)
    ]
    existing_scored = [
        row for _rid, row in rows
        if row.get('kind') == 'role-soft-evaluation-4b'
        and str(row.get('run_id')) == str(run_id)
    ]
    payload = dict(
        version=SUPPLEMENT_VERSION,
        kind=AUDIT_KIND,
        run_id=run_id,
        training_eligible=False,
        formal_export=False,
        tasks=lw_audit + role_audit + real_audit,
        priority_label_leak_audit=next(
            (row for row in lw_audit
             if row['task_id'] == 'lw-t10:priority_label-l3-gap'), None),
        trace_audit=dict(
            completed_calls=len(completed_calls),
            in_flight_calls=len(in_flight),
            in_flight=copy.deepcopy(in_flight),
            per_task_failures=trace_failures,
            complete=not trace_failures and not in_flight,
            training_eligible=False,
        ),
        leak_audit=dict(
            tasks=all_tasks and len(all_tasks) or 0,
            leaked_tasks=leaked,
            clean=not leaked,
            training_eligible=False,
        ),
        terminal_audit=dict(
            all_terminal=not terminal_failures,
            failures=terminal_failures,
            training_eligible=False,
        ),
        training_eligible_audit=dict(
            true_records=eligible_true,
            clean=not eligible_true,
            training_eligible=False,
        ),
        scoring=dict(
            evaluations=len(existing_scored),
            unknown=sum(
                1 for row in existing_scored
                if row.get('soft_evaluation_status') == 'UNKNOWN'),
            scored=sum(
                1 for row in existing_scored
                if (row.get('soft_evaluation_status') or 'SCORED') == 'SCORED'),
            training_eligible=False,
        ),
        usage=usage,
        budget=budget,
        budget_addendum=(copy.deepcopy(addenda[-1]) if addenda else None),
        counts=dict(
            lw_d=len(lw_audit),
            independent_roles=len(role_audit),
            real_repo=len(real_audit),
            total_tasks=len(all_tasks),
        ),
    )
    if append:
        record_id = AUDIT_RECORD_PREFIX + digest([run_id, digest(payload)])
        store.append('raw', record_id, payload)
        return dict(payload, audit_record_id=record_id)
    return payload


def reverify_existing_independent_roles(store, run_id):
    """Append re-verifications for existing role outputs without any API call."""
    _manifest, _lw_jobs, role_tasks, _real_records = _private_material()
    results = []
    rows = _raw_rows(store)
    for task_id, task in sorted(role_tasks.items()):
        relevant = [
            row for _rid, row in rows
            if row.get('kind') == 'lw-view-record'
            and row.get('task_id') == task_id
            and str(row.get('run')) == str(run_id)
        ]
        if not relevant:
            results.append(dict(task_id=task_id, status='NO_OUTPUT'))
            continue
        view = relevant[-1]
        raw_ref = view.get('raw_ref')
        if not isinstance(raw_ref, str):
            results.append(dict(task_id=task_id, status='NO_RAW_OUTPUT'))
            continue
        value = store.read(raw_ref)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        verdict = t7.verify_role_task(task, value, store=store)
        results.append(dict(
            task_id=task_id,
            role=task.get('role'),
            status=verdict.get('status'),
            executed=verdict.get('executed'),
            honest_unknown=verdict.get('honest_unknown'),
            checks=copy.deepcopy(verdict.get('checks') or {}),
            reason=verdict.get('reason'),
            verification_ref=verdict.get('verification_ref'),
        ))
    return dict(version=SUPPLEMENT_VERSION, run_id=run_id,
                results=results, training_eligible=False)


def reverify_existing_real_repo_l3(store, manifest, run_id):
    """Re-run the fixed completion verifier on existing L3 candidates (zero API)."""
    _manifest, _lw_jobs, _role_tasks, real_records = _private_material()
    rows = _raw_rows(store)
    results = []
    for task_id, record in sorted(real_records.items()):
        for _rid, row in rows:
            if (row.get('kind') != 'lw-decision-candidate'
                    or row.get('task_id') != task_id
                    or row.get('role') != 'L3'
                    or str(row.get('run_id')) != str(run_id)):
                continue
            raw_ref = row.get('raw_ref')
            if not isinstance(raw_ref, str):
                continue
            value = store.read(raw_ref)
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    pass
            verdict = real_teacher.verify_candidate(
                store, record['task'], record['oracle'], 'L3',
                row.get('candidate_id'), value)
            results.append(dict(
                task_id=task_id,
                candidate_id=row.get('candidate_id'),
                status=verdict.get('status'),
                executed=verdict.get('executed'),
                honest_unknown=verdict.get('honest_unknown'),
                negative_sample=verdict.get('negative_sample'),
                checks=copy.deepcopy(verdict.get('checks') or {}),
                verification_ref=verdict.get('verification_ref'),
                training_eligible=False,
            ))
    return dict(version=SUPPLEMENT_VERSION, run_id=run_id,
                results=results, training_eligible=False)


def run_scoring_supplement(store, manifest, teacher, *, run_id,
                           approved_manifests, selected_candidate_ids=None,
                           max_candidates=None, prior_usage=None,
                           extra_http_attempts=0, fixture_transport=False,
                           max_format_retries=1, transcripts=None,
                           additional_school_calls=0, additional_http_attempts=None,
                           budget_approval_basis=None):
    """Continue scoring only, skipping already-completed candidate evaluations."""
    manifest_digest = digest(manifest)
    trial7._guard_teacher(
        teacher, None, store=store, manifest=manifest,
        approved_manifests=approved_manifests,
        fixture_transport=fixture_transport, transcripts=transcripts)
    addendum = None
    if additional_school_calls or additional_http_attempts:
        addendum = record_budget_addendum(
            store, manifest, run_id,
            additional_school_calls=additional_school_calls,
            additional_http_attempts=additional_http_attempts,
            approval_basis=budget_approval_basis)
    usage_before = usage_snapshot(
        store, run_id, extra_http_attempts=extra_http_attempts)
    if prior_usage is not None:
        for key in ('school_logical_calls', 'deepseek_repair_calls', 'http_attempts'):
            usage_before[key] = max(
                int(usage_before.get(key) or 0), int(prior_usage.get(key) or 0))
    remaining = remaining_budget(
        manifest, usage_before, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    allowed = min(remaining['school_logical_remaining'],
                  remaining['http_attempts_remaining'])
    if max_candidates is not None:
        allowed = min(allowed, int(max_candidates))
    if allowed <= 0:
        return dict(
            version=SUPPLEMENT_VERSION, run_id=run_id, status='BUDGET_EXHAUSTED',
            usage_before=usage_before, usage_after=usage_before,
            budget=remaining, with_budget=False, training_eligible=False)
    post_budget = trial7.Trial7PostBudget(
        allowed, arm=lwb.ARM, shared=None, repair_limit=0)
    teacher.budget = post_budget
    teacher.retry_tracker = ablation.RetryTracker(store, run_id, lwb.ARM)
    teacher.retry_events = teacher.retry_tracker.events
    teacher.run_id = run_id
    teacher.arm = lwb.ARM
    rows = _raw_rows(store)
    prior_indexes = []
    for _rid, row in rows:
        if (row.get('kind') in {'trial7-scoring-call', 'trial7-scoring-attempt'}
                and str(row.get('run_id')) == str(run_id)):
            try:
                prior_indexes.append(int(row.get('call_index') or 0))
            except (TypeError, ValueError):
                pass
    assessor = trial7.SchoolSoftAssessor(
        teacher, store=store, run_id=run_id,
        max_format_retries=max_format_retries,
        starting_call_index=max(prior_indexes or [0]))
    scoring = trial7._run_scoring_feedback(
        store, teacher, manifest, run_id=run_id, assessor=assessor,
        skip_existing=True,
        selected_candidate_ids=selected_candidate_ids,
        max_candidates=allowed)
    usage_after = usage_snapshot(
        store, run_id, extra_http_attempts=extra_http_attempts)
    remaining_after = remaining_budget(
        manifest, usage_after, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    stop_reason = getattr(assessor, 'stop_reason', None)
    if stop_reason:
        status = 'STOPPED'
    elif remaining_after['school_logical_remaining'] <= 0:
        status = 'BUDGET_EXHAUSTED'
    elif scoring.get('unprocessed_candidates'):
        status = 'PARTIAL'
    else:
        status = 'COMPLETE'
    return dict(
        version=SUPPLEMENT_VERSION,
        run_id=run_id,
        status=status,
        stop_reason=stop_reason,
        manifest_digest=manifest_digest,
        allowed_candidates=allowed,
        scoring=scoring,
        budget_snapshot=post_budget.snapshot(),
        budget_addendum=addendum,
        usage_before=usage_before,
        usage_after=usage_after,
        budget=remaining_after,
        with_budget=False,
        training_eligible=False,
    )

def run_role_supplement(store, manifest, teacher, *, run_id, approved_manifests,
                        task_ids, prior_usage=None, extra_http_attempts=0,
                        fixture_transport=False, transcripts=None,
                        additional_school_calls=0, additional_http_attempts=None,
                        budget_approval_basis=None):
    """Run only the selected independent role tasks with fixed projections."""
    manifest_digest = digest(manifest)
    trial7._guard_teacher(
        teacher, None, store=store, manifest=manifest,
        approved_manifests=approved_manifests,
        fixture_transport=fixture_transport, transcripts=transcripts)
    tasks_by_id = {task['id']: task for task in supplement_role_tasks()}
    selected_ids = list(dict.fromkeys(str(item) for item in task_ids))
    unknown = [task_id for task_id in selected_ids if task_id not in tasks_by_id]
    if unknown:
        raise ValueError('unknown independent role task(s): ' + ','.join(unknown))
    addendum = None
    if additional_school_calls or additional_http_attempts:
        addendum = record_budget_addendum(
            store, manifest, run_id,
            additional_school_calls=additional_school_calls,
            additional_http_attempts=additional_http_attempts,
            approval_basis=budget_approval_basis)
    usage_before = usage_snapshot(
        store, run_id, extra_http_attempts=extra_http_attempts)
    if prior_usage is not None:
        for key in ('school_logical_calls', 'deepseek_repair_calls', 'http_attempts'):
            usage_before[key] = max(
                int(usage_before.get(key) or 0), int(prior_usage.get(key) or 0))
    remaining = remaining_budget(
        manifest, usage_before, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    allowed = min(remaining['school_logical_remaining'],
                  remaining['http_attempts_remaining'])
    if len(selected_ids) > allowed:
        return dict(
            version=SUPPLEMENT_VERSION, run_id=run_id,
            status='BUDGET_EXHAUSTED', requested_tasks=selected_ids,
            needed_calls=len(selected_ids), allowed_calls=allowed,
            usage_before=usage_before, usage_after=usage_before,
            budget=remaining, budget_addendum=addendum,
            with_budget=False, training_eligible=False)
    post_budget = trial7.Trial7PostBudget(
        int(allowed), arm=lwb.ARM, shared=None, repair_limit=0)
    teacher.budget = post_budget
    teacher.retry_tracker = ablation.RetryTracker(store, run_id, lwb.ARM)
    teacher.retry_events = teacher.retry_tracker.events
    teacher.run_id = run_id
    teacher.arm = lwb.ARM
    selected_tasks = [tasks_by_id[task_id] for task_id in selected_ids]
    role_result = trial7._run_independent_roles(
        store, teacher, manifest, selected_tasks, run_id=run_id,
        invocation_suffix='s1', attempt=2)
    usage_after = usage_snapshot(
        store, run_id, extra_http_attempts=extra_http_attempts)
    rows_after = role_result.get('results') or []
    stop_rows = [row for row in rows_after if row.get('status') == 'STOPPED']
    cap_rows = [row for row in rows_after
                if row.get('error_type') == 'CallCapReached'
                or row.get('status') == 'BUDGET_EXHAUSTED']
    remaining_after = remaining_budget(
        manifest, usage_after, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    if stop_rows:
        status = 'STOPPED'
        stop_reason = stop_rows[0].get('stop_reason') or stop_rows[0].get('reason')
    elif cap_rows or remaining_after['school_logical_remaining'] <= 0:
        status = 'BUDGET_EXHAUSTED'
        stop_reason = 'school or HTTP call ceiling reached'
    else:
        status = 'COMPLETE'
        stop_reason = None
    return dict(
        version=SUPPLEMENT_VERSION,
        run_id=run_id,
        status=status,
        stop_reason=stop_reason,
        manifest_digest=manifest_digest,
        results=role_result,
        budget_snapshot=post_budget.snapshot(),
        budget_addendum=addendum,
        usage_before=usage_before,
        usage_after=usage_after,
        budget=remaining_after,
        with_budget=False,
        training_eligible=False,
    )


def main(argv=None):
    from .legacy_entries import ensure_not_production as _ensure_not_production
    _ensure_not_production("trial7_supplement", argv)
    parser = argparse.ArgumentParser(
        description='Task-specific trial-7 fix-supplement continuation')
    parser.add_argument('--mode', choices=('scoring', 'roles', 'audit', 'feedback-loop'), required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--store-root', type=Path, required=True)
    parser.add_argument('--approved-digest', action='append', default=[])
    parser.add_argument('--expected-school-model', default=t7.EXPECTED_SCHOOL_MODEL)
    parser.add_argument('--candidate-id', action='append', default=[])
    parser.add_argument('--role-task-id', action='append', default=[])
    parser.add_argument('--parent-candidate-id', default=None)
    parser.add_argument('--candidate-count', type=int, default=2)
    parser.add_argument('--budget-calls', type=int, default=None)
    parser.add_argument('--max-candidates', type=int, default=None)
    parser.add_argument('--max-format-retries', type=int, default=1)
    parser.add_argument('--extra-prior-http-attempts', type=int, default=0)
    parser.add_argument('--additional-school-calls', type=int, default=0)
    parser.add_argument('--additional-http-attempts', type=int, default=None)
    parser.add_argument('--budget-approval-basis', default=None)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--summary-path', type=Path, default=None)
    parser.add_argument('--timeout-seconds', type=float, default=360)
    parser.add_argument('--max-output-tokens', type=int, default=8192)
    parser.add_argument('--min-interval-seconds', type=float, default=7.5)
    parser.add_argument('--temperature', type=float, default=0)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix='trial7-supplement-vault-') as tmp:
        vault = Store(Path(tmp) / 'vault')
        manifest = t7.build_trial7_manifest(vault)
    result = None
    if args.mode == 'audit':
        store = Store(args.store_root)
        result = audit_trial7_run(
            store, manifest, args.run_id,
            extra_http_attempts=args.extra_prior_http_attempts,
            additional_school_calls=args.additional_school_calls,
            additional_http_attempts=args.additional_http_attempts,
            append=True)
    else:
        manifest_digest = digest(manifest)
        if manifest_digest not in args.approved_digest:
            result = dict(status='BLOCKED', reason='manifest digest not approved',
                          manifest_digest=manifest_digest, training_eligible=False)
        elif not args.live:
            result = dict(status='BLOCKED', reason='live execution requires --live',
                          manifest_digest=manifest_digest, training_eligible=False)
        else:
            preflight = t7.preflight(
                environ=os.environ, expected_school_model=args.expected_school_model)
            if preflight.get('status') != 'PREFLIGHT':
                result = preflight
            else:
                store = Store(args.store_root)
                school = ndt.NDTRoleProducer(
                    environ=os.environ, budget=None, provider_name='university',
                    view=lw.LIGHTWEIGHT_VIEW,
                    default_model=args.expected_school_model,
                    timeout_seconds=float(args.timeout_seconds),
                    max_output_tokens=args.max_output_tokens,
                    rate_limiter=ablation.RateLimiter(args.min_interval_seconds),
                    max_transport_retries=2, store=store, run_id=args.run_id,
                    arm=lwb.ARM, temperature=args.temperature)
                if args.mode == 'scoring':
                    result = run_scoring_supplement(
                        store, manifest, school, run_id=args.run_id,
                        approved_manifests=args.approved_digest,
                        selected_candidate_ids=args.candidate_id or None,
                        max_candidates=args.max_candidates,
                        extra_http_attempts=args.extra_prior_http_attempts,
                        max_format_retries=args.max_format_retries,
                        additional_school_calls=args.additional_school_calls,
                        additional_http_attempts=args.additional_http_attempts,
                        budget_approval_basis=args.budget_approval_basis)
                elif args.mode == 'feedback-loop':
                    if not args.parent_candidate_id:
                        parser.error('--parent-candidate-id is required for feedback-loop')
                    result = run_feedback_candidate_loop(
                        store, manifest, school, run_id=args.run_id,
                        approved_manifests=args.approved_digest,
                        parent_candidate_id=args.parent_candidate_id,
                        candidate_count=args.candidate_count,
                        extra_http_attempts=args.extra_prior_http_attempts,
                        budget_calls=args.budget_calls,
                        additional_school_calls=args.additional_school_calls,
                        additional_http_attempts=args.additional_http_attempts,
                        budget_approval_basis=args.budget_approval_basis)
                else:
                    result = run_role_supplement(
                        store, manifest, school, run_id=args.run_id,
                        approved_manifests=args.approved_digest,
                        task_ids=args.role_task_id or [
                            task['id'] for task in supplement_role_tasks()],
                        extra_http_attempts=args.extra_prior_http_attempts,
                        additional_school_calls=args.additional_school_calls,
                        additional_http_attempts=args.additional_http_attempts,
                        budget_approval_basis=args.budget_approval_basis)
    text = canonical(result)
    if args.summary_path is not None:
        args.summary_path.parent.mkdir(parents=True, exist_ok=True)
        args.summary_path.write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0 if result.get('status') not in {
        'BLOCKED', 'BUDGET_EXHAUSTED', 'STOPPED', 'PARTIAL'} else 1


if __name__ == '__main__':
    raise SystemExit(main())

def _latest_candidate_evaluation(store, candidate_id):
    rows = _raw_rows(store)
    found = [
        row for _rid, row in rows
        if row.get('kind') == 'role-soft-evaluation-4b'
        and row.get('candidate_id') == candidate_id
    ]
    return found[-1] if found else None


def _next_scoring_index(store, run_id):
    indexes = []
    for _rid, row in _raw_rows(store):
        if (row.get('kind') in {'trial7-scoring-call', 'trial7-scoring-attempt'}
                and str(row.get('run_id')) == str(run_id)):
            try:
                indexes.append(int(row.get('call_index') or 0))
            except (TypeError, ValueError):
                pass
    return max(indexes or [0])


def _next_trace_attempt(store, run_id, task_id, role):
    attempts = []
    with store.connect() as db:
        for (attempt,) in db.execute(
                "SELECT attempt FROM trace_calls WHERE run_id=? AND task_id=? AND layer=?",
                (str(run_id), str(task_id), str(role))):
            try:
                attempts.append(int(attempt))
            except (TypeError, ValueError):
                pass
    return max(attempts or [0]) + 1


def _public_feedback(evaluation, candidate_output):
    quality = evaluation.get('quality') or {}
    alignment = evaluation.get('alignment') or {}
    feedback = dict(
        reason=('Use this independent public 4b soft evaluation to improve the '
                'candidate while preserving the public contract; do not guess '
                'hidden source or oracle material.'),
        quality_aggregate=copy.deepcopy(evaluation.get('quality_aggregate')),
        alignment_aggregate=copy.deepcopy(evaluation.get('alignment_aggregate')),
        quality={name: dict(score=(row or {}).get('score'),
                            evidence=(row or {}).get('evidence'),
                            reason=(row or {}).get('reason'))
                 for name, row in quality.items()},
        alignment={name: dict(score=(row or {}).get('score'),
                              evidence=(row or {}).get('evidence'),
                              reason=(row or {}).get('reason'))
                   for name, row in alignment.items()},
        previous_candidate=copy.deepcopy(candidate_output),
    )
    _reject = feedback4b._reject_hidden
    _reject(feedback)
    public(feedback)
    return feedback


def run_feedback_candidate_loop(store, manifest, teacher, *, run_id,
                                approved_manifests, parent_candidate_id,
                                candidate_count=2, prior_usage=None,
                                extra_http_attempts=0, fixture_transport=False,
                                transcripts=None, budget_calls=None,
                                additional_school_calls=0,
                                additional_http_attempts=None,
                                budget_approval_basis=None):
    """Run score -> public feedback -> teacher n=2 -> verify -> rescore.

    The loop refuses to start when the remaining approved budget cannot cover
    the parent score (only if the parent has never been evaluated), one teacher
    multi-candidate call, and the post-revision scores.
    """
    if type(candidate_count) is not int or not 1 <= candidate_count <= 3:
        raise ValueError('candidate_count must be in 1..3')
    trial7._guard_teacher(
        teacher, None, store=store, manifest=manifest,
        approved_manifests=approved_manifests,
        fixture_transport=fixture_transport, transcripts=transcripts)
    parent_row = store.get('raw', parent_candidate_id)
    if (not isinstance(parent_row, dict)
            or parent_row.get('kind') != 'lw-decision-candidate'):
        raise ValueError('parent must be an existing lw-decision-candidate')
    task_id = parent_row.get('task_id')
    role = parent_row.get('role')
    _manifest, _lw_jobs, _role_tasks, real_records = _private_material()
    if task_id not in real_records:
        raise ValueError('feedback loop currently supports real-repo candidates only')
    task = real_records[task_id]['task']
    oracle = real_records[task_id]['oracle']
    if role not in {'L1', 'L2', 'L3'}:
        raise ValueError('unsupported candidate role')
    parent_output = store.read(parent_row['raw_ref'])
    if isinstance(parent_output, str):
        try:
            parent_output = json.loads(parent_output)
        except ValueError:
            pass
    parent_input = store.read(parent_row['input_ref'])
    parent_eval = _latest_candidate_evaluation(store, parent_candidate_id)
    usage_before = usage_snapshot(
        store, run_id, extra_http_attempts=extra_http_attempts)
    if prior_usage is not None:
        for key in ('school_logical_calls', 'deepseek_repair_calls', 'http_attempts'):
            usage_before[key] = max(
                int(usage_before.get(key) or 0), int(prior_usage.get(key) or 0))
    remaining = remaining_budget(
        manifest, usage_before, additional_school_calls=additional_school_calls,
        additional_http_attempts=additional_http_attempts)
    needed = (0 if parent_eval is not None else 1) + 1 + candidate_count
    allowed = min(remaining['school_logical_remaining'],
                  remaining['http_attempts_remaining'])
    if budget_calls is not None:
        if type(budget_calls) is not int or budget_calls < needed:
            raise ValueError('budget_calls must cover the loop calls')
        allowed = min(allowed, budget_calls)
    if allowed < needed:
        return dict(
            version=SUPPLEMENT_VERSION, run_id=run_id, status='BUDGET_EXHAUSTED',
            requested_parent=parent_candidate_id, needed_calls=needed,
            allowed_calls=allowed, usage_before=usage_before,
            usage_after=usage_before, budget=remaining, with_budget=False,
            training_eligible=False)
    post_budget = trial7.Trial7PostBudget(
        allowed, arm=lwb.ARM, shared=None, repair_limit=0)
    teacher.budget = post_budget
    teacher.retry_tracker = ablation.RetryTracker(store, run_id, lwb.ARM)
    teacher.retry_events = teacher.retry_tracker.events
    teacher.run_id = run_id
    teacher.arm = lwb.ARM
    assessor = trial7.SchoolSoftAssessor(
        teacher, store=store, run_id=run_id,
        max_format_retries=1,
        starting_call_index=_next_scoring_index(store, run_id))

    parent_verification = real_teacher.verify_candidate(
        store, task, oracle, role, parent_candidate_id + ':closure-pre',
        parent_output)
    if parent_eval is None:
        parent_eval = feedback4b.evaluate(
            store, parent_candidate_id, assessor,
            work_item_id='trial7-closure-parent:%s:%s' % (task_id, role),
            node_id=task_id, revision='closure-parent')
    feedback = _public_feedback(parent_eval, parent_output)

    projection = copy.deepcopy(parent_input.get('projection') or {})
    projection.setdefault('feedback', [])
    feedback_message = canonical(feedback)
    if len(feedback_message) > layered.resolve_limits()['max_text_chars']:
        feedback_message = feedback_message[:layered.resolve_limits()['max_text_chars'] - 32] + '...[truncated]'
    projection['feedback'].append(dict(code='SCORING_FEEDBACK',
                                       message=feedback_message))
    layered.validate_role_projection(role, projection, view='legacy')

    version = _next_trace_attempt(store, run_id, task_id, role)
    invocation_id = 'trial7-closure:%s:%s:%s' % (task_id, role, version)
    trajectory_id = 'trial7-closure:%s:%s' % (task_id, role)
    sampling_key = '%s:%s:initial' % (task_id, role)
    teacher.configure_decision_sampling({
        sampling_key: dict(candidate_count=candidate_count,
                           temperature=0.6, top_p=0.9, seed=None)})
    runtime = layered.LayeredRuntime(
        teacher, store=store, run_id=run_id, view='legacy',
        routing_mode='evidence', repair_adapter=False,
        versions=lwb._current_view_versions()[0])
    try:
        message = runtime.invoke(
            role, projection, trajectory_id=trajectory_id,
            invocation_id=invocation_id, run_id=run_id, task_id=task_id,
            attempt=version, call_kind='original',
            response_schema=layered.role_output_schema(
                role, projection=projection, view='legacy'),
            system_prompt=layered.load_role_template(role, view='legacy'),
            parent_refs=[parent_candidate_id])
    finally:
        teacher.configure_decision_sampling({})

    new_candidates = [
        row for _rid, row in _raw_rows(store)
        if row.get('kind') == 'lw-decision-candidate'
        and str(row.get('run_id')) == str(run_id)
        and row.get('task_id') == task_id
        and row.get('role') == role
        and int(row.get('attempt') or 0) == int(version)
        and row.get('invocation_id') == invocation_id
    ]
    new_candidates.sort(key=lambda row: int(row.get('choice_index') or 0))
    child_results = []
    for row in new_candidates:
        value = store.read(row['raw_ref'])
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if (row.get('validation') or {}).get('status') != 'VALID':
            child_results.append(dict(
                candidate_id=row.get('candidate_id'),
                validation=copy.deepcopy(row.get('validation')),
                verification=None, evaluation=None,
                training_eligible=False))
            continue
        verdict = real_teacher.verify_candidate(
            store, task, oracle, role, row.get('candidate_id'), value)
        evaluation = feedback4b.evaluate(
            store, row['candidate_id'], assessor,
            work_item_id='trial7-closure-child:%s:%s' % (task_id, role),
            node_id=task_id, revision='closure-v1')
        child_results.append(dict(
            candidate_id=row.get('candidate_id'),
            validation=copy.deepcopy(row.get('validation')),
            verification=dict(
                status=verdict.get('status'),
                executed=verdict.get('executed'),
                honest_unknown=verdict.get('honest_unknown'),
                negative_sample=verdict.get('negative_sample'),
                evidence_ref=verdict.get('evidence_ref'),
                checks=copy.deepcopy(verdict.get('checks') or {}),
            ),
            evaluation=dict(
                evaluation_ref='role-evaluation:' + digest([
                    row['candidate_id'], 'closure-v1',
                    'trial7-closure-child:%s:%s' % (task_id, role)]),
                soft_evaluation_status=evaluation.get('soft_evaluation_status'),
                quality_mean=(evaluation.get('quality_aggregate') or {}).get('mean'),
                alignment_mean=(evaluation.get('alignment_aggregate') or {}).get('mean'),
                scoring_failure=copy.deepcopy(evaluation.get('scoring_failure')),
            ),
            training_eligible=False,
        ))
    usage_after = usage_snapshot(
        store, run_id, extra_http_attempts=extra_http_attempts)
    record = dict(
        version=SUPPLEMENT_VERSION,
        kind='trial7-feedback-candidate-loop',
        run_id=run_id,
        parent_candidate_id=parent_candidate_id,
        task_id=task_id,
        role=role,
        requested_candidate_count=candidate_count,
        parent_soft_evaluation_ref='role-evaluation:' + digest([
            parent_candidate_id, (parent_eval or {}).get('revision', 'closure-parent'),
            'trial7-closure-parent:%s:%s' % (task_id, role)]),
        feedback_digest=digest(feedback),
        teacher_invocation_id=invocation_id,
        teacher_trace_attempt=version,
        message_digest=digest(message),
        generated_candidates=[row.get('candidate_id') for row in new_candidates],
        child_results=child_results,
        parent_verification=dict(
            status=parent_verification.get('status'),
            executed=parent_verification.get('executed'),
            evidence_ref=parent_verification.get('evidence_ref'),
        ),
        usage_before=usage_before,
        usage_after=usage_after,
        budget=remaining_budget(
            manifest, usage_after, additional_school_calls=additional_school_calls,
            additional_http_attempts=additional_http_attempts),
        training_eligible=False,
    )
    store.append('raw', 'trial7-feedback-candidate-loop:' + digest([
        run_id, parent_candidate_id, invocation_id, digest(child_results)]), record)
    return record

from .legacy_entries import legacy_boundary as _legacy_boundary
BOUNDARY = _legacy_boundary("trial7_supplement")
