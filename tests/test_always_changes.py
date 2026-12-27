"""'Sometimes it doesn't change at all': each way a song change used to get lost."""
from _fake import T, U, Spotify, setup, run, cases

AB = [(0, "A"), (30, "B")]


def on(sp, song):
    assert sp.playing and sp.uri == song, f"on {sp.uri}, playing={sp.playing}\n" + sp.show()


def lost_command_is_sent_again():
    """Spotify says OK but the phone never acts on it."""
    sp = Spotify(); e = setup(sp, AB)
    run(e, 50, [(25, lambda: setattr(sp, "lose_plays", 1))]); on(sp, "B")


def lost_command_as_the_old_song_ends():
    """The same, but the old song runs out before we look again, so you're on autoplay (or stopped) instead."""
    for ahead in (2, 3, 3.5, 4, 4.5, 5, 5.5, 6, 7):     # how far they are in front of you
        for auto in (True, False):
            sp = Spotify(lag=0.7, autoplay=auto); e = setup(sp, [(0, "A"), (61 - ahead, "B")], delay=0.5)
            run(e, 85, [(45, lambda: setattr(sp, "lose_plays", 1))]); on(sp, "B")


def lost_command_from_a_song_under_another_id():
    for auto in (True, False):
        sp = Spotify(autoplay=auto); sp.relink = {"A": "A2"}; e = setup(sp, [(0, "A"), (60, "B")], delay=8)
        run(e, 85, [(30, lambda: setattr(e.feed, "delay", 1)), (50, lambda: setattr(sp, "lose_plays", 1))]); on(sp, "B")


def one_server_error_does_not_turn_playback_off():
    sp = Spotify(dur=90); e = setup(sp, AB)
    run(e, 50, [(25, lambda: sp.fail_plays.extend([(502, "Bad gateway")] * 2))])
    assert e.player.mode == "official app", "gave up on the Web API until a restart"
    on(sp, "B")


def restriction_error_does_not_turn_playback_off():
    sp = Spotify(); e = setup(sp, AB)
    run(e, 50, [(25, lambda: sp.fail_plays.append((403, "Player command failed: Restriction violated")))])
    assert e.player.mode == "official app"; on(sp, "B")


def song_that_ended_by_itself_is_not_you_pausing():
    """Autoplay off: Spotify just stops at the end of a song. That isn't you pressing pause."""
    for wait in (3, 5, 6, 7, 8, 9):
        sp = Spotify(autoplay=False); e = setup(sp, [(0, "A"), (90, "B")])
        run(e, 125, [(40, lambda: setattr(e.feed, "latency", wait))]); on(sp, "B")


def pausing_yourself_still_works():
    sp = Spotify(); e = setup(sp, AB); run(e, 100, [(15, sp.you_pause)])
    assert not sp.playing and e.me["user_paused"], "\n" + sp.show()


def status_hiccup_does_not_skip_a_song():
    """Spotify briefly reports nothing playing, just as they change song."""
    sp = Spotify(dur=90); e = setup(sp, AB); sp.blips = [(28, 38)]
    run(e, 55); on(sp, "B")


def lost_command_then_rate_limit():
    sp = Spotify(); e = setup(sp, [(0, "A"), (52, "B")], delay=0.5)
    run(e, 90, [(45, lambda: setattr(sp, "lose_plays", 1)), (56, lambda: sp.fail_plays.append((429, "rate", 4)))]); on(sp, "B")


def short_rate_limit_only_delays():
    sp = Spotify(); e = setup(sp, AB)
    run(e, 50, [(25, lambda: sp.fail_plays.append((429, "rate", 3)))])
    assert not e.player.desktop, "opened the Spotify app instead of waiting 3s"; on(sp, "B")


def song_on_repeat_plays_again():
    sp = Spotify(); e = setup(sp, [(0, "A"), (60, "A"), (120, "A")])
    run(e, 100); on(sp, "A")


def older_time_on_a_new_song_is_not_ignored_forever():
    sp = Spotify(dur=90); e = setup(sp, AB, ts={1: -500})
    run(e, 58); on(sp, "B")


cases(lost_command_is_sent_again, lost_command_as_the_old_song_ends,
      lost_command_from_a_song_under_another_id, one_server_error_does_not_turn_playback_off,
      restriction_error_does_not_turn_playback_off, song_that_ended_by_itself_is_not_you_pausing,
      pausing_yourself_still_works, status_hiccup_does_not_skip_a_song,
      lost_command_then_rate_limit, short_rate_limit_only_delays,
      song_on_repeat_plays_again, older_time_on_a_new_song_is_not_ignored_forever)
