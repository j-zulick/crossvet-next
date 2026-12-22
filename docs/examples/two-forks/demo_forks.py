"""See Crossvet work with its two forks, with no key, no model call and no charge.

    uv run python docs/examples/two-forks/demo_forks.py
    uv run python docs/examples/two-forks/demo_forks.py --router-core ~/router-core   # an existing checkout

1. router-core (github.com/j-zulick/router-core, BlockRun's router-core at the pinned commit): the same three
   requests are routed with Crossvet's own order and with the opt-in ranker. The ranker may reorder Crossvet's
   ladder, never add to it. A changed router-core build is refused, and a private request never reaches it.
2. T3 Code (github.com/j-zulick/t3code): Crossvet is started the way T3 Code's `mcpServers` entry starts it
   (stdio, `crossvet mcp`), and every example packet in docs/examples/claim-decisions/ is sent to the keyless
   `decide_claim` tool. Each answer must match `crossvet claim --json` for the same packet.

`crossvet route` only explains a choice: it sends nothing. The placeholder keys below exist only so that the
OpenAI and Anthropic models count as available to the rules; no request is made with them. Needs git, Node 20.19+
and this repository's environment (`uv sync`). Exits 1 if any check fails.
"""

# ruff: noqa: T201  (a demo: it prints what it checks)
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROUTER_CORE_URL = "https://github.com/j-zulick/router-core.git"
PINNED_COMMIT = "c3be611388780775471fee19bb1352602d478ef8"
PINNED_DIST_SHA256 = "6a25d3efa64b208efb3a872e4dc2da7cdab4a8133c65a2138ce215a8994afcaf"
PACKETS = Path(__file__).resolve().parents[1] / "claim-decisions"
REQUESTS = [
    "Write a Python function parse_listing(s) that turns '2021 Toyota Tacoma SR5 - 34,210 mi - $31,995' into a dict",
    "Sarasota Ford is at 707 S Washington Blvd., Sarasota, FL 34236. What is its ZIP code? Number only.",
    "Summarize this dealer review in one sentence: great service, slow paperwork.",
]
PRIVATE = "[private] Draft the deposit receipt for card 4111 1111 1111 1111"
MODEL = re.compile(r"\b[a-z]+:[A-Za-z0-9._/-]*[A-Za-z0-9]")
RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    """Record one check and print PASS or FAIL."""
    RESULTS.append((name, ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}")


def sha256(path: Path) -> str:
    """Return a file's SHA-256 in hex."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reason(stderr: str) -> str:
    """Return the one line of git's error output that says what failed."""
    lines = stderr.strip().splitlines() or ["git gave no reason"]
    return next(
        (line for line in lines if line.startswith(("fatal:", "error:"))), lines[-1]
    )


def router_core(given: str, work: Path) -> Path | None:
    """Return dist/index.js of router-core at the pinned commit, from a clone of the given checkout or of the fork."""
    # Always work in a clone inside the temporary folder, so a checkout you pass in keeps its
    # branch and files: cloning a local path copies it without changing it.
    source = str(Path(given).expanduser()) if given else ROUTER_CORE_URL
    repo = work / "router-core"
    cloned = subprocess.run(
        ["git", "clone", "--quiet", "--no-checkout", source, str(repo)],
        capture_output=True,
        text=True,
    )
    if cloned.returncode != 0:
        print(f"{source} could not be cloned: {reason(cloned.stderr)}")
        return None
    switched = subprocess.run(
        ["git", "-C", str(repo), "checkout", "--quiet", PINNED_COMMIT],
        capture_output=True,
        text=True,
    )
    if switched.returncode != 0:
        print(
            f"{source} has no router-core commit {PINNED_COMMIT[:7]}: {reason(switched.stderr)}"
        )
        return None
    return repo / "dist" / "index.js"


def ladder(text: str) -> list[str]:
    """Return the first model and the fallbacks, in order, from `crossvet route` output."""
    first = re.match(r"\s*(\S+) answers\.", text)
    rest = text.split("Crossvet tries", 1)[1] if "Crossvet tries" in text else ""
    return ([first.group(1)] if first else []) + MODEL.findall(rest)


def route(crossvet: str, env: dict[str, str], settings: Path, text: str) -> str:
    """Run `crossvet route` with one settings file; return what it printed."""
    done = subprocess.run(
        [crossvet, "route", text],
        env={**env, "CROSSVET_CONFIG": str(settings)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return (done.stdout + done.stderr).strip()


def settings_files(
    crossvet: str, env: dict[str, str], work: Path, dist: Path
) -> dict[str, Path]:
    """Write settings for Crossvet's own order, the pinned ranker and a changed ranker build."""
    base = work / "base.toml"
    subprocess.run(
        [crossvet, "init", "--path", str(base), "--force"],
        env=env,
        check=True,
        capture_output=True,
    )
    text = base.read_text()
    tampered = work / "tampered-index.js"
    tampered.write_bytes(dist.read_bytes() + b"\n// one changed line\n")
    files = {}
    for name, lines in (
        ("native", ['ranker = "native"']),
        ("blockrun", ['ranker = "blockrun"', f'blockrun_dist = "{dist}"']),
        ("tampered", ['ranker = "blockrun"', f'blockrun_dist = "{tampered}"']),
    ):
        path = work / f"{name}.toml"
        path.write_text(
            text.replace("[router]\n", "[router]\n" + "\n".join(lines) + "\n", 1)
        )
        files[name] = path
    return files


def ranker_demo(crossvet: str, env: dict[str, str], work: Path, dist: Path) -> None:
    """Route the same requests with and without router-core, then the refusal cases."""
    print("\n== 1. router-core as Crossvet's opt-in ranker")
    print(
        f"  router-core {PINNED_COMMIT[:7]}, dist/index.js sha256 {sha256(dist)[:12]}…"
    )
    check(
        "router-core dist/index.js is the pinned build",
        sha256(dist) == PINNED_DIST_SHA256,
    )
    files = settings_files(crossvet, env, work, dist)
    for text in REQUESTS:
        native, ranked = (
            route(crossvet, env, files["native"], text),
            route(crossvet, env, files["blockrun"], text),
        )
        own, theirs = ladder(native), ladder(ranked)
        print(f"\n  Request: {text}")
        print(f"    Crossvet's order:   {' > '.join(own)}")
        print(
            f"    with router-core:   {' > '.join(theirs)}{'   (reordered)' if own != theirs else '   (same order)'}"
        )
        ran = "the ordering source chose" in ranked
        check("router-core ran and was named in the reason", ran)
        check(
            "only reordered: same models as Crossvet's ladder",
            ran and bool(own) and sorted(own) == sorted(theirs),
        )
    changed = route(crossvet, env, files["tampered"], REQUESTS[1])
    print(f"\n  A changed router-core build: {changed}")
    check(
        "a changed build is refused and Crossvet's order is kept",
        "failed" in changed
        and ladder(changed)
        == ladder(route(crossvet, env, files["native"], REQUESTS[1])),
    )
    private = route(crossvet, env, files["blockrun"], PRIVATE)
    print(f"\n  A private request with the ranker on: {private}")
    check(
        "a private request is not sent anywhere and never ranked",
        "looks private" in private and "ordering source" not in private,
    )


async def mcp_replay(crossvet: str, env: dict[str, str]) -> None:
    """Start `crossvet mcp` as T3 Code does and compare decide_claim with the CLI."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    print(
        '\n== 2. Crossvet as T3 Code starts it: an MCP server over stdio, command `crossvet`, args ["mcp"]'
    )
    params = StdioServerParameters(command=crossvet, args=["mcp"], env=env)
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        tools = sorted(tool.name for tool in (await session.list_tools()).tools)
        print(f"  {len(tools)} tools listed")
        check("decide_claim is listed", "decide_claim" in tools)
        for packet in sorted(PACKETS.glob("*.json")):
            reply = await session.call_tool(
                "decide_claim", {"packet": packet.read_text()}
            )
            got = json.loads(
                "".join(getattr(part, "text", "") for part in reply.content)
            )
            cli = subprocess.run(
                [crossvet, "claim", "--json", str(packet)],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            want = json.loads(cli.stdout)
            print(f"  {packet.name:28} {got.get('decision')} ({got.get('reason')})")
            check(
                f"{packet.name}: MCP answer matches the CLI",
                (got.get("decision"), got.get("reason"))
                == (want.get("decision"), want.get("reason")),
            )


def main() -> int:
    """Run both parts; return 1 if any check failed."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--router-core",
        default="",
        help="an existing router-core checkout (default: clone it)",
    )
    parser.add_argument(
        "--crossvet", default="", help="the crossvet command (default: the one on PATH)"
    )
    args = parser.parse_args()
    crossvet = args.crossvet or shutil.which("crossvet") or ""
    if not crossvet:
        print(
            "crossvet is not on PATH: run this with `uv run` from the repository, or pass --crossvet"
        )
        return 1
    node = shutil.which("node")
    version = (
        subprocess.run([node, "--version"], capture_output=True, text=True).stdout
        if node
        else ""
    )
    found = tuple(int(n) for n in re.findall(r"\d+", version)[:2])
    if len(found) < 2 or found < (20, 19):
        print(
            f"router-core needs Node 20.19 or later; found {version.strip() or 'no node'}"
        )
        return 1
    with tempfile.TemporaryDirectory(prefix="crossvet-forks-") as tmp:
        work = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
        env.update(
            HOME=str(work / "home"),
            CROSSVET_DB=str(work / "chat.db"),
            CROSSVET_LAB_DB=str(work / "lab.db"),
            OPENAI_API_KEY="placeholder-never-sent",
            ANTHROPIC_API_KEY="placeholder-never-sent",
        )
        (work / "home").mkdir()
        print(
            f"Crossvet: {subprocess.run([crossvet, '--version'], capture_output=True, text=True).stdout.strip()}"
        )
        dist = router_core(args.router_core, work)
        if dist is None:
            return 1
        ranker_demo(crossvet, env, work, dist)
        asyncio.run(
            mcp_replay(
                crossvet, {k: v for k, v in env.items() if not k.endswith("_API_KEY")}
            )
        )
    failed = [name for name, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
