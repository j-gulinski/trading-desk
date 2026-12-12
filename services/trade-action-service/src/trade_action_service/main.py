from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from trade_action_service.api import app
    from trade_action_service.trade_stream import relay
    from trade_action_service.worker import run as order_worker

    return app, {"trade-event-relay": relay, "order-worker": order_worker}


def main():
    with exit_on_invalid_settings():
        from trade_action_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
