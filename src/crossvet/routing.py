"""Choosing a model, only when you ask for it: name ``auto`` (or a slot or a goal) instead of a model.

    auto, crossvet/auto        Crossvet picks: the kind of task -> a slot -> the first callable model in it
    crossvet/<slot>            a slot you name: quick, balanced, strong, long, vision, reviewer, private
    crossvet/<goal>            best, cheapest or fastest across the slot for this kind of task

Every decision is made in code from the request alone (no model is asked) and is explained in
words: ``/why`` shows it, ``crossvet route TEXT`` shows it without calling anything. The rules:

1. A request that looks private (a key, a card or ID number, "confidential", ``[private]``) only goes
   to the ``private`` slot. With no private slot it is refused, never sent to a cloud model. Every message
   that would be sent is checked, not only the latest: a model gets the whole conversation each time.
2. Images go to the ``vision`` slot; a request over ``[router] long_chars`` goes to ``long``.
3. Otherwise ``classify.py`` names the kind of task and its difficulty; ``[routes]`` maps the kind
   to a slot; a hard task (difficulty 3) moves quick and balanced up to strong.
4. A route you accepted with ``crossvet tune`` (tuning.py) puts its model first for that kind.
5. With ``[router] use = "scores"``, the judged scores from your own use decide (score.py): among the
   models with at least ``min_scores`` judged answers for this kind, the cheapest whose cautious score
   is within ``margin`` of the best goes first; about ``explore`` of these requests try the second
   choice, so other models keep being scored. Too few scores, or a judge that disagrees with your
   ratings, and the rules decide; the reason says which.
6. The goal orders the slot: ``auto`` keeps your order; ``cheapest`` and ``best`` sort by list price;
   ``fastest`` by the median time each model took in your own log.

7. Models that cannot take the request (``[capabilities]``: images, files, audio, tools, length) or could cost more
   than the per-call cap are left out before the ladder is ordered or cut (limits.py). When none is left, the vision
   slot (images) or the long slot (length) is tried; then the request is refused, saying why for each model.
8. A router plug-in you installed and named (``[router] plugin``, plugin.py) may suggest another slot or order among
   the models left. It never sees a private request, and what it suggests is checked like everything else.

The models after the first form the ladder that escalation climbs (core.py): after an error, an
empty answer or invalid JSON, the next model is tried. The ladder holds at most ``[router] max_steps``
models after the first (none with ``escalate = false``).

An outside ordering source (``orderer``, for example a port of BlockRun's router-core) may reorder
the ladder, but only inside it: Crossvet's rules build the eligible ladder first (:func:`by_rules`), keeps the orderer's picks
that are in it, records the rest as ``dropped``, and keeps its own order if the orderer fails. Before
anything is dispatched, :func:`gate` checks the final ladder again (callable, and for a private
request only the private slot), so no ordering source or fallback can add a model the rules refused.
Under a per-call cap, an ordering source may not move a model with no price, or one above the cap, ahead
of where the rules put it (first or as a fallback); Crossvet keeps its own order instead, and the gate
refuses such a ladder if one gets through. The size it checks is the request as sent, tools and web sources included.
The opt-in BlockRun ranker (blockrun.py, ``[router] ranker = "blockrun"``) is such a source.
Reordering applies to every ladder auto builds, including a pinned route or ``crossvet/cheapest``;
a model you name yourself is never routed, so no orderer touches it.
"""

from __future__ import annotations

import json
import random
import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from crossvet import limits, providers
from crossvet.classify import Task, classify
from crossvet.config import GOALS, SLOTS, Config, callable_now
from crossvet.limits import over_cap as _over_cap
from crossvet.providers import text_of

REQUEST = "(request)"  # the role private_in is given for what an agent's request holds beside its messages
AUTO_NAMES = ("auto", "crossvet/auto")
LADDER = ("quick", "balanced", "strong")
_MARKS = (r"\[private\]|\bconfidential\b|\bdo not share\b|\bsk-[A-Za-z0-9_-]{16,}|\bAKIA[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY|"
          r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}|\bxox[baprs]-[A-Za-z0-9-]{10,}|(?-i:(?<![A-Za-z0-9+/_-])AIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9+/_-]))|"
          r"\battorney[- ]client\b|\b\d{3}-\d{2}-\d{4}\b|")
_PRIVATE = re.compile(_MARKS + r"\b(?:\d[ -]?){15,16}\b", re.IGNORECASE)
_CARD = r"\b(?:\d{15,16}|\d{4}([ -])\d{4}\1\d{4}\1\d{4}|\d{4}([ -])\d{6}\2\d{5})\b"  # as cards are written: 4-4-4-4 or 4-6-5
_PRIVATE_DATA = re.compile(_MARKS + _CARD, re.IGNORECASE)  # for text you did not type
_PRIVATE_WORDS = ("confidential", "do not share", "attorney-client", "attorney client")  # in instructions and web pages these are rules and policies, not private text
_CARD_START = re.compile(r"3[47]\d{13}|(?:[456]\d{3}|35[2-8]\d|2(?:22[1-9]|2[3-9]\d|[3-6]\d\d|7[01]\d|720))\d{12}")
_NAME = re.compile(r"sk-[a-z_-]+")  # a style or package name (sk-fading-circle), not a key: keys have digits or capitals
_EMBEDDED_IMAGE = re.compile(r"data:image/[a-z0-9.+-]+;base64,[A-Za-z0-9+/=]*")
_ESCAPE = re.compile(r"\\(?:u([0-9a-fA-F]{4})|(.))")
_CONTROL = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}


class PrivateRequest(ValueError):
    """A request that looks private has nowhere private to go."""


class NoModelFits(ValueError):
    """No model auto may choose can take the request."""


class GateRefused(RuntimeError):
    """The final ladder holds a model the routing rules do not allow; nothing is dispatched."""


Orderer = Callable[[list[str], Task], list[str]]  # eligible ladder and task in, preferred order out


@dataclass
class Decision:
    """Which model answers and why."""

    model: str
    slot: str
    goal: str
    kind: str
    difficulty: int
    reason: str
    ladder: list[str] = field(default_factory=list)  # the models to try, in order (model first)
    wants_json: bool = False
    dropped: list[str] = field(default_factory=list)  # an orderer's picks outside the eligible ladder, never tried
    native: list[str] = field(default_factory=list, repr=False)  # the rules' ladder, before any orderer
    input_tokens: int = 0  # rough size of the whole conversation, for the per-call cap check on a reordered ladder
    output_tokens: int = 0  # the output limit the request will carry (0 = [limits] max_output_tokens), for the same check
    needs: limits.Needs | None = field(default=None, repr=False)  # what the request asks of a model; the gate checks it again
    full: list[str] = field(default_factory=list, repr=False)  # the slot's ladder before it was cut to max_steps
    open: bool = field(default=False, repr=False)  # the kind of task alone chose the slot, so a plug-in may suggest another
    capped: bool = field(default=False, repr=False)  # some model fits the per-call cap, so none above it may be on the ladder

    def explain(self) -> str:
        """Return the decision in one paragraph."""
        rest = ", then ".join(self.ladder[1:]) if len(self.ladder) > 1 else "nothing (no other model in reach)"
        return (f"{self.model} answers. Kind of task: {self.kind} (difficulty {self.difficulty}): {self.reason}. "
                f"Slot: {self.slot}; goal: {self.goal}. If it fails, Crossvet tries {rest}.")

    def as_dict(self) -> dict[str, Any]:
        """Return the decision as plain data, as it is recorded."""
        data = {"model": self.model, "slot": self.slot, "goal": self.goal, "kind": self.kind,
                "difficulty": self.difficulty, "reason": self.reason, "ladder": self.ladder}
        if self.dropped:
            data["dropped"] = self.dropped
        return data


def is_auto(name: str | None) -> bool:
    """Whether a model name asks Crossvet to choose."""
    low = (name or "").strip().lower()
    return low in AUTO_NAMES or (low.startswith("crossvet/") and low.split("/", 1)[1] in (*SLOTS, *GOALS))


def menu_names() -> list[str]:
    """Return the names that ask Crossvet to choose, for model menus."""
    return ["auto", *(f"crossvet/{s}" for s in SLOTS if s != "private"), *(f"crossvet/{g}" for g in GOALS if g != "auto")]


def has_image(messages: list[dict[str, Any]]) -> bool:
    """Whether the latest user message carries an image."""
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content")
            return isinstance(content, list) and any(
                isinstance(p, dict) and p.get("type") in ("image_url", "image", "input_image") for p in content)
    return False


def _is_card(digits: str) -> bool:
    """Whether 15 or 16 digits are a payment card number: a card issuer's first digits and a valid check digit."""
    if not _CARD_START.fullmatch(digits):
        return False
    doubled = [int(d) * (2 if i % 2 else 1) for i, d in enumerate(reversed(digits))]
    return sum(d - 9 if d > 9 else d for d in doubled) % 10 == 0


def _readings(text: str) -> list[str]:
    """Return a text as it is and, when it holds JSON escapes, as it reads without them (tool calls and results do)."""
    readings = [text]
    while "\\" in readings[-1] and len(readings) < 5:  # JSON inside JSON escapes twice
        plain = _ESCAPE.sub(lambda m: chr(int(m[1], 16)) if m[1] else _CONTROL.get(m[2], m[2]), readings[-1])
        if plain == readings[-1]:
            break
        readings.append(plain)
    return readings


def looks_private(text: str, *, yours: bool = True, words: bool = True) -> str:
    """Return what made ``text`` look private, or "" when nothing did.

    ``yours=False`` is for text you did not type (tool results, answers, an app's instructions), which is full of
    dates, ids and number columns: there a long number counts only when it is a card number. ``words=False`` ignores
    "confidential", "do not share" and "attorney-client".
    """
    if yours:
        return _find(text or "", _PRIVATE, yours, words)
    return next(filter(None, (_find(reading, _PRIVATE_DATA, yours, words) for reading in _readings(text or ""))), "")


def _find(text: str, pattern: re.Pattern[str], yours: bool, words: bool) -> str:
    start = 0
    while match := pattern.search(text, start):
        found, start = match.group(0), match.start() + 1
        if found.lower() in ("[private]", *_PRIVATE_WORDS):
            if words or found.lower() == "[private]":
                return found
            continue
        if not yours:
            digits = re.sub(r"[ -]", "", found)
            if digits.isdigit() and len(digits) > 9:
                decimals = found.isdigit() and re.search(r"\d\.$", text[max(0, match.start() - 2):match.start()])
                if decimals or not _is_card(digits):
                    continue
            elif _NAME.fullmatch(found):
                start = match.end()
                continue
        return "something that looks like a key or ID number"
    return ""


def _texts(message: dict[str, Any]) -> list[str]:
    """Return every piece of text in a message: field names, content, tool calls and any other field a vendor would be sent."""
    found, todo, seen = [], [message], set()
    if isinstance(message.get("content"), list):
        found.append(text_of(message["content"]))  # its parts together, as some vendors are sent them
    while todo:
        value = todo.pop()
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 10 ** 17:
            found.append(str(value))
        elif isinstance(value, dict) and id(value) not in seen:  # seen: a Python caller can build a circle
            seen.add(id(value))
            for key, item in value.items():
                image = key in ("url", "image_url") and isinstance(item, str) and _EMBEDDED_IMAGE.fullmatch(item)
                todo += [key] if image else [key, item]
        elif isinstance(value, (list, tuple)) and id(value) not in seen:
            seen.add(id(value))
            todo += value
    return found


def private_in(messages: list[dict[str, Any]]) -> str:
    """Return what makes a conversation look private, and where when it is not the latest user message ("" when nothing does)."""
    latest = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    ordered = ([latest] if latest is not None else []) + [m for m in reversed(messages) if m is not latest]
    for message in ordered:
        role = str(message.get("role") or "")
        rules = role in ("system", "developer")  # web sources are added as a system message too
        found = looks_private(text_of(message.get("content"))) if role == "user" else ""
        found = found or next(filter(None, (looks_private(t, yours=False, words=not rules) for t in _texts(message))), "")
        if found:
            where = ("in the request's other fields" if role == REQUEST else "in the system message or a web source" if rules else
                     "in a tool result" if role in ("tool", "function") else "in an earlier message")
            return found if message is latest else f"{found}, {where}"
    return ""


def _median_seconds(store: Any, model: str) -> float:
    if store is None:
        return float("inf")
    rows = store.db.execute("SELECT meta FROM turns WHERE role='assistant' AND model=? ORDER BY id DESC LIMIT 50",
                            (model,)).fetchall()
    import json

    seconds = [float(json.loads(r["meta"] or "{}").get("seconds") or 0) for r in rows]
    seconds = [s for s in seconds if s > 0]
    return statistics.median(seconds) if seconds else float("inf")


def order(cfg: Config, models: list[str], goal: str, store: Any = None) -> list[str]:
    """Order models for a goal; models without a price or a timing go last."""
    if goal in ("cheapest", "best"):
        def price(m: str) -> float:
            p = cfg.price(m)
            return float("inf") if p is None else p[0] + p[1]
        ranked = sorted(models, key=price)
        if goal == "best":
            priced = [m for m in ranked if cfg.price(m) is not None][::-1]
            return priced + [m for m in ranked if cfg.price(m) is None]
        return ranked
    if goal == "fastest":
        return sorted(models, key=lambda m: _median_seconds(store, m))
    return list(models)


def _callable(models: list[str]) -> list[str]:
    seen: list[str] = []
    for m in models:
        if m not in seen and callable_now(m):
            seen.append(m)
    return seen


def from_scores(cfg: Config, kind: str, board: dict[str, dict[str, dict[str, float]]] | None, trusted: bool,
                rng: random.Random | None = None) -> tuple[list[str], str]:
    """Return the models scores rank for a kind (best value first) and why; ``[]`` and why not when scores can't decide."""
    if not trusted:
        return [], "the judge disagrees with your ratings too often, so scores are not used"
    cells = {m: c for m, c in ((board or {}).get(kind) or {}).items() if c["n"] >= cfg.min_scores and callable_now(m)}
    if not cells:
        return [], f"no model has {cfg.min_scores} judged answers for {kind} yet"
    best = max(c["low"] for c in cells.values())
    close = [m for m, c in cells.items() if c["low"] >= best - cfg.margin]
    ranked = order(cfg, close, "cheapest") + sorted((m for m in cells if m not in close), key=lambda m: -cells[m]["low"])
    top = cells[ranked[0]]
    why = (f"scores: {ranked[0]} is the cheapest within {cfg.margin:g} of the best cautious score for {kind} "
           f"({top['low']:.2f}, n={int(top['n'])}; best {best:.2f})")
    if len(ranked) > 1 and (rng or random).random() < cfg.explore:
        ranked[0], ranked[1] = ranked[1], ranked[0]
        why = f"exploring: {ranked[0]}, the second choice by score, goes first this time ({why})"
    return ranked, why


def gate(cfg: Config, decision: Decision) -> None:
    """Raise :class:`GateRefused` unless every model on the ladder is callable and, for the private slot, private.

    When an ordering source moved a model ahead of where the rules put it and a per-call cap is set, that model must
    also have a price within the cap.
    """
    private = set(cfg.slot_models("private")) if decision.slot == "private" else None
    if decision.native and set(decision.ladder) - set(decision.native):
        raise GateRefused("the reordered ladder holds a model the rules did not choose; nothing was sent")
    for model in decision.ladder:
        if not callable_now(model):
            raise GateRefused(f"{model} is on the ladder but cannot be called now; nothing was sent")
        if private is not None and model not in private:
            raise GateRefused(f"{model} is not in the private slot, and this request may only go there; nothing was sent")
        problem = limits.cannot(cfg, model, decision.needs) if decision.needs else ""
        if decision.needs and decision.capped and not problem and cfg.price(model) is not None:
            problem = _over_cap(cfg, model, decision.needs.cap_tokens, decision.needs.output_tokens)
        if problem:
            raise GateRefused(f"{model} is on the ladder but {problem}; nothing was sent")
    if decision.native:
        problem = _moved_over_cap(cfg, decision.native, decision.ladder, decision.input_tokens, decision.output_tokens)
        if problem:
            raise GateRefused(f"an ordering source moved {problem}; nothing was sent")


def _moved_over_cap(cfg: Config, native: list[str], ladder: list[str], input_tokens: int, output_tokens: int = 0) -> str:
    """Return the first model ``ladder`` moved ahead of its place in ``native`` that the cap forbids ("" if none)."""
    for i, model in enumerate(ladder):
        if model in native and i < native.index(model):
            problem = _over_cap(cfg, model, input_tokens, output_tokens)
            if problem:
                return f"{model} ahead of where the rules put it, and it {problem}"
    return ""


def steps(cfg: Config, ladder: list[str]) -> list[str]:
    """Return the models of a ladder that escalation would try."""
    return ladder[:1 + (cfg.max_steps if cfg.escalate else 0)]


def _choices(cfg: Config, decision: Decision, store: Any) -> dict[str, list[str]]:
    """Return the ladders a plug-in may choose from: the rules' own, and quick, balanced and strong when nothing else decided.

    Each holds only models that can take the request within the per-call cap; a slot without one is not offered.
    """
    out = {decision.slot: list(decision.full)}
    for slot in LADDER if decision.open and decision.needs else ():
        if slot in out:
            continue
        ladder = _callable(order(cfg, cfg.slot_models(slot), decision.goal, store))
        for higher in LADDER[LADDER.index(slot) + 1:]:
            ladder += [m for m in _callable(cfg.slot_models(higher)) if m not in ladder]
        ladder, capped, _ = _limited(cfg, ladder, decision.needs)  # type: ignore[arg-type]
        if ladder and capped:
            out[slot] = ladder
    return out


def _limited(cfg: Config, ladder: list[str], needs: limits.Needs) -> tuple[list[str], bool, str]:
    """Return the models that can take the request, whether the cap was applied, and what was left out and why.

    When the cap alone leaves nothing, the able models stay, so that the call is refused by the cap and says so.
    """
    out = {m: problem for m in ladder if (problem := limits.cannot(cfg, m, needs))}
    able = [m for m in ladder if m not in out]
    kept, dear = limits.within_cap(cfg, able, needs)
    if kept:
        out.update(dear)
    return kept or able, bool(kept), ", ".join(f"{m} {problem}" for m, problem in out.items())


def _fitting(cfg: Config, ladder: list[str], slot: str, needs: limits.Needs, why: str, *,
             forced: bool) -> tuple[list[str], str, bool, str]:
    """Return the ladder of models that can take the request, its slot, whether the cap was applied, and the reason."""
    kept, capped, note = _limited(cfg, ladder, needs)
    if not kept and not forced:
        for other in (["vision"] if needs.images else []) + ["long"]:
            more = _callable(cfg.slot_models(other)) if cfg.slots.get(other) and other != slot else []
            kept, capped, more_note = _limited(cfg, [m for m in more if m not in ladder], needs)
            note += more_note and f", {more_note}"
            if kept:
                slot, why = other, f"{why}; no model there can take it, so the {other} slot is used"
                break
    if not kept:
        raise NoModelFits(f"no model auto may choose can take this request: {note}. Nothing was sent. Name a model yourself, "
                          "or correct [capabilities] or [slots] in crossvet.toml")
    return kept, slot, capped, why + (note and f"; left out: {note}")


def _apply_orderer(orderer: Orderer, ladder: list[str], task: Task, text: str = "") -> tuple[list[str], list[str], str]:
    try:
        # an orderer that sets ``wants_text`` (the BlockRun ranker) also gets the request's text
        raw = orderer(list(ladder), task, text) if getattr(orderer, "wants_text", False) else orderer(list(ladder), task)
        proposed = list(dict.fromkeys(m for m in raw if isinstance(m, str)))
    except Exception as exc:  # an outside dependency must never decide by failing
        return ladder, [], f"; the ordering source failed ({type(exc).__name__}), so Crossvet's own order is kept"
    inside = [m for m in proposed if m in ladder]
    dropped = [m for m in proposed if m not in ladder]
    note = f"; the ordering source chose {inside[0]} first" if inside else "; the ordering source chose nothing eligible"
    if dropped:
        note += f" and proposed {len(dropped)} model(s) outside the eligible ladder, which were dropped"
    return inside + [m for m in ladder if m not in inside], dropped, note


def decide(cfg: Config, messages: list[dict[str, Any]], name: str = "auto", *, orderer: Orderer | None = None,
           suggest: Callable[[Decision, dict[str, list[str]]], None] | None = None, input_tokens: int | None = None, output_tokens: int | None = None, **rules: Any) -> Decision:
    """Choose the model for a request that named ``auto``, a slot or a goal, then gate the ladder before dispatch.

    ``rules`` are :func:`by_rules`'s keywords. An ``orderer`` may reorder the ladder the rules built, never extend it.
    ``suggest`` (a router plug-in, plugin.py) may change the decision to another of the ladders it is given.
    ``input_tokens`` and ``output_tokens`` size the request as it will be sent, for the per-call cap check.
    """
    decision = by_rules(cfg, messages, name, output_tokens=output_tokens, **rules)
    if suggest is not None and decision.slot != "private" and decision.capped:
        suggest(decision, _choices(cfg, decision, rules.get("store")))
    if orderer is not None:
        text = next((text_of(m.get("content")) for m in reversed(messages) if m.get("role") == "user"), "")
        # sized like the largest request Crossvet sends for it: the caller's own size (tools, web sources) if given,
        # and never less than the messages as JSON, which is how the relay path counts them
        decision.native = list(decision.ladder)
        try:
            sent = len(json.dumps(messages, default=str)) // 4 + 1
        except ValueError:  # a message that cannot be written as JSON (a circular reference): count its text
            sent = len("".join(text_of(m.get("content")) for m in messages)) // 4 + 1
        decision.input_tokens = max(sent, input_tokens or 0, decision.needs.cap_tokens if decision.needs else 0)
        decision.output_tokens = output_tokens or cfg.max_output_tokens
        ladder, dropped, note = _apply_orderer(orderer, decision.ladder, classify(text), text)
        decision.dropped += dropped
        problem = _moved_over_cap(cfg, decision.native, ladder, decision.input_tokens, decision.output_tokens)
        if problem:
            ladder, note = list(decision.native), (f"; the ordering source moved {problem}, "
                                                   "so Crossvet's own order is kept")
        decision.ladder, decision.model, decision.reason = ladder, ladder[0], decision.reason + note
    gate(cfg, decision)
    return decision


def rule_slot(cfg: Config, task: Task) -> tuple[str, str]:
    """Return the slot the rules give a kind of task, and why."""
    slot = cfg.routes.get(task.kind, "balanced")
    if task.difficulty >= 3 and slot in ("quick", "balanced"):
        return "strong", task.reason + "; hard tasks go to the strong slot"
    return slot, task.reason


def by_rules(cfg: Config, messages: list[dict[str, Any]], name: str = "auto", *, pinned: dict[str, str] | None = None,
             store: Any = None, author: str = "", board: dict[str, Any] | None = None, trusted: bool = True,
             rng: random.Random | None = None, sent: list[dict[str, Any]] | None = None,
             earlier: str = "", tools: Any = None, relayed: bool = False, cap_tokens: int | None = None, output_tokens: int | None = None) -> Decision:
    """Choose the model for a request that named ``auto``, a slot or a goal, by Crossvet's rules alone.

    ``sent`` is what will be sent when that is more than ``messages`` (web sources, other fields); it is checked for private text.
    ``earlier`` says why the request is private when its text does not show it (an answer to a private request).
    ``tools``, ``relayed``, ``cap_tokens`` (as ``Crossvet.check`` counts
    the request) and ``output_tokens`` say what a model must be able to take.
    """
    low = (name or "auto").strip().lower()
    forced = low.split("/", 1)[1] if low.startswith("crossvet/") else ""
    goal = forced if forced in GOALS else cfg.goal
    text = next((text_of(m.get("content")) for m in reversed(messages) if m.get("role") == "user"), "")
    task: Task = classify(text)
    private = (private_in(messages if sent is None else sent) or earlier) if cfg.private_auto else ""
    if forced == "private" or private:
        slot, why = "private", (f"it looks private ({private})" if private else "you asked for the private slot")
    elif forced in SLOTS:
        slot, why = forced, f"you asked for the {forced} slot"
    elif has_image(messages):
        slot, why = "vision", "it carries an image"
    elif len(text) > cfg.long_chars:
        slot, why = "long", f"it is long ({len(text):,} characters)"
    else:
        slot, why = rule_slot(cfg, task)
    models = cfg.slot_models(slot)
    if slot == "reviewer" and author:
        other = [m for m in models if providers.split(m)[0] != providers.split(author)[0]]
        models = other + [m for m in models if m not in other]
    pin = (pinned or {}).get(task.kind) if slot not in ("private", "vision", "long") and not forced else None
    if pin:
        models = [pin, *[m for m in models if m != pin]]
        why += f"; your accepted route for {task.kind} puts {pin} first"
    scored: list[str] = []
    if cfg.router_use == "scores" and not pin and not forced and slot not in ("private", "vision", "long", "reviewer"):
        scored, scored_why = from_scores(cfg, task.kind, board, trusted, rng)
        why += f"; {scored_why}" if scored else f"; rules decide ({scored_why})"
    if scored:
        ladder = _callable([*scored, *order(cfg, models, goal, store)])
    else:
        ladder = _callable(order(cfg, models, goal, store) if not pin else [models[0], *order(cfg, models[1:], goal, store)])
    needs = limits.read(cfg, [m for m in (messages if sent is None else sent) if m.get("role") != REQUEST], tools=tools,
                        relayed=relayed, cap_tokens=cap_tokens, output_tokens=output_tokens)
    capped, full, open_ = False, [], not pin and not forced and cfg.router_use == "rules" and slot in LADDER
    if slot == "private":
        if not ladder:
            raise PrivateRequest(f"this request {why[3:] if why.startswith('it ') else why}, and no private model is set, so "
                                 "it was not sent anywhere. Add [slots] private = [\"ollama:...\"] (a model on this "
                                 "computer), remove the private details, or name a model yourself."
                                 + (" The whole conversation is sent each time, so a new conversation leaves that message behind."
                                    if private.endswith("in an earlier message") or private.endswith("in a tool result") else ""))
        ladder, capped, note = _limited(cfg, ladder, needs)
        if not ladder:
            raise PrivateRequest(f"this request {why[3:] if why.startswith('it ') else why}, and no model in the private slot "
                                 f"can take it ({note}), so it was not sent anywhere.")
        why += note and f"; left out: {note}"
    else:
        if slot in LADDER:
            for higher in LADDER[LADDER.index(slot) + 1:]:
                ladder += [m for m in _callable(cfg.slot_models(higher)) if m not in ladder]
        if ladder:
            ladder, slot, capped, why = _fitting(cfg, ladder, slot, needs, why, forced=bool(forced))
            full = ladder
        if not ladder:
            raise ValueError("auto found no model it can call: add an API key (`crossvet doctor` shows which are set) "
                             "or fill [slots] in crossvet.toml")
    ladder = ladder[: 1 + (cfg.max_steps if cfg.escalate else 0)]  # only the models escalation would try
    return Decision(model=ladder[0], slot=slot, goal=goal, kind=task.kind, difficulty=task.difficulty, reason=why,
                    ladder=ladder, wants_json=task.wants_json, needs=needs, capped=capped, full=full, open=open_ and slot in LADDER)


def stronger(cfg: Config, last: dict[str, Any] | None) -> str:
    """Return the slot one step up from a recorded decision (``/retry stronger``)."""
    slot = (last or {}).get("slot", "balanced")
    if slot in LADDER and slot != "strong":
        return LADDER[LADDER.index(slot) + 1]
    return "strong"
