"""네이버 검색광고 API 클라이언트.

인증 규칙 (공식):
  - Base URL: https://api.naver.com
  - 헤더 4종: X-Timestamp / X-API-KEY / X-Customer / X-Signature
  - 서명: HMAC-SHA256( "{timestamp}.{method}.{uri}", SECRET_KEY ) → base64
    * uri는 경로만 (쿼리스트링/도메인 제외)
  - SECRET_KEY는 서명 생성에만 쓰고 전송하지 않는다.

엔드포인트 (4-2):
  /ncc/campaigns         캠페인 목록
  /ncc/adgroups          광고그룹 목록 (?nccCampaignId=...)
  /ncc/keywords          키워드 목록   (?nccAdgroupId=...)
  /stats                 실시간/소량 성과 (POST + JSON 본문)
  /stat-reports          대용량 비동기 보고서
  /keywordstool          키워드 도구

지표 필드 매핑 (참고 — 실제 응답으로 한 번 확인 후 보강):
  impressions  ← impCnt
  clicks       ← clkCnt
  cost(원)     ← salesAmt   # 광고비. "매출 아님" 주의
  ctr          ← ctr
  cpc          ← cpc
  conversions  ← ccnt
  revenue(원)  ← convAmt
  avg_rank     ← avgRnk

  ※ 필드명은 응답 받아서 확정 후 ingest 단계에서 정규화.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Any
from urllib.parse import urlencode

import httpx

import config

BASE_URL = "https://api.naver.com"


# --- 인증 (CLAUDE.md §4-1 코드 그대로) ---

def _signature(timestamp: str, method: str, uri: str, secret_key: str) -> str:
    message = f"{timestamp}.{method}.{uri}"
    digest = hmac.new(
        secret_key.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("utf-8")


def headers(method: str, uri: str, api_key: str, secret_key: str, customer_id: str) -> dict:
    ts = str(int(time.time() * 1000))
    return {
        "Content-Type": "application/json; charset=UTF-8",
        "X-Timestamp": ts,
        "X-API-KEY": api_key,
        "X-Customer": str(customer_id),
        "X-Signature": _signature(ts, method, uri, secret_key),
    }


# --- 클라이언트 ---

class NaverAdsError(RuntimeError):
    """네이버 API 호출 실패 (상태 코드 / 본문 포함)."""

    def __init__(self, status: int, body: str, method: str, uri: str) -> None:
        super().__init__(f"{method} {uri} → {status}: {body[:300]}")
        self.status = status
        self.body = body


class NaverAdsClient:
    """네이버 검색광고 REST 래퍼. config에서 키를 읽어 기본값으로 사용."""

    def __init__(
        self,
        api_key: str | None = None,
        secret_key: str | None = None,
        customer_id: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.api_key = api_key or config.NAVER_API_KEY
        self.secret_key = secret_key or config.NAVER_SECRET_KEY
        self.customer_id = customer_id or config.NAVER_CUSTOMER_ID
        self.timeout = timeout

        if not (self.api_key and self.secret_key and self.customer_id):
            raise RuntimeError(
                "네이버 API 자격증명이 비어 있습니다. .env의 "
                "NAVER_API_KEY / NAVER_SECRET_KEY / NAVER_CUSTOMER_ID 를 확인하세요."
            )

    # 내부: 한 번의 동기 요청.
    def _request(
        self,
        method: str,
        uri: str,
        *,
        params: dict | None = None,
        json: Any = None,
    ) -> Any:
        url = BASE_URL + uri
        if params:
            url = f"{url}?{urlencode(params)}"
        h = headers(method, uri, self.api_key, self.secret_key, self.customer_id)
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.request(method, url, headers=h, json=json)
        if resp.status_code >= 400:
            raise NaverAdsError(resp.status_code, resp.text, method, uri)
        if not resp.content:
            return None
        ct = resp.headers.get("content-type", "")
        return resp.json() if "json" in ct else resp.text

    # --- 공개 메서드 ---

    def list_campaigns(self) -> list[dict]:
        return self._request("GET", "/ncc/campaigns") or []

    def list_adgroups(self, campaign_id: str | None = None) -> list[dict]:
        params = {"nccCampaignId": campaign_id} if campaign_id else None
        return self._request("GET", "/ncc/adgroups", params=params) or []

    def list_keywords(self, adgroup_id: str) -> list[dict]:
        return self._request(
            "GET", "/ncc/keywords", params={"nccAdgroupId": adgroup_id}
        ) or []

    def stats(
        self,
        ids: list[str],
        fields: list[str],
        *,
        time_range: dict | None = None,
        date_preset: str | None = None,
        breakdown: str | None = None,
    ) -> Any:
        """`/stats` POST 호출. 본문 스펙은 ingest 단계에서 정규화하며 보강."""
        body: dict = {"ids": ids, "fields": fields}
        if time_range:
            body["timeRange"] = time_range
        if date_preset:
            body["datePreset"] = date_preset
        if breakdown:
            body["breakdown"] = breakdown
        return self._request("POST", "/stats", json=body)
