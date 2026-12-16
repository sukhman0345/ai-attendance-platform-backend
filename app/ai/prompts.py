"""Builds the chatbot's prompts from the files in prompts/ (see app/core/prompts.py).
No prompt text lives here: edit the Markdown files instead."""

from app.core.config import settings
from app.core.prompts import load_prompt
from app.core.security import Actor
from app.services import rules


def chat_system_prompt(actor: Actor) -> str:
    threshold = f"{rules.LOW_ATTENDANCE_THRESHOLD:.0f}"
    if actor.is_admin:
        role_rules = load_prompt(
            "chat_role_admin", threshold=threshold, fees_and_payments=load_prompt("chat_fees_and_payments"),
            parent_email_guide=load_prompt("parent_email_writing", school_name=settings.school_name))
    else:
        role_rules = load_prompt("chat_role_teacher", threshold=threshold)
    return load_prompt(
        "chat_assistant",
        role_desc="school administrators" if actor.is_admin else "teachers",
        today=f"{rules.today():%A, %d %B %Y}", year=rules.ACADEMIC_YEAR, user_id=actor.user_id,
        role=actor.role.value, threshold=threshold, school_name=settings.school_name, role_rules=role_rules,
        conversation_style=load_prompt("chat_conversation_style"),
        platform_scope=load_prompt("chat_platform_scope", platform_overview=load_prompt("platform_overview")),
    )


def tool_limit_reached() -> str:
    return load_prompt("chat_tool_limit_reached")


def write_pending_note() -> str:
    return load_prompt("chat_write_pending_note")


def history_summary_request() -> str:
    return load_prompt("chat_history_summary")


def earlier_conversation(summary: str) -> str:
    return load_prompt("chat_earlier_conversation", summary=summary)


def check_prompts() -> None:
    """Render every prompt once at startup, so a missing file or placeholder fails fast."""
    from app.core.security import Role

    for role in (Role.ADMIN, Role.TEACHER):
        chat_system_prompt(Actor(user_id="startup-check", role=role))
    earlier_conversation("startup check")
    for name in ("chat_history_summary", "chat_tool_limit_reached", "chat_write_pending_note",
                 "mcp_server_instructions", "mcp_write_tool_note", "mcp_write_pending_note", "email_mcp_server_instructions"):
        load_prompt(name)
