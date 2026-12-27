import sys; from _env import TMP, ROOT
import listen_along as la
la.STATS_FILE=la.Path(f"{TMP}/stats14.json"); la.SETTINGS_FILE=la.Path(f"{TMP}/set14.json"); la.LOG_FILE=la.Path(f"{TMP}/log14.json")
T=[1_800_000_000.0]; la.time.time=lambda:T[0]
class P:
    mode="official app"
    def my_state(s): return s.st
p=P(); e=la.Engine(None,p,la.Settings()); e.stats={"days":{},"songs":{}}
def step(mine,theirs,kind=None,uri="M"):
    T[0]+=20; p.st={"playing":True,"uri":uri,"left":0,"context":mine}; e.my_cache=None
    e._tally({"u":{"id":"u","name":"A","uri":"spotify:track:T","title":"T","artist":"X","is_playing":True,"context_uri":theirs,"context":{"kind":kind}}})
step(None,None)
step("spotify:user:me:collection","spotify:album:1")
step("spotify:playlist:abc","spotify:playlist:37i9dQZF1E1")
step(None,"spotify:track:T")
step("spotify:album:2","spotify:playlist:zz","Their Liked Songs")
step("spotify:playlist:37i9dQZF1EYk","spotify:playlist:zz","Their playlist")
e.follow.update(id="u",played="spotify:track:T"); step(None,None,uri="spotify:track:T")   # listen along's pick
r=e.stats_summary()["periods"]["Today"]
f=lambda d:{k:round(v) for k,v in d.items()}
assert f(r["me_src"])=={"liked":20,"playlist":20,"single":20,"album":20,"mix":20}, r["me_src"]
assert f(r["friends"]["u"]["src"])=={"album":20,"mix":20,"single":20,"liked":20,"playlist":20,"other":20}
e.stats={"days":{"2026-12-20":{"me":50,"friends":{"u":{"name":"A","them":9}}}},"songs":{}}
assert e.stats_summary()["periods"]["All time"]["me_src"]=={}   # days recorded before this version
print("ok")
