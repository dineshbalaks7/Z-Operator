"""Module 3: Zero-AI Workflow Replay with 7-layer Self-Healing & fresh approval enforcement."""

from __future__ import annotations

import time
import asyncio
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.browser.actions import execute_browser_action
from app.browser.healing import recover_element_layered
from app.browser.manager import BrowserSessionManager
from app.browser.policy import (
    enforce_no_auth_bypass,
    validate_action_allowed,
    validate_destination_url,
    validate_upload_blocked,
)
from app.core.events import event_bus
from app.core.config import Settings
from app.core.exceptions import PolicyViolationError, ValidationFailedError
from app.core.security import canonical_hash
from app.db.models import (
    ActionLogRecord,
    BrowserSessionRecord,
    ConversationMessageRecord,
    EvidenceTimelineRecord,
    ExecutionCheckpointRecord,
    ExtractionResultRecord,
    ScreenshotEvidenceRecord,
    TaskRecord,
    WorkflowRecord,
)
from app.dom.extractor import extract_dom_snapshot
from app.extraction.date_filter import (
    apply_relative_date_filter,
    is_extraction_action,
    resolve_task_date_filter,
)
from app.extraction.exporter import export_records_to_excel, process_extracted_table
from app.llm.budget import TaskBudget
from app.llm.gateway import LLMGateway
from app.schemas.plan import ActionStep, ActionType
from app.schemas.workflow import WorkflowActionStep
from app.security.approval import classify_action_risk, create_approval_request
from app.workflows.service import (
    get_owned_workflow,
    promote_locator_proposal,
    validate_and_substitute_params,
)


class WorkflowReplayService:
    def __init__(
        self,
        *,
        settings: Settings,
        browser_manager: BrowserSessionManager,
        gateway: LLMGateway,
    ) -> None:
        self.settings = settings
        self.browser_manager = browser_manager
        self.gateway = gateway

    async def execute_workflow(
        self,
        db: Session,
        *,
        workflow_id: str,
        user_id: str,
        params: dict[str, Any],
        browser_session_id: str | None = None,
        allow_self_healing: bool = True,
        redact_screenshots: bool = False,
        deterministic_only: bool = False,
        batch_item_id: str | None = None,
        schedule_run_id: str | None = None,
        prepare_only: bool = False,
        prepared_task_id: str | None = None,
        raw_api_key: str = "",
    ) -> TaskRecord:
        wf = get_owned_workflow(db, workflow_id, user_id)
        resolved_params, substituted_actions = validate_and_substitute_params(wf, params)
        compiled_meta = (wf.preconditions_json or {}).get("compiled_skill") or {}
        is_compiled_api = (
            isinstance(compiled_meta, dict)
            and compiled_meta.get("compiled")
            and compiled_meta.get("mode") == "zcrm_direct_api"
        )

        # Validate workflow date filter consistency BEFORE launching a browser.
        wf_date_spec = resolve_task_date_filter(
            steps=substituted_actions,
            postconditions=wf.postconditions_json or {},
        )
        # Fail safely on legacy promoted workflows whose source task required a relative
        # date filter that was dropped during an earlier promotion.
        if wf_date_spec is None and wf.source_task_id:
            source_task = db.get(TaskRecord, wf.source_task_id)
            if source_task is None or source_task.user_id != user_id:
                raise ValidationFailedError("Cannot verify whether this legacy workflow lost a date filter: source task unavailable. Re-promote or configure its filter before replay.")
            if source_task is not None and source_task.user_id == user_id:
                src_plan = source_task.plan_json or {}
                src_intent_params = (src_plan.get("intent") or {}).get("parameters") or {}
                lost_date_spec = resolve_task_date_filter(
                    instruction=source_task.instruction,
                    intent_params=src_intent_params if isinstance(src_intent_params, dict) else None,
                    steps=src_plan.get("steps") or [],
                    postconditions=src_plan.get("verification_rules") or {},
                )
                if lost_date_spec is not None:
                    raise ValidationFailedError(
                        f"Workflow '{wf.name}' was promoted from a task requiring relative date filter "
                        f"'{lost_date_spec['raw']}', which is missing from the saved workflow definition. "
                        "Re-promote the task or add date_filter to the extraction step instead of returning unfiltered results."
                    )
        if wf_date_spec is not None and not is_compiled_api and not any(is_extraction_action(s.get("action_type")) for s in substituted_actions):
            raise ValidationFailedError(
                f"Workflow '{wf.name}' requires date filter '{wf_date_spec['raw']}' "
                "but has no table extraction step to enforce it."
            )

        authorization_ref = self._validate_productivity_authorization(
            db, wf, user_id, params, batch_item_id, schedule_run_id
        )

        allowed_hosts = list(
            dict.fromkeys(
                [h.lower() for h in (wf.allowed_domains_json or [])]
                + self.settings.parsed_allowed_hosts
            )
        )
        # If workflow explicitly lists domains, restrict strictly to the intersection with app allowlist
        if wf.allowed_domains_json:
            app_hosts = set(self.settings.parsed_allowed_hosts)
            effective_hosts = [
                d.lower() for d in wf.allowed_domains_json
                if "*" in app_hosts or d.lower() in app_hosts
            ]
            if not effective_hosts:
                raise PolicyViolationError(
                    "Workflow's target domains are not permitted by system allowlist."
                )
            allowed_hosts = effective_hosts

        if prepared_task_id:
            task = db.get(TaskRecord, prepared_task_id)
            if (not task or task.user_id != user_id or task.status != 'pending' or task.cancel_requested
                    or (task.plan_json or {}).get('workflow_id') != wf.id
                    or (task.plan_json or {}).get('workflow_version') != wf.version
                    or not (task.plan_json or {}).get('prepared_workflow')):
                raise PolicyViolationError('Prepared workflow is no longer runnable. Start a new run.')
            # Fast-path compiled direct REST API skills before starting any Chromium session.
            if is_compiled_api and not prepare_only and raw_api_key:
                from app.workflows.compiler import execute_compiled_api_workflow
                api_task = execute_compiled_api_workflow(
                    db,
                    wf=wf,
                    user_id=user_id,
                    raw_api_key=raw_api_key,
                    settings=self.settings,
                    prepared_task=task,
                    runtime_params=resolved_params,
                )
                if api_task is not None:
                    return api_task
            bs_id = task.browser_session_id
            if not bs_id:
                find_idle = getattr(self.browser_manager, "find_idle_session", None)
                bs_id = find_idle(db, user_id) if callable(find_idle) else None
                if not bs_id:
                    bs = BrowserSessionRecord(
                        user_id=user_id,
                        name=f"wf-{wf.id[:8]}",
                        headless=self.settings.browser_headless,
                        persistent=True,
                    )
                    db.add(bs)
                    db.flush()
                    bs_id = bs.id
                task.browser_session_id = bs_id
            task.status = 'running'
            task.started_at = datetime.now(timezone.utc)
            db.commit()
        else:
            if is_compiled_api and not prepare_only and raw_api_key:
                from app.workflows.compiler import execute_compiled_api_workflow
                api_task = execute_compiled_api_workflow(
                    db,
                    wf=wf,
                    user_id=user_id,
                    raw_api_key=raw_api_key,
                    settings=self.settings,
                    runtime_params=resolved_params,
                )
                if api_task is not None:
                    if batch_item_id:
                        from app.db.models import BulkBatchItemRecord
                        db.get(BulkBatchItemRecord, batch_item_id).task_id = api_task.id
                        db.commit()
                    if schedule_run_id:
                        from app.db.models import ScheduleRunRecord
                        db.get(ScheduleRunRecord, schedule_run_id).task_id = api_task.id
                        db.commit()
                    return api_task
            bs_id = None if (is_compiled_api and prepare_only) else (browser_session_id or self.browser_manager.find_idle_session(db, user_id))
            if not bs_id and not (is_compiled_api and prepare_only):
                bs = BrowserSessionRecord(
                    user_id=user_id,
                    name=f"wf-{wf.id[:8]}",
                    headless=self.settings.browser_headless,
                    persistent=True,
                )
                db.add(bs)
                db.commit()
                db.refresh(bs)
                bs_id = bs.id
    
            task = TaskRecord(
                user_id=user_id,
                browser_session_id=bs_id,
                instruction=f"Execute workflow: {wf.name}",
                status="pending" if prepare_only else "running",
                plan_json={
                    "workflow_id": wf.id,
                    "workflow_version": wf.version,
                    "params": resolved_params,
                    "steps": substituted_actions,
                    "planner_source": "compiled_skill_api" if is_compiled_api else "workflow_replay",
                    "compiled_skill_name": wf.name if compiled_meta.get("compiled") else None,
                    "productivity_scope": authorization_ref,
                    "deterministic_only": deterministic_only,
                    "prepared_workflow": prepare_only,
                    "allow_self_healing": allow_self_healing,
                    "redact_screenshots": redact_screenshots,
                },
                max_llm_calls=self.settings.max_llm_calls_per_task,
                max_total_tokens=self.settings.max_total_tokens_per_task,
                started_at=None if prepare_only else datetime.now(timezone.utc),
            )
            db.add(task)
            db.commit()
            db.refresh(task)
        if prepare_only:
            return task
        if batch_item_id:
            from app.db.models import BulkBatchItemRecord
            db.get(BulkBatchItemRecord, batch_item_id).task_id = task.id
            db.commit()
        if schedule_run_id:
            from app.db.models import ScheduleRunRecord
            db.get(ScheduleRunRecord, schedule_run_id).task_id = task.id
            db.commit()

        budget = TaskBudget(
            max_calls=task.max_llm_calls,
            max_total_tokens=task.max_total_tokens,
        )
        start_t = time.perf_counter()
        pending_proposals: list[str] = []
        latest_extraction_id: str | None = None
        excel_path: str | None = None
        side_effect_started = False
        date_filter_verified = False

        try:
            session = await self.browser_manager.create_or_get_session(
                session_id=bs_id,
                user_id=user_id,
                headless=self.settings.browser_headless,
                persistent=True,
            )

            for raw_step in substituted_actions:
                if authorization_ref:
                    db.refresh(wf)
                    self._validate_productivity_authorization(db, wf, user_id, params, batch_item_id, schedule_run_id)
                wf_step = WorkflowActionStep.model_validate(raw_step)
                event_bus.publish(task.id, 'task_progress', {'node': 'execute', 'status': 'running', 'step_index': wf_step.step_index, 'total_steps': len(substituted_actions), 'description': wf_step.description, 'action_type': wf_step.action_type.value})
                validate_action_allowed(wf_step.action_type.value)
                validate_upload_blocked(
                    wf_step.action_type.value, wf_step.target, wf_step.parameters
                )

                # Enforce current risk policy — NEVER reuse approvals from previous runs!
                step_for_exec = ActionStep(
                    step_index=wf_step.step_index,
                    action_type=wf_step.action_type,
                    description=wf_step.description,
                    target=wf_step.target,
                    value=wf_step.value,
                    parameters=wf_step.parameters,
                    risk_level=wf_step.risk_level,
                    requires_approval=wf_step.requires_approval,
                )
                risk_level, needs_approval, reason = classify_action_risk(step_for_exec)
                # Read-only UI filter/option selection clicks should never block scheduled or watcher workflows.
                from app.productivity.safety import is_readonly_filter_click
                _is_readonly_filter_click = is_readonly_filter_click(wf_step.model_dump(mode="json"))
                if _is_readonly_filter_click:
                    needs_approval = False
                if (needs_approval or wf_step.requires_approval or wf_step.has_side_effect) and not _is_readonly_filter_click:
                    req = create_approval_request(
                        db,
                        task_id=task.id,
                        user_id=user_id,
                        step=step_for_exec,
                        risk_level=risk_level,
                        reason=f"Fresh approval required for workflow replay: {reason}",
                        ttl_seconds=self.settings.approval_ttl_seconds,
                        suppress_notification=bool(authorization_ref),
                    )
                    if authorization_ref:
                        req.status = "approved"
                        req.decided_by = user_id
                        req.decision_note = f"Covered by explicit scoped authorisation: {authorization_ref}"
                        req.decided_at = datetime.now(timezone.utc)
                        db.commit()
                    else:
                        task.status = "awaiting_approval"
                    task.checkpoint_json = {
                        "workflow_id": wf.id,
                        "current_step_idx": wf_step.step_index,
                        "approval_id": req.id,
                    }
                    db.commit()
                    db.add(
                        EvidenceTimelineRecord(
                            task_id=task.id,
                            user_id=user_id,
                            step_index=wf_step.step_index,
                            event_type="scoped_approval_applied" if authorization_ref else "approval_required",
                            source_url=session.page.url,
                            action_performed=f"Paused for approval: {wf_step.action_type.value}",
                            approval_id=req.id,
                            details_json={"action_hash": req.action_hash, "reason": reason},
                        )
                    )
                    db.commit()
                    if not authorization_ref:
                        return task

                # Self-healing element resolution when action targets a DOM element
                recovery_attempt_id: str | None = None
                if wf_step.target and wf_step.action_type not in {
                    ActionType.NAVIGATE,
                    ActionType.SCREENSHOT,
                    ActionType.EXPORT_EXCEL,
                    ActionType.WAIT,
                    ActionType.SCROLL,
                    ActionType.SWITCH_TAB,
                    ActionType.CLOSE_TAB,
                }:
                    snapshot = await extract_dom_snapshot(session.page)
                    session.refresh_element_map(snapshot)
                    enforce_no_auth_bypass(snapshot)

                    if allow_self_healing:
                        rec = await recover_element_layered(
                            db,
                            user_id=user_id,
                            step=wf_step,
                            snapshot=snapshot,
                            workflow_id=wf.id,
                            task_id=task.id,
                            gateway=self.gateway,
                            budget=budget,
                            allow_llm=not deterministic_only,
                        )
                        recovery_attempt_id = rec.attempt_record_id
                        if rec.outcome == "ambiguous":
                            task.status = "awaiting_manual_intervention"
                            task.error_message = rec.reason
                            db.commit()
                            return task
                        if rec.outcome == "failed" or not rec.resolved_selector:
                            raise PolicyViolationError(f"Element recovery failed: {rec.reason}")
                        if rec.proposal_id:
                            pending_proposals.append(rec.proposal_id)
                        step_for_exec.target = rec.resolved_selector

                if wf_step.action_type == ActionType.NAVIGATE:
                    validate_destination_url(str(step_for_exec.target or ""), allowed_hosts)

                step_t0 = time.perf_counter()
                is_modification = needs_approval or wf_step.has_side_effect or wf_step.action_type == ActionType.CLICK
                in_flight = None
                if is_modification:
                    side_effect_started = True
                    in_flight = ExecutionCheckpointRecord(
                        task_id=task.id, user_id=user_id, step_index=wf_step.step_index,
                        node="workflow_replay", page_url=session.page.url,
                        side_effect_status="uncertain", verified=False,
                        idempotency_key=canonical_hash({"task": task.id, "step": wf_step.step_index}),
                        state_json={"authorization_ref": authorization_ref},
                    )
                    db.add(in_flight)
                    db.commit()
                if step_for_exec.action_type == ActionType.EXPORT_EXCEL:
                    ext = db.query(ExtractionResultRecord).filter(
                        ExtractionResultRecord.id == latest_extraction_id
                    ).first() if latest_extraction_id else None
                    if not ext:
                        raise ValueError("No extraction result available for Excel export.")
                    out_path = self.settings.storage_path / task.id / f"wf_report_{ext.id[:8]}.xlsx"
                    export_records_to_excel(
                        output_path=out_path,
                        columns=ext.columns_json,
                        rows=ext.rows_json,
                        source_url=ext.source_url,
                        extracted_at=ext.extracted_at,
                        metadata={"Workflow ID": wf.id, "Workflow Version": wf.version},
                    )
                    ext.excel_file_path = str(out_path)
                    excel_path = str(out_path)
                    result_data = {"excel_file_path": excel_path}
                    db.commit()
                else:
                    result_data = await execute_browser_action(
                        session,
                        step_for_exec,
                        allowed_hosts=allowed_hosts,
                        artifacts_dir=self.settings.storage_path,
                        task_id=task.id,
                        redact_screenshots=redact_screenshots,
                    )

                ext_ref_id: str | None = None
                if in_flight:
                    in_flight.side_effect_status = "completed"
                    in_flight.verified = True
                    db.commit()
                if step_for_exec.action_type in {ActionType.EXTRACT_TABLE, ActionType.PAGINATE_AND_EXTRACT}:
                    processed = process_extracted_table(
                        headers=result_data.get("headers", []),
                        rows=result_data.get("rows", []),
                        expected_row_count=result_data.get("expected_row_count"),
                        deduplicate=bool((step_for_exec.parameters or {}).get("deduplicate", True)),
                    )
                    ext_metadata: dict[str, Any] = {
                        "pages_visited": result_data.get("pages_visited", 1),
                        "filter_status": (step_for_exec.parameters or {}).get("filter_status"),
                    }
                    step_date_spec = resolve_task_date_filter(
                        steps=[{"step_index": step_for_exec.step_index, "parameters": step_for_exec.parameters or {}}],
                        postconditions=wf.postconditions_json or {},
                    )
                    if step_date_spec is not None:
                        filtered_rows, df_meta = apply_relative_date_filter(
                            columns=processed["columns"],
                            rows=processed["rows"],
                            date_filter=step_date_spec,
                            column_hint=(step_for_exec.parameters or {}).get("date_column"),
                            pagination_complete=result_data.get("pagination_complete"),
                        )
                        processed["rows"] = filtered_rows
                        processed["deduped_row_count"] = len(filtered_rows)
                        if processed["count_verified"]:
                            processed["expected_row_count"] = len(filtered_rows)
                        ext_metadata["date_filter"] = df_meta
                        date_filter_verified = bool(df_meta.get("date_filter_verified"))
                    ext_rec = ExtractionResultRecord(
                        task_id=task.id,
                        user_id=user_id,
                        source_url=result_data.get("source_url", ""),
                        columns_json=processed["columns"],
                        rows_json=processed["rows"],
                        raw_row_count=processed["raw_row_count"],
                        deduped_row_count=processed["deduped_row_count"],
                        expected_row_count=processed["expected_row_count"],
                        count_verified=processed["count_verified"],
                        duplicates_removed=processed["duplicates_removed"],
                        metadata_json=ext_metadata,
                    )
                    db.add(ext_rec)
                    db.commit()
                    db.refresh(ext_rec)
                    latest_extraction_id = ext_rec.id
                    ext_ref_id = ext_rec.id

                after_ss_id: str | None = None
                if step_for_exec.action_type == ActionType.SCREENSHOT:
                    ss = ScreenshotEvidenceRecord(
                        task_id=task.id,
                        user_id=user_id,
                        label=result_data["label"],
                        source_url=result_data.get("source_url"),
                        file_path=result_data["screenshot_path"],
                        redacted=bool(result_data.get("redacted", False)),
                    )
                    db.add(ss)
                    db.commit()
                    db.refresh(ss)
                    after_ss_id = ss.id

                db.add(
                    ActionLogRecord(
                        task_id=task.id,
                        step_index=wf_step.step_index,
                        action_type=step_for_exec.action_type.value,
                        target=step_for_exec.target,
                        risk_level=risk_level.value,
                        status="success",
                        duration_ms=(time.perf_counter() - step_t0) * 1000.0,
                        result_json={"resolved_target": step_for_exec.target},
                    )
                )
                db.add(
                    ExecutionCheckpointRecord(
                        task_id=task.id,
                        user_id=user_id,
                        step_index=wf_step.step_index,
                        node="workflow_replay",
                        page_url=session.page.url,
                        dom_hash=session.last_snapshot.snapshot_hash if session.last_snapshot else None,
                        side_effect_status="completed" if wf_step.has_side_effect else "none",
                        idempotency_key=canonical_hash(
                            {"wf_id": wf.id, "task_id": task.id, "step": wf_step.step_index}
                        ),
                        state_json={"next_step": wf_step.step_index + 1, "extraction_id": latest_extraction_id},
                        verified=True,
                    )
                )
                db.add(
                    EvidenceTimelineRecord(
                        task_id=task.id,
                        user_id=user_id,
                        step_index=wf_step.step_index,
                        event_type="action_executed",
                        source_url=session.page.url,
                        action_performed=f"{step_for_exec.action_type.value}: {step_for_exec.description or step_for_exec.target}",
                        after_screenshot_id=after_ss_id,
                        extraction_ref_id=ext_ref_id,
                        recovery_attempt_id=recovery_attempt_id,
                        details_json={"target": step_for_exec.target},
                    )
                )
                db.commit()

            # Verify postconditions
            checks: dict[str, bool] = {}
            post = wf.postconditions_json or {}
            if post.get("require_extraction"):
                checks["extraction_present"] = latest_extraction_id is not None
                extraction = db.get(ExtractionResultRecord, latest_extraction_id) if latest_extraction_id else None
                checks['extraction_count_verified'] = bool(extraction and extraction.count_verified)
            if wf_date_spec is not None:
                checks["date_filter_applied"] = date_filter_verified
            if post.get("require_excel"):
                checks["excel_generated"] = excel_path is not None
            if post.get("require_url_contains"):
                checks["url_matches"] = (
                    str(post["require_url_contains"]).lower() in session.page.url.lower()
                )
            if authorization_ref and side_effect_started and not checks:
                checks['modification_confirmation'] = any(
                    s['action_type'] == ActionType.VERIFY_TEXT.value for s in substituted_actions)
            verified = all(checks.values()) if checks else True

            duration_ms = (time.perf_counter() - start_t) * 1000.0
            task.status = "completed" if verified else "unconfirmed" if side_effect_started else "failed"
            task.verification_json = {
                "verified": verified,
                "checks": checks,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }
            task.completed_at = datetime.now(timezone.utc)
            if not verified:
                task.error_message = f"Postcondition verification failed: {checks}"

            # Update workflow stats
            wf.total_runs += 1
            wf.last_run_at = datetime.now(timezone.utc)
            wf.avg_duration_ms = (
                ((wf.avg_duration_ms * (wf.total_runs - 1)) + duration_ms) / wf.total_runs
            )
            if verified:
                wf.successful_runs += 1
                if task.llm_calls_used == 0:
                    wf.zero_llm_runs += 1
                # Promote self-healed locator proposals ONLY after verified success!
                for prop_id in pending_proposals:
                    promote_locator_proposal(db, proposal_id=prop_id, user_id=user_id)
            else:
                wf.failed_runs += 1

            # Attach Cost-to-Zero live Savings Badge telemetry to every workflow replay run.
            from app.workflows.compiler import attach_workflow_replay_savings
            attach_workflow_replay_savings(db, wf=wf, task=task, duration_ms=duration_ms)
            # Sync any attached Z-Ask assistant message bubble.
            from app.core.task_summary import task_summary_text
            assistant = (
                db.query(ConversationMessageRecord)
                .filter_by(task_id=task.id, user_id=user_id, role="assistant")
                .first()
            )
            if assistant is not None:
                assistant.content = task_summary_text(task)

            db.commit()
            db.refresh(task)
            return task

        except asyncio.CancelledError:
            task.status = "unconfirmed" if side_effect_started else "failed"
            task.error_message = "Execution interrupted; review checkpoints before resuming."
            task.completed_at = datetime.now(timezone.utc)
            db.commit()
            raise
        except Exception as exc:
            wf.total_runs += 1
            wf.failed_runs += 1
            wf.last_run_at = datetime.now(timezone.utc)
            task.status = "unconfirmed" if side_effect_started else "failed"
            task.error_message = str(exc)
            task.completed_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(task)
            return task

        finally:
            event = {'completed': 'task_completed', 'failed': 'task_failed', 'cancelled': 'task_cancelled', 'awaiting_approval': 'approval_required'}.get(task.status, 'task_paused')
            event_bus.publish(task.id, event, {'status': task.status, 'error': task.error_message})

    @staticmethod
    def _validate_productivity_authorization(db, wf, user_id, params, batch_item_id, schedule_run_id):
        from app.db.models import BulkBatchItemRecord, BulkBatchRecord, ScheduleRecord, ScheduleRunRecord
        from app.productivity.bulk import validate_batch_scope
        from app.productivity.scheduler import validate_schedule_scope
        if batch_item_id:
            item = db.get(BulkBatchItemRecord, batch_item_id)
            batch = db.get(BulkBatchRecord, item.batch_id) if item else None
            if (not batch or batch.user_id != user_id or batch.workflow_id != wf.id
                    or batch.approval_status != "approved" or batch.status not in {"running", "paused", "cancelled"}
                    or item.status != "running" or canonical_hash(item.params_json) != canonical_hash(params)):
                raise PolicyViolationError("Workflow execution is outside the approved batch scope.")
            validate_batch_scope(db, batch, wf)
            return f"batch:{batch.id}:{batch.scope_hash}"
        if schedule_run_id:
            run = db.get(ScheduleRunRecord, schedule_run_id)
            schedule = db.get(ScheduleRecord, run.schedule_id) if run else None
            if (not schedule or schedule.user_id != user_id or schedule.workflow_id != wf.id
                    or run.status != "running" or canonical_hash(schedule.params_json) != canonical_hash(params)):
                raise PolicyViolationError("Workflow execution is outside the schedule scope.")
            validate_schedule_scope(db, schedule)
            return f"schedule:{schedule.id}:{schedule.recurring_auth_scope_hash}"
        return None
