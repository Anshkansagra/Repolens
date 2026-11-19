"""Root pytest conftest.

Repo layout: apps/api/ contains the FastAPI application package (`app`) plus its
venv. Pytest inserts only the tests' package directory on sys.path when the tests
package (`apps.api.tests`) is importable, so `app` would not resolve. This hook
adds `apps/api` to sys.path before conftest collection, keeping the existing
`from app...` imports working whether or not `apps/api/tests/__init__.py`
exists.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_API = _ROOT / "apps" / "api"

if str(_API) not in sys.path:
    sys.path.insert(0, str(_API))
