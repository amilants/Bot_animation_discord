"""Petit bac : une lettre commune, 5 catégories, une grille privée par joueur.

Déroulé d'une manche :
1. Remplissage : formulaire privé (modifiable jusqu'à l'échéance), bouton « Terminer ma grille ».
   La manche se termine quand tous ont verrouillé leur grille ou à la fin du chrono.
2. Vérification : lettre initiale, puis dictionnaire de la catégorie (data/petit_bac.json).
   Une réponse inconnue n'est pas fausse d'office : elle passe en validation.
3. Validation (si besoin) : vote anonyme des autres joueurs (30 s, majorité stricte, 2 votes au
   moins), puis décision des organisateurs (60 s). Sans décision : « non vérifiée », 0 point.
4. Points : réponse valide unique 10, réponse valide donnée par plusieurs joueurs 5, sinon 0.
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import discord

from games.base import NOT_REGISTERED, TOO_LATE, Game, GameContext, GameResult
from games.normalize import first_letter, normalize
from permissions import is_organizer
from ui import SUCCESS, SUNSET, SUNSHINE, AnimButton, brand, medal, send_ephemeral, stop_view
from utils import discord_ts

_rng = random.SystemRandom()

MAX_ANSWER_LENGTH = 80
POINTS_UNIQUE = 10
POINTS_SHARED = 5
VOTE_SECONDS = 30
STAFF_SECONDS = 60
ITEMS_PER_REVIEW_MESSAGE = 12  # 2 boutons par réponse, 25 boutons au maximum par message
MIN_WORDS_FOR_LETTER = 2  # catégorie jugée compatible avec une lettre si le dictionnaire en a assez


class Category:
    def __init__(self, raw: dict) -> None:
        self.id: str = raw["id"]
        self.name: str = raw["name"]
        self.group: str = raw.get("group", raw["id"])
        self.strip_articles: bool = bool(raw.get("strip_articles", False))
        self.aliases: dict[str, str] = {}  # clé normalisée → clé canonique
        self.by_letter: dict[str, int] = {}
        for entry in raw.get("words", []):
            variants = [v for v in str(entry).split("|") if v.strip()]
            canonical = self.key(variants[0])
            for variant in variants:
                self.aliases[self.key(variant)] = canonical
            letter = first_letter(variants[0], strip_articles=self.strip_articles)
            self.by_letter[letter] = self.by_letter.get(letter, 0) + 1

    def key(self, text: str) -> str:
        return normalize(text, strip_articles=self.strip_articles)

    def letter_ok(self, text: str, letter: str) -> bool:
        return first_letter(text, strip_articles=self.strip_articles) == letter


def load_config(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    categories = [Category(c) for c in raw.get("categories", [])]
    if len({c.id for c in categories}) != len(categories):
        raise ValueError("petit_bac.json : identifiants de catégorie en double")
    letters = [str(x).upper() for x in raw.get("letters", [])]
    per_round = int(raw.get("categories_per_round", 5))
    if not 1 <= per_round <= 5:
        raise ValueError("petit_bac.json : categories_per_round doit être entre 1 et 5")
    if len(categories) < per_round or not letters:
        raise ValueError("petit_bac.json : pas assez de catégories ou de lettres")
    return {"categories": categories, "letters": letters, "per_round": per_round}


def pick_round(categories: list["Category"], letters: list[str], used: list[str], per_round: int,
               rng: random.Random = _rng) -> tuple[str, list["Category"]]:
    """Choisit une lettre jamais tirée dans la partie et des catégories compatibles,
    sans deux catégories du même groupe (ex. « fruit/légume » et « aliment »)."""
    candidates = [letter for letter in letters if letter not in used] or list(letters)
    rng.shuffle(candidates)
    for strict in (True, False):
        for letter in candidates:
            pool = [c for c in categories if not strict or c.by_letter.get(letter, 0) >= MIN_WORDS_FOR_LETTER]
            rng.shuffle(pool)
            chosen: list[Category] = []
            for cat in pool:
                if all(cat.group != c.group for c in chosen):
                    chosen.append(cat)
                if len(chosen) == per_round:
                    return letter, chosen
    raise ValueError("petit_bac.json : impossible de composer une manche")


def score_round(entries: list[dict]) -> None:
    """Attribue les points : valide unique 10, valide partagée 5, sinon 0.

    Chaque entrée : {"cat", "key", "valid": True/False/None, ...} ; ajoute "points".
    Les réponses équivalentes (même clé canonique dans la même catégorie) sont regroupées.
    """
    counts: dict[tuple[str, str], int] = {}
    for e in entries:
        if e["valid"]:
            counts[(e["cat"], e["key"])] = counts.get((e["cat"], e["key"]), 0) + 1
    for e in entries:
        if not e["valid"]:
            e["points"] = 0
        else:
            e["points"] = POINTS_UNIQUE if counts[(e["cat"], e["key"])] == 1 else POINTS_SHARED


def vote_decision(votes: dict[str, bool]) -> bool | None:
    """Majorité stricte avec au moins 2 votes exprimés ; sinon pas de décision."""
    yes = sum(1 for v in votes.values() if v)
    no = len(votes) - yes
    if yes + no < 2 or yes == no:
        return None
    return yes > no


def _clean(text: str) -> str:
    return discord.utils.escape_mentions(discord.utils.escape_markdown(text))[:MAX_ANSWER_LENGTH]


async def _reply_with_view(interaction: discord.Interaction, content: str, view: discord.ui.View) -> None:
    kwargs: dict[str, Any] = {"content": content, "view": view, "ephemeral": True}
    try:
        if interaction.response.is_done():
            await interaction.followup.send(**kwargs)
        else:
            await interaction.response.send_message(**kwargs)
    finally:
        stop_view(view)


class BacModal(discord.ui.Modal):
    def __init__(self, game: "PetitBacGame", event_id: int, round_: int, letter: str,
                 names: list[str], values: list[str]) -> None:
        super().__init__(title=f"Petit bac · lettre {letter}", timeout=600)
        self.game = game
        self.event_id = event_id
        self.round = round_
        self.inputs: list[discord.ui.TextInput] = []
        for name, value in zip(names, values):
            field = discord.ui.TextInput(label=f"{name} ({letter}…)"[:45], required=False,
                                         max_length=MAX_ANSWER_LENGTH, default=value or None)
            self.inputs.append(field)
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        engine = interaction.client.engine  # type: ignore[attr-defined]
        values = [field.value or "" for field in self.inputs]
        await interaction.response.defer(ephemeral=True)
        await engine.run_game_action(
            interaction, self.event_id, lambda ctx: self.game.save_grid(ctx, interaction, values, self.round)
        )


class PetitBacGame(Game):
    key = "petit_bac"
    name = "Petit bac"
    emoji = "📝"
    color = 0x1ABC9C
    short = "Une lettre, 5 catégories : trouve un mot pour chacune avant la fin du chrono !"
    rules = (
        "• **5 manches**. À chaque manche, une **lettre** et **5 catégories** (prénom, animal, ville…).\n"
        "• **📝 Remplir mes réponses** ouvre ta grille privée. Tu peux la modifier jusqu'à la fin du chrono.\n"
        "• **🔒 Terminer ma grille** la verrouille. La manche se termine quand tout le monde a terminé, "
        "ou à la fin du chrono.\n"
        "• Chaque réponse doit commencer par la lettre (accents et majuscules ne comptent pas).\n"
        "• Une réponse inconnue du bot est soumise au **vote anonyme** des autres joueurs, "
        "puis aux organisateurs si le vote ne tranche pas. **Les décisions des organisateurs sont retenues** "
        "pour les parties suivantes.\n"
        f"• Points : réponse valide **unique {POINTS_UNIQUE}**, donnée par plusieurs joueurs "
        f"**{POINTS_SHARED}** chacun, invalide ou vide **0**.\n"
        "• Victoire : le plus de points sur les 5 manches. Égalité : victoire partagée."
    )
    default_duration = 90
    min_duration = 30
    max_duration = 300
    min_players = 2
    default_places = 4  # option « places » pour en mettre plus ou moins
    max_places = 20
    registration_seconds = None  # départ au « Démarrer » ou quand c'est complet
    rounds = 5
    pause_seconds = 5

    modal_actions = frozenset({"bac_fill"})

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir)
        loaded = load_config(data_dir / "petit_bac.json")
        self.categories: list[Category] = loaded["categories"]
        self.by_id = {c.id: c for c in self.categories}
        self.letters: list[str] = loaded["letters"]
        self.per_round: int = loaded["per_round"]

    def build_config(self, duration: int | None) -> dict:
        return {"duration": self.clamp_duration(duration), "rounds": self.rounds}

    def describe_config(self, config: dict) -> str:
        return f"{config.get('rounds', self.rounds)} manches · {config['duration']} s par grille"

    # ------------------------------------------------------------ outils
    def word_key(self, category_id: str, text: str) -> str:
        """Forme sous laquelle un mot est retenu (accents, majuscules et espaces ignorés)."""
        return self.by_id[category_id].key(text)

    def _cats(self, ctx: GameContext) -> list[Category]:
        return [self.by_id[cid] for cid in ctx.state["cats"]]

    def _fill_open(self, ctx: GameContext, rnd: int) -> bool:
        return (ctx.state.get("phase") == "fill" and ctx.state.get("round") == rnd
                and ctx.now <= float(ctx.state.get("deadline", 0)))

    def _fill_embed(self, ctx: GameContext) -> discord.Embed:
        rnd = ctx.state["round"]
        total = ctx.config.get("rounds", self.rounds)
        cats = " · ".join(c.name for c in self._cats(ctx))
        locked = len(ctx.state["locked"].get(str(rnd), []))
        embed = discord.Embed(
            title=f"Manche {rnd + 1} / {total}",
            description=f"# Lettre : {ctx.state['letter']}\n{cats}",
            color=SUNSET,
        )
        brand(embed, "Petit bac")
        embed.add_field(name="Temps restant", value=discord_ts(ctx.state["deadline"], "R"))
        embed.add_field(name="Grilles terminées", value=f"**{locked}** / {len(ctx.state['scores'])}")
        embed.set_footer(text="Grille privée, modifiable jusqu'à la fin du chrono")
        return embed

    def _fill_view(self, ctx: GameContext) -> discord.ui.View:
        rnd = ctx.state["round"]
        view = discord.ui.View(timeout=None)
        view.add_item(AnimButton(ctx.event_id, "bac_fill", str(rnd), label="Remplir mes réponses", emoji="📝",
                                 style=discord.ButtonStyle.primary))
        view.add_item(AnimButton(ctx.event_id, "bac_lock", str(rnd), label="Terminer ma grille", emoji="🔒",
                                 style=discord.ButtonStyle.success))
        return view

    # ----------------------------------------------------------------- jeu
    async def start(self, ctx: GameContext) -> GameResult | None:
        players = await ctx.db.participant_ids(ctx.event_id)
        ctx.state.update(round=0, letters_used=[], grids={}, locked={}, review={}, details={},
                         scores={str(uid): 0 for uid in players})
        await self._open_round(ctx)
        return None

    async def _open_round(self, ctx: GameContext) -> None:
        letter, cats = pick_round(self.categories, self.letters, ctx.state["letters_used"], self.per_round)
        ctx.state["letters_used"].append(letter)
        ctx.state.update(letter=letter, cats=[c.id for c in cats], phase="fill")
        ctx.set_deadline(ctx.config["duration"])
        message = await ctx.send(embed=self._fill_embed(ctx), view=self._fill_view(ctx))
        ctx.state["message_id"] = message.id

    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        uid = interaction.user.id
        if action == "bac_vote":
            await self._vote(ctx, interaction, arg)
            return
        if action not in ("bac_fill", "bac_lock", "bac_lockok"):
            await super().on_action(ctx, interaction, action, arg)
            return
        try:
            rnd = int(arg)
        except ValueError:
            await send_ephemeral(interaction, "Bouton invalide.")
            return
        if not await ctx.is_participant(uid):
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        if not self._fill_open(ctx, rnd):
            await send_ephemeral(interaction, TOO_LATE)
            return
        locked = ctx.state["locked"].setdefault(str(rnd), [])
        if uid in locked:
            await send_ephemeral(interaction, "🔒 Ta grille est déjà verrouillée pour cette manche.")
            return
        if action == "bac_fill":
            saved = ctx.state["grids"].get(str(rnd), {}).get(str(uid), [""] * len(ctx.state["cats"]))
            await interaction.response.send_modal(BacModal(
                self, ctx.event_id, rnd, ctx.state["letter"], [c.name for c in self._cats(ctx)], saved))
        elif action == "bac_lock":
            filled = sum(1 for v in ctx.state["grids"].get(str(rnd), {}).get(str(uid), []) if v.strip())
            view = discord.ui.View(timeout=None)
            view.add_item(AnimButton(ctx.event_id, "bac_lockok", str(rnd), label="Oui, terminer ma grille",
                                     emoji="🔒", style=discord.ButtonStyle.danger))
            await _reply_with_view(
                interaction,
                f"Ta grille compte **{filled}** / {len(ctx.state['cats'])} réponse(s). "
                "Une fois terminée, tu ne pourras plus la modifier. Confirmer ?",
                view,
            )
        else:  # bac_lockok
            locked.append(uid)
            await send_ephemeral(interaction, "🔒 Grille verrouillée ! Attends la fin de la manche.")
            if len(locked) >= len(ctx.state["scores"]):
                ctx.state["deadline"] = ctx.now  # tout le monde a terminé : on passe à la correction
            else:
                await ctx.edit_message(ctx.state["message_id"], embed=self._fill_embed(ctx),
                                       view=self._fill_view(ctx))

    async def save_grid(self, ctx: GameContext, interaction: discord.Interaction, values: list[str], rnd: int) -> None:
        uid = interaction.user.id
        if not await ctx.is_participant(uid):
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        if not self._fill_open(ctx, rnd):  # formulaire ouvert avant la fin mais envoyé après : refusé
            await send_ephemeral(interaction, TOO_LATE)
            return
        if uid in ctx.state["locked"].get(str(rnd), []):
            await send_ephemeral(interaction, "🔒 Ta grille est déjà verrouillée pour cette manche.")
            return
        cleaned = [(v or "").strip()[:MAX_ANSWER_LENGTH] for v in values][: len(ctx.state["cats"])]
        cleaned += [""] * (len(ctx.state["cats"]) - len(cleaned))
        ctx.state["grids"].setdefault(str(rnd), {})[str(uid)] = cleaned
        filled = sum(1 for v in cleaned if v)
        await send_ephemeral(
            interaction,
            f"📝 Grille enregistrée : **{filled}** / {len(cleaned)} réponse(s). Tu peux la modifier "
            "jusqu'à la fin du chrono, ou la verrouiller avec **🔒 Terminer ma grille**.",
        )

    # ------------------------------------------------------------ correction
    def _evaluate(self, ctx: GameContext, memory: dict[tuple[str, str], bool] | None = None) -> list[dict]:
        """Une entrée par case de chaque joueur ; « valid » vaut None si la réponse est à valider.

        `memory` : décisions déjà prises par les organisateurs de ce serveur, (catégorie, mot) → accepté."""
        memory = memory or {}
        rnd = str(ctx.state["round"])
        letter = ctx.state["letter"]
        entries = []
        for uid in ctx.state["scores"]:
            grid = ctx.state["grids"].get(rnd, {}).get(uid, [""] * len(ctx.state["cats"]))
            for i, cat in enumerate(self._cats(ctx)):
                text = grid[i] if i < len(grid) else ""
                key = cat.key(text)
                if not key:
                    status, valid = "empty", False
                elif not cat.letter_ok(text, letter):
                    status, valid = "letter", False
                elif key in cat.aliases:
                    key = cat.aliases[key]
                    status, valid = "known", True
                elif (cat.id, key) in memory:
                    valid = memory[(cat.id, key)]
                    status = "known" if valid else "refused"
                else:
                    status, valid = "pending", None
                entries.append({"uid": uid, "cat": cat.id, "col": i, "text": text, "key": key,
                                "status": status, "valid": valid})
        return entries

    async def _close_fill(self, ctx: GameContext) -> GameResult | None:
        rnd = str(ctx.state["round"])
        await ctx.edit_message(ctx.state["message_id"], view=None)
        entries = self._evaluate(ctx, await ctx.db.bac_memory(int(ctx.event["guild_id"])))
        ctx.state["entries"] = entries
        # Réponses à valider : une seule fois par (catégorie, réponse), toutes les auteurs regroupés.
        items: dict[tuple[str, str], dict] = {}
        for e in entries:
            if e["status"] == "pending":
                item = items.setdefault((e["cat"], e["key"]), {
                    "cat": e["cat"], "key": e["key"], "text": e["text"], "authors": [],
                    "votes": {}, "decision": None, "by": None,
                })
                item["authors"].append(e["uid"])
        review = list(items.values())
        _rng.shuffle(review)  # anonymisées et mélangées
        ctx.state["review"][rnd] = review
        if not review:
            return await self._finish_round(ctx)
        voters = max(len([u for u in ctx.state["scores"] if u not in it["authors"]]) for it in review)
        if voters >= 2:
            ctx.state["phase"] = "vote"
            ctx.set_deadline(VOTE_SECONDS)
        else:  # partie à deux : un seul votant possible, décision des organisateurs directement
            ctx.state["phase"] = "staff"
            ctx.set_deadline(STAFF_SECONDS)
        await self._post_review(ctx)
        return None

    def _review_embed(self, ctx: GameContext, part: list[tuple[int, dict]]) -> discord.Embed:
        phase = ctx.state["phase"]
        lines = []
        for idx, item in part:
            cat = self.by_id[item["cat"]]
            mark = ""
            if item["decision"] is not None:
                mark = " ✅" if item["decision"] else " ❌"
            lines.append(f"**{idx + 1}.** {cat.name} · « {_clean(item['text'])} »{mark}")
        if phase == "vote":
            intro = ("**Ces réponses sont inconnues du bot.** Sont-elles valables ? "
                     "Vote anonyme des autres joueurs (pas de vote sur ses propres réponses).")
        else:
            intro = "**Décision des organisateurs** pour les réponses que le vote n'a pas tranchées."
        embed = discord.Embed(
            title=f"Vérification · lettre {ctx.state['letter']}",
            description=f"{intro}\n\n" + "\n".join(lines),
            color=SUNSHINE,
        )
        brand(embed, "Petit bac")
        embed.add_field(name="Temps restant", value=discord_ts(ctx.state["deadline"], "R"))
        return embed

    def _review_view(self, ctx: GameContext, part: list[tuple[int, dict]]) -> discord.ui.View:
        rnd = ctx.state["round"]
        view = discord.ui.View(timeout=None)
        for idx, item in part:
            if item["decision"] is not None:
                continue
            view.add_item(AnimButton(ctx.event_id, "bac_vote", f"{rnd}-{idx}-y", label=f"{idx + 1}", emoji="✅",
                                     style=discord.ButtonStyle.success))
            view.add_item(AnimButton(ctx.event_id, "bac_vote", f"{rnd}-{idx}-n", label=f"{idx + 1}", emoji="❌",
                                     style=discord.ButtonStyle.danger))
        return view

    def _review_parts(self, ctx: GameContext) -> list[list[tuple[int, dict]]]:
        review = ctx.state["review"][str(ctx.state["round"])]
        indexed = list(enumerate(review))
        return [indexed[i:i + ITEMS_PER_REVIEW_MESSAGE] for i in range(0, len(indexed), ITEMS_PER_REVIEW_MESSAGE)]

    async def _post_review(self, ctx: GameContext) -> None:
        ids = []
        for part in self._review_parts(ctx):
            message = await ctx.send(embed=self._review_embed(ctx, part), view=self._review_view(ctx, part))
            ids.append(message.id)
        ctx.state["review_messages"] = ids

    async def _refresh_review(self, ctx: GameContext, *, final: bool = False) -> None:
        for message_id, part in zip(ctx.state.get("review_messages", []), self._review_parts(ctx)):
            view = None if final else self._review_view(ctx, part)
            await ctx.edit_message(message_id, embed=self._review_embed(ctx, part), view=view)

    async def _vote(self, ctx: GameContext, interaction: discord.Interaction, arg: str) -> None:
        try:
            rnd_str, idx_str, choice = arg.split("-")
            rnd, idx = int(rnd_str), int(idx_str)
        except ValueError:
            await send_ephemeral(interaction, "Bouton invalide.")
            return
        review = ctx.state["review"].get(str(rnd), [])
        if (rnd != ctx.state.get("round") or ctx.state.get("phase") not in ("vote", "staff")
                or not 0 <= idx < len(review) or ctx.now > ctx.state["deadline"] or choice not in ("y", "n")):
            await send_ephemeral(interaction, "⏱️ Ce vote est terminé.")
            return
        item = review[idx]
        if item["decision"] is not None:
            await send_ephemeral(interaction, "Cette réponse a déjà été tranchée.")
            return
        uid = interaction.user.id
        accept = choice == "y"
        config = await ctx.db.get_config(int(ctx.event["guild_id"]))
        if is_organizer(interaction.user, config):
            item.update(decision=accept, by=uid)
            await ctx.db.audit(int(ctx.event["guild_id"]), uid, "petit_bac.decision", json.dumps(
                {"event_id": ctx.event_id, "round": rnd, "category": item["cat"], "answer": item["text"],
                 "accepted": accept}, ensure_ascii=False), ctx.now)
            await ctx.db.remember_bac_word(int(ctx.event["guild_id"]), item["cat"], item["key"], item["text"],
                                           accept, uid, ctx.now)
            await send_ephemeral(interaction, f"🛡️ Décision enregistrée : réponse n°{idx + 1} "
                                              f"{'acceptée' if accept else 'refusée'}.")
            if all(it["decision"] is not None for it in review):
                ctx.state["deadline"] = ctx.now
            await self._refresh_review(ctx)
            return
        if ctx.state["phase"] != "vote":
            await send_ephemeral(interaction, "Le vote est clos : ce sont maintenant les organisateurs qui tranchent.")
            return
        if not await ctx.is_participant(uid):
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        if str(uid) in item["authors"]:
            await send_ephemeral(interaction, "Tu ne peux pas voter pour ta propre réponse 😉")
            return
        item["votes"][str(uid)] = accept
        await send_ephemeral(interaction, f"🗳️ Vote enregistré pour la réponse n°{idx + 1} : "
                                          f"{'✅ valable' if accept else '❌ non valable'}. "
                                          "Tu peux changer d'avis jusqu'à la fin du vote.")

    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        phase = ctx.state.get("phase")
        if phase == "fill":
            return await self._close_fill(ctx)
        review = ctx.state["review"].get(str(ctx.state["round"]), [])
        if phase == "vote":
            for item in review:
                if item["decision"] is None:
                    item["decision"] = vote_decision(item["votes"])
            if any(item["decision"] is None for item in review):
                ctx.state["phase"] = "staff"
                ctx.set_deadline(STAFF_SECONDS)
                await self._refresh_review(ctx)
                return None
            return await self._finish_round(ctx)
        if phase == "staff":
            return await self._finish_round(ctx)
        # pause terminée : manche suivante
        ctx.state["round"] += 1
        await self._open_round(ctx)
        return None

    async def _finish_round(self, ctx: GameContext) -> GameResult | None:
        rnd = str(ctx.state["round"])
        review = ctx.state["review"].get(rnd, [])
        if review:
            await self._refresh_review(ctx, final=True)
        decisions = {(it["cat"], it["key"]): it["decision"] for it in review}
        entries = ctx.state.pop("entries")
        for e in entries:
            if e["status"] == "pending":
                e["valid"] = decisions.get((e["cat"], e["key"]))
                e["status"] = "unverified" if e["valid"] is None else ("accepted" if e["valid"] else "refused")
        score_round(entries)
        for e in entries:
            ctx.state["scores"][e["uid"]] += e["points"]
        ctx.state["details"][rnd] = entries
        await self._post_round_results(ctx, entries)
        if ctx.state["round"] + 1 >= ctx.config.get("rounds", self.rounds):
            return await self._results(ctx)
        ctx.state["phase"] = "pause"
        ctx.set_deadline(self.pause_seconds)
        return None

    async def _post_round_results(self, ctx: GameContext, entries: list[dict]) -> None:
        marks = {"empty": "—", "letter": "❌", "refused": "❌", "unverified": "❔"}
        lines = []
        for uid in ctx.state["scores"]:
            mine = sorted((e for e in entries if e["uid"] == uid), key=lambda e: e["col"])
            total = sum(e["points"] for e in mine)
            cells = []
            for e in mine:
                if e["status"] in marks and e["status"] != "empty":
                    cells.append(f"~~{_clean(e['text'])}~~ {marks[e['status']]}")
                elif e["status"] == "empty":
                    cells.append("—")
                else:
                    cells.append(f"{_clean(e['text'])} **{e['points']}**")
            lines.append(f"<@{uid}> · **{total} pts**\n" + " · ".join(cells))
        cats = " · ".join(c.name for c in self._cats(ctx))
        embed = discord.Embed(
            title=f"Résultats de la manche {ctx.state['round'] + 1}",
            description=(f"**Lettre {ctx.state['letter']}** · {cats}\n\n" + "\n\n".join(lines))[:4000],
            color=SUCCESS,
        )
        brand(embed, "Petit bac")
        embed.add_field(name="Classement", value=self._standings(ctx), inline=False)
        embed.set_footer(text=f"Unique {POINTS_UNIQUE} pts · partagée {POINTS_SHARED} pts · "
                              "❌ invalide · ❔ non vérifiée · — vide")
        await ctx.send(embed=embed)

    def _ranking(self, ctx: GameContext) -> list[tuple[int, int]]:
        order = list(ctx.state["scores"])
        return sorted(((int(uid), pts) for uid, pts in ctx.state["scores"].items()),
                      key=lambda r: (-r[1], order.index(str(r[0]))))

    def _standings(self, ctx: GameContext) -> str:
        return "\n".join(f"{medal(i)} <@{uid}> · **{pts} pts**"
                         for i, (uid, pts) in enumerate(self._ranking(ctx)[:10])) or "—"

    async def on_cancel(self, ctx: GameContext) -> None:
        await super().on_cancel(ctx)
        for message_id in ctx.state.get("review_messages", []):
            await ctx.edit_message(message_id, view=None)

    async def _results(self, ctx: GameContext) -> GameResult:
        ranking = self._ranking(ctx)
        best = ranking[0][1] if ranking else 0
        winners = [uid for uid, pts in ranking if pts == best] if best > 0 else []
        lines = [f"{medal(i)} <@{uid}> · **{pts} pts**" for i, (uid, pts) in enumerate(ranking[:10])]
        letters = " · ".join(ctx.state["letters_used"])
        summary = f"**Lettres jouées** : {letters}\n\n**Classement**\n" + "\n".join(lines)
        if not winners:
            summary += "\n\n*Personne n'a marqué de point : pas de vainqueur.*"
        elif len(winners) > 1:
            summary += "\n\n🤝 *Égalité en tête : victoire partagée !*"
        played = {int(uid) for grids in ctx.state["grids"].values() for uid, grid in grids.items()
                  if any(v.strip() for v in grid)}
        return GameResult(
            ranking=[uid for uid, _ in ranking],
            scores={uid: pts for uid, pts in ranking},
            winners=winners,
            summary=summary,
            active=[uid for uid, _ in ranking if uid in played],
        )
