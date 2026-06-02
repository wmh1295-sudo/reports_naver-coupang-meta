"""네이버 검색광고 다운로드 CSV 파서.

지원 보고서 (헤더 컬럼셋으로 자동 감지):
  - 검색어+매체 보고서   → PerfRow 행으로 매핑
  - 전환+매체 보고서     → ConvBreakdown 행으로 매핑

파일 구조:
  - row 0: 보고서 제목줄 (예: '전환+매체보고서(2026.06.01.~2026.06.01.),161641')
  - row 1: 실제 헤더 (한글 컬럼명)
  - row 2~: 데이터
  - 인코딩: UTF-8 with BOM
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import pandas as pd


ReportType = Literal["search_term", "conversion"]


@dataclass
class ParsedReport:
    report_type: ReportType
    account_id: str
    date_from: date
    date_to: date
    rows: pd.DataFrame   # 정규화된 영문 컬럼명


# --- 헤더 → 표준 영문 컬럼 매핑 ---

_SEARCH_TERM_MAP = {
    "검색어": "query",
    "검색 유형": "match_type",
    "일별": "date",
    "캠페인": "campaign",
    "광고그룹": "adgroup",
    "매체이름": "media_name",
    "PC/모바일 매체": "device",
    "검색/콘텐츠 매체": "media_type",
    "노출수": "impressions",
    "클릭수": "clicks",
    "총비용": "cost",
    "총 전환수": "conversions",
    "총 전환매출액(원)": "revenue",
    "구매완료 전환수": "purchase_conv",
    "구매완료 전환매출액(원)": "purchase_revenue",
}

_CONV_MAP = {
    "검색/콘텐츠 매체": "media_type",
    "PC/모바일 매체": "device",
    "전환 유형": "conv_type",
    "매체이름": "media_name",
    "일별": "date",
    "캠페인": "campaign",
    "광고그룹": "adgroup",
    "광고그룹유형": "adgroup_type",
    "총 전환수": "total_conv",
    "직접전환수": "direct_conv",
    "간접전환수": "indirect_conv",
    "총 전환매출액(원)": "total_revenue",
    "직접전환매출액(원)": "direct_revenue",
    "간접전환매출액(원)": "indirect_revenue",
}


def _detect_type(headers: list[str]) -> ReportType:
    if "검색어" in headers and "노출수" in headers:
        return "search_term"
    if "전환 유형" in headers and "직접전환수" in headers:
        return "conversion"
    raise ValueError(
        f"알 수 없는 보고서 형식. 컬럼: {headers[:6]}... "
        "검색어+매체 또는 전환+매체 보고서만 지원합니다."
    )


def _parse_title_row(title: str) -> tuple[str | None, date | None, date | None]:
    """제목줄에서 account_id와 기간 추출.
    예: '"전환+매체보고서(2026.06.01.~2026.06.01.),161641"'
    """
    title = title.strip().strip('"')
    acc = None
    m = re.search(r",\s*(\d+)\s*$", title)
    if m:
        acc = m.group(1)
    df_, dt_ = None, None
    rng = re.search(r"\((\d{4}\.\d{2}\.\d{2}\.)\s*~\s*(\d{4}\.\d{2}\.\d{2}\.)\)", title)
    if rng:
        df_ = datetime.strptime(rng.group(1), "%Y.%m.%d.").date()
        dt_ = datetime.strptime(rng.group(2), "%Y.%m.%d.").date()
    return acc, df_, dt_


def _account_id_from_filename(path: Path) -> str | None:
    m = re.search(r",(\d+)\.csv$", path.name)
    return m.group(1) if m else None


def _parse_kor_date(s: str) -> date:
    """'2026.06.01.' → date(2026,6,1). 후행 점 허용."""
    return datetime.strptime(s.rstrip("."), "%Y.%m.%d").date()


def parse_report(path: str | Path) -> ParsedReport:
    path = Path(path)
    raw = path.read_text(encoding="utf-8-sig")
    lines = raw.splitlines()
    if len(lines) < 2:
        raise ValueError("CSV가 너무 짧습니다(제목줄+헤더 미포함).")
    title_row = lines[0]
    acc_t, date_from, date_to = _parse_title_row(title_row)
    acc = acc_t or _account_id_from_filename(path)
    if not acc:
        raise ValueError("account_id를 제목줄 또는 파일명에서 추출하지 못했습니다.")

    df = pd.read_csv(path, encoding="utf-8-sig", header=1)
    rtype = _detect_type(list(df.columns))

    if rtype == "search_term":
        df = df.rename(columns=_SEARCH_TERM_MAP)
        wanted = list(_SEARCH_TERM_MAP.values())
    else:
        df = df.rename(columns=_CONV_MAP)
        wanted = list(_CONV_MAP.values())

    # 필요한 컬럼만 추리고 누락시 0/빈 문자열로 채움.
    for col in wanted:
        if col not in df.columns:
            df[col] = 0 if col not in {"query", "match_type", "date", "campaign",
                                       "adgroup", "media_name", "device", "media_type",
                                       "conv_type", "adgroup_type"} else ""
    df = df[wanted].copy()

    # 날짜 변환.
    df["date"] = df["date"].astype(str).map(_parse_kor_date)

    # 정수 컬럼: 비숫자/NaN → 0
    int_cols = [c for c in wanted if c not in {
        "query", "match_type", "date", "campaign", "adgroup", "media_name",
        "device", "media_type", "conv_type", "adgroup_type"
    }]
    for c in int_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)

    # 기간을 데이터에서 다시 산출(제목줄이 깨졌을 때를 위한 fallback).
    if date_from is None and len(df):
        date_from = df["date"].min()
    if date_to is None and len(df):
        date_to = df["date"].max()

    return ParsedReport(
        report_type=rtype,
        account_id=acc,
        date_from=date_from,
        date_to=date_to,
        rows=df,
    )
