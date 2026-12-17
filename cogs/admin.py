"""Commandes /config : salon, rôle organisateur, monnaie et fuseau horaire."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from permissions import is_admin
from ui import SUNSHINE, brand, send_ephemeral
from utils import is_valid_timezone

DENIED = "⛔ Réservé aux membres ayant la permission « Gérer le serveur »."


class AdminCog(commands.Cog):
    config = app_commands.Group(
        name="config",
        description="Configurer le bot sur ce serveur (administrateurs)",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _admin_or_deny(self, interaction: discord.Interaction) -> bool:
        # Vérification côté bot, même si Discord masque déjà la commande.
        if is_admin(interaction.user):
            return True
        await send_ephemeral(interaction, DENIED)
        return False

    async def _save(self, interaction: discord.Interaction, message: str, **fields) -> None:
        db = self.bot.db  # type: ignore[attr-defined]
        await db.update_config(interaction.guild_id, **fields)
        await db.audit(interaction.guild_id, interaction.user.id, "config.update",
                       ", ".join(f"{k}={v}" for k, v in fields.items()), self.bot.engine.clock())  # type: ignore[attr-defined]
        await send_ephemeral(interaction, message)

    @config.command(name="voir", description="Afficher la configuration actuelle")
    async def voir(self, interaction: discord.Interaction) -> None:
        if not await self._admin_or_deny(interaction):
            return
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[attr-defined]
        embed = discord.Embed(title="Configuration du serveur", color=SUNSHINE)
        brand(embed, "Configuration")
        embed.add_field(name="Salon des animations",
                        value=f"<#{cfg['channel_id']}>" if cfg["channel_id"] else "Salon où la commande est lancée")
        embed.add_field(name="Rôle organisateur",
                        value=f"<@&{cfg['organizer_role_id']}>" if cfg["organizer_role_id"] else "Aucun (admins seulement)")
        embed.add_field(name="Monnaie des récompenses", value=cfg["currency"])
        embed.add_field(name="Fuseau horaire", value=cfg["timezone"])
        await send_ephemeral(interaction, embed=embed)

    @config.command(name="salon", description="Choisir le salon où publier les animations")
    @app_commands.describe(salon="Salon textuel des animations")
    async def salon(self, interaction: discord.Interaction, salon: discord.TextChannel) -> None:
        if not await self._admin_or_deny(interaction):
            return
        perms = salon.permissions_for(salon.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            await send_ephemeral(interaction, f"Je ne peux pas écrire dans {salon.mention} : vérifie mes permissions "
                                              "(voir le salon, envoyer des messages, intégrer des liens).")
            return
        await self._save(interaction, f"✅ Les animations seront publiées dans {salon.mention}.", channel_id=salon.id)

    @config.command(name="role", description="Choisir le rôle des organisateurs d'animations")
    @app_commands.describe(role="Rôle autorisé à lancer, arrêter et valider les animations")
    async def role(self, interaction: discord.Interaction, role: discord.Role) -> None:
        if not await self._admin_or_deny(interaction):
            return
        await self._save(interaction, f"✅ Rôle organisateur : {role.mention}.", organizer_role_id=role.id)

    @config.command(name="monnaie", description="Nom de la monnaie affichée pour les récompenses")
    @app_commands.describe(nom="Par exemple : $ Stereopoly, € RP, crédits RP")
    async def monnaie(self, interaction: discord.Interaction, nom: app_commands.Range[str, 1, 32]) -> None:
        if not await self._admin_or_deny(interaction):
            return
        await self._save(interaction, f"✅ Monnaie des récompenses : **{nom}** (s'applique aux nouvelles animations).",
                         currency=nom.strip())

    @config.command(name="fuseau", description="Fuseau horaire du serveur (défaut Europe/Brussels)")
    @app_commands.describe(fuseau="Nom IANA, par exemple Europe/Brussels ou Europe/Paris")
    async def fuseau(self, interaction: discord.Interaction, fuseau: str) -> None:
        if not await self._admin_or_deny(interaction):
            return
        if not is_valid_timezone(fuseau):
            await send_ephemeral(interaction, "Fuseau inconnu. Exemple valide : `Europe/Brussels`.")
            return
        await self._save(interaction, f"✅ Fuseau horaire : **{fuseau}**.", timezone=fuseau)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AdminCog(bot))
