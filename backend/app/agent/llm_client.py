from __future__ import annotations

import logging
import re
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Minimal OpenAI-compatible tool schemas used when a real LLM is active.
AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "update_lead_info",
            "description": "Save caller's name, email, requirement, or preferred language.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "email": {"type": "string"},
                    "requirement": {"type": "string"},
                    "preferred_language": {"type": "string", "enum": ["en-IN", "te-IN", "hi-IN"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": "Check real Google Calendar + CRM availability and return 2-3 open slots.",
            "parameters": {
                "type": "object",
                "properties": {
                    "preferred_date": {"type": "string", "description": "YYYY-MM-DD in IST"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_readback",
            "description": "Select one offered slot (1-indexed) and ask the caller to confirm date, time, and email.",
            "parameters": {
                "type": "object",
                "properties": {
                    "slot_index": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["slot_index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_booking",
            "description": "Book the slot ONLY after the caller explicitly says YES to the readback.",
            "parameters": {
                "type": "object",
                "properties": {
                    "caller_said_yes": {"type": "boolean"},
                },
                "required": ["caller_said_yes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transfer_to_human",
            "description": "Transfer the call to a human staff member.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"},
                },
            },
        },
    },
]


def detect_language(text: str, current: str = "en-IN") -> str:
    if re.search(r"[\u0C00-\u0C7F]", text):
        return "te-IN"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi-IN"
    if re.search(r"[A-Za-z]", text):
        return "en-IN"
    return current


def get_llm_client_and_model():
    """Return (AsyncOpenAI client, model_name) or (None, None) if no key configured."""
    settings = get_settings()
    if settings.llm_provider == "groq" and settings.groq_api_key:
        from openai import AsyncOpenAI

        return (
            AsyncOpenAI(api_key=settings.groq_api_key, base_url="https://api.groq.com/openai/v1"),
            settings.groq_model,
        )
    key = settings.llm_api_key or (settings.sarvam_api_key if settings.llm_provider == "sarvam" else "")
    if key:
        from openai import AsyncOpenAI

        return AsyncOpenAI(api_key=key, base_url=settings.llm_base_url), settings.llm_model
    return None, None
