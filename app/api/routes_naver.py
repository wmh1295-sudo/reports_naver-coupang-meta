"""/api/naver/* 엔드포인트.

수집:
  POST /upload         보고서 CSV 업로드 → 파싱 → DB upsert
조회:
  GET  /accounts       광고주 목록 + 데이터 카운트/기간
  GET  /date-range     특정 광고주의 사용 가능한 기간
  GET  /summary        기간/매체 요약 (요약 카드용)
  GET  /trend          일별 추세 (차트용)
  GET  /breakdown      캠페인/그룹/검색어 드릴다운 (테이블용)
보조:
  GET  /verify         네이버 API 인증 검증 (키워드도구 등 보조 호출용)
"""
import datetime
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Body, File, Query, UploadFile
from fastapi.responses import JSONResponse

from fastapi.responses import PlainTextResponse

from app.connectors.naver import NaverAdsClient, NaverAdsError
from app.services import query as Q
from app.services import rules as R
from app.services.ingest import ingest
from app.services.parse_report import parse_report
from app.services.report import build_report

router = APIRouter()

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)


@router.post("/upload")
async def upload_report(file: UploadFile = File(...)) -> JSONResponse:
    """네이버 검색광고 CSV 보고서(검색어+매체 / 전환+매체) 업로드."""
    content = await file.read()
    # 원본 파일명 보존(파일명에서 account_id 추출하기 때문).
    safe_name = Path(file.filename or "report.csv").name
    dest = UPLOAD_DIR / safe_name
    dest.write_bytes(content)

    try:
        parsed = parse_report(dest)
    except Exception as e:
        return JSONResponse(
            {"ok": False, "stage": "parse", "error": str(e), "filename": safe_name},
            status_code=400,
        )

    result = ingest(parsed)
    return JSONResponse({
        "ok": True,
        "filename": safe_name,
        "report_type": result.report_type,
        "account_id": result.account_id,
        "date_from": result.date_from.isoformat() if result.date_from else None,
        "date_to": result.date_to.isoformat() if result.date_to else None,
        "deleted": result.deleted,
        "inserted": result.inserted,
    })


# --- 조회 ---

@router.get("/accounts")
def get_accounts() -> JSONResponse:
    return JSONResponse({"accounts": Q.list_accounts()})


@router.patch("/accounts/{account_id}")
def patch_account(account_id: str, payload: dict = Body(...)) -> JSONResponse:
    """이름/마진율 부분 업데이트. payload 예: {"name": "다온식품", "margin_rate": 0.33}.
    margin_rate를 지우려면 {"margin_rate": null} 전송."""
    name = payload.get("name")
    margin = payload.get("margin_rate", "__unset__")
    if margin == "__unset__":
        updated = Q.update_account(account_id, name=name)
    elif margin is None:
        updated = Q.update_account(account_id, name=name, clear_margin=True)
    else:
        try:
            m = float(margin)
        except (TypeError, ValueError):
            return JSONResponse({"ok": False, "error": "margin_rate는 0~1 사이 숫자"}, status_code=400)
        if not (0 < m < 1):
            return JSONResponse({"ok": False, "error": "margin_rate는 0보다 크고 1보다 작아야 합니다 (예: 0.33)"}, status_code=400)
        updated = Q.update_account(account_id, name=name, margin_rate=m)
    return JSONResponse({"ok": True, "account": updated})


@router.get("/date-range")
def get_date_range(account_id: str) -> JSONResponse:
    return JSONResponse(Q.date_range(account_id))


@router.get("/summary")
def get_summary(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: Optional[Literal["PC", "모바일"]] = None,
) -> JSONResponse:
    return JSONResponse(Q.summary(account_id, date_from, date_to, device))


@router.get("/trend")
def get_trend(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: Optional[Literal["PC", "모바일"]] = None,
) -> JSONResponse:
    return JSONResponse(Q.trend(account_id, date_from, date_to, device))


@router.get("/breakdown")
def get_breakdown(
    account_id: str,
    level: Literal["campaign", "adgroup", "query"] = Query(...),
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: Optional[Literal["PC", "모바일"]] = None,
    campaign: Optional[str] = None,
    adgroup: Optional[str] = None,
) -> JSONResponse:
    return JSONResponse(
        Q.breakdown(account_id, level, date_from, date_to, device, campaign, adgroup)
    )


@router.get("/signals")
def get_signals(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: Optional[Literal["PC", "모바일"]] = None,
) -> JSONResponse:
    return JSONResponse(R.evaluate(account_id, date_from, date_to, device))


# --- 보고서 다운로드 (외부 LLM 입력용) ---

@router.get("/report")
def get_report(
    account_id: str,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    device: Optional[Literal["PC", "모바일"]] = None,
    include_kb: bool = True,
    download: bool = False,
) -> PlainTextResponse:
    """현재 화면의 데이터 + 진단 + KB를 묶은 Markdown 보고서.
    download=true면 Content-Disposition: attachment 헤더로 파일 다운로드 유도."""
    md = build_report(account_id, date_from, date_to, device, include_kb=include_kb)
    headers = {}
    if download:
        fname = f"naver_report_{account_id}_{date_from or 'all'}_{date_to or 'all'}.md"
        # Korean filename: RFC 5987 인코딩
        from urllib.parse import quote
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(fname)}"
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8", headers=headers)


# --- 보조 (네이버 API) ---

@router.get("/verify")
def verify_auth() -> JSONResponse:
    """`/ncc/campaigns` 1회 호출로 자격증명·서명·헤더가 모두 맞는지 검증."""
    try:
        client = NaverAdsClient()
    except RuntimeError as e:
        return JSONResponse({"ok": False, "stage": "config", "error": str(e)}, status_code=400)

    try:
        campaigns = client.list_campaigns()
    except NaverAdsError as e:
        return JSONResponse(
            {"ok": False, "stage": "api", "status": e.status, "error": str(e)},
            status_code=502,
        )
    except Exception as e:
        return JSONResponse(
            {"ok": False, "stage": "transport", "error": str(e)}, status_code=502
        )

    sample = [
        {
            "id": c.get("nccCampaignId"),
            "name": c.get("name"),
            "type": c.get("campaignTp"),
            "status": c.get("status"),
        }
        for c in campaigns[:5]
    ]
    return JSONResponse({"ok": True, "count": len(campaigns), "sample": sample})
