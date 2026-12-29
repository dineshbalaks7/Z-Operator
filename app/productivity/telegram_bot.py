"""Two-way Telegram Bot with pre-loaded Z-CRM cache and interactive buttons.

Features:
- Pre-loads Z-CRM data (Dashboard, Enquiries, Leads, Customers, Follow-ups,
  Opportunities, Quotations) into memory for instant (<100ms) button responses.
- Refreshes automatically in the background every 60s and on-demand via button.
- Rich HTML cards with Inline Keyboards + pinned Quick-Action Reply Keyboard.
- Falls back to Z-Operator's browser/planner executor for custom free-text requests.
"""

from __future__ import annotations

import asyncio
import html
import io
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings
from app.core.destinations import resolve_crm_target
from app.db.models import (
    ApprovalRequestRecord,
    DeliveryLogRecord,
    ExtractionResultRecord,
    ReportRecord,
    TaskRecord,
)
from app.executor.graph import TaskExecutorService
from app.productivity.delivery import approve_delivery, execute_delivery
from app.productivity.radar import compute_radar_findings
from app.productivity.report_studio import generate_report_from_task

logger = logging.getLogger(__name__)

# Pinned quick-menu keyboard shown above the chat input box
MAIN_REPLY_KEYBOARD: dict[str, Any] = {
    "keyboard": [
        [{"text": "📊 Dashboard"}, {"text": "🚨 Leak Radar"}],
        [{"text": "🛡️ Approvals"}, {"text": "⏳ Pending Enquiries"}],
        [{"text": "🔥 New Leads"}, {"text": "👥 Customers"}],
        [{"text": "📅 Follow-ups"}, {"text": "💼 Opportunities"}],
        [{"text": "📄 Latest Report"}, {"text": "🔄 Refresh"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}

# Inline keyboard for the main menu card
MAIN_INLINE_MENU: dict[str, Any] = {
    "inline_keyboard": [
        [
            {"text": "📊 Dashboard", "callback_data": "crm:dashboard"},
            {"text": "🚨 Leak Radar", "callback_data": "crm:radar"},
        ],
        [
            {"text": "🛡️ Approvals", "callback_data": "crm:approvals"},
            {"text": "⏳ Pending Enquiries", "callback_data": "crm:enquiries:pending"},
        ],
        [
            {"text": "🔥 New Leads", "callback_data": "crm:leads:new"},
            {"text": "👥 Customers", "callback_data": "crm:customers"},
        ],
        [
            {"text": "📅 Follow-ups", "callback_data": "crm:followups"},
            {"text": "💼 Opportunities", "callback_data": "crm:opportunities"},
        ],
        [
            {"text": "🧾 Quotations", "callback_data": "crm:quotations"},
            {"text": "📄 Latest Report", "callback_data": "crm:report"},
        ],
        [
            {"text": "🔄 Refresh Live Data", "callback_data": "crm:refresh"},
        ],
    ]
}


def _esc(value: Any, limit: int = 80) -> str:
    text = str(value if value is not None else "").strip().replace("\n", " ")
    if len(text) > limit:
        text = text[:limit] + "…"
    return html.escape(text)


def _money(value: Any) -> str:
    try:
        return f"${float(value):,.0f}"
    except (TypeError, ValueError):
        return "$0"


def _fmt_date(value: Any) -> str:
    if not value:
        return "—"
    raw = str(value)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y")
    except ValueError:
        return raw[:10]


def _is_chat_authorized(chat_id: str, default_chat_id: str, session_factory: Any = None) -> bool:
    """Allow default owner chat ID plus any Team Contact with telegram_access=True."""
    cid = str(chat_id).strip()
    if not cid:
        return False
    if cid == str(default_chat_id).strip():
        return True
    if session_factory is not None:
        from app.api.team_contacts import is_telegram_chat_authorized

        db = session_factory()
        try:
            return is_telegram_chat_authorized(db, cid)
        except Exception as exc:
            logger.warning("Failed reading team_contacts from DB for Telegram auth: %s", exc)
            return False
        finally:
            db.close()
    contacts_path = Path("data/team_contacts.json")
    if contacts_path.exists():
        try:
            store = json.loads(contacts_path.read_text(encoding="utf-8"))
            if isinstance(store, dict):
                for contacts in store.values():
                    if not isinstance(contacts, list):
                        continue
                    for c in contacts:
                        if (
                            isinstance(c, dict)
                            and bool(c.get("telegram_access"))
                            and str(c.get("telegram_chat_id") or "").strip() == cid
                        ):
                            return True
        except Exception as exc:
            logger.warning("Failed reading team_contacts.json for Telegram auth: %s", exc)
    return False


def _resolve_bot_user_id(session_factory: Any) -> str:
    explicit = os.getenv("TELEGRAM_BOT_USER_ID", "").strip()
    if explicit:
        return explicit
    db = session_factory()
    try:
        latest = (
            db.query(TaskRecord.user_id)
            .filter(TaskRecord.user_id != "default-user")
            .order_by(TaskRecord.created_at.desc())
            .first()
        )
        if latest and latest[0]:
            return str(latest[0])
    except Exception:
        pass
    finally:
        db.close()
    return "zcrm-admin-meridiancrm.demo"


def _nav_row(back_data: str = "crm:menu", excel_data: str | None = None) -> list[dict[str, str]]:
    row = [{"text": "⬅️ Menu", "callback_data": back_data}]
    if excel_data:
        row.append({"text": "📥 Excel", "callback_data": excel_data})
    row.append({"text": "🔄 Refresh", "callback_data": "crm:refresh"})
    return row


def _build_excel_bytes(title: str, rows: list[dict[str, Any]], columns: list[tuple[str, str]]) -> bytes:
    """Build a clean, styled .xlsx workbook in memory from cached CRM rows."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\\/*?:\[\]]", " ", title).strip()[:31] or "Report"

    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)

    headers = [label for label, _ in columns]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")

    for row in rows:
        ws.append([row.get(key, "") if row.get(key) is not None else "" for _, key in columns])

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(max(1, len(headers)))}{max(1, len(rows) + 1)}"

    for col_idx, (_, key) in enumerate(columns, start=1):
        header_len = len(headers[col_idx - 1])
        sample_len = max((len(str(r.get(key) or "")) for r in rows[:50]), default=0)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(header_len, sample_len) + 3, 42)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class TelegramBotPoller:
    """Background long-polling loop with pre-loaded Z-CRM cache."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: Any,
        executor: TaskExecutorService,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._executor = executor
        self._task: asyncio.Task[None] | None = None
        self._refresh_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._offset: int | None = None
        self._cache: dict[str, Any] = {}
        self._cache_updated_at: str = "Never"
        self._cache_lock = asyncio.Lock()

    def _config(self) -> tuple[str, str]:
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_DEFAULT_CHAT_ID", "").strip()
        return token, chat_id

    def _zcrm_base(self) -> str:
        return os.getenv("ZCRM_API_URL", "http://127.0.0.1:8001").rstrip("/")

    async def _refresh_cache(self, client: httpx.AsyncClient | None = None) -> bool:
        """Fetch live Z-CRM data into memory for instant button responses."""
        async with self._cache_lock:
            own_client = client is None
            c = client or httpx.AsyncClient(timeout=10.0)
            try:
                base = f"{self._zcrm_base()}/api"
                api_key = os.getenv("ZCRM_API_KEY", "").strip()
                headers: dict[str, str] = {}
                if api_key:
                    headers["X-API-Key"] = api_key
                else:
                    login_resp = await c.post(
                        f"{base}/auth/login",
                        json={"email": "admin@meridiancrm.demo", "password": "Admin@12345"},
                        timeout=10.0,
                    )
                    if login_resp.status_code != 200:
                        logger.warning("Telegram cache Z-CRM login failed: %s", login_resp.status_code)
                        return False
                    tok = login_resp.json().get("access_token", "")
                    if not tok:
                        return False
                    headers["Authorization"] = f"Bearer {tok}"

                async def _get(path: str, params: dict[str, Any] | None = None) -> Any:
                    r = await c.get(f"{base}{path}", headers=headers, params=params, timeout=10.0)
                    return r.json() if r.status_code == 200 else None

                summary, enquiries, leads, customers, followups, opps, quotes = await asyncio.gather(
                    _get("/dashboard/summary"),
                    _get("/enquiries", {"page_size": 200}),
                    _get("/leads", {"page_size": 200}),
                    _get("/customers", {"page_size": 200}),
                    _get("/follow-ups"),
                    _get("/opportunities"),
                    _get("/quotations"),
                )
                self._cache = {
                    "summary": summary or {},
                    "enquiries": (enquiries or {}).get("items", []) if isinstance(enquiries, dict) else (enquiries or []),
                    "leads": (leads or {}).get("items", []) if isinstance(leads, dict) else (leads or []),
                    "customers": (customers or {}).get("items", []) if isinstance(customers, dict) else (customers or []),
                    "followups": followups if isinstance(followups, list) else [],
                    "opportunities": opps if isinstance(opps, list) else [],
                    "quotations": quotes if isinstance(quotes, list) else [],
                }
                self._cache_updated_at = datetime.now().strftime("%I:%M:%S %p")
                logger.info(
                    "Telegram CRM cache refreshed (enq=%d, leads=%d, cust=%d, fu=%d)",
                    len(self._cache["enquiries"]),
                    len(self._cache["leads"]),
                    len(self._cache["customers"]),
                    len(self._cache["followups"]),
                )
                return True
            except Exception as exc:
                logger.warning("Telegram CRM cache refresh error: %s", exc)
                return False
            finally:
                if own_client:
                    await c.aclose()

    async def _periodic_refresh_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                break
            except asyncio.TimeoutError:
                await self._refresh_cache()

    def start(self) -> None:
        token, chat_id = self._config()
        if not token or not chat_id:
            logger.info("TelegramBotPoller disabled (TELEGRAM_BOT_TOKEN or TELEGRAM_DEFAULT_CHAT_ID missing).")
            return
        if self._task and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(token, chat_id), name="telegram-bot-poller")
        self._refresh_task = asyncio.create_task(self._periodic_refresh_loop(), name="telegram-crm-cache")
        logger.info("TelegramBotPoller started (two-way long-polling + pre-loaded CRM cache).")

    async def stop(self) -> None:
        self._stop_event.set()
        for t in (self._task, self._refresh_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
        self._task = None
        self._refresh_task = None

    # ---- Telegram API helpers ----

    async def _send_html(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            resp = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=20.0)
            if resp.status_code != 200:
                logger.warning("Telegram sendMessage %s: %s", resp.status_code, resp.text[:250])
        except Exception as exc:
            logger.warning("Telegram sendMessage failed: %s", exc)

    async def _edit_html(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            resp = await client.post(f"https://api.telegram.org/bot{token}/editMessageText", json=payload, timeout=20.0)
            if resp.status_code != 200 and "message is not modified" not in resp.text.lower():
                await self._send_html(client, token, chat_id, text, reply_markup=reply_markup)
        except Exception:
            await self._send_html(client, token, chat_id, text, reply_markup=reply_markup)

    async def _answer_callback(self, client: httpx.AsyncClient, token: str, callback_id: str, text: str = "") -> None:
        try:
            payload: dict[str, Any] = {"callback_query_id": callback_id}
            if text:
                payload["text"] = text[:180]
            await client.post(f"https://api.telegram.org/bot{token}/answerCallbackQuery", json=payload, timeout=10.0)
        except Exception:
            pass

    async def _send_document_bytes(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        filename: str,
        content: bytes,
        caption: str,
    ) -> None:
        try:
            await client.post(
                f"https://api.telegram.org/bot{token}/sendDocument",
                data={"chat_id": chat_id, "caption": caption[:900]},
                files={"document": (filename, content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                timeout=30.0,
            )
        except Exception as exc:
            logger.warning("Telegram sendDocument failed: %s", exc)

    async def _send_document(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        file_path: Path,
        caption: str,
    ) -> None:
        await self._send_document_bytes(client, token, chat_id, file_path.name, file_path.read_bytes(), caption)

    # ---- Pre-loaded instant card renderers ----

    def _footer(self) -> str:
        return f"\n\n<i>⚡ Instant cache · Updated {_esc(self._cache_updated_at)}</i>"

    def _render_menu(self) -> tuple[str, dict[str, Any]]:
        s = self._cache.get("summary") or {}
        if s:
            text = (
                "<b>🤖 Z-Operator · Z-CRM Command Center</b>\n\n"
                f"👥 Customers: <b>{s.get('total_customers', 0)}</b>   "
                f"🔥 Leads: <b>{s.get('total_leads', 0)}</b>\n"
                f"⏳ Pending Enquiries: <b>{s.get('pending_enquiries', 0)}</b>   "
                f"⚠️ Overdue: <b>{s.get('overdue_follow_ups', 0)}</b>\n\n"
                "Tap a button below for instant data, or type any custom CRM request."
                + self._footer()
            )
        else:
            text = (
                "<b>🤖 Z-Operator · Z-CRM Command Center</b>\n\n"
                "Tap a button below for instant CRM data, or type any custom request."
            )
        return text, MAIN_INLINE_MENU

    def _render_dashboard(self) -> tuple[str, dict[str, Any]]:
        s = self._cache.get("summary") or {}
        if not s:
            return "Dashboard data is loading… tap <b>Refresh</b> in a moment.", {"inline_keyboard": [_nav_row()]}
        lines = [
            "<b>📊 Z-CRM Dashboard Summary</b>\n",
            f"• <b>Customers:</b> {s.get('total_customers', 0)}",
            f"• <b>Total Leads:</b> {s.get('total_leads', 0)}",
            f"• <b>Pending Enquiries:</b> {s.get('pending_enquiries', 0)}",
            f"• <b>Total Revenue:</b> {_money(s.get('total_revenue', 0))}",
            f"• <b>Conversion Rate:</b> {s.get('conversion_rate', 0)}%",
            f"• <b>Overdue Follow-ups:</b> {s.get('overdue_follow_ups', 0)}",
        ]
        stages = s.get("pipeline_stages") or []
        if stages:
            lines.append("\n<b>Pipeline Stages</b>")
            for st in stages[:6]:
                name = _esc(st.get("stage") or st.get("name") or "Stage", 24)
                cnt = st.get("count", 0)
                val = _money(st.get("value") or st.get("total") or 0)
                lines.append(f"  ▫️ {name}: <b>{cnt}</b> ({val})")
        kb = {
            "inline_keyboard": [
                [
                    {"text": "⏳ Pending Enquiries", "callback_data": "crm:enquiries:pending"},
                    {"text": "🔥 New Leads", "callback_data": "crm:leads:new"},
                ],
                _nav_row(excel_data="crm:xlsx:dashboard"),
            ]
        }
        return "\n".join(lines) + self._footer(), kb

    def _render_enquiries(self, filter_mode: str = "pending") -> tuple[str, dict[str, Any]]:
        items = list(self._cache.get("enquiries") or [])
        if filter_mode == "pending":
            filtered = [x for x in items if str(x.get("status", "")).lower() == "pending"]
            title = f"⏳ Pending Enquiries ({len(filtered)})"
        elif filter_mode == "high":
            filtered = [x for x in items if str(x.get("priority", "")).lower() in {"high", "urgent"}]
            title = f"🚨 High Priority Enquiries ({len(filtered)})"
        else:
            filtered = items
            title = f"📋 All Enquiries ({len(filtered)})"

        lines = [f"<b>{title}</b>\n"]
        if not filtered:
            lines.append("No matching enquiries right now.")
        else:
            for i, e in enumerate(filtered[:8], start=1):
                name = _esc(e.get("customer_name") or e.get("company") or "Unknown", 32)
                comp = _esc(e.get("company") or "", 28)
                st = _esc(e.get("status") or "", 16)
                pr = _esc(e.get("priority") or "", 12)
                val = _money(e.get("estimated_value"))
                sub = f" · {comp}" if comp and comp != name else ""
                lines.append(f"<b>{i}. {name}</b>{sub}\n   <code>{st}</code> · {pr} · {val}")
            if len(filtered) > 8:
                lines.append(f"\n<i>+ {len(filtered) - 8} more in Z-CRM.</i>")

        kb = {
            "inline_keyboard": [
                [
                    {"text": ("• Pending" if filter_mode == "pending" else "Pending"), "callback_data": "crm:enquiries:pending"},
                    {"text": ("• High Priority" if filter_mode == "high" else "High Priority"), "callback_data": "crm:enquiries:high"},
                    {"text": ("• All" if filter_mode == "all" else "All"), "callback_data": "crm:enquiries:all"},
                ],
                _nav_row(excel_data=f"crm:xlsx:enquiries:{filter_mode}"),
            ]
        }
        return "\n".join(lines) + self._footer(), kb

    def _render_leads(self, filter_mode: str = "new") -> tuple[str, dict[str, Any]]:
        from datetime import timedelta

        items = list(self._cache.get("leads") or [])
        today_str = datetime.now().strftime("%Y-%m-%d")
        cutoff_7d = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")

        if filter_mode == "new":
            filtered = [x for x in items if str(x.get("status", "")).lower() == "new"]
            title = f"🔥 New Leads ({len(filtered)})"
        elif filter_mode == "today":
            filtered = [x for x in items if str(x.get("created_at", ""))[:10] == today_str]
            title = f"📅 Leads Today ({len(filtered)})"
        elif filter_mode == "7d":
            filtered = [x for x in items if str(x.get("created_at", ""))[:10] >= cutoff_7d]
            title = f"🗓 Leads Last 7 Days ({len(filtered)})"
        elif filter_mode == "contacted":
            filtered = [x for x in items if str(x.get("status", "")).lower() == "contacted"]
            title = f"📞 Contacted Leads ({len(filtered)})"
        elif filter_mode == "qualified":
            filtered = [x for x in items if str(x.get("status", "")).lower() == "qualified"]
            title = f"✅ Qualified Leads ({len(filtered)})"
        else:
            filtered = items
            title = f"👥 All Leads ({len(filtered)})"

        lines = [f"<b>{title}</b>\n"]
        if not filtered:
            lines.append("No matching leads found.")
        else:
            for i, l in enumerate(filtered[:8], start=1):
                name = _esc(l.get("name") or "Unknown", 30)
                comp = _esc(l.get("company") or "", 26)
                val = _money(l.get("estimated_value"))
                src = _esc(l.get("source") or "", 18)
                st = _esc(l.get("status") or "", 14)
                created = _fmt_date(l.get("created_at"))
                lines.append(f"<b>{i}. {name}</b> · {comp}\n   <code>{st}</code> · {src} · {val} · {created}")
            if len(filtered) > 8:
                lines.append(f"\n<i>+ {len(filtered) - 8} more in Z-CRM.</i>")

        kb = {
            "inline_keyboard": [
                [
                    {"text": ("• New" if filter_mode == "new" else "New"), "callback_data": "crm:leads:new"},
                    {"text": ("• Today" if filter_mode == "today" else "Today"), "callback_data": "crm:leads:today"},
                    {"text": ("• 7 Days" if filter_mode == "7d" else "7 Days"), "callback_data": "crm:leads:7d"},
                ],
                [
                    {"text": ("• Contacted" if filter_mode == "contacted" else "Contacted"), "callback_data": "crm:leads:contacted"},
                    {"text": ("• All" if filter_mode == "all" else "All"), "callback_data": "crm:leads:all"},
                ],
                _nav_row(excel_data=f"crm:xlsx:leads:{filter_mode}"),
            ]
        }
        return "\n".join(lines) + self._footer(), kb

    def _render_customers(self) -> tuple[str, dict[str, Any]]:
        items = list(self._cache.get("customers") or [])
        lines = [f"<b>👥 Customers ({len(items)})</b>\n"]
        if not items:
            lines.append("No customers loaded yet.")
        else:
            for i, c in enumerate(items[:8], start=1):
                name = _esc(c.get("name") or "Unknown", 30)
                comp = _esc(c.get("company") or "", 26)
                city = _esc(c.get("city") or c.get("country") or "", 18)
                ind = _esc(c.get("industry") or "", 18)
                detail = " · ".join(x for x in (ind, city) if x)
                lines.append(f"<b>{i}. {name}</b> — {comp}\n   {detail or '—'}")
            if len(items) > 8:
                lines.append(f"\n<i>+ {len(items) - 8} more in Z-CRM.</i>")
        return "\n".join(lines) + self._footer(), {"inline_keyboard": [_nav_row(excel_data="crm:xlsx:customers")]}

    def _render_followups(self) -> tuple[str, dict[str, Any]]:
        items = list(self._cache.get("followups") or [])
        lines = [f"<b>📅 Follow-ups ({len(items)})</b>\n"]
        if not items:
            lines.append("No follow-ups scheduled.")
        else:
            for i, f in enumerate(items[:8], start=1):
                title = _esc(f.get("title") or "Follow-up", 38)
                rel = _esc(f.get("related_name") or "", 24)
                due = _fmt_date(f.get("due_at"))
                st = _esc(f.get("status") or "", 14)
                lines.append(f"<b>{i}. {title}</b>\n   {rel} · Due {due} · <code>{st}</code>")
            if len(items) > 8:
                lines.append(f"\n<i>+ {len(items) - 8} more in Z-CRM.</i>")
        return "\n".join(lines) + self._footer(), {"inline_keyboard": [_nav_row(excel_data="crm:xlsx:followups")]}

    def _render_opportunities(self) -> tuple[str, dict[str, Any]]:
        items = list(self._cache.get("opportunities") or [])
        total_val = sum(float(o.get("expected_revenue") or 0) for o in items)
        lines = [f"<b>💼 Sales Opportunities ({len(items)})</b>\nPipeline Value: <b>{_money(total_val)}</b>\n"]
        if not items:
            lines.append("No opportunities found.")
        else:
            for i, o in enumerate(items[:8], start=1):
                title = _esc(o.get("title") or "Deal", 34)
                cust = _esc(o.get("customer_name") or "", 24)
                stage = _esc(o.get("stage") or "", 18)
                rev = _money(o.get("expected_revenue"))
                prob = o.get("probability", 0)
                lines.append(f"<b>{i}. {title}</b> ({cust})\n   <code>{stage}</code> · {rev} · {prob}%")
            if len(items) > 8:
                lines.append(f"\n<i>+ {len(items) - 8} more in Z-CRM.</i>")
        return "\n".join(lines) + self._footer(), {"inline_keyboard": [_nav_row(excel_data="crm:xlsx:opportunities")]}

    def _render_quotations(self) -> tuple[str, dict[str, Any]]:
        items = list(self._cache.get("quotations") or [])
        lines = [f"<b>🧾 Quotations ({len(items)})</b>\n"]
        if not items:
            lines.append("No quotations found.")
        else:
            for i, q in enumerate(items[:8], start=1):
                num = _esc(q.get("quote_number") or "QT", 18)
                cust = _esc(q.get("customer_name") or "", 24)
                total = _money(q.get("total"))
                st = _esc(q.get("status") or "", 14)
                lines.append(f"<b>{i}. {num}</b> · {cust}\n   <code>{st}</code> · {total}")
            if len(items) > 8:
                lines.append(f"\n<i>+ {len(items) - 8} more in Z-CRM.</i>")
        return "\n".join(lines) + self._footer(), {"inline_keyboard": [_nav_row(excel_data="crm:xlsx:quotations")]}

    async def _send_excel_export(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        section: str,
        mode: str = "",
    ) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        if section == "enquiries":
            items = list(self._cache.get("enquiries") or [])
            if mode == "pending":
                rows = [x for x in items if str(x.get("status", "")).lower() == "pending"]
                label = "Pending Enquiries"
            elif mode == "high":
                rows = [x for x in items if str(x.get("priority", "")).lower() in {"high", "urgent"}]
                label = "High Priority Enquiries"
            else:
                rows = items
                label = "All Enquiries"
            cols = [
                ("Code", "code"), ("Customer", "customer_name"), ("Company", "company"),
                ("Email", "email"), ("Phone", "phone"), ("Status", "status"),
                ("Priority", "priority"), ("Value", "estimated_value"), ("Source", "source"),
                ("Created", "created_at"),
            ]
        elif section == "leads":
            items = list(self._cache.get("leads") or [])
            if mode in {"new", "contacted", "qualified"}:
                rows = [x for x in items if str(x.get("status", "")).lower() == mode]
                label = f"{mode.title()} Leads"
            else:
                rows = items
                label = "All Leads"
            cols = [
                ("Code", "code"), ("Name", "name"), ("Company", "company"),
                ("Email", "email"), ("Phone", "phone"), ("Status", "status"),
                ("Priority", "priority"), ("Source", "source"), ("Value", "estimated_value"),
                ("Last Contacted", "last_contacted_at"),
            ]
        elif section == "customers":
            rows = list(self._cache.get("customers") or [])
            label = "Customers"
            cols = [
                ("Name", "name"), ("Company", "company"), ("Type", "customer_type"),
                ("Email", "email"), ("Phone", "phone"), ("Industry", "industry"),
                ("City", "city"), ("Country", "country"), ("Priority", "priority"),
            ]
        elif section == "followups":
            rows = list(self._cache.get("followups") or [])
            label = "Follow-ups"
            cols = [
                ("Title", "title"), ("Type", "activity_type"), ("Related To", "related_name"),
                ("Due Date", "due_at"), ("Status", "status"), ("Notes", "notes"),
            ]
        elif section == "opportunities":
            rows = list(self._cache.get("opportunities") or [])
            label = "Opportunities"
            cols = [
                ("Title", "title"), ("Customer", "customer_name"), ("Stage", "stage"),
                ("Expected Revenue", "expected_revenue"), ("Probability %", "probability"),
                ("Close Date", "expected_close_date"),
            ]
        elif section == "quotations":
            rows = list(self._cache.get("quotations") or [])
            label = "Quotations"
            cols = [
                ("Quote #", "quote_number"), ("Customer", "customer_name"), ("Status", "status"),
                ("Subtotal", "subtotal"), ("Discount %", "discount_pct"), ("Tax %", "tax_pct"),
                ("Total", "total"), ("Valid Until", "valid_until"),
            ]
        elif section == "dashboard":
            s = self._cache.get("summary") or {}
            rows = [
                {"metric": "Total Customers", "value": s.get("total_customers", 0)},
                {"metric": "Total Leads", "value": s.get("total_leads", 0)},
                {"metric": "Pending Enquiries", "value": s.get("pending_enquiries", 0)},
                {"metric": "Total Revenue", "value": s.get("total_revenue", 0)},
                {"metric": "Conversion Rate %", "value": s.get("conversion_rate", 0)},
                {"metric": "Overdue Follow-ups", "value": s.get("overdue_follow_ups", 0)},
            ]
            label = "Dashboard Summary"
            cols = [("Metric", "metric"), ("Value", "value")]
        else:
            await self._send_html(client, token, chat_id, "Unknown export section.")
            return

        data = _build_excel_bytes(label, rows, cols)
        filename = f"{label.lower().replace(' ', '_')}_{stamp}.xlsx"
        await self._send_document_bytes(
            client,
            token,
            chat_id,
            filename,
            data,
            f"📥 {label} · {len(rows)} record(s)",
        )

    async def _send_latest_report(self, client: httpx.AsyncClient, token: str, chat_id: str, user_id: str) -> None:
        db = self._session_factory()
        try:
            report = (
                db.query(ReportRecord)
                .filter(ReportRecord.user_id == user_id)
                .order_by(ReportRecord.created_at.desc())
                .first()
            )
            if not report or not report.file_path:
                await self._send_html(
                    client,
                    token,
                    chat_id,
                    "No generated reports found yet. Run an export in Z-Operator or ask me to extract data.",
                    reply_markup=MAIN_INLINE_MENU,
                )
                return
            path = Path(report.file_path)
            if not path.exists():
                await self._send_html(client, token, chat_id, f"Report <b>{_esc(report.name)}</b> is missing on disk.")
                return
            await self._send_document(
                client,
                token,
                chat_id,
                path,
                f"📄 {report.name} ({report.record_count} records)",
            )
        finally:
            db.close()

    def _render_radar(self) -> tuple[str, dict[str, Any]]:
        leads = list(self._cache.get("leads") or [])
        enquiries = list(self._cache.get("enquiries") or [])
        followups = list(self._cache.get("followups") or [])
        quotations = list(self._cache.get("quotations") or [])
        now = datetime.now(timezone.utc)
        overdue = []
        for f in followups:
            if str(f.get("status") or "") != "Upcoming":
                continue
            due_raw = f.get("due_at")
            if not due_raw:
                continue
            try:
                due_dt = datetime.fromisoformat(str(due_raw).replace("Z", "+00:00"))
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=timezone.utc)
                if due_dt < now:
                    overdue.append(f)
            except ValueError:
                continue
        result = compute_radar_findings(
            leads=leads,
            enquiries=enquiries,
            overdue_followups=overdue,
            quotations=quotations,
            stale_days=7,
            now=now,
        )
        findings = result["findings"]
        if not findings:
            return (
                "<b>✅ Revenue Leak Radar</b>\nNo stale leads, overdue follow-ups, or urgent unassigned enquiries detected.",
                {"inline_keyboard": [[{"text": "🔄 Refresh", "callback_data": "crm:refresh"}, {"text": "🏠 Menu", "callback_data": "crm:menu"}]]},
            )
        sev_icon = {"critical": "🔴", "warning": "🟠", "info": "🔵"}
        lines = [
            "<b>🚨 Revenue Leak Radar (7d+)</b>",
            f"Value at risk: <b>{_money(result['total_amount_at_risk'])}</b> · Alerts: <b>{result['total_alerts']}</b>\n",
        ]
        for f in findings:
            icon = sev_icon.get(f["severity"], "•")
            risk = f" ({_money(f['amount_at_risk'])})" if f["amount_at_risk"] > 0 else ""
            lines.append(f"{icon} <b>{_esc(f['title'])}</b> — {f['count']}{risk}")
            lines.append(f"   <i>{_esc(f['summary'], 110)}</i>")
        kb = {
            "inline_keyboard": [
                [
                    {"text": "⏳ Pending Enquiries", "callback_data": "crm:enquiries:pending"},
                    {"text": "📅 Follow-ups", "callback_data": "crm:followups"},
                ],
                [
                    {"text": "🔄 Refresh", "callback_data": "crm:refresh"},
                    {"text": "🏠 Menu", "callback_data": "crm:menu"},
                ],
            ]
        }
        return "\n".join(lines), kb

    async def _send_pending_approvals(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        user_id: str,
    ) -> None:
        db = self._session_factory()
        try:
            deliveries = (
                db.query(DeliveryLogRecord)
                .filter(
                    DeliveryLogRecord.user_id == user_id,
                    DeliveryLogRecord.approval_status == "pending",
                    DeliveryLogRecord.status == "pending",
                )
                .order_by(DeliveryLogRecord.created_at.desc())
                .limit(5)
                .all()
            )
            approvals = (
                db.query(ApprovalRequestRecord)
                .join(TaskRecord, ApprovalRequestRecord.task_id == TaskRecord.id)
                .filter(
                    TaskRecord.user_id == user_id,
                    ApprovalRequestRecord.status == "pending",
                )
                .order_by(ApprovalRequestRecord.created_at.desc())
                .limit(5)
                .all()
            )
            if not deliveries and not approvals:
                await self._send_html(
                    client,
                    token,
                    chat_id,
                    "<b>✅ Approval Inbox is clear!</b>\nNo pending emails or actions awaiting approval.",
                    reply_markup=MAIN_INLINE_MENU,
                )
                return

            for d in deliveries:
                recips = ", ".join(d.recipients_json or [])
                card = (
                    f"<b>📧 Pending {d.channel.upper()} Delivery</b>\n"
                    f"To: <code>{_esc(recips, 80)}</code>\n"
                    f"Subject: <b>{_esc(d.subject or '—', 80)}</b>\n"
                    f"Preview: <i>{_esc(d.body_preview, 140)}</i>\n"
                    f"Hash: <code>{_esc((d.dedup_key or '')[:12].upper())}</code>"
                )
                kb = {
                    "inline_keyboard": [
                        [
                            {"text": "✅ Approve & Send", "callback_data": f"apv:d:y:{d.id}"},
                            {"text": "❌ Reject", "callback_data": f"apv:d:n:{d.id}"},
                        ]
                    ]
                }
                await self._send_html(client, token, chat_id, card, reply_markup=kb)

            for a in approvals:
                card = (
                    f"<b>🛡️ Pending Action Approval</b>\n"
                    f"Action: <code>{_esc(a.action_type)}</code> ({_esc(a.risk_level)})\n"
                    f"Reason: <i>{_esc(a.reason, 140)}</i>\n"
                    f"Hash: <code>{_esc((a.action_hash or '')[:12].upper())}</code>"
                )
                kb = {
                    "inline_keyboard": [
                        [
                            {"text": "✅ Approve", "callback_data": f"apv:a:y:{a.id}"},
                            {"text": "❌ Reject", "callback_data": f"apv:a:n:{a.id}"},
                        ]
                    ]
                }
                await self._send_html(client, token, chat_id, card, reply_markup=kb)
        finally:
            db.close()

    async def _handle_approval_callback(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        data: str,
        message_id: int | None,
    ) -> None:
        parts = data.split(":")
        if len(parts) != 4:
            return
        _, kind, decision, entity_id = parts
        user_id = _resolve_bot_user_id(self._session_factory)
        db = self._session_factory()
        try:
            if kind == "d":
                rec = db.get(DeliveryLogRecord, entity_id)
                if not rec or rec.user_id != user_id:
                    result_text = "⚠️ Delivery not found or access denied."
                elif rec.approval_status != "pending" or rec.status != "pending":
                    result_text = f"ℹ️ Delivery already processed (status: <code>{_esc(rec.status)}</code>)."
                elif decision == "n":
                    rec.approval_status = "rejected"
                    rec.status = "cancelled"
                    db.commit()
                    result_text = f"❌ <b>Rejected</b> {rec.channel.upper()} to <code>{_esc(', '.join(rec.recipients_json or []))}</code>."
                else:
                    approve_delivery(db, delivery_id=rec.id, user_id=user_id, approval_ref=f"telegram:{chat_id}")
                    sent = execute_delivery(db, delivery_id=rec.id, user_id=user_id, settings=self._settings)
                    if sent.status in {"accepted", "delivered"}:
                        result_text = (
                            f"✅ <b>Sent via {_esc(sent.transport_mode)}!</b>\n"
                            f"To: <code>{_esc(', '.join(sent.recipients_json or []))}</code>\n"
                            f"Subject: {_esc(sent.subject or '—')}"
                        )
                    else:
                        result_text = f"⚠️ Delivery ended with status <code>{_esc(sent.status)}</code>: {_esc(sent.failure_reason or '', 160)}"
            elif kind == "a":
                ap = db.get(ApprovalRequestRecord, entity_id)
                task = db.get(TaskRecord, ap.task_id) if ap else None
                if not ap or not task or task.user_id != user_id:
                    result_text = "⚠️ Approval request not found or access denied."
                elif ap.status != "pending":
                    result_text = f"ℹ️ Approval already decided (status: <code>{_esc(ap.status)}</code>)."
                else:
                    ap.status = "approved" if decision == "y" else "rejected"
                    ap.decided_by = f"telegram:{chat_id}"
                    ap.decided_at = datetime.now(timezone.utc)
                    ap.decision_note = "Decided via Telegram inline button"
                    db.commit()
                    verb = "✅ <b>Approved</b>" if decision == "y" else "❌ <b>Rejected</b>"
                    result_text = f"{verb} action <code>{_esc(ap.action_type)}</code> (task <code>{_esc(ap.task_id[:8])}</code>)."
            else:
                return
        except Exception as exc:
            logger.exception("Telegram approval callback failed")
            result_text = f"❌ Action failed: {_esc(exc, 180)}"
        finally:
            db.close()

        if message_id:
            await self._edit_html(client, token, chat_id, message_id, result_text, reply_markup=MAIN_INLINE_MENU)
        else:
            await self._send_html(client, token, chat_id, result_text, reply_markup=MAIN_INLINE_MENU)

    async def _handle_voice(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        media: dict[str, Any],
    ) -> None:
        sarvam_key = os.getenv("SARVAM_API_KEY", "").strip()
        if not sarvam_key:
            await self._send_html(
                client,
                token,
                chat_id,
                "🎙 Voice commands need <code>SARVAM_API_KEY</code> configured on the server.",
            )
            return
        file_id = str(media.get("file_id") or "").strip()
        if not file_id:
            return
        try:
            meta_resp = await client.get(
                f"https://api.telegram.org/bot{token}/getFile",
                params={"file_id": file_id},
                timeout=15.0,
            )
            meta_resp.raise_for_status()
            file_path = str((meta_resp.json().get("result") or {}).get("file_path") or "")
            if not file_path:
                raise ValueError("Missing Telegram file_path.")
            audio_resp = await client.get(f"https://api.telegram.org/file/bot{token}/{file_path}", timeout=25.0)
            audio_resp.raise_for_status()
            mime_raw = str(media.get("mime_type") or "audio/ogg")
            mime = mime_raw.split(";")[0].strip() or "audio/ogg"
            ext = Path(file_path).suffix or ".ogg"

            stt_resp = await client.post(
                "https://api.sarvam.ai/speech-to-text",
                headers={"api-subscription-key": sarvam_key},
                files={"file": (f"voice{ext}", audio_resp.content, mime)},
                data={"model": "saarika:v2.5", "language_code": "unknown"},
                timeout=30.0,
            )
            if stt_resp.status_code != 200:
                await self._send_html(client, token, chat_id, f"⚠️ Voice transcription failed (HTTP {stt_resp.status_code}).")
                return
            payload = stt_resp.json()
            transcript = str(payload.get("transcript") or "").strip()
            lang = str(payload.get("language_code") or "").strip()
            if not transcript:
                await self._send_html(client, token, chat_id, "🎙 Could not hear any speech — please try again.")
                return
            lang_note = f" ({_esc(lang)})" if lang else ""
            await self._send_html(client, token, chat_id, f"🎙 <b>Heard{lang_note}:</b> <i>\"{_esc(transcript, 240)}\"</i>")
            await self._handle_message(client, token, chat_id, transcript)
        except Exception as exc:
            logger.warning("Telegram voice handling failed: %s", exc)
            await self._send_html(client, token, chat_id, "⚠️ Could not process that voice note right now.")

    # ---- Routing for buttons & messages ----

    async def _dispatch_action(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        action: str,
        message_id: int | None = None,
    ) -> None:
        user_id = _resolve_bot_user_id(self._session_factory)
        if not self._cache and action != "crm:report":
            await self._refresh_cache(client)

        if action == "crm:refresh":
            ok = await self._refresh_cache(client)
            text, kb = self._render_menu()
            prefix = "✅ <b>Live CRM data refreshed!</b>\n\n" if ok else "⚠️ <b>Could not reach Z-CRM on port 8001.</b>\n\n"
            if message_id:
                await self._edit_html(client, token, chat_id, message_id, prefix + text, reply_markup=kb)
            else:
                await self._send_html(client, token, chat_id, prefix + text, reply_markup=kb)
            return

        if action == "crm:report":
            await self._send_latest_report(client, token, chat_id, user_id)
            return

        if action == "crm:approvals":
            await self._send_pending_approvals(client, token, chat_id, user_id)
            return

        if action.startswith("crm:xlsx:"):
            parts = action.split(":")
            section = parts[2] if len(parts) >= 3 else ""
            mode = parts[3] if len(parts) >= 4 else ""
            await self._send_excel_export(client, token, chat_id, section, mode)
            return

        if action == "crm:menu":
            text, kb = self._render_menu()
        elif action == "crm:dashboard":
            text, kb = self._render_dashboard()
        elif action == "crm:radar":
            text, kb = self._render_radar()
        elif action.startswith("crm:enquiries"):
            mode = action.split(":")[2] if action.count(":") >= 2 else "pending"
            text, kb = self._render_enquiries(mode)
        elif action.startswith("crm:leads"):
            mode = action.split(":")[2] if action.count(":") >= 2 else "new"
            text, kb = self._render_leads(mode)
        elif action == "crm:customers":
            text, kb = self._render_customers()
        elif action == "crm:followups":
            text, kb = self._render_followups()
        elif action == "crm:opportunities":
            text, kb = self._render_opportunities()
        elif action == "crm:quotations":
            text, kb = self._render_quotations()
        else:
            text, kb = self._render_menu()

        if message_id:
            await self._edit_html(client, token, chat_id, message_id, text, reply_markup=kb)
        else:
            await self._send_html(client, token, chat_id, text, reply_markup=kb)

    async def _handle_callback(self, client: httpx.AsyncClient, token: str, allowed_chat_id: str, cb: dict[str, Any]) -> None:
        cb_id = str(cb.get("id", ""))
        data = str(cb.get("data", ""))
        msg = cb.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id", "")).strip()
        msg_id = msg.get("message_id")
        if not _is_chat_authorized(chat_id, allowed_chat_id, self._session_factory):
            await self._answer_callback(client, token, cb_id, "Access denied — ask admin to enable your Bot access in Team Contacts.")
            return
        if data.startswith("apv:"):
            await self._answer_callback(client, token, cb_id, "Processing approval…")
            await self._handle_approval_callback(
                client,
                token,
                chat_id,
                data,
                message_id=int(msg_id) if msg_id else None,
            )
            return
        await self._answer_callback(
            client,
            token,
            cb_id,
            "Refreshing…" if data == "crm:refresh" else ("Generating Excel…" if data.startswith("crm:xlsx:") else ""),
        )
        await self._dispatch_action(client, token, chat_id, data, message_id=int(msg_id) if msg_id else None)

    async def _handle_message(self, client: httpx.AsyncClient, token: str, chat_id: str, text: str) -> None:
        raw = text.strip()
        if not raw:
            return
        lower = raw.lower()
        user_id = _resolve_bot_user_id(self._session_factory)

        # Match menu / pinned bottom keyboard buttons for instant pre-loaded response
        if lower in {"/start", "/help", "/menu", "help", "hi", "hello", "menu"}:
            if not self._cache:
                await self._refresh_cache(client)
            menu_text, _ = self._render_menu()
            # Send pinned reply keyboard once via welcome message, plus inline button card
            await self._send_html(client, token, chat_id, "Quick buttons pinned below 👇", reply_markup=MAIN_REPLY_KEYBOARD)
            await self._send_html(client, token, chat_id, menu_text, reply_markup=MAIN_INLINE_MENU)
            return

        button_map = {
            "📊 dashboard": "crm:dashboard",
            "dashboard": "crm:dashboard",
            "🚨 leak radar": "crm:radar",
            "leak radar": "crm:radar",
            "radar": "crm:radar",
            "🛡️ approvals": "crm:approvals",
            "approvals": "crm:approvals",
            "approval": "crm:approvals",
            "⏳ pending enquiries": "crm:enquiries:pending",
            "pending enquiries": "crm:enquiries:pending",
            "show pending enquiries": "crm:enquiries:pending",
            "🔥 new leads": "crm:leads:new",
            "new leads": "crm:leads:new",
            "check for any new leads today": "crm:leads:new",
            "👥 customers": "crm:customers",
            "customers": "crm:customers",
            "list all customers": "crm:customers",
            "📅 follow-ups": "crm:followups",
            "follow-ups": "crm:followups",
            "followups": "crm:followups",
            "💼 opportunities": "crm:opportunities",
            "opportunities": "crm:opportunities",
            "🧾 quotations": "crm:quotations",
            "quotations": "crm:quotations",
            "📄 latest report": "crm:report",
            "/report": "crm:report",
            "🔄 refresh": "crm:refresh",
            "refresh": "crm:refresh",
        }
        if lower in button_map:
            await self._dispatch_action(client, token, chat_id, button_map[lower])
            return

        # Voice/natural phrase shortcuts for instant (<100ms) responses
        if re.search(r"\b(leak|radar|stale|risk|anomal)\b", lower):
            await self._dispatch_action(client, token, chat_id, "crm:radar")
            return
        if re.search(r"\b(pending\s+approval|approvals?|inbox)\b", lower):
            await self._dispatch_action(client, token, chat_id, "crm:approvals")
            return
        if re.search(r"\b(send|get|show)\b.*\blatest\s+report\b", lower):
            await self._send_latest_report(client, token, chat_id, user_id)
            return

        # Fast-path read-only Z-CRM queries straight from the pre-loaded cache (0 LLM tokens, 0 Chromium)!
        if await self._try_answer_from_cache(client, token, chat_id, raw):
            return

        # Custom free-form instruction → run through Z-Operator's browser/planner executor
        await self._send_html(client, token, chat_id, f"⏳ Running custom task: <i>{_esc(raw, 120)}</i>")

        db = self._session_factory()
        task_id = ""
        try:
            resolved_url = resolve_crm_target(raw, None, user_id=user_id, settings=self._settings)
            task = TaskRecord(
                user_id=user_id,
                instruction=raw,
                target_url=resolved_url,
                status="pending",
                max_llm_calls=self._settings.max_llm_calls_per_task,
                max_total_tokens=self._settings.max_total_tokens_per_task,
                checkpoint_json={"source": "telegram"},
            )
            db.add(task)
            db.commit()
            db.refresh(task)
            task_id = task.id
        except Exception as exc:
            logger.exception("Failed creating Telegram task")
            await self._send_html(client, token, chat_id, f"Could not start task: {_esc(exc, 200)}")
            return
        finally:
            db.close()

        try:
            await self._executor.run_task(task_id)
        except Exception as exc:
            logger.exception("Telegram task execution failed: %s", task_id)
            await self._send_html(client, token, chat_id, f"Task failed: {_esc(exc, 200)}")
            return

        db = self._session_factory()
        try:
            task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
            if not task:
                await self._send_html(client, token, chat_id, "Task finished, but could not load result.")
                return

            if task.status in {"needs_clarification", "waiting_clarification"} and task.clarification_question:
                await self._send_html(client, token, chat_id, _esc(task.clarification_question, 500))
                return

            if task.status in {"awaiting_approval", "waiting_approval"}:
                await self._send_html(
                    client,
                    token,
                    chat_id,
                    "⚠️ This action needs your approval in Z-Operator's <b>Approval Inbox</b>.",
                    reply_markup=MAIN_INLINE_MENU,
                )
                return

            if task.status == "failed":
                await self._send_html(client, token, chat_id, f"❌ Failed: {_esc(task.error_message or 'Unknown error', 300)}")
                return

            ext = (
                db.query(ExtractionResultRecord)
                .filter(ExtractionResultRecord.task_id == task.id)
                .order_by(ExtractionResultRecord.extracted_at.desc())
                .first()
            )
            if ext and ext.rows_json:
                rows = ext.rows_json
                cols = ext.columns_json or list(rows[0].keys())
                preview_lines = [f"<b>✅ Done! Found {len(rows)} record(s).</b>\n"]
                for idx, row in enumerate(rows[:6], start=1):
                    vals = [_esc(row.get(c), 28) for c in cols[:3] if row.get(c)]
                    if vals:
                        preview_lines.append(f"<b>{idx}.</b> " + " · ".join(vals))
                if len(rows) > 6:
                    preview_lines.append(f"\n<i>+ {len(rows) - 6} more (see attached Excel).</i>")
                await self._send_html(client, token, chat_id, "\n".join(preview_lines), reply_markup=MAIN_INLINE_MENU)

                try:
                    rep = generate_report_from_task(
                        db,
                        task_id=task.id,
                        user_id=user_id,
                        storage_dir=self._settings.storage_path,
                        name=raw[:48].strip() or "Telegram Report",
                        file_format="xlsx",
                    )
                    rep_path = Path(rep.file_path) if rep.file_path else None
                    if rep_path and rep_path.exists():
                        await self._send_document(client, token, chat_id, rep_path, f"📄 {rep.name} ({rep.record_count} records)")
                except Exception as exc:
                    logger.warning("Could not attach Telegram Excel report: %s", exc)
                return

            await self._send_html(client, token, chat_id, f"✅ Done! Status: <code>{_esc(task.status)}</code>", reply_markup=MAIN_INLINE_MENU)
        finally:
            db.close()

    async def _try_answer_from_cache(
        self,
        client: httpx.AsyncClient,
        token: str,
        chat_id: str,
        raw: str,
    ) -> bool:
        """Answer safe read-only Z-CRM free-text queries straight from memory (0 tokens, 0 browser)."""
        from app.core.exceptions import ValidationFailedError
        from app.extraction.column_filter import apply_column_filters
        from app.extraction.date_filter import apply_relative_date_filter
        from app.extraction.proof_receipt import build_proof_receipt
        from app.productivity.zcrm_direct import (
            _format_entity_rows,
            _rank_rows,
            parse_zcrm_read_query,
        )

        spec = parse_zcrm_read_query(raw, target_url=None, settings=self._settings)
        if spec is None:
            return False
        if spec.clarification_question:
            await self._send_html(client, token, chat_id, _esc(spec.clarification_question, 500))
            return True

        if not self._cache:
            await self._refresh_cache(client)
        cache_key = "followups" if spec.entity == "follow_ups" else spec.entity
        items = list(self._cache.get(cache_key) or [])
        if not items and not self._cache:
            return False

        # Filter in memory identically to Z-CRM REST endpoints.
        if spec.status and spec.entity in ("leads", "enquiries", "quotations"):
            items = [i for i in items if str(i.get("status") or "").lower() == spec.status.lower()]
        if spec.priority and spec.entity in ("leads", "enquiries", "customers"):
            items = [i for i in items if str(i.get("priority") or "").lower() == spec.priority.lower()]
        if spec.stage and spec.entity == "opportunities":
            items = [i for i in items if str(i.get("stage") or "").lower() == spec.stage.lower()]
        if spec.bucket and spec.entity == "follow_ups":
            now_utc = datetime.now(timezone.utc)
            if spec.bucket == "overdue":
                overdue_items = []
                for f in items:
                    if str(f.get("status") or "") != "Upcoming" or not f.get("due_at"):
                        continue
                    try:
                        due_dt = datetime.fromisoformat(str(f["due_at"]).replace("Z", "+00:00"))
                        if due_dt.tzinfo is None:
                            due_dt = due_dt.replace(tzinfo=timezone.utc)
                        if due_dt < now_utc:
                            overdue_items.append(f)
                    except ValueError:
                        continue
                items = overdue_items
            else:
                items = [i for i in items if str(i.get("status") or "").lower() == spec.bucket.lower()]
        if spec.search_q:
            q_low = spec.search_q.lower()
            items = [i for i in items if any(q_low in str(v or "").lower() for v in i.values())]

        cols, rows = _format_entity_rows(spec.entity, items)
        meta: dict[str, Any] = {"entity": spec.entity, "execution_mode": "telegram_instant_cache"}
        if spec.status:
            meta["status_filter"] = spec.status
        if spec.priority:
            meta["priority_filter"] = spec.priority
        if spec.stage:
            meta["stage_filter"] = spec.stage
        if spec.bucket:
            meta["bucket_filter"] = spec.bucket
        if spec.search_q:
            meta["search_q"] = spec.search_q

        try:
            if spec.date_filter:
                rows, df_meta = apply_relative_date_filter(
                    columns=cols,
                    rows=rows,
                    date_filter=spec.date_filter,
                    column_hint=spec.date_column,
                    pagination_complete=True,
                )
                meta["date_filter"] = df_meta
            if spec.column_filters:
                rows, cf_meta = apply_column_filters(
                    columns=cols,
                    rows=rows,
                    filters=spec.column_filters,
                    pagination_complete=True,
                )
                meta["column_filter"] = cf_meta
            if spec.rank_limit is not None:
                rows, rk_meta = _rank_rows(spec.entity, cols, rows, spec.rank_limit, spec.rank_reverse)
                meta.update(rk_meta)
        except ValidationFailedError as exc:
            await self._send_html(client, token, chat_id, f"⚠️ {_esc(exc.message, 300)}")
            return True

        receipt = build_proof_receipt(
            source_url=f"{self._zcrm_base()}/api/{spec.entity.replace('_', '-')}",
            columns=cols,
            rows=rows,
            raw_row_count=len(items),
            deduped_row_count=len(rows),
            count_verified=True,
            execution_mode="telegram_instant_cache",
            metadata=meta,
        )

        title = spec.entity.replace("_", " ").title()
        filters_desc = "; ".join(receipt.get("filters_applied") or [])
        header = f"<b>⚡ {title} ({len(rows)})</b>"
        if filters_desc:
            header += f"\n<i>Filter: {_esc(filters_desc, 140)}</i>"

        lines = [header, ""]
        if not rows:
            lines.append("No matching records found.")
        else:
            for idx, r in enumerate(rows[:8], start=1):
                parts = [_esc(r.get(c), 30) for c in cols[1:4] if r.get(c) not in (None, "", "—")]
                if not parts:
                    parts = [_esc(r.get(c), 30) for c in cols[:3] if r.get(c) not in (None, "", "—")]
                val_col = next((c for c in ("VALUE", "TOTAL", "CREATED", "DUE") if r.get(c) not in (None, "", "—")), None)
                tail = f" · <code>{_esc(r[val_col], 20)}</code>" if val_col else ""
                lines.append(f"<b>{idx}.</b> " + " · ".join(parts) + tail)
            if len(rows) > 8:
                lines.append(f"\n<i>+ {len(rows) - 8} more (see attached Excel).</i>")

        lines.append(
            f"\n<i>⚡ 0 LLM tokens · 100% deterministic · Proof {_esc(receipt['receipt_id'])}</i>"
        )
        await self._send_html(client, token, chat_id, "\n".join(lines), reply_markup=MAIN_INLINE_MENU)

        if rows:
            stamp = datetime.now().strftime("%Y%m%d_%H%M")
            excel_bytes = _build_excel_bytes(title, rows, [(c, c) for c in cols])
            fname = f"{spec.entity}_{stamp}.xlsx"
            await self._send_document_bytes(
                client,
                token,
                chat_id,
                fname,
                excel_bytes,
                f"📄 {title} ({len(rows)} rows) · Proof {receipt['receipt_id']} · 0 LLM tokens",
            )
        return True

    async def _run_loop(self, token: str, allowed_chat_id: str) -> None:
        base = f"https://api.telegram.org/bot{token}"
        async with httpx.AsyncClient() as client:
            # Pre-load CRM cache immediately on startup so the very first tap is instant!
            await self._refresh_cache(client)

            # Skip any stale queued updates from before startup.
            try:
                init_resp = await client.get(f"{base}/getUpdates", params={"offset": -1, "timeout": 0}, timeout=15.0)
                if init_resp.status_code == 200:
                    results = init_resp.json().get("result") or []
                    if results:
                        self._offset = int(results[-1]["update_id"]) + 1
            except Exception as exc:
                logger.warning("Telegram initial offset sync failed: %s", exc)

            while not self._stop_event.is_set():
                try:
                    params: dict[str, Any] = {"timeout": 25, "allowed_updates": ["message", "callback_query"]}
                    if self._offset is not None:
                        params["offset"] = self._offset
                    resp = await client.get(f"{base}/getUpdates", params=params, timeout=35.0)
                    if resp.status_code != 200:
                        await asyncio.sleep(3)
                        continue
                    updates = resp.json().get("result") or []
                    for upd in updates:
                        upd_id = int(upd["update_id"])
                        self._offset = upd_id + 1
                        if "callback_query" in upd:
                            await self._handle_callback(client, token, allowed_chat_id, upd["callback_query"])
                            continue
                        msg = upd.get("message") or upd.get("edited_message")
                        if not msg:
                            continue
                        sender_chat_id = str((msg.get("chat") or {}).get("id", "")).strip()
                        if not _is_chat_authorized(sender_chat_id, allowed_chat_id, self._session_factory):
                            logger.debug("Ignoring Telegram message from unauthorized chat_id=%s", sender_chat_id)
                            continue
                        voice = msg.get("voice") or msg.get("audio")
                        if isinstance(voice, dict) and voice.get("file_id"):
                            await self._handle_voice(client, token, sender_chat_id, voice)
                            continue
                        text = msg.get("text")
                        if isinstance(text, str) and text.strip():
                            await self._handle_message(client, token, sender_chat_id, text)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.warning("Telegram polling error: %s", exc)
                    await asyncio.sleep(3)
