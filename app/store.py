"""What the server keeps in memory, shared by the two route modules."""
from __future__ import annotations

import asyncio

from app.models import Job

jobs: dict[str, Job] = {}

# Strong references to fire-and-forget tasks: the event loop only keeps weak
# references, and a queued transcription may wait a long time.
_background_tasks: set[asyncio.Task] = set()


def spawn(coro) -> asyncio.Task:
    """create_task that keeps a strong reference until the task finishes."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task
