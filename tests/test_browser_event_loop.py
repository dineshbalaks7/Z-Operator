import asyncio
import sys
import pytest
import uvicorn
from app.core.event_loop import browser_event_loop
from app.core.exceptions import BrowserStartupError
from app.browser.manager import BrowserSessionManager


def test_uvicorn_browser_loop_can_launch_subprocesses():
    factory=uvicorn.Config('app.main:app', loop='app.core.event_loop:browser_event_loop',reload=True).get_loop_factory()
    loop=factory()
    async def probe():
        process=await asyncio.create_subprocess_exec(sys.executable,'-c','print("ready")',stdout=asyncio.subprocess.PIPE)
        output,_=await process.communicate()
        assert output.strip()==b'ready' and process.returncode==0
    try:
        loop.run_until_complete(probe())
    finally:
        loop.close()


@pytest.mark.skipif(sys.platform!='win32',reason='Windows-only incompatible loop guard')
def test_selector_loop_reports_actionable_browser_startup_error(test_settings):
    loop=asyncio.SelectorEventLoop()
    try:
        with pytest.raises(BrowserStartupError,match='Proactor'):
            loop.run_until_complete(BrowserSessionManager(test_settings)._ensure_playwright())
    finally:
        loop.close()
