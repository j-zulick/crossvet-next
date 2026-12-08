"""A keyless replay of a recorded two-vendor chat: no network, no keys, nothing billed.

The answers and token counts below are copied from the printed output of a real run
(``docs/live-runs/2026-11-26-v3.5.0.md``). They are labeled recordings, not live answers and not the
raw API responses. Everything else is Crossvet's own code: the conversation is passed to each model
by the same path a live chat uses, prices come from the built-in model table, the cost table is the one
``/cost`` prints, and the spend cap is the one that stops a live call. The recorded models stand in for
the vendors, and each one checks what it was sent before it answers.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from crossvet.config import parse
from crossvet.core import Answer, BudgetExceeded, Crossvet
from crossvet.providers import Reply, text_of
from crossvet.store import Store

SOURCE = "docs/live-runs/2026-11-26-v3.5.0.md"
RECORDED_AT = "2026-11-26 21:35 UTC"
LABEL = (f"RECORDED REPLAY: answers and token counts from the run of {RECORDED_AT} ({SOURCE}). "
         "No network, no keys, nothing billed; prices from Crossvet's model table.")


@dataclass(frozen=True)
class Step:
    """One recorded turn: who answered, what they were asked, and what the run printed."""

    model: str
    question: str
    answer: str
    input_tokens: int
    output_tokens: int
    seconds: float
    short: str = ""
    must_see: str = ""  # text the model must find in the thread it is sent, or the replay fails


STEPS = (
    Step("anthropic:claude-haiku-5-5",
         "Write a one-line online listing title for a 2021 Toyota Tacoma SR5, 34,210 miles, $31,995, at Sarasota Ford. "
         "Title only.",
         "2021 Toyota Tacoma SR5 | 34,210 Miles | $31,995 | Sarasota Ford", 64, 42, 0.7, short="haiku"),
    Step("openai:gpt-6.1-sol",
         "Now cut that title to 60 characters or fewer for a text message. Title only.",
         "2021 Toyota Tacoma SR5 | 34,210 mi | $31,995 | Sarasota Ford", 89, 139, 3.3, short="sol",
         must_see="2021 Toyota Tacoma SR5 | 34,210 Miles | $31,995 | Sarasota Ford"),
)
CAP_MODEL = "anthropic:claude-opus-5-5"
CAP_USD = 0.005
MAX_OUTPUT_TOKENS = 300
CAP_QUESTION = "How many characters is your last title? Number only."
UNPRICED_MODEL = "ollama:llama3.2"  # not in the model table: nothing is called for it, only its price is looked up


class Recorded:
    """Stands in for the vendors: answers each step in order and records what it was sent."""

    def __init__(self) -> None:  # noqa: D107
        self.sent: list[tuple[str, list[dict[str, Any]]]] = []

    def stream(self, model: str, messages: list[dict[str, Any]], _max_tokens: int) -> Iterator[str | Reply]:
        """Answer the next recorded step, after keeping a copy of the thread it was sent."""
        index = len(self.sent)
        self.sent.append((model, [dict(m) for m in messages]))
        if index >= len(STEPS):  # a call the replay expected to be stopped: answer nothing, so the checks fail
            yield Reply(text="(not recorded)", model=model, input_tokens=0, output_tokens=0, seconds=0.0)
            return
        if STEPS[index].model != model:
            raise AssertionError(f"the replay has no recorded answer for call {index + 1} to {model}")
        step = STEPS[index]
        yield step.answer
        yield Reply(text=step.answer, model=model, input_tokens=step.input_tokens, output_tokens=step.output_tokens,
                    seconds=step.seconds)


def priced_part(answer: Answer) -> str:
    """Return the cost part of an answer's footer, as a live answer would print it."""
    return answer.footer().split(" · ")[2]


def run(write=print) -> int:
    """Play the recorded chat through Crossvet and check each claim; return 0 when every check passes."""
    settings = {
        "default_model": "haiku",
        "models": [*(s.model for s in STEPS), CAP_MODEL],
        "names": {"haiku": STEPS[0].model, "sol": STEPS[1].model, "opus": CAP_MODEL},
        "limits": {"max_usd_per_day": 0, "max_usd_per_call": CAP_USD, "max_output_tokens": MAX_OUTPUT_TOKENS},
    }
    recorded = Recorded()
    cv = Crossvet(parse(settings, "recorded replay"), Store(":memory:"), streamer=recorded.stream)
    checks: list[tuple[str, bool]] = []
    thread = "recorded-replay"
    messages: list[dict[str, Any]] = []
    write(LABEL)
    write("")
    for number, step in enumerate(STEPS):
        if number:
            write(f"you> /model {step.short}")
            write(f"now talking to {step.model}")
        messages.append({"role": "user", "content": step.question})
        write(f"you> {step.question}")
        answer = cv.ask(step.model, messages, thread=thread, app="replay")
        write(f"{answer.model}> {answer.text}")
        write(f"[{answer.footer()}]")
        write("")
        messages.append({"role": "assistant", "content": answer.text})
        checks.append((f"{step.model} answered and is named on its answer", answer.model == step.model))
        if step.must_see:
            seen = "\n".join(text_of(m.get("content")) for m in recorded.sent[number][1])
            checks.append((f"{step.model} was sent the earlier answer from {STEPS[number - 1].model}",
                           step.must_see in seen))
        checks.append((f"{step.model} has a price, so its cost is counted", answer.cost is not None))
        if answer.cost is not None and 0 < answer.cost < 0.00005:
            checks.append((f"{step.model} cost ${answer.cost:.7f} prints <$0.0001, not $0.0000 (free)",
                           "<$0.0001" in answer.footer() and "$0.0000" not in answer.footer()))
    write("you> /cost")
    write(cv.cost_text(thread=thread, title="This conversation"))
    write("")
    calls_before = len(recorded.sent)
    messages.append({"role": "user", "content": CAP_QUESTION})
    write(f"Spend cap: [limits] max_usd_per_call = ${CAP_USD:.3f}, max_output_tokens = {MAX_OUTPUT_TOKENS}")
    write("you> /model opus")
    write(f"you> {CAP_QUESTION}")
    try:
        cv.ask(CAP_MODEL, messages, thread=thread, app="replay")
        write("error: the call was not stopped")
        stopped = False
    except BudgetExceeded as exc:
        write(f"stopped before the call: {exc}")
        stopped = True
    checks.append(("the per-call cap stopped the Opus request", stopped))
    checks.append(("no call was made for the stopped request", len(recorded.sent) == calls_before))
    write("")
    write(f"Unknown price is not zero (nothing is called): {UNPRICED_MODEL} is not in the model table.")
    unpriced = Answer(text="", model=UNPRICED_MODEL, thread=thread, cost=cv.config.cost(UNPRICED_MODEL, 1, 1))
    zero = parse({**settings, "prices": {UNPRICED_MODEL: {"input": 0, "output": 0}}}, "recorded replay")
    priced = Answer(text="", model=UNPRICED_MODEL, thread=thread, cost=zero.cost(UNPRICED_MODEL, 1, 1))
    write(f"  no [prices] entry:          {priced_part(unpriced)}")
    write(f"  [prices] input/output = 0:  {priced_part(priced)}")
    write("  The per-call cap can bound only a model with a price, and Crossvet never guesses one; add [prices] to cap it.")
    checks.append((f"{UNPRICED_MODEL} without a price shows 'price unknown', not $0.0000",
                   unpriced.cost is None and "price unknown" in unpriced.footer() and "$0.0000" not in unpriced.footer()))
    checks.append((f"{UNPRICED_MODEL} priced at zero shows $0.0000, not 'price unknown'",
                   priced.cost == 0 and "$0.0000" in priced.footer() and "price unknown" not in priced.footer()))
    write("")
    write("Checks:")
    for name, ok in checks:
        write(f"  {'pass' if ok else 'FAIL'}  {name}")
    failed = sum(not ok for _, ok in checks)
    write(f"{len(checks) - failed} of {len(checks)} checks passed. Live runs with your keys: crossvet chat; "
          "results of real runs: docs/live-runs/.")
    return 0 if not failed else 1
