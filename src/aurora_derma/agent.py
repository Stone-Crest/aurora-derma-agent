"""The agent loop: the model decides which tools to call, Python runs them, the results go back to the model."""

import json
import logging
import threading
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from . import config
from .clinic import CLINIC_PHONE, now_ist, reset_clock, set_clock
from .prompts import build_system_prompt
from .runtime import AgentResult, current_session
from .tools import TOOLS, TOOLS_BY_NAME


@tool
def start_request(operation: Literal["book", "move", "cancel"]) -> dict:
    """Open a guided appointment flow. Never writes a booking or sends a code."""
    return {"operation": operation}


MAX_TOOL_ROUNDS = 6
FALLBACK_MESSAGE = (
    "I'm having trouble responding right now. Please try again in a moment, "
    f"or call the clinic on {CLINIC_PHONE}."
)

_llm = None
_llm_lock = threading.Lock()


def _get_llm():
    global _llm
    with _llm_lock:
        if _llm is None:
            _llm = ChatOpenAI(model=config.CHAT_MODEL, timeout=12, max_retries=0).bind_tools(
                [*TOOLS, start_request]
            )
        return _llm


def normalize_content(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and "text" in part:
                parts.append(part["text"])
        return "".join(parts)
    return str(content) if content is not None else ""


def history_to_messages(history):
    messages = []
    for turn in history or []:
        role, content = turn.get("role"), normalize_content(turn.get("content", ""))
        if role == "user":
            messages.append(HumanMessage(content=content))
        elif role == "assistant":
            messages.append(AIMessage(content=content))
    return messages


def run_tool(call):
    fn = TOOLS_BY_NAME.get(call["name"])
    if fn is None:
        return {"error": f"Unknown tool '{call['name']}'."}
    try:
        result = fn.invoke(call["args"])
    except ValueError:  # bad input (also covers argument validation errors)
        return {"error": "Invalid input. Please check the requested date, visit and doctor."}
    except Exception as e:
        print(f"Tool {call['name']} failed: {type(e).__name__}")
        return {
            "error": "That didn't work because of a system problem. Offer to try again or give the clinic phone number."
        }
    return result if isinstance(result, dict) else {"result": result}


def run_agent(question, history, session, now=None):
    """Returns an AgentResult. Pass now=datetime(..., tzinfo=IST) to simulate a date for the prompt and all tools."""
    clock_token = set_clock(now) if now else None
    session_token = current_session.set(session)
    try:
        return _run(question, history, session)
    finally:
        current_session.reset(session_token)
        if clock_token is not None:
            reset_clock(clock_token)


def _run(question, history, session):
    now = now_ist()
    messages = [
        SystemMessage(content=build_system_prompt(now, session)),
        *history_to_messages(history),
        HumanMessage(content=question),
    ]
    trace, actions = [], set()

    for _ in range(MAX_TOOL_ROUNDS):
        try:
            response = _get_llm().invoke(messages)
        except Exception as e:
            print(f"LLM call failed: {type(e).__name__}")
            return AgentResult(FALLBACK_MESSAGE, actions, trace)
        usage = getattr(response, "usage_metadata", None) or {}
        logging.getLogger("uvicorn.error").info(
            "AI tokens in=%s out=%s", usage.get("input_tokens"), usage.get("output_tokens")
        )
        messages.append(response)

        if not response.tool_calls:
            answer = normalize_content(response.content).strip() or FALLBACK_MESSAGE
            return AgentResult(answer, actions, trace)

        for call in response.tool_calls:
            if call["name"] == "start_request":
                return AgentResult("", intent=call["args"].get("operation"))
            result = run_tool(call)
            trace.append({"tool": call["name"], "args": call["args"], "result": result})
            messages.append(
                ToolMessage(content=json.dumps(result, ensure_ascii=False), tool_call_id=call["id"])
            )

    return AgentResult(
        "Sorry, that took longer than expected. Could you say that again, "
        f"or call the clinic on {CLINIC_PHONE}?",
        actions,
        trace,
    )
