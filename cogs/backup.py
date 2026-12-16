"""Commande /sauvegarde : copie immédiate de la base, réservée aux organisateurs."""
from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from backups import create_backup, list_backups
from config import BACKUP_DIR, BACKUP_INTERVAL_HOURS, BACKUP_RETENTION_DAYS
from permissions import is_organizer
from ui import send_ephemeral

log = logging.getLogger("bot.backups")

DENIED = "⛔ Réservé aux organisateurs d'animations."
MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # limite d'envoi de fichier de Discord (avec marge)


class BackupCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="sauvegarde", description="Sauvegarder la base maintenant et recevoir la copie (organisateurs)")
    @app_commands.describe(fichier="Recevoir le fichier de sauvegarde en privé pour le garder sur ton PC")
    @app_commands.guild_only()
    @app_commands.checks.cooldown(1, 60.0, key=lambda i: i.guild_id)  # une par minute et par serveur
    async def sauvegarde(self, interaction: discord.Interaction, fichier: bool = True) -> None:
        db = self.bot.db  # type: ignore[attr-defined]
        cfg = await db.get_config(interaction.guild_id)
        if not is_organizer(interaction.user, cfg):
            await send_ephemeral(interaction, DENIED)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            path = await create_backup(db, BACKUP_DIR, BACKUP_RETENTION_DAYS, manual=True)
        except Exception:
            log.exception("Sauvegarde manuelle impossible")
            await send_ephemeral(interaction, "❌ La sauvegarde a échoué. Consulte la console du bot.")
            return
        await db.audit(interaction.guild_id, interaction.user.id, "backup.manual", path.name,
                       self.bot.engine.clock())  # type: ignore[attr-defined]

        count = len(list_backups(BACKUP_DIR))
        message = (f"✅ Sauvegarde **{path.name}** créée.\n"
                   f"Sauvegardes automatiques toutes les {BACKUP_INTERVAL_HOURS} h, conservées "
                   f"{BACKUP_RETENTION_DAYS} jours ({count} copie(s) disponible(s) sur l'hébergement).")

        # La base contient les données de tous les serveurs : on ne l'envoie que si le bot n'en sert qu'un.
        if fichier and len(self.bot.guilds) > 1:
            fichier = False
            message += "\nℹ️ Fichier non envoyé : le bot est présent sur plusieurs serveurs."
        if fichier and path.stat().st_size > MAX_UPLOAD_BYTES:
            fichier = False
            message += "\nℹ️ Fichier trop lourd pour Discord : récupère-le dans `data/backups/` sur l'hébergement."

        if fichier:
            message += "\n📥 Garde ce fichier en lieu sûr : c'est lui qui te sauve si l'hébergement perd ses données."
            await interaction.followup.send(message, file=discord.File(path), ephemeral=True)
        else:
            await send_ephemeral(interaction, message)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BackupCog(bot))
