from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from app.auth import router as auth_router
from app.alerting import alert_evaluation_loop
from app.config import CORS_ORIGINS
from app.db import get_db
from app.users import router as users_router
from app.routers.incidents import router as incidents_router
from app.weather import router as weather_router
from app.weather_barangays import router as weather_barangays_router
from app.routers.imports import router as imports_router
from app.routers.support import router as support_router
from app.ml.routes import router as ml_router
from app.ml.evaluation import router as ml_evaluation_router
from app.request_logging import request_id_context, request_id_for, request_logger


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(alert_evaluation_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="SigaTacloban API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Content-Type", "X-Requested-With"],
)


def error_response(
    code: str,
    message: str,
    status_code: int,
    request: Request | None = None,
) -> JSONResponse:
    request_id = (
        getattr(request.state, "request_id", None)
        if request is not None
        else request_id_context.get()
    )
    headers = {"X-Request-ID": request_id} if request_id else None
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


@app.middleware("http")
async def csrf_header_middleware(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        if request.headers.get("X-Requested-With") != "SigaTacloban":
            return error_response(
                "CSRF_HEADER_REQUIRED",
                "X-Requested-With header is required.",
                status.HTTP_403_FORBIDDEN,
                request,
            )
    return await call_next(request)


@app.middleware("http")
async def html_no_cache_middleware(request: Request, call_next):
    response = await call_next(request)
    if "text/html" in response.headers.get("content-type", "").lower():
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.middleware("http")
async def api_json_error_middleware(request: Request, call_next):
    path = request.url.path
    if path == "/api" or path.startswith("/api/"):
        partial_match = False
        for route in app.router.routes:
            match, _ = route.matches(request.scope)
            if match == Match.PARTIAL:
                partial_match = True
                break
        if partial_match:
            return error_response(
                "METHOD_NOT_ALLOWED",
                "Method not allowed for this API route.",
                status.HTTP_405_METHOD_NOT_ALLOWED,
                request,
            )
        response = await call_next(request)
        if response.status_code in {404, 405, 500}:
            if response.status_code == 404 and path.startswith("/api/ml/predictions/"):
                return response
            status_code = response.status_code
            details = {
                404: ("NOT_FOUND", "API route not found."),
                405: ("METHOD_NOT_ALLOWED", "Method not allowed for this API route."),
                500: ("INTERNAL_ERROR", "An unexpected error occurred."),
            }
            code, message = details[status_code]
            return error_response(code, message, status_code, request)
        return response
    return await call_next(request)


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    request_id = request_id_for(request.headers.get("X-Request-ID"))
    request.state.request_id = request_id
    token = request_id_context.set(request_id)
    started_at = time.perf_counter()
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    try:
        response = await call_next(request)
    except Exception:
        request_logger.exception(
            "request.failed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "duration_ms": round((time.perf_counter() - started_at) * 1000, 3),
            },
        )
        raise
    else:
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        request_logger.info(
            "request.completed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": status_code,
                "duration_ms": round((time.perf_counter() - started_at) * 1000, 3),
            },
        )
        return response
    finally:
        request_id_context.reset(token)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    if isinstance(exc.detail, dict) and "error" in exc.detail:
        payload = exc.detail["error"]
        return error_response(
            str(payload.get("code", "HTTP_ERROR")),
            str(payload.get("message", "Request failed.")),
            exc.status_code,
            request,
        )
    return error_response("HTTP_ERROR", str(exc.detail), exc.status_code, request)


@app.exception_handler(StarletteHTTPException)
async def starlette_http_exception_handler(
    request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    if exc.status_code == status.HTTP_404_NOT_FOUND:
        return error_response("NOT_FOUND", "API route not found.", exc.status_code, request)
    if exc.status_code == status.HTTP_405_METHOD_NOT_ALLOWED:
        return error_response(
            "METHOD_NOT_ALLOWED",
            "Method not allowed for this API route.",
            exc.status_code,
            request,
        )
    return error_response("HTTP_ERROR", str(exc.detail), exc.status_code, request)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    return error_response(
        "VALIDATION_ERROR",
        "The request contains invalid or missing fields.",
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        request,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return error_response(
        "INTERNAL_ERROR",
        "An unexpected error occurred.",
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        request,
    )


@app.get("/health")
def health(db=Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


app.include_router(auth_router)
app.include_router(users_router)
app.include_router(incidents_router)
app.include_router(weather_router)
app.include_router(weather_barangays_router)
app.include_router(imports_router)
app.include_router(support_router)
app.include_router(ml_router)
app.include_router(ml_evaluation_router)

app.include_router(auth_router, prefix="/api")
app.include_router(users_router, prefix="/api")
app.include_router(incidents_router, prefix="/api")
app.include_router(weather_router, prefix="/api")
app.include_router(weather_barangays_router, prefix="/api")
app.include_router(imports_router, prefix="/api")
app.include_router(support_router, prefix="/api")
app.include_router(ml_router, prefix="/api")
app.include_router(ml_evaluation_router, prefix="/api")


@app.api_route(
    "/api",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
def missing_api_root():
    raise HTTPException(
        status_code=404,
        detail={"error": {"code": "NOT_FOUND", "message": "API route not found."}},
    )


@app.api_route(
    "/api/{api_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
def missing_api_path(api_path: str):
    del api_path
    raise HTTPException(
        status_code=404,
        detail={"error": {"code": "NOT_FOUND", "message": "API route not found."}},
    )


static_directory = Path(__file__).resolve().parent.parent / "sigatacloban-web"
if static_directory.is_dir():
    app.mount("/", StaticFiles(directory=str(static_directory), html=True), name="frontend")
