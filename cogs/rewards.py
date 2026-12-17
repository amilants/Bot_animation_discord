"""Registre des récompenses : /recompenses et /recompense verser|annuler|attente.

Le bot ne transfère aucune monnaie : il tient un registre. Un organisateur
effectue le versement dans le jeu, puis le confirme avec /recompense verser.
"""
from __future__ import annotations

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from permissions import is_organizer
from ui import SUNSHINE, brand, REWARD_LABELS, send_ephemeral
from utils import format_amount, format_dt

DENIED = "⛔ Réservé aux organisateurs."


def _reward_line(r: dict, tz: str, *, with_user: bool) -> str:
    who = f"<@{r['user_id']}> · " if with_user else ""
    line = (f"`#{r['id']}` · {who}**{format_amount(r['amount'])} {r['currency']}** · "
            f"animation #{r['event_id']} · {REWARD_LABELS[r['status']]}")
    if r["status"] != "pending" and r.get("paid_by"):
        line += f" par <@{r['paid_by']}> le {format_dt(r['paid_at'], tz)}"
    return line


class RewardsCog(commands.Cog):
    recompense = app_commands.Group(
        name="recompense", description="Gérer le registre des récompenses (organisateurs)", guild_only=True
    )

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="recompenses", description="Consulter tes gains et leur statut de versement")
    @app_commands.describe(membre="Membre à consulter (organisateurs uniquement)")
    @app_commands.guild_only()
    async def recompenses(self, interaction: discord.Interaction, membre: Optional[discord.Member] = None) -> None:
        db = self.bot.db  # type: ignore[attr-defined]
        cfg = await db.get_config(interaction.guild_id)
        target = membre or interaction.user
        if target.id != interaction.user.id and not is_organizer(interaction.user, cfg):
            await send_ephemeral(interaction, DENIED)
            return
        rows = await db.rewards_for_user(interaction.guild_id, target.id)
        embed = discord.Embed(
            title=f"Récompenses de {discord.utils.escape_markdown(target.display_name)}"[:256],
            description="\n".join(_reward_line(r, cfg["timezone"], with_user=False) for r in rows)
            or "Aucune récompense pour l'instant.",
            color=SUNSHINE,
        )
        brand(embed, "Récompenses")
        embed.set_footer(text="« En attente » = gagné mais pas encore versé par un organisateur.")
        await send_ephemeral(interaction, embed=embed)

    async def _organizer(self, interaction: discord.Interaction) -> dict | None:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        if not is_organizer(interaction.user, cfg):
            await send_ephemeral(interaction, DENIED)
            return None
        return cfg

    @recompense.command(name="attente", description="Lister les gains en attente de versement")
    async def attente(self, interaction: discord.Interaction) -> None:
        cfg = await self._organizer(interaction)
        if cfg is None:
            return
        rows = await self.bot.db.rewards_by_status(interaction.guild_id, "pending")  # type: ignore[attr-defined]
        embed = discord.Embed(
            title="Gains en attente de versement",
            description="\n".join(_reward_line(r, cfg["timezone"], with_user=True) for r in rows)
            or "Rien à verser.",
            color=SUNSHINE,
        )
        brand(embed, "Récompenses")
        embed.set_footer(text="Après avoir versé un gain dans le jeu : /recompense verser numero:<#>")
        await send_ephemeral(interaction, embed=embed)

    async def _set_status(self, interaction: discord.Interaction, numero: int, status: str) -> None:
        cfg = await self._organizer(interaction)
        if cfg is None:
            return
        db = self.bot.db  # type: ignore[attr-defined]
        now = self.bot.engine.clock()  # type: ignore[attr-defined]
        result = await db.set_reward_status(interaction.guild_id, numero, status, interaction.user.id, now)
        if result == "not_found":
            await send_ephemeral(interaction, f"Aucun gain #{numero} sur ce serveur.")
            return
        if result != "ok":
            await send_ephemeral(interaction, f"Le gain #{numero} n'est plus en attente ({REWARD_LABELS[result]}).")
            return
        await db.audit(interaction.guild_id, interaction.user.id, f"reward.{status}", str(numero), now)
        reward = await db.get_reward(interaction.guild_id, numero)
        what = f"{format_amount(reward['amount'])} {reward['currency']} pour <@{reward['user_id']}>"
        if status == "paid":
            await send_ephemeral(interaction, f"✅ Gain #{numero} marqué comme **versé** : {what}.\n"
                                              "Rappel : le bot ne transfère rien, le versement se fait dans le jeu.")
        else:
            await send_ephemeral(interaction, f"❌ Gain #{numero} **annulé** : {what}.")

    @recompense.command(name="verser", description="Confirmer qu'un gain a été versé manuellement dans le jeu")
    @app_commands.describe(numero="Numéro du gain (voir /recompense attente)")
    async def verser(self, interaction: discord.Interaction, numero: int) -> None:
        await self._set_status(interaction, numero, "paid")

    @recompense.command(name="annuler", description="Annuler un gain en attente (erreur, triche…)")
    @app_commands.describe(numero="Numéro du gain")
    async def annuler(self, interaction: discord.Interaction, numero: int) -> None:
        await self._set_status(interaction, numero, "cancelled")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RewardsCog(bot))
