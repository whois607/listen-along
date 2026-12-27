import sys; from _env import TMP, ROOT
import listen_along as la
T=[1000.0]; la.time.time=lambda:T[0]; la.time.sleep=lambda s: None
log=[]
class P:
    mode="official app"; me_st={"playing":True,"uri":None,"left":0}
    def play(s,fr): log.append(("play",fr["uri"][-1])); s.me_st={"playing":True,"uri":fr["uri"],"left":0}
    def pause(s): log.append(("pause",)); s.me_st=dict(s.me_st,playing=False)
    def queue(s,u): log.append(("queue",u[-1]))
    def my_state(s): return s.me_st
    def remaining(s): return True,60000
p=P(); e=la.Engine(None,p,la.Settings())
def fr(uri,pl,ts,dur=180000): return {"id":"u","name":"Sam","uri":"spotify:track:"+uri,"title":uri,"artist":"","duration_ms":dur,"context_uri":None,"is_playing":pl,"timestamp":ts}
def tick(f, dt):
    T[0]+=dt; e.friends={"u":f}; e._step_safe(); e._check_me()
e.follow={"id":"u","played":None,"queued":None,"pending":None}
tick(fr("A",True,100),0); print("start", log, "interval", e._next_interval())
T[0]+=175; print("near end interval", e._next_interval())
p.me_st={"playing":True,"uri":"spotify:track:X","left":0}      # autoplay kicked in
tick(fr("A",True,100),2); print("autoplay guard", log[-1], e.follow.get("waiting"), e.status)
tick(fr("B",True,300),2); print("next song", log[-1], e.follow.get("waiting"))
tick(fr("A",True,100),2); print("stale flap ignored:", log[-1])
# I stop listening
p.me_st={"playing":False,"uri":"spotify:track:B","left":0}
for _ in range(6): tick(fr("B",True,300),25)
print("away", e.me["away"], log[-2:], e.status[:60])
tick(fr("C",True,500),25); print("no autoplay while away:", log[-1])
p.me_st={"playing":True,"uri":"spotify:track:Z","left":0}
tick(fr("C",True,500),25); print("back:", e.me["away"], e.status)
tick(fr("D",True,700),5); print("resumes at next song:", log[-1])
