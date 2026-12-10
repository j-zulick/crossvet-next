# A Claude Code handoff in a Herdr terminal, 2026-12-09

The question this run answers: does a read-only task handed to Claude Code through Crossvet run in a Herdr terminal and come back with the right answer, the same way the [Codex run of 2026-12-04](2026-12-04-herdr-handoff.md) did?

| | |
|---|---|
| Date | 2026-12-10, 04:21:34 to 04:21:50 UTC (2026-12-09 evening, US Eastern) |
| Machine | macOS 27.0.1, arm64; Herdr core `hc` 0.1.23, Herdr app 0.1.20 |
| Crossvet | 1.0.1 (66f488d), run from a scratch checkout with `uv run`; settings `[handoff] runner = "herdr"` |
| Agent | Claude Code 2.1.339, signed in with a claude.ai account; print mode (`claude -p TASK --output-format text`) |
| Cost | `crossvet doctor` said $0.0000 today both before and after the run (no API call goes through Crossvet in a handoff). Claude Code's own use is billed to its sign-in, not to an API key |
| Output | SHA-256 of everything `crossvet handoff` printed: `899b75510cad5d6d6484a45ecc6e34d40102d5f497d2a23ed109b0bf0a75e791` |

## 1. The Herdr checks that call no model

```
$ CROSSVET_LIVE=1 uv run pytest tests/live/test_herdr_live.py -q -rs
..                                                                       [100%]
2 passed in 2.62s
```

The exit code of pytest itself was 0 (checked directly, not through a pipe).

## 2. The handoff

```
$ crossvet handoff claude-code "List every relative link in README.md that points to a file or folder missing from this repository. Read only; change nothing. Answer with one line per broken link, or the single word NONE." --cwd <scratch checkout>
handoff #2 to claude-code in <scratch checkout>: done, 13 s
Herdr terminal t3

NONE

I checked all 35 relative links in README.md (23 unique targets). Every target is on disk and tracked by git. Web links weren't checked, and I didn't check whether `#section` anchors match real headings, since those point inside files rather than to missing files.
```

The status was read every 3 seconds while the handoff ran (times in UTC):

```
04:21:38  running
04:21:51  done, 13 s
```

The verdict comes from the recorded status (`crossvet handoff status 2` says done), not from the command's exit code.

The expected answer was worked out separately before the run: a short script that resolved every relative link in this README found none missing, so NONE.

## What this shows, and what it doesn't

- Shown: a Claude Code handoff runs in its own Herdr terminal, finishes as done, and its answer (NONE) matches the expected one.
- Not shown: a handoff that is blocked and taken over in Herdr, a write task, or a handoff that outlives a Crossvet restart.
