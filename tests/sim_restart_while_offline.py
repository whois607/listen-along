import sys, time as _t, threading
from _env import TMP, ROOT
import listen_along as la
SPEED=10.0; T0=_t.time()
def now(): return T0+(_t.time()-T0)*SPEED
class FakeTime:
    def __getattr__(s,n): return getattr(_t,n)
    def time(s): return now()
    def sleep(s,x): _t.sleep(max(0,x)/SPEED)
la.time=FakeTime()
la.STATS_FILE=la.Path(f"{TMP}/stats.json"); la.LOG_FILE=la.Path(f"{TMP}/log.json"); la.SETTINGS_FILE=la.Path(f"{TMP}/settings.json")
DUR=40_000  # 40s songs
# ---- friend script: (start_offset_s, uri or None=offline)
script=[(-500,"X"),(-400,None)]
LAG=3
def friend_at(t):
    cur=None; start=0
    for off,u in script:
        if t>=off: cur,start=u,off
    return cur,start
class Feed:
    tracks={}
    def read(s):
        t=now()-T0-LAG
        u,start=friend_at(t)
        playing=u is not None
        if not playing: u,start=[x for x in script if x[1]][-1][1],0
        uri="spotify:track:"+u; s.tracks[uri]={"title":u}
        return {"f":{"id":"f","name":"Sam","uri":uri,"title":u,"artist":"Art","duration_ms":DUR,"context_uri":None,
                     "context":None,"is_playing":playing,"timestamp":int((T0+start)*1000)}}
# ---- my Spotify
heard=[]  # (sim_seconds, uri)
class Me:
    def __init__(s): s.uri="spotify:track:LIKED0"; s.start=now(); s.playing=True; s.prog0=0; s.queue=[]
    def _tick(s):
        if s.playing and (now()-s.start)*1000+s.prog0>=DUR:   # song ended -> queue or autoplay one of mine
            s.n=getattr(s,"n",0)+1; s.uri=s.queue.pop(0) if s.queue else "spotify:track:LIKED%d"%s.n; s.start=now(); s.prog0=0
    def state(s):
        s._tick(); prog=s.prog0+((now()-s.start)*1000 if s.playing else 0)
        return {"playing":s.playing,"uri":s.uri,"left":max(0,DUR-prog)}
me=Me()
def sampler():
    while True:
        st=me.state()
        if st["playing"]: heard.append((round(now()-T0,1),st["uri"].split(":")[-1]))
        _t.sleep(0.05)
threading.Thread(target=sampler,daemon=True).start()
class Player:
    mode="official app"; me=None; switch_method="direct"
    def play(s,fr): me.uri=fr["uri"]; me.start=now(); me.prog0=0; me.playing=True
    def pause(s):
        st=me.state(); me.prog0=DUR-st["left"]; me.playing=False
    def resume(s): me.start=now(); me.playing=True
    def my_state(s): return me.state()
    def queue(s,u): me.queue.append(u)
    def remaining(s): st=me.state(); return st["playing"],st["left"]
    def _call(s,m,path,**k):
        if path=="/me/player/queue" and m=="POST": me.queue.append(k["params"]["uri"])
        if path=="/me/player/queue" and m=="GET": return 200,{"queue":[{"uri":u} for u in me.queue]}
        if path=="/me/player/next": me.uri=me.queue.pop(0) if me.queue else me.uri; me.start=now(); me.prog0=0; me.playing=True
        return 204,None
e=la.Engine(Feed(),Player(),la.Settings())
e.follow={"id":"f","played":None,"queued":None,"pending":None,"armed":False}
threading.Thread(target=e.loop,daemon=True).start()
# I pause at sim 200s (friend offline since 175) and stay paused
def me_pause():
    while now()-T0<100: _t.sleep(0.05)
    Player().pause(); print("YOU PAUSED at", round(now()-T0))

def me_resume():
    while now()-T0<262: _t.sleep(0.05)
    me.uri="spotify:track:MY_OWN_PICK"; me.start=now(); me.prog0=0; me.playing=True; print("YOU PRESSED PLAY on your own song at", round(now()-T0))

while now()-T0<420: _t.sleep(0.2)
# ---- report
segs=[]
for t,u in heard:
    if not segs or segs[-1][1]!=u: segs.append([t,u,t])
    else: segs[-1][2]=t
print("WHAT YOU HEARD (sim seconds):")
for a,u,b in segs: print(f"  {a:6.1f}-{b:6.1f}  {u}")
mine=[s for s in segs if s[1].startswith("MINE") and s[0]>5]
print("Your own songs while following:", mine or "none")
print("\nLOG:"); [print(" ",x[15:]) for x in e.events]
print("\nfinal state: away",e.me["away"],"parked",e.me["parked"],"my uri",me.uri,"playing",me.playing)

print("\n".join(e.events[-30:]) if hasattr(e,"events") else "")

theirs = [u for a, u, b in segs if u and "LIKED" not in u]
print("Times their song came on:", len(theirs), theirs)
assert len(theirs) <= 0, "their last song kept interrupting your own music"
