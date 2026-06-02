"""정규화된 광고 데이터 스키마.

두 종류의 네이버 보고서를 받는다:
  - 검색어+매체 보고서 → PerfRow (트래픽/전환 통합 메트릭, 검색어 단위까지)
  - 전환+매체 보고서   → ConvBreakdown (전환 유형별 분해. 보조)

업로드 정책: 같은 (account_id, date) 조합은 재업로드 시 전부 삭제 후 재삽입
(중복 방지 + 수치 갱신을 동시에). ingest.py의 upsert_*에서 처리.
"""
import datetime
from typing import Optional

from sqlmodel import Field, SQLModel


class Account(SQLModel, table=True):
    """광고주(파일명 / 보고서 제목줄의 ID)."""
    account_id: str = Field(primary_key=True)   # "161641"
    name: Optional[str] = None                  # 사용자가 별칭 부여 가능
    # 마진율(0~1, 예: 0.33 = 33%). breakeven ROAS = 1/margin_rate*100.
    # None이면 advisor가 일반론으로 설명.
    margin_rate: Optional[float] = None


class PerfRow(SQLModel, table=True):
    """검색어+매체 보고서 1행. 가장 상세한 트래픽/전환 메트릭."""
    id: Optional[int] = Field(default=None, primary_key=True)
    account_id: str = Field(index=True, foreign_key="account.account_id")
    date: datetime.date = Field(index=True)

    campaign: str = Field(index=True)
    adgroup: str
    query: str = Field(index=True)              # 검색어
    match_type: str                             # "확장" | "일치"
    device: str                                 # "PC" | "모바일"
    media_name: str                             # "네이버 통합검색 - 모바일" 등
    media_type: str                             # "검색" | "콘텐츠"

    impressions: int = 0
    clicks: int = 0
    cost: int = 0                               # 광고비(원)
    conversions: int = 0                        # 총 전환수
    revenue: int = 0                            # 총 전환매출액(원)
    purchase_conv: int = 0                      # 구매완료 전환수
    purchase_revenue: int = 0                   # 구매완료 전환매출액(원)


class ConvBreakdown(SQLModel, table=True):
    """전환+매체 보고서 1행. 전환 유형(장바구니/구매완료 등)별 분해."""
    id: Optional[int] = Field(default=None, primary_key=True)
    account_id: str = Field(index=True, foreign_key="account.account_id")
    date: datetime.date = Field(index=True)

    campaign: str = Field(index=True)
    adgroup: str
    adgroup_type: str                           # "쇼핑-쇼핑몰 상품형" 등
    conv_type: str                              # "장바구니 담기" / "구매완료" 등
    device: str
    media_name: str
    media_type: str

    total_conv: int = 0
    direct_conv: int = 0
    indirect_conv: int = 0
    total_revenue: int = 0
    direct_revenue: int = 0
    indirect_revenue: int = 0
