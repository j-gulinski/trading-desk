"""Import the supported strategies explicitly so their decorators populate the catalog."""

from strategy_service.strategies.base import SignalState, Strategy
from strategy_service.strategies.registry import catalog, create_strategy, register
from strategy_service.strategies.sma_crossover import SmaCrossover
from strategy_service.strategies.ema_crossover import EmaCrossover
from strategy_service.strategies.donchian_breakout import DonchianBreakout
from strategy_service.strategies.bollinger_reversion import BollingerReversion
from strategy_service.strategies.rsi_reversion import RsiReversion

__all__ = [
    "SignalState",
    "Strategy",
    "catalog",
    "create_strategy",
    "register",
    "SmaCrossover",
    "EmaCrossover",
    "DonchianBreakout",
    "BollingerReversion",
    "RsiReversion",
]
