# BlockRun ranker (opt-in)

Crossvet's own rules choose the models for `auto` (see `crossvet route`). With the BlockRun ranker on, [BlockRun's router-core](https://github.com/BlockRunAI/router-core) may change the order of those models. It cannot add one. It is off unless you turn it on, and turning it off restores Crossvet's own routing exactly.

## Turn it on

You need Node 20.19 or later and a local copy of router-core at the pinned commit `c3be611388780775471fee19bb1352602d478ef8`. Crossvet checks the SHA-256 of `dist/index.js` (`6a25d3ef…afcaf`) before every use, and any other build counts as missing.

```bash
git clone https://github.com/j-zulick/router-core.git ~/router-core
git -C ~/router-core checkout c3be611388780775471fee19bb1352602d478ef8
```

[j-zulick/router-core](https://github.com/j-zulick/router-core) is a fork of [BlockRunAI/router-core](https://github.com/BlockRunAI/router-core) (MIT) that contains the pinned commit. Cloning the upstream repository instead works the same way: the commit and the `dist/index.js` check are identical.

```toml
[router]
ranker = "blockrun"
blockrun_dist = "/Users/you/router-core/dist/index.js"   # or set CROSSVET_BLOCKRUN_DIST
ranker_timeout = 5.0                                     # seconds
```

`crossvet route "your request"` then names the model router-core put first, after Crossvet's own reason.

## What it can and cannot do

- **It only reorders.** Crossvet builds the eligible ladder first: callable models, the private slot for a request that looks private, your slots, goal and pinned routes. router-core receives only that ladder. Each of its tiers is cut to the ladder, and every other model it knows is declared unavailable. Crossvet drops anything it proposes outside the ladder and records it as `dropped`.
- **It never decides by failing.** If Node or the router-core file is missing, the file is not the pinned build, the ranker exits with an error, prints something other than an order, or takes longer than `ranker_timeout`, Crossvet keeps its own order and says so in the reason.
- **Budget.** When `[limits] max_usd_per_call` is set, the ranker may not move a model with no price, or one whose worst case for the request as sent (the conversation, any tools and any web sources) is above the cap, ahead of where Crossvet put it, whether first or as a fallback. The worst case counts the output limit the request carries: a relayed request's own `max_tokens` or `max_completion_tokens`, otherwise `[limits] max_output_tokens`; the request is sent with that same limit. Crossvet keeps its own order instead. The per-call cap still stops any call above it before dispatch.
- **The gate.** Before anything is sent, Crossvet checks the final ladder again. Every model must be one the rules chose and must be callable. A private request may only go to the private slot. Under a cap, every model the ranker moved ahead of its place must be priced within the cap.
- **What never reaches it.** A model you name yourself, a request with no eligible model, and `crossvet claim` / the MCP tool `decide_claim` never load or run the ranker.
- **Cost.** It runs router-core's code locally, once per routed request, which adds about 0.2 seconds. There is no network call, no key and no charge. If the setting is on but router-core cannot run, every request falls back to Crossvet's order and the reason says why; check with `crossvet route`.

## Turn it off

Remove `ranker` from `[router]`, or set it to `"native"`. The next request is routed by Crossvet's rules alone.

## Why it is opt-in

On its own, router-core cannot enforce an allowed set, a provider or privacy policy, a budget, an explicit choice, or "no eligible model": its documented fallbacks still return a model. Inside Crossvet's rules and gate, it can only order models that already passed them.
