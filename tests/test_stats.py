import sys; from _env import TMP, ROOT
import listen_along as la
la.STATS_FILE=la.Path(f"{TMP}/stats_test.json")
T=[1_800_000_000.0]; la.time.time=lambda:T[0]
class P:
    mode="official app"; st={"playing":False,"uri":None,"left":0}
    def my_state(s): return s.st
p=P(); e=la.Engine(None,p,la.Settings()); e.stats={"days":{},"songs":{}}
def d(uri,pl): return {"u":{"id":"u","name":"Sam","uri":"spotify:track:"+uri,"title":uri,"artist":"Art","is_playing":pl}}
def step(dt, me, them_uri, them_pl):
    T[0]+=dt; p.st={"playing":me is not None,"uri":("spotify:track:"+me) if me else None,"left":0}; e.my_cache=None; e._tally(d(them_uri,them_pl))
step(0,None,"A",False)          # first sample just sets the clock
step(60,None,"A",True)          # they listen 60s alone
step(60,"A","A",True)           # together same song 60s
step(60,"B","A",True)           # together different 60s
step(60,"B","A",False)          # just me 60s
step(3600,"B","A",True)         # long gap capped at 30s
s=e.stats_summary()["periods"]["Today"]; print(round(s["me"]), {k:round(v) for k,v in s["friends"]["u"].items() if not isinstance(v,(str,list,dict))})
