#!/usr/bin/env python3
"""Unity's standalone script runner, used by the library, routines and systemd."""

from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from unity_automation.scripts.core import Store, command_for, validate_execution
from unity_automation.scripts.tasks import close_app, launch_app

MAX_LOG_BYTES = 2 * 1024 * 1024


class Cancelled(Exception):
    pass


def stop(data_dir, script_id):
    store = Store(data_dir)
    script = store.get(script_id)
    if not script:
        return 0
    try:
        pid = int((store.logs_dir / f"{script.id}.lock").read_text())
        fd = os.pidfd_open(pid)
    except (FileNotFoundError, ProcessLookupError, ValueError):
        return 0
    try:
        argv = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
        expected = [str(Path(__file__).resolve()), '--data-dir', str(store.directory.resolve()), '--id', script.id]
        decoded = [os.fsdecode(arg) for arg in argv]
        if decoded[1:6] == expected and (Path('/proc') / str(pid)).stat().st_uid == os.getuid():
            signal.pidfd_send_signal(fd, signal.SIGTERM)
    except (FileNotFoundError, ProcessLookupError):
        pass
    finally:
        os.close(fd)
    return 0


def run(data_dir: Path, script_id: str, trigger="manual") -> int:
    store = Store(data_dir)
    script = store.get(script_id)
    if not script or not script.enabled:
        print("This script is disabled or no longer in the library.", file=sys.stderr)
        return 1
    validate_execution(script)
    lock = (store.logs_dir / f"{script.id}.lock").open("a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("This script is already running.", file=sys.stderr)
        lock.close()
        return 75
    lock.seek(0)
    lock.truncate()
    lock.write(str(os.getpid()))
    lock.flush()
    run_id = uuid.uuid4().hex
    log_path = store.logs_dir / f"{run_id}.log"
    process = None
    cancelled = False
    exit_code = 1
    size = 0
    previous_handlers = {}

    def kill_group(sig):
        if process:
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                pass

    def terminate(_signum, _frame):
        nonlocal cancelled
        cancelled = True
        kill_group(signal.SIGTERM)
        signal.alarm(5)

    def kill(_signum, _frame):
        kill_group(signal.SIGKILL)

    for sig, handler in ((signal.SIGTERM, terminate), (signal.SIGINT, terminate), (signal.SIGALRM, kill)):
        previous_handlers[sig] = signal.signal(sig, handler)
    try:
        with store.connect() as db:
            db.execute("UPDATE runs SET status='interrupted',finished=? WHERE script_id=? AND status='running'",
                       (time.time(), script.id))
            db.execute("INSERT INTO runs (id,script_id,name,started,status,log_path,trigger) VALUES (?,?,?,?,?,?,?)",
                       (run_id, script.id, script.name, time.time(), "running", str(log_path), trigger))
        with log_path.open("wb") as output:
            def write(chunk):
                nonlocal size
                if size < MAX_LOG_BYTES:
                    output.write(chunk[:MAX_LOG_BYTES - size])
                    output.flush()
                size += len(chunk)

            def check():
                if cancelled:
                    raise Cancelled()

            def execute(argv):
                nonlocal process
                check()
                process = subprocess.Popen(argv, cwd=Path(script.path).parent,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    # A stop can arrive between checking and starting the child.
                    if cancelled:
                        kill_group(signal.SIGTERM)
                    while chunk := os.read(process.stdout.fileno(), 8192):
                        write(chunk)
                    code = process.wait()
                    check()
                    return code
                finally:
                    if process.poll() is None:
                        kill_group(signal.SIGKILL)
                        process.wait()
                    process.stdout.close()
                    process = None

            def tasks(items, phase, keep_going=False):
                failed = False
                for index, task in enumerate(items, 1):
                    check()
                    write(f"\n[{phase} {index}: {task['kind']}]\n".encode())
                    try:
                        if task['kind'] == 'wait':
                            until = time.monotonic() + task['seconds']
                            while time.monotonic() < until:
                                check()
                                time.sleep(min(.05, max(0, until - time.monotonic())))
                        elif task['kind'] == 'launch':
                            launch_app(task['app'])
                        elif task['kind'] == 'close':
                            close_app(task['app'])
                        elif execute(task['argv']):
                            raise ValueError("Task command returned a nonzero exit status.")
                    except Cancelled:
                        raise
                    except Exception as error:
                        write((str(error) + '\n').encode('utf-8', errors='replace'))
                        failed = True
                        if not keep_going:
                            break
                return not failed

            try:
                try:
                    if tasks(script.before_tasks, 'Before script'):
                        write(b'[Script]\n')
                        exit_code = execute(command_for(Path(script.path), script.language))
                except Cancelled:
                    raise
                except Exception as error:
                    write((str(error) + '\n').encode('utf-8', errors='replace'))
                # Cleanup runs after success or failure, including a failed setup task.
                if not tasks(script.after_tasks, 'After script', keep_going=True) and exit_code == 0:
                    exit_code = 1
            except Cancelled:
                exit_code = 130
            if size > MAX_LOG_BYTES:
                output.write(b'\n[Output truncated at 2 MiB]\n')
        status = 'cancelled' if cancelled else 'success' if exit_code == 0 else 'failed'
    finally:
        signal.alarm(0)
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
        with store.connect() as db:
            db.execute("UPDATE runs SET finished=?, status=?, exit_code=? WHERE id=?",
                       (time.time(), locals().get('status', 'interrupted'), exit_code, run_id))
        lock.close()
    return exit_code if exit_code >= 0 else 128 - exit_code


def main():
    parser = argparse.ArgumentParser(description="Run a Unity library script with its before/after tasks.")
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--id', required=True)
    parser.add_argument('--trigger', choices=('manual', 'scheduled', 'routine'), default='manual')
    parser.add_argument('--stop', action='store_true')
    args = parser.parse_args()
    return stop(args.data_dir, args.id) if args.stop else run(args.data_dir, args.id, args.trigger)


if __name__ == '__main__':
    raise SystemExit(main())
