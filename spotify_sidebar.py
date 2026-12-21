#!/usr/bin/env python3
"""
Friend Sidebar for Spotify
--------------------------
A small always-on-top window that sits beside Spotify, shows what your
friends are listening to, and plays the same song (at the same spot) on
YOUR Spotify with one click, or "Listen along" with one friend automatically.

Uses only the official Spotify Web API and the Python standard library.

Commands:
    python spotify_sidebar.py login        # log in with YOUR account (once)
    python spotify_sidebar.py add-friend   # a friend logs in with THEIR account (once each)
    python spotify_sidebar.py list         # show saved accounts
    python spotify_sidebar.py remove NAME  # delete a saved friend
    python spotify_sidebar.py              # open the sidebar
"""

import base64
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "config.json"
ACCOUNTS_DIR = APP_DIR / "accounts"

# Spotify no longer accepts "localhost" redirect URIs; it must be the loopback IP.
REDIRECT_HOST, REDIRECT_PORT = "127.0.0.1", 8888
REDIRECT_URI = f"http://{REDIRECT_HOST}:{REDIRECT_PORT}/callback"

SCOPES_ME = "user-read-playback-state user-modify-playback-state user-read-currently-playing"
SCOPES_FRIEND = "user-read-currently-playing user-read-playback-state user-read-recently-played"

API = "https://api.spotify.com/v1"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"

POLL_SECONDS = 5          # how often each friend is checked
UI_TICK_MS = 1000         # how often the window redraws progress


# --------------------------------------------------------------------------- #
# HTTP helpers
# --------------------------------------------------------------------------- #
class SpotifyError(Exception):
    def __init__(self, status, body, retry_after=None):
        self.status, self.body, self.retry_after = status, body, retry_after
        msg = body.get("error", body) if isinstance(body, dict) else body
        if isinstance(msg, dict):
            msg = msg.get("message", msg)
        super().__init__(f"HTTP {status}: {msg}")


def http(method, url, token=None, data=None, form=None, params=None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers, body = {}, None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    elif method in ("PUT", "POST"):
        body = b""  # Spotify wants a Content-Length on empty PUT/POST
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw.decode(errors="replace")
        ra = e.headers.get("Retry-After")
        raise SpotifyError(e.code, parsed, int(ra) if ra and ra.isdigit() else None) from None


def load_client_id():
    cid = os.environ.get("SPOTIFY_CLIENT_ID")
    if not cid and CONFIG_FILE.exists():
        cid = json.loads(CONFIG_FILE.read_text()).get("client_id")
    if not cid or cid == "PASTE_YOUR_CLIENT_ID_HERE":
        sys.exit('No Client ID. Put it in config.json as {"client_id": "..."} '
                 "or set the SPOTIFY_CLIENT_ID environment variable.")
    return cid


# --------------------------------------------------------------------------- #
# Accounts (you + friends), each with its own refresh token
# --------------------------------------------------------------------------- #
class Account:
    def __init__(self, path, client_id):
        self.path, self.client_id = path, client_id
        d = json.loads(path.read_text())
        self.name, self.user_id = d["name"], d["user_id"]
        self.role, self.refresh_token = d.get("role", "friend"), d["refresh_token"]
        self.access_token, self.expires_at = None, 0.0
        self._lock = threading.Lock()

    def save(self):
        self.path.write_text(json.dumps({
            "name": self.name, "user_id": self.user_id,
            "role": self.role, "refresh_token": self.refresh_token}, indent=2))

    def token(self):
        with self._lock:
            if self.access_token and time.time() < self.expires_at - 60:
                return self.access_token
            _, d = http("POST", TOKEN_URL, form={
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": self.client_id})
            self.access_token = d["access_token"]
            self.expires_at = time.time() + d.get("expires_in", 3600)
            # PKCE refresh tokens rotate, so keep the newest one.
            if d.get("refresh_token") and d["refresh_token"] != self.refresh_token:
                self.refresh_token = d["refresh_token"]
                self.save()
            return self.access_token

    def call(self, method, path, **kw):
        try:
            return http(method, API + path, token=self.token(), **kw)
        except SpotifyError as e:
            if e.status == 401:  # token went stale early; refresh once and retry
                self.expires_at = 0
                return http(method, API + path, token=self.token(), **kw)
            raise


def load_accounts(client_id):
    me_path = ACCOUNTS_DIR / "me.json"
    if not me_path.exists():
        sys.exit("You haven't logged in yet. Run:  python spotify_sidebar.py login")
    me = Account(me_path, client_id)
    friends = [Account(p, client_id) for p in sorted(ACCOUNTS_DIR.glob("friend_*.json"))]
    return me, friends


# --------------------------------------------------------------------------- #
# Login (Authorization Code + PKCE, so no client secret is stored anywhere)
# --------------------------------------------------------------------------- #
def login(role):
    client_id = load_client_id()
    verifier = secrets.token_urlsafe(96)[:128]
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code",
        "redirect_uri": REDIRECT_URI, "state": state,
        "code_challenge_method": "S256", "code_challenge": challenge,
        "scope": SCOPES_ME if role == "me" else SCOPES_FRIEND,
        "show_dialog": "true"})  # forces the consent screen so a different account can be used

    result, done = {}, threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404); self.end_headers(); return
            result.update({k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h2>Done. You can close this tab and go back to the terminal.</h2>")
            done.set()

        def log_message(self, *a):
            pass

    server = None
    try:
        server = HTTPServer((REDIRECT_HOST, REDIRECT_PORT), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    except OSError:
        print(f"(Port {REDIRECT_PORT} is busy, so use the paste method below.)")

    def read_paste():
        try:
            line = input()
        except EOFError:
            return
        q = urllib.parse.parse_qs(urllib.parse.urlparse(line.strip()).query)
        if "code" in q or "error" in q:
            result.update({k: v[0] for k, v in q.items()})
            done.set()
        else:
            print("That didn't look like the redirected address. Try again or Ctrl+C.")
            read_paste()

    who = "YOUR" if role == "me" else "your FRIEND'S"
    print(f"\nLog in with {who} Spotify account at this link:\n\n{url}\n")
    if role == "friend":
        print("Tip: open it in a private/incognito window on this PC so your own\n"
              "Spotify session isn't used, or send the link to your friend.\n"
              "If they log in on another device, the final page will fail to load.\n"
              "That's expected: have them copy the FULL address from that page\n"
              "and paste it here, then press Enter.\n")
    else:
        webbrowser.open(url)
        print("(Your browser should have opened. Or paste the redirected address here.)\n")
    threading.Thread(target=read_paste, daemon=True).start()

    try:
        while not done.wait(0.5):
            pass
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
    finally:
        if server:
            server.shutdown()

    if "error" in result:
        sys.exit(f"Spotify said: {result['error']}")
    if result.get("state") != state:
        sys.exit("State mismatch (stale link?). Run the command again.")

    _, tok = http("POST", TOKEN_URL, form={
        "grant_type": "authorization_code", "code": result["code"],
        "redirect_uri": REDIRECT_URI, "client_id": client_id,
        "code_verifier": verifier})
    try:
        _, profile = http("GET", API + "/me", token=tok["access_token"])
    except SpotifyError as e:
        if e.status == 403:
            sys.exit("Spotify blocked this account (403). In Development Mode every user must be\n"
                     "added under your app's 'User Management' in the Spotify dashboard first.")
        raise

    name = profile.get("display_name") or profile["id"]
    ACCOUNTS_DIR.mkdir(exist_ok=True)
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", profile["id"])
    path = ACCOUNTS_DIR / ("me.json" if role == "me" else f"friend_{safe_id}.json")
    path.write_text(json.dumps({"name": name, "user_id": profile["id"], "role": role,
                                "refresh_token": tok["refresh_token"]}, indent=2))
    print(f"Saved {'you' if role == 'me' else 'friend'}: {name}")


# --------------------------------------------------------------------------- #
# Playback logic
# --------------------------------------------------------------------------- #
def read_now_playing(acct):
    """Returns a dict describing what this account is playing, or None."""
    status, d = acct.call("GET", "/me/player/currently-playing",
                          params={"additional_types": "track,episode"})
    if status == 204 or not d or not d.get("item"):
        return read_last_played(acct)
    item = d["item"]
    if item.get("type") == "episode":
        artist = item.get("show", {}).get("name", "Podcast")
    else:
        artist = ", ".join(a["name"] for a in item.get("artists", []))
    ctx = d.get("context") or {}
    return {"uri": item["uri"], "title": item.get("name", "?"), "artist": artist,
            "duration_ms": item.get("duration_ms") or 0,
            "progress_ms": d.get("progress_ms") or 0,
            "is_playing": bool(d.get("is_playing")),
            "context_uri": ctx.get("uri"), "context_type": ctx.get("type"),
            "fetched_at": time.time()}


def read_last_played(acct):
    """When a friend has Spotify closed, fall back to the last song they played."""
    try:
        _, d = acct.call("GET", "/me/player/recently-played", params={"limit": 1})
    except SpotifyError:
        return None  # older logins lack the scope; re-run add-friend to enable this
    items = (d or {}).get("items") or []
    if not items:
        return None
    t = items[0]["track"]
    ctx = items[0].get("context") or {}
    return {"uri": t["uri"], "title": t.get("name", "?"),
            "artist": ", ".join(a["name"] for a in t.get("artists", [])),
            "duration_ms": t.get("duration_ms") or 0, "progress_ms": 0,
            "is_playing": False, "last_played": True,
            "context_uri": ctx.get("uri"), "context_type": ctx.get("type"),
            "fetched_at": time.time()}


def live_position(np):
    pos = np["progress_ms"]
    if np["is_playing"]:
        pos += int((time.time() - np["fetched_at"]) * 1000)
    return max(0, min(pos, np["duration_ms"] - 1500)) if np["duration_ms"] else pos


def _play(me, body, device_id=None):
    params = {"device_id": device_id} if device_id else None
    me.call("PUT", "/me/player/play", data=body, params=params)


def play_like(me, np, from_start=False):
    """Play the friend's current item on my account (from the top, or at their
    position). Tries their playlist/album first so the following songs match too."""
    pos = 0 if from_start else live_position(np)
    bodies = []
    if np.get("context_type") in ("playlist", "album") and np.get("context_uri"):
        bodies.append({"context_uri": np["context_uri"], "offset": {"uri": np["uri"]},
                       "position_ms": pos})
    bodies.append({"uris": [np["uri"]], "position_ms": pos})

    last_err = None
    for body in bodies:
        try:
            try:
                _play(me, body)
            except SpotifyError as e:
                if e.status != 404:
                    raise
                # 404 = no active device. Pick one and target it directly.
                _, d = me.call("GET", "/me/player/devices")
                devs = (d or {}).get("devices", [])
                if not devs:
                    raise RuntimeError("No Spotify device found. Open Spotify on your PC or phone first.")
                dev = next((x for x in devs if x.get("type") == "Computer"), devs[0])
                _play(me, body, dev["id"])
            return
        except SpotifyError as e:
            last_err = e
            if e.status == 403 and "PREMIUM" in str(e.body).upper():
                raise RuntimeError("Spotify only allows remote playback control on Premium accounts.")
            continue  # e.g. private playlist: fall back to just the track
    raise last_err


def queue_for_me(me, uri):
    """Put a song next in my queue so it starts when my current song ends."""
    me.call("POST", "/me/player/queue", params={"uri": uri})


def my_remaining_ms(me):
    """(is_playing, ms left in my current song). (False, 0) if nothing is playing."""
    status, d = me.call("GET", "/me/player/currently-playing")
    if status == 204 or not d or not d.get("item"):
        return False, 0
    left = (d["item"].get("duration_ms") or 0) - (d.get("progress_ms") or 0)
    return bool(d.get("is_playing")), max(0, left)


# --------------------------------------------------------------------------- #
# The sidebar window
# --------------------------------------------------------------------------- #
def fmt_ms(ms):
    s = max(0, int(ms // 1000))
    return f"{s // 60}:{s % 60:02d}"


def run_gui():
    import tkinter as tk

    client_id = load_client_id()
    me, friends = load_accounts(client_id)

    BG, CARD, FG, DIM, GREEN = "#121212", "#1e1e1e", "#ffffff", "#a7a7a7", "#1db954"
    root = tk.Tk()
    root.title("Friend Activity")
    root.configure(bg=BG)
    width = 300
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{width}x{sh - 120}+{sw - width - 10}+20")  # dock on the right edge
    on_top = tk.BooleanVar(value=True)
    root.attributes("-topmost", True)

    lock = threading.Lock()
    now = {f.user_id: None for f in friends}       # latest now-playing per friend
    errors = {f.user_id: None for f in friends}
    follow = {"uid": None, "played_uri": None, "queued_uri": None, "pending": None}
    status_var = tk.StringVar(value=f"Logged in as {me.name}")

    # ----- header -----
    hdr = tk.Frame(root, bg=BG)
    hdr.pack(fill="x", padx=12, pady=(12, 6))
    tk.Label(hdr, text="Friend Activity", bg=BG, fg=FG,
             font=("Segoe UI", 13, "bold")).pack(side="left")
    tk.Checkbutton(hdr, text="On top", variable=on_top, bg=BG, fg=DIM,
                   selectcolor=BG, activebackground=BG, activeforeground=FG,
                   command=lambda: root.attributes("-topmost", on_top.get())).pack(side="right")

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=8)

    if not friends:
        tk.Label(body, text="No friends added yet.\n\nRun:\npython spotify_sidebar.py add-friend",
                 bg=BG, fg=DIM, justify="center").pack(pady=40)

    def set_status(msg):
        root.after(0, status_var.set, msg)

    def do_in_background(fn, ok_msg):
        def worker():
            try:
                fn()
                set_status(ok_msg)
            except Exception as e:
                set_status(f"Error: {e}")
        threading.Thread(target=worker, daemon=True).start()

    cards = {}

    def make_card(f):
        c = tk.Frame(body, bg=CARD, padx=10, pady=8)
        c.pack(fill="x", pady=4)
        top = tk.Frame(c, bg=CARD); top.pack(fill="x")
        dot = tk.Label(top, text="\u25cf", bg=CARD, fg=DIM, font=("Segoe UI", 9))
        dot.pack(side="left")
        tk.Label(top, text=f.name, bg=CARD, fg=FG,
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=(4, 0))
        title = tk.Label(c, text="...", bg=CARD, fg=FG, anchor="w", justify="left",
                         wraplength=width - 50, font=("Segoe UI", 10))
        title.pack(fill="x", pady=(4, 0))
        artist = tk.Label(c, text="", bg=CARD, fg=DIM, anchor="w", justify="left",
                          wraplength=width - 50, font=("Segoe UI", 9))
        artist.pack(fill="x")
        prog = tk.Label(c, text="", bg=CARD, fg=DIM, anchor="w", font=("Consolas", 9))
        prog.pack(fill="x")
        btns = tk.Frame(c, bg=CARD); btns.pack(fill="x", pady=(6, 0))
        play_b = tk.Button(btns, text="\u25b6 Play", bg=GREEN, fg="black", relief="flat",
                           activebackground="#1ed760", command=lambda: on_play(f))
        play_b.pack(side="left")
        follow_b = tk.Button(btns, text="Listen along", bg="#333", fg=FG, relief="flat",
                             activebackground="#444", command=lambda: on_follow(f))
        follow_b.pack(side="left", padx=6)
        cards[f.user_id] = dict(dot=dot, title=title, artist=artist, prog=prog,
                                play=play_b, follow=follow_b)

    def on_play(f):
        with lock:
            np = now.get(f.user_id)
        if not np:
            status_var.set(f"{f.name} isn't playing anything right now.")
            return
        status_var.set(f"Starting \"{np['title']}\"...")
        do_in_background(lambda: play_like(me, np), f"Playing what {f.name} is playing.")

    def on_follow(f):
        with lock:
            if follow["uid"] == f.user_id:
                follow["uid"] = None
                status_var.set(f"Stopped listening along with {f.name}.")
            else:
                follow.update(uid=f.user_id, played_uri=None, queued_uri=None, pending=None)
                status_var.set(f"Listening along with {f.name}. Switching on the next check...")

    for f in friends:
        make_card(f)

    tk.Label(root, textvariable=status_var, bg=BG, fg=DIM, anchor="w", justify="left",
             wraplength=width - 20, font=("Segoe UI", 9)).pack(fill="x", padx=12, pady=8)

    # ----- background polling -----
    def poll_loop():
        backoff_until = 0.0
        while True:
            if time.time() < backoff_until:
                time.sleep(1); continue
            for f in friends:
                try:
                    np = read_now_playing(f)
                    err = None
                except SpotifyError as e:
                    np, err = None, str(e)
                    if e.status == 429:
                        backoff_until = time.time() + (e.retry_after or 30)
                except Exception as e:
                    np, err = None, f"{type(e).__name__}: {e}"
                with lock:
                    now[f.user_id], errors[f.user_id] = np, err
                    following = follow["uid"] == f.user_id
                if following and np and not err:
                    try:
                        follow_step(f, np)
                    except Exception as e:
                        set_status(f"Listen-along error: {e}")
            time.sleep(POLL_SECONDS)

    def follow_step(f, np):
        """Listen-along rules:
        * Friend is playing a song we haven't started yet -> play it from the top now.
          No position matching; you line up naturally when their next song starts.
        * Friend isn't playing -> their current/last song goes next in your queue,
          so it starts when your current song finishes. Done once per song."""
        uri = np["uri"]
        if np["is_playing"]:
            if uri != follow["played_uri"]:
                play_like(me, np, from_start=True)
                follow.update(played_uri=uri, queued_uri=None, pending=None)
                set_status(f"Listening along with {f.name}: {np['title']}")
            return

        if uri in (follow["played_uri"], follow["queued_uri"]):
            pend = follow["pending"]
            if pend and pend["uri"] == uri:
                play_when_mine_ends(f, pend)
            return
        try:
            queue_for_me(me, uri)
            follow.update(queued_uri=uri, played_uri=uri, pending=None)
            set_status(f"{f.name} isn't listening. \"{np['title']}\" plays after your current song.")
        except SpotifyError:
            # Queue not allowed or no active device: watch my song and start it at the end.
            follow.update(queued_uri=uri, pending=np)
            play_when_mine_ends(f, np)

    def play_when_mine_ends(f, np):
        playing, left = my_remaining_ms(me)
        if not playing or left <= (POLL_SECONDS + 1) * 1000:
            if playing:
                time.sleep(max(0, left - 300) / 1000)  # wait out the last few seconds
            play_like(me, np, from_start=True)
            follow.update(played_uri=np["uri"], pending=None)
            set_status(f"Your song ended, now playing {f.name}'s last song: {np['title']}")

    threading.Thread(target=poll_loop, daemon=True).start()

    # ----- redraw -----
    def refresh():
        with lock:
            snap = {uid: (now[uid], errors[uid]) for uid in now}
            fuid = follow["uid"]
        for uid, (np, err) in snap.items():
            c = cards[uid]
            if err:
                c["dot"].config(fg="#e22134")
                c["title"].config(text="Couldn't read activity", fg=DIM)
                c["artist"].config(text=err[:120]); c["prog"].config(text="")
            elif np is None:
                c["dot"].config(fg=DIM)
                c["title"].config(text="Not playing", fg=DIM)
                c["artist"].config(text=""); c["prog"].config(text="")
            else:
                c["dot"].config(fg=GREEN if np["is_playing"] else DIM)
                c["title"].config(text=np["title"], fg=FG)
                c["artist"].config(text=np["artist"])
                if np.get("last_played"):
                    c["prog"].config(text="Offline. Last played")
                else:
                    state = "" if np["is_playing"] else "  (paused)"
                    c["prog"].config(text=f"{fmt_ms(live_position(np))} / {fmt_ms(np['duration_ms'])}{state}")
            following = uid == fuid
            c["follow"].config(text="Listening along" if following else "Listen along",
                               bg=GREEN if following else "#333",
                               fg="black" if following else FG)
        root.after(UI_TICK_MS, refresh)

    refresh()
    root.mainloop()


# --------------------------------------------------------------------------- #
def main():
    args = sys.argv[1:]
    cmd = args[0] if args else "run"
    if cmd == "login":
        login("me")
    elif cmd in ("add-friend", "add"):
        login("friend")
    elif cmd == "list":
        for p in sorted(ACCOUNTS_DIR.glob("*.json")) if ACCOUNTS_DIR.exists() else []:
            d = json.loads(p.read_text())
            print(f"{d.get('role', '?'):7} {d['name']}  ({d['user_id']})")
    elif cmd == "remove" and len(args) > 1:
        target = " ".join(args[1:]).lower()
        hits = [p for p in ACCOUNTS_DIR.glob("friend_*.json")
                if target in (json.loads(p.read_text())["name"].lower(), p.stem[7:].lower())]
        for p in hits:
            p.unlink(); print(f"Removed {p.name}")
        if not hits:
            print("No friend by that name. Use 'list' to see names.")
    elif cmd == "run":
        run_gui()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
