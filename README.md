# 🎵 Discord Music Bot

A Discord music bot that plays audio from YouTube with queue support.

---

## Commands

| Command | Description |
|---|---|
| `!play <URL or song name>` | Play a song or add it to the queue |
| `!skip` | Skip the current track |
| `!stop` | Stop playback, clear queue, and leave the channel |
| `!queue` | Show the current queue |
| `!pause` | Pause the current track |
| `!resume` | Resume a paused track |

---

## Setup & Installation

### 1. Install Python 3.10+
Download from https://python.org if you don't have it.

### 2. Install FFmpeg (REQUIRED for audio)

**Windows:**
1. Download FFmpeg from https://ffmpeg.org/download.html  
   → Use the "Windows builds by BtbN" link → download `ffmpeg-master-latest-win64-gpl.zip`
2. Extract it and copy `ffmpeg.exe`, `ffprobe.exe`, `ffplay.exe` into the same folder as `bot.py`  
   **OR** add the `bin/` folder to your system PATH.

**macOS:**
```bash
brew install ffmpeg
```

**Linux (Ubuntu/Debian):**
```bash
sudo apt install ffmpeg
```

### 3. Install Python dependencies

Open a terminal in the bot folder and run:

```bash
pip install -r requirements.txt
```

### 4. Enable Discord Bot Permissions

In the [Discord Developer Portal](https://discord.com/developers/applications):
1. Go to your app → **Bot** tab
2. Enable **Message Content Intent** (under Privileged Gateway Intents)
3. Go to **OAuth2 → URL Generator**, select:
   - Scopes: `bot`
   - Bot Permissions: `Connect`, `Speak`, `Send Messages`, `Read Message History`
4. Use the generated URL to invite the bot to your server.

### 5. Run the bot

```bash
python bot.py
```

You should see:
```
✅  Logged in as YourBot#1234 (ID: ...)
```

---

## Usage Examples

```
!play https://www.youtube.com/watch?v=dQw4w9WgXcQ
!play never gonna give you up
!play lofi hip hop radio
!skip
!stop
```

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `ffmpeg not found` | Make sure FFmpeg is installed and in PATH (see step 2) |
| `PyNaCl not installed` | Run `pip install PyNaCl` |
| Bot joins but no audio | Check that FFmpeg is working: run `ffmpeg -version` in terminal |
| `Message Content Intent` error | Enable it in Discord Developer Portal → Bot → Privileged Intents |
