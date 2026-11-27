"""One-time local library import with rollback of schedule ownership on failure."""

from contextlib import ExitStack, closing
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from .core import Store
from .scheduler import Scheduler


def legacy_directory():
    return Path(os.environ.get('SIMPLESCHEDULER_DATA_DIR') or
                Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'simplescheduler')


def backup(source, destination):
    with closing(sqlite3.connect(source)) as origin, closing(sqlite3.connect(destination)) as target:
        origin.backup(target)


def migrate_library(source, target, unit_dir=None, run=None, timer_state_dir=None):
    source = Path(source).resolve()
    if not (source / 'library.db').is_file():
        raise ValueError('No SimpleScheduler library was found.')
    if source == target.directory.resolve():
        raise ValueError('Choose a separate Unity script library.')
    if target.get_setting('simplescheduler_import'):
        raise ValueError('This SimpleScheduler library has already been imported.')
    if any(script.in_library for script in target.scripts()):
        raise ValueError('Import into an empty Unity script library, before discovering or adding scripts.')
    scheduler = Scheduler(target, unit_dir=unit_dir, run=run)
    timer_state_dir = Path(timer_state_dir) if timer_state_dir is not None else Path(
        os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'systemd/timers'
    stamp_backups = {}
    copied = []
    disabled_legacy = []
    installed = []
    with tempfile.TemporaryDirectory(prefix='unity-script-import-') as temporary, ExitStack() as locks:
        temporary = Path(temporary)
        original = temporary / 'original.db'
        backup(target.database, original)
        snapshot_dir = temporary / 'snapshot'
        snapshot_dir.mkdir()
        # SQLite backup includes committed WAL content without modifying the source database.
        with closing(sqlite3.connect((source / 'library.db').as_uri() + '?mode=ro', uri=True)) as origin, closing(sqlite3.connect(snapshot_dir / 'library.db')) as destination:
            origin.backup(destination)
        snapshot = Store(snapshot_dir)
        scripts = snapshot.scripts()
        for script in scripts:
            # Validate IDs before constructing filenames or touching units.
            scheduler.unit_name(script)
            if script.enabled or script.last_status == "running":
                lock_path = source / 'logs' / f'{script.id}.lock'
                lock = locks.enter_context(lock_path.open('a+'))
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError(f'Stop {script.name} in SimpleScheduler before importing.') from None
        def copy_file(path, directory):
            if not path.is_file():
                return path
            destination = directory / path.name
            if destination.exists():
                raise ValueError(f'Import would overwrite {destination}. Move that file before importing.')
            # Record before copying so a partial copy is removed after any failure.
            copied.append(destination)
            shutil.copy2(path, destination)
            return destination
        try:
            # Copy managed files; imported scripts retain their original locations.
            with snapshot.connect() as db:
                for script in scripts:
                    path = Path(script.path)
                    if script.managed and path.parent.resolve() == source / 'scripts':
                        new_path = copy_file(path, target.scripts_dir)
                        db.execute('UPDATE scripts SET path=? WHERE id=?', (str(new_path), script.id))
                for row in db.execute('SELECT id,log_path FROM runs').fetchall():
                    path = Path(row['log_path'])
                    if path.parent.resolve() == source / 'logs':
                        new_path = copy_file(path, target.logs_dir)
                        db.execute('UPDATE runs SET log_path=? WHERE id=?', (str(new_path), row['id']))
                db.execute("UPDATE runs SET status='interrupted',finished=? WHERE status='running'", (time.time(),))
                # Folder rules and discovery locations follow the migrated managed directory.
                def remap(value):
                    if isinstance(value, str) and (value == str(source / 'scripts') or value.startswith(str(source / 'scripts') + '/')):
                        return str(target.scripts_dir) + value[len(str(source / 'scripts')):]
                    if isinstance(value, list):
                        return [remap(item) for item in value]
                    if isinstance(value, dict):
                        return {remap(key): remap(item) for key, item in value.items()}
                    return value
                for row in db.execute('SELECT key,value FROM settings').fetchall():
                    db.execute('UPDATE settings SET value=? WHERE key=?', (json.dumps(remap(json.loads(row['value']))), row['key']))
            scripts = snapshot.scripts()
            scheduled = [script for script in scripts if script.enabled and script.schedule != 'manual']
            for script in scheduled:
                for extension in ('timer', 'service'):
                    name = f'simplescheduler-{script.id}.{extension}'
                    if (scheduler.unit_dir / name).exists():
                        # Remember actual enablement. Disabled service units must not be enabled on rollback.
                        enabled = any((folder / name).is_symlink() for folder in scheduler.unit_dir.glob('*.wants'))
                        disabled_legacy.append((name, enabled))
                        argv = ['systemctl', '--user', 'disable']
                        if extension == 'timer':
                            argv.append('--now')
                        scheduler._run([*argv, name])
            for script in scheduled:
                if script.schedule not in ('hourly', 'daily', 'weekly'):
                    continue
                old_stamp = timer_state_dir / f'stamp-simplescheduler-{script.id}.timer'
                if old_stamp.is_file():
                    new_stamp = timer_state_dir / f'stamp-{scheduler.unit_name(script)}.timer'
                    saved = temporary / new_stamp.name if new_stamp.exists() else None
                    if saved:
                        shutil.copy2(new_stamp, saved)
                    stamp_backups[new_stamp] = saved
                    # Preserve Persistent=true catch-up across the unit rename.
                    shutil.copy2(old_stamp, new_stamp)
            backup(snapshot.database, target.database)
            for script in scheduled:
                installed.append(script)
                scheduler.apply(script)
            target.set_setting('simplescheduler_import', {'source': str(source), 'at': time.time()})
        except Exception as error:
            rollback_errors = []
            for script in reversed(installed):
                try:
                    scheduler._install(replace(script, enabled=False))
                except Exception as rollback_error:
                    rollback_errors.append(str(rollback_error))
            backup(original, target.database)
            for path in copied:
                path.unlink(missing_ok=True)
            for stamp, saved in stamp_backups.items():
                try:
                    if saved:
                        shutil.copy2(saved, stamp)
                    else:
                        stamp.unlink(missing_ok=True)
                except OSError as rollback_error:
                    rollback_errors.append(str(rollback_error))
            for name, enabled in disabled_legacy:
                if enabled:
                    try:
                        scheduler._run(['systemctl', '--user', 'enable', *(['--now'] if name.endswith('.timer') else []), name])
                    except Exception as rollback_error:
                        rollback_errors.append(str(rollback_error))
            if rollback_errors:
                raise RuntimeError(f'Import failed: {error}. Some schedules could not be restored: {"; ".join(rollback_errors)}') from error
            raise
    return len(scripts)
