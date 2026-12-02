"""SCADA 表计桥接空桩（501）+ 表计遥测接通灯登记。

桥接本体仍未接入（pull/meters 维持 501）；接通灯是分册登记的链路状态，
供偏差考核链同窗核验：抖动时插值只留影子草稿，稳定后方可升正/实测入账。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, now_iso, write_audit, write_history

router = APIRouter(prefix="/api/stubs/scada_meter_bridge", tags=["stubs"])

STUB_NAME = "scada_meter_bridge"  # 表计遥测空桩


class MeterPullIn(BaseModel):
    meter_ids: list[str]


class LinkMarkIn(BaseModel):
    period_id: int
    link_state: str = Field(pattern="^(stable|jitter)$")
    observed_date: str | None = None


@router.get("/")
def stub_info():
    return {
        "module": STUB_NAME,
        "status": "not_implemented",
        "hint": "现场表计采集尚未接入出清台",
    }


@router.post("/pull")
def pull_meters(body: MeterPullIn, authorization: AuthHeader):
    require_dispatcher(authorization)
    raise HTTPException(501, "SCADA 表计桥接未实现，无法拉取实时电量")


@router.get("/meters")
def list_meters(authorization: AuthHeader):
    require_dispatcher(authorization)
    raise HTTPException(501, "SCADA 表计目录未接入")


@router.get("/links")
def list_link_lights(authorization: AuthHeader):
    """分册读接通灯：逐时段列出遥测链路状态与稳定日。"""
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT dp.id AS period_id, dp.period_code, md.trade_date,
                      COALESCE(t.link_state,'未核验') AS link_state,
                      t.source_stub, t.stable_date, t.observed_at, t.updated_by
               FROM delivery_periods dp
               JOIN market_days md ON md.id=dp.market_day_id
               LEFT JOIN telemetry_link_states t ON t.period_id=dp.id
               ORDER BY md.trade_date, dp.hour_start"""
        ).fetchall()
    return {"items": [dict(r) for r in rows], "stub": STUB_NAME}


@router.post("/link")
def mark_link_light(body: LinkMarkIn, authorization: AuthHeader):
    """登记表计遥测接通灯：stable 须落稳定日；jitter 清稳定日防缓存顶替。"""
    user = require_dispatcher(authorization)
    with connect() as conn:
        per = conn.execute(
            """SELECT dp.id, md.trade_date FROM delivery_periods dp
               JOIN market_days md ON md.id=dp.market_day_id WHERE dp.id=?""",
            (body.period_id,),
        ).fetchone()
        if not per:
            raise HTTPException(404, "交割时段不存在")
        stable_date = None
        if body.link_state == "stable":
            stable_date = body.observed_date or per["trade_date"]
        prev = conn.execute(
            "SELECT link_state FROM telemetry_link_states WHERE period_id=?",
            (body.period_id,),
        ).fetchone()
        conn.execute(
            """INSERT INTO telemetry_link_states(period_id,link_state,source_stub,
                 stable_date,observed_at,updated_by)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(period_id) DO UPDATE SET link_state=excluded.link_state,
                 source_stub=excluded.source_stub, stable_date=excluded.stable_date,
                 observed_at=excluded.observed_at, updated_by=excluded.updated_by""",
            (body.period_id, body.link_state, STUB_NAME, stable_date, now_iso(), user),
        )
        if prev and prev["link_state"] != body.link_state:
            write_history(
                conn,
                "telemetry_link_states",
                body.period_id,
                "link_state",
                prev["link_state"],
                body.link_state,
                user,
            )
        write_audit(
            conn,
            user,
            "遥测接通" if body.link_state == "stable" else "遥测抖动",
            f"period:{body.period_id}",
            {"stub": STUB_NAME, "stable_date": stable_date},
        )
        conn.commit()
    return {
        "period_id": body.period_id,
        "link_state": body.link_state,
        "stable_date": stable_date,
        "source_stub": STUB_NAME,
    }
