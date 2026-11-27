"""Await script runners from a routine and propagate stop to their process groups."""

import asyncio

from ..script import RuleError
from .core import Store
from .scheduler import Scheduler


async def execute_library_script(identifier, store=None):
    store = store or Store()
    script = store.get(identifier)
    if not script or not script.enabled:
        raise RuleError('This library script is disabled or missing. Enable it in Scripts first.')
    process = await asyncio.create_subprocess_exec(*Scheduler(store).command(script, 'routine'),
                                                   stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, error = await process.communicate()
    except asyncio.CancelledError:
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 7)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        raise
    if process.returncode:
        runs = store.runs(script.id, limit=1)
        detail = error.decode('utf-8', errors='replace').strip()
        log = ' See Scripts → Run History for output.' if runs else ''
        raise RuleError((detail or f'{script.name} exited with status {process.returncode}.') + log)
