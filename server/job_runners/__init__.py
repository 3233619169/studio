# -*- coding: utf-8 -*-
"""Registered job runners.

Importing this package populates ``HANDLERS`` used by ``server.worker``.  The
API never executes a runner inline; it only writes a job row.
"""

from __future__ import annotations

from server.job_runners.base import (
    HANDLERS,
    JobContext,
    activate_job_context,
    register_handler,
)

# Import side effects register every handler.
from server.job_runners import (  # noqa: E402,F401  (order matters only for names)
    asset_runner,
    chapter_plan_runner,
    image_runner,
    script_runner,
    storyboard_runner,
)

__all__ = ["HANDLERS", "JobContext", "activate_job_context", "register_handler"]
