from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import sessionmaker

from desk_runtime.serialization import to_json

# Server shutting down (admin_shutdown, crash_shutdown, cannot_connect_now).
SERVER_UNAVAILABLE_SQLSTATES = ("57P01", "57P02", "57P03")

_session_factory = None
_probe_engine = None


def configure_database(settings):
    global _session_factory, _probe_engine
    engine = create_engine(
        settings.database_url, pool_pre_ping=True, json_serializer=to_json,
        pool_size=settings.database_pool_size, max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout,
    )
    _session_factory = sessionmaker(bind=engine)
    # A busy request pool should not prevent the health check from reaching PostgreSQL.
    _probe_engine = create_engine(
        settings.database_url, pool_size=1, max_overflow=0, pool_timeout=0.5,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=1500"},
    )


def session_scope():
    if _session_factory is None:
        raise RuntimeError("database is not configured; call configure_database() at startup")
    return _session_factory.begin()


@contextmanager
def snapshot_session():
    """Give related reads a single PostgreSQL snapshot, even across a concurrent commit."""
    with session_scope() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        yield session


def sqlstate(exc):
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


def is_database_unavailable(exc):
    """True when exc means the database cannot be reached right now, so the same work can
    succeed once it is back: the pool wait ran out, the connection was lost or refused, or
    the server is shutting down. Deadlocks, serialization failures, cancelled statements and
    lock timeouts also arrive as OperationalError, but carry a SQLSTATE outside these."""
    if isinstance(exc, PoolTimeoutError):
        return True
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    code = sqlstate(exc)
    if code is not None:
        return code.startswith("08") or code in SERVER_UNAVAILABLE_SQLSTATES
    return isinstance(exc, OperationalError)


def database_ready():
    if _probe_engine is None:
        return False
    try:
        with _probe_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except (DBAPIError, PoolTimeoutError):
        return False
