---
item: 116
type: fix
title: Review model calls hold database connections
status: merged
issue: 357
kickoff: —
spec_prs: []
build_prs: [358]
---

# 116 · fix · Review model calls hold database connections

## 2026-12-21 · build PR #358

Found in the live log of 21 December 2026: concurrent verdict composition hit SQLite's QueuePool ceiling (`size 5 overflow 10`) and the auth log scrubber failed on the same exhausted pool. Each verdict worker checked the monthly review spend, then kept that session's transaction and pooled connection open while it awaited the model. With `concurrency.max_requests` above the pool's 15 connections, the extra worker's synchronous pool checkout could block the event loop for the 30-second pool timeout.

`ReviewService._compose` now commits the read-only session transaction immediately before the model-call await, releasing the connection while the network request is in flight. The verdict, review, fallback-event and LLM-call writes after the call are unchanged. A regression test observes the pool from inside a verdict model call and requires zero checked-out connections. No spec, config, prompt or design change.
