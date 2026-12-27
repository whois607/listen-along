import sys, time; from _env import TMP, ROOT
import listen_along as la
from pathlib import Path
la.SETTINGS_FILE=Path(f"{TMP}/t13_s.json"); la.LOG_FILE=Path(f"{TMP}/t13_l.json"); la.STATS_FILE=Path(f"{TMP}/t13_st.json")
state={"playing":True,"uri":"spotify:track:MP","left":100000}
class P:
    mode="official app"; me=None
    def my_state(s): return dict(state)
class F:
    tracks={"spotify:track:MP":{"title":"Microplastics","artist":"Ashnikko"},"spotify:track:OLD":{"title":"Old Song","artist":"X"}}
    def token(s): return "T"
    def track_info(s,t,u): return s.tracks.get(u,{})
e=la.Engine(F(),P(),la.Settings())
e.friends={"u":{"id":"u","name":"Sam","uri":"spotify:track:MP","title":"Microplastics","artist":"Ashnikko","is_playing":False}}
print("friend picked with no follow:", e._park_friend_id())
e.follow.update(id="u", played="spotify:track:MP")
e._check_me()                                  # sees you playing Microplastics, remembers it
state.update(playing=False, uri=None)          # Spotify goes idle: reports nothing
e.my_cache=None; e.me["checked"]=0; e._check_me()
c=e._you_card(); print("card:", c["title"], "| last_known:", c["last_known"], "| check:", c["check"]["mine"], "vs", c["check"]["their"], "ok =", c["check"]["ok"])
e.friends["u"].update(uri="spotify:track:OLD", title="Old Song")
print("after friend changes song, ok =", e._you_card()["check"]["ok"])
# survives restart
e2=la.Engine(F(),P(),la.Settings()); e2.friends=e.friends; e2.my_cache=(time.time(),False,None)
print("after restart card shows:", e2._you_card()["title"])
