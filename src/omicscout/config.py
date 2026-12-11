"""Settings from environment variables.

Every setting is read as ``OMICSCOUT_<NAME>``; the older ``SDA_<NAME>`` spelling
(from when the tool was called OmicScout) still works.
"""
from __future__ import annotations

import os
from typing import Optional


def env(name: str, default: Optional[str] = None) -> Optional[str]:
    return os.environ.get(f"OMICSCOUT_{name}") or os.environ.get(f"SDA_{name}") or default
