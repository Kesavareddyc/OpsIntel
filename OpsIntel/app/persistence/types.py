"""Storage types shared by the SQLAlchemy schema (not transport parsers)."""
from datetime import datetime, timezone
import json
import math
from sqlalchemy import DateTime, Float, JSON, BigInteger
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator):
    """Store UTC without tzinfo; return aware UTC. Never guess a naive input."""
    impl = DateTime(timezone=False)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("an aware datetime is required")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=timezone.utc)


class FiniteFloat(TypeDecorator):
    impl = Float
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("finite numeric value required")
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("finite numeric value required")
        return value


class ExactInteger(TypeDecorator):
    impl = BigInteger
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if type(value) is not int or not -(2**63) <= value < 2**63:
            raise ValueError("signed 64-bit integer required")
        return value


class JSONObject(TypeDecorator):
    impl = JSON
    cache_ok = True

    def __init__(self, bounded=False):
        self.bounded = bounded
        super().__init__(none_as_null=True)

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("JSON object required")
        def validate(item, depth):
            if self.bounded and depth > 8:
                raise ValueError("JSON nesting exceeds 8")
            if isinstance(item, dict):
                if any(not isinstance(k, str) for k in item):
                    raise ValueError("JSON keys must be strings")
                for x in item.values():
                    validate(x, depth + 1)
            elif isinstance(item, list):
                for x in item:
                    validate(x, depth + 1)
            elif item is not None and not isinstance(item, (str, bool, int, float)):
                raise ValueError("unsupported JSON value")
        validate(value, 0)
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             sort_keys=True, separators=(",", ":")).encode("utf-8")
        if self.bounded and len(encoded) > 8192:
            raise ValueError("JSON exceeds 8 KiB")
        return value
