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


# ------------------------------------------------------------ Components V2
# Les messages sont composés comme des embeds (titre, description, champs, pied de page),
# puis convertis en une carte Components V2 au moment de l'envoi. Les boutons gardent
# leurs custom_id : AnimButton (persistant) fonctionne à l'identique dans la carte.
COMPONENTS_V2 = True
V2_TEXT_LIMIT = 4000  # total des textes d'un message Components V2
V2_COMPONENT_LIMIT = 40  # nombre total de composants (imbriqués compris)


def _shrink(texts: list[str], limit: int) -> list[str]:
    """Raccourcit le plus long bloc jusqu'à respecter la limite totale de caractères."""
    texts = list(texts)
    while sum(len(t) for t in texts) > limit:
        i = max(range(len(texts)), key=lambda k: len(texts[k]))
        excess = sum(len(t) for t in texts) - limit
        texts[i] = texts[i][: max(1, len(texts[i]) - excess - 1)].rstrip() + "…"
    return texts


def _button_rows(view: discord.ui.View | None) -> list[discord.ui.ActionRow]:
    """Regroupe les éléments d'une vue classique en rangées (5 de large au plus)."""
    if view is None:
        return []
    rows: dict[int, list] = {}
    current, width = 0, 0
    for item in view.children:
        w = getattr(item, "width", 1)
        if item.row is not None:
            rows.setdefault(item.row, []).append(item)
            continue
        if width + w > 5:
            current, width = current + 1, 0
        while current in rows and sum(getattr(i, "width", 1) for i in rows[current]) + w > 5:
            current += 1
        rows.setdefault(current, []).append(item)
        width += w
    result = []
    for key in sorted(rows):
        row = discord.ui.ActionRow()
        for item in rows[key]:
            row.add_item(item)
        result.append(row)
    return result


def to_layout(embed: discord.Embed, view: discord.ui.View | None = None) -> discord.ui.LayoutView:
    """Carte Components V2 équivalente à l'embed (et à ses boutons)."""
    ui = discord.ui
    head = []
    if embed.author and embed.author.name:
        head.append(f"-# {embed.author.name}")
    if embed.title:
        head.append(f"## {embed.title}")
    header = "\n".join(head)
    description = embed.description or ""
    fields = [f for f in embed.fields if (f.name or "").strip("\u200b ") or (f.value or "").strip("\u200b ")]
    field_texts = []
    group: list = []

    def flush() -> None:
        if group:
            field_texts.append("\n".join(f"**{f.name}** · {f.value}" if "\n" not in f.value
                                          else f"**{f.name}**\n{f.value}" for f in group))
            group.clear()

    for f in fields:
        if f.inline:
            group.append(f)
        else:
            flush()
            field_texts.append(f"**{f.name}**\n{f.value}")
    flush()
    footer = ""
    if embed.footer and embed.footer.text:
        footer = f"-# {embed.footer.text}"
    if embed.timestamp:
        footer = (footer + " · " if footer else "-# ") + discord_ts(embed.timestamp.timestamp(), "f")

    texts = _shrink([header, description, *field_texts, footer], V2_TEXT_LIMIT - 10)  # marge : sauts de ligne ajoutés
    header, description, footer = texts[0], texts[1], texts[-1]
    field_texts = texts[2:-1]

    container = ui.Container(accent_colour=embed.colour.value if embed.colour else None)
    top = "\n".join(t for t in (header, description) if t) or "\u200b"
    thumbnail = embed.thumbnail.url if embed.thumbnail else None
    if thumbnail:
        container.add_item(ui.Section(ui.TextDisplay(top), accessory=ui.Thumbnail(thumbnail)))
    else:
        container.add_item(ui.TextDisplay(top))
    if embed.image and embed.image.url:
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(embed.image.url)))
    for i, text in enumerate(field_texts):
        container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large if i == 0 else discord.SeparatorSpacing.small,
                                        visible=i == 0))
        container.add_item(ui.TextDisplay(text))
    if footer:
        container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        container.add_item(ui.TextDisplay(footer))
    for row in _button_rows(view):
        container.add_item(row)
    layout = ui.LayoutView(timeout=None)
    layout.add_item(container)
    layout.source_embed = embed  # type: ignore[attr-defined]  (tests : contenu d'origine)
    layout.source_view = view  # type: ignore[attr-defined]
    return layout


def v2_kwargs(kwargs: dict[str, Any], *, edit: bool = False) -> dict[str, Any]:
    """Remplace embed + view par une carte Components V2 (le reste des paramètres est conservé)."""
    if not COMPONENTS_V2 or kwargs.get("embed") is None:
        return kwargs
    out = dict(kwargs)
    embed = out.pop("embed")
    out["view"] = to_layout(embed, out.pop("view", None))
    if edit:
        out["embed"] = None  # un ancien message à embed devient une carte
    return out


def remove_button_rows(layout: discord.ui.LayoutView) -> discord.ui.LayoutView:
    """Retire les rangées de boutons d'une carte (fin de manche, annulation)."""
    def strip(parent) -> None:
        for child in list(parent.children):
            if isinstance(child, discord.ui.ActionRow):
                parent.remove_item(child)
            elif hasattr(child, "children"):
                strip(child)
    strip(layout)
    return layout


async def edit_card(message: Any, **kwargs: Any) -> None:
    """Modifie un message ; `view=None` seul sur une carte V2 retire uniquement les boutons."""
    if COMPONENTS_V2 and set(kwargs) == {"view"} and kwargs["view"] is None and hasattr(message, "fetch"):
        full = await message.fetch()
        flags = getattr(full, "flags", None)
        if flags is not None and getattr(flags, "components_v2", False):
            layout = discord.ui.LayoutView.from_message(full, timeout=None)
            await message.edit(view=remove_button_rows(layout))
            return
    await message.edit(**v2_kwargs(kwargs, edit=True))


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
        if content is None:
            kwargs = v2_kwargs(kwargs)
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
    """Barre de progression à dix segments, par exemple ▰▰▰▰▱▱▱▱▱▱ (proportion bornée entre 0 et 1)."""
    if total <= 0:
        return ""
    filled = round(size * max(0.0, min(value, total)) / total)
    return "▰" * filled + "▱" * (size - filled)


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
            when = discord_ts(event["next_deadline"], "R")
            start += (f"\nSans départ, annulation automatique **{when}**" if game.cancel_deadline(event)
                      else f"\nClôture des inscriptions **{when}**")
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
