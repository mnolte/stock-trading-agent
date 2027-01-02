"""PR 20: log index (logs.db) and the logs API (docs/SPEC.md, Logging)."""

from __future__ import annotations

import json
import logging
import queue
import sqlite3
import time
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from app.log_index import (
    LogIndexHandler,
    fingerprint,
    index_available,
    prune_index,
    reindex,
)
from app.market.clock import FakeClock
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytestmark = pytest.mark.anyio


def _rec(
    msg: str,
    level: int = logging.INFO,
    logger: str = "test",
    **context: object,
) -> logging.LogRecord:
    record = logging.LogRecord(logger, level, __file__, 1, msg, (), None)
    record.context = context
    return record


@pytest.fixture(autouse=True)
def _clear_client_error_times() -> Generator[None, None, None]:
    """Module-global sender buckets leak between files under xdist —
    clear before and after (security/test_client_logs does the same)."""
    import app.api.routes as routes

    routes._client_error_times.clear()
    yield
    routes._client_error_times.clear()


def test_index_writes_and_queries(tmp_path: Path) -> None:
    db = tmp_path / "logs.db"
    handler = LogIndexHandler(db)
    handler.emit(_rec("hello world", logging.WARNING, cycle="c-0001"))
    handler.flush()
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT ts, level, logger, message, cycle, fingerprint "
            "FROM log_lines"
        ).fetchone()
        assert row[1] == "WARNING" and row[4] == "c-0001"
        assert row[3] == "hello world"
        fts = conn.execute(
            "SELECT rowid FROM log_lines_fts WHERE message MATCH 'hello'"
        ).fetchone()
        assert fts is not None


def test_index_failure_keeps_file_logging(tmp_path: Path) -> None:
    """A broken index reports to the fallback handler + stderr only."""
    db = tmp_path / "logs.db"
    db.write_bytes(b"not a database")
    fallback_lines: list[logging.LogRecord] = []
    fallback = logging.StreamHandler()
    fallback.emit = fallback_lines.append  # type: ignore[method-assign, assignment]
    handler = LogIndexHandler(db, file_fallback=fallback)
    handler.emit(_rec("still logged"))
    handler.flush()
    # The failed batch is dropped (never retried into a broken index) and
    # the half-open connection is closed so the next flush reconnects.
    assert handler._buffer == []
    assert handler._conn is None
    assert fallback_lines, "index failure must reach the file handler"


@pytest.mark.parametrize("bad_message", [False, True])
def test_malformed_record_reports_failure_and_listener_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bad_message: bool,
) -> None:
    fallback_lines: list[logging.LogRecord] = []
    fallback = logging.StreamHandler()
    fallback.emit = fallback_lines.append  # type: ignore[method-assign, assignment]
    handler = LogIndexHandler(tmp_path / "logs.db", file_fallback=fallback)
    record = _rec("bad record")
    if bad_message:
        record.msg = "bad %s %s"
        record.args = ("one",)
    else:
        record.created = float("inf")
    handler.emit(record)
    assert "log index write failed" in capsys.readouterr().err
    assert len(fallback_lines) == 1
    assert fallback_lines[0].event == "log_index.failed"  # type: ignore[attr-defined]
    handler.emit(_rec("good record", logging.WARNING))
    with sqlite3.connect(handler.db_path) as conn:
        assert conn.execute("SELECT message FROM log_lines").fetchall() == [("good record",)]
    handler.close()


def test_fingerprint_groups_recurring() -> None:
    """Same problem, different ids/numbers → one fingerprint."""
    a = fingerprint("broker.orders", "orders.submit_failed",
                    "NVDA: order submit failed: timeout 5.2s")
    b = fingerprint("broker.orders", "orders.submit_failed",
                    "AAPL: order submit failed: timeout 8.9s")
    assert a == b
    c = fingerprint("cycle", "cycle.failed", "cycle failed: boom")
    assert a != c


def test_index_available_and_prune(tmp_path: Path) -> None:
    db = tmp_path / "logs.db"
    assert not index_available(db)
    handler = LogIndexHandler(db)
    handler.emit(_rec("ancient"))
    handler.emit(_rec("recent"))
    handler.flush()
    assert index_available(db)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE log_lines SET ts = '2000-01-01T00:00:00.000Z' "
            "WHERE message = 'ancient'"
        )
        conn.commit()
    clock = FakeClock(datetime(2026, 11, 20, 12, 0, tzinfo=UTC))
    assert prune_index(db, keep_days=30, now=clock.now()) == 1
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT message FROM log_lines"
        ).fetchall() == [("recent",)]
    assert index_available(db)


def test_prune_index_without_log_lines_returns_zero(tmp_path: Path) -> None:
    """A logs.db whose schema was never written has nothing to prune —
    and a missing file is the same (item 110)."""
    now = FakeClock(datetime(2026, 11, 20, 12, 0, tzinfo=UTC)).now()
    assert prune_index(tmp_path / "missing.db", keep_days=30, now=now) == 0
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    assert prune_index(empty, keep_days=30, now=now) == 0


def test_handler_prunes_daily_with_keep_days(tmp_path: Path) -> None:
    """Item 106: the index follows the files' retention — rows older
    than keep_days are dropped by the handler's own daily prune."""
    db = tmp_path / "logs.db"
    handler = LogIndexHandler(db, keep_days=30)
    handler.emit(_rec("keep me"))
    handler.flush()
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO log_lines(ts,level,logger,message,context,cycle,"
            "symbol,process,pid,error_id,exception_type,exception_message,"
            "traceback,fingerprint) VALUES ('2000-01-01T00:00:00.000Z',"
            "'INFO','t','stale','{}',NULL,NULL,'app',1,NULL,NULL,NULL,NULL,'x')"
        )
        conn.commit()
    clock = FakeClock(datetime(2026, 11, 20, 12, 0, tzinfo=UTC))
    handler._prune_worker(30, clock.now())
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT message FROM log_lines").fetchall()
    assert rows == [("keep me",)]


def test_maybe_prune_runs_once_per_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.log_index as log_index

    calls: list[int] = []

    def fake_prune(
        db_path: Path, keep_days: int, now: datetime
    ) -> int:
        calls.append(keep_days)
        return 0

    monkeypatch.setattr(log_index, "prune_index", fake_prune)
    handler = LogIndexHandler(tmp_path / "logs.db", keep_days=30)
    handler._maybe_prune()
    deadline = time.monotonic() + 5
    while handler._pruning and time.monotonic() < deadline:
        time.sleep(0.01)
    assert calls == [30]
    handler._maybe_prune()
    handler.flush()
    time.sleep(0.05)
    assert calls == [30]
    handler._pruning = False


def _wait_prune(handler: LogIndexHandler) -> None:
    deadline = time.monotonic() + 5
    while handler._pruning and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not handler._pruning


def test_first_flush_on_fresh_database_never_reports_prune_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Item 110: the daily prune starts only after the schema exists —
    50 fresh databases, the race must not appear once."""
    fallback_lines: list[logging.LogRecord] = []
    fallback = logging.StreamHandler()
    fallback.emit = fallback_lines.append  # type: ignore[method-assign, assignment]
    for i in range(50):
        handler = LogIndexHandler(
            tmp_path / f"logs-{i}.db", keep_days=30, file_fallback=fallback
        )
        handler.emit(_rec("info line"))
        handler.emit(_rec("error line", logging.ERROR))
        handler.flush()
        _wait_prune(handler)
        handler.close()
    assert fallback_lines == []
    assert "log index write failed" not in capsys.readouterr().err


def test_prune_failure_reports_to_fallback_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A prune that fails for another reason goes to the file fallback
    and stderr at ERROR — never back through the index."""
    import app.log_index as log_index

    def boom(db_path: Path, keep_days: int, now: datetime) -> int:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(log_index, "prune_index", boom)
    fallback_lines: list[logging.LogRecord] = []
    fallback = logging.StreamHandler()
    fallback.emit = fallback_lines.append  # type: ignore[method-assign, assignment]
    handler = LogIndexHandler(
        tmp_path / "logs.db", keep_days=None, file_fallback=fallback
    )
    handler.emit(_rec("still indexed", logging.WARNING))
    handler.flush()
    handler._prune_worker(30, FakeClock(
        datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    ).now())
    assert len(fallback_lines) == 1
    assert fallback_lines[0].levelno == logging.ERROR
    assert fallback_lines[0].event == "log_index.failed"  # type: ignore[attr-defined]
    assert "OperationalError: disk I/O error" in fallback_lines[0].getMessage()
    assert "log index prune failed" in fallback_lines[0].getMessage()
    assert "log index write failed" in capsys.readouterr().err
    # The index got no line from the failure.
    with sqlite3.connect(handler.db_path) as conn:
        rows = conn.execute("SELECT message FROM log_lines").fetchall()
    assert rows == [("still indexed",)]
    handler.close()


async def test_prune_failure_creates_no_new_error_notification(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fallback report must not become a 'New error' notification."""
    from typing import Any

    import app.log_index as log_index
    from app.db.base import get_session_maker
    from app.db.models import Notification
    from fastapi import FastAPI
    from sqlalchemy import select

    def boom(db_path: Path, keep_days: int, now: datetime) -> int:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(log_index, "prune_index", boom)
    handler = cast(FastAPI, client.app).state.log_index_handler
    service = cast(Any, client.app).state.notification_service
    assert handler is not None
    handler._prune_worker(
        30, FakeClock(datetime(2026, 11, 20, 12, 0, tzinfo=UTC)).now()
    )
    await service.drain()
    with get_session_maker()() as session:
        rows = (
            session.execute(
                select(Notification).where(Notification.event == "new_error")
            )
            .scalars()
            .all()
        )
    assert rows == []


def test_maybe_prune_once_per_utc_day_with_fake_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two flushes on the same UTC day start one prune; past 00:00 UTC
    a second one; keep_days=None starts none."""
    import app.log_index as log_index

    calls: list[datetime] = []

    def fake_prune(
        db_path: Path, keep_days: int, now: datetime
    ) -> int:
        calls.append(now)
        return 0

    monkeypatch.setattr(log_index, "prune_index", fake_prune)
    clock = FakeClock(datetime(2026, 11, 20, 10, 0, tzinfo=UTC))
    handler = LogIndexHandler(
        tmp_path / "logs.db", keep_days=30, clock=clock
    )
    handler.emit(_rec("one"))
    handler.flush()
    _wait_prune(handler)
    handler.emit(_rec("two"))
    handler.flush()
    _wait_prune(handler)
    assert len(calls) == 1
    clock.advance(timedelta(hours=15))  # 2026-11-21 01:00 UTC
    handler.emit(_rec("three"))
    handler.flush()
    _wait_prune(handler)
    assert len(calls) == 2

    disabled = LogIndexHandler(
        tmp_path / "none.db", keep_days=None, clock=clock
    )
    disabled.emit(_rec("never"))
    disabled.flush()
    time.sleep(0.05)
    assert len(calls) == 2
    handler.close()
    disabled.close()


def test_flush_requeues_batch_while_index_locked(tmp_path: Path) -> None:
    """A writer holding the lock (the daily prune, a backup) must not
    cost indexed rows: the batch is kept and retried, not dropped."""
    db = tmp_path / "logs.db"
    handler = LogIndexHandler(db, keep_days=None)
    handler.emit(_rec("during lock"))
    handler._connect().execute("PRAGMA busy_timeout=50")
    blocker = sqlite3.connect(db, timeout=5)
    blocker.execute("PRAGMA journal_mode=WAL")
    blocker.execute("BEGIN IMMEDIATE")
    try:
        handler.flush()
        # Requeued, not dropped, and no failure was reported.
        assert len(handler._buffer) == 1
        assert handler._lock_streak == 1
    finally:
        blocker.rollback()
        blocker.close()
    handler.flush()
    assert handler._buffer == []
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT message FROM log_lines"
        ).fetchall() == [("during lock",)]


def test_reindex_rebuilds_from_files(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    line = {
        "ts": "2026-10-24T10:00:00.000Z",
        "level": "ERROR",
        "logger": "cycle",
        "event": "cycle.failed",
        "message": "cycle failed: boom",
        "context": {"cycle": "c-0001"},
        "process": "app",
        "pid": 1,
        "error_id": "e-abc123",
        "exception": {"type": "RuntimeError", "message": "boom",
                      "traceback": "tb"},
    }
    (log_dir / "stock-agent.log").write_text(json.dumps(line) + "\n")
    db = log_dir / "logs.db"
    assert reindex(log_dir, db) == 1
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT level, error_id, cycle FROM log_lines"
        ).fetchone()
        assert row == ("ERROR", "e-abc123", "c-0001")


def test_logs_api_paging_and_filters(client: TestClient) -> None:
    """/api/logs: filters, newest-first keyset paging (limit ≤ 200)."""
    handler = cast(FastAPI, client.app).state.log_index_handler
    assert handler is not None
    for i in range(5):
        handler.emit(_rec(f"line {i}", logging.WARNING,
                          symbol="NVDA", cycle="c-0001"))
    handler.emit(_rec("quiet", logging.DEBUG))
    handler.flush()

    data = client.get("/api/logs?levels=WARNING").json()
    assert data["index_available"] is True
    assert len(data["lines"]) == 5
    # Newest first.
    assert data["lines"][0]["message"] == "line 4"
    # Symbol + cycle filters.
    filtered = client.get("/api/logs?levels=WARNING&symbol=NVDA&cycle=c-0001")
    assert len(filtered.json()["lines"]) == 5
    empty = client.get("/api/logs?levels=WARNING&symbol=AAPL")
    assert empty.json()["lines"] == []
    # Search (FTS).
    found = client.get("/api/logs?levels=WARNING&search=line")
    assert len(found.json()["lines"]) == 5
    assert client.get("/api/logs?cursor=abc").status_code == 422


def test_logs_api_keyset_page_two(client: TestClient) -> None:
    """Page 2 starts right after page 1's last line — nothing skipped,
    nothing repeated — and the last page has no cursor."""
    handler = cast(FastAPI, client.app).state.log_index_handler
    for i in range(5):
        handler.emit(_rec(f"line {i}", logging.WARNING))
    handler.flush()
    page1 = client.get("/api/logs?levels=WARNING&limit=2").json()
    assert [line["message"] for line in page1["lines"]] == ["line 4", "line 3"]
    assert page1["next_cursor"] is not None
    page2 = client.get(
        f"/api/logs?levels=WARNING&limit=2&cursor={page1['next_cursor']}"
    ).json()
    assert [line["message"] for line in page2["lines"]] == ["line 2", "line 1"]
    page3 = client.get(
        f"/api/logs?levels=WARNING&limit=2&cursor={page2['next_cursor']}"
    ).json()
    assert [line["message"] for line in page3["lines"]] == ["line 0"]
    assert page3["next_cursor"] is None


def test_logs_api_limit_is_clamped_to_200(client: TestClient) -> None:
    handler = cast(FastAPI, client.app).state.log_index_handler
    for i in range(205):
        handler.emit(_rec(f"bulk {i}", logging.WARNING))
    handler.flush()
    data = client.get("/api/logs?levels=WARNING&limit=500").json()
    assert len(data["lines"]) == 200
    assert data["next_cursor"] is not None
    assert len(client.get("/api/logs?levels=WARNING&limit=0").json()["lines"]) == 1


def test_logs_api_summary_and_around(client: TestClient) -> None:
    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("a warning", logging.WARNING))
    err = _rec("an error", logging.ERROR, cycle="c-0001")
    err.error_id = "e-test01"
    handler.emit(err)
    handler.flush()

    summary = client.get("/api/logs/summary").json()
    assert summary["index_available"] is True
    assert any(p["level"] == "ERROR" for p in summary["problems"])
    assert any(d["count"] >= 1 for d in summary["days"])

    lines = client.get("/api/logs").json()["lines"]
    err_id = next(line["id"] for line in lines if line["level"] == "ERROR")
    around = client.get(f"/api/logs/{err_id}/around?window=2").json()
    assert around["center"] == err_id
    assert any(line["id"] == err_id for line in around["lines"])


def test_logs_review_keeps_fingerprint_verbatim(client: TestClient) -> None:
    """A fingerprint with a line break must round-trip: _one_line used to
    rewrite it, so the review never matched the index row."""
    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("boom\nTraceback (most recent call last):", logging.ERROR))
    handler.flush()

    problem = next(
        p
        for p in client.get("/api/logs/summary").json()["problems"]
        if "\n" in p["fingerprint"]
    )
    fp = problem["fingerprint"]
    resp = client.post(
        "/api/logs/review",
        json={
            "fingerprint": fp,
            "review": "fixed",
            "note": "patched",
            "level": problem["level"],
            "sample": problem["sample"],
        },
    )
    assert resp.status_code == 200
    again = next(
        p
        for p in client.get("/api/logs/summary").json()["problems"]
        if p["fingerprint"] == fp
    )
    assert again["review"] == "fixed"


def test_logs_summary_unreviewed_matches_readiness(client: TestClient) -> None:
    """``unreviewed`` is the Readiness count, not "has no review row": a
    ``fixed`` problem counts again once a newer line lands, ``expected``
    never does (docs/SPEC.md, Readiness — Errors in the log)."""
    from datetime import datetime

    from app.db.base import get_session_maker
    from app.db.models import LogReview

    handler = cast(FastAPI, client.app).state.log_index_handler
    assert handler is not None
    handler.emit(_rec("recurring boom", logging.ERROR))
    handler.flush()

    def problem() -> dict[str, object]:
        return cast(
            dict[str, object],
            next(
                p
                for p in client.get("/api/logs/summary").json()["problems"]
                if p["sample"].startswith("recurring boom")
            ),
        )

    fp = str(problem()["fingerprint"])
    # Inside the 10-session window (the test clock is frozen at
    # 2026-10-15 NY) but before any review.
    with sqlite3.connect(handler.db_path) as conn:
        conn.execute(
            "UPDATE log_lines SET ts = '2026-10-10T12:00:00.000Z' "
            "WHERE fingerprint = ?",
            (fp,),
        )

    assert problem()["review"] is None
    assert problem()["unreviewed"] is True

    def review(kind: str, at: str) -> None:
        with get_session_maker()() as session:
            session.add(
                LogReview(
                    fingerprint=fp, level="ERROR",
                    sample="recurring boom", review=kind, note="n",
                    reviewed_at=datetime.fromisoformat(at),
                    app_version="0.2.0",
                )
            )
            session.commit()

    # fixed after the last line: reviewed.
    review("fixed", "2026-10-12T00:00:00")
    assert problem()["review"] == "fixed"
    assert problem()["unreviewed"] is False

    # A newer line reopens it.
    with sqlite3.connect(handler.db_path) as conn:
        conn.execute(
            "UPDATE log_lines SET ts = '2026-10-14T12:00:00.000Z' "
            "WHERE fingerprint = ?",
            (fp,),
        )
    assert problem()["unreviewed"] is True

    # expected stays reviewed however often it recurs.
    review("expected", "2026-10-13T00:00:00")
    assert problem()["review"] == "expected"
    assert problem()["unreviewed"] is False


def test_logs_api_export(client: TestClient) -> None:
    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("exported", logging.WARNING))
    handler.flush()
    resp = client.get("/api/logs/export.jsonl")
    assert resp.status_code == 200
    assert "exported" in resp.text


def test_logs_routes_survive_a_schema_less_index(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A logs.db file without the log_lines table is "index unavailable",
    never a 5xx — a fresh data dir used to 503 with 'no such table'."""
    import app.log_index as log_index

    empty = tmp_path / "logs-empty.db"
    sqlite3.connect(empty).close()
    monkeypatch.setattr(log_index, "index_path", lambda config: empty)

    logs = client.get("/api/logs")
    assert logs.status_code == 200
    assert logs.json()["index_available"] is False

    around = client.get("/api/logs/1/around")
    assert around.status_code == 200
    assert around.json()["index_available"] is False

    export = client.get("/api/logs/export.jsonl")
    assert export.status_code == 200
    assert export.json()["index_available"] is False


def test_client_log_endpoint(client: TestClient) -> None:
    """Frontend errors land in the index at ERROR with logger 'frontend'."""
    resp = client.post(
        "/api/logs/client",
        json={"message": "react boundary: boom", "error_id": "e-front1",
              "tab_id": "t-test", "url": "http://localhost/"},
    )
    assert resp.status_code == 200
    handler = cast(FastAPI, client.app).state.log_index_handler
    # The listener thread dequeues asynchronously; under parallel test
    # load it can starve for seconds, so drain the queue ourselves —
    # whichever path wins, the row lands on the same handler.
    from app.logging_config import get_pipeline

    pipeline = get_pipeline()
    deadline = time.monotonic() + 10
    while True:
        if pipeline is not None:
            while True:
                try:
                    record = pipeline.queue.get_nowait()
                except queue.Empty:
                    break
                pipeline.listener.handle(record)
        handler.flush()
        data = client.get("/api/logs?logger=frontend").json()
        found = any("boom" in line["message"] for line in data["lines"])
        if found or time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    assert found


def test_client_log_rate_limit(client: TestClient) -> None:
    for _ in range(12):
        resp = client.post(
            "/api/logs/client",
            json={"message": "spam", "tab_id": "t-spam"},
        )
    assert resp.json() == {"logged": False, "rate_limited": True}


async def test_new_error_notification_once_per_fingerprint(
    client: TestClient,
) -> None:
    """The first ERROR fingerprint of the session sends one "New error"
    notification; the repeat and the next fingerprint behave per spec."""
    from typing import Any

    from app.db.base import get_session_maker
    from app.db.models import Notification
    from fastapi import FastAPI
    from sqlalchemy import select

    handler = cast(FastAPI, client.app).state.log_index_handler
    service = cast(Any, client.app).state.notification_service
    # Numbers fold in the fingerprint: lines 1 and 2 are one problem.
    handler.emit(_rec("broker call failed after 1 retries", logging.ERROR))
    handler.emit(_rec("broker call failed after 2 retries", logging.ERROR))
    handler.emit(_rec("a different failure", logging.ERROR))
    await service.drain()

    with get_session_maker()() as session:
        rows = (
            session.execute(
                select(Notification).where(Notification.event == "new_error")
            )
            .scalars()
            .all()
        )
    assert len(rows) == 2
    assert all(row.severity == "warning" for row in rows)
    assert all(row.link == "/logs" for row in rows)
    # The background worker and the manual drain can commit the two
    # rows in either order — assert on the set, not rows[0].
    bodies = [row.body or "" for row in rows]
    assert any("broker call failed" in body for body in bodies)
    assert any("a different failure" in body for body in bodies)


def test_library_loggers_warning_unless_library_debug(
    client: TestClient,
) -> None:
    """The name rule: every logger outside app/frontend drops below
    WARNING before the queue — any library, no name list (docs/SPEC.md,
    Logging). logging.library_debug lets them through again."""
    from app.config import get_config
    from app.logging_config import _LibraryFilter, get_pipeline

    pipeline = get_pipeline()
    assert pipeline is not None
    assert any(
        isinstance(f, _LibraryFilter)
        for f in pipeline._queue_handler.filters
    )

    def record(name: str, level: int) -> logging.LogRecord:
        return logging.makeLogRecord(
            {"name": name, "levelno": level, "levelname": logging.getLevelName(level),
             "msg": "noise", "args": ()}
        )

    lib_filter = _LibraryFilter()
    # DEBUG from real libraries and an invented one is dropped.
    for name in ("httpcore", "urllib3", "invented.library",
                 "uvicorn.access", "websockets"):
        assert not lib_filter.filter(record(name, logging.DEBUG)), name
        assert not lib_filter.filter(record(name, logging.INFO)), name
    # WARNING and above still pass; app/frontend pass at any level.
    assert lib_filter.filter(record("httpcore", logging.WARNING))
    assert lib_filter.filter(record("invented.library", logging.ERROR))
    assert lib_filter.filter(record("app.engine.executor", logging.DEBUG))
    assert lib_filter.filter(record("app", logging.DEBUG))
    assert lib_filter.filter(record("frontend", logging.INFO))

    get_config().yaml.setdefault("logging", {})["library_debug"] = True
    try:
        assert lib_filter.filter(record("urllib3", logging.DEBUG))
    finally:
        get_config().yaml["logging"]["library_debug"] = False


def test_error_summary_strips_urls_and_file_refs() -> None:
    from app.log_index import error_summary

    msg = (
        "Reviews screen failed to draw: "
        "TypeError: (facts.trades ?? []) is not iterable\n"
        "    at WeeklyView (http://127.0.0.1:5400/src/pages/Reviews.tsx:115:37)\n"
        "    at renderWithHooks (/app/node_modules/react-dom/client.js:1:1)"
    )
    summary = error_summary(msg)
    assert "http://127.0.0.1:5400" not in summary
    assert "Reviews.tsx" not in summary
    assert "client.js" not in summary
    assert summary.startswith("Reviews screen failed to draw")
    assert "\n" not in summary


def test_error_summary_bare_file_ref_and_length() -> None:
    from app.log_index import SUMMARY_LIMIT, error_summary

    msg = "SMTP authentication failed for user at /srv/app/config.py:42:9 " + "x" * 200
    summary = error_summary(msg)
    assert "config.py" not in summary
    assert len(summary) <= SUMMARY_LIMIT
    assert summary.endswith("…")


# ---- Item 100: the "Does it need you?" attention level -------------


def _attention(
    client: TestClient, needle: str, **params: str
) -> dict[str, object]:
    q = "&".join(f"{k}={v}" for k, v in params.items())
    summary = client.get(f"/api/logs/summary?{q}").json()
    return cast(
        dict[str, object],
        next(p for p in summary["problems"] if needle in str(p["sample"])),
    )


def test_attention_critical_and_unreviewed_error_act(
    client: TestClient,
) -> None:
    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("attn crit", logging.CRITICAL))
    handler.emit(_rec("attn err", logging.ERROR))
    handler.flush()
    assert _attention(client, "attn crit")["attention"] == "act"
    assert _attention(client, "attn err")["attention"] == "act"


def test_attention_warning_watch_threshold(client: TestClient) -> None:
    handler = cast(FastAPI, client.app) .state.log_index_handler
    for _ in range(5):
        handler.emit(_rec("attn warm five", logging.WARNING))
    for _ in range(4):
        handler.emit(_rec("attn warm four", logging.WARNING))
    handler.flush()
    assert _attention(client, "attn warm five")["attention"] == "watch"
    assert _attention(client, "attn warm four")["attention"] == "none"


def test_attention_reviewed_expected_is_none(client: TestClient) -> None:
    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("attn expected boom", logging.ERROR))
    handler.flush()
    fp = str(_attention(client, "attn expected boom")["fingerprint"])
    resp = client.post(
        "/api/logs/review",
        json={
            "fingerprint": fp,
            "review": "expected",
            "note": "outside failure",
            "level": "ERROR",
            "sample": "attn expected boom",
        },
    )
    assert resp.status_code == 200
    assert _attention(client, "attn expected boom")["attention"] == "none"


def test_attention_fixed_error_returning_is_act(client: TestClient) -> None:
    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("attn fixed boom", logging.ERROR))
    handler.flush()
    fp = str(_attention(client, "attn fixed boom")["fingerprint"])
    resp = client.post(
        "/api/logs/review",
        json={
            "fingerprint": fp,
            "review": "fixed",
            "note": "patched",
            "level": "ERROR",
            "sample": "attn fixed boom",
        },
    )
    assert resp.status_code == 200
    # It happens again after the review → unreviewed again.
    handler.emit(_rec("attn fixed boom", logging.ERROR))
    handler.flush()
    with sqlite3.connect(handler.db_path) as conn:
        conn.execute(
            "UPDATE log_lines SET ts = '2099-01-01T00:00:00.000Z' "
            "WHERE fingerprint = ? AND ts = (SELECT max(ts) FROM "
            "log_lines WHERE fingerprint = ?)",
            (fp, fp),
        )
        conn.commit()
    assert _attention(client, "attn fixed boom")["attention"] == "act"


def test_attention_counts_and_sort(client: TestClient) -> None:
    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("sort err", logging.ERROR))
    for _ in range(6):
        handler.emit(_rec("sort warm", logging.WARNING))
    handler.emit(_rec("sort quiet", logging.WARNING))
    handler.flush()
    summary = client.get("/api/logs/summary").json()
    ranked = [
        p for p in summary["problems"]
        if str(p["sample"]).startswith("sort ")
    ]
    assert [str(p["attention"]) for p in ranked] == ["act", "watch", "none"]
    counts = summary["attention_counts"]
    assert counts["act"] >= 1 and counts["watch"] >= 1


def test_attention_watch_min_count_setting(client: TestClient) -> None:
    """gui.log_watch_min_count is read live; bounds 1–1000."""
    from app.config import get_config

    handler = cast(FastAPI, client.app).state.log_index_handler
    handler.emit(_rec("attn once", logging.WARNING))
    handler.flush()
    try:
        get_config().yaml["gui"]["log_watch_min_count"] = 1
        assert _attention(client, "attn once")["attention"] == "watch"
        get_config().yaml["gui"]["log_watch_min_count"] = 1000
        assert _attention(client, "attn once")["attention"] == "none"
    finally:
        get_config().yaml["gui"]["log_watch_min_count"] = 5


def test_attention_count_scoped_to_period(client: TestClient) -> None:
    """Watch counts lines inside the chosen period only."""
    handler = cast(FastAPI, client.app).state.log_index_handler
    for _ in range(6):
        handler.emit(_rec("attn period", logging.WARNING))
    handler.flush()
    fp = str(_attention(client, "attn period")["fingerprint"])
    with sqlite3.connect(handler.db_path) as conn:
        # Four of the six lines fall outside the chosen period.
        conn.execute(
            "UPDATE log_lines SET ts = '2020-01-01T00:00:00.000Z' "
            "WHERE fingerprint = ? AND id IN (SELECT id FROM "
            "log_lines WHERE fingerprint = ? ORDER BY id LIMIT 4)",
            (fp, fp),
        )
        conn.commit()
    p = _attention(
        client,
        "attn period",
        **{"from": "2021-01-01T00:00:00Z"},
    )
    assert p["count"] == 2
    assert p["attention"] == "none"
