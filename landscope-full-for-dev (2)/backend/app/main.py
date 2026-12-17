from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from .config import settings
from .db import apply_migrations, close_pool
from .routers import (
    analogs,
    auth,
    billing,
    catalog,
    corrections,
    devices,
    exports,
    geo,
    admin,
    health,
    listings,
    media,
    meta,
    reports,
)
from .routers.auth import require_data_access
from .services.auth import CooldownError, ServiceHttpError


@asynccontextmanager
async def lifespan(_app: FastAPI):
    apply_migrations()
    try:
        yield
    finally:
        close_pool()


app = FastAPI(title=settings.app_name, version="0.5.0", lifespan=lifespan)


@app.exception_handler(ServiceHttpError)
async def service_http_error_handler(_request: Request, exc: ServiceHttpError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(CooldownError)
async def cooldown_error_handler(_request: Request, exc: CooldownError):
    return JSONResponse(
        status_code=429,
        content={"detail": exc.detail, "retryAfterSeconds": exc.retry_after_seconds},
    )


@app.middleware("http")
async def api_no_store(request: Request, call_next):
    """Match the reference server: API responses must not be cached."""
    response = await call_next(request)
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


data_guard = [Depends(require_data_access)]

app.include_router(health.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(admin.ui_router)
app.include_router(auth.router, prefix="/api")
app.include_router(devices.router, prefix="/api")
app.include_router(billing.router, prefix="/api")
app.include_router(exports.router, prefix="/api")
app.include_router(reports.router, prefix="/api", dependencies=data_guard)
app.include_router(analogs.router, prefix="/api", dependencies=data_guard)
app.include_router(corrections.router, prefix="/api")
app.include_router(catalog.router, prefix="/api", dependencies=data_guard)
app.include_router(geo.router, prefix="/api", dependencies=data_guard)
app.include_router(meta.router, prefix="/api", dependencies=data_guard)
app.include_router(listings.router, prefix="/api", dependencies=data_guard)
app.include_router(media.router, prefix="/api")
app.include_router(media.files_router)


@app.get("/", include_in_schema=False)
def root() -> dict[str, str]:
    return {"service": settings.app_name, "docs": "/docs"}