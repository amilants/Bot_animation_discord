"""Commandes : /jeux, /participer et le groupe /animation (organisateurs)."""
from __future__ import annotations

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import DISABLED_GAMES, REWARDS_ENABLED, XP_PARTICIPATION, XP_PER_LEVEL, XP_WIN
from database import ACTIVE_STATUSES
from games import GAME_CLASSES
from permissions import START_DENIED, can_start, is_organizer
from ui import STATUS_LABELS, SUNSHINE, brand, send_ephemeral, v2_kwargs

GAME_CHOICES = [
    app_commands.Choice(name=cls.name, value=cls.key) for cls in GAME_CLASSES
    if cls.key not in DISABLED_GAMES and cls.command == "/animation lancer"  # sinon : commande propre au jeu
]
UPCOMING = (
    "Qui suis-je ?, Dernier survivant, Contrat mystère, Bingo RP, Mallette disparue, "
    "Le traître, Assassin secret, Marché noir, Fashion Week, Awards et événements saisonniers."
)
DENIED = "⛔ Réservé aux organisateurs (rôle organisateur ou permission « Gérer le serveur »)."


def _event_label(bot, event: dict) -> str:
    game = bot.engine.games.get(event["game_type"])
    name = game.name if game else event["game_type"]
    return f"#{event['id']} · {name} · {STATUS_LABELS.get(event['status'], event['status'])}"


async def _autocomplete(interaction: discord.Interaction, current: str, statuses: tuple[str, ...]):
    bot = interaction.client
    events = await bot.db.list_events(interaction.guild_id, statuses)  # type: ignore[attr-defined]
    choices = []
    for event in events:
        label = _event_label(bot, event)
        if current and current.lower() not in label.lower():
            continue
        choices.append(app_commands.Choice(name=label[:100], value=event["id"]))
    return choices[:25]


async def active_events_autocomplete(interaction: discord.Interaction, current: str):
    return await _autocomplete(interaction, current, ACTIVE_STATUSES)


async def open_events_autocomplete(interaction: discord.Interaction, current: str):
    return await _autocomplete(interaction, current, ("registration",))


class GamesCog(commands.Cog):
    animation = app_commands.Group(
        name="animation", description="Lancer et gérer les animations", guild_only=True
    )

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _organizer_or_deny(self, interaction: discord.Interaction) -> bool:
        config = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        if is_organizer(interaction.user, config):
            return True
        await send_ephemeral(interaction, DENIED)
        return False

    async def _get_guild_event(self, interaction: discord.Interaction, event_id: int) -> dict | None:
        event = await self.bot.db.get_event(event_id)  # type: ignore[attr-defined]
        if event is None or event["guild_id"] != interaction.guild_id:
            await send_ephemeral(interaction, f"Aucune animation #{event_id} sur ce serveur.")
            return None
        return event

    # ------------------------------------------------------------------ /jeux
    @app_commands.command(name="jeux", description="Afficher les jeux disponibles")
    @app_commands.guild_only()
    async def jeux(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="À quoi jouons-nous ?",
            description=(
                "Lance une partie avec **`/animation lancer`**, puis rejoins-la avec **Participer**.\n"
                "Suis ta progression avec `/profil` et grimpe au `/classement`."
            ),
            color=SUNSHINE,
        )
        brand(embed, "Game center")
        for game in self.bot.engine.games.values():  # type: ignore[attr-defined]
            if game.key in DISABLED_GAMES:
                continue
            embed.add_field(
                name=f"{game.emoji} {game.name}",
                value=f"{game.short}\n*{game.describe_config(game.build_config(None))}*"
                      + (f"\n`{game.command}`" if game.command != "/animation lancer" else ""),
                inline=False,
            )
        paused = [g for g in self.bot.engine.games.values() if g.key in DISABLED_GAMES]  # type: ignore[attr-defined]
        if paused:
            embed.add_field(name="Temporairement indisponible",
                            value=" · ".join(f"{g.emoji} {g.name}" for g in paused), inline=False)
        embed.add_field(name="Bientôt", value=f"*{UPCOMING}*", inline=False)
        embed.set_footer(text="Jeux fictifs et volontaires · Les points n'ont aucune valeur réelle")
        await send_ephemeral(interaction, embed=embed)

    # ---------------------------------------------------------- /presentation
    def _presentation_embed(self, guild: discord.Guild) -> discord.Embed:
        bot_user = self.bot.user
        name = guild.me.display_name if guild.me else (bot_user.name if bot_user else "le bot")
        games = [g for g in self.bot.engine.games.values() if g.key not in DISABLED_GAMES]  # type: ignore[attr-defined]
        embed = discord.Embed(
            title=f"Bienvenue sur {discord.utils.escape_markdown(name)} !",
            description=(
                "Le bot des animations de la communauté.\n"
                "Quiz, duels, rébus… Joue avec les autres membres, gagne de l'XP "
                "et grimpe au classement !"
                + (" Remporte aussi des récompenses lors des animations spéciales." if REWARDS_ENABLED else "")
            ),
            color=SUNSHINE,
        )
        brand(embed, "Bienvenue")
        if bot_user:
            embed.set_thumbnail(url=bot_user.display_avatar.url)
        embed.add_field(
            name="Les jeux",
            value="\n".join(f"{g.emoji} **{g.name}** · {g.short}" for g in games)[:1024],
            inline=False,
        )
        embed.add_field(
            name="Comment jouer ?",
            value=(
                "**1.** Une annonce apparaît : clique sur **Participer**\n"
                "**2.** La partie démarre quand c'est complet ou au signal du lanceur\n"
                "**3.** Réponds avec les boutons, vite et bien !\n"
                "Tu peux aussi lancer ta propre partie avec `/animation lancer`."
            ),
            inline=False,
        )
        embed.add_field(
            name="Progression",
            value=f"**+{XP_PARTICIPATION} XP** par partie\n**+{XP_WIN} XP** par victoire\nUn niveau tous les {XP_PER_LEVEL} XP",
        )
        if REWARDS_ENABLED:
            embed.add_field(
                name="Récompenses",
                value="Certaines animations offrent des gains, versés par les organisateurs après la partie.",
            )
        embed.add_field(
            name="Commandes utiles",
            value=(
                "`/jeux` · les animations disponibles\n"
                "`/participer` · rejoindre une partie\n"
                "`/profil` · ton niveau et tes victoires\n"
                "`/classement` · le top du mois"
                + ("\n`/recompenses` · tes gains" if REWARDS_ENABLED else "")
            ),
            inline=False,
        )
        embed.set_footer(text="Jeux fictifs et volontaires · Fair-play avant tout · Amusez-vous bien !")
        return embed

    @app_commands.command(name="presentation", description="Publier ici la carte de présentation pour les joueurs")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def presentation(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        assert guild is not None
        if not await self._organizer_or_deny(interaction):
            return
        channel = interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await send_ephemeral(interaction, "Utilise cette commande dans un salon textuel.")
            return
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            await send_ephemeral(interaction, "Je n'ai pas la permission d'écrire dans ce salon.")
            return
        await channel.send(**v2_kwargs({"embed": self._presentation_embed(guild)}))
        await send_ephemeral(interaction, "✅ Présentation publiée. Pense à l'épingler 📌")

    # ------------------------------------------------------------ /participer
    @app_commands.command(name="participer", description="Rejoindre une animation ouverte")
    @app_commands.describe(evenement="Numéro de l'animation (facultatif s'il n'y en a qu'une)")
    @app_commands.autocomplete(evenement=open_events_autocomplete)
    @app_commands.guild_only()
    async def participer(self, interaction: discord.Interaction, evenement: Optional[int] = None) -> None:
        engine = self.bot.engine  # type: ignore[attr-defined]
        if evenement is None:
            open_events = await self.bot.db.list_events(interaction.guild_id, ("registration",))  # type: ignore[attr-defined]
            if len(open_events) > 1:  # un concours de tenues ne gêne pas l'inscription à l'autre partie
                open_events = [e for e in open_events if e["game_type"] != "tenues"]
            if not open_events:
                await send_ephemeral(interaction, "Aucune animation n'a d'inscriptions ouvertes pour le moment.")
                return
            if len(open_events) > 1:
                listing = "\n".join(_event_label(self.bot, e) for e in open_events[:10])
                await send_ephemeral(interaction, f"Plusieurs animations sont ouvertes, précise le numéro :\n{listing}")
                return
            evenement = open_events[0]["id"]
        await engine.join(interaction, evenement)

    # ------------------------------------------------------ /animation lancer
    # Deux versions de la commande : l'option « recompense » n'existe que si les récompenses sont activées.
    if REWARDS_ENABLED:
        @animation.command(name="lancer", description="Ouvrir les inscriptions d'une nouvelle animation")
        @app_commands.describe(
            jeu="Jeu à lancer",
            places="Nombre de joueurs ; la partie démarre seule quand c'est complet (0 = illimité)",
            recompense="Récompense par gagnant, dans la monnaie du serveur (0 = XP uniquement)",
            duree="Durée d'une manche en secondes (défaut selon le jeu)",
        )
        @app_commands.choices(jeu=GAME_CHOICES)
        async def lancer(
            self,
            interaction: discord.Interaction,
            jeu: app_commands.Choice[str],
            places: app_commands.Range[int, 0, 1000] = 0,
            recompense: app_commands.Range[int, 0, 1_000_000_000] = 0,
            duree: Optional[app_commands.Range[int, 10, 600]] = None,
        ) -> None:
            await self._launch(interaction, jeu, places, recompense, duree)
    else:
        @animation.command(name="lancer", description="Ouvrir les inscriptions d'une nouvelle animation")
        @app_commands.describe(
            jeu="Jeu à lancer",
            places="Nombre de joueurs ; la partie démarre seule quand c'est complet (0 = illimité)",
            duree="Durée d'une manche en secondes (défaut selon le jeu)",
        )
        @app_commands.choices(jeu=GAME_CHOICES)
        async def lancer(
            self,
            interaction: discord.Interaction,
            jeu: app_commands.Choice[str],
            places: app_commands.Range[int, 0, 1000] = 0,
            duree: Optional[app_commands.Range[int, 10, 600]] = None,
        ) -> None:
            await self._launch(interaction, jeu, places, 0, duree)

    async def _launch(
        self,
        interaction: discord.Interaction,
        jeu: app_commands.Choice[str],
        places: int,
        recompense: int,
        duree: Optional[int],
    ) -> None:
        if jeu.value in DISABLED_GAMES:
            await send_ephemeral(interaction, "Ce jeu est temporairement indisponible.")
            return
        # Tout membre peut lancer une animation ; garde-fous pour les non-organisateurs.
        guild = interaction.guild
        assert guild is not None
        config = await self.bot.db.get_config(guild.id)  # type: ignore[attr-defined]
        if not is_organizer(interaction.user, config):
            if recompense > 0:
                await send_ephemeral(
                    interaction,
                    "Seuls les organisateurs peuvent mettre une récompense en jeu. "
                    "Relance sans l'option `recompense` : ta partie rapportera de l'XP.",
                )
                return
            active = await self.bot.db.list_events(guild.id, ACTIVE_STATUSES)  # type: ignore[attr-defined]
            mine = [e for e in active if e["created_by"] == interaction.user.id]
            if mine:
                await send_ephemeral(
                    interaction,
                    f"Tu as déjà une animation en cours (#{mine[0]['id']}). "
                    "Termine-la avant d'en lancer une autre.",
                )
                return
        channel =guild.get_channel(config["channel_id"]) if config["channel_id"] else interaction.channel
        if channel is None:
            await send_ephemeral(interaction, "Le salon d'animation configuré n'existe plus. Utilise `/config salon`.")
            return
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await send_ephemeral(interaction, "Lance l'animation depuis un salon textuel, ou configure `/config salon`.")
            return
        perms = channel.permissions_for(guild.me)
        can_send = perms.send_messages_in_threads if isinstance(channel, discord.Thread) else perms.send_messages
        if not (perms.view_channel and can_send and perms.embed_links):
            await send_ephemeral(
                interaction,
                f"Je n'ai pas les permissions nécessaires dans {channel.mention} : "
                "voir le salon, envoyer des messages et intégrer des liens.",
            )
            return

        error = await self.bot.engine.games[jeu.value].launch_error(  # type: ignore[attr-defined]
            self.bot.db, guild.id, channel.id)  # type: ignore[attr-defined]
        if error:
            await send_ephemeral(interaction, error)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            event = await self.bot.engine.create_event(  # type: ignore[attr-defined]
                guild_id=guild.id,
                channel=channel,
                created_by=interaction.user.id,
                game_key=jeu.value,
                max_players=places,
                reward_amount=recompense,
                duration=duree,
            )
        except discord.HTTPException:
            await interaction.followup.send("Impossible de publier l'annonce dans ce salon.", ephemeral=True)
            return
        await interaction.followup.send(
            f"✅ Animation **#{event['id']}** ({jeu.name}) publiée dans {channel.mention}. "
            "Les inscriptions sont ouvertes.\n"
            f"Quand tu veux lancer la partie : bouton **🚀 Démarrer** sur l'annonce, "
            f"ou `/animation demarrer evenement:{event['id']}`.",
            ephemeral=True,
        )

    # ---------------------------------------------------- /animation demarrer
    @animation.command(name="demarrer", description="Clore les inscriptions et démarrer la partie")
    @app_commands.describe(evenement="Animation à démarrer")
    @app_commands.autocomplete(evenement=open_events_autocomplete)
    async def demarrer(self, interaction: discord.Interaction, evenement: int) -> None:
        event = await self._get_guild_event(interaction, evenement)
        if event is None:
            return
        config = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        if not can_start(interaction.user, event, config):
            await send_ephemeral(interaction, START_DENIED)
            return
        if event["status"] != "registration":
            await send_ephemeral(interaction, f"L'animation #{evenement} n'est pas en phase d'inscription.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        status = await self.bot.engine.start_now(evenement)  # type: ignore[attr-defined]
        await self.bot.db.audit(interaction.guild_id, interaction.user.id, "event.start", str(evenement),  # type: ignore[attr-defined]
                                self.bot.engine.clock())  # type: ignore[attr-defined]
        messages = {
            "running": f"🎮 L'animation #{evenement} a démarré.",
            "empty": f"Personne n'est encore inscrit à l'animation #{evenement} : les inscriptions restent ouvertes.",
            "cancelled": f"L'animation #{evenement} n'a pas pu démarrer et a été annulée.",
        }
        await interaction.followup.send(messages.get(status or "", "Rien à démarrer."), ephemeral=True)

    # -------------------------------------------------------- /animation stop
    @animation.command(name="stop", description="Arrêter et annuler une animation (aucun gain attribué)")
    @app_commands.describe(evenement="Animation à annuler", raison="Raison affichée aux joueurs")
    @app_commands.autocomplete(evenement=active_events_autocomplete)
    async def stop(self, interaction: discord.Interaction, evenement: int,
                   raison: Optional[app_commands.Range[str, 1, 200]] = None) -> None:
        if not await self._organizer_or_deny(interaction):
            return
        event = await self._get_guild_event(interaction, evenement)
        if event is None:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ok = await self.bot.engine.cancel(  # type: ignore[attr-defined]
            evenement, actor_id=interaction.user.id,
            reason=f"Annulée par un organisateur. {raison or ''}".strip(),
        )
        await interaction.followup.send(
            f"L'animation #{evenement} est annulée." if ok else f"L'animation #{evenement} n'est plus active.",
            ephemeral=True,
        )

    # ------------------------------------------------------- /animation liste
    @animation.command(name="liste", description="Lister les animations en cours sur le serveur")
    async def liste(self, interaction: discord.Interaction) -> None:
        events = await self.bot.db.list_events(interaction.guild_id, ACTIVE_STATUSES)  # type: ignore[attr-defined]
        if not events:
            await send_ephemeral(interaction, "Aucune animation active.")
            return
        lines = []
        for event in events[:20]:
            count = await self.bot.db.count_participants(event["id"])  # type: ignore[attr-defined]
            lines.append(f"{_event_label(self.bot, event)} · {count} joueur(s) · <#{event['channel_id']}>")
        embed = discord.Embed(title="Animations actives", description="\n".join(lines), color=SUNSHINE)
        brand(embed, "Animations")
        await send_ephemeral(interaction, embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GamesCog(bot))
