"""Commandes /classement et /profil."""
from __future__ import annotations

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import REWARDS_ENABLED, XP_PARTICIPATION, XP_PER_LEVEL, XP_WIN
from ui import REWARD_LABELS, SUNSHINE, brand, leaderboard_embed, progress_bar, send_ephemeral
from utils import format_amount, level_for_xp, month_start_ts


class LeaderboardCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="classement", description="Afficher le classement du serveur")
    @app_commands.describe(periode="Classement du mois en cours ou depuis le début")
    @app_commands.choices(periode=[
        app_commands.Choice(name="Mensuel", value="mensuel"),
        app_commands.Choice(name="Global", value="global"),
    ])
    @app_commands.guild_only()
    async def classement(self, interaction: discord.Interaction,
                         periode: Optional[app_commands.Choice[str]] = None) -> None:
        db = self.bot.db  # type: ignore[attr-defined]
        cfg = await db.get_config(interaction.guild_id)
        embed = await leaderboard_embed(db, interaction.guild_id, periode.value if periode else "mensuel", cfg["timezone"])
        # Public uniquement dans le salon des animations ; ailleurs, réponse visible par le seul demandeur.
        public = cfg["channel_id"] is None or interaction.channel_id == cfg["channel_id"]
        await interaction.response.send_message(embed=embed, ephemeral=not public)

    @app_commands.command(name="profil", description="Voir ton XP, ton niveau et tes victoires")
    @app_commands.describe(membre="Membre à consulter (toi par défaut)")
    @app_commands.guild_only()
    async def profil(self, interaction: discord.Interaction, membre: Optional[discord.Member] = None) -> None:
        db = self.bot.db  # type: ignore[attr-defined]
        target = membre or interaction.user
        cfg = await db.get_config(interaction.guild_id)
        player = await db.get_player(interaction.guild_id, target.id)
        monthly = await db.xp_since(interaction.guild_id, target.id, month_start_ts(cfg["timezone"]))
        level = level_for_xp(player["xp"])
        progress = player["xp"] % XP_PER_LEVEL

        played, wins = player["games_played"], player["wins"]
        win_rate = round(100 * wins / played) if played else 0

        embed = discord.Embed(
            title=discord.utils.escape_markdown(target.display_name)[:256],
            description=(
                f"**Niveau {level}**\n\n"
                f"Progression\n{progress_bar(progress, XP_PER_LEVEL)} **{progress} / {XP_PER_LEVEL} XP**\n"
                f"Encore {XP_PER_LEVEL - progress} XP avant le niveau {level + 1}"
            ),
            color=SUNSHINE,
        )
        brand(embed, "Profil")
        embed.set_thumbnail(url=target.display_avatar.url)  # avatar réel, ou celui par défaut de Discord
        embed.add_field(name="Parties jouées", value=f"**{played}**")
        embed.add_field(name="Victoires", value=f"**{wins}**")
        embed.add_field(name="Taux de victoire", value=f"**{win_rate} %**")
        embed.add_field(name="XP totale", value=f"**{format_amount(player['xp'])} XP**")
        embed.add_field(name="XP ce mois-ci", value=f"**{format_amount(monthly)} XP**")
        embed.add_field(name="\u200b", value="\u200b")  # garde l'alignement sur trois colonnes

        totals = await db.reward_totals(interaction.guild_id, target.id) if REWARDS_ENABLED else []
        if totals:
            lines = [f"{REWARD_LABELS[r['status']]} : **{format_amount(r['total'])} {r['currency']}** ({r['n']})"
                     for r in totals]
            embed.add_field(name="Récompenses", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"+{XP_PARTICIPATION} XP par partie · +{XP_WIN} XP par victoire · /classement pour te comparer")
        await send_ephemeral(interaction, embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LeaderboardCog(bot))
