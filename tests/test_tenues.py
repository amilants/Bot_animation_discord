"""Concours de tenues : heure du vote, envoi des photos, galerie, vote public et résultats."""
import unittest
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import discord

from cogs.games import GAME_CHOICES
from cogs.moderation import ModerationCog
from cogs.tenues import TenuesCog
from config import DATA_DIR
from database import Database
from games import build_registry
from games.engine import Engine
from games.tenues import PhotoModal, duration_label, message_image, next_occurrence, parse_hour, tally
from tests import fakes
from tests.fakes import Clock, FakeBot, FakeChannel, FakeInteraction

GUILD = 1


class Photo:
    """Fausse pièce jointe."""

    def __init__(self, content_type="image/png", size=1000, url="https://cdn.test/a.png"):
        self.content_type, self.size, self.url = content_type, size, url

    async def read(self) -> bytes:
        return b"image"


class PhotoChannel(FakeChannel):
    mention = "<#7>"

    def permissions_for(self, member):
        return discord.Permissions.all()

    async def fetch_message(self, message_id: int):
        message = self.get_partial_message(message_id)
        return SimpleNamespace(attachments=[Photo(url=f"https://cdn.test/{message.id}.png")])


class PureTests(unittest.TestCase):
    def test_parse_hour(self):
        for text, expected in {"22h30": (22, 30), "22:30": (22, 30), " 9H05 ": (9, 5), "22h": (22, 0), "22": (22, 0),
                               "minuit": (0, 0), "Midi": (12, 0), "24h00": None, "22h60": None, "ce soir": None, "": None, "22h3": None}.items():
            self.assertEqual(parse_hour(text), expected, text)

    def test_next_occurrence(self):
        zone = ZoneInfo("Europe/Brussels")

        def ts(*args):
            return datetime(*args, tzinfo=zone).timestamp()

        self.assertEqual(next_occurrence(22, 30, "Europe/Brussels", ts(2026, 12, 21, 20, 0)), ts(2026, 12, 21, 22, 30))
        self.assertEqual(next_occurrence(22, 30, "Europe/Brussels", ts(2026, 12, 21, 22, 30)), ts(2026, 12, 22, 22, 30))
        # Nuit du passage à l'heure d'été : toujours 22h30 à l'heure locale.
        self.assertEqual(next_occurrence(22, 30, "Europe/Brussels", ts(2026, 3, 28, 23, 0)), ts(2026, 3, 29, 22, 30))

    def test_duration_label(self):
        self.assertEqual([duration_label(s) for s in (900, 5400, 14400, 43200)], ["15 min", "1 h 30", "4 h", "12 h"])

    def test_tally(self):
        self.assertEqual(tally([1, 2, 3], {"1": 2, "3": 2, "2": 9}), {2: [1, 3], 1: [], 3: []})

    def test_image_in_v2_message(self):
        media = SimpleNamespace(url="u")
        gallery = SimpleNamespace(items=[SimpleNamespace(media=media)])
        message = SimpleNamespace(attachments=[], components=[SimpleNamespace(children=[SimpleNamespace(), gallery])])
        self.assertIs(message_image(message), media)
        self.assertIsNone(message_image(SimpleNamespace(attachments=[], components=[])))

    def test_own_command(self):
        self.assertNotIn("tenues", [c.value for c in GAME_CHOICES])


class TenuesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = Database(":memory:")
        await self.db.connect()
        self.channel = PhotoChannel(7)
        self.clock = Clock()
        self.bot = FakeBot(self.channel)
        self.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.bot.engine, self.bot.db = self.engine, self.db
        self.game = self.engine.games["tenues"]

    async def asyncTearDown(self) -> None:
        await self.db.close()
        for layout in fakes.LAYOUTS:
            fakes.check_layout(self, layout)
        fakes.LAYOUTS.clear()

    def inter(self, uid: int, admin: bool = False) -> FakeInteraction:
        interaction = FakeInteraction(uid, GUILD, client=self.bot)
        interaction.user = SimpleNamespace(
            id=uid, display_name=f"Joueur {uid}", roles=[],
            guild_permissions=SimpleNamespace(administrator=admin, manage_guild=admin))
        interaction.guild = SimpleNamespace(id=GUILD, me=None, get_channel=self.bot.get_channel)
        interaction.edits = []

        async def edit_original_response(**kwargs):
            interaction.edits.append(kwargs)
        interaction.edit_original_response = edit_original_response
        return interaction

    async def launch(self) -> int:
        event = await self.engine.create_event(
            guild_id=GUILD, channel=self.channel, created_by=9, game_key="tenues", max_players=0, reward_amount=0,
            duration=600, registration_deadline=self.clock() + 3600,
            extra_config={"theme": "Noël", "vote_at": self.clock() + 3600})
        return event["id"]

    async def send_photo(self, eid: int, uid: int, photo: Photo | None = None) -> FakeInteraction:
        interaction = self.inter(uid)
        await interaction.response.defer()
        await self.game.submit(self.engine, interaction, eid, photo or Photo())
        return interaction

    async def click(self, eid: int, uid: int, action: str, arg: str = "", admin: bool = False) -> FakeInteraction:
        interaction = self.inter(uid, admin)
        await self.engine.handle_component(interaction, eid, action, arg)
        return interaction

    async def vote(self, eid: int, uid: int, target: int) -> FakeInteraction:
        interaction = self.inter(uid)
        await self.engine.run_game_action(interaction, eid, lambda c: self.game.record_vote(c, interaction, target))
        return interaction

    async def open_vote(self) -> None:
        self.clock.advance(3601)
        await self.engine.tick()

    def card(self, message) -> discord.Embed:
        return (message.edits or [message.kwargs])[-1]["embed"]

    async def test_full_contest(self):
        eid = await self.launch()
        modal = (await self.click(eid, 1, "tenue_envoyer")).response.modal
        self.assertIsInstance(modal, PhotoModal)
        modal.to_dict()  # formulaire valide
        for uid in (1, 2, 3):
            self.assertIn("publiée", (await self.send_photo(eid, uid)).last)
        self.assertIn("<@1>", self.channel.sent[1].kwargs["embed"].description)
        self.assertEqual(self.channel.sent[1].kwargs["file"].filename, "tenue.png")
        self.assertIn("**3**", self.card(self.channel.sent[0]).fields[0].value)

        await self.open_vote()
        vote_card = self.channel.sent[-1]
        self.assertIn("préférée", vote_card.kwargs["embed"].title)
        self.assertIn("fermés", (await self.send_photo(eid, 4)).last)  # trop tard
        menu = (await self.click(eid, 4, "tenue_voter")).response.payloads[-1]["view"].children[0]
        self.assertEqual(len(menu.options), 3)  # non participant : peut voter pour toutes les tenues

        menu = (await self.click(eid, 1, "tenue_voter")).response.payloads[-1]["view"].children[0]
        self.assertEqual([o.label for o in menu.options], ["Joueur 2", "Joueur 3"])  # pas soi-même
        self.assertIn("propre tenue", (await self.vote(eid, 1, 1)).last)
        await self.vote(eid, 1, 3)
        await self.vote(eid, 1, 2)  # changement d'avis
        await self.vote(eid, 3, 2)
        self.assertIn("enregistré", (await self.vote(eid, 4, 2)).last)
        description = self.card(vote_card).description
        self.assertIn("<@2> · **3 votes**", description)
        self.assertIn("Voix de <@1>, <@3>, <@4>", description)  # vote non anonyme

        self.clock.advance(601)
        await self.engine.tick()
        event = await self.db.get_event(eid)
        self.assertEqual(event["status"], "finished")
        self.assertIn("gagnante", self.channel.sent[-3].kwargs["embed"].title)
        self.assertIn("<@2> remporte", self.channel.sent[-2].kwargs["embed"].description)
        self.assertIsNone(vote_card.edits[-1]["view"])  # plus de boutons
        self.assertNotIn("XP", str(self.channel.sent[-2].kwargs["embed"].to_dict()))
        self.assertEqual(await self.db.leaderboard_global(GUILD), [])  # jeu sans XP
        self.assertEqual(await self.db.fetchall("SELECT * FROM xp_log"), [])

    async def test_replace_withdraw_and_refusals(self):
        eid = await self.launch()
        await self.send_photo(eid, 1)
        first = self.channel.sent[-1]
        self.assertIn("remplace", (await self.send_photo(eid, 1)).last)
        self.assertIn(first, self.channel.deleted)
        self.assertEqual(len(await self.game.entries(self.db, eid)), 1)
        self.assertIn("image acceptée", (await self.send_photo(eid, 2, Photo("application/pdf"))).last)
        self.assertIn("trop lourde", (await self.send_photo(eid, 2, Photo(size=11 * 1024 * 1024))).last)
        self.assertIn("Envoyer ma tenue", (await self.click(eid, 2, "join")).last)
        self.assertEqual(await self.db.count_participants(eid), 1)
        await self.click(eid, 1, "leave")
        self.assertEqual(len(self.channel.sent), 1)  # il ne reste que l'annonce
        self.assertEqual(await self.game.entries(self.db, eid), [])

        await self.send_photo(eid, 1)
        await self.open_vote()  # une seule tenue : annulé
        self.assertEqual((await self.db.get_event(eid))["status"], "cancelled")

    async def test_optional_message(self):
        eid = await self.launch()
        await self.send_photo(eid, 1)
        self.assertEqual(self.channel.sent[-1].kwargs["embed"].description, "La tenue de <@1>")
        interaction = self.inter(2)
        await self.game.submit(self.engine, interaction, eid, Photo(), " Fait\n# main ! " + "x" * 400)
        self.assertIn("\n> Fait # main !", self.channel.sent[-1].kwargs["embed"].description)
        page = (await self.click(eid, 3, "tenue_photos")).response.payloads[-1]["view"]
        self.assertIn("> Fait # main !", str([c.content for c in page.walk_children() if hasattr(c, "content")]))
        modal = (await self.click(eid, 2, "tenue_envoyer")).response.modal
        modal.to_dict()
        self.assertTrue(modal.message.default.startswith("Fait # main !"))  # repris en cas de remplacement
        self.assertFalse(modal.message.required)

    async def test_restart_keeps_contest(self):
        eid = await self.launch()
        for uid in (1, 2, 3):
            await self.send_photo(eid, uid)
        # Redémarrage pendant les envois, puis pendant le vote : nouveau moteur, même base.
        self.engine = self.bot.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.game = self.engine.games["tenues"]
        await self.open_vote()
        await self.vote(eid, 1, 2)
        self.engine = self.bot.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.game = self.engine.games["tenues"]
        await self.vote(eid, 3, 2)
        self.clock.advance(5000)  # fin du vote passée pendant l'arrêt
        await self.engine.tick()
        self.assertEqual((await self.db.get_event(eid))["status"], "finished")
        self.assertIn("2 votes", self.channel.sent[-2].kwargs["embed"].description)

    async def test_gallery_pages(self):
        eid = await self.launch()
        self.assertIn("Aucune", (await self.click(eid, 50, "tenue_photos")).last)
        for uid in range(1, 8):
            await self.send_photo(eid, uid)
        page = (await self.click(eid, 50, "tenue_photos")).response.payloads[-1]["view"]
        fakes.check_layout(self, page)
        content = str(page.to_components())
        self.assertEqual(content.count("La tenue de"), 5)
        self.assertEqual(content.count("https://cdn.test/"), 5)
        interaction = await self.click(eid, 50, "tenue_photos", "1")
        self.assertEqual(str(interaction.edits[0]["view"].to_components()).count("La tenue de"), 2)
        self.assertEqual(interaction.response.payloads, [])  # la galerie est remplacée, pas dupliquée

        protected = await ModerationCog(self.bot)._protected_ids(GUILD, 7)
        self.assertEqual(len(protected), 8)  # annonce + 7 photos

    async def test_remove_during_vote_and_tie(self):
        eid = await self.launch()
        for uid in (1, 2, 3):
            await self.send_photo(eid, uid)
        await self.open_vote()
        await self.vote(eid, 1, 3)
        await self.vote(eid, 3, 2)
        self.assertTrue(await self.game.remove_photo(self.engine, eid, 3))
        self.assertFalse(await self.game.remove_photo(self.engine, eid, 3))
        self.assertEqual((await self.db.get_event(eid))["state"]["votes"], {})
        self.assertIn("plus en lice", (await self.vote(eid, 1, 3)).last)
        await self.vote(eid, 1, 2)
        await self.vote(eid, 2, 1)
        self.clock.advance(601)
        await self.engine.tick()
        result = self.channel.sent[-2].kwargs["embed"]
        self.assertEqual(result.title, "Victoire partagée !")
        self.assertNotIn("<@3>", result.description)  # tenue retirée

    async def test_many_players_fit(self):
        eid = await self.launch()
        big = 100_000_000_000_000_000
        for uid in range(big, big + 100):
            await self.send_photo(eid, uid)
        self.assertIn("complet", (await self.send_photo(eid, big + 100)).last)
        await self.open_vote()
        view = (await self.click(eid, big, "tenue_voter")).response.payloads[-1]["view"]
        self.assertEqual(sum(len(s.options) for s in view.children), 99)
        for uid in range(big + 1, big + 30):
            await self.vote(eid, uid, big)
        self.clock.advance(601)
        await self.engine.tick()
        self.assertEqual((await self.db.get_event(eid))["status"], "finished")

    async def finish(self, votes: dict[int, int]) -> int:
        eid = await self.launch()
        for uid in (1, 2, 3):
            await self.send_photo(eid, uid)
        await self.open_vote()
        for voter, target in votes.items():
            await self.vote(eid, voter, target)
        self.clock.advance(601)
        await self.engine.tick()
        return eid

    async def pick(self, eid: int, uid: int, theme: str, message_id: int | None = None) -> FakeInteraction:
        interaction = self.inter(uid)
        await self.game.choose_theme(self.engine, interaction, eid, theme, message_id)
        return interaction

    async def test_winner_chooses_next_theme(self):
        eid = await self.finish({1: 2, 3: 2})
        card = self.channel.sent[-1]
        self.assertIn("<@2>", card.kwargs["embed"].description)
        self.assertIn("Seul le gagnant", (await self.click(eid, 1, "tenue_theme")).last)
        (await self.click(eid, 2, "tenue_theme")).response.modal.to_dict()

        early = self.inter(9, admin=True)
        await TenuesCog.lancer.callback(TenuesCog(self.bot), early, "22h30")
        self.assertIn("Aucun thème", early.last)
        self.assertIn("Seul le gagnant", (await self.pick(eid, 1, "Pirates")).last)
        self.assertIn("lancé", (await self.pick(eid, 2, " Années   80 ", card.id)).last)
        self.assertIn("Années 80", self.card(card).description)
        self.assertIsNone(card.edits[-1]["view"])  # plus de bouton : le concours suivant est ouvert
        event = await self.game.latest(self.db, GUILD, ("registration",))
        self.assertEqual(event["config"]["theme"], "Années 80")
        self.assertEqual(event["config"]["duration"], 600)  # mêmes réglages que le précédent
        self.assertEqual(event["channel_id"], 7)
        self.assertGreater(event["next_deadline"], self.clock())
        self.assertIn("déjà lancé", (await self.pick(eid, 2, "Autre")).last)
        self.assertIn("publiée", (await self.send_photo(event["id"], 1)).last)  # on peut envoyer sa tenue

        # Un concours annulé ne consomme pas le thème : l'animateur peut relancer sans le préciser.
        await self.engine.cancel(event["id"], actor_id=9, reason="test")
        cog, lancer = TenuesCog(self.bot), TenuesCog.lancer.callback
        await lancer(cog, self.inter(9, admin=True), "22h30")
        event = await self.game.latest(self.db, GUILD, ("registration",))
        self.assertEqual(event["config"]["theme"], "Années 80")

    async def test_tied_winners_first_choice(self):
        eid = await self.finish({1: 2, 2: 1})
        await self.pick(eid, 1, "Plage")
        self.assertIn("déjà lancé", (await self.pick(eid, 2, "Ski")).last)
        event = await self.game.latest(self.db, GUILD, ("registration",))
        self.assertEqual(event["config"]["theme"], "Plage")

    async def test_restart_relaunches_with_chosen_theme(self):
        eid = await self.finish({1: 2, 3: 2})
        # Thème noté sans concours ouvert (choisi avant la mise à jour, ou relance impossible).
        await self.db.replace_submission(eid, 2, 1, "Pirates", self.clock())
        self.engine = self.bot.engine = Engine(self.bot, self.db, build_registry(DATA_DIR), clock=self.clock)
        self.game = self.engine.games["tenues"]
        launched = await self.game.resume_pending(self.engine, GUILD)
        self.assertEqual(launched["config"]["theme"], "Pirates")
        self.assertIsNone(await self.game.resume_pending(self.engine, GUILD))  # pas de doublon
        await self.engine.cancel(launched["id"], actor_id=9, reason="test")
        self.assertIsNone(await self.game.resume_pending(self.engine, GUILD))  # annulé par un animateur : rien

    async def test_commands(self):
        cog = TenuesCog(self.bot)
        lancer = TenuesCog.lancer.callback
        refused = self.inter(1)
        await lancer(cog, refused, "22h30", "Noël", self.channel)
        self.assertIn("Réservé", refused.last)
        no_channel = self.inter(9, admin=True)
        await lancer(cog, no_channel, "22h30", "Noël")
        self.assertIn("salon", no_channel.last)
        ok = self.inter(9, admin=True)
        await lancer(cog, ok, theme="Noël", salon=self.channel)  # 22h30 et 12 h par défaut
        self.assertIn("publié", ok.last)
        event = await self.game.latest(self.db, GUILD, ("registration",))
        local = datetime.fromtimestamp(event["next_deadline"], ZoneInfo("Europe/Brussels"))
        self.assertEqual((local.hour, local.minute, event["config"]["duration"]), (22, 30, 12 * 3600))
        again = self.inter(9, admin=True)
        await lancer(cog, again, "22h30", "Été")  # salon retenu, mais concours déjà en cours
        self.assertIn("déjà en cours", again.last)
        await self.engine.cancel(event["id"], actor_id=9, reason="test")
        midnight = self.inter(9, admin=True)
        await lancer(cog, midnight, "minuit", "Noël", None, 4)
        self.assertIn("4 h", midnight.last)
        event = await self.game.latest(self.db, GUILD, ("registration",))
        self.assertEqual(datetime.fromtimestamp(event["next_deadline"], ZoneInfo("Europe/Brussels")).hour, 0)

        await self.send_photo(event["id"], 1)
        photos = self.inter(5)
        await TenuesCog.photos.callback(cog, photos)
        self.assertIn("La tenue de <@1>", str(photos.response.payloads[-1]["view"].to_components()))
        removed = self.inter(9, admin=True)
        await TenuesCog.retirer.callback(cog, removed, SimpleNamespace(id=1))
        self.assertIn("retirée", removed.last)


if __name__ == "__main__":
    unittest.main()
