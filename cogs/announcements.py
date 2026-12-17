"""Annonces ponctuelles (nouveautés) publiées une seule fois par serveur.

Chaque annonce a un identifiant. Une fois publiée sur un serveur, elle est notée en base
(table content_history) : elle ne repart pas aux redémarrages suivants. Si le salon des
animations n'est pas encore configuré, l'annonce attend qu'il le soit.
"""
from __future__ import annotations

import logging

import discord
from discord.ext import commands, tasks

from config import DISABLED_GAMES

log = logging.getLogger(__name__)

HISTORY_KEY = "annonce"
NEW_GAMES_ID = "nouveaux_jeux_2026_12"
NEW_GAMES = ("pierre_papier_ciseaux", "rebus", "petit_bac")


def new_games_embed(games: list) -> discord.Embed:
    embed = discord.Embed(
        title="🎉  NOUVEAU : 3 JEUX MULTIJOUEURS !",
        description=(
            "## Défiez les autres membres !\n"
            "Trois nouveaux jeux arrivent dans les animations :"
        ),
        color=discord.Color.gold(),
    )
    for game in games:
        embed.add_field(name=f"{game.emoji}  {game.name}", value=game.short, inline=False)
    embed.add_field(
        name="🚀  Comment jouer ?",
        value=(
            "👉 Tape **`/animation lancer`** et choisis ton jeu\n"
            "✂️ Pierre-papier-ciseaux : **2 places** pour un duel, **plus de 2** pour un tournoi\n"
            "⏳ Les inscriptions restent ouvertes **2 minutes**\n"
            "📜 Bouton **Règles** sur chaque annonce de partie"
        ),
        inline=False,
    )
    embed.set_footer(text="Bon jeu à toutes et à tous ! · /jeux pour voir toutes les animations")
    return embed


class AnnouncementsCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.announce_loop.start()

    async def cog_unload(self) -> None:
        self.announce_loop.cancel()

    @tasks.loop(minutes=5)
    async def announce_loop(self) -> None:
        try:
            games = [g for key, g in self.bot.engine.games.items()  # type: ignore[attr-defined]
                     if key in NEW_GAMES and key not in DISABLED_GAMES]
            if not games:
                return
            for config in await self.bot.db.configured_guilds():  # type: ignore[attr-defined]
                try:
                    await self.announce_once(config, games)
                except Exception:
                    log.exception("Annonce impossible sur le serveur %s", config["guild_id"])
        except Exception:
            log.exception("Boucle d'annonces")

    @announce_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    async def announce_once(self, config: dict, games: list) -> bool:
        db = self.bot.db  # type: ignore[attr-defined]
        guild_id = config["guild_id"]
        if NEW_GAMES_ID in await db.content_last_used(guild_id, HISTORY_KEY):
            return False  # déjà publiée sur ce serveur
        channel = self.bot.get_channel(config["channel_id"])
        if channel is None or not hasattr(channel, "permissions_for"):
            return False
        perms = channel.permissions_for(channel.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return False
        await channel.send(embed=new_games_embed(games))
        await db.mark_content_used(guild_id, HISTORY_KEY, [NEW_GAMES_ID], self.bot.engine.clock())  # type: ignore[attr-defined]
        log.info("Annonce des nouveaux jeux publiée sur le serveur %s.", guild_id)
        return True


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AnnouncementsCog(bot))
