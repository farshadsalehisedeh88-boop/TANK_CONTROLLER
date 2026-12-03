"""Tank Controller - کنترل ربات تانک (ESP) از طریق HTTP با Kivy."""
import ipaddress
import json
import math
import os
import re
import threading
from collections import deque

import kivy  # noqa: F401
import fa  # noqa: F401  ثبت فونت فارسی باید قبل از ساخت ویجت‌ها انجام شود

import requests
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Ellipse, Line, Rectangle, RoundedRectangle, Triangle
from kivy.metrics import dp
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.slider import Slider
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget
from kivy.utils import platform

from automation import Library, PathTracker, ProgramRunner, Recorder, path_return_events
from features import AIPopup, HelpPopup, MapPopup, RecordsPopup
from tilt import AccelReader, TiltController, screen_rotation
from voice import AndroidSpeech, Command, contains_stop, describe, parse_any

if platform in ("android", "ios"):
    Window.softinput_mode = "pan"
else:
    Window.size = (960, 480)

DEFAULT_IP = "192.168.4.1"
DEFAULT_SPEED = 150
REQUEST_TIMEOUT = (0.5, 0.5)
HEARTBEAT_SEC = 0.2
PING_SEC = 2.0
SPEED_THROTTLE_SEC = 0.1
MAX_QUEUE = 32

TILT_TICK_SEC = 0.05
VOICE_LANG = "fa-IR"
VOICE_MOVE_SEC = 2.0
NOTIFY_MODES = True
TOGGLE_PATHS = {"tilt": "im", "voice": "vc", "light": "w", "brake": "st"}
DEFAULT_CM_PER_SEC = 20.0
DEFAULT_DEG_PER_SEC = 120.0
TRACK_TICK_SEC = 0.1
AI_LISTEN_TIMEOUT_SEC = 15.0
HORN_REPEAT_SEC = 0.3

IP_BG = (0.14, 0.14, 0.17, 1)
IP_BAD_BG = (0.45, 0.12, 0.12, 1)
RING_COLOR = (0.25, 0.85, 0.45, 1)
SELECT_COLOR = (1.0, 0.85, 0.2, 1)

_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]*[A-Za-z0-9])?(:\d{1,5})?$")

SHAPES = ("circle", "square", "rect", "round")

DEFAULT_LAYOUT = {
    "map":     (0.015, 0.74, 0.055, 0.17),
    "rec":     (0.078, 0.74, 0.055, 0.17),
    "play":    (0.141, 0.74, 0.055, 0.17),
    "ai":      (0.204, 0.74, 0.055, 0.17),
    "help":    (0.267, 0.74, 0.055, 0.17),
    "left":    (0.015, 0.12, 0.115, 0.36),
    "right":   (0.140, 0.12, 0.115, 0.36),
    "back":    (0.710, 0.12, 0.115, 0.36),
    "fwd":     (0.845, 0.12, 0.115, 0.36),
    "brake":   (0.360, 0.10, 0.095, 0.34),
    "spin360": (0.470, 0.10, 0.095, 0.34),
    "spin180": (0.580, 0.10, 0.095, 0.34),
    "tilt":    (0.700, 0.74, 0.065, 0.17),
    "voice":   (0.775, 0.74, 0.065, 0.17),
    "light":   (0.850, 0.74, 0.065, 0.17),
    "horn":    (0.925, 0.74, 0.065, 0.17),
}

DEFAULT_COLORS = {
    "map": (0.16, 0.22, 0.30, 1), "rec": (0.28, 0.12, 0.12, 1),
    "play": (0.16, 0.28, 0.22, 1), "ai": (0.26, 0.20, 0.34, 1),
    "help": (0.30, 0.28, 0.16, 1),
    "left": (0.17, 0.17, 0.20, 1), "right": (0.17, 0.17, 0.20, 1),
    "fwd": (0.17, 0.17, 0.20, 1), "back": (0.17, 0.17, 0.20, 1),
    "brake": (0.10, 0.10, 0.12, 1), "spin360": (0.18, 0.18, 0.22, 1),
    "spin180": (0.18, 0.18, 0.22, 1),
    "tilt": (0.75, 0.75, 0.78, 1), "voice": (0.16, 0.28, 0.22, 1),
    "light": (0.20, 0.20, 0.24, 1), "horn": (0.20, 0.20, 0.24, 1),
}

COLOR_PRESETS = [
    (0.17, 0.17, 0.20, 1), (0.10, 0.10, 0.12, 1),
    (0.28, 0.12, 0.12, 1), (0.12, 0.30, 0.18, 1),
    (0.16, 0.22, 0.30, 1), (0.26, 0.20, 0.34, 1),
    (0.55, 0.35, 0.10, 1), (0.75, 0.75, 0.78, 1),
]


def is_valid_host(value):
    if not _HOST_RE.match(value):
        return False
    host = value.split(":")[0]
    if re.fullmatch(r"[\d.]+", host):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            return False
    return True


def load_settings(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError:
        pass


def _cfg_float(cfg, key, default, lo, hi):
    try:
        value = float(cfg.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value)) if value == value else default


class RobotLink:
    def __init__(self, host, on_status=None):
        self.host = host
        self.on_status = on_status
        self._queue = deque(maxlen=MAX_QUEUE)
        self._cond = threading.Condition()
        self._session = requests.Session()
        self._running = True
        self._connected = None
        threading.Thread(target=self._run, daemon=True).start()

    def _url(self, path):
        return f"http://{self.host}/{path}"

    @property
    def connected(self):
        return self._connected

    def send(self, path, key=None):
        with self._cond:
            if key is not None:
                self._queue = deque(
                    (item for item in self._queue if item[0] != key),
                    maxlen=MAX_QUEUE,
                )
            self._queue.append((key, path))
            self._cond.notify()

    def send_now(self, path, tries=2):
        with self._cond:
            self._queue.clear()
        for _ in range(tries):
            try:
                requests.get(self._url(path), timeout=REQUEST_TIMEOUT)
                return
            except requests.RequestException:
                continue

    def set_host(self, host):
        with self._cond:
            self.host = host
            self._queue.clear()
            self._connected = None
            self._cond.notify()

    def stop(self):
        with self._cond:
            self._running = False
            self._cond.notify_all()

    def _run(self):
        while True:
            with self._cond:
                if not self._queue:
                    self._cond.wait(PING_SEC)
                if not self._running:
                    return
                item = self._queue.popleft() if self._queue else None
            path = item[1] if item else ""
            self._report(self._fetch(path))

    def _fetch(self, path):
        try:
            self._session.get(self._url(path), timeout=REQUEST_TIMEOUT)
            return True
        except requests.RequestException:
            return False

    def _report(self, ok):
        if ok != self._connected:
            self._connected = ok
            if self.on_status:
                Clock.schedule_once(lambda dt: self.on_status(ok), 0)


def arc_points(cx, cy, r, start_deg, end_deg, step=8):
    pts = []
    n = max(2, int(abs(end_deg - start_deg) / step))
    for i in range(n + 1):
        a = math.radians(start_deg + (end_deg - start_deg) * i / n)
        pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    return pts


class StatusDot(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.ok = None
        self.bind(pos=self._redraw, size=self._redraw)

    def set_status(self, ok):
        self.ok = ok
        self._redraw()

    def _redraw(self, *args):
        self.canvas.clear()
        d = min(self.width, self.height) * 0.5
        if d <= 2:
            return
        with self.canvas:
            if self.ok is None:
                Color(0.5, 0.5, 0.55, 1)
            elif self.ok:
                Color(0.2, 0.85, 0.4, 1)
            else:
                Color(0.9, 0.25, 0.25, 1)
            Ellipse(pos=(self.center_x - d / 2, self.center_y - d / 2), size=(d, d))


class CircleIconButton(ButtonBehavior, Widget):
    """دکمه آیکونی با شکل قابل تغییر + پشتیبانی از حالت ویرایش."""

    def __init__(
        self,
        icon_type,
        base_color=(0.18, 0.18, 0.21, 1),
        icon_color=(1, 1, 1, 1),
        active=False,
        is_toggle=False,
        shape="circle",
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.always_release = True
        self.icon_type = icon_type
        self.base_color = list(base_color)
        self.icon_color = list(icon_color)
        self.active = active
        self.is_toggle = is_toggle
        self.shape = shape if shape in SHAPES else "circle"
        self.dim = False
        self.ring_color = RING_COLOR
        self.panel = None
        self._grab_dx = 0.0
        self._grab_dy = 0.0
        self.bind(pos=self._redraw, size=self._redraw, state=self._redraw)

    def set_active(self, is_active):
        self.active = is_active
        self._redraw()

    def set_dim(self, dim):
        self.dim = dim
        self._redraw()

    def collide_point(self, x, y):
        if self.shape == "circle":
            r = min(self.width, self.height) / 2.0
            cx, cy = self.center
            return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
        return super().collide_point(x, y)

    def _current_bg(self):
        r, g, b, a = self.base_color
        if self.state == "down":
            k = 0.32
        elif self.active:
            k = 0.16
        else:
            return (r, g, b, a)
        return (min(1.0, r + k), min(1.0, g + k), min(1.0, b + k), a)

    def _redraw(self, *args):
        self.canvas.clear()
        d = min(self.width, self.height)
        if d <= 4:
            return
        cx = self.x + self.width / 2.0
        cy = self.y + self.height / 2.0
        rad = d / 2.0 - 2.0

        with self.canvas:
            Color(*self._current_bg())
            if self.shape == "circle":
                Ellipse(pos=(cx - rad, cy - rad), size=(rad * 2.0, rad * 2.0))
                ring_r = rad
            elif self.shape == "square":
                side = rad * 1.72
                Rectangle(pos=(cx - side / 2, cy - side / 2), size=(side, side))
                ring_r = None
            elif self.shape == "rect":
                Rectangle(pos=(self.x + 2, self.y + 2), size=(self.width - 4, self.height - 4))
                ring_r = None
            else:
                RoundedRectangle(pos=(self.x + 2, self.y + 2), size=(self.width - 4, self.height - 4),
                                 radius=[dp(12)])
                ring_r = None

            if self.is_toggle and self.active:
                Color(*self.ring_color)
                width = 2.6
            else:
                Color(0.45, 0.45, 0.50, 1)
                width = 1.2
            if self.shape == "circle":
                Line(circle=(cx, cy, ring_r), width=width)
            elif self.shape == "square":
                side = rad * 1.72
                Line(rectangle=(cx - side / 2, cy - side / 2, side, side), width=width)
            else:
                Line(rectangle=(self.x + 2, self.y + 2, self.width - 4, self.height - 4), width=width)
            self._draw_icon(cx, cy, rad * 0.48)

    def on_touch_down(self, touch):
        panel = self.panel
        if panel is not None and panel.edit_mode:
            if self.collide_point(*touch.pos):
                panel.select_button(self)
                touch.grab(self)
                self._grab_dx = touch.x - self.x
                self._grab_dy = touch.y - self.y
                return True
            return False
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if touch.grab_current is self and self.panel is not None:
            self.panel.drag_button(self, touch.x - self._grab_dx, touch.y - self._grab_dy)
            return True
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            touch.ungrab(self)
            return True
        return super().on_touch_up(touch)

    def _draw_icon(self, cx, cy, s):
        t = self.icon_type
        r, g, b, a = self.icon_color
        Color(r, g, b, a * (0.35 if self.dim else 1.0))

        if t == "left":
            Triangle(points=[cx - s * 0.8, cy, cx + s * 0.55, cy + s * 0.75, cx + s * 0.55, cy - s * 0.75])
        elif t == "right":
            Triangle(points=[cx + s * 0.8, cy, cx - s * 0.55, cy + s * 0.75, cx - s * 0.55, cy - s * 0.75])
        elif t == "up":
            Triangle(points=[cx, cy + s * 0.8, cx - s * 0.75, cy - s * 0.55, cx + s * 0.75, cy - s * 0.55])
        elif t == "down":
            Triangle(points=[cx, cy - s * 0.8, cx - s * 0.75, cy + s * 0.55, cx + s * 0.75, cy + s * 0.55])
        elif t == "stop":
            sq = s * 1.15
            Rectangle(pos=(cx - sq / 2, cy - sq / 2), size=(sq, sq))
        elif t == "check":
            Line(points=[cx - s * 0.6, cy, cx - s * 0.15, cy - s * 0.45, cx + s * 0.65, cy + s * 0.5], width=2.4)
        elif t == "spin360":
            rr = s * 0.78
            Line(points=arc_points(cx, cy, rr, 40, 330), width=2.0)
            end = math.radians(330)
            ex, ey = cx + rr * math.cos(end), cy + rr * math.sin(end)
            tx, ty = -math.sin(end), math.cos(end)
            nx, ny = math.cos(end), math.sin(end)
            Triangle(
                points=[
                    ex + tx * s * 0.38, ey + ty * s * 0.38,
                    ex + nx * s * 0.25, ey + ny * s * 0.25,
                    ex - nx * s * 0.25, ey - ny * s * 0.25,
                ]
            )
        elif t == "spin180":
            rr = s * 0.78
            Line(points=arc_points(cx, cy, rr, 0, 180), width=2.0)
            end = math.radians(180)
            ex, ey = cx + rr * math.cos(end), cy + rr * math.sin(end)
            tx, ty = -math.sin(end), math.cos(end)
            nx, ny = math.cos(end), math.sin(end)
            Triangle(
                points=[
                    ex + tx * s * 0.38, ey + ty * s * 0.38,
                    ex + nx * s * 0.25, ey + ny * s * 0.25,
                    ex - nx * s * 0.25, ey - ny * s * 0.25,
                ]
            )
            Ellipse(pos=(cx + rr * 0.7, cy - s * 0.12), size=(s * 0.24, s * 0.24))
        elif t == "horn":
            Line(
                points=[
                    cx - s * 0.65, cy - s * 0.22,
                    cx - s * 0.15, cy - s * 0.22,
                    cx + s * 0.45, cy - s * 0.62,
                    cx + s * 0.45, cy + s * 0.62,
                    cx - s * 0.15, cy + s * 0.22,
                    cx - s * 0.65, cy + s * 0.22,
                ],
                close=True,
                width=1.8,
            )
            Line(points=arc_points(cx + s * 0.45, cy, s * 0.38, -50, 50), width=1.6)
        elif t == "light":
            if self.active:
                Color(1.0, 0.85, 0.2, 1)
            else:
                Color(0.75, 0.75, 0.78, 1)
            Line(circle=(cx, cy + s * 0.15, s * 0.52), width=1.8)
            Line(
                points=[
                    cx - s * 0.25, cy - s * 0.45,
                    cx + s * 0.25, cy - s * 0.45,
                    cx + s * 0.20, cy - s * 0.75,
                    cx - s * 0.20, cy - s * 0.75,
                ],
                close=True,
                width=1.6,
            )
            if self.active:
                yc = cy + s * 0.15
                for deg in range(0, 360, 60):
                    ang = math.radians(deg)
                    Line(
                        points=[
                            cx + s * 0.72 * math.cos(ang), yc + s * 0.72 * math.sin(ang),
                            cx + s * 0.96 * math.cos(ang), yc + s * 0.96 * math.sin(ang),
                        ],
                        width=1.6,
                    )
        elif t == "tilt":
            pw, ph = s * 0.78, s * 1.25
            Line(rectangle=(cx - pw / 2, cy - ph / 2, pw, ph), width=2.2)
            Line(points=[cx - pw * 0.22, cy - ph * 0.35, cx + pw * 0.22, cy - ph * 0.35], width=1.8)
        elif t == "mic":
            Line(rounded_rectangle=(cx - s * 0.25, cy - s * 0.05, s * 0.5, s * 0.9, s * 0.25), width=1.8)
            Line(points=arc_points(cx, cy + s * 0.1, s * 0.55, 200, 340), width=1.8)
            Line(points=[cx, cy - s * 0.45, cx, cy - s * 0.75], width=1.8)
            Line(points=[cx - s * 0.35, cy - s * 0.75, cx + s * 0.35, cy - s * 0.75], width=1.8)
        elif t == "map":
            Line(
                points=[cx - s * 0.8, cy - s * 0.5, cx - s * 0.25, cy + s * 0.15,
                        cx + s * 0.2, cy - s * 0.35, cx + s * 0.8, cy + s * 0.55],
                width=2.0,
            )
            rr = s * 0.16
            Ellipse(pos=(cx - s * 0.8 - rr, cy - s * 0.5 - rr), size=(rr * 2, rr * 2))
            Ellipse(pos=(cx + s * 0.8 - rr, cy + s * 0.55 - rr), size=(rr * 2, rr * 2))
        elif t == "rec":
            Color(0.92, 0.22, 0.22, 1)
            Ellipse(pos=(cx - s * 0.7, cy - s * 0.7), size=(s * 1.4, s * 1.4))
        elif t == "play":
            Triangle(points=[cx - s * 0.5, cy + s * 0.8, cx - s * 0.5, cy - s * 0.8, cx + s * 0.85, cy])
        elif t == "ai":
            a, b = s * 0.95, s * 0.28
            Triangle(points=[cx, cy + a, cx - b, cy, cx + b, cy])
            Triangle(points=[cx, cy - a, cx - b, cy, cx + b, cy])
            Triangle(points=[cx + a, cy, cx, cy - b, cx, cy + b])
            Triangle(points=[cx - a, cy, cx, cy - b, cx, cy + b])
        elif t == "help":
            Line(points=arc_points(cx, cy + s * 0.18, s * 0.6, 150, -30), width=2.2)
            ex = cx + s * 0.6 * math.cos(math.radians(-30))
            ey = cy + s * 0.18 + s * 0.6 * math.sin(math.radians(-30))
            Line(points=[ex, ey, cx - s * 0.05, cy - s * 0.42], width=2.2)
            Ellipse(pos=(cx - s * 0.1, cy - s * 0.85), size=(s * 0.22, s * 0.22))


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


class TankPanel(FloatLayout):
    def __init__(self, settings_path, **kwargs):
        super().__init__(**kwargs)
        self.settings_path = settings_path

        cfg = load_settings(settings_path)
        host = str(cfg.get("ip", DEFAULT_IP))
        if not is_valid_host(host):
            host = DEFAULT_IP
        try:
            self.speed = max(0, min(255, int(cfg.get("speed", DEFAULT_SPEED))))
        except (TypeError, ValueError):
            self.speed = DEFAULT_SPEED

        self.held = {"fb": [], "lr": []}
        self.voice_dir = {"fb": "", "lr": ""}
        self.tilt_dir = {"fb": "", "lr": ""}
        self.last_drive = None

        self.toggles = {"tilt": False, "voice": False, "light": False, "brake": False}
        self.toggle_btns = {}
        self.hold_buttons = []
        self.prog_dir = {"fb": "", "lr": ""}

        self.edit_mode = False
        self.selected = None
        self.buttons = {}
        self.layout_cfg = {}

        self.accel = AccelReader()
        self.tilt = TiltController()
        self._tilt_ev = None
        self.speech = AndroidSpeech(
            on_text=self._on_voice_text,
            on_info=self._set_info,
            on_stopped=self._on_voice_stopped,
            lang=VOICE_LANG,
        )

        self.status = StatusDot(pos_hint={"x": 0.365, "y": 0.885}, size_hint=(0.028, 0.075))
        self.link = RobotLink(host, on_status=self._on_status)
        self._speed_trigger = Clock.create_trigger(self._send_speed, SPEED_THROTTLE_SEC)
        self._horn_ev = None

        self.api_key = str(cfg.get("api_key", ""))
        self.ai_provider = str(cfg.get("ai_provider", "gemini"))
        self.ai_custom_url = str(cfg.get("ai_custom_url", ""))
        model = str(cfg.get("ai_model", "")).strip()
        self.ai_model = model
        self.gemini_model = str(cfg.get("gemini_model", "")).strip()
        if not self.ai_model and self.ai_provider == "gemini":
            self.ai_model = self.gemini_model

        self.tracker = PathTracker(
            _cfg_float(cfg, "cm_per_sec", DEFAULT_CM_PER_SEC, 1.0, 500.0),
            _cfg_float(cfg, "deg_per_sec", DEFAULT_DEG_PER_SEC, 10.0, 720.0),
        )
        self.recorder = Recorder()
        self.library = Library(os.path.join(os.path.dirname(settings_path), "library.json"))
        self.runner = ProgramRunner(Clock, self._on_program_event, self._on_program_done)
        self._ai_cb = None
        self._ai_timeout_ev = None
        self._ai_popup = None

        self._load_layout(cfg.get("layout"))

        self.ui = FloatLayout(size_hint=(1.0, 1.0), pos_hint={"x": 0, "y": 0})
        self.add_widget(self.ui)

        self._build_ui(host)

        Clock.schedule_interval(self._heartbeat, HEARTBEAT_SEC)
        Clock.schedule_interval(self._track_tick, TRACK_TICK_SEC)

    def _load_layout(self, saved):
        saved = saved if isinstance(saved, dict) else {}
        for btn_id, default in DEFAULT_LAYOUT.items():
            entry = dict(zip(("x", "y", "w", "h"), default))
            entry["color"] = list(DEFAULT_COLORS.get(btn_id, (0.18, 0.18, 0.21, 1)))
            entry["shape"] = "circle"
            raw = saved.get(btn_id)
            if isinstance(raw, dict):
                for key in ("x", "y", "w", "h"):
                    try:
                        entry[key] = _clamp(float(raw.get(key, entry[key])), 0.0, 1.0)
                    except (TypeError, ValueError):
                        pass
                color = raw.get("color")
                if isinstance(color, (list, tuple)) and len(color) >= 3:
                    try:
                        entry["color"] = [float(c) for c in color[:3]] + [1.0]
                    except (TypeError, ValueError):
                        pass
                if raw.get("shape") in SHAPES:
                    entry["shape"] = raw["shape"]
            self.layout_cfg[btn_id] = entry

    def _place(self, btn, btn_id):
        entry = self.layout_cfg[btn_id]
        btn.pos_hint = {"x": entry["x"], "y": entry["y"]}
        btn.size_hint = (entry["w"], entry["h"])
        btn.base_color = list(entry["color"])
        btn.shape = entry["shape"]
        btn.panel = self
        self.buttons[btn_id] = btn
        self.ui.add_widget(btn)
        return btn

    def select_button(self, btn):
        if self.selected is btn:
            return
        if self.selected is not None:
            self.selected.ring_color = RING_COLOR
            self.selected._redraw()
        self.selected = btn
        if btn is not None:
            btn.ring_color = SELECT_COLOR
            btn._redraw()
        self._update_edit_bar()

    def drag_button(self, btn, x, y):
        btn_id = self._btn_id(btn)
        if btn_id is None:
            return
        entry = self.layout_cfg[btn_id]
        ui = self.ui
        w = max(ui.width, 1)
        h = max(ui.height, 1)
        entry["x"] = _clamp((x - ui.x) / w, 0.0, 1.0 - entry["w"])
        entry["y"] = _clamp((y - ui.y) / h, 0.0, 1.0 - entry["h"])
        btn.pos_hint = {"x": entry["x"], "y": entry["y"]}

    def _btn_id(self, btn):
        for btn_id, b in self.buttons.items():
            if b is btn:
                return btn_id
        return None

    def _resize_selected(self, factor):
        if self.selected is None:
            return
        btn_id = self._btn_id(self.selected)
        if btn_id is None:
            return
        entry = self.layout_cfg[btn_id]
        entry["w"] = _clamp(entry["w"] * factor, 0.04, 0.6)
        entry["h"] = _clamp(entry["h"] * factor, 0.06, 0.9)
        entry["x"] = _clamp(entry["x"], 0.0, 1.0 - entry["w"])
        entry["y"] = _clamp(entry["y"], 0.0, 1.0 - entry["h"])
        self.selected.size_hint = (entry["w"], entry["h"])
        self.selected.pos_hint = {"x": entry["x"], "y": entry["y"]}

    def _recolor_selected(self, color):
        if self.selected is None:
            return
        btn_id = self._btn_id(self.selected)
        if btn_id is None:
            return
        entry = self.layout_cfg[btn_id]
        entry["color"] = list(color)
        self.selected.base_color = list(color)
        self.selected._redraw()

    def _cycle_shape_selected(self):
        if self.selected is None:
            return
        btn_id = self._btn_id(self.selected)
        if btn_id is None:
            return
        entry = self.layout_cfg[btn_id]
        entry["shape"] = SHAPES[(SHAPES.index(entry["shape"]) + 1) % len(SHAPES)]
        self.selected.shape = entry["shape"]
        self.selected._redraw()
        self._update_edit_bar()

    def _reset_selected(self):
        if self.selected is None:
            return
        btn_id = self._btn_id(self.selected)
        if btn_id is None:
            return
        entry = self.layout_cfg[btn_id]
        default = dict(zip(("x", "y", "w", "h"), DEFAULT_LAYOUT[btn_id]))
        entry.update(default)
        entry["color"] = list(DEFAULT_COLORS.get(btn_id, (0.18, 0.18, 0.21, 1)))
        entry["shape"] = "circle"
        self.selected.pos_hint = {"x": entry["x"], "y": entry["y"]}
        self.selected.size_hint = (entry["w"], entry["h"])
        self.selected.base_color = list(entry["color"])
        self.selected.shape = "circle"
        self.selected._redraw()

    def _reset_layout_all(self):
        for btn_id in list(self.buttons.keys()):
            self.selected = self.buttons[btn_id]
            self._reset_selected()
        self.selected = None
        self.select_button(None)

    def set_edit_mode(self, on):
        self.edit_mode = on
        if not on:
            self.select_button(None)
            self.save()
        if hasattr(self, "edit_bar"):
            self.edit_bar.opacity = 1.0 if on else 0.0
            self.edit_bar.disabled = not on
        self.ui.size_hint_y = 0.88 if on else 1.0
        self.ui.pos_hint = {"x": 0, "y": 0.12 if on else 0}
        self._set_info("EDIT: drag buttons, tap DONE to save" if on else "")

    def _update_edit_bar(self):
        if not hasattr(self, "shape_btn"):
            return
        btn_id = self._btn_id(self.selected) if self.selected is not None else None
        if btn_id is not None:
            shape = self.layout_cfg[btn_id]["shape"]
            self.shape_btn.text = f"SHAPE: {shape.upper()}"
            self.shape_btn.disabled = False
            self.size_minus.disabled = False
            self.size_plus.disabled = False
            self.reset_btn.disabled = False
        else:
            self.shape_btn.text = "SHAPE: -"
            self.shape_btn.disabled = True
            self.size_minus.disabled = True
            self.size_plus.disabled = True
            self.reset_btn.disabled = True

    def _build_ui(self, host):
        bar = BoxLayout(orientation="horizontal", spacing=dp(4), padding=dp(4),
                        size_hint=(1.0, 0.12), opacity=0.0, disabled=True,
                        pos_hint={"x": 0, "y": 0})
        self.edit_bar = bar
        self.size_minus = Button(text="-", size_hint_x=None, width=dp(44),
                                 on_release=lambda *_: self._resize_selected(1 / 1.12))
        self.size_plus = Button(text="+", size_hint_x=None, width=dp(44),
                                on_release=lambda *_: self._resize_selected(1.12))
        self.shape_btn = Button(text="SHAPE", size_hint_x=None, width=dp(72),
                                on_release=lambda *_: self._cycle_shape_selected())
        self.reset_btn = Button(text="R1", size_hint_x=None, width=dp(44),
                                on_release=lambda *_: self._reset_selected())
        reset_all = Button(text="ALL", size_hint_x=None, width=dp(52),
                           on_release=lambda *_: self._reset_layout_all())
        done = Button(text="DONE", background_color=(0.12, 0.30, 0.18, 1),
                      size_hint_x=None, width=dp(72),
                      on_release=lambda *_: self.set_edit_mode(False))
        for w in (self.size_minus, self.size_plus, self.shape_btn, self.reset_btn, reset_all):
            bar.add_widget(w)
        for color in COLOR_PRESETS:
            c = Button(text="", background_color=color, size_hint_x=0.35,
                       on_release=lambda _btn, col=color: self._recolor_selected(col))
            bar.add_widget(c)
        bar.add_widget(done)
        self.add_widget(bar)

        self._place(CircleIconButton("map"), "map").bind(on_release=lambda *_: MapPopup(self).open())
        self.rec_btn = CircleIconButton("rec", is_toggle=True)
        self.rec_btn.ring_color = (0.95, 0.25, 0.25, 1)
        self.rec_btn.bind(on_press=lambda *_: self.toggle_recording())
        self._place(self.rec_btn, "rec")
        self._place(CircleIconButton("play"), "play").bind(on_release=lambda *_: RecordsPopup(self).open())
        self._place(CircleIconButton("ai"), "ai").bind(on_release=lambda *_: self._open_ai())
        self._place(CircleIconButton("help"), "help").bind(on_release=lambda *_: HelpPopup(self).open())

        self._place_hold("left", "lr", "l")
        self._place_hold("right", "lr", "r")
        self._place_hold("back", "fb", "b")
        self._place_hold("fwd", "fb", "f")

        brake_btn = CircleIconButton("stop", is_toggle=True)
        brake_btn.bind(on_press=lambda *_: self._on_brake_press())
        self.toggle_btns["brake"] = brake_btn
        self._place(brake_btn, "brake")

        self._place(CircleIconButton("spin360"), "spin360").bind(on_press=lambda *_: self._cmd("s3"))
        self._place(CircleIconButton("spin180"), "spin180").bind(on_press=lambda *_: self.rotate_deg(180))

        tilt_btn = self._toggle_button("tilt", "tilt", supported=self.accel.available())
        self._place(tilt_btn, "tilt")
        voice_btn = self._toggle_button("mic", "voice", supported=self.speech.available())
        self._place(voice_btn, "voice")
        self._place(self._toggle_button("light", "light"), "light")

        horn_btn = CircleIconButton("horn")
        horn_btn.bind(on_press=lambda *_: self._horn_start())
        horn_btn.bind(on_release=lambda *_: self._horn_stop())
        self._place(horn_btn, "horn")

        self.ip_input = TextInput(
            text=host, multiline=False, font_size="14sp",
            background_color=IP_BG, foreground_color=(1, 1, 1, 1),
            pos_hint={"x": 0.40, "y": 0.885}, size_hint=(0.20, 0.075),
        )
        self.ip_input.bind(on_text_validate=self._apply_ip)
        btn_ip = CircleIconButton("check", base_color=(0.12, 0.30, 0.18, 1),
                                  pos_hint={"x": 0.61, "y": 0.875}, size_hint=(0.045, 0.095))
        btn_ip.bind(on_release=self._apply_ip)

        self.info_lbl = Label(text="", font_size="13sp", color=(0.7, 0.9, 0.75, 1),
                              pos_hint={"x": 0.36, "y": 0.79}, size_hint=(0.29, 0.07))
        self.sp_lbl = Label(text=f"SP: {self.speed}", font_size="14sp", color=(0.9, 0.9, 0.9, 1),
                            pos_hint={"x": 0.365, "y": 0.71}, size_hint=(0.06, 0.07))
        self.slider = Slider(min=0, max=255, value=self.speed, step=1,
                             pos_hint={"x": 0.43, "y": 0.71}, size_hint=(0.22, 0.07))
        self.slider.bind(value=self._on_speed)

        for w in (self.status, self.ip_input, btn_ip, self.info_lbl, self.sp_lbl, self.slider):
            self.ui.add_widget(w)

    def _place_hold(self, btn_id, axis, direction):
        icons = {"left": "left", "right": "right", "fwd": "up", "back": "down"}
        btn = CircleIconButton(icons[btn_id], base_color=(0.17, 0.17, 0.20, 1))
        btn.bind(on_press=lambda *_: self._set_axis(axis, direction, True))
        btn.bind(on_release=lambda *_: self._set_axis(axis, direction, False))
        self.hold_buttons.append(btn)
        return self._place(btn, btn_id)

    def _toggle_button(self, icon, name, supported=True, **style):
        btn = CircleIconButton(icon, is_toggle=True, **style)
        btn.set_dim(not supported)
        btn.bind(on_press=lambda *_: self._set_toggle(name, not self.toggles[name]))
        self.toggle_btns[name] = btn
        return btn

    def _axis_dir(self, axis):
        stack = self.held[axis]
        if stack:
            return stack[-1]
        return self.prog_dir[axis] or self.voice_dir[axis] or self.tilt_dir[axis]

    def _drive_code(self):
        return (self._axis_dir("fb") + self._axis_dir("lr")) or "sf"

    def _refresh_drive(self):
        code = self._drive_code()
        if code != self.last_drive:
            self.last_drive = code
            self.link.send(code, key="drive")
            self.recorder.log("drive", code)

    def _set_axis(self, axis, direction, pressed):
        if pressed and self.runner.running:
            self.runner.stop()
        stack = self.held[axis]
        if direction in stack:
            stack.remove(direction)
        if pressed:
            stack.append(direction)
        self._refresh_drive()

    def _heartbeat(self, dt):
        if self.last_drive and self.last_drive != "sf":
            self.link.send(self.last_drive, key="drive")

    def emergency_stop(self):
        self._ai_cb = None
        if self.runner.running:
            self.runner.stop()
        if self.recorder.active:
            self.toggle_recording()
        for name in ("tilt", "voice"):
            if self.toggles[name]:
                self._set_toggle(name, False, notify=False)
        for stack in self.held.values():
            stack.clear()
        self.tilt_dir = {"fb": "", "lr": ""}
        self.voice_dir = {"fb": "", "lr": ""}
        Clock.unschedule(self._voice_timeout)
        self._horn_stop()
        for btn in self.hold_buttons:
            btn.state = "normal"
        self.last_drive = "sf"
        self.link.send_now("sf")

    def _set_toggle(self, name, value, notify=True):
        try:
            if name == "tilt":
                value = self._enable_tilt(value)
            elif name == "voice":
                value = self._enable_voice(value)
        except Exception as exc:
            self._set_info(f"{name.upper()}: error {exc}")
            value = False
        self.toggles[name] = value
        self.toggle_btns[name].set_active(value)
        if name == "light":
            self.recorder.log("light", int(value))
        if notify and (name == "light" or NOTIFY_MODES):
            self.link.send(f"{TOGGLE_PATHS[name]}?v={int(value)}", key=name)

    def _enable_tilt(self, on):
        if not on:
            if self._tilt_ev is not None:
                try:
                    self._tilt_ev.cancel()
                except Exception:
                    pass
                self._tilt_ev = None
            try:
                self.accel.stop()
            except Exception:
                pass
            self.tilt_dir = {"fb": "", "lr": ""}
            try:
                self._refresh_drive()
            except Exception:
                pass
            return False
        if not self.accel.available():
            self._set_info("TILT: Android only")
            return False
        try:
            self.accel.start()
        except Exception:
            self._set_info("TILT: no accelerometer")
            return False
        try:
            self.tilt.recalibrate()
            if self._tilt_ev is not None:
                self._tilt_ev.cancel()
            self._tilt_ev = Clock.schedule_interval(self._tilt_tick, TILT_TICK_SEC)
        except Exception:
            return False
        self._set_info("TILT: hold level...")
        return True

    def _tilt_tick(self, dt):
        try:
            vals = self.accel.read()
            if vals is None:
                return
            was_ready = self.tilt.calibrated
            fb, lr = self.tilt.update(vals[0], vals[1], vals[2], screen_rotation())
            if self.tilt.calibrated and not was_ready:
                self._set_info("TILT: ready")
            if (fb, lr) != (self.tilt_dir["fb"], self.tilt_dir["lr"]):
                self.tilt_dir = {"fb": fb, "lr": lr}
                self._refresh_drive()
        except Exception:
            pass

    def _enable_voice(self, on):
        if not on:
            try:
                self.speech.stop()
            except Exception:
                pass
            self._clear_voice_move()
            return False
        if not self.speech.available():
            self._set_info("VOICE: Android only")
            return False
        try:
            self.speech.start()
        except Exception as exc:
            self._set_info(f"VOICE: {exc}")
            return False
        self._set_info("VOICE: starting...")
        return True

    def _on_voice_stopped(self, message):
        self._ai_cb = None
        self._set_info(message)
        if self.toggles["voice"]:
            self.toggles["voice"] = False
            try:
                self.toggle_btns["voice"].set_active(False)
            except Exception:
                pass

    def _on_voice_text(self, texts, final):
        if self._ai_cb is not None:
            if final and texts:
                callback, self._ai_cb = self._ai_cb, None
                if self._ai_timeout_ev is not None:
                    self._ai_timeout_ev.cancel()
                if not self.toggles["voice"]:
                    self.speech.stop()
                callback(texts[0])
            return
        if contains_stop(texts):
            self._apply_voice(Command(stop=True))
            return
        if not final:
            return
        cmd = parse_any(texts)
        if cmd is None:
            self._set_info("VOICE: ?")
            return
        self._apply_voice(cmd)

    def _apply_voice(self, cmd):
        self._set_info(f"VOICE: {describe(cmd)}")
        if cmd.stop:
            self._clear_voice_move()
            self._cmd("st")
            return
        if cmd.angle:
            self._clear_voice_move()
            self.rotate_deg(cmd.angle, cmd.angle_dir or "l")
            return
        if cmd.fb or cmd.lr:
            self.voice_dir = {"fb": cmd.fb, "lr": cmd.lr}
            Clock.unschedule(self._voice_timeout)
            Clock.schedule_once(self._voice_timeout, VOICE_MOVE_SEC)
            self._refresh_drive()
        if cmd.spin:
            self._cmd("s3")
        if cmd.horn:
            self._cmd("h")
        if cmd.light:
            target = (not self.toggles["light"]) if cmd.light == "toggle" else cmd.light == "on"
            self._set_toggle("light", target)

    def _voice_timeout(self, dt):
        self._clear_voice_move()

    def _clear_voice_move(self):
        Clock.unschedule(self._voice_timeout)
        self.voice_dir = {"fb": "", "lr": ""}
        self._refresh_drive()

    def _on_brake_press(self):
        if not self.toggles["brake"]:
            self.link.send_now("st")
            self.toggles["brake"] = True
            self.toggle_btns["brake"].set_active(True)
        else:
            self._set_toggle("brake", False)

    def _horn_start(self):
        self._horn_stop()
        self._cmd("h")
        self._horn_ev = Clock.schedule_interval(lambda dt: self.link.send("h", key="horn"),
                                                HORN_REPEAT_SEC)

    def _horn_stop(self, *args):
        if self._horn_ev is not None:
            self._horn_ev.cancel()
            self._horn_ev = None

    def rotate_deg(self, deg, direction="l"):
        speed = max(self.speed, 60)
        rate = max(self.tracker.deg_per_sec * speed / 255.0, 10.0)
        sec = _clamp(abs(deg) / rate, 0.2, 10.0)
        events = [(0.0, "drive", direction), (round(sec, 2), "drive", "sf")]
        self.run_events(events, info=f"TURN {deg}deg {direction.upper()}")

    def return_home(self):
        events = path_return_events(
            self.tracker.points,
            cm_per_sec=self.tracker.cm_per_sec,
            deg_per_sec=self.tracker.deg_per_sec,
            start_heading=self.tracker.heading,
            speed=self.speed,
        )
        if not events:
            self._set_info("RETURN: no path yet")
            return
        self.run_events(events, info="RETURN: retracing path")

    def _on_status(self, ok):
        self.status.set_status(ok)
        if ok:
            self._sync_state()

    def _sync_state(self):
        self._send_speed()
        for name, path in TOGGLE_PATHS.items():
            if name == "light" or NOTIFY_MODES:
                self.link.send(f"{path}?v={int(self.toggles[name])}", key=name)

    def _set_info(self, text):
        self.info_lbl.text = text

    def _on_speed(self, _, val):
        self.speed = int(val)
        self.sp_lbl.text = f"SP: {self.speed}"
        self._speed_trigger()

    def _send_speed(self, *args):
        self.link.send(f"sp?v={self.speed}", key="sp")
        self.recorder.log("speed", self.speed)

    def _apply_ip(self, *args):
        host = self.ip_input.text.strip()
        if is_valid_host(host):
            self.link.set_host(host)
            self.status.set_status(None)
            self.save()
        else:
            self.ip_input.background_color = IP_BAD_BG
            Clock.schedule_once(
                lambda dt: setattr(self.ip_input, "background_color", IP_BG), 1.0
            )

    def _cmd(self, path):
        self.link.send(path)
        self.recorder.log("cmd", path)

    def _track_tick(self, dt):
        if self.link.connected is False:
            return
        self.tracker.step(self.last_drive or "sf", self.speed, min(dt, 0.5))

    def set_calibration(self, cm_text, deg_text):
        try:
            cm = max(1.0, min(500.0, float(cm_text)))
            deg = max(10.0, min(720.0, float(deg_text)))
        except ValueError:
            return
        self.tracker.cm_per_sec = cm
        self.tracker.deg_per_sec = deg
        self.save()

    def toggle_recording(self):
        if self.recorder.active:
            events = self.recorder.stop()
            self.rec_btn.set_active(False)
            if self.recorder.is_meaningful(events):
                name = self.library.add("REC", events, "rec")
                self._set_info(f"REC saved: {name}")
            else:
                self._set_info("REC: nothing recorded")
            return
        if self.runner.running:
            self.runner.stop()
        self.recorder.start(self.speed)
        if self.last_drive and self.last_drive != "sf":
            self.recorder.log("drive", self.last_drive)
        self.rec_btn.set_active(True)
        self._set_info("REC: recording...")

    def run_events(self, events, info="PROG: running (touch a drive button to stop)"):
        if self.recorder.active:
            self.toggle_recording()
        if self.runner.run(events):
            self._set_info(info)

    def stop_program(self):
        self.runner.stop()

    @staticmethod
    def _split(code):
        if not code or code == "sf":
            return {"fb": "", "lr": ""}
        return {
            "fb": code[0] if code[0] in "fb" else "",
            "lr": code[-1] if code[-1] in "lr" else "",
        }

    def _on_program_event(self, kind, arg):
        if kind == "drive":
            self.prog_dir = self._split(arg)
            self._refresh_drive()
        elif kind == "cmd":
            self._cmd(arg)
        elif kind == "light":
            self._set_toggle("light", bool(arg))
        elif kind == "speed":
            self._apply_speed(arg)

    def _on_program_done(self, finished):
        self.prog_dir = {"fb": "", "lr": ""}
        self._refresh_drive()
        self._set_info("PROG: done" if finished else "PROG: stopped")

    def _apply_speed(self, value):
        self.speed = max(0, min(255, int(value)))
        self.slider.value = self.speed
        self.sp_lbl.text = f"SP: {self.speed}"
        self._send_speed()

    def _open_ai(self):
        if self._ai_popup is None:
            self._ai_popup = AIPopup(self)
        self._ai_popup.open()

    def ai_listen(self, callback):
        if not self.speech.available():
            self._set_info("VOICE: Android only")
            return False
        self._ai_cb = callback
        if not self.toggles["voice"]:
            try:
                self.speech.start()
            except Exception as exc:
                self._ai_cb = None
                self._set_info(f"VOICE: {exc}")
                return False
        if self._ai_timeout_ev is not None:
            self._ai_timeout_ev.cancel()
        self._ai_timeout_ev = Clock.schedule_once(self._ai_listen_timeout, AI_LISTEN_TIMEOUT_SEC)
        self._set_info("AI: listening...")
        return True

    def _ai_listen_timeout(self, dt):
        if self._ai_cb is not None:
            self._ai_cb = None
            if not self.toggles["voice"]:
                self.speech.stop()
            self._set_info("AI: no speech heard")

    def save(self):
        save_settings(self.settings_path, {
            "ip": self.link.host,
            "speed": self.speed,
            "api_key": self.api_key,
            "ai_provider": self.ai_provider,
            "ai_model": self.ai_model,
            "ai_custom_url": self.ai_custom_url,
            "cm_per_sec": self.tracker.cm_per_sec,
            "deg_per_sec": self.tracker.deg_per_sec,
            "layout": self.layout_cfg,
        })

    def shutdown(self):
        Clock.unschedule(self._heartbeat)
        Clock.unschedule(self._track_tick)
        try:
            self.speech.stop()
        except Exception:
            pass
        try:
            self.accel.stop()
        except Exception:
            pass
        self.link.stop()


class TankApp(App):
    title = "Tank Controller"

    def build(self):
        path = os.path.join(self.user_data_dir, "settings.json")
        self.panel = TankPanel(path)
        return self.panel

    def on_start(self):
        if platform == "android":
            self._android_setup()

    @staticmethod
    def _android_setup():
        try:
            from android.permissions import Permission, request_permissions

            request_permissions([Permission.RECORD_AUDIO])
        except Exception:
            pass
        try:
            from android.runnable import run_on_ui_thread
            from jnius import autoclass

            @run_on_ui_thread
            def keep_screen_on():
                activity = autoclass("org.kivy.android.PythonActivity").mActivity
                params = autoclass("android.view.WindowManager$LayoutParams")
                activity.getWindow().addFlags(params.FLAG_KEEP_SCREEN_ON)

            keep_screen_on()
        except Exception:
            pass

    def on_pause(self):
        self.panel.emergency_stop()
        self.panel.save()
        return True

    def on_resume(self):
        pass

    def on_stop(self):
        self.panel.emergency_stop()
        self.panel.save()
        self.panel.shutdown()


if __name__ == "__main__":
    TankApp().run()
