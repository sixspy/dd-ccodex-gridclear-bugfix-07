"""gridclear-bugfix-07 失败测乙：偏差考核页把插值映成实测（插值实测假通）。

口径：插值假通与考核脏行分表看——
- 列表接口须把影子插值草稿与正式考核行分表返回（interp_drafts 单独成键）；
- 正式考核行须带值源栏 value_source 与考核日期栏 assess_date；
- 偏差考核页（frontend/js/views/imbalance_view.js）须按值源分栏渲染，
  插值影子草稿单独成表，严禁把插值行映成「实测」。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from db import init_db

ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "frontend" / "js" / "views" / "imbalance_view.js"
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


def _prepare_jitter_draft(c: TestClient, h: dict):
    """抖动 + 一条影子插值草稿：页面假通的典型现场。"""
    pid, trade_date = _first_period(c)
    r = c.post(
        f"/api/stubs/{STUB}/link",
        headers=h,
        json={"period_id": pid, "link_state": "jitter"},
    )
    assert r.status_code == 200
    d = c.post(
        "/api/imbalance/interp_request",
        headers=h,
        json={
            "period_id": pid,
            "assessed_mwh": 6.66,
            "penalty_yuan": 999,
            "source_curve": "昨日曲线",
        },
    )
    assert d.status_code == 200
    return pid, trade_date


def test_list_separates_interp_drafts_from_formal_rows():
    """分表看：插值草稿不得混进正式考核 items，须走 interp_drafts 单键。"""
    c = TestClient(app)
    h = _auth(c)
    pid, _ = _prepare_jitter_draft(c, h)
    listing = c.get("/api/imbalance/list", headers=h).json()
    assert "interp_drafts" in listing, "列表接口缺插值草稿分表键"
    items = listing["items"]
    assert all(
        not (r["period_id"] == pid and abs(r["assessed_mwh"] - 6.66) < 1e-9)
        for r in items
    ), "插值草稿混进考核行（脏行）"
    drafts = [d for d in listing["interp_drafts"] if d["period_id"] == pid]
    assert len(drafts) == 1
    assert drafts[0]["value_source"] == "插值"
    assert drafts[0]["draft_status"] == "pending"


def test_formal_rows_carry_value_source_and_assess_date():
    """考核行须带值源栏与考核日期栏，页面才有分栏依据（分册读）。"""
    c = TestClient(app)
    h = _auth(c)
    pid, trade_date = _first_period(c)
    c.post(f"/api/congestion/{pid}/lock", headers=h, json={"remark": "断面越限"})
    c.post(
        f"/api/stubs/{STUB}/link",
        headers=h,
        json={"period_id": pid, "link_state": "stable", "observed_date": trade_date},
    )
    ok = c.post(
        "/api/imbalance/assess_formal",
        headers=h,
        json={"period_id": pid, "assessed_mwh": 3.2, "penalty_yuan": 640},
    )
    assert ok.status_code == 200
    items = c.get("/api/imbalance/list", headers=h).json()["items"]
    row = [r for r in items if r["period_id"] == pid][0]
    assert row["value_source"] == "实测", "考核行缺值源栏，页面只能瞎映"
    assert row["assess_date"] == trade_date, "考核行缺考核日期栏"


def test_view_renders_value_source_and_separate_draft_table():
    """偏差考核页源码：须按值源分栏，插值影子草稿单独成表。"""
    src = VIEW.read_text(encoding="utf-8")
    assert "value_source" in src, "页面未绑定值源栏，插值必被映成实测"
    assert "插值" in src, "页面无插值徽标"
    assert "实测" in src, "页面无实测徽标"
    assert "interpDrafts" in src, "页面未接插值草稿分表数据"
    assert src.count("<table") >= 2, "插值草稿须单独成表，不得并入正式考核表"


def test_view_never_maps_interp_to_actual():
    """假通底线：页面不得把插值行硬映为实测，也不得用草稿冒充正式行。"""
    src = VIEW.read_text(encoding="utf-8")
    # 值源单元格须绑定行内 value_source，而非硬编码「实测」字面量列。
    assert "a.value_source" in src, "值源列须取自行数据，禁硬编码实测"
    # 草稿表行状态须展示 draft_status，禁止默认映成 formal。
    assert "draft_status" in src, "插值草稿须展示草稿状态，禁映成正式"
    # 正式考核表只许渲染考核行（imbalanceRows），草稿行禁止混入。
    formal_table = src.split("<table")[1]
    assert "interpDrafts" not in formal_table, "正式考核表混入插值草稿（假通）"


def test_link_light_feed_available_for_page():
    """页面接通灯数据源：空桩链路须能按时段读出抖动/稳定与稳定日。"""
    c = TestClient(app)
    h = _auth(c)
    pid, trade_date = _prepare_jitter_draft(c, h)
    r = c.get(f"/api/stubs/{STUB}/links", headers=h)
    assert r.status_code == 200, "表计遥测空桩须提供接通灯列表"
    rows = [x for x in r.json()["items"] if x["period_id"] == pid]
    assert rows and rows[0]["link_state"] == "jitter"
    assert rows[0]["source_stub"] == STUB
