"""Message automatique invitant à jouer."""
import unittest

from cogs.invites import InvitesCog, invite_due
from config import DATA_DIR
from database import Database
from games import build_registry
from games.engine import Engine
from tests.fakes import Clock, FakeBot, FakeChannel, FakeInteraction

GUILD = 1
HOUR = 3600


class InviteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.channel = FakeChannel()
        self.clock = Clock()
        self.bot = FakeBot(self.channel)
        self.bot.db = self.db
        self.bot.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.cog = InvitesCog(self.bot)  # boucle non démarrée : on appelle _maybe_invite à la main
        await self.db.update_config(GUILD, channel_id=self.channel.id)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def run_once(self) -> None:
        for config in await self.db.configured_guilds():
            await self.cog._maybe_invite(config)

    def invites(self) -> list:
        return [m for m in self.channel.sent if "Message automatique" in (m.kwargs["embed"].footer.text or "")]

    def test_invite_due(self):
        self.assertTrue(invite_due(None, 1000))
        self.assertFalse(invite_due(1000, 1000 + 4 * HOUR - 1, 4))
        self.assertTrue(invite_due(1000, 1000 + 4 * HOUR, 4))

    async def test_every_four_hours_and_replaces_previous(self):
        await self.run_once()
        self.assertEqual(len(self.invites()), 1)
        first = self.invites()[0]

        self.clock.advance(3 * HOUR)
        await self.run_once()
        self.assertEqual(self.invites(), [first])  # pas encore 4 h

        self.clock.advance(1 * HOUR)
        await self.run_once()
        self.assertEqual(len(self.invites()), 1)
        self.assertIsNot(self.invites()[0], first)
        self.assertIn(first, self.channel.deleted)  # l'ancienne invitation est supprimée

    async def test_always_invites_to_launch_and_waits_during_game(self):
        event = await self.bot.engine.create_event(
            guild_id=GUILD, channel=self.channel, created_by=9, game_key="quiz",
            max_players=0, reward_amount=0, duration=None,
        )
        await self.bot.engine.join(FakeInteraction(1, GUILD), event["id"])

        await self.run_once()  # même avec une partie ouverte : invitation à lancer une partie
        invite = self.invites()[-1].kwargs["embed"]
        self.assertIn("Lance une partie", invite.description)
        self.assertIn("/animation lancer", invite.description)

        await self.bot.engine.start_now(event["id"])
        self.clock.advance(5 * HOUR)
        count = len(self.invites())
        await self.run_once()  # partie en cours : rien n'est envoyé
        self.assertEqual(len(self.invites()), count)

    async def test_sent_again_at_each_restart(self):
        await self.run_once()
        first = self.invites()[0]
        self.clock.advance(60)  # redémarrage une minute plus tard
        self.cog = InvitesCog(self.bot)
        await self.run_once()
        self.assertEqual(len(self.invites()), 1)
        self.assertIsNot(self.invites()[0], first)  # renvoyée tout de suite, l'ancienne remplacée
        self.clock.advance(60)
        await self.run_once()
        self.assertEqual(len(self.channel.deleted), 1)  # pas de nouvel envoi avant 4 h
