"""Database and demo tools: `travel-core {migrate,seed,cancel-flight,chat}` (or python -m travel_core.cli).

The only place the schema is applied and demo data is reset; the two apps never migrate or seed on their own.
"""

import argparse
import asyncio
import contextlib
import getpass
import logging
import os
import sys

import asyncpg

from . import access, demo_history
from .db import create_pool, migrate, platform_tenant
from .delivery import courier
from .env import load_env
from .tools.gateway import Handoff, ToolGateway
from .travel.backend import TravelError
from .travel.mock import MockTravelBackend
from .voice.session import Handlers, VoiceAgentError, VoiceAgentSession
from .voice.settings import build_settings


async def chat(pool: asyncpg.Pool, tenant_id: str, direction: str) -> None:
    """Type to the live agent. Uses Deepgram credit; replies are printed, their audio is discarded."""
    api_key = os.environ.get("DEEPGRAM_API_KEY")
    if not api_key:
        sys.exit("Set DEEPGRAM_API_KEY in the repository's .env or the environment.")

    async def show(role: str, text: str) -> None:
        if role == "assistant":
            print(f"agent> {text}")

    async def handoff(h: Handoff) -> None:
        print(f"[transfer to a person] {h.reason}: {h.summary}")

    conversation = await ToolGateway(pool, MockTravelBackend(pool)).start_conversation(tenant_id, direction, handoff)
    session = VoiceAgentSession(
        api_key, build_settings(conversation.tenant, direction), conversation, Handlers(on_transcript=show)
    )
    failed = True  # until the session ends cleanly; the call record says "failed" otherwise
    try:
        await session.start()
        print("Connected. Type as the caller; Ctrl-D ends the call.")
        running = asyncio.create_task(session.run())
        reader = asyncio.StreamReader()
        await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
        try:
            while not running.done():
                typing = asyncio.create_task(reader.readline())
                await asyncio.wait({typing, running}, return_when=asyncio.FIRST_COMPLETED)
                if not typing.done():
                    typing.cancel()
                    break
                if not typing.result():
                    break
                if line := typing.result().decode().strip():
                    await session.send_text(line)
        finally:
            await session.close()
            await running
        failed = False
    finally:
        await conversation.close(failed=failed)


async def main() -> None:
    parser = argparse.ArgumentParser(prog="travel-core")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or update the tables")
    seed = commands.add_parser("seed", help="reset the demo tenants' travel data")
    seed.add_argument("--history", action="store_true", help="also write 60 days of demo calls for the console")
    seed.add_argument("--random-seed", type=int, default=None, help="for --history (default: today's date)")
    cancel = commands.add_parser("cancel-flight", help="disrupt a flight and list who to call")
    cancel.add_argument("tenant")
    cancel.add_argument("flight_id")
    cancel.add_argument("--reason", default="crew availability")
    talk = commands.add_parser("chat", help="type to the live agent (uses Deepgram credit)")
    talk.add_argument("tenant", nargs="?", default="platform", help="default: platform (Dora, the only agent)")
    talk.add_argument("--direction", choices=["inbound", "outbound", "browser"], default="inbound")
    users = commands.add_parser("console-user", help="console logins (platform admin, tenant users)")
    users.add_argument("action", choices=["add", "disable", "enable", "password", "list"])
    users.add_argument("--email")
    users.add_argument("--name", default="")
    users.add_argument("--role", choices=list(access.ROLES))
    users.add_argument("--tenant", help="platform admin: the platform account; tenant user: their supplier id")
    commands.add_parser("courier", help="send queued traveller emails / Telegram messages (Ctrl-C stops)")
    args = parser.parse_args()

    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        sys.exit("Set DATABASE_URL in the repository's .env (copy .env.example) or the environment.")
    async with await create_pool(dsn) as pool:
        backend = MockTravelBackend(pool)
        match args.command:
            case "migrate":
                print("applied:", ", ".join(await migrate(pool)) or "nothing new")
            case "seed":
                await backend.seed()
                print("demo data reset")
                if args.history:
                    print("demo history:", await demo_history.generate(pool, args.random_seed))
            case "cancel-flight":
                references = await backend.cancel_flight(args.tenant, args.flight_id, args.reason)
                print("travellers to call:", ", ".join(references) or "none")
            case "chat":
                await chat(pool, args.tenant, args.direction)
            case "console-user":
                await console_user(pool, args)
            case "courier":
                sender = courier.from_env(pool, await platform_tenant(pool) or "platform")
                if sender is None:
                    sys.exit("Set SMTP_HOST (and SMTP_USER / SMTP_PASS / SMTP_FROM) or TELEGRAM_BOT_TOKEN in .env.")
                print(f"courier running: email={sender.email is not None} telegram={sender.telegram is not None}")
                await sender.run()


async def console_user(pool: asyncpg.Pool, args) -> None:
    """Passwords come from CONSOLE_USER_PASSWORD (scripts) or a hidden prompt; never from a command-line argument,
    which would land in shell history and the process list."""
    if args.action == "list":
        for u in await access.list_users(pool):
            print(f"{u['email']:<36} {u['role']:<15} {u['tenant_id']:<12} {'active' if u['active'] else 'disabled'}")
        return
    if not args.email:
        sys.exit("--email is required")
    if args.action in ("disable", "enable"):
        found = await access.set_active(pool, args.email, args.action == "enable")
        print(f"{args.action}d" if found else "no such user")
        return
    password = os.environ.get("CONSOLE_USER_PASSWORD") or getpass.getpass("Password (12+ characters): ")
    try:
        if args.action == "password":
            print("password changed" if await access.set_password(pool, args.email, password) else "no such user")
            return
        if not args.role or not args.tenant:
            sys.exit("--role and --tenant are required to add a user")
        await access.create_user(pool, args.email, password, args.role, args.tenant, args.name)
        print(f"added {args.email.lower()} as {args.role} of {args.tenant}")
    except (ValueError, asyncpg.PostgresError) as e:
        sys.exit(f"error: {e}")


def run() -> None:
    """Console-script entry point (`travel-core` in pyproject)."""
    load_env()  # DATABASE_URL and DEEPGRAM_API_KEY from the workspace .env
    logging.basicConfig(level=logging.WARNING)
    with contextlib.suppress(KeyboardInterrupt):
        try:
            asyncio.run(main())
        except (TravelError, VoiceAgentError, LookupError) as e:
            sys.exit(f"error: {e}")


if __name__ == "__main__":
    run()
