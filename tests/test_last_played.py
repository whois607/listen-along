import sys; from _env import TMP, ROOT
import listen_along as la
la.time.sleep=lambda x:None
for scenario in ("silent","plays","nonext"):
    calls=[]
    class P:
        mode="official app"; st={"playing":False,"uri":"spotify:track:MINE","left":0}
        def _call(s,m,path,**k):
            calls.append((m,path,k.get("params")))
            if path=="/me/player/next":
                if scenario=="nonext": raise la.SpotifyError(403,{"error":"x"})
                s.st={"playing":scenario=="plays","uri":"spotify:track:THEIRS","left":0}
            if path=="/me/player": return 200,{"device":{"volume_percent":60}}
            return 204,None
        def my_state(s): return s.st
        def pause(s): calls.append(("pause",)); s.st=dict(s.st,playing=False)
        def play(s,fr): calls.append(("play",)); s.st={"playing":True,"uri":fr["uri"],"left":0}
    e=la.Engine(None,P(),la.Settings())
    how=e._park_quietly({"uri":"spotify:track:THEIRS","title":"T","name":"Sam"})
    print(scenario,"->",how); print("  ",[c[1] if len(c)>1 else c[0] for c in calls])
class Q:
    mode="official app"; st={"playing":False,"uri":"spotify:track:THEIRS","left":0}
    def _call(s,*a,**k): raise Exception("should not be called")
    def my_state(s): return s.st
e=la.Engine(None,Q(),la.Settings()); print("already ->", e._park_quietly({"uri":"spotify:track:THEIRS","title":"T","name":"Sam"}))
