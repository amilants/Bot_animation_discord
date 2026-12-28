"""Pierre-papier-ciseaux, Rébus et Petit bac : logique pure et parties simulées."""
import random
import unittest
from types import SimpleNamespace

from cogs.announcements import AnnouncementsCog, NEW_GAMES
from config import DATA_DIR
from database import Database
from games import build_registry
from games.engine import Engine
from games.normalize import first_letter, normalize
from games.petit_bac import pick_round, score_round, vote_decision
from games.rebus import is_correct, load_rebus
from games.rps import draw_bracket, next_pairs, outcome
from tests import fakes
from tests.fakes import Clock, FakeBot, FakeChannel, FakeInteraction

GUILD = 1


class PureLogicTests(unittest.TestCase):
    def test_rps_nine_combinations(self):
        expected = {
            ("p", "p"): 0, ("p", "f"): -1, ("p", "c"): 1,
            ("f", "p"): 1, ("f", "f"): 0, ("f", "c"): -1,
            ("c", "p"): -1, ("c", "f"): 1, ("c", "c"): 0,
        }
        for (a, b), result in expected.items():
            self.assertEqual(outcome(a, b), result, (a, b))

    def test_bracket_with_byes(self):
        for n in range(2, 33):
            players = list(range(1, n + 1))
            pairs = draw_bracket(players, random.Random(n))
            flat = [p for pair in pairs for p in pair if p is not None]
            self.assertEqual(sorted(flat), players)  # chacun une fois
            self.assertEqual(len(pairs) & (len(pairs) - 1), 0)  # puissance de deux
            self.assertTrue(all(pair[0] is not None for pair in pairs))  # jamais deux exemptions
        self.assertEqual(sum(1 for p in draw_bracket([1, 2, 3, 4, 5]) if p[1] is None), 3)
        self.assertEqual(next_pairs([1, None, 3, 4]), [[1, None], [3, 4]])

    def test_normalize(self):
        self.assertEqual(normalize("  L'Œuf-Dur !"), normalize("loeuf dur"))
        self.assertEqual(normalize("Éléphant"), "elephant")
        self.assertEqual(normalize("Le Roi Lion", strip_articles=True), "roilion")
        self.assertEqual(first_letter("Le Roi Lion", strip_articles=True), "R")
        self.assertEqual(first_letter("Le Roi Lion"), "L")
        self.assertEqual(first_letter("Écureuil"), "E")

    def test_rebus_answers(self):
        items = {i["id"]: i for i in load_rebus(DATA_DIR / "rebus.json")}
        spider = items["r004"]
        for proposal in ("Spider-Man", "spiderman", "Spider Man", "SPIDER-MAN !"):
            self.assertTrue(is_correct(spider, proposal), proposal)
        self.assertFalse(is_correct(spider, "Batman"))
        self.assertFalse(is_correct(spider, "Spider"))  # pas d'approximation
        self.assertTrue(is_correct(items["r016"], "chateau"))  # accents ignorés
        self.assertGreaterEqual(len(items), 100)

    def test_vote_decision(self):
        self.assertIsNone(vote_decision({}))
        self.assertIsNone(vote_decision({"1": True}))  # un seul vote : pas de quorum
        self.assertIsNone(vote_decision({"1": True, "2": False}))  # égalité
        self.assertTrue(vote_decision({"1": True, "2": True}))
        self.assertFalse(vote_decision({"1": True, "2": False, "3": False}))

    def test_score_example_from_spec(self):
        grid = {
            "alice": ["Marie", "Mouton", "Mons", "Maçon", "Mangue"],
            "bob": ["Marie", "Marmotte", "Marseille", "Médecin", "Melon"],
            "chloe": ["Marc", "Marmotte", "Madrid", "Maçon", ""],
        }
        entries = []
        for uid, answers in grid.items():
            for col, text in enumerate(answers):
                entries.append({"uid": uid, "cat": str(col), "key": normalize(text), "valid": bool(text)})
        score_round(entries)
        totals = {uid: sum(e["points"] for e in entries if e["uid"] == uid) for uid in grid}
        self.assertEqual(totals, {"alice": 40, "bob": 40, "chloe": 30})

    def test_pick_round(self):
        game = build_registry(DATA_DIR)["petit_bac"]
        used: list[str] = []
        for _ in range(5):
            letter, cats = pick_round(game.categories, game.letters, used, 5, random.Random(len(used)))
            self.assertNotIn(letter, used)
            used.append(letter)
            self.assertEqual(len(cats), 5)
            self.assertEqual(len({c.group for c in cats}), 5)  # jamais deux catégories proches


class MultiplayerGameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.channel = FakeChannel()
        self.clock = Clock()
        self.bot = FakeBot(self.channel)
        self.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.bot.engine = self.engine
        self.bot.db = self.db

    async def asyncTearDown(self) -> None:
        await self.db.close()
        for layout in fakes.LAYOUTS:
            fakes.check_layout(self, layout)
        fakes.LAYOUTS.clear()
        for message in self.channel.sent:  # tous les embeds respectent les limites de Discord
            for payload in [message.kwargs, *message.edits]:
                embed = payload.get("embed")
                if embed is None:
                    continue
                data = embed.to_dict()
                self.assertLessEqual(len(data.get("title", "")), 256)
                self.assertLessEqual(len(data.get("description", "")), 4096)
                self.assertLessEqual(len(data.get("fields", [])), 25)
                for field in data.get("fields", []):
                    self.assertTrue(field["name"].strip() and field["value"].strip(), field)
                    self.assertLessEqual(len(field["value"]), 1024)
                self.assertLessEqual(len(embed), 6000)
            view = message.kwargs.get("view")
            if view is not None:
                self.assertLessEqual(len(view.children), 25)

    def inter(self, uid: int, *, admin: bool = False) -> FakeInteraction:
        interaction = FakeInteraction(uid, GUILD, client=self.bot)
        interaction.user = SimpleNamespace(
            id=uid, roles=[], guild_permissions=SimpleNamespace(administrator=admin, manage_guild=admin))
        return interaction

    async def launch(self, game: str, players=(1, 2), places: int = 0) -> int:
        event = await self.engine.create_event(
            guild_id=GUILD, channel=self.channel, created_by=9, game_key=game,
            max_players=places, reward_amount=0, duration=None,
        )
        for uid in players:
            await self.engine.handle_component(self.inter(uid), event["id"], "join", "")
        return event["id"]

    async def state(self, eid: int) -> dict:
        return (await self.db.get_event(eid))["state"]

    async def tick(self, seconds: float = 1.0) -> None:
        self.clock.advance(seconds)
        await self.engine.tick()

    async def run_until_done(self, eid: int, limit: int = 3000) -> dict:
        for _ in range(limit):
            event = await self.db.get_event(eid)
            if event["status"] in ("finished", "cancelled"):
                return event
            await self.tick()
        self.fail("La partie ne s'est pas terminée")

    # ------------------------------------------------------------ inscriptions
    async def test_registration_rules(self):
        # Pierre-papier-ciseaux : 2 places par défaut, démarrage dès que c'est complet.
        eid = await self.launch("pierre_papier_ciseaux", players=(1, 2))
        event = await self.db.get_event(eid)
        self.assertEqual((event["max_players"], event["status"]), (2, "running"))

        # Rébus : seul inscrit au bout de 2 minutes → annulé, pas assez de joueurs.
        eid = await self.launch("rebus", players=(1,))
        self.assertEqual(await self.engine.start_now(eid), "not_enough")
        await self.tick(119)
        self.assertEqual((await self.db.get_event(eid))["status"], "registration")
        await self.tick(2)
        self.assertEqual((await self.db.get_event(eid))["status"], "cancelled")
        self.assertIn("Pas assez de joueurs", self.channel.sent[-1].kwargs["embed"].description)

        # Aucun inscrit au bout de 2 minutes → annulé.
        eid = await self.launch("rebus", players=())
        await self.tick(121)
        self.assertEqual((await self.db.get_event(eid))["status"], "cancelled")

        # Les autres jeux : ouverts pendant 1 h, puis annulés s'ils n'ont pas démarré (même avec assez d'inscrits).
        for game, players, places in (("pierre_papier_ciseaux", (1, 2), 8), ("petit_bac", (1, 2), 0),
                                      ("quiz", (1,), 0), ("loup_garou", (), 0)):
            eid = await self.launch(game, players=players, places=places)
            await self.tick(3599)
            self.assertEqual((await self.db.get_event(eid))["status"], "registration", game)
            await self.tick(1)
            self.assertEqual((await self.db.get_event(eid))["status"], "cancelled", game)
            self.assertIn("annulation automatique", self.channel.sent[-1].kwargs["embed"].description)

        # Démarrée avant la fin du délai : la partie n'est pas annulée.
        eid = await self.launch("quiz", players=(1,))
        await self.tick(3599)
        self.clock.advance(1)
        self.assertEqual(await self.engine.start_now(eid), "running")

        # Petit bac : 4 places par défaut, démarrage à la quatrième.
        eid = await self.launch("petit_bac", players=(1, 2, 3))
        self.assertEqual((await self.db.get_event(eid))["status"], "registration")
        await self.engine.handle_component(self.inter(4), eid, "join", "")
        event = await self.db.get_event(eid)
        self.assertEqual((event["max_players"], event["status"]), (4, "running"))

    # -------------------------------------------------- pierre-papier-ciseaux
    async def choose(self, eid: int, uid: int, letter: str) -> FakeInteraction:
        st = await self.state(eid)
        match = next(m for m in st["rounds"][st["tour"]] if uid in m["players"] and m["status"] == "playing")
        interaction = self.inter(uid)
        await self.engine.handle_component(interaction, eid, "ppc", f"{match['code']}-{letter}")
        return interaction

    async def test_duel_best_of_three(self):
        eid = await self.launch("pierre_papier_ciseaux")
        first = await self.choose(eid, 1, "p")
        self.assertIn("Pierre", first.last)  # confirmation privée
        again = await self.choose(eid, 1, "f")
        self.assertIn("définitif", again.last)  # double clic refusé
        intruder = self.inter(3)
        st = await self.state(eid)
        await self.engine.handle_component(intruder, eid, "ppc", f"{st['rounds'][0][0]['code']}-p")
        self.assertIn("pas inscrit", intruder.last)
        await self.choose(eid, 2, "c")  # pierre bat ciseaux : 1-0
        await self.choose(eid, 1, "f")
        await self.choose(eid, 2, "f")  # égalité : ne compte pas
        match = (await self.state(eid))["rounds"][0][0]
        me = match["players"].index(1)  # l'ordre des joueurs est tiré au sort
        self.assertEqual((match["wins"][me], match["wins"][1 - me], match["manche"]), (1, 0, 3))
        await self.choose(eid, 1, "c")
        await self.choose(eid, 2, "f")  # ciseaux bat papier : 2-0
        event = await self.run_until_done(eid)
        self.assertEqual(event["status"], "finished")
        self.assertEqual((await self.db.get_player(GUILD, 1))["wins"], 1)
        self.assertEqual((await self.db.get_player(GUILD, 2))["wins"], 0)

    async def test_duel_forfeit_and_double_absence(self):
        eid = await self.launch("pierre_papier_ciseaux")
        await self.choose(eid, 1, "p")
        await self.tick(31)  # joueur 2 absent : manche perdue par forfait
        match = (await self.state(eid))["rounds"][0][0]
        self.assertEqual(match["wins"][match["players"].index(1)], 1)
        await self.tick(31)  # plus personne ne joue : duel annulé
        event = await self.run_until_done(eid)
        self.assertEqual(event["state"]["rounds"][0][0]["result"], "void")
        self.assertIsNone(event["state"]["champion"])
        # Le joueur 2 n'a jamais joué : ni XP ni partie comptée.
        self.assertEqual((await self.db.get_player(GUILD, 2))["games_played"], 0)
        self.assertEqual((await self.db.get_player(GUILD, 1))["games_played"], 1)

    async def test_tournament_five_players(self):
        eid = await self.launch("pierre_papier_ciseaux", players=(1, 2, 3, 4, 5), places=5)
        self.assertEqual((await self.db.get_event(eid))["status"], "running")
        for _ in range(500):
            event = await self.db.get_event(eid)
            if event["status"] != "running":
                break
            st = event["state"]
            for match in [m for m in st["rounds"][st["tour"]] if m["status"] == "playing"]:
                a, b = match["players"]
                await self.choose(eid, a, "p")
                await self.choose(eid, b, "c")
            await self.tick()
        event = await self.db.get_event(eid)
        self.assertEqual(event["status"], "finished")
        st = event["state"]
        self.assertEqual([len(r) for r in st["rounds"]], [4, 2, 1])  # tableau de 8, 3 exemptions
        champion = st["champion"]
        self.assertIsNotNone(champion)
        self.assertGreaterEqual(st["stats"][str(champion)]["won"], 1)

    async def test_duel_round_cap_draw(self):
        eid = await self.launch("pierre_papier_ciseaux")
        for _ in range(15):  # 15 égalités : plafond atteint, duel nul
            await self.choose(eid, 1, "p")
            await self.choose(eid, 2, "p")
        event = await self.run_until_done(eid)
        self.assertEqual(event["state"]["rounds"][0][0]["result"], "draw")
        self.assertIsNone(event["state"]["champion"])

    # ------------------------------------------------------------------ rébus
    async def propose(self, eid: int, uid: int, text: str) -> FakeInteraction:
        game = self.engine.games["rebus"]
        rnd = (await self.state(eid))["round"]
        interaction = self.inter(uid)
        await self.engine.run_game_action(
            interaction, eid, lambda ctx: game.submit_answer(ctx, interaction, text, rnd))
        return interaction

    async def test_rebus_game(self):
        eid = await self.launch("rebus", players=(1, 2, 3))
        await self.engine.start_now(eid)
        st = await self.state(eid)
        self.assertEqual(len({i["id"] for i in st["items"]}), 5)  # pas de répétition
        first = self.channel.sent[-1].kwargs["embed"]
        self.assertIn("Thème", first.description)  # thème visible dès le départ
        answer = st["items"][0]["answer"]

        wrong = await self.propose(eid, 1, "zzz")
        self.assertIn("Encore **2**", wrong.last)
        fast = await self.propose(eid, 1, "yyy")
        self.assertIn("Doucement", fast.last)  # 2 s entre deux tentatives
        self.clock.advance(2)
        good = await self.propose(eid, 2, answer.upper())
        self.assertIn("+10", good.last)
        again = await self.propose(eid, 2, answer)
        self.assertIn("déjà trouvé", again.last)
        good1 = await self.propose(eid, 1, answer)
        self.assertIn("+7", good1.last)

        # Mi-temps : second indice publié pour tous.
        await self.tick(23)
        message = self.channel.sent[-1]
        if st["items"][0].get("hint"):
            self.assertTrue(any(f.name == "Second indice" and "à mi-temps" not in f.value
                                for f in message.edits[-1]["embed"].fields))

        # Joueur 3 : trois mauvaises tentatives, puis refus.
        for _ in range(3):
            await self.propose(eid, 3, "nope")
            self.clock.advance(2)
        blocked = await self.propose(eid, 3, answer)
        self.assertIn("tentatives", blocked.last)

        event = await self.run_until_done(eid)
        self.assertEqual(event["status"], "finished")
        self.assertEqual(event["state"]["scores"], {"1": 7, "2": 10, "3": 0})
        self.assertEqual((await self.db.get_player(GUILD, 2))["wins"], 1)

    async def test_rebus_everyone_found_ends_round(self):
        eid = await self.launch("rebus", players=(1, 2))
        await self.engine.start_now(eid)
        answer = (await self.state(eid))["items"][0]["answer"]
        await self.propose(eid, 1, answer)
        await self.propose(eid, 2, answer)
        await self.tick()
        self.assertEqual((await self.state(eid))["phase"], "pause")

    # ------------------------------------------------------------- petit bac
    async def fill(self, eid: int, uid: int, values: list[str]) -> FakeInteraction:
        game = self.engine.games["petit_bac"]
        rnd = (await self.state(eid))["round"]
        interaction = self.inter(uid)
        await self.engine.run_game_action(
            interaction, eid, lambda ctx: game.save_grid(ctx, interaction, values, rnd))
        return interaction

    def word(self, cat_id: str, letter: str, skip: int = 0) -> str:
        cat = self.engine.games["petit_bac"].by_id[cat_id]
        words = [w for w in cat.aliases if w.upper().startswith(letter)]
        return sorted(set(cat.aliases[w] for w in words))[skip]

    async def test_petit_bac_round_with_vote(self):
        eid = await self.launch("petit_bac", players=(1, 2, 3))
        await self.engine.start_now(eid)
        st = await self.state(eid)
        letter, cats = st["letter"], st["cats"]
        w0 = self.word(cats[0], letter)
        w0b = self.word(cats[0], letter, 1)
        w1 = self.word(cats[1], letter)
        unknown = f"{letter}zorglub"
        bad = "Qqqq"

        first = await self.fill(eid, 1, [w0, bad, "", "", ""])
        self.assertIn("2** / 5", first.last)  # une réponse hors lettre compte comme remplie
        await self.fill(eid, 1, [w0, w1, unknown, "", ""])  # grille modifiée avant l'échéance
        await self.fill(eid, 2, [w0, w1, "", "", ""])
        await self.fill(eid, 3, [w0b, bad, "", "", ""])
        for uid in (1, 2, 3):
            await self.engine.handle_component(self.inter(uid), eid, "bac_lockok", str(st["round"]))
        late = await self.fill(eid, 1, ["x"] * 5)
        self.assertIn("verrouillée", late.last)

        await self.tick()  # tout le monde a terminé : vérification
        st = await self.state(eid)
        self.assertEqual(st["phase"], "vote")
        review = st["review"]["0"]
        self.assertEqual([it["text"] for it in review], [unknown])
        own = self.inter(1)
        await self.engine.handle_component(own, eid, "bac_vote", "0-0-y")
        self.assertIn("propre réponse", own.last)  # pas de vote sur sa réponse
        for uid in (2, 3):
            await self.engine.handle_component(self.inter(uid), eid, "bac_vote", "0-0-y")
        await self.tick(31)
        st = await self.state(eid)
        self.assertEqual(st["phase"], "pause")
        # 1 : w0 partagé 5 + w1 partagé 5 + réponse validée par vote 10 ; 2 : 5 + 5 ; 3 : 10 + 0.
        self.assertEqual(st["scores"], {"1": 20, "2": 10, "3": 10})

        event = await self.run_until_done(eid)
        self.assertEqual(event["status"], "finished")
        self.assertEqual((await self.db.get_player(GUILD, 1))["wins"], 1)

    async def test_petit_bac_two_players_staff_decision(self):
        eid = await self.launch("petit_bac", players=(1, 2))
        await self.engine.start_now(eid)
        st = await self.state(eid)
        await self.fill(eid, 1, [f"{st['letter']}zorglub", "", "", "", ""])
        await self.tick(91)  # fin du chrono, sans verrouillage
        self.assertEqual((await self.state(eid))["phase"], "staff")  # à deux : décision staff directe
        player = self.inter(2)
        await self.engine.handle_component(player, eid, "bac_vote", "0-0-y")
        self.assertIn("organisateurs", player.last)
        staff = self.inter(9, admin=True)
        await self.engine.handle_component(staff, eid, "bac_vote", "0-0-n")
        self.assertIn("refusée", staff.last)
        await self.tick()
        st = await self.state(eid)
        self.assertEqual(st["scores"], {"1": 0, "2": 0})
        self.assertEqual(st["details"]["0"][0]["status"], "refused")

    async def test_petit_bac_remembers_staff_decisions(self):
        from cogs.petit_bac import PetitBacCog
        game = self.engine.games["petit_bac"]
        decisions = {}
        for accept in ("y", "n"):  # partie 1 : mot accepté ; partie 2 : un autre mot refusé
            eid = await self.launch("petit_bac", players=(1, 2))
            await self.engine.start_now(eid)
            st = await self.state(eid)
            word = f"{st['letter']}zorglub{accept}"
            decisions[accept] = (st["cats"][0], word)
            await self.fill(eid, 1, [word, "", "", "", ""])
            await self.tick(91)
            await self.engine.handle_component(self.inter(9, admin=True), eid, "bac_vote", f"0-0-{accept}")
            await self.engine.cancel(eid, actor_id=9, reason="test")

        # Partie suivante : mêmes mots (même catégorie), reconnus sans vote.
        eid = await self.launch("petit_bac", players=(1, 2))
        await self.engine.start_now(eid)
        st = await self.state(eid)
        ctx = self.engine.context(await self.db.get_event(eid))
        memory = await self.db.bac_memory(GUILD)
        for accept, expected in (("y", ("known", True)), ("n", ("refused", False))):
            cat_id, word = decisions[accept]
            ctx.state["cats"], ctx.state["letter"] = [cat_id], word[0].upper()
            ctx.state["grids"] = {str(st["round"]): {uid: [f" {word.upper()} "] for uid in st["scores"]}}
            entry = game._evaluate(ctx, memory)[0]
            self.assertEqual((entry["status"], entry["valid"]), expected)

        # Commandes : liste et oubli, réservées aux animateurs.
        cog = PetitBacCog(self.bot)
        refused = self.inter(1)
        await PetitBacCog.mots.callback(cog, refused)
        self.assertIn("Réservé", refused.last)
        listing = self.inter(9, admin=True)
        await PetitBacCog.mots.callback(cog, listing)
        self.assertIn("✅", listing.last)
        self.assertIn("❌", listing.last)
        cat_id, word = decisions["y"]
        forget = self.inter(9, admin=True)
        await PetitBacCog.oublier.callback(cog, forget, cat_id, word.upper())
        self.assertIn("oublié", forget.last)
        self.assertNotIn((cat_id, game.word_key(cat_id, word)), await self.db.bac_memory(GUILD))
        again = self.inter(9, admin=True)
        await PetitBacCog.oublier.callback(cog, again, cat_id, word)
        self.assertIn("n'est pas retenu", again.last)
        choices = await cog._categories(self.inter(9), "ani")
        self.assertEqual([c.value for c in choices], ["animal"])

    async def test_petit_bac_unverified_answer(self):
        eid = await self.launch("petit_bac", players=(1, 2, 3))
        await self.engine.start_now(eid)
        st = await self.state(eid)
        await self.fill(eid, 1, [f"{st['letter']}zorglub", "", "", "", ""])
        await self.tick(91)
        await self.tick(31)  # aucun vote
        self.assertEqual((await self.state(eid))["phase"], "staff")
        await self.tick(61)  # aucune décision staff : non vérifiée
        st = await self.state(eid)
        self.assertEqual(st["details"]["0"][0]["status"], "unverified")
        self.assertEqual(st["scores"]["1"], 0)

    async def test_big_games_fit_discord_limits(self):
        # Tournoi complet à 32 joueurs (5 tours) et Petit bac à 20 joueurs avec beaucoup de votes.
        eid = await self.launch("pierre_papier_ciseaux", players=range(1, 33), places=32)
        for _ in range(500):
            event = await self.db.get_event(eid)
            if event["status"] != "running":
                break
            st = event["state"]
            for match in [m for m in st["rounds"][st["tour"]] if m["status"] == "playing"]:
                await self.choose(eid, match["players"][0], "f")
                await self.choose(eid, match["players"][1], "p")
            await self.tick()
        self.assertEqual((await self.db.get_event(eid))["status"], "finished")

        eid = await self.launch("petit_bac", players=range(100, 120), places=20)
        st = await self.state(eid)
        for uid in range(100, 120):
            await self.fill(eid, uid, [f"{st['letter']}inconnu{uid}{i} " + "x" * 60 for i in range(5)])
        await self.tick(91)
        st = await self.state(eid)
        self.assertEqual(len(st["review"]["0"]), 100)
        self.assertEqual(len(st["review_messages"]), 9)  # 12 réponses par message
        event = await self.run_until_done(eid)
        self.assertEqual(event["status"], "finished")

    # --------------------------------------------------------------- annonce
    async def test_new_games_announced_once(self):
        cog = AnnouncementsCog(self.bot)
        await self.db.update_config(GUILD, channel_id=self.channel.id)
        config = await self.db.get_config(GUILD)
        games = [self.engine.games[k] for k in NEW_GAMES]
        self.assertTrue(await cog.announce_once(config, games))
        self.assertFalse(await cog.announce_once(config, games))
        announcements = [m for m in self.channel.sent if "nouveau" in (m.kwargs["embed"].title or "").lower()]
        self.assertEqual(len(announcements), 1)
        self.assertEqual(len(announcements[0].kwargs["embed"].fields), 4)


if __name__ == "__main__":
    unittest.main()


class DirectMessageTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_reply_once_per_hour(self):
        from cogs.direct_messages import DirectMessagesCog

        now = [0.0]
        cog = DirectMessagesCog(bot=None, clock=lambda: now[0])
        sent = []

        class Channel:
            async def send(self, **kwargs):
                sent.append(fakes._unwrap(kwargs)["embed"])

        def message(author_id: int, *, guild=None, bot=False):
            return SimpleNamespace(guild=guild, author=SimpleNamespace(id=author_id, bot=bot), channel=Channel())

        await cog.on_message(message(1))
        await cog.on_message(message(1))  # même personne, moins d'une heure après : pas de réponse
        await cog.on_message(message(2))
        await cog.on_message(message(3, guild=object()))  # message sur un serveur : ignoré
        await cog.on_message(message(4, bot=True))  # autre bot : ignoré
        now[0] = 3601
        await cog.on_message(message(1))
        self.assertEqual(len(sent), 3)
        self.assertIn("Khaez HARLOW", sent[0].description)
