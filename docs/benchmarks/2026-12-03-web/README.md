# Chat benchmark, 2026-12-03

| | |
|---|---|
| Date | 2026-12-03 |
| Models | `google:gemini-3.7-flash`, `google:gemini-3.7-flash:web`, `openai:gpt-6-luna`, `openai:gpt-6-luna:web` |
| Suite | `web`: 5 cases, 20 calls, 0 failed |
| Code answers | read, not run (parse and define the function) |
| Cost | $0.0032 (as reported by each provider) |
| Command | `crossvet bench --web -m google:gemini-3.7-flash -m openai:gpt-6-luna` |

## Score by kind of task

Mean score from 0 to 1 per kind, scored in code against each case's answer key; cost is the total for that kind.

```
kind       google:gemini-3.7-flash      google:gemini-3.7-flash:web  openai:gpt-6-luna            openai:gpt-6-luna:web        
fresh      1.00 $0.0001                 1.00 $0.0024                 1.00 $0.0001                 0.80 $0.0005                 
```

## Best value per slot

The cheapest model within 10% of the best score on the slot's kinds of task.


## Limits

- Every case is synthetic and small; a kind's score rests on 5 case(s).
- One run per model and case: a single answer can move a kind's score by a lot.
- Scores say which models fail a job, and on the hard suite which fall for its traps; they are not a general ranking.
- `results.jsonl` next to this page has every row: model, case, kind, score, cost, any error and the start of the answer.
