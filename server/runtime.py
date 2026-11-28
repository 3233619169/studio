# -*- coding: utf-8 -*-
"""server/runtime.py — process identity shared by health and restart endpoints."""

from __future__ import annotations

import uuid

INSTANCE_ID = f"studio-{uuid.uuid4().hex[:12]}"
RESTART_EXIT_CODE = 75
