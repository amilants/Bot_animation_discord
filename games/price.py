"""Juste prix : plusieurs objets à la suite, une estimation secrète par joueur et par objet.

Déroulé : objet 1 (chrono) → révélation du prix et du podium de la manche → courte pause
→ objet 2 … → classement final aux points.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

import discord

from games.base import NOT_REGISTERED, TOO_LATE, Game, GameContext, GameResult, answer_window_open
from ui import AnimButton, medal, send_ephemeral
from utils import discord_ts, format_amount

_rng = random.SystemRandom()
MAX_PRICE = 1_000_000_000_000
DEFAULT_UNIT = "€"
ROUND_POINTS = (3, 2, 1)  # points des 3 meilleures estimations de chaque manche
MAX_ROUND_ERROR = 100.0  # écart (en %) compté au maximum par manche, et pour une manche sans réponse


def parse_price(raw: str) -> int | None:
    """Interprète une saisie libre (« 12 500 », « 12.500 », « 12500 € », « 99,90 »)."""
    text = re.sub(r"[\s  '€$]", "", raw or "")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", text):  # séparateurs de milliers
        text = re.sub(r"[.,]", "", text)
    elif re.fullmatch(r"\d+([.,]\d{1,2})?", text):  # éventuels centimes
        text = text.replace(",", ".")
    else:
        return None
    value = round(float(text))
    return value if 0 <= value <= MAX_PRICE else None


def rank_price(submissions: list[dict], target: int) -> list[tuple[int, int, int]]:
    """(user_id, estimation, écart) triés par écart absolu, puis ordre de réponse."""
    ordered = sorted(submissions, key=lambda s: (abs(int(s["answer"]) - target), s["submitted_at"], s["id"]))
    return [(s["user_id"], int(s["answer"]), abs(int(s["answer"]) - target)) for s in ordered]


def relative_error(guess: int, target: int) -> float:
    if target == 0:
        return 0.0 if guess == 0 else MAX_ROUND_ERROR
    return min(MAX_ROUND_ERROR, 100.0 * abs(guess - target) / target)


def rank_price_game(
    participants: list[int], rounds: list[tuple[int, list[dict]]]
) -> list[tuple[int, int, int, float]]:
    """Classement final : (user_id, points, manches gagnées, écart moyen en %).

    Chaque manche rapporte 3/2/1 points aux trois estimations les plus proches.
    Égalité de points : l'écart moyen le plus faible l'emporte (manche sans réponse = 100 %).
    """
    points = {uid: 0 for uid in participants}
    wins = {uid: 0 for uid in participants}
    errors = {uid: 0.0 for uid in participants}
    for target, subs in rounds:
        ranking = [row for row in rank_price(subs, target) if row[0] in points]
        answered = set()
        for position, (uid, guess, _gap) in enumerate(ranking):
            answered.add(uid)
            errors[uid] += relative_error(guess, target)
            if position < len(ROUND_POINTS):
                points[uid] += ROUND_POINTS[position]
            if position == 0:
                wins[uid] += 1
        for uid in points:
            if uid not in answered:
                errors[uid] += MAX_ROUND_ERROR
    count = max(len(rounds), 1)
    rows = [(uid, points[uid], wins[uid], errors[uid] / count) for uid in participants]
    return sorted(rows, key=lambda r: (-r[1], r[3], participants.index(r[0])))


TWEMOJI_BASE = "https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/72x72/"


def twemoji_url(emoji: str) -> str:
    """Adresse de l'image Twemoji (PNG) correspondant à un emoji."""
    codes = [f"{ord(ch):x}" for ch in emoji]
    if "200d" not in codes:  # sélecteur de variante retiré hors séquences composées
        codes = [c for c in codes if c != "fe0f"]
    return TWEMOJI_BASE + "-".join(codes) + ".png"


def load_items(path: Path) -> list[dict]:
    items = json.loads(path.read_text(encoding="utf-8"))
    for item in items:
        if not item.get("name") or not isinstance(item.get("price"), int) or item["price"] < 0:
            raise ValueError(f"price_items.json : objet invalide {item!r}")
        image = item.get("image")
        if image and not str(image).startswith(("http://", "https://")):
            if not (path.parent / "images" / image).is_file():
                raise ValueError(f"price_items.json : image introuvable data/images/{image}")
    if not items:
        raise ValueError("price_items.json est vide")
    return items


class PriceModal(discord.ui.Modal):
    def __init__(self, game: "PriceGame", event_id: int, round_: int, item_name: str) -> None:
        super().__init__(title="Juste prix", timeout=120)
        self.game = game
        self.event_id = event_id
        self.round = round_
        self.guess: discord.ui.TextInput = discord.ui.TextInput(
            label=f"Prix estimé : {item_name}"[:45],
            placeholder="Nombre entier, par exemple 12500",
            max_length=24,
        )
        self.add_item(self.guess)

    async def on_submit(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        engine = interaction.client.engine  # type: ignore[attr-defined]
        value = self.guess.value
        await interaction.response.defer(ephemeral=True)  # accusé de réception immédiat
        await engine.run_game_action(
            interaction, self.event_id, lambda ctx: self.game.submit_guess(ctx, interaction, value, self.round)
        )


class PriceGame(Game):
    key = "juste_prix"
    name = "Juste prix"
    emoji = "💰"
    color = 0xF1C40F
    short = "5 objets à la suite, quelques secondes pour estimer chacun. Le plus fin limier l'emporte !"
    rules = (
        "• Le bot présente **5 objets**, l'un après l'autre.\n"
        "• Pour chaque objet, tu as quelques secondes pour proposer **une seule** estimation, en secret.\n"
        "• Après chaque objet, le vrai prix est révélé avec le podium de la manche.\n"
        "• Points par objet : 🥇 **3 pts** · 🥈 **2 pts** · 🥉 **1 pt** pour les estimations les plus proches "
        "(égalité : la plus rapide).\n"
        "• Victoire : le plus de points sur les 5 objets. Égalité : l'écart moyen le plus faible.\n"
        "• Une estimation envoyée après la fin du chrono est refusée."
    )
    default_duration = 15
    min_duration = 10
    max_duration = 120
    rounds = 5
    pause_seconds = 6

    modal_actions = frozenset({"guess"})

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir)
        self.items = load_items(data_dir / "price_items.json")

    def build_config(self, duration: int | None) -> dict:
        return {"duration": self.clamp_duration(duration), "rounds": min(self.rounds, len(self.items))}

    def describe_config(self, config: dict) -> str:
        return f"{config.get('rounds', self.rounds)} objets · {config['duration']} s par objet"

    # ------------------------------------------------------------ affichage
    @staticmethod
    def _headline(item: dict) -> str:
        """Nom de l'objet en grand titre (syntaxe Markdown de Discord)."""
        emoji = f"{item['emoji']} " if item.get("emoji") else ""
        return f"# {emoji}{item['name']}"

    def _illustrate(self, embed: discord.Embed, item: dict) -> discord.File | None:
        """Ajoute l'illustration : photo personnelle si fournie, sinon l'emoji en image."""
        if item.get("emoji"):
            embed.set_thumbnail(url=twemoji_url(item["emoji"]))
        image = item.get("image")
        if not image:
            return None
        if str(image).startswith(("http://", "https://")):
            embed.set_image(url=image)
            return None
        embed.set_image(url=f"attachment://{image}")
        path = self.data_dir / "images" / image
        return discord.File(path, filename=image) if path.is_file() else None

    @staticmethod
    def _author(ctx: GameContext, rnd: int) -> str:
        total = len(ctx.state["items"])
        steps = "".join("🟨" if i == rnd else ("🟩" if i < rnd else "⬜") for i in range(total))
        return f"Juste prix · Objet {rnd + 1} / {total}  {steps}"

    # ----------------------------------------------------------------- jeu
    async def start(self, ctx: GameContext) -> GameResult | None:
        items = [dict(item) for item in _rng.sample(self.items, ctx.config.get("rounds", self.rounds))]
        ctx.state.update(items=items, round=0)
        await self._post_item(ctx)
        return None

    async def _post_item(self, ctx: GameContext) -> None:
        rnd = ctx.state["round"]
        item = ctx.state["items"][rnd]
        unit = item.get("unit", DEFAULT_UNIT)
        deadline = ctx.set_deadline(ctx.config["duration"])
        ctx.state["phase"] = "question"
        embed = discord.Embed(
            title=f"💰  OBJET N°{rnd + 1}",
            description=(
                f"{self._headline(item)}\n"
                + (f"> *{item['description']}*\n" if item.get("description") else "")
                + f"\n🤔 **Combien vaut cet objet ?** Réponds vite, en {unit} !"
            ),
            color=self.color,
        )
        embed.set_author(name=self._author(ctx, rnd))
        attachment = self._illustrate(embed, item)
        embed.add_field(name="⏱️ Fin des estimations", value=discord_ts(deadline, "R"))
        embed.set_footer(text="Une estimation secrète par objet · 🥇 3 pts · 🥈 2 pts · 🥉 1 pt")
        view = discord.ui.View(timeout=None)
        view.add_item(AnimButton(ctx.event_id, "guess", str(rnd), label="Proposer mon estimation", emoji="✍️",
                                 style=discord.ButtonStyle.primary))
        extra = {"file": attachment} if attachment else {}
        message = await ctx.send(embed=embed, view=view, **extra)
        ctx.state["message_id"] = message.id

    async def _check(self, ctx: GameContext, interaction: discord.Interaction, rnd: int) -> bool:
        uid = interaction.user.id
        if not await ctx.is_participant(uid):
            await send_ephemeral(interaction, NOT_REGISTERED)
            return False
        if not answer_window_open(ctx.state, phase="question", round_=rnd, now=ctx.now):
            await send_ephemeral(interaction, TOO_LATE)
            return False
        existing = await ctx.db.get_submission(ctx.event_id, uid, rnd)
        if existing:
            await send_ephemeral(
                interaction,
                f"Tu as déjà proposé **{format_amount(int(existing['answer']))}** pour cet objet. Une seule estimation !",
            )
            return False
        return True

    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        if action != "guess" or not arg.isdigit():
            await super().on_action(ctx, interaction, action, arg)
            return
        rnd = int(arg)
        if await self._check(ctx, interaction, rnd):
            item = ctx.state["items"][rnd]
            await interaction.response.send_modal(PriceModal(self, ctx.event_id, rnd, item["name"]))

    async def submit_guess(self, ctx: GameContext, interaction: discord.Interaction, raw: str, rnd: int) -> None:
        value = parse_price(raw)
        if value is None:
            await send_ephemeral(interaction, "Montant illisible. Écris un nombre, par exemple `12500`.")
            return
        if not await self._check(ctx, interaction, rnd):
            return
        if not await ctx.db.add_submission(ctx.event_id, interaction.user.id, rnd, str(value), ctx.now):
            await send_ephemeral(interaction, "Tu as déjà proposé une estimation pour cet objet.")
            return
        unit = ctx.state["items"][rnd].get("unit", DEFAULT_UNIT)
        await send_ephemeral(
            interaction,
            f"🔒 Estimation de **{format_amount(value)} {unit}** enregistrée en secret.\n"
            f"Révélation {discord_ts(ctx.state['deadline'], 'R')}… croise les doigts 🤞",
        )

    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        rnd = ctx.state["round"]
        if ctx.state.get("phase") == "question":
            await self._reveal(ctx, rnd)
            if rnd + 1 >= len(ctx.state["items"]):
                ctx.state["phase"] = "done"
                return await self._results(ctx)
            ctx.state["phase"] = "pause"
            ctx.set_deadline(self.pause_seconds)
            return None
        ctx.state["round"] = rnd + 1
        await self._post_item(ctx)
        return None

    async def _reveal(self, ctx: GameContext, rnd: int) -> None:
        item = ctx.state["items"][rnd]
        unit = item.get("unit", DEFAULT_UNIT)
        ranking = rank_price(await ctx.db.submissions(ctx.event_id, round_=rnd), item["price"])

        embed = discord.Embed(
            title=f"💰  OBJET N°{rnd + 1} · RÉVÉLATION",
            description=f"{self._headline(item)}\n## 🏷️ Prix réel : {format_amount(item['price'])} {unit}",
            color=discord.Color.green(),
        )
        embed.set_author(name=self._author(ctx, rnd))
        self._illustrate(embed, item)  # l'image déjà jointe au message est conservée
        if ranking:
            podium = []
            for position, (uid, guess, gap) in enumerate(ranking[: len(ROUND_POINTS)]):
                detail = "🎯 prix exact !" if gap == 0 else f"écart {format_amount(gap)}"
                podium.append(f"{medal(position)} <@{uid}> · **{format_amount(guess)} {unit}** · {detail} "
                              f"· +{ROUND_POINTS[position]} pt{'s' if ROUND_POINTS[position] > 1 else ''}")
            embed.add_field(name="🏅 Podium de la manche", value="\n".join(podium), inline=False)
        else:
            embed.add_field(name="🏅 Podium de la manche", value="*Aucune estimation pour cet objet.*", inline=False)
        embed.add_field(name="📨 Estimations reçues", value=f"**{len(ranking)}**")
        last = rnd + 1 >= len(ctx.state["items"])
        embed.set_footer(text="Dernier objet ! Classement final juste en dessous." if last
                         else f"Objet suivant dans {self.pause_seconds} secondes…")
        await ctx.edit_message(ctx.state["message_id"], embed=embed, view=None)

    async def _results(self, ctx: GameContext) -> GameResult:
        participants = await ctx.db.participant_ids(ctx.event_id)
        rounds = [
            (item["price"], await ctx.db.submissions(ctx.event_id, round_=i))
            for i, item in enumerate(ctx.state["items"])
        ]
        ranking = rank_price_game(participants, rounds)
        winners = [ranking[0][0]] if ranking and ranking[0][1] > 0 else []

        prices = "\n".join(
            f"{item.get('emoji', '🏷️')} {item['name']} · **{format_amount(item['price'])} {item.get('unit', DEFAULT_UNIT)}**"
            for item in ctx.state["items"]
        )
        lines = [
            f"{medal(i)} <@{uid}> · **{pts} pt{'s' if pts > 1 else ''}** · 🎯 {won} manche{'s' if won > 1 else ''} "
            f"· écart moyen {f'{err:.0f}'} %"
            for i, (uid, pts, won, err) in enumerate(ranking[:10])
        ]
        summary = f"**Les prix de la partie**\n{prices}\n\n**Classement**\n"
        summary += "\n".join(lines) if lines else "*Aucun participant.*"
        if not winners and ranking:
            summary += "\n\n*Personne n'a marqué de point : pas de vainqueur.*"
        return GameResult(
            ranking=[uid for uid, *_ in ranking],
            scores={uid: pts for uid, pts, *_ in ranking},
            winners=winners,
            summary=summary,
        )
