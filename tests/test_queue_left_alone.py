"""Their last song must never end up in your queue, or replace your music, while you're just listening."""
import json
from _fake import T, U, Spotify, setup, run, cases, la


def heard(sp, after=0):
    return [u for a, u, b, p in sp.heard if a > after]


def stopping_with_songs_queued_leaves_the_queue_alone():
    """Setting your last played queued their song, saw yours was first, and left theirs behind in the queue."""
    sp = Spotify(); e = setup(sp, [(0, "A"), (40, "B")])
    sp.queue = ["Q1", "Q2"]
    run(e, 400, [(20, sp.you_pause)])
    assert sp.queue == ["Q1", "Q2"], sp.queue


def last_played_still_works():
    sp = Spotify(); e = setup(sp, [(0, "A"), (40, "B"), (80, None)])
    run(e, 300, [(20, sp.you_pause)])
    assert sp.uri == "B" and not sp.playing, sp.show()


def pausing_your_own_music_is_left_alone():
    """Not listening along at all: pause for 3 minutes, press play, and you get YOUR song back."""
    sp = Spotify(); sp.you_play("PICK")
    e = setup(sp, [(0, "A"), (5, None)], follow=False)
    run(e, 260, [(20, sp.you_pause), (220, sp.you_resume)])
    assert set(heard(sp)) <= {"PICK", "MINE0"} and not sp.queue, "\n" + sp.show()


def own_music_while_following_offline_friend_is_left_alone():
    sp = Spotify(); sp.you_play("PICK"); T.sleep(5)
    e = setup(sp, [(-100, "A"), (-50, None)], settings={"offline": "none"})
    run(e, 300, [(20, sp.you_pause), (220, sp.you_resume)])
    assert "A" not in heard(sp) and not sp.queue, "\n" + sp.show()


def nothing_queued_by_default_when_they_go_offline():
    """The feed names a new last song (X) once they've closed Spotify; you're on your own music by then."""
    sp = Spotify(); e = setup(sp, [(0, "A"), (50, "-X")])
    run(e, 400, [(20, lambda: sp.you_play("PICK"))])
    assert "X" not in heard(sp) and not sp.queue, "\n" + sp.show()


def old_queue_setting_is_switched_off_once():
    la.SETTINGS_FILE.write_text(json.dumps({"offline": "queue", "follow": "f"}))
    assert la.Settings()["offline"] == "none"
    s = la.Settings(); s.set("offline", "queue")      # chosen on purpose afterwards: keep it
    assert la.Settings()["offline"] == "queue"
    la.SETTINGS_FILE.write_text(json.dumps({"offline": "now"}))
    assert la.Settings()["offline"] == "now"


def queue_and_skip_never_plays_or_strands_queued_songs():
    sp = Spotify(); e = setup(sp, [(0, "A"), (30, "B"), (55, "C")], settings={"switch": "queue"})
    sp.queue = ["Q1"]
    run(e, 50)
    assert sp.uri == "B" and sp.queue == ["Q1"], f"queue {sp.queue}\n" + sp.show()


cases(stopping_with_songs_queued_leaves_the_queue_alone, last_played_still_works, pausing_your_own_music_is_left_alone,
      own_music_while_following_offline_friend_is_left_alone, nothing_queued_by_default_when_they_go_offline,
      old_queue_setting_is_switched_off_once, queue_and_skip_never_plays_or_strands_queued_songs)
