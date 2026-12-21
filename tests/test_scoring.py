import unittest
from types import SimpleNamespace

from config import DATA_DIR
from games import build_registry
from games.base import answer_window_open
from games.mystery_box import box_results, draw_boxes
from games.price import parse_price, rank_price
from games.quiz import rank_quiz
from permissions import is_organizer
from utils import level_for_xp, month_start_ts


def sub(uid, rnd, answer, at, sid=0):
    return {"id": sid, "user_id": uid, "round": rnd, "answer": str(answer), "submitted_at": at}


class QuizScoringTests(unittest.TestCase):
    def test_tie_broken_by_cumulative_time(self):
        answers = {0: 1, 1: 2}
        starts = {0: 100.0, 1: 200.0}
        subs = [sub(1, 0, 1, 105), sub(1, 1, 2, 210), sub(2, 0, 1, 102), sub(2, 1, 2, 203), sub(3, 0, 0, 101)]
        ranking = rank_quiz([1, 2, 3], subs, answers, starts, duration=20)
        self.assertEqual([r[0] for r in ranking], [2, 1, 3])
        self.assertEqual(ranking[0][1], 2)
        self.assertAlmostEqual(ranking[0][2], 5.0)
        self.assertAlmostEqual(ranking[2][2], 21.0)  # 1 s + 20 s pour la question sans réponse

    def test_non_participant_ignored(self):
        ranking = rank_quiz([1], [sub(99, 0, 1, 101)], {0: 1}, {0: 100.0}, 20)
        self.assertEqual([r[0] for r in ranking], [1])


class PriceTests(unittest.TestCase):
    def test_parse(self):
        cases = {"12500": 12500, "12 500": 12500, "12.500": 12500, "12,500 €": 12500,
                 "99,90": 100, "1 000 000": 1_000_000, "abc": None, "-5": None, "": None}
        for raw, expected in cases.items():
            self.assertEqual(parse_price(raw), expected, raw)

    def test_closest_wins_then_earliest(self):
        subs = [sub(1, 0, 900, 105, 1), sub(2, 0, 1100, 103, 2), sub(3, 0, 2000, 101, 3)]
        self.assertEqual([r[0] for r in rank_price(subs, 1000)], [2, 1, 3])


class PriceGameRankingTests(unittest.TestCase):
    def test_points_then_average_error(self):
        from games.price import rank_price_game
        rounds = [
            (100, [sub(1, 0, 100, 1, 1), sub(2, 0, 90, 2, 2), sub(3, 0, 300, 3, 3)]),  # 1:3 2:2 3:1
            (200, [sub(2, 1, 200, 1, 4), sub(1, 1, 210, 2, 5)]),  # 2:3 1:2 ; 3 sans réponse
        ]
        ranking = rank_price_game([1, 2, 3], rounds)
        self.assertEqual([(uid, pts, won) for uid, pts, won, _ in ranking], [(1, 5, 1), (2, 5, 1), (3, 1, 0)])
        self.assertAlmostEqual(ranking[0][3], 2.5)  # (0 % + 5 %) / 2 : départage le joueur 2 (5 %)
        self.assertAlmostEqual(ranking[2][3], 100.0)  # 200 % plafonné à 100, + 100 % sans réponse


class MysteryBoxTests(unittest.TestCase):
    def test_draw_contains_each_kind(self):
        self.assertEqual(sorted(draw_boxes()), ["consolation", "gage", "gain"])

    def test_winners_are_gain_pickers(self):
        picks, winners = box_results(["gage", "gain", "consolation"],
                                     [sub(1, 0, 1, 10, 1), sub(2, 0, 0, 11, 2), sub(3, 0, 1, 12, 3)])
        self.assertEqual(winners, [1, 3])
        self.assertEqual(picks[0], [2])


class RulesTests(unittest.TestCase):
    def test_late_answer_refused(self):
        state = {"phase": "question", "round": 2, "deadline": 100.0}
        self.assertTrue(answer_window_open(state, phase="question", round_=2, now=100.0))
        self.assertFalse(answer_window_open(state, phase="question", round_=2, now=100.01))
        self.assertFalse(answer_window_open(state, phase="question", round_=1, now=50.0))
        self.assertFalse(answer_window_open({**state, "phase": "pause"}, phase="question", round_=2, now=50))

    def test_organizer_permissions(self):
        perms = lambda admin=False, manage=False: SimpleNamespace(administrator=admin, manage_guild=manage)
        cfg = {"organizer_role_id": 42}
        member = SimpleNamespace(guild_permissions=perms(), roles=[SimpleNamespace(id=7)])
        self.assertFalse(is_organizer(member, cfg))
        member.roles.append(SimpleNamespace(id=42))
        self.assertTrue(is_organizer(member, cfg))
        self.assertTrue(is_organizer(SimpleNamespace(guild_permissions=perms(manage=True), roles=[]), {}))
        self.assertFalse(is_organizer(SimpleNamespace(id=1), cfg))  # utilisateur hors serveur

    def test_who_can_start(self):
        from permissions import can_start
        no_perms = SimpleNamespace(administrator=False, manage_guild=False)
        event = {"created_by": 5}
        launcher = SimpleNamespace(id=5, guild_permissions=no_perms, roles=[])
        other = SimpleNamespace(id=6, guild_permissions=no_perms, roles=[])
        organizer = SimpleNamespace(id=7, guild_permissions=no_perms, roles=[SimpleNamespace(id=42)])
        cfg = {"organizer_role_id": 42}
        self.assertTrue(can_start(launcher, event, cfg))
        self.assertFalse(can_start(other, event, cfg))
        self.assertTrue(can_start(organizer, event, cfg))

    def test_levels_and_month(self):
        self.assertEqual([level_for_xp(x) for x in (0, 99, 100, 250)], [1, 1, 2, 3])
        # 15/03/2026 12:00 UTC -> début de mois à Bruxelles = 28/02/2026 23:00 UTC
        self.assertEqual(month_start_ts("Europe/Brussels", 1773576000), 1772319600)


class DataFilesTests(unittest.TestCase):
    def test_registry_loads_data(self):
        games = build_registry(DATA_DIR)
        self.assertEqual(set(games), {"quiz", "juste_prix", "boite_mystere",
                                      "pierre_papier_ciseaux", "rebus", "petit_bac", "loup_garou", "tenues"})
        self.assertGreaterEqual(len(games["quiz"].questions), 10)
        self.assertEqual(games["quiz"].build_config(5)["duration"], 10)  # bornage
        self.assertEqual(games["quiz"].build_config(None)["duration"], 20)
        items = games["juste_prix"].items
        self.assertGreaterEqual(len(items), 100)
        self.assertTrue(all(item.get("emoji") or item.get("image") for item in items))

    def test_twemoji_url(self):
        from games.price import TWEMOJI_BASE, twemoji_url
        self.assertEqual(twemoji_url("🚗"), TWEMOJI_BASE + "1f697.png")
        self.assertEqual(twemoji_url("🛥️"), TWEMOJI_BASE + "1f6e5.png")  # U+FE0F retiré
