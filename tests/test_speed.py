"""Slow lookups, notifications and saving must not hold up song changes or the page."""
import threading
import time
from _fake import T, U, Spotify, setup, run, cases, la

sm, real_sleep, real_time = la.sm, time.sleep, time.time


def slow_song_details_do_not_delay_the_feed():
    def slow(*a, **k):
        real_sleep(0.6); return {"sp_track_name": "S", "sp_track_duration": 9}
    sm.spotify_get_track_info = slow
    sm.spotify_activity_metadata = lambda *a: real_sleep(0.6) or ""
    sm.spotify_get_playlist_info_web = slow
    sm.spotify_get_friends_json = lambda tok, backend=None: {"friends": [
        {"user": {"uri": f"spotify:user:u{i}"}, "track": {"uri": f"spotify:track:t{i}", "context": {"uri": f"spotify:playlist:p{i}"}},
         "isPlaying": True, "timestamp": 5} for i in range(6)]}
    f = la.Feed("c"); f.token = lambda: "T"; f._refresh_names = lambda tok: None
    f.names_at = 1   # not the first check after starting, which may wait longer
    t = real_time(); d = f.read(); took = real_time() - t
    assert len(d) == 6 and took < 2.5, f"reading 6 friends took {took:.1f}s"
    end = real_time() + 15
    while real_time() < end and any(x["title"] != "S" for x in f.read().values()):
        real_sleep(0.1)
    assert all(x["title"] == "S" and x["duration_ms"] == 9000 for x in f.read().values()), "details never arrived"


def first_check_waits_for_song_names():
    """After a restart the first song was called 'Song info loading...'."""
    sm.spotify_get_track_info = lambda *a: real_sleep(1.6) or {"sp_track_name": "S", "sp_track_duration": 9}
    sm.spotify_get_friends_json = lambda tok, backend=None: {"friends": [{"user": {"uri": "spotify:user:z"}, "track": {"uri": "spotify:track:first"}, "isPlaying": True, "timestamp": 5}]}
    f = la.Feed("c"); f.token = lambda: "T"; f.names["spotify:user:z"] = "Z"; f._refresh_names = lambda tok: setattr(f, "names_at", 1)
    assert f.read()["spotify:user:z"]["title"] == "S"


def unknown_names_are_not_looked_up_every_check():
    n = []
    sm.spotify_activity_metadata = lambda kind, uri, tok: n.append(uri) or ""
    f = la.Feed("c"); f.token = lambda: "T"; f._refresh_names = lambda tok: None
    f.tracks["spotify:track:t"] = {"title": "S", "artist": "", "duration_ms": 1, "ok": True, "at": T.t}
    sm.spotify_get_friends_json = lambda tok, backend=None: {"friends": [{"user": {"uri": "spotify:user:z"}, "track": {"uri": "spotify:track:t"}, "isPlaying": True, "timestamp": 5}]}
    for _ in range(10):
        f.read(); real_sleep(0.02)
    assert len(n) <= 2, f"{len(n)} name lookups in 10 checks"


def page_does_not_block_song_changes():
    """Opening the page looked up your song's name while holding the lock the main loop needs."""
    sp = Spotify(); e = setup(sp, [(0, "A")]); e.my_cache = (T.t, True, U + "ZZ")
    go = threading.Event()
    e.feed.token = lambda: "T"; e.feed.track_info = lambda tok, uri: go.wait(3) and {}
    th = threading.Thread(target=e.snapshot, daemon=True); th.start(); real_sleep(0.2)
    free = e.lock.acquire(timeout=0.5); go.set()
    if free:
        e.lock.release()
    assert free, "main loop blocked by the page"


def slow_notification_does_not_delay_the_switch():
    sp = Spotify(); e = setup(sp, [(0, "A"), (30, None), (200, "B")], settings={"notify": ["f"], "offline": "none"})
    main = threading.current_thread()
    la.send_push = lambda *a: T.sleep(10) if threading.current_thread() is main else None
    run(e, 230)
    at = [a for a, u, b, p in sp.heard if u == "B"]
    assert at and at[0] < 212, f"B started at {at}\n" + sp.show()


def slow_playlist_saving_does_not_delay_the_switch():
    sp = Spotify(dur=90); e = setup(sp, [(0, "A"), (40, "B")])
    main = threading.current_thread()
    e._record = e._save_waiting = lambda *a: T.sleep(20) if threading.current_thread() is main else None
    run(e, 60)
    at = [a for a, u, b, p in sp.heard if u == "B"]
    assert at and at[0] < 50, f"B started at {at}"


def page_reuses_stats():
    sp = Spotify(); e = setup(sp, [(0, "A")]); n = []; real = e.stats_summary
    e.stats_summary = lambda: n.append(1) or real()
    for _ in range(5):
        e.snapshot()
    assert len(n) == 1, f"stats added up {len(n)} times for 5 page refreshes"


def fewer_requests():
    sp = Spotify(); e = setup(sp, [(i * 60, f"S{i}") for i in range(6)]); run(e, 300)
    print("       requests to Spotify in 5 minutes:", len(sp.calls))


cases(slow_song_details_do_not_delay_the_feed, first_check_waits_for_song_names, unknown_names_are_not_looked_up_every_check, page_does_not_block_song_changes,
      slow_notification_does_not_delay_the_switch, slow_playlist_saving_does_not_delay_the_switch, page_reuses_stats, fewer_requests)
