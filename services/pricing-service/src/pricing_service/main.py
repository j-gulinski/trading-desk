from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from desk_runtime.lifecycle import add_health_fields
    from pricing_service.api import app
    from pricing_service.market_data_client import market_data_stream_consumer
    from pricing_service.state import state
    from pricing_service.trade_stream_client import trade_stream_consumer
    from pricing_service.valuation_engine import (
        audit_writer, valuation_writer, writer_health,
    )

    add_health_fields(state.health_snapshot)
    add_health_fields(writer_health)
    return app, {
        "market-data-stream": market_data_stream_consumer,
        "trade-stream": trade_stream_consumer,
        valuation_writer.name: valuation_writer.run,
        audit_writer.name: audit_writer.run,
    }


def main():
    with exit_on_invalid_settings():
        from pricing_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
