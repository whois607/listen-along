"""Every song a friend plays for 20s must reach their playlist, whatever Spotify does in the meantime."""
from _fake import T, U, cases, la


class Lists:
    """Just the playlist part of the Web API. `fail` holds (method, status, retry_after) for the next calls."""
    def __init__(self):
        self.lists, self.fail, self.calls = {}, [], 0

    def call(self, method, path, data=None, params=None, **k):
        self.calls += 1
        for f in self.fail:
            if f[0] in (method, "*"):
                if f[3:] != ("forever",):
                    self.fail.remove(f)
                raise la.SpotifyError(f[1], {"error": {"message": "no"}}, f[2])
        if path == "/me/playlists":
            pid = f"P{len(self.lists)}"; self.lists[pid] = []
            return 201, {"id": pid}
        pid = path.split("/")[2].split("?")[0]
        if pid not in self.lists:
            raise la.SpotifyError(404, {"error": {"message": "not found"}})
        if method == "POST":
            self.lists[pid] += [u.split(":")[-1] for u in data["uris"]]
            return 201, {}
        return 200, {"id": pid, "items": [{"item": {"uri": U + u}} for u in self.lists[pid]], "next": None}


def engine(sp, keep=False):
    if not keep:
        for f in (la.SETTINGS_FILE, la.STATS_FILE, la.LOG_FILE):
            for g in (f, f.with_suffix(f.suffix + ".bak")):
                g.unlink(missing_ok=True)

    class P:
        mode, me = "official app", sp
    return la.Engine(None, P(), la.Settings())


def play(e, song, secs, every=8, ago=0):
    """The friend plays `song` for `secs`, checked every `every` seconds."""
    start = T.t - ago
    for _ in range(int(secs // every) or 1):
        e._record({"f": {"id": "f", "name": "Sam", "uri": U + song, "title": song, "artist": "", "is_playing": True,
                         "timestamp": int(start * 1000)}})
        T.sleep(every)


def songs(sp):
    return [s for x in sp.lists.values() for s in x]


def failed_save_is_tried_again_after_the_song_changed():
    sp = Lists(); e = engine(sp); play(e, "A", 40)
    sp.fail = [("POST", 502, None)] * 3
    play(e, "B", 40); sp.fail = []; play(e, "C", 200)
    assert songs(sp) == ["A", "B", "C"], songs(sp)


def rate_limit_is_waited_out():
    sp = Lists(); e = engine(sp); play(e, "A", 40)
    sp.fail = [("*", 429, 100, "forever")]; n = sp.calls
    play(e, "B", 40); play(e, "C", 40)
    assert sp.calls - n <= 2, f"{sp.calls - n} requests while Spotify had asked for a pause"
    sp.fail = []; play(e, "D", 200)
    assert songs(sp) == ["A", "B", "C", "D"], songs(sp)


def sleepy_phone_still_saves():
    """Android lets the app check only every few minutes, so each song is only ever seen once."""
    sp = Lists(); e = engine(sp)
    for s in "ABC":
        play(e, s, 150, every=150, ago=60)
    assert songs(sp) == ["A", "B", "C"], songs(sp)


def restart_keeps_unsaved_songs():
    sp = Lists(); e = engine(sp); play(e, "A", 40)
    sp.fail = [("POST", 502, None, "forever")]; play(e, "B", 40)
    sp.fail = []; e = engine(sp, keep=True); play(e, "C", 200)
    assert songs(sp) == ["A", "B", "C"], songs(sp)


def one_404_does_not_start_a_second_playlist():
    sp = Lists(); e = engine(sp); play(e, "A", 40)
    sp.fail = [("POST", 404, None)]; play(e, "B", 200)
    assert sp.lists == {"P0": ["A", "B"]}, sp.lists


def deleted_playlist_is_replaced():
    sp = Lists(); e = engine(sp); play(e, "A", 40); sp.lists = {"X": []}
    play(e, "B", 200)
    assert [x for x in sp.lists.values() if x] == [["B"]], sp.lists


def skipped_songs_are_not_saved():
    sp = Lists(); e = engine(sp); play(e, "SKIP", 8); play(e, "A", 60); play(e, "SKIP", 8); play(e, "A", 60)
    assert songs(sp) == ["A"], songs(sp)


def turning_saving_off_drops_waiting_songs():
    sp = Lists(); e = engine(sp); play(e, "A", 40)
    sp.fail = [("POST", 502, None, "forever")]; play(e, "B", 40)
    e.set_save("f", False); sp.fail = []; play(e, "B", 200)
    assert songs(sp) == ["A"], songs(sp)


cases(failed_save_is_tried_again_after_the_song_changed, rate_limit_is_waited_out, sleepy_phone_still_saves,
      restart_keeps_unsaved_songs, one_404_does_not_start_a_second_playlist, deleted_playlist_is_replaced,
      skipped_songs_are_not_saved, turning_saving_off_drops_waiting_songs)
