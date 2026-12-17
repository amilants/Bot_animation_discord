"""Conversion des embeds en cartes Components V2."""
import unittest

import discord

import ui
from tests import fakes
from ui import AnimButton, remove_button_rows, to_layout, v2_kwargs


def ids(layout):
    def walk(components):
        for c in components:
            yield c
            yield from walk(c.get("components", []))
    return [c.get("custom_id") for c in walk(layout.to_components()) if c.get("custom_id")]


class LayoutTests(unittest.TestCase):
    def embed(self):
        embed = discord.Embed(title="Titre", description="Texte", color=ui.SUNSET)
        ui.brand(embed, "Quiz")
        embed.add_field(name="Temps restant", value="<t:1:R>")
        embed.add_field(name="Bonnes réponses", value="3")
        embed.add_field(name="\u200b", value="\u200b")
        embed.add_field(name="Classement", value="🥇 a\n🥈 b", inline=False)
        embed.set_thumbnail(url="https://cdn.discordapp.com/a.png")
        embed.set_footer(text="Pied")
        return embed

    def test_conversion_keeps_text_colour_and_buttons(self):
        view = discord.ui.View(timeout=None)
        for i in range(7):
            view.add_item(AnimButton(5, "answer", f"{i}", label=str(i)))
        layout = to_layout(self.embed(), view)
        fakes.check_layout(self, layout)
        data = layout.to_components()
        self.assertEqual(data[0]["accent_color"], ui.SUNSET)
        text = str(data)
        for part in ("SUNSHINE • QUIZ", "## Titre", "Texte", "**Temps restant** · <t:1:R>", "**Classement**", "-# Pied"):
            self.assertIn(part, text)
        self.assertNotIn("\u200b", text)
        self.assertEqual(ids(layout), [f"anim:5:answer:{i}" for i in range(7)])  # custom_id inchangés

        stripped = remove_button_rows(layout)
        self.assertEqual(ids(stripped), [])
        self.assertIn("## Titre", str(stripped.to_components()))

    def test_long_content_is_shortened(self):
        embed = discord.Embed(title="T", description="x" * 4096)
        for i in range(6):
            embed.add_field(name=f"Champ {i}", value="y" * 1024, inline=False)
        fakes.check_layout(self, to_layout(embed))

    def test_kwargs(self):
        out = v2_kwargs({"embed": self.embed(), "ephemeral": True})
        self.assertNotIn("embed", out)
        self.assertTrue(out["ephemeral"])
        self.assertIsInstance(out["view"], discord.ui.LayoutView)
        self.assertIsNone(v2_kwargs({"embed": self.embed()}, edit=True)["embed"])
        self.assertEqual(v2_kwargs({"content": "ok"}), {"content": "ok"})


if __name__ == "__main__":
    unittest.main()
