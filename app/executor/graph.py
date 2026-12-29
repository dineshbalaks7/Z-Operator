"""LangGraph StateGraph: understand -> cache -> plan -> observe -> execute -> verify -> complete/recover."""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timezone
from typing import Any

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.browser.actions import execute_browser_action
from app.browser.manager import BrowserSessionManager
from app.browser.policy import enforce_no_auth_bypass
from app.core.config import Settings
from app.core.events import event_bus
from app.core.exceptions import (
    BudgetExhaustedError,
    BrowserStartupError,
    ManualInterventionRequiredError,
    PolicyViolationError,
    RateLimitError,
    TaskCancelledError,
    TaskTimeoutError,
    ValidationFailedError,
)
from app.core.logging import get_logger
from app.core.security import canonical_hash, redact_obj
from app.db.models import (
    ActionLogRecord,
    BrowserSessionRecord,
    ExtractionResultRecord,
    ExecutionCheckpointRecord,
    ScreenshotEvidenceRecord,
    TaskRecord,
)
from app.dom.extractor import extract_dom_snapshot
from app.executor.state import ExecutorState
from app.extraction.column_filter import apply_column_filters
from app.extraction.date_filter import (
    apply_relative_date_filter,
    resolve_task_date_filter,
)
from app.extraction.exporter import export_records_to_excel, process_extracted_table
from app.extraction.proof_receipt import build_proof_receipt
from app.extraction.ranking import rank_amount_rows
from app.planner.outcomes import amount_ranking_request, needs_extraction, ranking_direction
from app.llm.budget import TaskBudget
from app.llm.cache import build_cache_key
from app.llm.gateway import LLMGateway, build_schema_prompt
from app.planner.engine import PLANNER_SYSTEM_PROMPT, IntentPlannerEngine
from app.planner.router import route_deterministically
from app.schemas.plan import ActionStep, ActionType, RiskLevel, TaskPlan
from app.security.approval import (
    classify_action_risk,
    create_approval_request,
    verify_approved_action,
)

logger = get_logger("app.executor.graph")


class TaskExecutorService:
    """Orchestrates task execution via a compiled LangGraph StateGraph."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: Any,
        gateway: LLMGateway,
        browser_manager: BrowserSessionManager,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.gateway = gateway
        self.planner = IntentPlannerEngine(settings, gateway)
        self.browser_manager = browser_manager
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(ExecutorState)

        builder.add_node("understand_task", self._node_understand_task)
        builder.add_node("check_cache", self._node_check_cache)
        builder.add_node("plan", self._node_plan)
        builder.add_node("observe", self._node_observe)
        builder.add_node("execute", self._node_execute)
        builder.add_node("verify", self._node_verify)
        builder.add_node("recover", self._node_recover)
        builder.add_node("finalize", self._node_finalize)

        builder.add_edge(START, "understand_task")
        builder.add_conditional_edges(
            "understand_task",
            lambda s: s.get("next_route", "check_cache"),
            {
                "check_cache": "check_cache",
                "plan": "plan",
                "observe": "observe",
                "finalize": "finalize",
            },
        )
        builder.add_conditional_edges(
            "check_cache",
            lambda s: s.get("next_route", "plan"),
            {
                "plan": "plan",
                "observe": "observe",
                "finalize": "finalize",
            },
        )
        builder.add_conditional_edges(
            "plan",
            lambda s: s.get("next_route", "observe"),
            {
                "observe": "observe",
                "finalize": "finalize",
            },
        )
        builder.add_conditional_edges(
            "observe",
            lambda s: s.get("next_route", "execute"),
            {
                "execute": "execute",
                "verify": "verify",
                "finalize": "finalize",
            },
        )
        builder.add_conditional_edges(
            "execute",
            lambda s: s.get("next_route", "observe"),
            {
                "observe": "observe",
                "verify": "verify",
                "recover": "recover",
                "finalize": "finalize",
            },
        )
        builder.add_conditional_edges(
            "recover",
            lambda s: s.get("next_route", "observe"),
            {
                "observe": "observe",
                "finalize": "finalize",
            },
        )
        builder.add_conditional_edges(
            "verify",
            lambda s: s.get("next_route", "finalize"),
            {
                "finalize": "finalize",
                "recover": "recover",
            },
        )
        builder.add_edge("finalize", END)

        return builder.compile()

    def _check_guards(self, db: Session, state: ExecutorState) -> None:
        task = db.query(TaskRecord).filter(TaskRecord.id == state["task_id"]).first()
        if task and task.cancel_requested:
            raise TaskCancelledError("Task was cancelled by user.")
        if time.monotonic() > state.get("deadline_monotonic", float("inf")):
            raise TaskTimeoutError(
                f"Task exceeded maximum execution timeout ({self.settings.task_timeout_seconds}s)."
            )

    def _persist_checkpoint(
        self,
        db: Session,
        task_id: str,
        node: str,
        state: ExecutorState,
        status: str | None = None,
    ) -> None:
        task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
        if not task:
            return
        task.current_node = node
        if status is not None:
            task.status = status
        if state.get("intent_dict") is not None:
            task.intent_json = state["intent_dict"]
        if state.get("plan_dict") is not None:
            task.plan_json = state["plan_dict"]
        if state.get("verification_dict") is not None:
            task.verification_json = state["verification_dict"]
        if state.get("clarification_question") is not None:
            task.clarification_question = state["clarification_question"]
        if state.get("last_error") is not None:
            task.error_message = state["last_error"]
        task.checkpoint_json = {
            "node": node,
            "current_step_idx": state.get("current_step_idx", 0),
            "recovery_attempts": state.get("recovery_attempts", 0),
            "latest_extraction_id": state.get("latest_extraction_id"),
            "excel_file_path": state.get("excel_file_path"),
            "approval_id": state.get("approval_id"),
        }
        db.commit()
        event_bus.publish(
            task_id,
            "task_progress",
            {
                "node": node,
                "status": task.status,
                "step_index": state.get("current_step_idx", 0),
                "total_steps": len(state.get("steps") or []),
                "description": ((state.get("steps") or [])[state.get("current_step_idx", 0)].get("description") if state.get("current_step_idx", 0) < len(state.get("steps") or []) else None),
                "action_type": ((state.get("steps") or [])[state.get("current_step_idx", 0)].get("action_type") if state.get("current_step_idx", 0) < len(state.get("steps") or []) else None),
            },
        )

    def _build_budget(self, db: Session, task_id: str) -> TaskBudget:
        task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
        if not task:
            return TaskBudget(
                max_calls=self.settings.max_llm_calls_per_task,
                max_total_tokens=self.settings.max_total_tokens_per_task,
            )
        return TaskBudget(
            max_calls=task.max_llm_calls,
            max_total_tokens=task.max_total_tokens,
            calls_used=task.llm_calls_used or 0,
            tokens_used=task.llm_tokens_used or 0,
            cache_hits=task.cache_hits or 0,
        )

    async def _node_understand_task(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            self._check_guards(db, state)
            # If resuming an already-planned task (e.g., after approval or direct verification), skip planning.
            if state.get("plan_dict") is not None:
                updates: dict[str, Any] = {"next_route": "observe", "status": "running"}
                self._persist_checkpoint(db, state["task_id"], "understand_task", {**state, **updates}, status="running")
                return updates

            # New chat requests must reach the LLM, including when keyword rules
            # or an old cached plan would otherwise match. Resumes stay above.
            if self.settings.use_llm_for_chat:
                updates = {"next_route": "plan", "status": "planning"}
                self._persist_checkpoint(db, state["task_id"], "understand_task", {**state, **updates}, status="planning")
                return updates

            # Deterministic routing first (0 LLM calls).
            det_plan = route_deterministically(
                state["instruction"],
                target_url=state.get("target_url"),
                settings=self.settings,
            )
            if det_plan is not None and (not state.get("fresh_plan") or det_plan.intent.intent == "clarification_needed"):
                plan_dict = det_plan.model_dump(mode="json")
                if det_plan.intent.intent == 'clarification_needed':
                    updates = {'plan_dict': plan_dict, 'intent_dict': plan_dict['intent'], 'steps': [],
                        'status': 'needs_clarification', 'clarification_question': det_plan.intent.clarification_question,
                        'next_route': 'finalize'}
                    self._persist_checkpoint(db, state['task_id'], 'understand_task', {**state, **updates}, status='needs_clarification')
                    return updates
                updates = {
                    "plan_dict": plan_dict,
                    "intent_dict": plan_dict["intent"],
                    "steps": plan_dict["steps"],
                    "current_step_idx": 0,
                    "status": "running",
                    "next_route": "observe",
                }
                self._persist_checkpoint(db, state["task_id"], "understand_task", {**state, **updates}, status="running")
                return updates

            # The planner gateway owns context-aware caching. Do not reuse the
            # obsolete executor cache, which lacks the page DOM and local date.
            updates = {"next_route": "plan", "status": "planning"}
            self._persist_checkpoint(db, state["task_id"], "understand_task", {**state, **updates}, status="planning")
            return updates

    async def _node_check_cache(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            self._check_guards(db, state)
            parts = [f"User Instruction: {state['instruction'].strip()}"]
            if state.get("target_url"):
                parts.append(f"Target URL: {state['target_url']}")
            cache_key = build_cache_key(
                user_id=state["user_id"],
                operation="intent_and_plan",
                model=self.gateway.model,
                system_prompt=build_schema_prompt(PLANNER_SYSTEM_PROMPT, TaskPlan),
                user_prompt="\n".join(parts),
                namespace="planner_v1",
            )
            cached = self.gateway.cache.get(db, user_id=state["user_id"], cache_key=cache_key)
            if cached is not None:
                plan = TaskPlan.model_validate(cached)
                from app.core.destinations import ensure_no_demo_fallback
                ensure_no_demo_fallback(plan, state.get("target_url"))
                plan.planner_source = "cache"
                task = db.query(TaskRecord).filter(TaskRecord.id == state["task_id"]).first()
                if task:
                    task.cache_hits = (task.cache_hits or 0) + 1
                    db.commit()
                if plan.intent.intent == "clarification_needed":
                    updates: dict[str, Any] = {
                        "cache_checked": True,
                        "plan_dict": plan.model_dump(mode="json"),
                        "intent_dict": plan.intent.model_dump(mode="json"),
                        "clarification_question": plan.intent.clarification_question,
                        "status": "needs_clarification",
                        "next_route": "finalize",
                    }
                else:
                    plan_dict = plan.model_dump(mode="json")
                    updates = {
                        "cache_checked": True,
                        "plan_dict": plan_dict,
                        "intent_dict": plan_dict["intent"],
                        "steps": plan_dict["steps"],
                        "current_step_idx": 0,
                        "status": "running",
                        "next_route": "observe",
                    }
                self._persist_checkpoint(db, state["task_id"], "check_cache", {**state, **updates}, status=updates["status"])
                return updates

            updates = {"cache_checked": True, "next_route": "plan"}
            self._persist_checkpoint(db, state["task_id"], "check_cache", {**state, **updates})
            return updates

    async def _node_plan(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            self._check_guards(db, state)
            budget = self._build_budget(db, state["task_id"])
            try:
                planning_dom = None
                # Known commands have already returned from understand_task.
                # Ground every LLM fallback in the target's actual controls.
                if state.get('target_url'):
                    session = await self.browser_manager.create_or_get_session(session_id=state['browser_session_id'], user_id=state['user_id'], headless=state.get('headless'), persistent=True)
                    await execute_browser_action(session, ActionStep(step_index=0, action_type=ActionType.NAVIGATE, target=state['target_url']), allowed_hosts=self.settings.parsed_allowed_hosts, artifacts_dir=self.settings.storage_path, task_id=state['task_id'])
                    planning_dom = session.last_snapshot or await extract_dom_snapshot(session.page)
                    session.refresh_element_map(planning_dom)
                    enforce_no_auth_bypass(planning_dom)
                plan = await self.planner.build_initial_plan(
                    db,
                    user_id=state["user_id"],
                    task_id=state["task_id"],
                    instruction=state["instruction"],
                    target_url=state.get("target_url"),
                    budget=budget,
                    fresh_plan=bool(state.get("fresh_plan")),
                    dom_snapshot=planning_dom,
                )
            except ManualInterventionRequiredError as exc:
                updates = {
                    "status": "awaiting_manual_intervention",
                    "last_error": exc.message,
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "plan", {**state, **updates}, status="awaiting_manual_intervention")
                return updates
            except BudgetExhaustedError as exc:
                updates: dict[str, Any] = {
                    "status": "suspended_budget",
                    "last_error": exc.message,
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "plan", {**state, **updates}, status="suspended_budget")
                return updates
            except RateLimitError as exc:
                updates = {
                    "status": "suspended_rate_limit",
                    "last_error": exc.message,
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "plan", {**state, **updates}, status="suspended_rate_limit")
                return updates
            except Exception as exc:
                updates = {
                    "status": "failed",
                    "last_error": str(exc),
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "plan", {**state, **updates}, status="failed")
                return updates

            if plan.intent.intent == "clarification_needed":
                updates = {
                    "plan_dict": plan.model_dump(mode="json"),
                    "intent_dict": plan.intent.model_dump(mode="json"),
                    "clarification_question": plan.intent.clarification_question
                    or "Additional information is required to complete this request.",
                    "status": "needs_clarification",
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "plan", {**state, **updates}, status="needs_clarification")
                return updates

            plan_dict = plan.model_dump(mode="json")
            updates = {
                "plan_dict": plan_dict,
                "intent_dict": plan_dict["intent"],
                "steps": plan_dict["steps"],
                "current_step_idx": 0,
                "status": "running",
                "next_route": "observe",
            }
            self._persist_checkpoint(db, state["task_id"], "plan", {**state, **updates}, status="running")
            return updates

    async def _node_observe(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            self._check_guards(db, state)
            steps = state.get("steps") or []
            idx = state.get("current_step_idx", 0)
            if idx >= len(steps):
                updates: dict[str, Any] = {"next_route": "verify"}
                self._persist_checkpoint(db, state["task_id"], "observe", {**state, **updates})
                return updates

            if state.get("total_actions_executed", 0) >= self.settings.task_max_steps:
                updates = {
                    "status": "failed",
                    "last_error": f"Exceeded maximum action step limit ({self.settings.task_max_steps}).",
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "observe", {**state, **updates}, status="failed")
                return updates

            try:
                next_action_type = str((steps[idx] or {}).get("action_type", "")).lower()
                skip_dom_extract = next_action_type in {
                    "navigate",
                    "export_excel",
                    "screenshot",
                    "wait",
                    "scroll",
                }
                snapshot_dict = state.get("dom_snapshot_dict")
                if not skip_dom_extract:
                    session = await self.browser_manager.create_or_get_session(
                        session_id=state["browser_session_id"],
                        user_id=state["user_id"],
                        headless=state.get("headless"),
                        persistent=True,
                    )
                    current_url = session.page.url
                    if current_url and current_url.startswith("http"):
                        snapshot = await extract_dom_snapshot(session.page)
                        session.refresh_element_map(snapshot)
                        enforce_no_auth_bypass(snapshot)
                        snapshot_dict = snapshot.model_dump(mode="json")
            except ManualInterventionRequiredError as exc:
                updates = {
                    "status": "awaiting_manual_intervention",
                    "last_error": exc.message,
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "observe", {**state, **updates}, status="awaiting_manual_intervention")
                return updates
            except Exception as exc:
                logger.warning("Observe warning on task %s: %s", state["task_id"], exc)
                snapshot_dict = None

            updates = {"dom_snapshot_dict": snapshot_dict, "next_route": "execute"}
            self._persist_checkpoint(db, state["task_id"], "observe", {**state, **updates})
            return updates

    async def _node_execute(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            self._check_guards(db, state)
            steps = state.get("steps") or []
            idx = state.get("current_step_idx", 0)
            if idx >= len(steps):
                return {"next_route": "verify"}

            # Batch compatible consecutive low-risk non-extraction actions (e.g. SELECT_OPTION -> CLICK is executed in order)
            step = ActionStep.model_validate(steps[idx])

            # Loop detection guard
            fingerprint = canonical_hash(
                {
                    "idx": idx,
                    "action": step.action_type.value,
                    "target": step.target,
                    "value": step.value,
                }
            )
            repeat_count = (
                state.get("loop_repeat_count", 0) + 1
                if fingerprint == state.get("last_action_fingerprint")
                else 1
            )
            if repeat_count > self.settings.task_max_loop_repeats:
                updates: dict[str, Any] = {
                    "status": "failed",
                    "last_error": f"Infinite loop detected repeating step {idx} ({step.action_type.value}).",
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "execute", {**state, **updates}, status="failed")
                return updates

            # Deterministic risk classification & approval enforcement
            risk_level, needs_approval, reason = classify_action_risk(step)
            step.risk_level = risk_level
            step.requires_approval = needs_approval
            if needs_approval:
                approved = verify_approved_action(db, task_id=state["task_id"], step=step)
                if approved is None:
                    req = create_approval_request(
                        db,
                        task_id=state["task_id"],
                        user_id=state["user_id"],
                        step=step,
                        risk_level=risk_level,
                        reason=reason,
                        ttl_seconds=self.settings.approval_ttl_seconds,
                    )
                    event_bus.publish(
                        state["task_id"],
                        "approval_required",
                        {
                            "approval_id": req.id,
                            "step_index": step.step_index,
                            "action_type": step.action_type.value,
                            "risk_level": risk_level.value,
                            "reason": reason,
                            "action_hash": req.action_hash,
                        },
                    )
                    updates = {
                        "status": "awaiting_approval",
                        "approval_id": req.id,
                        "last_action_fingerprint": fingerprint,
                        "loop_repeat_count": repeat_count,
                        "next_route": "finalize",
                    }
                    self._persist_checkpoint(db, state["task_id"], "execute", {**state, **updates}, status="awaiting_approval")
                    return updates

            start_t = time.perf_counter()
            log_record = ActionLogRecord(
                task_id=state["task_id"],
                step_index=step.step_index,
                action_type=step.action_type.value,
                target=step.target,
                parameters_json=redact_obj({"value": step.value, "parameters": step.parameters}),
                risk_level=risk_level.value,
                status="running",
            )
            db.add(log_record)
            db.commit()

            try:
                if step.action_type == ActionType.EXPORT_EXCEL:
                    result_data = self._handle_export_excel(db, state)
                    excel_path = result_data.get("excel_file_path")
                    updates_extra: dict[str, Any] = {"excel_file_path": excel_path}
                else:
                    session = await self.browser_manager.create_or_get_session(
                        session_id=state["browser_session_id"],
                        user_id=state["user_id"],
                        headless=state.get("headless"),
                        persistent=True,
                    )
                    result_data = await execute_browser_action(
                        session,
                        step,
                        allowed_hosts=self.settings.parsed_allowed_hosts,
                        artifacts_dir=self.settings.storage_path,
                        task_id=state["task_id"],
                        redact_screenshots=bool(state.get("redact_screenshots", False)),
                    )
                    # Update browser session record current URL
                    bs_rec = db.query(BrowserSessionRecord).filter(
                        BrowserSessionRecord.id == state["browser_session_id"]
                    ).first()
                    if bs_rec:
                        bs_rec.current_url = session.page.url
                        db.commit()

                    updates_extra = {}
                    if step.action_type in {ActionType.EXTRACT_TABLE, ActionType.PAGINATE_AND_EXTRACT}:
                        ext_rec = self._persist_extraction(db, state, step, result_data)
                        updates_extra["latest_extraction_id"] = ext_rec.id
                        updates_extra["latest_raw_extraction"] = {
                            "raw_row_count": ext_rec.raw_row_count,
                            "deduped_row_count": ext_rec.deduped_row_count,
                            "expected_row_count": ext_rec.expected_row_count,
                            "count_verified": ext_rec.count_verified,
                            "source_url": ext_rec.source_url,
                        }
                    elif step.action_type == ActionType.SCREENSHOT:
                        db.add(
                            ScreenshotEvidenceRecord(
                                task_id=state["task_id"],
                                user_id=state["user_id"],
                                label=result_data["label"],
                                source_url=result_data.get("source_url"),
                                file_path=result_data["screenshot_path"],
                                redacted=bool(result_data.get("redacted", False)),
                            )
                        )
                        db.commit()

                duration_ms = (time.perf_counter() - start_t) * 1000.0
                log_record.status = "success"
                log_record.duration_ms = duration_ms
                log_record.result_json = redact_obj(
                    {k: v for k, v in result_data.items() if k != "rows"}
                    | ({"row_count": len(result_data["rows"])} if "rows" in result_data else {})
                )
                db.commit()

                next_idx = idx + 1
                updates = {
                    **updates_extra,
                    "current_step_idx": next_idx,
                    "total_actions_executed": state.get("total_actions_executed", 0) + 1,
                    "last_action_fingerprint": fingerprint,
                    "loop_repeat_count": 0,
                    "last_error": None,
                    "next_route": "verify" if next_idx >= len(steps) else "observe",
                }
                self._persist_checkpoint(db, state["task_id"], "execute", {**state, **updates})
                return updates

            except ManualInterventionRequiredError as exc:
                log_record.status = "blocked"
                log_record.error_message = exc.message
                log_record.duration_ms = (time.perf_counter() - start_t) * 1000.0
                db.commit()
                updates = {
                    "status": "awaiting_manual_intervention",
                    "last_error": exc.message,
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "execute", {**state, **updates}, status="awaiting_manual_intervention")
                return updates

            except PolicyViolationError as exc:
                log_record.status = "blocked"
                log_record.error_message = exc.message
                log_record.duration_ms = (time.perf_counter() - start_t) * 1000.0
                db.commit()
                updates = {
                    "status": "failed",
                    "last_error": f"Security policy blocked action: {exc.message}",
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "execute", {**state, **updates}, status="failed")
                return updates

            except BrowserStartupError as exc:
                log_record.status = 'failed'
                log_record.error_message = exc.message
                log_record.duration_ms = (time.perf_counter() - start_t) * 1000.0
                db.commit()
                updates = {'status': 'failed', 'last_error': exc.message, 'next_route': 'finalize'}
                self._persist_checkpoint(db, state['task_id'], 'execute', {**state, **updates}, status='failed')
                return updates
            except ValidationFailedError as exc:
                log_record.status = 'failed'
                log_record.error_message = exc.message
                log_record.duration_ms = (time.perf_counter() - start_t) * 1000.0
                db.commit()
                updates = {'status': 'failed', 'last_error': exc.message, 'next_route': 'finalize'}
                self._persist_checkpoint(db, state['task_id'], 'execute', {**state, **updates}, status='failed')
                return updates
            except Exception as exc:
                log_record.status = "failed"
                log_record.error_message = str(exc)
                log_record.duration_ms = (time.perf_counter() - start_t) * 1000.0
                db.commit()
                updates = {
                    "last_error": str(exc),
                    "last_action_fingerprint": fingerprint,
                    "loop_repeat_count": repeat_count,
                    "next_route": "recover",
                }
                self._persist_checkpoint(db, state["task_id"], "execute", {**state, **updates})
                return updates

    def _persist_extraction(
        self,
        db: Session,
        state: ExecutorState,
        step: ActionStep,
        result_data: dict[str, Any],
    ) -> ExtractionResultRecord:
        processed = process_extracted_table(
            headers=result_data.get("headers", []),
            rows=result_data.get("rows", []),
            expected_row_count=result_data.get("expected_row_count"),
            deduplicate=bool(step.parameters.get("deduplicate", True)),
        )
        raw_instr = str(state.get("instruction", "") or "")
        current_turn_instr = raw_instr.split("\n\nConversation context:", 1)[0].strip()
        date_filter_meta: dict[str, Any] = {}
        intent_params = ((state.get("plan_dict") or {}).get("intent") or {}).get("parameters") or {}
        date_spec = resolve_task_date_filter(
            instruction=current_turn_instr,
            intent_params=intent_params if isinstance(intent_params, dict) else None,
            steps=[{"step_index": step.step_index, "parameters": step.parameters or {}}],
        )
        if date_spec is not None:
            filtered_rows, date_filter_meta = apply_relative_date_filter(
                columns=processed["columns"],
                rows=processed["rows"],
                date_filter=date_spec,
                column_hint=(step.parameters or {}).get("date_column"),
                pagination_complete=result_data.get("pagination_complete"),
            )
            processed["rows"] = filtered_rows
            processed["deduped_row_count"] = len(filtered_rows)
            if processed["count_verified"]:
                processed["expected_row_count"] = len(filtered_rows)

        col_filters = (step.parameters or {}).get("column_filters")
        col_filter_meta: dict[str, Any] = {}
        if col_filters:
            filtered_rows, col_filter_meta = apply_column_filters(
                columns=processed["columns"],
                rows=processed["rows"],
                filters=col_filters,
                pagination_complete=result_data.get("pagination_complete"),
            )
            processed["rows"] = filtered_rows
            processed["deduped_row_count"] = len(filtered_rows)
            if processed["count_verified"]:
                processed["expected_row_count"] = len(filtered_rows)

        ranking = {}
        ranking_limit = amount_ranking_request(state.get('instruction', ''))
        intent_sort = str(intent_params.get('sort_by') or '').lower() if isinstance(intent_params, dict) else ''
        step_sort = str((step.parameters or {}).get('sort_by') or '').lower()
        sort_hint = step_sort or intent_sort
        if ranking_limit is None and any(tok in sort_hint for tok in ('amount', 'value', 'revenue', 'total')):
            raw_lim = (step.parameters or {}).get('limit') or (intent_params.get('limit') if isinstance(intent_params, dict) else None)
            try:
                ranking_limit = int(raw_lim or 0)
            except (TypeError, ValueError) as exc:
                raise ValidationFailedError('An amount ranking needs a numeric result limit.') from exc
            if not 0 < ranking_limit <= 1000:
                raise ValidationFailedError('An amount ranking needs a result limit between 1 and 1000.')
        if ranking_limit:
            order_hint = str((step.parameters or {}).get('order') or (intent_params.get('order') if isinstance(intent_params, dict) else '') or '').lower()
            is_desc = False if order_hint == 'asc' else (ranking_direction(state.get('instruction', '')) == 'desc')
            processed['rows'], ranking = rank_amount_rows(processed['columns'], processed['rows'], ranking_limit, reverse=is_desc)
            if result_data.get('pagination_complete') is not True:
                raise ValidationFailedError('Cannot rank all records: complete pagination is required. Use paginate_and_extract and ensure all pages finish.')
            processed['deduped_row_count'] = len(processed['rows'])
        metadata: dict[str, Any] = {
            **ranking,
            "pages_visited": result_data.get("pages_visited", 1),
            "filter_status": step.parameters.get("filter_status"),
        }
        if date_filter_meta:
            metadata["date_filter"] = date_filter_meta
        if col_filter_meta:
            metadata["column_filter"] = col_filter_meta
        metadata["proof_receipt"] = build_proof_receipt(
            source_url=result_data.get("source_url", ""),
            columns=processed["columns"],
            rows=processed["rows"],
            raw_row_count=processed["raw_row_count"],
            deduped_row_count=processed["deduped_row_count"],
            count_verified=processed["count_verified"],
            execution_mode="browser",
            metadata=metadata,
        )
        rec = ExtractionResultRecord(
            task_id=state["task_id"],
            user_id=state["user_id"],
            source_url=result_data.get("source_url", ""),
            columns_json=processed["columns"],
            rows_json=processed["rows"],
            raw_row_count=processed["raw_row_count"],
            deduped_row_count=processed["deduped_row_count"],
            expected_row_count=processed["expected_row_count"],
            count_verified=processed["count_verified"],
            duplicates_removed=processed["duplicates_removed"],
            metadata_json=metadata,
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return rec

    def _handle_export_excel(self, db: Session, state: ExecutorState) -> dict[str, Any]:
        ext_id = state.get("latest_extraction_id")
        ext_rec = (
            db.query(ExtractionResultRecord).filter(ExtractionResultRecord.id == ext_id).first()
            if ext_id
            else db.query(ExtractionResultRecord)
            .filter(ExtractionResultRecord.task_id == state["task_id"])
            .order_by(ExtractionResultRecord.extracted_at.desc())
            .first()
        )
        if not ext_rec:
            raise ValueError("Cannot export Excel: no extraction result exists for this task.")
        out_path = self.settings.storage_path / state["task_id"] / f"report_{ext_rec.id[:8]}.xlsx"
        export_records_to_excel(
            output_path=out_path,
            columns=ext_rec.columns_json,
            rows=ext_rec.rows_json,
            source_url=ext_rec.source_url,
            extracted_at=ext_rec.extracted_at,
            metadata={
                "Task ID": state["task_id"],
                "Raw Row Count": ext_rec.raw_row_count,
                "Unique Row Count": ext_rec.deduped_row_count,
                "Duplicates Removed": ext_rec.duplicates_removed,
                "Expected Row Count": ext_rec.expected_row_count,
                "Count Verified": ext_rec.count_verified,
                **(
                    {"proof_receipt": (ext_rec.metadata_json or {}).get("proof_receipt")}
                    if (ext_rec.metadata_json or {}).get("proof_receipt")
                    else {}
                ),
            },
        )
        ext_rec.excel_file_path = str(out_path)
        db.commit()
        return {"excel_file_path": str(out_path), "record_count": ext_rec.deduped_row_count}

    async def _node_recover(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            self._check_guards(db, state)
            attempts = state.get("recovery_attempts", 0) + 1
            if attempts > self.settings.task_max_recovery_attempts:
                updates: dict[str, Any] = {
                    "recovery_attempts": attempts,
                    "status": "failed",
                    "last_error": f"Exhausted recovery attempts ({self.settings.task_max_recovery_attempts}). "
                    f"Last error: {state.get('last_error')}",
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "recover", {**state, **updates}, status="failed")
                return updates

            # Bounded retry: retry current step directly on first attempt, then try replanning once via LLM.
            if attempts == 1:
                updates = {
                    "recovery_attempts": attempts,
                    "next_route": "observe",
                }
                self._persist_checkpoint(db, state["task_id"], "recover", {**state, **updates})
                return updates

            budget = self._build_budget(db, state["task_id"])
            try:
                from app.schemas.dom import DOMSnapshot

                snap = (
                    DOMSnapshot.model_validate(state["dom_snapshot_dict"])
                    if state.get("dom_snapshot_dict")
                    else None
                )
                new_plan = await self.planner.replan_on_error(
                    db,
                    user_id=state["user_id"],
                    task_id=state["task_id"],
                    instruction=state["instruction"],
                    error_message=str(state.get("last_error") or "unknown error"),
                    dom_snapshot=snap,
                    budget=budget,
                )
                from app.core.destinations import ensure_no_demo_fallback
                ensure_no_demo_fallback(new_plan, state.get("target_url"))
                if new_plan.steps:
                    plan_dict = new_plan.model_dump(mode="json")
                    updates = {
                        "recovery_attempts": attempts,
                        "plan_dict": plan_dict,
                        "steps": plan_dict["steps"],
                        "current_step_idx": 0,
                        "last_error": None,
                        "next_route": "observe",
                    }
                    self._persist_checkpoint(db, state["task_id"], "recover", {**state, **updates})
                    return updates
            except BudgetExhaustedError as exc:
                updates = {
                    "recovery_attempts": attempts,
                    "status": "suspended_budget",
                    "last_error": exc.message,
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "recover", {**state, **updates}, status="suspended_budget")
                return updates
            except RateLimitError as exc:
                updates = {
                    "recovery_attempts": attempts,
                    "status": "suspended_rate_limit",
                    "last_error": exc.message,
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "recover", {**state, **updates}, status="suspended_rate_limit")
                return updates
            except Exception as exc:
                updates = {
                    "recovery_attempts": attempts,
                    "status": "failed",
                    "last_error": f"Recovery replan failed: {exc}",
                    "next_route": "finalize",
                }
                self._persist_checkpoint(db, state["task_id"], "recover", {**state, **updates}, status="failed")
                return updates

            updates = {
                "recovery_attempts": attempts,
                "status": "failed",
                "last_error": state.get("last_error") or "Recovery did not produce actionable steps.",
                "next_route": "finalize",
            }
            self._persist_checkpoint(db, state["task_id"], "recover", {**state, **updates}, status="failed")
            return updates

    async def _node_verify(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            plan_dict = state.get("plan_dict") or {}
            rules = plan_dict.get("verification_rules") or {}
            checks: dict[str, bool] = {}

            intent = (plan_dict.get('intent') or {}).get('intent')
            ranking_limit = amount_ranking_request(state.get('instruction', ''))
            if rules.get("require_extraction") or needs_extraction(state.get('instruction', ''), intent):
                ext_id = state.get("latest_extraction_id")
                ext = (
                    db.query(ExtractionResultRecord).filter(ExtractionResultRecord.id == ext_id,
                        ExtractionResultRecord.task_id == state['task_id'],
                        ExtractionResultRecord.user_id == state['user_id']).first()
                    if ext_id
                    else None
                )
                checks["extraction_present"] = ext is not None
                if ranking_limit or rules.get('require_ranking'):
                    metadata = (ext.metadata_json or {}) if ext else {}
                    checks['ranking_verified'] = bool(metadata.get('ranking_verified'))
                    if ranking_limit:
                        checks['ranking_limit_matches'] = metadata.get('limit') == ranking_limit
                if rules.get("require_count_verified") and ext is not None:
                    checks["record_count_verified"] = bool(ext.count_verified)

            if rules.get("require_excel"):
                checks["excel_generated"] = bool(state.get("excel_file_path"))

            if rules.get("require_url_contains"):
                bs = db.query(BrowserSessionRecord).filter(
                    BrowserSessionRecord.id == state["browser_session_id"]
                ).first()
                checks["url_matches"] = bool(
                    bs and bs.current_url and str(rules["require_url_contains"]).lower() in bs.current_url.lower()
                )

            if not checks:
                checks['actions_executed'] = db.query(ActionLogRecord).filter_by(
                    task_id=state['task_id'], status='success').first() is not None
            all_passed = all(checks.values())
            # Never mark unsuccessful or unverified operations as completed.
            verification = {
                "verified": all_passed,
                "checks": checks,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }
            if all_passed:
                updates: dict[str, Any] = {
                    "verification_dict": verification,
                    "status": "completed",
                    "next_route": "finalize",
                }
            else:
                updates = {
                    "verification_dict": verification,
                    "status": "failed",
                    "last_error": ('The page was opened, but no records were extracted. The request is incomplete.'
                        if checks.get('extraction_present') is False else f"Goal verification failed: {checks}"),
                    "next_route": "finalize",
                }
            self._persist_checkpoint(db, state["task_id"], "verify", {**state, **updates}, status=updates["status"])
            return updates

    async def _node_finalize(self, state: ExecutorState) -> dict[str, Any]:
        with self.session_factory() as db:
            task = db.query(TaskRecord).filter(TaskRecord.id == state["task_id"]).first()
            final_status = state.get("status") or "failed"
            if task:
                task.status = final_status
                task.current_node = "finalize"
                if state.get("verification_dict") is not None:
                    task.verification_json = state["verification_dict"]
                if state.get("last_error") is not None:
                    task.error_message = state["last_error"]
                if final_status in {"completed", "failed", "cancelled"}:
                    task.completed_at = datetime.now(timezone.utc)
                from app.db.models import ConversationMessageRecord
                from app.core.task_summary import task_summary_text
                assistant = db.query(ConversationMessageRecord).filter_by(task_id=task.id, user_id=task.user_id, role='assistant').first()
                if assistant:
                    assistant.content = task_summary_text(task)
                db.commit()
            event_type = (
                "task_completed"
                if final_status == "completed"
                else "task_cancelled"
                if final_status == "cancelled"
                else "task_failed"
                if final_status == "failed"
                else "task_paused"
            )
            event_bus.publish(
                state["task_id"],
                event_type,
                {
                    "status": final_status,
                    "verification": state.get("verification_dict"),
                    "error": state.get("last_error"),
                },
            )
            return {"status": final_status}

    async def run_task(self, task_id: str, *, resume_from_step: int | None = None) -> None:
        with self.session_factory() as db:
            task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
            if not task:
                return
            if (task.status == 'unconfirmed' or (task.plan_json or {}).get('deterministic_only')
                    or db.query(ExecutionCheckpointRecord).filter_by(task_id=task.id, side_effect_status='uncertain').first()):
                raise PolicyViolationError(
                    'Uncertain or productivity replay tasks cannot be restarted through the generic executor. '
                    'Review evidence and use the batch, schedule or watcher controls.')
            if not task.browser_session_id:
                # Reuse an active warm Chromium session for this user to avoid 1.5–3s cold starts!
                warm_session_id = self.browser_manager.find_idle_session(db, task.user_id, exclude_task_id=task.id)
                if warm_session_id:
                    task.browser_session_id = warm_session_id
                else:
                    bs = BrowserSessionRecord(
                        user_id=task.user_id,
                        name=f"task-{task.id[:8]}",
                        headless=self.settings.browser_headless,
                        persistent=True,
                    )
                    db.add(bs)
                    db.commit()
                    db.refresh(bs)
                    task.browser_session_id = bs.id

            task.status = "running"
            task.started_at = task.started_at or datetime.now(timezone.utc)
            db.commit()

            from app.core.destinations import resolve_crm_target
            task.target_url = resolve_crm_target(task.instruction, task.target_url, user_id=task.user_id, settings=self.settings)
            db.commit()
            checkpoint = task.checkpoint_json or {}
            initial_state: ExecutorState = {
                "task_id": task.id,
                "user_id": task.user_id,
                "browser_session_id": task.browser_session_id,
                "instruction": task.instruction,
                "target_url": task.target_url,
                "headless": self.settings.browser_headless,
                "redact_screenshots": bool(checkpoint.get("redact_screenshots", False)),
                "fresh_plan": bool(checkpoint.get("fresh_plan", False)),
                "steps": (task.plan_json or {}).get("steps", []) if task.plan_json else [],
                "plan_dict": task.plan_json,
                "intent_dict": task.intent_json,
                "current_step_idx": (
                    resume_from_step
                    if resume_from_step is not None
                    else int(checkpoint.get("current_step_idx", 0))
                ),
                "recovery_attempts": 0,
                "total_actions_executed": 0,
                "loop_repeat_count": 0,
                "latest_extraction_id": checkpoint.get("latest_extraction_id"),
                "excel_file_path": checkpoint.get("excel_file_path"),
                "deadline_monotonic": time.monotonic() + self.settings.task_timeout_seconds,
            }

        try:
            await self.graph.ainvoke(initial_state)
        except TaskCancelledError as exc:
            await self._node_finalize({**initial_state, "status": "cancelled", "last_error": exc.message})
        except TaskTimeoutError as exc:
            await self._node_finalize({**initial_state, "status": "failed", "last_error": exc.message})
        except Exception as exc:
            logger.exception("Task %s crashed unexpectedly", task_id)
            await self._node_finalize({**initial_state, "status": "failed", "last_error": str(exc)})
        finally:
            self._active_tasks.pop(task_id, None)

    def start_background(self, task_id: str, *, resume_from_step: int | None = None) -> None:
        if task_id in self._active_tasks and not self._active_tasks[task_id].done():
            return
        coro = self.run_task(task_id, resume_from_step=resume_from_step)
        self._active_tasks[task_id] = asyncio.create_task(coro)
