"""Isolated Playwright Chromium session manager (headed/headless & persistence)."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.exceptions import BrowserError, BrowserStartupError, NotFoundError
from app.core.logging import get_logger
from app.dom.targets import resolve_element_target
from app.schemas.dom import DOMSnapshot

logger = get_logger("app.browser.manager")


@dataclass
class ManagedBrowserSession:
    session_id: str
    user_id: str
    headless: bool
    persistent: bool
    context: Any
    page: Any
    profile_dir: Path | None = None
    storage_state_path: Path | None = None
    last_snapshot: DOMSnapshot | None = None
    element_map: dict[str, str] = field(default_factory=dict)

    def refresh_element_map(self, snapshot: DOMSnapshot) -> None:
        self.last_snapshot = snapshot
        self.element_map = {el.ref_id: el.selector for el in snapshot.elements}
        for tbl in snapshot.tables:
            self.element_map[tbl.ref_id] = tbl.selector

    def resolve_target(self, target: str | None) -> str | None:
        return resolve_element_target(target, self.element_map)


class BrowserSessionManager:
    """Manages isolated Playwright Chromium contexts scoped per user and session_id."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._playwright: Any = None
        self._browser: Any = None
        self._sessions: dict[str, ManagedBrowserSession] = {}
        self._lock = asyncio.Lock()

    async def _ensure_playwright(self) -> Any:
        if self._playwright is None:
            if sys.platform == 'win32' and not isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop):
                raise BrowserStartupError(
                    'Playwright requires a Windows Proactor event loop. Restart Uvicorn with '
                    '--loop app.core.event_loop:browser_event_loop, or disable reload and multiple workers.')
            from playwright.async_api import async_playwright

            self._playwright = await async_playwright().start()
        return self._playwright

    async def create_or_get_session(
        self,
        *,
        session_id: str,
        user_id: str,
        headless: bool | None = None,
        persistent: bool = True,
    ) -> ManagedBrowserSession:
        async with self._lock:
            existing = self._sessions.get(session_id)
            if existing is not None:
                if existing.user_id != user_id:
                    raise BrowserError("Browser session belongs to a different user.")
                return existing

            if len(self._sessions) >= self.settings.browser_max_sessions:
                own_count = sum(1 for s in self._sessions.values() if s.user_id == user_id)
                other_count = len(self._sessions) - own_count
                raise BrowserError(
                    f"Maximum concurrent browser sessions ({self.settings.browser_max_sessions}) reached "
                    f"(your active sessions: {own_count}, other users: {other_count})."
                )

            use_headless = self.settings.browser_headless if headless is None else headless
            pw = await self._ensure_playwright()

            profile_dir: Path | None = None
            storage_state_path: Path | None = None
            try:
                if persistent:
                    profile_dir = self.settings.browser_profiles_path / user_id / session_id
                    profile_dir.mkdir(parents=True, exist_ok=True)
                    storage_state_path = profile_dir / "storage_state.json"
                    context = await pw.chromium.launch_persistent_context(
                        user_data_dir=str(profile_dir),
                        headless=use_headless,
                        viewport={"width": 1280, "height": 800},
                        accept_downloads=False,
                    )
                    page = context.pages[0] if context.pages else await context.new_page()
                else:
                    browser = await pw.chromium.launch(headless=use_headless)
                    context = await browser.new_context(
                        viewport={"width": 1280, "height": 800},
                        accept_downloads=False,
                    )
                    page = await context.new_page()

                page.set_default_timeout(self.settings.browser_default_timeout_ms)
                managed = ManagedBrowserSession(
                    session_id=session_id,
                    user_id=user_id,
                    headless=use_headless,
                    persistent=persistent,
                    context=context,
                    page=page,
                    profile_dir=profile_dir,
                    storage_state_path=storage_state_path,
                )
                self._sessions[session_id] = managed
                return managed
            except Exception as exc:
                raise BrowserError(f"Failed to launch Playwright Chromium session: {exc}") from exc

    def find_idle_session(self, db, user_id: str, *, exclude_task_id: str | None = None) -> str | None:
        """Reuse only this user's warm pages with no actively running task attached.

        Tasks paused at 'needs_clarification' do not hold a live browser step and must not
        pin warm sessions as permanently busy.
        """
        from app.db.models import TaskRecord
        candidates = {sid for sid, session in self._sessions.items()
                      if session.user_id == user_id and not session.page.is_closed()}
        if not candidates:
            return None
        query = db.query(TaskRecord.browser_session_id).filter(
            TaskRecord.user_id == user_id,
            TaskRecord.browser_session_id.in_(candidates),
            TaskRecord.status.notin_(['completed', 'failed', 'cancelled', 'needs_clarification']),
        )
        if exclude_task_id:
            query = query.filter(TaskRecord.id != exclude_task_id)
        busy = {row[0] for row in query}
        return next((sid for sid in reversed(list(self._sessions)) if sid in candidates and sid not in busy), None)

    def is_live(self, session_id: str, user_id: str) -> bool:
        """Return True only when this user has a live in-memory page for session_id."""
        session = self._sessions.get(session_id)
        if session is None or session.user_id != user_id:
            return False
        try:
            return not bool(session.page.is_closed())
        except Exception:
            return False

    def capacity_snapshot(self, user_id: str) -> dict[str, int]:
        """Report global in-memory Playwright slot usage scoped to user_id without mutating state."""
        total_live = len(self._sessions)
        own_live = sum(1 for s in self._sessions.values() if s.user_id == user_id)
        other_live = total_live - own_live
        max_sessions = self.settings.browser_max_sessions
        return {
            "max_sessions": max_sessions,
            "total_live_sessions": total_live,
            "own_live_sessions": own_live,
            "other_live_sessions": other_live,
            "available_slots": max(0, max_sessions - total_live),
        }

    def get_session(self, session_id: str, user_id: str) -> ManagedBrowserSession:
        session = self._sessions.get(session_id)
        if not session or session.user_id != user_id:
            raise NotFoundError(f"Active browser session '{session_id}' not found.")
        return session

    async def save_storage_state(self, session_id: str) -> None:
        session = self._sessions.get(session_id)
        if session and session.storage_state_path:
            try:
                await session.context.storage_state(path=str(session.storage_state_path))
            except Exception as exc:
                logger.warning("Could not persist storage state for %s: %s", session_id, exc)

    async def close_session(self, session_id: str) -> None:
        async with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None:
            try:
                if session.storage_state_path:
                    await session.context.storage_state(path=str(session.storage_state_path))
            except Exception:
                pass
            try:
                await session.context.close()
            except Exception as exc:
                logger.warning("Error closing browser context %s: %s", session_id, exc)

    async def shutdown(self) -> None:
        for sid in list(self._sessions.keys()):
            await self.close_session(sid)
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
