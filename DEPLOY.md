# 🎵 PuroMusicBot — Cloud Deployment Guide

The bot runs as a **Python server** (Flask + Socket.IO + Discord.py).  
It cannot run on static hosts (GitHub Pages, Netlify, etc.) — it needs a real server.  
The options below are **free or very cheap** and work with the files in this zip.

---

## ✅ Option A — Railway (Recommended, Free tier)

1. Go to [railway.app](https://railway.app) and sign up (free)
2. Click **New Project → Deploy from GitHub repo**  
   *(or use "Deploy from local" and upload this folder)*
3. In the Railway project settings, go to **Variables** and add:
   ```
   DISCORD_TOKEN = your_bot_token_here
   ```
4. Railway auto-detects `nixpacks.toml` and installs ffmpeg + Python deps
5. Click **Deploy** — your bot gets a public URL like `https://puro-music-bot.up.railway.app`
6. Open that URL in your browser to see the web dashboard

**Free tier:** 500 hours/month (enough for ~20 days continuous, or use a paid plan for 24/7)

---

## ✅ Option B — Render.com (Free tier, sleeps after inactivity)

1. Go to [render.com](https://render.com) and sign up
2. Click **New → Web Service**
3. Upload this folder or connect a GitHub repo
4. Render reads `render.yaml` automatically
5. Add environment variable: `DISCORD_TOKEN = your_token`
6. Click **Create Web Service**

**Note:** Free tier sleeps after 15 min of inactivity (web requests wake it, but the bot will disconnect from Discord while sleeping). Upgrade to Starter ($7/month) for always-on.

---

## ✅ Option C — Run Locally (Already Works)

```bash
pip install -r requirements.txt
# Make sure ffmpeg is installed: https://ffmpeg.org
python bot.py
# Open http://localhost:5000
```

---

## 🔑 Getting Your Bot Token

1. Go to [discord.com/developers/applications](https://discord.com/developers/applications)
2. Select your app → **Bot** tab → **Reset Token** → copy it
3. Set it as the `DISCORD_TOKEN` environment variable (don't hardcode it!)

---

## 📁 Files in this package

| File | Purpose |
|------|---------|
| `bot.py` | Main Python bot (Discord + Flask + Socket.IO) |
| `puromusicbot.html` | Web dashboard UI |
| `requirements.txt` | Python dependencies |
| `Procfile` | Start command for Railway/Heroku |
| `nixpacks.toml` | Railway build config (installs ffmpeg) |
| `render.yaml` | Render.com deploy config |

---

## ⚠️ Security Note

The `bot.py` file currently has a hardcoded token. **Before sharing your code publicly (GitHub etc.), set `DISCORD_TOKEN` as an environment variable and remove it from the file.** The file is already set up to read from `os.environ.get("DISCORD_TOKEN")` first.
