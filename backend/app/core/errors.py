"""Unified API error exception, OpenAPI error declarations, and FastAPI handlers."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.schemas.common import ErrorCode, ErrorDetail, ErrorResponse

logger = logging.getLogger("afterhours.errors")


class AppError(Exception):
    def __init__(
        self,
        status_code: int,
        code: ErrorCode,
        message: str,
        *,
        details: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers or {}


_STATUS_DESCRIPTIONS: dict[int, str] = {
    400: "Validation or client request error",
    401: "Unauthenticated or invalid credentials",
    403: "Forbidden, account restricted, email unverified, MFA required, or action not allowed",
    404: "Resource not found",
    409: "Conflict with current resource state",
    429: "Rate limit exceeded (includes Retry-After header)",
    500: "Internal server error",
}


def error_responses(*status_codes: int, descriptions: dict[int, str] | None = None) -> dict[int, dict[str, Any]]:
    """Build OpenAPI `responses` metadata mapping error HTTP codes to ErrorResponse."""
    custom = descriptions or {}
    out: dict[int, dict[str, Any]] = {}
    for code in status_codes:
        out[code] = {
            "model": ErrorResponse,
            "description": custom.get(code, _STATUS_DESCRIPTIONS.get(code, "Error response")),
        }
    return out


def _get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unknown")


def _build_error_json(
    request: Request,
    status_code: int,
    code: ErrorCode,
    message: str,
    *,
    details: Any | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    req_id = _get_request_id(request)
    payload = ErrorResponse(
        error=ErrorDetail(
            code=code,
            message=message,
            details=details,
            request_id=req_id,
        )
    ).model_dump(mode="json", exclude_none=True)
    resp_headers = {"X-Request-Id": req_id}
    if headers:
        resp_headers.update(headers)
    return JSONResponse(status_code=status_code, content=payload, headers=resp_headers)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _build_error_json(
            request,
            exc.status_code,
            exc.code,
            exc.message,
            details=exc.details,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Never echo raw `input` values (may contain passwords or user post/letter content).
        sanitized = [
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        return _build_error_json(
            request,
            400,
            ErrorCode.VALIDATION_ERROR,
            "Request validation failed.",
            details=sanitized,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        status_map = {
            400: ErrorCode.VALIDATION_ERROR,
            401: ErrorCode.UNAUTHENTICATED,
            403: ErrorCode.FORBIDDEN,
            404: ErrorCode.NOT_FOUND,
            409: ErrorCode.ACTION_NOT_ALLOWED,
            429: ErrorCode.RATE_LIMITED,
        }
        code = status_map.get(exc.status_code, ErrorCode.INTERNAL_ERROR if exc.status_code >= 500 else ErrorCode.VALIDATION_ERROR)
        message = exc.detail if isinstance(exc.detail, str) else "Request error."
        return _build_error_json(request, exc.status_code, code, message, headers=dict(exc.headers or {}))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # Log only request_id and exception class name — never request body or user content.
        logger.error("Unhandled exception [%s]: %s", _get_request_id(request), type(exc).__name__)
        return _build_error_json(
            request,
            500,
            ErrorCode.INTERNAL_ERROR,
            "An internal error occurred.",
        )

