"""Per-turn context tools read without receiving it as an argument.

Some tools need to record what was asked for in the user's own words. That
cannot be a tool parameter: a parameter is filled in by the model, so the value
would be a paraphrase of what the model decided the user meant, which is exactly
the thing a record is supposed to preserve independently.

A ``ContextVar`` is used rather than instance state because tools are singletons
shared across sessions — anything stored on the tool object would leak between
concurrent conversations.
"""

from __future__ import annotations

import contextvars

#: The user message that started the current turn.
#:
#: Set once per turn in ``Agent._run_bound``, read by tools that persist a job.
#: Empty outside a turn (CLI runs, tests, background workers), and callers must
#: treat empty as "not recorded" rather than "the user said nothing".
_current_user_message: contextvars.ContextVar[str] = contextvars.ContextVar(
    "current_user_message", default=""
)


def set_current_user_message(text: str) -> None:
    """Record the message that started this turn.

    Args:
        text: The message as the user typed it, untrimmed.
    """
    _current_user_message.set(text or "")


def current_user_message() -> str:
    """The current turn's user message.

    Returns:
        The message text, or an empty string outside a turn.
    """
    return _current_user_message.get()
