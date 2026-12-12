from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from desk_runtime.lifecycle import add_health_fields
    from blotter_service.api import app
    from blotter_service.pricing_service_client import audit_writer, valuation_stream_consumer

    add_health_fields(lambda: {"audit_writer": audit_writer.stats()})
    return app, {"valuation-stream": valuation_stream_consumer, audit_writer.name: audit_writer.run}


def main():
    with exit_on_invalid_settings():
        from blotter_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
