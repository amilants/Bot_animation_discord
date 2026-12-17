"""Composants Discord partagés : bouton persistant, embeds et aides d'affichage."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord

from config import REWARDS_ENABLED
from utils import discord_ts, format_amount, month_label, month_start_ts

if TYPE_CHECKING:
    from database import Database

log = logging.getLogger(__name__)

# Palette Sunshine : couleur de la bordure latérale des embeds.
SUNSHINE = 0xFFB454  # menus, profil, classement, inscriptions
SUNSET = 0xE77C50  # partie en cours
TWILIGHT = 0x30233D  # accent secondaire
SUCCESS = 0x57B894  # victoire, confirmation
ERROR = 0xD96565  # défaite, erreur, action destructrice
NEUTRAL = 0x92939C  # annulation, expiration, égalité


def brand(embed: discord.Embed, module: str) -> discord.Embed:
    """En-tête commun « SUNSHINE • MODULE » au-dessus du titre."""
    embed.set_author(name=f"SUNSHINE • {module.upper()}"[:256])
    return embed


STATUS_LABELS = {
    "draft": "📝 Brouillon",
    "registration": "🟢 Inscriptions ouvertes",
    "running": "🎮 En cours",
    "finished": "🏁 Terminée",
    "cancelled": "❌ Annulée",
}
STATUS_COLORS = {
    "draft": NEUTRAL,
    "registration": SUNSHINE,
    "running": SUNSET,
    "finished": SUCCESS,
    "cancelled": NEUTRAL,
}
REWARD_LABELS = {
    "pending": "⏳ En attente de versement",
    "paid": "✅ Versé",
    "cancelled": "❌ Annulé",
}
MEDALS = ["🥇", "🥈", "🥉"]


def medal(index: int) -> str:
    return MEDALS[index] if index < len(MEDALS) else f"`{index + 1}.`"


async def send_ephemeral(
    interaction: discord.Interaction, content: str | None = None, *, embed: discord.Embed | None = None
) -> None:
    """Répond en privé, que l'interaction ait déjà été acquittée ou non."""
    kwargs: dict[str, Any] = {"ephemeral": True}
    if content is not None:
        kwargs["content"] = content
    if embed is not None:
        kwargs["embed"] = embed
    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)


def stop_view(view: discord.ui.View | None) -> None:
    """Les boutons sont gérés par AnimButton (persistant) : inutile de garder la vue en mémoire."""
    if view is not None:
        view.stop()


class AnimButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"anim:(?P<event_id>[0-9]+):(?P<action>[a-z_]+):(?P<arg>[A-Za-z0-9_-]{0,40})",
):
    """Bouton à identifiant stable « anim:<événement>:<action>:<argument> ».

    Enregistré une fois au démarrage (bot.add_dynamic_items) : les boutons des
    anciens messages restent fonctionnels après un redémarrage du bot.
    """

    def __init__(
        self,
        event_id: int,
        action: str,
        arg: str = "",
        *,
        label: str | None = None,
        emoji: str | None = None,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        disabled: bool = False,
        row: int | None = None,
    ) -> None:
        super().__init__(
            discord.ui.Button(
                style=style,
                label=label,
                emoji=emoji,
                disabled=disabled,
                row=row,
                custom_id=f"anim:{event_id}:{action}:{arg}",
            )
        )
        self.event_id = event_id
        self.action = action
        self.arg = arg

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):  # type: ignore[override]
        return cls(int(match["event_id"]), match["action"], match["arg"])

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        engine = getattr(interaction.client, "engine", None)
        if engine is None:
            await send_ephemeral(interaction, "Le bot démarre, réessaie dans un instant.")
            return
        try:
            await engine.handle_component(interaction, self.event_id, self.action, self.arg)
        except discord.NotFound as exc:
            if exc.code != 10062:
                raise
            # Interaction expirée (réponse trop tardive) : le joueur peut simplement recliquer.
            log.warning("Clic expiré sur %s (réponse au-delà de 3 s)", self.item.custom_id)
        except Exception:
            log.exception("Erreur sur le bouton %s", self.item.custom_id)
            try:
                await send_ephemeral(interaction, "Une erreur est survenue. Réessaie ou préviens un organisateur.")
            except discord.HTTPException:
                pass


def progress_bar(value: float, total: float, size: int = 10) -> str:
    """Barre de progression à dix segments, par exemple ■■■■□□□□□□ (proportion bornée entre 0 et 1)."""
    if total <= 0:
        return ""
    filled = round(size * max(0.0, min(value, total)) / total)
    return "■" * filled + "□" * (size - filled)


def mention_list(user_ids: list[int], limit: int = 20, sep: str = " · ") -> str:
    shown = sep.join(f"<@{uid}>" for uid in user_ids[:limit])
    if len(user_ids) > limit:
        shown += f" et {len(user_ids) - limit} autre(s)"
    return shown


def reward_text(event: dict) -> str:
    if event["reward_amount"] > 0:
        return f"**{format_amount(event['reward_amount'])} {event['reward_currency']}**\npar gagnant"
    return "✨ XP et gloire"


STATUS_TITLES = {
    "draft": "Brouillon",
    "registration": "Inscriptions ouvertes",
    "running": "Partie en cours",
    "finished": "Partie terminée",
    "cancelled": "Partie annulée",
}
STATUS_INTROS = {
    "registration": "Clique sur **Participer** pour rejoindre la partie.",
    "running": "Suis le jeu dans les messages ci-dessous.",
    "finished": "Les résultats sont juste en dessous. Merci d'avoir joué !",
    "cancelled": "Aucun gain n'a été attribué.",
}


def announcement_embed(event: dict, game: Any, participants: list[int]) -> discord.Embed:
    status = event["status"]
    active = status in ("registration", "running")
    count, max_players = len(participants), event["max_players"]

    embed = discord.Embed(
        title=f"{game.emoji} {game.name}",
        description=(
            f"**{STATUS_TITLES.get(status, status)}**\n{game.short}\n\n"
            f"{STATUS_INTROS.get(status, '')}\nLancée par <@{event['created_by']}>"
        ),
        color=STATUS_COLORS.get(status, NEUTRAL),
    )
    brand(embed, f"Animation #{event['id']}")

    if max_players:
        players = f"**{count} / {max_players}**\n{progress_bar(count, max_players)}"
    else:
        players = f"**{count}** inscrit{'s' if count > 1 else ''}"
    embed.add_field(name="Participants", value=players)
    embed.add_field(name="Format", value=game.describe_config(event["config"]))
    if REWARDS_ENABLED:
        embed.add_field(name="Récompense", value=reward_text(event))

    if status == "registration":
        start = (
            f"Dès que les **{max_players} places** sont prises, ou au signal du lanceur."
            if max_players else "Au signal du lanceur de l'animation."
        )
        if event.get("next_deadline"):
            start += f"\nClôture des inscriptions **{discord_ts(event['next_deadline'], 'R')}**"
        embed.add_field(name="Départ", value=start, inline=False)
    if participants:
        embed.add_field(name="Joueurs inscrits", value=mention_list(participants)[:1024], inline=False)

    footer = "Participation volontaire · Points sans valeur réelle"
    if event["reward_amount"] > 0:
        footer = "Récompense versée manuellement par un organisateur · Participation volontaire"
    embed.set_footer(text=footer)
    return embed


def announcement_view(event: dict) -> discord.ui.View:
    status = event["status"]
    eid = event["id"]
    is_open = status == "registration"
    closed = status in ("finished", "cancelled")
    view = discord.ui.View(timeout=None)
    view.add_item(AnimButton(eid, "join", label="Participer", emoji="✅",
                             style=discord.ButtonStyle.success, disabled=not is_open))
    view.add_item(AnimButton(eid, "leave", label="Quitter", emoji="🚪",
                             style=discord.ButtonStyle.danger, disabled=not is_open))
    view.add_item(AnimButton(eid, "rules", label="Règles", emoji="📜", disabled=closed))
    view.add_item(AnimButton(eid, "ranking", label="Classement", emoji="🏆", disabled=closed))
    view.add_item(AnimButton(eid, "start", label="Démarrer", emoji="🚀",
                             style=discord.ButtonStyle.primary, disabled=not is_open))
    return view


async def leaderboard_embed(db: "Database", guild_id: int, period: str, tz_name: str) -> discord.Embed:
    if period == "global":
        rows = await db.leaderboard_global(guild_id)
        title, subtitle = "Le classement général", "Depuis le tout début"
    else:
        rows = await db.leaderboard_since(guild_id, month_start_ts(tz_name))
        title, subtitle = "Le classement du mois", month_label(tz_name).capitalize()

    def wins(n: int) -> str:
        return f"{n} victoire{'s' if n > 1 else ''}"

    if not rows:
        body = "Personne n'a encore marqué de points.\nLance une animation et prends la tête !"
    else:
        lines = [
            f"{medal(i)} <@{row['user_id']}> · **{format_amount(row['xp'])} XP** · {wins(row['wins'])}"
            for i, row in enumerate(rows)
        ]
        body = "\n".join(lines)
    embed = discord.Embed(title=title, description=f"{subtitle}\n\n{body}", color=SUNSHINE)
    brand(embed, "Classement")
    embed.set_footer(text="+10 XP par partie · +50 XP par victoire · /profil pour ta progression")
    return embed
