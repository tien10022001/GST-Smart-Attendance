from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routers import attendance, auth, hr_setup, leaves, onboarding, reconciliation, zalo_bot
from app.core.config import settings
from app.services.onboarding_service import DomainError
from app.services.scheduler_service import start_scheduler, stop_scheduler

STATIC_DIR = Path(__file__).resolve().parent / "static"
DIST_DIR = STATIC_DIR / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        from app.core.database import SessionLocal, ensure_schema_updates
        from app.services import policy_service

        ensure_schema_updates()
        db = SessionLocal()
        try:
            policy_service.seed_default_policies(db)
            policy_service.ensure_standard_leave_types(db)
            db.commit()
        finally:
            db.close()
    except Exception:
        pass
    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)


@app.exception_handler(DomainError)
async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def web_portal():
    no_cache = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
    if (DIST_DIR / "index.html").exists():
        return FileResponse(DIST_DIR / "index.html", headers=no_cache)
    return FileResponse(STATIC_DIR / "index.html", headers=no_cache)


@app.get("/kiosk", include_in_schema=False)
def kiosk_portal():
    no_cache = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}
    if (STATIC_DIR / "kiosk.html").exists():
        return FileResponse(STATIC_DIR / "kiosk.html", headers=no_cache)
    if (DIST_DIR / "index.html").exists():
        return FileResponse(DIST_DIR / "index.html", headers=no_cache)
    return FileResponse(STATIC_DIR / "kiosk.html", headers=no_cache)


if (DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(auth.router, prefix="/api/v1/auth", tags=["Auth & Phân quyền"])
app.include_router(hr_setup.router, prefix="/api/v1/hr-setup", tags=["Luồng 1: Thiết lập dữ liệu nền"])
app.include_router(onboarding.router, prefix="/api/v1/onboarding", tags=["Luồng 1: Sinh trắc học & Zalo Link"])
app.include_router(attendance.router, prefix="/api/v1/attendance", tags=["Luồng 2: Camera & Log"])
app.include_router(zalo_bot.router, prefix="/api/v1/zalo", tags=["Luồng 3: Zalo Bot & Gemini AI"])
app.include_router(leaves.router, prefix="/api/v1/leaves", tags=["Luồng 4 & 5: Đơn từ & Quỹ phép"])
app.include_router(reconciliation.router, prefix="/api/v1/reconciliation", tags=["Luồng 6: Đối chiếu, Dashboard & Báo cáo"])
