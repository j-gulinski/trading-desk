"""Stored daily request counts per provider: read once at startup, then written as absolute
totals by the ledger writer."""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from desk_domain.models import ProviderRequestLedger
from desk_runtime.db import session_scope


@dataclass(frozen=True)
class DailyUsage:
    """A provider's requests and credits on one UTC day, counted from 00:00."""

    provider: str
    usage_date: date
    requests: int
    credits: int
    updated_at: datetime


def stored_usage(usage_date):
    """(requests, credits) of usage_date by provider."""
    with session_scope() as session:
        rows = session.query(
            ProviderRequestLedger.provider,
            ProviderRequestLedger.requests,
            ProviderRequestLedger.credits,
        ).filter_by(usage_date=usage_date)
        return {provider: (requests, credits) for provider, requests, credits in rows}


def upsert(items):
    """The statement storing DailyUsage totals; a stored count is never lowered, so writing
    the same or an older total again changes nothing."""
    statement = insert(ProviderRequestLedger).values([
        {"provider": item.provider, "usage_date": item.usage_date, "requests": item.requests,
         "credits": item.credits, "updated_at": item.updated_at}
        for item in items
    ])
    table, new = ProviderRequestLedger.__table__.c, statement.excluded
    return statement.on_conflict_do_update(
        index_elements=[table.provider, table.usage_date],
        set_={
            "requests": func.greatest(table.requests, new.requests),
            "credits": func.greatest(table.credits, new.credits),
            "updated_at": func.greatest(table.updated_at, new.updated_at),
        },
    )


def write_usage(items):
    """Writes DailyUsage items, at most one per provider and day, in one transaction."""
    with session_scope() as session:
        session.execute(upsert(items))
