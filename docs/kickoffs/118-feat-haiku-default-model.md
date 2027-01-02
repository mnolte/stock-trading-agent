# 118 · feat · Switch decisions and reviews to Claude Haiku 5.5

Kickoff for Devin. Start the session with: "Build docs/kickoffs/118-feat-haiku-default-model.md."

OpenAI shuts down `gpt-4.1-mini` and `gpt-4o-mini` on 14 January 2027. This item makes `claude-haiku-5-5` the default for live decisions, the weekly review, the daily briefing and verdicts. Spec: `docs/SPEC.md` → Model providers → **Default models**, Reviews → **Model and cost**, Ask → **Model**. Design: `design/screens/Settings.dc.html` (Model and reviews), `design/screenshots/Settings-model.png` and `Settings-model-390.png`, `design/changes/118-feat-haiku-default-model.md`. Item file: `docs/changes/118-feat-haiku-default-model.md`. Issue: #365.

```text
[118] feat: Switch decisions and reviews to Claude Haiku 5.5. Goal: a
fresh install uses claude-haiku-5-5 for live decisions, the weekly
review, the daily briefing and verdicts, and no code falls back to a
model that OpenAI shuts down on 14 January 2027.
Start from the latest main. One PR: "[118] feat: Switch decisions and
reviews to Claude Haiku 5.5", "Closes #365". Move this kickoff to
docs/kickoffs/archive/ with git mv in that PR. Set status: merged in
docs/changes/118-feat-haiku-default-model.md with a dated "build PR #n"
section. The PR changes backend/config.example.yaml, so it needs the
label "spec change".

Read first:
1. AGENTS.md (Commands: CI runs the tests) and docs/README.md.
2. docs/SPEC.md → Model providers → Default models; issue #365.
3. backend/app/llm/models.py (review_model, named_models);
   frontend/src/pages/Settings.tsx (DEFAULTS, the Ask model row).

Config (backend/config.example.yaml):
1. decision.model, reviews.models.weekly, reviews.models.briefing and
   reviews.models.verdict: claude-haiku-5-5.
2. The comment on ask.model: "budget: claude-haiku-5-5". Add a comment
   on the gpt-4o-mini and gpt-4.1-mini entries in models: "OpenAI shuts
   it down on 2027-01-14; kept so stored calls keep provider and price".
   Keep both entries. Leave effort, prices and every other key alone.

Backend:
3. Add live_model(config) to app/llm/models.py: it returns
   decision.model, or raises UnknownModelError naming the key when it is
   missing or empty. Use it in place of
   config.get("decision", "model", default="gpt-4o-mini") in
   app/llm/clients.py, app/llm/providers/openai.py,
   app/llm/providers/anthropic.py, app/eval_decision.py and
   app/replay.py. In app/api/routes.py (the settings payload) drop the
   default.
4. review_model: drop default="gpt-4o-mini". Keep the legacy
   reviews.model read; with neither key, raise UnknownModelError naming
   reviews.models.<task>.

Frontend (Settings.tsx):
5. DEFAULTS: 'decision.model' is 'claude-haiku-5-5 · Anthropic'. Add
   'reviews.models.weekly', '.briefing' and '.verdict' with the same
   text, and show them after each row's explanation, as in the design.
6. Ask model row: the help text ends "Budget: Haiku 5.5."; only
   claude-haiku-5-5 gets " · budget".

Tests (no network, each its own database, proven in CI):
- The example config gives claude-haiku-5-5 for all four tasks.
- live_model and review_model: the configured value (pass); a missing
  key raises and names the key (fail).
- No file under backend/app has "gpt-4o-mini" or "gpt-4.1-mini" as a
  default value.
- Resume with the new defaults: allowed with a passing Anthropic key and
  no OpenAI key; refused without the Anthropic key, and the message
  names it.
- A saved decision.model of gpt-4.1-mini still wins over the default.
- Existing tests that read the old defaults follow the new ones, at
  least test_pr29_keys.py (test_remove_in_use_key_refused and the resume
  tests) and test_reviews.py (review.model). A test that is about OpenAI
  sets its model itself. Don't weaken an assertion to make it pass.
Screenshots in docs/screenshots/118/: Settings → Model and reviews at
1440 and 390 px, next to design/screenshots/Settings-model.png and
Settings-model-390.png in the PR.

Rules: no prompt, schema, gate or effort change. Don't change saved
settings or add a migration: an install that saved an old model keeps it
until Marc changes it. No model branch outside app/llm (hard rule 21).

Done when: every point of issue #365 is met, CI is green and the PR
merges cleanly with main. Say in the PR that the install needs the
Anthropic key before it is deployed.
```

## Why

After 14 January every call to the two old models fails. A failed decision call becomes `no_call`, so the agent would stop opening trades. Haiku 5.5 costs $0.10 in and $0.50 out per million tokens for prompts up to 100,000 tokens, against $0.40 and $1.60 for `gpt-4.1-mini`.

## Assumptions

- Haiku keeps effort `low`, as the list has it today.
- Haiku's thinking counts toward the 2,048 output tokens per call. Whether that truncates answers has not been measured.
- The live install is switched in Settings before 14 January. It doesn't wait for this build.

## Open questions

- When do `gpt-4.1-mini` and `gpt-4o-mini` leave the `models` list? They stay for now, so they can still be picked after 14 January and would then fail. Proposed: a later item that hides retired models in the pickers.
