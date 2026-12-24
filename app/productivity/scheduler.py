"""Persistent UTC occurrences with calendar triggers and atomic worker claims."""
from __future__ import annotations
import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.exc import IntegrityError
from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError, ValidationFailedError
from app.core.security import canonical_hash
from app.db.models import ScheduleRecord, ScheduleRunRecord
from app.productivity.safety import needs_authorization, validated_params, workflow_digest, utc
from app.workflows.service import get_owned_workflow


def compute_next_run_at(*, schedule_type, tz_name="UTC", run_at=None, interval_minutes=None,
                        hour=9, minute=0, day_of_week=None, day_of_month=None, now_utc=None):
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationFailedError("Invalid schedule timezone.") from exc
    now = utc(now_utc or datetime.now(timezone.utc))
    kind = schedule_type.strip().lower()
    if kind == "once":
        if run_at is None:
            raise ValidationFailedError("One-time schedule requires run_at.")
        local = run_at if run_at.tzinfo else run_at.replace(tzinfo=tz)
        target = local.astimezone(timezone.utc)
        if target.astimezone(tz).replace(tzinfo=None) != local.astimezone(tz).replace(tzinfo=None):
            raise ValidationFailedError("run_at is a nonexistent local time.")
        return target
    if kind == "interval":
        if interval_minutes is None or interval_minutes < 1:
            raise ValidationFailedError("Interval requires positive interval_minutes.")
        return now + timedelta(minutes=interval_minutes)
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValidationFailedError("Invalid schedule hour or minute.")
    kwargs = dict(hour=hour, minute=minute, timezone=tz)
    if kind == "weekly":
        day = (day_of_week or "mon").lower()[:3]
        if day not in {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}:
            raise ValidationFailedError("Invalid day_of_week.")
        kwargs["day_of_week"] = day
    elif kind == "monthly":
        if not 1 <= (day_of_month or 1) <= 31:
            raise ValidationFailedError("day_of_month must be between 1 and 31.")
        kwargs["day"] = day_of_month or 1
    elif kind != "daily":
        raise ValidationFailedError("Unsupported schedule_type.")
    trigger = CronTrigger(**kwargs)
    candidate = trigger.get_next_fire_time(None, now + timedelta(microseconds=1))
    while candidate and (candidate.hour != hour or candidate.minute != minute or candidate.fold == 1
            or candidate.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != candidate.replace(tzinfo=None)):
        candidate = trigger.get_next_fire_time(candidate, candidate + timedelta(seconds=1))
    return candidate.astimezone(timezone.utc) if candidate else None


def compute_recurring_scope_hash(*, workflow_id, workflow_version, params, schedule_type,
                                 interval_minutes, **scope):
    return canonical_hash(dict(workflow_id=workflow_id, workflow_version=workflow_version,
                               params=params, schedule_type=schedule_type,
                               interval_minutes=interval_minutes, **scope))


def schedule_scope(schedule, wf):
    return compute_recurring_scope_hash(
        workflow_id=wf.id, workflow_version=wf.version, params=schedule.params_json,
        schedule_type=schedule.schedule_type, interval_minutes=schedule.interval_minutes,
        workflow_digest=workflow_digest(wf), timezone=schedule.timezone,
        hour=schedule.hour, minute=schedule.minute, day_of_week=schedule.day_of_week,
        day_of_month=schedule.day_of_month, run_at=utc(schedule.run_at).isoformat() if schedule.run_at else None,
        valid_until=utc(schedule.recurring_auth_valid_until).isoformat() if schedule.recurring_auth_valid_until else None,
        misfire_policy=schedule.misfire_policy, grace=schedule.misfire_grace_seconds)


def validate_schedule_scope(db, schedule):
    wf = get_owned_workflow(db, schedule.workflow_id, schedule.user_id)
    validated_params(wf, schedule.params_json or {})
    if wf.version != schedule.workflow_version:
        raise PolicyViolationError("Saved workflow version changed; update schedule and renew authorisation.")
    if needs_authorization(wf):
        if (not schedule.recurring_auth_valid_until or utc(schedule.recurring_auth_valid_until) <= datetime.now(timezone.utc)
                or schedule.recurring_auth_scope_hash != schedule_scope(schedule, wf)):
            raise PolicyViolationError("Recurring authorisation expired or scope changed; renewed approval required.")
    return wf


def create_schedule(db, *, user_id, workflow_id, name, schedule_type, tz_name="UTC", run_at=None,
                    interval_minutes=None, hour=9, minute=0, day_of_week=None, day_of_month=None,
                    params=None, authorize_recurring=False, valid_days=30,
                    misfire_policy="coalesce", misfire_grace_seconds=300, existing_schedule_id=None):
    wf = get_owned_workflow(db, workflow_id, user_id)
    validated_params(wf, params or {})
    if needs_authorization(wf) and not authorize_recurring:
        raise PolicyViolationError("External modifications require explicit scoped recurring authorisation.")
    if misfire_policy not in {"coalesce", "skip"} or not 1 <= valid_days <= 365:
        raise ValidationFailedError("Invalid misfire policy or authorisation validity.")
    next_run = compute_next_run_at(schedule_type=schedule_type, tz_name=tz_name, run_at=run_at,
                                   interval_minutes=interval_minutes, hour=hour, minute=minute,
                                   day_of_week=day_of_week, day_of_month=day_of_month)
    rec = ScheduleRecord(user_id=user_id, workflow_id=wf.id, workflow_version=wf.version,
                         name=name, schedule_type=schedule_type.lower(), run_at=run_at,
                         interval_minutes=interval_minutes, hour=hour, minute=minute,
                         day_of_week=day_of_week, day_of_month=day_of_month, timezone=tz_name,
                         params_json=params or {}, status="paused", is_running=False,
                         next_run_at=next_run, misfire_policy=misfire_policy,
                         misfire_grace_seconds=misfire_grace_seconds,
                         recurring_auth_valid_until=datetime.now(timezone.utc) + timedelta(days=valid_days)
                         if authorize_recurring else None)
    if existing_schedule_id:
        existing = get_owned_schedule(db, existing_schedule_id, user_id)
        values = {k: v for k, v in rec.__dict__.items() if not k.startswith('_')}
        values['recurring_auth_scope_hash'] = None
        changed = db.query(ScheduleRecord).filter_by(id=existing.id, is_running=False).update(values, synchronize_session=False)
        if changed != 1:
            db.rollback()
            raise PolicyViolationError("A running schedule cannot be modified.")
        db.expire(existing)
        rec = existing
    else:
        db.add(rec)
    db.commit()
    db.refresh(rec)
    if authorize_recurring:
        rec.recurring_auth_scope_hash = schedule_scope(rec, wf)
    rec.status = "active"
    db.commit()
    return rec


def get_owned_schedule(db, schedule_id, user_id):
    rec = db.get(ScheduleRecord, schedule_id)
    if not rec:
        raise NotFoundError("Schedule not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this schedule.")
    return rec


def claim_schedule_occurrence(db, *, schedule, occurrence_key):
    changed = db.query(ScheduleRecord).filter_by(id=schedule.id, is_running=False, status="active").filter(
        ScheduleRecord.next_run_at == schedule.next_run_at).update(
        dict(is_running=True, last_run_key=occurrence_key, last_run_at=datetime.now(timezone.utc)),
        synchronize_session=False)
    if changed != 1:
        db.rollback()
        raise PolicyViolationError("Schedule inactive or another occurrence is already running.")
    run = ScheduleRunRecord(schedule_id=schedule.id, user_id=schedule.user_id,
                             occurrence_key=occurrence_key, status="running")
    try:
        db.add(run)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise PolicyViolationError("Occurrence already claimed by another worker.") from exc
    db.refresh(schedule)
    db.refresh(run)
    return run


def finish_schedule_occurrence(db, *, schedule, run, status, task_id=None, error_message=None):
    run.status, run.task_id, run.error_message = status, task_id or run.task_id, error_message
    run.finished_at = datetime.now(timezone.utc)
    db.flush()
    db.refresh(schedule)
    schedule.is_running = False
    if schedule.schedule_type == "once":
        if schedule.status == "active":
            schedule.status = "completed"
        schedule.next_run_at = None
    elif schedule.status not in {"cancelled", "completed"}:
        anchor = utc(schedule.next_run_at or datetime.now(timezone.utc))
        now = datetime.now(timezone.utc)
        if schedule.schedule_type == "interval":
            period = timedelta(minutes=schedule.interval_minutes)
            schedule.next_run_at = anchor + period * (max(0, int((now - anchor) / period)) + 1)
        else:
            schedule.next_run_at = compute_next_run_at(
                schedule_type=schedule.schedule_type, tz_name=schedule.timezone,
                hour=schedule.hour, minute=schedule.minute, day_of_week=schedule.day_of_week,
                day_of_month=schedule.day_of_month)
    db.commit()


class SchedulerRuntime:
    """Polling dispatcher; schedules and claims live in SQL rather than process memory."""
    def __init__(self, *, session_factory, runner, settings):
        self.session_factory, self.runner, self.settings = session_factory, runner, settings
        self._task = None

    def start(self):
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _loop(self):
        from app.core.logging import get_logger
        while True:
            try:
                await self.tick()
            except Exception:
                get_logger(__name__).exception("Scheduler polling failed")
            await asyncio.sleep(self.settings.scheduler_poll_seconds)

    async def tick(self):
        from app.productivity.notifications import emit_notification
        with self.session_factory() as db:
            due = db.query(ScheduleRecord).filter(ScheduleRecord.status == "active",
                ScheduleRecord.next_run_at <= datetime.now(timezone.utc)).all()
            for schedule in due:
                if schedule.is_running:
                    if schedule.last_run_at and (datetime.now(timezone.utc) - utc(schedule.last_run_at)).total_seconds() > self.settings.task_timeout_seconds * 2:
                        run = db.query(ScheduleRunRecord).filter_by(schedule_id=schedule.id, status="running").first()
                        if run:
                            finish_schedule_occurrence(db, schedule=schedule, run=run, status="unconfirmed",
                                error_message="Worker interrupted; occurrence will not be retried.")
                            schedule.status = 'paused'
                            db.commit()
                            emit_notification(db, user_id=schedule.user_id, category='scheduled_execution_failure',
                                title='Scheduled worker interrupted', message=run.error_message,
                                related_task_id=run.task_id, related_entity_id=schedule.id)
                    continue
                occurrence = utc(schedule.next_run_at).isoformat()
                try:
                    run = claim_schedule_occurrence(db, schedule=schedule, occurrence_key=occurrence)
                except PolicyViolationError:
                    continue
                try:
                    late = (datetime.now(timezone.utc) - utc(schedule.next_run_at)).total_seconds()
                    if schedule.misfire_policy == "skip" and late > schedule.misfire_grace_seconds:
                        finish_schedule_occurrence(db, schedule=schedule, run=run, status="skipped")
                        continue
                    validate_schedule_scope(db, schedule)
                    task = await asyncio.wait_for(self.runner(db, schedule, run), self.settings.task_timeout_seconds)
                    finish_schedule_occurrence(db, schedule=schedule, run=run, status=task.status, task_id=task.id)
                    if task.status == 'unconfirmed':
                        schedule.status = 'paused'
                        db.commit()
                    if task.status != "completed":
                        emit_notification(db, user_id=schedule.user_id, category="scheduled_execution_failure",
                            title="Scheduled execution needs attention", message=f"Occurrence ended with status {task.status}.",
                            related_task_id=task.id, related_entity_id=schedule.id)
                except asyncio.CancelledError:
                    finish_schedule_occurrence(db, schedule=schedule, run=run, status="unconfirmed",
                        error_message="Application stopped during execution; review required.")
                    schedule.status = 'paused'
                    db.commit()
                    raise
                except Exception as exc:
                    finish_schedule_occurrence(db, schedule=schedule, run=run,
                        status="failed" if isinstance(exc, PolicyViolationError) else "unconfirmed",
                        error_message="Authorisation invalid" if isinstance(exc, PolicyViolationError) else "Execution interrupted")
                    schedule.status = "paused"
                    db.commit()
                    emit_notification(db, user_id=schedule.user_id, category="scheduled_execution_failure",
                        title="Scheduled execution stopped", message=run.error_message, related_entity_id=schedule.id)
