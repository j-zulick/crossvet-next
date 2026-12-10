# Benchmarks

One row per published run, oldest first. Each run's page has the command, the per-model table and its limits. The code column names the release the run used and that release's commit in the earlier 3.x repository; this repository starts at 1.0.0, so those commits are not in its history.

| Date | Run | Code | Headline | Cost | Change vs previous |
|---|---|---|---|---:|---|
| 2026-11-25 | [Chat benchmark](2026-11-25/README.md): 28 dealer tasks, 6 models | 1.1.0 (`1e56982`) | Mean score 0.97 over 168 answers, 0 failed | $0.4778 | First run |
| 2026-11-26 | [Review, planted set](2026-11-26-review/README.md): 12 planted bugs, 6 reviewers | 3.1.0 (`7e915ba`) | 70 of 72 bugs caught | $0.1619 | First review run; not comparable with the chat run |
| 2026-11-26 | [Review, hard set](2026-11-26-review-hard/README.md): 12 subtler bugs and 6 clean changes | 3.5.0 (`8baddf4`) | 63 of 72 bugs caught; 0 of 36 false alarms | $0.2119 (+$0.0420 re-runs) | Harder set: 97% → 88% caught; false alarms measured for the first time |
| 2026-11-27 | [Review, hard set, three runs](2026-11-27-review-hard-repeat/README.md) | 3.6.0 (`5c76dab`) | 196 of 216 bugs caught; 0 of 108 false alarms | $0.6354 | Same changes as the hard set: 88% → 91% caught; false alarms still 0 |
| 2026-12-03 | [Grounded chat](2026-12-03-web/README.md): 5 web cases, with and without SerpVet sources | 3.9.0 (`0fb3bcd`) | Mean score 1.00 for 3 of 4 arms; GPT-6 Luna with sources 0.80 | $0.0032 | First grounded run |
| 2026-12-04 | [One reviewer or two](2026-12-04-two-arm/README.md): 6 fictional editorial cases, scripted verdicts | added before 3.11.0 (`55858b4`); replays on this release | Correct decisions 3 of 6 with one reviewer, 4 of 6 with two; 1 harmful change | $0 (no model called) | First two-arm run; replays offline |

Cost is what the providers reported for the run. Every set is small and synthetic, so read a row as which models fail a job, not as a general ranking.
