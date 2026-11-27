"""Execute user-authored Linux scripts with bounded capture and cancellation."""

import asyncio
from contextlib import suppress
import os
from pathlib import Path
import signal

from .script import RuleError, ScriptResult, validate_shell


OUTPUT_LIMIT = 8192


async def run_shell(payload):
    validate_shell(payload)
    directory = Path(payload.get("directory") or Path.home()).expanduser()
    try:
        process = await asyncio.create_subprocess_exec(
            "/bin/" + payload.get("interpreter", "sh"), "-c", payload["script"],
            cwd=directory, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    except OSError as error:
        raise RuleError(f"Could not start shell script: {error.strerror}") from None

    buffers = [bytearray(), bytearray()]
    truncated = False

    async def drain(stream, buffer):
        nonlocal truncated
        while chunk := await stream.read(4096):
            remaining = max(0, OUTPUT_LIMIT - len(buffer))
            buffer.extend(chunk[:remaining])
            truncated |= len(chunk) > remaining

    readers = [asyncio.create_task(drain(process.stdout, buffers[0])),
               asyncio.create_task(drain(process.stderr, buffers[1]))]
    completion = asyncio.gather(process.wait(), *readers)

    async def stop():
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(asyncio.shield(completion), .5)
        except TimeoutError:
            pass
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        await completion

    timed_out = False
    try:
        await asyncio.wait_for(asyncio.shield(completion), payload.get("timeout", 60))
    except TimeoutError:
        timed_out = True
        await stop()
    except asyncio.CancelledError:
        await stop()
        raise
    return ScriptResult(process.returncode, buffers[0].decode("utf-8", "replace"),
                        buffers[1].decode("utf-8", "replace"), truncated, timed_out)
