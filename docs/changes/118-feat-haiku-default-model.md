---
item: 118
type: feat
title: Switch decisions and reviews to Claude Haiku 5.5
status: ready
issue: 365
kickoff: 118-feat-haiku-default-model.md
spec_prs: [367]
build_prs: []
---

# 118 · feat · Switch decisions and reviews to Claude Haiku 5.5

## 2027-01-02 · spec PR

OpenAI shuts down `gpt-4.1-mini` and `gpt-4o-mini` on 14 January 2027. They were the defaults for live decisions, the weekly review, the daily briefing and verdicts. Marc chose `claude-haiku-5-5` for all four on 2 January 2027.

- **Model providers → Default models** (new): the new default, where it lives, what wins over it, the key it needs, what happens to the two old models, and the effect on backtests.
- **Overview, comparison table, Reviews → Cost and Model and cost, Backtesting → Before you run, Keys**: name the new default.
- **Ask → Model**: `gpt-4.1-mini` is no longer a budget choice. Three models keep a mark.
- Kickoff: `docs/kickoffs/118-feat-haiku-default-model.md`. `backend/config.example.yaml` changes in the build PR, because tests read the old defaults.

No change to prompts, the output schema, gates, risk rules or effort (`low`).
