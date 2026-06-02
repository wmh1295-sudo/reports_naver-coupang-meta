# Phase 1 — 네이버 검색광고 대시보드 빌드 명세서 (Claude Code 핸드오프)

> 이 문서를 프로젝트 루트에 `CLAUDE.md` 로 두고 Claude Code에게 그대로 맡기면 됩니다.
> 범위는 **네이버 검색광고 한 플랫폼**입니다. 쿠팡/메타는 이후 단계에서 같은 패턴으로 확장합니다.
> 버전: v0.1 · 기준일: 2026-06-02

---

## 0. Claude Code에게 (시작 시 가장 먼저 할 일)

1. 이 문서를 끝까지 읽는다.
2. **네이버 공식 API 문서**(`https://naver.github.io/searchad-apidoc`)와 GitHub 레포의
   Stat API / StatReport 필드 정의를 직접 확인해 **정확한 필드명**을 가져온다.
   (이 문서의 필드명은 참고용이며, 공식 문서가 우선이다.)
3. 아래 "작업 순서(Tasks)"를 위에서부터 하나씩, 각 단계가 동작하는지 확인하며 진행한다.
4. 실제 API 키는 `.env` 에서만 읽고, **절대 코드/깃에 커밋하지 않는다.**

---

## 1. 목표 & 완성 정의(Definition of Done)

**한 줄 목표:** 네이버 검색광고 데이터를 자동 수집해 웹 대시보드로 보고, 비효율/기회
구간을 규칙 기반으로 진단한 뒤, 마지막에 LLM이 "근거+예상결과"가 담긴 제안을 생성한다.

**완성 기준 (이게 다 되면 Phase 1 끝):**
- [ ] 로컬에서 `http://localhost:8000` 접속 시 상단에 `[쿠팡] [네이버] [메타]` 탭이 보인다
      (쿠팡/메타는 "준비중" placeholder, 네이버만 동작)
- [ ] 기간 선택 후 "데이터 수집" 누르면 네이버 API에서 캠페인/그룹/키워드 성과를 가져와 로컬 DB에 저장
- [ ] 네이버 탭에서 캠페인 → 그룹 → 키워드 드릴다운, 매체(PC/모바일) 분해가 보인다
- [ ] 핵심 지표(노출/클릭/CTR/CPC/비용/전환/전환매출/ROAS)와 추세 차트가 표시된다
- [ ] 규칙 엔진이 "비용 누수 / 증액 기회 / 저효율 매체" 등을 자동 플래그한다
- [ ] (마지막 작업) 플래그된 항목에 대해 LLM이 제안 카드(무엇을/왜/예상결과/리스크)를 생성한다

---

## 2. 기술 스택 (확정)

| 영역 | 선택 | 비고 |
|---|---|---|
| 언어 | Python 3.11+ | |
| 백엔드 | FastAPI + Uvicorn | API 커넥터/AI 계층 확장에 유리 |
| DB | SQLite (SQLModel 또는 SQLAlchemy) | 로컬 1인용에 충분 |
| 데이터 처리 | pandas | 정규화·집계 |
| HTTP | httpx (또는 requests) | 네이버 API 호출 |
| 프런트 | FastAPI가 서빙하는 단일 페이지 (HTML + Tailwind CDN + Chart.js) | 별도 node 빌드 없이 빠르게 |
| AI | Anthropic API (claude) | 제안 생성 (마지막 작업) |
| 설정 | `.env` (python-dotenv) + `config.py` | 키/임계치 분리 |

> 프런트는 처음엔 단일 HTML로 충분하다. 화면이 복잡해지면 그때 React(Vite)로 이관해도 된다.
> 한 프로세스로 시작하는 것을 우선한다.

---

## 3. 프로젝트 구조

```
naver-ads-dashboard/
├─ CLAUDE.md                  # 이 문서
├─ .env.example               # 키 템플릿 (실제 .env는 gitignore)
├─ .gitignore                 # .env, *.db, __pycache__ 포함
├─ requirements.txt
├─ config.py                  # 임계치/목표ROAS 등 설정 상수
├─ app/
│  ├─ main.py                 # FastAPI 엔트리, 라우팅, 정적 페이지 서빙
│  ├─ db.py                   # DB 엔진/세션, 테이블 생성
│  ├─ models.py               # 공통 스키마(정규화 테이블)
│  ├─ connectors/
│  │  └─ naver.py             # 네이버 검색광고 API 클라이언트
│  ├─ services/
│  │  ├─ ingest.py            # 수집 → 정규화 → 저장
│  │  ├─ metrics.py           # 파생지표 계산(ctr/cpc/cvr/cpa/roas)
│  │  ├─ rules.py             # 규칙 엔진(신호 플래그)
│  │  └─ advisor.py           # LLM 제안 생성 (마지막 작업)
│  ├─ api/
│  │  └─ routes_naver.py      # /api/naver/* 엔드포인트
│  └─ web/
│     ├─ index.html           # 탭 UI + 네이버 대시보드
│     └─ static/              # js/css
└─ knowledge/
   └─ naver_guide.md          # 네이버 광고 최적화 원칙 정리(LLM 참조용 KB)
```

---

## 4. 네이버 검색광고 API — 핵심 정보 (검증됨)

### 4-1. 인증 (가장 에러 잦은 부분 — 아래 그대로 사용)
- **Base URL:** `https://api.naver.com`
- 발급 정보 3종: `API_KEY`(액세스 라이선스), `SECRET_KEY`, `CUSTOMER_ID`
  - 네이버 검색광고 관리자센터 > 도구 > API 사용 관리 에서 발급
- 모든 요청 헤더에 아래를 넣는다:
  - `X-Timestamp`: 현재시각 밀리초 문자열
  - `X-API-KEY`: API_KEY
  - `X-Customer`: CUSTOMER_ID
  - `X-Signature`: HMAC-SHA256 서명 (아래)
- **서명 규칙:** `message = "{timestamp}.{method}.{uri}"` 를 SECRET_KEY로 HMAC-SHA256 →
  base64 인코딩. 여기서 `uri`는 **경로만**(예: `/stats`), 쿼리스트링/도메인 제외.

```python
# app/connectors/naver.py — 인증 모듈 (이대로 사용)
import time, hmac, hashlib, base64

def _signature(timestamp: str, method: str, uri: str, secret_key: str) -> str:
    message = f"{timestamp}.{method}.{uri}"
    digest = hmac.new(secret_key.encode("utf-8"),
                      message.encode("utf-8"),
                      hashlib.sha256).digest()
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
```

> 주의: 일부 예제에 `X-API-SECRET` 헤더가 보이지만 공식 방식은 위 4개 헤더다.
> SECRET_KEY는 서명 생성에만 쓰고 전송하지 않는다.

### 4-2. 사용할 엔드포인트 (정확한 필드는 공식문서로 확정할 것)
| 용도 | 경로(uri) | 비고 |
|---|---|---|
| 캠페인 목록 | `/ncc/campaigns` | 캠페인 구조/이름 |
| 광고그룹 목록 | `/ncc/adgroups` | `nccCampaignId`로 필터 |
| 키워드 목록 | `/ncc/keywords` | `nccAdgroupId`로 필터 |
| 성과(소량/실시간) | `/stats` | `ids`, `fields`, `timeRange`/`datePreset`, `breakdown` |
| 대용량 일별 보고서 | `/stat-reports` | 비동기: 생성→상태폴링→다운로드 |
| 키워드 도구 | `/keywordstool` | 검색량/연관키워드(보조) |

- **MVP 수집 권장:** 구조는 `/ncc/*`로 이름을 가져오고, 성과는 `/stats`로 기간/분해를 받는다.
  데이터가 커지면 `/stat-reports`(비동기)로 전환.
- **분해(breakdown):** 매체(PC/모바일), 일별, 시간대, 지역, 소재 등 지원.
- **지표 필드(참고, 확정 필요):** 노출 `impCnt`, 클릭 `clkCnt`, **광고비 `salesAmt`(=spend, 매출 아님 주의)**,
  `ctr`, `cpc`, 평균노출순위 `avgRnk`, 전환수 `ccnt`, 전환매출 `convAmt`, ROAS 관련 `ror`/`crto`.
  → **반드시 공식문서에서 현재 필드명을 확인**하고, 매핑 표를 `connectors/naver.py` 상단 주석에 남길 것.

### 4-3. 제약
- Rate limit 존재 → 기간 분할 + 짧은 backoff. 키워드 도구 등 일부는 호출수 제한 빡빡.
- 전일 데이터는 익일 일정 시각 이후 확정 → UI에 "기준 시점/실시간 아님" 표기.
- 과거 데이터 보존 한도(대용량 보고서 기준 약 365일) 고려.

---

## 5. 공통 데이터 모델 (정규화 — 쿠팡/메타도 재사용)

```python
# app/models.py 개념 스키마
class PerfRow:
    platform: str        # "naver"
    account_id: str      # CUSTOMER_ID
    date: date
    level: str           # "campaign" | "adgroup" | "keyword"
    entity_id: str
    entity_name: str
    parent_id: str | None
    device: str | None   # "PC" | "MOBILE" | None(통합)
    impressions: int
    clicks: int
    cost: int            # 광고비(원)
    conversions: float
    revenue: int         # 전환매출(원)
    extra: dict          # avg_rank 등 플랫폼 고유지표 JSON 보존
    # 파생지표(ctr/cpc/cvr/cpa/roas)는 저장 대신 metrics.py에서 계산하거나 view로 제공
```

- 매체/일별 등 분해는 같은 테이블에 `device`/`date`로 행을 늘려 저장.
- 파생지표 계산은 `services/metrics.py`에 단일 함수로(0 나눗셈 가드 포함).

---

## 6. 화면 (네이버 탭 와이어)

```
┌ [쿠팡] [네이버✓] [메타] ──────────  계정▾  기간[2026-05-01~05-31]  [데이터 수집] ┐
│                                                                              │
│  ▣ 요약 카드:  비용  |  전환매출  |  ROAS  |  클릭  |  CTR  |  CPC            │
│                                                                              │
│  ▣ 추세 차트(일별): 비용 vs 전환매출 (이중축) + ROAS 라인                       │
│                                                                              │
│  ▣ 진단 알림:  🔴 비용누수 3건   🟢 증액기회 2건   🟡 매체 점검 1건            │
│                                                                              │
│  ▣ 테이블(드릴다운): 캠페인 ▸ 그룹 ▸ 키워드                                    │
│     컬럼: 이름 | 노출 | 클릭 | CTR | CPC | 비용 | 전환 | 전환매출 | ROAS | 신호 │
│     매체 토글: [통합 | PC | 모바일]                                           │
│                                                                              │
│  ▣ AI 제안 패널(우측/하단): 제안 카드 목록 (마지막 작업에서 활성화)             │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 7. 규칙 엔진 (Phase 1 핵심 — `services/rules.py`)

임계치는 모두 `config.py`에서 조정 가능하게. 초기값 예시:

| 신호 | 조건(초기 임계치) | 의미 / 액션 후보 |
|---|---|---|
| 🔴 비용 누수 | `clicks ≥ 30` AND `conversions == 0` AND 그룹 내 `cost` 상위 20% | 제외/입찰 하향 검토 |
| 🟢 증액 기회 | `roas ≥ TARGET_ROAS(기본 300%)` AND 노출/클릭 추세 상승 | 예산·입찰 상향 |
| 🟡 저효율 매체 | 매체별 `roas` < 전체평균 `roas` × 0.5 | 매체 입찰가중치 조정 |
| 🟠 고CPC·저전환 | `cpc` 상위 20% AND `cvr` 하위 20% | 키워드/소재 점검 |
| ⚪ 노출순위 낮음 | `avg_rank` 임계 초과인데 전환 좋은 키워드 | 입찰 상향 후보 |

- 각 신호는 `{entity, signal_type, severity, evidence(dict)}` 형태로 반환.
- `evidence`에는 판단에 쓴 실제 수치를 담아 둔다(LLM 제안 단계 입력으로 사용).

---

## 8. LLM 제안 (마지막 작업 — `services/advisor.py`)

- 입력: 규칙 엔진이 만든 신호 + 해당 엔티티 원본 수치 + `knowledge/naver_guide.md` 관련 발췌
- Anthropic API 호출. 출력은 **항상 4요소** 포함하도록 프롬프트로 강제:
  1. 무엇을 바꿀지 (구체적 액션)
  2. 왜 (KB 원리 + 데이터 근거)
  3. 예상 결과 (가정 명시, 단정 금지 — "방향성/대략적 폭, 검증 필요")
  4. 리스크/주의 (학습 변동, 계절성, 데이터 부족 등)
- 출력 포맷은 JSON으로 받아 카드로 렌더(파싱 안정성). 키 유출 방지: API 키는 `.env`.

---

## 9. 작업 순서 (Claude Code가 이 순서로)

1. **스캐폴딩:** 폴더 구조 + `requirements.txt` + `.env.example` + `.gitignore` + FastAPI "hello" 서빙
2. **인증/클라이언트:** `connectors/naver.py`에 4-1 인증 모듈 + 캠페인 목록 호출 1건 성공시키기
   (먼저 `/ncc/campaigns` 1회 호출로 인증 검증 — 여기 통과가 최대 관문)
3. **수집 파이프라인:** `/ncc/*`로 구조, `/stats`로 성과(기간·매체 분해) → 정규화 → SQLite 저장
4. **API 라우트 + 화면:** 탭 UI + 요약카드 + 드릴다운 테이블 + 일별 추세 차트
5. **파생지표:** `metrics.py`로 ctr/cpc/cvr/cpa/roas 계산(0 가드)
6. **규칙 엔진:** `rules.py` 신호 플래그 + 화면 "진단 알림" 표시
7. **LLM 제안:** `knowledge/naver_guide.md` 작성 → `advisor.py` → 제안 카드 패널 활성화

> 각 단계 끝에서 실제로 화면/응답이 동작하는지 확인 후 다음으로 넘어갈 것(수직 슬라이스).

---

## 10. 환경 변수 (`.env.example`)

```env
# 네이버 검색광고
NAVER_API_KEY=
NAVER_SECRET_KEY=
NAVER_CUSTOMER_ID=

# AI 제안 (마지막 작업)
ANTHROPIC_API_KEY=

# 설정
TARGET_ROAS=300
APP_PORT=8000
```

---

## 11. 가드레일 / 주의

- `.env`, `*.db` 는 **반드시 .gitignore** — 키와 광고 데이터가 깃에 올라가면 안 된다.
- 네이버 rate limit 준수: 기간 분할, 재시도 backoff, 불필요한 반복 호출 금지.
- 지표 해석은 "방향성 위주", 예상 결과를 확정 수치로 약속하지 않는다(외부 변수 다수).
- 필드명/엔드포인트 스펙은 공식문서가 항상 우선. 변경 시 `connectors/naver.py` 주석 갱신.
- 이 코드는 외부 노출 없는 localhost 전용. 인증/배포 보안은 1인용 범위로만.
