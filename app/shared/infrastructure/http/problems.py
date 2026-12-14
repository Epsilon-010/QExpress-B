"""RFC 9457 problem details: the only shape of a 4xx/5xx answer."""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)

PROBLEM_MEDIA_TYPE = "application/problem+json"


class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str


class FieldError(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ValidationProblem(Problem):
    errors: list[FieldError]


def _inlined(node: Any, definitions: dict[str, Any]) -> Any:
    """Replace local `$ref`s so the schema can be embedded anywhere in the OpenAPI document."""
    if isinstance(node, dict):
        if "$ref" in node:
            return _inlined(definitions[node["$ref"].rsplit("/", 1)[-1]], definitions)
        return {key: _inlined(value, definitions) for key, value in node.items() if key != "$defs"}
    if isinstance(node, list):
        return [_inlined(item, definitions) for item in node]
    return node


def problem_schema(model: type[BaseModel] | None = None) -> dict[str, Any]:
    schema = (model or Problem).model_json_schema()
    return {PROBLEM_MEDIA_TYPE: {"schema": _inlined(schema, schema.get("$defs", {}))}}


def _documented(model: type[BaseModel], description: str) -> dict[str, Any]:
    return {"description": description, "content": problem_schema(model)}


PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    "4XX": _documented(Problem, "Client error"),
    422: _documented(ValidationProblem, "Invalid input"),
}


def problem(status: int, detail: str) -> HTTPException:
    """Build the exception a router raises to answer with a problem document."""
    return HTTPException(status_code=status, detail=detail)


def _title(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"


def _response(status: int, detail: str, **extra: Any) -> JSONResponse:
    body = Problem(title=_title(status), status=status, detail=detail).model_dump() | extra
    return JSONResponse(body, status_code=status, media_type=PROBLEM_MEDIA_TYPE)


async def _http_exception(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    response = _response(exc.status_code, str(exc.detail))
    response.headers.update(exc.headers or {})
    return response


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [FieldError(loc=list(e["loc"]), msg=e["msg"], type=e["type"]).model_dump() for e in exc.errors()]
    fields = sorted({str(error["loc"][-1]) for error in errors})
    return _response(422, f"Invalid fields: {', '.join(fields)}", errors=errors)


async def _unhandled_error(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error", exc_info=exc)
    return _response(500, "Unexpected error")


def install_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_exception)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unhandled_error)
