"""Socle commun des jeux : contexte, résultat et interface à implémenter."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord

from ui import announcement_embed, announcement_view, edit_card, send_ephemeral, stop_view, v2_kwargs

if TYPE_CHECKING:
    from database import Database
    from games.engine import Engine

log = logging.getLogger(__name__)

NOT_REGISTERED = (
    "Tu n'es pas inscrit·e à cette animation. Les inscriptions se font avant le début, "
    "avec le bouton « Participer »."
)
TOO_LATE = "⏱️ Trop tard : cette manche est close, ta réponse n'a pas été prise en compte."


@dataclass
class GameResult:
    ranking: list[int]  # identifiants des joueurs, du meilleur au moins bon
    scores: dict[int, float]
    winners: list[int]
    summary: str  # texte affiché dans l'annonce des résultats
    # Joueurs ayant réellement joué : eux seuls reçoivent l'XP de participation.
    # None = tous les inscrits (comportement historique des premiers jeux).
    active: list[int] | None = None


@dataclass
class GameContext:
    engine: "Engine"
    event: dict
    state: dict  # état persistant du jeu (JSON), sauvegardé par le moteur
    now: float

    @property
    def event_id(self) -> int:
        return int(self.event["id"])

    @property
    def config(self) -> dict:
        return self.event["config"]

    @property
    def db(self) -> "Database":
        return self.engine.db

    def set_deadline(self, seconds: float) -> float:
        deadline = self.now + seconds
        self.state["deadline"] = deadline
        return deadline

    async def is_participant(self, user_id: int) -> bool:
        return await self.db.is_participant(self.event_id, user_id)

    async def send(self, **kwargs: Any) -> discord.Message:
        channel = await self.engine.get_channel(self.event["channel_id"])
        message = await channel.send(**v2_kwargs(kwargs))
        stop_view(kwargs.get("view"))
        return message

    async def edit_message(self, message_id: int, **kwargs: Any) -> None:
        try:
            channel = await self.engine.get_channel(self.event["channel_id"])
            await edit_card(channel.get_partial_message(message_id), **kwargs)
            stop_view(kwargs.get("view"))
        except discord.HTTPException as exc:
            log.warning("Impossible de modifier le message %s : %s", message_id, exc)


def answer_window_open(state: dict, *, phase: str, round_: int, now: float) -> bool:
    """Vrai si la manche `round_` accepte encore des réponses à l'instant `now`."""
    return (
        state.get("phase") == phase
        and state.get("round") == round_
        and now <= float(state.get("deadline", 0))
    )


class Game:
    key: str = ""
    name: str = ""
    emoji: str = "🎲"
    color: int = 0x5865F2  # couleur d'accent des cartes du jeu
    short: str = ""
    rules: str = ""
    default_duration = 60
    min_duration = 10
    max_duration = 600
    # Actions qui répondent par un formulaire (modal) : elles ne doivent pas être différées.
    modal_actions: frozenset[str] = frozenset()
    # Actions du jeu acceptées quel que soit l'état de la partie (voir on_anytime_action).
    anytime_actions: frozenset[str] = frozenset()
    gives_xp = True  # False : ni XP, ni victoire, ni partie comptée au profil et au classement
    command = "/animation lancer"  # commande qui lance ce jeu

    # Inscriptions. Les valeurs par défaut reproduisent le comportement d'origine :
    # inscriptions ouvertes jusqu'au signal du lanceur ou jusqu'à ce que ce soit complet.
    min_players = 1  # en dessous, la partie ne démarre pas (annulée à la clôture des inscriptions)
    default_places = 0  # places si le lanceur n'en indique pas (0 = illimité)
    max_places = 0  # plafond de places (0 = aucun)
    registration_seconds: int | None = None  # durée des inscriptions ; None = jusqu'au signal
    # Sans durée d'inscription : la partie est annulée si elle n'a pas démarré dans ce délai (None = jamais).
    registration_timeout: int | None = 60 * 60

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir

    async def launch_error(self, db: "Database", guild_id: int, channel_id: int) -> str | None:
        """Refus éventuel du lancement (par exemple une seule partie de ce jeu par salon)."""
        return None

    async def join_error(self, db: "Database", event: dict, user_id: int) -> str | None:
        """Refus éventuel d'une inscription (par exemple un joueur déjà dans une autre partie)."""
        return None

    def announcement(self, event: dict, participants: list[int]) -> tuple[discord.Embed, discord.ui.View]:
        """Carte d'annonce de la partie et ses boutons."""
        return announcement_embed(event, self, participants), announcement_view(event)

    async def on_anytime_action(self, engine: "Engine", interaction: discord.Interaction, event: dict,
                                action: str, arg: str) -> None:
        """Clic sur un bouton de `anytime_actions`. Appelé hors verrou, sans état de jeu."""
        raise NotImplementedError

    async def on_leave(self, engine: "Engine", event: dict, user_id: int) -> None:
        """Un inscrit vient de se retirer pendant les inscriptions (sous verrou)."""

    def cancel_deadline(self, event: dict) -> float | None:
        """Heure d'annulation automatique d'une partie qui n'a toujours pas démarré."""
        if self.registration_seconds or not self.registration_timeout:
            return None
        return event["created_at"] + self.registration_timeout

    def places_for(self, requested: int) -> int:
        """Nombre de places réel à partir de l'option « places » de /animation lancer."""
        places = requested or self.default_places
        if self.max_places:
            places = min(places or self.max_places, self.max_places)
        if places and places < self.min_players:
            places = self.min_players
        return places

    def clamp_duration(self, duration: int | None) -> int:
        if duration is None:
            return self.default_duration
        return max(self.min_duration, min(self.max_duration, int(duration)))

    def build_config(self, duration: int | None) -> dict:
        return {"duration": self.clamp_duration(duration)}

    def describe_config(self, config: dict) -> str:
        return f"{config.get('duration', self.default_duration)} s"

    async def start(self, ctx: GameContext) -> GameResult | None:
        """Appelé à la fin des inscriptions. Doit fixer ctx.state['deadline']."""
        raise NotImplementedError

    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        """Appelé quand ctx.state['deadline'] est dépassé. Retourne un résultat pour terminer."""
        raise NotImplementedError

    async def on_action(
        self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str
    ) -> None:
        """Clic sur un bouton propre au jeu. Doit toujours répondre à l'interaction."""
        await send_ephemeral(interaction, "Action inconnue.")

    async def on_finished(self, ctx: GameContext, winners: list[int]) -> None:
        """Appelé une fois, après la publication des résultats."""

    async def on_cancel(self, ctx: GameContext) -> None:
        """Annulation : retire les boutons du message de jeu en cours."""
        message_id = ctx.state.get("message_id")
        if message_id:
            await ctx.edit_message(message_id, view=None)
