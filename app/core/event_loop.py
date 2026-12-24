"""Uvicorn loop factory supporting Playwright subprocesses, including Windows reload."""
import asyncio
import sys


def browser_event_loop():
    return asyncio.ProactorEventLoop() if sys.platform == 'win32' else asyncio.new_event_loop()
