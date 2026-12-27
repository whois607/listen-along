"""Shared test setup: finds the app, and keeps every settings/stats/log file in a throwaway folder."""
import atexit
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="la_test_")).as_posix()
atexit.register(shutil.rmtree, TMP, ignore_errors=True)

import listen_along as la  # noqa: E402

la.SETTINGS_FILE = Path(TMP) / "settings.json"
la.STATS_FILE = Path(TMP) / "stats.json"
la.LOG_FILE = Path(TMP) / "log.json"
