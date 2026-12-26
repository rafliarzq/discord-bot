import asyncio
import logging
import os
import sqlite3
from collections import defaultdict
from pathlib import Path

import discord
import wavelink
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("Music")

BASE_DIR = Path(__file__).resolve().parent.parent


class Music(commands.Cog):
    music = app_commands.Group(
        name="music",
        description="Pemutar musik YouTube Pelayan SFC"
    )

    def __init__(self, bot):
        self.bot = bot
        self.queues = defaultdict(list)
        self.current = {}
        self.volumes = defaultdict(lambda: 0.5)
        self.text_channels = {}
        self.now_playing_messages = {}
        self.now_playing_tasks = {}



    async def extract_track(self, query):
        try:
            query = query.strip()

            # URL YouTube tetap diproses langsung
            if query.startswith(("http://", "https://")):
                results = await wavelink.Playable.search(query)
                track = results[0] if results else None

            else:
                # Cari beberapa hasil agar bisa memilih yang paling relevan
                results = await wavelink.Playable.search(f"ytsearch:{query}")

                if not results:
                    return None

                import re
                from difflib import SequenceMatcher

                def normalize(text):
                    text = text.lower()
                    text = re.sub(r"\(.*?\)|\[.*?\]", " ", text)
                    text = re.sub(r"[^a-z0-9\s]", " ", text)
                    return " ".join(text.split())

                requested = normalize(query)

                def score(item):
                    title = normalize(item.title)
                    return SequenceMatcher(None, requested, title).ratio()

                track = max(results, key=score)

                # Hindari memilih hasil yang terlalu jauh dari permintaan
                if score(track) < 0.35:
                    return None

            if track is None:
                return None

            return {
                "track": track,
                "title": track.title,
                "webpage_url": track.uri,
                "duration": track.length // 1000 if not track.is_stream else None,
            }

        except Exception:
            log.exception("Gagal mencari lagu melalui Lavalink.")
            raise


    def format_duration(self, seconds):
        if seconds is None:
            return "Live / Tidak diketahui"

        minutes, seconds = divmod(int(seconds), 60)
        hours, minutes = divmod(minutes, 60)

        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"

        return f"{minutes}:{seconds:02d}"

    def create_now_playing_embed(self, guild_id):
        track = self.current.get(guild_id)
        guild = self.bot.get_guild(guild_id)

        if not track or not guild:
            return None

        player = guild.voice_client
        if not isinstance(player, wavelink.Player):
            return None

        playable = track.get("track")
        duration = track.get("duration")
        position = max(0, int(player.position / 1000))

        artist = getattr(playable, "author", None) or "Unknown Artist"
        artwork = getattr(playable, "artwork", None)
        source = str(getattr(playable, "source", "Music")).upper()

        if duration:
            position = min(position, duration)
            progress = position / duration
            filled = int(progress * 20)
            bar = "▰" * filled + "▱" * (20 - filled)
            progress_text = (
                f"`{self.format_duration(position)}` "
                f"{bar} "
                f"`{self.format_duration(duration)}`"
            )
        else:
            progress_text = f"`{self.format_duration(position)}` 🔴 LIVE"

        if player.paused:
            status = "⏸️ **Dijeda**"
            color = discord.Color.orange()
        else:
            status = "🟢 **Sedang diputar**"
            color = discord.Color.from_rgb(88, 101, 242)

        embed = discord.Embed(
            title="🎶 NOW PLAYING",
            description=(
                f"## [{track['title']}]({track['webpage_url']})\n"
                f"**{artist}**\n\n{status}"
            ),
            color=color
        )

        if artwork:
            embed.set_thumbnail(url=artwork)

        embed.add_field(
            name="📊 PROGRESS",
            value=progress_text,
            inline=False
        )
        embed.add_field(
            name="🎧 SOURCE",
            value=f"`{source}`",
            inline=True
        )
        embed.add_field(
            name="🙋 REQUESTER",
            value=f"`{track.get('requester', 'Unknown')}`",
            inline=True
        )
        embed.set_footer(
            text="PELAYAN SFC • MUSIC SYSTEM",
            icon_url=self.bot.user.display_avatar.url if self.bot.user else None
        )
        return embed

    async def refresh_now_playing(self, guild_id):
        message = self.now_playing_messages.get(guild_id)
        channel_id = self.text_channels.get(guild_id)
        channel = self.bot.get_channel(channel_id) if channel_id else None
        embed = self.create_now_playing_embed(guild_id)

        if not embed or not channel:
            return

        try:
            if message:
                await message.edit(embed=embed)
            else:
                self.now_playing_messages[guild_id] = await channel.send(embed=embed)
        except discord.NotFound:
            self.now_playing_messages[guild_id] = await channel.send(embed=embed)
        except Exception:
            log.exception("Gagal memperbarui NOW PLAYING.")

    async def update_now_playing_loop(self, guild_id):
        try:
            while True:
                guild = self.bot.get_guild(guild_id)
                if not guild or not self.current.get(guild_id):
                    break

                player = guild.voice_client
                if not isinstance(player, wavelink.Player):
                    break

                if not player.playing and not player.paused:
                    break

                await self.refresh_now_playing(guild_id)
                await asyncio.sleep(10)

        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("NOW PLAYING updater error.")
        finally:
            if self.now_playing_tasks.get(guild_id) is asyncio.current_task():
                self.now_playing_tasks.pop(guild_id, None)

    async def publish_now_playing(self, guild_id, channel, player):
        old_task = self.now_playing_tasks.get(guild_id)
        if old_task and not old_task.done():
            old_task.cancel()

        embed = self.create_now_playing_embed(guild_id)
        if not embed:
            return

        message = self.now_playing_messages.get(guild_id)

        try:
            if message:
                await message.edit(embed=embed)
            else:
                self.now_playing_messages[guild_id] = await channel.send(embed=embed)
        except discord.NotFound:
            self.now_playing_messages[guild_id] = await channel.send(embed=embed)
        except Exception:
            log.exception("Gagal mengirim NOW PLAYING.")
            return

        self.now_playing_tasks[guild_id] = asyncio.create_task(
            self.update_now_playing_loop(guild_id)
        )

    def cancel_now_playing(self, guild_id):
        task = self.now_playing_tasks.pop(guild_id, None)
        if task and not task.done():
            task.cancel()

    async def ensure_voice(self, interaction):
        if not interaction.user.voice:
            await interaction.followup.send(
                "❌ Kamu harus masuk voice channel terlebih dahulu.",
                ephemeral=True
            )
            return None

        channel = interaction.user.voice.channel
        player = interaction.guild.voice_client

        if player and player.channel != channel:
            await interaction.followup.send(
                "❌ Bot sedang digunakan di voice channel lain.",
                ephemeral=True
            )
            return None

        if player is None:
            try:
                player = await channel.connect(cls=wavelink.Player)
                await player.set_volume(
                    int(self.volumes[interaction.guild_id] * 100)
                )
            except Exception as error:
                log.exception("Gagal terhubung ke Lavalink voice.")
                await interaction.followup.send(
                    f"❌ Gagal masuk voice channel: {error}",
                    ephemeral=True
                )
                return None

        return player

    async def start_next(self, guild_id):
        guild = self.bot.get_guild(guild_id)

        if guild is None:
            return

        player = guild.voice_client

        if not isinstance(player, wavelink.Player):
            return

        if player.playing or player.paused:
            return

        if not self.queues[guild_id]:
            self.current.pop(guild_id, None)
            return

        track = self.queues[guild_id].pop(0)

        try:
            self.current[guild_id] = track

            await player.play(track["track"])

            channel = self.bot.get_channel(
                self.text_channels.get(guild_id)
            )

            if channel:
                await self.publish_now_playing(guild_id, channel, player)

            log.info("Playing through Lavalink: %s", track["title"])

        except Exception as error:
            log.exception("Gagal memutar lagu melalui Lavalink.")

            self.current.pop(guild_id, None)

            channel = self.bot.get_channel(
                self.text_channels.get(guild_id)
            )

            if channel:
                await channel.send(
                    f"⚠️ Gagal memutar **{track['title']}**: "
                    f"`{str(error)[:300]}`"
                )

            await self.start_next(guild_id)

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload):
        if not payload.player or not payload.player.guild:
            return

        guild_id = payload.player.guild.id

        self.cancel_now_playing(guild_id)
        self.current.pop(guild_id, None)
        await self.start_next(guild_id)

    @music.command(name="play", description="Putar lagu dari YouTube")
    @app_commands.describe(query="Judul lagu atau URL YouTube")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer()

        if not interaction.guild:
            await interaction.followup.send(
                "Perintah ini hanya bisa digunakan di server."
            )
            return

        if not interaction.user.voice:
            await interaction.followup.send(
                "❌ Kamu harus masuk voice channel terlebih dahulu.",
                ephemeral=True
            )
            return

        current_voice = interaction.guild.voice_client
        if current_voice and current_voice.channel != interaction.user.voice.channel:
            await interaction.followup.send(
                "❌ Bot sedang digunakan di voice channel lain.",
                ephemeral=True
            )
            return

        guild_id = interaction.guild_id

        try:
            track = await self.extract_track(query)

            if not track:
                await interaction.followup.send(
                    "❌ Lagu tidak ditemukan."
                )
                return

            voice = await self.ensure_voice(interaction)
            if voice is None:
                return

            self.text_channels[guild_id] = interaction.channel_id
            track["requester"] = interaction.user.display_name

            if voice.playing or voice.paused:
                self.queues[guild_id].append(track)

                await interaction.followup.send(
                    f"📥 Ditambahkan ke antrean: **{track['title']}**"
                )
            else:
                self.queues[guild_id].insert(0, track)
                await interaction.followup.send(
                    f"🔎 Lagu ditemukan: **{track['title']}**"
                )
                await self.start_next(guild_id)

        except Exception as error:
            log.exception("Gagal mencari lagu.")
            await interaction.followup.send(
                f"❌ Gagal mencari lagu: `{str(error)[:300]}`"
            )

    @music.command(name="pause", description="Jeda lagu")
    async def pause(self, interaction: discord.Interaction):
        player = interaction.guild.voice_client

        if isinstance(player, wavelink.Player) and player.playing:
            await player.pause(True)
            await self.refresh_now_playing(interaction.guild_id)
            await interaction.response.send_message("⏸️ Musik dijeda.")
        else:
            await interaction.response.send_message(
                "❌ Tidak ada lagu yang sedang diputar.",
                ephemeral=True
            )

    @music.command(name="resume", description="Lanjutkan lagu")
    async def resume(self, interaction: discord.Interaction):
        player = interaction.guild.voice_client

        if isinstance(player, wavelink.Player) and player.paused:
            await player.pause(False)
            await self.refresh_now_playing(interaction.guild_id)
            await interaction.response.send_message("▶️ Musik dilanjutkan.")
        else:
            await interaction.response.send_message(
                "❌ Tidak ada lagu yang dijeda.",
                ephemeral=True
            )

    @music.command(name="skip", description="Lewati lagu")
    async def skip(self, interaction: discord.Interaction):
        player = interaction.guild.voice_client

        if isinstance(player, wavelink.Player) and (
            player.playing or player.paused
        ):
            await player.skip(force=True)
            await interaction.response.send_message("⏭️ Lagu dilewati.")
        else:
            await interaction.response.send_message(
                "❌ Tidak ada lagu yang sedang diputar.",
                ephemeral=True
            )

    @music.command(
        name="stop",
        description="Hentikan musik dan kosongkan antrean"
    )
    async def stop(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        player = interaction.guild.voice_client

        self.queues[guild_id].clear()
        self.current.pop(guild_id, None)
        self.cancel_now_playing(guild_id)

        if isinstance(player, wavelink.Player):
            await player.stop()

        await interaction.response.send_message(
            "⏹️ Musik dihentikan dan antrean dikosongkan."
        )

    @music.command(name="leave", description="Keluarkan bot dari voice channel")
    async def leave(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        player = interaction.guild.voice_client

        self.queues[guild_id].clear()
        self.current.pop(guild_id, None)
        self.cancel_now_playing(guild_id)

        if isinstance(player, wavelink.Player):
            await player.disconnect()

        await interaction.response.send_message(
            "👋 Bot keluar dari voice channel."
        )

    @music.command(name="queue", description="Lihat antrean lagu")
    async def queue(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        tracks = self.queues[guild_id]
        current = self.current.get(guild_id)

        embed = discord.Embed(
            title="🎶 Music Queue",
            color=discord.Color.blurple()
        )

        if current:
            embed.add_field(
                name="Sedang Diputar",
                value=f"**{current['title']}**",
                inline=False
            )

        if tracks:
            lines = []

            for index, track in enumerate(tracks[:15], start=1):
                lines.append(
                    f"`{index}.` **{track['title']}** "
                    f"({self.format_duration(track['duration'])})"
                )

            embed.add_field(
                name=f"Antrean ({len(tracks)} lagu)",
                value="\n".join(lines),
                inline=False
            )
        elif not current:
            embed.description = "Antrean masih kosong."

        await interaction.response.send_message(embed=embed)

    @music.command(name="volume", description="Atur volume musik")
    @app_commands.describe(level="Volume dari 0 sampai 200")
    @app_commands.choices(level=[
        app_commands.Choice(name=f"{value}%", value=value)
        for value in (0, 25, 50, 75, 100, 125, 150, 175, 200)
    ])
    async def volume(
        self,
        interaction: discord.Interaction,
        level: app_commands.Choice[int]
    ):
        guild_id = interaction.guild_id
        self.volumes[guild_id] = level.value / 100

        player = interaction.guild.voice_client

        if isinstance(player, wavelink.Player):
            await player.set_volume(level.value)

        await interaction.response.send_message(
            f"🔊 Volume diatur ke **{level.value}%**."
        )

async def setup(bot):
    await bot.add_cog(Music(bot))
    log.info("Music cog berhasil dimuat.")
