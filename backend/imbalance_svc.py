"""偏差考核：正式入账须先有阻塞锁；遥测抖动禁插值冒充考核。

乙写法落库：插值请求只进影子考核草稿（interp_assessment_drafts 单独存放），
正式考核升正前零写入；表计遥测空桩接通稳定后，服务端同窗核验接通灯与
考核日，原子并入正式考核行，接通稳定态与考核行日期同事务联改。
"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher
from db import (
    congestion_is_locked,
    connect,
    now_iso,
    telemetry_link_for_period,
    write_audit,
    write_history,
)

router = APIRouter(tags=["imbalance"])

STUB_NAME = "scada_meter_bridge"  # 表计遥测空桩
SLOT_PREFIX = "插值冒充卡位"  # 键：插值冒充卡位


class AssessFormalIn(BaseModel):
    period_id: int
    assessed_mwh: float
    penalty_yuan: float
    value_source: str = "实测"


class AssessDraftIn(BaseModel):
    period_id: int
    assessed_mwh: float
    penalty_yuan: float


class InterpRequestIn(BaseModel):
    period_id: int
    assessed_mwh: float
    penalty_yuan: float
    source_curve: str = "昨日曲线"


class InterpMergeIn(BaseModel):
    period_id: int


def _period_row(conn, period_id: int):
    return conn.execute(
        """SELECT dp.id, md.trade_date FROM delivery_periods dp
           JOIN market_days md ON md.id=dp.market_day_id WHERE dp.id=?""",
        (period_id,),
    ).fetchone()


@router.get("/api/imbalance/list")
def list_assessments(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT ia.*, dp.period_code, md.trade_date
               FROM imbalance_assessments ia
               JOIN delivery_periods dp ON dp.id=ia.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY ia.id DESC"""
        ).fetchall()
        drafts = conn.execute(
            """SELECT d.*, dp.period_code, md.trade_date
               FROM interp_assessment_drafts d
               JOIN delivery_periods dp ON dp.id=d.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY d.id DESC"""
        ).fetchall()
    # 插值假通与考核脏行分表看：影子草稿单独成键，不混入考核行
    return {
        "items": [dict(r) for r in rows],
        "interp_drafts": [dict(r) for r in drafts],
    }


@router.post("/api/imbalance/draft")
def assess_draft(body: AssessDraftIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO imbalance_assessments(period_id,assessed_mwh,penalty_yuan,
               assessment_kind,value_source,created_at,created_by)
               VALUES (?,?,?,?,?,?,?)""",
            (
                body.period_id,
                body.assessed_mwh,
                body.penalty_yuan,
                "draft",
                "实测",
                now_iso(),
                user,
            ),
        )
        write_audit(conn, user, "考核草案", f"period:{body.period_id}", {})
        conn.commit()
    return {"id": cur.lastrowid, "assessment_kind": "draft"}


@router.post("/api/imbalance/assess_formal")
def assess_formal(body: AssessFormalIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        if body.value_source != "实测":
            raise HTTPException(409, "插值禁止直写正式考核，须先入影子草稿待接通稳定并入")
        per = _period_row(conn, body.period_id)
        if not per:
            raise HTTPException(404, "交割时段不存在")
        if not congestion_is_locked(conn, body.period_id):
            raise HTTPException(409, "阻塞段未锁定，禁止正式偏差考核入账")
        # 接通稳定核验与考核写入同事务：接通灯同窗读，禁缓存顶替
        link = telemetry_link_for_period(conn, body.period_id)
        if link and link["link_state"] == "jitter":
            raise HTTPException(
                409,
                f"表计遥测空桩({STUB_NAME})遥测抖动，禁止实测考核入账",
            )
        if (
            link
            and link["link_state"] == "stable"
            and link["stable_date"]
            and link["stable_date"] != per["trade_date"]
        ):
            raise HTTPException(409, "昨日接通顶今日考核禁止：接通稳定日与考核日不同窗")
        cur = conn.execute(
            """INSERT INTO imbalance_assessments(period_id,assessed_mwh,penalty_yuan,
               assessment_kind,value_source,assess_date,created_at,created_by)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                body.period_id,
                body.assessed_mwh,
                body.penalty_yuan,
                "formal",
                "实测",
                per["trade_date"],
                now_iso(),
                user,
            ),
        )
        write_audit(
            conn,
            user,
            "正式偏差考核",
            f"period:{body.period_id}",
            {"value_source": "实测", "assess_date": per["trade_date"]},
        )
        conn.commit()
    return {
        "id": cur.lastrowid,
        "assessment_kind": "formal",
        "value_source": "实测",
        "assess_date": per["trade_date"],
    }


@router.post("/api/imbalance/interp_request")
def interp_request(body: InterpRequestIn, authorization: AuthHeader):
    """插值请求进影子考核草稿：卡位「插值冒充卡位」原子占位，正式考核零写入。"""
    user = require_dispatcher(authorization)
    slot = f"{SLOT_PREFIX}:{body.period_id}"
    with connect() as conn:
        per = _period_row(conn, body.period_id)
        if not per:
            raise HTTPException(404, "交割时段不存在")
        got = conn.execute(
            """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
               VALUES (?,?,?,?)
               ON CONFLICT(lock_key) DO NOTHING""",
            (slot, user, now_iso(), 300),
        )
        if got.rowcount == 0:
            busy = conn.execute(
                "SELECT holder FROM row_locks WHERE lock_key=?", (slot,)
            ).fetchone()
            if busy and busy["holder"] != user:
                write_audit(
                    conn,
                    user,
                    "争用失败",
                    slot,
                    {"holder": busy["holder"], "loser_still_writes": False},
                )
                conn.commit()
                raise HTTPException(409, "插值冒充卡位已被占用")
            raise HTTPException(409, "插值冒充卡位已在握，待升正草稿未清")
        try:
            cur = conn.execute(
                """INSERT INTO interp_assessment_drafts(period_id,assessed_mwh,
                   penalty_yuan,value_source,source_curve,draft_status,created_at,created_by)
                   VALUES (?,?,?,'插值',?,'pending',?,?)""",
                (
                    body.period_id,
                    body.assessed_mwh,
                    body.penalty_yuan,
                    body.source_curve,
                    now_iso(),
                    user,
                ),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "同时段影子插值草稿已存在，禁双成") from None
        write_audit(
            conn,
            user,
            "插值考核草稿",
            f"period:{body.period_id}",
            {"stub": STUB_NAME, "slot": slot, "source_curve": body.source_curve},
        )
        conn.commit()
    return {
        "id": cur.lastrowid,
        "draft_status": "pending",
        "value_source": "插值",
        "slot": slot,
    }


@router.post("/api/imbalance/interp_merge")
def interp_merge(body: InterpMergeIn, authorization: AuthHeader):
    """接通稳定后服务端原子并入：同窗读接通灯与考核日，联改落库。"""
    user = require_dispatcher(authorization)
    slot = f"{SLOT_PREFIX}:{body.period_id}"
    with connect() as conn:
        per = _period_row(conn, body.period_id)
        if not per:
            raise HTTPException(404, "交割时段不存在")
        lock_row = conn.execute(
            "SELECT holder FROM row_locks WHERE lock_key=?", (slot,)
        ).fetchone()
        if not lock_row:
            raise HTTPException(409, "插值冒充卡位未占位，无在途插值草稿")
        if lock_row["holder"] != user:
            raise HTTPException(403, "非插值卡位持有人不得升正")
        # 接通灯与考核日必须同窗：本事务内读接通灯，禁缓存顶替
        link = telemetry_link_for_period(conn, body.period_id)
        if not link or link["link_state"] != "stable":
            raise HTTPException(
                409,
                f"表计遥测空桩({STUB_NAME})遥测未接通稳定，插值草稿禁止升正",
            )
        if link["stable_date"] != per["trade_date"]:
            raise HTTPException(409, "昨日接通顶今日考核禁止：接通稳定日与考核日不同窗")
        if not congestion_is_locked(conn, body.period_id):
            raise HTTPException(409, "阻塞段未锁定，禁止正式偏差考核入账")
        drafts = conn.execute(
            """SELECT * FROM interp_assessment_drafts
               WHERE period_id=? AND draft_status='pending'""",
            (body.period_id,),
        ).fetchall()
        if not drafts:
            raise HTTPException(404, "无可升正插值草稿")
        merged_ids: list[int] = []
        for d in drafts:
            cur = conn.execute(
                """INSERT INTO imbalance_assessments(period_id,assessed_mwh,penalty_yuan,
                   assessment_kind,value_source,assess_date,created_at,created_by)
                   VALUES (?,?,?,'formal','插值',?,?,?)""",
                (
                    body.period_id,
                    d["assessed_mwh"],
                    d["penalty_yuan"],
                    per["trade_date"],
                    now_iso(),
                    user,
                ),
            )
            merged_ids.append(cur.lastrowid)
            conn.execute(
                """UPDATE interp_assessment_drafts
                   SET draft_status='merged', merged_at=?, merged_assessment_id=?
                   WHERE id=?""",
                (now_iso(), cur.lastrowid, d["id"]),
            )
            write_history(
                conn,
                "interp_assessment_drafts",
                d["id"],
                "draft_status",
                "pending",
                "merged",
                user,
            )
        # 接通稳定态与考核行日期联改：同事务重杵接通灯观测时间
        conn.execute(
            """UPDATE telemetry_link_states SET observed_at=?, updated_by=?
               WHERE period_id=?""",
            (now_iso(), user, body.period_id),
        )
        write_history(
            conn,
            "telemetry_link_states",
            body.period_id,
            "observed_at",
            link["observed_at"],
            now_iso(),
            user,
        )
        conn.execute("DELETE FROM row_locks WHERE lock_key=?", (slot,))
        write_audit(
            conn,
            user,
            "插值升正",
            f"period:{body.period_id}",
            {
                "count": len(merged_ids),
                "assess_date": per["trade_date"],
                "stable_date": link["stable_date"],
                "stub": STUB_NAME,
            },
        )
        conn.commit()
    return {
        "merged": len(merged_ids),
        "assessment_ids": merged_ids,
        "assess_date": per["trade_date"],
        "stable_date": link["stable_date"],
    }
