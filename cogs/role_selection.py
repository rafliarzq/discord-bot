import sqlite3
import logging
from pathlib import Path

import discord
from discord.ext import commands
from discord import app_commands

log = logging.getLogger("PelayanSFC.RoleSelection")

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "role_selection.db"

MAX_ROLES = 25

STYLES = {
    "primary": discord.ButtonStyle.primary,
    "success": discord.ButtonStyle.success,
    "secondary": discord.ButtonStyle.secondary,
}


class RoleButton(discord.ui.Button):

    def __init__(self, cog, role_id, label, emoji, style, row):
        super().__init__(
            label=label,
            emoji=emoji or None,
            style=STYLES.get(style, discord.ButtonStyle.primary),
            custom_id=f"sfc_role:{role_id}",
            row=row
        )

        self.cog = cog
        self.role_id = role_id

    async def callback(self, interaction: discord.Interaction):
        await self.cog.handle_role(interaction, self.role_id)


class RolePanelView(discord.ui.View):

    def __init__(self, cog, roles):
        super().__init__(timeout=None)

        for index, role_data in enumerate(roles):
            role_id, label, emoji, style = role_data

            self.add_item(
                RoleButton(
                    cog=cog,
                    role_id=role_id,
                    label=label,
                    emoji=emoji,
                    style=style,
                    row=index // 5
                )
            )


class RoleSelection(commands.Cog):

    rolepanel = app_commands.Group(
        name="rolepanel",
        description="Pengaturan panel pemilihan role."
    )

    def __init__(self, bot):
        self.bot = bot

        DB_PATH.parent.mkdir(parents=True, exist_ok=True)

        with sqlite3.connect(DB_PATH) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS role_panels (
                    guild_id INTEGER PRIMARY KEY,
                    channel_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS role_buttons (
                    guild_id INTEGER NOT NULL,
                    role_id INTEGER NOT NULL,
                    label TEXT NOT NULL,
                    emoji TEXT,
                    style TEXT NOT NULL DEFAULT 'primary',
                    PRIMARY KEY (guild_id, role_id)
                )
            """)

    def connect(self):
        return sqlite3.connect(DB_PATH, timeout=10)

    def get_panel(self, guild_id):
        with self.connect() as db:
            return db.execute("""
                SELECT channel_id, message_id, title, description
                FROM role_panels
                WHERE guild_id = ?
            """, (guild_id,)).fetchone()

    def get_roles(self, guild_id):
        with self.connect() as db:
            return db.execute("""
                SELECT role_id, label, emoji, style
                FROM role_buttons
                WHERE guild_id = ?
                ORDER BY rowid
            """, (guild_id,)).fetchall()

    def make_embed(self, title, description):
        embed = discord.Embed(
            title=title,
            description=description,
            color=discord.Color.blurple()
        )

        embed.set_footer(
            text="Pelayan SFC • Klik tombol untuk mendapatkan/melepas role"
        )

        return embed

    def make_view(self, guild_id):
        return RolePanelView(self, self.get_roles(guild_id))

    async def cog_load(self):
        # Daftarkan kembali persistent views setelah restart.
        with self.connect() as db:
            panels = db.execute("""
                SELECT guild_id, message_id
                FROM role_panels
            """).fetchall()

        for guild_id, message_id in panels:
            view = self.make_view(guild_id)
            self.bot.add_view(view, message_id=message_id)

        log.info(
            "Role selection initialized: %s persistent panels",
            len(panels)
        )

    async def refresh_panel(self, guild_id):
        panel = self.get_panel(guild_id)

        if not panel:
            return False

        channel_id, message_id, title, description = panel

        channel = self.bot.get_channel(channel_id)

        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return False

        try:
            message = await channel.fetch_message(message_id)

            await message.edit(
                embed=self.make_embed(title, description),
                view=self.make_view(guild_id)
            )

            self.bot.add_view(
                self.make_view(guild_id),
                message_id=message_id
            )

            return True

        except discord.HTTPException:
            log.exception("Failed refreshing role panel")
            return False

    async def handle_role(self, interaction, role_id):
        if not interaction.guild or not isinstance(
            interaction.user, discord.Member
        ):
            await interaction.response.send_message(
                "❌ Fitur ini hanya tersedia di server.",
                ephemeral=True
            )
            return

        guild = interaction.guild
        member = interaction.user
        role = guild.get_role(role_id)

        if role is None:
            await interaction.response.send_message(
                "❌ Role ini sudah tidak tersedia. Hubungi admin.",
                ephemeral=True
            )
            return

        bot_member = guild.me

        if bot_member is None:
            await interaction.response.send_message(
                "❌ Data bot tidak ditemukan.",
                ephemeral=True
            )
            return

        if not bot_member.guild_permissions.manage_roles:
            await interaction.response.send_message(
                "❌ Bot membutuhkan permission Manage Roles.",
                ephemeral=True
            )
            return

        if (
            role.is_default()
            or role.managed
            or role >= bot_member.top_role
        ):
            await interaction.response.send_message(
                "❌ Role ini tidak dapat dikelola oleh bot.",
                ephemeral=True
            )
            return

        try:
            if role in member.roles:
                await member.remove_roles(
                    role,
                    reason="Self role selection"
                )

                message = f"➖ Role {role.mention} berhasil dilepas."

            else:
                await member.add_roles(
                    role,
                    reason="Self role selection"
                )

                message = f"✅ Role {role.mention} berhasil diberikan."

            await interaction.response.send_message(
                message,
                ephemeral=True
            )

        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ Bot tidak memiliki izin untuk mengelola role ini.",
                ephemeral=True
            )

        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Terjadi kesalahan saat memperbarui role.",
                ephemeral=True
            )

    # ==================================
    # CREATE PANEL
    # ==================================

    @rolepanel.command(
        name="create",
        description="Buat panel pemilihan role"
    )
    @app_commands.describe(
        channel="Channel untuk panel role",
        title="Judul panel",
        description="Deskripsi panel"
    )
    async def create(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        title: str = "🎭 PELAYAN SFC ROLE SELECTOR",
        description: str = "Klik tombol di bawah untuk memilih role."
    ):
        if not interaction.guild:
            return

        if self.get_panel(interaction.guild.id):
            await interaction.response.send_message(
                "❌ Server ini sudah memiliki panel role. "
                "Gunakan `/rolepanel delete` terlebih dahulu.",
                ephemeral=True
            )
            return

        if not channel.permissions_for(interaction.guild.me).send_messages:
            await interaction.response.send_message(
                "❌ Bot tidak memiliki izin mengirim pesan di channel itu.",
                ephemeral=True
            )
            return

        view = self.make_view(interaction.guild.id)

        try:
            message = await channel.send(
                embed=self.make_embed(title, description),
                view=view
            )

            with self.connect() as db:
                db.execute("""
                    INSERT INTO role_panels
                    (guild_id, channel_id, message_id, title, description)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    interaction.guild.id,
                    channel.id,
                    message.id,
                    title,
                    description
                ))

            self.bot.add_view(
                self.make_view(interaction.guild.id),
                message_id=message.id
            )

            await interaction.response.send_message(
                f"✅ Panel role berhasil dibuat di {channel.mention}!",
                ephemeral=True
            )

        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Gagal membuat panel. Periksa permission bot.",
                ephemeral=True
            )

    # ==================================
    # ADD ROLE
    # ==================================

    @rolepanel.command(
        name="add",
        description="Tambahkan tombol role ke panel"
    )
    @app_commands.describe(
        role="Role yang ingin ditambahkan",
        label="Tulisan pada tombol",
        emoji="Emoji tombol (opsional)",
        style="Warna tombol"
    )
    @app_commands.choices(style=[
        app_commands.Choice(name="Biru", value="primary"),
        app_commands.Choice(name="Hijau", value="success"),
        app_commands.Choice(name="Abu-abu", value="secondary")
    ])
    async def add(
        self,
        interaction: discord.Interaction,
        role: discord.Role,
        label: str = None,
        emoji: str = None,
        style: app_commands.Choice[str] = None
    ):
        guild = interaction.guild

        if not guild:
            return

        panel = self.get_panel(guild.id)

        if not panel:
            await interaction.response.send_message(
                "❌ Buat panel terlebih dahulu dengan `/rolepanel create`.",
                ephemeral=True
            )
            return

        bot_member = guild.me

        if role.is_default() or role.managed:
            await interaction.response.send_message(
                "❌ Role ini tidak bisa digunakan.",
                ephemeral=True
            )
            return

        if role >= bot_member.top_role:
            await interaction.response.send_message(
                "❌ Pindahkan role bot ke atas role yang ingin diberikan.",
                ephemeral=True
            )
            return

        roles = self.get_roles(guild.id)

        if len(roles) >= MAX_ROLES:
            await interaction.response.send_message(
                "❌ Panel sudah mencapai batas 25 tombol.",
                ephemeral=True
            )
            return

        if any(item[0] == role.id for item in roles):
            await interaction.response.send_message(
                "❌ Role tersebut sudah ada di panel.",
                ephemeral=True
            )
            return

        button_label = (label or role.name).strip()

        if not button_label or len(button_label) > 80:
            await interaction.response.send_message(
                "❌ Label harus memiliki 1–80 karakter.",
                ephemeral=True
            )
            return

        button_style = style.value if style else "primary"

        try:
            if emoji:
                # Validasi format emoji oleh Discord.py.
                discord.PartialEmoji.from_str(emoji)

            # Validasi pembuatan tombol sebelum menyimpan.
            RoleButton(
                self,
                role.id,
                button_label,
                emoji,
                button_style,
                len(roles) // 5
            )

            with self.connect() as db:
                db.execute("""
                    INSERT INTO role_buttons
                    (guild_id, role_id, label, emoji, style)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    guild.id,
                    role.id,
                    button_label,
                    emoji,
                    button_style
                ))

        except (ValueError, TypeError):
            await interaction.response.send_message(
                "❌ Format emoji atau tombol tidak valid.",
                ephemeral=True
            )
            return

        if not await self.refresh_panel(guild.id):
            await interaction.response.send_message(
                "⚠️ Role tersimpan, tetapi panel gagal diperbarui. "
                "Periksa apakah pesan panel masih tersedia.",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"✅ Tombol {button_label} untuk {role.mention} berhasil ditambahkan!",
            ephemeral=True
        )

    # ==================================
    # REMOVE ROLE
    # ==================================

    @rolepanel.command(
        name="remove",
        description="Hapus tombol role dari panel"
    )
    async def remove(
        self,
        interaction: discord.Interaction,
        role: discord.Role
    ):
        guild_id = interaction.guild.id

        with self.connect() as db:
            cursor = db.execute("""
                DELETE FROM role_buttons
                WHERE guild_id = ? AND role_id = ?
            """, (guild_id, role.id))

            if cursor.rowcount == 0:
                await interaction.response.send_message(
                    "❌ Role tersebut tidak ditemukan di panel.",
                    ephemeral=True
                )
                return

        refreshed = await self.refresh_panel(guild_id)

        if not refreshed:
            await interaction.response.send_message(
                "⚠️ Role dihapus dari database, tetapi panel gagal diperbarui.",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"✅ Tombol untuk {role.name} berhasil dihapus.",
            ephemeral=True
        )

    # ==================================
    # LIST ROLES
    # ==================================

    @rolepanel.command(
        name="list",
        description="Lihat daftar role pada panel"
    )
    async def list_roles(self, interaction: discord.Interaction):
        roles = self.get_roles(interaction.guild.id)

        if not roles:
            await interaction.response.send_message(
                "Belum ada role yang ditambahkan.",
                ephemeral=True
            )
            return

        lines = []

        for index, (role_id, label, emoji, style) in enumerate(
            roles, start=1
        ):
            role = interaction.guild.get_role(role_id)
            role_name = role.mention if role else f"`{role_id}`"

            lines.append(
                f"**{index}.** {emoji or '🎭'} {label} — {role_name}"
            )

        embed = discord.Embed(
            title="🎭 Role Panel List",
            description="\n".join(lines),
            color=discord.Color.blurple()
        )

        await interaction.response.send_message(
            embed=embed,
            ephemeral=True
        )

    # ==================================
    # DELETE PANEL
    # ==================================

    @rolepanel.command(
        name="delete",
        description="Hapus panel pemilihan role"
    )
    async def delete(self, interaction: discord.Interaction):
        guild_id = interaction.guild.id
        panel = self.get_panel(guild_id)

        if not panel:
            await interaction.response.send_message(
                "❌ Server belum memiliki panel role.",
                ephemeral=True
            )
            return

        channel_id, message_id, _, _ = panel

        channel = self.bot.get_channel(channel_id)

        if channel:
            try:
                message = await channel.fetch_message(message_id)
                await message.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException:
                await interaction.response.send_message(
                    "❌ Gagal menghapus pesan panel. "
                    "Periksa permission bot.",
                    ephemeral=True
                )
                return

        with self.connect() as db:
            db.execute(
                "DELETE FROM role_panels WHERE guild_id = ?",
                (guild_id,)
            )

            db.execute(
                "DELETE FROM role_buttons WHERE guild_id = ?",
                (guild_id,)
            )

        await interaction.response.send_message(
            "✅ Panel role berhasil dihapus.",
            ephemeral=True
        )


async def setup(bot):
    await bot.add_cog(RoleSelection(bot))
