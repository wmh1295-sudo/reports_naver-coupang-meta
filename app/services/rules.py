"""규칙 엔진 — 광고 성과 데이터에서 신호를 추출.

CLAUDE.md §7 기준. 임계치는 config.py.

설계 원칙
  - 각 신호는 사람이 읽을 수 있는 title + 기계가 쓸 수 있는 evidence(dict).
  - 추세 기반 규칙은 데이터가 N일 이상일 때만 적용(현재는 정적 규칙만).
  - 보고서에 avg_rank 컬럼이 없어 '노출순위 낮음' 규칙은 제외.
  - 적용 못 한 규칙·데이터 한계는 `data_caveats`로 같이 반환.
"""
from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass
from typing import Optional

import pandas as pd

import config
from app.services.metrics import enrich
from app.services.query import PERF_AGGS, DeviceFilter, fetch_perf_df


@dataclass
class Signal:
    severity: str        # 'high' | 'mid' | 'low'
    signal_type: str     # 'leak' | 'opportunity' | 'underperf_device' | 'high_cpc_low_cvr'
    level: str           # 'campaign' | 'query' | 'device'
    entity_name: str
    title: str
    evidence: dict


# --- 집계 헬퍼 ---

def _agg(df: pd.DataFrame, by: str) -> pd.DataFrame:
    g = df.groupby(by, as_index=False).agg(PERF_AGGS).rename(columns={by: "name"})
    return enrich(g)


# --- 각 규칙 ---

def _leak(g: pd.DataFrame, level: str) -> list[Signal]:
    """비용은 쓰는데 전환 0. 누적 비용 상위 LEAK_TOP_COST_PCT 안에 들어야 함."""
    if g.empty or g["cost"].sum() <= 0:
        return []
    g = g.sort_values("cost", ascending=False).copy()
    g["cost_share"] = g["cost"] / g["cost"].sum()
    g["cost_cum_share"] = g["cost_share"].cumsum()
    out: list[Signal] = []
    for _, r in g.iterrows():
        if (
            r["clicks"] >= config.LEAK_MIN_CLICKS
            and r["conversions"] == 0
            and r["cost_cum_share"] <= config.LEAK_TOP_COST_PCT
        ):
            out.append(Signal(
                severity="high",
                signal_type="leak",
                level=level,
                entity_name=str(r["name"]),
                title=f'비용 누수 — 클릭 {int(r["clicks"])}회, 전환 0',
                evidence={
                    "clicks": int(r["clicks"]),
                    "cost": int(r["cost"]),
                    "conversions": int(r["conversions"]),
                    "cost_share": round(float(r["cost_share"]), 3),
                },
            ))
    return out


def _opportunity(g: pd.DataFrame, level: str) -> list[Signal]:
    """ROAS가 목표 이상이면서 비용이 무시 못할 수준."""
    if g.empty:
        return []
    target = config.TARGET_ROAS
    out: list[Signal] = []
    for _, r in g.iterrows():
        if r["cost"] >= 1000 and r["roas"] >= target:
            out.append(Signal(
                severity="mid",
                signal_type="opportunity",
                level=level,
                entity_name=str(r["name"]),
                title=f'증액 기회 — ROAS {r["roas"]:.0f}% (목표 {target:.0f}%)',
                evidence={
                    "cost": int(r["cost"]),
                    "revenue": int(r["revenue"]),
                    "conversions": int(r["conversions"]),
                    "roas": round(float(r["roas"]), 1),
                    "target_roas": float(target),
                },
            ))
    return out


def _device(df: pd.DataFrame) -> list[Signal]:
    """매체별 ROAS가 전체 ROAS × DEVICE_UNDERPERF_RATIO 미만."""
    if df.empty or df["cost"].sum() <= 0:
        return []
    g = _agg(df, "device")
    overall = float(df["revenue"].sum()) / float(df["cost"].sum()) * 100
    thr = overall * config.DEVICE_UNDERPERF_RATIO
    out: list[Signal] = []
    for _, r in g.iterrows():
        if r["cost"] > 0 and r["roas"] < thr:
            out.append(Signal(
                severity="mid",
                signal_type="underperf_device",
                level="device",
                entity_name=str(r["name"]),
                title=f'{r["name"]} 매체 저효율 — ROAS {r["roas"]:.0f}% (전체 {overall:.0f}%의 절반 미만)',
                evidence={
                    "cost": int(r["cost"]),
                    "revenue": int(r["revenue"]),
                    "roas": round(float(r["roas"]), 1),
                    "overall_roas": round(overall, 1),
                    "threshold": round(thr, 1),
                },
            ))
    return out


def _high_cpc_low_cvr(g: pd.DataFrame, level: str) -> list[Signal]:
    """CPC 상위 20% AND 전환율 하위 20%. 후보 풀이 너무 작으면 무의미해서 가드."""
    cand = g[g["clicks"] >= 5].copy()
    if len(cand) < 5:
        return []
    cpc_thr = cand["cpc"].quantile(1 - config.HIGH_CPC_TOP_PCT)
    cvr_thr = cand["cvr"].quantile(config.LOW_CVR_BOTTOM_PCT)
    out: list[Signal] = []
    for _, r in cand.iterrows():
        if r["cpc"] >= cpc_thr and r["cvr"] <= cvr_thr:
            out.append(Signal(
                severity="low",
                signal_type="high_cpc_low_cvr",
                level=level,
                entity_name=str(r["name"]),
                title=f'고CPC·저전환 — CPC {int(r["cpc"]):,}원, 전환율 {r["cvr"]:.1f}%',
                evidence={
                    "cpc": int(r["cpc"]),
                    "cvr": round(float(r["cvr"]), 2),
                    "cpc_threshold": int(cpc_thr),
                    "cvr_threshold": round(float(cvr_thr), 2),
                    "clicks": int(r["clicks"]),
                    "cost": int(r["cost"]),
                },
            ))
    return out


# --- 진단 메인 ---

_SEVERITY_ORDER = {"high": 0, "mid": 1, "low": 2}


def _caveats(df: pd.DataFrame) -> list[str]:
    if df.empty:
        return ["데이터가 없어 평가하지 않았습니다."]
    notes: list[str] = []
    days = int(df["date"].nunique()) if "date" in df.columns else 0
    if days <= 1:
        notes.append(
            f"기간 {days}일치 데이터라 추세 기반 판단은 생략했습니다(ROAS·비용 정적 규칙만 적용)."
        )
    if days <= 3 and df["clicks"].sum() < config.LEAK_MIN_CLICKS:
        notes.append(
            f'전체 클릭 {int(df["clicks"].sum())}회로 "비용 누수(클릭 {config.LEAK_MIN_CLICKS}+ AND 전환 0)" 규칙이 트리거되기 어렵습니다.'
        )
    notes.append("보고서에 평균 노출순위 데이터가 없어 노출순위 관련 규칙은 적용하지 않았습니다.")
    return notes


def evaluate(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: DeviceFilter = None,
) -> dict:
    df = fetch_perf_df(account_id, date_from, date_to, device)
    signals: list[Signal] = []
    if not df.empty:
        camp = _agg(df, "campaign")
        qry = _agg(df, "query")
        signals.extend(_leak(camp, "campaign"))
        signals.extend(_leak(qry, "query"))
        signals.extend(_opportunity(camp, "campaign"))
        # 매체 신호는 사용자가 매체 필터를 안 걸었을 때만 의미.
        if not device:
            signals.extend(_device(df))
        signals.extend(_high_cpc_low_cvr(qry, "query"))

    signals.sort(key=lambda s: (_SEVERITY_ORDER.get(s.severity, 9), -s.evidence.get("cost", 0)))
    counts = {"high": 0, "mid": 0, "low": 0}
    for s in signals:
        counts[s.severity] = counts.get(s.severity, 0) + 1

    return {
        "account_id": account_id,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
        "device": device,
        "counts": counts,
        "signals": [asdict(s) for s in signals],
        "data_caveats": _caveats(df),
    }
