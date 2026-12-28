"""Point d'entrée du bot d'animations. Lancer avec : python main.py"""
from __future__ import annotations

import logging
import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import (
    BACKUP_DIR,
    BACKUP_INTERVAL_HOURS,
    BACKUP_RETENTION_DAYS,
    DATA_DIR,
    INVITES_ENABLED,
    REWARDS_ENABLED,
    Settings,
    load_settings,
)
from backups import create_backup
from database import Database
from games import build_registry
from games.engine import Engine
from ui import AnimButton, send_ephemeral

log = logging.getLogger("bot")

EXTENSIONS = (
    ("cogs.admin", "cogs.announcements", "cogs.backup", "cogs.direct_messages", "cogs.games", "cogs.leaderboard",
     "cogs.moderation", "cogs.petit_bac", "cogs.tenues")
    + (("cogs.rewards",) if REWARDS_ENABLED else ())  # /recompenses et /recompense masquées si désactivées
    + (("cogs.invites",) if INVITES_ENABLED else ())  # message automatique invitant à jouer
)


class AnimationBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),  # aucun intent privilégié requis
            allowed_mentions=discord.AllowedMentions.none(),  # jamais de mentions qui notifient
        )
        self.settings = settings
        self.db = Database(settings.database_path)
        self.engine = Engine(self, self.db, build_registry(DATA_DIR))

    async def setup_hook(self) -> None:
        await self.db.connect()
        self.add_dynamic_items(AnimButton)  # boutons persistants après redémarrage
        for extension in EXTENSIONS:
            await self.load_extension(extension)
        self.tree.on_error = self.on_app_command_error

        if self.settings.test_guild_id:
            guild = discord.Object(id=self.settings.test_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("%s commandes synchronisées sur le serveur de test.", len(synced))
        else:
            synced = await self.tree.sync()
            log.info("%s commandes synchronisées globalement (jusqu'à 1 h pour apparaître).", len(synced))

        self.scheduler.start()
        self.backups.start()

    async def on_ready(self) -> None:
        log.info("Connecté en tant que %s (%s) sur %s serveur(s).", self.user, self.user and self.user.id, len(self.guilds))

    @tasks.loop(seconds=1)
    async def scheduler(self) -> None:
        await self.engine.tick()

    @scheduler.before_loop
    async def _before_scheduler(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(hours=BACKUP_INTERVAL_HOURS)
    async def backups(self) -> None:
        try:
            await create_backup(self.db, BACKUP_DIR, BACKUP_RETENTION_DAYS)
        except Exception:
            log.exception("Sauvegarde impossible")

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        if isinstance(error, app_commands.NoPrivateMessage):
            message = "Cette commande s'utilise sur un serveur."
        elif isinstance(error, app_commands.CommandOnCooldown):
            message = f"⏳ Doucement ! Réessaie dans {error.retry_after:.0f} s."
        elif isinstance(error, app_commands.CheckFailure):
            message = "Tu n'as pas la permission d'utiliser cette commande."
        else:
            log.exception("Erreur dans /%s", interaction.command and interaction.command.qualified_name,
                          exc_info=error)
            message = "Une erreur interne est survenue. Réessaie ; si ça persiste, préviens un organisateur."
        try:
            await send_ephemeral(interaction, message)
        except discord.HTTPException:
            pass

    async def close(self) -> None:
        self.scheduler.cancel()
        self.backups.cancel()
        await super().close()
        await self.db.close()


class _HideVoiceWarnings(logging.Filter):
    """Le bot n'utilise pas les salons vocaux : inutile d'afficher ces avertissements."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "voice will NOT be supported" not in record.getMessage()


def main() -> None:
    settings = load_settings()
    discord.utils.setup_logging(level=logging.INFO)  # le token n'est jamais journalisé
    logging.getLogger("discord.client").addFilter(_HideVoiceWarnings())
    AnimationBot(settings).run(settings.token, log_handler=None)


if __name__ == "__main__":
    main()
