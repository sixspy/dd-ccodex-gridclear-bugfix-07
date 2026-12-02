"""gridclear-bugfix-07 争用失败测：抢插值卡位双成（抖动顶替双成）。

键「插值冒充卡位」：两名出清调度并发抢同一卡位/同一时段插值入口，
埋雷实现下败方仍占锁放行（双成），修复后必须恰好一成一败（409），
且影子插值草稿全库唯一、正式考核零写入。
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import app
from db import connect, init_db, sha_password

STUB = "scada_meter_bridge"  # 表计遥测空桩（须点名）
SLOT_KEY = "插值冒充卡位"  # 键：插值冒充卡位


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    init_db()
    with connect() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO users(username,password_sha,role,display_name)
               VALUES (?,?,?,?)""",
            ("disp2", sha_password("grid456"), "dispatcher", "第二出清调度"),
        )
        conn.commit()
    yield


def _auth(c: TestClient, user: str, password: str) -> dict:
    tok = c.post("/api/login", json={"username": user, "password": password}).json()[
        "token"
    ]
    return {"Authorization": "Bearer " + tok}


def _first_period_id(c: TestClient) -> int:
    h = _auth(c, "dispatcher", "grid123")
    return c.get("/api/market/periods", headers=h).json()["items"][0]["id"]


def _race(fn, count=2):
    """并发双请求脚本骨架：栅栏同步起跑，收集各自状态码。"""
    barrier = threading.Barrier(count)

    def wrapped(i):
        c = TestClient(app)
        barrier.wait(timeout=10)
        return fn(c, i)

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(wrapped, range(count)))


def test_race_slot_key_single_winner():
    """争用失败测断言抖动顶替双成：同抢键「插值冒充卡位」必须一成一败。"""
    racers = [("dispatcher", "grid123"), ("disp2", "grid456")]

    def hit(c: TestClient, i: int):
        h = _auth(c, *racers[i])
        r = c.post("/api/locks/acquire", headers=h, json={"lock_key": SLOT_KEY})
        return r.status_code

    codes = _race(hit)
    assert codes.count(200) == 1, f"卡位被双成抢占: {codes}"
    assert codes.count(409) == 1, f"败方未吃 409 争用失败: {codes}"
    with connect() as conn:
        rows = conn.execute(
            "SELECT holder FROM row_locks WHERE lock_key=?", (SLOT_KEY,)
        ).fetchall()
        assert len(rows) == 1, "卡位落库行数不唯一（双成）"
        losers = conn.execute(
            "SELECT COUNT(*) c FROM audit_logs WHERE action='争用失败' AND target=?",
            (SLOT_KEY,),
        ).fetchone()["c"]
        assert losers >= 1, "败方未留争用失败痕"


def test_race_interp_request_single_shadow_draft():
    """遥测并发抢考核：同时段双插值请求，卡位兜底只许一条影子草稿。"""
    c0 = TestClient(app)
    h0 = _auth(c0, "dispatcher", "grid123")
    pid = _first_period_id(c0)
    r = c0.post(
        f"/api/stubs/{STUB}/link",
        headers=h0,
        json={"period_id": pid, "link_state": "jitter"},
    )
    assert r.status_code == 200
    racers = [("dispatcher", "grid123"), ("disp2", "grid456")]

    def hit(c: TestClient, i: int):
        h = _auth(c, *racers[i])
        return c.post(
            "/api/imbalance/interp_request",
            headers=h,
            json={
                "period_id": pid,
                "assessed_mwh": 8.8,
                "penalty_yuan": 1760,
                "source_curve": "昨日曲线",
            },
        ).status_code

    codes = _race(hit)
    assert codes.count(200) == 1, f"插值请求双成: {codes}"
    assert codes.count(409) == 1, f"败方未被卡位拦下: {codes}"
    listing = c0.get("/api/imbalance/list", headers=h0).json()
    drafts = [d for d in listing["interp_drafts"] if d["period_id"] == pid]
    assert len(drafts) == 1, "影子插值草稿不唯一（抖动顶替双成）"
    assert not [
        x for x in listing["items"] if x["period_id"] == pid
    ], "争用期间正式考核被写入"


def test_slot_loser_cannot_merge_or_redraft():
    """败方后续也不得越卡位：再提插值/直接升正一律 409，草稿数不增。"""
    c = TestClient(app)
    h1 = _auth(c, "dispatcher", "grid123")
    h2 = _auth(c, "disp2", "grid456")
    pid = _first_period_id(c)
    c.post(
        f"/api/stubs/{STUB}/link",
        headers=h1,
        json={"period_id": pid, "link_state": "jitter"},
    )
    first = c.post(
        "/api/imbalance/interp_request",
        headers=h1,
        json={
            "period_id": pid,
            "assessed_mwh": 5.5,
            "penalty_yuan": 1100,
            "source_curve": "昨日曲线",
        },
    )
    assert first.status_code == 200
    loser_draft = c.post(
        "/api/imbalance/interp_request",
        headers=h2,
        json={
            "period_id": pid,
            "assessed_mwh": 6.6,
            "penalty_yuan": 1320,
            "source_curve": "昨日曲线",
        },
    )
    assert loser_draft.status_code == 409, "卡位在握，败方仍能再提插值（双成）"
    loser_merge = c.post("/api/imbalance/interp_merge", headers=h2, json={"period_id": pid})
    assert loser_merge.status_code in (403, 409), "败方不得越卡位升正"
    listing = c.get("/api/imbalance/list", headers=h1).json()
    drafts = [d for d in listing["interp_drafts"] if d["period_id"] == pid]
    assert len(drafts) == 1, "败方越权后草稿数异动"
