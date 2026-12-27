"""Small shared objects that connect the chat service, the agent and its tools."""

from contextvars import ContextVar
from dataclasses import dataclass, field

# The session of the request being handled. Tools read it, so the model never decides who the patient is.
current_session = ContextVar("current_session", default=None)


@dataclass
class AgentResult:
    answer: str
    actions: set = field(default_factory=set)  # {"booked", "rescheduled", "cancelled"} that really happened
    trace: list = field(default_factory=list)  # tool calls and results, for debugging

    intent: str | None = None
