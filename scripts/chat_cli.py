"""Talk to the chatbot from the terminal, using the real AI provider from .env.

Usage (venv active, from the backend root):
    python scripts/chat_cli.py                     # as admin
    python scripts/chat_cli.py --role teacher --user T009
    python scripts/chat_cli.py --sandbox           # work on a temporary copy of the CSVs

Proposed changes are shown with an action ID; type  /yes <id>  or  /no <id>.
Type /tools to see the tool calls of the last answer, /quit to exit.
"""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ai.agent import ChatAgent  # noqa: E402
from app.ai.llm import build_llm  # noqa: E402
from app.ai.memory import ConversationStore  # noqa: E402
from app.ai.schemas import ChatRequest, ConfirmRequest  # noqa: E402
from app.ai.tools.definitions import build_registry  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.exceptions import AppError  # noqa: E402
from app.core.security import Actor, Role  # noqa: E402
from app.services.container import build_services  # noqa: E402
from scripts.sandbox import use_sandbox  # noqa: E402


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", choices=["admin", "teacher"], default="admin")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--sandbox", action="store_true", help="use a temporary copy of the CSV files")
    opts = ap.parse_args()

    if opts.sandbox:
        tmp = use_sandbox(settings, "school_csv_")
        print(f"Sandbox data: {tmp}")
    else:
        where = "the PostgreSQL database" if settings.data_backend == "database" else settings.csv_data_path
        print(f"Data: {where} (LIVE: confirmed changes are saved; use --sandbox to try things out)")

    services = build_services(settings)
    await services.repos.load_all()
    llm = build_llm(settings)
    agent = ChatAgent(lambda: llm, services, build_registry(), ConversationStore(), settings.ai_max_tool_iterations)
    actor = Actor(user_id=opts.user.upper() if opts.role == "teacher" else opts.user, role=Role(opts.role))
    print(f"Model: {settings.ai_provider}/{settings.ai_model} | you are {actor.user_id} ({actor.role.value})\n")

    conversation_id, last_tools = None, []
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        try:
            if text in ("/quit", "/exit"):
                break
            if text == "/tools":
                for t in last_tools:
                    print(f"  {'ok ' if t.ok else 'ERR'} {t.name}({t.arguments}) {t.error or ''}")
                continue
            if text.startswith(("/yes ", "/no ")):
                cmd, action_id = text.split(maxsplit=1)
                r = await agent.confirm(ConfirmRequest(conversation_id=conversation_id, action_id=action_id,
                                                       approve=cmd == "/yes"), actor)
                print(f"[{r.status}] {r.message}\n")
                continue
            resp = await agent.chat(ChatRequest(message=text, conversation_id=conversation_id), actor)
            conversation_id, last_tools = resp.conversation_id, resp.tools_used
            print(f"\nassistant> {resp.reply}")
            if resp.tools_used:
                print(f"  (tools: {', '.join(t.name for t in resp.tools_used)})")
            for a in resp.pending_actions:
                print(f"  PENDING {a.action_id}: {a.summary}\n    -> /yes {a.action_id}   or   /no {a.action_id}")
            print()
        except AppError as exc:
            print(f"[error] {exc.message}\n")


if __name__ == "__main__":
    asyncio.run(main())
