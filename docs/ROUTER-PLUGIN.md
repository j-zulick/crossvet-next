# Router plug-ins

Crossvet chooses a model for `auto` with its own [rules](CHAT.md#letting-crossvet-choose-auto). A router plug-in is a Python package that may suggest something else. You do not need one: without it nothing here runs.

## Use one

Install it in the same environment as Crossvet, then name it in `crossvet.toml`:

```bash
uv tool install --force "git+https://github.com/j-zulick/crossvet-next@v1.1.0" --with "git+https://github.com/OWNER/THE-ROUTER"
```

```toml
[router]
plugin = "the-name-it-gives"    # "" (default) = none
ranker_timeout = 5.0            # seconds it has for one request, at most 600

[router.options]                # its own settings
```

`crossvet doctor` says whether it loads, and `crossvet route TEXT` and `/why` say what it suggested. To stop using it, set `plugin = ""`. It cannot be combined with `ranker = "blockrun"`.

**It suggests; Crossvet decides.**

- A model you name yourself is never routed, so the plug-in is not asked.
- Nothing that looks private is shown to it: not the request, not the conversation around it, not a request after a private answer.
- It may only choose among the models Crossvet offers it: callable, able to take the request, within the per-call cap. Anything else is dropped. While a cap is set, a model without a price is not moved forward (except on your own computer: `ollama`, `local`).
- Missing, broken or slow, it leaves Crossvet's own order, and the reason says so.

These checks catch mistakes. A plug-in is still code that runs with your rights, like any package: install only one you trust.

## Write one

```python
class Router:
    api = 1

    def suggest(self, request, ask):
        if "invoice" in request["text"].lower() and "strong" in request["ladders"]:
            return {"slot": "strong", "reason": "invoices need care"}
        return None                       # nothing to say: Crossvet's own choice stands

def make(options, history):               # options: [router.options]
    return Router()
```

```toml
# pyproject.toml of your package
[project.entry-points."crossvet.routers"]
my-router = "my_package:make"
```

`suggest` returns `None` or a dictionary with any of:

| Key | Meaning |
|---|---|
| `slot` | one of the names in `request["ladders"]` |
| `order` | models of that ladder, the ones to try first; the others follow in Crossvet's order (the first 100 are read) |
| `reason` | one line for `/why` (at most 200 characters) |

`request` is a copy, so changing it changes nothing. Later versions may add keys: ignore those you do not know.

| Key | Meaning |
|---|---|
| `api` | 1 |
| `text` | your latest message |
| `kind`, `difficulty`, `slot` | what the rules found: the kind of task, 1 to 3, and the slot |
| `ladders` | `{slot: [models]}`, in Crossvet's order: `quick`, `balanced` and `strong` when the kind of task alone chose the slot, otherwise only the slot in use |
| `prices` | `{model: [input, output]}` in USD per million tokens, or `None` |
| `routes` | `{kind: slot}`, the `[routes]` in use |
| `goal`, `wants_json` | the goal, and whether the answer must be JSON |
| `needs` | any of `images`, `files`, `audio`, `tools` |
| `input_tokens`, `output_tokens` | an estimate of the text, and the longest answer allowed |
| `failures` | `{provider: seconds ago}` for providers whose last call failed (no connection, a time limit, 408, 429, 5xx), until one answers |
| `preview` | whether the route is only being shown |
| `time_limit` | seconds for the whole suggestion |

`ask(model, messages)` asks one model and returns its text. It is `None` in a preview. The call goes through your spending caps, is logged as the app `router`, and is never judged. It refuses text that looks private, `auto`, a model without a price while a cap is set, a fourth call for one request, and any call after the time limit; the refusal is an exception.

`history(limit=1000, rated=False)` returns past answers (with `rated=True` only the ones you rated, which is much quicker on a long log), newest first, as `{turn, question, model, asked, slot, kind, attempts, rating, rules_slot}`. `asked` is the name of the request that let Crossvet choose, or "" for a model you named; `rating` is 1, -1 or 0; `rules_slot` is what the rules say today. Private answers, answers after a private one, and answers logged before 1.0.7 are left out.

`suggest` is called from several threads at once. Do not print: `crossvet mcp` talks over standard output.
