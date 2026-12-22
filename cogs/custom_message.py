import inspect
import logging
import sqlite3
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from cogs.permissions import has_admin_access

log = logging.getLogger("CustomMessage")

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "custom_messages.db"


class CustomMessage(commands.Cog):
    pesan = app_commands.Group(
        name="pesan",
        description="Kelola pesan custom komunitas"
    )

    def __init__(self, bot):
        self.bot = bot
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.init_database()

    def init_database(self):
        with sqlite3.connect(DB_PATH) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS custom_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    content TEXT NOT NULL,
                    format TEXT NOT NULL DEFAULT 'embed',
                    created_by INTEGER NOT NULL
                )
            """)

    async def is_admin(self, interaction):
        result = has_admin_access(
            interaction.user,
            interaction.guild
        )

        if inspect.isawaitable(result):
            result = await result

        if not result:
            await interaction.response.send_message(
                "❌ Kamu tidak memiliki izin untuk menggunakan perintah ini.",
                ephemeral=True
            )
            return False

        return True

    @pesan.command(name="buat", description="Membuat pesan custom")
    @app_commands.describe(
        nama="Nama pesan untuk memudahkan pencarian",
        isi="Isi pesan yang ingin dibuat",
        format="Pilih tampilan pesan"
    )
    @app_commands.choices(format=[
        app_commands.Choice(name="Embed", value="embed"),
        app_commands.Choice(name="Teks biasa", value="text")
    ])
    async def buat(
        self,
        interaction: discord.Interaction,
        nama: str,
        isi: str,
        format: app_commands.Choice[str]
    ):
        if not await self.is_admin(interaction):
            return

        if len(nama) > 256:
            await interaction.response.send_message(
                "❌ Nama maksimal 256 karakter.",
                ephemeral=True
            )
            return

        limit = 4096 if format.value == "embed" else 2000
        if len(isi) > limit:
            await interaction.response.send_message(
                f"❌ Isi pesan maksimal {limit} karakter untuk format tersebut.",
                ephemeral=True
            )
            return

        with sqlite3.connect(DB_PATH) as db:
            cursor = db.execute("""
                INSERT INTO custom_messages
                (guild_id, name, content, format, created_by)
                VALUES (?, ?, ?, ?, ?)
            """, (
                interaction.guild_id,
                nama,
                isi,
                format.value,
                interaction.user.id
            ))
            message_id = cursor.lastrowid

        await interaction.response.send_message(
            f"✅ Pesan **{nama}** berhasil dibuat!\n"
            f"ID pesan: `{message_id}`\n"
            f"Format: **{format.name}**\n"
            f"Gunakan `/pesan kirim` untuk mengirimnya.",
            ephemeral=True
        )

    @pesan.command(name="kirim", description="Mengirim pesan custom")
    @app_commands.describe(
        id_pesan="ID pesan yang ingin dikirim",
        channel="Channel tujuan"
    )
    async def kirim(
        self,
        interaction: discord.Interaction,
        id_pesan: int,
        channel: discord.TextChannel
    ):
        if not await self.is_admin(interaction):
            return

        await interaction.response.defer(ephemeral=True)

        with sqlite3.connect(DB_PATH) as db:
            row = db.execute("""
                SELECT name, content, format
                FROM custom_messages
                WHERE id = ? AND guild_id = ?
            """, (id_pesan, interaction.guild_id)).fetchone()

        if not row:
            await interaction.followup.send(
                "❌ Pesan tidak ditemukan.",
                ephemeral=True
            )
            return

        name, content, message_format = row

        try:
            if message_format == "embed":
                embed = discord.Embed(
                    title=name,
                    description=content,
                    color=discord.Color.blurple()
                )
                await channel.send(
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions.none()
                )
            else:
                await channel.send(
                    content,
                    allowed_mentions=discord.AllowedMentions.none()
                )

            await interaction.followup.send(
                f"✅ Pesan **{name}** berhasil dikirim ke {channel.mention}.",
                ephemeral=True
            )

        except discord.Forbidden:
            await interaction.followup.send(
                "❌ Bot tidak memiliki izin mengirim pesan di channel tersebut.",
                ephemeral=True
            )
        except discord.HTTPException as error:
            log.error("Gagal mengirim custom message: %s", error)
            await interaction.followup.send(
                "❌ Gagal mengirim pesan. Periksa isi pesan dan izin bot.",
                ephemeral=True
            )

    @pesan.command(name="daftar", description="Melihat semua pesan custom")
    async def daftar(self, interaction: discord.Interaction):
        if not await self.is_admin(interaction):
            return

        with sqlite3.connect(DB_PATH) as db:
            rows = db.execute("""
                SELECT id, name, format
                FROM custom_messages
                WHERE guild_id = ?
                ORDER BY id DESC
            """, (interaction.guild_id,)).fetchall()

        if not rows:
            await interaction.response.send_message(
                "Belum ada pesan custom yang dibuat.",
                ephemeral=True
            )
            return

        lines = [
            f"`{row[0]}` • **{row[1]}** — {row[2]}"
            for row in rows[:40]
        ]

        embed = discord.Embed(
            title="📨 Daftar Custom Message",
            description="\n".join(lines),
            color=discord.Color.blurple()
        )
        embed.set_footer(
            text=f"Total pesan: {len(rows)}"
        )

        await interaction.response.send_message(
            embed=embed,
            ephemeral=True
        )

    @pesan.command(name="edit", description="Mengedit pesan custom")
    @app_commands.describe(
        id_pesan="ID pesan yang ingin diedit",
        nama="Nama baru (opsional)",
        isi="Isi baru (opsional)"
    )
    async def edit(
        self,
        interaction: discord.Interaction,
        id_pesan: int,
        nama: str = None,
        isi: str = None
    ):
        if not await self.is_admin(interaction):
            return

        if nama is None and isi is None:
            await interaction.response.send_message(
                "❌ Masukkan nama baru atau isi baru.",
                ephemeral=True
            )
            return

        with sqlite3.connect(DB_PATH) as db:
            row = db.execute("""
                SELECT format FROM custom_messages
                WHERE id = ? AND guild_id = ?
            """, (id_pesan, interaction.guild_id)).fetchone()

            if not row:
                await interaction.response.send_message(
                    "❌ Pesan tidak ditemukan.",
                    ephemeral=True
                )
                return

            if nama is not None and len(nama) > 256:
                await interaction.response.send_message(
                    "❌ Nama maksimal 256 karakter.",
                    ephemeral=True
                )
                return

            if isi is not None:
                limit = 4096 if row[0] == "embed" else 2000
                if len(isi) > limit:
                    await interaction.response.send_message(
                        f"❌ Isi maksimal {limit} karakter.",
                        ephemeral=True
                    )
                    return

            if nama is not None:
                db.execute("""
                    UPDATE custom_messages SET name = ?
                    WHERE id = ? AND guild_id = ?
                """, (nama, id_pesan, interaction.guild_id))

            if isi is not None:
                db.execute("""
                    UPDATE custom_messages SET content = ?
                    WHERE id = ? AND guild_id = ?
                """, (isi, id_pesan, interaction.guild_id))

        await interaction.response.send_message(
            "✅ Pesan berhasil diperbarui.",
            ephemeral=True
        )

    @pesan.command(name="hapus", description="Menghapus pesan custom")
    @app_commands.describe(id_pesan="ID pesan yang ingin dihapus")
    async def hapus(
        self,
        interaction: discord.Interaction,
        id_pesan: int
    ):
        if not await self.is_admin(interaction):
            return

        with sqlite3.connect(DB_PATH) as db:
            cursor = db.execute("""
                DELETE FROM custom_messages
                WHERE id = ? AND guild_id = ?
            """, (id_pesan, interaction.guild_id))

        if cursor.rowcount == 0:
            await interaction.response.send_message(
                "❌ Pesan tidak ditemukan.",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"🗑️ Pesan dengan ID `{id_pesan}` berhasil dihapus.",
            ephemeral=True
        )


async def setup(bot):
    await bot.add_cog(CustomMessage(bot))
