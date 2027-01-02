---
item: 115
type: spec
title: Model prices changed (December 2026)
status: merged
issue: 346
kickoff: —
spec_prs: [366]
build_prs: []
---

# 115 · spec · Model prices changed (December 2026)

## 2027-01-02 · spec PR

The monthly price check (item 109) found 2 values in the `models` block of `backend/config.example.yaml` that differ from the providers' own pages. It found the same 2 on 2 December and on 2 January.

- **`claude-sonnet-5-5` `cached_input`: 0.20 → 0.10.** Anthropic prices cache reads on Sonnet 5.5 at 0.05x the input price. 0.20 is the price of Sonnet 5. With the old value the app overstated the cost of cached input, and Model costs understated what the cache saved.
- **`gpt-4o-mini` `cutoff`: 2023-10-31 → 2023-10-01.** OpenAI's model page says 1 October 2023.
- **`claude-haiku-5-5`:** prices unchanged. The comment now says they hold for prompts up to 100,000 tokens; longer prompts cost 5 times as much.
- `backend/tests/test_token_cost.py`: the expected cost of the mixed Sonnet 5.5 call follows the new price, $0.01489 → $0.01482.

Stored costs are not rewritten. The example config always loads, so the live install gets both values at its next deploy. Only a `config.yaml` that sets these 2 values itself needs the same change. The Settings design shows the new cached price with item 118.
