# A Codex handoff in a Herdr terminal, 2026-12-04

The question this run answers: can you hand a read-only task to Codex through Crossvet, see where it runs, and get the result back?

| | |
|---|---|
| Date | 2026-12-04, 07:40:21 to 07:40:36 UTC |
| Machine | macOS 27.0.1, arm64; Herdr core `hc` 0.1.23, Herdr app 0.1.20 |
| Crossvet | 3.10.0 (7917f9b), installed with `uv tool`, in a scratch checkout of the tag; settings `[handoff] runner = "herdr"` |
| Agent | Codex CLI 0.172.0, signed in with ChatGPT; model `gpt-6.2-sol`, sandbox `read-only`, approval `on-request` |
| Cost | Crossvet recorded $0 (no API call goes through Crossvet in a handoff; `crossvet doctor`: $0.0000 today). Codex reported 17,498 tokens, billed to the ChatGPT sign-in, not to an API key. No `crossvet cost` reading was taken before the run, so there is no before-value to compare; the after-run reading was $0.0000 today |
| Output | SHA-256 of everything `crossvet handoff` printed: `28b8e37698acd54c307471f6761744c5dc465ebf80aed9dee5b0f3d4128bd9b6` |

## 1. The Herdr checks that call no model

```
$ CROSSVET_LIVE=1 uv run pytest tests/live/test_herdr_live.py -q -rs
..                                                                       [100%]
2 passed in 2.35s
```

## 2. The handoff

```
$ crossvet handoff codex "List every relative link in README.md that points to a file or folder missing from this repository. Read only; change nothing. Answer with one line per broken link, or the single word NONE." --cwd <scratch checkout>
handoff #1 to codex in <scratch checkout>: done, 15 s
Herdr terminal t2
```

Only the final status (`done`) was recorded: nobody asked for the status while the handoff ran, so the statuses in between are not known.

Codex ran `codex exec --sandbox read-only` in its own Herdr terminal, named `crossvet-1` with the label `crossvet-handoff=1`. Herdr's record of it (`hc get --json t2`, trimmed):

```json
{"address": "t2", "name": "crossvet-1", "labels": {"crossvet-handoff": "1"},
 "argv": ["/opt/homebrew/bin/codex", "exec", "--sandbox", "read-only", "List every relative link in README.md …"],
 "state": "finished", "reason": "exited", "exit_code": 0}
```

`crossvet handoff result 1` brought back the terminal's transcript. Codex read README.md, listed its links with `rg` and checked each relative path with a short `perl` line, then answered:

```
codex
NONE
tokens used
17,498
```

The expected answer was also NONE: separately, all 28 relative file and folder references in the v3.10.0 README (20 different targets) resolve in the repository.

## What this shows, and what it doesn't

- Shown: a handoff submitted through Crossvet ran in a Herdr terminal you can find by name or label, finished with exit code 0, and its result came back through `crossvet handoff result` with the right answer.
- The transcript also holds two errors from this Mac's own Codex setup (a model-list refresh timed out; an MCP server configured in Codex answered with a web page). Neither came from Crossvet, and the run finished.
- Not shown: a handoff that is blocked and taken over in Herdr, a Claude Code handoff, a write task, or a handoff that outlives a Crossvet restart.
