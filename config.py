"""앱 전역 설정 / 규칙 임계치. .env에서 키를 읽어 들이고, 임계치는 여기서 조정."""
import os
from dotenv import load_dotenv

load_dotenv()


# --- 외부 자격증명 ---
NAVER_API_KEY = os.getenv("NAVER_API_KEY", "")
NAVER_SECRET_KEY = os.getenv("NAVER_SECRET_KEY", "")
NAVER_CUSTOMER_ID = os.getenv("NAVER_CUSTOMER_ID", "")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
CHAT_PROVIDER = os.getenv("CHAT_PROVIDER", "anthropic").lower()    # 'anthropic' | 'openai'
CHAT_MODEL = os.getenv("CHAT_MODEL", "") or None
ANTHROPIC_DEFAULT_MODEL = "claude-sonnet-4-6"
OPENAI_DEFAULT_MODEL = "gpt-4o-mini"

# --- 앱 ---
APP_PORT = int(os.getenv("APP_PORT", "8000"))
DB_PATH = os.getenv("DB_PATH", "naver_ads.db")

# --- 규칙 엔진 임계치 (services/rules.py에서 참조) ---
TARGET_ROAS = float(os.getenv("TARGET_ROAS", "300"))   # %
LEAK_MIN_CLICKS = 30                                    # 비용누수: 최소 클릭
LEAK_TOP_COST_PCT = 0.20                                # 그룹 내 비용 상위 비율
DEVICE_UNDERPERF_RATIO = 0.5                            # 매체별 ROAS < 전체평균 × 이 비율
HIGH_CPC_TOP_PCT = 0.20                                 # 고CPC: 상위 비율
LOW_CVR_BOTTOM_PCT = 0.20                               # 저전환: 하위 비율
