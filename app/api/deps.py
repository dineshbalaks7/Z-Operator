"""Shared FastAPI dependencies for DB sessions and application services."""

from __future__ import annotations

from typing import Generator

from fastapi import Request
from sqlalchemy.orm import Session

from app.browser.manager import BrowserSessionManager
from app.executor.graph import TaskExecutorService
from app.llm.gateway import LLMGateway


def get_db(request: Request) -> Generator[Session, None, None]:
    db_manager = request.app.state.db_manager
    yield from db_manager.get_session()


def get_gateway(request: Request) -> LLMGateway:
    return request.app.state.gateway


def get_browser_manager(request: Request) -> BrowserSessionManager:
    return request.app.state.browser_manager


def get_executor(request: Request) -> TaskExecutorService:
    return request.app.state.executor
