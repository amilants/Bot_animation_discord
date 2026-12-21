"""Message automatique invitant les membres à jouer, toutes les INVITE_INTERVAL_HOURS heures.

- Posté dans le salon des animations (/config salon).
- L'invitation précédente est supprimée pour ne pas encombrer le salon.
- Le message invite à lancer une partie. Il est aussi envoyé à chaque démarrage du bot.
- Rien n'est envoyé pendant une partie en cours (le bot réessaie quelques minutes plus tard).
- La date du dernier envoi est enregistrée en base : un redémarrage ne provoque pas de doublon.
"""
from __future__ import annotations

import logging
import random

import discord
from discord.ext import commands, tasks

from config import DISABLED_GAMES, INVITE_INTERVAL_HOURS
from ui import SUNSHINE, brand, v2_kwargs

log = logging.getLogger(__name__)

HOOKS = [
    "Envie d'une petite partie ? 🎲",
    "Qui relève le défi ? 🔥",
    "C'est l'heure de jouer ! ⏰",
    "Le classement n'attend que toi ! 🏆",
    "Une pause bien méritée ? Viens jouer ! ☕",
    "Prêt·e à montrer qui est le meilleur ? 💪",
]
_rng = random.SystemRandom()


def invite_due(last_invite_at: float | None, now: float, interval_hours: float = INVITE_INTERVAL_HOURS) -> bool:
    return last_invite_at is None or now - last_invite_at >= interval_hours * 3600


def build_invite_embed(games: list) -> discord.Embed:
    """Invitation à lancer une partie."""
    embed = discord.Embed(
        title=_rng.choice(HOOKS),
        description=(
            "**Lance une partie !**\n"
            "Une seule commande suffit pour défier les autres membres.\n\n"
            + "\n".join(f"{g.emoji} **{g.name}** · {g.short}" for g in games)
            + "\n\nTape **`/animation lancer`** et choisis ton jeu.\n"
            "Consulte le `/classement` et ta progression avec `/profil`."
        ),
        color=SUNSHINE,
    )
    brand(embed, "Game center")
    embed.set_footer(text=f"Message automatique · toutes les {INVITE_INTERVAL_HOURS} h")
    return embed


class InvitesCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._sent_since_start: set[int] = set()  # à chaque démarrage, une invitation est envoyée tout de suite

    async def cog_load(self) -> None:
        self.invite_loop.start()

    async def cog_unload(self) -> None:
        self.invite_loop.cancel()

    @tasks.loop(minutes=5)
    async def invite_loop(self) -> None:
        try:
            for config in await self.bot.db.configured_guilds():  # type: ignore[attr-defined]
                try:
                    await self._maybe_invite(config)
                except Exception:
                    log.exception("Invitation impossible sur le serveur %s", config["guild_id"])
        except Exception:
            log.exception("Boucle d'invitations")

    @invite_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    async def _maybe_invite(self, config: dict) -> None:
        db, engine = self.bot.db, self.bot.engine  # type: ignore[attr-defined]
        now = engine.clock()
        guild_id = config["guild_id"]
        first_since_start = guild_id not in self._sent_since_start
        if not first_since_start and not invite_due(config.get("last_invite_at"), now):
            return
        events = await db.list_events(guild_id, ("running",))
        # Un concours de tenues dure des heures dans son propre salon : il ne bloque pas l'invitation.
        if any(e["game_type"] != "tenues" or e["channel_id"] == config["channel_id"] for e in events):
            return  # une partie est en cours : on réessaiera plus tard
        channel = self.bot.get_channel(config["channel_id"])
        if channel is None or not hasattr(channel, "permissions_for"):
            return  # salon introuvable ou non textuel
        perms = channel.permissions_for(channel.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return

        # Supprime l'invitation précédente (un message du bot lui-même).
        if config.get("last_invite_message_id"):
            try:
                await channel.get_partial_message(config["last_invite_message_id"]).delete()
            except discord.HTTPException:
                pass

        games = [g for g in engine.games.values() if g.key not in DISABLED_GAMES and g.command == "/animation lancer"]
        message = await channel.send(**v2_kwargs({"embed": build_invite_embed(games)}))
        await db.update_config(guild_id, last_invite_at=now, last_invite_message_id=message.id)
        self._sent_since_start.add(guild_id)
        log.info("Invitation à jouer envoyée sur le serveur %s.", guild_id)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(InvitesCog(bot))
