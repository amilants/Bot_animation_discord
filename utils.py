"""Petits utilitaires : fuseaux horaires, formats d'affichage, niveaux."""
from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from config import DEFAULT_TIMEZONE, XP_PER_LEVEL

MONTHS_FR = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]


def is_valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def get_zone(name: str | None) -> ZoneInfo:
    if name and is_valid_timezone(name):
        return ZoneInfo(name)
    return ZoneInfo(DEFAULT_TIMEZONE)


def month_start_ts(tz_name: str | None, now: float | None = None) -> float:
    """Horodatage UTC du début du mois courant dans le fuseau du serveur."""
    local = datetime.fromtimestamp(time.time() if now is None else now, get_zone(tz_name))
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.timestamp()


def month_label(tz_name: str | None, now: float | None = None) -> str:
    local = datetime.fromtimestamp(time.time() if now is None else now, get_zone(tz_name))
    return f"{MONTHS_FR[local.month - 1]} {local.year}"


def format_dt(ts: float, tz_name: str | None) -> str:
    return datetime.fromtimestamp(ts, get_zone(tz_name)).strftime("%d/%m/%Y %H:%M")


def format_amount(value: int | float) -> str:
    return f"{int(value):,}".replace(",", " ")


def discord_ts(ts: float, style: str = "R") -> str:
    """Horodatage Discord : chaque membre le voit dans son propre fuseau."""
    return f"<t:{int(ts)}:{style}>"


def level_for_xp(xp: int) -> int:
    return 1 + max(0, xp) // XP_PER_LEVEL
