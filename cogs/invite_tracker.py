
import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
import asyncio
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "invite_tracker.db"


class InviteTracker(commands.Cog):

    invites = app_commands.Group(
        name="invites",
        description="Invite Tracker Pelayan SFC"
    )

    announcement = app_commands.Group(
        name="announcement",
        description="Pengaturan pengumuman invite"
    )

    invites.add_command(announcement)

    def __init__(self, bot):
        self.bot = bot
        self.invite_cache = {}
        self.locks = {}

        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DB_PATH)

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS invite_records (
                guild_id INTEGER,
                member_id INTEGER,
                inviter_id INTEGER,
                invite_code TEXT,
                joined_at TEXT,
                active INTEGER DEFAULT 1,
                PRIMARY KEY (guild_id, member_id)
            )
        """)

        self.db.execute("""
            CREATE TABLE IF NOT EXISTS invite_announcement (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER
            )
        """)

        self.db.commit()

    @announcement.command(
        name="set",
        description="Atur channel pengumuman invite"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def announcement_set(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel
    ):
        self.db.execute("""
            INSERT OR REPLACE INTO invite_announcement
            (guild_id, channel_id)
            VALUES (?, ?)
        """, (
            interaction.guild_id,
            channel.id
        ))

        self.db.commit()

        await interaction.response.send_message(
            f"✅ Channel pengumuman invite diatur ke {channel.mention}.",
            ephemeral=True
        )

    @announcement.command(
        name="disable",
        description="Matikan pengumuman invite"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def announcement_disable(
        self,
        interaction: discord.Interaction
    ):
        self.db.execute("""
            DELETE FROM invite_announcement
            WHERE guild_id = ?
        """, (interaction.guild_id,))

        self.db.commit()

        await interaction.response.send_message(
            "🔕 Pengumuman invite berhasil dimatikan.",
            ephemeral=True
        )

    def get_lock(self, guild_id):
        if guild_id not in self.locks:
            self.locks[guild_id] = asyncio.Lock()
        return self.locks[guild_id]

    async def refresh_invites(self, guild):
        try:
            invite_list = await guild.invites()

            self.invite_cache[guild.id] = {
                invite.code: invite.uses or 0
                for invite in invite_list
            }

            return invite_list

        except (discord.Forbidden, discord.HTTPException):
            return None

    # =========================
    # CACHE INVITES
    # =========================

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await self.refresh_invites(guild)

        print("[INVITE TRACKER] Invite cache initialized.")

    @commands.Cog.listener()
    async def on_guild_join(self, guild):
        await self.refresh_invites(guild)

    @commands.Cog.listener()
    async def on_invite_create(self, invite):
        self.invite_cache.setdefault(
            invite.guild.id, {}
        )[invite.code] = invite.uses or 0

    @commands.Cog.listener()
    async def on_invite_delete(self, invite):
        cache = self.invite_cache.get(invite.guild.id, {})
        cache.pop(invite.code, None)

    # =========================
    # MEMBER JOIN TRACKER
    # =========================

    @commands.Cog.listener()
    async def on_member_join(self, member):

        guild_id = member.guild.id

        async with self.get_lock(guild_id):

            old_cache = self.invite_cache.get(guild_id, {})

            current_invites = await self.refresh_invites(
                member.guild
            )

            inviter_id = None
            invite_code = None

            if current_invites is not None:
                used_invites = []

                for invite in current_invites:
                    old_uses = old_cache.get(invite.code, 0)
                    new_uses = invite.uses or 0

                    if new_uses > old_uses:
                        used_invites.append(
                            (new_uses - old_uses, invite)
                        )

                if used_invites:
                    used_invites.sort(
                        key=lambda item: item[0],
                        reverse=True
                    )

                    used = used_invites[0][1]

                    if used.inviter:
                        inviter_id = used.inviter.id

                    invite_code = used.code

            self.db.execute("""
                INSERT OR REPLACE INTO invite_records
                (guild_id, member_id, inviter_id,
                 invite_code, joined_at, active)
                VALUES (?, ?, ?, ?, ?, 1)
            """, (
                guild_id,
                member.id,
                inviter_id,
                invite_code,
                discord.utils.utcnow().isoformat()
            ))

            # =========================
            # INVITE ANNOUNCEMENT
            # =========================

            result = self.db.execute("""
                SELECT channel_id
                FROM invite_announcement
                WHERE guild_id = ?
            """, (guild_id,)).fetchone()

            if result:
                channel = member.guild.get_channel(result[0])

                if channel:
                    if inviter_id:
                        inviter_text = f"<@{inviter_id}>"
                    else:
                        inviter_text = "**Tidak diketahui**"

                    message = (
                        f"🎉 **{member.mention}** baru saja bergabung!\n"
                        f"Diundang oleh **{inviter_text}**.\n\n"
                        f"Welcome to our community! ❤️"
                    )

                    try:
                        await channel.send(
                            message,
                            allowed_mentions=discord.AllowedMentions(
                                users=True
                            )
                        )
                    except discord.HTTPException as error:
                        print(
                            f"[INVITE ANNOUNCEMENT] Gagal mengirim: {error}"
                        )

            self.db.commit()

            if inviter_id:
                print(
                    f"[INVITE] {member} joined "
                    f"using invite from {inviter_id}"
                )
            else:
                print(
                    f"[INVITE] {member} joined "
                    "with unknown inviter."
                )

    # =========================
    # MEMBER LEAVE TRACKER
    # =========================

    @commands.Cog.listener()
    async def on_member_remove(self, member):

        self.db.execute("""
            UPDATE invite_records
            SET active = 0
            WHERE guild_id = ?
            AND member_id = ?
        """, (
            member.guild.id,
            member.id
        ))

        self.db.commit()

    # =========================
    # INVITE STATS
    # =========================

    @invites.command(
        name="stats",
        description="Lihat statistik invite kamu atau member lain"
    )
    async def stats(
        self,
        interaction: discord.Interaction,
        member: discord.Member = None
    ):

        target = member or interaction.user

        total, active = self.db.execute("""
            SELECT COUNT(*), COALESCE(SUM(active), 0)
            FROM invite_records
            WHERE guild_id = ?
            AND inviter_id = ?
        """, (
            interaction.guild_id,
            target.id
        )).fetchone()

        left = total - active

        embed = discord.Embed(
            title="📨 Invite Statistics",
            color=discord.Color.blurple()
        )

        embed.set_thumbnail(
            url=target.display_avatar.url
        )

        embed.add_field(
            name="👤 Inviter",
            value=target.mention,
            inline=False
        )

        embed.add_field(
            name="📥 Total Invites",
            value=str(total),
            inline=True
        )

        embed.add_field(
            name="🟢 Active",
            value=str(active),
            inline=True
        )

        embed.add_field(
            name="🔴 Left",
            value=str(left),
            inline=True
        )

        await interaction.response.send_message(
            embed=embed
        )

    # =========================
    # INVITE LEADERBOARD
    # =========================

    @invites.command(
        name="leaderboard",
        description="Lihat ranking invite server"
    )
    async def leaderboard(
        self,
        interaction: discord.Interaction
    ):

        rows = self.db.execute("""
            SELECT inviter_id,
                   COUNT(*) AS total,
                   SUM(active) AS active
            FROM invite_records
            WHERE guild_id = ?
            AND inviter_id IS NOT NULL
            GROUP BY inviter_id
            ORDER BY total DESC
            LIMIT 10
        """, (
            interaction.guild_id,
        )).fetchall()

        if not rows:
            await interaction.response.send_message(
                "📭 Belum ada data invite.",
                ephemeral=True
            )
            return

        description = ""

        for index, (user_id, total, active) in enumerate(
            rows, start=1
        ):
            description += (
                f"**{index}.** <@{user_id}>\n"
                f"📨 Total: **{total}** | "
                f"🟢 Active: **{active}**\n\n"
            )

        embed = discord.Embed(
            title="🏆 Invite Leaderboard",
            description=description,
            color=discord.Color.gold()
        )

        await interaction.response.send_message(
            embed=embed
        )

    # =========================
    # RESET INVITE DATA
    # =========================

    @invites.command(
        name="reset",
        description="Reset seluruh data invite server"
    )
    @app_commands.checks.has_permissions(
        manage_guild=True
    )
    async def reset(
        self,
        interaction: discord.Interaction
    ):

        self.db.execute("""
            DELETE FROM invite_records
            WHERE guild_id = ?
        """, (
            interaction.guild_id,
        ))

        self.db.commit()

        await interaction.response.send_message(
            "✅ Seluruh statistik invite server berhasil direset."
        )

    async def cog_unload(self):
        self.db.close()


async def setup(bot):
    await bot.add_cog(InviteTracker(bot))
