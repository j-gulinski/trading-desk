"""Register strategy types and construct independent instances."""

from inspect import signature

from strategy_service.strategies.base import Strategy


_STRATEGIES: dict[str, type[Strategy]] = {}


def register(name: str):
    def register_type(cls: type[Strategy]):
        if name in _STRATEGIES:
            raise ValueError(f"duplicate strategy type: {name}")
        _STRATEGIES[name] = cls
        return cls

    return register_type


def catalog() -> list[dict]:
    """Describe the constructor parameters without creating a running strategy."""
    types = {int: "integer", float: "number"}
    return [
        {
            "type": name,
            "params": {
                key: {"type": types[param.annotation], "default": param.default}
                for key, param in signature(cls).parameters.items()
            },
        }
        for name, cls in _STRATEGIES.items()
    ]


def create_strategy(strategy_type: str, params: dict | None = None) -> Strategy:
    """Create fresh indicator and signal state for one strategy ID."""
    if strategy_type not in _STRATEGIES:
        raise ValueError(f"unknown strategy type: {strategy_type}")
    cls = _STRATEGIES[strategy_type]
    if params is None:
        return cls()
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    try:
        return cls(**params)
    except TypeError as error:
        raise ValueError(f"invalid parameters for {strategy_type}: {error}") from error
