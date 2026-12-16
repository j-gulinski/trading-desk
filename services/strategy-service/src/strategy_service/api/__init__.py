import bottle

from desk_runtime.streams import EventHub

from strategy_service.api import signals, strategies
from strategy_service.engine.runner import Runner


def create_app(runner: Runner, hub: EventHub) -> bottle.Bottle:
    app = bottle.Bottle()
    strategies.install(app, runner)
    signals.install(app, runner, hub)
    return app
