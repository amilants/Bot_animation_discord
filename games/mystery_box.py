"""Boîte mystère : trois boîtes, contenu tiré au sort avant le choix des joueurs."""
from __future__ import annotations

import json
import random
from pathlib import Path

import discord

from games.base import NOT_REGISTERED, TOO_LATE, Game, GameContext, GameResult, answer_window_open
from ui import AnimButton, mention_list, send_ephemeral
from utils import discord_ts

_rng = random.SystemRandom()
BOX_KINDS = ("gain", "gage", "consolation")
KIND_LABELS = {
    "gain": "💎 Le gros lot",
    "gage": "🎭 Un gage RP (facultatif)",
    "consolation": "🍬 Un lot de consolation",
}


def draw_boxes() -> list[str]:
    boxes = list(BOX_KINDS)
    _rng.shuffle(boxes)
    return boxes


def box_results(boxes: list[str], submissions: list[dict]) -> tuple[dict[int, list[int]], list[int]]:
    """Retourne les joueurs par boîte (ordre de choix) et les gagnants (boîte « gain »)."""
    picks: dict[int, list[int]] = {i: [] for i in range(len(boxes))}
    for sub in sorted(submissions, key=lambda s: (s["submitted_at"], s["id"])):
        idx = int(sub["answer"])
        if 0 <= idx < len(boxes):
            picks[idx].append(sub["user_id"])
    winners = [uid for i, kind in enumerate(boxes) if kind == "gain" for uid in picks[i]]
    return picks, winners


class MysteryBoxGame(Game):
    key = "boite_mystere"
    name = "Boîte mystère"
    emoji = "🎁"
    color = 0x9B59B6
    short ="Trois boîtes, un seul choix : gros lot, gage RP ou lot de consolation ?"
    rules = (
        "• Le contenu des trois boîtes est tiré au sort **avant** que quiconque choisisse.\n"
        "• Chaque joueur inscrit choisit **une seule** boîte, en secret, avant la fin du chrono.\n"
        "• Plusieurs joueurs peuvent choisir la même boîte.\n"
        "• Tous ceux qui ont choisi la boîte du gros lot gagnent la récompense annoncée.\n"
        "• Le gage RP est facultatif et doit rester bienveillant : tu peux toujours le refuser."
    )
    default_duration = 60
    min_duration = 20
    max_duration = 600

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir)
        data = json.loads((data_dir / "mystery_box.json").read_text(encoding="utf-8"))
        self.gages: list[str] = data["gages"]
        self.consolations: list[str] = data["consolations"]
        if not self.gages or not self.consolations:
            raise ValueError("mystery_box.json doit contenir au moins un gage et une consolation")

    def describe_config(self, config: dict) -> str:
        return f"3 boîtes · {config['duration']} s pour choisir"

    def _view(self, ctx: GameContext, *, disabled: bool = False) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        for i in range(3):
            view.add_item(AnimButton(ctx.event_id, "pick", str(i), label=f"Boîte {i + 1}", emoji="🎁",
                                     style=discord.ButtonStyle.primary, disabled=disabled))
        return view

    async def start(self, ctx: GameContext) -> GameResult | None:
        deadline = ctx.set_deadline(ctx.config["duration"])
        ctx.state.update(
            boxes=draw_boxes(),
            gage=_rng.choice(self.gages),
            consolation=_rng.choice(self.consolations),
            round=0,
            phase="question",
        )
        embed = discord.Embed(
            title="🎁  BOÎTE MYSTÈRE",
            description=(
                "# 🎁  🎁  🎁\n"
                "*Trois boîtes. Un seul choix. Aucune seconde chance.*\n\n"
                "L'une cache 💎 **le gros lot**, une autre 🎭 **un gage RP**, "
                "la dernière 🍬 **un lot de consolation**.\n\n"
                "👇 **Choisis ta boîte !** Le contenu est déjà tiré au sort."
            ),
            color=self.color,
        )
        embed.set_author(name=f"Boîte mystère · Animation #{ctx.event_id}")
        embed.add_field(name="⏱️ Ouverture des boîtes", value=discord_ts(deadline, "R"))
        embed.set_footer(text="Un choix par joueur inscrit · Le gage RP est toujours facultatif")
        message = await ctx.send(embed=embed, view=self._view(ctx))
        ctx.state["message_id"] = message.id
        return None

    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        if action != "pick" or not arg.isdigit() or not 0 <= int(arg) < 3:
            await super().on_action(ctx, interaction, action, arg)
            return
        uid = interaction.user.id
        if not await ctx.is_participant(uid):
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        if not answer_window_open(ctx.state, phase="question", round_=0, now=ctx.now):
            await send_ephemeral(interaction, TOO_LATE)
            return
        if not await ctx.db.add_submission(ctx.event_id, uid, 0, arg, ctx.now):
            existing = await ctx.db.get_submission(ctx.event_id, uid, 0)
            chosen = int(existing["answer"]) + 1 if existing else "?"
            await send_ephemeral(interaction, f"Tu as déjà choisi la **boîte {chosen}**. Un seul choix possible !")
            return
        await send_ephemeral(
            interaction,
            f"🎁 Tu as choisi la **boîte {int(arg) + 1}**. Ouverture {discord_ts(ctx.state['deadline'], 'R')}…",
        )

    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        boxes = ctx.state["boxes"]
        subs = await ctx.db.submissions(ctx.event_id, round_=0)
        picks, winners = box_results(boxes, subs)
        ctx.state["phase"] = "done"

        embed = discord.Embed(
            title="🎁  BOÎTE MYSTÈRE · OUVERTURE !",
            description="*Les couvercles se soulèvent… Voici ce que cachaient les boîtes :*",
            color=discord.Color.green(),
        )
        embed.set_author(name=f"Boîte mystère · Animation #{ctx.event_id}")
        lines = []
        for i, kind in enumerate(boxes):
            detail = ""
            if kind == "gage":
                detail = f"\n> « {ctx.state['gage']} »"
            elif kind == "consolation":
                detail = f"\n> {ctx.state['consolation'].capitalize()}"
            who = mention_list(picks[i], limit=25, sep=", ") or "*personne*"
            embed.add_field(name=f"Boîte {i + 1}  →  {KIND_LABELS[kind]}",
                            value=f"{detail.strip()}\n👤 {who}".strip()[:1024], inline=False)
            lines.append(f"**Boîte {i + 1}** · {KIND_LABELS[kind]}{detail}\n👤 {who}")
        embed.set_footer(text="Le gage RP est facultatif · Résultats juste en dessous")
        await ctx.edit_message(ctx.state["message_id"], embed=embed, view=self._view(ctx, disabled=True))

        summary = "\n\n".join(lines)
        if not subs:
            summary = "*Personne n'a ouvert de boîte.*"
        ranking = winners + [s["user_id"] for s in subs if s["user_id"] not in winners]
        return GameResult(
            ranking=ranking,
            scores={uid: (1 if uid in winners else 0) for uid in ranking},
            winners=winners,
            summary=summary,
        )
