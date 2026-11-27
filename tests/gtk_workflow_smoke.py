"""Run on a private D-Bus and virtual GTK display to exercise visual authoring."""

import os
from pathlib import Path
import traceback
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk, Gdk, GLib, Graphene
from unity_automation.app import Application
from unity_automation.editor import Editor
from unity_automation.forms import ActionDialog, PredicateDialog
from unity_automation.catalog import ACTIONS, TRIGGERS
from unity_automation.workflow import new_step, new_trigger, to_source

assert Gtk.init_check()
class TestApp(Application):
    def do_activate(self):
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        Gtk.Settings.get_default().set_property('gtk-enable-animations', False)
        super().do_activate()

app=TestApp(True)
failures=[]
stage=0
waits=0
editor=None


def capture(widget, name):
    native=widget.get_native()
    width,height=widget.get_width(),widget.get_height()
    if width<=0 or height<=0:
        return False
    snapshot=Gtk.Snapshot()
    color=Gdk.RGBA()
    color.parse('#fafafa')
    snapshot.append_color(color,Graphene.Rect().init(0,0,width,height))
    widget.get_parent().snapshot_child(widget,snapshot)
    node=snapshot.to_node()
    if node is None:
        return False
    texture=native.get_renderer().render_texture(node,Graphene.Rect().init(0,0,width,height))
    directory=os.environ.get('UNITY_AUTOMATION_CAPTURE_DIR')
    if directory:
        texture.save_to_png(str(Path(directory)/(name+'.png')))
        print('Captured',name,width,height,flush=True)
    return True


def payload_drop(keys, trigger, destination):
    editor.tabs.set_visible_child_name('Triggers' if trigger else 'Actions')
    rows=[]
    row=editor.palette.get_first_child()
    while row:
        if row.catalog_key in keys:
            rows.append(row)
            row.get_child().get_first_child().set_active(True)
        row=row.get_next_sibling()
    assert len(rows)==len(keys)
    controllers=rows[0].observe_controllers()
    drag=next(controllers.get_item(i) for i in range(controllers.get_n_items())
              if isinstance(controllers.get_item(i),Gtk.DragSource))
    provider=drag.emit('prepare',0.0,0.0)
    assert provider is not None
    payload=list(editor.drag_payloads.values())[-1]
    assert payload['keys']==[row.catalog_key for row in rows]
    token=list(editor.drag_payloads)[-1]
    zone=editor.drop_zone(destination,trigger)
    targets=zone.observe_controllers()
    target=next(targets.get_item(i) for i in range(targets.get_n_items())
                if isinstance(targets.get_item(i),Gtk.DropTarget))
    assert target.emit('drop',editor.session+':'+token,0.0,0.0), keys


def tick():
    global stage, waits, editor
    waits+=1
    try:
        window=app.get_active_window()
        if not window or not window.available:
            assert waits<120, getattr(window,'problem','no window')
            return True
        if stage==0:
            window.new_button.get_popover().get_child().get_first_child().emit('clicked')
            editor=window.get_visible_dialog()
            assert isinstance(editor,Editor)
            editor.name.set_text('Visual smoke routine')
            assert not hasattr(editor,'buffer')
            for spec in ACTIONS:
                dialog=ActionDialog(editor,new_step(spec.key,editor.default_device())['action'],lambda value:None)
            for spec in TRIGGERS:
                dialog=PredicateDialog(editor,new_trigger(spec.key,editor.default_device(),editor.default_mode()),lambda value:None)
            print('Built all action and trigger forms',len(ACTIONS),len(TRIGGERS),flush=True)
            payload_drop(['compiling','battery'],True,editor.workflow['triggers']['items'])
            payload_drop(['notify','launch'],False,editor.workflow['steps'])
            branch=new_step('if',editor.default_device())
            branch['otherwise']=[new_step('notify',editor.default_device())]
            editor.workflow['steps'].append(branch)
            selected={block['id'] for block in editor.workflow['steps'][1:3]}
            editor.drag_content({'source':'workflow','type':'Steps','ids':selected})
            token=list(editor.drag_payloads)[-1]
            assert editor.drop(editor.session+':'+token,branch['then'])
            assert len(branch['then'])==2
            # Choose an installed application using the application picker.
            action=branch['then'][1]['action']
            dialog=ActionDialog(editor,action,lambda value:branch['then'][1].update(action=value))
            app_field=next(control for key,control in dialog.parameters if key=='app')
            assert app_field.widget.get_model().get_n_items()>1
            app_field.widget.set_selected(1)
            dialog.present(editor)
            dialog.submit()
            editor.render()
            assert editor.save_button.get_sensitive(),editor.feedback.get_text()
            stage=1
            waits=0
        elif stage==1:
            if waits<8:
                return True
            capture(editor.get_child(),'builder-wide')
            editor.save_button.emit('clicked')
            stage=2
        elif stage==2:
            found=next((r for r in window.state['rules'] if r['id']=='visual-smoke-routine'),None)
            if not found:
                assert waits<80
                return True
            window.run_routine(found['id'])
            stage=3
        elif stage==3:
            run=next((r for r in window.state['history'] if r['rule']=='visual-smoke-routine'),None)
            if not run:
                assert waits<100
                return True
            assert run['status']=='completed',run
            record=next(r for r in window.state['rules'] if r['id']=='visual-smoke-routine')
            window.edit_rule(None,record)
            editor=window.get_visible_dialog()
            assert len(editor.workflow['triggers']['items'])==2
            assert len(editor.workflow['steps'][1]['then'])==2
            window.set_default_size(430,740)
            stage=4
            waits=0
        elif stage==4:
            if waits<10:
                return True
            assert editor.split.get_collapsed()
            assert not editor.split.get_show_sidebar()
            editor=window.get_visible_dialog()
            assert isinstance(editor,Editor)
            if not capture(editor.get_child(),'builder-compact'):
                assert waits<60, 'Compact editor has no allocation'
                return True
            editor.close()
            print('Verified multi-block copy/move, nested branches, form configuration, save/run/reopen and compact layout',flush=True)
            stage=5
            app.quit()
            return False
        return True
    except Exception as error:
        failures.append(error)
        traceback.print_exc()
        app.quit()
        return False

GLib.timeout_add(150,tick)
app.run([])
raise SystemExit(1 if failures or stage!=5 else 0)
