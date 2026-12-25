"""A slot picker learned from your own ratings, used only while it beats the rules on answers it has not seen.

Each answer you rated that ``auto`` chose is one example: the words of the question, and the slot that would have
served it. Rated good, that is the slot it had; rated bad, the next slot up (a bad answer from ``strong`` teaches
nothing). The model is multinomial naive Bayes, a word count per slot, in plain Python: no model is called and
nothing leaves this computer. It is rebuilt from the log when a rating changes, so there is nothing to train or keep.

``[router] use = "learned"`` uses it only when all of this holds; otherwise the rules decide and the reason says why:

- there are at least ``MIN_EXAMPLES`` examples;
- trained on the older 80%, it is right about the newest 20% more often than the rules are;
- it is at least ``MIN_CONFIDENCE`` sure about this request.

It picks among quick, balanced and strong only. Private requests, images, long requests, reviews, a slot or goal you
name and a route you accepted are decided before it.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from crossvet.classify import classify
from crossvet.config import Config
from crossvet.routing import AUTO_NAMES, LADDER, private_in, rule_slot

if TYPE_CHECKING:
    from crossvet.core import Crossvet

MIN_EXAMPLES = 30
MAX_EXAMPLES = 2000
HELD_OUT = 0.2
MIN_CONFIDENCE = 0.6

Example = tuple[str, str]  # the question, and the slot that would have served it


def words(text: str) -> list[str]:
    """Return the lower-case words and a few code marks of ``text``, at most 400."""
    return re.findall(r"[^\W_]+|[{}();=<>]", (text or "").lower())[:400]


@dataclass
class Bayes:
    """Word counts per slot."""

    slots: Counter[str] = field(default_factory=Counter)
    counts: dict[str, Counter[str]] = field(default_factory=dict)
    vocabulary: set[str] = field(default_factory=set)

    def predict(self, text: str) -> tuple[str, float]:
        """Return the likeliest slot for ``text`` and how sure the counts are of it (0 to 1)."""
        if not self.slots:
            return "", 0.0
        found, total, logs = words(text), sum(self.slots.values()), {}
        for slot, n in self.slots.items():
            counts = self.counts[slot]
            size = sum(counts.values()) + len(self.vocabulary) + 1  # one more for words never seen
            logs[slot] = math.log(n / total) + sum(math.log((counts[w] + 1) / size) for w in found)
        top = max(logs.values())
        shares = {slot: math.exp(value - top) for slot, value in logs.items()}
        best = max(shares, key=lambda slot: shares[slot])
        return best, shares[best] / sum(shares.values())


def fit(examples: list[Example]) -> Bayes:
    """Count the words of each slot's examples."""
    model = Bayes()
    for text, slot in examples:
        found = words(text)
        model.slots[slot] += 1
        model.counts.setdefault(slot, Counter()).update(found)
        model.vocabulary.update(found)
    return model


@dataclass
class Learned:
    """The slot picker, and how it did against the rules on the newest answers."""

    model: Bayes
    examples: int = 0
    held_out: int = 0
    right: int = 0        # of the held-out answers, how many it got right when trained on the others
    rules_right: int = 0  # and how many the rules got right

    @property
    def usable(self) -> bool:
        """Whether it may pick slots."""
        return self.examples >= MIN_EXAMPLES and self.right > self.rules_right

    def why(self) -> str:
        """Say how it did, and whether it is used."""
        if self.examples < MIN_EXAMPLES:
            return f"the learned router needs {MIN_EXAMPLES} rated answers that auto chose, and has {self.examples}"
        figures = f"on the newest {self.held_out} rated answers it was right {self.right} times and the rules {self.rules_right}"
        return figures if self.usable else f"the learned router is not better than the rules: {figures}"

    def choose(self, text: str) -> tuple[str, str]:
        """Return a slot and why, or "" and why the rules decide."""
        if not self.usable:
            return "", self.why()
        slot, sure = self.model.predict(text)
        if sure < MIN_CONFIDENCE:
            return "", f"the learned router is only {sure:.0%} sure"
        return slot, f"your ratings say {slot} serves requests like this ({sure:.0%} sure; {self.why()})"


def _teaches(slot: str, rating: int) -> str:
    if rating > 0:
        return slot
    return LADDER[LADDER.index(slot) + 1] if slot != LADDER[-1] else ""


def examples(cv: Crossvet) -> list[Example]:
    """Return what your ratings teach, oldest answer first; nothing private, forced, escalated or outside the ladder."""
    ratings = {r["turn_id"]: r["rating"] for r in cv.lab.ratings()}
    out: list[Example] = []
    for decision in cv.lab.decisions():
        rating = ratings.get(decision["turn_id"])
        if rating is None or decision["slot"] not in LADDER or decision["asked"].strip().lower() not in AUTO_NAMES \
                or len(decision["steps"]) > 1:
            continue
        row = cv.store.db.execute(
            "SELECT q.content question, a.meta FROM turns a JOIN turns q ON q.id = a.id - 1 AND q.thread = a.thread AND q.role = 'user' "
            "WHERE a.id = ? AND a.author NOT IN ('bench', 'compare', 'challenge', 'replay', 'judge', 'review', 'shadow', "
            "'citation-check', 'research', 'classify')", (decision["turn_id"],)).fetchone()
        meta: dict[str, Any] = json.loads(row["meta"] or "{}") if row else {}
        # an answer logged before 1.0.7 does not say whether its request looked private, so it teaches nothing
        if row is None or meta.get("private", "not known") or meta.get("after_private") or meta.get("stayed_private") \
                or not row["question"].strip() or private_in([{"role": "user", "content": row["question"]}]):
            continue
        slot = _teaches(decision["slot"], rating)
        if slot and rule_slot(cv.config, classify(row["question"]))[0] in LADDER:
            out.append((row["question"], slot))
    return out[-MAX_EXAMPLES:]


def learn(cfg: Config, found: list[Example]) -> Learned:
    """Build the slot picker from examples, oldest first, and compare it with the rules on the newest fifth."""
    cut = len(found) - max(1, round(len(found) * HELD_OUT)) if found else 0
    older, newest = found[:cut], found[cut:]
    trial = fit(older)
    return Learned(fit(found), len(found), len(newest),
                   sum(trial.predict(text)[0] == slot for text, slot in newest),
                   sum(rule_slot(cfg, classify(text))[0] == slot for text, slot in newest))
