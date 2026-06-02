"""DB 엔진/세션. SQLite + SQLModel."""
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine

import config

# echo=False — 운영 중 SQL 로그 끔. 디버깅 필요 시 True.
engine = create_engine(f"sqlite:///{config.DB_PATH}", echo=False)


def init_db() -> None:
    """모든 테이블 생성(존재하면 무시). 앱 시작 시 한 번 호출."""
    import app.models  # noqa: F401  (SQLModel.metadata 등록)
    SQLModel.metadata.create_all(engine)
    _add_columns_if_missing()


def _add_columns_if_missing() -> None:
    """기존 DB에 신규 컬럼 추가. SQLite ALTER TABLE은 안전(존재하면 OperationalError → 무시)."""
    migrations = [
        ("account", "margin_rate", "REAL"),
    ]
    with engine.begin() as conn:
        for table, col, type_ in migrations:
            try:
                conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {col} {type_}'))
            except Exception:
                pass  # 이미 있음


@contextmanager
def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
