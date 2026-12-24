"""Standalone CRM entry point; no operator services or background jobs."""
from fastapi import FastAPI
from app.core.config import get_settings
from app.demo_crm.router import router
app=FastAPI(title='Bharat Enterprise Solutions CRM')
app.state.settings=get_settings()
app.include_router(router)
