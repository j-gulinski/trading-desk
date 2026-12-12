"""Latest live valuation per trade, fed by the pricing valuation stream."""

import threading

from desk_domain.valuation_records import ValuationRecord

_lock = threading.Lock()
_latest = {}


def replace_all(rows):
    records = (ValuationRecord.from_json(row) for row in rows)
    live = {record.trade_id: record for record in records if record.trade_id and not record.is_final}
    with _lock:
        _latest.clear()
        _latest.update(live)


def record(data):
    valuation = ValuationRecord.from_json(data)
    trade_id = valuation.trade_id
    if not trade_id:
        return
    with _lock:
        if valuation.is_final:
            _latest.pop(trade_id, None)
            return
        current = _latest.get(trade_id)
        current_at = current.valued_at() if current is not None else None
        incoming_at = valuation.valued_at()
        if current_at is not None and incoming_at is not None and incoming_at < current_at:
            return
        _latest[trade_id] = valuation


def get(trade_id):
    with _lock:
        return _latest.get(trade_id)


def count():
    with _lock:
        return len(_latest)
