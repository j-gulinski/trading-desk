import json
import uuid
import datetime
from dataclasses import fields, is_dataclass
from decimal import Decimal
from enum import Enum


def to_json(obj) -> str:
    def convert(o):
        if isinstance(o, Decimal):
            return format(o, "f")
        if isinstance(o, (datetime.datetime, datetime.date)):
            return o.isoformat()
        if isinstance(o, uuid.UUID):
            return str(o)
        if isinstance(o, Enum):
            return o.value
        if is_dataclass(o) and not isinstance(o, type):
            # Not dataclasses.asdict, which deep-copies nested values; json encodes them in turn.
            return {field.name: getattr(o, field.name) for field in fields(o)}
        raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")

    return json.dumps(obj, default=convert)
