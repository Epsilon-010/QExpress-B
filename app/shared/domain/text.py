"""Rules for free text typed by a person: trimmed, bounded and without control characters."""

from app.shared.domain.errors import InvalidValueError

_LAST_CONTROL_CHARACTER = 31
_DELETE_CHARACTER = 127


def _is_control(char: str) -> bool:
    return ord(char) <= _LAST_CONTROL_CHARACTER or ord(char) == _DELETE_CHARACTER


def required_text(raw: str, max_length: int, error: type[InvalidValueError]) -> str:
    """Return the text trimmed; raise `error` when it is blank, too long or carries control characters."""
    text = raw.strip()
    if not text or len(text) > max_length or any(_is_control(char) for char in text):
        raise error
    return text


def optional_text(raw: str, max_length: int, error: type[InvalidValueError]) -> str | None:
    """Like `required_text`, but blank text means "no value"."""
    return required_text(raw, max_length, error) if raw.strip() else None
