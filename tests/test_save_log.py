"""Save log: one tap puts a readable file in Downloads on the phone, or downloads it in the browser elsewhere."""
import json
import os
import threading
import urllib.request
from pathlib import Path
from _env import TMP
from _fake import Spotify, setup, cases, la

DL = Path(TMP) / "Download"; DL.mkdir()
la.DOWNLOADS = DL


def engine():
    e = setup(Spotify(), [(0, "A")]); e.key = "KEY123"
    for i in range(3):
        e.log(f"line {i} \u00e9\U0001f3b5")
    return e


def server(e):
    srv = la.ThreadingHTTPServer(("127.0.0.1", 0), la.make_handler(e, "KEY123"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}"


def post(base):
    q = urllib.request.Request(base + "/api/savelog?k=KEY123", data=b"{}", method="POST")
    return json.loads(urllib.request.urlopen(q).read())


def android(on):
    la._is_android = lambda: on


def phone_saves_into_downloads():
    android(True); r = post(server(engine()))
    f = DL / r["name"]
    assert r["saved"] and f.suffix == ".txt" and "line 2 \u00e9\U0001f3b5" in f.read_text(encoding="utf-8"), r


def no_storage_permission_falls_back_to_the_browser():
    android(True); la.DOWNLOADS = Path(TMP) / "missing"
    r = post(server(engine())); la.DOWNLOADS = DL
    assert not r["saved"] and "line 2" in r["text"], r


def file_is_easy_to_read_and_has_no_secrets():
    e = engine(); topic = e.settings["ntfy_topic"]
    e.log_err("x", RuntimeError(f"http://127.0.0.1:8777/?k=KEY123 {topic}"))
    t = e.log_text()
    assert t.index("line 0") < t.index("line 2"), "oldest first"
    for want in (la.VERSION, "Errors", "offline", "When they go offline", "Python"):
        assert want.lower() in t.lower(), want
    assert "KEY123" not in t and topic not in t, t


def findings_survive_a_long_log():
    e = engine(); e.log("Spotify's friend feed sends, not used: foo (text)"); e.log("unknown source type, please report this line: x")
    for i in range(e.LOG_MAX + 5):
        e.log(f"noise {i}")
    t = e.log_text()
    assert "foo (text)" in t and "unknown source type" in t
    assert len(e.snapshot()["events"]) <= 200, "the page should stay light"


def button_works_on_a_phone_screen():
    from playwright.sync_api import sync_playwright
    e = engine(); e.heartbeat = la.time.time(); base = server(e)
    exe = next((p for p in ("/usr/bin/google-chrome", "/opt/pw-browsers/chromium") if os.path.exists(p)), None)
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=exe)
        pg = b.new_page(viewport={"width": 412, "height": 900}, device_scale_factor=2, has_touch=True, is_mobile=True, accept_downloads=True)
        pg.set_default_timeout(5000); errs = []; pg.on("pageerror", lambda x: errs.append(str(x))); pg.route("**/cdnjs*/**", lambda r: r.abort())
        pg.goto(base + "/?k=KEY123"); pg.wait_for_timeout(700)
        android(True); pg.click("summary:has-text('Debug log')"); pg.click("#svlog"); pg.wait_for_timeout(500)
        said = pg.inner_text("#svmsg"); assert "Downloads" in said and ".txt" in said, said
        if os.environ.get("SHOT"):
            pg.locator("#svlog").scroll_into_view_if_needed(); pg.screenshot(path=os.environ["SHOT"])
        android(False)
        with pg.expect_download() as d:
            pg.click("#svlog")
        assert "line 2" in Path(d.value.path()).read_text(encoding="utf-8") and d.value.suggested_filename.endswith(".txt")
        assert not errs, errs


cases(phone_saves_into_downloads, no_storage_permission_falls_back_to_the_browser, file_is_easy_to_read_and_has_no_secrets,
      findings_survive_a_long_log, button_works_on_a_phone_screen)
