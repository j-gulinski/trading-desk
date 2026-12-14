import uuid
from dataclasses import dataclass, field
from datetime import datetime

from desk_runtime.db import session_scope
from desk_domain.models import AuditLog
from desk_runtime.functions import utcnow
from desk_runtime.logging_config import get_logger

log = get_logger("audit")


@dataclass(frozen=True)
class AuditEvent:
    """One audit entry, identified and timed when its event happens; written later by
    write_audits."""

    service_name: str
    event_type: str
    message: str
    created_at: datetime
    entity_type: str | None = None
    entity_id: str | None = None
    correlation_id: str | None = None
    severity: str = "INFO"
    payload: dict | None = None
    audit_id: uuid.UUID = field(default_factory=uuid.uuid4)


def _row(event):
    return AuditLog(
        audit_id=event.audit_id,
        service_name=event.service_name,
        event_type=event.event_type,
        entity_type=event.entity_type,
        entity_id=str(event.entity_id) if event.entity_id is not None else None,
        correlation_id=event.correlation_id,
        severity=event.severity,
        message=event.message,
        payload=event.payload,
        created_at=event.created_at,
    )


def write_audits(events):
    """Writes AuditEvents in one transaction; raises when the database fails."""
    with session_scope() as session:
        session.add_all(_row(event) for event in events)


def write_audit(service_name, event_type, message, *, entity_type=None, entity_id=None,
                correlation_id=None, severity="INFO", payload=None, session=None):
    row = _row(AuditEvent(
        service_name, event_type, message, utcnow(), entity_type=entity_type,
        entity_id=entity_id, correlation_id=correlation_id, severity=severity, payload=payload,
    ))
    if session is not None:
        session.add(row)
    else:
        try:
            with session_scope() as own:
                own.add(row)
        except Exception as exc:
            log.error("audit_write_failed", event_type=event_type,
                      service=service_name, error=type(exc).__name__)
