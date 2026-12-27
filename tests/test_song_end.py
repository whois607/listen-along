import sys; from _env import TMP, ROOT
import listen_along as la
T=[1000.0]; la.time.time=lambda:T[0]; la.time.sleep=lambda s: T.__setitem__(0,T[0]+s)
log=[]
class P:
    mode="official app"; me_st={"playing":True,"uri":None,"left":0}
    def play(s,fr): log.append(("play",fr["uri"][-1])); s.me_st={"playing":True,"uri":fr["uri"],"left":180000}
    def pause(s): log.append(("pause",)); s.me_st=dict(s.me_st,playing=False)
    def queue(s,u): pass
    def my_state(s): return s.me_st
p=P(); e=la.Engine(None,p,la.Settings())
def fr(uri,ts): return {"id":"u","name":"Sam","uri":"spotify:track:"+uri,"title":uri,"artist":"","duration_ms":180000,"context_uri":None,"is_playing":True,"timestamp":ts}
def tick(f,dt): T[0]+=dt; e.friends={"u":f}; e._step_safe(); e._check_me()
e.follow={"id":"u","played":None,"queued":None,"pending":None}
tick(fr("A",1),0)
T[0]+=177; p.me_st["left"]=3000
tick(fr("A",1),0); print(log, e.follow.get("waiting"), e._next_interval())
tick(fr("B",2),3); print(log, e.follow.get("waiting"))
