"""Run every test: python tests/run_all.py   (add --quick to skip the slow playback simulations)"""
import subprocess
import sys
from pathlib import Path

here, bad = Path(__file__).resolve().parent, 0
files = sorted(here.glob("test_*.py")) + ([] if "--quick" in sys.argv else sorted(here.glob("sim_*.py")))
for f in files:
    r = subprocess.run([sys.executable, str(f)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    out, ok, note = r.stdout + r.stderr, r.returncode == 0, ""
    if "No module named 'playwright'" in out:
        ok, note = True, "  (skipped: needs playwright)"
    if f.name.startswith("sim_"):
        lines = [x for x in out.splitlines() if "own songs while following" in x]
        note = "  " + (lines[0] if lines else "no result line")
    print(("ok    " if ok else "FAIL  ") + f.stem + note, flush=True)
    if not ok:
        bad += 1
        print("\n".join(out.splitlines()[-6:]))
sys.exit(bool(bad))
