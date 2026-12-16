"""Sauvegardes automatiques et commande /sauvegarde."""
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cogs.backup as backup_cog
from backups import backup_date, backup_name, create_backup, list_backups, prune_backups
from cogs.backup import BackupCog
from database import Database
from tests.fakes import Clock, FakeInteraction

GUILD = 1
ORGANIZER_ROLE = 42
NOW = datetime(2026, 12, 16, 14, 0, 0, tzinfo=timezone.utc)


def member(user_id: int, *, admin: bool = False, roles: tuple[int, ...] = ()) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        guild_permissions=SimpleNamespace(administrator=admin, manage_guild=False),
        roles=[SimpleNamespace(id=r) for r in roles],
    )


class BackupFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def touch(self, name: str) -> Path:
        path = self.dir / name
        path.write_bytes(b"x")
        return path

    def test_name_roundtrip(self):
        for manual in (False, True):
            name = backup_name(NOW, manual)
            self.assertEqual(backup_date(Path(name)), NOW)
        self.assertTrue(backup_name(NOW, True).endswith("-manuel.sqlite3"))

    def test_prune_keeps_30_days(self):
        recent = self.touch(backup_name(NOW - timedelta(days=29, hours=23)))
        manual = self.touch(backup_name(NOW - timedelta(days=10), manual=True))
        old = self.touch(backup_name(NOW - timedelta(days=30, minutes=1)))
        old_manual = self.touch(backup_name(NOW - timedelta(days=45), manual=True))
        unknown = self.touch("bot-copie-perso.sqlite3")

        removed = prune_backups(self.dir, NOW, 30)

        self.assertEqual(set(removed), {old, old_manual})
        self.assertTrue(recent.exists() and manual.exists() and unknown.exists())
        self.assertEqual(list_backups(self.dir), [recent, manual])


class BackupCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        patcher = mock.patch.object(backup_cog, "BACKUP_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.db = Database(":memory:")
        await self.db.connect()
        await self.db.update_config(GUILD, organizer_role_id=ORGANIZER_ROLE)
        self.bot = SimpleNamespace(db=self.db, engine=SimpleNamespace(clock=Clock()), guilds=[object()])
        self.cog = BackupCog(self.bot)

    async def asyncTearDown(self) -> None:
        await self.db.close()

    async def run_command(self, user, fichier: bool = True):
        interaction = FakeInteraction(user.id)
        interaction.user = user
        sent = []

        async def followup_send(content=None, **kwargs):
            sent.append((content, kwargs))

        interaction.followup = SimpleNamespace(send=followup_send)
        await self.cog.sauvegarde.callback(self.cog, interaction, fichier)
        return interaction, sent

    async def test_create_backup_is_readable(self):
        await self.db.update_config(GUILD, currency="crédits test")
        path = await create_backup(self.db, self.dir, 30, now=NOW)
        copy = Database(path)
        await copy.connect()
        try:
            self.assertEqual((await copy.get_config(GUILD))["currency"], "crédits test")
        finally:
            await copy.close()

    async def test_player_is_refused(self):
        interaction, sent = await self.run_command(member(5))
        self.assertIn("Réservé aux organisateurs", interaction.last)
        self.assertEqual(list_backups(self.dir), [])

    async def test_organizer_gets_file(self):
        _, sent = await self.run_command(member(6, roles=(ORGANIZER_ROLE,)))
        self.assertEqual(len(list_backups(self.dir)), 1)
        content, kwargs = sent[-1]
        self.assertIn("✅ Sauvegarde", content)
        self.assertIn("file", kwargs)
        kwargs["file"].close()  # discord.py le ferme après l'envoi ; ici l'envoi est simulé
        self.assertTrue(kwargs["ephemeral"])

    async def test_no_file_when_bot_on_several_servers(self):
        self.bot.guilds = [object(), object()]
        _, sent = await self.run_command(member(7, admin=True))
        content, kwargs = sent[-1]
        self.assertIn("plusieurs serveurs", content)
        self.assertNotIn("file", kwargs)
        self.assertEqual(len(list_backups(self.dir)), 1)


if __name__ == "__main__":
    unittest.main()
