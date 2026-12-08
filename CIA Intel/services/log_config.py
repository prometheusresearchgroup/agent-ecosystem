"""
CIA Intel — Centralized logging configuration.

Configures structured logging for the CIA Intelligence service.
All modules should use logging.getLogger("cia.<module>") instead of print().

Output goes to stdout so systemd can capture it to the journal.
"""
import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    """Configure the root logger for the CIA Intel application.

    Args:
        level: Logging level (default: INFO).
    """
    root_logger = logging.getLogger("cia")
    root_logger.setLevel(level)

    # Avoid adding duplicate handlers on reload
    if root_logger.handlers:
        return

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)

    formatter = logging.Formatter(
        "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
    )
    handler.setFormatter(formatter)

    root_logger.addHandler(handler)
