import discord
from discord.ext import commands
import yt_dlp
import asyncio
import os, sys, threading, time, random, re, secrets
from collections import deque
from flask import Flask, Response, request
from flask_socketio import SocketIO, emit

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TOKEN       = os.environ.get("DISCORD_TOKEN", "MTQ5NjI2MDM4NDk2Mzk1Njg2Ng.Gj6sHY.KNshKFU2NliSs0PJwYcnKDOBzELfIldIG5VT7Q")
WEB_PORT    = int(os.environ.get("PORT", 5000))
BOT_DIR     = os.path.dirname(os.path.abspath(__file__))
FFMPEG      = "ffmpeg"  # Use system ffmpeg on Linux servers

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Flask / Socket.IO
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
flask_app = Flask(__name__)
flask_app.config["SECRET_KEY"] = secrets.token_hex(16)
socketio  = SocketIO(flask_app, cors_allowed_origins="*", async_mode="gevent")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Shared state
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
log_buf      = deque(maxlen=80)
now_playing  = {"title": None}
queues       = {}   # guild_id -> [{url, title, duration}]
guess_games  = {}   # guild_id -> {active, answer, thumb, hints_sent}
_active_gid  = {"v": None}
current_song = {    # live playback tracking
    "url":        None,
    "title":      None,
    "duration":   0,     # total seconds
    "started_at": None,  # time.time() when current segment began
    "offset":     0,     # seconds elapsed before started_at
}

def log(msg: str):
    ts = time.strftime("%H:%M:%S")
    entry = {"ts": ts, "msg": msg}
    log_buf.append(entry)
    print(f"[{ts}] {msg}", flush=True)
    try:
        socketio.emit("log", entry)
    except Exception:
        pass

def notify(msg, kind="info", sid=None):
    """Send a notification toast. sid=None broadcasts to all."""
    payload = {"type": kind, "msg": msg}
    try:
        if sid:
            socketio.emit("notification", payload, room=sid)
        else:
            socketio.emit("notification", payload)
    except Exception:
        pass

def broadcast_status():
    try:
        socketio.emit("status", build_status())
    except Exception:
        pass

def build_status():
    vc   = get_vc()
    gid  = _active_gid["v"]
    q    = queues.get(gid, []) if gid else []
    game = guess_games.get(gid, {}) if gid else {}
    return {
        "now_playing": now_playing["title"],
        "vc_name":     vc.channel.name if vc else None,
        "vc_guild":    vc.guild.name   if vc else None,
        "vc_state":    ("playing" if vc and vc.is_playing() else
                        "paused"  if vc and vc.is_paused()  else "idle"),
        "queue":       [t["title"] for t in q],
        "game_active": game.get("active", False),
        "game_hints":  game.get("hints_sent", 0),
        "connected":   vc is not None,
        "pos":         round((current_song["offset"] + time.time() - current_song["started_at"])
                             if current_song["started_at"] and vc and (vc.is_playing() or vc.is_paused())
                             else current_song["offset"], 1),
        "dur":         current_song["duration"],
    }

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Discord bot
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

def get_queue(gid):
    queues.setdefault(gid, [])
    return queues[gid]

def get_vc():
    if not bot.is_ready(): return None
    vcs = bot.voice_clients
    if not vcs: return None
    vc = vcs[0]
    _active_gid["v"] = vc.guild.id
    return vc

def run_async(coro, timeout=30):
    """Run a coroutine on the bot's event loop from a sync thread."""
    if not bot.loop or not bot.loop.is_running():
        log("ERROR: bot loop not running")
        return None
    fut = asyncio.run_coroutine_threadsafe(coro, bot.loop)
    try:
        return fut.result(timeout=timeout)
    except Exception as e:
        log(f"run_async error: {e}")
        return None

# ── yt-dlp ─────────────────────────────────────────────
async def search_yt(query: str):
    opts = {
        "format": "bestaudio", "noplaylist": True, "quiet": True,
        "no_warnings": True, "default_search": "ytsearch1",
        "source_address": "0.0.0.0"
    }
    loop = asyncio.get_running_loop()
    def _do():
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(query, download=False)
            if "entries" in info: info = info["entries"][0]
            return info["url"], info.get("title", "Unknown"), int(info.get("duration") or 0)
    return await loop.run_in_executor(None, _do)

async def search_youtube(query: str, max_results: int = 5):
    """Return up to max_results YouTube search results, fast."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,   # fast — no stream fetching
        "skip_download": True,
    }
    loop = asyncio.get_running_loop()
    def _do():
        search_query = f"ytsearch{max_results}:{query}"
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(search_query, download=False)
            entries = info.get("entries", [])
            results = []
            for e in entries:
                if not e: continue
                vid_id = e.get("id", "")
                url = f"https://www.youtube.com/watch?v={vid_id}" if vid_id else e.get("url","")
                dur = e.get("duration") or 0
                mins, secs = divmod(int(dur), 60)
                results.append({
                    "url":        url,
                    "title":      e.get("title", "Unknown"),
                    "duration":   f"{mins}:{secs:02d}" if dur else "?:??",
                    "channel":    e.get("channel") or e.get("uploader") or "",
                    "thumb":      e.get("thumbnail") or (f"https://i.ytimg.com/vi/{vid_id}/mqdefault.jpg" if vid_id else ""),
                    "view_count": e.get("view_count") or 0,
                })
            return results
    return await loop.run_in_executor(None, _do)

async def fetch_song_info(query: str):
    opts = {
        "format": "bestaudio", "noplaylist": True, "quiet": True,
        "no_warnings": True, "default_search": "ytsearch1",
        "source_address": "0.0.0.0"
    }
    loop = asyncio.get_running_loop()
    def _do():
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(query, download=False)
            if "entries" in info: info = info["entries"][0]
            dur  = info.get("duration", 0)
            mins, secs = divmod(int(dur), 60)
            views = info.get("view_count", 0)
            if   views >= 1_000_000_000: vs = f"{views/1e9:.1f}B"
            elif views >= 1_000_000:     vs = f"{views/1e6:.1f}M"
            elif views >= 1_000:         vs = f"{views/1e3:.1f}K"
            else:                        vs = str(views)
            ud = info.get("upload_date", "")
            upload = f"{ud[6:8]}/{ud[4:6]}/{ud[:4]}" if ud and len(ud) == 8 else "Unknown"
            cats = info.get("categories", [])
            return {
                "url":     info["url"],
                "title":   info.get("title", "Unknown"),
                "duration": f"{mins}:{secs:02d}",
                "views":   vs, "upload": upload,
                "genre":   cats[0] if cats else "Music",
                "channel": info.get("channel", info.get("uploader", "Unknown")),
                "thumb":   info.get("thumbnail", "")
            }
    return await loop.run_in_executor(None, _do)

# ── Audio ───────────────────────────────────────────────
def make_source(url, seek=0):
    before = ""
    if seek > 0:
        before += f"-ss {int(seek)} "
    before += "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
    return discord.FFmpegPCMAudio(url, executable=FFMPEG, before_options=before, options="-vn -b:a 128k")

async def play_track(guild_id, vc, text_channel=None):
    q = get_queue(guild_id)
    if not q:
        now_playing["title"] = None
        log("Queue finished")
        broadcast_status()
        return
    item = q.pop(0)
    url, title = item["url"], item["title"]
    dur = item.get("duration", 0)
    now_playing["title"] = title
    current_song.update({"url": url, "title": title, "duration": dur,
                         "started_at": time.time(), "offset": 0})
    log(f"Playing: {title}")
    broadcast_status()
    try:
        source = make_source(url)
    except Exception as e:
        log(f"FFmpeg error: {e}")
        return
    def after(err):
        if err: log(f"Playback error: {err}")
        asyncio.run_coroutine_threadsafe(play_track(guild_id, vc, text_channel), bot.loop)
    vc.play(source, after=after)
    if text_channel:
        await text_channel.send(f"▶️ Now playing: **{title}**")

# ── Guess game ──────────────────────────────────────────
SONG_POOL = [
    "Bohemian Rhapsody Queen","Blinding Lights The Weeknd","Shape of You Ed Sheeran",
    "Rolling in the Deep Adele","Uptown Funk Bruno Mars","Bad Guy Billie Eilish",
    "Old Town Road Lil Nas X","Levitating Dua Lipa","Dance Monkey Tones and I",
    "Shallow Lady Gaga Bradley Cooper","Someone You Loved Lewis Capaldi",
    "As It Was Harry Styles","Heat Waves Glass Animals","drivers license Olivia Rodrigo",
    "good 4 u Olivia Rodrigo","Believer Imagine Dragons","Thunder Imagine Dragons",
    "Radioactive Imagine Dragons","Take Me to Church Hozier","Chandelier Sia",
    "Thinking Out Loud Ed Sheeran","Perfect Ed Sheeran","Señorita Shawn Mendes",
    "Havana Camila Cabello","God's Plan Drake","Hotline Bling Drake","Sorry Justin Bieber",
    "Firework Katy Perry","Roar Katy Perry","Somebody That I Used to Know Gotye",
    "Call Me Maybe Carly Rae Jepsen","Counting Stars OneRepublic","Hello Adele",
    "Skyfall Adele","Locked Out of Heaven Bruno Mars","Royals Lorde",
    "Pumped Up Kicks Foster the People","Ho Hey The Lumineers","Sail AWOLNATION",
    "Numb Linkin Park","In the End Linkin Park","Boulevard of Broken Dreams Green Day",
    "Welcome to the Black Parade My Chemical Romance","Toxic Britney Spears",
    "Crazy in Love Beyonce","Single Ladies Beyonce","Umbrella Rihanna",
    "We Found Love Rihanna","Just Dance Lady Gaga","Bad Romance Lady Gaga",
    "Sweet Child O Mine Guns N Roses","Hotel California Eagles",
    "Smells Like Teen Spirit Nirvana","Mr Brightside The Killers",
    "Africa Toto","Thriller Michael Jackson","Billie Jean Michael Jackson",
    "Take On Me A-ha","Creep Radiohead","Wonderwall Oasis","Iris Goo Goo Dolls",
]

def clean_str(s):
    s = s.lower(); s = re.sub(r"[^a-z0-9 ]"," ",s); return re.sub(r"\s+"," ",s).strip()

def titles_match(guess, answer):
    g, a = clean_str(guess), clean_str(answer)
    if g == a: return True
    aw = a.split()
    for n in range(2, len(aw)+1):
        if g == " ".join(aw[:n]): return True
    if len(g) >= 4 and g in a: return True
    return False

async def _loop_guess(gid, vc, url):
    if not guess_games.get(gid,{}).get("active"): return
    if not vc.is_connected(): return
    try:
        src = make_source(url)
        def after(err):
            if guess_games.get(gid,{}).get("active"):
                asyncio.run_coroutine_threadsafe(_loop_guess(gid, vc, url), bot.loop)
        vc.play(src, after=after)
    except Exception:
        pass

# ── Discord events & commands ───────────────────────────
@bot.event
async def on_ready():
    log(f"Bot online: {bot.user}")
    broadcast_status()

@bot.event
async def on_message(message):
    if message.author.bot:
        await bot.process_commands(message); return
    gid = message.guild.id if message.guild else None
    if gid and gid in guess_games and guess_games[gid]["active"]:
        if not message.content.startswith("!"):
            if titles_match(message.content.strip(), guess_games[gid]["answer"]):
                guess_games[gid]["active"] = False
                vc = message.guild.voice_client
                if vc and vc.is_playing(): vc.stop()
                now_playing["title"] = None
                broadcast_status()
                answer = guess_games[gid]["answer"]
                log(f"Game won by {message.author.name}! Answer: {answer}")
                embed = discord.Embed(title="🎉 CORRECT!",
                    description=f"**{message.author.mention}** guessed it!\n🎵 **{answer}**",
                    color=0x00e676)
                if guess_games[gid].get("thumb"):
                    embed.set_thumbnail(url=guess_games[gid]["thumb"])
                await message.channel.send(embed=embed)
                socketio.emit("game_won", {"winner": message.author.name, "answer": answer})
                return
    await bot.process_commands(message)

@bot.command(name="play", aliases=["p"])
async def cmd_play(ctx, *, query: str):
    if not ctx.author.voice: return await ctx.send("❌ Join a voice channel first!")
    vc_ch = ctx.author.voice.channel
    vc = await vc_ch.connect() if ctx.voice_client is None else ctx.voice_client
    if vc.channel != vc_ch: await vc.move_to(vc_ch)
    _active_gid["v"] = ctx.guild.id
    msg = await ctx.send(f"🔍 Searching: **{query}**")
    try: url, title, dur = await search_yt(query)
    except Exception as e: return await msg.edit(content=f"❌ {e}")
    q = get_queue(ctx.guild.id)
    q.append({"url": url, "title": title, "duration": dur})
    if vc.is_playing() or vc.is_paused():
        await msg.edit(content=f"📋 Queued: **{title}** (#{len(q)})")
    else:
        await msg.edit(content=f"🎵 Loading **{title}**…")
        await play_track(ctx.guild.id, vc, ctx.channel)

@cmd_play.error
async def play_error(ctx, e):
    if isinstance(e, commands.MissingRequiredArgument): await ctx.send("❌ Usage: `!play <song>`")
    else: await ctx.send(f"❌ {e}")

@bot.command(name="skip", aliases=["s"])
async def cmd_skip(ctx):
    vc = ctx.voice_client
    if not vc or not (vc.is_playing() or vc.is_paused()): return await ctx.send("❌ Nothing playing.")
    vc.stop(); await ctx.send("⏭️ Skipped!")

@bot.command(name="stop")
async def cmd_stop(ctx):
    vc = ctx.voice_client
    if not vc: return await ctx.send("❌ Not connected.")
    queues[ctx.guild.id] = []; now_playing["title"] = None
    vc.stop(); await vc.disconnect(); await ctx.send("⏹️ Stopped.")
    broadcast_status()

@bot.command(name="queue", aliases=["q"])
async def cmd_queue(ctx):
    q = get_queue(ctx.guild.id)
    if not q: return await ctx.send("📋 Queue is empty.")
    await ctx.send("📋 **Queue:**\n" + "\n".join(f"`{i+1}.` {t['title']}" for i,t in enumerate(q)))

@bot.command(name="pause")
async def cmd_pause(ctx):
    vc = ctx.voice_client
    if vc and vc.is_playing(): vc.pause(); await ctx.send("⏸️ Paused."); broadcast_status()
    else: await ctx.send("❌ Nothing playing.")

@bot.command(name="resume")
async def cmd_resume(ctx):
    vc = ctx.voice_client
    if vc and vc.is_paused(): vc.resume(); await ctx.send("▶️ Resumed."); broadcast_status()
    else: await ctx.send("❌ Nothing paused.")

@bot.command(name="guess")
async def cmd_guess(ctx):
    gid = ctx.guild.id
    if gid in guess_games and guess_games[gid]["active"]:
        return await ctx.send("🎮 Game already running! `!endgame` to stop.")
    if not ctx.author.voice: return await ctx.send("❌ Join a voice channel first!")
    vc_ch = ctx.author.voice.channel
    vc = await vc_ch.connect() if ctx.voice_client is None else ctx.voice_client
    if vc.channel != vc_ch: await vc.move_to(vc_ch)
    _active_gid["v"] = gid
    if vc.is_playing() or vc.is_paused(): queues[gid] = []; vc.stop(); await asyncio.sleep(0.5)
    msg = await ctx.send("🎲 Picking a random song…")
    try: info = await fetch_song_info(random.choice(SONG_POOL))
    except Exception as e: return await msg.edit(content=f"❌ {e}")
    guess_games[gid] = {"active":True,"answer":info["title"],"thumb":info.get("thumb",""),"hints_sent":0,"info":info}
    now_playing["title"] = "🎮 Guess the Song!"
    log(f"Guess game started")
    broadcast_status()
    socketio.emit("game_started", {"duration":info["duration"],"views":info["views"],
        "upload":info["upload"],"genre":info["genre"],"thumb":info.get("thumb","")})
    src = make_source(info["url"])
    def after(err):
        if guess_games.get(gid,{}).get("active"):
            asyncio.run_coroutine_threadsafe(_loop_guess(gid, vc, info["url"]), bot.loop)
    vc.play(src, after=after)
    await msg.delete()
    from discord import Embed
    embed = Embed(title="🎵 Guess the Song!", description="Listen and type your guess in chat!", color=0x9B59B6)
    embed.add_field(name="⏱️ Duration", value=info["duration"], inline=True)
    embed.add_field(name="👁️ Views",    value=info["views"],    inline=True)
    embed.add_field(name="📅 Released", value=info["upload"],   inline=True)
    if info.get("thumb"): embed.set_thumbnail(url=info["thumb"])
    embed.set_footer(text="!hint for clues • !endgame to give up")
    await ctx.send(embed=embed)

@bot.command(name="hint")
async def cmd_hint(ctx):
    gid = ctx.guild.id
    if gid not in guess_games or not guess_games[gid]["active"]:
        return await ctx.send("❌ No game running.")
    game = guess_games[gid]; game["hints_sent"] = min(game["hints_sent"]+1, 3)
    n = game["hints_sent"]; info = game.get("info", {})
    from discord import Embed
    embed = Embed(title=f"💡 Hint #{n}", color=0xF39C12)
    embed.add_field(name="⏱️ Duration", value=info.get("duration","?"), inline=True)
    embed.add_field(name="👁️ Views",    value=info.get("views","?"),    inline=True)
    embed.add_field(name="📅 Released", value=info.get("upload","?"),   inline=True)
    if n>=1: embed.add_field(name="🎸 Genre",  value=info.get("genre","?"),   inline=True)
    if n>=2: embed.add_field(name="📺 Artist", value=info.get("channel","?"), inline=True)
    if n>=3:
        words = game["answer"].split()
        fl = " ".join(w[0].upper()+"_"*(len(w)-1) for w in words)
        embed.add_field(name="🔤 First Letters", value=f"`{fl}`", inline=False)
    await ctx.send(embed=embed)
    broadcast_status()

@bot.command(name="endgame")
async def cmd_endgame(ctx):
    gid = ctx.guild.id
    if gid not in guess_games or not guess_games[gid]["active"]:
        return await ctx.send("❌ No game running.")
    answer = guess_games[gid]["answer"]; guess_games[gid]["active"] = False
    vc = ctx.voice_client
    if vc and (vc.is_playing() or vc.is_paused()): vc.stop()
    now_playing["title"] = None; broadcast_status()
    log(f"Game ended. Answer: {answer}")
    from discord import Embed
    embed = Embed(title="🎮 Game Over!", description=f"The song was: **{answer}**", color=0xE74C3C)
    if guess_games[gid].get("thumb"): embed.set_thumbnail(url=guess_games[gid]["thumb"])
    await ctx.send(embed=embed)
    socketio.emit("game_ended", {"answer": answer})

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Flask routes
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@flask_app.route("/")
def index():
    html_path = os.path.join(BOT_DIR, "puromusicbot.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return Response(f.read(), mimetype="text/html")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Socket.IO events
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
@socketio.on("connect")
def on_connect():
    sid = request.sid
    log(f"Web client connected [{sid[:8]}]")
    emit("status", build_status())
    emit("log_history", list(log_buf))

@socketio.on("disconnect")
def on_disconnect():
    pass

@socketio.on("search_yt")
def on_search_yt(data):
    sid = request.sid
    query = (data.get("query", "") if isinstance(data, dict) else "").strip()
    if not query:
        socketio.emit("search_results", {"error": "No query"}, room=sid); return
    log(f"Web: YouTube search '{query}'")
    results = run_async(search_youtube(query), timeout=45)
    if results is None:
        socketio.emit("search_results", {"error": "Search timed out or failed — check bot terminal"}, room=sid)
    elif len(results) == 0:
        socketio.emit("search_results", {"error": "No results found"}, room=sid)
    else:
        log(f"Web: search returned {len(results)} results")
        socketio.emit("search_results", {"results": results}, room=sid)

@socketio.on("play")
def on_play(data):
    sid = request.sid
    query = (data.get("query", "") if isinstance(data, dict) else "").strip()
    if not query:
        socketio.emit("notification", {"type":"error","msg":"No query provided"}, room=sid)
        return

    vc = get_vc()
    if not vc:
        socketio.emit("notification", {"type":"error","msg":"⚡ Bot not in a voice channel — click 'Connect to Voice' first!"}, room=sid)
        return

    gid = _active_gid["v"]
    log(f"Web: searching '{query}'")
    socketio.emit("notification", {"type":"info","msg":f"🔍 Searching: {query}"}, room=sid)

    result = run_async(search_yt(query))
    if not result:
        socketio.emit("notification", {"type":"error","msg":"❌ Search failed — check bot logs"}, room=sid)
        return

    url, title, dur = result
    q = get_queue(gid)
    q.append({"url": url, "title": title, "duration": dur})
    log(f"Web: queued '{title}'")

    if vc.is_playing() or vc.is_paused():
        socketio.emit("notification", {"type":"info","msg":f"📋 Queued: {title}"}, room=sid)
    else:
        run_async(play_track(gid, vc))
        socketio.emit("notification", {"type":"success","msg":f"▶️ Playing: {title}"}, room=sid)

    broadcast_status()


@socketio.on("seek")
def on_seek(data):
    sid = request.sid
    pos = float(data.get("pos", 0)) if isinstance(data, dict) else 0
    vc = get_vc()
    if not vc or not (vc.is_playing() or vc.is_paused()):
        socketio.emit("notification", {"type":"error","msg":"Nothing is playing"}, room=sid); return
    if not current_song["url"]:
        socketio.emit("notification", {"type":"error","msg":"No song loaded"}, room=sid); return
    dur = current_song["duration"]
    pos = max(0, min(pos, dur - 1 if dur > 0 else pos))
    log(f"Web: seeking to {int(pos)}s")
    gid = _active_gid["v"]
    was_paused = vc.is_paused()
    vc.stop()
    time.sleep(0.2)
    try:
        source = make_source(current_song["url"], seek=pos)
        current_song["offset"] = pos
        current_song["started_at"] = time.time()
        def after(err):
            if err: log(f"Playback error after seek: {err}")
            asyncio.run_coroutine_threadsafe(play_track(gid, vc), bot.loop)
        vc.play(source, after=after)
        if was_paused:
            vc.pause()
        broadcast_status()
    except Exception as e:
        socketio.emit("notification", {"type":"error","msg":f"Seek failed: {e}"}, room=sid)

@socketio.on("skip")
def on_skip():
    sid = request.sid
    vc = get_vc()
    if not vc or not (vc.is_playing() or vc.is_paused()):
        socketio.emit("notification", {"type":"error","msg":"Nothing is playing"}, room=sid); return
    vc.stop()
    log("Web: skipped")
    socketio.emit("notification", {"type":"success","msg":"⏭️ Skipped!"}, room=sid)

@socketio.on("stop")
def on_stop():
    sid = request.sid
    vc = get_vc()
    if not vc:
        socketio.emit("notification", {"type":"error","msg":"Not connected"}, room=sid); return
    gid = _active_gid["v"]
    if gid: queues[gid] = []
    now_playing["title"] = None
    vc.stop()
    run_async(vc.disconnect())
    log("Web: stopped")
    socketio.emit("notification", {"type":"success","msg":"⏹️ Stopped and disconnected"}, room=sid)
    broadcast_status()

@socketio.on("pause")
def on_pause():
    sid = request.sid
    vc = get_vc()
    if vc and vc.is_playing():
        vc.pause(); log("Web: paused")
        socketio.emit("notification", {"type":"success","msg":"⏸️ Paused"}, room=sid)
        broadcast_status()
    else:
        socketio.emit("notification", {"type":"error","msg":"Nothing is playing"}, room=sid)

@socketio.on("resume")
def on_resume():
    sid = request.sid
    vc = get_vc()
    if vc and vc.is_paused():
        vc.resume(); log("Web: resumed")
        socketio.emit("notification", {"type":"success","msg":"▶️ Resumed"}, room=sid)
        broadcast_status()
    else:
        socketio.emit("notification", {"type":"error","msg":"Nothing is paused"}, room=sid)

@socketio.on("get_guilds")
def on_get_guilds():
    sid = request.sid
    if not bot.is_ready():
        socketio.emit("guilds_list", [], room=sid); return
    result = []
    for g in bot.guilds:
        channels = [{"id":str(c.id),"name":c.name,"members":len(c.members)}
                    for c in g.channels if isinstance(c, discord.VoiceChannel)]
        result.append({"id":str(g.id),"name":g.name,"channels":channels})
    socketio.emit("guilds_list", result, room=sid)

@socketio.on("connect_vc")
def on_connect_vc(data):
    sid = request.sid
    guild_id   = int(data.get("guild_id", 0))
    channel_id = int(data.get("channel_id", 0))
    guild   = bot.get_guild(guild_id)
    if not guild:
        socketio.emit("notification", {"type":"error","msg":"Guild not found"}, room=sid); return
    channel = guild.get_channel(channel_id)
    if not channel:
        socketio.emit("notification", {"type":"error","msg":"Channel not found"}, room=sid); return
    old_vc = get_vc()
    if old_vc: run_async(old_vc.disconnect())
    vc = run_async(channel.connect())
    if vc:
        _active_gid["v"] = guild_id
        log(f"Web: connected to {channel.name} in {guild.name}")
        socketio.emit("notification", {"type":"success","msg":f"⚡ Connected to {channel.name}!"}, room=sid)
        broadcast_status()
    else:
        socketio.emit("notification", {"type":"error","msg":"Could not connect to voice channel"}, room=sid)

@socketio.on("start_guess")
def on_start_guess():
    sid = request.sid
    vc = get_vc()
    if not vc:
        socketio.emit("notification", {"type":"error","msg":"Connect to voice first!"}, room=sid); return
    gid = _active_gid["v"]
    if guess_games.get(gid,{}).get("active"):
        socketio.emit("notification", {"type":"error","msg":"Game already running!"}, room=sid); return
    if vc.is_playing() or vc.is_paused(): queues[gid]=[]; vc.stop(); time.sleep(0.5)
    log("Web: starting guess game")
    socketio.emit("notification", {"type":"info","msg":"🔍 Picking a random song…"}, room=sid)
    result = run_async(fetch_song_info(random.choice(SONG_POOL)))
    if not result:
        socketio.emit("notification", {"type":"error","msg":"Failed to load song"}, room=sid); return
    info = result
    guess_games[gid] = {"active":True,"answer":info["title"],"thumb":info.get("thumb",""),"hints_sent":0,"info":info}
    now_playing["title"] = "🎮 Guess the Song!"
    log(f"Guess game started (web)")
    try:
        src = make_source(info["url"])
        def after(err):
            if guess_games.get(gid,{}).get("active"):
                asyncio.run_coroutine_threadsafe(_loop_guess(gid, vc, info["url"]), bot.loop)
        vc.play(src, after=after)
    except Exception as e:
        socketio.emit("notification", {"type":"error","msg":f"FFmpeg error: {e}"}, room=sid); return
    socketio.emit("game_started", {"duration":info["duration"],"views":info["views"],
        "upload":info["upload"],"genre":info["genre"],"thumb":info.get("thumb","")})
    broadcast_status()

@socketio.on("end_guess")
def on_end_guess():
    sid = request.sid
    gid = _active_gid["v"]
    if not gid or not guess_games.get(gid,{}).get("active"):
        socketio.emit("notification", {"type":"error","msg":"No game running"}, room=sid); return
    answer = guess_games[gid]["answer"]
    guess_games[gid]["active"] = False
    vc = get_vc()
    if vc and (vc.is_playing() or vc.is_paused()): vc.stop()
    now_playing["title"] = None
    log(f"Web: ended game. Answer: {answer}")
    socketio.emit("game_ended", {"answer": answer})
    broadcast_status()

@socketio.on("get_hint")
def on_get_hint():
    sid = request.sid
    gid  = _active_gid["v"]
    game = guess_games.get(gid, {})
    if not game.get("active"):
        socketio.emit("notification", {"type":"error","msg":"No game running"}, room=sid); return
    game["hints_sent"] = min(game.get("hints_sent",0)+1, 3)
    info = game.get("info", {})
    n    = game["hints_sent"]
    hint_data = {
        "n": n,
        "genre":        info.get("genre")   if n>=1 else None,
        "channel":      info.get("channel") if n>=2 else None,
        "first_letters": None
    }
    if n>=3:
        words = game["answer"].split()
        hint_data["first_letters"] = " ".join(w[0].upper()+"_"*(len(w)-1) for w in words)
    socketio.emit("hint_update", hint_data)
    socketio.emit("notification", {"type":"info","msg":f"💡 Hint #{n} revealed!"}, room=sid)

@socketio.on("web_guess")
def on_web_guess(data):
    sid  = request.sid
    gid  = _active_gid["v"]
    game = guess_games.get(gid, {})
    if not game.get("active"):
        socketio.emit("notification", {"type":"error","msg":"No game running"}, room=sid); return
    guess = (data.get("guess","") if isinstance(data, dict) else "").strip()
    if titles_match(guess, game["answer"]):
        game["active"] = False
        vc = get_vc()
        if vc and (vc.is_playing() or vc.is_paused()): vc.stop()
        now_playing["title"] = None
        answer = game["answer"]
        log(f"Web user guessed correctly! Answer: {answer}")
        socketio.emit("game_won", {"winner":"Web User","answer":answer})
        broadcast_status()
    else:
        socketio.emit("notification", {"type":"error","msg":"❌ Wrong guess, try again!"}, room=sid)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Status pusher
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def status_pusher():
    while True:
        time.sleep(2)
        try:
            broadcast_status()
        except Exception:
            pass

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Entry point
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
if __name__ == "__main__":
    threading.Thread(target=lambda: bot.run(TOKEN, log_handler=None), daemon=True).start()
    threading.Thread(target=status_pusher, daemon=True).start()

    time.sleep(1.5)
    print("\n")
    print("╔══════════════════════════════════════════╗")
    print("║        🎵  P U R O M U S I C B O T       ║")
    print("╠══════════════════════════════════════════╣")
    print(f"║  Web UI  →  http://localhost:{WEB_PORT}          ║")
    print("╚══════════════════════════════════════════╝")
    print("\n  Open the link above in your browser to control the bot\n")

    socketio.run(flask_app, host="0.0.0.0", port=WEB_PORT, debug=False)
