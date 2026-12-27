import sys,threading,time; from _env import TMP, ROOT
import listen_along as la, glob, os
for a in ("STATS_FILE","SETTINGS_FILE","LOG_FILE"): setattr(la,a,la.Path(f"{TMP}/t15_{a}.json"))
sm=la.sm; F=next(v for v in vars(la).values() if isinstance(v,type) and hasattr(v,"public_playlists"))
fid="spotify:user:amy"
J={"public_playlists":[{"uri":"spotify:playlist:aa1","name":"road <b>trip</b>'s","owner_uri":fid,"owner_name":"Amy"},{"uri":"spotify:playlist:bb2","name":"indie mix","owner_uri":"spotify:user:zed","owner_name":"zed"},{"uri":"javascript:x","name":"bad"}]}
class R:
    status_code=200
    def raise_for_status(s):
        if fail[0]: raise RuntimeError("HTTP 500")
    def json(s): return J
fail=[False]; calls=[]
class S:
    def get(s,url,**k): calls.append((url,k)); return R()
sm.SESSION=S(); fd=F.__new__(F); fd.token=lambda:"T"; fd.tracks={}
class P: mode="official app"; me=None
e=la.Engine(fd,P(),la.Settings()); e.settings.set("seen_version",la.VERSION); e.heartbeat=time.time()
fr=lambda t,ctx,k,n="": {"id":fid,"name":"amy","uri":"spotify:track:"+t,"title":"Song "+t,"artist":"Art","context_uri":ctx,"context":{"kind":k,"name":n,"url":"https://open.spotify.com/album/z" if k=="Album" else None},"is_playing":True,"timestamp":int(time.time()*1000),"duration_ms":1}
e.stats={"days":{"2026-12-21":{"friends":{fid:{"name":"amy","songs":{"spotify:track:o1":["Old 1","X",1],"spotify:track:o2":["Old 2","X",2]}}}}},"songs":{}}
e.friends={fid:fr("n1","spotify:album:z","Album","Blue")}
p=e.profile(fid); assert [x[1] for x in p["songs"]]==["Old 2","Old 1"], p["songs"]
assert p["first"] and len(p["playlists"])==2 and not any(x["new"] for x in p["playlists"])
assert calls[0][0].endswith("/profile/amy")
e._remember_recent(fid,fr("n1","spotify:album:z","Album","Blue")); e._remember_recent(fid,fr("n2","spotify:track:n2","Single song")); e._remember_recent(fid,fr("n1","spotify:playlist:q","Their Liked Songs"))
J["public_playlists"].append({"uri":"spotify:playlist:cc3","name":"summer 26","owner_uri":fid}); e._profiles.clear()
p=e.profile(fid); assert [x[1] for x in p["songs"]]==["Song n1","Song n2","Old 2","Old 1"]; assert [x[1] for x in p["from"]]==["Their Liked Songs","Album"]
assert [x["name"] for x in p["playlists"] if x["new"]]==["summer 26"]
assert la.Settings()["pl_seen"][fid]==["spotify:playlist:aa1","spotify:playlist:bb2"]
fail[0]=True; e._profiles.clear(); q=e.profile(fid); assert q["playlists"] is None and q["msg"] and q["songs"]; fail[0]=False
srv=la.ThreadingHTTPServer(("127.0.0.1",8793),la.make_handler(e,"K")); threading.Thread(target=srv.serve_forever,daemon=True).start()
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    b=pw.chromium.launch(executable_path=next((p for p in ("/usr/bin/google-chrome","/opt/pw-browsers/chromium") if os.path.exists(p)),None)); pg=b.new_page(viewport={"width":412,"height":900},device_scale_factor=2)
    errs=[]; pg.on("pageerror",lambda x: errs.append(str(x))); pg.route("**/cdnjs*/**",lambda r:r.abort())
    pg.goto("http://127.0.0.1:8793/?k=K"); pg.wait_for_timeout(900); pg.screenshot(path=f"{TMP}/p0.png")
    pg.click(".nm"); pg.wait_for_timeout(800); pg.screenshot(path=f"{TMP}/p1.png")
    assert pg.locator("#profIn .badge").count()==1
    pg.click("[data-tick]"); pg.wait_for_timeout(500); assert pg.locator("#profIn .badge").count()==0
    pg.go_back(); pg.wait_for_timeout(300); assert not pg.evaluate("dlg.open") and pg.locator(".nm").count()==1
    pg.click(".nm"); pg.wait_for_timeout(500); pg.click("text=Close"); pg.wait_for_timeout(300); assert not pg.evaluate("dlg.open")
    pg.click(".nm"); pg.wait_for_timeout(500); pg.keyboard.press("Escape"); pg.wait_for_timeout(300); assert not pg.evaluate("dlg.open")
    e._profiles.clear(); assert not any(x["new"] for x in e.profile(fid)["playlists"]); assert not errs, errs
for f in glob.glob(f"{TMP}/t15_*"): os.remove(f)
print("ok")
