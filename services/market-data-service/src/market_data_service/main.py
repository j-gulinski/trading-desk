from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from desk_runtime.lifecycle import add_health_fields
    from market_data_service.api import app
    from market_data_service.curve_store import prune_retired_curve_sets
    from market_data_service.feeds import poll_loops, seed_ledgers
    from market_data_service.provider_runtime import audit_writer, ledger_writer
    from market_data_service.quote_board import (
        reload, reload_loop, retention_loop, seed_clocks, writer,
    )

    prune_retired_curve_sets()
    seed_clocks()
    seed_ledgers()
    reload()
    add_health_fields(lambda: {"quote_writer": writer.stats()})
    return app, {
        **poll_loops(),
        "served-set": reload_loop,
        "quote-retention": retention_loop,
        **{background.name: background.run for background in (writer, ledger_writer, audit_writer)},
    }


def main():
    with exit_on_invalid_settings():
        from market_data_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
