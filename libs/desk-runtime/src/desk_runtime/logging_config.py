import logging
import logging.handlers
from pathlib import Path

import structlog


def _file_handler(settings):
    if not settings.log_dir or not settings.service_name:
        return None, None
    try:
        directory = Path(settings.log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            directory / f"{settings.service_name}.log",
            maxBytes=settings.log_file_max_bytes,
            backupCount=settings.log_file_backup_count,
        )
        return handler, None
    except OSError as exc:
        return None, str(exc)


def configure_logging(settings):
    level = logging.getLevelNamesMapping()[settings.log_level]

    handlers = [logging.StreamHandler()]
    file_handler, file_error = _file_handler(settings)
    if file_handler is not None:
        handlers.append(file_handler)
    logging.basicConfig(format="%(message)s", level=level, handlers=handlers, force=True)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    if file_error is not None:
        get_logger(settings.service_name).warning(
            "log_file_sink_unavailable", log_dir=settings.log_dir, error=file_error
        )


def get_logger(name=None):
    return structlog.get_logger(name)
