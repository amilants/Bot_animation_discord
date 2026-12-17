"""Loup-Garou : 6 à 20 joueurs, sans maître du jeu humain.

Déroulé : distribution → nuit (Cupidon, Salvateur, Voyante, Renard, loups) → sorcière (30 s)
→ résolution de la nuit → jour (capitaine au premier jour, débat, vote, second tour) → nuit…
Les morts en chaîne (amoureux, tir du chasseur) et la succession du capitaine sont résolus
avant la vérification des conditions de victoire.

Confidentialité : les rôles ne passent que par des réponses privées (éphémères) et des MP.
Les loups discutent dans un salon temporaire privé si le bot peut le créer (permissions
« Gérer les salons » et « Gérer les rôles »), sinon par un relais privé tenu par le bot.
Toute action est revérifiée côté bot : partie, joueur inscrit, vivant, rôle, phase (jeton).
"""
from __future__ import annotations

import logging
import secrets
from collections import Counter
from typing import Any

import discord

from database import ACTIVE_STATUSES
from games.base import NOT_REGISTERED, TOO_LATE, Game, GameContext, GameResult
from ui import ERROR, NEUTRAL, SUNSET, SUNSHINE, AnimButton, brand, edit_card, send_ephemeral, v2_kwargs
from utils import discord_ts

log = logging.getLogger(__name__)

rng = secrets.SystemRandom()

NIGHT_COLOR = 0x6660AD

NIGHT_SECONDS = 60
WITCH_SECONDS = 30
CAPTAIN_SECONDS = 60
VOTE_SECONDS = 60
RUNOFF_SECONDS = 30
HUNTER_SECONDS = 30
SUCCESSOR_SECONDS = 30
REVEAL_ROLES = True  # rôle des morts révélé au village
MAX_CYCLES = 10
MAX_IDLE_CYCLES = 3
RELAY_KEEP = 15  # messages de meute conservés en mode relais
RELAY_MAX_LENGTH = 300
PRIVATE_TIMEOUT = 900  # durée de vie des menus privés (un nouveau clic en redonne un)

WOLF, VILLAGER, SEER, WITCH, HUNTER, CUPID, GUARD, FOX = (
    "loup", "villageois", "voyante", "sorciere", "chasseur", "cupidon", "salvateur", "renard")

ROLES: dict[str, dict[str, str]] = {
    WOLF: {"name": "Loup-garou", "emoji": "🐺", "camp": "Loups",
           "power": "Chaque nuit, vote avec la meute pour dévorer un joueur qui n'est pas un loup.",
           "goal": "Éliminer les villageois jusqu'à être au moins aussi nombreux qu'eux."},
    VILLAGER: {"name": "Villageois", "emoji": "🧑‍🌾", "camp": "Village",
               "power": "Aucun pouvoir : débat et vote de jour.",
               "goal": "Éliminer tous les loups-garous."},
    SEER: {"name": "Voyante", "emoji": "🔮", "camp": "Village",
           "power": "Chaque nuit, découvre le rôle exact d'un autre joueur vivant.",
           "goal": "Éliminer tous les loups-garous."},
    WITCH: {"name": "Sorcière", "emoji": "🧪", "camp": "Village",
            "power": ("Une potion de vie et une potion de mort pour toute la partie. Tu agis pendant les "
                      f"{WITCH_SECONDS} dernières secondes de la nuit, après le vote des loups."),
            "goal": "Éliminer tous les loups-garous."},
    HUNTER: {"name": "Chasseur", "emoji": "🏹", "camp": "Village",
             "power": f"À ta mort, tu peux éliminer un survivant ({HUNTER_SECONDS} s pour choisir).",
             "goal": "Éliminer tous les loups-garous."},
    CUPID: {"name": "Cupidon", "emoji": "💘", "camp": "Village",
            "power": "La première nuit, lie deux joueurs (toi compris) : si l'un meurt, l'autre aussi.",
            "goal": "Éliminer tous les loups-garous."},
    GUARD: {"name": "Salvateur", "emoji": "🛡️", "camp": "Village",
            "power": ("Chaque nuit, protège un joueur (toi compris) de l'attaque des loups, "
                      "jamais le même deux nuits de suite."),
            "goal": "Éliminer tous les loups-garous."},
    FOX: {"name": "Renard", "emoji": "🦊", "camp": "Village",
          "power": ("Chaque nuit, flaire un joueur et ses deux voisins vivants : tu sais si au moins un loup "
                    "s'y cache. Si aucun loup n'est détecté, tu perds ton pouvoir."),
          "goal": "Éliminer tous les loups-garous."},
}

SPECIAL_SETS = {
    "A": [SEER, WITCH],
    "B": [SEER, WITCH, HUNTER],
    "C": [SEER, WITCH, HUNTER, CUPID],
    "D": [SEER, WITCH, HUNTER, CUPID, GUARD],
    "E": [SEER, WITCH, HUNTER, CUPID, GUARD, FOX],
}
# joueurs : (loups, villageois ordinaires, rôles spéciaux)
COMPOSITION = {
    6: (1, 3, "A"), 7: (2, 3, "A"), 8: (2, 3, "B"), 9: (2, 3, "C"), 10: (2, 3, "D"),
    11: (3, 3, "D"), 12: (3, 4, "D"), 13: (3, 4, "E"), 14: (3, 5, "E"), 15: (4, 5, "E"),
    16: (4, 6, "E"), 17: (4, 7, "E"), 18: (5, 7, "E"), 19: (5, 8, "E"), 20: (5, 9, "E"),
}

OUTCOME_TITLES = {
    "village": "Victoire du village",
    "loups": "Victoire de la meute",
    "couple": "Victoire des amoureux",
    "draw": "Match nul",
}


# ------------------------------------------------------------------ règles pures
def build_roles(n: int) -> list[str]:
    """Liste exacte des rôles pour n joueurs (non mélangée)."""
    if n not in COMPOSITION:
        raise ValueError(f"Le Loup-Garou se joue de 6 à 20 joueurs (reçu : {n}).")
    wolves, villagers, specials = COMPOSITION[n]
    roles = [WOLF] * wolves + [VILLAGER] * villagers + list(SPECIAL_SETS[specials])
    if len(roles) != n:
        raise ValueError(f"Composition incohérente pour {n} joueurs.")
    return roles


def deal_roles(players: list[int], rand: Any = rng) -> dict[str, str]:
    roles = build_roles(len(players))
    rand.shuffle(roles)
    return {str(uid): role for uid, role in zip(players, roles)}


def camp_of(state: dict, uid: int) -> str:
    if is_mixed_couple(state) and uid in state["lovers"]:
        return "couple"
    return "loups" if state["roles"][str(uid)] == WOLF else "village"


def is_mixed_couple(state: dict) -> bool:
    lovers = state.get("lovers")
    if not lovers:
        return False
    a, b = lovers
    return (state["roles"][str(a)] == WOLF) != (state["roles"][str(b)] == WOLF)


def check_victory(state: dict) -> str | None:
    """None si la partie continue, sinon 'draw', 'couple', 'village' ou 'loups'."""
    alive = set(state["alive"])
    if not alive:
        return "draw"
    couple_alive = is_mixed_couple(state) and all(uid in alive for uid in state["lovers"])
    if couple_alive and alive == set(state["lovers"]):
        return "couple"
    wolves = sum(1 for uid in alive if state["roles"][str(uid)] == WOLF)
    others = len(alive) - wolves
    if wolves == 0:
        return None if couple_alive else "village"
    if wolves >= others:
        return None if couple_alive else "loups"
    return None


def winners_for(state: dict, outcome: str) -> list[int]:
    """Gagnants (morts compris), sans les joueurs qui ont abandonné."""
    if outcome == "draw":
        return []
    abandoned = set(state.get("abandoned", []))
    return [uid for uid in state["players"] if camp_of(state, uid) == outcome and uid not in abandoned]


def fox_targets(order: list[int], alive: list[int], target: int) -> list[int]:
    """Le joueur flairé et ses deux voisins vivants (ordre circulaire fixé au départ)."""
    living = [uid for uid in order if uid in alive]
    if len(living) < 3:
        return living
    i = living.index(target)
    return [living[i - 1], target, living[(i + 1) % len(living)]]


def top_choices(votes: dict[str, int], weights: dict[int, int] | None = None) -> list[int]:
    """Candidats ex æquo en tête (vide si aucun vote)."""
    count: Counter[int] = Counter()
    for voter, target in votes.items():
        count[int(target)] += (weights or {}).get(int(voter), 1)
    if not count:
        return []
    best = max(count.values())
    return sorted(uid for uid, n in count.items() if n == best)


# ------------------------------------------------------------------ composants privés
async def _run_choice(interaction: discord.Interaction, game: "WerewolfGame", event_id: int,
                      kind: str, token: int, values: list[str]) -> None:
    engine = getattr(interaction.client, "engine", None)
    if engine is None:
        await send_ephemeral(interaction, "Le bot démarre, réessaie dans un instant.")
        return
    try:
        await engine.run_game_action(
            interaction, event_id, lambda ctx: game.on_choice(ctx, interaction, kind, token, values))
    except Exception:
        log.exception("Loup-Garou : erreur sur l'action %s", kind)
        try:
            await send_ephemeral(interaction, "Une erreur est survenue. Réessaie ou préviens un organisateur.")
        except discord.HTTPException:
            pass


class ChoiceSelect(discord.ui.Select):
    def __init__(self, game: "WerewolfGame", event_id: int, kind: str, token: int,
                 options: list[discord.SelectOption], *, placeholder: str, max_values: int = 1) -> None:
        super().__init__(placeholder=placeholder, options=options[:25], min_values=max_values,
                         max_values=max_values)
        self.game, self.event_id, self.kind, self.token = game, event_id, kind, token

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        await interaction.response.defer(ephemeral=True)
        await _run_choice(interaction, self.game, self.event_id, self.kind, self.token, list(self.values))


class ChoiceButton(discord.ui.Button):
    def __init__(self, game: "WerewolfGame", event_id: int, kind: str, token: int, *, label: str,
                 emoji: str | None = None, style: discord.ButtonStyle = discord.ButtonStyle.secondary,
                 value: str = "") -> None:
        super().__init__(label=label, emoji=emoji, style=style)
        self.game, self.event_id, self.kind, self.token, self.value = game, event_id, kind, token, value

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        await interaction.response.defer(ephemeral=True)
        await _run_choice(interaction, self.game, self.event_id, self.kind, self.token, [self.value])


class RelayModal(discord.ui.Modal, title="Message à la meute"):
    text = discord.ui.TextInput(label="Ton message", style=discord.TextStyle.paragraph,
                                max_length=RELAY_MAX_LENGTH)

    def __init__(self, game: "WerewolfGame", event_id: int, token: int) -> None:
        super().__init__()
        self.game, self.event_id, self.token = game, event_id, token

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await _run_choice(interaction, self.game, self.event_id, "relay", self.token, [str(self.text.value)])


class RelayButton(discord.ui.Button):
    def __init__(self, game: "WerewolfGame", event_id: int, token: int) -> None:
        super().__init__(label="Écrire à la meute", emoji="✉️", style=discord.ButtonStyle.secondary)
        self.game, self.event_id, self.token = game, event_id, token

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        await interaction.response.send_modal(RelayModal(self.game, self.event_id, self.token))


async def _private(interaction: discord.Interaction, embed: discord.Embed,
                   view: discord.ui.View | None = None) -> None:
    """Réponse privée (carte), avec ou sans menu."""
    kwargs: dict[str, Any] = {"embed": embed, "ephemeral": True}
    if view is not None and view.children:
        kwargs["view"] = view
    kwargs = v2_kwargs(kwargs)
    if kwargs.get("view") is not None:
        kwargs["view"].timeout = PRIVATE_TIMEOUT
    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)


def _clean(text: str) -> str:
    return discord.utils.escape_mentions(discord.utils.escape_markdown(text))


# ------------------------------------------------------------------ jeu
class WerewolfGame(Game):
    key = "loup_garou"
    name = "Loup-Garou"
    emoji = "🐺"
    color = NIGHT_COLOR
    short = "Village contre meute : démasquez les loups avant qu'ils ne dévorent tout le monde."
    rules = (
        "• **6 à 20 joueurs**, sans maître du jeu : le bot mène la partie.\n"
        "• Chacun reçoit **un rôle secret** en privé (bouton **Mon rôle**). Ne le montre à personne, "
        "ni capture d'écran ni MP.\n"
        f"• **Nuit ({NIGHT_SECONDS} s)** : les rôles concernés agissent en privé avec **Action de nuit**. "
        "Les loups discutent dans leur espace secret et votent pour leur victime. "
        f"La Sorcière agit ensuite ({WITCH_SECONDS} s).\n"
        "• **Jour** : annonce des morts, élection du capitaine (premier jour), débat, puis **vote secret** : "
        "le plus désigné est éliminé. Égalité : second tour, puis personne. Le capitaine compte double.\n"
        "• Les morts deviennent spectateurs : plus de vote, plus d'action.\n"
        "• Pendant la partie, seuls les joueurs vivants écrivent dans le salon, le jour uniquement : "
        "la nuit, silence complet.\n"
        "• **Village** : éliminer tous les loups. **Meute** : être au moins aussi nombreux que les autres. "
        "**Amoureux de camps opposés** : rester seuls survivants.\n"
        "• Rôles : Loup-garou, Villageois, Voyante, Sorcière, Chasseur, Cupidon, Salvateur, Renard "
        "(selon le nombre de joueurs).\n"
        "• Abandonner (bouton dans **Mon rôle**) : éliminé à la prochaine résolution, sans XP."
    )
    default_duration = 180  # option « durée » de /animation lancer = durée du débat
    min_duration = 60
    max_duration = 600
    min_players = 6
    max_places = 20
    registration_seconds = None  # pas de délai : inscriptions ouvertes jusqu'au « Démarrer » ou à 20 joueurs

    def build_config(self, duration: int | None) -> dict:
        return {"duration": self.clamp_duration(duration)}

    def describe_config(self, config: dict) -> str:
        return (f"6 à 20 joueurs · nuit {NIGHT_SECONDS} s · débat {config.get('duration', self.default_duration)} s"
                f" · vote {VOTE_SECONDS} s")

    # --------------------------------------------------------- points d'intégration
    async def launch_error(self, db: Any, guild_id: int, channel_id: int) -> str | None:
        for event in await db.list_events(guild_id, ACTIVE_STATUSES):
            if event["game_type"] == self.key and event["channel_id"] == channel_id:
                return (f"Une partie de Loup-Garou (#{event['id']}) est déjà ouverte dans ce salon. "
                        "Attends qu'elle se termine.")
        return None

    async def join_error(self, db: Any, event: dict, user_id: int) -> str | None:
        for other in await db.list_events(event["guild_id"], ACTIVE_STATUSES):
            if other["id"] != event["id"] and other["game_type"] == self.key \
                    and await db.is_participant(other["id"], user_id):
                return f"Tu participes déjà à une autre partie de Loup-Garou (#{other['id']})."
        return None

    # --------------------------------------------------------- outils
    @staticmethod
    def _role(state: dict, uid: int) -> str:
        return state["roles"][str(uid)]

    def _name(self, state: dict, uid: int) -> str:
        return state.get("names", {}).get(str(uid)) or f"Joueur {state['players'].index(uid) + 1}"

    def _alive_with(self, state: dict, role: str) -> list[int]:
        return [uid for uid in state["alive"] if self._role(state, uid) == role]

    def _role_label(self, role: str) -> str:
        info = ROLES[role]
        return f"{info['emoji']} {info['name']}"

    def _options(self, state: dict, uids: list[int]) -> list[discord.SelectOption]:
        return [discord.SelectOption(label=self._name(state, uid)[:100], value=str(uid)) for uid in uids[:25]]

    def _next_token(self, ctx: GameContext) -> int:
        ctx.state["token"] = int(ctx.state.get("token", 0)) + 1
        return ctx.state["token"]

    def _embed(self, title: str, description: str, color: int, module: str = "Loup-Garou") -> discord.Embed:
        embed = discord.Embed(title=title[:256], description=description[:4000], color=color)
        brand(embed, module)
        return embed

    def _public_view(self, ctx: GameContext, *buttons: tuple[str, str, str, discord.ButtonStyle]) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        token = str(ctx.state["token"])
        for action, label, emoji, style in buttons:
            view.add_item(AnimButton(ctx.event_id, action, token, label=label, emoji=emoji, style=style))
        view.add_item(AnimButton(ctx.event_id, "lg_role", "", label="Mon rôle", emoji="🎭"))
        view.add_item(AnimButton(ctx.event_id, "interrupt", "", label="Interrompre", emoji="⛔",
                                 style=discord.ButtonStyle.secondary))
        return view

    async def _close_public(self, ctx: GameContext) -> None:
        message_id = ctx.state.pop("msg", None)
        if message_id:
            await ctx.edit_message(message_id, view=None)

    async def _post(self, ctx: GameContext, embed: discord.Embed, view: discord.ui.View | None = None,
                    *, interactive: bool = False) -> None:
        if interactive:
            await self._close_public(ctx)
        kwargs: dict[str, Any] = {"embed": embed}
        if view is not None:
            kwargs["view"] = view
        message = await ctx.send(**kwargs)
        if interactive:
            ctx.state["msg"] = message.id

    def _survivors(self, state: dict) -> str:
        return " · ".join(f"<@{uid}>" for uid in state["alive"]) or "—"

    def _death_lines(self, state: dict, dead: list[int]) -> str:
        if not dead:
            return ""
        if REVEAL_ROLES:
            return "\n".join(f"💀 <@{uid}> · était **{self._role_label(self._role(state, uid))}**" for uid in dead)
        return "\n".join(f"💀 <@{uid}>" for uid in dead)

    def _note(self, state: dict, uid: int, text: str) -> None:
        notes = state.setdefault("notes", {}).setdefault(str(uid), [])
        notes.append(text)
        del notes[:-10]

    # --------------------------------------------------------- Discord : noms, MP, salon des loups
    async def _guild(self, ctx: GameContext) -> Any:
        try:
            channel = await ctx.engine.get_channel(ctx.event["channel_id"])
        except Exception:
            return None, None
        return channel, getattr(channel, "guild", None)

    async def _member(self, guild: Any, uid: int) -> Any:
        if guild is None:
            return None
        member = guild.get_member(uid) if hasattr(guild, "get_member") else None
        if member is None and hasattr(guild, "fetch_member"):
            try:
                member = await guild.fetch_member(uid)
            except discord.HTTPException:
                member = None
        return member

    async def _dm(self, ctx: GameContext, uid: int, embed: discord.Embed) -> bool:
        bot = ctx.engine.bot
        try:
            user = bot.get_user(uid) if hasattr(bot, "get_user") else None
            if user is None and hasattr(bot, "fetch_user"):
                user = await bot.fetch_user(uid)
            if user is None:
                return False
            await user.send(**v2_kwargs({"embed": embed}))
            return True
        except Exception:  # MP fermés ou utilisateur introuvable : le bouton « Mon rôle » suffit
            return False

    def _wolf_overwrites(self, guild: Any, wolves: list[int], *, can_write: bool) -> dict:
        """Permissions du salon des loups : invisible pour @everyone, seuls le bot et les loups vivants y accèdent."""
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                  embed_links=True, manage_channels=True, manage_roles=True),
        }
        for uid in wolves:
            overwrites[discord.Object(id=uid, type=discord.Member)] = discord.PermissionOverwrite(
                view_channel=True, send_messages=can_write, read_message_history=True, add_reactions=can_write)
        return overwrites

    async def _create_wolf_channel(self, ctx: GameContext, channel: Any, guild: Any, wolves: list[int]) -> int | None:
        if guild is None or not hasattr(guild, "create_text_channel"):
            return None
        # Permissions sur la catégorie du salon de jeu (ou sur le serveur s'il n'y en a pas) :
        # « Gérer les salons » et « Gérer les permissions » suffisent au niveau de la catégorie.
        category = getattr(channel, "category", None)
        perms = category.permissions_for(guild.me) if category is not None else guild.me.guild_permissions
        if not (perms.manage_channels and perms.manage_roles):
            return None
        created = None
        try:
            created = await guild.create_text_channel(
                f"meute-{ctx.event_id}",
                overwrites=self._wolf_overwrites(guild, wolves, can_write=True),
                category=getattr(channel, "category", None),
                reason=f"Loup-Garou #{ctx.event_id} : espace privé temporaire",
            )
            everyone = created.permissions_for(guild.default_role)
            if everyone.view_channel or not created.permissions_for(guild.me).send_messages:
                raise RuntimeError("permissions effectives incorrectes")
            return created.id
        except Exception as exc:
            log.warning("Loup-Garou #%s : salon privé impossible (%s), relais privé utilisé.", ctx.event_id, exc)
            if created is not None:
                try:
                    await created.delete(reason="Permissions incorrectes")
                except Exception:
                    pass
            return None

    # ----------------------------------------------- salon principal : qui peut écrire
    @staticmethod
    def _snapshot(channel: Any) -> list | None:
        """Permissions d'origine du salon de jeu, pour les rétablir à la fin."""
        overwrites = getattr(channel, "overwrites", None)
        if not isinstance(overwrites, dict) or not hasattr(channel, "edit"):
            return None
        snapshot = []
        for target, overwrite in overwrites.items():
            allow, deny = overwrite.pair()
            kind = "role" if isinstance(target, discord.Role) or getattr(target, "type", None) is discord.Role \
                else "member"
            snapshot.append([target.id, kind, allow.value, deny.value])
        return snapshot

    @staticmethod
    def _from_snapshot(snapshot: list) -> dict:
        return {
            discord.Object(id=tid, type=discord.Role if kind == "role" else discord.Member):
                discord.PermissionOverwrite.from_pair(discord.Permissions(allow), discord.Permissions(deny))
            for tid, kind, allow, deny in snapshot
        }

    def _writers(self, state: dict) -> list[int] | None:
        """Joueurs autorisés à écrire (None = permissions d'origine)."""
        phase = state.get("phase")
        if phase == "finished":
            return None
        if phase in ("night", "witch"):
            return []
        return sorted(state["alive"])

    async def _sync_main(self, ctx: GameContext, *, restore: bool = False) -> None:
        """La nuit personne n'écrit dans le salon de jeu ; le jour, seuls les participants vivants."""
        state = ctx.state
        snapshot = state.get("main_snapshot")
        if snapshot is None:
            return
        writers = None if restore else self._writers(state)
        if writers == state.get("main_writers") and not restore:
            return
        try:
            channel = await ctx.engine.get_channel(ctx.event["channel_id"])
            guild = channel.guild
            perms = channel.permissions_for(guild.me)
            if not (perms.manage_roles or guild.me.guild_permissions.administrator):
                if not state.get("main_warned"):
                    state["main_warned"] = True
                    log.warning("Loup-Garou #%s : le bot n'a pas « Gérer les permissions » sur le salon de jeu, "
                                "le salon reste ouvert à tous.", ctx.event_id)
                return
            overwrites = self._from_snapshot(snapshot)
            if writers is not None:
                me = guild.me
                for target, overwrite in overwrites.items():
                    if target.id != me.id:
                        overwrite.update(send_messages=None, send_messages_in_threads=None,
                                         create_public_threads=None, create_private_threads=None)
                everyone = discord.Object(id=guild.default_role.id, type=discord.Role)
                base = overwrites.get(everyone) or next(
                    (o for t, o in overwrites.items() if t.id == guild.default_role.id), None)
                if base is None:
                    base = discord.PermissionOverwrite()
                    overwrites[everyone] = base
                base.update(send_messages=False, send_messages_in_threads=False,
                            create_public_threads=False, create_private_threads=False)
                bot_key = next((t for t in overwrites if t.id == me.id), discord.Object(id=me.id, type=discord.Member))
                bot = overwrites.get(bot_key) or discord.PermissionOverwrite()
                bot.update(view_channel=True, send_messages=True, embed_links=True, read_message_history=True)
                overwrites[bot_key] = bot
                for uid in writers:
                    key = next((t for t in overwrites if t.id == uid), discord.Object(id=uid, type=discord.Member))
                    overwrite = overwrites.get(key) or discord.PermissionOverwrite()
                    overwrite.update(send_messages=True)
                    overwrites[key] = overwrite
            await channel.edit(overwrites=overwrites, reason=f"Loup-Garou #{ctx.event_id}")
            state["main_writers"] = writers
            if restore:
                state["main_snapshot"] = None
        except Exception as exc:
            log.warning("Loup-Garou #%s : permissions du salon de jeu non modifiées (%s)", ctx.event_id, exc)

    async def _wolf_channel(self, ctx: GameContext) -> Any:
        channel_id = ctx.state.get("wolf_channel")
        if not channel_id:
            return None
        try:
            return await ctx.engine.get_channel(channel_id)
        except Exception:
            return None

    async def _update_wolf_access(self, ctx: GameContext, *, can_write: bool) -> None:
        wolf_channel = await self._wolf_channel(ctx)
        if wolf_channel is None:
            return
        try:
            await wolf_channel.edit(overwrites=self._wolf_overwrites(
                wolf_channel.guild, self._alive_with(ctx.state, WOLF), can_write=can_write))
        except Exception as exc:
            log.warning("Loup-Garou #%s : permissions du salon privé non mises à jour (%s)", ctx.event_id, exc)

    async def _delete_wolf_channel(self, ctx: GameContext) -> None:
        wolf_channel = await self._wolf_channel(ctx)
        ctx.state["wolf_channel"] = None
        if wolf_channel is None:
            return
        try:
            await wolf_channel.delete(reason=f"Fin du Loup-Garou #{ctx.event_id}")
        except Exception as exc:
            log.warning("Loup-Garou #%s : salon privé non supprimé (%s)", ctx.event_id, exc)

    async def _wolf_post(self, ctx: GameContext, embed: discord.Embed, view: discord.ui.View | None = None) -> None:
        wolf_channel = await self._wolf_channel(ctx)
        if wolf_channel is None:
            return
        old = ctx.state.pop("wolf_msg", None)
        try:
            if old:
                await edit_card(wolf_channel.get_partial_message(old), view=None)
            kwargs: dict[str, Any] = {"embed": embed}
            if view is not None:
                kwargs["view"] = view
            message = await wolf_channel.send(**v2_kwargs(kwargs))
            if view is not None:
                ctx.state["wolf_msg"] = message.id
        except Exception as exc:
            log.warning("Loup-Garou #%s : message de meute non publié (%s)", ctx.event_id, exc)

    def _pack_embed(self, ctx: GameContext) -> discord.Embed:
        state = ctx.state
        wolves = self._alive_with(state, WOLF)
        votes = state["night"]["wolf_votes"]
        tally = Counter(int(t) for t in votes.values())
        lines = [f"<@{uid}> · **{n}** voix" for uid, n in tally.most_common()]
        embed = self._embed(
            f"La meute — Nuit {state['cycle']:02d}",
            f"**Alliés vivants** : {' · '.join(f'<@{u}>' for u in wolves)}\n\n"
            f"Choisissez votre victime avant {discord_ts(state['deadline'], 'R')}. "
            "Chaque loup vote, et peut changer d'avis jusqu'à la clôture.",
            NIGHT_COLOR, "Loup-Garou · Meute",
        )
        embed.add_field(name="Votes de la meute", value="\n".join(lines) or "Aucun vote pour l'instant.", inline=False)
        embed.set_footer(text="Espace privé : seuls les loups vivants le voient. Ne pas partager.")
        return embed

    async def _refresh_pack(self, ctx: GameContext) -> None:
        wolf_channel = await self._wolf_channel(ctx)
        message_id = ctx.state.get("wolf_msg")
        if wolf_channel is None or not message_id:
            return
        try:
            await edit_card(wolf_channel.get_partial_message(message_id), embed=self._pack_embed(ctx),
                            view=self._pack_view(ctx))
        except Exception as exc:
            log.warning("Loup-Garou #%s : décompte de la meute non mis à jour (%s)", ctx.event_id, exc)

    def _pack_view(self, ctx: GameContext) -> discord.ui.View:
        view = discord.ui.View(timeout=None)
        view.add_item(AnimButton(ctx.event_id, "lg_night", str(ctx.state["token"]), label="Voter",
                                 emoji="🐺", style=discord.ButtonStyle.danger))
        return view

    # --------------------------------------------------------- démarrage
    async def start(self, ctx: GameContext) -> GameResult | None:
        players = await ctx.db.participant_ids(ctx.event_id)
        order = list(players)
        rng.shuffle(order)
        state = ctx.state
        state.update(
            players=players, order=order, roles=deal_roles(players), alive=list(players), names={},
            cycle=0, token=0, lovers=None, captain=None, captain_done=False, potions={"life": True, "death": True},
            guard_last=None, fox_power=True, hunter_used=False, pending=[], abandoned=[], abandon_requests=[],
            notes={}, relay=[], cycles_done=0, idle_cycles=0, deaths_this_cycle=0, started_at=ctx.now,
            wolf_channel=None, after=None,
        )
        channel, guild = await self._guild(ctx)
        for uid in players:
            member = await self._member(guild, uid)
            if member is not None:
                state["names"][str(uid)] = getattr(member, "display_name", None) or str(member)
        wolves = self._alive_with(state, WOLF)
        if len(wolves) >= 2:  # un loup seul n'a personne à qui parler : pas d'espace privé
            state["wolf_channel"] = await self._create_wolf_channel(ctx, channel, guild, wolves)
        state["main_snapshot"] = self._snapshot(channel)
        await self._sync_main(ctx)
        for uid in players:
            await self._dm(ctx, uid, self._role_embed(ctx, uid))

        counts = Counter(state["roles"].values())
        plural = {WOLF: ("loup-garou", "loups-garous"), VILLAGER: ("villageois", "villageois")}
        composition = " · ".join(
            f"{ROLES[r]['emoji']} {counts[r]} {plural[r][counts[r] > 1]}"
            if r in (WOLF, VILLAGER) else self._role_label(r)
            for r in (WOLF, VILLAGER, SEER, WITCH, HUNTER, CUPID, GUARD, FOX) if counts[r]
        )
        embed = self._embed(
            "Les nuits de Sunshine",
            f"**{len(players)} joueurs** · les rôles sont distribués.\n\n"
            "Consulte ton rôle en privé avec **Mon rôle** (également envoyé en MP si tes MP sont ouverts).\n"
            "Ne révèle ton rôle à personne : ni capture d'écran, ni message privé.",
            SUNSHINE,
        )
        embed.add_field(name="Composition", value=composition, inline=False)
        embed.add_field(name="Joueurs", value=self._survivors(state), inline=False)
        embed.set_footer(text="Le premier soir tombe…")
        await self._post(ctx, embed, self._public_view(ctx), interactive=True)
        await self._begin_night(ctx)
        return None

    # --------------------------------------------------------- nuit
    async def _begin_night(self, ctx: GameContext) -> None:
        state = ctx.state
        state["cycle"] += 1
        state["phase"] = "night"
        state["night"] = {"wolf_votes": {}, "guard": None, "seer": None, "fox": None, "victim": None,
                          "save": False, "poison": None, "witch_seen": False}
        self._next_token(ctx)
        deadline = ctx.set_deadline(NIGHT_SECONDS)
        state["night_end"] = deadline + WITCH_SECONDS
        embed = self._embed(
            f"Nuit {state['cycle']:02d} — Le village s'endort",
            f"Survivants : **{len(state['alive'])}/{len(state['players'])}** · Fin {discord_ts(state['night_end'], 'R')}\n\n"
            "Les personnages concernés effectuent leurs actions en privé avec **Action de nuit**.",
            NIGHT_COLOR,
        )
        embed.set_footer(text="Silence : personne n'écrit dans le salon pendant la nuit")
        await self._post(ctx, embed, self._public_view(
            ctx, ("lg_night", "Action de nuit", "🌙", discord.ButtonStyle.primary)), interactive=True)
        await self._sync_main(ctx)
        await self._update_wolf_access(ctx, can_write=True)
        await self._wolf_post(ctx, self._pack_embed(ctx), self._pack_view(ctx))

    async def _end_wolf_vote(self, ctx: GameContext) -> None:
        state = ctx.state
        night = state["night"]
        if state["cycle"] == 1 and not state["lovers"] and self._cupid_can_act(state):
            pair = rng.sample(list(state["alive"]), 2)
            state["lovers"] = sorted(pair)
            cupid = self._alive_with(state, CUPID)[0]
            self._note(state, cupid, f"Le hasard a lié {self._name(state, pair[0])} et {self._name(state, pair[1])}.")
            await self._tell_lovers(ctx)
        targets = {str(v): t for v, t in night["wolf_votes"].items()
                   if int(v) in state["alive"] and self._role(state, int(v)) == WOLF
                   and int(t) in state["alive"] and self._role(state, int(t)) != WOLF}
        tied = top_choices(targets)
        victim = rng.choice(tied) if tied else None
        if victim is not None and night["guard"] is not None and int(night["guard"]) == victim:
            victim = None  # protégé par le Salvateur
        night["victim"] = victim
        state["phase"] = "witch"  # même jeton que la nuit : le bouton « Action de nuit » reste valable
        ctx.set_deadline(WITCH_SECONDS)
        witches = self._alive_with(state, WITCH)
        if witches and (state["potions"]["life"] or state["potions"]["death"]):
            await self._dm(ctx, witches[0], self._embed(
                "À toi de jouer", f"Ouvre **Action de nuit** dans le salon de la partie : tu as {WITCH_SECONDS} s.",
                NIGHT_COLOR, "Loup-Garou · Sorcière"))
        await self._wolf_post(ctx, self._embed(
            f"La meute — Nuit {state['cycle']:02d}",
            "Le vote de la meute est clos." + (f" Victime désignée : <@{tied[0]}>." if len(tied) == 1 else
                                               " Victime désignée parmi les ex æquo." if tied else
                                               " Aucun vote : pas d'attaque cette nuit."),
            NIGHT_COLOR, "Loup-Garou · Meute"))

    def _cupid_can_act(self, state: dict) -> bool:
        return bool(self._alive_with(state, CUPID)) and len(state["alive"]) >= 2

    async def _tell_lovers(self, ctx: GameContext) -> None:
        a, b = ctx.state["lovers"]
        for uid, other in ((a, b), (b, a)):
            self._note(ctx.state, uid, f"Tu es amoureux·se de {self._name(ctx.state, other)}.")
            await self._dm(ctx, uid, self._embed(
                "Coup de foudre 💘", f"Tu es lié·e à <@{other}>. Si l'un de vous meurt, l'autre aussi.\n"
                "Tu ne connais pas son rôle.", NIGHT_COLOR, "Loup-Garou · Amoureux"))

    async def _resolve_night(self, ctx: GameContext) -> GameResult | None:
        state = ctx.state
        state["phase"] = "dawn"
        night = state["night"]
        state["guard_last"] = night["guard"]  # aucune protection cette nuit : plus de restriction
        kills: list[int] = []
        if night["victim"] is not None and not night["save"]:
            kills.append(int(night["victim"]))
        if night["poison"] is not None:
            kills.append(int(night["poison"]))
        kills += [uid for uid in state["abandon_requests"] if uid in state["alive"]]
        state["abandoned"] += [uid for uid in state["abandon_requests"] if uid not in state["abandoned"]]
        state["abandon_requests"] = []
        await self._close_public(ctx)
        await self._update_wolf_access(ctx, can_write=False)
        await self._wolf_post(ctx, self._embed(
            "Le jour se lève", "L'espace de la meute est en lecture seule jusqu'à la prochaine nuit.",
            NIGHT_COLOR, "Loup-Garou · Meute"))
        dead = await self._kill(ctx, list(dict.fromkeys(kills)))
        state["deaths_this_cycle"] += len(dead)
        await self._sync_main(ctx)  # le jour se lève : les survivants peuvent parler
        body = self._death_lines(state, dead) or "Personne n'est mort cette nuit."
        embed = self._embed(f"Jour {state['cycle']:02d} — Le village se réveille", body, SUNSET)
        embed.add_field(name="Survivants", value=f"**{len(state['alive'])}** · {self._survivors(state)}"[:1024],
                        inline=False)
        await self._post(ctx, embed)
        state["after"] = "day"
        return await self._continue(ctx)

    # --------------------------------------------------------- morts en chaîne
    async def _kill(self, ctx: GameContext, uids: list[int]) -> list[int]:
        state = ctx.state
        queue = [uid for uid in uids if uid in state["alive"]]
        dead: list[int] = []
        wolf_died = False
        while queue:
            uid = queue.pop(0)
            if uid not in state["alive"]:
                continue
            state["alive"].remove(uid)
            dead.append(uid)
            role = self._role(state, uid)
            wolf_died = wolf_died or role == WOLF
            if state["lovers"] and uid in state["lovers"]:
                other = state["lovers"][0] if state["lovers"][1] == uid else state["lovers"][1]
                if other in state["alive"]:
                    queue.append(other)
            if role == HUNTER and not state["hunter_used"]:
                state["hunter_used"] = True
                hunters = [p for p in state["pending"] if p["type"] == "hunter"]
                state["pending"].insert(len(hunters), {"type": "hunter", "uid": uid})
            if state["captain"] == uid:
                state["captain"] = None
                state["pending"].append({"type": "successor", "uid": uid})
        if wolf_died:  # les morts n'arrivent qu'aux résolutions : salon fermé à l'écriture
            await self._update_wolf_access(ctx, can_write=False)
        if dead:
            await self._sync_main(ctx)  # les morts deviennent spectateurs
        return dead

    async def _continue(self, ctx: GameContext) -> GameResult | None:
        """Traite les tirs et successions en attente, puis vérifie la victoire et enchaîne."""
        state = ctx.state
        while state["pending"]:
            item = state["pending"][0]
            if item["type"] == "hunter":
                if not state["alive"]:
                    state["pending"].pop(0)
                    continue
                return await self._begin_hunter(ctx, item["uid"])
            if item["type"] == "successor":
                if not state["alive"]:
                    state["pending"].pop(0)
                    continue
                return await self._begin_successor(ctx, item["uid"])
            state["pending"].pop(0)
        outcome = check_victory(state)
        if outcome is None and state["after"] == "night" and (
                state["idle_cycles"] >= MAX_IDLE_CYCLES or state["cycles_done"] >= MAX_CYCLES):
            outcome = "draw"
        if outcome is not None:
            return await self._results(ctx, outcome)
        if state["after"] == "day":
            if not state["captain_done"]:
                await self._begin_vote(ctx, "captain")
            else:
                await self._begin_debate(ctx)
        else:
            await self._begin_night(ctx)
        return None

    async def _begin_hunter(self, ctx: GameContext, hunter: int) -> None:
        state = ctx.state
        state["phase"] = "hunter"
        state["shot"] = None
        self._next_token(ctx)
        deadline = ctx.set_deadline(HUNTER_SECONDS)
        embed = self._embed("Le dernier tir du chasseur",
                            f"<@{hunter}> était **Chasseur** : il peut emporter un survivant avec lui.\n"
                            f"Décision {discord_ts(deadline, 'R')}. Sans choix, pas de tir.", SUNSET)
        await self._post(ctx, embed, self._public_view(
            ctx, ("lg_hunt", "Tirer", "🏹", discord.ButtonStyle.danger)), interactive=True)

    async def _end_hunter(self, ctx: GameContext) -> GameResult | None:
        state = ctx.state
        item = state["pending"].pop(0)
        target = state.pop("shot", None)
        await self._close_public(ctx)
        if target is not None and int(target) in state["alive"]:
            dead = await self._kill(ctx, [int(target)])
            state["deaths_this_cycle"] += len(dead)
            await self._post(ctx, self._embed("Le chasseur a tiré",
                                              f"<@{item['uid']}> a tiré.\n\n{self._death_lines(state, dead)}", SUNSET))
        else:
            await self._post(ctx, self._embed("Le chasseur n'a pas tiré", f"<@{item['uid']}> s'éteint sans tirer.",
                                              NEUTRAL))
        return await self._continue(ctx)

    async def _begin_successor(self, ctx: GameContext, old: int) -> None:
        state = ctx.state
        state["phase"] = "successor"
        state["heir"] = None
        self._next_token(ctx)
        deadline = ctx.set_deadline(SUCCESSOR_SECONDS)
        embed = self._embed("Le capitaine est mort",
                            f"<@{old}> désigne son successeur parmi les survivants {discord_ts(deadline, 'R')}.\n"
                            "Sans choix, le titre disparaît.", SUNSET)
        await self._post(ctx, embed, self._public_view(
            ctx, ("lg_succ", "Désigner", "🎖️", discord.ButtonStyle.primary)), interactive=True)

    async def _end_successor(self, ctx: GameContext) -> GameResult | None:
        state = ctx.state
        item = state["pending"].pop(0)
        heir = state.pop("heir", None)
        await self._close_public(ctx)
        if heir is not None and int(heir) in state["alive"]:
            state["captain"] = int(heir)
            text = f"<@{item['uid']}> transmet le titre de capitaine à <@{heir}>."
        else:
            text = "Aucun successeur désigné : le village n'a plus de capitaine."
        await self._post(ctx, self._embed("Succession", text, SUNSET))
        return await self._continue(ctx)

    # --------------------------------------------------------- jour
    async def _begin_debate(self, ctx: GameContext) -> None:
        state = ctx.state
        state["phase"] = "debate"
        self._next_token(ctx)
        deadline = ctx.set_deadline(ctx.config.get("duration", self.default_duration))
        captain = f"\nCapitaine : <@{state['captain']}> (sa voix compte double)" if state["captain"] else ""
        embed = self._embed(
            f"Jour {state['cycle']:02d} — Le conseil du village",
            f"Débattez ! Le vote ouvre {discord_ts(deadline, 'R')}.{captain}", SUNSET)
        embed.add_field(name=f"Survivants ({len(state['alive'])})", value=self._survivors(state)[:1024], inline=False)
        await self._post(ctx, embed, self._public_view(ctx), interactive=True)

    async def _begin_vote(self, ctx: GameContext, kind: str, candidates: list[int] | None = None) -> None:
        """kind : captain, captain_runoff, vote, runoff."""
        state = ctx.state
        state["phase"] = kind
        state["votes"] = {}
        state["candidates"] = candidates
        self._next_token(ctx)
        seconds = {"captain": CAPTAIN_SECONDS, "vote": VOTE_SECONDS}.get(kind, RUNOFF_SECONDS)
        ctx.set_deadline(seconds)
        await self._post(ctx, self._vote_embed(ctx), self._public_view(
            ctx, ("lg_vote", "Voter", "🗳️", discord.ButtonStyle.primary)), interactive=True)

    def _vote_embed(self, ctx: GameContext) -> discord.Embed:
        state = ctx.state
        kind = state["phase"]
        voters = len([v for v in state["votes"] if int(v) in state["alive"]])
        title = {"captain": "Élection du capitaine", "captain_runoff": "Élection du capitaine · second tour",
                 "vote": "Vote du village", "runoff": "Vote du village · second tour"}[kind]
        lines = [f"**{voters}/{len(state['alive'])}** votes enregistrés · clôture {discord_ts(state['deadline'], 'R')}"]
        if state.get("candidates"):
            lines.append("Candidats : " + " · ".join(f"<@{u}>" for u in state["candidates"]))
        if kind in ("vote", "runoff"):
            lines.append("Vote secret : le joueur le plus désigné est éliminé. Le capitaine compte double.")
        else:
            lines.append("Vote secret : le capitaine aura une voix double aux votes du village.")
        embed = self._embed(title, "\n".join(lines), SUNSET)
        embed.set_footer(text="Tu peux changer ton vote jusqu'à la clôture")
        return embed

    async def _end_vote(self, ctx: GameContext) -> GameResult | None:
        state = ctx.state
        kind = state["phase"]
        candidates = state.get("candidates")
        votes = {v: t for v, t in state["votes"].items()
                 if int(v) in state["alive"] and int(t) in state["alive"]
                 and (not candidates or int(t) in candidates)}
        weights = {state["captain"]: 2} if kind in ("vote", "runoff") and state["captain"] else None
        tied = top_choices(votes, weights)
        await self._close_public(ctx)
        if kind in ("captain", "captain_runoff"):
            if len(tied) > 1 and kind == "captain":
                await self._begin_vote(ctx, "captain_runoff", tied)
                return None
            state["captain_done"] = True
            if len(tied) == 1:
                state["captain"] = tied[0]
                text = f"<@{tied[0]}> est élu·e capitaine : sa voix comptera double."
            else:
                text = "Pas de majorité : le village n'aura pas de capitaine."
            await self._post(ctx, self._embed("Le capitaine", text, SUNSET))
            await self._begin_debate(ctx)
            return None
        if len(tied) > 1 and kind == "vote":
            await self._begin_vote(ctx, "runoff", tied)
            return None
        kills = [tied[0]] if len(tied) == 1 else []
        kills += [uid for uid in state["abandon_requests"] if uid in state["alive"]]
        state["abandoned"] += [uid for uid in state["abandon_requests"] if uid not in state["abandoned"]]
        state["abandon_requests"] = []
        dead = await self._kill(ctx, list(dict.fromkeys(kills)))
        state["deaths_this_cycle"] += len(dead)
        if len(tied) == 1:
            text = f"Le village a éliminé <@{tied[0]}>.\n\n{self._death_lines(state, dead)}"
        else:
            text = "Égalité ou aucun vote : personne n'est éliminé." + (
                f"\n\n{self._death_lines(state, dead)}" if dead else "")
        await self._post(ctx, self._embed("Verdict du village", text, SUNSET))
        state["cycles_done"] += 1
        state["idle_cycles"] = 0 if state["deaths_this_cycle"] else state["idle_cycles"] + 1
        state["deaths_this_cycle"] = 0
        state["after"] = "night"
        return await self._continue(ctx)

    # --------------------------------------------------------- échéances
    async def on_deadline(self, ctx: GameContext) -> GameResult | None:
        phase = ctx.state.get("phase")
        if phase == "night":
            await self._end_wolf_vote(ctx)
            return None
        if phase == "witch":
            return await self._resolve_night(ctx)
        if phase == "hunter":
            return await self._end_hunter(ctx)
        if phase == "successor":
            return await self._end_successor(ctx)
        if phase == "debate":
            await self._begin_vote(ctx, "vote")
            return None
        if phase in ("captain", "captain_runoff", "vote", "runoff"):
            return await self._end_vote(ctx)
        log.warning("Loup-Garou #%s : phase inconnue %r", ctx.event_id, phase)
        return await self._results(ctx, "draw")

    # --------------------------------------------------------- fin
    async def _results(self, ctx: GameContext, outcome: str) -> GameResult:
        state = ctx.state
        state["phase"] = "finished"
        await self._close_public(ctx)
        await self._delete_wolf_channel(ctx)
        await self._sync_main(ctx, restore=True)
        winners = winners_for(state, outcome)
        minutes = max(1, round((ctx.now - state.get("started_at", ctx.now)) / 60))
        reveal = []
        for uid in state["players"]:
            mark = "" if uid in state["alive"] else " 💀"
            extra = " 💘" if state["lovers"] and uid in state["lovers"] else ""
            extra += " 🎖️" if state["captain"] == uid else ""
            extra += " (abandon)" if uid in state["abandoned"] else ""
            reveal.append(f"<@{uid}> · {self._role_label(self._role(state, uid))}{extra}{mark}")
        summary = (
            f"## {OUTCOME_TITLES[outcome]}\n"
            f"Durée : **{minutes} min** · Cycles : **{state['cycle']}** · Survivants : **{len(state['alive'])}**\n\n"
            "**Révélation des rôles**\n" + "\n".join(reveal)
        )
        abandoned = set(state["abandoned"])
        ranking = winners + [uid for uid in state["players"] if uid not in winners]
        return GameResult(
            ranking=ranking,
            scores={uid: (1 if uid in winners else 0) for uid in state["players"]},
            winners=winners,
            summary=summary,
            active=[uid for uid in state["players"] if uid not in abandoned],
        )

    async def on_cancel(self, ctx: GameContext) -> None:
        await self._close_public(ctx)
        await self._delete_wolf_channel(ctx)
        await self._sync_main(ctx, restore=True)

    # --------------------------------------------------------- cartes privées
    def _role_embed(self, ctx: GameContext, uid: int) -> discord.Embed:
        state = ctx.state
        role = self._role(state, uid)
        info = ROLES[role]
        embed = self._embed(f"Ton rôle — {info['name']} {info['emoji']}",
                            f"**Camp** : {info['camp']}\n**Pouvoir** : {info['power']}\n**Objectif** : {info['goal']}",
                            ERROR if role == WOLF else SUNSHINE, "Loup-Garou · Rôle secret")
        if role == WOLF:
            allies = [u for u in state["players"] if self._role(state, u) == WOLF and u != uid]
            if not allies:
                where = "Tu chasses seul : vote pour ta victime avec **Action de nuit**."
            elif state.get("wolf_channel"):
                where = f"Espace secret : <#{state['wolf_channel']}>"
            else:
                where = "Espace secret : bouton **Action de nuit** (relais privé du bot)."
            embed.add_field(name="La meute", value=(" · ".join(
                f"<@{u}> ({self._name(state, u)})" + ("" if u in state["alive"] else " 💀") for u in allies)
                or "Tu es le seul loup.") + f"\n{where}", inline=False)
        if state.get("lovers") and uid in state["lovers"]:
            other = state["lovers"][0] if state["lovers"][1] == uid else state["lovers"][1]
            goal = ("Vos camps sont opposés : votre objectif est d'être les deux seuls survivants."
                    if is_mixed_couple(state) else "Vous restez dans votre camp.")
            embed.add_field(name="Amoureux 💘", value=f"Tu es lié·e à <@{other}>. {goal}", inline=False)
        notes = state.get("notes", {}).get(str(uid))
        if notes:
            embed.add_field(name="Tes informations", value="\n".join(notes)[-1024:], inline=False)
        status = "En vie" if uid in state["alive"] else "Mort·e : tu es spectateur·rice."
        if state.get("captain") == uid:
            status += " · Capitaine 🎖️"
        embed.add_field(name="Statut", value=status, inline=False)
        embed.set_footer(text="Ne partage jamais ton rôle : ni capture d'écran, ni MP.")
        return embed

    def _night_card(self, ctx: GameContext, uid: int) -> tuple[discord.Embed, discord.ui.View]:
        state = ctx.state
        night = state["night"]
        role = self._role(state, uid)
        token = state["token"]
        view = discord.ui.View(timeout=PRIVATE_TIMEOUT)
        others = [u for u in state["alive"] if u != uid]
        title, lines = f"Nuit {state['cycle']:02d} — {self._role_label(role)}", []
        end = discord_ts(state["deadline"], "R")
        phase = state["phase"]

        if phase == "witch":
            if role == WOLF:
                lines.append("Le vote de la meute est clos. Attends le lever du jour.")
            elif role != WITCH:
                lines.append("La nuit s'achève. Attends le lever du jour.")
            else:
                victim = night["victim"]
                lines.append(f"Les loups ont attaqué <@{victim}>." if victim else "Personne n'a été attaqué cette nuit.")
                lines.append(f"Décide {end}.")
                if night["save"]:
                    lines.append("✅ Potion de vie utilisée cette nuit.")
                elif state["potions"]["life"] and victim:
                    view.add_item(ChoiceButton(self, ctx.event_id, "witch_save", token, label="Potion de vie",
                                               emoji="💚", style=discord.ButtonStyle.success))
                if night["poison"] is not None:
                    lines.append(f"☠️ Potion de mort utilisée sur <@{night['poison']}>.")
                elif state["potions"]["death"] and others:
                    view.add_item(ChoiceSelect(self, ctx.event_id, "witch_poison", token, self._options(state, others),
                                               placeholder="Potion de mort : choisir une cible"))
                if not state["potions"]["life"] and not state["potions"]["death"] and not night["save"] \
                        and night["poison"] is None:
                    lines.append("Tes deux potions sont épuisées.")
            return self._embed(title, "\n".join(lines), NIGHT_COLOR, "Loup-Garou · Nuit"), view

        lines.append(f"Fin des actions {end}.")
        if role == CUPID and state["cycle"] == 1 and not state["lovers"]:
            lines.append("Choisis **deux joueurs** à lier (toi compris).")
            view.add_item(ChoiceSelect(self, ctx.event_id, "cupid", token, self._options(state, state["alive"]),
                                       placeholder="Choisir les deux amoureux", max_values=2))
        if role == SEER:
            if night["seer"] is None:
                lines.append("Choisis un joueur : tu découvriras son rôle exact.")
                view.add_item(ChoiceSelect(self, ctx.event_id, "seer", token, self._options(state, others),
                                           placeholder="Sonder un joueur"))
            else:
                lines.append("Tu as déjà sondé un joueur cette nuit (voir **Mon rôle**).")
        if role == GUARD:
            allowed = [u for u in state["alive"] if u != state["guard_last"]]
            current = f" Protection actuelle : **{self._name(state, int(night['guard']))}**." if night["guard"] else ""
            lines.append("Choisis le joueur à protéger (pas le même que la nuit précédente)." + current)
            view.add_item(ChoiceSelect(self, ctx.event_id, "guard", token, self._options(state, allowed),
                                       placeholder="Protéger un joueur"))
        if role == FOX:
            if not state["fox_power"]:
                lines.append("Tu as perdu ton pouvoir.")
            elif night["fox"] is None:
                lines.append("Choisis un joueur : tu sauras si un loup se cache parmi lui et ses deux voisins.")
                view.add_item(ChoiceSelect(self, ctx.event_id, "fox", token, self._options(state, others),
                                           placeholder="Flairer un joueur"))
            else:
                lines.append("Tu as déjà flairé cette nuit (voir **Mon rôle**).")
        if role == WOLF:
            targets = [u for u in state["alive"] if self._role(state, u) != WOLF]
            mine = night["wolf_votes"].get(str(uid))
            tally = Counter(int(t) for t in night["wolf_votes"].values())
            lines.append("Vote pour la victime de la meute (modifiable jusqu'à la clôture)."
                         + (f" Ton vote : **{self._name(state, int(mine))}**." if mine else ""))
            if tally:
                lines.append("Votes : " + " · ".join(f"{self._name(state, t)} ({n})" for t, n in tally.most_common()))
            view.add_item(ChoiceSelect(self, ctx.event_id, "wolf", token, self._options(state, targets),
                                       placeholder="Choisir la victime"))
            pack = [u for u in state["players"] if self._role(state, u) == WOLF]
            if not state.get("wolf_channel") and len(pack) >= 2:
                relay = state.get("relay", [])
                if relay:
                    lines.append("\n**Messages de la meute**\n" + "\n".join(relay[-RELAY_KEEP:]))
                view.add_item(RelayButton(self, ctx.event_id, token))
        if role == WITCH:
            lines.append(f"Tu agiras après le vote des loups, pendant les {WITCH_SECONDS} dernières secondes de la nuit.")
        if len(lines) == 1:
            lines.append("Tu n'as rien à faire cette nuit. Dors bien… 🌙")
        return self._embed(title, "\n".join(lines), NIGHT_COLOR, "Loup-Garou · Nuit"), view

    # --------------------------------------------------------- boutons publics
    async def on_action(self, ctx: GameContext, interaction: discord.Interaction, action: str, arg: str) -> None:
        state = ctx.state
        uid = interaction.user.id
        if not state.get("players") or uid not in state["players"]:
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        if action == "lg_role":
            view = discord.ui.View(timeout=PRIVATE_TIMEOUT)
            if uid in state["alive"] and uid not in state["abandon_requests"] and state.get("phase") != "finished":
                view.add_item(ChoiceButton(self, ctx.event_id, "abandon_ask", 0, label="Abandonner la partie",
                                           emoji="🏳️"))
            await _private(interaction, self._role_embed(ctx, uid), view)
            return
        if arg != str(state.get("token")):
            await send_ephemeral(interaction, TOO_LATE)
            return
        if action == "lg_night":
            if state.get("phase") not in ("night", "witch"):
                await send_ephemeral(interaction, TOO_LATE)
                return
            if uid not in state["alive"]:
                await send_ephemeral(interaction, "Tu es mort·e : tu regardes la partie en spectateur·rice.")
                return
            embed, view = self._night_card(ctx, uid)
            await _private(interaction, embed, view)
            return
        if action == "lg_vote":
            if state.get("phase") not in ("captain", "captain_runoff", "vote", "runoff"):
                await send_ephemeral(interaction, TOO_LATE)
                return
            if uid not in state["alive"]:
                await send_ephemeral(interaction, "Les morts ne votent pas.")
                return
            pool = state.get("candidates") or [u for u in state["alive"]
                                               if state["phase"].startswith("captain") or u != uid]
            pool = [u for u in pool if u in state["alive"] and (state["phase"].startswith("captain") or u != uid)]
            if not pool:
                await send_ephemeral(interaction, "Tu ne peux voter pour aucun candidat.")
                return
            view = discord.ui.View(timeout=PRIVATE_TIMEOUT)
            view.add_item(ChoiceSelect(self, ctx.event_id, "vote", state["token"], self._options(state, pool),
                                       placeholder="Ton vote"))
            mine = state["votes"].get(str(uid))
            text = "Ton vote est secret et modifiable jusqu'à la clôture." + (
                f"\nVote actuel : **{self._name(state, int(mine))}**." if mine else "")
            await _private(interaction, self._embed("Ton vote", text, SUNSET), view)
            return
        if action in ("lg_hunt", "lg_succ"):
            phase, kind = ("hunter", "hunt") if action == "lg_hunt" else ("successor", "succ")
            if state.get("phase") != phase or not state["pending"] or state["pending"][0]["uid"] != uid:
                await send_ephemeral(interaction, "Ce choix ne te revient pas.")
                return
            view = discord.ui.View(timeout=PRIVATE_TIMEOUT)
            view.add_item(ChoiceSelect(self, ctx.event_id, kind, state["token"], self._options(state, state["alive"]),
                                       placeholder="Choisir un survivant"))
            text = "Choisis ta cible (définitif)." if kind == "hunt" else "Choisis ton successeur (définitif)."
            await _private(interaction, self._embed("Ton choix", text, SUNSET), view)
            return
        await send_ephemeral(interaction, "Action inconnue.")

    # --------------------------------------------------------- choix privés
    async def on_choice(self, ctx: GameContext, interaction: discord.Interaction, kind: str, token: int,
                        values: list[str]) -> None:
        state = ctx.state
        uid = interaction.user.id
        if not state.get("players") or uid not in state["players"]:
            await send_ephemeral(interaction, NOT_REGISTERED)
            return
        if kind in ("abandon_ask", "abandon"):
            await self._abandon(ctx, interaction, uid, confirm=kind == "abandon")
            return
        if token != state.get("token"):
            await send_ephemeral(interaction, TOO_LATE)
            return
        if kind == "relay":
            await self._relay(ctx, interaction, uid, values[0] if values else "")
            return
        try:
            targets = [int(v) for v in values]
        except ValueError:
            await send_ephemeral(interaction, "Choix invalide.")
            return
        phase = state.get("phase")
        night = state.get("night", {})
        role = self._role(state, uid)
        alive = state["alive"]

        def refuse(text: str = "Action impossible pour toi en ce moment."):
            return send_ephemeral(interaction, text)

        if kind == "hunt":
            if phase != "hunter" or state["pending"][0]["uid"] != uid or state.get("shot") is not None \
                    or targets[0] not in alive:
                await refuse()
                return
            state["shot"] = targets[0]
            ctx.state["deadline"] = ctx.now  # décision prise : on enchaîne
            await send_ephemeral(interaction, f"🏹 Tu vises <@{targets[0]}>.")
            return
        if kind == "succ":
            if phase != "successor" or state["pending"][0]["uid"] != uid or state.get("heir") is not None \
                    or targets[0] not in alive:
                await refuse()
                return
            state["heir"] = targets[0]
            ctx.state["deadline"] = ctx.now
            await send_ephemeral(interaction, f"🎖️ Tu désignes <@{targets[0]}>.")
            return

        if uid not in alive:
            await refuse("Tu es mort·e : tu ne peux plus agir.")
            return

        if kind == "vote":
            pool = state.get("candidates") or alive
            captain_vote = phase in ("captain", "captain_runoff")
            if phase not in ("captain", "captain_runoff", "vote", "runoff") or targets[0] not in alive \
                    or targets[0] not in pool or (not captain_vote and targets[0] == uid):
                await refuse()
                return
            state["votes"][str(uid)] = targets[0]
            await send_ephemeral(interaction, f"🗳️ Vote enregistré : **{self._name(state, targets[0])}**. "
                                              "Tu peux changer d'avis jusqu'à la clôture.")
            if state.get("msg"):
                await ctx.edit_message(state["msg"], embed=self._vote_embed(ctx), view=self._public_view(
                    ctx, ("lg_vote", "Voter", "🗳️", discord.ButtonStyle.primary)))
            return

        if phase == "witch":
            if role != WITCH:
                await refuse()
                return
            if kind == "witch_save":
                if not state["potions"]["life"] or night["victim"] is None or night["save"]:
                    await refuse("La potion de vie n'est pas utilisable.")
                    return
                state["potions"]["life"] = False
                night["save"] = True
                await send_ephemeral(interaction, f"💚 Tu sauves <@{night['victim']}>.")
                return
            if kind == "witch_poison":
                target = targets[0]
                if not state["potions"]["death"] or night["poison"] is not None or target == uid or target not in alive:
                    await refuse("La potion de mort n'est pas utilisable sur ce joueur.")
                    return
                state["potions"]["death"] = False
                night["poison"] = target
                await send_ephemeral(interaction, f"☠️ Tu empoisonnes <@{target}>.")
                return
            await refuse()
            return

        if phase != "night":
            await send_ephemeral(interaction, TOO_LATE)
            return
        if kind in ("witch_save", "witch_poison"):
            await refuse("Action impossible pour l'instant : la Sorcière agit après le vote des loups.")
            return
        if kind == "cupid":
            if role != CUPID or state["cycle"] != 1 or state["lovers"] or len(set(targets)) != 2 \
                    or any(t not in alive for t in targets):
                await refuse()
                return
            state["lovers"] = sorted(set(targets))
            self._note(state, uid, f"Tu as lié {self._name(state, targets[0])} et {self._name(state, targets[1])}.")
            await self._tell_lovers(ctx)
            await send_ephemeral(interaction, f"💘 <@{targets[0]}> et <@{targets[1]}> sont désormais liés.")
            return
        if kind == "seer":
            target = targets[0]
            if role != SEER or night["seer"] is not None or target == uid or target not in alive:
                await refuse()
                return
            night["seer"] = target
            found = self._role_label(self._role(state, target))
            self._note(state, uid, f"Nuit {state['cycle']} : {self._name(state, target)} est {found}.")
            await send_ephemeral(interaction, f"🔮 <@{target}> est **{found}**.")
            return
        if kind == "guard":
            target = targets[0]
            if role != GUARD or target not in alive or target == state["guard_last"]:
                await refuse("Tu ne peux pas protéger ce joueur cette nuit.")
                return
            night["guard"] = target
            await send_ephemeral(interaction, f"🛡️ Tu protèges <@{target}> cette nuit (modifiable jusqu'à la fin).")
            return
        if kind == "fox":
            target = targets[0]
            if role != FOX or not state["fox_power"] or night["fox"] is not None or target == uid or target not in alive:
                await refuse()
                return
            night["fox"] = target
            sniffed = fox_targets(state["order"], alive, target)
            wolf = any(self._role(state, u) == WOLF for u in sniffed)
            names = ", ".join(self._name(state, u) for u in sniffed)
            if wolf:
                result = f"🦊 Au moins un loup se cache parmi : {names}."
            else:
                state["fox_power"] = False
                result = f"🦊 Aucun loup parmi : {names}. Tu perds ton pouvoir."
            self._note(state, uid, f"Nuit {state['cycle']} : " + result[2:])
            await send_ephemeral(interaction, result)
            return
        if kind == "wolf":
            target = targets[0]
            if role != WOLF or target not in alive or self._role(state, target) == WOLF:
                await refuse()
                return
            night["wolf_votes"][str(uid)] = target
            await send_ephemeral(interaction, f"🐺 Ton vote : **{self._name(state, target)}** (modifiable).")
            await self._refresh_pack(ctx)
            return
        await refuse()

    async def _relay(self, ctx: GameContext, interaction: discord.Interaction, uid: int, raw: str) -> None:
        state = ctx.state
        pack = [u for u in state["players"] if self._role(state, u) == WOLF]
        if uid not in state["alive"] or self._role(state, uid) != WOLF or state.get("phase") not in ("night", "witch") \
                or state.get("wolf_channel") or len(pack) < 2:
            await send_ephemeral(interaction, "Action impossible pour toi en ce moment.")
            return
        text = _clean(raw.strip())[:RELAY_MAX_LENGTH]
        if not text:
            await send_ephemeral(interaction, "Message vide.")
            return
        state["relay"].append(f"**{_clean(self._name(state, uid))}** : {text}")
        del state["relay"][:-RELAY_KEEP]
        await send_ephemeral(interaction, "✉️ Message transmis à la meute (bouton **Action de nuit** pour lire).")

    async def _abandon(self, ctx: GameContext, interaction: discord.Interaction, uid: int, *, confirm: bool) -> None:
        state = ctx.state
        if uid not in state["alive"] or state.get("phase") == "finished":
            await send_ephemeral(interaction, "Tu n'es plus en jeu.")
            return
        if uid in state["abandon_requests"]:
            await send_ephemeral(interaction, "Ton abandon est déjà enregistré.")
            return
        if not confirm:
            view = discord.ui.View(timeout=PRIVATE_TIMEOUT)
            view.add_item(ChoiceButton(self, ctx.event_id, "abandon", 0, label="Oui, abandonner",
                                       style=discord.ButtonStyle.danger))
            await _private(interaction, self._embed(
                "Abandonner ?", "Tu seras éliminé·e à la prochaine résolution (avec les effets de ton rôle) "
                "et tu ne recevras aucune XP pour cette partie.", ERROR, "Loup-Garou"), view)
            return
        state["abandon_requests"].append(uid)
        await send_ephemeral(interaction, "🏳️ Abandon enregistré : tu seras éliminé·e à la prochaine résolution.")
