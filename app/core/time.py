"""Utilitários de data/hora (sempre UTC, ISO-8601)."""

from datetime import datetime, timedelta, timezone


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def utc_iso_after(hours: float) -> str:
    """Instante daqui a ``hours`` horas, no mesmo formato de ``utc_now_iso`` (comparável como texto)."""
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec="seconds")


def format_seconds(seconds: float | None) -> str | None:
    """Converte segundos em "HH:MM:SS" para exibição."""
    if seconds is None:
        return None
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"
