"""Carte /profil en Components V2 : construction et limites Discord."""
import unittest

import discord

from cogs.leaderboard import profile_layout


def walk(components):
    for c in components:
        yield c
        yield from walk(c.get("components", []))
        if "accessory" in c:
            yield c["accessory"]


class ProfileLayoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_layout_within_discord_limits(self):
        totals = [{"status": s, "total": 123456, "currency": "$ Stereopoly", "n": 9}
                  for s in ("pending", "paid", "cancelled")]
        for played, wins, rewards in ((0, 0, []), (1, 1, []), (250, 87, totals)):
            view = profile_layout(name="Un_pseudo *très* long " * 10, avatar_url="https://cdn.discordapp.com/a.png",
                                  level=12, progress=37, played=played, wins=wins, xp=1237, monthly=80,
                                  totals=rewards)
            self.assertIsInstance(view, discord.ui.LayoutView)
            payload = view.to_components()
            items = list(walk(payload))
            self.assertLessEqual(len(items), 40)
            text = "".join(c.get("content", "") for c in items)
            self.assertLessEqual(len(text), 4000)
            self.assertIn("SUNSHINE • PROFIL", text)
            self.assertIn("Niveau 12", text)
            self.assertEqual(payload[0]["accent_color"], 0xFFB454)
            if played == 1:
                self.assertIn("1** partie jouée", text)
            if rewards:
                self.assertIn("Récompenses", text)


if __name__ == "__main__":
    unittest.main()
