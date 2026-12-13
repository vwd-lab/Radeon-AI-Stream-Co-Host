import functools
import json
import re
import ssl
import threading
import time
import urllib.request
import queue
from irc import client as irc_client
from irc import connection as irc_connection
from rich import print

import config
from input.chat_listener import ChatListener, safe_ambient


def validate_oauth_token(token):
    """Check the token with Twitch before trying to use it.

    A revoked or truncated token is still a plausible-looking string, so IRC
    just reports "Login authentication failed" and the bot silently reads no
    chat. Validating up front turns that into a specific, actionable message.
    Returns (ok, info_or_reason).
    """
    raw = (token or "").strip().strip('"')
    if not raw:
        return False, "TWITCH_OAUTH_TOKEN is empty in .env"
    bare = raw[6:] if raw.lower().startswith("oauth:") else raw
    # Token length is NOT fixed - observed 30 and 31 char tokens in the wild -
    # so only flag something far too short to be real. Twitch's own validate
    # endpoint is the authority; this is just a fast, clear hint.
    if len(bare) < 20:
        return False, (f"token is {len(bare)} chars - far too short to be a "
                       f"real token, this looks like a partial paste")
    try:
        req = urllib.request.Request(
            "https://id.twitch.tv/oauth2/validate",
            headers={"Authorization": f"OAuth {bare}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            info = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return False, (f"token rejected by Twitch ({type(e).__name__}) - "
                       f"it is expired, revoked, or from another app")
    return True, info


class TwitchChatListener(ChatListener):
    def __init__(self, bot_name, channel, oauth_token, command_prefix="!ask", mention_name=None,
                 message_queue=None, on_ambient=None):
        super().__init__()
        self.bot_name = bot_name.lower()
        self.mention_name = (mention_name or bot_name).lower()
        self.channel = channel.lower()
        self.oauth_token = oauth_token
        self.command_prefix = command_prefix.lower()
        self.message_queue = message_queue or queue.Queue()
        self.on_ambient = on_ambient
        self.reactor = irc_client.Reactor()
        self.server = None
        self._thread = None
        # Twitch allows short bursts but throttles beyond ~1 msg / 1.5s and
        # refuses duplicates within 30s.
        self.MIN_SEND_INTERVAL = 1.5
        self._last_send = 0.0
        self._last_text = ""

    @staticmethod
    def _tag_dict(event):
        tags = getattr(event, "tags", None) or []
        return {t.get("key"): t.get("value") for t in tags if t.get("key")}

    def _on_connect(self, connection, event):
        self._welcomed = True
        self._attempt = 0
        connection.join(f"#{self.channel}")
        print(f"[green]Connected to Twitch chat: #{self.channel} (encrypted)")

    def _on_usernotice(self, connection, event):
        tags = self._tag_dict(event)
        msg_id = tags.get("msg-id")
        # Twitch sends USERNOTICE from the server (source.nick == "tmi.twitch.tv"),
        # not the user, so the real login only exists in the tags. Reading nick
        # here used to record raids and watch-streaks against the IRC hostname.
        username = (tags.get("login") or tags.get("display-name") or "").strip().lower()
        if not username:
            nick = (event.source.nick or "").strip().lower() if event.source else ""
            username = "" if nick == "tmi.twitch.tv" else nick
        if not username or username in config.IGNORED_USERS:
            return

        if msg_id == "raid":
            display = (tags.get("msg-param-displayName") or username or "a streamer").strip()
            try:
                party = int(tags.get("msg-param-viewerCount") or 0)
            except (TypeError, ValueError):
                party = 0
            print(f"[magenta][Twitch] RAID from {display} with {party} viewers")
            self.message_queue.put(("raid", "", username, party, display))
            return

        if msg_id == "viewermilestone" and tags.get("msg-param-category") == "watch-streak":
            try:
                count = int(tags.get("msg-param-value") or 0)
            except (TypeError, ValueError):
                count = 0
            display = (tags.get("display-name") or username or "viewer").strip()
            print(f"[magenta][Twitch] Watch streak by {username}: {count}")
            self.message_queue.put(("streak", "", username, count, display))
            return

    def _on_pubmsg(self, connection, event):
        username = event.source.nick.lower()
        message = event.arguments[0].strip()

        if username == self.bot_name:
            return

        if username in config.IGNORED_USERS:
            return

        if self.on_ambient:
            safe_ambient(self.on_ambient, username, message)

        if message.lower().startswith(self.command_prefix + " "):
            user_msg = message[len(self.command_prefix) + 1:].strip()
            if user_msg:
                formatted = f"[Twitch viewer '{username}' asks]: {user_msg}"
                print(f"[magenta][Twitch] {username}: {message}")
                self.message_queue.put(("chat", formatted, username))
                return

        if self.mention_name in message.lower():
            cleaned = re.sub(re.escape(self.mention_name), "", message, flags=re.IGNORECASE).strip()
            if cleaned:
                formatted = f"[Twitch viewer '{username}' says]: {cleaned}"
                print(f"[magenta][Twitch] {username}: {message}")
                self.message_queue.put(("chat", formatted, username))
                return

    # Twitch chat over TLS (port 6697), so the OAuth token isn't sent as plain
    # text; the old port 6667 is unencrypted.
    IRC_HOST = "irc.chat.twitch.tv"
    IRC_PORT = 6697
    # Seconds to wait before each reconnect attempt; the last one repeats.
    RECONNECT_DELAYS = (2, 5, 10, 30, 60)
    # Send a PING this often; if nothing at all has come back for STALE_AFTER_S
    # the connection is dead without having closed (Wi-Fi drop, sleep), so
    # hang up and reconnect.
    KEEPALIVE_S = 60
    STALE_AFTER_S = 150

    def start(self):
        self._running = True
        self._welcomed = False
        self._auth_failed = False
        self._attempt = 0
        self._last_rx = time.monotonic()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        print("[green]Twitch chat listener started in background thread.")

    def is_connected(self):
        """True only while actually logged in to Twitch chat (for the
        dashboard and for send())."""
        server = self.server
        return bool(getattr(self, "_welcomed", False) and server is not None
                    and server.is_connected())

    def _run(self):
        # Fail loudly and specifically here, rather than as an opaque IRC
        # "Login authentication failed" once the reactor is already running.
        try:
            ok, info = validate_oauth_token(self.oauth_token)
        except Exception as e:
            ok, info = False, f"could not check the token ({type(e).__name__})"
        if not ok:
            print(f"[red]Twitch chat NOT starting: {info}")
            print("[red]  Re-authorize: Twitch -> Settings -> Connections, "
                  "or re-run the implicit-flow URL for your app.")
            print("[red]  Log in as the bot account "
                  f"'{self.bot_name}' and copy the new 31-char token "
                  "into TWITCH_OAUTH_TOKEN in .env")
            self._running = False
            return
        login = info.get("login", "?")
        if login and login.lower() != self.bot_name.lower():
            print(f"[yellow]Twitch token belongs to '{login}' but "
                  f"TWITCH_BOT_NICK is '{self.bot_name}' - IRC will reject "
                  f"this. They must match.")
        else:
            print(f"[green]Twitch token valid for '{login}' "
                  f"({', '.join(info.get('scopes') or []) or 'no scopes'})")

        self.server = self.reactor.server()
        # Handlers are registered once; they stay through every reconnect.
        self.reactor.add_global_handler("welcome", self._on_connect)
        self.reactor.add_global_handler("pubmsg", self._on_pubmsg)
        self.reactor.add_global_handler("usernotice", self._on_usernotice)
        self.reactor.add_global_handler("disconnect", self._on_disconnect)
        self.reactor.add_global_handler("reconnect", self._on_twitch_reconnect)
        self.reactor.add_global_handler("privnotice", self._on_notice)
        self.reactor.add_global_handler("all_raw_messages", self._on_any_line, -50)
        self.reactor.scheduler.execute_every(self.KEEPALIVE_S, self._keepalive)
        self._connect()

        # The reactor keeps running while disconnected, so scheduled
        # reconnects still fire. One bad message must not end Twitch chat for
        # the rest of the stream, so errors are reported and the loop goes on.
        while self._running:
            try:
                self.reactor.process_once(0.2)
            except Exception as e:
                print(f"[red]Twitch chat error (carrying on): {type(e).__name__}: {e}")
                if not self.is_connected():
                    self._schedule_reconnect()

    def _connect(self):
        """One connection attempt; on failure another one is scheduled."""
        self._reconnect_pending = False
        if not self._running or self._auth_failed:
            return
        token = self.oauth_token.strip()
        if not token.lower().startswith("oauth:"):
            token = f"oauth:{token}"
        context = ssl.create_default_context()
        factory = irc_connection.Factory(
            wrapper=functools.partial(context.wrap_socket, server_hostname=self.IRC_HOST))
        try:
            self._welcomed = False
            self._last_rx = time.monotonic()
            self.server.connect(self.IRC_HOST, self.IRC_PORT, self.bot_name,
                                password=token, connect_factory=factory)
            self.server.cap("REQ", "twitch.tv/tags", "twitch.tv/commands")
        except Exception as e:
            print(f"[yellow]Twitch chat: could not connect ({type(e).__name__}: {e}).")
            self._schedule_reconnect()

    def _schedule_reconnect(self):
        if not self._running or self._auth_failed or getattr(self, "_reconnect_pending", False):
            return
        delay = self.RECONNECT_DELAYS[min(self._attempt, len(self.RECONNECT_DELAYS) - 1)]
        self._attempt += 1
        self._reconnect_pending = True
        print(f"[yellow]Twitch chat: reconnecting in {delay}s (attempt {self._attempt})...")
        self.reactor.scheduler.execute_after(delay, self._connect)

    def _on_disconnect(self, connection, event):
        was_in = self._welcomed
        self._welcomed = False
        if not self._running or self._auth_failed:
            return
        if was_in:
            print("[yellow]Twitch chat: connection lost.")
        self._schedule_reconnect()

    def _on_twitch_reconnect(self, connection, event):
        # Twitch sends RECONNECT before restarting a chat server.
        print("[yellow]Twitch chat: Twitch asked us to reconnect.")
        connection.disconnect("Reconnecting")

    def _on_notice(self, connection, event):
        text = " ".join(event.arguments or []).lower()
        if "login authentication failed" in text or "improperly formatted auth" in text:
            self._auth_failed = True
            print("[red]Twitch chat: Twitch refused the login (token expired or "
                  "revoked?). Not retrying - get a new TWITCH_OAUTH_TOKEN and "
                  "restart the bot.")

    def _on_any_line(self, connection, event):
        self._last_rx = time.monotonic()

    def _keepalive(self):
        try:
            if not self.is_connected():
                return
            if time.monotonic() - self._last_rx > self.STALE_AFTER_S:
                print("[yellow]Twitch chat: no response from Twitch - reconnecting.")
                self.server.disconnect("No response")
                return
            self.server.ping("tmi.twitch.tv")
        except Exception:
            pass        # a failed ping shows up as a disconnect instead

    def stop(self):
        self._running = False
        if self.server:
            try:
                self.server.disconnect()
            except Exception:
                pass

    def send(self, text):
        """Post a reply to the channel. Returns True if it went out.

        One Twitch account can be shared by several bots, so the body is
        prefixed with TWITCH_REPLY_PREFIX to say which one is speaking.

        Twitch rejects duplicate messages inside a 30s window and throttles
        bursts, so identical consecutive replies are skipped rather than sent
        and retried.
        """
        clean = " ".join((text or "").split()).strip()
        if not clean:
            return False
        name = (getattr(config, "TWITCH_REPLY_PREFIX", "") or "").strip()
        body = f"{name} - {clean}" if name else clean
        if not self.is_connected():
            print("[red]Twitch send skipped: not connected to Twitch chat right now")
            return False
        if body == self._last_text and (time.time() - self._last_send) < 30:
            print("[yellow]Twitch send skipped: identical message within 30s")
            return False
        gap = time.time() - self._last_send
        if gap < self.MIN_SEND_INTERVAL:
            time.sleep(self.MIN_SEND_INTERVAL - gap)
        try:
            self.server.privmsg(f"#{self.channel}", body[:500])
            self._last_send = time.time()
            self._last_text = body
            label = name or "Bot"
            print(f"[bold green]{label}:[/bold green] {clean}")
            return True
        except Exception as e:
            print(f"[red]Twitch send failed: {type(e).__name__}: {str(e)[:120]}")
            return False

