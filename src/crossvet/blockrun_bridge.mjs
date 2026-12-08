// Crossvet's bridge to BlockRun router-core (opt-in ranker). Reads one JSON request on stdin, prints one JSON line.
//
//   node blockrun_bridge.mjs /path/to/router-core/dist/index.js
//   stdin:  {"ladder": ["provider:model", ...], "ids": {"provider:model": "provider/model"},
//            "prices": {"provider:model": [input, output]}, "prompt": "...", "max_output_tokens": 1024}
//   stdout: {"order": ["provider:model", ...], "upstream_model": "...", "dropped": [...]}
//
// router-core only orders: each tier of each profile is router-core's own preference chain for that tier, cut to
// Crossvet's eligible ladder, followed by the rest of the ladder in Crossvet's order; every other model id the
// dependency knows is declared unavailable. So it can reorder the ladder but cannot pick a model Crossvet did not allow.
// Crossvet drops anything outside the ladder again and re-checks the result before dispatch. No network, no keys, no clock.
import { pathToFileURL } from "node:url";

const dist = process.argv[2];
if (!dist) {
  process.stderr.write("usage: blockrun_bridge.mjs DIST_INDEX_JS\n");
  process.exit(2);
}
const rc = await import(pathToFileURL(dist).href);

let raw = "";
for await (const chunk of process.stdin) raw += chunk;
const req = JSON.parse(raw);
const ladder = (req.ladder ?? []).filter((m) => typeof m === "string");
// Crossvet names models "provider:model"; router-core uses "provider/model". Map both ways, one to one.
const toRc = new Map(ladder.map((m) => [m, typeof req.ids?.[m] === "string" ? req.ids[m] : m]));
const fromRc = new Map([...toRc].map(([cv, rcId]) => [rcId, cv]));
if (fromRc.size !== toRc.size) throw new Error("two ladder models map to the same router-core id");
const rcLadder = ladder.map((m) => toRc.get(m));
if (ladder.length === 0) {
  process.stdout.write(JSON.stringify({ order: [], upstream_model: null, dropped: [] }) + "\n");
  process.exit(0);
}

const cfg = rc.DEFAULT_ROUTING_CONFIG;
const universe = new Set([
  ...Object.keys(rc.DEFAULT_MODEL_CAPABILITIES ?? {}),
  ...Object.keys(rc.LIVE_MODEL_PROFILES ?? {}),
  ...Object.keys(rc.HISTORICAL_MODEL_PROFILES ?? {}),
]);
for (const k of ["tiers", "agenticTiers", "ecoTiers", "premiumTiers"])
  for (const t of Object.values(cfg[k] ?? {})) [t.primary, ...t.fallback].forEach((m) => universe.add(m));
const allowed = new Set(rcLadder);
// router-core's preference for a tier, restricted to the ladder, then the rest of the ladder: never empty, never outside.
const cut = (t) => {
  const pref = t ? [t.primary, ...(t.fallback ?? [])].filter((m) => allowed.has(m)) : [];
  const chain = [...new Set([...pref, ...rcLadder])];
  return { primary: chain[0], fallback: chain.slice(1) };
};
const constrain = (set) => Object.fromEntries(["SIMPLE", "MEDIUM", "COMPLEX", "REASONING"].map((k) => [k, cut(set?.[k])]));
const pricing = new Map(
  Object.entries(req.prices ?? {})
    .filter(([id, p]) => toRc.has(id) && Array.isArray(p))
    .map(([id, [input, output]]) => [toRc.get(id), { inputPrice: input, outputPrice: output }]),
);
const decision = rc.route(req.prompt ?? "", undefined, req.max_output_tokens ?? 1024, {
  config: {
    ...cfg,
    tiers: constrain(cfg.tiers),
    agenticTiers: constrain(cfg.agenticTiers),
    ecoTiers: constrain(cfg.ecoTiers),
    premiumTiers: constrain(cfg.premiumTiers),
    promotions: [],
  },
  modelPricing: pricing,
  unavailableModels: [...universe].filter((m) => !allowed.has(m)).sort(),
  routingProfile: "auto",
  now: new Date("2026-01-01T00:00:00Z"),
});
const proposed = [...new Set([decision?.model, ...(decision?.candidates ?? [])].filter((x) => typeof x === "string"))];
process.stdout.write(
  JSON.stringify({
    order: proposed.filter((m) => allowed.has(m)).map((m) => fromRc.get(m)),
    upstream_model: decision?.model ?? null,
    upstream_tier: decision?.tier ?? null,
    dropped: proposed.filter((m) => !allowed.has(m)),
  }) + "\n",
);
