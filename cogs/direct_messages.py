"""Réponse automatique aux messages privés envoyés au bot.

Le bot ne traite pas les messages privés : il indique à qui s'adresser (SUPPORT_CONTACT).
Une seule réponse par personne et par heure, pour ne pas répondre à chaque message.
Fonctionne avec les intents par défaut (le contenu du message n'est pas lu).
"""
from __future__ import annotations

import logging
import time

import discord
from discord.ext import commands

from config import SUPPORT_CONTACT
from ui import SUNSHINE, brand, v2_kwargs

log = logging.getLogger(__name__)

REPLY_COOLDOWN = 3600  # secondes entre deux réponses automatiques à la même personne


def support_embed() -> discord.Embed:
    embed = discord.Embed(
        title="👋 Bonjour !",
        description=(
            "Je suis le bot des animations : je ne lis pas les messages privés.\n\n"
            f"Pour tout problème, adresse-toi à **{SUPPORT_CONTACT}**.\n\n"
            "Pour jouer, rendez-vous dans le salon des animations du serveur."
        ),
        color=SUNSHINE,
    )
    brand(embed, "Assistance")
    embed.set_footer(text="Message automatique")
    return embed


class DirectMessagesCog(commands.Cog):
    def __init__(self, bot: commands.Bot, clock=time.monotonic) -> None:
        self.bot = bot
        self.clock = clock
        self._last_reply: dict[int, float] = {}

    def should_reply(self, user_id: int) -> bool:
        now = self.clock()
        last = self._last_reply.get(user_id)
        if last is not None and now - last < REPLY_COOLDOWN:
            return False
        self._last_reply[user_id] = now
        return True

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is not None or message.author.bot:
            return  # seulement les messages privés de vrais membres
        if not self.should_reply(message.author.id):
            return
        try:
            await message.channel.send(**v2_kwargs({"embed": support_embed()}))
        except discord.HTTPException as exc:
            log.warning("Réponse automatique en MP impossible : %s", exc)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(DirectMessagesCog(bot))
