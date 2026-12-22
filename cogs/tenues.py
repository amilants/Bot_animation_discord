"""Commandes /tenues : lancer un concours, revoir les photos, retirer une photo."""
from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from games.tenues import DEFAULT_VOTE_HOUR, TenuesGame, duration_label, next_occurrence, parse_hour
from permissions import is_organizer
from ui import send_ephemeral
from utils import discord_ts

log = logging.getLogger(__name__)
DENIED = "⛔ Réservé aux animateurs (rôle organisateur ou permission « Gérer le serveur »)."
VISIBLE = ("registration", "running", "finished")
NEEDED = {
    "view_channel": "Voir le salon",
    "send_messages": "Envoyer des messages",
    "embed_links": "Intégrer des liens",
    "attach_files": "Joindre des fichiers",
    "read_message_history": "Voir les anciens messages",
}


class TenuesCog(commands.Cog):
    tenues = app_commands.Group(name="tenues", description="Concours de tenues", guild_only=True)

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._resumed = False

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        """Après un redémarrage, relance le concours dont le gagnant a déjà choisi le thème."""
        if self._resumed:
            return
        self._resumed = True
        for guild in self.bot.guilds:
            try:
                await self.game.resume_pending(self.bot.engine, guild.id)  # type: ignore[attr-defined]
            except Exception:
                log.exception("Relance du concours de tenues impossible sur le serveur %s", guild.id)

    @property
    def game(self) -> TenuesGame:
        return self.bot.engine.games["tenues"]  # type: ignore[attr-defined]

    async def _organizer_or_deny(self, interaction: discord.Interaction) -> bool:
        config = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        if is_organizer(interaction.user, config):
            return True
        await send_ephemeral(interaction, DENIED)
        return False

    @tenues.command(name="lancer", description="Ouvrir un concours de tenues (animateurs)")
    @app_commands.describe(
        heure=f"Clôture des envois et ouverture du vote, par exemple : 21h ou minuit ({DEFAULT_VOTE_HOUR} par défaut)",
        theme="Thème du concours (par défaut : celui choisi par le dernier gagnant)",
        salon="Salon du concours (par défaut : celui du dernier concours)",
        duree_vote="Durée du vote en heures, par exemple : 4 (12 par défaut, 24 maximum)",
    )
    async def lancer(
        self,
        interaction: discord.Interaction,
        heure: str = DEFAULT_VOTE_HOUR,
        theme: Optional[app_commands.Range[str, 1, 100]] = None,
        salon: Optional[discord.TextChannel] = None,
        duree_vote: app_commands.Range[float, 0.1, 24.0] = 12.0,
    ) -> None:
        if not await self._organizer_or_deny(interaction):
            return
        db, engine = self.bot.db, self.bot.engine  # type: ignore[attr-defined]
        guild = interaction.guild
        assert guild is not None
        parsed = parse_hour(heure)
        if parsed is None:
            await send_ephemeral(interaction, "Heure non comprise. Écris-la comme ceci : `22h30`.")
            return
        theme = (theme or "").strip() or await self.game.next_theme(db, guild.id)
        channel = salon
        if channel is None:
            last = await self.game.last_channel_id(db, guild.id)
            channel = guild.get_channel(last) if last else None  # type: ignore[assignment]
            if channel is None:
                await send_ephemeral(interaction, "Précise le salon du concours avec l'option `salon` : "
                                                  "je le retiendrai pour les prochaines fois.")
                return
        perms = channel.permissions_for(guild.me)
        missing = [label for name, label in NEEDED.items() if not getattr(perms, name)]
        if missing:
            await send_ephemeral(interaction, f"Il me manque des permissions dans {channel.mention} : {', '.join(missing)}.")
            return
        error = await self.game.launch_error(db, guild.id, channel.id)
        if error:
            await send_ephemeral(interaction, error)
            return
        if not theme:
            await send_ephemeral(interaction, "Aucun thème choisi par le dernier gagnant : précise-le avec l'option `theme`.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        config = await db.get_config(guild.id)
        vote_at = next_occurrence(*parsed, config["timezone"], engine.clock())
        try:
            event = await engine.create_event(
                guild_id=guild.id, channel=channel, created_by=interaction.user.id, game_key=self.game.key,
                max_players=0, reward_amount=0, duration=round(duree_vote * 3600), registration_deadline=vote_at,
                extra_config={"theme": discord.utils.escape_markdown(theme), "vote_at": vote_at},
            )
        except discord.HTTPException:
            await interaction.followup.send("Impossible de publier l'annonce dans ce salon.", ephemeral=True)
            return
        await interaction.followup.send(
            f"✅ Concours **#{event['id']}** publié dans {channel.mention}, thème **{discord.utils.escape_markdown(theme)}**. Le vote s'ouvrira tout seul "
            f"{discord_ts(vote_at, 'f')} et durera {duration_label(event['config']['duration'])}.\n"
            f"Pour l'annuler : `/animation stop evenement:{event['id']}`.", ephemeral=True)

    @tenues.command(name="photos", description="Revoir les tenues déjà envoyées")
    async def photos(self, interaction: discord.Interaction) -> None:
        event = await self.game.latest(self.bot.db, interaction.guild_id, VISIBLE)  # type: ignore[attr-defined, arg-type]
        if event is None:
            await send_ephemeral(interaction, "Aucun concours de tenues pour le moment.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.game.show_photos(self.bot.engine, interaction, event)  # type: ignore[attr-defined]

    @tenues.command(name="retirer", description="Retirer la photo d'un membre du concours (animateurs)")
    @app_commands.describe(membre="Personne dont la photo doit être retirée")
    async def retirer(self, interaction: discord.Interaction, membre: discord.User) -> None:
        if not await self._organizer_or_deny(interaction):
            return
        db, engine = self.bot.db, self.bot.engine  # type: ignore[attr-defined]
        event = await self.game.latest(db, interaction.guild_id, VISIBLE)  # type: ignore[arg-type]
        if event is None:
            await send_ephemeral(interaction, "Aucun concours de tenues pour le moment.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        done = await self.game.remove_photo(engine, event["id"], membre.id)
        if done:
            await db.audit(interaction.guild_id, interaction.user.id, "tenues.remove",
                           f"{event['id']}:{membre.id}", engine.clock())
        await interaction.followup.send(
            f"🗑️ La photo de <@{membre.id}> est retirée du concours #{event['id']}." if done
            else f"<@{membre.id}> n'a pas de photo dans le concours #{event['id']}.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TenuesCog(bot))
