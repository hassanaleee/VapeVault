"""Production rotating file logging, exception hooks, and secret sanitization."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import re
import sys
from pathlib import Path

from database.connection import get_default_log_dir

_CONFIGURED = False

_SENSITIVE_PATTERNS = (
    re.compile(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}"),
    re.compile(r"(password\s*[:=]\s*)(\S+)", re.IGNORECASE),
)


class _SensitiveDataFilter(logging.Filter):
    """Scrub bcrypt hashes or accidental password tokens from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        sanitized = msg
        for pat in _SENSITIVE_PATTERNS:
            if pat.pattern.startswith("\\$2"):
                sanitized = pat.sub("[REDACTED_HASH]", sanitized)
            else:
                sanitized = pat.sub(r"\1[REDACTED]", sanitized)
        if sanitized != msg:
            record.msg = sanitized
            record.args = ()
        return True


def configure_logging() -> Path:
    """Initialize rotating logs under %LOCALAPPDATA%\\VapeVault\\logs\\ and return log file path."""
    global _CONFIGURED
    log_dir = get_default_log_dir()
    log_file = log_dir / "vapevault.log"

    root_logger = logging.getLogger()
    if _CONFIGURED:
        # Refresh handler target cleanly if VAPEVAULT_DATA_DIR changed during tests
        for h in root_logger.handlers:
            if isinstance(h, RotatingFileHandler) and Path(h.baseFilename) == log_file:
                return log_file
        for h in list(root_logger.handlers):
            root_logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

    root_logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=2 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(_SensitiveDataFilter())
    root_logger.addHandler(file_handler)

    # Suppress noisy third-party debug logs
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

    _CONFIGURED = True
    return log_file


def install_global_exception_hook(show_user_error=None) -> None:
    """Route uncaught exceptions to the rotating log file without showing tracebacks to users."""
    logger = logging.getLogger("vapevault.unhandled")

    def _hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical(
            "Unhandled application exception",
            exc_info=(exc_type, exc_value, exc_tb),
        )
        if show_user_error is not None:
            show_user_error(
                "Unexpected Error",
                "An unexpected error occurred while running VapeVault.\n\n"
                "Your business data remains safe. Diagnostic details have been saved "
                "to the application log folder.",
            )

    sys.excepthook = _hook
