"""The one place a router can plug in to Crossvet (docs/ROUTER-PLUGIN.md). Without one, nothing here runs.

``[router] plugin = "NAME"`` names an installed Python package's entry point in the group ``crossvet.routers``:
a function ``make(options, history)`` that returns an object with ``api = 1`` and
``suggest(request, ask) -> dict | None``. It gets the request as plain data with the ladders Crossvet allows, and may
return ``slot`` (one of those ladders), ``order`` (models of that ladder, first ones first) and ``reason``.

The plug-in suggests; Crossvet decides. A model you name yourself never gets here, nor does anything that looks
private. What is not on the offered ladder is dropped, a cap cannot be passed by moving a model without a price
forward, and a plug-in that is missing, fails or is slow (``ranker_timeout``) leaves Crossvet's own order, with the
reason saying so. It is code you install, though, and runs with your rights like any other package.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any

from crossvet import providers, routing
from crossvet.classify import classify
from crossvet.config import Config

if TYPE_CHECKING:
    from crossvet.core import Crossvet

API = 1
GROUP = "crossvet.routers"
APP = "router"           # how a plug-in's own model calls are logged
MAX_ASKS = 3             # model calls one suggestion may make
MAX_REASON = 200
FREE = ("ollama", "local")  # providers on your own computer: no price is needed to know the cost

History = Callable[..., list[dict[str, Any]]]


def _one_line(value: Any, limit: int = MAX_REASON) -> str:
    """Return text a plug-in wrote as one line that can be stored and shown; "" when it is no text."""
    if not isinstance(value, str):
        return ""
    clean = value[:limit * 4].encode("utf-8", "replace").decode()
    return " ".join("".join(c if c.isprintable() else " " for c in clean).split())[:limit]


class Plugin:
    """The plug-in you named: loaded once, asked in a thread of its own so that it cannot hold up or stop a request."""

    def __init__(self, cfg: Config, history: History) -> None:  # noqa: D107
        self.name, self.options, self.limit = cfg.router_plugin, cfg.router_options, cfg.ranker_timeout
        self.history = history
        self.router: Any = None
        self.problem = ""
        self._lock = threading.Lock()
        self._loader: threading.Thread | None = None
        self._late = False                        # loading took longer than the time limit once
        self._running: list[threading.Thread] = []  # suggestions that passed the time limit

    def _load(self) -> None:
        try:
            found = [e for e in entry_points(group=GROUP) if e.name == self.name]
            if not found:
                self.problem = "is not installed next to Crossvet"
                return
            router = found[0].load()(dict(self.options), self.history)
            if getattr(router, "api", None) != API or not callable(getattr(router, "suggest", None)):
                self.problem = f"does not speak plug-in version {API} of this Crossvet"
                return
            self.router = router
        except BaseException as exc:  # noqa: BLE001 - it runs in its own thread, and must never decide by failing
            self.problem = f"could not start ({type(exc).__name__}: {_one_line(str(exc))})"

    def _ready(self, deadline: float) -> str:
        """Wait for the plug-in to be loaded; return what is wrong ("" when it can be asked)."""
        with self._lock:
            if self._loader is None:
                self._loader = threading.Thread(target=self._load, name="crossvet-router-load", daemon=True)
                self._loader.start()
        self._loader.join(0 if self._late else max(0.0, deadline - time.monotonic()))
        if self._loader.is_alive():
            self._late = True
            return "is still starting"
        return self.problem

    def trouble(self) -> str:
        """Load the plug-in and return what is wrong with it ("" when it works), for ``crossvet doctor``."""
        return self._ready(time.monotonic() + self.limit)

    def _answer(self, request: dict[str, Any], ask: Any, deadline: float) -> tuple[Any, str]:
        """Return what the plug-in suggests and what went wrong."""
        wrong = self._ready(deadline)
        if wrong:
            return None, wrong
        with self._lock:
            self._running = [t for t in self._running if t.is_alive()]
            if self._running:
                return None, "is still busy with an earlier request"
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["said"] = self.router.suggest(request, ask)
            except BaseException as exc:  # noqa: BLE001 - as above; SystemExit too
                box["failed"] = f"failed ({type(exc).__name__})"

        thread = threading.Thread(target=run, name="crossvet-router", daemon=True)
        thread.start()
        thread.join(max(0.0, deadline - time.monotonic()))
        if "said" not in box and "failed" not in box:
            with self._lock:
                self._running.append(thread)
            return None, f"took longer than {self.limit:g} s"
        return box.get("said"), box.get("failed", "")

    def suggest(self, cv: Crossvet, decision: routing.Decision, ladders: dict[str, list[str]], text: str, preview: bool) -> None:
        """Ask the plug-in and put what it may suggest into the decision; otherwise leave Crossvet's own."""
        now, needs, cfg = time.monotonic(), decision.needs, cv.config
        models = list(dict.fromkeys(m for ladder in ladders.values() for m in ladder))
        request = {
            "api": API, "text": text, "kind": decision.kind, "difficulty": decision.difficulty, "slot": decision.slot,
            "goal": decision.goal, "wants_json": decision.wants_json, "preview": preview, "time_limit": self.limit,
            "ladders": {slot: list(ladder) for slot, ladder in ladders.items()},
            "prices": {m: list(p) if (p := cfg.price(m)) else None for m in models}, "routes": dict(cfg.routes),
            "failures": {provider: now - at for provider, at in list(cv.outages.items())},
            "needs": [n for n in ("images", "files", "audio", "tools") if getattr(needs, n, False)],
            "input_tokens": needs.text_tokens if needs else 0, "output_tokens": needs.output_tokens if needs else 0,
        }
        deadline = now + self.limit
        said, wrong = self._answer(request, None if preview else _Ask(cv, deadline), deadline)
        note = f"; the router plug-in {self.name} "
        if not wrong and said is not None and not isinstance(said, dict):
            wrong = "did not answer with a suggestion"
        if wrong:
            decision.reason += f"{note}{wrong}, so Crossvet's own order is kept"
            return
        if not said:
            return
        slot = said.get("slot")
        slot = slot if isinstance(slot, str) and slot in ladders else decision.slot
        order = said.get("order")
        asked = list(dict.fromkeys(m for m in order if isinstance(m, str))) if isinstance(order, (list, tuple)) else []
        first = [m for m in asked if m in ladders[slot]]
        ladder = routing.steps(cfg, first + [m for m in ladders[slot] if m not in first])
        decision.dropped = [clean for m in asked if m not in ladders[slot] and (clean := _one_line(m))][:10]
        unknown = _forward_without_price(cfg, decision.full, ladder)
        if unknown:
            decision.reason += f"{note}would move {unknown} forward, which has no price while a cap is set, so Crossvet's own order is kept"
            return
        why = _one_line(said.get("reason"))
        if slot == decision.slot and ladder == decision.ladder:
            decision.reason += f"{note}agrees" + (f": {why}" if why else "")
            return
        change = f"chose the {slot} slot" if slot != decision.slot else f"put {ladder[0]} first" if ladder[0] != decision.model \
            else "changed what is tried next"
        decision.reason += f"{note}{change}" + (f": {why}" if why else "")
        decision.slot, decision.ladder, decision.model = slot, ladder, ladder[0]


def _forward_without_price(cfg: Config, rules: list[str], ladder: list[str]) -> str:
    """Return the first model of unknown cost that would be tried sooner than the rules had it, while a cap is set."""
    if cfg.max_usd_per_call <= 0 and cfg.max_usd_per_day <= 0:
        return ""
    return next((m for i, m in enumerate(ladder) if cfg.price(m) is None and providers.split(m)[0] not in FREE
                 and (m not in rules or i < rules.index(m))), "")


class _Ask:
    """What a plug-in calls to ask a model: ``ask(model, messages) -> str``, through Crossvet's caps and log."""

    def __init__(self, cv: Crossvet, deadline: float) -> None:
        self.cv, self.deadline, self.left = cv, deadline, MAX_ASKS
        self.lock = threading.Lock()

    def __call__(self, model: str, messages: list[dict[str, Any]]) -> str:
        from crossvet.core import BudgetExceeded

        cv, cfg = self.cv, self.cv.config
        with self.lock:
            if time.monotonic() >= self.deadline:
                raise TimeoutError("the time limit for this suggestion has passed; no model was asked")
            if self.left <= 0:
                raise RuntimeError(f"a suggestion may ask a model {MAX_ASKS} times")
            self.left -= 1
        if not isinstance(messages, list) or not all(isinstance(m, dict) and isinstance(m.get("role"), str)
                                                     and isinstance(m.get("content"), str) for m in messages):
            raise ValueError("ask takes a list of messages, each with a role and a text")
        messages = [{"role": m["role"], "content": m["content"]} for m in messages]  # a copy: what is checked is what is sent
        model = cfg.resolve(model)  # one model by name; auto, a slot or a goal is an error
        if any(routing.private_in([{"role": "user", "content": m["content"]}]) for m in messages):
            raise routing.PrivateRequest("a router plug-in may not send text that looks private to a model")
        if (cfg.max_usd_per_call > 0 or cfg.max_usd_per_day > 0) and cfg.price(model) is None and providers.split(model)[0] not in FREE:
            raise BudgetExceeded(f"{model} has no price, so a cap cannot count what a router plug-in spends on it")
        return cv.ask(model, messages, app=APP).text


def history(cv: Crossvet, limit: int = 1000) -> list[dict[str, Any]]:
    """Return past answers a plug-in may learn from, newest first; nothing private, and no calls Crossvet made for itself.

    Each is ``{turn, question, model, asked, slot, kind, attempts, rating, rules_slot}``: ``asked`` is the name the request gave
    ("" when it named a model), ``attempts`` how many models were tried, ``rating`` 1, -1 or 0 (none),
    ``rules_slot`` the slot the rules give the question today.
    """
    limit = max(0, min(int(limit), 10_000))
    rows = cv.store.db.execute(
        "SELECT a.id turn, a.thread, a.model, a.content answer, a.meta, q.content question FROM turns a JOIN turns q "
        "ON q.id = a.id - 1 AND q.thread = a.thread AND q.role = 'user' WHERE a.role = 'assistant' AND a.model != '' "
        "AND a.author NOT IN ('bench', 'compare', 'challenge', 'replay', 'judge', 'review', 'shadow', 'citation-check', "
        "'research', 'router') ORDER BY a.id DESC LIMIT ?", (limit,)).fetchall()
    ratings = {r["turn_id"]: r["rating"] for r in cv.lab.ratings()}
    decisions = {d["turn_id"]: d for d in cv.lab.decisions()}
    own = cv.config.slot_models("private")
    private_from: dict[str, int] = {}  # conversation -> its first answer from the private slot
    for turn, d in decisions.items():
        if d["slot"] == "private":
            private_from[d["thread"]] = min(turn, private_from.get(d["thread"], turn))
    for model in own:
        for r in cv.store.db.execute("SELECT thread, MIN(id) id FROM turns WHERE role = 'assistant' AND model = ? GROUP BY thread", (model,)).fetchall():
            if r["id"] not in decisions:
                private_from[r["thread"]] = min(r["id"], private_from.get(r["thread"], r["id"]))
    out = []
    for r in rows:
        meta = json.loads(r["meta"] or "{}")
        # an answer logged before 1.0.7 does not say whether its request looked private; and a later pattern may know more
        if meta.get("private", "not known") or meta.get("after_private") or meta.get("stayed_private") \
                or r["turn"] >= private_from.get(r["thread"], r["turn"] + 1) or not r["question"].strip() \
                or routing.private_in([{"role": "user", "content": r["question"]}, {"role": "assistant", "content": r["answer"]}]):
            continue
        d = decisions.get(r["turn"]) or {}
        out.append({"turn": r["turn"], "question": r["question"], "model": r["model"], "asked": d.get("asked", ""),
                    "slot": d.get("slot", ""), "kind": d.get("kind", ""), "attempts": len(d.get("steps") or [1]),
                    "rating": ratings.get(r["turn"], 0),
                    "rules_slot": routing.rule_slot(cv.config, classify(r["question"]))[0]})
    return out
