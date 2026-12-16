"""Quiz : questions à choix multiples, chrono par question."""
from __future__ import annotations

import json
import random
from pathlib import Path

import discord

from games.base import NOT_REGISTERED, TOO_LATE, Game, GameContext, GameResult, answer_window_open
from ui import AnimButton, medal, progress_bar, send_ephemeral
from utils import discord_ts

LETTERS = "ABCD"
LETTER_EMOJIS = ["🇦", "🇧", "🇨", "🇩"]
_rng = random.SystemRandom()


def pick_least_recent(items: list[dict], last_used: dict[str, float], count: int,
                      rng: random.Random = _rng) -> list[dict]:
    """Choisit d'abord les questions jamais posées, puis celles posées il y a le plus longtemps.

    Le hasard départage les questions à égalité : l'ordre reste imprévisible, mais une question
    ne revient qu'une fois toutes les autres posées.
    """
    ranked = sorted(items, key=lambda q: (last_used.get(q["id"], float("-inf")), rng.random()))
    chosen = ranked[:count]
    rng.shuffle(chosen)
    return chosen


def load_questions(path: Path) -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    seen: set[str] = set()
    questions = []
    for q in raw:
        qid = q.get("id")
        if not isinstance(qid, str) or qid in seen:
            raise ValueError(f"questions.json : identifiant manquant ou en double ({qid!r})")
        choices = q.get("choices")
        if not isinstance(choices, list) or not 2 <= len(choices) <= 4:
            raise ValueError(f"questions.json : {qid} doit avoir entre 2 et 4 choix")
        answer = q.get("answer")
        if not isinstance(answer, int) or not 0 <= answer < len(choices):
            raise ValueError(f"questions.json : {qid} a un index de bonne réponse invalide")
        if not str(q.get("question", "")).strip():
            raise ValueError(f"questions.json : {qid} n'a pas d'intitulé")
        seen.add(qid)
        questions.append(q)
    return questions


def rank_quiz(
    participants: list[int],
    submissions: list[dict],
    answers: dict[int, int],
    round_started: dict[int, float],
    duration: float,
) -> list[tuple[int, int, float]]:
    """Classe les joueurs : (user_id, bonnes réponses, temps cumulé).

    Tri : bonnes réponses décroissantes, puis temps cumulé croissant.
    Une question sans réponse compte pour la durée complète du chrono.
    """
    stats = {uid: [0, 0.0] for uid in participants}
    answered: set[tuple[int, int]] = set()
    for sub in submissions:
        uid, rnd = sub["user_id"], sub["round"]
        if uid not in stats or rnd not in answers or (uid, rnd) in answered:
            continue
        answered.add((uid, rnd))
        elapsed = sub["submitted_at"] - round_started.get(rnd, sub["submitted_at"])
        stats[uid][1] += min(max(elapsed, 0.0), duration)
        if str(sub["answer"]) == str(answers[rnd]):
            stats[uid][0] += 1
    for uid in participants:
        for rnd in answers:
            if (uid, rnd) not in answered:
                stats[uid][1] += duration
    rows = [(uid, int(c), float(t)) for uid, (c, t) in stats.items()]
    return sorted(rows, key=lambda r: (-r[1], r[2], participants.index(r[0])))


class QuizGame(Game):
    key = "quiz"
    name = "Quiz"
    emoji = "❓"
    color = 0x5865F2
    short ="Questions à choix multiples chronométrées. La rapidité départage les égalités."
    rules = (
        "• Seuls les joueurs inscrits avant le début peuvent répondre.\n"
        "• Une seule réponse par question, impossible de la modifier.\n"
        "• Une réponse arrivée après la fin du chrono est refusée.\n"
        "• Classement : nombre de bonnes réponses, puis temps cumulé le plus faible "
        "(une question sans réponse compte pour la durée complète du chrono)."
    )
    default_duration = 20
    min_duration = 10
    max_duration = 120
    max_rounds = 10
    pause_seconds = 5

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir)
        self.questions = load_questions(data_dir / "questions.json")
        if not self.questions:
            raise ValueError("questions.json ne contient aucune question")

    def build_config(self, duration: int | None) -> dict:
        return {
            "duration": self.clamp_duration(duration),
            "rounds": min(self.max_rounds, len(self.questions)),
        }

    def describe_config(self, config: dict) -> str:
        return f"{config['rounds']} questions · {config['duration']} s par question"

    # ------------------------------------------------------------ affichage
    def _embed(self, ctx: GameContext, rnd: int, q: dict, *, reveal: bool = False) -> discord.Embed:
        total = len(ctx.state["questions"])
        if reveal:
            choices = [
                f"✅ **{choice}**" if i == q["answer"] else f"▫️ ~~{choice}~~"
                for i, choice in enumerate(q["choices"])
            ]
        else:
            choices = [f"{LETTER_EMOJIS[i]}  {choice}" for i, choice in enumerate(q["choices"])]
        embed = discord.Embed(
            title=f"❓  QUESTION {rnd + 1} / {total}",
            description=f"### {q['question']}\n\n" + "\n".join(choices),
            color=discord.Color.green() if reveal else self.color,
        )
        embed.set_author(name=f"Quiz · Animation #{ctx.event_id}  ·  {progress_bar(rnd + 1, total)}")
        embed.set_footer(text="Une seule réponse par question · Réservé aux joueurs inscrits")
        return embed

    def _view(self, ctx: GameContext, rnd: int, q: dict, *, reveal: bool = False) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        for i, choice in enumerate(q["choices"]):
            style = discord.ButtonStyle.primary
            if reveal:
                style = discord.ButtonStyle.success if i == q["answer"] else discord.ButtonStyle.secondary
            view.add_item(AnimButton(ctx.event_id, "answer", f"{rnd}-{i}", emoji=LETTER_EMOJIS[i],
                                     label=str(choice)[:80], style=style, disabled=reveal))
        return view

    # ----------------------------------------------------------------- jeu
    async def start(self, ctx: GameContext) -> GameResult | None:
        guild_id = int(ctx.event["guild_id"])
        last_used = await ctx.db.content_last_used(guild_id, self.key)
        chosen = pick_least_recent(self.questions, last_used, ctx.config["rounds"])
        await ctx.db.mark_content_used(guild_id, self.key, [q["id"] for q in chosen], ctx.now)
        ctx.state.update(questions=chosen, round=0, round_started={})
        await self._post_question(ctx)
        return None

    async def _post_question(self, ctx: GameContext) -> None:
        rnd = ctx.state["round"]
        q = ctx.state["questions"][rnd]
        deadline = ctx.set_deadline(ctx.config["duration"])
        ctx.state["phase"] = "question"
        ctx.state["round_started"][str(rnd)] = ctx.now
        embed = self._embed(ctx, rnd, q)
        embed.add_field(name="⏱️ Fin du chrono", value=discord_ts(deadline, "R"))
        message = await ctx.send(embed=embed, view=self._view(ctx, rnd, q))
        ctx.state["message_id"] = message.id

    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        if action != "answer":
            await super().on_action(ctx, interaction, action, arg)
            return
        try:
            rnd_str, choice_str = arg.split("-")
            rnd, choice = int(rnd_str), int(choice_str)
        except ValueError:
            await send_ephemeral(interaction, "Bouton invalide.")
            return
        uid = interaction.user.id
        if not await ctx.is_participant(uid):
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        if not answer_window_open(ctx.state, phase="question", round_=rnd, now=ctx.now):
            await send_ephemeral(interaction, TOO_LATE)
            return
        q = ctx.state["questions"][rnd]
        if not 0 <= choice < len(q["choices"]):
            await send_ephemeral(interaction, "Choix invalide.")
            return
        if not await ctx.db.add_submission(ctx.event_id, uid, rnd, str(choice), ctx.now):
            await send_ephemeral(interaction, "Tu as déjà répondu à cette question : une seule réponse est acceptée.")
            return
        await send_ephemeral(interaction, f"Réponse **{LETTERS[choice]}** enregistrée. Correction à la fin du chrono.")

    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        rnd = ctx.state["round"]
        if ctx.state.get("phase") == "question":
            await self._reveal(ctx, rnd)
            if rnd + 1 >= len(ctx.state["questions"]):
                return await self._results(ctx)
            ctx.state["phase"] = "pause"
            ctx.set_deadline(self.pause_seconds)
            return None
        ctx.state["round"] = rnd + 1
        await self._post_question(ctx)
        return None

    async def _reveal(self, ctx: GameContext, rnd: int) -> None:
        q = ctx.state["questions"][rnd]
        subs = await ctx.db.submissions(ctx.event_id, round_=rnd)
        good = sum(1 for s in subs if s["answer"] == str(q["answer"]))
        embed = self._embed(ctx, rnd, q, reveal=True)
        pct = round(100 * good / len(subs)) if subs else 0
        embed.add_field(
            name="🎯 Bonnes réponses",
            value=f"**{good}** sur {len(subs)} réponse{'s' if len(subs) > 1 else ''}\n{progress_bar(good, max(len(subs), 1))} {pct} %",
        )
        if q.get("explanation"):
            embed.add_field(name="💡 Le saviez-vous ?", value=str(q["explanation"])[:1024], inline=False)
        if rnd + 1 < len(ctx.state["questions"]):
            embed.set_footer(text="Question suivante dans quelques secondes…")
        else:
            embed.set_footer(text="Dernière question ! Résultats juste en dessous.")
        await ctx.edit_message(ctx.state["message_id"], embed=embed, view=self._view(ctx, rnd, q, reveal=True))

    async def _results(self, ctx: GameContext) -> GameResult:
        participants = await ctx.db.participant_ids(ctx.event_id)
        subs = await ctx.db.submissions(ctx.event_id)
        answers = {i: q["answer"] for i, q in enumerate(ctx.state["questions"])}
        starts = {int(k): v for k, v in ctx.state["round_started"].items()}
        ranking = rank_quiz(participants, subs, answers, starts, ctx.config["duration"])
        winners = [ranking[0][0]] if ranking and ranking[0][1] > 0 else []
        total = len(answers)
        lines = [
            f"{medal(i)} <@{uid}> · **{good}/{total}** bonnes réponses · ⏱️ {f'{seconds:.1f}'.replace('.', ',')} s"
            for i, (uid, good, seconds) in enumerate(ranking[:10])
        ]
        summary = "\n".join(lines) or "Aucun participant."
        if not winners:
            summary += "\n\n*Aucune bonne réponse : pas de vainqueur.*"
        return GameResult(
            ranking=[uid for uid, _, _ in ranking],
            scores={uid: good for uid, good, _ in ranking},
            winners=winners,
            summary=summary,
        )
