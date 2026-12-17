"""Rébus : tous les joueurs voient le même rébus (emojis + thème) et proposent la solution en privé.

Déroulé d'une manche : rébus et thème → second indice à mi-temps → révélation (solution,
explication, joueurs ayant trouvé) → courte pause → manche suivante → classement final.
Points selon l'ordre des bonnes réponses (ordre de réception par le bot) : 10, 7, 5, puis 3.
"""
from __future__ import annotations

import json
from pathlib import Path

import discord

from games.base import NOT_REGISTERED, TOO_LATE, Game, GameContext, GameResult
from games.normalize import normalize
from games.quiz import pick_least_recent
from ui import AnimButton, medal, send_ephemeral
from utils import discord_ts

POINTS = (10, 7, 5)
POINTS_OTHERS = 3
MAX_ATTEMPTS = 3
ATTEMPT_COOLDOWN = 2.0  # secondes entre deux tentatives
MAX_ANSWER_LENGTH = 80
DIFFICULTY_LABELS = {"facile": "🟢 Facile", "moyen": "🟠 Moyen", "difficile": "🔴 Difficile"}


def points_for(position: int) -> int:
    return POINTS[position] if position < len(POINTS) else POINTS_OTHERS


def load_rebus(path: Path) -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    seen: set[str] = set()
    items = []
    for item in raw:
        rid = item.get("id")
        if not isinstance(rid, str) or rid in seen:
            raise ValueError(f"rebus.json : identifiant manquant ou en double ({rid!r})")
        for field in ("symbols", "theme", "answer"):
            if not str(item.get(field, "")).strip():
                raise ValueError(f"rebus.json : {rid} n'a pas de « {field} »")
        if item.get("difficulty") not in DIFFICULTY_LABELS:
            raise ValueError(f"rebus.json : {rid} a une difficulté inconnue ({item.get('difficulty')!r})")
        seen.add(rid)
        if item.get("enabled", True):
            items.append(item)
    return items


def accepted_keys(item: dict) -> set[str]:
    answers = [item["answer"], *item.get("accepted_answers", [])]
    return {normalize(a) for a in answers if normalize(a)}


def is_correct(item: dict, proposal: str) -> bool:
    key = normalize(proposal)
    return bool(key) and key in accepted_keys(item)


class RebusModal(discord.ui.Modal):
    def __init__(self, game: "RebusGame", event_id: int, round_: int) -> None:
        super().__init__(title="Rébus", timeout=300)
        self.game = game
        self.event_id = event_id
        self.round = round_
        self.answer = discord.ui.TextInput(
            label="Ta réponse", placeholder="Écris la solution du rébus", max_length=MAX_ANSWER_LENGTH
        )
        self.add_item(self.answer)

    async def on_submit(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        engine = interaction.client.engine  # type: ignore[attr-defined]
        value = self.answer.value
        await interaction.response.defer(ephemeral=True)  # accusé de réception immédiat
        await engine.run_game_action(
            interaction, self.event_id, lambda ctx: self.game.submit_answer(ctx, interaction, value, self.round)
        )


class RebusGame(Game):
    key = "rebus"
    name = "Rébus"
    emoji = "🧩"
    color = 0x9B59B6
    short = "Des emojis, un thème, une solution à trouver. Le plus rapide marque le plus de points !"
    rules = (
        "• **5 rébus**, le même pour tout le monde. Le **thème** est affiché dès le départ, "
        "un **second indice** arrive à mi-temps.\n"
        "• Clique sur **✍️ Proposer une réponse** : une fenêtre privée s'ouvre. Le bot te dit en privé "
        "si c'est juste.\n"
        f"• **{MAX_ATTEMPTS} tentatives** par rébus, avec {ATTEMPT_COOLDOWN:.0f} secondes entre deux essais.\n"
        "• Majuscules, accents, tirets et apostrophes ne comptent pas.\n"
        "• Points : 🥇 **10** au premier qui trouve, 🥈 **7**, 🥉 **5**, puis **3** pour les suivants.\n"
        "• Victoire : le plus de points. Égalité : victoire partagée."
    )
    default_duration = 45
    min_duration = 20
    max_duration = 180
    min_players = 2
    max_places = 30
    registration_seconds = 120
    rounds = 5
    pause_seconds = 5

    modal_actions = frozenset({"rebus_guess"})

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir)
        self.items = load_rebus(data_dir / "rebus.json")
        if len(self.items) < self.rounds:
            raise ValueError(f"rebus.json : il faut au moins {self.rounds} rébus actifs")

    def build_config(self, duration: int | None) -> dict:
        return {"duration": self.clamp_duration(duration), "rounds": self.rounds}

    def describe_config(self, config: dict) -> str:
        return f"{config.get('rounds', self.rounds)} rébus · {config['duration']} s par rébus"

    # ------------------------------------------------------------ affichage
    def _embed(self, ctx: GameContext, rnd: int, *, reveal: bool = False) -> discord.Embed:
        item = ctx.state["items"][rnd]
        total = len(ctx.state["items"])
        steps = "".join("🟪" if i == rnd else ("🟩" if i < rnd else "⬜") for i in range(total))
        description = f"### {item.get('theme_emoji', '🎯')} Thème : {item['theme']}\n# {item['symbols']}"
        embed = discord.Embed(
            title=f"🧩  RÉBUS N°{rnd + 1}" + (" · SOLUTION" if reveal else ""),
            description=description,
            color=discord.Color.green() if reveal else self.color,
        )
        embed.set_author(name=f"Rébus · {rnd + 1} / {total}  {steps}")
        embed.add_field(name="Difficulté", value=DIFFICULTY_LABELS[item["difficulty"]])
        if (ctx.state.get("hint_shown") or reveal) and item.get("hint"):
            embed.add_field(name="💡 Second indice", value=item["hint"])
        return embed

    def _view(self, ctx: GameContext, rnd: int) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        view.add_item(AnimButton(ctx.event_id, "rebus_guess", str(rnd), label="Proposer une réponse", emoji="✍️",
                                 style=discord.ButtonStyle.primary))
        return view

    # ----------------------------------------------------------------- jeu
    async def start(self, ctx: GameContext) -> GameResult | None:
        guild_id = int(ctx.event["guild_id"])
        last_used = await ctx.db.content_last_used(guild_id, self.key)
        chosen = pick_least_recent(self.items, last_used, ctx.config.get("rounds", self.rounds))
        await ctx.db.mark_content_used(guild_id, self.key, [i["id"] for i in chosen], ctx.now)
        players = await ctx.db.participant_ids(ctx.event_id)
        ctx.state.update(items=chosen, round=0, found={}, attempts={},
                         scores={str(uid): 0 for uid in players})
        await self._post_round(ctx)
        return None

    async def _post_round(self, ctx: GameContext) -> None:
        rnd = ctx.state["round"]
        duration = ctx.config["duration"]
        ctx.state.update(phase="question", hint_shown=False, round_end=ctx.now + duration)
        has_hint = bool(ctx.state["items"][rnd].get("hint"))
        ctx.state["deadline"] = ctx.now + duration / 2 if has_hint else ctx.state["round_end"]
        embed = self._embed(ctx, rnd)
        embed.add_field(name="⏱️ Fin du rébus", value=discord_ts(ctx.state["round_end"], "R"))
        if has_hint:
            embed.add_field(name="💡 Second indice", value=f"à mi-temps, {discord_ts(ctx.state['deadline'], 'R')}")
        embed.set_footer(text=f"{MAX_ATTEMPTS} tentatives par joueur · réponses privées")
        message = await ctx.send(embed=embed, view=self._view(ctx, rnd))
        ctx.state["message_id"] = message.id

    def _window_open(self, ctx: GameContext, rnd: int) -> bool:
        return (ctx.state.get("phase") == "question" and ctx.state.get("round") == rnd
                and ctx.now <= float(ctx.state.get("round_end", 0)))

    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        if action != "rebus_guess":
            await super().on_action(ctx, interaction, action, arg)
            return
        try:
            rnd = int(arg)
        except ValueError:
            await send_ephemeral(interaction, "Bouton invalide.")
            return
        error = await self._check(ctx, interaction.user.id, rnd)
        if error:
            await send_ephemeral(interaction, error)
            return
        await interaction.response.send_modal(RebusModal(self, ctx.event_id, rnd))

    async def _check(self, ctx: GameContext, uid: int, rnd: int) -> str | None:
        if not await ctx.is_participant(uid):
            return NOT_REGISTERED
        if not self._window_open(ctx, rnd):
            return TOO_LATE
        if uid in ctx.state["found"].get(str(rnd), []):
            return "✅ Tu as déjà trouvé ce rébus ! Attends la révélation."
        used = ctx.state["attempts"].get(str(rnd), {}).get(str(uid), [0, 0.0])
        if used[0] >= MAX_ATTEMPTS:
            return f"Tu as utilisé tes {MAX_ATTEMPTS} tentatives pour ce rébus."
        return None

    async def submit_answer(self, ctx: GameContext, interaction: discord.Interaction, raw: str, rnd: int) -> None:
        uid = interaction.user.id
        error = await self._check(ctx, uid, rnd)
        if error:
            await send_ephemeral(interaction, error)
            return
        attempts = ctx.state["attempts"].setdefault(str(rnd), {})
        used = attempts.get(str(uid), [0, 0.0])
        if used[0] and ctx.now - used[1] < ATTEMPT_COOLDOWN:
            await send_ephemeral(interaction, "⏳ Doucement : attends 2 secondes entre deux tentatives.")
            return
        proposal = (raw or "").strip()[:MAX_ANSWER_LENGTH]
        if not normalize(proposal):
            await send_ephemeral(interaction, "Réponse vide : écris la solution du rébus.")
            return
        attempts[str(uid)] = [used[0] + 1, ctx.now]
        left = MAX_ATTEMPTS - used[0] - 1
        if not is_correct(ctx.state["items"][rnd], proposal):
            more = (f"Encore **{left}** tentative{'s' if left > 1 else ''}." if left
                    else "Plus de tentative pour ce rébus.")
            await send_ephemeral(interaction, f"❌ Ce n'est pas ça. {more}")
            return
        found = ctx.state["found"].setdefault(str(rnd), [])
        found.append(uid)
        points = points_for(len(found) - 1)
        ctx.state["scores"][str(uid)] = ctx.state["scores"].get(str(uid), 0) + points
        await ctx.db.add_submission(ctx.event_id, uid, rnd, normalize(proposal), ctx.now)
        await send_ephemeral(interaction, f"✅ **Bonne réponse !** Tu es {len(found)}ᵉ à trouver : **+{points} points**.")
        players = await ctx.db.participant_ids(ctx.event_id)
        if len(found) >= len(players):  # tout le monde a trouvé : révélation tout de suite
            ctx.state["round_end"] = ctx.now
            ctx.state["deadline"] = ctx.now

    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        rnd = ctx.state["round"]
        if ctx.state.get("phase") == "question":
            if not ctx.state.get("hint_shown") and ctx.now < ctx.state["round_end"]:
                ctx.state["hint_shown"] = True
                ctx.state["deadline"] = ctx.state["round_end"]
                embed = self._embed(ctx, rnd)
                embed.add_field(name="⏱️ Fin du rébus", value=discord_ts(ctx.state["round_end"], "R"))
                await ctx.edit_message(ctx.state["message_id"], embed=embed, view=self._view(ctx, rnd))
                return None
            await self._reveal(ctx, rnd)
            if rnd + 1 >= len(ctx.state["items"]):
                return await self._results(ctx)
            ctx.state["phase"] = "pause"
            ctx.set_deadline(self.pause_seconds)
            return None
        ctx.state["round"] = rnd + 1
        await self._post_round(ctx)
        return None

    async def _reveal(self, ctx: GameContext, rnd: int) -> None:
        item = ctx.state["items"][rnd]
        ctx.state["phase"] = "reveal"
        embed = self._embed(ctx, rnd, reveal=True)
        embed.description += f"\n## ✅ {item['answer']}"
        if item.get("explanation"):
            embed.add_field(name="📖 Explication", value=str(item["explanation"])[:1024], inline=False)
        found = ctx.state["found"].get(str(rnd), [])
        if found:
            lines = [f"{medal(i)} <@{uid}> · +{points_for(i)} pts" for i, uid in enumerate(found[:15])]
            if len(found) > 15:
                lines.append(f"… et {len(found) - 15} autre(s)")
            embed.add_field(name="🎯 Ont trouvé", value="\n".join(lines), inline=False)
        else:
            embed.add_field(name="🎯 Ont trouvé", value="*Personne cette fois-ci !*", inline=False)
        embed.add_field(name="🏆 Classement", value=self._standings(ctx), inline=False)
        last = rnd + 1 >= len(ctx.state["items"])
        embed.set_footer(text="Dernier rébus ! Résultats juste en dessous." if last
                         else f"Rébus suivant dans {self.pause_seconds} secondes…")
        await ctx.edit_message(ctx.state["message_id"], embed=embed, view=None)

    @staticmethod
    def _ranking(ctx: GameContext, players: list[int]) -> list[tuple[int, int]]:
        scores = ctx.state["scores"]
        return sorted(((uid, scores.get(str(uid), 0)) for uid in players),
                      key=lambda r: (-r[1], players.index(r[0])))

    def _standings(self, ctx: GameContext) -> str:
        players = [int(uid) for uid in ctx.state["scores"]]
        rows = self._ranking(ctx, players)[:10]
        return "\n".join(f"{medal(i)} <@{uid}> · **{pts} pts**" for i, (uid, pts) in enumerate(rows)) or "—"

    async def _results(self, ctx: GameContext) -> GameResult:
        players = await ctx.db.participant_ids(ctx.event_id)
        ranking = self._ranking(ctx, players)
        best = ranking[0][1] if ranking else 0
        winners = [uid for uid, pts in ranking if pts == best] if best > 0 else []
        solutions = "\n".join(f"{item['symbols']} → **{item['answer']}**" for item in ctx.state["items"])
        lines = [f"{medal(i)} <@{uid}> · **{pts} pts**" for i, (uid, pts) in enumerate(ranking[:10])]
        summary = f"**Les solutions**\n{solutions}\n\n**Classement**\n" + "\n".join(lines)
        if not winners:
            summary += "\n\n*Personne n'a trouvé de rébus : pas de vainqueur.*"
        elif len(winners) > 1:
            summary += "\n\n🤝 *Égalité en tête : victoire partagée !*"
        tried = {int(uid) for per_round in ctx.state["attempts"].values() for uid in per_round}
        return GameResult(
            ranking=[uid for uid, _ in ranking],
            scores={uid: pts for uid, pts in ranking},
            winners=winners,
            summary=summary,
            active=[uid for uid in players if uid in tried],
        )
