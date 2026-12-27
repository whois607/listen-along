#!/usr/bin/env python3
"""
Listen Along for Spotify (built on top of spotify_monitor)
----------------------------------------------------------
Pick a friend from your normal Spotify friend activity and your Spotify plays
what they play. Friends don't install or log in to anything.

  * Friend starts a new song   -> you get that song from the top.
  * Friend stops listening     -> your music is left alone (or gets their last song, if you choose that).

Control it from a web page: on the PC, or on your phone's browser (same Wi-Fi).
Playback can go to ANY of your Spotify devices, including your Android phone.

Setup:
    pip install spotify_monitor
    spotify_monitor --import-browser-cookie --browser firefox   (or: spotify_monitor --set-sp-dc)
    python listen_along.py

Options:
    python listen_along.py --local      only reachable from this device (no phone access)
    python listen_along.py --port 9000  different port
"""

import json
import os
import platform
import re
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    import spotify_monitor as sm
except ImportError:
    sys.exit("spotify_monitor isn't installed. Run:  pip install spotify_monitor")

try:
    from dotenv import load_dotenv
except ImportError:  # spotify_monitor depends on python-dotenv, so this is just a fallback
    load_dotenv = None

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))
import spotify_sidebar  # noqa: E402
from spotify_sidebar import Account, SpotifyError, load_client_id  # noqa: E402  (shared helpers)

_plain_http = spotify_sidebar.http


def http(method, url, **kw):
    """Spotify answers some playback commands (pause, queue...) with text that isn't JSON. They worked, so that isn't
    an error. Patched from here because an update only replaces this file, not spotify_sidebar.py."""
    try:
        return _plain_http(method, url, **kw)
    except json.JSONDecodeError:
        if method != "GET" and "/me/player" in url:
            return 200, None
        raise


spotify_sidebar.http = http

# Playback + saving friends' songs to playlists
spotify_sidebar.SCOPES_ME = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
                             "playlist-read-private playlist-modify-private playlist-modify-public")

VERSION = "2.5.2"
WHATS_NEW = [
    "Restarting or updating while you're paused no longer starts music on you, and song endings aren't cut off even when you're 15 seconds behind.",
    "Fixed a cause of missed song changes and songs left in your queue: Spotify's odd replies to pause and queue were mistaken for failures.",
    "Save the Debug log as a file: open Debug log and tap Save log to Downloads. It includes a summary and the full log.",
    "The Debug log now lists which kinds of data Spotify sends (names of fields only, never what's in them), to see what else Listen Along could use.",
    "Friends listening in a Spotify Jam now show as 'In a Spotify Jam'.",
    "'Somewhere else in Spotify' is gone: more kinds of source are named, and any that still aren't show their type and go in the Debug log.",
    "Fixes: smoother song changes (no restarts, no chopped endings, no stray songs in between), and song changes that got lost are sent again.",
    "Your queue is left alone. When a friend goes offline nothing is queued unless you choose it in Listen along settings, and pausing your own music never swaps it for theirs. 'Queue and skip' is gone.",
    "Songs reliably reach your friends' playlists: anything that can't be saved right away is kept and saved later, even after a restart.",
    "Where a friend is playing from now shows far more often, and slow lookups no longer delay song changes.",
    "Friend profiles: tap a friend's name to see their last played songs, what they played them from, and their "
    "public playlists. New playlists get a New badge until you tick them off.",
    'New chart in Listening stats: what everyone plays from (playlists, albums, single songs, Spotify mixes, Liked Songs), compared side by side. It fills in from now on.',
    "Pin friends: tap the pin in the top right of a friend's card to keep them at the top.",
    "Single songs now say 'Single song' instead of a long Spotify code.",
]
API = "https://api.spotify.com/v1"
# The installable app page (GitHub Pages). Change this if you fork the project.
SHELL_URL = "https://whois607.github.io/listen-along/"
POLL_SECONDS = 8
DEFAULT_PORT = 8777

# --------------------------------------------------------------------------- #
# Friend activity via spotify_monitor (cookie login, no friend setup)
# --------------------------------------------------------------------------- #
sm.TOKEN_SOURCE = "cookie"
sm.FRIEND_ACTIVITY_BACKEND = "listening_activity"   # live backend: includes isPlaying
sm.USER_AGENT = sm.get_random_user_agent()

# spotify_monitor guards some requests with a POSIX alarm signal, which Python only allows on the
# main thread. Our polling runs in a background thread, so skip the alarm there (requests still
# have their own network timeouts). Fixes "signal only works in main thread" after the token expires.
_orig_alarm = sm._start_timeout_alarm
def _thread_safe_alarm(timeout):
    if threading.current_thread() is threading.main_thread():
        return _orig_alarm(timeout)
    return None
sm._start_timeout_alarm = _thread_safe_alarm


def load_cookie():
    if load_dotenv:
        for p in (Path.cwd() / ".env", APP_DIR / ".env", Path.home() / ".env"):
            if p.exists():
                load_dotenv(p, override=False)
    cookie = os.environ.get("SP_DC_COOKIE", "").strip()
    if not cookie or cookie == "your_sp_dc_cookie_value":
        sys.exit("No Spotify login found. In this folder run:\n"
                 "  spotify_monitor --import-browser-cookie --browser firefox\n"
                 "or\n  spotify_monitor --set-sp-dc")
    return cookie


LOADING = "Song info loading..."


class Background:
    """Runs slow lookups off the main loop, one at a time per key and a few at once."""
    def __init__(self, at_once=4):
        self.busy, self.lock, self.slots = set(), threading.Lock(), threading.Semaphore(at_once)

    def run(self, key, fn):
        """Start fn unless the same job is still running. Returns an Event set when it finishes, or None."""
        with self.lock:
            if key in self.busy:
                return None
            self.busy.add(key)
        done = threading.Event()

        def work():
            try:
                with self.slots:
                    fn()
            except Exception:
                pass   # every job reports or retries its own failures
            finally:
                with self.lock:
                    self.busy.discard(key)
                done.set()
        threading.Thread(target=work, daemon=True).start()
        return done


class Feed:
    FIRST_WAIT = 5.0    # the same for the first check, so songs have names from the start
    LOOKUP_WAIT = 1.0   # seconds a check may wait for new song details; after that they show up when ready

    def __init__(self, cookie):
        self.cookie = cookie
        self.bg = Background()
        self.contexts = {}         # (context uri, friend uri) -> what context_info found
        self.last_ctx = {}         # friend uri -> (track uri, context uri)
        self.unknown, self.log = set(), None   # source types we couldn't name, and where to report them
        self.name_tried = {}       # friend uri -> when we last looked up their name
        self.names = {}            # user uri -> display name (from buddylist)
        self.names_at = 0.0
        self.tracks = {}           # track uri -> {"title","artist","duration_ms"}

    # What the friend feed is known to send and the app already uses
    USED = {"entities[].userEntity.uri", "entities[].followEntity.uri"} | {
        f"entities[].{who}.activity.{x}" for who in ("userEntity", "followEntity")
        for x in ("entityUri", "timestamp", "isPlaying", "contextUri")}

    def report_fields(self, log):
        """List the fields the friend feed sends in the debug log, once each: names and types only, never what's in them."""
        found = set()

        def hook(reply, *a, **k):
            try:
                if reply.url.split("?")[0] != sm.SPOTIFY_LISTENING_ACTIVITY_URL or reply.status_code != 200:
                    return
                fields = {}
                self._fields(reply.json(), "", fields)
                fresh = {n: t for n, t in sorted(fields.items()) if n not in found}
                new = [f"{n} ({t})" for n, t in fresh.items() if n not in self.USED]
                used = [n.rsplit(".", 1)[-1] for n in fresh if n in self.USED]
                found.update(fields)
                if used:
                    log(f"Spotify's friend feed sends, already used: {', '.join(dict.fromkeys(used))}"
                        + ("" if new else ". Nothing else."))
                if new:
                    log(f"Spotify's friend feed sends, not used: {', '.join(new[:60])}")
            except Exception:
                pass   # only a curiosity: never get in the way of the reply itself
        sm.SESSION.hooks["response"] = [hook]

    def _fields(self, x, path, out, depth=0):
        if isinstance(x, dict) and depth < 12:
            people = {u.split(":")[-1] for u in list(self.names)} | set(list(self.names.values()))
            for k, v in x.items():   # some replies use ids or usernames as field names
                plain = re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_-]{0,39}", k) and k not in people and not re.search(r"\d{3}", k)
                self._fields(v, f"{path}.{k if plain else '(id)'}".lstrip("."), out, depth + 1)
        elif isinstance(x, list) and x and depth < 12:
            for v in x[:50]:
                self._fields(v, path + "[]", out, depth + 1)
        elif path:
            kind = {bool: "yes/no", int: "number", float: "number", str: "text", list: "list", dict: "group"}.get(type(x), "empty")
            if out.get(path) in (None, "empty"):
                out[path] = kind

    def token(self):
        return sm.spotify_get_access_token_from_sp_dc(self.cookie)

    def public_playlists(self, friend_uri):
        """Playlists shown on a friend's public Spotify profile (their own, and other people's they saved)."""
        from urllib.parse import quote
        tok = self.token()
        headers = {"Authorization": f"Bearer {tok}", "User-Agent": sm.USER_AGENT}
        if getattr(sm, "SP_CACHED_CLIENT_ID", None):
            headers["Client-Id"] = sm.SP_CACHED_CLIENT_ID
        for limit in (200, 50):   # 50 is known to work; ask for more first
            r = sm.SESSION.get("https://spclient.wg.spotify.com/user-profile-view/v3/profile/"
                               + quote(friend_uri.split(":")[-1], safe=""),
                               params={"playlist_limit": limit, "artist_limit": 0, "episode_limit": 0,
                                       "market": "from_token"},
                               headers=headers, timeout=15, allow_redirects=False)
            if r.status_code != 400:
                break
        r.raise_for_status()
        out = []
        for x in r.json().get("public_playlists") or []:
            uri = x.get("uri") or ""
            if not re.fullmatch(r"spotify:playlist:[A-Za-z0-9]+", uri):
                continue
            own = x.get("owner_uri") == friend_uri
            out.append({"uri": uri, "name": x.get("name") or "Untitled playlist", "own": own,
                        "by": "" if own else (x.get("owner_name") or "")})
        return out

    def _refresh_names(self, tok):
        if time.time() - self.names_at < 600:
            return
        self.names_at = time.time()
        try:
            j = sm.spotify_get_friends_json(tok, backend="buddylist")
            for f in j.get("friends", []):
                u = f.get("user") or {}
                if u.get("uri") and u.get("name"):
                    self.names[u["uri"]] = u["name"]
        except Exception:
            pass  # names are cosmetic; fall back to user IDs

    def track_info(self, tok, uri):
        cached = self.tracks.get(uri)
        if cached and not self._stale(cached):
            return cached
        try:
            i = sm.spotify_get_track_info(tok, uri)
            artists = ", ".join(i.get("sp_artists", {}).values()) or i.get("sp_artist_name") or ""
            self.tracks[uri] = {"title": i.get("sp_track_name") or "Unknown song", "artist": artists,
                                "duration_ms": (i.get("sp_track_duration") or 0) * 1000,
                                "album_uri": i.get("sp_album_uri"), "album_name": i.get("sp_album_name"),
                                "ok": True, "at": time.time()}
        except Exception:
            if getattr(self, "fallback", None):
                try:
                    self.tracks[uri] = dict(self.fallback(uri), ok=True, at=time.time())
                    return self.tracks[uri]
                except Exception:
                    pass
            # Try again soon; show a placeholder meanwhile
            self.tracks[uri] = {"title": LOADING, "artist": "", "duration_ms": 0, "ok": False,
                                "at": time.time(), "tries": (cached or {}).get("tries", 0) + 1}
        return self.tracks[uri]

    @staticmethod
    def _stale(hit):
        """A failed lookup is tried again after 30s, then less and less often (5 minutes at most)."""
        return not hit.get("ok", True) and time.time() - hit["at"] >= min(300, 30 * 2 ** (hit.get("tries", 1) - 1))

    @staticmethod
    def _service_name(kind, uri, tok):
        try:
            return (sm.spotify_activity_metadata(kind, uri, tok) or "") if tok else ""
        except Exception:
            return ""

    def context_info(self, ctx, friend_uri, info, tok=None, track_uri=None):
        """What they're playing from: {"kind", "name", "url"} (url only if you can open it too)."""
        if not ctx:
            return None
        ctx = re.sub(r"^spotify:user:[^:]+:playlist:", "spotify:playlist:", ctx)
        if ":track:" in ctx:   # no playlist or album behind it: they picked one song (or its radio)
            same = ctx.rsplit(":", 1)[-1] == str(track_uri or "").rsplit(":", 1)[-1]
            radio = ctx.startswith("spotify:station:")
            return {"kind": "Song radio" if radio else "Single song" if same or not track_uri
                    else "Started from a single song", "name": "", "url": None, "ok": True, "at": time.time()}
        key = (ctx, friend_uri)
        hit = self.contexts.get(key)
        if hit and not self._stale(hit):
            return hit
        parts = ctx.split(":")
        kind_word, cid = (parts[1] if len(parts) > 2 else ""), parts[-1]
        out = {**self._source_label(ctx), "url": None, "ok": True, "at": time.time(),
               "tries": (hit or {}).get("tries", 0) + 1}
        if kind_word in ("album", "playlist", "artist"):
            out["url"] = f"https://open.spotify.com/{kind_word}/{cid}"
        official = getattr(self, "official_get", None)
        # Each lookup below can fail by itself: whatever the others found is still shown.
        if kind_word == "album":
            name = (info.get("album_name") if info.get("album_uri") == ctx else "") or self._service_name("album", ctx, tok)
            if not name and official:
                try:
                    name = official(f"/albums/{cid}").get("name")
                except Exception:
                    pass
            out.update(name=name or "", ok=bool(name))
        elif kind_word == "artist":
            name = self._service_name("artist", ctx, tok)
            out.update(name=name, ok=bool(name))
        elif kind_word == "playlist":
            # Spotify's playlist service also knows personal lists such as Liked Songs
            svc_name = self._service_name("playlist", ctx, tok)
            if svc_name.strip().lower() in ("liked songs", "your liked songs", "songs you like"):
                out.update(kind="Their Liked Songs", url=None)
                self.contexts[key] = out
                return out
            meta = {}
            try:
                meta = sm.spotify_get_playlist_info_web(ctx) or {}
            except Exception:
                if official:
                    try:
                        d = official(f"/playlists/{cid}?fields=name,owner(id,display_name)")
                        meta = {"sp_playlist_name": d.get("name"),
                                "sp_playlist_owner": (d.get("owner") or {}).get("display_name"),
                                "sp_playlist_owner_uri": "spotify:user:" + (d.get("owner") or {}).get("id", "")}
                    except Exception:
                        pass
            name = meta.get("sp_playlist_name") or svc_name
            owner_uri, owner = meta.get("sp_playlist_owner_uri") or "", meta.get("sp_playlist_owner") or ""
            out.update(name=name, ok=bool(name))
            if cid.startswith("37i9dQZF1E"):
                out.update(kind="Spotify mix made for them", name=name or "DJ / Daily Mix / Radio", url=None)
            elif owner_uri == friend_uri:
                out["kind"] = "Their playlist"
            elif owner_uri == "spotify:user:spotify" or owner.lower() == "spotify":
                out["kind"] = "Spotify playlist"
            elif owner:
                out["kind"] = f"Playlist by {owner}"
        elif kind_word == "list" and self._list_artist(ctx):   # a list from an artist's page
            artist = self._list_artist(ctx)
            name = self._service_name("artist", "spotify:artist:" + artist, tok)
            out.update(name=name, ok=bool(name), url="https://open.spotify.com/artist/" + artist)
        self.contexts[key] = out
        return out

    @staticmethod
    def _list_artist(ctx):
        m = re.search(r"\bartist[_:]([A-Za-z0-9]{22})$", ctx)
        return m.group(1) if m else None

    UNKNOWN = "Source Listen Along doesn't know yet"

    def _source_label(self, ctx):
        """{"kind", "name"} before any lookup. For an unknown type, the name is the readable part of the address
        ("list, fresh picks"), and the address goes in the debug log so support for it can be added."""
        kind = self._plain_kind(ctx)
        if kind != self.UNKNOWN:
            return {"kind": kind, "name": ""}
        safe = re.sub(r"^(spotify:user:)[^:]+", r"\1(name hidden)", ctx)
        sort = re.sub(r"[A-Za-z0-9]{22,}", "ID", safe)   # one report per type, not per list
        if sort not in self.unknown:
            self.unknown.add(sort)
            if self.log:
                self.log(f"unknown source type, please report this line: {safe}")
        words = [w.replace("-", " ") for w in safe.split(":")[1:] if re.fullmatch(r"[a-z]+(-[a-z]+)*", w)]
        return {"kind": kind, "name": ", ".join(words[:3])}

    @classmethod
    def _plain_kind(cls, ctx):
        """A plain label for any source, never a raw Spotify address."""
        if ctx.endswith(":collection") or ctx.startswith("spotify:collection"):
            return "Their Liked Songs"
        if ":playlist:37i9dQZF1E" in ctx:
            return "Spotify mix made for them"
        if re.match(r"spotify:user:[^:]+:collection:", ctx):
            return "Their library"
        if ctx.startswith("spotify:list:jam-list:"):
            return "In a Spotify Jam"
        if ctx.startswith("spotify:list:") and cls._list_artist(ctx):
            return "Artist page"
        if re.fullmatch(r"spotify:user:[^:]+", ctx):
            return "A Spotify profile"
        return {"album": "Album", "playlist": "Playlist", "artist": "Artist", "show": "Podcast",
                "episode": "Podcast episode", "station": "Radio", "radio": "Radio", "search": "Spotify search",
                "genre": "Spotify browse page", "webapi": "Started by another app"}.get(
                    (ctx.split(":") + ["", ""])[1], cls.UNKNOWN)

    def _context_uri(self, friend_uri, track_uri, ctx):
        """Tidy up old-style playlist addresses, and remember the source if the feed drops it mid-song."""
        ctx = re.sub(r"^spotify:user:[^:]+:playlist:", "spotify:playlist:", ctx or "")
        if ctx:
            self.last_ctx[friend_uri] = (track_uri, ctx)
        else:
            last = self.last_ctx.get(friend_uri)
            ctx = last[1] if last and last[0] == track_uri else None
        return ctx

    def _context_now(self, ctx, friend_uri, track_uri):
        """What we can say about the source right now, without looking anything up."""
        if not ctx:
            return {"kind": "Spotify didn't share the source", "name": "", "url": None}
        if ":track:" in ctx:
            return self.context_info(ctx, friend_uri, {}, None, track_uri)
        return self.contexts.get((ctx, friend_uri)) or {**self._source_label(ctx), "url": None}

    def read(self):
        """Returns {user_uri: friend dict} with live play state. Song and playlist names are looked up in the
        background, so a slow lookup for one friend never holds up a song change."""
        tok = self.token()
        first = not self.names_at
        if first:
            self._refresh_names(tok)          # first check: get real names straight away
        else:
            self.bg.run("names", lambda: self._refresh_names(tok))
        rows, new = [], []
        for f in sm.spotify_get_friends_json(tok).get("friends", []):
            u, t = f.get("user") or {}, f.get("track") or {}
            if not u.get("uri") or not t.get("uri"):
                continue
            uid, track = u["uri"], t["uri"]
            ctx = self._context_uri(uid, track, (t.get("context") or {}).get("uri"))
            rows.append((f, u, uid, track, ctx))
            known, src = self.tracks.get(track), self.contexts.get((ctx, uid))
            need_ctx = bool(ctx) and ":track:" not in ctx and (not src or self._stale(src))
            if not known or self._stale(known) or need_ctx:
                def look_up(track=track, ctx=ctx, uid=uid, need_ctx=need_ctx):
                    info = self.track_info(tok, track)
                    if need_ctx:
                        self.context_info(ctx, uid, info, tok, track)
                new.append(self.bg.run((track, ctx, uid), look_up))
            if uid not in self.names and time.time() - self.name_tried.get(uid, 0) > 600:
                self.name_tried[uid] = time.time()

                def look_up_name(uid=uid):
                    name = self._service_name("user", uid, tok)
                    if name:
                        self.names[uid] = name
                new.append(self.bg.run(("name", uid), look_up_name))
        end = time.monotonic() + (self.FIRST_WAIT if first else self.LOOKUP_WAIT)
        for done in new:
            if done:
                done.wait(max(0, end - time.monotonic()))
        out = {}
        for f, u, uid, track, ctx in rows:
            info = self.tracks.get(track) or {"title": LOADING, "artist": "", "duration_ms": 0}
            out[uid] = {
                "id": uid,
                "name": self.names.get(uid) or u.get("name") or uid.split(":")[-1],
                "uri": track, "title": info["title"], "artist": info["artist"],
                "duration_ms": info["duration_ms"],
                "context_uri": ctx, "context": self._context_now(ctx, uid, track),
                "is_playing": bool(f.get("isPlaying")),
                "timestamp": f.get("timestamp", 0)}
        return out


# --------------------------------------------------------------------------- #
# Playback: Web API (any device, incl. your phone), falling back to the PC app
# --------------------------------------------------------------------------- #
def source_type(uri, info=None):
    """Which bar of the 'What you play from' chart a playing context belongs to."""
    uri = uri or ""
    if uri.endswith(":collection") or (info or {}).get("kind") == "Their Liked Songs":
        return "liked"
    if uri.startswith("spotify:station:") or ":playlist:37i9dQZF1E" in uri:   # radio, DJ, Daily Mix...
        return "mix"
    for word, kind in ((":album:", "album"), (":playlist:", "playlist"), (":track:", "single"), (":search:", "single")):
        if word in uri:
            return kind
    return "other"


def shareable_context(ctx):
    """Only reuse a friend's album or normal playlist. Spotify's personal ones
    (DJ, Daily Mix, Radio, Discover Weekly...) start differently for you, e.g. a fresh DJ session."""
    if not ctx:
        return False
    if ":album:" in ctx:
        return True
    if ":playlist:" in ctx:
        pid = ctx.rsplit(":", 1)[-1]
        return not pid.startswith("37i9dQZF1E")   # personalised Spotify mixes incl. DJ
    return False


class RateLimited(Exception):
    def __init__(self, secs):
        self.secs = secs
        super().__init__(f"Spotify rate limit: pausing for {secs // 60}m {secs % 60}s, then it retries by itself")


class Player:
    """Order of preference:
    1. Your own Spotify developer app login, if you set one up with spotify_sidebar.py login
    2. The same cookie login (web player token) against the Web API
    3. Opening the song in the Spotify desktop app on this computer (no queue support)"""

    def __init__(self, feed):
        self.feed = feed
        self.me = None
        if (APP_DIR / "accounts" / "me.json").exists():
            try:
                self.me = Account(APP_DIR / "accounts" / "me.json", load_client_id())
            except SystemExit:
                self.me = None
        self.mode = "official app" if self.me else "cookie"
        self.cooldown_until = 0.0
        # Local fallback: open the song straight in the Spotify app on this device.
        # Works on Windows/macOS/Linux desktops and on Android (Termux).
        self.desktop_ok = True

    def _call(self, method, path, **kw):
        wait = self.cooldown_until - time.time()
        if wait > 0:
            raise RateLimited(int(wait) + 1)
        try:
            if self.me:
                return self.me.call(method, path, **kw)
            return http(method, API + path, token=self.feed.token(), **kw)
        except SpotifyError as e:
            if e.status == 429:
                secs = min(max(e.retry_after or 30, 1), 3600)
                self.cooldown_until = time.time() + secs
                raise RateLimited(secs) from None
            raise

    def _landed(self, fr, before):
        """Did starting their playlist/album land on their song? Spotify's status runs a few seconds behind, so
        still seeing the song from before proves nothing; only a different song seen twice does."""
        wrong = 0
        for _ in range(3):
            time.sleep(1)
            try:
                now = self.my_state()["uri"]
            except Exception:
                return True   # can't tell; don't double-start
            if now == fr["uri"] or fr.get("title") == LOADING:
                return True
            wrong += bool(now and now != before)
            if wrong >= 2:
                return False
        return True   # nothing changed yet: the engine checks again shortly

    def official_track(self, uri):
        """Song name via your own developer app (separate allowance from the web player)."""
        if not self.me:
            raise RuntimeError("no developer app login")
        _, t = self.me.call("GET", "/tracks/" + uri.rsplit(":", 1)[-1])
        return {"title": t.get("name", "Unknown song"),
                "artist": ", ".join(a["name"] for a in t.get("artists", [])),
                "duration_ms": t.get("duration_ms") or 0,
                "album_uri": (t.get("album") or {}).get("uri"), "album_name": (t.get("album") or {}).get("name")}

    def _play_api(self, body):
        try:
            self._call("PUT", "/me/player/play", data=body)
        except SpotifyError as e:
            if e.status != 404:
                raise
            _, d = self._call("GET", "/me/player/devices")
            devs = (d or {}).get("devices", [])
            if not devs:
                raise RuntimeError("No Spotify device is open. Open Spotify on your phone or PC.")
            dev = next((x for x in devs if x.get("is_active")), None) or \
                next((x for x in devs if x.get("type") == "Smartphone"), devs[0])
            self._call("PUT", "/me/player/play", data=body, params={"device_id": dev["id"]})

    switch_method = "direct"
    ours = ()      # the last few friend songs we started, newest first
    seen = None    # the song my_state last saw you on

    def play(self, fr):
        """Play the friend's song from the top (their playlist/album if possible)."""
        # Never through your queue: Spotify can't take a song back out of it, so if you had songs queued,
        # one of yours would play and theirs would be left behind to pop up later.
        before, self.ours = self.seen, (fr, *self.ours)[:3]
        if self.mode != "desktop" and self.switch_method == "pause":
            try:
                self.pause()
                time.sleep(0.3)
            except Exception:
                pass
        if self.mode != "desktop":
            bodies = []
            if shareable_context(fr.get("context_uri")):
                bodies.append({"context_uri": fr["context_uri"], "offset": {"uri": fr["uri"]}, "position_ms": 0})
            bodies.append({"uris": [fr["uri"]], "position_ms": 0})
            err = None
            for b in bodies:
                try:
                    self._play_api(b)
                    if "context_uri" in b and not self._landed(fr, before):
                        continue  # the playlist started something else: play just the song
                    return
                except RuntimeError:
                    raise
                except RateLimited as e:
                    if e.secs <= 20:
                        raise   # over in a moment: try again on the next check
                    # Temporary: open it in the Spotify app on this device instead, keep using the API later
                    self._play_desktop(fr["uri"])
                    return
                except SpotifyError as e:
                    err = e
            if not self.desktop_ok or err.status != 403 or "RESTRICTION" in str(err.body).upper():
                raise err   # a passing problem: try again on the next check
            self.mode = "desktop"  # Web API refused (e.g. not Premium): use the local app from now on
        self._play_desktop(fr["uri"])

    def _play_desktop(self, uri):
        tid = uri.rsplit(":", 1)[-1]
        system = platform.system()
        if _is_android():
            import subprocess
            # Opens the song in the Spotify Android app (needs Termux "Display over other apps"
            # permission so it works while Termux is in the background).
            subprocess.run(["am", "start", "-a", "android.intent.action.VIEW",
                            "-d", f"spotify:track:{tid}", "-p", "com.spotify.music"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        elif system == "Windows":
            sm.spotify_win_play_song(tid)
        elif system == "Darwin":
            sm.spotify_macos_play_song(tid)
        else:
            sm.spotify_linux_play_song(tid)

    def queue(self, uri):
        if self.mode == "desktop":
            raise RuntimeError("queueing needs the Web API")
        self._call("POST", "/me/player/queue", params={"uri": uri})

    def my_state(self):
        """{"playing", "uri", "left"} for my own Spotify."""
        status, d = self._call("GET", "/me/player/currently-playing")
        if status == 204 or not d or not d.get("item"):
            return {"playing": False, "uri": None, "left": 0}
        item = d["item"]
        uri, left = item.get("uri"), (item.get("duration_ms") or 0) - (d.get("progress_ms") or 0)
        # Spotify may play your country's copy of a song, which has another id: still the same song.
        if all(uri != x["uri"] for x in self.ours):
            for x in self.ours:
                if (item.get("name") or "").casefold() == x["title"].casefold() and \
                        all(a.get("name", "") in x["artist"] for a in (item.get("artists") or [])[:1]):
                    uri = x["uri"]
                    break
        self.seen = uri
        return {"playing": bool(d.get("is_playing")), "uri": uri, "left": max(0, left), "dur": item.get("duration_ms") or 0,
                "context": (d.get("context") or {}).get("uri")}

    def resume(self):
        if self.mode == "desktop":
            return
        try:
            self._call("PUT", "/me/player/play")
        except SpotifyError as e:
            if e.status not in (403, 404):
                raise

    def pause(self):
        try:
            self._call("PUT", "/me/player/pause")
        except SpotifyError as e:
            if e.status not in (403, 404):
                raise

    def remaining(self):
        """(is_playing, ms left in my song)."""
        status, d = self._call("GET", "/me/player/currently-playing")
        if status == 204 or not d or not d.get("item"):
            return False, 0
        left = (d["item"].get("duration_ms") or 0) - (d.get("progress_ms") or 0)
        return bool(d.get("is_playing")), max(0, left)


def _is_android():
    return "ANDROID_ROOT" in os.environ or "TERMUX_VERSION" in os.environ


# --------------------------------------------------------------------------- #
# Listen-along engine
# --------------------------------------------------------------------------- #
SETTINGS_FILE = APP_DIR / "listen_along_settings.json"
STATS_FILE = APP_DIR / "listen_along_stats.json"
LOG_FILE = APP_DIR / "listen_along_log.json"


ICON_192 = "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"
ICON_512 = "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"
ICON_MASK_512 = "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"


SW_JS = """const OFF = '/offline.html';
self.addEventListener('install', e => {
  e.waitUntil(caches.open('la-v2').then(c => c.add(OFF)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== 'la-v2').map(k => caches.delete(k))))
    .then(() => self.clients.claim())));
// Live data only. If Listen Along isn't running, show a page saying how to start it.
self.addEventListener('fetch', e => {
  if (e.request.mode !== 'navigate') return;
  e.respondWith(fetch(e.request).catch(() => caches.match(OFF)));
});
"""

OFFLINE_HTML = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Listen Along</title>
<style>body{margin:0;background:#121212;color:#fff;font:16px system-ui,sans-serif;padding:24px}
h1{font-size:20px}p{color:#bbb;line-height:1.5}button{border:0;border-radius:18px;padding:10px 18px;
font-weight:600;background:#1db954;font-size:15px}</style></head><body>
<h1>Listen Along isn't running</h1>
<p><a href="intent:#Intent;action=android.intent.action.MAIN;category=android.intent.category.LAUNCHER;package=com.termux;end"><button>Start Listen Along (opens Termux)</button></a></p>
<p>Termux opens and starts Listen Along by itself. Then come back here: this page reloads on its own once it's running.</p>
<p>Or tap your <b>ListenAlong</b> Termux shortcut on the home screen.</p>
<p>If this keeps happening, check Termux's battery setting is <b>Unrestricted</b>.</p>
<button style="background:#333;color:#fff" onclick="location.reload()">Try again</button>
<script>setInterval(()=>fetch('/sw.js',{cache:'no-store'}).then(r=>{if(r.ok)location.reload()}).catch(()=>{}),3000)</script>
</body></html>"""


def manifest_json(key):
    return json.dumps({
        "name": "Listen Along", "short_name": "Listen Along", "id": "/listen-along",
        "start_url": f"/?k={key}", "scope": "/", "display": "standalone",
        "background_color": "#121212", "theme_color": "#121212",
        "description": "Listen along with your Spotify friends",
        "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                  {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                  {"src": "/icon-mask-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]})


def _version_tuple(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except Exception:
        return (0,)


DOWNLOADS = Path("/storage/emulated/0/Download")   # on Android


def find_update():
    """Look in Downloads for a newer listen_along*.py. Returns {"version", "path"} or None."""
    import re
    roots = [DOWNLOADS] if _is_android() else [Path.home() / "Downloads"]
    best = None
    for root in roots:
        if not root.is_dir():
            continue
        for depth_glob in ("listen_along*.py", "*/listen_along*.py", "*/*/listen_along*.py"):
            for f in root.glob(depth_glob):
                try:
                    src = f.read_text(encoding="utf-8")
                except Exception:
                    continue
                m = re.search(r'^VERSION = "([0-9.]+)"', src, re.M)
                if not m or _version_tuple(m.group(1)) <= _version_tuple(VERSION):
                    continue
                if best is None or _version_tuple(m.group(1)) > _version_tuple(best["version"]):
                    best = {"version": m.group(1), "path": str(f)}
    return best


def install_update(path):
    """Check the new file compiles, back up the current one, install it and restart."""
    src = Path(path).read_text(encoding="utf-8")
    compile(src, path, "exec")          # refuse a broken download
    me_file = Path(__file__).resolve()
    (me_file.parent / "listen_along.prev.py").write_text(me_file.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = me_file.with_suffix(".py.new")
    tmp.write_text(src, encoding="utf-8")
    os.replace(tmp, me_file)
    if os.name == "nt":
        return "installed: close this window's Listen Along and double-click start.bat"

    def restart():
        time.sleep(1)
        os.execv(sys.executable, [sys.executable, str(me_file)] + sys.argv[1:])
    threading.Thread(target=restart, daemon=True).start()
    return "installed: restarting"


def restart_self():
    """Restart this program in place (same PID, same options)."""
    if os.name == "nt":
        return "On Windows, close the window and double-click start.bat"

    def go():
        time.sleep(1)
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:])
    threading.Thread(target=go, daemon=True).start()
    return "restarting"


_write_lock = threading.Lock()


def save_json(path, data, indent=None):
    """Write JSON safely: to a temp file first, then swap it in, so a crash or two saves at
    once can never leave a half-written (corrupt) file behind."""
    with _write_lock:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=indent))
        os.replace(tmp, path)


def load_json(path, default):
    """Read JSON; if the main file is damaged, fall back to the backup copy."""
    for candidate in (path, path.with_suffix(path.suffix + ".bak")):
        try:
            return json.loads(candidate.read_text())
        except Exception:
            continue
    return default


class Settings:
    """Remembers your choices between restarts."""
    def __init__(self):
        self.data = {"follow": None, "notify": [], "offline": "none", "offline_v2": True, "park": True, "last_follow": None, "park_secs": 0,
                     "moments": True, "recap": True, "recap_sent": None, "my_last": None, "save_off": [], "pins": [], "pl_seen": {}, "playlists": {}, "to_save": {}, "save_names": {}, "switch": "direct",
                     "ntfy_topic": "listen-along-" + secrets.token_hex(6)}
        loaded = load_json(SETTINGS_FILE, {})
        self.data.update(loaded)
        if loaded and "offline_v2" not in loaded and loaded.get("offline") == "queue":
            self.data["offline"] = "none"   # queueing their last song used to be the default; now you choose it
        if self.data["switch"] not in ("direct", "pause"):
            self.data["switch"] = "direct"  # "queue and skip" left songs behind in your queue
        if loaded:   # keep a known-good copy from each start
            try:
                save_json(SETTINGS_FILE.with_suffix(SETTINGS_FILE.suffix + ".bak"), self.data, indent=2)
            except OSError:
                pass
        self.save()

    def __getitem__(self, k):
        return self.data[k]

    def set(self, k, v):
        self.data[k] = v
        self.save()

    def save(self):
        try:
            save_json(SETTINGS_FILE, self.data, indent=2)
        except OSError:
            pass


def send_push(topic, title, message, click_url=None):
    """Push notification through ntfy.sh (free). Install the ntfy app and subscribe to the topic."""
    headers = {"Title": title.encode("ascii", "replace").decode(), "Tags": "musical_note"}
    if click_url:
        headers["Click"] = click_url
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=message.encode("utf-8"),
                                 method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=10):
        pass


def fmt_hm(sec):
    sec = int(sec or 0)
    h, m = sec // 3600, round((sec % 3600) / 60)
    return f"{h}h {m}m" if h else f"{m}m"


def track_url(uri):
    return "https://open.spotify.com/track/" + uri.rsplit(":", 1)[-1]


class Engine:
    def __init__(self, feed, player, settings):
        self.feed, self.player, self.settings = feed, player, settings
        self.lock = threading.Lock()
        self.step_lock = threading.RLock()   # one song switch at a time (page clicks vs. the main loop)
        self.save_lock = threading.Lock()    # the list of songs waiting to be saved
        self.bg = Background()
        self.prev = None                     # (uri, ms left, when) the last time you were seen playing
        self.work_secs, self.read_secs = 0.0, 99.0
        self.friends, self.error = {}, None
        self.status = "Starting..."
        self.phone_url = None
        self.was_playing = None   # friend id -> bool, for "started listening" alerts
        # Resume listening along with whoever you picked last time.
        self.follow = {"id": settings["follow"], "played": None, "queued": None, "pending": None, "armed": False}
        self.me = {"paused_since": None, "away": False, "parked": False, "checked": 0.0, "user_paused": False, "our_play_at": 0.0}
        self.findings = []
        self.events = [x for x in load_json(LOG_FILE, [])     # v2.4.4 to v2.5.1 listed far too many fields
                       if not re.search(r"Spotify's (pathfinder|playlist/|user-profile)", x)][-self.LOG_MAX:]
        self.player.switch_method = settings["switch"]
        self.my_left, self.my_left_at = None, 0.0
        self.my_cache = None          # (time, playing, uri)
        self.my_ctx = None            # what you're playing from (Spotify gives none for a song on its own)
        self._stat_last, self._stat_saved = None, 0.0
        self.stats = load_json(STATS_FILE, {})
        if self.stats and "days" not in self.stats:   # older format
            self.stats = {"days": {k: v for k, v in self.stats.items() if k[:2] == "20"}}
        self.stats.setdefault("days", {}); self.stats.setdefault("songs", {})
        self.stats.setdefault("started", time.strftime("%Y-%m-%d"))

    def set_follow(self, fid):
        with self.lock:
            self.follow = {"id": fid, "played": None, "queued": None, "pending": None, "armed": True, "asked": True}
            self.me = {"paused_since": None, "away": False, "parked": False, "checked": 0.0, "user_paused": False, "our_play_at": 0.0}
            name = self.friends.get(fid, {}).get("name", "friend") if fid else None
            self.prev = None
        self.settings.set("follow", fid)
        if fid:
            self.settings.set("last_follow", fid)
        self.status = f"Listening along with {name}..." if fid else "Stopped listening along."
        self.log(self.status)
        threading.Thread(target=self._step_safe, daemon=True).start()

    def set_notify(self, fid, on):
        ids = [x for x in self.settings["notify"] if x != fid] + ([fid] if on else [])
        self.settings.set("notify", ids)

    def set_pin(self, fid, on):
        self.settings.set("pins", [x for x in self.settings["pins"] if x != fid] + ([fid] if on else []))

    # ---------- Friend profile: what they played lately and their public playlists ----------
    RECENT_SONGS, RECENT_SOURCES = 30, 10

    def _remember_recent(self, fid, fr):
        """Newest first, no repeats, no times: just what they've been into."""
        rec = self.stats.setdefault("recent", {}).setdefault(fid, {"songs": self._recent_from_days(fid), "from": []})
        rec["songs"] = ([[fr["uri"], fr["title"], fr["artist"]]] +
                        [x for x in rec["songs"] if x[0] != fr["uri"]])[:self.RECENT_SONGS]
        c, uri = fr.get("context"), fr.get("context_uri")
        if c and uri and source_type(uri, c) in ("album", "playlist", "mix", "liked") and ":track:" not in uri:
            rec["from"] = ([[uri, c["kind"], c.get("name") or "", c.get("url")]] +
                           [x for x in rec["from"] if x[0] != uri])[:self.RECENT_SOURCES]

    def _recent_from_days(self, fid):
        """Fill the list from the daily play counts recorded before this feature existed."""
        out = []
        for day in sorted(self.stats.get("days", {}), reverse=True):
            songs = self.stats["days"][day].get("friends", {}).get(fid, {}).get("songs", {})
            for uri, v in reversed(list(songs.items())):
                if all(uri != x[0] for x in out):
                    out.append([uri, v[0], v[1]])
            if len(out) >= self.RECENT_SONGS:
                break
        return out[:self.RECENT_SONGS]

    def profile(self, fid):
        """Their Spotify profile is only looked up when you open it, never in the background."""
        fr = self.friends.get(fid)
        if not fr:
            return {"ok": False, "msg": "That friend isn't in your friend list right now."}
        rec = self.stats.get("recent", {}).get(fid) or {"songs": self._recent_from_days(fid), "from": []}
        out = {"ok": True, "id": fid, "name": fr["name"], "songs": rec["songs"], "from": rec["from"],
               "saving": fid not in self.settings["save_off"], "playlists": None, "msg": ""}
        cache = self.__dict__.setdefault("_profiles", {})
        try:
            hit = cache.get(fid)
            if not hit or time.time() - hit[0] > 60:
                hit = cache[fid] = (time.time(), self.feed.public_playlists(fid))
            pls = hit[1]
        except Exception as e:
            self.log_err(f"loading {fr['name']}'s public playlists", e)
            out["msg"] = "Couldn't load their public playlists. Details are in the debug log."
            return out
        seen = self.settings["pl_seen"].get(fid)
        if seen is None and pls:   # first look: remember what's there, so only later additions count as new
            seen = [x["uri"] for x in pls]
            self.settings.set("pl_seen", {**self.settings["pl_seen"], fid: seen})
            out["first"] = True
        known = set(seen or [])
        out["playlists"] = sorted((dict(x, new=x["uri"] not in known) for x in pls), key=lambda x: not x["new"])
        return out

    def tick_playlists(self, fid, uris):
        ok = [u for u in uris if isinstance(u, str) and re.fullmatch(r"spotify:playlist:[A-Za-z0-9]+", u)][:500]
        seen = self.settings["pl_seen"].get(fid) or []
        self.settings.set("pl_seen", {**self.settings["pl_seen"], fid: seen + [u for u in ok if u not in seen]})

    # ---------- Saving each friend's songs to a playlist on your account ----------
    SAVE_AFTER = 20   # seconds a song must play (skipped songs don't get saved)

    def set_save(self, fid, on):
        off = [x for x in self.settings["save_off"] if x != fid] + ([] if on else [fid])
        self.settings.set("save_off", off)
        if not on:
            with self.save_lock:
                self.settings.set("to_save", {k: v for k, v in self.settings["to_save"].items() if k != fid})

    def _record(self, data):
        self._note_songs(data)
        self._save_waiting()

    def _note_songs(self, data):
        """Remember every song a friend has played for long enough. Quick, so it runs on every check; the list is
        kept in the settings file, so a song that can't be saved right now is saved later, even after a restart."""
        if not self.player.me:
            if not getattr(self, "_warned_nome", False):
                self._warned_nome = True
                self.log("playlist saving needs the developer-app login: python listen_along.py login")
            return
        seen, now_t = self.__dict__.setdefault("_seen", {}), time.time()
        for fid, fr in data.items():
            if fid in self.settings["save_off"] or not fr["is_playing"] or not fr["uri"].startswith("spotify:track:"):
                continue
            cur = seen.get(fid)
            if not cur or cur[0] != fr["uri"]:
                # The feed says when they started it: a phone that dozes may only ever see each song once.
                began = (fr.get("timestamp") or 0) / 1000
                longest = (fr.get("duration_ms") or 600_000) / 1000 + 60   # older than the song itself: not a start time
                seen[fid] = cur = [fr["uri"], began if 0 <= now_t - began < longest else now_t, False]
            if cur[2] or now_t - cur[1] < self.SAVE_AFTER:
                continue
            cur[2] = True
            with self.save_lock:
                waiting = self.settings["to_save"].get(fid, [])
                pid = self.settings["playlists"].get(fid)
                if fr["uri"] not in waiting and fr["uri"] not in getattr(self, "_saved", {}).get(pid, ()):
                    self.settings.set("to_save", {**self.settings["to_save"], fid: (waiting + [fr["uri"]])[-1000:]})
                    self.settings.set("save_names", {**self.settings["save_names"], fid: fr["name"]})

    def _save_waiting(self):
        """Add the waiting songs to their playlists. After an error it waits (as long as Spotify asks) and retries."""
        me = self.player.me
        if not me or time.time() < getattr(self, "_save_after", 0):
            return
        if not hasattr(self, "_saved"):
            self._saved = {}
        for fid, uris in list(self.settings["to_save"].items()):
            if fid in self.settings["save_off"]:
                continue
            name = self.settings["save_names"].get(fid, "Friend")
            pid = None
            try:
                pid = self._playlist_for(fid, name)
                batch = [u for u in uris if u not in self._saved[pid]][:100]
                if batch:
                    me.call("POST", f"/playlists/{pid}/items", data={"uris": batch})
                    self._saved[pid].update(batch)
                    titles = [self.feed_title(u) for u in batch]
                    self.log(f"saved {', '.join(titles[:3])}{' and more' if len(titles) > 3 else ''} to {name}'s playlist")
                with self.save_lock:
                    left = {k: [u for u in v if k != fid or u not in self._saved[pid]]
                            for k, v in self.settings["to_save"].items()}
                    self.settings.set("to_save", {k: v for k, v in left.items() if v})
                self._save_fails = 0
            except Exception as e:
                status = e.status if isinstance(e, SpotifyError) else None
                self.log_err(f"saving songs to {name}'s playlist (will try again)", e)
                self._saved.pop(pid, None)   # it may have gone through anyway: re-read the playlist before retrying
                if status == 404 and pid and self._playlist_gone(pid):   # you deleted it: make a fresh one
                    pls = dict(self.settings["playlists"]); pls.pop(fid, None)
                    self.settings.set("playlists", pls)
                if status in (401, 403):
                    self.status = "To save songs to playlists, log in again once: python listen_along.py login"
                self._save_fails = getattr(self, "_save_fails", 0) + 1
                pause = min(30 * 2 ** (self._save_fails - 1), 600)
                self._save_after = time.time() + max(pause, getattr(e, "retry_after", None) or 0)
                if status == 429:
                    return   # applies to every playlist

    def _playlist_gone(self, pid):
        """One 404 can be a hiccup, and a second playlist would split their songs: ask again before giving up."""
        try:
            self.player.me.call("GET", f"/playlists/{pid}?fields=id")
            return False
        except SpotifyError as e:
            return e.status == 404
        except Exception:
            return False

    def _playlist_for(self, fid, name):
        me = self.player.me
        pid = self.settings["playlists"].get(fid)
        if not pid:
            _, d = me.call("POST", "/me/playlists", data={
                "name": f"{name} (Listen Along)", "public": False,
                "description": f"Songs {name} played, saved automatically by Listen Along."})
            pid = d["id"]
            pls = dict(self.settings["playlists"]); pls[fid] = pid
            self.settings.set("playlists", pls)
            self.log(f"created playlist \"{name} (Listen Along)\"")
        if pid not in self._saved:
            have, url = set(), f"/playlists/{pid}/items?limit=100"
            for _ in range(200):   # read what's already in it so nothing gets added twice
                _, d = me.call("GET", url)
                for it in (d or {}).get("items", []):
                    t = it.get("item") or it.get("track") or {}
                    if t.get("uri"):
                        have.add(t["uri"])
                nxt = (d or {}).get("next")
                if not nxt:
                    break
                url = nxt.replace("https://api.spotify.com/v1", "")
            self._saved[pid] = have
        return pid

    # ---------- Listening stats: you vs each saved friend ----------
    def _my_state_for_stats(self):
        if self.player.mode == "desktop":
            return None
        c = self.my_cache
        if c and time.time() - c[0] < 10:
            return c
        try:
            st = self.player.my_state()
            self.my_cache, self.my_ctx = (time.time(), st["playing"], st["uri"]), st.get("context")
            self._remember_mine(st["uri"])
            self._learn_title(st["uri"])
            return self.my_cache
        except Exception:
            return None

    def _tally(self, data):
        now_t = time.time()
        last, self._stat_last = self._stat_last, now_t
        if last is None:
            return
        dt = min(now_t - last, 30)          # gaps (phone asleep etc.) don't count
        if dt <= 0:
            return
        me = self._my_state_for_stats()
        me_playing = bool(me and me[1])
        me_uri = me[2] if me else None
        day = time.strftime("%Y-%m-%d", time.localtime(now_t))
        hour = time.localtime(now_t).tm_hour
        days = self.stats.setdefault("days", {})
        d = days.setdefault(day, {"me": 0, "me_h": [0] * 24, "friends": {}})
        d.setdefault("me_h", [0] * 24)
        if me_playing:
            d["me"] += dt
            d["me_h"][hour] += dt
            if not (self.follow["id"] and me_uri == self.follow["played"]):   # songs listen along picked aren't your choice
                kind = source_type(self.my_ctx) if self.my_ctx else "single"
                src = d.setdefault("me_src", {})
                src[kind] = src.get(kind, 0) + dt
        songs = self.stats.setdefault("songs", {})
        if not hasattr(self, "_play_seen"):
            self._play_seen = {}
        for fid, fr in data.items():
            if fid in self.settings["save_off"]:
                continue
            e = d["friends"].setdefault(fid, {"name": fr["name"], "them": 0, "same": 0, "diff": 0})
            e.setdefault("them_h", [0] * 24)
            e["name"] = fr["name"]
            if fr["is_playing"]:
                e["them"] += dt
                e["them_h"][hour] += dt
                kind, src = source_type(fr.get("context_uri"), fr.get("context")), e.setdefault("src", {})
                src[kind] = src.get(kind, 0) + dt
                if me_playing:
                    same = me_uri == fr["uri"]
                    e["same" if same else "diff"] += dt
                    if same:
                        sh = self.stats.setdefault("shared", {}).setdefault(fid, {})
                        rec = sh.setdefault(fr["uri"], [fr["title"], fr["artist"], 0])
                        rec[0], rec[1] = fr["title"], fr["artist"]
                        rec[2] += dt
                        self._sync_moment(fid, fr)
                # count a play once they've been on a song for 20s
                cur = self._play_seen.get(fid)
                if not cur or cur[0] != fr["uri"]:
                    self._play_seen[fid] = cur = [fr["uri"], now_t, False]
                if not cur[2] and now_t - cur[1] >= (20 if fr["title"] != LOADING else 60) \
                        and fr["uri"].startswith("spotify:track:"):
                    cur[2] = True
                    e["plays"] = e.get("plays", 0) + 1
                    rec = songs.setdefault(fid, {}).setdefault(fr["uri"], [fr["title"], fr["artist"], 0])
                    rec[0], rec[1] = fr["title"], fr["artist"]
                    rec[2] += 1
                    dsongs = e.setdefault("songs", {})
                    drec = dsongs.setdefault(fr["uri"], [fr["title"], fr["artist"], 0])
                    drec[2] += 1
                    self._remember_recent(fid, fr)
        if now_t - self._stat_saved > 60:
            self._stat_saved = now_t
            try:
                save_json(STATS_FILE, self.stats)
                if now_t - getattr(self, "_stat_backup", 0) > 3600:   # hourly backup copy
                    self._stat_backup = now_t
                    save_json(STATS_FILE.with_suffix(STATS_FILE.suffix + ".bak"), self.stats)
            except OSError:
                pass

    def _you_card(self):
        c = self.my_cache
        last = self.settings["my_last"]
        if not c:
            if not last:
                return None
            c = (time.time(), False, None)   # not checked yet since starting: show the remembered song
        shown = c[2] or (last[0] if last else None)
        t = getattr(self.feed, "tracks", {}).get(shown) or {}
        if shown and not t:
            self._learn_title(shown)
            t = getattr(self.feed, "tracks", {}).get(shown) or {}
        fid = self.follow["id"]
        fr = self.friends.get(fid) if fid else None
        return {"age_s": round(time.time() - c[0]), "playing": c[1], "uri": c[2],
                "title": t.get("title") or ("Nothing yet" if not shown else "Unknown song"),
                "last_known": bool(not c[2] and last), "last_known_ago": round(time.time() - last[1]) if last else None,
                "artist": t.get("artist", ""),
                "in_sync": bool(fr and c[2] and fr["uri"] == c[2] and c[1]),
                "user_paused": self.me.get("user_paused"), "away": self.me.get("away"),
                "check": self._last_played_check(c)}

    def _last_played_check(self, c):
        fid = self.follow["id"]
        fr = self.friends.get(fid) if fid else None
        uri = self._my_effective_uri(c[2])
        if not fr or not self.settings["park"] or not (self.me["parked"] or self._on_their_song(uri)):
            return None
        mine = getattr(self.feed, "tracks", {}).get(uri, {}).get("title") if uri else None
        return {"friend": fr["name"], "their": fr["title"], "their_playing": fr["is_playing"],
                "mine": mine or ("nothing yet" if not uri else "unknown song"),
                "ok": bool(uri and uri == fr["uri"]), "away": bool(self.me.get("away"))}

    def _sync_moment(self, fid, fr):
        """You and a friend landed on the same song on your own (not via listen along)."""
        if not self.settings["moments"] or fid == self.follow["id"] or fid not in self.settings["notify"]:
            return
        if not hasattr(self, "_moments"):
            self._moments = {}
        key = (fid, fr["uri"])
        if fr["title"] == LOADING or time.time() - self._moments.get(key, 0) < 6 * 3600:
            return
        self._moments[key] = time.time()
        self.log(f"sync moment: you and {fr['name']} are both on \"{fr['title']}\"")
        self._push(f"Sync moment with {fr['name']}",
                   f"You and {fr['name']} are both listening to {fr['title']} - {fr['artist']} right now, "
                   "without listen along.", track_url(fr["uri"]))

    def _maybe_weekly_recap(self):
        if not self.settings["recap"]:
            return
        lt = time.localtime()
        week = time.strftime("%G-W%V", lt)
        if lt.tm_wday != 6 or lt.tm_hour < 19 or self.settings["recap_sent"] == week:
            return
        self.settings.set("recap_sent", week)
        self.send_recap()

    def send_recap(self):
        st = self.stats_summary()
        p = st["periods"]["Last 7 days"]
        days = self.stats.get("days", {})
        week = {time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * i)) for i in range(7)}
        lines = [f"You listened {fmt_hm(p['me'])} this week."]
        best = sorted(p["friends"].items(), key=lambda kv: -(kv[1]["same"] + kv[1]["diff"]))
        for fid, f in best[:3]:
            together = f["same"] + f["diff"]
            sync = round(100 * f["same"] / p["me"]) if p["me"] else 0
            top = {}
            for day in week:
                for uri, (t, a, n) in days.get(day, {}).get("friends", {}).get(fid, {}).get("songs", {}).items():
                    top[t] = top.get(t, 0) + n
            fav = max(top.items(), key=lambda kv: kv[1])[0] if top else None
            line = f"{f['name']}: they listened {fmt_hm(f['them'])}, together {fmt_hm(together)} ({sync}% of yours in sync)."
            if fav:
                line += f" Their song of the week: {fav}."
            lines.append(line)
        self.log("weekly recap sent")
        self._push("Your Listen Along week", "\n".join(lines), None)

    def stats_summary(self):
        days = self.stats.get("days", {})
        today = time.strftime("%Y-%m-%d", time.localtime(time.time()))
        last = [time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * i)) for i in range(29, -1, -1)]
        week = set(last[-7:])
        periods = {}
        for label, keep in (("Today", lambda k: k == today), ("Last 7 days", lambda k: k in week),
                            ("All time", lambda k: True)):
            me, me_h, fr, active, me_src = 0, [0] * 24, {}, 0, {}
            for day, d in days.items():
                if not keep(day):
                    continue
                active += 1 if d.get("me", 0) > 60 else 0
                me += d.get("me", 0)
                for k, v in d.get("me_src", {}).items():
                    me_src[k] = me_src.get(k, 0) + v
                me_h = [x + y for x, y in zip(me_h, d.get("me_h", [0] * 24))]
                for fid, e in d.get("friends", {}).items():
                    a_ = fr.setdefault(fid, {"name": e["name"], "them": 0, "same": 0, "diff": 0, "plays": 0,
                                             "them_h": [0] * 24, "days_together": 0, "src": {}})
                    a_["name"] = e["name"]
                    for k in ("them", "same", "diff", "plays"):
                        a_[k] += e.get(k, 0)
                    for k, v in e.get("src", {}).items():
                        a_["src"][k] = a_["src"].get(k, 0) + v
                    a_["them_h"] = [x + y for x, y in zip(a_["them_h"], e.get("them_h", [0] * 24))]
                    if e.get("same", 0) + e.get("diff", 0) > 60:
                        a_["days_together"] += 1
            periods[label] = {"me": me, "me_h": me_h, "me_src": me_src, "friends": fr, "days_active": active}
        daily = []
        for day in last:
            d = days.get(day, {})
            daily.append({"day": day, "me": d.get("me", 0),
                          "friends": {fid: {k: e.get(k, 0) for k in ("them", "same", "diff")}
                                      for fid, e in d.get("friends", {}).items()}})
        top = {}
        for fid, songs in self.stats.get("songs", {}).items():
            arts = {}
            for uri, (t, ar, n) in songs.items():
                for one in [x.strip() for x in (ar or "").split(",") if x.strip()][:1]:
                    arts[one] = arts.get(one, 0) + n
            top[fid] = {"songs": sorted(([t, ar, n] for t, ar, n in songs.values()), key=lambda x: -x[2])[:5],
                        "artists": sorted(arts.items(), key=lambda x: -x[1])[:5]}
        for fid, sh in self.stats.get("shared", {}).items():
            top.setdefault(fid, {"songs": [], "artists": []})["shared"] = sorted(
                ([t, a, secs] for t, a, secs in sh.values()), key=lambda x: -x[2])[:5]
        return {"periods": periods, "daily": daily, "top": top, "started": self.stats.get("started")}

    LOG_MAX = 600        # lines kept in the file
    LOG_SHOWN = 200      # lines sent to the page, which asks every 3 seconds
    FINDINGS = ("Spotify's ", "unknown source type")   # logged once per run, so kept apart from the rest

    def log_text(self):
        """The whole debug log as a plain text file: a summary first, then every line, oldest first."""
        s, events, f = self.settings, list(self.events), self.follow
        you = self.me
        offline = {"none": "leave my music alone", "queue": "queue their last song", "now": "switch to it"}
        errors = {}
        for x in events:
            if "  ERROR " in x:
                what = x.split("  ERROR ", 1)[1]
                errors[what] = errors.get(what, 0) + 1
        out = [f"Listen Along debug log, saved {time.strftime('%d/%m/%Y %H:%M:%S %Z')}",
               "Contains your friends' names and songs: share it privately, not in a public issue.", "",
               "== Setup ==",
               f"Version: {VERSION}   Python: {platform.python_version()}   spotify_monitor: {getattr(sm, 'VERSION', '?')}",
               f"System: {'Android' if _is_android() else platform.system()}   Playback: {self.player.mode}",
               f"Running for: {fmt_hm(time.time() - getattr(self, 'started_at', time.time()))}   "
               f"Last check took: {self.work_secs:.1f}s (friend feed {self.read_secs:.1f}s)",
               f"Switch songs by: {s['switch']}   When they go offline: {offline.get(s['offline'], s['offline'])}   "
               f"Leave last played: {'on' if s['park'] else 'off'}",
               f"Songs waiting to be saved: {sum(len(v) for v in s['to_save'].values())}", "",
               "== Right now ==", f"Status: {self.status}", f"Feed error: {self.error or 'none'}",
               f"Following: {(self.friends.get(f['id']) or {}).get('name', 'yes') if f['id'] else 'nobody'}   "
               f"Waiting for their next song: {bool(f.get('waiting'))}   You paused: {bool(you.get('user_paused'))}", "",
               "== What Spotify sends ==", *(list(self.findings) or ["Nothing recorded yet this run"]), "",
               "== Errors ==", *([f"{n}x  {what}" for what, n in errors.items()] or ["None"]), "",
               f"== Log, oldest first ({len(events)} lines) ==", *events, ""]
        text = "\n".join(out)
        for secret in (getattr(self, "key", None), s["ntfy_topic"], os.environ.get("SP_DC_COOKIE")):
            if secret:
                text = text.replace(secret, "(hidden)")
        return text

    def save_log(self, on_this_phone):
        """Straight into Downloads if the page is open on the phone itself; otherwise the browser downloads it."""
        name, text = time.strftime("listen-along-log-%Y%m%d-%H%M%S.txt"), self.log_text()
        if on_this_phone and _is_android():
            try:
                (DOWNLOADS / name).write_text(text, encoding="utf-8")
                return {"saved": True, "name": name}
            except OSError as e:
                self.log_err("saving the log to Downloads", e)
        return {"saved": False, "name": name, "text": text}

    def log_err(self, where, e):
        """Errors go in the log too (not just the status line), without repeating the same one every poll."""
        msg = f"ERROR {where}: {type(e).__name__}: {e}"
        last = getattr(self, "_last_err", {})
        if last.get(msg, 0) > time.time() - 120:
            return
        last[msg] = time.time()
        self._last_err = last
        self.log(msg)

    def log(self, msg):
        self.events.append(time.strftime("%d/%m %H:%M:%S") + "  " + msg)
        del self.events[:-self.LOG_MAX]
        if msg.startswith(self.FINDINGS):
            self.findings.append(msg)
            del self.findings[:-100]
        try:
            save_json(LOG_FILE, self.events)
        except OSError:
            pass

    def _sample_after_play(self, target_uri, name):
        """Debug: record what your Spotify actually plays in the seconds after a switch."""
        def run():
            last = None
            for delay in (1.5, 3):
                time.sleep(delay)
                try:
                    st = self.player.my_state()
                except Exception as e:
                    self.log(f"  check failed: {e}"); return
                uri = st["uri"]
                tag = "THEIR SONG" if uri == target_uri else "OTHER SONG"
                desc = f"{tag} {self.feed_title(uri)} {'playing' if st['playing'] else 'paused'}"
                if desc != last:
                    self.log("  you: " + desc)
                    last = desc
        threading.Thread(target=run, daemon=True).start()

    def _learn_title(self, uri):
        """Look up the name of what YOU are playing (cached), for the 'You' card."""
        if not uri or not uri.startswith("spotify:track:") or not hasattr(self.feed, "track_info"):
            return
        hit = getattr(self.feed, "tracks", {}).get(uri)
        if hit and (hit.get("ok", True) or not Feed._stale(hit)):
            return
        self.bg.run(("title", uri), lambda: self.feed.track_info(self.feed.token(), uri))

    def feed_title(self, uri):
        t = getattr(self.feed, "tracks", {}).get(uri) if self.feed else None
        return f'"{t["title"]}"' if t else (uri or "nothing")

    def _park_friend_id(self):
        """Friend used for 'last played': the one you're listening along with, else the last one,
        else your only friend, else your first friend with the bell on."""
        if self.follow["id"]:
            return self.follow["id"]
        if self.settings["last_follow"]:
            return self.settings["last_follow"]
        ids = list(self.friends)
        if len(ids) == 1:
            return ids[0]
        for fid in self.settings["notify"]:
            if fid in self.friends:
                return fid
        return None

    def _remember_mine(self, uri):
        """Remember the last song we saw YOU on (Spotify reports nothing once your app goes idle)."""
        if uri and (not self.settings["my_last"] or self.settings["my_last"][0] != uri):
            self.settings.set("my_last", [uri, time.time()])
        elif uri:
            self.settings.data["my_last"][1] = time.time()

    def _on_their_song(self, uri):
        """Are you on a song listen along gave you (rather than your own music)?"""
        return bool(self.follow["id"] and self.follow["played"] and self._my_effective_uri(uri) == self.follow["played"])

    def _my_effective_uri(self, uri):
        return uri or ((self.settings["my_last"] or [None])[0])

    def _recheck_last_played(self, fr, st):
        """While you're away: does your last played still match their last song? If not, fix it.
        Only once their listening has finished (so it doesn't blip every time they change songs),
        or if our own attempt didn't land. At most 3 tries per song, a minute apart."""
        mine = self._my_effective_uri(st["uri"])
        if mine == fr["uri"]:
            return
        failed_ours = mine != self.me.get("park_target")
        if fr["is_playing"] and not failed_ours:
            return
        tries = self.me.setdefault("park_tries", {})
        if tries.get("no device"):
            return   # Spotify is closed: nothing to fix until you play something again
        n, last = tries.get(fr["uri"], (0, 0))
        if n >= 3 or time.time() - last < 60:
            return
        tries[fr["uri"]] = (n + 1, time.time())
        self.log(f"check: your last played ({self.feed_title(mine)}) doesn't match {fr['name']}'s "
                 f"last song (\"{fr['title']}\"), fixing it (try {n + 1} of 3)")
        try:
            how = self._park_quietly(fr)
            self.me["parked_at"] = time.time()
            self.log(f"  fixed: {how}")
        except Exception as e:
            tries["no device"] = isinstance(e, RuntimeError)
            self.log_err("fixing last played", e)

    def _park_quietly(self, fr):
        """Load their song as your current/last played with as little sound as possible."""
        pl, target = self.player, fr["uri"]
        self.me["park_target"] = target

        def wait_for_target(limit=2.5):
            end = time.time() + limit
            while time.time() < end:
                st = pl.my_state()
                if st["uri"] == target:
                    return st
                time.sleep(0.1)
            return None

        # 0. Already sitting on their song? Nothing to do.
        try:
            if pl.my_state()["uri"] == target:
                return "already their song, nothing to change"
        except Exception:
            pass
        if getattr(pl, "cooldown_until", 0) > time.time():
            raise RateLimited(int(pl.cooldown_until - time.time()) + 1)
        secs = float(self.settings["park_secs"] or 0)
        # 1. Mute (if Spotify allows it on this device), play just that song, and pause blind straight away
        #    (Spotify's status lags), then confirm. Never through the queue: see Player.play.
        vol = None
        try:
            _, d = pl._call("GET", "/me/player")
            vol = ((d or {}).get("device") or {}).get("volume_percent")
            if vol is not None:
                pl._call("PUT", "/me/player/volume", params={"volume_percent": 0})
        except Exception:
            vol = None
        try:
            pl.play(dict(fr, context_uri=None))
            time.sleep(secs if secs > 0 else 0.15)
            pl.pause()
            st = wait_for_target()
            if st and st["playing"]:
                pl.pause()
        finally:
            if vol is not None:
                try:
                    pl._call("PUT", "/me/player/volume", params={"volume_percent": vol})
                except Exception:
                    pass
        return ("muted play" if vol is not None else "play") + (f" for {secs:g}s" if secs > 0 else " + instant pause")

    def set_switch(self, method):
        if method in ("direct", "pause"):
            self.settings.set("switch", method)
            self.player.switch_method = method

    def set_park_secs(self, v):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return
        if v in (0, 1, 3, 10, 31):
            self.settings.set("park_secs", v)

    def set_park(self, on):
        self.settings.set("park", bool(on))

    def set_offline(self, mode):
        if mode in ("none", "queue", "now"):
            self.settings.set("offline", mode)
            with self.lock:
                self.follow.update(queued=None, pending=None)

    def test_push(self):
        try:
            send_push(self.settings["ntfy_topic"], "Listen Along", "Test notification. It works!")
            self.status = "Test notification sent."
        except Exception as e:
            self.status = f"Notification failed: {e}"

    def play_once(self, fid):
        with self.lock:
            fr = self.friends.get(fid)
        if not fr:
            self.status = "That friend has no activity right now."
            return
        try:
            self.log(f"Play button: \"{fr['title']}\"")
            self.me.update(user_paused=False, away=False, paused_since=None, our_play_at=time.time())
            with self.step_lock:
                try:
                    self.player.my_state()   # so play() knows what you were on before
                except Exception:
                    pass
                self.player.play(fr)
            self._sample_after_play(fr["uri"], fr["name"])
            self.status = f"Playing {fr['title']}"
        except Exception as e:
            self.status = f"Couldn't play: {e}"
            self.log_err("Play button", e)

    def loop(self):
        while True:
            self.heartbeat = time.time()
            try:
                self._loop_once()
            except Exception as e:   # never let one bad poll kill the app
                self.log_err("main loop", e)
                time.sleep(5)

    def _loop_once(self):
        """Song changes first; everything that can wait (notifications, stats, saving) comes after."""
        self._looping = True
        begun, data = time.time(), None
        try:
            data = self._read_friends()
        except Exception as e:
            with self.lock:
                self.error = f"{type(e).__name__}: {e}"
            self.log_err("reading friend activity", e)
        self._step_safe()
        try:
            with self.step_lock:
                self._check_me()
        except RateLimited as e:
            self.status = str(e)
            self.log_err("checking your playback", e)
        except Exception as e:
            self.status = f"Couldn't check your playback: {e}"
            self.log_err("checking your playback", e)
        if data is not None:
            for what, chore in (("notifications", self._check_alerts), ("stats", self._tally),
                                ("playlist saving", self._note_songs)):
                try:
                    chore(data)
                except Exception as e:
                    self.log_err(what, e)
            self.bg.run("record", self._save_safe)
        self.work_secs = time.time() - begun
        time.sleep(self._next_interval())

    def _read_friends(self):
        begun = time.time()
        data = self.feed.read()
        self.read_secs = time.time() - begun
        with self.lock:
            self.friends, self.error = data, None
        return data

    def _save_safe(self):
        try:
            self._save_waiting()
        except Exception as e:
            self.log_err("playlist saving", e)

    def start(self):
        """Start the background loop plus a watchdog that restarts it if it ever dies."""
        self.started_at = self.heartbeat = time.time()

        def run_loop():
            self.loop_thread = threading.Thread(target=self.loop, daemon=True, name="listen-along-loop")
            self.loop_thread.start()

        def watchdog():
            last_update_check = 0
            while True:
                time.sleep(30)
                try:
                    self._maybe_weekly_recap()
                except Exception as e:
                    self.log_err("weekly recap", e)
                if time.time() - last_update_check > 120:
                    last_update_check = time.time()
                    try:
                        found = find_update()
                        if found and found != getattr(self, "update_available", None):
                            self.log(f"update {found['version']} found in Downloads: tap Install update on the page")
                        self.update_available = found
                    except Exception as e:
                        self.log_err("checking for updates", e)
                if not self.loop_thread.is_alive():
                    self.log("ERROR watchdog: the main loop stopped; restarting it")
                    run_loop()
                elif time.time() - self.heartbeat > 180:
                    self.log("WARNING watchdog: no check-in for 3 min (phone asleep, or a slow network call)")
        run_loop()
        threading.Thread(target=watchdog, daemon=True, name="listen-along-watchdog").start()

    END_WINDOW_BEFORE, END_WINDOW_AFTER = 8, 30   # seconds around the end of the current song

    def _in_end_window(self):
        f = self.follow
        if not f["id"] or not f.get("played_at") or not f.get("played_dur"):
            return False
        end = f["played_at"] + f["played_dur"] / 1000
        return end - self.END_WINDOW_BEFORE <= time.time() <= end + self.END_WINDOW_AFTER

    def _my_left_now(self):
        if self.my_left is None:
            return None
        return self.my_left - (time.time() - self.my_left_at) * 1000

    def _next_interval(self):
        left = self._my_left_now()
        near_end = left is not None and left <= 12000 + min(self.work_secs, 10) * 1000
        if near_end or self.follow.get("verify") or self.follow.get("finishing") or self._in_end_window() or self.follow.get("waiting") or self.follow.get("candidate"):
            return 2          # check fast around song changes
        return 5 if self.follow["id"] else POLL_SECONDS

    def _check_me(self):
        """Watches your own Spotify: stops autoplay sneaking in between songs, and notices when you stop."""
        f = self.follow
        fid = f["id"] or (self._park_friend_id() if self.settings["park"] else None)
        if not fid or self.player.mode == "desktop":
            return
        with self.lock:
            fr = self.friends.get(fid)
        # "Live" also covers a friend who only just paused (under the offline threshold): they may carry on,
        # so your copy of their song should stop at its end rather than roll into your own music.
        just_paused = bool(fr and not fr["is_playing"] and f.get("stopped_since")
                           and time.time() - f["stopped_since"] < self.OFFLINE_AFTER)
        following_live = bool(f["id"] and fr and (fr["is_playing"] or just_paused))
        if not following_live and time.time() - self.me["checked"] < 20:
            return
        self.me["checked"] = time.time()
        st = self.player.my_state()
        self.my_cache, self.my_ctx = (time.time(), st["playing"], st["uri"]), st.get("context")
        self._remember_mine(st["uri"])
        self._learn_title(st["uri"])
        song_over = self._their_song_ran_out()   # judged from the check before this one
        if st["playing"]:
            self.my_left, self.my_left_at = st["left"], time.time()
            self.prev = (st["uri"], st["left"], time.time())
        else:
            self.my_left = None
        if self._check_switch_landed(st):
            return

        # 1a. Your copy of their song is about to end and they haven't moved on yet:
        #     pause just before the end so Spotify never starts one of your songs / autoplay.
        if (following_live and st["playing"] and f["played"]
                and st["uri"] == f["played"] and fr["uri"] == f["played"]
                and 0 < st["left"] <= self._no_later_check() and not f.get("waiting")):
            end = time.time() + st["left"] / 1000
            if self.read_secs < 1 and end - time.time() > 2.8:   # one last look at what they're on
                time.sleep(end - time.time() - 2.4)
                try:
                    self._read_friends()
                except Exception:
                    pass
                with self.lock:
                    fr2 = self.friends.get(fid)
                if fr2 and fr2["uri"] != f["played"]:
                    self._step_safe()
                    return
            time.sleep(max(0, end - time.time() - 0.9))
            self.log("your song nearly over, they haven't changed: pausing you")
            self.player.pause()
            f["waiting"] = True
            self.status = f"Waiting for {fr['name']}'s next song..."
            return

        # 1b. Backup: their song ran out on you and something else started (autoplay or your own music).
        #     A song you picked yourself partway through doesn't count.
        if (following_live and st["playing"] and song_over and fr["uri"] == f["played"]
                and st["uri"] and st["uri"] != f["played"] and not f.get("waiting")):
            self.log(f"autoplay/your song started ({self.feed_title(st['uri'])}): pausing you")
            self.player.pause()
            f["waiting"] = True
            self.status = f"Waiting for {fr['name']}'s next song..."
            return
        # 1c. Their song ran out and Spotify just stopped (autoplay off): that isn't you pressing pause.
        if (following_live and not st["playing"] and song_over and not self.me["user_paused"]
                and st["uri"] in (None, f["played"]) and not f.get("waiting")):
            f["waiting"] = True
            self.status = f"Waiting for {fr['name']}'s next song..."
            return
        if f.get("waiting") and fr and (fr["is_playing"] or just_paused) and time.time() - (f.get("played_at") or 0) < 15 * 60:
            return  # we paused you on purpose; don't count it as you stopping
        if f.get("waiting") and f["id"] and fr and not fr["is_playing"] and not st["playing"]:
            # We paused you waiting for their next song, but they've now gone offline: carry on with your music.
            f["waiting"] = False
            self.log(f"{fr['name']} went offline while you waited: carrying on with your own music")
            self.me["our_play_at"] = time.time()
            try:
                self.player.resume()
            except Exception as e:
                self.log_err("resuming your music", e)
            self.status = f"{fr['name']} went offline. Back to your own music."
            return
        f["waiting"] = False

        # 2. You paused / stopped listening
        if st["playing"] and self.me["parked"] and time.time() - self.me.get("parked_at", 0) < 15:
            return   # that's Spotify settling after we set your last played, not you pressing play
        if st["playing"]:
            if (self.me["user_paused"] and not self.me["away"] and st["uri"] == f["played"]
                    and time.time() - (self.me["paused_since"] or 0) < 15):
                self.log("playing again after a moment: carrying on")   # or Spotify's status just hiccuped
            elif self.me["away"] or self.me["user_paused"]:
                # You're back: carry on from their NEXT song, don't yank your pick away now
                if fr and f["id"]:
                    f.update(played=fr["uri"], played_ts=fr.get("timestamp", 0))
                self.log("you pressed play again: listening along resumes from their next song"
                         if f["id"] else "you're listening again")
                self.status = "Welcome back. Listening along again from their next song." if f["id"] else self.status
            self.me.update(paused_since=None, away=False, parked=False, user_paused=False, park_tries={})
            return
        if time.time() - self.me["our_play_at"] < 8:
            return   # Spotify's status lags just after we start a song; not a real pause
        if not self.me["user_paused"]:
            self.me.update(user_paused=True, paused_since=time.time())
            if f["id"]:
                self.log("you paused: listen along won't start songs on you until you press play")
        since = self.me["paused_since"] or time.time()
        if self.me["away"] and self.me["parked"] and self.settings["park"] and fr:
            self._recheck_last_played(fr, st)
        if not self.me["away"] and time.time() - since >= self.AWAY_AFTER:
            self.me["away"] = True
            if f["id"]:
                self.status = "You stopped listening, so listen along is paused until you play something."
            # Only if you stopped on a song listen along gave you: your own music stays as you left it.
            if self.settings["park"] and fr and not self.me["parked"] and self._on_their_song(st["uri"]):
                self.me["parked"] = True
                self.me["parked_at"] = time.time()
                self.log(f"you've been paused {self.AWAY_AFTER // 60} min: setting your last played to \"{fr['title']}\"")
                try:
                    how = self._park_quietly(fr)
                    self.me["parked_at"] = time.time()
                    self.log(f"set your last played to \"{fr['title']}\" ({how})")
                    self.status = (f"You stopped listening. Left \"{fr['title']}\" ({fr['name']}'s last song) "
                                   "as your last played. Press play in Spotify to resume it.")
                except Exception as e:
                    self.log_err("setting last played", e)
                    self.status = f"You stopped listening (couldn't set last played: {e})"

    def _no_later_check(self):
        """With this many ms left, the song would end before the next check: deal with its ending now."""
        return min(max(4500, (self.work_secs + 2) * 1000 + 1200), 12000)

    def _their_song_ran_out(self):
        """Going by the last time we saw you playing, has the song listen along gave you reached its end?"""
        return bool(self.prev and self.follow["played"] and self.prev[0] == self.follow["played"]
                    and self.prev[1] - (time.time() - self.prev[2]) * 1000 <= 2500)

    def _check_switch_landed(self, st):
        """Spotify sometimes says OK to a switch and then doesn't do it. If you're still on the song from
        before a few seconds later, send it again (twice at most)."""
        v = self.follow.get("verify")
        if not v:
            return False
        # Or the old song was about to end, and autoplay followed it instead of theirs (same length: it IS theirs)
        ran_on = (st["uri"] not in (None, v["fr"]["uri"]) and v["ends"] <= time.time() and v["ends"] - v["at"] < 10
                  and not v["tries"] and abs(st.get("dur", 0) - (v["fr"].get("duration_ms") or 0)) > 1500)
        if (st["uri"] != v["before"] and not ran_on) or v["tries"] >= 2:
            self.follow["verify"] = None
            return False
        if time.time() - v["at"] < 4:
            return True    # its status may just be behind: decide nothing yet
        self.log(f"Spotify didn't switch you to \"{v['fr']['title']}\": trying again")
        self.player.play(dict(v["fr"], context_uri=None))   # if this fails, the next check tries again
        v["tries"] += 1
        v["at"] = self.me["our_play_at"] = time.time()
        return True

    AWAY_AFTER = 120     # seconds paused before "you stopped listening"
    FINISH_MS = 15000    # let a song finish if this little of it is left when they change song
    OFFLINE_AFTER = 90   # seconds stopped before it counts as "offline" (ignores short pauses)

    def _check_alerts(self, data):
        now_t = time.time()
        first = self.was_playing is None
        if first:
            self.offline = {fid for fid, fr in data.items() if not fr["is_playing"]}
            self.stopped_since = {}
        for fid in self.settings["notify"]:
            fr = data.get(fid)
            if not fr:
                continue
            if fr["is_playing"]:
                self.stopped_since.pop(fid, None)
                if fid in self.offline and not first and fr["title"] == LOADING:   # name the song if we can
                    waits = self.__dict__.setdefault("_title_wait", {})
                    if now_t - waits.setdefault(fid, now_t) < 30:
                        continue
                self.__dict__.get("_title_wait", {}).pop(fid, None)
                if fid in self.offline and not first:
                    self._push(f"{fr['name']} is listening",
                               f"{fr['name']} started listening: {fr['title']} - {fr['artist']}",
                               track_url(fr["uri"]))
                self.offline.discard(fid)
            else:
                since = self.stopped_since.setdefault(fid, now_t)
                if fid not in self.offline and now_t - since >= self.OFFLINE_AFTER:
                    self.offline.add(fid)
                    self._push(f"{fr['name']} went offline",
                               f"{fr['name']} stopped listening. Last song: {fr['title']} - {fr['artist']}",
                               track_url(fr["uri"]))
        self.was_playing = {fid: fr["is_playing"] for fid, fr in data.items()}

    def _push(self, title, msg, url):
        if getattr(self, "_looping", False):   # sending can take 10s: never hold up the main loop
            threading.Thread(target=self._push_now, args=(title, msg, url), daemon=True).start()
        else:
            self._push_now(title, msg, url)

    def _push_now(self, title, msg, url):
        try:
            send_push(self.settings["ntfy_topic"], title, msg, url)
            self.log(f"notification sent: {title}")
        except Exception as e:
            self.status = f"Notification failed: {e}"
            self.log_err("sending notification", e)

    def _step_safe(self):
        try:
            with self.step_lock:
                self._step()
        except RateLimited as e:
            self.status = str(e)
            self.log_err("switching songs", e)
        except Exception as e:
            self.status = f"Listen-along error: {e}"
            self.log_err("switching songs", e)

    def _step(self):
        with self.lock:
            fid = self.follow["id"]
            fr = self.friends.get(fid) if fid else None
            f = self.follow
        if not fr or self.me["away"] or self.me.get("user_paused"):
            return   # you paused (or stopped listening): don't start music on you
        uri = fr["uri"]
        ts = fr.get("timestamp") or 0
        now = time.time()
        if uri != f["played"] and ts and f.get("played_ts") and ts < f["played_ts"]:
            # The feed sometimes shows an older song again for a moment. If it sticks, it's real.
            if (f.get("older") or [None])[0] != uri:
                f["older"] = [uri, now]
            if now - f["older"][1] < 10:
                return
        else:
            f["older"] = None
        if fr["is_playing"]:
            f["stopped_since"] = None
            f["armed"] = True          # they're live: the offline action may run once when they stop
            dur = fr.get("duration_ms") or 0
            if uri == f["played"] and not f.get("played_dur"):
                f["played_dur"] = dur     # song details arrived after we started it
            # On repeat: same song, but it started again about one song length later
            again = bool(uri == f["played"] and f.get("waiting") and ts and f.get("played_ts")
                         and ts - f["played_ts"] >= max(0.8 * dur, 30000))
            if uri != f["played"] or again:
                # Skipping fast? Wait until they settle on a song (seen twice, 2s apart) so you
                # don't get dragged through songs they've already skipped past.
                if f.get("played_at") and now - f["played_at"] < 20 and not again:
                    if f.get("candidate") != uri:
                        f.update(candidate=uri, candidate_at=now)
                        return
                    if now - f["candidate_at"] < 2:
                        return
                f["candidate"] = None
                started = dict(played=uri, played_ts=ts, played_dur=dur, queued=None, pending=None, waiting=False,
                               verify=None)
                try:
                    before = self.player.my_state()
                except Exception:
                    before = {"playing": False, "uri": None, "left": 0}
                looked = time.time()
                if (f["played"] and before["uri"] == f["played"] and not before["playing"] and not f.get("waiting")
                        and not self._their_song_ran_out() and now - self.me["our_play_at"] >= 8):
                    return   # you just paused: _check_me takes it from here
                if not f["played"] and not f.get("asked") and not before["playing"]:
                    # Listen Along just restarted (an update, say) and you aren't playing anything: stay quiet
                    self.me.update(user_paused=True, paused_since=now)
                    self.log("started while you're not playing: listen along won't start songs on you until you press play")
                    self.status = f"Press play in Spotify to join {fr['name']}."
                    return
                if before["uri"] == uri and before["playing"] and not again:
                    self.log(f"{fr['name']} -> \"{fr['title']}\": you're already on it")
                    f.update(started, played_at=time.time() - max(0, dur - before["left"]) / 1000)
                    self.status = f"With {fr['name']}: {fr['title']}"
                    return
                ending = before["playing"] and before["uri"] == f["played"] and 900 < before["left"] <= self.FINISH_MS
                f["finishing"] = bool(ending and before["left"] > self._no_later_check())
                if f["finishing"]:   # keep checking meanwhile, in case they skip again or you pause
                    self.status = f"Letting your song finish, then {fr['title']}"
                    return
                self.log(f"{fr['name']} -> \"{fr['title']}\": switching you ({self.settings['switch']}); "
                         f"you were on {self.feed_title(before['uri'])}, {int(before['left'] / 1000)}s left")
                # You run a few seconds behind them: let the end of the song play out instead of cutting it off
                if ending:
                    time.sleep((before["left"] - 900) / 1000)
                self.me["our_play_at"] = time.time()
                self.player.play(fr)
                self.me["our_play_at"] = time.time()
                self._sample_after_play(uri, fr["name"])
                f.update(started, played_at=time.time())
                if before["uri"] and before["uri"] != uri:
                    f["verify"] = {"fr": fr, "before": before["uri"], "at": time.time(), "tries": 0,
                                   "ends": looked + before["left"] / 1000 if before["playing"] else 0}
                self.status = f"With {fr['name']}: {fr['title']}"
            return
        # Friend stopped / closed Spotify. Short pauses (e.g. while skipping) don't count.
        f["candidate"] = None
        f["finishing"] = False
        since = f.get("stopped_since") or now
        f["stopped_since"] = since
        if f["pending"] and f["pending"]["uri"] == uri:
            self._play_when_mine_ends(fr)   # finish the one offline action already under way
            return
        if not f.get("armed"):
            return   # offline action only runs once, when they first go offline: you're free to play anything
        if f["played"] and now - since < self.OFFLINE_AFTER:
            return
        f["armed"] = False
        if self.settings["offline"] == "none":
            self.status = f"{fr['name']} isn't listening right now. You'll join in when they start again."
            return
        if self.settings["offline"] == "now":
            if uri != f["played"]:
                self.log(f"{fr['name']} offline 90s+: switching you to their last song \"{fr['title']}\"")
                self.player.play(fr)
                f.update(played=uri, played_ts=ts, played_at=None, queued=None, pending=None, waiting=False)
                self.status = f"{fr['name']} went offline. Switched to their last song: {fr['title']}"
            return
        if uri in (f["played"], f["queued"]):
            return
        try:
            self.player.queue(uri)
            self.log(f"{fr['name']} offline 90s+: queued their last song \"{fr['title']}\" after yours")
            f.update(queued=uri, played=uri, pending=None)
            self.status = f"{fr['name']} is offline. \"{fr['title']}\" plays after your song."
        except RateLimited:
            raise
        except Exception:
            f.update(queued=uri, pending=fr)
            self._play_when_mine_ends(fr)

    def _play_when_mine_ends(self, fr):
        if self.player.mode == "desktop":
            self.status = f"{fr['name']} is offline (queueing needs Premium + the Web API)."
            return
        if time.time() < getattr(self, "_next_end_check", 0):
            return
        playing, left = self.player.remaining()
        self._next_end_check = time.time() + min(max(left / 1000 - POLL_SECONDS, 0), 20) if playing else time.time() + 20
        if playing and left <= (POLL_SECONDS + 1) * 1000:   # never start music while you're paused
            time.sleep(max(0, left - 300) / 1000)
            self.log(f"your song ended: playing {fr['name']}'s last song \"{fr['title']}\"")
            self.player.play(fr)
            self.follow.update(played=fr["uri"], pending=None, armed=False)
            self.status = f"Your song ended. Now: {fr['title']} ({fr['name']}'s last song)"

    def _stats_cached(self):
        """The page asks every 3 seconds; adding up months of stats that often is slow on a phone."""
        hit = getattr(self, "_stats_hit", None)
        if not hit or time.time() - hit[0] >= 20:
            try:
                hit = self._stats_hit = (time.time(), self.stats_summary())
            except RuntimeError:   # the main loop added a song while we were counting
                if not hit:
                    raise
        return hit[1]

    def snapshot(self):
        you, stats = self._you_card(), self._stats_cached()   # not under the lock: the main loop needs it
        with self.lock:
            fl = sorted(self.friends.values(), key=lambda x: (x["id"] not in self.settings["pins"], not x["is_playing"], -x["timestamp"]))
            return {"friends": fl, "pins": self.settings["pins"], "profiles": True, "following": self.follow["id"], "status": self.status,
                    "error": self.error, "player": ("Spotify app" if self.player.mode == "desktop" else self.player.mode),
                    "notify": self.settings["notify"], "offline": self.settings["offline"], "park": self.settings["park"], "park_secs": self.settings["park_secs"],
                    "version": VERSION, "whats_new": WHATS_NEW, "shell_url": SHELL_URL,
                    "moments": self.settings["moments"], "recap": self.settings["recap"],
                    "seen_version": self.settings.data.get("seen_version"),
                    "update": getattr(self, "update_available", None),
                    "alive_s": round(time.time() - getattr(self, "heartbeat", time.time())),
                    "uptime_s": round(time.time() - getattr(self, "started_at", time.time())),
                    "you": you, "switch": self.settings["switch"], "stats": stats, "save_off": self.settings["save_off"],
                    "playlists": self.settings["playlists"], "events": self.events[-self.LOG_SHOWN:],
                    "topic": self.settings["ntfy_topic"], "phone_url": self.phone_url}


# --------------------------------------------------------------------------- #
# Web page (works on the PC and in your phone's browser)
# --------------------------------------------------------------------------- #
PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Listen Along</title>
<link rel="manifest" href="/manifest.webmanifest?k=__KEY__"><meta name="theme-color" content="#121212">
<link rel="icon" type="image/png" href="/icon-192.png"><link rel="apple-touch-icon" href="/icon-192.png">
<meta name="mobile-web-app-capable" content="yes"><style>
:root{--bg:#0d1117;--panel:#161b22;--line:#2a313c;--text:#e6edf3;--dim:#8b949e;--accent:#3fb950;--warn:#d29922;--bad:#f85149;--blue:#388bfd}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
body{padding:max(16px,env(safe-area-inset-top)) 14px max(28px,env(safe-area-inset-bottom));max-width:560px;margin:0 auto}
header{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:6px}
h1{font-size:19px;margin:0;letter-spacing:.3px}h1 small{color:var(--dim);font-weight:500;font-size:12px;margin-left:6px}
.pill{border:1px solid var(--line);color:var(--dim);border-radius:999px;padding:5px 11px;font-size:12.5px;display:flex;gap:7px;align-items:center;white-space:nowrap}
.pill .dot{width:8px;height:8px;border-radius:50%;background:var(--dim)}.pill.ok .dot{background:var(--accent)}
.pill.stale .dot{background:var(--warn)}.pill.off .dot{background:var(--bad)}.pill.busy .dot{animation:pulse 1s infinite}
@keyframes pulse{50%{opacity:.2}}
.s{color:var(--dim);font-size:13px;margin:6px 2px}.err{color:var(--bad);font-size:13px;margin:4px 2px}
.lbl{font-size:11.5px;color:var(--dim);text-transform:uppercase;letter-spacing:1px;margin:20px 4px 8px}
.c,.you,.banner,details.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;margin:10px 0}
.c,.you,.banner{padding:14px}
.c.on{border-color:var(--accent);box-shadow:inset 0 0 0 1px var(--accent)}
.n{font-weight:650;font-size:15.5px;display:flex;align-items:center;gap:7px;flex-wrap:wrap}.d{color:var(--dim);font-weight:400;font-size:13px}
.lg{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12.5px;color:var(--dim);margin:6px 0 2px}.lg i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
.sr{margin:14px 0}.sr .h{display:flex;justify-content:space-between;gap:10px;font-size:14px;font-weight:600}.sr .h span{color:var(--dim);font-weight:400;white-space:nowrap}
.sb{display:flex;gap:2px;height:14px;margin:6px 0;border-radius:4px;overflow:hidden}.sb i{min-width:2px}.sr .v{font-size:12.5px;color:var(--dim)}
.nm{background:none;border:0;border-radius:6px;padding:8px 0;margin:-8px 0;font:inherit;text-align:left;color:inherit}.nm::after{content:"\\203A";color:var(--dim);margin-left:7px;font-weight:400}
dialog{color:var(--text);background:var(--panel);border:1px solid var(--line);border-bottom:0;border-radius:16px 16px 0 0;padding:0 16px 24px;margin:auto auto 0;width:100%;max-width:520px;max-height:88vh;overflow:auto;overscroll-behavior:contain}
dialog::backdrop{background:rgba(1,4,9,.65)}@media(min-width:640px){dialog{margin:auto;border-bottom:1px solid var(--line);border-radius:16px}}
.ph{position:sticky;top:0;background:var(--panel);display:flex;justify-content:space-between;align-items:center;padding:14px 0 8px;font-size:18px;font-weight:650;z-index:1}
.pr{display:flex;align-items:center;gap:8px;border-bottom:1px solid var(--line)}.pr:last-child{border:0}
.pr>a,.pr>div{flex:1;min-width:0;padding:10px 0;color:inherit;text-decoration:none;font-size:14.5px;overflow-wrap:anywhere}.pr small{display:block;color:var(--dim);font-size:12.5px;margin-top:2px}
.pr .badge{margin-left:6px}.tk1{width:44px;height:44px;padding:0;flex:none;color:var(--accent);font-size:17px}
.c{position:relative}.c .n{padding-right:40px}
.pin{position:absolute;top:2px;right:2px;width:44px;height:44px;padding:0;border:0;display:grid;place-items:center;color:var(--dim)}
.pin svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linejoin:round;stroke-linecap:round}
.pin.on{color:var(--accent)}.pin.on svg{fill:currentColor}
.t{margin:8px 0 0;font-size:17px;font-weight:600;line-height:1.3}.a{color:var(--dim);font-size:13.5px}
.x{color:var(--dim);font-size:12.5px;margin-top:6px}.x a{color:var(--accent);font-weight:600;margin-left:6px;text-decoration:none}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#484f58;flex:0 0 auto}
.p .dot{background:var(--accent);box-shadow:0 0 0 3px rgba(63,185,80,.2)}
.btns{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}.c .btns button{padding:8px 14px;font-size:14px}
button{font:inherit;cursor:pointer;border-radius:999px;padding:8px 14px;font-size:14px;font-weight:600;border:1px solid var(--line);
 background:transparent;color:var(--text);margin:0}
button.g{background:var(--accent);border-color:var(--accent);color:#0d1117}button:active{transform:scale(.97)}
button.wide{width:100%;padding:12px;margin-top:6px}
select{background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:10px;padding:8px 10px;font:inherit;font-size:14px;max-width:62%}
.set{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:11px 0;border-bottom:1px solid var(--line);font-size:14px}
.set:last-child,.chk:last-child{border-bottom:none}
label.chk{display:flex;gap:10px;align-items:flex-start;padding:11px 0;font-size:14px;border-bottom:1px solid var(--line)}
input[type=checkbox]{accent-color:var(--accent);width:18px;height:18px;margin:1px 0 0;flex:0 0 auto}
details.card>summary{padding:14px;font-weight:650;cursor:pointer;list-style:none;display:flex;justify-content:space-between;align-items:center}
details.card>summary::-webkit-details-marker{display:none}
details.card>summary::after{content:"\\203A";color:var(--dim);font-size:22px;line-height:1;transform:rotate(90deg);transition:transform .15s}
details.card[open]>summary::after{transform:rotate(-90deg)}
.in{padding:0 14px 14px}
.banner{border-color:var(--accent);background:linear-gradient(rgba(63,185,80,.08),rgba(63,185,80,.08)),var(--panel);font-size:14px}
.banner ul{margin:8px 0 6px 18px;padding:0}.banner li{margin:4px 0}.banner.bad{border-color:var(--bad);background:linear-gradient(rgba(248,81,73,.08),rgba(248,81,73,.08)),var(--panel)}
.you{background:linear-gradient(135deg,rgba(63,185,80,.10),rgba(56,139,253,.07)),var(--panel)}
.badge{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:600;border:1px solid var(--line);color:var(--dim)}
.badge.g{background:var(--accent);border-color:var(--accent);color:#0d1117}.badge.w{border-color:var(--warn);color:var(--warn)}
code{background:var(--bg);border:1px solid var(--line);padding:1px 6px;border-radius:6px;font-size:13px}
#qr{background:#fff;padding:8px;display:inline-block;margin-top:8px;border-radius:10px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px;margin:10px 0}
.tile{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.tile .tv{font-size:21px;font-weight:700;color:var(--text)}.tile .tk{font-size:12px;color:var(--dim)}
.cw{position:relative;height:200px;margin:6px 0 14px}.ct{font-weight:650;margin:16px 0 4px;font-size:14px}
.top li{margin:4px 0;font-size:13.5px}.top{padding-left:20px;margin:4px 0}
table.st{width:100%;border-collapse:collapse;font-size:13px}table.st td,table.st th{padding:7px 4px;text-align:left;border-bottom:1px solid var(--line)}
table.st th{color:var(--dim);font-weight:600}
pre#ev{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;color:var(--dim);margin:0;max-height:60vh;overflow:auto}
footer{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0 6px}
</style><script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script></head>
<body>
<header><h1>Listen Along<small id="ver"></small></h1><div class="pill busy" id="pill"><span class="dot"></span>Connecting</div></header>
<div class="s" id="st"></div><div class="err" id="er"></div>
<div id="down"></div><div id="upd"></div><div id="wn"></div><div id="shellLink"></div>
<div id="you"></div>
<div class="lbl">Friends</div>
<div id="l"></div>
<dialog id="prof" aria-label="Friend profile"><div id="profIn"></div></dialog>
<div class="lbl">More</div>
<details id="statsBox" class="card" ontoggle="if(this.open){chartsAt=0;drawStats(lastS)}"><summary>Listening stats</summary><div class="in">
<div class="set" style="padding-top:0"><select id="per" onchange="statsPer=this.value;chartsAt=0;drawStats(lastS)"><option>Today</option><option>Last 7 days</option><option>All time</option></select>
<select id="sfr" onchange="statsFr=this.value;chartsAt=0;drawStats(lastS)"></select></div>
<div class="s" id="since"></div>
<div class="tiles" id="tiles"></div>
<div class="ct">Listening per day (last 30 days)</div><div class="cw"><canvas id="chDay"></canvas></div>
<div class="ct">Time together per day</div><div class="cw"><canvas id="chTog"></canvas></div>
<div class="ct">When you listen, by hour of day (<span id="hrPer"></span>)</div><div class="cw"><canvas id="chHr"></canvas></div>
<div class="ct">What everyone plays from (<span id="srcPer"></span>)</div><div id="src"></div>
<div class="ct">Their top artists (all time)</div><ol class="top" id="tArt"></ol>
<div class="ct">Their top songs (all time)</div><ol class="top" id="tSong"></ol>
<div class="ct">Songs you've shared most (both playing at the same time)</div><ol class="top" id="tShared"></ol>
<div class="ct">Everyone</div><div id="stt"></div>
<p class="s">Counts friends with saving on (&#128190;). A play counts after 20 seconds on a song.</p></div></details>
<details class="card"><summary>Listen along settings</summary><div class="in">
<div class="set"><span>When they go offline</span><select id="off" onchange="api('/api/offline',{mode:this.value}).then(draw)">
<option value="none">Leave my music alone</option><option value="queue">Play their last song after mine</option><option value="now">Switch to it straight away</option></select></div>
<div class="set"><span>Switch songs by</span><select id="sw" onchange="api('/api/switch',{method:this.value}).then(draw)">
<option value="direct">Direct (A)</option><option value="pause">Pause, then play (B)</option></select></div>
<label class="chk"><input type="checkbox" id="park" onchange="api('/api/park',{on:this.checked}).then(draw)">
<span>When I stop while on one of their songs (paused 2 min), leave their last song as my last played</span></label>
<div class="set"><span>Play it for</span><select id="psec" onchange="api('/api/park_secs',{secs:this.value}).then(draw)">
<option value="0">An instant (quietest)</option><option value="1">1 second</option><option value="3">3 seconds</option>
<option value="10">10 seconds</option><option value="31">31 seconds (real play)</option></select></div></div></details>
<details class="card"><summary>Notifications</summary><div class="in">
<p class="s" style="margin-top:0">1. Install the free <b>ntfy</b> app (Play Store).<br>2. Tap +, subscribe to <code id="tp"></code> (server ntfy.sh).<br>
3. Tap the bell on a friend: you get a ping when they start listening and when they go offline. Tapping it opens the song.</p>
<label class="chk"><input type="checkbox" id="mom" onchange="api('/api/toggle',{key:'moments',on:this.checked}).then(draw)"><span>Sync moments: when a friend with the bell on and I land on the same song by ourselves</span></label>
<label class="chk"><input type="checkbox" id="rec" onchange="api('/api/toggle',{key:'recap',on:this.checked}).then(draw)"><span>Weekly recap every Sunday from 7pm</span></label>
<div class="btns"><button onclick="api('/api/testpush',{}).then(draw)">Send test notification</button>
<button onclick="api('/api/recap_now',{}).then(draw)">Send recap now</button></div></div></details>
<details class="card"><summary>Other devices</summary><div class="in"><p class="s" style="margin-top:0">On the same Wi-Fi as the computer running Listen Along: scan this, then add it to your home screen.</p>
<div id="qr"></div><p class="s" id="pu" style="word-break:break-all"></p></div></details>
<details class="card"><summary>Debug log</summary><div class="in">
<button class="wide" id="svlog" onclick="saveLog()">Save log to Downloads</button><p class="s" id="svmsg" role="status">Saves the full log as a text file you can attach to a chat.</p><pre id="ev"></pre></div></details>
<footer><button onclick="doRestart()">Restart Listen Along</button></footer>
<script>
const SHELL=!!window.LA_SHELL;const BASE=SHELL?'http://127.0.0.1:8777':'';
const _u=new URLSearchParams(location.search),_h=new URLSearchParams(location.hash.slice(1));
let K=_u.get('k')||_h.get('k')||(()=>{try{return localStorage.getItem('la_key')}catch(e){return null}})();
try{if(K)localStorage.setItem('la_key',K)}catch(e){}
if(SHELL&&_h.get('k')&&history.replaceState)history.replaceState(null,'',location.pathname);
if('serviceWorker' in navigator){navigator.serviceWorker.register('sw.js').catch(()=>{})}let qrDone=false;
async function api(p,b){const r=await fetch(BASE+p+'?k='+encodeURIComponent(K||''),b?{method:'POST',body:JSON.stringify(b)}:{});
 if(!r.ok)throw new Error('HTTP '+r.status);return r.json()}
async function saveLog(){const m=document.getElementById('svmsg');m.textContent='Saving...';let r;
 try{r=await api('/api/savelog',{})}catch(e){m.textContent="Couldn't save it. Is Listen Along running and up to date?";return}
 if(!r.saved){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([r.text],{type:'text/plain;charset=utf-8'}));a.download=r.name;
  document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000)}
 m.textContent=(r.saved?'Saved to your Downloads folder: ':'Downloaded by your browser: ')+r.name}
const START_URL='intent:#Intent;action=android.intent.action.MAIN;category=android.intent.category.LAUNCHER;package=com.termux;end';
function setDown(on,why){const pill=document.getElementById('pill'),d=document.getElementById('down');
 if(!on){d.innerHTML='';return}
 pill.className='pill off';pill.innerHTML='<span class="dot"></span>Not running';
 if(SHELL&&!K){d.innerHTML=`<div class="banner bad"><b>Not paired yet</b><p class="s">Open Listen Along once from your Termux shortcut, then tap <b>Open as app</b> on that page. That links this app to it.</p></div>`;return}
 d.innerHTML=`<div class="banner bad"><b>Listen Along isn't running</b><p class="s">Start it in Termux, then come back: this page reconnects by itself.</p>
 <a href="${START_URL}"><button class="g wide">Start Listen Along (opens Termux)</button></a>
 <p class="s">Or tap your ListenAlong Termux shortcut. If this keeps happening, set Termux's battery use to Unrestricted.</p></div>`}
function ago(ms){const m=Math.round((Date.now()-ms)/60000);return m<1?'now':m<60?m+'m ago':Math.round(m/60)+'h ago'}
let statsPer='Today',lastS=null,statsFr=null,chartsAt=0,charts={};
const C={you:'#338ced',them:'#e76624',same:'#00a888',diff:'#d28e05',grid:'#2a313c',txt:'#8b949e',surf:'#161b22'};
function hm(sec){sec=Math.round(sec||0);const h=Math.floor(sec/3600),m=Math.round((sec%3600)/60);return h?`${h}h ${m}m`:`${m}m`}
function mins(x){return Math.round((x||0)/6)/10}
function tile(v,k){return `<div class="tile"><div class="tv">${v}</div><div class="tk">${k}</div></div>`}
function mkChart(id,cfg){if(!window.Chart)return;const el=document.getElementById(id);
 if(charts[id]){charts[id].data=cfg.data;charts[id].update('none');return}
 Chart.defaults.color=C.txt;Chart.defaults.font.family='system-ui,sans-serif';
 charts[id]=new Chart(el,cfg)}
function baseOpts(stacked){return{responsive:true,maintainAspectRatio:false,animation:false,
 interaction:{mode:'index',intersect:false},
 plugins:{legend:{position:'top',align:'start',labels:{boxWidth:10,boxHeight:10,usePointStyle:true,pointStyle:'rectRounded'}},
  tooltip:{callbacks:{label:c=>`${c.dataset.label}: ${hm((c.raw||0)*60)}`}}},
 scales:{x:{stacked,grid:{display:false},ticks:{maxRotation:0,autoSkip:true,maxTicksLimit:8}},
  y:{stacked,beginAtZero:true,grid:{color:C.grid},border:{display:false},title:{display:true,text:'minutes'}}}}}
function bar(label,data,color){return{label,data,backgroundColor:color,borderColor:C.surf,borderWidth:{top:0,left:2,right:2,bottom:0},
 borderRadius:4,borderSkipped:'start',maxBarThickness:14}}
const SRC=[['playlist','Playlists','#338ced'],['album','Albums','#e76624'],['single','Single songs','#00a888'],['mix','Spotify mixes','#d28e05'],['liked','Liked Songs','#b56be0'],['other','Other','#6e7681']];
function drawSrc(p){const sum=o=>Object.values(o||{}).reduce((a,b)=>a+b,0);
 const rows=[['You',p.me_src],...Object.values(p.friends).map(f=>[f.name,f.src]).sort((a,b)=>sum(b[1])-sum(a[1]))].filter(r=>sum(r[1])>=60);
 const used=SRC.filter(([k])=>rows.some(r=>(r[1][k]||0)>0));
 document.getElementById('srcPer').textContent=statsPer.toLowerCase();
 document.getElementById('src').innerHTML=!rows.length?'<p class="s">Nothing yet. This fills in as people listen.</p>':
 `<div class="lg">${used.map(([,n,c])=>`<span><i style="background:${c}"></i>${n}</span>`).join('')}</div>`+rows.map(([name,o])=>{const t=sum(o),on=SRC.filter(([k])=>o[k]>0);
 return `<div class="sr"><div class="h">${esc(name)}<span>${hm(t)}</span></div><div class="sb">${on.map(([k,n,c])=>`<i style="flex:${o[k]} 0 0;background:${c}" title="${n}: ${hm(o[k])}"></i>`).join('')}</div>
 <div class="v">${on.slice().sort((a,b)=>o[b[0]]-o[a[0]]).map(([k,n])=>{const q=Math.round(100*o[k]/t);return n+' '+(q||'<1')+'%'}).join(' &middot; ')}</div></div>`}).join('')
 +'<p class="s">Yours leaves out songs listen along picked for you.</p>'}
function drawStats(s){if(!s||!s.stats)return;const st=s.stats,p=st.periods[statsPer];if(!p)return;
 const ids=Object.keys(st.periods['All time'].friends);
 const sel=document.getElementById('sfr');
 if(!statsFr||!ids.includes(statsFr))statsFr=(ids.includes(s.following)?s.following:ids[0])||null;
 sel.innerHTML=ids.map(id=>`<option value="${id}" ${id===statsFr?'selected':''}>${esc(st.periods['All time'].friends[id].name)}</option>`).join('');
 document.getElementById('since').textContent=st.started?`Recording since ${st.started}`:'';
 const f=(p.friends[statsFr])||{them:0,same:0,diff:0,plays:0,them_h:Array(24).fill(0),days_together:0,name:''};
 const sync=p.me?Math.round(100*f.same/p.me):0;
 document.getElementById('tiles').innerHTML=tile(hm(p.me),'You listened')+tile(hm(f.them),(esc(f.name)||'They')+' listened')
  +tile(hm(f.same),'Together, same song')+tile(hm(f.diff),'Together, different')
  +tile(sync+'%','Of your listening in sync')+tile(f.plays||0,'Songs they played')
  +(statsPer==='Today'?'':tile(f.days_together||0,'Days you overlapped'));
 const rows=Object.values(p.friends).map(x=>`<tr><td>${esc(x.name)}</td><td>${hm(x.them)}</td><td>${hm(x.same)}</td><td>${hm(x.diff)}</td></tr>`).join('');
 document.getElementById('stt').innerHTML=`<table class="st"><tr><th>Friend</th><th>They listened</th><th>Together, same</th><th>Together, different</th></tr>${rows||'<tr><td colspan="4">No data yet</td></tr>'}</table>`;
 const top=(st.top||{})[statsFr]||{songs:[],artists:[]};
 document.getElementById('tArt').innerHTML=top.artists.map(([a,n])=>`<li>${esc(a)} <span class="d">· ${n} plays</span></li>`).join('')||'<li class="d">Nothing yet</li>';
 document.getElementById('tSong').innerHTML=top.songs.map(([t,a,n])=>`<li>${esc(t)} <span class="d">· ${esc(a)} · ${n}x</span></li>`).join('')||'<li class="d">Nothing yet</li>';
 document.getElementById('hrPer').textContent=statsPer.toLowerCase();drawSrc(p);
 if(!document.getElementById('statsBox').open||Date.now()-chartsAt<15000)return;chartsAt=Date.now();
 const labels=st.daily.map(d=>{const x=new Date(d.day+'T00:00');return x.getDate()+'/'+(x.getMonth()+1)});
 const fd=st.daily.map(d=>d.friends[statsFr]||{them:0,same:0,diff:0});
 const line=(label,data,color)=>({label,data,borderColor:color,backgroundColor:color,borderWidth:2,pointRadius:0,pointHoverRadius:5,tension:0});
 mkChart('chDay',{type:'line',data:{labels,datasets:[line('You',st.daily.map(d=>mins(d.me)),C.you),line(f.name||'Them',fd.map(x=>mins(x.them)),C.them)]},options:baseOpts(false)});
 mkChart('chTog',{type:'bar',data:{labels,datasets:[bar('Same song',fd.map(x=>mins(x.same)),C.same),bar('Different songs',fd.map(x=>mins(x.diff)),C.diff)]},options:baseOpts(true)});
 const hl=[...Array(24).keys()].map(h=>(h%12||12)+(h<12?'am':'pm'));
 mkChart('chHr',{type:'line',data:{labels:hl,datasets:[line('You',p.me_h.map(mins),C.you),line(f.name||'Them',(f.them_h||[]).map(mins),C.them)]},options:baseOpts(false)});
}
function agoS(sec){sec=sec||0;return sec<90?sec+'s':sec<5400?Math.round(sec/60)+'m':Math.round(sec/3600)+'h'}
let updating=false;
async function doUpdate(){if(updating)return;updating=true;const b=document.getElementById('upd');
 b.innerHTML='<div class="banner">Installing update...</div>';
 let r;try{r=await api('/api/update',{})}catch(e){r={ok:false,msg:'Lost connection during install'}}
 b.innerHTML=`<div class="banner">${esc(r.msg||'')}</div>`;
 if(r.ok&&String(r.msg).includes('restarting')){for(let i=0;i<40;i++){await new Promise(x=>setTimeout(x,1500));
  try{await api('/api/state');location.reload();return}catch(e){}}}
 updating=false}
async function doRestart(){if(!confirm('Restart Listen Along?'))return;
 let r;try{r=await api('/api/restart',{})}catch(e){r={msg:'restarting'}}
 document.getElementById('st').textContent=r.msg==='restarting'?'Restarting...':r.msg;
 if(r.msg==='restarting'){for(let i=0;i<40;i++){await new Promise(x=>setTimeout(x,1500));try{await api('/api/state');location.reload();return}catch(e){}}}}
function drawExtras(s){
 document.getElementById('ver').textContent='v'+s.version;
 const shl=document.getElementById('shellLink');let hide=false;try{hide=localStorage.getItem('la_hide_app')==='1'}catch(e){}
 shl.innerHTML=(!SHELL&&s.shell_url&&location.hostname==='127.0.0.1'&&!hide)?`<div class="banner"><b>Use it as an app</b><p class="s">Opens in its own window, separate from your browser tabs.</p>
 <div class="btns"><a href="${s.shell_url}#k=${encodeURIComponent(K)}"><button class="g">Open as app</button></a><button onclick="try{localStorage.setItem('la_hide_app','1')}catch(e){};draw()">Hide</button></div></div>`:'';
 document.getElementById('mom').checked=!!s.moments;document.getElementById('rec').checked=!!s.recap;
 const stale=s.alive_s>60;
 const pill=document.getElementById('pill');
 pill.className='pill '+(stale?'stale':'ok');pill.innerHTML=`<span class="dot"></span>${stale?'Stale: ':''}checked ${agoS(s.alive_s)} ago`;
 if(!updating)document.getElementById('upd').innerHTML=s.update?`<div class="banner">Update <b>v${esc(s.update.version)}</b> is in your Downloads. <button class="g" onclick="doUpdate()">Install update</button></div>`:'';
 document.getElementById('wn').innerHTML=(s.seen_version!==s.version)?`<div class="banner"><b>New in v${esc(s.version)}</b><ul>${(s.whats_new||[]).map(x=>'<li>'+esc(x)+'</li>').join('')}</ul><button class="g" onclick="api('/api/seen',{}).then(draw)">Got it</button></div>`:'';
 const y=s.you;let yb='';
 if(y){const fol=s.friends.find(f=>f.id===s.following);
  const badge=y.away?'<span class="badge w">Stopped listening</span>':y.user_paused?'<span class="badge w">Paused: listen along on hold</span>':
   y.in_sync&&fol?`<span class="badge g">In sync with ${esc(fol.name)}</span>`:y.playing?'<span class="badge">Playing</span>':'<span class="badge">Paused</span>';
  const ck=y.check;let cl='';
  if(ck){const tag=ck.ok?'<span style="color:#1db954">&#10003; matches</span>':(ck.away?(ck.their_playing?'<span style="color:#a7a7a7">they&#39;re still listening: will match their final song once they stop</span>':'<span style="color:#d28e05">&#10007; doesn&#39;t match yet (fixing it)</span>'):'<span style="color:#a7a7a7">will match once you stop for 2 min</span>');
   cl=`<div class="x" style="margin-top:8px">Last played check: ${tag}<br>Yours: ${esc(ck.mine)} &middot; ${esc(ck.friend)}'s ${ck.their_playing?'current':'last'}: ${esc(ck.their)}</div>`}
  const lk=y.last_known?`<div class="x">Last song seen ${agoS(y.last_known_ago)} ago (Spotify is idle)</div>`:'';
  yb=`<div class="you"><div class="n">You${badge}</div><div class="t">${esc(y.title)}</div>${lk}<div class="a">${esc(y.artist||'')}</div>${cl}</div>`}
 document.getElementById('you').innerHTML=yb;
 const sh=((s.stats||{}).top||{})[statsFr]||{};
 document.getElementById('tShared').innerHTML=(sh.shared||[]).map(([t,a,sec])=>`<li>${esc(t)} <span class="d">&middot; ${esc(a)} &middot; ${hm(sec)}</span></li>`).join('')||'<li class="d">Nothing yet</li>';
}
let profD=null,profId=null;
const dlg=document.getElementById('prof');
function link(uri){const a=uri.split(':');return 'https://open.spotify.com/'+a[1]+'/'+a[2]}
function pRow(title,sub,url,extra,after){const t=`${esc(title)}${extra||''}${sub?`<small>${esc(sub)}</small>`:''}`;
 return `<div class="pr">${url?`<a href="${esc(url)}" data-open>${t}</a>`:`<div>${t}</div>`}${after||''}</div>`}
function drawProf(){const d=profD,b=document.getElementById('profIn');
 const head=n=>`<div class="ph"><span>${esc(n)}</span><button onclick="closeProf()">Close</button></div>`;
 if(!d){b.innerHTML=head('Loading...')+'<p class="s">Getting their profile...</p>';return}
 if(!d.ok){b.innerHTML=head('Profile')+`<p class="s">${esc(d.msg)}</p>`;return}
 const none=t=>`<p class="s">${t}</p>`,pl=d.playlists||[],nw=pl.filter(x=>x.new);
 const row=x=>pRow(x.name,x.by?'by '+x.by:'',link(x.uri),x.new?'<span class="badge g">New</span>':'',x.new?`<button class="tk1" data-tick="${esc(x.uri)}" aria-label="Tick off as seen" title="Tick off as seen">&#10003;</button>`:'');
 const list=(t,a)=>a.length?`<div class="ct">${t} (${a.length})</div>`+a.map(row).join(''):'';
 b.innerHTML=head(d.name)+`<div class="ct">Last played songs</div>`
 +(d.songs.slice(0,profAll?30:8).map(([u,t,a])=>pRow(t,a,link(u))).join('')||none(d.saving?'Nothing yet. Songs show here after they play for 20 seconds.':'Saving is off for this friend, so songs are not recorded.'))
 +(d.songs.length>8&&!profAll?'<div class="btns"><button onclick="profAll=true;drawProf()">Show more</button></div>':'')
 +`<div class="ct">Last played from</div>`+(d.from.map(([u,k,n,url])=>pRow(n||k,n?k:'',url)).join('')||none('Nothing yet. This fills in from now on.'))
 +(d.msg?`<div class="ct">Public playlists</div>`+none(esc(d.msg)):!pl.length?`<div class="ct">Public playlists</div>`+none('No playlists on their public profile.'):
  (nw.length>1?`<div class="btns"><button class="g" onclick="tick(profD.playlists.filter(x=>x.new).map(x=>x.uri))">&#10003; Tick off all ${nw.length} new</button></div>`:'')
  +list('Playlists they made',pl.filter(x=>x.own))+list('Playlists they saved',pl.filter(x=>!x.own))
  +(d.first?none('Any playlists they add after today will be marked New here.'):''))}
let profAll=false;
async function openProf(id){profId=id;profD=null;profAll=false;drawProf();if(!dlg.open){dlg.showModal();history.pushState({prof:1},'')}
 let r;try{r=await api('/api/profile',{id})}catch(e){r={ok:false,msg:'Could not reach Listen Along. Is it running?'}}
 if(profId===id&&dlg.open){profD=r;drawProf()}}
function closeProf(){if(history.state&&history.state.prof)history.back();else dlg.close()}
addEventListener('popstate',()=>{if(dlg.open)dlg.close()});
dlg.addEventListener('cancel',e=>{e.preventDefault();closeProf()});
dlg.addEventListener('click',e=>{if(e.target===dlg){closeProf();return}
 const a=e.target.closest('[data-open]'),t=e.target.closest('[data-tick]');
 if(a){e.preventDefault();api('/api/open',{url:a.href})}
 if(t)tick([t.dataset.tick])});
async function tick(uris){try{await api('/api/tick',{id:profId,uris})}catch(e){return}
 profD.playlists.forEach(x=>{if(uris.includes(x.uri))x.new=false});drawProf()}
function ctxLine(c){if(!c)return '';const n=c.name?': '+esc(c.name):'';
return `<div class="x">${esc(c.kind)}${n}${c.url?` <a href="${c.url}" onclick="event.preventDefault();api('/api/open',{url:'${c.url}'}).then(draw)">Open</a>`:''}</div>`}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function draw(){let s;try{s=await api('/api/state')}catch(e){setDown(true,e);return}
setDown(false);
document.getElementById('st').textContent=s.status+'  ('+s.player+' playback)';
document.getElementById('er').textContent=s.error||'';
document.getElementById('ev').textContent=(s.events||[]).slice().reverse().join('\\n')||'Nothing yet';lastS=s;drawStats(s);document.getElementById('off').value=s.offline;document.getElementById('sw').value=s.switch;document.getElementById('park').checked=s.park;document.getElementById('psec').value=String(s.park_secs||0);document.getElementById('tp').textContent=s.topic;drawExtras(s);
if(!qrDone&&s.phone_url){document.getElementById('pu').textContent=s.phone_url;
 if(window.QRCode){new QRCode(document.getElementById('qr'),{text:s.phone_url,width:180,height:180})}qrDone=true}
if(!s.phone_url)document.getElementById('pu').textContent='Phone access is off (started with --local or no Wi-Fi found).';
document.getElementById('l').innerHTML=s.friends.map(f=>{const on=f.id===s.following,nt=s.notify.includes(f.id),sv=!(s.save_off||[]).includes(f.id),pl=(s.playlists||{})[f.id],pn=(s.pins||[]).includes(f.id);
return `<div class="c ${on?'on':''} ${f.is_playing?'p':''}"><div class="n"><span class="dot"></span>${s.profiles?`<button class="nm" onclick="openProf('${f.id}')">${esc(f.name)}</button>`:esc(f.name)}
<span class="d">${f.is_playing?'listening now':'&middot; '+ago(f.timestamp)}</span></div>${s.pins?`<button class="pin ${pn?'on':''}" aria-pressed="${pn}" aria-label="${pn?'Unpin':'Pin to top'}" title="${pn?'Unpin':'Pin to top'}" onclick="api('/api/pin',{id:'${f.id}',on:${!pn}}).then(draw)"><svg viewBox="0 0 24 24"><path d="M8.5 3h7l-1 6.5 3.5 3.5v2H6v-2l3.5-3.5zM12 15v6"/></svg></button>`:''}<div class="t">${esc(f.title)}</div>
<div class="a">${esc(f.artist)}</div>${ctxLine(f.context)}${pl?`<div class="x">Their songs: <a href="https://open.spotify.com/playlist/${pl}" onclick="event.preventDefault();api('/api/open',{url:'https://open.spotify.com/playlist/${pl}'}).then(draw)">Open playlist</a></div>`:''}<div class="btns"><button onclick="api('/api/play',{id:'${f.id}'}).then(draw)">Play</button>
<button class="${on?'g':'k'}" onclick="api('/api/follow',{id:${on?'null':`'${f.id}'`}}).then(draw)">${on?'Listening along':'Listen along'}</button>
<button class="${sv?'g':'k'}" title="Save every song they play to a playlist" onclick="api('/api/save',{id:'${f.id}',on:${!sv}}).then(draw)">${sv?'&#128190; Saving':'&#128190; Off'}</button>
<button class="${nt?'g':'k'}" title="Push notification when they start listening" onclick="api('/api/notify',{id:'${f.id}',on:${!nt}}).then(draw)">${nt?'&#128276; On':'&#128277;'}</button></div></div>`}).join('')||'<p class="s">No friend activity yet.</p>'}
draw();setInterval(draw,3000)</script></body></html>"""


def open_in_spotify(url, engine):
    """Open an album/playlist link in the Spotify app on this device."""
    try:
        if _is_android():
            import subprocess
            r = subprocess.run(["am", "start", "-a", "android.intent.action.VIEW", "-d", url,
                                "-p", "com.spotify.music"], capture_output=True, text=True, timeout=15)
            if r.returncode != 0 or "Error" in (r.stdout + r.stderr):
                subprocess.run(["termux-open-url", url], timeout=15)
        else:
            webbrowser.open(url)
        engine.status = "Opened in Spotify."
    except Exception as e:
        engine.status = f"Couldn't open it: {e}"


def make_handler(engine, key):
    class H(BaseHTTPRequestHandler):
        def _cors(self):
            """Let the GitHub Pages app page talk to this server (it still needs the key)."""
            origin = self.headers.get("Origin") or ""
            if (origin.startswith("https://") and origin.endswith(".github.io")) or \
                    (origin and SHELL_URL.startswith(origin + "/")):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def _ok(self, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", ctype if ctype.startswith("image/") else ctype + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _authed(self):
            q = parse_qs(urlparse(self.path).query)
            if q.get("k", [""])[0] != key:
                self.send_response(403); self._cors(); self.end_headers()
                self.wfile.write(b"Wrong or missing key. Use the link printed in the terminal.")
                return False
            return True

        def do_GET(self):
            p = urlparse(self.path).path
            # App icon and service worker hold nothing private, so they don't need the key
            if p in ("/icon-192.png", "/icon-512.png", "/icon-mask-512.png"):
                import base64
                self._ok(base64.b64decode({"/icon-192.png": ICON_192, "/icon-512.png": ICON_512,
                                           "/icon-mask-512.png": ICON_MASK_512}[p]), "image/png")
                return
            if p == "/sw.js":
                self._ok(SW_JS, "application/javascript")
                return
            if p == "/offline.html":
                self._ok(OFFLINE_HTML, "text/html")
                return
            if not self._authed():
                return
            if p == "/manifest.webmanifest":
                self._ok(manifest_json(key), "application/manifest+json")
            elif p == "/":
                self._ok(PAGE.replace("__KEY__", key), "text/html")
            elif p == "/api/state":
                self._ok(engine.snapshot())
            else:
                self.send_response(404); self.end_headers()

        def do_POST(self):
            if not self._authed():
                return
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                body = {}
            p = urlparse(self.path).path
            if p == "/api/follow":
                engine.set_follow(body.get("id"))
            elif p == "/api/notify" and body.get("id"):
                engine.set_notify(body["id"], bool(body.get("on")))
            elif p == "/api/profile" and body.get("id"):
                self._ok(engine.profile(body["id"]))
                return
            elif p == "/api/tick" and body.get("id") and isinstance(body.get("uris"), list):
                engine.tick_playlists(body["id"], body["uris"])
            elif p == "/api/pin" and body.get("id"):
                engine.set_pin(body["id"], bool(body.get("on")))
            elif p == "/api/save" and body.get("id"):
                engine.set_save(body["id"], bool(body.get("on")))
            elif p == "/api/switch":
                engine.set_switch(body.get("method"))
            elif p == "/api/restart":
                engine.log("restart requested from the page")
                self._ok({"ok": True, "msg": restart_self()})
                return
            elif p == "/api/savelog":
                self._ok(engine.save_log(self.client_address[0] == "127.0.0.1"))
                return
            elif p == "/api/toggle" and body.get("key") in ("moments", "recap"):
                engine.settings.set(body["key"], bool(body.get("on")))
            elif p == "/api/recap_now":
                threading.Thread(target=engine.send_recap, daemon=True).start()
            elif p == "/api/seen":
                engine.settings.set("seen_version", VERSION)
            elif p == "/api/update":
                upd = getattr(engine, "update_available", None)
                if upd:
                    try:
                        msg = install_update(upd["path"])
                        engine.log(f"update {upd['version']} {msg}")
                        self._ok({"ok": True, "msg": msg})
                    except Exception as e:
                        engine.log_err("installing update", e)
                        self._ok({"ok": False, "msg": f"Update failed: {e}"})
                    return
            elif p == "/api/park_secs":
                engine.set_park_secs(body.get("secs"))
            elif p == "/api/park":
                engine.set_park(body.get("on"))
            elif p == "/api/offline":
                engine.set_offline(body.get("mode"))
            elif p == "/api/open" and str(body.get("url", "")).startswith("https://open.spotify.com/"):
                threading.Thread(target=open_in_spotify, args=(body["url"], engine), daemon=True).start()
            elif p == "/api/testpush":
                threading.Thread(target=engine.test_push, daemon=True).start()
            elif p == "/api/play" and body.get("id"):
                threading.Thread(target=engine.play_once, args=(body["id"],), daemon=True).start()
            self._ok({"ok": True})

        def log_message(self, *a):
            pass
    return H


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; this just picks the Wi-Fi interface
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def main():
    args = sys.argv[1:]
    if args[:1] == ["login"]:
        spotify_sidebar.login("me")
        return
    port = int(args[args.index("--port") + 1]) if "--port" in args else DEFAULT_PORT
    local_only = "--local" in args

    feed = Feed(load_cookie())
    print("Checking your Spotify login...")
    try:
        feed.token()
    except Exception as e:
        sys.exit(f"Spotify login failed: {e}\nRe-import the cookie: spotify_monitor --import-browser-cookie")
    player = Player(feed)
    feed.fallback = player.official_track if player.me else None
    feed.official_get = (lambda path: player.me.call("GET", path)[1]) if player.me else None
    engine = Engine(feed, player, Settings())
    feed.log = engine.log
    feed.report_fields(engine.log)
    engine.start()

    key_file = APP_DIR / ".listen_along_key"
    key = key_file.read_text().strip() if key_file.exists() else secrets.token_urlsafe(9)
    key_file.write_text(key)
    engine.key = key

    host = "127.0.0.1" if local_only else "0.0.0.0"
    server = ThreadingHTTPServer((host, port), make_handler(engine, key))
    here = f"http://127.0.0.1:{port}/?k={key}"
    print(f"\nOpen on this device:  {here}")
    ip = None if local_only else lan_ip()
    if ip:
        engine.phone_url = f"http://{ip}:{port}/?k={key}"
        print(f"Open on your phone:   {engine.phone_url}   (same Wi-Fi)")
    print("\nKeep this window open. Ctrl+C to stop.")
    if not _is_android():
        webbrowser.open(here)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
