import uuid

from bottle import request, response
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from desk_runtime.logging_config import get_logger
from desk_runtime.serialization import to_json

log = get_logger("http")


def json_response(data, status=200):
    response.status = status
    response.content_type = "application/json"
    return to_json(data)


def json_error(message, status, **fields):
    return json_response({"error": message, **fields}, status)


def normalized_uuid(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def query_text(name, default=None):
    value = (request.query.get(name) or "").strip()
    return value or default


def query_upper(name, default=None):
    value = query_text(name)
    return value.upper() if value is not None else default


def query_flag(name):
    return query_text(name, "") in ("1", "true")


def install_json_errors(app):
    def render(error):
        response.content_type = "application/json"
        # Bottle wraps an uncaught exception in HTTPError(500) and keeps it in .exception.
        if isinstance(error.exception, PoolTimeoutError):
            log.warning("database_pool_timeout", method=request.method, path=request.path)
            response.status = 503
            response.set_header("Retry-After", "1")
            return to_json({"error": "database busy"})
        return to_json({"error": str(error.body or error.status_line)})

    app.default_error_handler = render
