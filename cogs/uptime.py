import discord
from discord.ext import commands, tasks
from discord import app_commands

import json
import time
import logging
from pathlib import Path

log = logging.getLogger("Uptime")

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CONFIG_FILE = DATA_DIR / "uptime_panel.json"


def format_uptime(seconds):
    seconds = int(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)

    return f"{days}d {hours}h {minutes}m {seconds}s"


class Uptime(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.started_at = time.monotonic()

        self.channel_id = None
        self.message_id = None
        self.panel_message = None

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.load_config()

    def load_config(self):
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text())
                self.channel_id = data.get("channel_id")
                self.message_id = data.get("message_id")
            except Exception:
                log.exception("Gagal membaca config uptime")

    def save_config(self):
        CONFIG_FILE.write_text(json.dumps({
            "channel_id": self.channel_id,
            "message_id": self.message_id
        }, indent=4))

    def create_embed(self):
        uptime = time.monotonic() - self.started_at

        embed = discord.Embed(
            title="🤖 PELAYAN SFC",
            description=(
                "🟢 **ONLINE**\n\n"
                f"⏱️ **Uptime:** `{format_uptime(uptime)}`"
            ),
            color=discord.Color.green()
        )

        embed.set_footer(
            text="Sticky Uptime Panel • Auto Update 1 Second"
        )

        return embed

    async def cog_load(self):
        self.update_panel.start()

    async def cog_unload(self):
        self.update_panel.cancel()

    @tasks.loop(seconds=1)
    async def update_panel(self):
        if not self.channel_id or not self.message_id:
            return

        try:
            if self.panel_message is None:
                channel = self.bot.get_channel(self.channel_id)

                if channel is None:
                    channel = await self.bot.fetch_channel(
                        self.channel_id
                    )

                self.panel_message = await channel.fetch_message(
                    self.message_id
                )

            await self.panel_message.edit(
                embed=self.create_embed()
            )

        except discord.NotFound:
            log.warning("Pesan uptime tidak ditemukan")

            self.panel_message = None
            self.channel_id = None
            self.message_id = None
            self.save_config()

        except discord.Forbidden:
            log.error("Tidak memiliki izin mengedit pesan uptime")

        except discord.HTTPException:
            log.exception("Gagal update uptime")

        except Exception:
            log.exception("Kesalahan uptime")

    @update_panel.before_loop
    async def before_update_panel(self):
        await self.bot.wait_until_ready()

    @app_commands.command(
        name="uptime-panel",
        description="Membuat panel uptime Pelayan SFC"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def uptime_panel(self, interaction: discord.Interaction):

        await interaction.response.send_message(
            embed=self.create_embed()
        )

        self.panel_message = await interaction.original_response()

        self.channel_id = interaction.channel_id
        self.message_id = self.panel_message.id

        try:
            await self.panel_message.pin(
                reason="Pelayan SFC Sticky Uptime Panel"
            )
            log.info("Uptime panel berhasil di-pin")

        except discord.Forbidden:
            log.error("Bot tidak memiliki izin Manage Messages")

        except discord.HTTPException:
            log.exception("Gagal pin uptime panel")

        self.save_config()

    @uptime_panel.error
    async def uptime_panel_error(self, interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            message = "❌ Hanya admin server yang bisa membuat panel uptime."

            if interaction.response.is_done():
                await interaction.followup.send(
                    message, ephemeral=True
                )
            else:
                await interaction.response.send_message(
                    message, ephemeral=True
                )
        else:
            log.error(
                "Uptime command error: %s",
                error,
                exc_info=(type(error), error, error.__traceback__)
            )


async def setup(bot):
    await bot.add_cog(Uptime(bot))
