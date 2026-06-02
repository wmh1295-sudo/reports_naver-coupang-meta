"""파생 지표 계산. 0 나눗셈 가드 포함.

스칼라용 `compute_derived`와 DataFrame용 `enrich` 두 가지 제공.
규칙엔진/대시보드 어디서든 같은 식을 쓰도록 단일 출처를 유지한다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def compute_derived(
    impressions: float = 0,
    clicks: float = 0,
    cost: float = 0,
    conversions: float = 0,
    revenue: float = 0,
    **_ignored,
) -> dict[str, float]:
    """단일 집계 dict에 대한 파생지표. 분모 0 → 0.

    ctr: %, cpc: 원, cvr: %, cpa: 원, roas: %
    """
    return {
        "ctr": (clicks / impressions * 100) if impressions else 0.0,
        "cpc": (cost / clicks) if clicks else 0.0,
        "cvr": (conversions / clicks * 100) if clicks else 0.0,
        "cpa": (cost / conversions) if conversions else 0.0,
        "roas": (revenue / cost * 100) if cost else 0.0,
    }


def _safe_div(num: pd.Series, den: pd.Series, scale: float = 1.0) -> pd.Series:
    """element-wise num/den * scale. den==0인 행은 0."""
    safe = den.where(den != 0, 1)
    out = (num / safe) * scale
    return out.where(den != 0, 0)


def enrich(df: pd.DataFrame) -> pd.DataFrame:
    """집계된 DataFrame에 ctr/cpc/cvr/cpa/roas 컬럼 추가.
    필요한 입력 컬럼: impressions, clicks, cost, conversions, revenue.
    """
    df = df.copy()
    df["ctr"] = _safe_div(df["clicks"], df["impressions"], 100)
    df["cpc"] = _safe_div(df["cost"], df["clicks"])
    df["cvr"] = _safe_div(df["conversions"], df["clicks"], 100)
    df["cpa"] = _safe_div(df["cost"], df["conversions"])
    df["roas"] = _safe_div(df["revenue"], df["cost"], 100)
    # JSON 직렬화 안전: inf/NaN → 0
    return df.replace([np.inf, -np.inf, np.nan], 0)
