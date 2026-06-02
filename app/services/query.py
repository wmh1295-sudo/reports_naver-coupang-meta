"""DB 조회 + 집계 헬퍼.

성과 데이터는 작아서(수만 행 수준) pandas에서 groupby로 처리한다.
SQL은 인덱스 활용한 필터링까지만 하고, 그 뒤는 pandas로.
"""
from __future__ import annotations

import datetime
import json
from typing import Literal, Optional

import pandas as pd
from sqlalchemy import text

from app.db import engine
from app.services.metrics import compute_derived, enrich

DeviceFilter = Optional[Literal["PC", "모바일"]]
Level = Literal["campaign", "adgroup", "query"]

PERF_AGGS = {
    "impressions": "sum",
    "clicks": "sum",
    "cost": "sum",
    "conversions": "sum",
    "revenue": "sum",
    "purchase_conv": "sum",
    "purchase_revenue": "sum",
}


def _records(df: pd.DataFrame) -> list[dict]:
    """numpy/pandas 타입을 JSON-친화적인 파이썬 타입으로 변환."""
    return json.loads(df.to_json(orient="records", date_format="iso"))


# --- 광고주 목록 ---

def list_accounts() -> list[dict]:
    sql = text("""
        SELECT a.account_id,
               a.name,
               a.margin_rate,
               COUNT(p.id) AS row_count,
               MIN(p.date) AS date_min,
               MAX(p.date) AS date_max,
               COALESCE(SUM(p.impressions), 0) AS impressions,
               COALESCE(SUM(p.clicks),      0) AS clicks,
               COALESCE(SUM(p.cost),        0) AS cost,
               COALESCE(SUM(p.revenue),     0) AS revenue
        FROM account a
        LEFT JOIN perfrow p ON p.account_id = a.account_id
        GROUP BY a.account_id, a.name, a.margin_rate
        ORDER BY a.account_id
    """)
    with engine.connect() as conn:
        df = pd.read_sql(sql, conn)
    return _records(df)


def update_account(account_id: str, *, name: Optional[str] = None,
                   margin_rate: Optional[float] = None,
                   clear_margin: bool = False) -> dict:
    """이름/마진율 부분 업데이트. margin_rate 비우려면 clear_margin=True."""
    sets, params = [], {"account_id": account_id}
    if name is not None:
        sets.append("name = :name"); params["name"] = name
    if clear_margin:
        sets.append("margin_rate = NULL")
    elif margin_rate is not None:
        sets.append("margin_rate = :margin_rate"); params["margin_rate"] = float(margin_rate)
    if not sets:
        return get_account(account_id)
    sql = text(f"UPDATE account SET {', '.join(sets)} WHERE account_id = :account_id")
    with engine.begin() as conn:
        conn.execute(sql, params)
    return get_account(account_id)


def get_account(account_id: str) -> dict:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT account_id, name, margin_rate FROM account WHERE account_id = :a"),
            {"a": account_id},
        ).fetchone()
    if not row:
        return {"account_id": account_id, "name": None, "margin_rate": None}
    return {"account_id": row[0], "name": row[1], "margin_rate": row[2]}


# --- 성과 데이터 필터 (메인 헬퍼) ---

def fetch_perf_df(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: DeviceFilter = None,
    campaign: Optional[str] = None,
    adgroup: Optional[str] = None,
) -> pd.DataFrame:
    sql = "SELECT * FROM perfrow WHERE account_id = :account_id"
    params: dict = {"account_id": account_id}
    if date_from is not None:
        sql += " AND date >= :date_from"
        params["date_from"] = date_from.isoformat()
    if date_to is not None:
        sql += " AND date <= :date_to"
        params["date_to"] = date_to.isoformat()
    if device:
        sql += " AND device = :device"
        params["device"] = device
    if campaign:
        sql += " AND campaign = :campaign"
        params["campaign"] = campaign
    if adgroup:
        sql += " AND adgroup = :adgroup"
        params["adgroup"] = adgroup
    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params, parse_dates=["date"])


# --- 요약(전체 합계 + 파생지표) ---

def summary(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: DeviceFilter = None,
) -> dict:
    df = fetch_perf_df(account_id, date_from, date_to, device)
    totals = {k: int(df[k].sum()) for k in PERF_AGGS}
    totals.update(compute_derived(**totals))
    return {
        "account_id": account_id,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
        "device": device,
        "row_count": int(len(df)),
        "totals": totals,
    }


# --- 일별 추세 ---

def trend(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: DeviceFilter = None,
) -> dict:
    df = fetch_perf_df(account_id, date_from, date_to, device)
    if df.empty:
        return {"account_id": account_id, "device": device, "days": []}
    grp = df.groupby("date", as_index=False).agg(PERF_AGGS).sort_values("date")
    grp = enrich(grp)
    return {"account_id": account_id, "device": device, "days": _records(grp)}


# --- 드릴다운 (캠페인/그룹/검색어) ---

def breakdown(
    account_id: str,
    level: Level,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: DeviceFilter = None,
    campaign: Optional[str] = None,
    adgroup: Optional[str] = None,
) -> dict:
    df = fetch_perf_df(account_id, date_from, date_to, device, campaign, adgroup)
    if df.empty:
        return {"level": level, "rows": []}
    grp = df.groupby(level, as_index=False).agg(PERF_AGGS)
    grp = enrich(grp).rename(columns={level: "name"})
    grp = grp.sort_values("cost", ascending=False)
    return {"level": level, "filter": {"campaign": campaign, "adgroup": adgroup}, "rows": _records(grp)}


# --- 사용 가능한 기간 (UI 기본값용) ---

def date_range(account_id: str) -> dict:
    sql = text("SELECT MIN(date) AS dmin, MAX(date) AS dmax FROM perfrow WHERE account_id = :a")
    with engine.connect() as conn:
        row = conn.execute(sql, {"a": account_id}).fetchone()
    return {"account_id": account_id, "date_min": row[0], "date_max": row[1]}
