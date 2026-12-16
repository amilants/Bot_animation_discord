"""Le Quiz évite de reposer les mêmes questions trop souvent."""
import random
import unittest

from config import DATA_DIR
from database import Database
from games.quiz import load_questions, pick_least_recent

QUESTIONS = [{"id": f"q{i:03d}"} for i in range(1, 101)]


class PickTests(unittest.TestCase):
    def test_unseen_questions_first(self):
        rng = random.Random(1)
        last_used: dict[str, float] = {}
        seen: set[str] = set()
        # 100 questions, 10 par partie : 10 parties sans jamais répéter une question.
        for game in range(10):
            chosen = pick_least_recent(QUESTIONS, last_used, 10, rng)
            ids = {q["id"] for q in chosen}
            self.assertEqual(len(ids), 10)
            self.assertFalse(ids & seen, f"répétition à la partie {game + 1}")
            seen |= ids
            last_used.update({i: float(game) for i in ids})
        self.assertEqual(len(seen), 100)

    def test_oldest_questions_come_back_first(self):
        last_used = {q["id"]: float(i) for i, q in enumerate(QUESTIONS)}  # q001 la plus ancienne
        chosen = pick_least_recent(QUESTIONS, last_used, 10, random.Random(2))
        self.assertEqual({q["id"] for q in chosen}, {f"q{i:03d}" for i in range(1, 11)})

    def test_order_is_shuffled(self):
        orders = {tuple(q["id"] for q in pick_least_recent(QUESTIONS, {}, 10, random.Random(s))) for s in range(5)}
        self.assertGreater(len(orders), 1)

    def test_question_file(self):
        questions = load_questions(DATA_DIR / "questions.json")
        self.assertEqual(len(questions), 100)
        self.assertEqual(len({q["question"] for q in questions}), 100)  # pas de doublon


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_is_per_guild(self):
        db = Database(":memory:")
        await db.connect()
        try:
            await db.mark_content_used(1, "quiz", ["q001", "q002"], 10.0)
            await db.mark_content_used(1, "quiz", ["q002"], 20.0)
            await db.mark_content_used(2, "quiz", ["q003"], 30.0)
            self.assertEqual(await db.content_last_used(1, "quiz"), {"q001": 10.0, "q002": 20.0})
            self.assertEqual(await db.content_last_used(2, "quiz"), {"q003": 30.0})
            self.assertEqual(await db.content_last_used(1, "juste_prix"), {})
        finally:
            await db.close()


if __name__ == "__main__":
    unittest.main()
