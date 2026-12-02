"""gridclear-bugfix-07 失败测甲：遥测抖动禁插值冒充考核（正式考核含插值行）。

夹具「遥测抖动却考核有实测值」：表计遥测空桩 scada_meter_bridge 接通灯抖动，
偏差考核链却把插值/伪实测写进正式考核行。修复口径（乙写法落库）：
- 抖动下实测正式入账整笔拒写（409），正式考核零新行；
- 插值请求只进影子考核草稿（单独存放），升正前正式考核零写入；
- 接通稳定后服务端原子并入，接通稳定态与考核行日期同窗联改；
- 昨日接通/昨日曲线禁止顶今日考核，禁缓存顶替接通灯。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import app
from db import init_db

STUB = "scada_meter_bridge"  # 表计遥测空桩（须点名）


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    init_db()
    yield


def _auth(c: TestClient, user="dispatcher", password="grid123") -> dict:
    tok = c.post("/api/login", json={"username": user, "password": password}).json()[
        "token"
    ]
    return {"Authorization": "Bearer " + tok}


def _first_period(c: TestClient):
    items = c.get("/api/market/periods", headers=_auth(c)).json()["items"]
    return items[0]["id"], items[0]["trade_date"]


def _lock_congestion(c: TestClient, h: dict, pid: int) -> None:
    r = c.post(f"/api/congestion/{pid}/lock", headers=h, json={"remark": "断面越限"})
    assert r.status_code == 200


def _mark_link(c: TestClient, h: dict, pid: int, state: str, observed_date=None):
    body = {"period_id": pid, "link_state": state}
    if observed_date:
        body["observed_date"] = observed_date
    return c.post(f"/api/stubs/{STUB}/link", headers=h, json=body)


def _formal_rows(c: TestClient, h: dict, pid: int) -> list:
    items = c.get("/api/imbalance/list", headers=h).json()["items"]
    return [
        r for r in items if r["period_id"] == pid and r["assessment_kind"] == "formal"
    ]


@pytest.fixture
def jitter_yet_actual_fixture():
    """夹具「遥测抖动却考核有实测值」：点名表计遥测空桩 scada_meter_bridge。

    阻塞锁已就绪、遥测接通灯置为抖动；此时任何「实测」正式考核行都是冒充。
    """
    c = TestClient(app)
    h = _auth(c)
    pid, trade_date = _first_period(c)
    _lock_congestion(c, h, pid)
    r = _mark_link(c, h, pid, "jitter")
    assert r.status_code == 200, "表计遥测空桩须支持接通灯登记"
    assert r.json()["source_stub"] == STUB
    assert r.json()["link_state"] == "jitter"
    return c, h, pid, trade_date


def test_jitter_blocks_actual_formal_row(jitter_yet_actual_fixture):
    """遥测抖动却考核有实测值：抖动下实测正式入账必须整笔拒写，正式考核零新行。"""
    c, h, pid, _ = jitter_yet_actual_fixture
    resp = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={"period_id": pid, "assessed_mwh": 12.5, "penalty_yuan": 3000},
    )
    assert resp.status_code == 409, "遥测抖动却放行实测正式考核（插值冒充入口）"
    assert "抖动" in resp.json()["detail"]
    assert _formal_rows(c, h, pid) == [], "抖动下正式考核出现新行（脏行）"


def test_interp_direct_formal_write_rejected(jitter_yet_actual_fixture):
    """失败测甲盯插值写入考核：声明插值直写正式考核，任何接通态都须 409。"""
    c, h, pid, trade_date = jitter_yet_actual_fixture
    assert _mark_link(c, h, pid, "stable", trade_date).status_code == 200
    resp = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={
            "period_id": pid,
            "assessed_mwh": 9.9,
            "penalty_yuan": 880,
            "value_source": "插值",
        },
    )
    assert resp.status_code == 409, "插值直写正式考核被放行（冒充卡位失守）"
    assert _formal_rows(c, h, pid) == []


def test_interp_stays_shadow_draft_under_jitter(jitter_yet_actual_fixture):
    """抖动下插值只能留在影子草稿，正式考核升正前零写入。"""
    c, h, pid, _ = jitter_yet_actual_fixture
    r = c.post(
        "/api/imbalance/interp_request",
        headers=h,
        json={
            "period_id": pid,
            "assessed_mwh": 7.5,
            "penalty_yuan": 1500,
            "source_curve": "昨日曲线",
        },
    )
    assert r.status_code == 200, "插值请求应进影子考核草稿"
    assert r.json()["draft_status"] == "pending"
    listing = c.get("/api/imbalance/list", headers=h).json()
    assert _formal_rows(c, h, pid) == [], "升正前正式考核出现写入"
    drafts = [d for d in listing["interp_drafts"] if d["period_id"] == pid]
    assert len(drafts) == 1 and drafts[0]["value_source"] == "插值"


def test_merge_waits_for_same_day_stable_link(jitter_yet_actual_fixture):
    """正式考核行必须等待接通稳定；昨日接通顶今日考核禁止；稳定态与考核行日期联改。"""
    c, h, pid, trade_date = jitter_yet_actual_fixture
    c.post(
        "/api/imbalance/interp_request",
        headers=h,
        json={
            "period_id": pid,
            "assessed_mwh": 7.5,
            "penalty_yuan": 1500,
            "source_curve": "昨日曲线",
        },
    )
    jitter_merge = c.post("/api/imbalance/interp_merge", headers=h, json={"period_id": pid})
    assert jitter_merge.status_code == 409, "抖动下插值草稿被升正（假通）"
    assert _formal_rows(c, h, pid) == []

    # 昨日接通顶今日考核：stable_date 落后于考核日，禁缓存顶替。
    assert _mark_link(c, h, pid, "stable", "2026-11-29").status_code == 200
    stale = c.post("/api/imbalance/interp_merge", headers=h, json={"period_id": pid})
    assert stale.status_code == 409, "昨日接通曲线顶了今日考核"
    assert _formal_rows(c, h, pid) == []

    # 当日接通稳定后服务端原子并入：接通稳定态与考核行日期同窗联改。
    assert _mark_link(c, h, pid, "stable", trade_date).status_code == 200
    ok = c.post("/api/imbalance/interp_merge", headers=h, json={"period_id": pid})
    assert ok.status_code == 200, "接通稳定后插值草稿应原子并入正式考核"
    rows = _formal_rows(c, h, pid)
    assert len(rows) == 1
    assert rows[0]["value_source"] == "插值", "并入行必须如实标插值，禁冒充实测"
    assert rows[0]["assess_date"] == trade_date, "考核行日期须与接通稳定日同窗"
    link = c.get(f"/api/stubs/{STUB}/links", headers=h).json()["items"]
    link_row = [x for x in link if x["period_id"] == pid][0]
    assert link_row["stable_date"] == rows[0]["assess_date"], "接通稳定态与考核行日期须联改"


def test_stable_link_allows_actual_formal(jitter_yet_actual_fixture):
    """当日接通稳定后，实测正式考核放行且考核日期栏落当日。"""
    c, h, pid, trade_date = jitter_yet_actual_fixture
    assert _mark_link(c, h, pid, "stable", trade_date).status_code == 200
    resp = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={"period_id": pid, "assessed_mwh": 12.5, "penalty_yuan": 3000},
    )
    assert resp.status_code == 200
    assert resp.json()["value_source"] == "实测"
    assert resp.json()["assess_date"] == trade_date
