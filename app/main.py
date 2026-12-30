"""Z-Operator Phase 3 FastAPI application entrypoint."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import approvals, auth, compiler, conversations, evidence, previews, productivity, radar, results, sessions, tasks, teach, team_contacts, telegram, usage, voice, workflows
from app.browser.manager import BrowserSessionManager
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.db.migrations import run_migrations
from app.db.session import DatabaseManager, create_db_engine
from app.demo_crm.router import router as demo_crm_router
from app.executor.graph import TaskExecutorService
from app.llm.gateway import LLMGateway
from app.schemas.common import HealthResponse
from app.api import instructions
from app.productivity.scheduler import SchedulerRuntime
from app.productivity.runtime import run_saved_workflow
from app.productivity.telegram_bot import TelegramBotPoller


def create_app(
    *,
    settings: Settings | None = None,
    llm_client: Any | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db_manager = DatabaseManager(cfg.database_url)
        if cfg.database_url_unpooled and cfg.database_url_unpooled.strip():
            mig_engine = create_db_engine(cfg.database_url_unpooled)
            try:
                run_migrations(mig_engine)
            finally:
                mig_engine.dispose()
        else:
            run_migrations(db_manager.engine)
        gateway = LLMGateway(cfg, client=llm_client)
        browser_manager = BrowserSessionManager(cfg)
        executor = TaskExecutorService(
            settings=cfg,
            session_factory=db_manager.SessionLocal,
            gateway=gateway,
            browser_manager=browser_manager,
        )
        app.state.settings = cfg
        app.state.db_manager = db_manager
        app.state.gateway = gateway
        app.state.browser_manager = browser_manager
        app.state.executor = executor
        async def scheduled_runner(db, schedule, run):
            return await run_saved_workflow(db, settings=cfg, browser_manager=browser_manager,
                gateway=gateway, workflow_id=schedule.workflow_id, user_id=schedule.user_id,
                params=schedule.params_json or {}, schedule_run_id=run.id,
                raw_api_key=os.getenv("ZCRM_API_KEY", "").strip())
        scheduler = SchedulerRuntime(session_factory=db_manager.SessionLocal, runner=scheduled_runner, settings=cfg)
        app.state.scheduler = scheduler
        if cfg.scheduler_enabled:
            scheduler.start()
        telegram_poller = TelegramBotPoller(settings=cfg, session_factory=db_manager.SessionLocal, executor=executor)
        app.state.telegram_poller = telegram_poller
        telegram_poller.start()
        try:
            yield
        finally:
            await telegram_poller.stop()
            await scheduler.stop()
            await browser_manager.shutdown()
            db_manager.dispose()

    app = FastAPI(
        title="Z-Operator — Business Productivity (Phase 3)",
        description=(
            "Backend API for autonomous, budgeted, human-approved browser automation "
            "powered exclusively by Groq (`openai/gpt-oss-20b`), LangGraph, and Playwright.\n\n"
            "Authenticate requests with `X-API-Key` header (default dev key in `.env.example`) "
            "or `Authorization: Bearer <api_key>`."
        ),
        version=__version__,
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    register_exception_handlers(app)

    raw_origins = os.getenv("CORS_ORIGINS", "").strip()
    allow_origins = [o.strip() for o in raw_origins.split(",") if o.strip()] if raw_origins else ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=allow_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Override settings dependency when a custom Settings instance is supplied (e.g., tests).
    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: cfg

    @app.get("/health", response_model=HealthResponse, tags=["Health"])
    def health_check() -> HealthResponse:
        return HealthResponse(
            status="ok",
            app_name=cfg.app_name,
            version=__version__,
            llm_provider=cfg.llm_provider,
            llm_model=cfg.llm_model,
            timestamp=datetime.now(timezone.utc),
        )

    app.include_router(auth.router)
    app.include_router(sessions.router)
    app.include_router(conversations.router)
    app.include_router(tasks.router)
    app.include_router(instructions.router)
    app.include_router(approvals.router)
    app.include_router(results.router)
    app.include_router(usage.router)
    app.include_router(workflows.router)
    app.include_router(compiler.router)
    app.include_router(teach.router)
    app.include_router(previews.router)
    app.include_router(evidence.router)
    app.include_router(productivity.router)
    app.include_router(team_contacts.router)
    app.include_router(voice.router)
    app.include_router(radar.router)
    app.include_router(telegram.router)
    app.include_router(demo_crm_router)

    return app


app = create_app()
