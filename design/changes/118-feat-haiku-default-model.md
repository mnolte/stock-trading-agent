# 118 · feat · Switch decisions and reviews to Claude Haiku 5.5

## 2027-01-02 · spec PR

- **`Settings.dc.html` → Model and reviews:** the default and the selected model for Decisions, Weekly review, Daily briefing and Verdicts are `claude-haiku-5-5 · Anthropic`. Ask's help text says "Budget: Haiku 5.5." and the two retiring OpenAI models lose their budget mark.
- **Models table:** "used by" follows the new defaults; a model nothing uses shows its provider alone. Sonnet 5.5's cached price is 0.10 (item 115).
- Screenshots re-rendered from the screen file: `Settings-model.png`, `Settings-model-390.png`.
- Other screens keep `gpt-4.1-mini` in their sample data. It is the model that made those calls in October 2026, and stored calls keep their model.
