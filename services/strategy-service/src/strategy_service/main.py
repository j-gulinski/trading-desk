from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from strategy_service.api import app
    from strategy_service.state import loader, runner

    return app, {"strategy-runner": runner.run, "history-loader": loader.run}


def main():
    with exit_on_invalid_settings():
        from strategy_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
