"""Script schedules, before/after tasks, import rollback, and routine execution."""

import asyncio
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from unity_automation.script import RuleError, parse
from unity_automation.workflow import from_source, to_source
from unity_automation.scripts.core import Store, validate_execution
from unity_automation.scripts.execution import execute_library_script
from unity_automation.scripts.migration import migrate_library
from unity_automation.scripts.runner import run
from unity_automation.scripts.scheduler import Scheduler
from unity_automation.scripts.tasks import validate_tasks


class Fixture:
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='unity-script-test-')
        self.root = Path(self.temporary.name)
        self.store = Store(self.root / 'data')
        self.calls = []
        self.scheduler = Scheduler(self.store, self.root / 'units', run=lambda argv: self.calls.append(argv) or 'yes')
        self.script = self.store.create('Example', 'python', 'print("script output", flush=True)\n')
        self.script = replace(self.script, enabled=True)
        self.store.update(self.script)

    def tearDown(self):
        self.temporary.cleanup()

    def task(self, text):
        return {'kind': 'command', 'argv': [sys.executable, '-c', f'print({text!r})']}


class SchedulingTests(Fixture, unittest.TestCase):
    def test_delayed_login_arms_next_session_without_blocking_or_running_now(self):
        for seconds in (15, 120):
            script = replace(self.script, schedule='login', login_delay=seconds)
            self.scheduler.apply(script)
            name = self.scheduler.unit_name(script)
            timer = (self.scheduler.unit_dir / (name + '.timer')).read_text()
            service = (self.scheduler.unit_dir / (name + '.service')).read_text()
            self.assertIn(f'OnActiveSec={seconds}s', timer)
            self.assertIn('WantedBy=graphical-session.target', timer)
            self.assertIn('PartOf=graphical-session.target', timer)
            self.assertNotIn('WantedBy=graphical-session.target', service)
            self.assertNotIn('sleep', service)
            self.assertFalse(any('--now' in argv for argv in self.calls))
        self.scheduler.apply(replace(script, login_delay=0))
        self.assertFalse((self.scheduler.unit_dir / (name + '.timer')).exists())
        self.assertIn('WantedBy=graphical-session.target', (self.scheduler.unit_dir / (name + '.service')).read_text())

    def test_execution_settings_survive_reopen_and_undo(self):
        script = replace(self.script, login_delay=120, before_tasks=[self.task('before')], after_tasks=[{'kind': 'wait', 'seconds': .01}])
        self.scheduler.apply(script)
        store = Store(self.store.directory)
        self.assertEqual(store.get(script.id), script)
        self.scheduler.remove(script)
        store.restore(script)
        restored = store.get(script.id)
        self.assertEqual(restored.before_tasks, script.before_tasks)
        self.assertEqual(restored.after_tasks, script.after_tasks)
        self.assertEqual(restored.login_delay, 120)

    def test_invalid_tasks_and_delays_never_modify_units_or_library(self):
        for candidate in (replace(self.script, login_delay=-1), replace(self.script, login_delay=True),
                          replace(self.script, login_delay=604801), replace(self.script, before_tasks=[{'kind':'command','argv':[]}]),
                          replace(self.script, after_tasks=[{'kind':'launch','app':'../bad.desktop'}])):
            with self.assertRaises(ValueError):
                self.scheduler.apply(candidate)
        self.assertFalse(self.calls)
        self.assertEqual(self.store.get(self.script.id), self.script)
        for task in ({'kind':'wait','seconds':float('nan')}, {'kind':'wait','seconds':True}, {'kind':'command','argv':['echo','\0']}, {'kind':'unknown'}):
            with self.assertRaises(ValueError):
                validate_tasks([task])

    def test_action_blocks_roundtrip_and_ids_are_validated(self):
        source = 'when manual\ndo launch {"app":"org.gnome.Calendar.desktop"}\ndo script ' + json.dumps({'id':self.script.id}) + '\ndo close {"app":"org.gnome.Calendar.desktop"}'
        restored = parse(to_source(from_source(source, 'routine'), 'routine'))
        self.assertEqual([step.action.kind for step in restored.steps], ['launch','script','close'])
        for value in ('../escape', '', 3):
            with self.assertRaises(RuleError):
                parse('when manual\ndo script ' + json.dumps({'id':value}))


class TaskExecutionTests(Fixture, unittest.TestCase):
    def test_tasks_run_in_order_with_open_and_close_around_script(self):
        script = replace(self.script, before_tasks=[self.task('setup'), {'kind':'launch','app':'org.test.App.desktop'}],
                         after_tasks=[{'kind':'close','app':'org.test.App.desktop'},self.task('cleanup')])
        self.store.update(script)
        with patch('unity_automation.scripts.runner.launch_app') as launch, patch('unity_automation.scripts.runner.close_app') as close:
            self.assertEqual(run(self.store.directory, script.id), 0)
            launch.assert_called_once_with('org.test.App.desktop')
            close.assert_called_once_with('org.test.App.desktop')
        output = Path(self.store.runs()[0]['log_path']).read_text()
        self.assertLess(output.index('setup'), output.index('script output'))
        self.assertLess(output.index('script output'), output.index('cleanup'))
        self.assertEqual(self.store.runs()[0]['status'],'success')

    def test_script_failure_keeps_exit_code_and_runs_cleanup(self):
        Path(self.script.path).write_text('raise SystemExit(7)')
        self.store.update(replace(self.script, after_tasks=[self.task('cleanup')]))
        self.assertEqual(run(self.store.directory, self.script.id), 7)
        record = self.store.runs()[0]
        self.assertEqual(record['status'], 'failed')
        self.assertIn('cleanup', Path(record['log_path']).read_text())

    def test_failed_setup_skips_script_but_runs_all_cleanup_tasks(self):
        failed = {'kind':'command','argv':[sys.executable,'-c','raise SystemExit(8)']}
        self.store.update(replace(self.script, before_tasks=[failed], after_tasks=[failed,self.task('cleanup')]))
        self.assertNotEqual(run(self.store.directory, self.script.id), 0)
        output = Path(self.store.runs()[0]['log_path']).read_text()
        self.assertNotIn('script output', output)
        self.assertIn('cleanup', output)

    def test_cleanup_failure_marks_a_successful_script_failed(self):
        self.store.update(replace(self.script, after_tasks=[{'kind':'command','argv':[sys.executable,'-c','raise SystemExit(8)']}]))
        self.assertEqual(run(self.store.directory, self.script.id), 1)
        self.assertEqual(self.store.runs()[0]['status'], 'failed')

    def test_command_arguments_are_literal_and_working_directory_is_script_folder(self):
        marker = self.root / 'must-not-exist'
        text = f'$(touch {marker}); | > " spaces'
        self.store.update(replace(self.script, before_tasks=[{'kind':'command','argv':[sys.executable,'-c','import os,sys; print(os.getcwd()); print(sys.argv[1])', text]}]))
        self.assertEqual(run(self.store.directory, self.script.id), 0)
        output = Path(self.store.runs()[0]['log_path']).read_text()
        self.assertIn(text, output)
        self.assertIn(str(Path(self.script.path).parent), output)
        self.assertFalse(marker.exists())

    def test_stop_during_before_wait_skips_script_and_after_tasks(self):
        self.store.update(replace(self.script, before_tasks=[{'kind':'wait','seconds':30}], after_tasks=[self.task('cleanup')]))
        process = subprocess.Popen(self.scheduler.command(self.script), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 5
            while not self.store.runs() and time.monotonic() < deadline:
                time.sleep(.02)
            subprocess.run([*self.scheduler.command(self.script), '--stop'], check=True, timeout=5)
            process.communicate(timeout=8)
            record = self.store.runs()[0]
            self.assertEqual(record['status'], 'cancelled')
            output = Path(record['log_path']).read_text()
            self.assertNotIn('script output', output)
            self.assertNotIn('cleanup', output)
        finally:
            if process.poll() is None:
                process.terminate()
                process.communicate(timeout=8)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='unity-import-test-')
        self.root = Path(self.temporary.name)
        self.source = Store(self.root / 'legacy')
        self.target = Store(self.root / 'unity')
        self.units = self.root / 'units'
        self.units.mkdir()
        self.calls = []
        self.script = self.source.create('Old', 'python', 'print("preserved")')
        self.script = replace(self.script, enabled=True, schedule='login')
        self.source.update(self.script)
        self.source.set_flag(self.script.id, 'favorite', True)
        self.source.set_flag(self.script.id, 'quick_access', True)
        self.source.set_setting('script_groups', {self.script.id:'user'})
        self.source.set_setting('roots', [str(self.source.scripts_dir)])
        log = self.source.logs_dir / 'run.log'
        log.write_text('old output')
        with self.source.connect() as db:
            db.execute("INSERT INTO runs VALUES ('run',?,?,1,2,'success',0,?,'manual')", (self.script.id, self.script.name, str(log)))
        self.legacy = f'simplescheduler-{self.script.id}.service'
        (self.units / self.legacy).write_text('[Service]\nExecStart=/old/runner\n')
        wants = self.units / 'graphical-session.target.wants'
        wants.mkdir()
        (wants / self.legacy).symlink_to(self.units / self.legacy)

    def tearDown(self):
        self.temporary.cleanup()

    def command(self, argv):
        self.calls.append(argv)
        return 'yes'

    def test_import_preserves_library_history_groups_and_takes_over_login_schedule(self):
        self.assertEqual(migrate_library(self.source.directory, self.target, self.units, self.command), 1)
        script = self.target.get(self.script.id)
        self.assertTrue(script.favorite and script.quick_access and script.enabled)
        self.assertEqual(Path(script.path).read_text(), 'print("preserved")')
        self.assertEqual(Path(script.path).parent, self.target.scripts_dir)
        self.assertEqual(self.target.get_setting('roots'), [str(self.target.scripts_dir)])
        self.assertEqual(self.target.get_setting('script_groups'), {script.id:'user'})
        self.assertEqual(Path(self.target.runs()[0]['log_path']).read_text(), 'old output')
        self.assertTrue(Path(self.script.path).exists())
        disable = ['systemctl','--user','disable',self.legacy]
        enable = ['systemctl','--user','enable',f'unity-automation-script-{script.id}.service']
        self.assertLess(self.calls.index(disable), self.calls.index(enable))
        self.assertFalse(any('--now' in argv for argv in self.calls))
        with self.assertRaisesRegex(ValueError,'already been imported'):
            migrate_library(self.source.directory, self.target, self.units, self.command)

    def test_calendar_timer_timestamp_is_preserved(self):
        self.source.update(replace(self.script, schedule='daily'))
        state = self.root / 'timer-state'
        state.mkdir()
        old_stamp = state / f'stamp-simplescheduler-{self.script.id}.timer'
        old_stamp.touch()
        os.utime(old_stamp, (1234567890, 1234567890))
        migrate_library(self.source.directory, self.target, self.units, self.command, timer_state_dir=state)
        stamp = state / f'stamp-unity-automation-script-{self.script.id}.timer'
        self.assertEqual(stamp.stat().st_mtime_ns, old_stamp.stat().st_mtime_ns)

    def test_import_failure_restores_source_schedule_and_target_data(self):
        self.target.set_setting('keep', 42)
        def failure(argv):
            self.calls.append(argv)
            if 'enable' in argv and any(item.startswith('unity-automation-script-') for item in argv):
                raise RuntimeError('injected systemd failure')
            return 'yes'
        with self.assertRaisesRegex(RuntimeError,'injected systemd failure'):
            migrate_library(self.source.directory, self.target, self.units, failure)
        self.assertEqual(self.target.scripts(), [])
        self.assertEqual(self.target.get_setting('keep'), 42)
        self.assertEqual(list(self.target.scripts_dir.iterdir()), [])
        self.assertEqual(list(self.target.logs_dir.iterdir()), [])
        self.assertIn(['systemctl','--user','enable',self.legacy], self.calls)
        self.assertTrue(self.source.get(self.script.id).enabled)

    def test_running_legacy_script_blocks_import_without_touching_units(self):
        with (self.source.logs_dir / f'{self.script.id}.lock').open('a+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError,'Stop Old'):
                migrate_library(self.source.directory, self.target, self.units, self.command)
        self.assertFalse(self.calls)
        self.assertFalse(self.target.scripts())

    def test_discovered_entries_do_not_block_personal_library_import(self):
        from unity_automation.scripts.core import discover
        inventory = self.root / 'inventory'
        inventory.mkdir()
        (inventory / 'found.py').write_text('pass')
        discover(self.target, [str(inventory)])
        self.assertFalse(self.target.scripts()[0].in_library)
        self.assertEqual(migrate_library(self.source.directory, self.target, self.units, self.command), 1)
        self.assertEqual(self.target.scripts()[0].id, self.script.id)

    def test_nonempty_destination_is_not_replaced(self):
        self.target.create('Existing', 'shell', 'echo hi')
        with self.assertRaisesRegex(ValueError,'empty'):
            migrate_library(self.source.directory, self.target, self.units, self.command)
        self.assertEqual(self.target.scripts()[0].name, 'Existing')


class RoutineTests(Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_routine_awaits_script_and_hooks_and_propagates_failure(self):
        self.store.update(replace(self.script, before_tasks=[self.task('before')],after_tasks=[self.task('after')]))
        await execute_library_script(self.script.id,self.store)
        self.assertEqual(self.store.runs()[0]['trigger'], 'routine')
        Path(self.script.path).write_text('raise SystemExit(6)')
        with self.assertRaisesRegex(RuleError,'status 6'):
            await execute_library_script(self.script.id,self.store)

    async def test_cancelling_routine_stops_running_script(self):
        self.store.update(replace(self.script, before_tasks=[{'kind':'wait','seconds':30}]))
        task = asyncio.create_task(execute_library_script(self.script.id,self.store))
        try:
            deadline = time.monotonic() + 5
            while not self.store.runs() and time.monotonic() < deadline:
                await asyncio.sleep(.02)
            self.assertTrue(self.store.runs())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(self.store.runs()[0]['status'], 'cancelled')
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

class EngineScriptTests(Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_service_dispatches_and_awaits_local_script_between_other_actions(self):
        from unity_automation.engine import Engine, Store as RuleStore
        from unity_automation.service import Actions
        events = []
        actions = Actions(None, None, False)
        async def execute(action):
            if action.kind == 'script':
                with patch('unity_automation.scripts.execution.Store', return_value=self.store):
                    await actions(action)
                events.append('script done')
            else:
                events.append(action.payload['title'])
        engine = Engine(RuleStore(None), execute)
        try:
            identifier = engine.save({'id':'', 'kind':'routine', 'name':'Script sequence', 'enabled':False,
                                      'script': 'when manual\ndo notify {"title":"before"}\ndo script ' + json.dumps({'id':self.script.id}) + '\ndo notify {"title":"after"}'})
            run_id = engine.run(identifier)
            await engine.runs[run_id].task
            await asyncio.sleep(0)
            self.assertEqual(events, ['before','script done','after'])
            self.assertEqual(engine.history[0]['status'], 'completed')
        finally:
            await engine.close()

class CloseApplicationTests(unittest.TestCase):
    def test_scope_matching_keeps_app_ids_distinct_and_supports_wrappers(self):
        from unity_automation.scripts.tasks import app_scope_matches
        self.assertTrue(app_scope_matches('0::/user.slice/app.slice/app-gnome-firefox-123.scope\n', 'firefox.desktop'))
        self.assertTrue(app_scope_matches(r'0::/user.slice/app-gnome-com.example.My\x2dApp-42.scope', 'com.example.My-App.desktop'))
        self.assertTrue(app_scope_matches('0::/app.slice/app-org.example.App@abc123.service', 'org.example.App.desktop'))
        self.assertFalse(app_scope_matches('0::/app.slice/app-gnome-org.example.App-Other-123.scope', 'org.example.App.desktop'))
        self.assertFalse(app_scope_matches('0::/app.slice/app-gnome-firefox-helper-123.scope', 'firefox.desktop'))

class CloseInterpreterTests(unittest.TestCase):
    def test_shared_interpreters_are_never_used_to_select_processes(self):
        from unity_automation.scripts.tasks import close_app
        for executable in ('java', 'python3.15', 'electron', 'ruby3.3'):
            with patch('unity_automation.scripts.tasks.desktop_info') as info, patch('shutil.which', return_value='/usr/bin/' + executable), patch.object(Path, 'iterdir', return_value=[]), patch('os.pidfd_open') as open_pid:
                info.return_value.get_string.return_value = None
                info.return_value.get_commandline.return_value = executable + ' app-file'
                with self.assertRaisesRegex(ValueError, 'supported close action'):
                    close_app('Test.desktop')
                open_pid.assert_not_called()
