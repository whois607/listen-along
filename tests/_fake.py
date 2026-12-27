"""A pretend Spotify for playback tests: the real Engine and the real Player run against it on a virtual clock,
so minutes of listening take milliseconds and every run is identical. It copies the awkward parts of the real one:
commands take time, the status it reports is a little out of date, commands sometimes get lost, songs you queue
stay queued (there is no way to un-queue one), and it carries on with your own music when a song ends."""
import time as _t
import _env  # noqa: F401
import listen_along as la


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __getattr__(self, n):
        return getattr(_t, n)

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += max(0, s)


T = la.time = Clock()
U = "spotify:track:"


class Spotify:
    """Your account. `heard` is what came out of the speaker: [start, song, end, position it started from]."""
    def __init__(self, dur=60, latency=0.3, lag=1.0, own=None, autoplay=True):
        self.dur, self.latency, self.lag, self.autoplay = dur, latency, lag, autoplay
        self.queue, self.contexts, self.relink = [], {}, {}
        self.upcoming = list(own or [f"MINE{i}" for i in range(50)])
        self.playing, self.uri, self.pos, self.at, self.ctx = False, None, 0.0, T.t, None
        self.hist, self.heard, self.calls = [], [], []
        self.lose_plays, self.fail_plays, self.blips = 0, [], []
        self.t0 = T.t
        self._mark()

    # ---- what it is really doing
    def _mark(self):
        self.hist.append((self.at, self.playing, self.uri, self.pos, self.ctx))

    def _set(self, at, uri=None, pos=None, playing=None, ctx=False):
        if self.playing and self.heard:
            self.heard[-1][2] = at - self.t0
        self.pos = pos if pos is not None else self.pos + (at - self.at if self.playing else 0)
        self.at = at
        self.uri = uri or self.uri
        self.playing = self.playing if playing is None else playing
        if ctx is not False:
            self.ctx = ctx
        if self.playing:
            self.heard.append([at - self.t0, self.uri, at - self.t0, self.pos])
        self._mark()

    def tick(self):
        while self.playing and self.at + self.dur - self.pos <= T.t:
            end = self.at + self.dur - self.pos
            nxt = self.queue.pop(0) if self.queue else self.upcoming.pop(0) if self.upcoming else None
            if nxt is None and self.autoplay:
                nxt = f"AUTO{len(self.heard)}"
            if nxt is None:
                self._set(end, pos=0, playing=False)
            else:
                self._set(end, nxt, 0, True)
        if self.playing:
            self.heard[-1][2] = T.t - self.t0

    # ---- you, touching the app yourself
    def you_play(self, uri):
        self.tick(); self._set(T.t, uri, 0, True, None)

    def you_pause(self):
        self.tick(); self._set(T.t, playing=False)

    def you_resume(self):
        self.tick(); self._set(T.t, playing=True)

    # ---- the Web API
    def call(self, method, path, data=None, params=None, **k):
        self.calls.append((method, path))
        T.sleep(self.latency); self.tick()
        if path == "/me/player/currently-playing":
            t = T.t - self.lag
            if any(a <= T.t - self.t0 <= b for a, b in self.blips):
                return 204, None
            at, playing, uri, pos, ctx = [h for h in self.hist if h[0] <= t][-1] if self.hist[0][0] <= t else self.hist[0]
            if not uri:
                return 204, None
            extra = 7 if uri[:4] in ("MINE", "AUTO") else 0   # your own music has other lengths
            prog = min(self.dur, pos + (T.t - at if playing else 0))
            return 200, {"is_playing": playing, "progress_ms": int((prog + extra) * 1000), "context": {"uri": ctx} if ctx else None,
                         "item": {"uri": U + uri, "name": self.name(uri), "duration_ms": (self.dur + extra) * 1000,
                                  "artists": [{"name": "Art"}]}}
        if path == "/me/player/queue" and method == "GET":
            return 200, {"queue": [{"uri": U + u} for u in (self.queue + self.upcoming)[:20]]}
        if path == "/me/player/queue":
            self.queue.append(params["uri"].split(":")[-1])
        elif path == "/me/player/next":
            nxt = self.queue.pop(0) if self.queue else self.upcoming.pop(0) if self.upcoming else "AUTO"
            self._set(T.t, nxt, 0, True)
        elif path == "/me/player/pause":
            self._set(T.t, playing=False)
        elif path == "/me/player/play":
            if self.fail_plays:
                f = self.fail_plays.pop(0)
                raise la.SpotifyError(f[0], {"error": {"message": f[1]}}, f[2] if len(f) > 2 else None)
            if self.lose_plays:
                self.lose_plays -= 1
                return 204, None
            if not data:
                self._set(T.t, playing=True)
            else:
                if "context_uri" in data:
                    songs, first = list(self.contexts[data["context_uri"]]), data["offset"]["uri"].split(":")[-1]
                    self.upcoming = songs[songs.index(first) + 1:]
                else:
                    first, self.upcoming = data["uris"][0].split(":")[-1], []
                self._set(T.t, self.relink.get(first, first), 0, True, data.get("context_uri"))
        elif path == "/me/player":
            return 200, {"device": {"volume_percent": None}}
        return 204, None

    def name(self, uri):
        return "Song " + {v: k for k, v in self.relink.items()}.get(uri, uri)

    def show(self):
        return "\n".join(f"  {a:6.1f}-{b:6.1f}  {u} (from {p:.0f}s)" for a, u, b, p in self.heard)


class Feed:
    """script: [(seconds, song, None when they stop, or "-X": stopped, with X shown as their last song)]. The feed notices `delay` seconds late."""
    def __init__(self, script, dur=60, delay=2.0, latency=0.4, ctx=None, ts=None):
        self.script, self.dur, self.delay, self.latency, self.ctx, self.ts = script, dur, delay, latency, ctx, ts or {}
        self.t0, self.tracks = T.t, {}

    def read(self):
        T.sleep(self.latency)
        now, uri, at, playing, i = T.t - self.t0 - self.delay, self.script[0][1], self.script[0][0], True, 0
        for n, (off, u) in enumerate(self.script):
            if off <= now:
                playing, i = bool(u) and u[0] != "-", n
                uri, at = (u or uri).lstrip("-"), off
        self.tracks[U + uri] = {"title": "Song " + uri, "artist": "Art"}
        ts = self.ts.get(i, at)
        return {"f": {"id": "f", "name": "Sam", "uri": U + uri, "title": "Song " + uri, "artist": "Art",
                      "duration_ms": self.dur * 1000, "context_uri": self.ctx, "context": None,
                      "is_playing": playing, "timestamp": int((self.t0 + ts) * 1000)}}


def setup(sp, script, follow=True, asked=True, settings=None, **feed):
    p = la.Player.__new__(la.Player)
    p.feed, p.me, p.mode, p.cooldown_until, p.desktop_ok = None, sp, "official app", 0.0, True
    p.desktop = []
    p._play_desktop = lambda uri: p.desktop.append(uri)
    for f in (la.SETTINGS_FILE, la.STATS_FILE, la.LOG_FILE):
        for g in (f, f.with_suffix(f.suffix + ".bak")):
            g.unlink(missing_ok=True)
    st = la.Settings()
    st.data.update({"save_off": ["f"], "last_follow": "f"}, **(settings or {}))
    e = la.Engine(Feed(script, sp.dur, **feed), p, st)
    e._sample_after_play = lambda *a: None   # debug-only, runs in its own thread
    e.follow.update(id="f" if follow else None, armed=True, asked=asked)   # asked: you tapped Listen along (not a restart)
    return e


def run(e, until, events=()):
    """Run the app's real loop until `until` seconds; events: [(seconds, what you do)]."""
    t0, events = e.feed.t0, sorted(events, key=lambda x: x[0])
    real = T.sleep

    def sleep(s):
        end = T.t + max(0, s)
        while events and events[0][0] + t0 <= end:
            at, fn = events.pop(0)
            T.t = max(T.t, at + t0); fn()
        T.t = max(T.t, end)
    T.sleep = sleep
    try:
        while T.t - t0 < until:
            e._loop_once()
        e.player.me.tick()
    finally:
        T.sleep = real


def cases(*fns):
    """Run every case even if one fails, so one run shows the whole picture."""
    bad = 0
    for fn in fns:
        try:
            fn(); print("ok   ", fn.__name__)
        except Exception as x:
            bad += 1; print("FAIL ", fn.__name__, "->", type(x).__name__, x)
    raise SystemExit(bool(bad))
