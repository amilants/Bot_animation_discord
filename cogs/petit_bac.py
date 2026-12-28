"""Commandes /petitbac : revoir et corriger les mots retenus par les organisateurs."""
from __future__ import annotations

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from permissions import is_organizer
from ui import send_ephemeral

DENIED = "⛔ Réservé aux animateurs (rôle organisateur ou permission « Gérer le serveur »)."
MAX_TEXT = 3800  # marge sous la limite de 4000 caractères d'un message


class PetitBacCog(commands.Cog):
    petitbac = app_commands.Group(name="petitbac", description="Mots retenus du Petit bac", guild_only=True)

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @property
    def game(self):
        return self.bot.engine.games["petit_bac"]  # type: ignore[attr-defined]

    async def _organizer_or_deny(self, interaction: discord.Interaction) -> bool:
        config = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        if is_organizer(interaction.user, config):
            return True
        await send_ephemeral(interaction, DENIED)
        return False

    async def _categories(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        text = current.lower()
        return [app_commands.Choice(name=c.name, value=c.id) for c in self.game.categories
                if text in c.name.lower()][:25]

    def _category_name(self, category_id: str) -> str:
        category = self.game.by_id.get(category_id)
        return category.name if category else category_id

    @petitbac.command(name="mots", description="Voir les mots acceptés ou refusés par les animateurs")
    @app_commands.describe(categorie="Seulement cette catégorie")
    async def mots(self, interaction: discord.Interaction, categorie: Optional[str] = None) -> None:
        if not await self._organizer_or_deny(interaction):
            return
        if categorie and categorie not in self.game.by_id:
            await send_ephemeral(interaction, "Catégorie inconnue : choisis-la dans la liste.")
            return
        rows = await self.bot.db.bac_words(interaction.guild_id, categorie)  # type: ignore[attr-defined]
        if not rows:
            await send_ephemeral(interaction, "Aucun mot retenu pour le moment. Les décisions des animateurs "
                                              "pendant les parties seront notées ici.")
            return
        lines, current = [], None
        for row in rows:
            if row["category"] != current:
                current = row["category"]
                lines.append(f"\n**{self._category_name(current)}**")
            mark = "✅" if row["accepted"] else "❌"
            lines.append(f"{mark} {discord.utils.escape_markdown(row['text'])}")
        text = f"📝 **Mots retenus du Petit bac** ({len(rows)})\n" + "\n".join(lines)
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT].rsplit("\n", 1)[0] + "\n… liste coupée : précise une catégorie."
        await send_ephemeral(interaction, text)

    @petitbac.command(name="oublier", description="Oublier un mot accepté ou refusé (animateurs)")
    @app_commands.describe(categorie="Catégorie du mot", mot="Le mot à oublier : il repassera au vote")
    async def oublier(self, interaction: discord.Interaction, categorie: str,
                      mot: app_commands.Range[str, 1, 80]) -> None:
        if not await self._organizer_or_deny(interaction):
            return
        if categorie not in self.game.by_id:
            await send_ephemeral(interaction, "Catégorie inconnue : choisis-la dans la liste.")
            return
        db = self.bot.db  # type: ignore[attr-defined]
        done = await db.forget_bac_word(interaction.guild_id, categorie, self.game.word_key(categorie, mot))
        name = self._category_name(categorie)
        if done:
            await db.audit(interaction.guild_id, interaction.user.id, "petit_bac.forget",
                           f"{categorie}:{mot}", self.bot.engine.clock())  # type: ignore[attr-defined]
            await send_ephemeral(interaction, f"🗑️ « {discord.utils.escape_markdown(mot)} » ({name}) est oublié : "
                                              "il repassera au vote.")
        else:
            await send_ephemeral(interaction, f"« {discord.utils.escape_markdown(mot)} » n'est pas retenu "
                                              f"dans la catégorie {name}.")

    mots.autocomplete("categorie")(_categories)
    oublier.autocomplete("categorie")(_categories)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PetitBacCog(bot))
