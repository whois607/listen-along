import sys; from _env import TMP, ROOT
import listen_along as la
from pathlib import Path
la.SETTINGS_FILE=Path(f"{TMP}/t12_s.json"); la.LOG_FILE=Path(f"{TMP}/t12_l.json"); la.STATS_FILE=Path(f"{TMP}/t12_st.json")
T=[1000.0]; la.time.time=lambda:T[0]; la.time.sleep=lambda x:None
class P:
    mode="official app"; me=None
    def my_state(s): return {"playing":False,"uri":"spotify:track:MINE","left":0}
e=la.Engine(None,P(),la.Settings())
attempts=[]
e._park_quietly=lambda fr: (attempts.append(T[0]), e.me.__setitem__("park_target",fr["uri"]), "tried")[2]
fr={"id":"u","name":"Sam","uri":"spotify:track:G","title":"G","artist":"","is_playing":False}
e.me.update(away=True,parked=True)
for i in range(12):
    e._recheck_last_played(fr, P().my_state()); T[0]+=30
print("attempts (expect 3, at least 60s apart):", [a-1000 for a in attempts])
attempts.clear(); e.me["park_tries"]={}
fr2=dict(fr,is_playing=True); e.me["park_target"]="spotify:track:MINE"   # our last attempt landed on MINE, friend still playing
for i in range(5): e._recheck_last_played(fr2, P().my_state()); T[0]+=70
print("re-parks while friend still playing and ours landed (expect 0):", len(attempts))
