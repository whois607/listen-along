"""The Debug log lists which fields Spotify sends, by name only: never contents, usernames or login data.
Uses real HTTP to a local pretend Spotify, through spotify_monitor's own code."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
os.environ["NO_PROXY"] = "127.0.0.1"
from _fake import cases, la  # noqa: E402

sm, T1 = la.sm, "spotify:track:" + "a" * 22
extra = {}


class H(BaseHTTPRequestHandler):
    def reply(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if "token" in self.path:
            body = {"accessToken": "SECRETVALUE"}
        elif "profile" in self.path:
            body = {"name": "Secret Person", "followers_count": 3, "spotify:user:secretname": {"x": 1}, "secretname": 1}
        elif "broken" in self.path:
            self.send_response(200); self.end_headers(); self.wfile.write(b"not json"); return
        else:
            body = {"entities": [{"userEntity": {"uri": "spotify:user:secretname", "activity": {
                "entityUri": T1, "timestamp": "2026-12-27T10:00:00Z", "isPlaying": True, "contextUri": "", **extra}}}]}
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    do_GET = do_POST = reply

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
sm.SPOTIFY_LISTENING_ACTIVITY_URL = BASE + "/listening-activity/v1"


def start():
    log = []; extra.clear()
    f = la.Feed("c"); f.names["spotify:user:secretname"] = "Secret Person"
    f.report_fields(log.append)
    return f, log


def feed_fields_are_listed_and_new_ones_marked():
    f, log = start(); extra.update(extractedColors={"a": 1}, deviceType="PHONE-VALUE", session={"memberCount": 4})
    d = sm.spotify_get_friends_json("T")
    text = "\n".join(log)
    assert d["friends"][0]["isPlaying"], "the feed itself must still work"
    assert "deviceType (text)" in text and "session.memberCount (number)" in text, text
    assert "isPlaying" in text and "not used" in text, text
    assert "olor" not in text, text
    assert "PHONE-VALUE" not in text and "secretname" not in text and T1 not in text, text


def only_new_fields_are_logged_later():
    f, log = start(); [sm.spotify_get_friends_json("T") for _ in range(3)]
    n = len(log); extra["shuffle"] = True; sm.spotify_get_friends_json("T"); sm.spotify_get_friends_json("T")
    assert len(log) == n + 1 and "shuffle (yes/no)" in log[-1] and "contextUri" not in log[-1], log


def other_replies_are_listed_without_names():
    f, log = start(); sm.SESSION.get(BASE + "/user-profile-view/v3/profile/secretname?x=1")
    text = "\n".join(log)
    assert "followers_count (number)" in text and "secretname" not in text and "Secret" not in text, text


def login_replies_are_never_looked_at():
    f, log = start(); sm.SESSION.get(BASE + "/api/token")
    assert not log, log


def odd_replies_are_harmless():
    f, log = start(); assert sm.SESSION.get(BASE + "/broken").text == "not json" and not log


def starting_twice_does_not_double_up():
    start(); f, log = start(); sm.spotify_get_friends_json("T")
    assert len(sm.SESSION.hooks["response"]) == 1 and log


cases(feed_fields_are_listed_and_new_ones_marked, only_new_fields_are_logged_later, other_replies_are_listed_without_names,
      login_replies_are_never_looked_at, odd_replies_are_harmless, starting_twice_does_not_double_up)
