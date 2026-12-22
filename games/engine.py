"""Moteur des animations : cycle de vie, échéances, boutons et clôture.

États : registration (inscriptions) → running (en cours) → finished (terminé),
ou cancelled (annulé) depuis registration/running.

Chaque échéance est enregistrée en base (events.next_deadline). Une boucle
appelle `tick()` chaque seconde : après un redémarrage, les échéances dépassées
sont traitées une seule fois (verrou par événement + mises à jour conditionnelles).
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from collections import defaultdict
from typing import Any, Awaitable, Callable

import discord

from config import REWARDS_ENABLED, XP_PARTICIPATION, XP_WIN
from database import ACTIVE_STATUSES, Database
from games.base import Game, GameContext, GameResult
from permissions import START_DENIED, can_start, is_organizer
from ui import (
    ERROR,
    AnimButton,
    edit_card,
    v2_kwargs,
    NEUTRAL,
    SUCCESS,
    SUNSHINE,
    brand,
    leaderboard_embed,
    mention_list,
    reward_text,
    send_ephemeral,
    stop_view,
)
from utils import format_amount

log = logging.getLogger(__name__)

MAX_CONSECUTIVE_FAILURES = 5

JOIN_MESSAGES = {
    "joined": "✅ Inscription confirmée ! Tu peux te retirer avec « Quitter » tant que la partie n'a pas commencé.",
    "already": "Tu es déjà inscrit·e à cette animation.",
    "full": "Désolé, toutes les places sont prises.",
    "closed": "Les inscriptions de cette animation sont fermées.",
    "not_found": "Animation introuvable.",
}
START_MESSAGES = {
    "running": "🎮 C'est parti, la partie a démarré !",
    "empty": "Personne n'est encore inscrit : les inscriptions restent ouvertes.",
    "cancelled": "La partie n'a pas pu démarrer et a été annulée.",
    "not_enough": "Pas assez d'inscrits pour ce jeu : les inscriptions restent ouvertes.",
}
LEAVE_MESSAGES = {
    "left": "🚪 Tu t'es retiré·e de l'animation.",
    "not_registered": "Tu n'étais pas inscrit·e à cette animation.",
    "closed": "La partie a déjà commencé ou est terminée : il suffit de ne plus répondre.",
    "not_found": "Animation introuvable.",
}


class Engine:
    def __init__(
        self,
        bot: Any,
        db: Database,
        games: dict[str, Game],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.bot = bot
        self.db = db
        self.games = games
        self.clock = clock
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._failures: defaultdict[int, int] = defaultdict(int)

    # ---------------------------------------------------------------- outils
    async def get_channel(self, channel_id: int) -> Any:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            channel = await self.bot.fetch_channel(channel_id)
        return channel

    def event_lock(self, event_id: int) -> asyncio.Lock:
        return self._locks[event_id]

    def context(self, event: dict) -> GameContext:
        return self._context(event, self.clock())

    def _context(self, event: dict, now: float) -> GameContext:
        return GameContext(engine=self, event=event, state=copy.deepcopy(event["state"]), now=now)

    async def refresh_announcement(self, event_id: int) -> None:
        event = await self.db.get_event(event_id)
        if event is None or not event.get("message_id"):
            return
        game = self.games.get(event["game_type"])
        if game is None:
            return
        participants = await self.db.participant_ids(event_id)
        embed, view = game.announcement(event, participants)
        try:
            channel = await self.get_channel(event["channel_id"])
            await edit_card(channel.get_partial_message(event["message_id"]),
                            embed=embed, view=view)
        except discord.HTTPException as exc:
            log.warning("Annonce #%s non mise à jour : %s", event_id, exc)
        finally:
            stop_view(view)

    # -------------------------------------------------------------- création
    async def create_event(
        self,
        *,
        guild_id: int,
        channel: Any,
        created_by: int,
        game_key: str,
        max_players: int,
        reward_amount: int,
        duration: int | None,
        registration_deadline: float | None = None,
        extra_config: dict | None = None,
    ) -> dict:
        game = self.games[game_key]
        guild_config = await self.db.get_config(guild_id)
        now = self.clock()
        # Sans durée d'inscription propre au jeu : ouvertes jusqu'au signal de l'animateur.
        if registration_deadline is None:
            delay = game.registration_seconds or game.registration_timeout
            registration_deadline = now + delay if delay else None
        event_id = await self.db.create_event(
            guild_id=guild_id,
            channel_id=channel.id,
            game_type=game_key,
            created_by=created_by,
            max_players=game.places_for(max_players),
            reward_amount=reward_amount,
            reward_currency=guild_config["currency"],
            registration_deadline=registration_deadline,
            config={**game.build_config(duration), **(extra_config or {})},
            now=now,
        )
        event = await self.db.get_event(event_id)
        assert event is not None
        embed, view = game.announcement(event, [])
        try:
            message = await channel.send(**v2_kwargs({"embed": embed, "view": view}))
        except discord.HTTPException:
            await self.db.cancel_event(event_id, self.clock())
            raise
        finally:
            stop_view(view)
        await self.db.set_event_message(event_id, message.id)
        await self.db.audit(
            guild_id, created_by, "event.create",
            json.dumps({"event_id": event_id, "game": game_key, "reward": reward_amount}), now,
        )
        event["message_id"] = message.id
        return event

    # ------------------------------------------------------------- échéances
    async def tick(self) -> None:
        try:
            due = await self.db.due_event_ids(self.clock())
        except Exception:
            log.exception("Lecture des échéances impossible")
            return
        for event_id in due:
            try:
                await self.advance(event_id)
                self._failures.pop(event_id, None)
            except Exception:
                self._failures[event_id] += 1
                log.exception("Erreur sur l'animation #%s (essai %s)", event_id, self._failures[event_id])
                if self._failures[event_id] >= MAX_CONSECUTIVE_FAILURES:
                    self._failures.pop(event_id, None)
                    await self.cancel(event_id, actor_id=None, reason="Erreur technique répétée.")

    async def advance(self, event_id: int, *, force: bool = False, starting: bool = False) -> None:
        async with self._locks[event_id]:
            event = await self.db.get_event(event_id)
            if event is None or event["status"] not in ACTIVE_STATUSES:
                return
            now = self.clock()
            deadline = event.get("next_deadline")
            if not force and (deadline is None or deadline > now):
                return  # déjà traité par un autre appel
            if event["status"] == "registration":
                game = self.games.get(event["game_type"])
                expires = game.cancel_deadline(event) if game else None
                if not starting and expires is not None and now >= expires:
                    await self._cancel_locked(event, actor_id=None,
                                              reason="La partie n'a pas démarré à temps : annulation automatique.")
                    return
                await self._start(event, now)
            else:
                await self._step(event, now)

    async def start_now(self, event_id: int) -> str | None:
        """Clôt les inscriptions et démarre la partie.

        Retourne le nouveau statut, 'empty' si personne n'est inscrit (les
        inscriptions restent alors ouvertes), ou None si la partie n'est plus en inscription.
        """
        count = await self.db.count_participants(event_id)
        event = await self.db.get_event(event_id)
        if count == 0:
            return "empty" if event and event["status"] == "registration" else None
        game = self.games.get(event["game_type"]) if event else None
        if game is not None and count < game.min_players:
            return "not_enough" if event and event["status"] == "registration" else None
        if not await self.db.set_registration_deadline(event_id, self.clock()):
            return None
        await self.advance(event_id, starting=True)
        event = await self.db.get_event(event_id)
        return event["status"] if event else None

    async def _start(self, event: dict, now: float) -> None:
        event_id = event["id"]
        game = self.games[event["game_type"]]
        count = await self.db.count_participants(event_id)
        if count == 0:
            await self._cancel_locked(event, actor_id=None, reason="Aucun participant inscrit.")
            return
        if count < game.min_players:
            await self._cancel_locked(
                event, actor_id=None,
                reason=f"Pas assez de joueurs : il en faut au moins {game.min_players} pour ce jeu.",
            )
            return
        if not await self.db.mark_running(event_id, now):
            return
        event["status"] = "running"
        ctx = self._context(event, now)
        try:
            result = await game.start(ctx)
        except Exception:
            log.exception("Démarrage impossible de l'animation #%s", event_id)
            await self._cancel_locked(event, actor_id=None, reason="Le jeu n'a pas pu démarrer (erreur technique).")
            return
        await self._save_or_finish(ctx, game, result)
        await self.refresh_announcement(event_id)

    async def _step(self, event: dict, now: float) -> None:
        game = self.games[event["game_type"]]
        ctx = self._context(event, now)
        result = await game.on_deadline(ctx)
        await self._save_or_finish(ctx, game, result)

    async def _save_or_finish(self, ctx: GameContext, game: Game, result: GameResult | None) -> None:
        if result is None:
            await self.db.save_state(ctx.event_id, ctx.state, ctx.state.get("deadline"))
        else:
            await self._finish(ctx, game, result)

    async def _finish(self, ctx: GameContext, game: Game, result: GameResult) -> None:
        event = ctx.event
        winners = await self.db.finish_event(
            ctx.event_id,
            scores=result.scores,
            winners=result.winners,
            state=ctx.state,
            now=self.clock(),
            xp_participation=XP_PARTICIPATION,
            xp_win=XP_WIN,
            xp_eligible=result.active,
            gives_xp=game.gives_xp,
        )
        if winners is None:  # déjà clôturée ou annulée : aucun gain créé
            return
        if len(winners) == 1:
            title, headline = "Victoire !", f"🎉 <@{winners[0]}> remporte la partie."
        elif 1 < len(winners) <= 5:
            title, headline = "Victoire partagée !", f"🎉 {mention_list(winners, sep=', ')} remportent la partie."
        elif winners:
            title, headline = "Victoire partagée !", f"🎉 {len(winners)} gagnants remportent la partie."
        else:
            title, headline = "Partie terminée", "Pas de vainqueur cette fois-ci."
        embed = discord.Embed(
            title=title,
            description=f"{headline}\n\n{result.summary}"[:4000],
            color=SUCCESS if winners else NEUTRAL,
        )
        brand(embed, f"Résultats · {game.name}")
        if winners and event["reward_amount"] > 0:
            embed.add_field(
                name="Récompense",
                value=(
                    f"**{format_amount(event['reward_amount'])} {event['reward_currency']}** par gagnant\n"
                    "En attente de versement par un organisateur"
                ),
            )
        footer = f"{game.name} · Animation #{ctx.event_id}"
        if game.gives_xp:
            embed.add_field(
                name="Expérience gagnée",
                value=f"**+{XP_PARTICIPATION} XP** de participation"
                      + (" (joueurs actifs)" if result.active is not None else "")
                      + f"\n**+{XP_WIN} XP** de victoire",
            )
            footer += " · /profil · /classement"
        embed.set_footer(text=footer)
        try:
            channel = await self.get_channel(event["channel_id"])
            await channel.send(**v2_kwargs({"embed": embed}))
        except discord.HTTPException as exc:
            log.warning("Résultats #%s non publiés : %s", ctx.event_id, exc)
        try:
            await game.on_finished(ctx, winners)
        except Exception:  # la partie est déjà close : ne pas relancer le traitement
            log.exception("Suite des résultats impossible pour #%s", ctx.event_id)
        await self.refresh_announcement(ctx.event_id)

    # ------------------------------------------------------------ annulation
    async def cancel(self, event_id: int, *, actor_id: int | None, reason: str) -> bool:
        async with self._locks[event_id]:
            event = await self.db.get_event(event_id)
            if event is None or event["status"] not in ACTIVE_STATUSES:
                return False
            return await self._cancel_locked(event, actor_id=actor_id, reason=reason)

    async def _cancel_locked(self, event: dict, *, actor_id: int | None, reason: str) -> bool:
        event_id = event["id"]
        now = self.clock()
        was_running = event["status"] == "running"
        if not await self.db.cancel_event(event_id, now):
            return False
        game = self.games.get(event["game_type"])
        if was_running and game is not None:
            try:
                await game.on_cancel(self._context(event, now))
            except Exception:
                log.exception("Nettoyage impossible après annulation de #%s", event_id)
        await self.db.audit(event["guild_id"], actor_id, "event.cancel",
                            json.dumps({"event_id": event_id, "reason": reason}), now)
        name = game.name if game else event["game_type"]
        try:
            channel = await self.get_channel(event["channel_id"])
            embed = discord.Embed(
                title="Partie annulée",
                description=f"{reason}\n\nAucun gain n'est attribué pour cette partie.",
                color=NEUTRAL,
            )
            brand(embed, f"{name} · Animation #{event_id}")
            await channel.send(**v2_kwargs({"embed": embed}))
        except discord.HTTPException as exc:
            log.warning("Annonce d'annulation #%s non publiée : %s", event_id, exc)
        await self.refresh_announcement(event_id)
        return True

    # ---------------------------------------------------------- interactions
    async def join(self, interaction: discord.Interaction, event_id: int) -> None:
        event = await self.db.get_event(event_id)
        if event is None or event["guild_id"] != interaction.guild_id:
            await send_ephemeral(interaction, JOIN_MESSAGES["not_found"])
            return
        game = self.games.get(event["game_type"])
        if game is not None and event["status"] == "registration":
            error = await game.join_error(self.db, event, interaction.user.id)
            if error:
                await send_ephemeral(interaction, error)
                return
        result = await self.db.join_event(event_id, interaction.user.id, self.clock())
        if result != "joined":
            await send_ephemeral(interaction, JOIN_MESSAGES[result])
            return
        full = event["max_players"] > 0 and await self.db.count_participants(event_id) >= event["max_players"]
        if not full:
            await send_ephemeral(interaction, JOIN_MESSAGES["joined"])
            await self.refresh_announcement(event_id)
            return
        # Dernière place prise : la partie démarre automatiquement.
        await send_ephemeral(interaction, "✅ Inscription confirmée : tu prends la dernière place, la partie démarre !")
        status = await self.start_now(event_id)
        await self.db.audit(event["guild_id"], None, "event.autostart", str(event_id), self.clock())
        if status != "running":
            await self.refresh_announcement(event_id)

    async def leave(self, interaction: discord.Interaction, event_id: int) -> None:
        async with self._locks[event_id]:
            event = await self.db.get_event(event_id)
            result = await self.db.leave_event(event_id, interaction.user.id)
            game = self.games.get(event["game_type"]) if event else None
            if event is not None and game is not None and result == "left":
                await game.on_leave(self, event, interaction.user.id)
        await send_ephemeral(interaction, LEAVE_MESSAGES[result])
        if result == "left":
            await self.refresh_announcement(event_id)

    async def handle_component(
        self, interaction: discord.Interaction, event_id: int, action: str, arg: str
    ) -> None:
        # Accusé de réception immédiat : Discord n'accorde que 3 s pour la première réponse,
        # ensuite le bot a 15 min. Exception : les actions qui ouvrent un formulaire.
        if not interaction.response.is_done() and not any(
            action in g.modal_actions for g in self.games.values()
        ):
            await interaction.response.defer(ephemeral=True)
        event = await self.db.get_event(event_id)
        if event is None or event["guild_id"] != interaction.guild_id:
            await send_ephemeral(interaction, "Animation introuvable.")
            return
        game = self.games.get(event["game_type"])
        if game is None:
            await send_ephemeral(interaction, "Ce jeu n'est plus disponible.")
            return

        if action == "join":
            await self.join(interaction, event_id)
        elif action == "leave":
            await self.leave(interaction, event_id)
        elif action == "start":
            await self._start_from_button(interaction, event)
        elif action == "interrupt":
            await self._interrupt_from_button(interaction, event, game, confirmed=arg == "ok")
        elif action == "rules":
            embed = discord.Embed(title=f"{game.emoji} {game.name}",
                                  description=f"{game.short}\n\n{game.rules}", color=SUNSHINE)
            brand(embed, "Règles du jeu")
            embed.add_field(name="Format", value=game.describe_config(event["config"]))
            if REWARDS_ENABLED:
                embed.add_field(name="Récompense", value=reward_text(event))
            embed.set_footer(text="Participation volontaire · Fair-play avant tout")
            await send_ephemeral(interaction, embed=embed)
        elif action in game.anytime_actions:
            await game.on_anytime_action(self, interaction, event, action, arg)
        elif action == "ranking":
            config = await self.db.get_config(event["guild_id"])
            await send_ephemeral(
                interaction, embed=await leaderboard_embed(self.db, event["guild_id"], "mensuel", config["timezone"])
            )
        else:
            await self.run_game_action(
                interaction, event_id, lambda ctx: game.on_action(ctx, interaction, action, arg)
            )

    async def _interrupt_from_button(self, interaction: discord.Interaction, event: dict, game: Game,
                                     *, confirmed: bool) -> None:
        """Bouton « Interrompre » (rôle animateur) : annule la partie, sans XP, après confirmation."""
        config = await self.db.get_config(event["guild_id"])
        role_id = config.get("organizer_role_id")
        if role_id:
            allowed = any(role.id == role_id for role in getattr(interaction.user, "roles", []))
        else:  # rôle animateur pas encore configuré : administrateurs du serveur
            allowed = is_organizer(interaction.user, config)
        if not allowed:
            await send_ephemeral(interaction, "⛔ Seul le rôle animateur peut interrompre une partie.")
            return
        if event["status"] not in ACTIVE_STATUSES:
            await send_ephemeral(interaction, "Cette partie est déjà terminée.")
            return
        if not confirmed:
            view = discord.ui.View(timeout=None)
            view.add_item(AnimButton(event["id"], "interrupt", "ok", label="Oui, interrompre", emoji="⛔",
                                     style=discord.ButtonStyle.danger))
            embed = discord.Embed(
                title="Interrompre la partie ?",
                description=(f"La partie **{game.name} #{event['id']}** sera annulée pour tous les joueurs : "
                             "aucune XP ni victoire ne sera attribuée."),
                color=ERROR,
            )
            brand(embed, "Modération")
            kwargs = v2_kwargs({"embed": embed, "view": view, "ephemeral": True})
            if interaction.response.is_done():
                await interaction.followup.send(**kwargs)
            else:
                await interaction.response.send_message(**kwargs)
            stop_view(view)
            return
        done = await self.cancel(event["id"], actor_id=interaction.user.id,
                                 reason="Partie interrompue par un animateur (partie test : correction en cours).")
        await send_ephemeral(interaction, "⛔ Partie interrompue." if done else "Cette partie est déjà terminée.")

    async def _start_from_button(self, interaction: discord.Interaction, event: dict) -> None:
        config = await self.db.get_config(event["guild_id"])
        if not can_start(interaction.user, event, config):
            await send_ephemeral(interaction, START_DENIED)
            return
        if event["status"] != "registration":
            await send_ephemeral(interaction, "Cette partie a déjà démarré ou est terminée.")
            return
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        status = await self.start_now(event["id"])
        await self.db.audit(event["guild_id"], interaction.user.id, "event.start", str(event["id"]), self.clock())
        await send_ephemeral(interaction, START_MESSAGES.get(status or "", "Rien à démarrer."))

    async def run_game_action(
        self,
        interaction: discord.Interaction,
        event_id: int,
        handler: Callable[[GameContext], Awaitable[None]],
    ) -> None:
        """Exécute une action de jeu sous verrou, avec contrôle du statut de la partie."""
        async with self._locks[event_id]:
            event = await self.db.get_event(event_id)
            if event is None or event["guild_id"] != interaction.guild_id:
                await send_ephemeral(interaction, "Animation introuvable.")
                return
            if event["status"] != "running":
                await send_ephemeral(interaction, "Cette animation n'accepte pas de réponse pour le moment.")
                return
            ctx = self._context(event, self.clock())
            await handler(ctx)
            if ctx.state != event["state"]:
                await self.db.save_state(event_id, ctx.state, ctx.state.get("deadline"))
