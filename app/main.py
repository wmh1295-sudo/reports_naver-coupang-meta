"""FastAPI 엔트리. 라우트 등록 + 정적 페이지(웹 대시보드) 서빙."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import config

WEB_DIR = Path(__file__).parent / "web"

app = FastAPI(title="검색광고 분석 대시보드", version="0.1.0")


@app.get("/health")
def health() -> JSONResponse:
    return JSONResponse({"ok": True, "version": app.version})


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


# 정적 자산(js/css). 비어 있어도 마운트는 동작.
(WEB_DIR / "static").mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")


from app.api.routes_naver import router as naver_router
from app.db import init_db

init_db()
app.include_router(naver_router, prefix="/api/naver", tags=["naver"])


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=config.APP_PORT, reload=True)
