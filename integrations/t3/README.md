# Crossvet in T3 Code (MCP)

**Verified on T3 Code 0.1.15 with its Codex agent.** T3 started Crossvet as an MCP server over stdio from the settings entry below. Two keyless `decide_claim` calls in T3 matched the CLI each time: on 3.11.0, on the reviewed 1.0.0 code that the v1.0.0 tag contains, and on the published v1.0.0 wheel. The same runs also checked routing with the optional BlockRun ranker on and off. Direct MCP stdio replay matched the CLI on all seven example packets.

Add Crossvet to `~/.t3/userdata/settings.json` under `mcpServers`:

```json
{"mcpServers": {"crossvet": {"enabled": true, "transport": {"type": "stdio", "command": "/absolute/path/to/crossvet", "args": ["mcp"], "env": []}}}}
```

- For `command`, give the absolute path to the Crossvet you installed (`command -v crossvet`, or the `bin/crossvet` of the release wheel's environment). The verified runs used an absolute path, so T3 started that exact version and not another `crossvet` on its PATH. Check it with `/absolute/path/to/crossvet --version`.
- `decide_claim` (is a search claim worth a page change?) needs no key and calls no model.
- Tools that call a model, such as `ask_model` and `review_diff`, need that vendor's key. Put it in `~/.config/crossvet/.env` ([Setup](../../docs/SETUP.md#keys)): `crossvet mcp` reads that file wherever T3 starts it. Never put a key's value in `settings.json`.
- Two models are involved. The **T3 chat model** is the one you talk to in T3. The **Crossvet task model** is the one Crossvet calls; `explain_route` names it, and so does the answer. Record both when you compare runs.

To check it in T3, ask a thread to call `crossvet` `decide_claim` with the contents of `docs/examples/claim-decisions/broad-saturday-claim.json`. Expected: `"decision": "review_claim"`, `"reason": "claim_broader_than_passage"`.

## Roll back

To go back to the 3.x line, use 3.11.1, which has the same per-call cap fix as 1.0.0 (3.11.0 does not):

```bash
uv tool install --force "git+https://github.com/j-zulick/crossvet@v3.11.1"
```

Then set `command` to that executable, open a new T3 thread and run the check above.

**Verified in T3 on 2026-12-08** (T3 Code 0.1.15, Codex agent), using the published v1.0.0 and v3.11.1 wheels, each in its own environment, with native routing and no keys:

1. With `command` set to the 1.0.0 executable, a new T3 thread started `crossvet mcp` from it. Both `decide_claim` checks matched the CLI.
2. Rollback: with `command` set to the 3.11.1 executable, a new thread started 3.11.1, and its `decide_claim` result matched the CLI.
3. Restore: with `command` set back to the 1.0.0 executable, the settings file was byte-identical to the 1.0.0 entry verified in step 1, so new threads start 1.0.0 again.

T3 starts the MCP server when a thread starts, so open a new thread after changing `command`.
