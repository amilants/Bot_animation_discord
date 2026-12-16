"""Vérification des droits, toujours faite côté bot à chaque action privilégiée."""
from __future__ import annotations

from typing import Any


def is_admin(member: Any) -> bool:
    perms = getattr(member, "guild_permissions", None)
    if perms is None:  # utilisateur hors serveur (MP)
        return False
    return bool(perms.administrator or perms.manage_guild)


START_DENIED = "⛔ Seuls la personne qui a lancé l'animation et les organisateurs peuvent la démarrer."


def can_start(member: Any, event: dict, config: dict) -> bool:
    """Démarrer une partie : son lanceur ou un organisateur."""
    return getattr(member, "id", None) == event.get("created_by") or is_organizer(member, config)


def is_organizer(member: Any, config: dict) -> bool:
    if is_admin(member):
        return True
    role_id = config.get("organizer_role_id")
    if not role_id:
        return False
    return any(role.id == role_id for role in getattr(member, "roles", []))
