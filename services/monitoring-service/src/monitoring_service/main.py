from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from desk_runtime.lifecycle import add_health_fields
    from monitoring_service.api import app
    from monitoring_service.log_collector import collect_loop
    from monitoring_service.monitor import audit_writer, watchers

    add_health_fields(lambda: {"audit_writer": audit_writer.stats()})
    return app, {**watchers(), "log-collector": collect_loop, audit_writer.name: audit_writer.run}


def main():
    with exit_on_invalid_settings():
        from monitoring_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
