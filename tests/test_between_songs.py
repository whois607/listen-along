"""Glitches between songs: restarts, your own music sneaking in, chopped endings."""
from _fake import T, U, Spotify, setup, run, cases

ABC = [(0, "A"), (60, "B"), (120, "C"), (180, "D")]


def times_started(sp, song):
    return sum(1 for a, u, b, p in sp.heard if u == song and p < 1)


def playlist_song_is_not_restarted():
    """Spotify still reported the old song 1.5s after a switch, so the app started the new one a second time."""
    sp = Spotify(lag=2.5); sp.contexts["spotify:album:x"] = list("ABCD")
    e = setup(sp, ABC, ctx="spotify:album:x"); run(e, 150)
    assert [times_started(sp, s) for s in "ABC"] == [1, 1, 1], "\n" + sp.show()


def same_song_under_another_id_is_not_restarted():
    """Spotify swaps in your country's copy of a song, which has a different id."""
    sp = Spotify(); sp.contexts["spotify:album:x"] = list("ABCD"); sp.relink = {"B": "B2", "C": "C2"}
    e = setup(sp, ABC, ctx="spotify:album:x"); run(e, 150)
    assert [times_started(sp, s) for s in ("B2", "C2")] == [1, 1], "\n" + sp.show()
    assert e._you_card()["in_sync"], "shown as out of sync while playing the same song"


def song_you_already_reached_is_not_restarted():
    sp = Spotify(); sp.you_play("A"); T.sleep(5)
    e = setup(sp, [(0, "A"), (300, "B")]); run(e, 30)
    assert times_started(sp, "A") == 1 and sp.uri == "A", "\n" + sp.show()


def own_music_does_not_take_over():
    """A slow check misses the end of the song and your own music starts: it must be stopped quickly."""
    for wait in (3, 5, 6, 7, 8, 9):
        sp = Spotify(); e = setup(sp, [(0, "A"), (110, "B")])
        run(e, 105, [(40, lambda: setattr(e.feed, "latency", wait))])
        own = sum(b - a for a, u, b, p in sp.heard if u[:4] in ("MINE", "AUTO"))
        assert own < 15, f"{own:.0f}s of other music with {wait}s checks\n" + sp.show()


def own_pick_is_left_alone():
    """...but a song you chose yourself mid-song isn't autoplay, so don't pause it."""
    sp = Spotify(); e = setup(sp, [(0, "A"), (100, "B")])
    run(e, 60, [(20, lambda: sp.you_play("PICK"))])
    assert sp.playing and sp.uri == "PICK", "\n" + sp.show()


def endings_are_not_chopped():
    """You're a few seconds behind them, so every song used to lose its last seconds."""
    sp = Spotify(); e = setup(sp, ABC, delay=6)
    run(e, 235, [(30, lambda: setattr(e.feed, "delay", 1))])   # noticed A late, notices the rest sooner
    lost = [round(60 - (b - a), 1) for a, u, b, p in sp.heard if u in ("A", "B", "C")]
    own = [u for a, u, b, p in sp.heard if u[:4] in ("MINE", "AUTO") and b - a > 0.01]
    assert max(lost) <= 1.5 and not own, f"seconds lost {lost}, others {own}\n" + sp.show()


def endings_are_not_chopped_when_well_behind():
    """On a real phone the gap was 10 to 12 seconds."""
    sp = Spotify(); e = setup(sp, [(0, "A"), (50, "B"), (110, "C")], delay=0.5)
    run(e, 150)
    lost = [round(60 - (b - a), 1) for a, u, b, p in sp.heard if u in ("A", "B")]
    assert max(lost) <= 1.5 and sp.uri == "C", f"seconds lost {lost}\n" + sp.show()


def pausing_while_an_ending_plays_out_is_respected():
    sp = Spotify(); e = setup(sp, [(0, "A"), (50, "B")], delay=0.5)
    run(e, 90, [(54, sp.you_pause)])
    assert not sp.playing and sp.uri == "A", "\n" + sp.show()


cases(playlist_song_is_not_restarted, same_song_under_another_id_is_not_restarted,
      song_you_already_reached_is_not_restarted, own_music_does_not_take_over, own_pick_is_left_alone,
      endings_are_not_chopped, endings_are_not_chopped_when_well_behind,
      pausing_while_an_ending_plays_out_is_respected)
