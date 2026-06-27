#!/usr/bin/env python3
"""
butler_schemas.py - Strict validation layer for agent decisions.

Uses dataclasses + manual validation (no pydantic dependency required), so
this module works identically whether called from butler_cli.py (system
python3) or from the MCP server (venv python3 with pydantic available).

Any object coming from the router OR from an LLM response MUST pass through
validate_decision() before it is allowed to trigger a tool execution.
"""
from dataclasses import dataclass, field
from typing import Optional


# Only these tool names are ever allowed to execute, regardless of what the
# router or the LLM proposes. This is the final gate.
ALLOWED_TOOLS = {
    "list_files",
    "read_text_file",
    "search_files",
    "write_workspace_file",
    "move_within_workspace",
    "get_system_status",
    "home_assistant_status",
    "home_assistant_call",
    "home_assistant_sensor",
    "home_assistant_color",
    "home_assistant_scene",
}

VALID_TYPES = {"chat", "tool_call", "refusal", "needs_clarification"}


class ValidationError(Exception):
    pass


@dataclass
class ChatResponse:
    type: str = "chat"
    answer: str = ""

    def __post_init__(self):
        if self.type != "chat":
            raise ValidationError("ChatResponse.type must be 'chat'")
        if not isinstance(self.answer, str):
            raise ValidationError("ChatResponse.answer must be a string")


@dataclass
class ToolCall:
    type: str = "tool_call"
    tool: str = ""
    arguments: dict = field(default_factory=dict)
    requires_confirmation: bool = True
    reason: str = ""

    def __post_init__(self):
        if self.type != "tool_call":
            raise ValidationError("ToolCall.type must be 'tool_call'")
        if not isinstance(self.tool, str) or not self.tool:
            raise ValidationError("ToolCall.tool must be a non-empty string")
        if self.tool not in ALLOWED_TOOLS:
            raise ValidationError(f"ToolCall.tool '{self.tool}' is not in ALLOWED_TOOLS")
        if not isinstance(self.arguments, dict):
            raise ValidationError("ToolCall.arguments must be a dict")
        if not isinstance(self.requires_confirmation, bool):
            raise ValidationError("ToolCall.requires_confirmation must be a bool")


@dataclass
class Refusal:
    type: str = "refusal"
    reason: str = ""

    def __post_init__(self):
        if self.type != "refusal":
            raise ValidationError("Refusal.type must be 'refusal'")
        if not isinstance(self.reason, str):
            raise ValidationError("Refusal.reason must be a string")


@dataclass
class NeedsClarification:
    type: str = "needs_clarification"
    reason: str = ""
    question: str = ""

    def __post_init__(self):
        if self.type != "needs_clarification":
            raise ValidationError("NeedsClarification.type must be 'needs_clarification'")


_SCHEMA_BY_TYPE = {
    "chat": ChatResponse,
    "tool_call": ToolCall,
    "refusal": Refusal,
    "needs_clarification": NeedsClarification,
}


def validate_decision(raw: dict):
    """
    Takes a raw dict (from the router or a parsed LLM JSON response) and
    returns a validated dataclass instance, or raises ValidationError.

    This is the single chokepoint: nothing downstream should trust a raw
    dict, only the output of this function.
    """
    if not isinstance(raw, dict):
        raise ValidationError("decision must be a dict")

    rtype = raw.get("type")
    if rtype not in VALID_TYPES:
        raise ValidationError(f"unknown or missing type: {rtype!r}")

    schema_cls = _SCHEMA_BY_TYPE[rtype]

    if rtype == "chat":
        return ChatResponse(type="chat", answer=raw.get("answer", ""))

    if rtype == "tool_call":
        return ToolCall(
            type="tool_call",
            tool=raw.get("tool", ""),
            arguments=raw.get("arguments", {}) or {},
            requires_confirmation=bool(raw.get("requires_confirmation", True)),
            reason=raw.get("reason", ""),
        )

    if rtype == "refusal":
        return Refusal(type="refusal", reason=raw.get("reason", "refused"))

    if rtype == "needs_clarification":
        return NeedsClarification(
            type="needs_clarification",
            reason=raw.get("reason", ""),
            question=raw.get("question", ""),
        )

    # unreachable, VALID_TYPES already filtered
    raise ValidationError(f"unhandled type: {rtype!r}")


if __name__ == "__main__":
    # Self-test
    ok_cases = [
        {"type": "chat", "answer": "salut"},
        {"type": "tool_call", "tool": "get_system_status", "arguments": {}, "requires_confirmation": False},
        {"type": "refusal", "reason": "dangerous"},
        {"type": "needs_clarification", "reason": "ambiguous", "question": "quel dossier ?"},
    ]
    bad_cases = [
        {"type": "tool_call", "tool": "run_shell_command", "arguments": {}},  # not in ALLOWED_TOOLS
        {"type": "tool_call", "tool": "", "arguments": {}},  # empty tool
        {"type": "something_else"},
        {"no_type": True},
    ]

    print("=== OK cases ===")
    for c in ok_cases:
        try:
            result = validate_decision(c)
            print(f"  PASS: {c} -> {result}")
        except ValidationError as e:
            print(f"  UNEXPECTED FAIL: {c} -> {e}")

    print("=== Bad cases (should all raise) ===")
    for c in bad_cases:
        try:
            result = validate_decision(c)
            print(f"  UNEXPECTED PASS: {c} -> {result}")
        except ValidationError as e:
            print(f"  CORRECTLY REJECTED: {c} -> {e}")
