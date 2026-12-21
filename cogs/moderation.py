"""Commande /nettoyer : supprimer les messages d'un salon, après confirmation."""
from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from database import ACTIVE_STATUSES
from ui import ERROR, brand, send_ephemeral
from utils import format_amount

log = logging.getLogger(__name__)


class ConfirmPurge(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=60)
        self.confirmed: bool | None = None

    @discord.ui.button(label="Oui, supprimer", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.confirmed = True
        await interaction.response.edit_message(content="🧹 Nettoyage en cours… (ça peut prendre un moment)",
                                                embed=None, view=None)
        self.stop()

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.confirmed = False
        await interaction.response.edit_message(content="Nettoyage annulé. Aucun message supprimé.",
                                                embed=None, view=None)
        self.stop()


class ModerationCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _protected_ids(self, guild_id: int, channel_id: int) -> set[int]:
        """Messages des animations en cours dans ce salon : les supprimer casserait la partie."""
        events = await self.bot.db.list_events(guild_id, ACTIVE_STATUSES)  # type: ignore[attr-defined]
        ids: set[int] = set()
        for event in events:
            if event["channel_id"] != channel_id:
                continue
            for message_id in (event.get("message_id"), event["state"].get("message_id")):
                if message_id:
                    ids.add(int(message_id))
            if event["game_type"] == "tenues":  # photos du concours en cours
                game = self.bot.engine.games["tenues"]  # type: ignore[attr-defined]
                ids.update(e["message_id"] for e in await game.entries(self.bot.db, event["id"]))  # type: ignore[attr-defined]
        return ids

    @app_commands.command(name="nettoyer", description="Supprimer les messages d'un salon (irréversible)")
    @app_commands.describe(
        salon="Salon à nettoyer (par défaut : celui-ci)",
        nombre="Nombre de messages récents à supprimer (par défaut : tous)",
        garder_epingles="Conserver les messages épinglés (par défaut : oui)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    async def nettoyer(
        self,
        interaction: discord.Interaction,
        salon: Optional[discord.TextChannel] = None,
        nombre: Optional[app_commands.Range[int, 1, 10000]] = None,
        garder_epingles: bool = True,
    ) -> None:
        channel = salon or interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await send_ephemeral(interaction, "Cette commande s'utilise dans un salon textuel.")
            return
        # Vérification côté bot, même si Discord masque déjà la commande.
        if not channel.permissions_for(interaction.user).manage_messages:  # type: ignore[arg-type]
            await send_ephemeral(interaction, f"⛔ Il faut la permission « Gérer les messages » dans {channel.mention}.")
            return
        me = channel.permissions_for(channel.guild.me)
        if not (me.manage_messages and me.read_message_history):
            await send_ephemeral(
                interaction,
                f"Je n'ai pas les permissions nécessaires dans {channel.mention} : "
                "**Gérer les messages** et **Voir les anciens messages**.\n"
                "Paramètres du serveur → Rôles → rôle du bot → active ces deux permissions.",
            )
            return

        scope = f"les **{format_amount(nombre)}** derniers messages" if nombre else "**tous les messages**"
        kept = ["les messages des animations en cours"]
        if garder_epingles:
            kept.insert(0, "les messages épinglés")
        embed = discord.Embed(
            title="Confirmer le nettoyage",
            description=(
                f"Tu vas supprimer {scope} de {channel.mention}.\n\n"
                f"Seront conservés : {' et '.join(kept)}.\n\n"
                "⚠️ **Cette action est définitive.**"
            ),
            color=ERROR,
        )
        brand(embed, "Modération")
        embed.set_footer(text="Sans réponse dans 60 secondes, le nettoyage est annulé.")
        view = ConfirmPurge()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        timed_out = await view.wait()
        if timed_out:
            await interaction.edit_original_response(content="⏱️ Temps écoulé : nettoyage annulé.", embed=None, view=None)
            return
        if not view.confirmed:
            return

        protected = await self._protected_ids(channel.guild.id, channel.id)

        def deletable(message: discord.Message) -> bool:
            return message.id not in protected and not (garder_epingles and message.pinned)

        try:
            deleted = await channel.purge(
                limit=nombre, check=deletable, reason=f"/nettoyer par {interaction.user} ({interaction.user.id})"
            )
        except discord.Forbidden:
            await interaction.followup.send("Je n'ai pas la permission de supprimer ces messages.", ephemeral=True)
            return
        except discord.HTTPException as exc:
            log.warning("Nettoyage interrompu dans %s : %s", channel.id, exc)
            await interaction.followup.send("Le nettoyage a été interrompu par Discord. Relance la commande.",
                                            ephemeral=True)
            return

        await self.bot.db.audit(channel.guild.id, interaction.user.id, "channel.purge",  # type: ignore[attr-defined]
                                f"#{channel.id} : {len(deleted)} message(s)", self.bot.engine.clock())  # type: ignore[attr-defined]
        await interaction.followup.send(
            f"🧹 **{format_amount(len(deleted))}** message(s) supprimé(s) dans {channel.mention}.", ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ModerationCog(bot))
