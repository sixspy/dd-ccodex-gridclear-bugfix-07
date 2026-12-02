"""race_gc_b07_jitter：遥测并发脚本抢考核（gridclear-bugfix-07）。

场景：表计遥测空桩 scada_meter_bridge 接通灯抖动，两名出清调度并发
双请求抢同一时段的插值入口（键「插值冒充卡位」）。健康口径：
- 卡位恰好一成一败（200/409），影子插值草稿全库唯一；
- 正式考核零写入（抖动下插值只留草稿）。
出现双成（两个 200 或草稿数 != 1）时退出码为 1。

用法：python scripts/race_gc_b07_jitter.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import db  # noqa: E402
from app import app  # noqa: E402

STUB = "scada_meter_bridge"  # 表计遥测空桩
SLOT_KEY = "插值冒充卡位"
RACERS = [("dispatcher", "grid123"), ("disp2", "grid456")]


def _auth(c: TestClient, user: str, password: str) -> dict:
    tok = c.post("/api/login", json={"username": user, "password": password}).json()[
        "token"
    ]
    return {"Authorization": "Bearer " + tok}


def _race(fn, count=2):
    barrier = threading.Barrier(count)

    def wrapped(i: int):
        c = TestClient(app)
        barrier.wait(timeout=10)
        return fn(c, i)

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(wrapped, range(count)))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="gc_b07_race_"))
    db.DB_PATH = tmp / "race.db"
    db.init_db()
    with db.connect() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO users(username,password_sha,role,display_name)
               VALUES (?,?,?,?)""",
            ("disp2", db.sha_password("grid456"), "dispatcher", "第二出清调度"),
        )
        conn.commit()

    c0 = TestClient(app)
    h0 = _auth(c0, *RACERS[0])
    pid = c0.get("/api/market/periods", headers=h0).json()["items"][0]["id"]
    link = c0.post(
        f"/api/stubs/{STUB}/link",
        headers=h0,
        json={"period_id": pid, "link_state": "jitter"},
    )
    if link.status_code != 200:
        print(json.dumps({"ok": False, "stage": "mark_jitter", "status": link.status_code}))
        return 1

    slot_codes = _race(
        lambda c, i: c.post(
            "/api/locks/acquire",
            headers=_auth(c, *RACERS[i]),
            json={"lock_key": SLOT_KEY},
        ).status_code
    )
    draft_codes = _race(
        lambda c, i: c.post(
            "/api/imbalance/interp_request",
            headers=_auth(c, *RACERS[i]),
            json={
                "period_id": pid,
                "assessed_mwh": 8.8,
                "penalty_yuan": 1760,
                "source_curve": "昨日曲线",
            },
        ).status_code
    )

    listing = c0.get("/api/imbalance/list", headers=h0).json()
    drafts = [d for d in listing.get("interp_drafts", []) if d["period_id"] == pid]
    formal = [
        r
        for r in listing.get("items", [])
        if r["period_id"] == pid and r["assessment_kind"] == "formal"
    ]
    summary = {
        "ok": slot_codes.count(200) == 1
        and draft_codes.count(200) == 1
        and len(drafts) == 1
        and not formal,
        "stub": STUB,
        "slot_key": SLOT_KEY,
        "slot_race_codes": slot_codes,
        "draft_race_codes": draft_codes,
        "shadow_drafts": len(drafts),
        "formal_rows": len(formal),
        "verdict": "卡位单成，抖动下插值只留草稿"
        if slot_codes.count(200) == 1 and len(drafts) == 1 and not formal
        else "抖动顶替双成：卡位/草稿失守",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
