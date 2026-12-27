import sys, os, shutil, time as _t; from _env import TMP, ROOT
import listen_along as la
from pathlib import Path
la.SETTINGS_FILE=Path(f"{TMP}/t11_settings.json"); la.STATS_FILE=Path(f"{TMP}/t11_stats.json"); la.LOG_FILE=Path(f"{TMP}/t11_log.json")
pushes=[]; la.send_push=lambda topic,title,msg,url=None: pushes.append((title,msg))
T=[1_800_000_000.0]; la.time.time=lambda:T[0]
class P:
    mode="official app"; me=None; st={"playing":True,"uri":"spotify:track:S","left":100000}
    def my_state(s): return s.st
class F: tracks={}
e=la.Engine(F(),P(),la.Settings()); e.set_notify("u",True)
def d(uri,pl=True): return {"u":{"id":"u","name":"Sam","uri":"spotify:track:"+uri,"title":"Song "+uri,"artist":"Art","is_playing":pl}}
# --- sync moment: not following u, both on S
e._tally(d("S")); T[0]+=5; e.my_cache=None; e._tally(d("S")); T[0]+=5; e.my_cache=None; e._tally(d("S"))
print("moments sent:", [p[0] for p in pushes])
# --- following u: no moment
pushes.clear(); e.follow["id"]="u"; e._moments={}; T[0]+=5; e.my_cache=None; e._tally(d("S"))
print("moment while following (should be none):", pushes)
print("shared:", e.stats["shared"]["u"])
# --- recap
pushes.clear(); e.send_recap(); print("recap:", pushes[0][0]); print(pushes[0][1])
# --- recap schedule: Sunday 19:30 local fires once
import time as realtime
sunday=[x for x in range(int(T[0]), int(T[0])+8*86400, 3600) if realtime.localtime(x).tm_wday==6 and realtime.localtime(x).tm_hour==19][0]
_orig_lt=realtime.localtime; la.time.localtime=lambda *a: _orig_lt(sunday) if not a else _orig_lt(*a)
pushes.clear(); e._maybe_weekly_recap(); e._maybe_weekly_recap(); print("recaps on Sunday 7pm (expect 1):", len(pushes))
# --- updater
dl=Path(f"{TMP}/t11_home/Downloads"); shutil.rmtree(f"{TMP}/t11_home",ignore_errors=True); dl.mkdir(parents=True)
src=open(ROOT/'listen_along.py',encoding='utf-8').read()
(dl/'listen_along (1).py').write_text(src.replace('VERSION = "'+la.VERSION+'"','VERSION = "9.9.9"'))
(dl/'listen_along (2).py').write_text(src.replace('VERSION = "'+la.VERSION+'"','VERSION = "1.9.0"'))
la.Path.home=staticmethod(lambda: Path(f"{TMP}/t11_home"))
found=la.find_update(); print("found:", found)
work=Path(f"{TMP}/t11_home/app"); work.mkdir(); (work/'listen_along.py').write_text(src)
la.__file__=str(work/'listen_along.py'); execs=[]; la.os.execv=lambda *a: execs.append(a)
la.time.sleep=lambda x:None
print(la.install_update(found['path'])); _t.sleep(0.3)
print("installed version:", 'VERSION = "9.9.9"' in (work/'listen_along.py').read_text(), "backup:", (work/'listen_along.prev.py').exists(), "restart called:", bool(execs))
(dl/'broken.py').write_text("x = (")
try: la.install_update(str(dl/'broken.py')); print("BROKEN INSTALLED (bad)")
except SyntaxError: print("broken file refused, app untouched:", 'VERSION = "9.9.9"' in (work/'listen_along.py').read_text())
