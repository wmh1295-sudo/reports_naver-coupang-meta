"""파싱된 보고서 DataFrame을 DB에 upsert.

업로드 정책: 같은 (account_id, date 범위, 보고서 종류)는
삭제 후 재삽입 — 재업로드한 수치로 갈아끼움.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlmodel import select

from app.db import get_session
from app.models import Account, ConvBreakdown, PerfRow
from app.services.parse_report import ParsedReport


@dataclass
class IngestResult:
    report_type: str
    account_id: str
    date_from: date
    date_to: date
    deleted: int
    inserted: int


def _ensure_account(session, account_id: str) -> None:
    if session.get(Account, account_id) is None:
        session.add(Account(account_id=account_id))


def ingest(parsed: ParsedReport) -> IngestResult:
    """보고서 1개 → DB 반영. 트랜잭션 1회."""
    Model = PerfRow if parsed.report_type == "search_term" else ConvBreakdown
    df = parsed.rows

    with get_session() as s:
        _ensure_account(s, parsed.account_id)

        # 같은 기간/계정의 기존 row 삭제
        old = s.exec(
            select(Model).where(
                Model.account_id == parsed.account_id,
                Model.date >= parsed.date_from,
                Model.date <= parsed.date_to,
            )
        ).all()
        for row in old:
            s.delete(row)

        # 새 row 삽입
        records = df.to_dict(orient="records")
        for rec in records:
            rec["account_id"] = parsed.account_id
            s.add(Model(**rec))

        s.commit()
        return IngestResult(
            report_type=parsed.report_type,
            account_id=parsed.account_id,
            date_from=parsed.date_from,
            date_to=parsed.date_to,
            deleted=len(old),
            inserted=len(records),
        )
