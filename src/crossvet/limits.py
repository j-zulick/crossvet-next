"""What a request needs, and which models can take it: checked before ``auto`` orders or shortens its ladder.

Three limits, all decided in code:

- what you stated a model can take (``[capabilities."provider:model"]``: ``context``, ``images``, ``files``,
  ``audio``, ``tools``). Anything you did not state is unknown, and unknown never leaves a model out;
- what Crossvet itself can send: no files or audio to Anthropic when a model is asked directly, none to OpenAI
  when an agent's request is passed through (providers.py and relay.py refuse them);
- the per-call cap (``[limits] max_usd_per_call``), by the estimate ``Crossvet.check`` makes before the call.

A model you name yourself is never checked here: it is called as you asked, and the caps still guard the call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from crossvet import providers
from crossvet.config import Config
from crossvet.providers import text_of

IMAGES = ("image_url", "image", "input_image")
FILES = ("file", "input_file", "document")
AUDIO = ("input_audio", "audio")
INPUTS = ("images", "files", "audio", "tools")
FREE = ("ollama", "local")  # providers on your own computer: no price is needed to know the cost


@dataclass(frozen=True)
class Needs:
    """What one request asks of a model."""

    images: bool = False
    files: bool = False
    audio: bool = False
    tools: bool = False
    relayed: bool = False      # an agent's request, passed through whole
    text_tokens: int = 0       # a rough count of the text alone, for the context window
    cap_tokens: int = 0        # the count Crossvet.check prices for the per-call cap
    output_tokens: int = 0


def tokens(text: str) -> int:
    """Rough token count, four characters each."""
    return len(text) // 4 + 1


def _written(value: Any) -> str:
    """Return ``value`` as JSON, or as Python prints it when a caller built something JSON cannot hold (a circle)."""
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError, RecursionError):
        try:
            return repr(value)
        except RecursionError:  # nested thousands deep: no size is known
            return ""


def joined(messages: list[dict[str, Any]]) -> str:
    """Return the text of the messages as ``Crossvet.check`` counts it for a model that is asked directly."""
    return "".join(text_of(m.get("content")) for m in messages)


def read(cfg: Config, messages: list[dict[str, Any]], *, tools: Any = None, relayed: bool = False,
         cap_tokens: int | None = None, output_tokens: int | None = None) -> Needs:
    """Read what the whole conversation needs: any message can carry an image, and a model is sent all of them."""
    kinds = {str(p.get("type")) for m in messages if isinstance(m.get("content"), list) for p in m["content"] if isinstance(p, dict)}
    calls = [m.get("tool_calls") or m.get("function_call") for m in messages if m.get("tool_calls") or m.get("function_call")]
    text = joined(messages)
    return Needs(images=bool(kinds.intersection(IMAGES)), files=bool(kinds.intersection(FILES)), audio=bool(kinds.intersection(AUDIO)),
                 tools=bool(tools or calls or any(m.get("role") in ("tool", "function") for m in messages)), relayed=relayed,
                 text_tokens=tokens(text + "".join(_written(part) for part in (calls, tools) if part)),
                 cap_tokens=tokens(text) if cap_tokens is None else cap_tokens,
                 output_tokens=output_tokens or cfg.max_output_tokens)


def cannot(cfg: Config, model: str, needs: Needs) -> str:
    """Say why ``model`` cannot take the request ("" when nothing known stands in the way); the cap is checked apart."""
    facts = cfg.capabilities.get(model) or {}
    for name in INPUTS:
        if getattr(needs, name) and facts.get(name) is False:
            return f"does not take {name}"
    if (needs.files or needs.audio) and providers.split(model)[0] == ("openai" if needs.relayed else "anthropic"):
        return "cannot be sent files or audio by Crossvet" + (" in an agent's request" if needs.relayed else "")
    context = int(facts.get("context") or 0)
    if context and needs.text_tokens + needs.output_tokens > context:
        return (f"holds {context:,} tokens, and this needs about {needs.text_tokens + needs.output_tokens:,} "
                "with the longest answer")
    return ""


def over_cap(cfg: Config, model: str, input_tokens: int, output_tokens: int = 0) -> str:
    """Why ``model`` may not be moved to the front under the per-call cap ("" when it may)."""
    if cfg.max_usd_per_call <= 0:
        return ""
    worst = cfg.cost(model, input_tokens, output_tokens or cfg.max_output_tokens)
    if worst is None:
        return "has no price while a per-call cap is set"
    if worst > cfg.max_usd_per_call:
        return f"could cost ${worst:.4f}, above the ${cfg.max_usd_per_call:.4f} per-call cap"
    return ""


def within_cap(cfg: Config, models: list[str], needs: Needs) -> tuple[list[str], dict[str, str]]:
    """Return the models the per-call cap allows, in order, and why each other one is left out.

    A model without a price stays where it is, as the cap cannot count it; but it is left out when a model before it
    is, because leaving that one out must not move a model of unknown cost forward. One on your own computer stays.
    """
    kept: list[str] = []
    out: dict[str, str] = {}
    for model in models:
        problem = over_cap(cfg, model, needs.cap_tokens, needs.output_tokens)
        if problem and (cfg.price(model) is not None or (out and providers.split(model)[0] not in FREE)):
            out[model] = problem
        else:
            kept.append(model)
    return kept, out
