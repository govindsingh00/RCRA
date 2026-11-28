"""Helpers that keep secrets out of stored results and AI prompts."""
import re

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED PRIVATE KEY]"),
    (re.compile(r"\b(sk|pk|rk)_(live|test)_[A-Za-z0-9]{8,}\b"), "[REDACTED KEY]"),
    (re.compile(r"\brzp_(live|test)_[A-Za-z0-9]{6,}\b"), "[REDACTED KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED TOKEN]"),
    (re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}\b"), "[REDACTED TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), "[REDACTED KEY]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED JWT]"),
    (
        re.compile(
            r"""(?i)\b([\w-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|client[_-]?secret)[\w-]*)"""
            r"""(\s*[:=]\s*|\s*=>\s*)(['"]?)([^'"\s,;)}{]{4,})(['"]?)"""
        ),
        None,
    ),
    (re.compile(r"(?i)\b(\w+://[^:/\s]+:)([^@/\s]{3,})(@)"), None),
]


def redact_secrets(text):
    if not text:
        return text
    for pattern, replacement in SECRET_PATTERNS:
        if replacement is not None:
            text = pattern.sub(replacement, text)
        elif pattern.groups == 5:
            text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]{m.group(5)}"
                               if not _is_reference(m.group(4)) else m.group(0), text)
        else:
            text = pattern.sub(lambda m: f"{m.group(1)}[REDACTED]{m.group(3)}", text)
    return text


def _is_reference(value):
    """Values like os.environ['X'] or settings.KEY are references, not secrets."""
    return bool(re.match(r"^(os\.|process\.env|settings\.|env\(|config\(|getenv|request\.|self\.|None|null|True|False|\[)", value))
