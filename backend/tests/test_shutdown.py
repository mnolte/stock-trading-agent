"""PR 20: graceful shutdown + run.lock (docs/SPEC.md, Clean shutdown)."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from app.engine.executor import ReconcileReport
from app.shutdown import (
    RunLock,
    ShutdownManager,
    _boot_id,
    quick_check,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_lock_free(tmp_path: Path) -> None:
    assert RunLock(tmp_path / "run.lock").check().status == "free"


def test_lock_live_pid_refuses(tmp_path: Path) -> None:
    """A live pid with a fresh run.lock refuses startup (spec: never two
    writers). pid 1 is always alive and is never this process."""
    path = tmp_path / "run.lock"
    path.write_text(json.dumps({"pid": 1, "started_at": time.time()}))
    lock = RunLock(path)
    assert lock.check().status == "live"
    with pytest.raises(SystemExit):
        lock.acquire()


def test_lock_fresh_heartbeat_stays_live(tmp_path: Path) -> None:
    """started_at ages past the grace window; heartbeat_at keeps it live."""
    path = tmp_path / "run.lock"
    path.write_text(
        json.dumps(
            {
                "pid": 1,
                "started_at": time.time() - 3600,
                "heartbeat_at": time.time(),
                "heartbeat_seconds": 30,
            }
        )
    )
    assert RunLock(path).check().status == "live"


def test_lock_recycled_pid_is_stale(tmp_path: Path) -> None:
    """A live pid whose heartbeat went quiet is pid reuse, not the
    holder — a cache-restored lock must not refuse startup."""
    path = tmp_path / "run.lock"
    path.write_text(
        json.dumps(
            {
                "pid": 1,
                "started_at": time.time() - 3600,
                "heartbeat_seconds": 30,
            }
        )
    )
    lock = RunLock(path)
    assert lock.check().status == "stale"
    lock.acquire()
    assert lock.check().status == "live"
    lock.release()


def test_lock_stale_detected_and_replaced(tmp_path: Path) -> None:
    """A dead pid → stale → acquire() succeeds and marks the run unclean
    upstream (the lifespan logs app.unclean_previous_run + quick_check)."""
    path = tmp_path / "run.lock"
    # A pid that cannot exist.
    path.write_text(json.dumps({"pid": 2**30, "started_at": 1}))
    lock = RunLock(path)
    assert lock.check().status == "stale"
    lock.acquire()
    assert lock.check().status == "live"
    lock.release()
    assert not path.exists()


def test_lock_corrupt_file_is_stale(tmp_path: Path) -> None:
    path = tmp_path / "run.lock"
    path.write_text("not json")
    assert RunLock(path).check().status == "stale"


def test_lock_stale_reports_last_seen(tmp_path: Path) -> None:
    """The stale lock's last heartbeat feeds the banner timestamp
    (design: States — "did not shut down cleanly (14 Oct 23:12)")."""
    path = tmp_path / "run.lock"
    heartbeat = time.time() - 3600
    path.write_text(
        json.dumps(
            {"pid": 2**30, "started_at": 1, "heartbeat_at": heartbeat}
        )
    )
    check = RunLock(path).check()
    assert check.status == "stale"
    assert check.last_seen == heartbeat


def test_lock_other_boot_is_stale(tmp_path: Path) -> None:
    """A lock written under a different boot or VM is stale even when its
    pid is locally alive — pids recycle across boots (the e2e cache
    restore that refused CI startup carried exactly this)."""
    path = tmp_path / "run.lock"
    path.write_text(
        json.dumps({"pid": os.getpid(), "boot_id": "other-boot"})
    )
    lock = RunLock(path)
    assert lock.check().status == "stale"
    lock.acquire()  # must not refuse


def test_lock_same_boot_live_pid_stays_live(tmp_path: Path) -> None:
    path = tmp_path / "run.lock"
    path.write_text(
        json.dumps({"pid": os.getpid(), "boot_id": _boot_id()})
    )
    lock = RunLock(path)
    assert lock.check().status == "live"
    with pytest.raises(SystemExit):
        lock.acquire()


def test_acquire_writes_boot_id(tmp_path: Path) -> None:
    path = tmp_path / "run.lock"
    RunLock(path).acquire()
    assert json.loads(path.read_text())["boot_id"] == _boot_id()


def test_quick_check_ok_and_missing(tmp_path: Path) -> None:
    db = tmp_path / "ok.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO t VALUES (1)")
    assert quick_check(db) == "ok"
    missing = quick_check(tmp_path / "absent.db")
    assert missing != "ok"


def test_wait_for_work_finishes() -> None:
    async def run() -> bool:
        m = ShutdownManager(grace_seconds=30)
        done = {"n": 0}

        def mark_done() -> bool:
            done["n"] = 1
            return True

        return await m.wait_for_work(mark_done)

    assert asyncio.run(run()) is True


def test_wait_for_work_grace_expires() -> None:
    async def run() -> bool:
        m = ShutdownManager(grace_seconds=0)
        return await m.wait_for_work(lambda: False, poll=0.01)

    assert asyncio.run(run()) is False


def test_second_signal_skips_wait() -> None:
    """A second Ctrl+C (skip_wait) ends the grace wait immediately."""
    async def run() -> float:
        import time

        m = ShutdownManager(grace_seconds=60)
        started = time.monotonic()

        async def second() -> None:
            await asyncio.sleep(0.05)
            m.force()

        asyncio.get_running_loop().create_task(second())
        await m.wait_for_work(lambda: False, poll=0.01)
        return time.monotonic() - started

    assert asyncio.run(run()) < 5


def test_order_slot_blocks_until_stored() -> None:
    """wait_for_work holds while an order submit is between send and store."""
    async def run() -> None:
        m = ShutdownManager(grace_seconds=30)
        slot = m.order_slot()
        slot.__enter__()
        try:
            assert m.in_flight_orders == 1
            assert not m._in_flight.is_set()
        finally:
            slot.__exit__(None, None, None)
        assert m.in_flight_orders == 0
        assert m._in_flight.is_set()
        assert await m.wait_for_work(lambda: True) is True

    asyncio.run(run())


def test_wait_for_work_holds_while_an_order_is_in_flight() -> None:
    """The actual guarantee: even with the predicate true, wait_for_work
    does not return while a submit is between send and store — the
    shutdown must never cut an order write (hard rule 16)."""
    async def run() -> None:
        m = ShutdownManager(grace_seconds=5)
        slot = m.order_slot()
        slot.__enter__()
        waiter = asyncio.ensure_future(m.wait_for_work(lambda: True, poll=0.01))
        await asyncio.sleep(0.05)
        assert not waiter.done()  # predicate true, still waiting
        slot.__exit__(None, None, None)
        assert await asyncio.wait_for(waiter, 2) is True

    asyncio.run(run())


def test_run_lock_heartbeat_bumps_timestamp(tmp_path: Path) -> None:
    lock = RunLock(tmp_path / "run.lock")
    lock.acquire()
    started = json.loads(lock.path.read_text())["started_at"]
    lock.heartbeat()
    data = json.loads(lock.path.read_text())
    assert data["heartbeat_at"] >= started
    lock.release()


def test_writes_refused_while_shutting_down(client: TestClient) -> None:
    """503 for POST/PUT while shutting down; GETs keep working (spec)."""
    manager = cast(FastAPI, client.app).state.shutdown
    manager.begin()
    try:
        assert client.get("/api/health").status_code == 200
        resp = client.post("/api/keys/openai", json={"value": "sk-x"})
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "shutting_down"
    finally:
        manager.shutting_down.clear()


def _unclean_banner(client: TestClient) -> dict[str, object]:
    banners = client.get("/api/banners").json()["items"]
    return cast(dict[str, object], next(b for b in banners if b["kind"] == "unclean_run"))


def test_unclean_run_banner(client: TestClient) -> None:
    """The banner carries the startup check results and the design's
    Open logs + Dismiss actions (design: States)."""
    app = cast(FastAPI, client.app)
    app.state.unclean_previous_run = True
    app.state.unclean_quick_check = "ok"
    app.state.unclean_reconcile = ReconcileReport()
    app.state.unclean_interrupted = 0
    # 21:12 UTC is 23:12 in the app timezone (Europe/Amsterdam, CEST).
    app.state.unclean_stopped_at = datetime(2026, 10, 14, 21, 12, tzinfo=UTC)
    try:
        banner = _unclean_banner(client)
        message = str(banner["message"])
        # Design wording: last-alive time in the app zone, downtime and
        # the missed-work summary (item 050).
        assert "The previous run did not shut down cleanly." in message
        assert "Last alive 23:12:00" in message
        assert "· down " in message
        assert "· missed " in message
        assert "Database integrity check ok" in message
        assert "reconciliation with Alpaca: no differences" in message
        assert "0 cycles marked interrupted" in message
        assert banner["actions"] == ["open_logs", "dismiss"]

        app.state.unclean_reconcile = ReconcileReport(
            mismatches=["MSFT: adopted 4 shares"]
        )
        assert "reconciliation with Alpaca: 1 difference" in str(
            _unclean_banner(client)["message"]
        )
        app.state.unclean_reconcile = ReconcileReport(
            ok=False, errors=["positions: down"]
        )
        assert "reconciliation with Alpaca: failed" in str(
            _unclean_banner(client)["message"]
        )
    finally:
        app.state.unclean_previous_run = False


def test_unclean_run_banner_dismiss(client: TestClient) -> None:
    """One click hides the banner for the rest of the run."""
    app = cast(FastAPI, client.app)
    app.state.unclean_previous_run = True
    app.state.unclean_quick_check = "ok"
    try:
        assert any(
            b["kind"] == "unclean_run"
            for b in client.get("/api/banners").json()["items"]
        )
        resp = client.post("/api/banners/unclean-run/dismiss")
        assert resp.status_code == 200
        assert resp.json()["dismissed"] is True
        assert not any(
            b["kind"] == "unclean_run"
            for b in client.get("/api/banners").json()["items"]
        )
    finally:
        app.state.unclean_previous_run = False
