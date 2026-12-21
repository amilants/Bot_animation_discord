"""Annonces ponctuelles (nouveautés) publiées une seule fois par serveur.

Chaque annonce a un identifiant. Une fois publiée sur un serveur, elle est notée en base
(table content_history) : elle ne repart pas aux redémarrages suivants. Si le salon des
animations n'est pas encore configuré, l'annonce attend qu'il le soit.
"""
from __future__ import annotations

import logging
from typing import Any

import discord
from discord.ext import commands, tasks

from config import DISABLED_GAMES, SUPPORT_CONTACT
import ui
from ui import SUNSHINE, brand, v2_kwargs

log = logging.getLogger(__name__)

HISTORY_KEY = "annonce"
# Identifiant changé pour republier l'annonce une fois, au nouveau format (Components V2).
NEW_GAMES_ID = "nouveaux_jeux_2026_12_v2"
NEW_GAMES = ("pierre_papier_ciseaux", "rebus", "petit_bac")
WEREWOLF_ID = "loup_garou_2026_12"
WEREWOLF = ("loup_garou",)


def new_games_embed(games: list) -> discord.Embed:
    embed = discord.Embed(
        title="🎉 Nouveau : 3 jeux multijoueurs !",
        description="Défiez les autres membres avec trois nouveaux jeux :",
        color=SUNSHINE,
    )
    brand(embed, "Nouveautés")
    for game in games:
        embed.add_field(name=f"{game.emoji} {game.name}", value=game.short, inline=False)
    embed.add_field(
        name="Comment jouer ?",
        value=(
            "Tape **`/animation lancer`** et choisis ton jeu.\n"
            "Pierre-papier-ciseaux : **2 places** pour un duel, **plus de 2** pour un tournoi.\n"
            "La partie démarre quand c'est complet, ou avec le bouton **Démarrer**.\n"
            "Le bouton **Règles** de chaque annonce explique le jeu."
        ),
        inline=False,
    )
    embed.set_footer(text="Bon jeu à toutes et à tous ! · /jeux pour voir toutes les animations")
    return embed


def werewolf_embed(games: list) -> discord.Embed:
    game = games[0]
    embed = discord.Embed(
        title="🐺 Nouveau : le Loup-Garou !",
        description=(
            "Le village de Sunshine cache des loups-garous… Saurez-vous les démasquer avant "
            "qu'ils ne dévorent tout le monde ?\n\n"
            "**6 à 20 joueurs**, sans maître du jeu : le bot distribue les rôles en secret et mène la partie."
        ),
        color=SUNSHINE,
    )
    brand(embed, "Nouveautés")
    embed.add_field(
        name="Comment jouer ?",
        value=(
            f"Tape **`/animation lancer`** et choisis **{game.name}**. Les inscriptions restent ouvertes "
            "jusqu'au lancement par l'animateur (bouton **Démarrer**, 6 joueurs minimum).\n"
            "Ton rôle t'est donné en privé : bouton **Mon rôle**.\n"
            "La nuit, les rôles concernés agissent avec **Action de nuit** ; les loups se retrouvent "
            "dans leur salon secret.\n"
            "Le jour, le village débat puis vote pour éliminer un suspect."
        ),
        inline=False,
    )
    embed.add_field(
        name="Les rôles",
        value="Loup-garou · Villageois · Voyante · Sorcière · Chasseur · Cupidon · Salvateur · Renard",
        inline=False,
    )
    embed.add_field(
        name="🧪 Premières parties : parties test",
        value=(
            "Les premières parties servent à tester le jeu : durées, compositions et règles peuvent encore évoluer.\n"
            "En cas de bug, un **animateur** peut **interrompre la partie** (bouton **Interrompre**) : "
            "elle est annulée, sans XP ni victoire, le temps de corriger.\n"
            f"Un souci ou une idée ? Signale-le à **{SUPPORT_CONTACT}**."
        ),
        inline=False,
    )
    embed.set_footer(text="Ne révèle jamais ton rôle · Bon jeu à toutes et à tous !")
    return embed


ANNOUNCEMENTS = (
    # (identifiant, jeux concernés, construction du message)
    (NEW_GAMES_ID, NEW_GAMES, new_games_embed),
    (WEREWOLF_ID, WEREWOLF, werewolf_embed),
)


class AnnouncementsCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._warned_unconfigured = False

    async def cog_load(self) -> None:
        self.announce_loop.start()

    async def cog_unload(self) -> None:
        self.announce_loop.cancel()

    @tasks.loop(minutes=5)
    async def announce_loop(self) -> None:
        try:
            configs = await self.bot.db.configured_guilds()  # type: ignore[attr-defined]
            if not configs and not self._warned_unconfigured:
                self._warned_unconfigured = True
                log.warning("Annonce des nouveaux jeux en attente : aucun salon d'animations configuré "
                            "(utilise /config salon).")
            for announcement_id, keys, build in ANNOUNCEMENTS:
                games = [g for key, g in self.bot.engine.games.items()  # type: ignore[attr-defined]
                         if key in keys and key not in DISABLED_GAMES]
                if not games:
                    continue
                for config in configs:
                    try:
                        await self.announce_once(config, games, announcement_id=announcement_id, build=build)
                    except Exception:
                        log.exception("Annonce impossible sur le serveur %s", config["guild_id"])
        except Exception:
            log.exception("Boucle d'annonces")

    @announce_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    async def announce_once(self, config: dict, games: list, *, announcement_id: str = NEW_GAMES_ID,
                            build: Any = new_games_embed) -> bool:
        db = self.bot.db  # type: ignore[attr-defined]
        guild_id = config["guild_id"]
        if announcement_id in await db.content_last_used(guild_id, HISTORY_KEY):
            return False  # déjà publiée sur ce serveur
        channel = self.bot.get_channel(config["channel_id"])
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(config["channel_id"])
            except Exception:
                channel = None
        if channel is None or not hasattr(channel, "permissions_for"):
            log.warning("Annonce des nouveaux jeux en attente sur le serveur %s : salon %s introuvable "
                        "(refais /config salon).", guild_id, config["channel_id"])
            return False
        perms = channel.permissions_for(channel.guild.me)
        needed = {"Voir le salon": perms.view_channel, "Envoyer des messages": perms.send_messages}
        if not ui.COMPONENTS_V2:
            needed["Intégrer des liens"] = perms.embed_links
        missing = [name for name, ok in needed.items() if not ok]
        if missing:
            log.warning("Annonce des nouveaux jeux en attente sur le serveur %s : permission(s) manquante(s) "
                        "dans #%s : %s.", guild_id, getattr(channel, "name", channel.id), ", ".join(missing))
            return False
        await channel.send(**v2_kwargs({"embed": build(games)}))
        await db.mark_content_used(guild_id, HISTORY_KEY, [announcement_id], self.bot.engine.clock())  # type: ignore[attr-defined]
        log.info("Annonce %s publiée sur le serveur %s.", announcement_id, guild_id)
        return True


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AnnouncementsCog(bot))
