"""Regressions for the order boundary and in-memory risk calculation."""

from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def service_settings(monkeypatch):
    # Imports validate configuration. These tests never configure a database engine.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://localhost/unused")


@pytest.mark.parametrize("expired_in_queue", [True, False])
def test_expiry_before_or_during_execution(monkeypatch, expired_in_queue):
    from trade_action_service import worker

    order = SimpleNamespace(action_type="OPEN_TRADE", payload={}, received_monotonic=0)
    expired = worker.settings.order_max_age_seconds + 1
    clock = SimpleNamespace(monotonic=lambda: expired if expired_in_queue else 0)
    monkeypatch.setattr(worker, "time", clock)

    def write(session, order):
        assert not expired_in_queue
        clock.monotonic = lambda: expired

    monkeypatch.setitem(worker.trade_handlers.ACTIONS, "OPEN_TRADE", write)
    monkeypatch.setattr(worker.trade_handlers, "rejected", lambda session, intent, reason: reason)
    assert worker._run_order(SimpleNamespace(begin_nested=nullcontext), order) == "order expired"


def test_replayed_close_does_not_duplicate_realized_pnl():
    from pricing_service.state import PricingState

    state = PricingState()
    final = SimpleNamespace(book_id="b", book_name="Rates", currency="USD", realized_pnl=Decimal("3.4"))
    state.retire_trade("t", [final])
    state.retire_trade("t", [])
    assert state.book_pnl_snapshot()["b"]["pnl"] == Decimal("3.4")
    assert state.all_valuations() == []


def test_currency_conversion_and_missing_fixing():
    from pricing_service.state import PricingState

    state = PricingState()
    state.replace_trades({}, {("b", "USD"): Decimal(4), ("b", "EUR"): Decimal(10)}, {"b": "FX"})
    assert state.book_pnl_snapshot()["b"]["book_name"] == "FX"
    assert state.book_pnl_snapshot()["b"]["pnl"] is None
    state.update_spot(dict(provider="ECB", symbol="EURUSD", asset_class="FX", reference=True,
                           provider_timestamp="2026-12-11T00:00:00+00:00", mid="1.082"))
    assert state.book_pnl_snapshot()["b"]["pnl"] == Decimal("14.82")


def test_missing_rate_resets_the_window_instead_of_sampling_partial_pnl():
    from pricing_service.book_risk import BookRiskEngine

    engine = BookRiskEngine()
    for level, amount in enumerate((10, 11, None, 15), start=100):
        book, portfolio = engine.update(level, {"b": {"pnl": amount}})
        if amount is None:
            assert book["status"] == portfolio["status"] == "MISSING_FX"
    assert book["observations"] == portfolio["observations"] == 0
