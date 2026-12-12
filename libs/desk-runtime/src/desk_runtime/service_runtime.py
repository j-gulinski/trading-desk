from contextlib import contextmanager

from gunicorn.app.base import BaseApplication
from gunicorn.workers.gthread import ThreadWorker

from desk_runtime import lifecycle
from desk_runtime.config import SettingsError
from desk_runtime.db import configure_database, database_ready
from desk_runtime.http import install_json_errors, json_response
from desk_runtime.logging_config import configure_logging, get_logger
from desk_runtime.metrics import install_request_tracking


class DeskWorker(ThreadWorker):
    """Let Gunicorn own the shutdown deadline. Signal our producers and SSE readers early."""

    def handle_exit(self, sig, frame):
        lifecycle.request_stop()
        super().handle_exit(sig, frame)

    def run(self):
        try:
            super().run()
        finally:
            # A parent exit can also end the worker without SIGTERM.
            lifecycle.request_stop()


def install_health(app, service_name):
    def ready():
        is_ready, failed, fields = lifecycle.readiness()
        body = {"service": service_name, "status": "UP" if is_ready else "DOWN", **fields}
        if not is_ready:
            body["failed"] = failed
        return json_response(body, 200 if is_ready else 503)

    app.route("/health/live")(lambda: json_response({"service": service_name, "status": "UP"}))
    app.route("/health/ready")(ready)
    # Monitoring and the frontend read /health.
    app.route("/health")(ready)


class ServiceApplication(BaseApplication):
    def __init__(self, settings, build):
        self.settings = settings
        self.build = build
        super().__init__()

    def load_config(self):
        self.cfg.set("bind", f"0.0.0.0:{self.settings.port}")
        self.cfg.set("control_socket_disable", True)
        self.cfg.set("workers", 1)
        self.cfg.set("worker_class", DeskWorker)
        self.cfg.set("threads", self.settings.server_threads)
        self.cfg.set("graceful_timeout", self.settings.server_graceful_timeout)

    def load(self):
        service_name = self.settings.service_name
        configure_logging(self.settings)
        get_logger(service_name).info("starting")
        configure_database(self.settings)
        lifecycle.add_readiness_check("database", database_ready)
        app, background = self.build()
        install_health(app, service_name)
        install_json_errors(app)
        tracked = install_request_tracking(app, service_name)
        lifecycle.start_stop_thread()
        for name, target in background.items():
            lifecycle.start_thread(name, target)
        return tracked


@contextmanager
def exit_on_invalid_settings():
    """Stops the process with the readable SettingsError message before gunicorn starts."""
    try:
        yield
    except SettingsError as exc:
        raise SystemExit(str(exc)) from None


def run_service(settings, build):
    ServiceApplication(settings, build).run()
