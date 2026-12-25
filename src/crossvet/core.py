"""The one place every request goes through: name the model, guard the call, log the turn.

The terminal chat, the OpenAI-compatible server and the MCP server all call :class:`Crossvet`.
The request names its model (or gets ``default_model``). Only a request that names ``auto``, a slot
(``crossvet/strong``) or a goal (``crossvet/cheapest``) lets Crossvet choose (routing.py); then the
decision is recorded and the next model on the ladder is tried after an error, an empty answer or
invalid JSON (at most ``[router] max_steps`` times). The guards are code:

- a daily spend cap and a per-call worst-case estimate (``[limits]``), checked before the call;
- a provider that refuses your key, credit or billing is not called again until restart;
- one time limit and one output limit for every call.

A failed call to a model you named raises an error that names the model, so you can pick another:
nothing is retried and nothing switches models behind your back.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from crossvet import limits, providers, relay, routing
from crossvet.bench import strip_fences
from crossvet.classify import classifier_prompt, classify, read_kind
from crossvet.config import SLOTS, Config, callable_now, load
from crossvet.lab import Lab
from crossvet.providers import AccountError, Outage, ProviderError, Reply, text_of
from crossvet.store import Store, new_thread

SCORE_CACHE_SECONDS = 300  # how long routing reuses the leaderboard
KINDS_KEPT = 1000  # requests whose kind a small model named are remembered, so an agent's next step does not ask again


class BudgetExceeded(RuntimeError):
    """A spend cap stopped the call before it was made."""


@dataclass
class Answer:
    """One model's answer, as logged."""

    text: str
    model: str
    thread: str
    turn_id: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float | None = None
    seconds: float = 0.0
    truncated: bool = False
    stop: str = ""
    served_by: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    decision: dict[str, Any] | None = None  # set when Crossvet chose the model (auto, a slot or a goal)
    private: str = ""  # what made the request look private, whichever model answered
    after_private: bool = False  # the request held an answer you got by naming a model of the private slot
    grounding: Any = None  # a serpvet.Grounding when the answer was grounded in web sources

    def footer(self) -> str:
        """One line: model, tokens, cost and time (and the slot, when Crossvet chose)."""
        cost = "price unknown" if self.cost is None else usd4(self.cost)
        note = " · stopped at the output limit" if self.truncated else " · the answer was cut off" if self.stop == "error" else ""
        chose = f" · auto: {self.decision['slot']} slot, /why explains" if self.decision else ""
        web = f" · {len(self.grounding.sources)} web sources" if self.grounding is not None else ""
        return f"{self.model} · {self.input_tokens} in / {self.output_tokens} out · {cost} · {self.seconds:.1f} s{note}{chose}{web}"


Streamer = Callable[[str, list[dict[str, Any]], int], Iterator["str | Reply"]]
Relayer = Callable[[str, dict[str, Any], dict[str, Any]], tuple[dict[str, Any], Reply]]
RelayStreamer = Callable[[str, dict[str, Any], dict[str, Any]], Iterator["dict[str, Any] | Reply"]]


STOCK = {"", "ok", "okay", "yes", "no", "sure", "done", "hi", "hello", "hello there", "thanks", "thank you", "you re welcome",
         "you are welcome", "got it", "noted", "understood", "of course", "correct", "true", "false", "none"}  # replies that say nothing
STAYED = "(stayed in the private slot)"  # a record's note: nothing looked private, but it held an answer from that slot


def usd4(amount: float) -> str:
    """Dollars to four decimals; a positive amount that would round to $0.0000 prints as <$0.0001, never as free."""
    if 0 < amount < 0.00005:
        return "<$0.0001"
    return f"${amount:.4f}"


def usd(amount: float) -> str:
    """Dollars with cents, or four decimals under ten cents, so a small cap and estimate never print the same."""
    return f"${amount:.2f}" if amount >= 0.10 else usd4(amount)


def estimate_tokens(text: str) -> int:
    """Rough token count for ``text``."""
    return limits.tokens(text)


def problem(answer: Answer, wants_json: bool) -> str:
    """Return what is wrong with an answer, in words ("" when nothing is): decides escalation, in code."""
    if not answer.text.strip() and not answer.tool_calls:
        return "empty answer"
    if wants_json and not answer.tool_calls:
        try:
            json.loads(strip_fences(answer.text))
        except ValueError:
            return "invalid JSON"
    if answer.truncated:
        return "cut off at the output limit"
    return ""


def _all_text(message: dict[str, Any]) -> str:
    """Return the text of a message, whatever its parts are called."""
    content = message.get("content")
    if isinstance(content, list):
        return "\n".join(p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
    return text_of(content)


def _is_stock(answer: str) -> bool:
    """Whether an answer is one of the short replies that any conversation may hold ("OK.", "You're welcome!")."""
    return re.sub(r"[\W_]+", " ", answer.lower()).strip() in STOCK


def _number(text: str) -> float:
    """Read a JSON number so that 31000.0 and 31000, which a client may turn into each other, are the same."""
    value = float(text)
    return int(value) if value.is_integer() else value


def _call_print(call: Any) -> str:
    """Return a fingerprint of a tool call's name and arguments ("" when it has no arguments), to know it by without an id."""
    function = call.get("function") if isinstance(call, dict) else None
    if not isinstance(function, dict):
        return ""
    arguments = function.get("arguments")
    try:
        text = arguments if isinstance(arguments, str) else json.dumps(arguments, default=str)
        try:
            arguments = json.loads(text, parse_float=_number)
        except (ValueError, RecursionError):  # not JSON, or nested too deeply to read: known by its text
            arguments = text.strip()
        if not arguments:
            return ""
        text = json.dumps([str(function.get("name") or ""), arguments], sort_keys=True)
    except (ValueError, RecursionError):  # arguments no vendor could be sent
        return ""
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def last_user_text(messages: list[dict[str, Any]]) -> str:
    """Return the text of the latest user message ("" when there is none)."""
    return next((text_of(m.get("content")) for m in reversed(messages) if m.get("role") == "user"), "")



def output_limit(cfg: Config, body: dict[str, Any]) -> int:
    """Return the output limit a relayed request will carry, for the per-call cap.

    The caller's ``max_tokens`` or ``max_completion_tokens`` (the larger, when both are set); with neither, or with
    no usable value (null, zero, negative or not a number), ``[limits] max_output_tokens``. The relay sends this
    limit and nothing else, so the per-call cap prices what is sent.
    """
    asked = []
    for key in ("max_tokens", "max_completion_tokens"):
        value = body.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            asked.append(int(value))
        except (TypeError, ValueError, OverflowError):
            continue
    asked = [n for n in asked if n > 0]
    return max(asked) if asked else cfg.max_output_tokens

class Crossvet:
    """Ask a named model; guard the call; log the turn."""

    def __init__(self, config: Config | None = None, store: Store | None = None, *,  # noqa: D107
                 streamer: Streamer | None = None, relayer: Relayer | None = None,
                 relay_streamer: RelayStreamer | None = None, lab: Lab | None = None) -> None:
        self.config = config or load()
        providers.set_timeout(self.config.timeout_seconds)
        self.store = store or Store(self.config.store_path())
        self.lab = lab or Lab(":memory:" if self.store.path == ":memory:" else self.config.lab_path(self.store.path))
        self.streamer: Streamer = streamer or (lambda m, msgs, n: providers.stream(m, msgs, n))
        self.relayer: Relayer = relayer or (lambda m, body, state: relay.send(m, body, state))
        self.relay_streamer: RelayStreamer = relay_streamer or (lambda m, body, state: relay.send_stream(m, body, state))
        self.refused: set[str] = set()  # providers that refused the account in this process
        self.resting: dict[str, float] = {}  # provider -> until when ``auto`` puts it last ([router] cooldown_seconds)
        self.clock: Callable[[], float] = time.monotonic  # tests set it
        self._kinds: dict[str, str] = {}  # a request's fingerprint -> the kind a small model named ("" when it named none)
        self._learned: tuple[tuple[int, int], Any] | None = None  # the learned router, and the ratings it was built from
        self.rng = random.Random()  # exploration under [router] use = "scores"; tests seed it
        self.orderer: routing.Orderer | None = None  # an outside ordering source; it can only reorder the eligible ladder
        self._ranker_loaded = False  # [router] ranker is loaded on the first routed request, never for claims
        self._score_cache: tuple[float, dict[str, Any], bool] | None = None
        self.lock = threading.Lock()

    # --- guards ---

    def check(self, model: str, prompt_text: str, output_tokens: int | None = None) -> None:
        """Raise before the call when the provider refused the account earlier or a spend cap would be passed.

        ``output_tokens`` is the output limit the request will carry (default ``[limits] max_output_tokens``).
        """
        provider = providers.split(model)[0]
        if provider in self.refused:
            raise AccountError(f"{provider} refused your key, credit or billing earlier in this run, so {model} is not "
                               "called again; fix it with the provider and restart Crossvet, or pick another model")
        cfg = self.config
        if cfg.max_usd_per_day > 0:
            spent = self.store.spent_today()
            if spent >= cfg.max_usd_per_day:
                raise BudgetExceeded(f"the daily cap is reached: ${spent:.2f} of ${cfg.max_usd_per_day:.2f} "
                                     "([limits] max_usd_per_day)")
        if cfg.max_usd_per_call > 0:
            worst = cfg.cost(model, estimate_tokens(prompt_text), output_tokens or cfg.max_output_tokens)
            if worst is not None and worst > cfg.max_usd_per_call:
                raise BudgetExceeded(f"{model} could cost up to {usd(worst)} for this request, above the "
                                     f"{usd(cfg.max_usd_per_call)} per-call cap ([limits] max_usd_per_call)")

    def _failed(self, model: str, exc: ProviderError) -> None:
        """Remember a provider that refused the account, or that could not answer now."""
        provider = providers.split(model)[0]
        if isinstance(exc, AccountError):
            self.refused.add(provider)
        elif isinstance(exc, Outage) and self.config.cooldown_seconds > 0:
            self.resting[provider] = self.clock() + self.config.cooldown_seconds

    def _answered(self, model: str, reply: Reply) -> None:
        if reply.stop != "error":  # an answer cut off by an error is no sign that the provider is back
            self.resting.pop(providers.split(model)[0], None)

    # --- choosing (only when the request asks for it) ---

    def decide(self, name: str | None, messages: list[dict[str, Any]], author: str = "", *,
               sent_text: str | None = None, output_tokens: int | None = None,
               sent: list[dict[str, Any]] | None = None, thread: str | None = None,
               earlier: str = "", kind: str = "", tools: Any = None, relayed: bool = False) -> routing.Decision:
        """Choose a model for a request that named auto, a slot or a goal (nothing is called).

        ``sent_text`` is what the call will actually send when that is more than the messages (tools, web sources),
        so an ordering source is checked against the same size the per-call cap will be; ``output_tokens`` is the
        output limit it will carry (a relayed request may set its own). ``sent`` is the same for the private-text check,
        which also recognizes this ``thread``'s answers to private requests; ``earlier`` says why it is private otherwise.
        ``kind`` is what a small model called the request (:meth:`_named_kind`); ``tools`` and ``relayed`` describe an
        agent's request that is passed through whole.
        """
        board, trusted = self._scores() if self.config.router_use == "scores" else (None, True)
        if not self._ranker_loaded:
            self._ranker_loaded = True
            if self.orderer is None and self.config.ranker != "native":
                from crossvet import blockrun

                self.orderer = blockrun.from_config(self.config)
        size = None if sent_text is None else estimate_tokens(sent_text)
        cap_tokens = size if relayed else estimate_tokens(limits.joined(messages if sent is None else sent))  # as check counts it
        now = self.clock()
        return routing.decide(self.config, messages, name or "auto", input_tokens=size, output_tokens=output_tokens,
                              pinned=self.lab.pinned(),
                              store=self.store, author=author, sent=sent,
                              earlier=(earlier or self.private_answer(messages, thread)) if self.config.private_auto else "",
                              board=board, trusted=trusted, rng=self.rng, orderer=self.orderer, kind=kind,
                              learned=self.learned() if self.config.router_use == "learned" else None,
                              resting=[p for p, until in list(self.resting.items()) if until > now],
                              tools=tools, relayed=relayed, cap_tokens=cap_tokens)

    def learned(self) -> Any:
        """Return the router learned from your ratings (learned.py), rebuilt when a rating was added."""
        from crossvet import learned

        row = self.lab.db.execute("SELECT COUNT(*) n, COALESCE(MAX(id), 0) last FROM ratings").fetchone()
        version = (row["n"], row["last"])
        if self._learned is None or self._learned[0] != version:
            self._learned = (version, learned.learn(self.config, learned.examples(self)))
        return self._learned[1]

    def _named_kind(self, name: str | None, messages: list[dict[str, Any]], sent: list[dict[str, Any]], thread: str | None,
                    earlier: str = "") -> str:
        """Ask a small model for the kind of a request the rules call "general" ([router] classify_general; "" otherwise).

        Nothing is asked when anything that would be sent looks private or follows a private answer, whatever
        ``private_auto`` says. A failed call, a spending cap or any other answer leaves the rules' "general" in place.
        """
        cfg, text = self.config, last_user_text(messages)
        forced = (name or "").strip().lower().partition("/")[2]
        if not cfg.classify_general or forced in SLOTS or not text.strip() or len(text) > cfg.long_chars \
                or classify(text).kind != "general":
            return ""
        needs = limits.read(cfg, messages)
        if needs.images or needs.files or needs.audio or earlier or routing.private_in(sent) \
                or self.private_answer(messages, thread, named=True):
            return ""
        key = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        if key not in self._kinds:
            quick = [m for m in cfg.slot_models("quick") if callable_now(m)]
            model = cfg.classify_model or next(iter(routing.order(cfg, quick, "cheapest")), "")
            if not model:
                return ""
            kind = ""
            try:
                kind = read_kind(self.ask(model, classifier_prompt(text), app="classify").text) or ""
            except (RuntimeError, ValueError):  # a provider error or a cap: the request itself is still answered
                pass
            while len(self._kinds) >= KINDS_KEPT:
                self._kinds.pop(next(iter(self._kinds)), None)
            self._kinds[key] = kind
        return self._kinds[key]

    def private_answer(self, messages: list[dict[str, Any]], thread: str | None, *, slot: bool = True,
                       named: bool = False) -> str:
        """Say so when the messages hold an answer this conversation got to a private request ("" when they do not).

        The private text itself may no longer be sent (a web page, an old message), but such an answer can repeat it.
        With ``slot``, any answer from the ``private`` slot counts, also when you chose that slot yourself; with ``named``,
        also one from a model in it that you named. An answer is
        known by its text, a stock reply ("OK") only together with its question; or by a tool call's id, or by the call's
        name and arguments when either side has no id.
        """
        said = [m for m in messages if m.get("role") == "assistant"]
        if not thread or not said:
            return ""
        texts = {_all_text(m).split("\n\n[crossvet: ")[0].strip() for m in said}  # the server's /retry adds a footer
        asked = {_all_text(m).strip() for m in messages if m.get("role") == "user"}
        calls = [c for m in said for c in m.get("tool_calls") or [] if isinstance(c, dict)]
        calls += [{"function": m["function_call"]} for m in said if m.get("function_call")]  # the older form has no ids
        ids = {str(c["id"]) for c in calls if c.get("id")}
        prints = {_call_print(c) for c in calls} - {""}
        without_id = {_call_print(c) for c in calls if not c.get("id")} - {""}
        with self.lock:
            rows = self.store.db.execute(
                "SELECT a.id, a.model, a.content, a.meta, q.content question FROM turns a LEFT JOIN turns q ON q.id = a.id - 1 "
                "WHERE a.thread = ? AND a.role = 'assistant' ORDER BY a.id DESC", (thread,)).fetchall()
            chosen = {r["turn_id"] for r in self.lab.db.execute(
                "SELECT turn_id FROM decisions WHERE thread = ? AND slot = 'private'", (thread,)).fetchall()} if slot else set()
            if named:  # a turn without a decision was not routed: its model was named
                models = self.config.slot_models("private")
                routed = {r["turn_id"] for r in self.lab.db.execute("SELECT turn_id FROM decisions WHERE thread = ?", (thread,)).fetchall()}
                chosen |= {r["id"] for r in rows if r["model"] in models and r["id"] not in routed}
        everything = "\0".join(texts)
        for row in rows:
            meta = json.loads(row["meta"] or "{}")
            if not (meta.get("private") or (named and meta.get("after_private")) or row["id"] in chosen or (slot and meta.get("stayed_private"))):
                continue
            answer = row["content"].strip()
            same = answer in texts or (len(answer) >= 20 and answer in everything)
            called = ids.intersection(meta.get("calls") or []) or without_id.intersection(meta.get("call_prints") or []) \
                or prints.intersection(meta.get("calls_without_id") or [])
            if called or (answer and same and (not _is_stock(answer) or (row["question"] or "").strip() in asked)):
                return "an answer to a private request, in an earlier message"
        return ""

    def _note_private(self, sent: list[dict[str, Any]], messages: list[dict[str, Any]], model: str, thread: str | None) -> str:
        """Return what made a request look private, for its record; judging and citation checks read it later."""
        found = routing.private_in(sent) or self.private_answer(messages, thread, slot=False)
        if found or not self.private_answer(messages, thread):
            return found
        # staying in the slot you chose is not private by itself, but going back to auto afterwards is
        return STAYED if model in self.config.slot_models("private") else "an answer from the private slot, in an earlier message"

    def _after_private_model(self, messages: list[dict[str, Any]], thread: str | None) -> bool:
        """Whether the messages hold an answer you got here by naming a model of the ``private`` slot.

        Such an answer is not judged, nor is one that was given it to build on; ``auto`` may still choose any model.
        """
        return self.config.private_auto and bool(self.config.slot_models("private")) and bool(self.private_answer(messages, thread, named=True))

    def _scores(self) -> tuple[dict[str, Any], bool]:
        """Return the leaderboard and whether the judge is trusted, kept for five minutes."""
        from crossvet import score

        now = time.monotonic()
        if self._score_cache is None or now - self._score_cache[0] > SCORE_CACHE_SECONDS:
            self._score_cache = (now, score.leaderboard(self, 30), score.calibration(self)["trusted"])
        return self._score_cache[1], self._score_cache[2]

    def label(self, name: str | None) -> str:
        """Return the model a name means, or the name itself when Crossvet will choose."""
        return (name or "auto") if routing.is_auto(name) else self.config.resolve(name)

    def _tries(self, decision: routing.Decision) -> list[str]:
        return list(decision.ladder)  # routing.decide already keeps only the models escalation may try

    def _auto_stream(self, name: str, messages: list[dict[str, Any]], thread: str, app: str,
                     grounding: Any = None, earlier: str = "") -> Iterator[str | Answer]:
        sent = sent_text = None
        if grounding is not None:  # the web sources go into the prompt, so they count toward the cap
            from crossvet import serpvet

            sent = serpvet.grounded_messages(messages, grounding)
            sent_text = json.dumps(sent, default=str)
        kind = self._named_kind(name, messages, messages if sent is None else sent, thread, earlier)
        decision = self.decide(name, messages, sent_text=sent_text, sent=sent, thread=thread, earlier=earlier, kind=kind)
        tries, steps = self._tries(decision), []
        for i, model in enumerate(tries):
            last = i == len(tries) - 1
            held: list[str] = []  # JSON answers are held back until they are checked
            started, answer = False, None
            try:
                for item in self.ask_stream(model, messages, thread=thread, app=app, grounding=grounding, earlier=earlier):
                    if isinstance(item, Answer):
                        answer = item
                    elif decision.wants_json:
                        held.append(item)
                    else:
                        started = True
                        yield item
            except ProviderError as exc:  # an account refusal is one too: the next vendor may still answer
                steps.append({"model": model, "outcome": f"error: {str(exc)[:200]}"})
                if started or last:
                    raise
                continue
            assert answer is not None  # noqa: S101 - ask_stream always ends with an Answer
            wrong = problem(answer, decision.wants_json)
            if wrong and not started and not last and wrong != "cut off at the output limit":
                steps.append({"model": model, "outcome": wrong, "turn": answer.turn_id})
                continue
            yield from held
            steps.append({"model": model, "outcome": wrong or "ok", "turn": answer.turn_id})
            answer.decision = {**decision.as_dict(), "model": model, "steps": steps}
            self.lab.record_decision(answer.turn_id, thread, name, {**decision.as_dict(), "model": model}, steps)
            yield answer
            return

    # --- asking ---

    def ask_stream(self, model_name: str | None, messages: list[dict[str, Any]], *, thread: str | None = None,
                   app: str = "api", grounding: Any = None, earlier: str = "") -> Iterator[str | Answer]:
        """Stream the answer: each piece of text, then the logged :class:`Answer`.

        A named model answers, or Crossvet chooses when the name is auto, a slot or a goal. With ``grounding``
        (a :class:`crossvet.serpvet.Grounding`), the web sources go into the prompt as quoted, untrusted text and the
        turn log keeps which sources were used. ``earlier`` says why the request is private when its messages no longer
        show it (``/retry`` leaves the answer out).
        """
        if routing.is_auto(model_name):
            yield from self._auto_stream(str(model_name), messages, thread or new_thread(), app, grounding, earlier)
            return
        model = self.config.resolve(model_name)
        sent = messages
        if grounding is not None:
            from crossvet import serpvet

            sent = serpvet.grounded_messages(messages, grounding)
        self.check(model, "".join(text_of(m.get("content")) for m in sent))
        thread = thread or new_thread()
        reply: Reply | None = None
        try:
            for item in self.streamer(model, sent, self.config.max_output_tokens):
                if isinstance(item, Reply):
                    reply = item
                else:
                    yield item
        except ProviderError as exc:
            self._failed(model, exc)
            raise
        if reply is None:
            raise providers.ProviderError(f"{model} returned no answer")
        self._answered(model, reply)
        yield self._log(model, last_user_text(messages), reply, thread, app, grounding=grounding,
                        private=self._note_private(sent, messages, model, thread) or earlier,
                        after_private=self._after_private_model(messages, thread))

    def ask(self, model_name: str | None, messages: list[dict[str, Any]], *, thread: str | None = None,
            app: str = "api", grounding: Any = None, earlier: str = "") -> Answer:
        """Ask the named model and return the whole :class:`Answer`."""
        answer = None
        for item in self.ask_stream(model_name, messages, thread=thread, app=app, grounding=grounding, earlier=earlier):
            if isinstance(item, Answer):
                answer = item
        assert answer is not None  # noqa: S101 - ask_stream always ends with an Answer
        return answer

    def _relay_prepare(self, model_name: str | None, body: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
        """Resolve, guard, set the output limit, and find the kept reasoning for the tool results in the request."""
        model = self.config.resolve(model_name)
        messages = list(body.get("messages") or [])
        limit = output_limit(self.config, body)
        self.check(model, json.dumps(messages) + json.dumps(body.get("tools") or []), limit)
        # the request carries exactly the limit the cap priced, in the caller's own field (relay.py maps it per provider)
        field = "max_completion_tokens" if "max_completion_tokens" in body else "max_tokens"
        sent = {k: v for k, v in body.items() if k not in ("max_tokens", "max_completion_tokens")}
        sent[field] = limit
        call_ids = [str(c.get("id")) for m in messages for c in (m.get("tool_calls") or []) if c.get("id")]
        with self.lock:
            state = self.store.load_state(model, call_ids)
        return model, sent, state

    @staticmethod
    def _checked(body: dict[str, Any]) -> list[dict[str, Any]]:
        """Return what of an agent's request is checked for private text: its messages and its other fields.

        The other fields are passed on too (metadata, prediction); tool and format definitions are not checked.
        """
        other = {k: v for k, v in body.items() if k not in ("model", "messages", "tools", "functions", "response_format")}
        return [*(body.get("messages") or []), {"role": routing.REQUEST, "content": other}]

    def _candidates(self, model_name: str | None, body: dict[str, Any], thread: str | None) -> tuple[list[str | None], routing.Decision | None]:
        if not routing.is_auto(model_name):
            return [model_name], None
        messages = list(body.get("messages") or [])
        # the same size _relay_prepare checks against the per-call cap: the messages and the tools
        decision = self.decide(model_name, messages, sent_text=json.dumps(messages) + json.dumps(body.get("tools") or []),
                               output_tokens=output_limit(self.config, body),
                               sent=self._checked(body), thread=thread, tools=body.get("tools") or body.get("functions"),
                               relayed=True, kind=self._named_kind(model_name, messages, self._checked(body), thread))
        return list(self._tries(decision)), decision

    def _note(self, answer: Answer, decision: routing.Decision | None, name: str | None, steps: list[dict[str, Any]]) -> Answer:
        if decision is not None:
            steps.append({"model": answer.model, "outcome": "ok", "turn": answer.turn_id})
            answer.decision = {**decision.as_dict(), "model": answer.model, "steps": steps}
            self.lab.record_decision(answer.turn_id, answer.thread, str(name), {**decision.as_dict(), "model": answer.model}, steps)
        return answer

    def relay(self, model_name: str | None, body: dict[str, Any], *, thread: str | None = None,
              app: str = "api") -> tuple[dict[str, Any], Answer]:
        """Pass an agent's whole request (tools and tool results included) to the model; log the turn.

        With auto, a slot or a goal, an error moves to the next model on the ladder.
        """
        candidates, decision = self._candidates(model_name, body, thread)
        steps: list[dict[str, Any]] = []
        for i, name in enumerate(candidates):
            model, sent, state = self._relay_prepare(name, body)
            try:
                raw, reply = self.relayer(model, sent, state)
            except ProviderError as exc:
                self._failed(model, exc)
                steps.append({"model": model, "outcome": f"error: {str(exc)[:200]}"})
                if i == len(candidates) - 1:
                    raise
                continue
            self._answered(model, reply)
            answer = self._log(model, last_user_text(sent["messages"]), reply, thread or new_thread(), app,
                               private=self._note_private(self._checked(body), sent["messages"], model, thread),
                               after_private=self._after_private_model(sent["messages"], thread))
            return raw, self._note(answer, decision, model_name, steps)
        raise ProviderError("no model answered")  # pragma: no cover - the loop returns or raises

    def relay_stream(self, model_name: str | None, body: dict[str, Any], *, thread: str | None = None,
                     app: str = "api") -> Iterator[dict[str, Any] | Answer]:
        """Stream an agent's request: chat-completions deltas as they arrive, then the logged :class:`Answer`.

        With auto, a slot or a goal, an error before anything was streamed moves to the next model.
        """
        candidates, decision = self._candidates(model_name, body, thread)
        steps: list[dict[str, Any]] = []
        for i, name in enumerate(candidates):
            stream = self._relay_stream_one(name, body, thread=thread, app=app)
            try:
                first = next(stream)
            except ProviderError as exc:
                steps.append({"model": self.label(name), "outcome": f"error: {str(exc)[:200]}"})
                if i == len(candidates) - 1:
                    raise
                continue
            for item in itertools.chain([first], stream):
                if isinstance(item, Answer):
                    item = self._note(item, decision, model_name, steps)
                yield item
            return

    def _relay_stream_one(self, model_name: str | None, body: dict[str, Any], *, thread: str | None,
                          app: str) -> Iterator[dict[str, Any] | Answer]:
        model, sent, state = self._relay_prepare(model_name, body)
        reply: Reply | None = None
        try:
            for item in self.relay_streamer(model, sent, state):
                if isinstance(item, Reply):
                    reply = item
                else:
                    yield item
        except ProviderError as exc:
            self._failed(model, exc)
            raise
        if reply is None:
            raise providers.ProviderError(f"{model} returned no answer")
        self._answered(model, reply)
        yield self._log(model, last_user_text(sent["messages"]), reply, thread or new_thread(), app,
                        private=self._note_private(self._checked(body), sent["messages"], model, thread),
                               after_private=self._after_private_model(sent["messages"], thread))

    # --- web evidence (SerpVet, optional) ---

    def serpvet(self) -> Any:
        """Return a SerpVet client from the settings and environment; raise serpvet.NotConfigured when not set up."""
        from crossvet import serpvet

        client = getattr(self, "_serpvet", None)
        if client is None:
            client = serpvet.Client.from_config(self.config)
            self._serpvet = client
        client.new_turn()
        return client

    def ground(self, *, query: str = "", url: str = "", sources: str = "") -> Any:
        """Search the web for ``query`` (or read ``url``) through SerpVet and return the turn's grounding.

        ``sources`` overrides ``[serpvet] sources`` for this request (``both`` or ``google`` spend SerpVet's shared
        Google budget, so only a request that asks for Google should use them).
        """
        from crossvet import serpvet

        client = self.serpvet()
        if url:
            return serpvet.apply_guard(serpvet.read(client, url))
        return serpvet.apply_guard(serpvet.search(client, query, sources=sources or self.config.serpvet_sources,
                                                  max_results=self.config.serpvet_max_results))

    def auto_grounding(self, messages: list[dict[str, Any]], thread: str | None = None,
                       model: str | None = None, body: dict[str, Any] | None = None) -> Any:
        """With ``[serpvet] auto_fresh`` on and SerpVet set up, ground a request classified ``fresh``, unless the conversation looks private; else None.

        An answer from the ``private`` slot counts as private, unless ``model`` is that slot because you chose it.
        ``body`` is the app's whole request, whose other fields are checked too.
        A SerpVet failure is not fatal: the request is answered without sources and the reason is kept.
        """
        from crossvet import classify, serpvet

        if not self.config.serpvet_auto_fresh or not serpvet.configured(self.config):
            return None
        text = last_user_text(messages)
        chosen = (model or "").strip().lower() == "crossvet/private"
        if classify.classify(text).kind != "fresh" or (self.config.private_auto and (
                routing.private_in(self._checked({**(body or {}), "messages": messages})) or self.private_answer(messages, thread, slot=not chosen))):
            return None  # nothing from a private conversation is put into a web search nobody asked for
        try:
            g = self.ground(query=text[:300])
        except serpvet.SerpVetError as exc:
            g = serpvet.Grounding(query=text[:300], sources=[], status=f"unavailable: {exc}")
        g.kind = "auto_fresh"
        return g

    # --- logging ---

    def _log(self, model: str, question: str, reply: Reply, thread: str, app: str, grounding: Any = None,
             private: str = "", after_private: bool = False) -> Answer:
        cost = reply.cost if reply.cost is not None else self.config.cost(model, reply.input_tokens, reply.output_tokens)
        answer = Answer(text=reply.text, model=model, thread=thread, input_tokens=reply.input_tokens,
                        output_tokens=reply.output_tokens, cost=cost, seconds=reply.seconds, truncated=reply.truncated,
                        stop=reply.stop, served_by=reply.served_by, tool_calls=reply.tool_calls, dropped=reply.dropped, private="" if private == STAYED else private,
                        after_private=after_private)
        shown = reply.text or ("(tool calls: " + ", ".join(str((c.get("function") or {}).get("name", "?"))
                                                           for c in reply.tool_calls) + ")" if reply.tool_calls else "")
        meta = {"input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens, "seconds": reply.seconds,
                "served_by": reply.served_by, "stop": reply.stop, "private": "" if private == STAYED else private}
        if private == STAYED:
            meta["stayed_private"] = True
        meta["after_private"] = after_private
        if reply.first_piece_seconds is not None:
            meta["first_piece_seconds"] = reply.first_piece_seconds
        if reply.dropped:
            meta["dropped"] = reply.dropped
        if reply.tool_calls:
            meta["calls"] = [str(c["id"]) for c in reply.tool_calls if c.get("id")]
            meta["call_prints"] = [p for p in map(_call_print, reply.tool_calls) if p]
            meta["calls_without_id"] = [p for p in (_call_print(c) for c in reply.tool_calls if not c.get("id")) if p]
        if grounding is not None:
            answer.grounding = grounding
            meta["serpvet"] = grounding.as_meta()
            from crossvet import serpvet

            meta["serpvet"]["cited"] = serpvet.cited(reply.text, grounding)
        with self.lock:
            if reply.state:
                self.store.save_state(model, reply.state)
            self.store.add_turn(thread, app, "user", question)
            answer.turn_id = self.store.add_turn(thread, app, "assistant", shown, model=model, cost=cost, meta=meta)
        return answer

    # --- reading ---

    def models(self) -> list[dict[str, Any]]:
        """Return the model menu: each model, its short names, whether its key is set, its price, and which is the default."""
        default = ""
        try:
            default = self.config.resolve(None)
        except ValueError:
            pass
        rows = []
        for model in self.config.menu():
            price = self.config.price(model)
            rows.append({"model": model, "names": sorted(n for n, m in self.config.names.items() if m == model),
                         "ready": providers.available(providers.split(model)[0]), "default": model == default,
                         "price": price})
        return rows

    def cost_text(self, *, since: float = 0.0, thread: str | None = None, title: str = "Spend") -> str:
        """Spend per model as plain text."""
        rows = self.store.spending(since=since, thread=thread)
        if not rows:
            return f"{title}: nothing yet."
        lines = [f"{title}:"]
        for model, row in rows.items():
            unpriced = f" ({int(row['unpriced'])} without a price)" if row["unpriced"] else ""
            count = int(row["answers"])
            lines.append(f"  {model:<34} {count:>4} answer{'' if count == 1 else 's'}  {usd4(row['usd'])}{unpriced}")
        total = sum(r["usd"] for r in rows.values())
        lines.append(f"  {'total':<34} {'':>12} {usd4(total)}")
        return "\n".join(lines)

    def models_text(self) -> str:
        """Return the model menu as plain text."""
        lines = []
        for row in self.models():
            price = f"${row['price'][0]:g} / ${row['price'][1]:g} per M tokens" if row["price"] else "price not set"
            names = f" ({', '.join(row['names'])})" if row["names"] else ""
            flags = (" [default]" if row["default"] else "") + ("" if row["ready"] else " [no key]")
            lines.append(f"  {row['model']}{names}  {price}{flags}")
        return "Models (any provider:model works too):\n" + "\n".join(lines) if lines else \
            "No models yet: add an API key (see .env.example), then `crossvet models`."
