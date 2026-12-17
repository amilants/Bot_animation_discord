"""Commandes /classement et /profil."""
from __future__ import annotations

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import REWARDS_ENABLED, XP_PARTICIPATION, XP_PER_LEVEL, XP_WIN
from ui import REWARD_LABELS, SUNSHINE, leaderboard_embed, progress_bar, v2_kwargs
from utils import format_amount, level_for_xp, month_start_ts


def profile_layout(*, name: str, avatar_url: str, level: int, progress: int, played: int, wins: int,
                   xp: int, monthly: int, totals: list) -> discord.ui.LayoutView:
    """Carte de profil en Components V2 (essai) : un seul bloc à bordure Sunshine."""
    win_rate = round(100 * wins / played) if played else 0
    ui = discord.ui
    header = ui.Section(
        ui.TextDisplay("-# SUNSHINE • PROFIL"),
        ui.TextDisplay(f"## {discord.utils.escape_markdown(name)[:100]}\n**Niveau {level}**"),
        accessory=ui.Thumbnail(avatar_url),
    )
    container = ui.Container(
        header,
        ui.Separator(spacing=discord.SeparatorSpacing.large),
        ui.TextDisplay(
            "### Progression\n"
            f"{progress_bar(progress, XP_PER_LEVEL)}  **{progress} / {XP_PER_LEVEL} XP**\n"
            f"-# Encore {XP_PER_LEVEL - progress} XP avant le niveau {level + 1}"
        ),
        ui.Separator(),
        ui.TextDisplay(
            "### Statistiques\n"
            f"🎮 **{played}** partie{'s' if played > 1 else ''} jouée{'s' if played > 1 else ''}\n"
            f"🏆 **{wins}** victoire{'s' if wins > 1 else ''} · **{win_rate} %** de réussite"
        ),
        ui.Separator(),
        ui.TextDisplay(
            "### Expérience\n"
            f"**{format_amount(xp)} XP** au total\n"
            f"**{format_amount(monthly)} XP** ce mois-ci"
        ),
        accent_colour=SUNSHINE,
    )
    if totals:
        lines = [f"{REWARD_LABELS[r['status']]} : **{format_amount(r['total'])} {r['currency']}** ({r['n']})"
                 for r in totals]
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay("### Récompenses\n" + "\n".join(lines)))
    container.add_item(ui.Separator(visible=False, spacing=discord.SeparatorSpacing.small))
    container.add_item(ui.TextDisplay(
        f"-# +{XP_PARTICIPATION} XP par partie · +{XP_WIN} XP par victoire · /classement pour te comparer"))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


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
        await interaction.response.send_message(**v2_kwargs({"embed": embed, "ephemeral": not public}))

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

        totals = await db.reward_totals(interaction.guild_id, target.id) if REWARDS_ENABLED else []
        view = profile_layout(
            name=target.display_name, avatar_url=target.display_avatar.url, level=level, progress=progress,
            played=player["games_played"], wins=player["wins"], xp=player["xp"], monthly=monthly, totals=totals,
        )
        # Components V2 : le message ne contient que la vue (ni texte ni embed), toujours en privé.
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LeaderboardCog(bot))
