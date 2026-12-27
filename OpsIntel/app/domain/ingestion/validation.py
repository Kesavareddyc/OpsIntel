"""Canonical input primitives shared by registry commands and telemetry adapters.

There is no HTTP server in G2.3. Callers must feed original bytes, not a
JavaScript/Pydantic-reserialized payload. Errors are fail-fast, bounded and
never echo untrusted input. The later transport layer maps these stable codes.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import math
import re
import unicodedata

MAX_PAYLOAD_BYTES = 1024 * 1024
MAX_BODY_BYTES = 2 * MAX_PAYLOAD_BYTES
MAX_RECORDS = 5000
MAX_I64 = 2**63 - 1
MAX_CONTEXT_BYTES = 8192
MAX_CONTEXT_DEPTH = 8
# Envelope/record/data add at most five containers to bounded metadata.
MAX_JSON_CONTAINER_DEPTH = 16
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z", re.ASCII)
UNSIGNED = re.compile(r"(?:0|[1-9][0-9]{0,18})\Z", re.ASCII)
DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z", re.ASCII)
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])\Z", re.ASCII
)


class ContractError(ValueError):
    def __init__(self, code: str, field: str, message: str):
        self.code = code
        self.field = field
        self.message = message
        super().__init__(f"{code}: {field}: {message}")

    @property
    def details(self):
        return [{"field": self.field, "code": self.code, "message": self.message}]


def fail(field, message, code="invalid_input"):
    raise ContractError(code, field, message)


def path(parent, child):
    # Only allowlisted field names and integer indices are passed here.
    return f"{parent}.{child}" if parent else child


def fields(value, required, optional=(), *, field="body"):
    if type(value) is not dict:
        fail(field, "Expected an object.")
    if not set(required).issubset(value):
        # Only report the fixed contract names, never unknown raw input.
        missing = sorted(set(required) - value.keys())[0]
        fail(path(field, missing), "Required field is missing.")
    if value.keys() - (set(required) | set(optional)):
        fail(field, "Object contains unsupported fields.")
    return value


def valid_unicode(value, field):
    if type(value) is not str:
        fail(field, "Expected text.")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError:
        fail(field, "Invalid Unicode text.")
    return value


def has_control(value):
    return any(unicodedata.category(c) == "Cc" for c in value)


def slug(value, field):
    value = valid_unicode(value, field)
    # Casefold only ASCII; do not turn Unicode lookalikes or controls into keys.
    if not value.isascii() or has_control(value):
        fail(field, "Expected an ASCII slug without control characters.")
    value = value.strip().lower()
    if not SLUG.fullmatch(value):
        fail(field, "Expected 1–64 ASCII slug characters.")
    return value


def opaque_key(value, field):
    value = valid_unicode(value, field)
    if not 1 <= len(value) <= 128 or value.strip() != value or has_control(value):
        fail(field, "Expected 1–128 exact characters without surrounding whitespace or controls.")
    return value


def text_value(value, field, limit, *, optional=False, preserve=False):
    if value is None and optional:
        return None
    value = valid_unicode(value, field)
    if any(unicodedata.category(c) == "Cc" and c not in "\r\n\t" for c in value):
        fail(field, "Unsupported control character in text.")
    stripped = value.strip()
    if not stripped:
        if optional:
            return None
        fail(field, "Nonblank text required.")
    normalized = value if preserve else stripped
    if len(normalized) > limit:
        fail(field, f"Text exceeds {limit} characters.")
    return normalized


def choice(value, allowed, field):
    if type(value) is not str or value not in allowed:
        fail(field, "Unsupported value.")
    return value


def decimal_id(value, field, *, allow_zero=False):
    """JSON/URL identity and revision values are canonical decimal strings."""
    if type(value) is not str or not UNSIGNED.fullmatch(value):
        fail(field, "Expected a canonical decimal string.")
    result = int(value)
    if result > MAX_I64 or result < (0 if allow_zero else 1):
        fail(field, "Integer outside the permitted signed-64-bit range.")
    return result


def internal_id(value, field):
    if type(value) is not int or not 1 <= value <= MAX_I64:
        fail(field, "Positive signed-64-bit identity required.")
    return value


def count(value, field):
    if type(value) is str:
        return decimal_id(value, field, allow_zero=True)
    # Decimal from a JSON floating/exponent token is intentionally NOT int.
    if type(value) is not int or not 0 <= value <= MAX_I64:
        fail(field, "Expected a nonnegative exact integer token or canonical decimal string.")
    return value


def exact_decimal(value, field):
    # JSON parser emits Decimal for floating tokens. Internal callers may supply
    # float; represent its actual binary value to make rounding checks explicit.
    if isinstance(value, bool) or type(value) not in (int, float, Decimal):
        fail(field, "Expected a finite JSON number.")
    try:
        result = Decimal.from_float(value) if type(value) is float else Decimal(value)
        if not result.is_finite():
            fail(field, "Expected a finite JSON number.")
        return result
    except (ValueError, OverflowError, InvalidOperation):
        fail(field, "Expected a finite JSON number.")


def binary64(value, field):
    value = exact_decimal(value, field)
    try:
        result = float(value)
    except (ValueError, OverflowError):
        fail(field, "Number exceeds finite storage range.")
    if not math.isfinite(result) or (result == 0 and not value.is_zero()):
        fail(field, "Number outside finite non-underflowing storage range.")
    # One canonical representation for all observed numeric zeros.
    return 0.0 if result == 0 else result


def csv_number(value, field):
    if not DECIMAL.fullmatch(value):
        fail(field, "Expected a locale-independent decimal number.")
    try:
        return Decimal(value)
    except (ValueError, InvalidOperation):
        fail(field, "Invalid decimal number.")


def timestamp(value, field):
    if type(value) is not str or not TIMESTAMP.fullmatch(value):
        fail(field, "Expected ISO-8601 timestamp with explicit Z/offset and up to six fractional digits.")
    try:
        utc = datetime.fromisoformat(value).astimezone(timezone.utc)
        # Default 24h plus previous 24h comparison and six-hour lookback
        # must be representable; longer requested ranges are validated later.
        _ = utc + timedelta(microseconds=1)
        _ = utc - timedelta(hours=48)
    except (ValueError, OverflowError):
        fail(field, "Timestamp or required UTC arithmetic is out of range.")
    return utc


def utc_text(value: datetime):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def decode_payload(raw, *, field="body"):
    if type(raw) is not bytes:
        fail(field, "Original UTF-8 bytes required.")
    if len(raw) > MAX_PAYLOAD_BYTES:
        fail(field, "Payload exceeds 1 MiB.", "upload_too_large")
    if raw.startswith(b"\xef\xbb\xbf"):
        fail(field, "UTF-8 BOM is not supported.", "invalid_encoding")
    try:
        return raw.decode("utf-8", errors="strict")
    except UnicodeError:
        fail(field, "Invalid UTF-8.", "invalid_encoding")


def strict_json(raw, *, field="body"):
    """Strict JSON with duplicate-key detection at every nested object."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                fail(field, "Duplicate JSON object key.", "malformed_json")
            result[key] = value
        return result

    def reject_constant(_):
        fail(field, "Nonfinite JSON token.", "malformed_json")

    decoded = decode_payload(raw, field=field)
    # Guard the decoder before materialization, independent of interpreter
    # recursion settings. Every approved envelope is at most 13 containers
    # deep; strings (including escaped quotes/brackets) don't affect nesting.
    inside_string = escaped = False
    depth = 0
    for char in decoded:
        if inside_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                inside_string = False
        elif char == '"':
            inside_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_JSON_CONTAINER_DEPTH:
                fail(field, "JSON container nesting exceeds the supported envelope.", "malformed_json")
        elif char in "]}":
            depth -= 1
    try:
        return json.loads(decoded, object_pairs_hook=pairs, parse_float=Decimal,
                          parse_constant=reject_constant)
    except ContractError:
        raise
    except (ValueError, RecursionError, InvalidOperation, OverflowError):
        fail(field, "Malformed or unrepresentable JSON.", "malformed_json")


def canonical_json(value):
    """Stable UTF-8 serialization of validated, JSON-native values."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class FrozenObject:
    """Immutable canonical JSON object; consumers receive a fresh mapping."""
    encoded: bytes

    def mapping(self):
        return json.loads(self.encoded)


def json_object(value, field):
    if value is None:
        return None
    if type(value) is not dict:
        fail(field, "Expected a JSON object or null.")

    def visit(item, depth):
        if depth > MAX_CONTEXT_DEPTH:
            fail(field, "JSON object nesting exceeds 8.")
        if type(item) is dict:
            return {valid_unicode(k, field): visit(v, depth + 1) for k, v in item.items()}
        if type(item) is list:
            return [visit(v, depth + 1) for v in item]
        if item is None or type(item) is bool:
            return item
        if type(item) is str:
            return valid_unicode(item, field)
        if type(item) is int:
            return item
        if type(item) in (float, Decimal):
            exact = exact_decimal(item, field)
            number = binary64(exact, field)
            # JSON number 1 and 1.0 have the same normalized meaning. Preserve
            # integral Decimal metadata values exactly as JSON integers.
            if exact == exact.to_integral_value():
                return int(exact)
            return number
        fail(field, "Unsupported JSON value.")
    try:
        encoded = canonical_json(visit(value, 0))
    except ContractError:
        raise
    except (ValueError, OverflowError, RecursionError, UnicodeError, InvalidOperation):
        fail(field, "Unrepresentable JSON object.")
    if len(encoded) > MAX_CONTEXT_BYTES:
        fail(field, "JSON object exceeds 8 KiB.")
    return FrozenObject(encoded)
