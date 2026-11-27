"""Run explicitly on a private D-Bus with adjacent built Unity/Context checkouts."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from gi.repository import Gio, GLib

from unity_automation import ENGINE_INTERFACE, ENGINE_PATH, engine_name, token_path

root = Path(__file__).resolve().parents[1]
context_root = root.parent / 'Unity_Context_Engine'
sys.path.insert(0, str(root.parent / 'Unity/Unity_Linux/tests'))
from integration import BUS, DEVICE, Integration, Peer, wait_for

path = Path(tempfile.mkdtemp(prefix='unity-context-e2e-', dir=os.environ.get('UNITY_AUTOMATION_TEST_OUTPUT')))
for directory in ('data', 'runtime', 'config'):
    (path / directory).mkdir(mode=0o700, exist_ok=True)
os.environ.update(XDG_DATA_HOME=str(path / 'data'), XDG_CONFIG_HOME=str(path / 'config'),
                  XDG_RUNTIME_DIR=str(path / 'runtime'), DBUS_SYSTEM_BUS_ADDRESS=f'unix:path={path}/absent-system-bus',
                  DISPLAY='', WAYLAND_DISPLAY='', XDG_CURRENT_DESKTOP='test')

class Fixture(Integration):
    pass

def engine_call(member, signature='()', args=()):
    result = Fixture.bus.call_sync(engine_name(), ENGINE_PATH, ENGINE_INTERFACE, member,
        GLib.Variant(signature, args), None, Gio.DBusCallFlags.NO_AUTO_START, 4000, None).unpack()
    return result[0] if result else None

def status():
    try:
        return json.loads(engine_call('GetState', '(s)', (token_path().read_text(),)))
    except (GLib.Error, FileNotFoundError):
        return {}

def next_command(peer, mode):
    for _ in range(40):
        message = peer.read()
        if message['type'] == 'ping':
            peer.send({'type': 'pong'})
        if message.get('type') == 'command' and message.get('feature') == 'ringer':
            assert message['data'] == {'mode': mode}, message
            return message
    raise AssertionError('No ringer command received')

def stop(process, group=False):
    if process and process.poll() is None:
        if group:
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        try:
            process.wait(timeout=6)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

context = daemon = peer = None
controls = []
Fixture.setUpClass()
try:
    with (path/'automation.log').open('w') as log:
        daemon = subprocess.Popen([sys.executable, '-B', '-m', 'unity_automation', 'daemon'], stdout=log, stderr=log)
    wait_for(lambda: status().get('unity', {}).get('status') == 'available')
    with (path/'context.log').open('w') as log:
        environment = dict(os.environ, PYTHONPATH=str(context_root))
        context = subprocess.Popen([sys.executable, '-B', '-m', 'unity_context', '--serve', '--focus', 'none', '--no-media', '--no-processes'],
            env=environment, cwd=context_root, stdout=log, stderr=log, start_new_session=True)
    wait_for(lambda: status().get('observer', {}).get('status') == 'pending')
    reader = status()['observer']['client']
    Fixture.cli('authorize', reader)
    wait_for(lambda: status().get('observer', {}).get('status') == 'approved')
    assert status()['context']['available']
    wait_for(lambda: status().get('applications'))
    print('Verified sandboxed Context Engine automatically pushes readings and application metadata', flush=True)

    info = json.loads(Fixture.cli('discover').stdout)
    peer = Peer(Fixture.port, info['fingerprint'])
    wait_for(lambda: json.loads(Fixture.cli('pairing').stdout)['pending'])
    Fixture.cli('pair', DEVICE)
    secret = peer.read()['secret']
    peer.close()
    peer = Peer(Fixture.port, info['fingerprint'], secret)
    peer.event('battery', {'level': 22, 'charging': False})
    wait_for(lambda: status().get('devices') and status()['devices'][0]['battery'].get('level') == 22)

    token = token_path().read_text()
    controller = engine_call('RequestUnityAccess', '(sb)', (token, True))
    assert reader != controller
    Fixture.cli('authorize', controller)
    wait_for(lambda: status()['unity'].get('scopes') == ['control'])
    print('Verified separate Context Engine read grant and Automation control-only grant', flush=True)
    script = f'''when devices["{DEVICE}"].state.battery.level <= 25
if devices["{DEVICE}"].connected == true then
  do unity "{DEVICE}" ringer set {{"mode":"dnd"}}
  wait 0.15s
  do unity "{DEVICE}" ringer set {{"mode":"normal"}}
end
'''
    routine = engine_call('SaveRule', '(ss)', (token, json.dumps({'id': '', 'name': 'Context battery routine',
        'kind': 'routine', 'enabled': True, 'script': script})))
    for mode in ('dnd', 'normal'):
        request = next_command(peer, mode)
        peer.send({'type': 'result', 'id': request['id'], 'ok': True,
                   'data': {'state': 'applied', 'confirmed': True}, 'error': ''})
    completed = wait_for(lambda: next((entry for entry in status().get('history', []) if entry['rule'] == routine), None))
    assert completed['status'] == 'completed', completed
    print('Verified phone battery context → branch → ringer → wait → ringer through real Unity TLS', flush=True)

    for name in ('Receipt owner', 'Other controller'):
        connection = Gio.DBusConnection.new_for_address_sync(os.environ['DBUS_SESSION_BUS_ADDRESS'],
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        controls.append(connection)
        client = Fixture.call(connection, '/org/unityconnect/Manager', BUS+'.Manager1', 'RequestAccess', '(sas)', (name, ['control']))
        Fixture.cli('authorize', client)
        try:
            Fixture.call(connection, '/org/unityconnect/devices/d_'+DEVICE, BUS+'.Device1', 'GetState')
            raise AssertionError('Control connection read private device state')
        except GLib.Error as error:
            assert 'NotAuthorized' in str(error), error
    operation = Fixture.call(controls[0], '/org/unityconnect/devices/d_'+DEVICE, BUS+'.Device1', 'Execute',
                             '(sss)', ('ringer', 'set', '{"mode":"silent"}'))
    request = next_command(peer, 'silent')
    peer.send({'type': 'result', 'id': request['id'], 'ok': True,
               'data': {'state': 'applied', 'confirmed': True, 'clipboard': 'private-result-payload'}, 'error': ''})
    def receipt():
        value = json.loads(Fixture.call(controls[0], operation, BUS+'.Operation1', 'GetStatus'))
        return value if value['status'] == 'completed' else None
    value = wait_for(receipt)
    assert value['result'] == {'state': 'applied', 'confirmed': True}, value
    assert set(value) == {'status', 'progress', 'result', 'error'}
    for connection, member in ((controls[0], 'GetState'), (controls[1], 'GetStatus')):
        try:
            Fixture.call(connection, operation, BUS+'.Operation1', member)
            raise AssertionError(f'{member} leaked private operation state')
        except GLib.Error:
            pass
    print('Verified control-only receipt, result sanitization, private read denial, and operation ownership', flush=True)

    engine_call('SetEnabled', '(ssb)', (token, routine, False))
    stop(daemon)
    with (path/'automation.log').open('a') as log:
        daemon = subprocess.Popen([sys.executable, '-B', '-m', 'unity_automation', 'daemon'], stdout=log, stderr=log)
    wait_for(lambda: status().get('devices') and status()['devices'][0]['battery'].get('level') == 22)
    assert status()['observer']['client'] == reader
    assert status()['observer']['status'] == 'approved'
    assert not status()['unity'].get('scopes')
    print('Verified Context Engine reconnects automatically after Automation Engine restarts', flush=True)

    stop(context, True)
    wait_for(lambda: not status().get('context', {}).get('available'))
    assert not status()['devices'] and not status()['applications']
    print('Verified provider exit immediately clears context, devices, and app inventory', flush=True)
except Exception:
    print('Engine state', status(), flush=True)
    try:
        result = Fixture.bus.call_sync('io.github.MukhilDharan5.UnityContextEngine.Context1',
            '/io/github/MukhilDharan5/UnityContextEngine/Context1', 'io.github.MukhilDharan5.UnityContextEngine.Context1',
            'GetFields', GLib.Variant('(as)', (['sources', 'applications'],)), None, Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
        print('Provider fields', result.unpack(), flush=True)
    except GLib.Error as error:
        print('Provider query', error, flush=True)
    for name in ('automation', 'context'):
        log = path/(name+'.log')
        if log.exists():
            print(name+' log:', log.read_text(), flush=True)
    raise
finally:
    if peer:
        peer.close()
    stop(context, True)
    stop(daemon)
    for connection in controls:
        if not connection.is_closed():
            connection.close_sync(None)
    Fixture.tearDownClass()
