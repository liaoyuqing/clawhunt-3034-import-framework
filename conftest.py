"""Pytest bootstrap: put the repository root on sys.path.

The tests import `app.db.*` and `scripts.offline_check`; both resolve from the
repository root, which is what this conftest adds. No test needs a database.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
