"""분석 보고서(Markdown) 생성.

사용자가 보고서를 다운로드하거나 클립보드에 복사해 외부 LLM(ChatGPT/Claude)에 붙여넣어
풍부한 컨텍스트로 분석을 받을 수 있도록 한 파일에 다음을 묶는다:

  1) 광고주 정보(ID/이름/마진율/손익분기 ROAS/목표 ROAS)
  2) 분석 기간/매체 필터
  3) 요약 지표 (전체 합계)
  4) 진단 신호 + 데이터 한계
  5) 매체별(PC/모바일) 분해
  6) 캠페인 (전체, 비용 상위)
  7) 광고그룹 (비용 상위 20)
  8) 검색어 (비용 상위 30, ROAS 상위 10)
  9) 전환 유형 분해 (ConvBreakdown 있을 때만)
 10) 운영 원리(KB) — 선택
 11) LLM에게 보낼 때 추천 질문 예시
"""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Optional

import config
from app.services import query as Q
from app.services.metrics import enrich
from app.services.rules import evaluate as evaluate_signals
from sqlalchemy import text
from app.db import engine
import pandas as pd

_KB_PATH = Path(__file__).resolve().parents[2] / "knowledge" / "naver_guide.md"


def _kb_text() -> str:
    try:
        return _KB_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _fmt_won(v) -> str:
    return f"{int(round(float(v))):,}원" if v is not None else "-"


def _fmt_int(v) -> str:
    return f"{int(round(float(v))):,}" if v is not None else "-"


def _fmt_pct(v, digits: int = 1) -> str:
    return f"{float(v):.{digits}f}%" if v is not None else "-"


def _table(headers: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return "_(데이터 없음)_"
    head = "| " + " | ".join(headers) + " |"
    sep = "| " + " | ".join(["---"] * len(headers)) + " |"
    body = "\n".join("| " + " | ".join(r) + " |" for r in rows)
    return f"{head}\n{sep}\n{body}"


def _perf_row(r: dict, name_label: str = "이름") -> list[str]:
    return [
        str(r.get(name_label.lower(), r.get("name", "-"))),
        _fmt_int(r.get("impressions", 0)),
        _fmt_int(r.get("clicks", 0)),
        _fmt_pct(r.get("ctr", 0), 2),
        _fmt_won(r.get("cpc", 0)),
        _fmt_won(r.get("cost", 0)),
        _fmt_int(r.get("conversions", 0)),
        _fmt_won(r.get("revenue", 0)),
        _fmt_pct(r.get("roas", 0), 0),
    ]


_PERF_HEADERS = ["이름", "노출", "클릭", "CTR", "CPC", "비용", "전환", "매출", "ROAS"]


# --- 분해 헬퍼들 (query.py의 fetch_perf_df 재활용해서 자유롭게 그룹화) ---

def _adgroup_rollup(account_id, date_from, date_to, device, top_n=20) -> list[dict]:
    df = Q.fetch_perf_df(account_id, date_from, date_to, device)
    if df.empty:
        return []
    g = df.groupby(["campaign", "adgroup"], as_index=False).agg(Q.PERF_AGGS)
    g = enrich(g)
    g["name"] = g["campaign"] + " ▸ " + g["adgroup"]
    g = g.sort_values("cost", ascending=False).head(top_n)
    return g.to_dict(orient="records")


def _device_rollup(account_id, date_from, date_to) -> list[dict]:
    df = Q.fetch_perf_df(account_id, date_from, date_to, device=None)
    if df.empty:
        return []
    g = df.groupby("device", as_index=False).agg(Q.PERF_AGGS)
    g = enrich(g).rename(columns={"device": "name"})
    return g.to_dict(orient="records")


def _media_rollup(account_id, date_from, date_to, device) -> list[dict]:
    """매체이름(네이버 통합검색-모바일 등) 단위 분해."""
    df = Q.fetch_perf_df(account_id, date_from, date_to, device)
    if df.empty:
        return []
    g = df.groupby("media_name", as_index=False).agg(Q.PERF_AGGS)
    g = enrich(g).rename(columns={"media_name": "name"})
    g = g.sort_values("cost", ascending=False)
    return g.to_dict(orient="records")


def _conv_breakdown_rollup(account_id, date_from, date_to) -> list[dict]:
    """전환 유형(구매완료/장바구니 등)별 — ConvBreakdown 테이블."""
    where = "account_id = :a"
    params: dict = {"a": account_id}
    if date_from:
        where += " AND date >= :df"; params["df"] = date_from.isoformat()
    if date_to:
        where += " AND date <= :dt"; params["dt"] = date_to.isoformat()
    sql = text(f"""
        SELECT conv_type AS name,
               SUM(total_conv)        AS total_conv,
               SUM(direct_conv)       AS direct_conv,
               SUM(indirect_conv)     AS indirect_conv,
               SUM(total_revenue)     AS total_revenue,
               SUM(direct_revenue)    AS direct_revenue,
               SUM(indirect_revenue)  AS indirect_revenue
        FROM convbreakdown
        WHERE {where}
        GROUP BY conv_type
        ORDER BY SUM(total_revenue) DESC
    """)
    with engine.connect() as conn:
        df = pd.read_sql(sql, conn, params=params)
    return df.to_dict(orient="records") if not df.empty else []


def build_report(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: Optional[str] = None,
    include_kb: bool = True,
) -> str:
    acc = Q.get_account(account_id)
    summary = Q.summary(account_id, date_from, date_to, device)["totals"]
    signals = evaluate_signals(account_id, date_from, date_to, device)

    campaigns = Q.breakdown(account_id, "campaign", date_from, date_to, device)["rows"]
    adgroups = _adgroup_rollup(account_id, date_from, date_to, device, top_n=20)
    devices = _device_rollup(account_id, date_from, date_to)
    medias = _media_rollup(account_id, date_from, date_to, device)
    conv_types = _conv_breakdown_rollup(account_id, date_from, date_to)

    queries = Q.breakdown(account_id, "query", date_from, date_to, device)["rows"]
    qry_top_cost = queries[:30]
    qry_top_roas = sorted(queries, key=lambda r: r.get("roas", 0), reverse=True)[:10]

    lines: list[str] = []
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines.append(f"# 네이버 검색광고 분석 보고서")
    lines.append("")
    lines.append("> 아래는 한 광고주의 네이버 검색광고 데이터입니다. 진단 신호와 운영 원리(KB)도 같이 첨부합니다.")
    lines.append("> 데이터에 근거해 우선순위 액션 3가지, 그 근거, 예상 결과(방향성), 리스크를 제시해주세요.")
    lines.append(f"> 생성: {now}")
    lines.append("")

    # 1) 광고주 정보
    margin = acc.get("margin_rate")
    breakeven = f"{round(100/margin)}%" if margin else "(마진율 미입력)"
    lines.append("## 1. 광고주 정보")
    lines.append(f"- 광고주 ID: **{account_id}**" + (f" · 이름: {acc['name']}" if acc.get("name") else ""))
    lines.append(f"- 마진율: {f'{margin*100:.1f}%' if margin else '(미입력 — 일반론으로 답변)'}")
    lines.append(f"- 손익분기 ROAS: {breakeven}")
    lines.append(f"- 현재 목표 ROAS: {config.TARGET_ROAS:.0f}%")
    lines.append("")

    # 2) 기간/매체
    lines.append("## 2. 분석 범위")
    lines.append(f"- 기간: {date_from or '전체'} ~ {date_to or '전체'}")
    lines.append(f"- 매체 필터: {device or '통합 (PC + 모바일)'}")
    lines.append("")

    # 3) 요약 합계
    lines.append("## 3. 요약 합계")
    lines.append(_table(
        ["지표", "값"],
        [
            ["노출", _fmt_int(summary["impressions"])],
            ["클릭", _fmt_int(summary["clicks"])],
            ["CTR", _fmt_pct(summary["ctr"], 2)],
            ["CPC", _fmt_won(summary["cpc"])],
            ["비용", _fmt_won(summary["cost"])],
            ["전환수", _fmt_int(summary["conversions"])],
            ["전환매출", _fmt_won(summary["revenue"])],
            ["ROAS", _fmt_pct(summary["roas"], 0)],
        ],
    ))
    lines.append("")

    # 4) 진단 신호
    c = signals["counts"]
    lines.append(f"## 4. 진단 신호 (긴급 {c.get('high',0)} · 점검 {c.get('mid',0)} · 참고 {c.get('low',0)})")
    if not signals["signals"]:
        lines.append("_현재 임계치로 잡힌 신호 없음._")
    else:
        for s in signals["signals"]:
            sev = {"high": "🔴 긴급", "mid": "🟡 점검", "low": "⚪ 참고"}.get(s["severity"], s["severity"])
            typ = {"leak": "비용 누수", "opportunity": "증액 기회",
                   "underperf_device": "매체 저효율",
                   "high_cpc_low_cvr": "고CPC·저전환"}.get(s["signal_type"], s["signal_type"])
            lvl = {"campaign": "캠페인", "query": "검색어", "device": "매체"}.get(s["level"], s["level"])
            lines.append(f"### {sev} · {lvl} · {typ} — {s['entity_name']}")
            lines.append(f"- {s['title']}")
            ev = s.get("evidence", {})
            ev_str = ", ".join(f"{k}={v}" for k, v in ev.items())
            lines.append(f"- 근거: {ev_str}")
            lines.append("")
    if signals.get("data_caveats"):
        lines.append("**데이터 한계**")
        for cav in signals["data_caveats"]:
            lines.append(f"- {cav}")
        lines.append("")

    # 5) 매체별
    lines.append("## 5. 매체(디바이스)별")
    lines.append(_table(_PERF_HEADERS, [_perf_row(r) for r in devices]))
    lines.append("")

    # 6) 캠페인
    lines.append(f"## 6. 캠페인 (비용순, {len(campaigns)}개)")
    lines.append(_table(_PERF_HEADERS, [_perf_row(r) for r in campaigns]))
    lines.append("")

    # 7) 광고그룹
    lines.append(f"## 7. 광고그룹 (비용 상위 {len(adgroups)})")
    lines.append(_table(_PERF_HEADERS, [_perf_row(r) for r in adgroups]))
    lines.append("")

    # 8) 검색어
    lines.append(f"## 8. 검색어 — 비용 상위 {len(qry_top_cost)}")
    lines.append(_table(_PERF_HEADERS, [_perf_row(r) for r in qry_top_cost]))
    lines.append("")
    lines.append(f"## 8-2. 검색어 — ROAS 상위 {len(qry_top_roas)} (비용 발생 항목)")
    lines.append(_table(_PERF_HEADERS, [_perf_row(r) for r in qry_top_roas if r.get("cost", 0) > 0]))
    lines.append("")

    # 9) 전환 유형
    if conv_types:
        lines.append("## 9. 전환 유형 분해")
        lines.append(_table(
            ["전환 유형", "총 전환", "직접", "간접", "총 매출", "직접 매출", "간접 매출"],
            [[
                str(r["name"]),
                _fmt_int(r["total_conv"]),
                _fmt_int(r["direct_conv"]),
                _fmt_int(r["indirect_conv"]),
                _fmt_won(r["total_revenue"]),
                _fmt_won(r["direct_revenue"]),
                _fmt_won(r["indirect_revenue"]),
            ] for r in conv_types],
        ))
        lines.append("")

    # 10) 추천 질문
    lines.append("## 10. 외부 LLM에게 보낼 때 추천 질문 예시")
    qs = [
        "위 데이터 기반으로 우선순위 액션 3가지를 알려주세요(근거+예상결과+리스크).",
        "ROAS가 목표 위인 캠페인을 어떻게 증액하면 좋을까요? 학습 기간/단계도 같이.",
        "비용은 쓰는데 전환이 없는 항목이 있다면 어떻게 조치할지 알려주세요.",
        "PC vs 모바일 매체 효율 차이를 어떻게 활용할 수 있을까요?",
        "현재 목표 ROAS가 적절한지 마진율 기준으로 평가해주세요.",
        "다음 1주일 동안 가장 먼저 시도할 변화 1가지를 골라주세요.",
    ]
    for i, q in enumerate(qs, 1):
        lines.append(f"{i}. {q}")
    lines.append("")

    # 11) KB
    if include_kb:
        kb = _kb_text()
        if kb:
            lines.append("---")
            lines.append("")
            lines.append("# 부록. 검색광고 운영 원리 (KB)")
            lines.append("")
            lines.append(kb)

    return "\n".join(lines)
