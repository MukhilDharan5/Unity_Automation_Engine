"""Starter routines shared by the visual builder and the isolated demo."""

import json


DEMO_PHONE = "13579bdf02468ace13579bdf02468ace"
DEMO_SECOND = "02468ace13579bdf02468ace13579bdf"


def notify(title, body=""):
    return "do notify " + json.dumps({"title": title, "body": body}, ensure_ascii=False)


def routine_templates(device=""):
    scripts = [
        ("Blank routine", "New routine", "when manual\n" + notify("Routine finished") + "\n"),
        ("Weekday schedule", "Morning check-in", "when at 09:00 on mon,tue,wed,thu,fri\n"
         + notify("Good morning", "Time for your daily check-in.") + "\n"),
        ("Desktop context", "Quiet while compiling", "when context.compiling == true\n"
         + 'wait 3s\nif context.compiling == true then\n  '
         + notify("Build in progress", "Your desktop is compiling.") + "\nend\n"),
    ]
    if device:
        scripts.extend([
            ("Phone battery", "Low battery reminder", f'when devices["{device}"].state.battery.level <= 20\n'
             + notify("Charge your phone", "The paired phone is at 20% or lower.") + "\n"),
            ("Cross-device sequence", "Evening handoff", f'when manual\nif devices["{device}"].connected == true then\n'
             f'  do unity "{device}" sound volume {{"source":"phone","volume":25}}\n'
             '  wait 2s\n  ' + notify("Handoff ready", "Phone media volume was set to 25%.")
             + "\nelse\n  " + notify("Phone offline", "Reconnect in Unity and run this routine again.") + "\nend\n"),
        ])
    return scripts


def mode_templates():
    return [
        ("Manual mode", "Focus", "when manual\nenter\n  " + notify("Focus mode on")
         + "\nleave\n  " + notify("Focus mode off") + "\n"),
        ("Follow desktop context", "Gaming", "when context.game.detected == true\nenter\n  "
         + notify("Gaming mode on") + "\nleave\n  " + notify("Gaming mode off") + "\n"),
        ("Evening hours", "Wind down", 'when clock.time >= "22:30" or clock.time < "06:00"\nenter\n  '
         + notify("Wind down", "Evening mode started.") + "\nleave\n  " + notify("Evening mode ended") + "\n"),
    ]

