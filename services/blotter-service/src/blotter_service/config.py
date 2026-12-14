import os
from dataclasses import dataclass

from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings, service_url


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings
    valuation_stream_url: str
    valuation_snapshot_url: str


def load_settings(environ=os.environ):
    env = EnvReader(environ)
    pricing_url = service_url(env, "pricing-service", 8002)
    loaded = Settings(
        runtime=read_runtime_settings(env, "blotter-service", 8006),
        valuation_stream_url=pricing_url + "/valuation-stream",
        valuation_snapshot_url=pricing_url + "/valuations",
    )
    env.finish()
    return loaded


settings = load_settings()
