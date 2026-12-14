from desk_domain.curves import (
    curve_descriptor,
    curve_stale_after_days,
    curve_stale_at,
    pricing_arrays,
)
from desk_runtime.functions import utcnow
from desk_domain.models import MarketDataCurve, MarketDataCurvePoint


def latest_revisions(session):
    """The newest stored revision of each curve name, ordered by curve name."""
    return (
        session.query(
            MarketDataCurve.curve_id,
            MarketDataCurve.provider,
            MarketDataCurve.curve_name,
            MarketDataCurve.curve_basis,
            MarketDataCurve.currency,
            MarketDataCurve.index_tenor,
            MarketDataCurve.as_of_date,
            MarketDataCurve.received_at,
        )
        .distinct(MarketDataCurve.curve_name)
        .order_by(
            MarketDataCurve.curve_name,
            MarketDataCurve.as_of_date.desc(),
            MarketDataCurve.received_at.desc(),
        )
        .all()
    )


def _latest_rows(session):
    now = utcnow()
    latest = {}
    for (
        curve_id, provider, name, curve_basis, currency, index_tenor, as_of, received_at
    ) in latest_revisions(session):
        age_days = max(0, (now.date() - as_of).days)
        stale_at = curve_stale_at(name, as_of)
        latest[name] = {
            "curve_id": curve_id,
            "provider": provider,
            "curve_name": name,
            "curve_basis": curve_basis,
            **curve_descriptor(name),
            "currency": currency,
            "index_tenor": index_tenor,
            "as_of_date": str(as_of),
            "received_at": received_at.isoformat(),
            "age_days": age_days,
            "stale_after_days": curve_stale_after_days(name),
            "stale": stale_at is not None and now >= stale_at,
        }
    return latest


def latest_curve_sets(session):
    """Metadata of the newest stored set per curve name, JSON-safe."""
    latest = _latest_rows(session)
    return [
        {key: value for key, value in entry.items() if key != "curve_id"}
        for entry in sorted(latest.values(), key=lambda entry: entry["curve_name"])
    ]


def load_curve(curve_name, session):
    """The newest stored set with pricing arrays, or None."""
    entry = _latest_rows(session).get(curve_name)
    if entry is None:
        return None
    points = (
        session.query(MarketDataCurvePoint.tenor_years, MarketDataCurvePoint.rate)
        .filter_by(curve_id=entry["curve_id"])
        .order_by(MarketDataCurvePoint.tenor_years)
        .all()
    )
    return {
        **{key: value for key, value in entry.items() if key != "curve_id"},
        **pricing_arrays(points),
    }
