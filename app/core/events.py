"""In-memory per-task SSE event bus with user isolation."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, AsyncIterator


class TaskEventBus:
    """Pub/sub event bus powering SSE streaming for future frontend integration."""

    def __init__(self, max_history_per_task: int = 200) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)
        self._history: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._max_history = max_history_per_task

    def publish(self, task_id: str, event_type: str, data: dict[str, Any]) -> None:
        event = {
            "event": event_type,
            "task_id": task_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }
        history = self._history[task_id]
        history.append(event)
        if len(history) > self._max_history:
            del history[:-self._max_history]
        for queue in list(self._subscribers.get(task_id, [])):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def get_history(self, task_id: str) -> list[dict[str, Any]]:
        return list(self._history.get(task_id, []))

    async def subscribe(
        self,
        task_id: str,
        *,
        replay_history: bool = True,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers[task_id].append(queue)
        try:
            if replay_history:
                for event in list(self._history.get(task_id, [])):
                    yield event
                    if event.get('event') in {'task_completed', 'task_failed', 'task_cancelled', 'batch_completed'}:
                        return
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                    yield event
                    if event.get("event") in {"task_completed", "task_failed", "task_cancelled", "batch_completed"}:
                        break
                except asyncio.TimeoutError:
                    yield {
                        "event": "heartbeat",
                        "task_id": task_id,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "data": {},
                    }
        finally:
            subs = self._subscribers.get(task_id, [])
            if queue in subs:
                subs.remove(queue)
            if not subs and task_id in self._subscribers:
                del self._subscribers[task_id]


event_bus = TaskEventBus()
