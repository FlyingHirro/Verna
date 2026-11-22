> Documento detalhado preservado da organização anterior. Pode conter nomes,
> limites e resultados históricos. O guia mantido para o modelo é
> [VERNA.md](../../VERNA.md); confira o código atual antes de alterar comportamento.

# Discord integration

Verna can receive a direct bot mention, process it through `VernaCore` and its
normal inference/tool loop, then reply to the same message. This is an optional
service started and stopped with the desktop application. It is disabled by default.

## Setup

1. In Verna's Python environment, install `python -m pip install -r requirements-discord.txt`.
2. Create an application and bot at https://discord.com/developers/applications.
   Use a bot token, not a personal Discord account token.
3. Install the bot in your server with the `bot` OAuth2 scope. Grant View Channel,
   Send Messages, and Read Message History for replies. In threads, also grant
   Send Messages in Threads and ensure the bot can access the thread.
4. Set environment variables for the process launching Verna:

```powershell
$env:VERNA_DISCORD_ENABLED = '1'
# Obtain the token from your secret store; do not commit it or paste it into a chat.
$discordSecret = Read-Host 'Bot token' -AsSecureString
$env:DISCORD_BOT_TOKEN = [System.Net.NetworkCredential]::new('', $discordSecret).Password
# Launch Verna from this same PowerShell session using your normal launch command.
```

Restart Verna after installing or changing configuration. A running instance will
not inherit environment changes from another terminal. Do not store a token in
project references or instructions. An `.env` file is not automatically loaded
by this integration. Stop Verna or unset `VERNA_DISCORD_ENABLED` and restart to disable it.

Mention the actual bot: `@Verna explain this code`. Empty prompts, bot messages,
DMs and role/everyone mentions are ignored. Any human user can mention the bot
in a server where it is installed. Discord's own channel permissions determine
where the bot can receive messages and reply, including accessible threads.
No user, server or channel ID environment variables are required.

## Intents and permissions

Only Guilds and Guild Messages gateway intents are requested. The privileged
Message Content intent is unnecessary for direct mentions: Discord provides
message content when the bot is mentioned. Member and presence intents are not
requested. See the official [Gateway documentation](https://github.com/discord/discord-api-docs/blob/main/developers/events/gateway.mdx)
and [discord.py API](https://discordpy.readthedocs.io/en/stable/api.html).

## Isolation and tools

Discord histories are keyed by server, channel/thread and author. The last 40
user/assistant messages are retained per key in `.runtime/discord/history.sqlite3`,
separately from personal chats. Histories survive restart. Delete this database
while Verna is closed to clear them. Replies in a server channel remain visible
to people who can access that channel. Attachments and surrounding channel
history are not automatically read.

Each model turn includes the current author's Discord user ID, username, global
name, server display name, server ID and channel ID from the incoming event.
Verna is instructed to distinguish speakers by their stable user ID and not assume
everyone is Hiro. Names are changeable labels, not proof of real-world identity
or ownership. Current names are refreshed for each message; identity metadata is
provided separately from the user's text and other users' histories stay isolated.

The default tool list is `web_search,fetch_page,get_weather,calculate,text_utils,time_flow`.
Override it locally with comma-separated `DISCORD_ALLOWED_TOOLS`; an empty value
disables all tools. This is a host configuration, never a setting remote users
can change. The core enforces the list before resource inspection and dispatch.
Automatic personal-memory and cross-chat retrieval are disabled. Actions requiring
confirmation are declined; no approval UI or remote approval is provided.
Adding local-file, memory, execution or delegation tools intentionally grants
remote users their corresponding access, so keep the default list unless needed.

A single worker serializes requests with a queue of 16. Each turn has a cooperative
10-minute deadline and receives cancellation on shutdown. The existing runtime's
cooperative cancellation limits also apply here. Duplicate message events are
ignored for the last 1,000 accepted message IDs within a service session. Replies
are split below Discord's length limit and all outgoing mentions are suppressed.
Discord.py handles rate limits and gateway reconnection. Connection and delivery
status is available through the existing runtime service status API.

Normal window closure stops admission, sends invisible (offline) presence, and
waits for the Discord connection to close before the window disappears. Presence
and connection closure have bounded timeouts; closing the connection is still
attempted if the presence update fails. App exit also runs service cleanup in a
`finally` block. A forced process kill or lost network cannot send a final update;
Discord may continue showing the previous presence until its session expires.

## Verification

Run `python -m unittest discover -s tests -p test_discord_service.py`.
Tests use synthetic Discord events and fake inference; they do not connect to
Discord or run a real model. To validate live, configure your own bot, restart
Verna and mention it in a channel it can access. Verify the reply and that
messages without a direct mention are ignored.
