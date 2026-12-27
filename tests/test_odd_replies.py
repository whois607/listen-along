"""Spotify answers some playback commands with text that isn't JSON. The command worked, so it isn't an error.
Seen on a real phone in December 2026. Real HTTP to a local pretend Spotify, through the shared login code."""
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
os.environ["NO_PROXY"] = "127.0.0.1"
from _fake import Spotify, setup, run, cases, la  # noqa: E402

got = []


class H(BaseHTTPRequestHandler):
    def reply(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0)); got.append((self.command, self.path))
        body = b"AAAAAGlkOmFiYw=="
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    do_GET = do_POST = do_PUT = reply

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
sb = la.spotify_sidebar
sb.API = f"http://127.0.0.1:{srv.server_port}"
acct = sb.Account.__new__(sb.Account); acct.token = lambda: "T"


def commands_that_worked_are_not_errors():
    p = la.Player.__new__(la.Player); p.feed, p.me, p.mode, p.cooldown_until = None, acct, "official app", 0
    p.pause(); p.resume(); p._play_api({"uris": ["spotify:track:x"]}); p.queue("spotify:track:x")
    assert len(got) == 4, got


def unreadable_answers_to_questions_still_are():
    try:
        acct.call("GET", "/me/player/currently-playing")
    except ValueError:
        return
    raise AssertionError("a garbled status must not pass as 'nothing playing'")


class Garbled(Spotify):
    """Does what it's told, but the reply goes through the app's real reply reading."""
    def call(self, method, path, **k):
        r = super().call(method, path, **k)
        if method != "GET":
            acct.call(method, path)
        return r


def following_works_with_unreadable_replies():
    sp = Garbled(); e = setup(sp, [(0, "A"), (68, "B"), (128, "C")])
    run(e, 150)
    starts = [u for a, u, b, p in sp.heard if p < 1]
    assert starts == ["A", "B", "C"], "\n" + sp.show() + "\n" + "\n".join(x for x in e.events if "ERROR" in x)


cases(commands_that_worked_are_not_errors, unreadable_answers_to_questions_still_are, following_works_with_unreadable_replies)
