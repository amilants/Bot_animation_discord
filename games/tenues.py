"""Concours de tenues : envoi des photos, puis vote automatique à l'heure prévue.

- Pendant l'état « registration », chacun envoie sa photo (bouton + formulaire). Elle est
  republiée par le bot dans le salon du concours : c'est cette copie qui fait foi.
- L'échéance des inscriptions est l'heure du vote : le moteur appelle alors `start()`.
- Vote ouvert à tous les membres, une voix chacun, jamais pour soi, et public.

Les photos sont notées dans la table `submissions` (manche 0) : identifiant du message et nom
affiché. Les liens d'images Discord expirent : ils sont relus dans le message à chaque affichage.
"""
from __future__ import annotations

import io
import json
import logging
import math
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord

from database import ACTIVE_STATUSES
from games.base import TOO_LATE, Game, GameContext, GameResult
from ui import (
    NEUTRAL,
    STATUS_COLORS,
    SUCCESS,
    SUNSET,
    SUNSHINE,
    AnimButton,
    brand,
    medal,
    mention_list,
    send_ephemeral,
    v2_kwargs,
)
from utils import discord_ts, get_zone

if TYPE_CHECKING:
    from database import Database
    from games.engine import Engine

log = logging.getLogger(__name__)

IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # limite d'envoi d'un bot sur un serveur sans boost
MAX_PLAYERS = 100  # quatre menus de 25 noms au plus pour voter
PAGE_SIZE = 5
THEME_ROUND = 1  # manche de `submissions` où est noté le thème choisi par le gagnant
DEFAULT_VOTE_HOUR = "22h30"  # clôture des envois et ouverture du vote
MAX_MESSAGE = 300  # message facultatif joint à la photo
CLOSED = "⏱️ Les envois sont fermés : le concours n'accepte plus de photo."

_HOUR = re.compile(r"^\s*(\d{1,2})\s*(?:[hH:]\s*(\d{2})?)?\s*$")


# ------------------------------------------------------------ fonctions pures
def parse_hour(text: str) -> tuple[int, int] | None:
    """« 22h30 », « 22:30 », « 22h », « 22 », « minuit » ou « midi » → (heure, minute)."""
    text = {"minuit": "0h", "midi": "12h"}.get(text.strip().lower(), text)
    match = _HOUR.match(text)
    if not match:
        return None
    hour, minute = int(match[1]), int(match[2] or 0)
    return (hour, minute) if hour < 24 and minute < 60 else None


def next_occurrence(hour: int, minute: int, tz_name: str | None, now: float) -> float:
    """Prochain passage à cette heure dans le fuseau du serveur (aujourd'hui, sinon demain)."""
    local = datetime.fromtimestamp(now, get_zone(tz_name))
    target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target.timestamp() <= now:
        target += timedelta(days=1)  # heure locale conservée, même au changement d'heure
    return target.timestamp()


def duration_label(seconds: int) -> str:
    """5400 → « 1 h 30 », 14400 → « 4 h », 900 → « 15 min »."""
    hours, minutes = divmod(int(seconds) // 60, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes:02d}" if minutes else f"{hours} h"


def tally(entry_ids: list[int], votes: dict[str, int]) -> dict[int, list[int]]:
    """Tenue → liste de ses votants, de la plus à la moins choisie."""
    result: dict[int, list[int]] = {uid: [] for uid in entry_ids}
    for voter, target in votes.items():
        if target in result:
            result[target].append(int(voter))
    return dict(sorted(result.items(), key=lambda item: -len(item[1])))


def votes_label(n: int) -> str:
    return f"{n} vote{'s' if n > 1 else ''}"


def message_image(message: Any) -> Any | None:
    """Image d'un message du bot (pièce jointe classique ou galerie Components V2)."""
    if getattr(message, "attachments", None):
        return message.attachments[0]

    def walk(components: Any) -> Any | None:
        for component in components or []:
            for item in getattr(component, "items", None) or []:
                if getattr(item, "media", None):
                    return item.media
            found = walk(getattr(component, "children", None))
            if found:
                return found
        return None

    return walk(getattr(message, "components", None))


# ------------------------------------------------------------------ interface
class PhotoModal(discord.ui.Modal, title="Ma tenue"):
    def __init__(self, game: "TenuesGame", event_id: int, message: str = "") -> None:
        super().__init__()
        self.game, self.event_id = game, event_id
        self.upload = discord.ui.FileUpload(min_values=1, max_values=1, required=True)
        self.add_item(discord.ui.Label(
            text="Ta photo", component=self.upload,
            description="PNG, JPG, WEBP ou GIF, 10 Mo maximum. Publiée avec ton nom."))
        self.message = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False,
                                            max_length=MAX_MESSAGE, default=message or None)
        self.add_item(discord.ui.Label(text="Ton message (facultatif)", component=self.message,
                                       description="Affiché avec ta photo."))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        if not self.upload.values:
            await send_ephemeral(interaction, "Aucune photo reçue, réessaie.")
            return
        engine = interaction.client.engine  # type: ignore[attr-defined]
        await self.game.submit(engine, interaction, self.event_id, self.upload.values[0], self.message.value)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.error("Envoi de tenue impossible (animation #%s)", self.event_id, exc_info=error)
        try:
            await send_ephemeral(interaction, "Ta photo n'a pas pu être publiée. Réessaie ou préviens un animateur.")
        except discord.HTTPException:
            pass


class ThemeModal(discord.ui.Modal, title="Thème du prochain concours"):
    def __init__(self, game: "TenuesGame", event_id: int, message_id: int | None) -> None:
        super().__init__()
        self.game, self.event_id, self.message_id = game, event_id, message_id
        self.theme = discord.ui.TextInput(placeholder="Par exemple : Années 80", max_length=100)
        self.add_item(discord.ui.Label(text="Ton thème", component=self.theme))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await self.game.choose_theme(interaction.client.engine, interaction, self.event_id,  # type: ignore[attr-defined]
                                     self.theme.value, self.message_id)


class VoteSelect(discord.ui.Select):
    def __init__(self, game: "TenuesGame", event_id: int, options: list[discord.SelectOption],
                 placeholder: str) -> None:
        super().__init__(placeholder=placeholder, options=options)
        self.game, self.event_id = game, event_id

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        await interaction.response.defer(ephemeral=True)
        target = int(self.values[0])
        await interaction.client.engine.run_game_action(  # type: ignore[attr-defined]
            interaction, self.event_id, lambda ctx: self.game.record_vote(ctx, interaction, target))


class TenuesGame(Game):
    key = "tenues"
    name = "Concours de tenues"
    emoji = "👗"
    color = SUNSET
    command = "/tenues lancer"
    gives_xp = False
    registration_timeout = None  # les envois durent jusqu'à l'heure du vote
    short = "Envoie la photo de ta tenue, puis vote pour ta préférée."
    rules = (
        "**1.** Clique sur **Envoyer ma tenue** et choisis ta photo : elle est publiée avec ton nom, et un message si tu veux.\n"
        "**2.** Une seule photo par personne. Tu peux la remplacer ou la retirer jusqu'au vote.\n"
        "**3.** À l'heure annoncée, le vote s'ouvre tout seul, pour tout le monde, même sans avoir participé.\n"
        "**4.** Une voix chacun, pas pour soi-même, modifiable jusqu'à la fin. **Les votes sont publics.**\n"
        "**5.** La tenue la plus choisie gagne ; en cas d'égalité, la victoire est partagée.\n"
        "**6.** Le gagnant choisit le thème du concours suivant, qui s'ouvre aussitôt (à égalité : le premier qui le propose)."
    )
    min_players = 2
    default_places = MAX_PLAYERS
    max_places = MAX_PLAYERS
    default_duration = 12 * 60 * 60  # durée du vote
    min_duration = 5 * 60
    max_duration = 24 * 60 * 60
    modal_actions = frozenset({"tenue_envoyer", "tenue_theme"})
    anytime_actions = frozenset({"tenue_envoyer", "tenue_photos", "tenue_theme"})

    def describe_config(self, config: dict) -> str:
        return f"Vote de {duration_label(config.get('duration', self.default_duration))}, ouvert à tous"

    async def launch_error(self, db: "Database", guild_id: int, channel_id: int) -> str | None:
        event = await self.latest(db, guild_id, ACTIVE_STATUSES)
        if event:
            return f"Un concours de tenues est déjà en cours (#{event['id']}) dans <#{event['channel_id']}>."
        return None

    async def join_error(self, db: "Database", event: dict, user_id: int) -> str | None:
        return "Pour participer au concours, clique sur **Envoyer ma tenue** sous son annonce."

    # -------------------------------------------------------------- lectures
    async def latest(self, db: "Database", guild_id: int, statuses: tuple[str, ...]) -> dict | None:
        marks = ",".join("?" * len(statuses))
        row = await db.fetchone(
            f"SELECT id FROM events WHERE guild_id = ? AND game_type = ? AND status IN ({marks}) "
            "ORDER BY id DESC LIMIT 1", (guild_id, self.key, *statuses))
        return await db.get_event(row["id"]) if row else None

    async def last_channel_id(self, db: "Database", guild_id: int) -> int | None:
        """Salon du dernier concours : réutilisé quand l'animateur n'en précise pas."""
        event = await self.latest(db, guild_id, ("registration", "running", "finished", "cancelled"))
        return event["channel_id"] if event else None

    async def entries(self, db: "Database", event_id: int) -> list[dict]:
        """Tenues en lice : [{uid, name, message_id, text}], dans l'ordre d'envoi."""
        members = set(await db.participant_ids(event_id))
        return [{"uid": row["user_id"], **json.loads(row["answer"])}
                for row in await db.submissions(event_id, 0) if row["user_id"] in members]

    @staticmethod
    def _quote(text: str) -> str:
        return f"\n> {text}" if text else ""

    @staticmethod
    def photo_link(event: dict, entry: dict) -> str:
        return (f"[voir la photo](https://discord.com/channels/{event['guild_id']}/{event['channel_id']}"
                f"/{entry['message_id']})")

    # --------------------------------------------------------------- annonce
    def announcement(self, event: dict, participants: list[int]) -> tuple[discord.Embed, discord.ui.View]:
        status, eid, config = event["status"], event["id"], event["config"]
        vote_at = config.get("vote_at", 0)
        intros = {
            "registration": (
                "Clique sur **Envoyer ma tenue** pour participer : tout le monde peut jouer !\n"
                f"Le vote s'ouvre automatiquement {discord_ts(vote_at, 'f')} ({discord_ts(vote_at, 'R')})."
            ),
            "running": "Les envois sont fermés, **le vote est ouvert** plus bas dans le salon.",
            "finished": "Le concours est terminé : les résultats sont plus bas dans le salon.",
            "cancelled": "Le concours a été annulé.",
        }
        embed = discord.Embed(
            title=f"{self.emoji} {config.get('theme') or self.name}",
            description=f"{intros.get(status, '')}\n\nLancé par <@{event['created_by']}>",
            color=STATUS_COLORS.get(status, NEUTRAL),
        )
        brand(embed, f"{self.name} #{eid}")
        embed.add_field(name="Tenues envoyées", value=f"**{len(participants)}**")
        embed.add_field(name="Format", value=self.describe_config(config))
        if participants:
            embed.add_field(name="Participants", value=mention_list(participants)[:1024], inline=False)
        embed.set_footer(text="Photos et votes publics · /tenues photos pour revoir les tenues")

        is_open = status == "registration"
        view = discord.ui.View(timeout=None)
        view.add_item(AnimButton(eid, "tenue_envoyer", label="Envoyer ma tenue", emoji="📸",
                                 style=discord.ButtonStyle.success, disabled=not is_open))
        view.add_item(AnimButton(eid, "tenue_photos", label="Voir les tenues", emoji="🖼️",
                                 disabled=status == "cancelled"))
        view.add_item(AnimButton(eid, "leave", label="Retirer ma tenue", emoji="🚪",
                                 style=discord.ButtonStyle.danger, disabled=not is_open))
        view.add_item(AnimButton(eid, "rules", label="Règles", emoji="📜"))
        view.add_item(AnimButton(eid, "start", label="Ouvrir le vote", emoji="🗳️",
                                 style=discord.ButtonStyle.primary, disabled=not is_open))
        return embed, view

    # ---------------------------------------------------------------- photos
    async def on_anytime_action(self, engine: "Engine", interaction: discord.Interaction, event: dict,
                                action: str, arg: str) -> None:
        if action == "tenue_photos":
            await self.show_photos(engine, interaction, event, arg)
        elif action == "tenue_theme":
            error = await self._theme_error(engine.db, event, interaction.user.id)
            if error:
                await send_ephemeral(interaction, error)
                return
            message = getattr(interaction, "message", None)
            await interaction.response.send_modal(ThemeModal(self, event["id"], message.id if message else None))
        elif event["status"] != "registration":
            await send_ephemeral(interaction, CLOSED)
        else:
            old = await engine.db.get_submission(event["id"], interaction.user.id, 0)
            message = json.loads(old["answer"]).get("text", "") if old else ""  # repris si la photo est remplacée
            await interaction.response.send_modal(PhotoModal(self, event["id"], message))

    async def submit(self, engine: "Engine", interaction: discord.Interaction, event_id: int,
                     attachment: Any, text: str = "") -> None:
        """Publie la photo d'un membre et l'inscrit ; une nouvelle photo remplace la précédente."""
        extension = IMAGE_TYPES.get((attachment.content_type or "").split(";")[0].strip().lower())
        if extension is None:
            await send_ephemeral(interaction, "Ce fichier n'est pas une image acceptée : envoie un PNG, JPG, WEBP ou GIF.")
            return
        if attachment.size > MAX_IMAGE_BYTES:
            await send_ephemeral(interaction, "Ta photo est trop lourde : 10 Mo maximum.")
            return
        data = await attachment.read()
        text = " ".join((text or "").split())[:MAX_MESSAGE]
        user = interaction.user
        name = getattr(user, "display_name", None) or str(user.id)
        async with engine.event_lock(event_id):
            event = await engine.db.get_event(event_id)
            now = engine.clock()
            if (event is None or event["guild_id"] != interaction.guild_id or event["status"] != "registration"
                    or (event["next_deadline"] or 0) <= now):
                await send_ephemeral(interaction, CLOSED)
                return
            joined = await engine.db.join_event(event_id, user.id, now)
            if joined not in ("joined", "already"):
                await send_ephemeral(interaction, "Le concours est complet." if joined == "full" else CLOSED)
                return
            old = await engine.db.get_submission(event_id, user.id, 0)
            embed = discord.Embed(description=f"La tenue de <@{user.id}>" + self._quote(text), color=SUNSHINE)
            brand(embed, event["config"].get("theme") or self.name)
            embed.set_image(url=f"attachment://tenue.{extension}")
            try:
                channel = await engine.get_channel(event["channel_id"])
                message = await channel.send(**v2_kwargs({
                    "embed": embed, "file": discord.File(io.BytesIO(data), filename=f"tenue.{extension}")}))
            except discord.HTTPException as exc:
                log.warning("Tenue non publiée (animation #%s) : %s", event_id, exc)
                if joined == "joined":
                    await engine.db.leave_event(event_id, user.id)
                await send_ephemeral(interaction, "Je n'ai pas pu publier ta photo. Préviens un animateur : il me faut "
                                                  "« Envoyer des messages » et « Joindre des fichiers » dans le salon.")
                return
            await engine.db.replace_submission(
                event_id, user.id, 0, json.dumps({"name": name[:80], "message_id": message.id, "text": text}), now)
            if old:
                await self._delete_photo(engine, event, json.loads(old["answer"])["message_id"])
        await send_ephemeral(interaction, "📸 Ta nouvelle photo remplace la précédente." if old else
                             f"📸 Ta tenue est publiée ! Le vote s'ouvre {discord_ts(event['next_deadline'], 'R')}.")
        await engine.refresh_announcement(event_id)

    async def _delete_photo(self, engine: "Engine", event: dict, message_id: int) -> None:
        try:
            channel = await engine.get_channel(event["channel_id"])
            await channel.get_partial_message(message_id).delete()
        except discord.HTTPException as exc:
            log.warning("Photo %s non supprimée : %s", message_id, exc)

    async def on_leave(self, engine: "Engine", event: dict, user_id: int) -> None:
        await self._forget(engine, event, user_id)

    async def _forget(self, engine: "Engine", event: dict, user_id: int) -> bool:
        row = await engine.db.get_submission(event["id"], user_id, 0)
        if row is None:
            return False
        await engine.db.delete_submission(event["id"], user_id, 0)
        await self._delete_photo(engine, event, json.loads(row["answer"])["message_id"])
        return True

    async def remove_photo(self, engine: "Engine", event_id: int, user_id: int) -> bool:
        """Retrait par un animateur, à tout moment : photo effacée et tenue hors concours."""
        async with engine.event_lock(event_id):
            event = await engine.db.get_event(event_id)
            if event is None or not await self._forget(engine, event, user_id):
                return False
            if event["status"] == "registration":
                await engine.db.leave_event(event_id, user_id)
            elif event["status"] == "running":
                # Les voix reçues sont annulées (ces votants peuvent revoter), la sienne aussi.
                ctx = engine.context(event)
                ctx.state["votes"] = {voter: target for voter, target in ctx.state["votes"].items()
                                      if target != user_id and voter != str(user_id)}
                await engine.db.save_state(event_id, ctx.state, ctx.state["deadline"])
                await self._refresh_vote(ctx)
        await engine.refresh_announcement(event_id)
        return True

    async def show_photos(self, engine: "Engine", interaction: discord.Interaction, event: dict,
                          arg: str = "") -> None:
        """Galerie privée, par pages. Un numéro de page remplace la galerie déjà affichée."""
        entries = await self.entries(engine.db, event["id"])
        if not entries:
            await send_ephemeral(interaction, "Aucune tenue n'a encore été envoyée.")
            return
        pages = math.ceil(len(entries) / PAGE_SIZE)
        page = min(int(arg), pages - 1) if arg.isdigit() else 0
        container = discord.ui.Container(accent_colour=SUNSHINE)
        container.add_item(discord.ui.TextDisplay(
            f"-# SUNSHINE • {self.name.upper()} #{event['id']}\n## {event['config'].get('theme') or self.name}\n"
            f"{len(entries)} tenue{'s' if len(entries) > 1 else ''} · page {page + 1}/{pages}"))
        channel = await engine.get_channel(event["channel_id"])
        for entry in entries[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
            image = None
            try:
                image = message_image(await channel.fetch_message(entry["message_id"]))
            except discord.HTTPException as exc:
                log.warning("Photo %s illisible : %s", entry["message_id"], exc)
            container.add_item(discord.ui.TextDisplay(
                f"**La tenue de <@{entry['uid']}>** · "
                + (self.photo_link(event, entry) if image else "*photo indisponible*")
                + self._quote(entry.get("text", ""))))
            if image:
                container.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(image.url)))
        if pages > 1:
            row = discord.ui.ActionRow()
            row.add_item(AnimButton(event["id"], "tenue_photos", str(max(0, page - 1)), label="Précédent",
                                    emoji="◀️", disabled=page == 0))
            row.add_item(AnimButton(event["id"], "tenue_photos", str(page + 1), label="Suivant",
                                    emoji="▶️", disabled=page == pages - 1))
            container.add_item(row)
        layout = discord.ui.LayoutView(timeout=None)
        layout.add_item(container)
        if arg:
            await interaction.edit_original_response(view=layout)
        else:
            await interaction.followup.send(view=layout, ephemeral=True)
        layout.stop()

    # ------------------------------------------------------------------ vote
    async def start(self, ctx: GameContext) -> GameResult | None:
        ctx.state["votes"] = {}
        ctx.set_deadline(ctx.config["duration"])
        embed, view = await self._vote_card(ctx)
        ctx.state["message_id"] = (await ctx.send(embed=embed, view=view)).id
        return None

    async def _vote_card(self, ctx: GameContext, *,
                         closed: bool = False) -> tuple[discord.Embed, discord.ui.View | None]:
        entries = {e["uid"]: e for e in await self.entries(ctx.db, ctx.event_id)}
        shown, size = [], 0
        ranking = tally(list(entries), ctx.state["votes"])
        for uid, voters in ranking.items():
            line = f"<@{uid}> · **{votes_label(len(voters))}** · {self.photo_link(ctx.event, entries[uid])}"
            if voters:
                line += f"\n-# Voix de {mention_list(voters, limit=10, sep=', ')}"
            size += len(line) + 1
            if size > 3000:  # omettre des lignes entières plutôt que couper au milieu d'un lien
                shown.append(f"… et {len(ranking) - len(shown)} autre(s) dans **Voir les tenues**")
                break
            shown.append(line)
        end = "Le vote est clos." if closed else f"Fin du vote {discord_ts(ctx.state['deadline'], 'R')}."
        embed = discord.Embed(
            title="🗳️ Quelle est ta tenue préférée ?",
            description=(f"**{ctx.config.get('theme') or self.name}**\n{end}\n"
                         "Ouvert à tout le monde : une voix chacun, pas pour soi-même.\n\n" + "\n".join(shown)),
            color=NEUTRAL if closed else SUNSET,
        )
        brand(embed, f"{self.name} #{ctx.event_id}")
        embed.set_footer(text=f"Votes exprimés : {len(ctx.state['votes'])} · Votes publics")
        if closed:
            return embed, None
        view = discord.ui.View(timeout=None)
        view.add_item(AnimButton(ctx.event_id, "tenue_voter", label="Voter", emoji="🗳️",
                                 style=discord.ButtonStyle.success))
        view.add_item(AnimButton(ctx.event_id, "tenue_photos", label="Voir les tenues", emoji="🖼️"))
        return embed, view

    async def _refresh_vote(self, ctx: GameContext, *, closed: bool = False) -> None:
        if ctx.state.get("message_id"):
            embed, view = await self._vote_card(ctx, closed=closed)
            await ctx.edit_message(ctx.state["message_id"], embed=embed, view=view)

    @staticmethod
    def _vote_error(ctx: GameContext) -> str | None:
        return TOO_LATE if ctx.now > ctx.state["deadline"] else None

    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        if action != "tenue_voter":
            await send_ephemeral(interaction, "Action inconnue.")
            return
        entries = await self.entries(ctx.db, ctx.event_id)
        error = self._vote_error(ctx)
        others = [e for e in entries if e["uid"] != interaction.user.id]
        if error or not others:
            await send_ephemeral(interaction, error or "Il n'y a pas d'autre tenue en lice.")
            return
        current = ctx.state["votes"].get(str(interaction.user.id))
        view = discord.ui.View(timeout=None)
        chunks = [others[i:i + 25] for i in range(0, len(others), 25)]
        for i, chunk in enumerate(chunks):
            options = [discord.SelectOption(label=e["name"], value=str(e["uid"]), emoji="👗",
                                            default=e["uid"] == current) for e in chunk]
            placeholder = "Choisis une tenue" + (f" ({i + 1}/{len(chunks)})" if len(chunks) > 1 else "")
            view.add_item(VoteSelect(self, ctx.event_id, options, placeholder))
        embed = discord.Embed(title="Ton vote", color=SUNSHINE,
                              description="Choisis la personne dont tu préfères la tenue. Ton vote sera **public** ; "
                                          "tu peux en changer jusqu'à la fin.")
        brand(embed, self.name)
        kwargs = v2_kwargs({"embed": embed, "view": view, "ephemeral": True})
        kwargs["view"].timeout = 900  # au-delà, l'interaction Discord a expiré : il suffit de recliquer
        await interaction.followup.send(**kwargs)

    async def record_vote(self, ctx: GameContext, interaction: discord.Interaction, target: int) -> None:
        entries = await self.entries(ctx.db, ctx.event_id)
        error = self._vote_error(ctx)
        if error is None and target == interaction.user.id:
            error = "Tu ne peux pas voter pour ta propre tenue."
        if error is None and target not in {e["uid"] for e in entries}:
            error = "Cette tenue n'est plus en lice."
        if error:
            await send_ephemeral(interaction, error)
            return
        ctx.state["votes"][str(interaction.user.id)] = target
        await self._refresh_vote(ctx)
        await send_ephemeral(interaction, f"🗳️ Vote enregistré pour la tenue de <@{target}>.")

    # ------------------------------------------------------------- résultats
    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        await self._refresh_vote(ctx, closed=True)
        entries = {e["uid"]: e for e in await self.entries(ctx.db, ctx.event_id)}
        ranking = tally(list(entries), ctx.state["votes"])
        best = max((len(v) for v in ranking.values()), default=0)
        winners = [uid for uid, voters in ranking.items() if best and len(voters) == best]
        lines, rank, previous = [], 0, None
        for i, (uid, voters) in enumerate(list(ranking.items())[:10]):
            if len(voters) != previous:  # même rang en cas d'égalité
                rank, previous = i, len(voters)
            if voters:
                lines.append(f"{medal(rank)} <@{uid}> · {votes_label(len(voters))} · "
                             f"{self.photo_link(ctx.event, entries[uid])}")
        for uid in winners[:3]:
            await self._show_winner(ctx, entries[uid])
        return GameResult(
            ranking=list(ranking), scores={uid: len(v) for uid, v in ranking.items()}, winners=winners,
            summary=f"**{ctx.config.get('theme') or self.name}**\n" + ("\n".join(lines) or "Personne n'a voté."),
            active=list(ranking),
        )

    # -------------------------------------------------------- thème suivant
    async def next_theme(self, db: "Database", guild_id: int) -> str | None:
        """Thème choisi par le gagnant du dernier concours, tant qu'un nouveau n'a pas été lancé."""
        event = await self.latest(db, guild_id, ("registration", "running", "finished"))
        rows = await db.submissions(event["id"], THEME_ROUND) if event else []
        return rows[0]["answer"] if rows else None

    def _theme_card(self, event_id: int, winners: list[int], theme: str | None = None,
                    author: int | None = None, launched: dict | None = None
                    ) -> tuple[discord.Embed, discord.ui.View | None]:
        if theme and launched:
            text = (f"**{discord.utils.escape_markdown(theme)}**\nChoisi par <@{author}>.\n\n"
                    f"📸 Le concours **#{launched['id']}** est ouvert : envoyez vos tenues avec le bouton de son annonce ! "
                    f"Vote {discord_ts(launched['config']['vote_at'], 'f')}.")
            embed = discord.Embed(title="🎨 Nouveau concours", description=text, color=SUCCESS)
            brand(embed, self.name)
            return embed, None
        if theme:
            text = f"**{discord.utils.escape_markdown(theme)}**\nChoisi par <@{author}>, modifiable jusqu'au prochain concours."
        else:
            text = f"{mention_list(winners, sep=', ')}, à toi de choisir le thème du prochain concours !"
            if len(winners) > 1:
                text = f"{mention_list(winners, sep=', ')} : le premier qui propose un thème le choisit !"
        embed = discord.Embed(title="🎨 Prochain thème", description=text, color=SUCCESS)
        brand(embed, self.name)
        view = discord.ui.View(timeout=None)
        view.add_item(AnimButton(event_id, "tenue_theme", label="Modifier le thème" if theme else "Choisir le thème",
                                 emoji="🎨", style=discord.ButtonStyle.primary))
        return embed, view

    async def on_finished(self, ctx: GameContext, winners: list[int]) -> None:
        if winners:
            embed, view = self._theme_card(ctx.event_id, winners)
            await ctx.send(embed=embed, view=view)

    async def _theme_error(self, db: "Database", event: dict, user_id: int) -> str | None:
        winner = await db.fetchone(
            "SELECT 1 FROM participants WHERE event_id = ? AND user_id = ? AND status = 'winner'",
            (event["id"], user_id))
        if winner is None:
            return "Seul le gagnant du concours choisit le prochain thème."
        latest = await self.latest(db, event["guild_id"], ("registration", "running", "finished"))
        if latest and latest["id"] != event["id"]:
            return "Trop tard : le concours suivant est déjà lancé."
        rows = await db.submissions(event["id"], THEME_ROUND)
        if rows and rows[0]["user_id"] != user_id:
            return f"<@{rows[0]['user_id']}>, à égalité avec toi, a déjà choisi le thème."
        return None

    async def choose_theme(self, engine: "Engine", interaction: discord.Interaction, event_id: int, theme: str,
                           message_id: int | None) -> None:
        theme = " ".join(theme.split())
        if not theme:
            await send_ephemeral(interaction, "Écris un thème.")
            return
        async with engine.event_lock(event_id):
            event = await engine.db.get_event(event_id)
            error = await self._theme_error(engine.db, event, interaction.user.id) if event else CLOSED
            if error:
                await send_ephemeral(interaction, error)
                return
            await engine.db.replace_submission(event_id, interaction.user.id, THEME_ROUND, theme, engine.clock())
            launched = await self.relaunch(engine, event, theme)
            if message_id:
                embed, view = self._theme_card(event_id, [], theme, interaction.user.id, launched)
                await engine.context(event).edit_message(message_id, embed=embed, view=view)
        if launched:
            await send_ephemeral(interaction, f"🎨 C'est noté ! Le concours **#{launched['id']}** sur ce thème est lancé.")
        else:
            await send_ephemeral(interaction, "🎨 C'est noté ! Ton thème sera utilisé au prochain concours.")

    async def resume_pending(self, engine: "Engine", guild_id: int) -> dict | None:
        """Au démarrage : thème choisi mais aucun concours ouvert depuis → le concours suivant est lancé.

        Rien n'est relancé si le dernier concours a été annulé par un animateur."""
        last = await self.latest(engine.db, guild_id, ("registration", "running", "finished", "cancelled"))
        if last is None or last["status"] != "finished":
            return None
        rows = await engine.db.submissions(last["id"], THEME_ROUND)
        if not rows:
            return None
        async with engine.event_lock(last["id"]):
            launched = await self.relaunch(engine, last, rows[0]["answer"])
        if launched:
            log.info("Concours de tenues #%s relancé au démarrage, thème : %s", launched["id"], rows[0]["answer"])
        return launched

    async def relaunch(self, engine: "Engine", previous: dict, theme: str) -> dict | None:
        """Ouvre le concours suivant dès que le thème est choisi : même salon, même heure de vote, même durée."""
        if await self.launch_error(engine.db, previous["guild_id"], previous["channel_id"]):
            return None
        config = await engine.db.get_config(previous["guild_id"])
        zone = get_zone(config["timezone"])
        old_vote = previous["config"].get("vote_at")
        hour, minute = parse_hour(DEFAULT_VOTE_HOUR)  # type: ignore[misc]
        if old_vote:
            local = datetime.fromtimestamp(old_vote, zone)
            hour, minute = local.hour, local.minute
        vote_at = next_occurrence(hour, minute, config["timezone"], engine.clock())
        try:
            channel = await engine.get_channel(previous["channel_id"])
            return await engine.create_event(
                guild_id=previous["guild_id"], channel=channel, created_by=previous["created_by"], game_key=self.key,
                max_players=0, reward_amount=0,
                duration=previous["config"].get("duration", self.default_duration), registration_deadline=vote_at,
                extra_config={"theme": discord.utils.escape_markdown(theme), "vote_at": vote_at})
        except discord.HTTPException as exc:
            log.warning("Concours suivant non lancé (après l'animation #%s) : %s", previous["id"], exc)
            return None

    async def _show_winner(self, ctx: GameContext, entry: dict) -> None:
        """Republie la photo gagnante au-dessus des résultats ; en cas d'échec, le concours se termine quand même."""
        try:
            channel = await ctx.engine.get_channel(ctx.event["channel_id"])
            image = message_image(await channel.fetch_message(entry["message_id"]))
            if image is None:
                return
            kind = (image.content_type or "").split(";")[0]
            filename = f"gagnant.{IMAGE_TYPES.get(kind, 'png')}"
            embed = discord.Embed(title="🏆 La tenue gagnante", description=f"Bravo <@{entry['uid']}> !", color=SUCCESS)
            brand(embed, self.name)
            embed.set_image(url=f"attachment://{filename}")
            await ctx.send(embed=embed, file=discord.File(io.BytesIO(await image.read()), filename=filename))
        except discord.DiscordException as exc:
            log.warning("Photo gagnante non republiée (animation #%s) : %s", ctx.event_id, exc)
