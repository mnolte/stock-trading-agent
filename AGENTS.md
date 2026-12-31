# AGENTS.md

Instructions for AI coding agents (Devin, Claude Code and others) working in this repo.

## Where answers live

- **`docs/SPEC.md` decides behaviour.** What the app does, every rule, threshold and gate.
- **`design/` decides look and wording.** Start at `design/DESIGN.md`. Copy text as written.
- If they disagree, the spec wins on behaviour and the design wins on look; list the difference in the PR description.
- `backend/config.example.yaml` holds every default from the spec. Thresholds live in config, never in code.

## Second brain

Marc keeps the overview of all projects in `mnolte/second-brain-notes`. This project's note is `notes/projects/stock-trading-agent.md` there.

- Before you start, read that note and follow "A work session" in the `AGENTS.md` of that repository, also when you finish.
- The note is a summary. This repository stays the source of truth for behaviour, work items and their status; don't copy those into the note.
- If you can't reach that repository, tell Marc at the start and continue with your task.

## How to work

- One work item per PR. Don't start the next item in the same PR.
- **Names** (`docs/work-items.md`):
  - branch `type/NNN-slug` (for example `fix/099-ko-overnight-exit`);
  - PR title `[NNN] type: Title`;
  - commits start with `[NNN]`;
  - screenshots in `docs/screenshots/NNN/`.
  Take the number and name from the kickoff's file name. An item without a kickoff claims its number by opening its issue `[NNN] Title` first (`docs/work-items.md` → NNN).
  - **One file per work item** (decided 15 Nov, item 102). From item 102 on, update the item's file `docs/changes/NNN-type-slug.md`, never `docs/CHANGES.md` or the register table in `docs/work-items.md`: add your PR to `build_prs`, set `status` (`building` while more PRs follow, `merged` in the PR that completes the item), and add a dated section `## YYYY-MM-DD · build PR #n` when the PR changes behaviour, config or prompts. Format: `docs/changes/README.md`. For items up to 101 keep updating their row and `docs/CHANGES.md` as before.
  - If the item has a GitHub issue (its file or row and its kickoff name it), write `Closes #<issue>` in the PR description, so GitHub closes the issue when the PR is merged. For an item built in several PRs, write `Part of #<issue>` in the earlier ones and `Closes #<issue>` in the last.
  - **A PR closes only issues it resolves** (decided 12 Nov, item 089). Before you mark a PR ready, for every issue it would close:
    1. Read the whole issue, comments included, not only its title or the kickoff.
    2. List every thing it asks for. Check each against what is on `main` plus this PR: the file and line, or the test that proves it.
    3. Write the result in the PR under "Issues closed": one line per issue with the points and where each is met.
    4. If a point is not done: do it, or change the line to `Part of #<issue>` and comment on the issue what is left. Never close an issue with an open point, and never drop a point silently.
  - GitHub closes on `close`, `closes`, `closed`, `fix`, `fixes`, `fixed`, `resolve`, `resolves`, `resolved` before `#n`, in the PR description and in commit messages. Write those words before an issue number only when you mean it; otherwise write `Refs #n` or `Part of #n`.
  - After the merge the issue must show as closed. If it stayed open (for example a typo in the keyword), close it with a comment naming the PR.
  - In the build PR itself, move the kickoff unchanged to `docs/kickoffs/archive/` with `git mv`, in the same PR as the code. For an item built in several PRs, the first PR moves it and the later ones read it from `archive/`. An unchanged move needs no `spec change` label; don't edit the file in the same move.
- **Ask instead of guessing.** If the spec is unclear, incomplete or contradicts itself on anything that changes behaviour, stop and ask in the PR. Don't invent a rule.
- Every rule and gate gets a test for the pass case and the fail case.
- Every behaviour change updates `docs/SPEC.md` (only when asked to) and adds a section to the item's file in `docs/changes/` (`docs/CHANGES.md` for items up to 101).
- If your PR touches a file listed in `.github/spec-paths.txt`, add the label `spec change` and say in the PR which spec files changed and why. Never commit spec or design files that belong to another PR.
- End every PR with: what was built, what was tested, what was not tested, deviations from the spec, design differences.

## Commands

**CI runs the tests, not the laptop** (decided 12 Nov, item 087). The full suites load every core of the development laptop for minutes. So:

- **Locally, run only what you changed**, and keep it under about a minute:

```bash
uv run ruff check <changed files>                      # not the whole tree
cd backend && uv run pytest tests/test_<area>.py -k <name>   # the tests for your change, no -n auto
cd frontend && pnpm exec vitest run <changed test file>
cd backend && uv run pytest tests/test_<area>.py \
  --cov=app.<module> --cov-config=../pyproject.toml \
  --cov-report=term-missing        # coverage for one module
```

- **Never run locally:** `make test`, `make test-backend`, `make test-perf`, `make test-slow`, `make test-e2e`, the Playwright suite (with or without `E2E_COVERAGE=1`), `make security`, a full coverage run, or a Docker image build. CI runs all of them on every push to a pull request (`.github/workflows/ci.yml`, `image.yml`).
- **Push early, as a draft PR.** Open the pull request as a draft once the first commit builds, so CI starts working while you continue. Push in batches, not after every small commit: a new push cancels the run before it.
- **CI is the proof.** A step is done when its CI checks are green, not when a local run passed. Wait for the running checks; if one fails, read its log (`gh run view --log-failed`), fix it on the branch and push. Re-run locally only the one failing test.
- **Exceptions**, said in the PR under "Test plan": CI hasn't started a run for 30 minutes (then run the affected test files, not the suite); a failure that only shows locally; screenshots for a UI PR, which need the app in simulated mode. Stop every process you started when you're done (by its PID, hard rule 12): a forgotten Vite server or watcher costs CPU all day.
- **In kickoffs,** "make test and the e2e pass" means: they pass in CI.

What CI runs, for reference:

```bash
make lint        # ruff + mypy (backend), pnpm lint + pnpm typecheck (frontend)
make test        # pytest with sockets blocked, vitest, playwright e2e
```

`make dev` starts the backend (uvicorn --reload) and the Vite dev server; Ctrl-C stops both with a graceful shutdown. `make logs-reindex` rebuilds the log index from the log files. `make create-user` creates or resets the single account (server only). `deploy/` holds provision, deploy and restore scripts (see `docs/DEPLOY.md`); never run them from a PR. `make run` builds the GUI and serves everything from the backend on 127.0.0.1:SA_PORT. `MODE=simulated` with either command runs without network.

For isolated decision-drawer browser checks, run `cd frontend && E2E_DRAWER_ONLY=1 pnpm exec playwright test e2e/decision-drawer.e2e.ts`. This starts only Vite; the tests mock all API calls and the WebSocket. Add `E2E_SHOTS=1` to capture temporary desktop and phone screenshots.

## Hard rules

1. **Paper only.** Create the Alpaca trading client with `paper=True`. The live base URL must not appear anywhere in the repo; a test checks this. Refuse to start if the account is not a paper account.
2. **Every position has a broker-side stop.** Entries are bracket orders. A position found without a stop gets a protective stop immediately, then an alert.
3. **Never resend an order automatically.** After a timeout or error on an order call, reconciliation decides what happened.
4. **Exact money.** Use `Decimal` for prices, quantities and money in the backend. Whole shares only.
5. **Time is injected.** No `datetime.now()` in engine code; use the clock object. Every datetime is timezone-aware; ruff's `DTZ` rules are on. Schedule in `America/New_York` with `zoneinfo`; never hard-code a UTC or Amsterdam offset.
6. **No network in tests.** Every external service sits behind an interface with a fake. Sockets are blocked in the test setup.
7. **The model never overrides code.** Rules and risk gates run in code; invalid model output becomes `skip` (or `hold` for a position).
8. **Prompts are immutable once used.** Never edit a prompt file (`decision.v1.md`, `decision.v2.md`, …) after it has made a decision; create the next version. Never move a level or pick another option in code to make a model's choice pass.
9. **Secrets.** Keys are entered in Settings and stored encrypted (`secrets` table, `data/secret.key`). The API is write-only for keys. Never print, log, commit or send them to the frontend; tests use fake keys. The log scrubber covers exception messages and tracebacks in every handler, not only log messages. The same holds outside logs (item 081): a key must not appear in any text the app stores, shows, emails or gives to a model. Never put `str(exc)` into a notification, an event, a database row, an API answer or a tool result; use `safe_error(exc)`.
10. **Never open without sign-in.** Locally the backend binds to `127.0.0.1` with `SA_AUTH=off`. On any other address `SA_AUTH=required` is mandatory and the app refuses to start otherwise. Every route except `/healthz` and sign-in needs a session; a test walks the route table. Never publish the app port directly; only Caddy is public. One instance per Alpaca account: `SA_INSTANCE_ID` must differ per copy.
11. **Migrations are immutable once merged.** A schema change is always a new Alembic revision; never edit or reorder a merged one.
12. **Processes.** Never kill processes by name or broad pattern. Stop only a process you started, by its PID.
13. **No write lock across a network call.** Commit before any model, broker or data call; never keep a SQLite write transaction open while awaiting I/O. Live jobs and shadows share one event loop and one database file.
14. **No restarts during the session.** Don't restart, redeploy or migrate the running app between 09:30 and 16:00 New York time unless Marc asks for it or it's an emergency; say so in the PR if a change needs a restart.
15. **No silent failures.** No bare `except:`, no `except Exception: pass`, no catch that neither logs nor re-raises; use `logger.exception` (or log at WARNING for an expected condition with its reason). Start background tasks only through `spawn()`. Every component logs its steps at DEBUG and milestones at INFO with the cycle or request id in context. Never log keys, prompts or model responses.
16. **Clean shutdown.** Ctrl+C and SIGTERM must finish or interrupt work cleanly: never cut an order submission between sending and storing the answer, keep each unit of work in one transaction, and close the database and the log last.
17. **No day-trade logic.** The pattern day trader rule is retired (FINRA, 4 June 2026). Never read `pattern_day_trader`, `daytrade_count` or `daytrading_buying_power`; size against `cash`, never `buying_power`.
18. **Every request passes the request gate.** Host, Origin and `Sec-Fetch-Site` on writes, JSON-only write bodies and the body size cap apply to every `/api` route and the WebSocket; no route opts out, and sign-in comes on top of it, not instead. Start the server only through `python -m app.serve`; never pass `--host` or `--port` anywhere.
19. **Request input never becomes a path or an unbounded query.** Whitelist names with a regex and check the resolved path lies inside its base folder; clamp every `limit` and window; cap every export; bad input gets 422, never 500. Strip control characters from client text before logging it.
20. **Stored credentials go only where they were saved.** When the destination of a stored password or token changes (SMTP host, port or user; backup endpoint), require the credential again in the same request. Outbound URLs a user can set must be `https://` and must not point at a loopback or private address.
21. **One model client.** Engine code calls models only through the model client interface; OpenAI and Anthropic SDKs are imported only in their adapters under `app/llm/providers/`. Never branch on the provider in decision, risk or review logic, and never relax a check for one provider. Every model comes from the `models` list in config.

## Conventions

- Backend: Python 3.12, FastAPI, SQLAlchemy 2.x, Alembic, pydantic v2, `alpaca-py`, OpenAI SDK. Type hints everywhere; ruff and mypy clean.
- Frontend: React + TypeScript + Vite, pnpm. Colours, type and spacing only from `design/tokens.css`. One chart library: Lightweight Charts.
- Times stored in UTC; shown in Amsterdam time with New York time on hover.
- Money stored in USD; the EUR figure is display only, from the ECB daily rate.

## Don't

- Add a second chart library, a UI kit or TA-Lib.
- Add shorting, options, margin, fractional shares or extended-hours trading.
- Use Alpaca's clock-hour bars for signals; build session-aligned 1h bars from 5-minute bars.
- Edit `docs/SPEC.md` or the design files on your own initiative.
- Write anything into `design/`. PR screenshots go in `docs/screenshots/NNN/` (`docs/screenshots/pr-<n>/` for items up to 037).
- Mark a step done while tests fail or are skipped.
