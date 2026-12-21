"""Pierre-papier-ciseaux : duel (2 places) ou tournoi à élimination directe (3 à 32 places).

Chaque duel se joue en « premier à N victoires » (BO3 par défaut) ; une égalité ne compte pas.
Tous les duels d'un même tour se jouent en parallèle, chacun avec son propre message.

Absence à l'échéance d'une manche : un seul absent perd la manche par forfait ; deux absents
annulent le duel (personne n'avance). Au plafond de manches, le joueur en tête gagne, sinon nul.
Dans le tableau, un duel nul ou annulé ne qualifie personne : l'adversaire suivant est exempté.
"""
from __future__ import annotations

import random

import discord

from games.base import NOT_REGISTERED, TOO_LATE, Game, GameContext, GameResult
from ui import NEUTRAL, SUCCESS, SUNSET, SUNSHINE, AnimButton, brand, medal, send_ephemeral
from utils import discord_ts

_rng = random.SystemRandom()

WEAPONS = {"p": ("✊", "Pierre"), "f": ("✋", "Papier"), "c": ("✌️", "Ciseaux")}
BEATS = {"p": "c", "c": "f", "f": "p"}  # pierre bat ciseaux, ciseaux bat papier, papier bat pierre


def outcome(a: str, b: str) -> int:
    """1 si `a` gagne, -1 si `b` gagne, 0 en cas d'égalité."""
    if a == b:
        return 0
    return 1 if BEATS[a] == b else -1


def bracket_size(players: int) -> int:
    size = 2
    while size < players:
        size *= 2
    return size


def draw_bracket(players: list[int], rng: random.Random = _rng) -> list[list[int | None]]:
    """Premier tour : paires de joueurs tirées au sort, exemptions réparties au hasard.

    Avec N joueurs et un tableau de taille T (puissance de deux), il y a T - N exemptions,
    jamais deux dans le même duel (T - N < T / 2).
    """
    shuffled = list(players)
    rng.shuffle(shuffled)
    size = bracket_size(len(shuffled))
    matches = size // 2
    byes = set(rng.sample(range(matches), size - len(shuffled)))
    pairs: list[list[int | None]] = []
    for m in range(matches):
        if m in byes:
            pairs.append([shuffled.pop(), None])
        else:
            pairs.append([shuffled.pop(), shuffled.pop()])
    return pairs


def next_pairs(winners: list[int | None]) -> list[list[int | None]]:
    """Tour suivant : vainqueur du duel 1 contre celui du duel 2, etc. (None = personne)."""
    return [[winners[i], winners[i + 1]] for i in range(0, len(winners), 2)]


class RpsGame(Game):
    key = "pierre_papier_ciseaux"
    name = "Pierre-papier-ciseaux"
    emoji = "✂️"
    color = 0xF39C12
    short = "Duel ou tournoi : ✊ bat ✌️, ✌️ bat ✋, ✋ bat ✊. Le premier à 2 manches gagne !"
    rules = (
        "• **2 places** : un duel. **3 à 32 places** : un tournoi à élimination directe, "
        "tableau tiré au sort (exemptions au hasard si besoin).\n"
        "• Chaque duel se joue en **2 manches gagnantes**. Une égalité ne compte pas.\n"
        "• À chaque manche, choisis ✊ Pierre, ✋ Papier ou ✌️ Ciseaux. **Choix définitif**, "
        "révélé quand les deux joueurs ont joué.\n"
        "• ✊ bat ✌️ · ✌️ bat ✋ · ✋ bat ✊.\n"
        "• Pas de choix à temps : manche perdue. Aucun des deux : duel annulé.\n"
        "• Au bout de 15 manches, le joueur en tête gagne ; à égalité, duel nul.\n"
        "• En tournoi, un duel nul ou annulé ne qualifie personne."
    )
    default_duration = 30
    min_duration = 10
    max_duration = 120
    min_players = 2
    default_places = 2
    max_places = 32
    registration_seconds = None  # pas de délai : ouvertes jusqu'au « Démarrer » ou à la dernière place
    best_of = 3
    max_manches = 15

    @property
    def wins_needed(self) -> int:
        return self.best_of // 2 + 1

    def describe_config(self, config: dict) -> str:
        return (f"Duel en {config.get('wins', self.wins_needed)} manches gagnantes · "
                f"{config['duration']} s pour choisir")

    def build_config(self, duration: int | None) -> dict:
        return {"duration": self.clamp_duration(duration), "wins": self.wins_needed}

    # ---------------------------------------------------------- tableau
    @staticmethod
    def _matches(ctx: GameContext) -> list[dict]:
        return ctx.state["rounds"][ctx.state["tour"]]

    @staticmethod
    def _find(ctx: GameContext, code: int) -> dict | None:
        for match in ctx.state["rounds"][ctx.state["tour"]]:
            if match["status"] == "playing" and match["code"] == code:
                return match
        return None

    def _new_match(self, tour: int, index: int, pair: list[int | None]) -> dict:
        return {
            "tour": tour, "index": index, "players": pair, "wins": [0, 0], "manche": 0,
            "code": 0, "choices": {}, "deadline": None, "status": "pending",
            "winner": None, "result": None, "log": [], "message_id": None,
        }

    def _tour_name(self, ctx: GameContext, tour: int) -> str:
        remaining = len(ctx.state["rounds"][tour])
        if ctx.state["duel"]:
            return "Duel"
        return {1: "Finale", 2: "Demi-finales", 4: "Quarts de finale", 8: "Huitièmes de finale"}.get(
            remaining, f"Tour {tour + 1}")

    def _module(self, ctx: GameContext, match: dict) -> str:
        if ctx.state["duel"]:
            return "Duel"
        return f"Tournoi · {self._tour_name(ctx, match['tour'])} · duel {match['index'] + 1}"

    # ------------------------------------------------------------ jeu
    async def start(self, ctx: GameContext) -> GameResult | None:
        players = await ctx.db.participant_ids(ctx.event_id)
        pairs = draw_bracket(players)
        ctx.state.update(
            duel=len(players) == 2,
            tour=0,
            rounds=[[self._new_match(0, i, pair) for i, pair in enumerate(pairs)]],
            draw=[uid for pair in pairs for uid in pair],  # tirage enregistré
            stats={str(uid): {"duels": 0, "won": 0, "lost": 0, "draw": 0, "manches": 0} for uid in players},
            phase="duels",
        )
        if not ctx.state["duel"]:
            await self._post_bracket(ctx)
        return await self._progress(ctx)

    async def _progress(self, ctx: GameContext) -> GameResult | None:
        """Lance les duels en attente, passe au tour suivant quand tous sont finis."""
        while True:
            for match in self._matches(ctx):
                if match["status"] == "pending":
                    await self._open_match(ctx, match)
            playing = [m for m in self._matches(ctx) if m["status"] == "playing"]
            if playing:
                ctx.state["deadline"] = min(m["deadline"] for m in playing)
                return None
            winners = [m["winner"] for m in self._matches(ctx)]
            if len(winners) == 1:
                return await self._results(ctx)
            ctx.state["tour"] += 1
            tour = ctx.state["tour"]
            ctx.state["rounds"].append(
                [self._new_match(tour, i, pair) for i, pair in enumerate(next_pairs(winners))]
            )
            await self._post_bracket(ctx)

    async def _open_match(self, ctx: GameContext, match: dict) -> None:
        a, b = match["players"]
        if a is None or b is None:  # exemption, ou personne des deux côtés
            match.update(status="done", winner=a if a is not None else b,
                         result="bye" if (a or b) is not None else "void")
            return
        match["status"] = "playing"
        for uid in (a, b):
            ctx.state["stats"][str(uid)]["duels"] += 1
        await self._new_manche(ctx, match)
        message = await ctx.send(embed=self._match_embed(ctx, match), view=self._view(ctx, match))
        match["message_id"] = message.id

    async def _new_manche(self, ctx: GameContext, match: dict) -> None:
        match["manche"] += 1
        match["choices"] = {}
        match["deadline"] = ctx.now + ctx.config["duration"]
        # Identifiant de manche unique dans la partie (et dans la table des réponses).
        match["code"] = ((match["tour"] * 64) + match["index"]) * 100 + match["manche"]

    # ------------------------------------------------------- affichage
    def _score_line(self, match: dict) -> str:
        a, b = match["players"]
        return f"<@{a}>  **{match['wins'][0]}  —  {match['wins'][1]}**  <@{b}>"

    def _match_embed(self, ctx: GameContext, match: dict) -> discord.Embed:
        wins = ctx.config.get("wins", self.wins_needed)
        a, b = match["players"]
        versus = f"<@{a}> contre <@{b}>"
        if match["status"] == "playing":
            ready = sum(1 for uid in match["players"] if str(uid) in match["choices"])
            played = [f"✅ <@{uid}> a joué" for uid in match["players"] if str(uid) in match["choices"]]
            title, color = f"Manche {match['manche']}", SUNSET
            description = (
                f"{versus}\n\n{self._score_line(match)}\n\n"
                "**À vous de jouer !** Votre choix restera secret.\n"
                f"Fin du choix {discord_ts(match['deadline'], 'R')} · **{ready}/2** joueurs prêts"
                + ("\n" + "\n".join(played) if played else "")
            )
        else:
            title, color = {"win": ("Victoire !", SUCCESS), "draw": ("Match nul", NEUTRAL)}.get(
                match["result"], ("Duel annulé", NEUTRAL))
            description = f"{versus}\n\n{self._score_line(match)}\n\n{self._verdict(match)}"
        embed = discord.Embed(title=title, description=description, color=color)
        brand(embed, self._module(ctx, match))
        if match["log"]:
            embed.add_field(name="Manches", value="\n".join(match["log"][-10:])[:1024], inline=False)
        embed.set_footer(text=f"Premier à {wins} manche{'s' if wins > 1 else ''} · "
                              "Seuls les deux joueurs du duel peuvent choisir")
        return embed

    @staticmethod
    def _verdict(match: dict) -> str:
        if match["result"] == "win":
            return f"🏆 <@{match['winner']}> remporte le duel !"
        if match["result"] == "draw":
            return "🤝 Duel nul : plafond de manches atteint à égalité."
        return "❌ Duel annulé : aucun des deux joueurs n'a choisi à temps."

    def _view(self, ctx: GameContext, match: dict) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        for letter, (emoji, label) in WEAPONS.items():
            view.add_item(AnimButton(ctx.event_id, "ppc", f"{match['code']}-{letter}", emoji=emoji,
                                     label=label, style=discord.ButtonStyle.primary))
        return view

    async def _post_bracket(self, ctx: GameContext) -> None:
        tour = ctx.state["tour"]
        lines = []
        for match in ctx.state["rounds"][tour]:
            a, b = match["players"]
            left = f"<@{a}>" if a is not None else "*personne*"
            right = f"<@{b}>" if b is not None else "*exempt*" if a is not None else "*personne*"
            lines.append(f"**Duel {match['index'] + 1}** · {left} 🆚 {right}")
        embed = discord.Embed(
            title=self._tour_name(ctx, tour),
            description="\n".join(lines)[:4000],
            color=SUNSHINE,
        )
        brand(embed, "Tournoi")
        embed.set_footer(text="Les duels se jouent en même temps · un message par duel juste en dessous")
        await ctx.send(embed=embed)

    # ---------------------------------------------------- interactions
    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        if action != "ppc":
            await super().on_action(ctx, interaction, action, arg)
            return
        try:
            code_str, letter = arg.split("-")
            code = int(code_str)
        except ValueError:
            await send_ephemeral(interaction, "Bouton invalide.")
            return
        uid = interaction.user.id
        if letter not in WEAPONS:
            await send_ephemeral(interaction, "Choix invalide.")
            return
        if not await ctx.is_participant(uid):
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        match = self._find(ctx, code)
        if match is None or ctx.now > match["deadline"]:
            await send_ephemeral(interaction, TOO_LATE)
            return
        if uid not in match["players"]:
            await send_ephemeral(interaction, "👀 Ce duel ne te concerne pas : attends le tien !")
            return
        # Premier choix enregistré de façon atomique (contrainte d'unicité en base).
        if str(uid) in match["choices"] or not await ctx.db.add_submission(ctx.event_id, uid, code, letter, ctx.now):
            await send_ephemeral(interaction, "Tu as déjà choisi pour cette manche : ton choix est définitif.")
            return
        match["choices"][str(uid)] = letter
        emoji, label = WEAPONS[letter]
        await send_ephemeral(interaction, f"{emoji} Tu as choisi **{label}**. Choix définitif, révélation "
                                          "dès que ton adversaire aura joué.")
        if len(match["choices"]) == 2:
            await self._resolve(ctx, match)
        else:
            await ctx.edit_message(match["message_id"], embed=self._match_embed(ctx, match),
                                   view=self._view(ctx, match))

    async def _resolve(self, ctx: GameContext, match: dict) -> None:
        """Les deux joueurs ont choisi (ou l'échéance est passée) : révélation de la manche."""
        a, b = match["players"]
        ca, cb = match["choices"].get(str(a)), match["choices"].get(str(b))
        wins_needed = ctx.config.get("wins", self.wins_needed)
        if ca is None and cb is None:
            match.update(status="done", winner=None, result="void")
            match["log"].append(f"**M{match['manche']}** · ⌛ aucun choix : duel annulé")
            return await self._close(ctx, match)

        def show(c: str | None) -> str:
            return f"{WEAPONS[c][0]}" if c else "⌛"

        if ca is None or cb is None:
            side = 0 if ca else 1
            detail = "forfait"
        else:
            result = outcome(ca, cb)
            side = None if result == 0 else (0 if result == 1 else 1)
            detail = "égalité" if side is None else None
        if side is not None:
            match["wins"][side] += 1
            ctx.state["stats"][str(match["players"][side])]["manches"] += 1
            winner_txt = f"<@{match['players'][side]}>" + (" (forfait)" if detail == "forfait" else "")
        else:
            winner_txt = "égalité"
        match["log"].append(f"**M{match['manche']}** · <@{a}> {show(ca)} vs {show(cb)} <@{b}> → {winner_txt}")

        if max(match["wins"]) >= wins_needed:
            leader = 0 if match["wins"][0] > match["wins"][1] else 1
            match.update(status="done", winner=match["players"][leader], result="win")
        elif match["manche"] >= self.max_manches:
            if match["wins"][0] == match["wins"][1]:
                match.update(status="done", winner=None, result="draw")
            else:
                leader = 0 if match["wins"][0] > match["wins"][1] else 1
                match.update(status="done", winner=match["players"][leader], result="win")
        if match["status"] == "done":
            return await self._close(ctx, match)
        await self._new_manche(ctx, match)
        await ctx.edit_message(match["message_id"], embed=self._match_embed(ctx, match), view=self._view(ctx, match))
        ctx.state["deadline"] = min(m["deadline"] for m in self._matches(ctx) if m["status"] == "playing")

    async def _close(self, ctx: GameContext, match: dict) -> None:
        stats = ctx.state["stats"]
        for uid in match["players"]:
            if match["result"] == "win":
                stats[str(uid)]["won" if uid == match["winner"] else "lost"] += 1
            elif match["result"] == "draw":
                stats[str(uid)]["draw"] += 1
        await ctx.edit_message(match["message_id"], embed=self._match_embed(ctx, match), view=None)
        # Le moteur reprend la main tout de suite (échéance immédiate) pour enchaîner le tableau.
        ctx.state["deadline"] = ctx.now

    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        for match in self._matches(ctx):
            if match["status"] == "playing" and match["deadline"] <= ctx.now:
                await self._resolve(ctx, match)
        return await self._progress(ctx)

    async def on_cancel(self, ctx: GameContext) -> None:
        for match in ctx.state.get("rounds", [[]])[ctx.state.get("tour", 0)]:
            if match.get("message_id") and match["status"] == "playing":
                await ctx.edit_message(match["message_id"], view=None)

    # --------------------------------------------------------- résultats
    async def _results(self, ctx: GameContext) -> GameResult:
        players = await ctx.db.participant_ids(ctx.event_id)
        played = {s["user_id"] for s in await ctx.db.submissions(ctx.event_id)}
        stats = ctx.state["stats"]
        final = ctx.state["rounds"][-1][0]
        champion = final["winner"]
        # Pas de victoire sur simple exemption : il faut avoir gagné au moins un duel.
        if champion is not None and stats[str(champion)]["won"] == 0:
            champion = None

        def reached(uid: int) -> int:
            return max((m["tour"] for r in ctx.state["rounds"] for m in r if uid in m["players"]), default=-1)

        ranking = sorted(players, key=lambda u: (u != champion, -reached(u), -stats[str(u)]["won"],
                                                 -stats[str(u)]["manches"], players.index(u)))
        if ctx.state["duel"]:
            summary = f"{self._score_line(final)}\n{self._verdict(final)}" if final["players"][1] else ""
        else:
            summary = (f"🏆 **Vainqueur du tournoi : <@{champion}>**" if champion
                       else "*Aucun finaliste n'a gagné de duel : tournoi sans vainqueur.*")
        lines = [
            f"{medal(i)} <@{uid}> · {stats[str(uid)]['won']} duel{'s' if stats[str(uid)]['won'] > 1 else ''} gagné"
            f"{'s' if stats[str(uid)]['won'] > 1 else ''} · {stats[str(uid)]['manches']} manche"
            f"{'s' if stats[str(uid)]['manches'] > 1 else ''}"
            for i, uid in enumerate(ranking[:10])
        ]
        summary += "\n\n**Classement**\n" + "\n".join(lines)
        ctx.state["champion"] = champion
        return GameResult(
            ranking=ranking,
            scores={uid: stats[str(uid)]["won"] for uid in players},
            winners=[champion] if champion else [],
            summary=summary,
            active=[uid for uid in players if uid in played],
        )
