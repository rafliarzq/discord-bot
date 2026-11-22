
import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "bot_status.db"


class BotStatus(commands.Cog):

    botstatus = app_commands.Group(
        name="botstatus",
        description="Pengaturan notifikasi status bot"
    )

    def __init__(self, bot):
        self.bot = bot
        self.was_disconnected = False

        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DB_PATH)

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS status_channels (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER
            )
        """)
        self.db.commit()

    async def send_status(self, message):
        rows = self.db.execute("""
            SELECT guild_id, channel_id
            FROM status_channels
        """).fetchall()

        for guild_id, channel_id in rows:
            channel = self.bot.get_channel(channel_id)

            if channel is None:
                continue

            try:
                await channel.send(message)
            except (discord.Forbidden, discord.HTTPException) as error:
                print(f"[BOT STATUS] Gagal mengirim: {error}")

    @commands.Cog.listener()
    async def on_ready(self):
        await self.send_status("🟢 Bot now is online!")
        self.was_disconnected = False
        print("[BOT STATUS] Online notification sent.")

    @commands.Cog.listener()
    async def on_disconnect(self):
        if self.was_disconnected:
            return

        self.was_disconnected = True
        await self.send_status("🔴 Bot now is offline!")

    @botstatus.command(
        name="set",
        description="Atur channel pemberitahuan status bot"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def set_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel
    ):
        self.db.execute("""
            INSERT OR REPLACE INTO status_channels
            (guild_id, channel_id)
            VALUES (?, ?)
        """, (interaction.guild_id, channel.id))

        self.db.commit()

        await interaction.response.send_message(
            f"✅ Notifikasi status bot akan dikirim ke {channel.mention}.",
            ephemeral=True
        )

    @botstatus.command(
        name="disable",
        description="Matikan pemberitahuan status bot"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def disable(
        self,
        interaction: discord.Interaction
    ):
        self.db.execute("""
            DELETE FROM status_channels
            WHERE guild_id = ?
        """, (interaction.guild_id,))

        self.db.commit()

        await interaction.response.send_message(
            "🔕 Notifikasi status bot berhasil dimatikan.",
            ephemeral=True
        )

    async def cog_unload(self):
        self.db.close()


async def setup(bot):
    await bot.add_cog(BotStatus(bot))
