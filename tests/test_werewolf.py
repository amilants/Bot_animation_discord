"""Loup-Garou : composition, règles, déroulés complets, confidentialité et nettoyage."""
import unittest
from collections import Counter
from types import SimpleNamespace
from unittest import mock

import discord

from config import DATA_DIR
from database import Database
from games import build_registry, werewolf as ww
from games.base import NOT_REGISTERED, TOO_LATE
from games.engine import Engine
from tests import fakes
from tests.fakes import Clock, FakeBot, FakeChannel, FakeInteraction

GUILD = 1


# ------------------------------------------------------------------ règles pures
class CompositionTests(unittest.TestCase):
    def test_every_size(self):
        for n in range(6, 21):
            roles = ww.build_roles(n)
            wolves, villagers, specials = ww.COMPOSITION[n]
            count = Counter(roles)
            self.assertEqual(len(roles), n)
            self.assertEqual(count[ww.WOLF], wolves)
            self.assertEqual(count[ww.VILLAGER], villagers)
            for role in ww.SPECIAL_SETS[specials]:
                self.assertEqual(count[role], 1, (n, role))
            self.assertEqual(len(roles), wolves + villagers + len(ww.SPECIAL_SETS[specials]))
        for n in (5, 21):
            with self.assertRaises(ValueError):
                ww.build_roles(n)

    def test_deal_uses_ids_and_is_random(self):
        players = list(range(100, 112))
        deals = {tuple(sorted(ww.deal_roles(players).items())) for _ in range(30)}
        self.assertGreater(len(deals), 1)
        deal = ww.deal_roles(players)
        self.assertEqual(set(deal), {str(p) for p in players})
        self.assertIsInstance(ww.rng, __import__("secrets").SystemRandom)

    def state(self, roles: dict, alive, lovers=None):
        return {"roles": {str(k): v for k, v in roles.items()}, "alive": list(alive), "lovers": lovers,
                "players": list(roles), "abandoned": []}

    def test_victory_conditions(self):
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.VILLAGER, 5: ww.VILLAGER}
        self.assertEqual(ww.check_victory(self.state(roles, [])), "draw")
        self.assertIsNone(ww.check_victory(self.state(roles, [1, 3, 4, 5])))
        self.assertEqual(ww.check_victory(self.state(roles, [3, 4])), "village")
        self.assertEqual(ww.check_victory(self.state(roles, [1, 3])), "loups")
        self.assertEqual(ww.check_victory(self.state(roles, [1, 2, 3, 4])), "loups")
        # couple mixte : seuls survivants → victoire du couple
        self.assertEqual(ww.check_victory(self.state(roles, [1, 3], lovers=[1, 3])), "couple")
        # couple mixte vivant + un autre survivant : la partie continue
        self.assertIsNone(ww.check_victory(self.state(roles, [1, 3, 4], lovers=[1, 3])))
        self.assertIsNone(ww.check_victory(self.state(roles, [3, 4, 1], lovers=[1, 4])))
        # couple du même camp : conditions normales
        self.assertEqual(ww.check_victory(self.state(roles, [3, 4], lovers=[3, 4])), "village")
        # couple mixte disparu : conditions normales
        self.assertEqual(ww.check_victory(self.state(roles, [3, 4], lovers=[1, 5])), "village")

    def test_winners_include_dead_but_not_couple_or_abandon(self):
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.VILLAGER, 5: ww.VILLAGER}
        state = self.state(roles, [3, 4], lovers=[2, 5])
        state["abandoned"] = [4]
        self.assertEqual(ww.winners_for(state, "village"), [3])
        self.assertEqual(ww.winners_for(state, "loups"), [1])
        self.assertEqual(ww.winners_for(state, "couple"), [2, 5])
        self.assertEqual(ww.winners_for(state, "draw"), [])

    def test_fox_neighbours(self):
        order = [1, 2, 3, 4, 5, 6]
        self.assertEqual(ww.fox_targets(order, order, 1), [6, 1, 2])
        self.assertEqual(ww.fox_targets(order, [1, 3, 5], 3), [1, 3, 5])
        self.assertEqual(ww.fox_targets(order, [2, 6], 2), [2, 6])

    def test_top_choices(self):
        self.assertEqual(ww.top_choices({}), [])
        self.assertEqual(ww.top_choices({"1": 5, "2": 5, "3": 6}), [5])
        self.assertEqual(ww.top_choices({"1": 5, "2": 6}), [5, 6])
        self.assertEqual(ww.top_choices({"1": 5, "2": 6}, {1: 2}), [5])


# ------------------------------------------------------------------ faux salon privé
class FakeRole:
    type = discord.Role  # comme un discord.Object typé « rôle »

    def __init__(self, rid):
        self.id = rid


class FakeMainChannel(FakeChannel):
    """Salon de jeu avec des permissions modifiables."""

    def __init__(self, guild):
        super().__init__(1)
        self.guild = guild
        self.overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=True),
                           FakeRole(555): discord.PermissionOverwrite(send_messages=True)}  # rôle « Membre »
        self.original = {k.id: v.pair() for k, v in self.overwrites.items()}

    def permissions_for(self, target):
        return SimpleNamespace(view_channel=True, send_messages=True, embed_links=True, manage_roles=True)

    async def edit(self, *, overwrites, reason=None):
        self.overwrites = overwrites

    def can_write(self, uid):
        """Écriture effective d'un simple membre (sans droits d'admin)."""
        member = next((o for k, o in self.overwrites.items() if k.id == uid), None)
        if member is not None and member.send_messages is not None:
            return member.send_messages
        role = next((o for k, o in self.overwrites.items() if k.id == 555), None)
        if role is not None and role.send_messages is not None:
            return role.send_messages
        everyone = next(o for k, o in self.overwrites.items() if k.id == self.guild.default_role.id)
        return everyone.send_messages is not False


class FakeWolfChannel(FakeChannel):
    def __init__(self, channel_id, guild, overwrites):
        super().__init__(channel_id)
        self.guild = guild
        self.overwrites = overwrites
        self.deleted_channel = False

    def permissions_for(self, target):
        ow = self.overwrites.get(target)
        if ow is None and hasattr(target, "id"):
            ow = next((o for k, o in self.overwrites.items() if getattr(k, "id", None) == target.id), None)
        view = bool(ow and ow.view_channel)
        return SimpleNamespace(view_channel=view, send_messages=bool(ow and ow.send_messages))

    async def edit(self, *, overwrites):
        self.overwrites = overwrites

    async def delete(self, reason=None):
        self.deleted_channel = True


class FakeGuild:
    def __init__(self, allowed=True):
        self.default_role = FakeRole(1000)  # @everyone (identifiant distinct des joueurs)
        self.me = FakeRole(0)
        self.me.guild_permissions = SimpleNamespace(manage_channels=allowed, manage_roles=allowed, administrator=False)
        self.created: list[FakeWolfChannel] = []

    def get_member(self, uid):
        return SimpleNamespace(display_name=f"Pseudo très long numéro {uid} " * 3)

    async def create_text_channel(self, name, *, overwrites, category=None, reason=None):
        channel = FakeWolfChannel(900 + len(self.created), self, overwrites)
        channel.name = name
        self.created.append(channel)
        return channel


class MultiBot(FakeBot):
    def __init__(self, channel, guild):
        super().__init__(channel)
        self.guild = guild

    def get_channel(self, channel_id):
        if channel_id == self.channel.id:
            return self.channel
        return next((c for c in self.guild.created if c.id == channel_id), None)


# ------------------------------------------------------------------ parties simulées
class WerewolfGameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database(":memory:")
        await self.db.connect()
        self.channel = FakeChannel()
        self.clock = Clock()
        self.guild = None
        self.bot = FakeBot(self.channel)
        self.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.bot.engine = self.engine
        self.bot.db = self.db
        self.game = self.engine.games["loup_garou"]

    async def asyncTearDown(self):
        await self.db.close()
        for layout in fakes.LAYOUTS:
            fakes.check_layout(self, layout)
        fakes.LAYOUTS.clear()

    def use_guild(self, allowed=True):
        self.guild = FakeGuild(allowed)
        self.channel.guild = self.guild
        self.bot = MultiBot(self.channel, self.guild)
        self.bot.engine = self.engine
        self.bot.db = self.db
        self.engine.bot = self.bot

    def inter(self, uid):
        return FakeInteraction(uid, GUILD, client=self.bot)

    async def launch(self, roles: dict[int, str]):
        """Lance une partie et impose la distribution des rôles."""
        event = await self.engine.create_event(guild_id=GUILD, channel=self.channel, created_by=9,
                                               game_key="loup_garou", max_players=0, reward_amount=0, duration=None)
        self.eid = event["id"]
        for uid in roles:
            await self.engine.handle_component(self.inter(uid), self.eid, "join", "")
        fixed = {str(k): v for k, v in roles.items()}
        with mock.patch.object(ww, "deal_roles", lambda players, rand=None: dict(fixed)):
            await self.engine.start_now(self.eid)
        return self.eid

    async def state(self):
        return (await self.db.get_event(self.eid))["state"]

    async def advance(self, seconds=None):
        state = await self.state()
        self.clock.now = max(self.clock.now, state["deadline"]) if seconds is None else self.clock.now + seconds
        await self.engine.tick()

    async def choose(self, uid, kind, *values, token=None):
        state = await self.state()
        tok = state.get("token") if token is None else token
        interaction = self.inter(uid)
        await self.engine.run_game_action(
            interaction, self.eid,
            lambda ctx: self.game.on_choice(ctx, interaction, kind, tok, [str(v) for v in values]))
        return interaction

    async def press(self, uid, action, arg=None):
        state = await self.state()
        interaction = self.inter(uid)
        await self.engine.handle_component(interaction, self.eid, action, str(state["token"]) if arg is None else arg)
        return interaction

    def public_lines(self):
        for message in self.channel.sent:
            for payload in [message.kwargs, *message.edits]:
                embed = payload.get("embed")
                if embed is None:
                    continue
                for text in [embed.description or "", *(f.value for f in embed.fields)]:
                    yield from text.split("\n")

    def public_text(self):
        parts = []
        for message in self.channel.sent:
            for payload in [message.kwargs, *message.edits]:
                embed = payload.get("embed")
                if embed is not None:
                    parts.append(str(embed.to_dict()))
        return "\n".join(parts)

    # ----------------------------------------------------------- scénarios
    async def test_village_wins_with_captain(self):
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        state = await self.state()
        self.assertEqual(state["phase"], "night")
        self.assertIsNone(state["wolf_channel"])  # pas de salon possible : relais privé

        seer = await self.choose(2, "seer", 1)
        self.assertIn("Loup-garou", seer.last)
        again = await self.choose(2, "seer", 4)
        self.assertNotIn("Villageois", again.last or "")  # une seule inspection par nuit
        await self.choose(1, "wolf", 4)
        await self.advance()  # fin du vote des loups
        state = await self.state()
        self.assertEqual(state["phase"], "witch")
        self.assertEqual(state["night"]["victim"], 4)
        await self.choose(3, "witch_save")
        await self.advance()  # aube
        state = await self.state()
        self.assertEqual(state["alive"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(state["phase"], "captain")

        for uid in range(1, 7):
            await self.choose(uid, "vote", 2)
        await self.advance()
        state = await self.state()
        self.assertEqual(state["captain"], 2)
        self.assertEqual(state["phase"], "debate")
        await self.advance()
        self.assertEqual((await self.state())["phase"], "vote")
        for uid in (2, 3, 4, 5, 6):
            await self.choose(uid, "vote", 1)
        await self.choose(1, "vote", 2)
        await self.advance()

        event = await self.db.get_event(self.eid)
        self.assertEqual(event["status"], "finished")
        for uid in (2, 3, 4, 5, 6):
            self.assertEqual((await self.db.get_player(GUILD, uid))["wins"], 1)
        self.assertEqual((await self.db.get_player(GUILD, 1))["wins"], 0)
        self.assertEqual((await self.db.get_player(GUILD, 1))["games_played"], 1)
        self.assertIn("Victoire du village", self.public_text())

    async def test_lovers_and_hunter_chain(self):
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.WITCH, 5: ww.HUNTER, 6: ww.CUPID,
                 7: ww.VILLAGER, 8: ww.VILLAGER, 9: ww.VILLAGER}
        await self.launch(roles)
        await self.choose(6, "cupid", 5, 7)
        self.assertEqual((await self.state())["lovers"], [5, 7])
        await self.choose(1, "wolf", 5)
        await self.choose(2, "wolf", 5)
        await self.advance()
        await self.advance()  # aube : 5 meurt, 7 meurt de chagrin, le chasseur doit tirer
        state = await self.state()
        self.assertEqual(state["phase"], "hunter")
        self.assertNotIn(5, state["alive"])
        self.assertNotIn(7, state["alive"])
        refused = await self.press(3, "lg_hunt")
        self.assertIn("ne te revient pas", refused.last)
        await self.press(5, "lg_hunt")
        await self.choose(5, "hunt", 1)
        await self.engine.tick()
        state = await self.state()
        self.assertNotIn(1, state["alive"])
        self.assertTrue(state["hunter_used"])
        self.assertEqual(state["phase"], "captain")
        # aucun rôle vivant affiché à côté de son joueur dans le salon public
        for line in self.public_lines():
            self.assertFalse("<@3>" in line and "Voyante" in line, line)

    async def test_security_checks(self):
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        villager = await self.choose(4, "wolf", 5)
        self.assertIn("impossible", villager.last)
        stranger = await self.choose(99, "wolf", 5)
        self.assertEqual(stranger.last, NOT_REGISTERED)
        stale = await self.choose(1, "wolf", 5, token=0)
        self.assertEqual(stale.last, TOO_LATE)
        wolf_on_wolf = await self.choose(1, "wolf", 1)
        self.assertIn("impossible", wolf_on_wolf.last)
        self.assertEqual((await self.state())["night"]["wolf_votes"], {})
        stale_button = await self.press(4, "lg_night", arg="0")
        self.assertEqual(stale_button.last, TOO_LATE)
        outsider_role = await self.press(99, "lg_role", arg="")
        self.assertEqual(outsider_role.last, NOT_REGISTERED)
        # la carte d'un villageois ne contient jamais la meute
        card = await self.press(4, "lg_role", arg="")
        self.assertNotIn("meute", str(card.response.payloads[-1]["embed"].to_dict()).lower())
        wolf_card = await self.press(1, "lg_role", arg="")
        self.assertIn("La meute", str(wolf_card.response.payloads[-1]["embed"].to_dict()))
        # potion de vie impossible pendant la nuit des loups, et pour un non-sorcier
        early = await self.choose(3, "witch_save")
        self.assertIn("après le vote des loups", early.last)
        self.assertTrue((await self.state())["potions"]["life"])
        await self.choose(1, "wolf", 4)
        await self.advance()
        not_witch = await self.choose(2, "witch_save")
        self.assertIn("impossible", not_witch.last)
        self_poison = await self.choose(3, "witch_poison", 3)
        self.assertIn("pas utilisable", self_poison.last)
        await self.advance()
        state = await self.state()
        self.assertNotIn(4, state["alive"])
        dead_vote = await self.choose(4, "vote", 1)
        self.assertIn("mort", dead_vote.last)
        dead_button = await self.press(4, "lg_vote")
        self.assertIn("morts", dead_button.last)

    async def test_guard_rules_and_potions_exhausted(self):
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.WITCH, 5: ww.HUNTER, 6: ww.CUPID, 7: ww.GUARD,
                 8: ww.VILLAGER, 9: ww.VILLAGER, 10: ww.VILLAGER}
        await self.launch(roles)
        await self.choose(6, "cupid", 3, 8)
        await self.choose(7, "guard", 8)
        await self.choose(1, "wolf", 8)
        await self.choose(2, "wolf", 8)
        await self.advance()
        self.assertIsNone((await self.state())["night"]["victim"])  # protégé : pas de victime effective
        await self.choose(4, "witch_poison", 9)
        await self.advance()
        state = await self.state()
        self.assertEqual(state["alive"], [1, 2, 3, 4, 5, 6, 7, 8, 10])
        self.assertEqual(state["lovers"], [3, 8])
        # jour sans capitaine ni élimination
        while (await self.state())["phase"] != "night":
            await self.advance()
        refused = await self.choose(7, "guard", 8)
        self.assertIn("pas protéger", refused.last)
        await self.choose(7, "guard", 7)
        await self.advance()
        exhausted = await self.choose(4, "witch_poison", 10)
        self.assertIn("pas utilisable", exhausted.last)

    async def test_fox_loses_power(self):
        roles = {i: ww.VILLAGER for i in range(1, 14)}
        roles.update({1: ww.WOLF, 2: ww.WOLF, 3: ww.WOLF, 4: ww.SEER, 5: ww.WITCH, 6: ww.HUNTER, 7: ww.CUPID,
                      8: ww.GUARD, 9: ww.FOX})
        await self.launch(roles)
        state = await self.state()
        order = state["order"]
        # cible dont aucun voisin n'est loup
        target = next(u for u in order if u not in (1, 2, 3, 9)
                      and not any(roles[n] == ww.WOLF for n in ww.fox_targets(order, state["alive"], u)))
        reply = await self.choose(9, "fox", target)
        self.assertIn("perds ton pouvoir", reply.last)
        self.assertFalse((await self.state())["fox_power"])
        await self.advance()  # Cupidon n'a rien choisi : deux vivants tirés au sort
        lovers = (await self.state())["lovers"]
        self.assertEqual(len(set(lovers)), 2)

    async def test_idle_game_is_a_draw_with_participation_only(self):
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        for _ in range(60):
            if (await self.db.get_event(self.eid))["status"] != "running":
                break
            await self.advance()
        event = await self.db.get_event(self.eid)
        self.assertEqual(event["status"], "finished")
        self.assertEqual((await self.state())["cycles_done"], 3)
        for uid in roles:
            player = await self.db.get_player(GUILD, uid)
            self.assertEqual((player["games_played"], player["wins"]), (1, 0))
        self.assertIn("Match nul", self.public_text())

    async def test_abandon_removes_xp(self):
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        await self.choose(4, "abandon_ask", token=0)
        await self.choose(4, "abandon", token=0)
        await self.choose(1, "wolf", 5)
        await self.advance()
        await self.advance()
        state = await self.state()
        self.assertNotIn(4, state["alive"])
        self.assertNotIn(5, state["alive"])
        self.assertIn(4, state["abandoned"])
        while (await self.db.get_event(self.eid))["status"] == "running":
            state = await self.state()
            if state["phase"] in ("vote", "runoff"):
                for uid in state["alive"]:
                    await self.choose(uid, "vote", 1 if uid != 1 else 2)
            await self.advance()
        self.assertEqual((await self.db.get_player(GUILD, 4))["games_played"], 0)
        self.assertEqual((await self.db.get_player(GUILD, 4))["wins"], 0)
        self.assertEqual((await self.db.get_player(GUILD, 2))["wins"], 1)

    async def test_relay_for_wolves_only(self):
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.WITCH, 5: ww.VILLAGER, 6: ww.VILLAGER, 7: ww.VILLAGER}
        await self.launch(roles)
        await self.choose(1, "relay", "On mange <@123456789012345678> @everyone ?")
        refused = await self.choose(5, "relay", "je suis un loup")
        self.assertIn("impossible", refused.last)
        relay = (await self.state())["relay"]
        self.assertEqual(len(relay), 1)
        self.assertNotIn("<@123456789012345678>", relay[0])  # mentions neutralisées
        self.assertNotIn("@everyone", relay[0])
        card = await self.press(2, "lg_night")
        self.assertIn("On mange", str(card.response.payloads[-1]["embed"].to_dict()))
        villager = await self.press(5, "lg_night")
        self.assertNotIn("On mange", str(villager.response.payloads[-1]["embed"].to_dict()))

    async def test_private_wolf_channel_lifecycle(self):
        self.use_guild(allowed=True)
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.WITCH, 5: ww.VILLAGER, 6: ww.VILLAGER, 7: ww.VILLAGER}
        await self.launch(roles)
        wolf_channel = self.guild.created[0]
        self.assertEqual((await self.state())["wolf_channel"], wolf_channel.id)
        self.assertEqual(wolf_channel.name, f"meute-{self.eid}")  # nom neutre, sans joueur
        self.assertFalse(wolf_channel.permissions_for(self.guild.default_role).view_channel)
        allowed = {getattr(k, "id", None) for k, o in wolf_channel.overwrites.items() if o.view_channel}
        self.assertEqual(allowed, {0, 1, 2})  # le bot et les loups uniquement
        await self.choose(1, "wolf", 5)
        await self.choose(2, "wolf", 5)
        await self.advance()
        await self.advance()  # jour : le salon passe en lecture seule
        writers = {getattr(k, "id", None) for k, o in wolf_channel.overwrites.items() if o.send_messages}
        self.assertEqual(writers, {0})
        await self.engine.cancel(self.eid, actor_id=9, reason="test")
        self.assertTrue(wolf_channel.deleted_channel)

    async def test_dead_wolf_loses_channel_access(self):
        self.use_guild(allowed=True)
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.WITCH, 5: ww.VILLAGER, 6: ww.VILLAGER, 7: ww.VILLAGER}
        await self.launch(roles)
        await self.advance()
        await self.choose(4, "witch_poison", 2)
        await self.advance()
        wolf_channel = self.guild.created[0]
        visible = {getattr(k, "id", None) for k, o in wolf_channel.overwrites.items() if o.view_channel}
        self.assertEqual(visible, {0, 1})

    async def test_no_private_channel_without_permissions(self):
        self.use_guild(allowed=False)
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        self.assertEqual(self.guild.created, [])
        self.assertIsNone((await self.state())["wolf_channel"])

    async def test_twenty_players_and_long_names(self):
        self.use_guild(allowed=True)
        players = list(range(1, 21))
        event = await self.engine.create_event(guild_id=GUILD, channel=self.channel, created_by=9,
                                               game_key="loup_garou", max_players=0, reward_amount=0, duration=None)
        self.eid = event["id"]
        self.assertEqual(event["max_players"], 20)
        for uid in players:
            await self.engine.handle_component(self.inter(uid), self.eid, "join", "")
        state = await self.state()
        self.assertEqual(Counter(state["roles"].values())[ww.WOLF], 5)  # démarrage auto à 20
        wolf = next(int(u) for u, r in state["roles"].items() if r == ww.WOLF)
        card = await self.press(wolf, "lg_night")
        view = card.response.payloads[-1]["view"]
        for item in view.children:
            if isinstance(item, discord.ui.Select):
                self.assertLessEqual(len(item.options), 25)

    async def test_one_game_per_player_and_per_channel(self):
        first = await self.engine.create_event(guild_id=GUILD, channel=self.channel, created_by=9,
                                               game_key="loup_garou", max_players=0, reward_amount=0, duration=None)
        error = await self.game.launch_error(self.db, GUILD, self.channel.id)
        self.assertIn("déjà ouverte", error)
        self.assertIsNone(await self.game.launch_error(self.db, GUILD, 42))
        other_channel = FakeChannel(42)
        second = await self.engine.create_event(guild_id=GUILD, channel=other_channel, created_by=9,
                                                game_key="loup_garou", max_players=0, reward_amount=0, duration=None)
        await self.engine.handle_component(self.inter(1), first["id"], "join", "")
        refused = self.inter(1)
        await self.engine.handle_component(refused, second["id"], "join", "")
        self.assertIn("autre partie de Loup-Garou", refused.last)
        self.assertFalse(await self.db.is_participant(second["id"], 1))

    async def test_interrupt_button_for_organizers_only(self):
        self.use_guild(allowed=True)
        roles = {1: ww.WOLF, 2: ww.WOLF, 3: ww.SEER, 4: ww.WITCH, 5: ww.VILLAGER, 6: ww.VILLAGER, 7: ww.VILLAGER}
        await self.launch(roles)
        await self.db.update_config(GUILD, organizer_role_id=77)
        player = await self.press(3, "interrupt", arg="ok")
        self.assertIn("rôle animateur", player.last)
        boss = self.inter(51)  # administrateur sans le rôle animateur : refusé
        boss.user = SimpleNamespace(id=51, roles=[],
                                    guild_permissions=SimpleNamespace(administrator=True, manage_guild=True))
        await self.engine.handle_component(boss, self.eid, "interrupt", "ok")
        self.assertIn("rôle animateur", boss.last)
        self.assertEqual((await self.db.get_event(self.eid))["status"], "running")

        admin = self.inter(50)  # membre avec le rôle animateur
        admin.user = SimpleNamespace(id=50, roles=[SimpleNamespace(id=77)],
                                     guild_permissions=SimpleNamespace(administrator=False, manage_guild=False))
        await self.engine.handle_component(admin, self.eid, "interrupt", "")
        self.assertEqual((await self.db.get_event(self.eid))["status"], "running")  # confirmation d'abord
        self.assertIn("Interrompre la partie", str(admin.response.payloads[-1]["embed"].to_dict()))
        await self.engine.handle_component(admin, self.eid, "interrupt", "ok")
        self.assertEqual((await self.db.get_event(self.eid))["status"], "cancelled")
        self.assertTrue(self.guild.created[0].deleted_channel)
        self.assertEqual((await self.db.get_player(GUILD, 1))["games_played"], 0)
        self.assertIn("interrompue", self.public_text())

    async def test_werewolf_announced_once(self):
        from cogs.announcements import WEREWOLF, WEREWOLF_ID, AnnouncementsCog, werewolf_embed
        cog = AnnouncementsCog(self.bot)
        await self.db.update_config(GUILD, channel_id=self.channel.id)
        config = await self.db.get_config(GUILD)
        games = [self.engine.games[k] for k in WEREWOLF]
        kwargs = {"announcement_id": WEREWOLF_ID, "build": werewolf_embed}
        self.assertTrue(await cog.announce_once(config, games, **kwargs))
        self.assertFalse(await cog.announce_once(config, games, **kwargs))
        text = self.public_text()
        self.assertIn("Loup-Garou", text)
        self.assertIn("parties test", text)
        self.assertIn("Interrompre", text)

    async def test_witch_uses_public_night_button(self):
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        night_token = (await self.state())["token"]  # jeton du bouton du message public de la nuit
        await self.choose(1, "wolf", 4)
        await self.advance()
        self.assertEqual((await self.state())["phase"], "witch")
        card = await self.press(3, "lg_night", arg=str(night_token))
        self.assertNotEqual(card.last, TOO_LATE)
        payload = card.response.payloads[-1]
        self.assertIn("Les loups ont attaqué", str(payload["embed"].to_dict()))
        labels = [getattr(item, "label", None) for item in payload["view"].children]
        self.assertIn("Potion de vie", labels)
        await self.choose(3, "witch_save", token=night_token)
        await self.advance()
        self.assertIn(4, (await self.state())["alive"])

    async def test_single_wolf_has_no_private_space(self):
        self.use_guild(allowed=True)
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        self.assertEqual(self.guild.created, [])
        self.assertIsNone((await self.state())["wolf_channel"])
        card = await self.press(1, "lg_night")
        labels = [getattr(item, "label", None) for item in card.response.payloads[-1]["view"].children]
        self.assertNotIn("Écrire à la meute", labels)
        refused = await self.choose(1, "relay", "seul")
        self.assertIn("impossible", refused.last)
        role_card = await self.press(1, "lg_role", arg="")
        self.assertIn("Tu chasses seul", str(role_card.response.payloads[-1]["embed"].to_dict()))

    async def test_main_channel_silence_at_night_and_players_only_by_day(self):
        guild = FakeGuild(allowed=True)
        self.channel = FakeMainChannel(guild)
        self.use_guild(allowed=True)
        self.guild = guild
        self.channel.guild = guild
        self.bot.guild = guild
        roles = {1: ww.WOLF, 2: ww.SEER, 3: ww.WITCH, 4: ww.VILLAGER, 5: ww.VILLAGER, 6: ww.VILLAGER}
        await self.launch(roles)
        # nuit : personne n'écrit (ni joueurs, ni membres), le bot oui
        for uid in (1, 4, 99):
            self.assertFalse(self.channel.can_write(uid), uid)
        self.assertTrue(self.channel.can_write(0))
        await self.choose(1, "wolf", 4)
        await self.advance()
        await self.advance()  # jour : survivants seulement
        for uid in (1, 2, 3, 5, 6):
            self.assertTrue(self.channel.can_write(uid), uid)
        self.assertFalse(self.channel.can_write(4))  # mort : spectateur
        self.assertFalse(self.channel.can_write(99))  # non-participant
        await self.engine.cancel(self.eid, actor_id=9, reason="test")
        restored = {k.id: v.pair() for k, v in self.channel.overwrites.items()}
        self.assertEqual(restored, self.channel.original)  # permissions d'origine rétablies

    async def test_registration_has_no_timer(self):
        event = await self.engine.create_event(guild_id=GUILD, channel=self.channel, created_by=9,
                                               game_key="loup_garou", max_players=0, reward_amount=0, duration=None)
        self.assertIsNone((await self.db.get_event(event["id"]))["next_deadline"])
        for uid in range(1, 6):
            await self.engine.handle_component(self.inter(uid), event["id"], "join", "")
        self.clock.advance(3600)
        await self.engine.tick()
        self.assertEqual((await self.db.get_event(event["id"]))["status"], "registration")  # rien n'est annulé
        self.assertEqual(await self.engine.start_now(event["id"]), "not_enough")  # 5 joueurs : on attend
        await self.engine.handle_component(self.inter(6), event["id"], "join", "")
        self.assertEqual(await self.engine.start_now(event["id"]), "running")


if __name__ == "__main__":
    unittest.main()
