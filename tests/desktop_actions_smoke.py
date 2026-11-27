"""Exercise actual app launch/quit against our own temporary Gio application."""

import os
from pathlib import Path
import signal
import sys
import tempfile
import time


def wait_for(path):
    until = time.monotonic() + 8
    while not path.exists() and time.monotonic() < until:
        time.sleep(.03)
    assert path.exists(), f'Test app did not create {path.name}'


with tempfile.TemporaryDirectory(prefix='unity-desktop-actions-') as temporary:
    root = Path(temporary)
    os.environ['XDG_DATA_HOME'] = str(root)
    apps = root / 'applications'
    apps.mkdir()
    ready, stopped = root / 'ready', root / 'stopped'
    helper = root / 'app.py'
    helper.write_text('''import gi, os
from pathlib import Path
gi.require_version('Gio','2.0')
from gi.repository import Gio
app = Gio.Application(application_id='io.github.UnityAutomation.DesktopTest')
def startup(app):
    action=Gio.SimpleAction.new('quit',None)
    def quit(*_):
        Path(%r).write_text('closed')
        app.quit()
    action.connect('activate',quit)
    app.add_action(action)
def activate(app):
    app.hold()
    Path(%r).write_text(str(os.getpid()))
app.connect('startup',startup)
app.connect('activate',activate)
app.run([])
''' % (str(stopped),str(ready)))
    identifier = 'io.github.UnityAutomation.DesktopTest.desktop'
    (apps / identifier).write_text(f'[Desktop Entry]\nType=Application\nName=Unity temporary desktop test\nExec={sys.executable} {helper}\n')
    from unity_automation.scripts.tasks import launch_app, close_app
    try:
        launch_app(identifier)
        wait_for(ready)
        close_app(identifier)
        wait_for(stopped)
        print('Verified app launch and GTK quit against a temporary application on the private bus.',flush=True)
    finally:
        if ready.exists() and not stopped.exists():
            try:
                os.kill(int(ready.read_text()), signal.SIGTERM)
            except ProcessLookupError:
                pass
