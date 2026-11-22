
import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "welcome_goodbye.db"


class WelcomeGoodbye(commands.Cog):

    welcome = app_commands.Group(
        name="welcome",
        description="Pengaturan welcome server"
    )

    goodbye = app_commands.Group(
        name="goodbye",
        description="Pengaturan goodbye server"
    )

    def __init__(self, bot):
        self.bot = bot

        DB_PATH.parent.mkdir(parents=True, exist_ok=True)

        self.db = sqlite3.connect(DB_PATH)

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS welcome_goodbye (
                guild_id INTEGER PRIMARY KEY,
                welcome_channel INTEGER,
                goodbye_channel INTEGER
            )
        """)

        self.db.commit()

    def get_config(self, guild_id):
        return self.db.execute("""
            SELECT welcome_channel, goodbye_channel
            FROM welcome_goodbye
            WHERE guild_id = ?
        """, (guild_id,)).fetchone()

    def set_channel(self, guild_id, column, channel_id):
        if column not in ("welcome_channel", "goodbye_channel"):
            raise ValueError("Invalid configuration column")

        self.db.execute("""
            INSERT INTO welcome_goodbye (guild_id, welcome_channel, goodbye_channel)
            VALUES (?, NULL, NULL)
            ON CONFLICT(guild_id) DO NOTHING
        """, (guild_id,))

        self.db.execute(
            f"UPDATE welcome_goodbye SET {column} = ? WHERE guild_id = ?",
            (channel_id, guild_id)
        )

        self.db.commit()

    # =========================
    # WELCOME SETUP
    # =========================

    @welcome.command(
        name="set",
        description="Atur channel welcome"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def welcome_set(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel
    ):
        self.set_channel(
            interaction.guild_id,
            "welcome_channel",
            channel.id
        )

        await interaction.response.send_message(
            f"✅ Welcome channel berhasil diatur ke {channel.mention}!",
            ephemeral=True
        )

    @welcome.command(
        name="disable",
        description="Matikan sistem welcome"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def welcome_disable(self, interaction: discord.Interaction):

        self.set_channel(
            interaction.guild_id,
            "welcome_channel",
            None
        )

        await interaction.response.send_message(
            "🔕 Welcome system berhasil dimatikan.",
            ephemeral=True
        )

    # =========================
    # GOODBYE SETUP
    # =========================

    @goodbye.command(
        name="set",
        description="Atur channel goodbye"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def goodbye_set(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel
    ):
        self.set_channel(
            interaction.guild_id,
            "goodbye_channel",
            channel.id
        )

        await interaction.response.send_message(
            f"✅ Goodbye channel berhasil diatur ke {channel.mention}!",
            ephemeral=True
        )

    @goodbye.command(
        name="disable",
        description="Matikan sistem goodbye"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def goodbye_disable(self, interaction: discord.Interaction):

        self.set_channel(
            interaction.guild_id,
            "goodbye_channel",
            None
        )

        await interaction.response.send_message(
            "🔕 Goodbye system berhasil dimatikan.",
            ephemeral=True
        )

    # =========================
    # MEMBER JOIN
    # =========================

    @commands.Cog.listener()
    async def on_member_join(self, member):

        config = self.get_config(member.guild.id)

        if not config or not config[0]:
            return

        channel = member.guild.get_channel(config[0])

        if not channel:
            return

        embed = discord.Embed(
            title="🎉 Welcome to the Server!",
            description=(
                f"Hey {member.mention}!\n\n"
                f"Selamat datang di **{member.guild.name}**!\n"
                "Semoga betah dan bersenang-senang bersama kami!"
            ),
            color=discord.Color.green()
        )

        embed.set_thumbnail(url=member.display_avatar.url)

        embed.add_field(
            name="👤 Member",
            value=member.name,
            inline=True
        )

        embed.add_field(
            name="📊 Total Members",
            value=str(member.guild.member_count),
            inline=True
        )

        embed.set_footer(
            text=f"Member ID: {member.id}"
        )

        await channel.send(
            content=f"👋 Welcome {member.mention}!",
            embed=embed
        )

    # =========================
    # MEMBER LEAVE
    # =========================

    @commands.Cog.listener()
    async def on_member_remove(self, member):

        config = self.get_config(member.guild.id)

        if not config or not config[1]:
            return

        channel = member.guild.get_channel(config[1])

        if not channel:
            return

        embed = discord.Embed(
            title="👋 Goodbye!",
            description=(
                f"**{member.name}** telah meninggalkan server.\n\n"
                f"Terima kasih telah menjadi bagian dari "
                f"**{member.guild.name}**!"
            ),
            color=discord.Color.orange()
        )

        embed.set_thumbnail(url=member.display_avatar.url)

        embed.add_field(
            name="📊 Members Remaining",
            value=str(member.guild.member_count),
            inline=True
        )

        embed.set_footer(
            text="We hope to see you again!"
        )

        await channel.send(embed=embed)

    async def cog_unload(self):
        self.db.close()


async def setup(bot):
    await bot.add_cog(WelcomeGoodbye(bot))
