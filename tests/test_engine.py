"""Parties complètes simulées avec de faux objets Discord."""
import unittest
from types import SimpleNamespace

from config import DATA_DIR
from database import Database
from games import build_registry
from games.engine import Engine
from tests import fakes
from tests.fakes import Clock, FakeBot, FakeChannel, FakeInteraction

GUILD = 1


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.channel = FakeChannel()
        self.clock = Clock()
        self.bot = FakeBot(self.channel)
        self.games = build_registry(DATA_DIR)
        self.engine = Engine(self.bot, self.db, self.games, clock=self.clock)
        self.bot.engine = self.engine

    async def asyncTearDown(self) -> None:
        await self.db.close()
        for layout in fakes.LAYOUTS:
            fakes.check_layout(self, layout)
        fakes.LAYOUTS.clear()
        self.assert_embeds_valid()

    def assert_embeds_valid(self) -> None:
        """Chaque embed envoyé ou modifié respecte les limites de Discord."""
        embeds = []
        for message in self.channel.sent:
            for payload in [message.kwargs, *message.edits]:
                if payload.get("embed") is not None:
                    embeds.append(payload["embed"])
        self.assertTrue(embeds)
        for embed in embeds:
            data = embed.to_dict()
            self.assertLessEqual(len(data.get("title", "")), 256)
            self.assertLessEqual(len(data.get("description", "")), 4096)
            self.assertLessEqual(len(data.get("fields", [])), 25)
            for field in data.get("fields", []):
                self.assertTrue(field["name"].strip() and field["value"].strip(), field)
                self.assertLessEqual(len(field["name"]), 256)
                self.assertLessEqual(len(field["value"]), 1024)
            self.assertLessEqual(len(embed), 6000)

    def interaction(self, uid: int) -> FakeInteraction:
        return FakeInteraction(uid, GUILD, client=self.bot)

    async def launch(self, game: str, players=(1, 2), reward: int = 100, max_players: int = 0) -> int:
        event = await self.engine.create_event(
            guild_id=GUILD, channel=self.channel, created_by=9, game_key=game,
            max_players=max_players, reward_amount=reward, duration=None,
        )
        for uid in players:
            await self.engine.handle_component(self.interaction(uid), event["id"], "join", "")
        return event["id"]

    async def run_until_done(self, event_id: int, step: float = 1.0, limit: int = 2000) -> dict:
        for _ in range(limit):
            event = await self.db.get_event(event_id)
            if event["status"] in ("finished", "cancelled"):
                return event
            self.clock.advance(step)
            await self.engine.tick()
        self.fail("La partie ne s'est pas terminée")

    async def test_quiz_full_game(self):
        eid = await self.launch("quiz")
        # Sans signal de l'animateur, les inscriptions restent ouvertes indéfiniment.
        self.clock.advance(24 * 3600)
        await self.engine.tick()
        self.assertEqual((await self.db.get_event(eid))["status"], "registration")

        # Un joueur ne peut pas démarrer ; un organisateur, si.
        player = self.interaction(1)
        await self.engine.handle_component(player, eid, "start", "")
        self.assertIn("organisateur", player.last)
        organizer = self.interaction(9)
        organizer.user.guild_permissions = SimpleNamespace(administrator=False, manage_guild=True)
        await self.engine.handle_component(organizer, eid, "start", "")
        self.assertIn("démarré", organizer.last)
        event = await self.db.get_event(eid)
        self.assertEqual(event["status"], "running")
        questions = event["state"]["questions"]

        # Joueur 1 répond juste à tout, joueur 2 répond faux ; un intrus tente sa chance.
        for rnd, q in enumerate(questions):
            event = await self.db.get_event(eid)
            self.assertEqual(event["state"]["round"], rnd)
            good, bad = q["answer"], (q["answer"] + 1) % len(q["choices"])
            first = self.interaction(1)
            await self.engine.handle_component(first, eid, "answer", f"{rnd}-{good}")
            self.assertIsNone(first.last)  # réponse acceptée sans message
            again = self.interaction(1)
            await self.engine.handle_component(again, eid, "answer", f"{rnd}-{bad}")
            self.assertIn("déjà répondu", again.last)
            await self.engine.handle_component(self.interaction(2), eid, "answer", f"{rnd}-{bad}")
            intruder = self.interaction(3)
            await self.engine.handle_component(intruder, eid, "answer", f"{rnd}-{good}")
            self.assertIn("pas inscrit", intruder.last)
            # Fin du chrono, puis réponse tardive refusée
            self.clock.advance(event["config"]["duration"] + 0.5)
            await self.engine.tick()
            late = self.interaction(2)
            await self.engine.handle_component(late, eid, "answer", f"{rnd}-{good}")
            self.assertTrue("Trop tard" in late.last or "n'accepte pas" in late.last)
            self.clock.advance(6)  # pause entre deux questions
            await self.engine.tick()

        event = await self.run_until_done(eid)
        self.assertEqual(event["status"], "finished")
        rewards = await self.db.rewards_for_user(GUILD, 1)
        self.assertEqual([(r["amount"], r["status"]) for r in rewards], [(100, "pending")])
        self.assertEqual(await self.db.rewards_for_user(GUILD, 2), [])
        self.assertEqual((await self.db.get_player(GUILD, 1))["xp"], 60)
        # L'annonce finale a ses boutons désactivés
        announcement = self.channel.sent[0]
        final_view = announcement.edits[-1]["view"]
        self.assertTrue(all(item.item.disabled for item in final_view.children))

    async def guess(self, eid: int, uid: int, rnd: int, value: int) -> FakeInteraction:
        click = self.interaction(uid)
        await self.engine.handle_component(click, eid, "guess", str(rnd))
        if click.response.modal is None:
            return click
        click.response.modal.guess._value = str(value)
        submit = self.interaction(uid)
        await click.response.modal.on_submit(submit)
        return submit

    async def test_price_game_five_rounds(self):
        eid = await self.launch("juste_prix")
        await self.engine.start_now(eid)
        event = await self.db.get_event(eid)
        items = event["state"]["items"]
        self.assertEqual(len(items), 5)
        self.assertEqual(len({item["name"] for item in items}), 5)  # 5 objets différents
        duration = event["config"]["duration"]
        self.assertEqual(duration, 15)

        for rnd, item in enumerate(items):
            event = await self.db.get_event(eid)
            self.assertEqual((event["state"]["round"], event["state"]["phase"]), (rnd, "question"))
            # Joueur 1 vise juste, joueur 2 est plus loin.
            self.assertIsNone((await self.guess(eid, 1, rnd, item["price"] + 1)).last)  # pas de confirmation
            await self.guess(eid, 2, rnd, item["price"] * 2 + 10)
            self.assertIn("déjà proposé", (await self.guess(eid, 1, rnd, 5)).last)
            if rnd:  # un bouton d'un objet précédent n'est plus accepté
                self.assertIn("Trop tard", (await self.guess(eid, 2, rnd - 1, 5)).last)
            # Fin du chrono : révélation, puis pause, puis objet suivant
            self.clock.advance(duration + 0.5)
            await self.engine.tick()
            event = await self.db.get_event(eid)
            if rnd < 4:
                self.assertEqual(event["state"]["phase"], "pause")
                self.clock.advance(7)
                await self.engine.tick()

        event = await self.db.get_event(eid)
        self.assertEqual(event["status"], "finished")
        self.assertEqual(len(await self.db.rewards_for_user(GUILD, 1)), 1)
        self.assertEqual(await self.db.rewards_for_user(GUILD, 2), [])
        participants = {p: await self.db.get_player(GUILD, p) for p in (1, 2)}
        self.assertEqual(participants[1]["wins"], 1)
        # 5 messages d'objet + annonce + résultats, chaque objet révélé une fois
        reveals = [m for m in self.channel.sent if m.edits and "révélation" in m.edits[-1]["embed"].title.lower()]
        self.assertEqual(len(reveals), 5)

    async def test_mystery_box(self):
        eid = await self.launch("boite_mystere", players=(1, 2, 3))
        await self.engine.start_now(eid)
        boxes = (await self.db.get_event(eid))["state"]["boxes"]
        gain = boxes.index("gain")
        await self.engine.handle_component(self.interaction(1), eid, "pick", str(gain))
        await self.engine.handle_component(self.interaction(2), eid, "pick", str((gain + 1) % 3))
        second = self.interaction(1)
        await self.engine.handle_component(second, eid, "pick", str((gain + 2) % 3))
        self.assertIn("déjà choisi", second.last)
        await self.run_until_done(eid)
        self.assertEqual(len(await self.db.rewards_for_user(GUILD, 1)), 1)
        self.assertEqual(await self.db.rewards_for_user(GUILD, 2), [])
        self.assertEqual((await self.db.get_player(GUILD, 3))["xp"], 10)  # inscrit sans jouer

    async def test_autostart_when_full(self):
        eid = await self.launch("boite_mystere", players=(1, 2), max_players=3)
        self.assertEqual((await self.db.get_event(eid))["status"], "registration")
        last = self.interaction(3)
        await self.engine.handle_component(last, eid, "join", "")
        self.assertIn("dernière place", last.last)
        self.assertEqual((await self.db.get_event(eid))["status"], "running")
        late = self.interaction(4)
        await self.engine.handle_component(late, eid, "join", "")
        self.assertIn("fermées", late.last)

    async def test_start_without_players_keeps_registration_open(self):
        eid = await self.launch("quiz", players=())
        self.assertEqual(await self.engine.start_now(eid), "empty")
        self.assertEqual((await self.db.get_event(eid))["status"], "registration")
        await self.engine.handle_component(self.interaction(1), eid, "join", "")
        self.assertEqual(await self.engine.start_now(eid), "running")

    async def test_cancel_during_game_gives_nothing(self):
        eid = await self.launch("boite_mystere")
        await self.engine.start_now(eid)
        boxes = (await self.db.get_event(eid))["state"]["boxes"]
        await self.engine.handle_component(self.interaction(1), eid, "pick", str(boxes.index("gain")))
        self.assertTrue(await self.engine.cancel(eid, actor_id=9, reason="test"))
        await self.run_until_done(eid)
        self.assertEqual(await self.db.rewards_for_user(GUILD, 1), [])
        late = self.interaction(2)
        await self.engine.handle_component(late, eid, "pick", "0")
        self.assertIn("n'accepte pas", late.last)

    async def test_game_resumes_after_restart(self):
        eid = await self.launch("quiz")
        await self.engine.start_now(eid)
        # Le bot « redémarre » : nouveau moteur, nouveaux verrous, même base.
        self.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.bot.engine = self.engine
        self.clock.advance(3600)  # longue coupure
        await self.engine.tick()
        event = await self.db.get_event(eid)
        self.assertEqual(event["state"]["phase"], "pause")  # la question échue a été corrigée une fois
        event = await self.run_until_done(eid)
        self.assertEqual(event["status"], "finished")
        self.assertEqual(await self.db.rewards_for_user(GUILD, 1), [])  # personne n'a répondu
