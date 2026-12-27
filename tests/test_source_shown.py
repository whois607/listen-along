"""What they're playing from (album, playlist...) must show whenever Spotify tells us, even if some lookups fail."""
import time
from _fake import cases, la

sm, T1 = la.sm, "spotify:track:" + "a" * 22
ME, PL, AL, AR = "spotify:user:amy", "spotify:playlist:p1", "spotify:album:al1", "spotify:artist:ar1"


def boom(*a, **k):
    raise RuntimeError("lookup refused")


def feed(names=None, web=boom, official=boom):
    names = {} if names is None else names
    sm.spotify_activity_metadata = lambda kind, uri, tok: names.get(uri, "")
    sm.spotify_get_playlist_info_web = web
    sm.spotify_get_track_info = lambda tok, uri: {"sp_track_name": "S", "sp_track_duration": 200, "sp_album_uri": "spotify:album:other", "sp_album_name": "Other"}
    f = la.Feed("c"); f.token = lambda: "T"; f._refresh_names = lambda tok: None; f.names = {ME: "Amy"}
    f.official_get = official
    return f


def info(f, ctx):
    return f.context_info(ctx, ME, {"album_uri": None}, "T", T1) or {}


def playlist_name_survives_failed_lookups():
    """Spotify's playlist service gave the name, then a failed second lookup threw it away."""
    c = info(feed({PL: "Road trip"}), PL)
    assert c.get("name") == "Road trip" and "laylist" in c["kind"], c


def album_name_without_developer_app():
    c = info(feed({AL: "Blue"}), AL)
    assert c.get("name") == "Blue" and c["kind"] == "Album", c


def kind_shows_even_if_every_lookup_fails():
    assert info(feed(), AL).get("kind") == "Album" and info(feed(), PL).get("kind") == "Playlist"


def artist_name_shows():
    c = info(feed({AR: "Ashnikko"}), AR)
    assert c.get("name") == "Ashnikko", c


def old_style_playlist_address():
    c = info(feed({PL: "Road trip"}), "spotify:user:zed:playlist:p1")
    assert c.get("name") == "Road trip", c


def unknown_sources_still_say_something():
    for ctx in ("spotify:list:something:x", "spotify:genre:pop", "spotify:internal:recs"):
        c = info(feed(), ctx)
        assert c.get("kind") and "spotify:" not in c["kind"] + c["name"], (ctx, c)


def source_missing_for_one_check_is_remembered():
    """The feed drops the source now and then for the same song."""
    f = feed({AL: "Blue"}); seq = [AL, AL, ""]
    sm.spotify_get_friends_json = lambda tok, backend=None: {"friends": [{"user": {"uri": ME}, "track": {"uri": T1, "context": {"uri": seq.pop(0)}}, "isPlaying": True, "timestamp": 5}]}
    f.read(); time.sleep(.2); f.read(); d = f.read()[ME]
    assert (d["context"] or {}).get("name") == "Blue" and d["context_uri"] == AL, d


def no_source_at_all_says_so():
    f = feed(); sm.spotify_get_friends_json = lambda tok, backend=None: {"friends": [{"user": {"uri": ME}, "track": {"uri": T1, "context": {"uri": ""}}, "isPlaying": True, "timestamp": 5}]}
    d = f.read()[ME]
    assert d["context"] and d["context"]["kind"], d


def failed_lookup_is_retried_soon():
    names = {}; f = feed(names); info(f, AL); names[AL] = "Blue"
    f.contexts[(AL, ME)]["at"] -= 45
    assert info(f, AL)["name"] == "Blue", "still nameless 45s later"


def known_special_addresses_are_named():
    a = "a1" * 11
    f = feed({"spotify:artist:" + a: "Ashnikko"})
    c = info(f, f"spotify:list:some-new-list:artist_{a}")
    assert c["name"] == "Ashnikko" and "rtist" in c["kind"], c
    assert "another app" in info(f, "spotify:webapi:abc123")["kind"]
    assert info(f, "spotify:user:zed:collection:album:x")["kind"] == "Their library"


def jam_is_named():
    c = info(feed(), "spotify:list:jam-list:" + "0a1b" * 8)     # seen on a real phone, December 2026
    assert c["kind"] == "In a Spotify Jam" and not c["name"], c


def each_unknown_type_is_logged_once():
    f, log = feed(), []; f.log = log.append
    for n in "123":
        info(f, "spotify:list:mystery-list:" + n * 32)
    assert len(log) == 1, log


def unknown_sources_say_what_type_they_are():
    c = info(feed(), "spotify:list:fresh-picks:" + "b2" * 11)
    assert "list" in c["name"] and "fresh picks" in c["name"] and "b2b2" not in c["name"], c
    c = info(feed(), "spotify:user:secretname:shelf")
    assert "shelf" in c["name"] and "secretname" not in c["name"], c


def unknown_sources_are_logged_once_without_usernames():
    f, log = feed(), []; f.log = log.append
    for ctx in ("spotify:user:secretname:shelf", "spotify:user:secretname:shelf", "spotify:list:fresh:zz9", AL):
        sm.spotify_get_friends_json = lambda tok, backend=None: {"friends": [{"user": {"uri": ME}, "track": {"uri": T1, "context": {"uri": ctx}}, "isPlaying": True, "timestamp": 5}]}
        f.read()
    assert len(log) == 2 and "spotify:list:fresh:zz9" in log[1] and "secretname" not in "".join(log), log


cases(playlist_name_survives_failed_lookups, album_name_without_developer_app, kind_shows_even_if_every_lookup_fails,
      artist_name_shows, old_style_playlist_address, unknown_sources_still_say_something,
      source_missing_for_one_check_is_remembered, no_source_at_all_says_so, failed_lookup_is_retried_soon,
      known_special_addresses_are_named, jam_is_named, each_unknown_type_is_logged_once,
      unknown_sources_say_what_type_they_are,
      unknown_sources_are_logged_once_without_usernames)
