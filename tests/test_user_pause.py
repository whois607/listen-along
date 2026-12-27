import sys; from _env import TMP, ROOT
import listen_along as la
T=[1000.0]; la.time.time=lambda:T[0]; la.time.sleep=lambda s: T.__setitem__(0,T[0]+s)
log=[]
class P:
    mode="official app"; me_st={"playing":True,"uri":None,"left":180000}
    def play(s,fr): log.append(fr["uri"][-1]); s.me_st={"playing":True,"uri":fr["uri"],"left":180000}
    def pause(s): log.append("pause"); s.me_st=dict(s.me_st,playing=False)
    def queue(s,u): log.append("queue"+u[-1])
    def my_state(s): return s.me_st
p=P(); e=la.Engine(None,p,la.Settings())
def fr(uri,pl=True,ts=1): return {"id":"u","name":"Sam","uri":"spotify:track:"+uri,"title":uri,"artist":"","duration_ms":180000,"context_uri":None,"is_playing":pl,"timestamp":ts}
def tick(f,dt): T[0]+=dt; e.friends={"u":f}; e._step_safe()
e.follow={"id":"u","played":None,"queued":None,"pending":None}
tick(fr("A",ts=1),0)
tick(fr("B",ts=2),5); tick(fr("C",ts=3),2); tick(fr("C",False,3),2); tick(fr("D",ts=4),2); tick(fr("D",ts=4),2)
print("skipping:", log)          # expect A, then D only (B, C skipped past, no queue from blip)
tick(fr("E",ts=5),60); print("normal change after settling:", log[-1])
tick(fr("E",False,5),5); print("short stop, nothing:", log[-1])
tick(fr("E",False,5),100); print("real offline:", log[-1])
