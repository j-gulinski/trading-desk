from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from desk_runtime.lifecycle import add_health_fields, add_readiness_check
    from desk_runtime.metrics import add_section
    from strategy_service.api import create_app
    from strategy_service.api.metrics import signal_metrics
    from strategy_service.config import settings
    from strategy_service.state import build_service

    service = build_service(settings)
    add_readiness_check("market_data_stream", service.stream.ready.is_set)
    add_health_fields(service.stream.health)
    add_health_fields(lambda: {"strategy_writer": service.writer.stats()})
    add_health_fields(lambda: {"strategy_orders": service.orders.stats()})
    add_section("signals", lambda: signal_metrics(
        service.runner, service.stream, service.writer, service.orders,
    ))
    return create_app(service.runner, service.hub), {
        "strategy-runner": service.runner.run,
        "history-loader": service.loader.run,
        "market-data-stream": service.stream.run,
        "order-worker": service.orders.run,
        service.writer.name: service.writer.run,
    }


def main():
    with exit_on_invalid_settings():
        from strategy_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
