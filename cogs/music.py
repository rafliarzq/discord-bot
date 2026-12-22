import asyncio
import logging
import os
import sqlite3
from collections import defaultdict
from pathlib import Path

import discord
import yt_dlp
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("Music")

BASE_DIR = Path(__file__).resolve().parent.parent

# Library Opus khusus Termux
OPUS_PATH = "/data/data/com.termux/files/usr/lib/libopus.so"

if not discord.opus.is_loaded():
    try:
        discord.opus.load_opus(OPUS_PATH)
        log.info("Opus berhasil dimuat.")
    except Exception:
        log.exception("Gagal memuat library Opus.")

YDL_OPTIONS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "extract_flat": False,
    "socket_timeout": 20,
    "retries": 3,
    "fragment_retries": 3,
    "js_runtimes": {"node": {}},
}

FFMPEG_BEFORE = (
    "-nostdin -reconnect 1 -reconnect_streamed 1 "
    "-reconnect_delay_max 5"
)

FFMPEG_OPTIONS = "-vn -loglevel error"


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
        self.stopping = set()

    async def extract_track(self, query):
        def extract():
            with yt_dlp.YoutubeDL(YDL_OPTIONS) as ydl:
                search = query

                if not query.startswith(("http://", "https://")):
                    search = f"ytsearch1:{query}"

                info = ydl.extract_info(search, download=False)

                if "entries" in info:
                    info = next(
                        (entry for entry in info["entries"] if entry),
                        None
                    )

                if not info:
                    return None

                return {
                    "title": info.get("title", "Unknown"),
                    "webpage_url": info.get("webpage_url") or query,
                    "duration": info.get("duration"),
                }

        return await asyncio.to_thread(extract)

    async def get_stream_url(self, webpage_url):
        def extract():
            with yt_dlp.YoutubeDL(YDL_OPTIONS) as ydl:
                info = ydl.extract_info(webpage_url, download=False)

                if "entries" in info:
                    info = next(
                        (entry for entry in info["entries"] if entry),
                        None
                    )

                if not info:
                    raise RuntimeError("Video tidak ditemukan.")

                return info["url"]

        return await asyncio.to_thread(extract)

    def format_duration(self, seconds):
        if seconds is None:
            return "Live / Tidak diketahui"

        minutes, seconds = divmod(int(seconds), 60)
        hours, minutes = divmod(minutes, 60)

        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"

        return f"{minutes}:{seconds:02d}"

    async def ensure_voice(self, interaction):
        if not interaction.user.voice:
            await interaction.followup.send(
                "❌ Kamu harus masuk voice channel terlebih dahulu.",
                ephemeral=True
            )
            return None

        channel = interaction.user.voice.channel
        voice = interaction.guild.voice_client

        if voice and voice.channel != channel:
            await interaction.followup.send(
                "❌ Bot sedang digunakan di voice channel lain.",
                ephemeral=True
            )
            return None

        if voice is None:
            try:
                voice = await channel.connect(timeout=30, reconnect=True)
            except Exception as error:
                log.exception("Gagal terhubung ke voice channel.")
                await interaction.followup.send(
                    f"❌ Gagal masuk voice channel: {error}",
                    ephemeral=True
                )
                return None

        return voice

    async def start_next(self, guild_id):
        guild = self.bot.get_guild(guild_id)

        if guild is None:
            return

        voice = guild.voice_client

        if voice is None or not voice.is_connected():
            return

        if voice.is_playing() or voice.is_paused():
            return

        if not self.queues[guild_id]:
            self.current.pop(guild_id, None)
            return

        track = self.queues[guild_id].pop(0)

        try:
            stream_url = await self.get_stream_url(
                track["webpage_url"]
            )

            source = discord.PCMVolumeTransformer(
                discord.FFmpegPCMAudio(
                    stream_url,
                    before_options=FFMPEG_BEFORE,
                    options=FFMPEG_OPTIONS
                ),
                volume=self.volumes[guild_id]
            )

            self.current[guild_id] = track

            def after_play(error):
                if error:
                    log.error("Audio player error: %s", error)

                future = asyncio.run_coroutine_threadsafe(
                    self.after_track(guild_id),
                    self.bot.loop
                )

                try:
                    future.result(timeout=10)
                except Exception:
                    log.exception("Gagal menjalankan lagu berikutnya.")

            voice.play(source, after=after_play)

            channel = self.bot.get_channel(
                self.text_channels.get(guild_id)
            )

            ffmpeg = source.original
            connection = voice._connection
            dave = getattr(connection, "dave_session", None)

            log.info(
                "VOICE PROTOCOL | mode=%s | dave_version=%s | dave_session=%s | dave_ready=%s | can_encrypt=%s",
                getattr(voice, "mode", None),
                getattr(connection, "dave_protocol_version", None),
                dave is not None,
                getattr(dave, "ready", None) if dave else None,
                getattr(connection, "can_encrypt", None)
            )

            original_read = ffmpeg.read
            read_count = [0]

            def diagnostic_read():
                data = original_read()
                read_count[0] += 1

                if read_count[0] in (1, 2, 3, 4, 5, 100, 200, 400):
                    peak = max(
                        (
                            abs(int.from_bytes(data[i:i+2], "little", signed=True))
                            for i in range(0, len(data) - 1, 2)
                        ),
                        default=0
                    )
                    log.info(
                        "PCM CHECK | frame=%s | bytes=%s | peak=%s",
                        read_count[0], len(data), peak
                    )

                return data

            ffmpeg.read = diagnostic_read

            log.info(
                "AUDIO CHECK | connected=%s | playing=%s | opus=%s | ffmpeg_pid=%s | ffmpeg_exit=%s",
                voice.is_connected(),
                voice.is_playing(),
                discord.opus.is_loaded(),
                ffmpeg._process.pid if ffmpeg._process else None,
                ffmpeg._process.poll() if ffmpeg._process else None
            )

            if channel:
                embed = discord.Embed(
                    title="🎵 Sekarang Memutar",
                    description=f"**[{track['title']}]({track['webpage_url']})**",
                    color=discord.Color.blurple()
                )
                embed.add_field(
                    name="Durasi",
                    value=self.format_duration(track["duration"])
                )
                await channel.send(embed=embed)

            log.info("Playing: %s", track["title"])

        except Exception as error:
            log.exception("Gagal memutar lagu.")

            channel = self.bot.get_channel(
                self.text_channels.get(guild_id)
            )

            if channel:
                await channel.send(
                    f"⚠️ Gagal memutar **{track['title']}**: "
                    f"`{str(error)[:300]}`"
                )

            await self.start_next(guild_id)

    async def after_track(self, guild_id):
        if guild_id in self.stopping:
            self.stopping.discard(guild_id)
            return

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

            if voice.is_playing() or voice.is_paused():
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
        voice = interaction.guild.voice_client

        if voice and voice.is_playing():
            voice.pause()
            await interaction.response.send_message("⏸️ Musik dijeda.")
        else:
            await interaction.response.send_message(
                "❌ Tidak ada lagu yang sedang diputar.",
                ephemeral=True
            )

    @music.command(name="resume", description="Lanjutkan lagu")
    async def resume(self, interaction: discord.Interaction):
        voice = interaction.guild.voice_client

        if voice and voice.is_paused():
            voice.resume()
            await interaction.response.send_message("▶️ Musik dilanjutkan.")
        else:
            await interaction.response.send_message(
                "❌ Tidak ada lagu yang dijeda.",
                ephemeral=True
            )

    @music.command(name="skip", description="Lewati lagu")
    async def skip(self, interaction: discord.Interaction):
        voice = interaction.guild.voice_client

        if voice and (voice.is_playing() or voice.is_paused()):
            voice.stop()
            await interaction.response.send_message("⏭️ Lagu dilewati.")
        else:
            await interaction.response.send_message(
                "❌ Tidak ada lagu yang sedang diputar.",
                ephemeral=True
            )

    @music.command(name="stop", description="Hentikan musik dan kosongkan antrean")
    async def stop(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        voice = interaction.guild.voice_client

        self.queues[guild_id].clear()
        self.current.pop(guild_id, None)

        if voice and (voice.is_playing() or voice.is_paused()):
            self.stopping.add(guild_id)
            voice.stop()

        await interaction.response.send_message(
            "⏹️ Musik dihentikan dan antrean dikosongkan."
        )

    @music.command(name="leave", description="Keluarkan bot dari voice channel")
    async def leave(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        voice = interaction.guild.voice_client

        self.queues[guild_id].clear()
        self.current.pop(guild_id, None)

        if voice:
            self.stopping.add(guild_id)
            await voice.disconnect(force=True)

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
        volume = level.value / 100
        self.volumes[guild_id] = volume

        voice = interaction.guild.voice_client

        if voice and voice.source:
            if isinstance(voice.source, discord.PCMVolumeTransformer):
                voice.source.volume = volume

        await interaction.response.send_message(
            f"🔊 Volume diatur ke **{level.value}%**."
        )


async def setup(bot):
    await bot.add_cog(Music(bot))
    log.info("Music cog berhasil dimuat.")
