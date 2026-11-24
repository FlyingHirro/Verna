---
description: Use when Hiro asks about or sets up Verna's integrations: Discord bot, Android remote app, Gmail, Spotify, Blender, FFmpeg or web search (SearXNG).
when: discord, android, celular, verna remote, gmail, spotify, blender, searxng, ffmpeg
---
# Verna integrations

Search: DuckDuckGo/SearXNG/Wikipedia fallback. SearXNG uses settings.example.yml
copied to ignored settings.yml with private key. Gmail uses OAuth Desktop files in
the data directory or explicit paths, authorizing in browser. Spotify uses PKCE,
SPOTIPY_CLIENT_ID and exact SPOTIPY_REDIRECT_URI (normally
http://127.0.0.1:8888/callback), no client secret; spotify_pkce_token.json stays
local. Check devices/playback_verified, not API acceptance. Inspect tools/spotify.py
before changing desktop album+offset playback. Blender/FFmpeg/browser can use
VERNA_BLENDER_PATH/VERNA_FFMPEG/VERNA_BROWSER_EXE. Tool presence does not prove
accounts/apps are configured.

Discord: optional/off by default; install requirements-discord.txt, set
VERNA_DISCORD_ENABLED=1 and DISCORD_BOT_TOKEN in the launcher, restart (.env not
loaded). Use bot OAuth scope/token and channel view/send/history/thread permissions.
Any human directly mentioning the actual bot in an accessible server channel can
use it; bots/DMs/empty/role/everyone mentions are ignored. Guilds/Guild Messages
intents suffice, without privileged Message Content. Histories isolate server/
channel-or-thread/author in .runtime/discord/history.sqlite3. Stable author IDs
identify speakers, not names or assumed Hiro identity. Personal memory/cross-chat
retrieval is off. Host DISCORD_ALLOWED_TOOLS defaults to
web_search,fetch_page,get_weather,calculate,text_utils,time_flow (empty disables).
Remote users cannot change it; confirmation-required actions are declined.
Shutdown attempts offline/close; force kills/network loss can leave stale presence.
Live delivery needs separate verification.

Android 8+ Verna Remote controls the running PC; models/tools/data remain there.
Enable Settings > Android, install available output/android debug APK, enter LAN/
VPN address/key (normally HTTP port8765). Trusted network/private VPN only; access
is session-only and key revocation invalidates clients. Secret: ignored
.runtime/mobile.json, encrypted Android Keystore. Supports chat/streaming/autonomous/
interrupt, confirmations, model selection, reconnect, conversation management,
project selection, tasks, attachments, file previews, PC screen capture and voice
transcription. It can display inference information from the PC.
The desktop Changes panel handles file restoration. Model downloads and
background notifications are outside Verna Remote. Build android/ with JDK21,
SDK36/build-tools36.0.0:
.\gradlew.bat assembleDebug lintDebug; APK at
android/app/build/outputs/apk/debug/app-debug.apk. Check current Gradle versions;
phone/network behavior needs real-device validation.
