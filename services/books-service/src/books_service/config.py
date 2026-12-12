import os
from dataclasses import dataclass

from desk_runtime.config import EnvReader, RuntimeSettings, read_runtime_settings


@dataclass(frozen=True)
class Settings:
    runtime: RuntimeSettings


def load_settings(environ=os.environ):
    env = EnvReader(environ)
    loaded = Settings(runtime=read_runtime_settings(env, "books-service", 8004))
    env.finish()
    return loaded


settings = load_settings()
