"""Opt-in BlockRun ranker: BlockRun's router-core may reorder the models Crossvet's rules already chose.

Off unless ``[router] ranker = "blockrun"``. It runs the pinned router-core build (a local file, given as
``[router] blockrun_dist`` or ``CROSSVET_BLOCKRUN_DIST``) with Node through ``blockrun_bridge.mjs``, once per
routed request, with no network, no key and no cost. The bridge gives router-core only Crossvet's eligible ladder
(every other model it knows is declared unavailable), and routing.py drops anything outside the ladder, keeps
Crossvet's order if the ranker fails, refuses an unpriced or over-cap model at the front under a per-call cap, and
gates the result before dispatch. A model you name is never routed, so the ranker never sees it.

Rollback: remove ``ranker`` from ``[router]`` (or set it to ``"native"``); routing is then exactly Crossvet's rules.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from importlib import resources
from pathlib import Path

from crossvet.classify import Task
from crossvet.config import Config

PINNED_REPO = "BlockRunAI/router-core"
PINNED_SHA = "c3be611388780775471fee19bb1352602d478ef8"
PINNED_DIST_SHA256 = "6a25d3efa64b208efb3a872e4dc2da7cdab4a8133c65a2138ce215a8994afcaf"  # dist/index.js at PINNED_SHA
DEFAULT_TIMEOUT = 5.0


class RankerUnavailable(RuntimeError):
    """The ranker cannot run (no Node, no router-core file, or a file that is not the pinned build)."""


def blockrun_id(model: str) -> str:
    """Crossvet's ``provider:model`` as router-core names it: ``anthropic:claude-opus-5-5`` -> ``anthropic/claude-opus-5.5``."""
    provider, _, name = model.partition(":")
    if provider == "anthropic":
        name = re.sub(r"-(\d{1,2})-(\d{1,2})$", r"-\1.\2", name)
    return f"{provider}/{name}" if name else model


def dist_sha256(path: str | Path) -> str:
    """SHA-256 of a router-core ``dist/index.js``."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class BlockRunRanker:
    """An ``Orderer`` (routing.py) backed by the pinned router-core. Any failure raises; routing keeps its own order."""

    wants_text = True  # routing.py passes the request's text as well as the ladder and task

    def __init__(self, cfg: Config, dist: str = "", *, node: str = "", timeout: float = DEFAULT_TIMEOUT) -> None:
        """Use ``dist`` (else ``[router] blockrun_dist``, else ``CROSSVET_BLOCKRUN_DIST``) with ``node`` (else PATH's)."""
        self.cfg = cfg
        self.dist = dist or cfg.blockrun_dist or os.environ.get("CROSSVET_BLOCKRUN_DIST", "")
        self.node = node or shutil.which("node") or ""
        self.timeout = timeout
        self.last: dict[str, object] = {}  # the bridge's last answer, for /why and tests

    def check(self) -> None:
        """Raise :class:`RankerUnavailable` unless Node and the pinned router-core build are both here."""
        if not self.node:
            raise RankerUnavailable("node is not installed")
        if not self.dist or not Path(self.dist).is_file():
            raise RankerUnavailable(f"router-core not found at {self.dist or '(no [router] blockrun_dist)'}")
        if dist_sha256(self.dist) != PINNED_DIST_SHA256:
            raise RankerUnavailable(f"{self.dist} is not router-core {PINNED_SHA[:7]}")

    def __call__(self, ladder: list[str], task: Task, text: str = "") -> list[str]:
        """Return router-core's order for ``ladder`` (only models in it); raise on any failure."""
        self.check()
        prices = {m: list(p) for m in ladder if (p := self.cfg.price(m)) is not None}
        request = {"ladder": ladder, "ids": {m: blockrun_id(m) for m in ladder}, "prices": prices, "prompt": text,
                   "max_output_tokens": self.cfg.max_output_tokens}
        bridge = resources.files("crossvet").joinpath("blockrun_bridge.mjs")
        with resources.as_file(bridge) as script:
            done = subprocess.run([self.node, str(script), self.dist], input=json.dumps(request), capture_output=True,
                                  text=True, timeout=self.timeout, env={"PATH": os.environ.get("PATH", "")},
                                  check=False)
        if done.returncode != 0:
            raise RankerUnavailable(f"router-core bridge exited {done.returncode}: {done.stderr.strip()[:200]}")
        answer = json.loads(done.stdout)
        if not isinstance(answer, dict) or not isinstance(answer.get("order"), list):
            raise RankerUnavailable("router-core bridge returned no order")
        self.last = answer
        return [m for m in answer["order"] if isinstance(m, str)]


def from_config(cfg: Config) -> BlockRunRanker | None:
    """Return the ranker ``[router] ranker`` asks for, or ``None`` for Crossvet's own routing."""
    if cfg.ranker != "blockrun":
        return None
    return BlockRunRanker(cfg, timeout=cfg.ranker_timeout)
