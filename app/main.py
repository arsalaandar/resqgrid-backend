import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api.routes.admin import router as admin_router
from app.api.routes.advisories import router as advisories_router
from app.api.routes.auth import router as auth_router
from app.api.routes.health import router as health_router
from app.api.routes.incident_photos import (
    router as incident_photos_router,
)
from app.api.routes.incident_updates import router as incident_updates_router
from app.api.routes.incident_voice import router as incident_voice_router
from app.api.routes.incidents import router as incidents_router
from app.api.routes.me import router as me_router
from app.api.routes.metrics import router as metrics_router
from app.api.routes.official_alerts import router as official_alerts_router
from app.api.routes.road_advisory import router as road_advisory_router
from app.api.routes.staff_auth import router as staff_auth_router
from app.api.routes.token import router as token_router
from app.core.concurrency import ConcurrencyLimitMiddleware
from app.core.config import settings
from app.core.logging_config import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.rate_limit import limiter
from app.db.database import engine
from app.db.instrumentation import instrument_engine

configure_logging()

logger = logging.getLogger(__name__)

app = FastAPI(
    title="ResQGrid API",
    description="Emergency Incident Reporting and Response Platform",
    version="1.0.0",
)

# Added before RequestContextMiddleware, which therefore wraps it: a request
# rejected by the limit still gets a request ID, a log line and metrics.
if settings.MAX_CONCURRENT_REQUESTS > 0:
    app.add_middleware(
        ConcurrencyLimitMiddleware,
        max_concurrent=settings.MAX_CONCURRENT_REQUESTS,
        queue_timeout=settings.REQUEST_QUEUE_TIMEOUT_SECONDS,
        exempt_paths={"/health/live", "/health/ready", "/metrics"},
    )
app.add_middleware(RequestContextMiddleware)
# Register SlowAPI with the FastAPI application.
app.state.limiter = limiter
app.add_exception_handler(
    RateLimitExceeded,
    _rate_limit_exceeded_handler,
)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    """Log unexpected errors once, with the request ID, and hide the details."""
    request_id = getattr(request.state, "request_id", None)
    logger.error(
        "Unhandled exception",
        exc_info=exc,
        extra={"request_id": request_id},
    )

    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error."},
        headers={"X-Request-ID": request_id} if request_id else None,
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request,
    exc: RequestValidationError,
):
    """Return 422 details without echoing the submitted values.

    FastAPI's default response includes each error's ``input``. That would
    send passwords and OTPs back to the client (and into proxy logs), and a
    NaN inside the input cannot be serialised, which turned a validation
    error into a 500.
    """
    errors = [
        {
            "loc": list(error.get("loc", ())),
            "msg": error.get("msg", "Invalid value."),
            "type": error.get("type", "value_error"),
        }
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.get("/")
def root():
    return {"message": "ResQGrid API is running"}


app.include_router(auth_router)
app.include_router(me_router)
app.include_router(admin_router)
app.include_router(incidents_router)
app.include_router(incident_photos_router)
app.include_router(incident_voice_router)
app.include_router(incident_updates_router)
app.include_router(staff_auth_router)
app.include_router(token_router)
app.include_router(health_router)
app.include_router(official_alerts_router)
app.include_router(advisories_router)
app.include_router(road_advisory_router)

if settings.METRICS_ENABLED:
    app.include_router(metrics_router)
    instrument_engine(engine, settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW)


def _fix_binary(node):
    """Swagger UI only shows a file picker for format: binary."""
    if isinstance(node, dict):
        if node.get("contentMediaType") == "application/octet-stream":
            node.pop("contentMediaType")
            node["format"] = "binary"

        for value in node.values():
            _fix_binary(value)

    elif isinstance(node, list):
        for item in node:
            _fix_binary(item)


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    _fix_binary(schema)
    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi
