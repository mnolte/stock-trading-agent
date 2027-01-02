---
item: 119
type: fix
title: Frontend tests fail in a new year
status: merged
issue: 368
kickoff: —
spec_prs: []
build_prs: [369]
---

# 119 · fix · Frontend tests fail in a new year

## 2027-01-02 · build PR #369

Tests only; no change in the app. Dates show their year outside the current year, and 4 tests used 2026 sample dates with the real clock, so CI failed on `main` from 1 January 2027. They now pin the clock to the date of their sample data: `strategiesFormat.test.ts`, `universeFormat.test.ts` and the off-hours test in `pr17.e2e.ts`.
