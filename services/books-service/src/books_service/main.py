from desk_runtime.service_runtime import exit_on_invalid_settings, run_service


def build():
    from books_service.api import app

    return app, {}


def main():
    with exit_on_invalid_settings():
        from books_service.config import settings
    run_service(settings.runtime, build)


if __name__ == "__main__":
    main()
