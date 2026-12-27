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


def restarting_while_paused_stays_quiet():
    """Installing an update restarts the app. You were paused, so it must not start music on you."""
    sp = Spotify(); sp.you_play("OWN"); T.sleep(10); sp.you_pause(); T.sleep(10)
    e = setup(sp, [(0, "A"), (40, "B"), (80, "C")], asked=False)
    run(e, 60); assert not sp.playing, "\n" + sp.show()
    run(e, 110, [(65, sp.you_resume)]); assert sp.uri == "C", "didn't rejoin after you pressed play\n" + sp.show()


def restarting_while_listening_carries_on():
    sp = Spotify(); sp.you_play("A"); T.sleep(10)
    e = setup(sp, [(-10, "A"), (30, "B")], asked=False)
    run(e, 60); assert sp.uri == "B" and sp.playing, "\n" + sp.show()


def no_device_open_means_give_up():
    sp = Spotify(); e = setup(sp, [(0, "A")] + [(40 * i, f"S{i}") for i in range(1, 12)])
    real, tries = sp.call, []

    def call(method, path, **k):
        if T.t - sp.t0 > 60 and method in ("PUT", "POST"):
            tries.append(path); raise la.SpotifyError(404, {"error": {"message": "No active device found"}})
        return (200, {"devices": []}) if path.endswith("/devices") else real(method, path, **k)
    sp.call = call
    run(e, 440, [(20, sp.you_pause)])
    assert len(tries) <= 3, f"{len(tries)} attempts with Spotify closed"


cases(stopping_with_songs_queued_leaves_the_queue_alone, last_played_still_works, pausing_your_own_music_is_left_alone,
      own_music_while_following_offline_friend_is_left_alone, nothing_queued_by_default_when_they_go_offline,
      old_queue_setting_is_switched_off_once, queue_and_skip_never_plays_or_strands_queued_songs,
      restarting_while_paused_stays_quiet, restarting_while_listening_carries_on, no_device_open_means_give_up)
