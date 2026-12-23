import sqlite3
import random
import time
from pathlib import Path

import discord
from discord.ext import commands
from discord import app_commands


BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "fishing.db"

MIN_BET = 10
MAX_BET = 100_000

DAILY_REWARD = 1_000
WORK_COOLDOWN = 3600
DAILY_COOLDOWN = 86400


class Economy(commands.Cog):

    gamble = app_commands.Group(
        name="gamble",
        description="Permainan taruhan koin Pelayan SFC"
    )

    def __init__(self, bot):
        self.bot = bot

        DB_PATH.parent.mkdir(parents=True, exist_ok=True)

        with sqlite3.connect(DB_PATH) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS economy_cooldowns (
                    user_id INTEGER PRIMARY KEY,
                    last_daily REAL DEFAULT 0,
                    last_work REAL DEFAULT 0
                )
            """)

    def connect(self):
        return sqlite3.connect(DB_PATH, timeout=10)

    def ensure_user(self, db, user_id):
        db.execute("""
            INSERT OR IGNORE INTO fishing_users (user_id)
            VALUES (?)
        """, (user_id,))

    def get_balance(self, user_id):
        with self.connect() as db:
            self.ensure_user(db, user_id)

            row = db.execute("""
                SELECT coins FROM fishing_users
                WHERE user_id = ?
            """, (user_id,)).fetchone()

            return row[0]

    def transact(self, user_id, amount, payout=0):
        """Memproses taruhan secara atomik."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            self.ensure_user(db, user_id)

            row = db.execute("""
                SELECT coins FROM fishing_users
                WHERE user_id = ?
            """, (user_id,)).fetchone()

            if row[0] < amount:
                db.rollback()
                return False, row[0]

            db.execute("""
                UPDATE fishing_users
                SET coins = coins - ? + ?
                WHERE user_id = ?
            """, (amount, payout, user_id))

            db.commit()

            return True, row[0] - amount + payout

    async def cooldown_reward(
        self, interaction, column, cooldown, reward
    ):
        user_id = interaction.user.id
        now = time.time()

        allowed_columns = {
            "last_daily",
            "last_work"
        }

        if column not in allowed_columns:
            return

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            self.ensure_user(db, user_id)

            db.execute("""
                INSERT OR IGNORE INTO economy_cooldowns (user_id)
                VALUES (?)
            """, (user_id,))

            last = db.execute(
                f"SELECT {column} FROM economy_cooldowns "
                "WHERE user_id = ?",
                (user_id,)
            ).fetchone()[0]

            remaining = cooldown - (now - last)

            if remaining > 0:
                db.rollback()

                hours = int(remaining // 3600)
                minutes = int((remaining % 3600) // 60)
                seconds = int(remaining % 60)

                await interaction.response.send_message(
                    f"⏳ Kamu harus menunggu "
                    f"**{hours} jam {minutes} menit "
                    f"{seconds} detik** lagi.",
                    ephemeral=True
                )
                return

            db.execute(
                f"UPDATE economy_cooldowns SET {column} = ? "
                "WHERE user_id = ?",
                (now, user_id)
            )

            db.execute("""
                UPDATE fishing_users
                SET coins = coins + ?
                WHERE user_id = ?
            """, (reward, user_id))

            db.commit()

        await interaction.response.send_message(
            f"💰 Kamu mendapatkan **{reward:,} koin**!\n"
            f"Saldo sekarang: **{self.get_balance(user_id):,} koin**"
        )

    # =========================
    # BALANCE
    # =========================

    @app_commands.command(
        name="balance",
        description="Periksa saldo koin kamu atau anggota lain"
    )
    async def balance(
        self,
        interaction: discord.Interaction,
        member: discord.Member = None
    ):
        target = member or interaction.user
        coins = self.get_balance(target.id)

        embed = discord.Embed(
            title="💰 SFC Wallet",
            description=f"Saldo milik {target.mention}",
            color=discord.Color.gold()
        )

        embed.add_field(
            name="🪙 Balance",
            value=f"**{coins:,} koin**",
            inline=False
        )

        embed.set_thumbnail(
            url=target.display_avatar.url
        )

        await interaction.response.send_message(embed=embed)

    # =========================
    # DAILY
    # =========================

    @app_commands.command(
        name="daily",
        description="Klaim hadiah koin harian"
    )
    async def daily(self, interaction: discord.Interaction):
        await self.cooldown_reward(
            interaction,
            "last_daily",
            DAILY_COOLDOWN,
            DAILY_REWARD
        )

    # =========================
    # WORK
    # =========================

    @app_commands.command(
        name="work",
        description="Bekerja untuk mendapatkan koin"
    )
    async def work(self, interaction: discord.Interaction):
        reward = random.randint(100, 500)

        await self.cooldown_reward(
            interaction,
            "last_work",
            WORK_COOLDOWN,
            reward
        )

    # =========================
    # PAY
    # =========================

    @app_commands.command(
        name="pay",
        description="Kirim koin kepada anggota lain"
    )
    @app_commands.describe(
        member="Penerima koin",
        amount="Jumlah koin yang dikirim"
    )
    async def pay(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 1, 1_000_000]
    ):
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message(
                "❌ Penerima tidak valid.",
                ephemeral=True
            )
            return

        success, balance = self.transact(
            interaction.user.id,
            amount
        )

        if not success:
            await interaction.response.send_message(
                "❌ Saldo kamu tidak mencukupi!",
                ephemeral=True
            )
            return

        with self.connect() as db:
            self.ensure_user(db, member.id)

            db.execute("""
                UPDATE fishing_users
                SET coins = coins + ?
                WHERE user_id = ?
            """, (amount, member.id))

        await interaction.response.send_message(
            f"💸 {interaction.user.mention} mengirim "
            f"**{amount:,} koin** kepada {member.mention}!\n"
            f"Saldo kamu sekarang: **{balance:,} koin**"
        )

    # =========================
    # LEADERBOARD
    # =========================

    @app_commands.command(
        name="richest",
        description="Lihat 10 anggota terkaya"
    )
    async def leaderboard(self, interaction: discord.Interaction):
        with self.connect() as db:
            rows = db.execute("""
                SELECT user_id, coins
                FROM fishing_users
                ORDER BY coins DESC
                LIMIT 10
            """).fetchall()

        if not rows:
            await interaction.response.send_message(
                "Belum ada data ekonomi."
            )
            return

        medals = ["🥇", "🥈", "🥉"]

        description = []

        for index, (user_id, coins) in enumerate(rows):
            medal = medals[index] if index < 3 else f"`#{index + 1}`"

            description.append(
                f"{medal} <@{user_id}> — **{coins:,} koin**"
            )

        embed = discord.Embed(
            title="🏆 SFC Richest Members",
            description="\n".join(description),
            color=discord.Color.gold()
        )

        await interaction.response.send_message(embed=embed)

    # =========================
    # COINFLIP
    # =========================

    @gamble.command(
        name="coinflip",
        description="Tebak Head atau Tail"
    )
    @app_commands.describe(
        choice="Pilihan kamu",
        amount="Jumlah taruhan"
    )
    @app_commands.choices(choice=[
        app_commands.Choice(name="Head", value="head"),
        app_commands.Choice(name="Tail", value="tail")
    ])
    async def coinflip(
        self,
        interaction: discord.Interaction,
        choice: app_commands.Choice[str],
        amount: app_commands.Range[int, MIN_BET, MAX_BET]
    ):
        result = random.choice(["head", "tail"])
        won = result == choice.value

        payout = amount * 2 if won else 0

        success, balance = self.transact(
            interaction.user.id,
            amount,
            payout
        )

        if not success:
            await interaction.response.send_message(
                "❌ Koin kamu tidak cukup untuk taruhan!",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="🪙 Coinflip",
            color=discord.Color.green() if won else discord.Color.red()
        )

        embed.add_field(
            name="Pilihan kamu",
            value=choice.name,
            inline=True
        )

        embed.add_field(
            name="Hasil",
            value=result.upper(),
            inline=True
        )

        embed.add_field(
            name="Hasil taruhan",
            value=(
                f"🎉 Menang! **+{amount:,} koin bersih**"
                if won else
                f"💀 Kalah! **-{amount:,} koin**"
            ),
            inline=False
        )

        embed.add_field(
            name="Saldo sekarang",
            value=f"**{balance:,} koin**",
            inline=False
        )

        await interaction.response.send_message(embed=embed)

    # =========================
    # SLOT MACHINE
    # =========================

    @gamble.command(
        name="slots",
        description="Putar mesin slot"
    )
    @app_commands.describe(
        amount="Jumlah taruhan"
    )
    async def slots(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, MIN_BET, MAX_BET]
    ):
        symbols = ["🍒", "🍋", "🍇", "⭐", "💎", "7️⃣"]

        result = [
            random.choice(symbols),
            random.choice(symbols),
            random.choice(symbols)
        ]

        payout = 0

        if result[0] == result[1] == result[2]:
            if result[0] == "7️⃣":
                payout = amount * 10
            elif result[0] == "💎":
                payout = amount * 8
            else:
                payout = amount * 5

            outcome = "🎉 JACKPOT! Tiga simbol cocok!"

        elif (
            result[0] == result[1]
            or result[1] == result[2]
            or result[0] == result[2]
        ):
            payout = amount * 3 // 2
            outcome = "✨ Dua simbol cocok!"

        else:
            outcome = "💀 Tidak ada kombinasi. Coba lagi!"

        success, balance = self.transact(
            interaction.user.id,
            amount,
            payout
        )

        if not success:
            await interaction.response.send_message(
                "❌ Koin kamu tidak cukup!",
                ephemeral=True
            )
            return

        net = payout - amount

        embed = discord.Embed(
            title="🎰 SFC SLOT MACHINE",
            description=(
                "╔══════════════╗\n"
                f"   {'  '.join(result)}\n"
                "╚══════════════╝"
            ),
            color=(
                discord.Color.green()
                if payout > amount
                else discord.Color.red()
            )
        )

        embed.add_field(
            name="Hasil",
            value=outcome,
            inline=False
        )

        embed.add_field(
            name="Taruhan",
            value=f"{amount:,} koin",
            inline=True
        )

        embed.add_field(
            name="Payout",
            value=f"{payout:,} koin",
            inline=True
        )

        embed.add_field(
            name="Profit / Loss",
            value=f"{net:+,} koin",
            inline=True
        )

        embed.add_field(
            name="Saldo sekarang",
            value=f"**{balance:,} koin**",
            inline=False
        )

        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Economy(bot))
