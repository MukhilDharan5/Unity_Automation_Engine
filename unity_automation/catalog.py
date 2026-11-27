"""Named triggers and typed Unity action parameters for the visual builder."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "text"
    default: object = ""
    choices: tuple = ()
    minimum: float = 0
    maximum: float = 100_000
    optional: bool = False


@dataclass(frozen=True)
class TriggerSpec:
    key: str
    title: str
    category: str
    path: str
    value: Field
    operator: str = "=="

    @property
    def targeted(self):
        return self.path.startswith("devices.")


@dataclass(frozen=True)
class ActionSpec:
    key: str
    title: str
    category: str
    kind: str = "unity"
    feature: str = ""
    command: str = ""
    fields: tuple[Field, ...] = ()
    fixed: dict = field(default_factory=dict)


def text(key, title, default="", *, kind="text", optional=False):
    return Field(key, title, kind, default, optional=optional)


def number(key, title, default=0, minimum=0, maximum=100_000, *, optional=False, decimal=False):
    return Field(key, title, "decimal" if decimal else "number", default,
                 minimum=minimum, maximum=maximum, optional=optional)


def choice(key, title, values, default=None, *, optional=False):
    return Field(key, title, "choice", default if default is not None else values[0], tuple(values), optional=optional)


def toggle(key, title, default=True, *, optional=False):
    return Field(key, title, "bool", default, optional=optional)


WORKLOADS = tuple(sorted({
    "Coding", "Terminal work", "Browsing", "Writing", "Notes and planning", "Spreadsheets",
    "Presentations", "Reading", "Messaging", "Email", "Meetings", "Scheduling", "Music",
    "Watching video", "Video editing", "Audio production", "Streaming and recording", "Graphic design",
    "Photo editing", "3D modeling", "CAD and engineering", "Data analysis", "Research and references",
    "Technical documentation", "AI assistance", "GIS and mapping", "Finance and bookkeeping",
    "Mind mapping", "Version control", "Container operations", "Profiling", "Font design", "Publishing",
    "Password management", "File transfers and sync", "Backups", "Simulation", "Database work",
    "Testing APIs", "Debugging", "File management", "System maintenance", "Networking", "Remote desktop",
    "Virtualization", "Game library", "Gaming", "Compiling", "Running tests", "Rendering",
    "Media processing", "Database activity", "Local AI processing", "Remote shell", "CI and releases",
    "Whiteboarding", "Project management", "Online learning", "Monitoring dashboards", "Customer support",
    "Network diagnostics", "Indexing", "Compression and archives", "Build tooling", "Virtual machines",
    "Image processing", "Software packages",
    "Fullscreen media", "Media playing", "Observing", "Unclassified",
    "Desktop idle", "Media playback", "No clear workload",
}))


TRIGGERS = [
    TriggerSpec("workload", "Desktop activity", "Desktop", "context.workload", choice("value", "Activity", WORKLOADS, "Coding")),
    TriggerSpec("concurrent", "Concurrent desktop activity", "Desktop", "context.workload_names", choice("value", "Activity", WORKLOADS, "Compiling"), "contains"),
    TriggerSpec("focused-app", "Focused application", "Desktop", "context.focus.app", text("value", "Application", kind="focused-app")),
    TriggerSpec("window-title", "Focused window title", "Desktop", "context.focus.title", text("value", "Title contains"), "contains"),
    TriggerSpec("fullscreen", "Focused window fullscreen", "Desktop", "context.focus.fullscreen", toggle("value", "Fullscreen")),
    TriggerSpec("compiling", "Compilation running", "Desktop", "context.compiling", toggle("value", "Compiling")),
    TriggerSpec("gaming", "Game focused", "Desktop", "context.game.detected", toggle("value", "Game focused")),
    TriggerSpec("idle", "Desktop idle", "Desktop", "context.idle", toggle("value", "Idle")),
    TriggerSpec("media", "Desktop media playing", "Desktop", "context.media_playing", toggle("value", "Playing")),
    TriggerSpec("fullscreen-media", "Fullscreen desktop media", "Desktop", "context.fullscreen_media", toggle("value", "Fullscreen media")),
    TriggerSpec("session", "Desktop session", "Desktop", "context.session", text("value", "Session contains"), "contains"),
    TriggerSpec("cpu", "CPU usage", "System resources", "context.system_load.cpu_percent", number("value", "Usage (%)", 80, maximum=100), ">="),
    TriggerSpec("memory", "Available memory", "System resources", "context.system_load.memory_available", number("value", "Available bytes", 1073741824, maximum=2**53), "<="),
    TriggerSpec("total-memory", "Total memory", "System resources", "context.system_load.memory_total", number("value", "Total bytes", 8589934592, maximum=2**53), ">="),
    TriggerSpec("cpu-pressure", "CPU pressure", "System resources", "context.system_load.cpu_pressure", number("value", "Pressure (%)", 20, maximum=100, decimal=True), ">="),
    TriggerSpec("memory-pressure", "Memory pressure", "System resources", "context.system_load.memory_pressure", number("value", "Pressure (%)", 20, maximum=100, decimal=True), ">="),
    TriggerSpec("io-pressure", "Disk pressure", "System resources", "context.system_load.io_pressure", number("value", "Pressure (%)", 20, maximum=100, decimal=True), ">="),
    TriggerSpec("device-connected", "Device connection", "Device", "devices.connected", toggle("value", "Connected")),
    TriggerSpec("battery", "Phone battery level", "Device", "devices.state.battery.level", number("value", "Battery (%)", 20, maximum=100), "<="),
    TriggerSpec("charging", "Phone charging", "Device", "devices.state.battery.charging", toggle("value", "Charging")),
    TriggerSpec("plugged", "Phone power connected", "Device", "devices.state.battery.plugged", toggle("value", "Plugged in")),
    TriggerSpec("battery-status", "Phone battery status", "Device", "devices.state.battery.status", choice("value", "Status", ("charging", "discharging", "full", "not_charging", "unknown"))),
    TriggerSpec("battery-power", "Phone battery power", "Device", "devices.state.battery.power_w", number("value", "Power (W)", 5, -200, 200, decimal=True), ">="),
    TriggerSpec("battery-remaining", "Phone battery time remaining", "Device", "devices.state.battery.remaining_seconds", number("value", "Seconds", 1800, maximum=2592000), "<="),
    TriggerSpec("transport", "Unity connection type", "Connectivity", "devices.state.transport.kind", choice("value", "Connection", ("lan", "bluetooth", "both"))),
    TriggerSpec("network", "Phone network type", "Connectivity", "devices.state.network.kind", text("value", "Network type", "wifi")),
    TriggerSpec("internet", "Phone internet available", "Connectivity", "devices.state.network.internet", toggle("value", "Internet available")),
    TriggerSpec("signal", "Phone signal strength", "Connectivity", "devices.state.network.signal", number("value", "Signal level", 2, maximum=4), "<="),
    TriggerSpec("operator", "Phone network operator", "Connectivity", "devices.state.network.operator", text("value", "Operator")),
    TriggerSpec("hotspot", "Phone hotspot state", "Connectivity", "devices.state.phone_connectivity.hotspot_enabled", toggle("value", "Hotspot enabled")),
    TriggerSpec("bluetooth", "Phone Bluetooth state", "Connectivity", "devices.state.phone_connectivity.bluetooth_enabled", toggle("value", "Bluetooth enabled")),
    TriggerSpec("bluetooth-status", "Phone Bluetooth access", "Connectivity", "devices.state.phone_connectivity.bluetooth_status", text("value", "Status", "available")),
    TriggerSpec("ringer", "Phone ringer mode", "Sound and media", "devices.state.ringer.mode", choice("value", "Mode", ("normal", "vibrate", "silent", "dnd", "off"))),
    TriggerSpec("phone-volume", "Phone media volume", "Sound and media", "devices.state.sound.volume", number("value", "Volume (%)", 50, maximum=100), ">="),
    TriggerSpec("phone-muted", "Phone media muted", "Sound and media", "devices.state.sound.muted", toggle("value", "Muted")),
    TriggerSpec("desktop-volume", "Laptop output volume", "Sound and media", "devices.state.desktop_sound.volume", number("value", "Volume (%)", 50, maximum=100), ">="),
    TriggerSpec("desktop-muted", "Laptop output muted", "Sound and media", "devices.state.desktop_sound.muted", toggle("value", "Muted")),
    TriggerSpec("phone-playing", "Phone media playing", "Sound and media", "devices.state.media.playing", toggle("value", "Playing")),
    TriggerSpec("phone-any-playing", "Any phone media playing", "Sound and media", "devices.state.media.any_playing", toggle("value", "Playing")),
    TriggerSpec("phone-headset", "Phone headphones connected", "Sound and media", "devices.state.peripherals.connected_headsets",
                text("value", "Headphones", kind="headset"), "contains"),
    TriggerSpec("phone-track", "Phone media title", "Sound and media", "devices.state.media.title", text("value", "Title contains"), "contains"),
    TriggerSpec("audio-state", "Audio streaming state", "Sound and media", "devices.state.audio.state", choice("value", "State", ("starting", "streaming", "stopped", "failed"))),
    TriggerSpec("screen-state", "Screen sharing state", "Device", "devices.state.screen.state", choice("value", "State", ("starting", "streaming", "stopped", "failed"))),
    TriggerSpec("call-state", "Phone call notification state", "Calls and messages", "devices.state.call_notifications.state", text("value", "State", "ringing")),
    TriggerSpec("call-muted", "Phone call muted", "Calls and messages", "devices.state.call_control.muted", toggle("value", "Muted")),
    TriggerSpec("call-route", "Phone call audio route", "Calls and messages", "devices.state.call_control.route", choice("value", "Route", ("phone", "speaker", "wired", "bluetooth", "desktop"))),
    TriggerSpec("clock-time", "Time of day", "Time", "clock.time", text("value", "Time", "09:00", kind="time")),
    TriggerSpec("clock-day", "Day of week", "Time", "clock.day", choice("value", "Day", ("mon", "tue", "wed", "thu", "fri", "sat", "sun"))),
    TriggerSpec("clock-date", "Calendar date", "Time", "clock.date", text("value", "Date (YYYY-MM-DD)")),
    TriggerSpec("mode", "Mode is active", "Modes", "modes", toggle("value", "Active")),
]
for source in ("focus", "media", "processes", "presence", "api"):
    TRIGGERS.append(TriggerSpec("source-" + source, f"{source.capitalize()} source status", "Desktop",
                               f"context.sources.{source}.status", choice("value", "Status", ("live", "unavailable", "disabled", "starting"))))
TRIGGER_BY_ID = {spec.key: spec for spec in TRIGGERS}


ACTIONS = []


def add(key, title, category, feature="", command="", fields=(), fixed=None, kind="unity"):
    ACTIONS.append(ActionSpec(key, title, category, kind, feature, command, tuple(fields), fixed or {}))


add("headphone-handoff", "Offer headphone handoff", "Sound and media", kind="headphones", fields=(
    text("phone_headset", "Phone headphones", kind="headset"),
    text("laptop_headset", "Laptop headset ID"),
))


add("notify", "Show a desktop notification", "Desktop", kind="notify", fields=(text("title", "Title", "Routine update"), text("body", "Message", kind="multiline", optional=True)))
add("launch", "Open an application", "Desktop", kind="launch", fields=(text("app", "Application", kind="app"),))
add("close", "Close an application", "Desktop", kind="close", fields=(text("app", "Application", kind="app"),))
add("script", "Run a library script", "Desktop", kind="script", fields=(text("id", "Script", kind="library-script"),))
add("linux-shell", "Run Linux shell script", "Scripts", kind="shell", fields=(
    choice("interpreter", "Interpreter", ("sh", "bash")),
    text("script", "Script", "printf 'Hello from Linux\\n'", kind="multiline"),
    text("directory", "Working directory", optional=True),
    number("timeout", "Timeout (seconds)", 60, 1, 86_000),
))
add("android-shell", "Run Android shell script", "Scripts", "shell", "run", fields=(
    choice("privilege", "Permissions", ("app", "shizuku")),
    text("script", "Script", "id", kind="multiline"),
    number("timeout", "Timeout (seconds)", 60, 1, 120),
))
for mode, title in (("normal", "Normal"), ("vibrate", "Vibrate"), ("silent", "Silent"), ("dnd", "Do not disturb"), ("off", "End do not disturb")):
    add("ringer-" + mode, title, "Sound and media", "ringer", "set", fixed={"mode": mode})
for source, name in (("phone", "Phone"), ("desktop", "Laptop")):
    output = (text("output", "Output", kind="desktop-output"),) if source == "desktop" else ()
    add("volume-" + source, name + " media volume", "Sound and media", "sound", "volume",
        (number("volume", "Volume (%)", 25, maximum=100), *output), {"source": source})
    add("mute-" + source, name + " media mute", "Sound and media", "sound", "mute",
        (toggle("muted", "Muted"), *output), {"source": source})
    add("sound-refresh-" + source, "Refresh " + name.lower() + " sound", "Sound and media", "sound", "refresh", fixed={"source": source})
add("sound-outputs", "List phone media outputs", "Sound and media", "sound", "outputs", fixed={"source": "phone"})
add("sound-output", "Choose phone media output", "Sound and media", "sound", "media_output", (text("output", "Output", kind="phone-output"),), {"source": "phone"})
for feature, name in (("media", "Phone"), ("desktop_media", "Laptop")):
    session = text("session", "Media player", kind=feature + "-session", optional=feature == "media")
    for command, title in (("play", "Play"), ("pause", "Pause"), ("next", "Next track"), ("previous", "Previous track"), ("seek", "Seek"), ("refresh", "Refresh")):
        fields = () if command == "refresh" else (session,)
        if command == "seek":
            fields += (number("position", "Position (milliseconds)", 0, maximum=86400000),)
            if feature == "desktop_media":
                fields += (text("track_id", "Track", kind="track"),)
        add(f"{feature}-{command}", f"{name} · {title}", "Sound and media", feature, command, fields)
add("audio-start", "Start audio streaming", "Sound and media", "audio", "start", (
    choice("source", "Audio from", ("desktop", "phone"), optional=True), choice("transport", "Connection", ("auto", "lan", "bluetooth"), optional=True)))
add("audio-stop", "Stop audio streaming", "Sound and media", "audio", "stop")
for command, title in (("ring", "Ring phone"), ("stop", "Stop ringing")):
    add("find-" + command, title, "Device", "find", command)
add("lock", "Lock phone", "Device", "lock", "lock")
add("unlock", "Wake and unlock phone", "Device", "unlock", "unlock")
add("clipboard", "Set phone clipboard", "Sharing", "clipboard", "set", (text("text", "Text", kind="multiline"),))
add("url", "Open a web link on phone", "Sharing", "urls", "open", (text("url", "Web address", "https://"),))
add("file", "Send a file", "Sharing", "files", "send", (text("path", "File", kind="file"),))
for command, title in (("list", "List photos"), ("get", "Download photo"), ("copy", "Copy photo"), ("preview", "Get photo preview")):
    fields = () if command == "list" else (text("id", "Photo", kind="photo"),)
    if command == "preview":
        fields += (number("edge", "Preview size (pixels)", 256, 64, 320, optional=True),)
    add("photos-" + command, title, "Sharing", "photos", command, fields)
for command, title in (("list", "Browse phone folder"), ("get", "Download phone file")):
    add("browsing-" + command, title, "Sharing", "browsing", command, (text("id", "Folder (empty for shared root)" if command == "list" else "File", kind="remote-file"),))
add("notification-list", "Refresh phone notifications", "Notifications", "notifications", "list")
add("notification-dismiss", "Dismiss a phone notification", "Notifications", "notifications", "dismiss", (text("id", "Notification", kind="notification"),))
for command, title in (("invoke", "Use a notification action"), ("reply", "Reply to a phone notification")):
    fields = (text("id", "Notification", kind="notification"), text("action", "Notification action", kind="notification-action"))
    if command == "reply":
        fields += (text("text", "Reply", kind="multiline"),)
    add("notification-" + command, title, "Notifications", "notification_actions", command, fields)
add("sms-send", "Send an SMS", "Calls and messages", "sms", "send", (text("address", "Phone number"), text("body", "Message", kind="multiline")))
add("sms-list", "List SMS messages", "Calls and messages", "sms", "list", (
    text("address", "Phone number", optional=True), number("offset", "Offset", optional=True), number("limit", "Maximum messages", 50, 1, 100, optional=True)))
for command, title in (("refresh", "Refresh calls"), ("audio_devices", "List call audio devices"), ("audio_stop", "Stop laptop call audio"),
                       ("audio_yield", "Release laptop call audio"), ("hfp_devices", "List Bluetooth calling devices")):
    add("calls-" + command, title, "Calls and messages", "call_control", command)
add("calls-dial", "Dial a number", "Calls and messages", "call_control", "dial", (text("number", "Phone number"),))
for command, title in (("answer", "Answer call"), ("reject", "Reject call"), ("hangup", "End call"), ("hold", "Hold call"), ("unhold", "Resume call"), ("dtmf", "Send keypad tone")):
    fields = (text("call_id", "Call", kind="call", optional=command != "dtmf"),)
    if command == "dtmf":
        fields += (choice("tone", "Tone", tuple("0123456789*#ABCD")),)
    add("calls-" + command, title, "Calls and messages", "call_control", command, fields)
for command, title in (("mute", "Mute phone call"), ("audio_mute", "Mute laptop call microphone")):
    add("calls-" + command, title, "Calls and messages", "call_control", command, (toggle("muted", "Muted"),))
add("calls-route", "Choose call audio route", "Calls and messages", "call_control", "route", (choice("route", "Route", ("phone", "speaker", "wired", "bluetooth", "desktop")),))
for command, title in (("contacts", "Find contacts"), ("history", "List recent calls")):
    fields = (number("offset", "Offset", optional=True), number("limit", "Maximum results", 50, 1, 100, optional=True))
    if command == "contacts":
        fields = (text("query", "Search", optional=True), *fields)
    add("calls-" + command, title, "Calls and messages", "call_control", command, fields)
add("calls-audio_start", "Start laptop call audio", "Calls and messages", "call_control", "audio_start", (
    text("address", "Bluetooth phone address"), text("output", "Speaker", kind="call-output", optional=True), text("microphone", "Microphone", kind="microphone", optional=True)))
add("calls-audio_select", "Choose laptop call devices", "Calls and messages", "call_control", "audio_select", (
    text("output", "Speaker", kind="call-output"), text("microphone", "Microphone", kind="microphone")))
add("calls-hfp_select", "Choose Bluetooth calling phone", "Calls and messages", "call_control", "hfp_select", (text("address", "Bluetooth address"),))
add("screen-phone", "Share phone screen", "Screen and input", "screen", "start", fixed={"source": "phone"})
add("screen-desktop", "Share laptop screen", "Screen and input", "screen", "start", (
    toggle("control", "Allow remote control", optional=True), toggle("blank_display", "Phone as primary display", False, optional=True), toggle("extend_display", "Extend display", False, optional=True)), {"source": "desktop"})
add("screen-stop", "Stop screen sharing", "Screen and input", "screen", "stop")
add("screen-display", "Set laptop display power", "Screen and input", "screen", "display", (text("session_id", "Screen session", kind="screen-session"), toggle("on", "Display on")))
for command, title in (("start", "Start scrcpy"), ("stop", "Stop scrcpy")):
    add("scrcpy-" + command, title, "Screen and input", "scrcpy", command, (toggle("control", "Allow remote control", optional=True),) if command == "start" else ())
for command, title in (("text", "Type on phone"), ("tap", "Tap phone screen"), ("swipe", "Swipe phone screen")):
    fields = (text("text", "Text", kind="multiline"),) if command == "text" else (number("x", "Start X", .5, 0, 1, decimal=True), number("y", "Start Y", .5, 0, 1, decimal=True))
    if command == "swipe":
        fields += (number("end_x", "End X", .5, 0, 1, decimal=True), number("end_y", "End Y", .2, 0, 1, decimal=True))
    add("input-" + command, title, "Screen and input", "remote_input", command, fields)
for kind in ("pointer", "tap", "motion", "scroll", "text", "key"):
    fields = (text("session_id", "Screen session", kind="screen-session"), number("seq", "Input sequence", 1, 1, 4294967295))
    if kind in ("pointer", "tap", "motion"):
        fields += (number("x", "X", .5, 0, 1, decimal=True), number("y", "Y", .5, 0, 1, decimal=True))
    if kind in ("pointer", "tap"):
        fields += (choice("button", "Button", ("left", "right", "middle"), optional=True),)
    if kind == "pointer":
        fields += (toggle("pressed", "Pressed"),)
    if kind == "scroll":
        fields += (number("dx", "Horizontal scroll", 0, -1000, 1000, decimal=True), number("dy", "Vertical scroll", 1, -1000, 1000, decimal=True))
    if kind == "text":
        fields += (text("text", "Text", kind="multiline"),)
    if kind == "key":
        fields += (text("key", "Key", "enter"), Field("modifiers", "Modifiers", "multi-choice", [], ("ctrl", "alt", "shift", "super"), optional=True), number("repeat", "Repeat", 1, 1, 32, optional=True))
    add("screen-input-" + kind, "Laptop remote input · " + kind.capitalize(), "Screen and input", "screen", "input", fields, {"kind": kind})
for command, title in (("hotspot_on", "Samsung hotspot on"), ("hotspot_off", "Samsung hotspot off"), ("disconnect_bluetooth", "Samsung disconnect configured Bluetooth device"), ("disconnect_bluetooth_device", "Samsung disconnect a Bluetooth device")):
    fields = (text("address", "Bluetooth address"),) if command == "disconnect_bluetooth_device" else ()
    add("samsung-" + command, title, "Connectivity", "samsung_routines", command, fields)
add("hotspot-settings", "Open phone hotspot settings", "Connectivity", "hotspot", "request_settings")
for feature, title in (("battery", "battery"), ("network", "network"), ("connectivity", "Unity connection"), ("phone_connectivity", "phone connectivity"), ("call_notifications", "call notification state")):
    add("refresh-" + feature, "Refresh " + title, "Device", feature, "refresh")
for command, title in (("refresh", "List connected peripherals"), ("bluetooth_scan", "Scan Bluetooth devices"), ("bluetooth_connect", "Connect a peripheral"),
                       ("bluetooth_disconnect", "Disconnect a peripheral"), ("headset_settings", "Open headset settings"), ("headset_mode", "Set headset mode"), ("headset_profile", "Set headset profile")):
    fields = () if command in ("refresh", "bluetooth_scan") else (text("id", "Peripheral", kind="peripheral"),)
    if command == "headset_mode":
        fields += (choice("mode", "Mode", ("media", "calls", "media_calls", "off")),)
    if command == "headset_profile":
        fields += (choice("profile", "Profile", ("media", "calls", "le_audio")), toggle("enabled", "Enabled"))
    if command in ("bluetooth_connect", "bluetooth_disconnect", "bluetooth_scan", "headset_mode"):
        add("peripheral-" + command, "Laptop · " + title, "Peripherals", command=command, fields=fields, kind="peripherals")
    add("phone-peripheral-" + command, "Phone · " + title, "Peripherals", "peripherals", command, fields)


# Phone and Messages use the same typed action forms, with nested envelope fields.
def envelope(feature, method, title, fields=()):
    nested = tuple(Field("args." + item.key, item.label, item.kind, item.default, item.choices,
                         item.minimum, item.maximum, item.optional) for item in fields)
    add(feature + "-" + method, title, "Unity Phone" if feature == "call_control" else "Unity Messages",
        feature, "phone" if feature == "call_control" else "messages", nested, {"method": method, "args": {}})


for method in ("getCallState", "getActiveCalls", "getAvailableAudioEndpoints", "getCurrentAudioEndpoint", "getSimAccounts", "getPhoneSettings", "openPhoneSettings"):
    envelope("call_control", method, {"getCallState": "Read call state", "getActiveCalls": "List active calls", "getAvailableAudioEndpoints": "List audio endpoints", "getCurrentAudioEndpoint": "Read audio endpoint", "getSimAccounts": "List SIM accounts", "getPhoneSettings": "Read phone settings", "openPhoneSettings": "Open phone settings"}[method])
page = (number("offset", "Offset", optional=True), number("limit", "Maximum results", 50, 1, 100, optional=True))
for method, title in (("getContacts", "List contacts"), ("getFavoriteContacts", "List favorite contacts"), ("searchContacts", "Search contacts"), ("getRecentCalls", "List recent calls")):
    fields = ((text("query", "Search"),) if method == "searchContacts" else ()) + page
    if method == "getRecentCalls":
        fields += (toggle("missed", "Missed calls only", optional=True),)
    envelope("call_control", method, title, fields)
for method, title in (("getContact", "Read contact"), ("getContactDraft", "Read contact draft"), ("getContactPhoto", "Read contact photo"), ("exportContact", "Export contact"), ("deleteContact", "Delete contact"), ("getContactGroups", "List contact groups")):
    fields = (text("contactId", "Contact"),)
    if method == "getContactGroups":
        fields += (text("rawId", "Raw contact"),)
    envelope("call_control", method, title, fields)
for method, title in (("getCallPhoto", "Read caller photo"), ("answerCall", "Answer call"), ("rejectCall", "Reject call"), ("endCall", "End call"), ("holdCall", "Hold call"), ("resumeCall", "Resume call"), ("mergeCall", "Merge calls"), ("splitCall", "Split call"), ("swapCalls", "Swap calls"), ("stopDtmf", "Stop keypad tone"), ("sendDtmf", "Send keypad tone"), ("selectCallAccount", "Select call SIM"), ("continuePostDial", "Continue post-dial sequence")):
    fields = (text("callId", "Call ID"),)
    if method == "sendDtmf":
        fields += (choice("digit", "Tone", tuple("0123456789*#ABCD")),)
    if method == "selectCallAccount":
        fields += (text("simId", "SIM account"),)
    if method == "continuePostDial":
        fields += (toggle("proceed", "Proceed"),)
    envelope("call_control", method, title, fields)
envelope("call_control", "setMuted", "Set call microphone mute", (toggle("enabled", "Muted"),))
envelope("call_control", "setAudioEndpoint", "Choose call audio endpoint", (text("endpointId", "Audio endpoint"),))
envelope("call_control", "placeCall", "Place call", (text("number", "Phone number"), text("simId", "SIM account", optional=True)))
envelope("call_control", "setPhoneSettings", "Change phone settings", (
    choice("theme", "Theme", ("system", "light", "dark"), optional=True), toggle("dynamic", "Dynamic color", optional=True),
    toggle("showNumbers", "Show numbers", optional=True), text("defaultSim", "Default SIM", optional=True),
    *(text("speedDials." + str(key), f"Speed dial {key}", optional=True) for key in range(2, 10))))
envelope("call_control", "saveContact", "Save contact", (
    Field("fields", "Contact fields", "contact-fields", []), text("contactId", "Contact ID", optional=True),
    *(text(key, title, optional=True) for key, title in (("first", "First name"), ("middle", "Middle name"), ("last", "Last name"), ("display", "Display name"))),
    choice("photoMode", "Photo", ("keep", "remove"), optional=True)))
envelope("call_control", "setContactFavorite", "Set contact favorite", (text("contactId", "Contact"), toggle("starred", "Favorite")))
envelope("call_control", "linkContacts", "Link contacts", (text("contactId", "Contact"), text("rawId", "Raw contact"), text("otherContactId", "Other contact"), text("otherRawId", "Other raw contact"), toggle("together", "Linked")))
envelope("call_control", "setContactGroup", "Change contact group", (text("contactId", "Contact"), text("rawId", "Raw contact"), text("groupId", "Group"), toggle("enabled", "Enabled")))
envelope("call_control", "createContactGroup", "Create contact group", (text("contactId", "Contact"), text("rawId", "Raw contact"), text("title", "Group name")))
envelope("call_control", "deleteRecentCall", "Delete recent call", (text("recentId", "Recent call"),))
envelope("call_control", "clearRecentCalls", "Clear recent calls", (toggle("confirmed", "Confirm clearing history", False),))
envelope("call_control", "editContactOnPhone", "Edit contact on phone", (text("contactId", "Contact ID", optional=True), text("number", "Phone number", optional=True)))
envelope("call_control", "composeSms", "Compose a message on phone", (text("number", "Phone number"),))
for method, title in (("getState", "Read Messages state"), ("listSubscriptions", "List SMS subscriptions")):
    envelope("sms", method, title)
for method, title in (("listConversations", "List conversations"), ("listMessages", "List conversation messages"), ("searchMessages", "Search messages"), ("searchContacts", "Search message contacts")):
    fields = (number("limit", "Maximum results", 50, 1, 100, optional=True),)
    if method == "listMessages":
        fields += (text("threadId", "Conversation"),)
    if method in ("listConversations", "searchMessages", "searchContacts"):
        fields += (text("query", "Search", optional=method == "listConversations"),)
    if method in ("listConversations", "searchMessages"):
        fields += (toggle("archived", "Archived", False, optional=True),)
    if method != "searchContacts":
        fields += (number("cursor.date", "Page cursor date", maximum=32503680000000, optional=True), number("cursor.id", "Page cursor ID", 1, 1, 2**53, optional=True))
    envelope("sms", method, title, fields)
envelope("sms", "sendSms", "Send message with selected SIM", (text("address", "Phone number"), text("body", "Message", kind="multiline"),
    text("nonce", "Send request identifier", kind="request-id"), number("subscriptionId", "SIM subscription", optional=True), number("draftVersion", "Draft version", optional=True)))
for method, title in (("markRead", "Mark conversation read"), ("deleteConversation", "Delete conversation"), ("setConversation", "Change conversation settings")):
    fields = (text("threadId", "Conversation"),)
    if method == "setConversation":
        fields += tuple(toggle(key, title, optional=True) for key, title in (("pinned", "Pinned"), ("archived", "Archived"), ("muted", "Muted")))
    envelope("sms", method, title, fields)
for method, title in (("getDraft", "Read message draft"), ("resolveConversation", "Find conversation"), ("setDraft", "Save message draft")):
    fields = (text("address", "Phone number"),)
    if method == "setDraft":
        fields += (text("body", "Message", kind="multiline"), number("expectedVersion", "Expected draft version"))
    envelope("sms", method, title, fields)
ACTION_BY_ID = {spec.key: spec for spec in ACTIONS}
