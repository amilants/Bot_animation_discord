import tempfile
import unittest
from pathlib import Path

from database import Database

GUILD_A, GUILD_B = 111, 222


async def make_event(db: Database, guild_id: int = GUILD_A, *, reward: int = 100, max_players: int = 0,
                     deadline: float = 2000.0) -> int:
    return await db.create_event(
        guild_id=guild_id, channel_id=1, game_type="quiz", created_by=9, max_players=max_players,
        reward_amount=reward, reward_currency="€ RP", registration_deadline=deadline,
        config={"duration": 20, "rounds": 2}, now=1000.0,
    )


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def finish(self, event_id: int, winners: list[int]):
        return await self.db.finish_event(event_id, scores={}, winners=winners, state={}, now=1500.0,
                                          xp_participation=10, xp_win=50)

    async def test_double_registration_refused(self):
        eid = await make_event(self.db)
        self.assertEqual(await self.db.join_event(eid, 1, 1001), "joined")
        self.assertEqual(await self.db.join_event(eid, 1, 1002), "already")
        self.assertEqual(await self.db.count_participants(eid), 1)

    async def test_max_players(self):
        eid = await make_event(self.db, max_players=1)
        self.assertEqual(await self.db.join_event(eid, 1, 1001), "joined")
        self.assertEqual(await self.db.join_event(eid, 2, 1002), "full")

    async def test_join_and_leave_closed_once_running(self):
        eid = await make_event(self.db)
        await self.db.join_event(eid, 1, 1001)
        self.assertTrue(await self.db.mark_running(eid, 1100))
        self.assertFalse(await self.db.mark_running(eid, 1100))
        self.assertEqual(await self.db.join_event(eid, 2, 1101), "closed")
        self.assertEqual(await self.db.leave_event(eid, 1), "closed")

    async def test_one_submission_per_round(self):
        eid = await make_event(self.db)
        self.assertTrue(await self.db.add_submission(eid, 1, 0, "2", 1200))
        self.assertFalse(await self.db.add_submission(eid, 1, 0, "3", 1201))
        self.assertTrue(await self.db.add_submission(eid, 1, 1, "3", 1202))
        self.assertEqual((await self.db.get_submission(eid, 1, 0))["answer"], "2")

    async def test_finish_only_once_and_reward_once(self):
        eid = await make_event(self.db, reward=500)
        for uid in (1, 2):
            await self.db.join_event(eid, uid, 1001)
        await self.db.mark_running(eid, 1100)
        self.assertEqual(await self.finish(eid, [1, 1, 99]), [1])  # doublon et non-inscrit ignorés
        self.assertIsNone(await self.finish(eid, [1]))
        rewards = await self.db.rewards_for_user(GUILD_A, 1)
        self.assertEqual(len(rewards), 1)
        self.assertEqual(rewards[0]["status"], "pending")
        self.assertEqual(await self.db.rewards_for_user(GUILD_A, 99), [])
        winner = await self.db.get_player(GUILD_A, 1)
        loser = await self.db.get_player(GUILD_A, 2)
        self.assertEqual((winner["xp"], winner["wins"], winner["games_played"]), (60, 1, 1))
        self.assertEqual((loser["xp"], loser["wins"]), (10, 0))

    async def test_cancelled_event_gives_nothing(self):
        eid = await make_event(self.db)
        await self.db.join_event(eid, 1, 1001)
        await self.db.mark_running(eid, 1100)
        self.assertTrue(await self.db.cancel_event(eid, 1200))
        self.assertIsNone(await self.finish(eid, [1]))
        self.assertEqual(await self.db.rewards_for_user(GUILD_A, 1), [])
        self.assertEqual((await self.db.get_player(GUILD_A, 1))["xp"], 0)

    async def test_reward_payment_rules(self):
        eid = await make_event(self.db, reward=500)
        await self.db.join_event(eid, 1, 1001)
        await self.db.mark_running(eid, 1100)
        await self.finish(eid, [1])
        reward_id = (await self.db.rewards_for_user(GUILD_A, 1))[0]["id"]
        self.assertEqual(await self.db.set_reward_status(GUILD_B, reward_id, "paid", 9, 1600), "not_found")
        self.assertEqual(await self.db.set_reward_status(GUILD_A, reward_id, "paid", 9, 1600), "ok")
        self.assertEqual(await self.db.set_reward_status(GUILD_A, reward_id, "paid", 9, 1601), "paid")
        self.assertEqual(await self.db.set_reward_status(GUILD_A, reward_id, "cancelled", 9, 1602), "paid")

    async def test_no_reward_row_when_amount_is_zero(self):
        eid = await make_event(self.db, reward=0)
        await self.db.join_event(eid, 1, 1001)
        await self.db.mark_running(eid, 1100)
        await self.finish(eid, [1])
        self.assertEqual(await self.db.rewards_for_user(GUILD_A, 1), [])

    async def test_guild_isolation(self):
        for guild, uid in ((GUILD_A, 1), (GUILD_B, 2)):
            eid = await make_event(self.db, guild)
            await self.db.join_event(eid, uid, 1001)
            await self.db.mark_running(eid, 1100)
            await self.finish(eid, [uid])
        self.assertEqual([r["user_id"] for r in await self.db.leaderboard_global(GUILD_A)], [1])
        self.assertEqual([r["user_id"] for r in await self.db.leaderboard_since(GUILD_B, 0)], [2])
        self.assertEqual((await self.db.get_player(GUILD_B, 1))["xp"], 0)

    async def test_monthly_leaderboard_window(self):
        eid = await make_event(self.db)
        await self.db.join_event(eid, 1, 1001)
        await self.db.mark_running(eid, 1100)
        await self.finish(eid, [1])  # XP datée de 1500
        self.assertEqual(len(await self.db.leaderboard_since(GUILD_A, 1400)), 1)
        self.assertEqual(await self.db.leaderboard_since(GUILD_A, 1600), [])

    async def test_config_defaults_and_update(self):
        cfg = await self.db.get_config(GUILD_A)
        self.assertEqual(cfg["timezone"], "Europe/Brussels")
        await self.db.update_config(GUILD_A, channel_id=5, currency="$ RP")
        cfg = await self.db.get_config(GUILD_A)
        self.assertEqual((cfg["channel_id"], cfg["currency"]), (5, "$ RP"))
        with self.assertRaises(ValueError):
            await self.db.update_config(GUILD_A, **{"guild_id; DROP TABLE events": 1})


class PersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bot.sqlite3"
            db = Database(path)
            await db.connect()
            eid = await make_event(db, deadline=1500.0)
            await db.join_event(eid, 1, 1001)
            await db.close()

            db = Database(path)  # « redémarrage »
            await db.connect()
            self.assertEqual(await db.due_event_ids(1400.0), [])
            self.assertEqual(await db.due_event_ids(1600.0), [eid])
            self.assertTrue(await db.is_participant(eid, 1))
            await db.close()
