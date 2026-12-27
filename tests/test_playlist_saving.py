import sys; from _env import TMP, ROOT
import listen_along as la
T=[1000.0]; la.time.time=lambda:T[0]
calls=[]
class Me:
    def call(s,m,path,**k):
        calls.append((m,path,k.get("data")))
        if m=="POST" and path=="/me/playlists": return 201,{"id":"PL1"}
        if m=="GET": return 200,{"items":[{"item":{"uri":"spotify:track:OLD"}}],"next":None}
        return 201,{}
class P: mode="official app"; me=Me()
e=la.Engine(None,P(),la.Settings())
T0=[0]; now=[None]
def d(uri,pl=True):
    if now[0]!=uri: now[0],T0[0]=uri,T[0]
    return {"u":{"id":"u","name":"Sam","uri":"spotify:track:"+uri,"title":uri,"artist":"","is_playing":pl,"timestamp":int(T0[0]*1000)}}
e._record(d("A")); T[0]+=10; e._record(d("A")); assert not calls; print("before 20s:", [c[1] for c in calls])
T[0]+=15; e._record(d("A")); T[0]+=8; e._record(d("A"))       # saved once only
e._record(d("B")); T[0]+=5; e._record(d("C")); T[0]+=25; e._record(d("C"))  # B skipped
e._record(d("OLD")); T[0]+=30; e._record(d("OLD"))             # already in playlist
added=[c[2]["uris"] for c in calls if c[1].endswith("/items") and c[0]=="POST"]
assert added==[["spotify:track:A"],["spotify:track:C"]], added
for c in calls: print(c)
print(e.events)
e.set_save("u",False); T[0]+=30; e._record(d("Z")); T[0]+=30; e._record(d("Z")); assert len(calls)==4; print("after turning off, calls:",len(calls))
