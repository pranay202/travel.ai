"""The sender: takes due messages from the outbox and delivers them by email (SMTP) or Telegram (Bot API).

Runs as background tasks inside the voice-gateway process (voice_gateway.main lifespan) when SMTP_HOST or
TELEGRAM_BOT_TOKEN is set, or standalone with `travel-core courier`. The traveller web app runs a second one for email
only, so web bookings are confirmed even while the phone gateway is down (claim_due shares the outbox safely). It
never runs on the audio path: SMTP runs in a worker thread (asyncio.to_thread) and Telegram calls are plain async
HTTP, so a slow mail server cannot stall a call (CONSTRAINTS #5).

Delivery is at-least-once: a message is leased (store.claim_due) before sending and marked sent after; if the process
dies in between, the lease expires and it is sent again. Every send re-checks scope (store.check_scope) and the
allowlist first.

Secrets: the Telegram token is part of every Bot API URL, and httpx logs request URLs at INFO, so httpx's loggers are
held at WARNING and errors are recorded by type only, never by message (which can hold the URL or an address).
"""

import asyncio
import logging
import os
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Protocol

import asyncpg
import httpx

from ..db import tenant_tx
from . import store

log = logging.getLogger(__name__)
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

OUTBOX_INTERVAL_S = 2.0
TELEGRAM_POLL_S = 25
TELEGRAM_CHUNK = 3500  # Bot API limit is 4096 characters per message
HELP = ("Hi, I'm Dora's Telegram channel. To connect, open the link from your confirmation email. "
        "Send /stop to stop messages.")  # fmt: skip
LINK_FAILED = "This link is not valid any more. Ask Dora for a new one on your next call."
LINKED = "Connected. Your trip details and call transcripts will arrive here. Send /stop at any time to stop them."
STOPPED = "Done. You will get no more messages here."


class EmailSender(Protocol):
    async def send(self, to: str, subject: str, body: str) -> None: ...


class SmtpSender:
    """Plain-text mail only: nothing a transcript contains can turn into markup or a link in the mail client."""

    def __init__(self, host: str, port: int, user: str, password: str, sender: str):
        self.host, self.port, self.user, self.password, self.sender = host, port, user, password, sender

    async def send(self, to: str, subject: str, body: str) -> None:
        await asyncio.to_thread(self._send, to, subject, body)

    def _send(self, to: str, subject: str, body: str) -> None:
        msg = EmailMessage()  # builds and folds headers itself: no raw header strings, no injection
        msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
        msg.set_content(body)
        context = ssl.create_default_context()
        if self.port == 465:
            with smtplib.SMTP_SSL(self.host, self.port, timeout=20, context=context) as smtp:
                smtp.login(self.user, self.password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=20) as smtp:
                smtp.starttls(context=context)
                smtp.login(self.user, self.password)
                smtp.send_message(msg)


class TelegramApi:
    def __init__(self, token: str, client: httpx.AsyncClient | None = None):
        self._base = f"https://api.telegram.org/bot{token}"
        self._client = client or httpx.AsyncClient(timeout=TELEGRAM_POLL_S + 10)

    async def get_updates(self, offset: int | None) -> list[dict]:
        params = {"timeout": TELEGRAM_POLL_S, "allowed_updates": '["message"]'}
        if offset is not None:
            params["offset"] = offset
        res = await self._client.get(f"{self._base}/getUpdates", params=params)
        res.raise_for_status()
        return res.json().get("result", [])

    async def send(self, chat_id: int, text: str) -> None:
        for start in range(0, max(len(text), 1), TELEGRAM_CHUNK):
            # No parse_mode: the text is shown as typed, so nothing in a transcript becomes markup.
            res = await self._client.post(f"{self._base}/sendMessage",
                                          json={"chat_id": chat_id, "text": text[start:start + TELEGRAM_CHUNK],
                                                "disable_web_page_preview": True})  # fmt: skip
            res.raise_for_status()


@dataclass
class Allowlist:
    """Empty = everyone. Otherwise exact addresses and '@domain' entries; applies to email only (a Telegram chat
    only exists because its owner opened our bot)."""

    entries: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def parse(cls, raw: str | None) -> "Allowlist":
        return cls(frozenset(e.strip().lower() for e in (raw or "").split(",") if e.strip()))

    def allows(self, address: str) -> bool:
        if not self.entries:
            return True
        address = address.lower()
        return address in self.entries or "@" + address.rpartition("@")[2] in self.entries


class Courier:
    def __init__(self, pool: asyncpg.Pool, tenant_id: str, email: EmailSender | None, telegram: TelegramApi | None,
                 allowlist: Allowlist | None = None, only: str | None = None):  # fmt: skip
        """only: 'email' makes this courier leave Telegram messages for the one that polls Telegram (the Bot API
        allows a single poller, so just one process may have it)."""
        self.pool, self.tenant_id = pool, tenant_id
        self.email, self.telegram = email, telegram
        self.allowlist = allowlist or Allowlist()
        self._only = only
        self._offset: int | None = None

    # --- outbox ---

    async def send_due(self) -> int:
        """One pass over due messages. Returns how many were delivered."""
        async with tenant_tx(self.pool, self.tenant_id) as conn:
            batch = await store.claim_due(conn, channel=self._only)
        sent = 0
        for item in batch:
            message, contact = item["message"], item["contact"]
            reason = store.check_scope(message, contact) or self._channel_problem(contact)
            if reason:
                async with tenant_tx(self.pool, self.tenant_id) as conn:
                    await store.mark_suppressed(conn, message["message_id"], reason)
                continue
            try:
                if contact["channel"] == "email":
                    await self.email.send(contact["address"], message["subject"], message["body"])
                else:
                    await self.telegram.send(contact["telegram_chat_id"], f"{message['subject']}\n\n{message['body']}")
            except Exception as e:  # recorded by type only: messages can hold the bot URL or an address
                log.warning("delivery of %s failed: %s", message["message_id"], type(e).__name__)
                async with tenant_tx(self.pool, self.tenant_id) as conn:
                    await store.mark_failed(conn, message["message_id"], message["attempts"], type(e).__name__)
                continue
            async with tenant_tx(self.pool, self.tenant_id) as conn:
                await store.mark_sent(conn, message["message_id"])
            sent += 1
        return sent

    def _channel_problem(self, contact: dict) -> str | None:
        if contact["channel"] == "email":
            if self.email is None:
                return "email_not_configured"
            if not self.allowlist.allows(contact["address"]):
                return "not_allowlisted"
        elif self.telegram is None:
            return "telegram_not_configured"
        return None

    # --- Telegram ---

    async def poll_telegram(self) -> int:
        """One long poll. Returns updates handled."""
        updates = await self.telegram.get_updates(self._offset)
        for update in updates:
            self._offset = update["update_id"] + 1
            try:
                await self.handle_update(update)
            except Exception as e:
                log.warning("telegram update failed: %s", type(e).__name__)
        return len(updates)

    async def handle_update(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat = msg.get("chat") or {}
        text = (msg.get("text") or "").strip()
        # Private chats only: a link pasted into a group would otherwise send trips to everyone in it.
        if chat.get("type") != "private" or not isinstance(chat.get("id"), int):
            return
        chat_id = chat["id"]
        command, _, payload = text.partition(" ")
        command = command.split("@")[0].lower()
        if command == "/start" and payload.strip():
            async with tenant_tx(self.pool, self.tenant_id) as conn:
                linked = await store.link_chat(conn, payload.strip(), chat_id)
                if linked:
                    trip = await store.trip_of_conversation(conn, linked["added_conversation_id"])
                    if trip:
                        await store.enqueue_trip_summary(conn, self.tenant_id, linked["contact_id"],
                                                         linked["customer_id"], trip,
                                                         f"trip:tglink:{linked['contact_id']}")  # fmt: skip
            await self.telegram.send(chat_id, LINKED if linked else LINK_FAILED)
        elif command == "/stop":
            async with tenant_tx(self.pool, self.tenant_id) as conn:
                await store.revoke_chat(conn, chat_id)
            await self.telegram.send(chat_id, STOPPED)
        else:
            await self.telegram.send(chat_id, HELP)

    # --- loops ---

    async def run(self) -> None:
        tasks = [asyncio.create_task(self._outbox_loop())]
        if self.telegram is not None:
            tasks.append(asyncio.create_task(self._telegram_loop()))
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                t.cancel()

    async def _outbox_loop(self) -> None:
        while True:
            try:
                await self.send_due()
            except Exception as e:
                log.warning("outbox pass failed: %s", type(e).__name__)
            await asyncio.sleep(OUTBOX_INTERVAL_S)

    async def _telegram_loop(self) -> None:
        while True:
            try:
                await self.poll_telegram()
            except Exception as e:
                log.warning("telegram poll failed: %s", type(e).__name__)
                await asyncio.sleep(5)


def smtp_from_env() -> SmtpSender | None:
    if not (host := os.environ.get("SMTP_HOST")):
        return None
    sender = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER", "")
    if not parseaddr(sender)[1]:
        raise ValueError("SMTP_FROM must be an address, e.g. 'Dora <dora@example.com>'")
    return SmtpSender(host, int(os.environ.get("SMTP_PORT", "465")), os.environ.get("SMTP_USER", ""),
                      os.environ.get("SMTP_PASS", ""), sender)  # fmt: skip


def from_env(pool: asyncpg.Pool, tenant_id: str) -> Courier | None:
    """None when neither SMTP nor Telegram is configured (nothing to deliver with; messages stay queued)."""
    email = smtp_from_env()
    telegram = TelegramApi(token) if (token := os.environ.get("TELEGRAM_BOT_TOKEN")) else None
    if email is None and telegram is None:
        return None
    return Courier(pool, tenant_id, email, telegram, Allowlist.parse(os.environ.get("DELIVERY_ALLOWLIST")))
