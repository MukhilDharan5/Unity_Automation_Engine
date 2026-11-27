# Unity Automation Engine

Unity Automation Engine is a visual Libadwaita builder and a per-user Linux background engine for the Unity device-connectivity platform. Unity Context Engine automatically supplies its readings through the [Context Sink API](docs/context-api.md). Automation Engine runs the chosen steps in order and uses Unity's authenticated transport and device permissions to perform actions.

- **Routines** run on demand, at a local time on selected days, or when a condition becomes true. A searchable block palette includes starter templates and forms for every supported Unity device command.
- **Scripts** brings the full SimpleScheduler library into Unity: discovery, syntax-highlighted editing, favorites, quick runs, app groups, systemd schedules, cancellation, and live output. Add a login delay in seconds or minutes and ordered tasks before/after each script. See the [script workspace guide](docs/scripts.md).
- **Modes** can be switched on and off or follow a condition. Put setup steps under `enter` and cleanup steps under `leave`.
- **Devices** shows Unity access, paired device IDs, connection state, capability reasons, and Context Engine status.
- **Activity** shows running steps and recent results. A submitted request can appear as **Unconfirmed** when the target OS or a Samsung routine owns the outcome.

## Run

Use Python 3.11+, `dbus-next` 0.2.x, and a Linux desktop session. The editor uses system PyGObject bindings for GTK 4 and Libadwaita 1.5 or newer. The `launch` and `close` actions also use PyGObject. Script editing requires GtkSourceView 5 (`gtksourceview5` on Fedora, `gir1.2-gtksource-5` on Ubuntu). On Fedora the GUI packages are `python3-gobject`, `gtk4`, and `libadwaita`.

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/pip install .
.venv/bin/unity-automation --demo
.venv/bin/unity-automation
```

The demo uses simulated peers and actions. Routine edits stay in memory; its script library uses a temporary directory and simulated runs and schedules. The normal editor starts its own background service on demand. The service keeps running when the window closes. For a foreground service with logs, run `.venv/bin/unity-automation daemon` in the desktop session before opening the editor.

### Connect the context and devices

1. Open **Unity Context Engine** with API sharing enabled, or run `unity-context --serve` in the same desktop session. Its automatic publisher sends only fields requested by Automation Engine and reconnects when either app restarts. Use the updated Context Engine build with the ContextSink1 publisher. GNOME window data uses Context Engine's optional Shell extension.
2. Start Unity Linux and pair your devices there. Context Engine requests Unity's **read** scope for device observations. The **Context Engine Readings** row in Automation Engine shows its approval command. In **Unity Action Access**, choose **Request control** for actions. Each connection has its own `unityctl authorize :1.N` command. Grants last for that connection and Unity daemon session.
3. Choose the target device in an action or condition form. Application lists, device conditions, capability information, and action choices all arrive from Context Engine. Automation Engine requests **control** only. Unity's `Operation1.GetStatus` endpoint provides a small receipt for each of its own commands. Enable the relevant features and OS permissions in Unity on both sides.

Manual desktop actions can run while Context Engine is offline. Device actions need fresh target information from Context Engine, and schedules use its clock. Conditions that depend on an unavailable source receive `unknown`. Provider loss immediately clears readings; missed heartbeats expire after 45 seconds.

### Desktop entry and login service

These commands assume the virtual environment above and a desktop that includes `$HOME/.local/bin` in its application search path. Use an absolute `Exec` path in the desktop entry if needed.

```sh
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" \
  "$HOME/.local/share/icons/hicolor/scalable/apps" \
  "$HOME/.local/share/icons/hicolor/symbolic/apps" "$HOME/.config/systemd/user"
ln -s "$PWD/.venv/bin/unity-automation" "$HOME/.local/bin/unity-automation"
install -m 644 data/io.github.MukhilDharan5.UnityAutomationEngine.desktop "$HOME/.local/share/applications/"
install -m 644 unity_automation/icons/hicolor/scalable/apps/*.svg \
  "$HOME/.local/share/icons/hicolor/scalable/apps/"
install -m 644 unity_automation/icons/hicolor/symbolic/apps/*.svg \
  "$HOME/.local/share/icons/hicolor/symbolic/apps/"
install -m 644 data/unity-automation.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable unity-automation.service
```

The optional user unit starts at the next graphical login on desktops that activate `graphical-session.target`. The Unity Linux and Context Engine providers have their own lifecycles.

## Build a routine

Open **New Routine** and choose a template. The builder has a Blocks panel with **Triggers**, **Actions**, and **Logic** tabs. Search by name or filter by category.

1. Drag triggers into **When**, then choose whether **all** or **any** conditions should match. Click each block to choose its device, comparison, and value. A single **Time and Days** block uses the once-per-date scheduler. Combined time and device conditions follow the normal condition-transition behavior.
2. Drag actions into **Then** in the order you want them to run. Click an action to set its options through device selectors, switches, application pickers, file choosers, and value fields.
3. Add **If / Else** to create separate sequences, **Wait** to pause for a duration, or **Wait Until** to follow one or more conditions with a timeout. Branches can contain additional branches.
4. Select several palette items using their checkboxes or Ctrl/Shift, then drag them together. Select existing blocks with their checkboxes and drag a handle to move the group. **Add Selected** and the block menu's **Move Up**, **Move Down**, **Duplicate**, and **Remove** controls also work with a keyboard or touch.
5. Save the routine and use its play button. Turn on **Run Automatically** to follow the trigger conditions.

Modes use the same builder, with **When Activated** and **When Ended** sequences. A mode can be switched manually or follow its configured conditions. **Builder Guide** inside the app explains these controls.

The palette covers desktop activity, focus, fullscreen, compilation, gaming, idle state, media, CPU and memory measurements, phone battery and charging, connectivity, sound, calls, time, and modes. Device actions cover the current Unity public feature commands, including the Phone and Messages bridges. Permission availability is shown when selecting a device.

Existing routines open as editable blocks. The builder compiles through the existing validated execution language, so saved definitions continue to work with the background engine.

### Offer headphones from your phone

Add **Desktop idle** (Off), **Any phone media playing** (Off), and **Phone headphones connected** to the triggers. Add **Offer headphone handoff** to the steps and select the phone and its headset. Enter the paired headset's laptop ID from Unity's `Manager1.GetPeripherals` inventory. The phone's ID for the accessory and the laptop's ID may differ.

**Grab** disconnects the selected headset on the phone, waits for the reported disconnect, then connects the paired headset on the laptop. **Route** keeps it on the phone and starts Unity's desktop audio stream over LAN. **Ignore** dismisses the prompt. The prompt also closes if the trigger readings become stale or the phone starts playing media. Grab requires phone Bluetooth control in Unity. Route requires a Unity LAN link and audio streaming permission on the phone.

### Custom shell scripts

Drag **Run Linux shell script** or **Run Android shell script** from **Scripts** into a routine, mode, or If / Else branch. Write multiple lines in the Script editor and set a timeout. Linux supports `sh` and `bash`, with an optional working directory, and runs as your desktop user. Android runs `sh` through Unity, with **App** or **Shizuku** permissions selected in the action. Enable **Custom shell scripts** in the updated Unity phone app. Shizuku mode also needs Unity approved in Shizuku.

Activity's **View Script Output** shows standard output, standard error, exit codes, and timeouts. A nonzero exit or timeout stops the remaining sequence. Capture is bounded to 8192 bytes per stream, and saved runs keep up to 64 KiB from the most recent four script steps. **Stop run** terminates a Linux script's process group or sends cancellation for the Android script. Android timeout is 1–120 seconds. Linux timeout is 1–86000 seconds. Script output is an owned command result, and Automation's Unity connection continues to request only `control`.

## Advanced language compatibility

The following reference describes the stored execution format. The visual builder handles it when creating and editing routines.

### Triggers and conditions

| Syntax | Behavior |
| --- | --- |
| `when manual` | Run using the play button or the mode switch. |
| `when at 09:00 on mon,tue,wed,thu,fri` | Run during the matching local minute at most once per local date. Omit `on` to run every day. The service needs to be running during the scheduled minute. |
| `when CONDITION` | A routine runs on the first true reading and when the condition returns from false to true. A mode enters on true and leaves on false. A manual mode switch lasts until the next known condition change. |
| `if CONDITION then` … `else` … `end` | Branch on current values. `then` and `else` are optional. If the result is unknown, the run ends with **Needs attention**. |
| `wait 10s` | Wait before the next step. Units are `s`, `m`, and `h`. |
| `wait until CONDITION within 30s` | Wait for a true reading or end the run with **Needs attention** after the timeout. |

Whole-line comments start with `#`. Conditions support nested parentheses, `and`, `or`, `not`, `==`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not in`, `is unknown`, and `is not unknown`. Use `true` and `false` for booleans and quotes for strings. A disconnected or permission-blocked source can leave fields unknown. Unknown readings preserve the last known condition for automatic triggers. Use `is unknown` to deliberately handle missing data.

| Source | Examples |
| --- | --- |
| Context Engine | `context.focus.app`, `context.workload`, `"Meetings" in context.workload_names`, `context.compiling`, `context.game.detected`, `context.media_playing`, `context.idle`, `context.system_load.cpu_percent` |
| Paired device | `devices["DEVICE_ID"].connected`, `.state.battery.level`, `.state.battery.charging`, `.state.transport.kind`, `.state.phone_connectivity.hotspot_enabled` |
| Context Engine clock | `clock.time >= "22:30" or clock.time < "06:00"`, `clock.day in ["mon", "fri"]`, `clock.date` |
| Mode state | `modes["focus"] == true`. Choose the mode by name in the condition form. |

### Actions and privileges

`do unity "DEVICE_ID" FEATURE ACTION {…}` uses Unity Linux's `Device1.Execute` API. Arguments are JSON objects. The engine checks the negotiated capability, submits through the approved connection, and waits for Unity's owned operation before proceeding. Unity applies its own feature policy and device authorization again when it receives the action.

| Action | Example after the device ID |
| --- | --- |
| Ringer and do not disturb | `ringer set {"mode":"dnd"}` |
| Device volume | `sound volume {"source":"phone","volume":25}` |
| Media | `media pause {}` |
| Lock or ring phone | `lock lock {}` or `find ring {}` |
| Screen share and control | `screen start {"source":"phone"}` or `scrcpy start {"control":true}` |
| Audio routing | `audio start {"source":"desktop","transport":"auto"}` |
| Samsung hotspot | `samsung_routines hotspot_on {}` with the matching phone routine configured |
| Samsung Bluetooth disconnect | `samsung_routines disconnect_bluetooth_device {"address":"11:22:33:44:55:66"}` |
| Send file | `files send {"path":"/absolute/path/to/report.pdf"}` |

The generic action accepts the other feature commands supported by the installed Unity daemon. On supported Unity builds, `do peripherals bluetooth_disconnect {"id":"…"}` targets the laptop's Unity-managed peripherals. `do notify {"title":"Reminder","body":"Optional text"}` sends a desktop notification and `do launch {"app":"org.gnome.Calendar.desktop"}` launches an installed application. `do close {"app":"org.gnome.Calendar.desktop"}` requests that it close. `do script {"id":"SCRIPT_LIBRARY_ID"}` runs a saved, enabled script, including its before/after tasks, and waits for it to finish. Local app pickers work without Context Engine. The script language exposes these actions and comparisons. Unity keeps ownership of device permissions, authentication, screen prompts, and credentials. A routine's unlock command accepts an empty payload only.

Definitions, mode selections, schedule dates, and the latest 100 outcomes are saved in `$XDG_DATA_HOME/unity-automation/automations.json` with owner-only permissions. Context and raw device snapshots stay in memory. The builder's D-Bus calls require an owner-only credential in the local runtime directory. Running sequences end when the service stops. Mode selections persist so you can run their `leave` steps after a restart.

## Development

```sh
python3 -m unittest discover -s tests -v
UNITY_AUTOMATION_TEST_BUS=1 dbus-run-session -- python3 -m unittest discover -s tests -v
# Inside a private D-Bus and virtual GTK display
PYTHONPATH="$PWD" python3 tests/gtk_workflow_smoke.py
PYTHONPATH="$PWD" python3 tests/gtk_scripts_smoke.py
PYTHONPATH="$PWD" python3 tests/gtk_scripts_library_smoke.py
# With adjacent Context Engine and built Unity Linux checkouts, on a private bus
PYTHONPATH="$PWD" dbus-run-session -- python3 -B tests/integration_context_unity.py
```

## Relationship to other Unity projects

[Unity Context Engine](https://github.com/MukhilDharan5/Unity_Context_Engine) supplies requested observations and clock data. [Unity Linux](https://github.com/MukhilDharan5/Unity_Linux) owns pairing and executes separately authorized device actions; [Unity Android](https://github.com/MukhilDharan5/Unity_Android) provides phone-side features. The Scripts workspace incorporates functionality from [SimpleScheduler](https://github.com/MukhilDharan5/Unity_Scheduler). Manual desktop actions and the demo can be used without the device providers. See the [Unity hub](https://github.com/MukhilDharan5/Unity).
