"""Connect deterministic saved replay to persistent schedules and watcher snapshots."""
from app.db.models import ExtractionResultRecord, WatcherRecord, BrowserSessionRecord
from app.productivity.watcher import evaluate_watcher_update
from app.workflows.replay import WorkflowReplayService


async def run_saved_workflow(db, *, settings, browser_manager, gateway, workflow_id, user_id,
                             params, batch_item_id=None, schedule_run_id=None, raw_api_key: str = "",
                             watcher_diffs: list | None = None):
    service = WorkflowReplayService(settings=settings, browser_manager=browser_manager, gateway=gateway)
    task = None
    try:
        task = await service.execute_workflow(db, workflow_id=workflow_id, user_id=user_id, params=params,
            allow_self_healing=False, deterministic_only=True,
            batch_item_id=batch_item_id, schedule_run_id=schedule_run_id,
            raw_api_key=raw_api_key)
        if task.status == "completed":
            extraction = db.query(ExtractionResultRecord).filter_by(task_id=task.id, user_id=user_id).order_by(
                ExtractionResultRecord.extracted_at.desc()).first()
            if extraction:
                for watcher in db.query(WatcherRecord).filter_by(user_id=user_id, workflow_id=workflow_id, status="active").all():
                    # Only compare snapshots from the authorised target page (normalize loopback alias).
                    from urllib.parse import urlparse, parse_qs
                    expected, actual = urlparse(watcher.target_url), urlparse(extraction.source_url)
                    def _norm_host(h: str | None) -> str:
                        hl = (h or "").lower()
                        return "localhost" if hl in {"127.0.0.1", "localhost"} else hl
                    is_compiled_api = (task.plan_json or {}).get("planner_source") == "compiled_skill_api"
                    if not is_compiled_api:
                        if (expected.scheme, _norm_host(expected.hostname), expected.port, expected.path) != (actual.scheme, _norm_host(actual.hostname), actual.port, actual.path):
                            continue
                        expected_query, actual_query = parse_qs(expected.query), parse_qs(actual.query)
                        if any(actual_query.get(k) != v for k, v in expected_query.items() if k != 'page'):
                            continue
                    diff = evaluate_watcher_update(db, watcher_id=watcher.id, user_id=user_id,
                        current_rows=extraction.rows_json or [], dedup_window_seconds=settings.notification_dedup_window_seconds)
                    if watcher_diffs is not None:
                        watcher_diffs.append(diff)
        return task
    finally:
        if not task:
            from app.db.models import BulkBatchItemRecord, ScheduleRunRecord, TaskRecord
            context = db.get(BulkBatchItemRecord, batch_item_id) if batch_item_id else db.get(ScheduleRunRecord, schedule_run_id) if schedule_run_id else None
            if context and context.task_id:
                task = db.get(TaskRecord, context.task_id)
        if task and task.browser_session_id:
            await browser_manager.close_session(task.browser_session_id)
            record = db.get(BrowserSessionRecord, task.browser_session_id)
            if record:
                record.status = "closed"
                db.commit()
