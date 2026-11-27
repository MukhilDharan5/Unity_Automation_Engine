"""Parse the line-based routine language and evaluate its read-only conditions."""

import ast
from dataclasses import dataclass
import json
import math
import re


MAX_SCRIPT = 65_536
MAX_SHELL_BYTES = 8192
DEVICE_ID = re.compile(r"[0-9a-f]{32}\Z")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ROOTS = {"context", "devices", "clock", "modes"}
LITERALS = {"true": True, "false": False, "unknown": None}


class RuleError(ValueError):
    """An error the routine author can act on."""


def valid_expression(node):
    match node:
        case ast.Name(id=name):
            return name in ROOTS or name in LITERALS
        case ast.Constant(value=value):
            return type(value) in (str, int, bool) or (type(value) is float and math.isfinite(value))
        case ast.List(elts=values) | ast.Tuple(elts=values):
            return all(isinstance(value, ast.Constant) and valid_expression(value) for value in values)
        case ast.Attribute(value=parent, attr=name):
            return not name.startswith("_") and isinstance(parent, (ast.Name, ast.Attribute, ast.Subscript)) and valid_expression(parent)
        case ast.Subscript(value=parent, slice=ast.Constant(value=key)):
            return type(key) is str and isinstance(parent, (ast.Name, ast.Attribute, ast.Subscript)) and valid_expression(parent)
        case ast.BoolOp(values=values):
            return all(valid_expression(value) for value in values)
        case ast.UnaryOp(op=ast.Not(), operand=value):
            return valid_expression(value)
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=value)):
            return type(value) is int or (type(value) is float and math.isfinite(value))
        case ast.Compare(left=left, ops=operators, comparators=right):
            return (len(operators) == 1 and valid_expression(left) and valid_expression(right[0])
                    and (not isinstance(operators[0], (ast.Is, ast.IsNot))
                         or isinstance(right[0], ast.Name) and right[0].id == "unknown"))
        case _:
            return False


def condition(text):
    text = text.strip()
    if len(text) > 1024:
        raise RuleError("Condition is too long")
    try:
        node = ast.parse(text, mode="eval").body
        if valid_expression(node):
            return node
    except (SyntaxError, RecursionError):
        pass
    raise RuleError("Use field comparisons, and, or, not, or ‘is unknown’ in a condition")


def compare(op, left, right):
    if isinstance(op, ast.Is):
        return left is None
    if isinstance(op, ast.IsNot):
        return left is not None
    if left is None or right is None:
        return None
    if isinstance(op, (ast.In, ast.NotIn)):
        if not isinstance(right, (list, tuple, str)) or (isinstance(right, str) and not isinstance(left, str)):
            return None
        found = left in right
        return found if isinstance(op, ast.In) else not found
    comparable = (type(left) in (int, float) and type(right) in (int, float)) or type(left) is type(right)
    if isinstance(op, (ast.Eq, ast.NotEq)):
        equal = comparable and left == right
        return equal if isinstance(op, ast.Eq) else not equal
    if not comparable or type(left) not in (int, float, str):
        return None
    if isinstance(op, ast.Lt):
        return left < right
    if isinstance(op, ast.LtE):
        return left <= right
    if isinstance(op, ast.Gt):
        return left > right
    return left >= right


def evaluate(node, facts):
    match node:
        case ast.Name(id=name):
            return LITERALS[name] if name in LITERALS else facts.get(name)
        case ast.Constant(value=value):
            return value
        case ast.List(elts=values) | ast.Tuple(elts=values):
            return [value.value for value in values]
        case ast.Attribute(value=parent, attr=key) | ast.Subscript(value=parent, slice=ast.Constant(value=key)):
            value = evaluate(parent, facts)
            return value.get(key) if isinstance(value, dict) else None
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=value)):
            return -value
        case ast.UnaryOp(op=ast.Not(), operand=value):
            result = truth(value, facts)
            return None if result is None else not result
        case ast.BoolOp(op=op, values=values):
            terminal = isinstance(op, ast.Or)
            missing = False
            for value in values:
                result = truth(value, facts)
                if result is terminal:
                    return terminal
                missing |= result is None
            return None if missing else not terminal
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return compare(op, evaluate(left, facts), evaluate(right, facts))
    raise RuntimeError("Unvalidated condition")


def truth(node, facts):
    result = evaluate(node, facts)
    return result if type(result) is bool else None


@dataclass(frozen=True)
class Schedule:
    time: str
    days: tuple[str, ...] = DAYS


@dataclass(frozen=True)
class Action:
    kind: str
    payload: dict
    device: str = ""
    feature: str = ""
    command: str = ""

    @property
    def targeted(self):
        return self.kind in ("unity", "headphones")

    @property
    def label(self):
        if self.feature == "shell":
            return "Run Android shell script"
        if self.kind == "unity":
            return f"{self.feature} / {self.command}"
        if self.kind == "peripherals":
            return f"peripherals / {self.command}"
        if self.kind == "headphones":
            return "Offer headphone handoff"
        if self.kind == "shell":
            return "Run Linux shell script"
        return self.kind


@dataclass(frozen=True)
class ScriptResult:
    exit_code: int | None
    stdout: str = ""
    stderr: str = ""
    truncated: bool = False
    timed_out: bool = False


def validate_shell(data, android=False):
    allowed = {"script", "timeout", "privilege"} if android else {"script", "timeout", "interpreter", "directory"}
    script = data.get("script")
    if (set(data) - allowed or not isinstance(script, str) or not script.strip()):
        raise RuleError("Enter a shell script")
    try:
        if b"\0" in script.encode("utf-8") or len(script.encode("utf-8")) > MAX_SHELL_BYTES:
            raise ValueError
    except (ValueError, UnicodeError):
        raise RuleError("Shell scripts must be valid UTF-8, without NUL characters, up to 8192 bytes") from None
    timeout = data.get("timeout", 60)
    maximum = 120 if android else 86_000
    if type(timeout) is not int or not 1 <= timeout <= maximum:
        raise RuleError(f"Choose a timeout from 1 to {maximum} seconds")
    if android:
        if data.get("privilege", "app") not in ("app", "shizuku"):
            raise RuleError("Choose Android app permissions or Shizuku shell permissions")
    else:
        directory = data.get("directory", "")
        if data.get("interpreter", "sh") not in ("sh", "bash"):
            raise RuleError("Choose sh or bash")
        if not isinstance(directory, str) or "\0" in directory or len(directory) > 4096:
            raise RuleError("Choose a valid working directory")


@dataclass(frozen=True)
class Step:
    kind: str
    line: int
    test: ast.expr | None = None
    seconds: float = 0
    action: Action | None = None
    then_steps: tuple = ()
    else_steps: tuple = ()


@dataclass(frozen=True)
class Program:
    trigger: str
    steps: tuple[Step, ...]
    test: ast.expr | None = None
    schedule: Schedule | None = None
    leave: tuple[Step, ...] = ()


def duration(text):
    match = re.fullmatch(r"(\d{1,5}(?:\.\d{1,3})?)([smh])", text, flags=re.ASCII)
    if match:
        seconds = float(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]]
        if 0 < seconds <= 86_400:
            return seconds
    raise RuleError("Use a duration from 0.001s to 24h, such as 10s or 5m")


def payload(text):
    try:
        value = json.loads(text)
        json.dumps(value, allow_nan=False)
    except (ValueError, RecursionError):
        raise RuleError("Action arguments must be a valid JSON object") from None
    if not isinstance(value, dict):
        raise RuleError("Action arguments must be a JSON object")
    return value


def action(text):
    match = re.fullmatch(r'unity\s+"([0-9a-f]{32})"\s+([a-z][a-z0-9_]{0,63})\s+([a-z][a-z0-9_]{0,63})\s+(.+)', text)
    if match:
        device, feature, command, arguments = match.groups()
        data = payload(arguments)
        if feature == "shell":
            if command != "run":
                raise RuleError("Choose the Android shell run action")
            validate_shell(data, android=True)
        if feature == "unlock" and data:
            raise RuleError("Phone unlock accepts only {} in a routine. Keep credentials in Unity.")
        return Action("unity", data, device, feature, command)
    if text.startswith("unity "):
        raise RuleError('Use do unity "DEVICE_ID" feature action {…}. Copy the ID from Devices.')
    match = re.fullmatch(r"peripherals\s+([a-z][a-z0-9_]{0,63})\s+(.+)", text)
    if match:
        return Action("peripherals", payload(match[2]), command=match[1])
    kind, _, arguments = text.partition(" ")
    if kind == "shell":
        data = payload(arguments)
        validate_shell(data)
        return Action(kind, data)
    if kind == "headphones":
        data = payload(arguments)
        if set(data) != {"phone", "phone_headset", "laptop_headset"} or any(
                not isinstance(value, str) or not DEVICE_ID.fullmatch(value) for value in data.values()):
            raise RuleError("Choose a phone and supply both Unity headset IDs")
        return Action(kind, {key: value for key, value in data.items() if key != "phone"}, data["phone"])
    if kind == "notify":
        data = payload(arguments)
        if (set(data) - {"title", "body"} or not isinstance(data.get("title"), str)
                or not data["title"].strip() or len(data["title"]) > 120
                or not isinstance(data.get("body", ""), str) or len(data.get("body", "")) > 1000):
            raise RuleError('Notify takes a title and an optional body. Use {"title":"Reminder"}.')
        try:
            strings = (data["title"], data.get("body", ""))
            if any(b"\0" in value.encode("utf-8") for value in strings):
                raise ValueError
        except ValueError:
            raise RuleError("Notification text must be valid UTF-8 without NUL characters") from None
        return Action(kind, data)
    if kind == "script":
        data = payload(arguments)
        if set(data) != {"id"} or not isinstance(data["id"], str) or not re.fullmatch(r"[0-9a-f]{32}", data["id"]):
            raise RuleError('Script needs a library ID such as {"id":"0123456789abcdef0123456789abcdef"}.')
        return Action(kind, data)
    if kind in {"launch", "close"}:
        data = payload(arguments)
        app = data.get("app")
        if (set(data) != {"app"} or not isinstance(app, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.desktop", app)):
            raise RuleError('Launch needs an installed desktop ID such as {"app":"org.gnome.Calendar.desktop"}.')
        return Action(kind, data)
    raise RuleError("Choose a do action from notify, launch, close, script, headphones, shell, unity, and peripherals")


class Parser:
    def __init__(self, source):
        self.lines = [(number, line.strip()) for number, line in enumerate(source.splitlines(), 1)
                      if line.strip() and not line.lstrip().startswith("#")]
        self.position = 0
        self.step_count = 0

    def peek(self):
        if self.position < len(self.lines):
            return self.lines[self.position][1]
        return ""

    def take(self):
        row = self.lines[self.position]
        self.position += 1
        return row

    def block(self, depth=0):
        steps = []
        while (text := self.peek()) and text not in {"else", "end", "enter", "leave"}:
            line, _ = self.take()
            self.step_count += 1
            try:
                if depth > 8 or self.step_count > 128:
                    raise RuleError("Use up to 128 steps and 8 nested if blocks")
                steps.append(self.step(line, text, depth))
            except RuleError as error:
                if str(error).startswith("Line "):
                    raise
                raise RuleError(f"Line {line} · {error}") from None
        return tuple(steps)

    def step(self, line, text, depth):
        if text.startswith("if "):
            test = condition(text[3:].removesuffix(" then"))
            then_steps = self.block(depth + 1)
            else_steps = ()
            if self.peek() == "else":
                self.take()
                else_steps = self.block(depth + 1)
                if not else_steps:
                    raise RuleError("Add at least one step after else")
            if self.peek() != "end":
                raise RuleError("Close this if block with end")
            self.take()
            if not then_steps:
                raise RuleError("Add at least one step after if")
            return Step("if", line, test=test, then_steps=then_steps, else_steps=else_steps)
        if text.startswith("wait until "):
            expression, separator, timeout = text[11:].rpartition(" within ")
            if not separator:
                raise RuleError("Use wait until CONDITION within 30s")
            return Step("until", line, test=condition(expression), seconds=duration(timeout))
        if text.startswith("wait "):
            return Step("wait", line, seconds=duration(text[5:].strip()))
        if text.startswith("do "):
            return Step("do", line, action=action(text[3:].strip()))
        raise RuleError("Expected do, wait, or if")


def parse(source, kind="routine"):
    if not isinstance(source, str) or len(source) > MAX_SCRIPT or "\0" in source:
        raise RuleError("Use a script of up to 16,384 characters")
    parser = Parser(source)
    if not parser.peek().startswith("when "):
        raise RuleError("Start the script with when manual, when at HH:MM, or when CONDITION")
    line, header = parser.take()
    header = header[5:].strip()
    test = schedule = None
    trigger = "manual"
    try:
        if header.startswith("at "):
            if kind == "mode":
                raise RuleError("Modes need a condition or manual activation")
            match = re.fullmatch(r"at\s+((?:[01][0-9]|2[0-3]):[0-5][0-9])(?:\s+on\s+([a-z, ]+))?", header)
            if not match:
                raise RuleError("Use when at HH:MM or when at HH:MM on mon,tue,wed,thu,fri")
            days = tuple(day.strip() for day in match[2].split(",")) if match[2] else DAYS
            if set(days) - set(DAYS) or len(set(days)) != len(days):
                raise RuleError("Use distinct days from mon,tue,wed,thu,fri,sat,sun")
            trigger, schedule = "schedule", Schedule(match[1], days)
        elif header != "manual":
            trigger, test = "condition", condition(header)
    except RuleError as error:
        raise RuleError(f"Line {line} · {error}") from None

    leave = ()
    if kind == "mode":
        if parser.peek() != "enter":
            raise RuleError("Add an enter section for activation steps")
        parser.take()
        steps = parser.block()
        if parser.peek() == "leave":
            parser.take()
            leave = parser.block()
    else:
        steps = parser.block()
        if not steps:
            raise RuleError("Add at least one routine step")
    if parser.peek():
        line, unexpected = parser.take()
        raise RuleError(f"Line {line} · Unexpected {unexpected}")
    return Program(trigger, steps, test, schedule, leave)
