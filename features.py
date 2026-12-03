"""پنجره‌های نقشه، لیست مسیرهای ذخیره‌شده، راهنما و هوش مصنوعی (Kivy)."""
import math
import threading

from kivy.clock import Clock
from kivy.graphics import Color, Ellipse, Line, Rectangle, Triangle
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

import ai
from automation import reverse_events, simulate_path, summarize
from fa import fa

MIN_SPAN_CM = 100.0


def _button(text, callback, **kwargs):
    btn = Button(text=text, **kwargs)
    btn.bind(on_release=lambda _: callback())
    return btn


def _wrap_label(text="", **kwargs):
    lbl = Label(text=text, halign="left", valign="top", **kwargs)
    lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
    return lbl


class MapView(Widget):
    """مسیر تخمینی ربات: نقطه سبز = شروع، مثلث قرمز = ربات."""

    def __init__(self, get_state, **kwargs):
        super().__init__(**kwargs)
        self.get_state = get_state
        self.grid_cm = 0
        self.bind(pos=self.redraw, size=self.redraw)

    @staticmethod
    def _nice_step(scale):
        for step in (5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000):
            if step * scale >= dp(40):
                return step
        return 5000

    def redraw(self, *args):
        self.canvas.clear()
        with self.canvas:
            Color(0.09, 0.09, 0.11, 1)
            Rectangle(pos=self.pos, size=self.size)
        tr = self.get_state()
        if tr is None or self.width < 20 or self.height < 20:
            return

        pts = list(tr.points) + [(tr.x, tr.y)]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        span = max(max(xs) - min(xs), max(ys) - min(ys), MIN_SPAN_CM)
        pad = dp(24)
        scale = max(1e-6, (min(self.width, self.height) - 2 * pad) / span)
        mx = (max(xs) + min(xs)) / 2.0
        my = (max(ys) + min(ys)) / 2.0

        def tx(x):
            return self.center_x + (x - mx) * scale

        def ty(y):
            return self.center_y + (y - my) * scale

        step = self._nice_step(scale)
        self.grid_cm = step
        half_w = self.width / 2.0 / scale
        half_h = self.height / 2.0 / scale

        with self.canvas:
            Color(0.20, 0.20, 0.24, 1)
            k = math.floor((mx - half_w) / step)
            count = 0
            while k * step <= mx + half_w and count < 80:
                x = tx(k * step)
                Line(points=[x, self.y, x, self.y + self.height], width=1)
                k += 1
                count += 1
            k = math.floor((my - half_h) / step)
            count = 0
            while k * step <= my + half_h and count < 80:
                y = ty(k * step)
                Line(points=[self.x, y, self.x + self.width, y], width=1)
                k += 1
                count += 1

            flat = []
            for px, py in tr.points:
                flat += [tx(px), ty(py)]
            flat += [tx(tr.x), ty(tr.y)]
            Color(0.30, 0.75, 1.0, 1)
            Line(points=flat, width=2)

            r = dp(5)
            Color(0.25, 0.85, 0.45, 1)
            Ellipse(pos=(tx(0) - r, ty(0) - r), size=(2 * r, 2 * r))

            rx, ry = tx(tr.x), ty(tr.y)
            h = math.radians(tr.heading)
            dx, dy = math.cos(h), math.sin(h)
            size = dp(9)
            Color(1.0, 0.35, 0.30, 1)
            Triangle(points=[
                rx + dx * size, ry + dy * size,
                rx - dx * size * 0.6 - dy * size * 0.6, ry - dy * size * 0.6 + dx * size * 0.6,
                rx - dx * size * 0.6 + dy * size * 0.6, ry - dy * size * 0.6 - dx * size * 0.6,
            ])


class MapPopup(Popup):
    def __init__(self, panel, **kwargs):
        body = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(4))
        super().__init__(title="MAP (estimated path)", content=body, size_hint=(0.95, 0.95),
                         auto_dismiss=False, **kwargs)
        self.panel = panel
        self.map = MapView(lambda: panel.tracker, size_hint_y=0.62)
        self.info = Label(text="", font_size="13sp", size_hint_y=0.1)

        cal = BoxLayout(size_hint_y=0.12, spacing=dp(6))
        cal.add_widget(Label(text="cm/s", size_hint_x=None, width=dp(48)))
        self.cm_in = TextInput(text=f"{panel.tracker.cm_per_sec:g}", multiline=False,
                               input_filter="float", font_size="14sp")
        cal.add_widget(self.cm_in)
        cal.add_widget(Label(text="deg/s", size_hint_x=None, width=dp(52)))
        self.deg_in = TextInput(text=f"{panel.tracker.deg_per_sec:g}", multiline=False,
                                input_filter="float", font_size="14sp")
        cal.add_widget(self.deg_in)
        cal.add_widget(_button("SET", self._apply_cal, size_hint_x=None, width=dp(64)))

        buttons = BoxLayout(size_hint_y=0.16, spacing=dp(8))
        buttons.add_widget(_button("RETURN", self._return_home))
        buttons.add_widget(_button("CLEAR", self._clear))
        buttons.add_widget(_button("CLOSE", self.dismiss))

        for w in (self.map, self.info, cal, buttons):
            body.add_widget(w)
        self._ev = Clock.schedule_interval(self._tick, 0.25)
        self._tick(0)

    def _tick(self, dt):
        tr = self.panel.tracker
        self.map.redraw()
        turned = (tr.heading - 90.0 + 180.0) % 360.0 - 180.0
        self.info.text = (f"dist {tr.distance:.0f} cm   pos ({tr.x:.0f}, {tr.y:.0f})   "
                          f"turn {turned:.0f} deg   grid {self.map.grid_cm} cm")

    def _apply_cal(self):
        self.panel.set_calibration(self.cm_in.text, self.deg_in.text)
        self.cm_in.text = f"{self.panel.tracker.cm_per_sec:g}"
        self.deg_in.text = f"{self.panel.tracker.deg_per_sec:g}"

    def _return_home(self):
        self.dismiss()
        self.panel.return_home()

    def _clear(self):
        self.panel.tracker.reset()
        self._tick(0)

    def on_dismiss(self):
        self._ev.cancel()


class SavedPathPopup(Popup):
    """نقشه‌ی تخمینی یک مسیر ذخیره‌شده."""

    def __init__(self, panel, name, **kwargs):
        body = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(4))
        super().__init__(title=f"PATH: {name}", content=body, size_hint=(0.95, 0.95),
                         auto_dismiss=False, **kwargs)
        self.panel = panel
        self._name = name
        events = panel.library.get(name)
        sim = simulate_path(events, panel.tracker.cm_per_sec, panel.tracker.deg_per_sec,
                            base_speed=panel.speed)
        self.map = MapView(lambda: sim, size_hint_y=0.78)
        info = Label(text=f"{len(events)} events   dist ~{sim.distance:.0f} cm",
                     font_size="13sp", size_hint_y=0.10)
        buttons = BoxLayout(size_hint_y=0.12, spacing=dp(8))
        buttons.add_widget(_button("PLAY", self._play))
        buttons.add_widget(_button("BACK (return)", self._back))
        buttons.add_widget(_button("CLOSE", self.dismiss))
        for w in (self.map, info, buttons):
            body.add_widget(w)
        self.map.redraw()

    def _play(self):
        self.dismiss()
        self.panel.run_events(self.panel.library.get(self._name))

    def _back(self):
        events = reverse_events(self.panel.library.get(self._name))
        if events:
            self.dismiss()
            self.panel.run_events(events, info="BACK: returning...")


class RecordsPopup(Popup):
    def __init__(self, panel, **kwargs):
        body = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(4))
        super().__init__(title="SAVED PATHS", content=body, size_hint=(0.95, 0.95),
                         auto_dismiss=False, **kwargs)
        self.panel = panel

        top = BoxLayout(size_hint_y=0.13, spacing=dp(8))
        top.add_widget(_button("STOP PLAYING", self.panel.stop_program))
        top.add_widget(_button("CLOSE", self.dismiss))

        scroll = ScrollView()
        self.grid = GridLayout(cols=1, size_hint_y=None, spacing=dp(4))
        self.grid.bind(minimum_height=self.grid.setter("height"))
        scroll.add_widget(self.grid)

        body.add_widget(top)
        body.add_widget(scroll)
        self.refresh()

    def refresh(self):
        self.grid.clear_widgets()
        lib = self.panel.library
        names = lib.names()
        if not names:
            self.grid.add_widget(Label(text="Nothing saved yet. Use REC or AI.",
                                       size_hint_y=None, height=dp(48)))
        for name in names:
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
            row.add_widget(Label(text=name, size_hint_x=0.28))
            row.add_widget(Label(text=f"{lib.duration(name):.1f}s", size_hint_x=0.14))
            row.add_widget(_button("PLAY", lambda n=name: self._play(n), size_hint_x=0.16))
            row.add_widget(_button("BACK", lambda n=name: self._back(n), size_hint_x=0.16))
            row.add_widget(_button("MAP", lambda n=name: self._map(n), size_hint_x=0.13))
            row.add_widget(_button("DEL", lambda n=name: self._delete(n), size_hint_x=0.13))
            self.grid.add_widget(row)

    def _play(self, name):
        events = self.panel.library.get(name)
        if events:
            self.dismiss()
            self.panel.run_events(events)

    def _back(self, name):
        events = reverse_events(self.panel.library.get(name))
        if events:
            self.dismiss()
            self.panel.run_events(events, info="BACK: returning...")

    def _map(self, name):
        SavedPathPopup(self.panel, name).open()

    def _delete(self, name):
        self.panel.library.delete(name)
        self.refresh()


class HelpPopup(Popup):
    ENTRIES = [
        ("Forward / جلو (▲)", "hold: f  |  release: sf  (with turn: fl / fr)"),
        ("Back / عقب (▼)", "hold: b  |  release: sf  (with turn: bl / br)"),
        ("Left / چپ (◀)", "hold: l  |  release: sf"),
        ("Right / راست (▶)", "hold: r  |  release: sf"),
        ("Brake / ترمز (■)", "press: st  +  toggle ON/OFF: st?v=1 / st?v=0"),
        ("Spin 360", "s3 (full turn, ~2s)"),
        ("Spin 180", "timed turn left (uses deg/s calibration)"),
        ("Horn / بوق", "press: h  |  hold: repeated h (continuous beep)"),
        ("Light / چراغ", "toggle: w?v=1 / w?v=0"),
        ("Tilt / شیب گوشی", "toggle: im?v=1 / im?v=0"),
        ("Voice / صدا", "toggle: vc?v=1 / vc?v=0 — speak: جلو/عقب/چپ/راست/ایست/بوق/چراغ/«بچرخ 90 درجه»"),
        ("Speed slider / سرعت", "sp?v=0..255"),
        ("REC / ضبط", "records drive/cmd/light/speed -> library.json"),
        ("PLAY / پخش", "runs the saved program"),
        ("BACK / برگشت", "reverses the saved path and drives it back"),
        ("MAP / نقشه", "estimated path (cm/s & deg/s calibration) + RETURN to retrace"),
        ("AI / هوش مصنوعی", "text/voice -> JSON plan -> RUN (Gemini, OpenAI, Claude, OpenRouter)"),
    ]

    def __init__(self, panel, **kwargs):
        body = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(4))
        super().__init__(title=fa("راهنما — دستور هر دکمه"), content=body,
                         size_hint=(0.95, 0.95), auto_dismiss=False, **kwargs)
        self.panel = panel

        top = BoxLayout(size_hint_y=0.12, spacing=dp(8))
        top.add_widget(_button(fa("ویرایش چیدمان دکمه‌ها"), self._edit))
        top.add_widget(_button("CLOSE", self.dismiss))

        scroll = ScrollView()
        grid = GridLayout(cols=1, size_hint_y=None, spacing=dp(2))
        grid.bind(minimum_height=grid.setter("height"))
        for title, cmd in self.ENTRIES:
            row = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(52),
                            padding=[dp(4), dp(2)])
            row.add_widget(Label(text=f"[b]{fa(title)}[/b]", markup=True, halign="left",
                                 valign="middle", size_hint_y=0.55,
                                 color=(0.85, 0.9, 1.0, 1)))
            row.add_widget(Label(text=cmd, halign="left", valign="middle",
                                 size_hint_y=0.45, font_size="12sp",
                                 color=(0.65, 0.75, 0.65, 1)))
            for lbl in row.children:
                lbl.bind(size=lambda w, s: setattr(w, "text_size", s))
            grid.add_widget(row)
        scroll.add_widget(grid)

        body.add_widget(top)
        body.add_widget(scroll)

    def _edit(self):
        self.dismiss()
        self.panel.set_edit_mode(True)


class AIPopup(Popup):
    def __init__(self, panel, **kwargs):
        body = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(4))
        super().__init__(title=fa("هوش مصنوعی"), content=body, size_hint=(0.95, 0.95),
                         auto_dismiss=False, **kwargs)
        self.panel = panel
        self.events = None

        prov_row = BoxLayout(size_hint_y=0.11, spacing=dp(6))
        prov_row.add_widget(Label(text="API", size_hint_x=None, width=dp(40)))
        self.provider = Spinner(
            text=panel.ai_provider if panel.ai_provider in ai.PROVIDERS else ai.PROVIDER_GEMINI,
            values=list(ai.PROVIDERS),
            size_hint_x=0.34,
        )
        self.provider.bind(text=self._provider_changed)
        prov_row.add_widget(self.provider)
        self.model_in = TextInput(text=panel.ai_model, multiline=False, font_size="13sp",
                                  hint_text="model (empty = default)", size_hint_x=0.66)
        prov_row.add_widget(self.model_in)

        self.url_row = BoxLayout(size_hint_y=0.11, spacing=dp(6),
                                 opacity=1.0 if panel.ai_provider == ai.PROVIDER_CUSTOM else 0.0)
        self.url_in = TextInput(text=panel.ai_custom_url, multiline=False, font_size="13sp",
                                hint_text="https://.../v1/chat/completions (OpenAI-compatible)")
        self.url_row.add_widget(Label(text="URL", size_hint_x=None, width=dp(40)))
        self.url_row.add_widget(self.url_in)

        key_row = BoxLayout(size_hint_y=0.11, spacing=dp(6))
        key_row.add_widget(Label(text="KEY", size_hint_x=None, width=dp(44)))
        self.key_in = TextInput(text=panel.api_key, multiline=False, password=True,
                                hint_text="API key", font_size="14sp")
        key_row.add_widget(self.key_in)

        prompt_row = BoxLayout(size_hint_y=0.13, spacing=dp(6))
        self.prompt = TextInput(multiline=False, font_size="14sp",
                                hint_text=fa("مثلاً: چراغ را هر ۱ ثانیه ۵ بار روشن و خاموش کن"))
        self.prompt.bind(on_text_validate=lambda *_: self._plan())
        self.mic_btn = _button("MIC", self._mic, size_hint_x=None, width=dp(64))
        self.plan_btn = _button("PLAN", self._plan, size_hint_x=None, width=dp(72))
        for w in (self.prompt, self.mic_btn, self.plan_btn):
            prompt_row.add_widget(w)

        self.status = Label(text=fa("تایپ کن یا MIC بزن، بعد PLAN"), font_size="13sp",
                            size_hint_y=0.08)
        self.summary = _wrap_label("", font_size="13sp", size_hint_y=0.35)

        buttons = BoxLayout(size_hint_y=0.14, spacing=dp(6))
        self.run_btn = _button("RUN", self._run)
        self.save_btn = _button("SAVE", self._save)
        self.run_btn.disabled = True
        self.save_btn.disabled = True
        buttons.add_widget(self.run_btn)
        buttons.add_widget(self.save_btn)
        buttons.add_widget(_button("STOP", self.panel.stop_program))
        buttons.add_widget(_button("CLOSE", self.dismiss))

        for w in (prov_row, self.url_row, key_row, prompt_row, self.status, self.summary, buttons):
            body.add_widget(w)

    def _provider_changed(self, spinner, text):
        self.url_row.opacity = 1.0 if text == ai.PROVIDER_CUSTOM else 0.0
        defaults = ai.default_models(text)
        self.model_in.text = defaults[0] if defaults else ""

    def _post(self, func):
        Clock.schedule_once(lambda dt: func(), 0)

    def _set_events(self, events):
        self.events = events
        ok = bool(events)
        self.run_btn.disabled = not ok
        self.save_btn.disabled = not ok

    def _mic(self):
        if self.panel.ai_listen(self._on_heard):
            self.status.text = fa("در حال گوش دادن... حالا صحبت کن")

    def _on_heard(self, text):
        self.prompt.text = text
        self._plan()

    def _plan(self):
        key = self.key_in.text.strip()
        text = self.prompt.text.strip()
        if not key:
            self.status.text = fa("اول کلید API را وارد کن")
            return
        if not text:
            self.status.text = fa("یک دستور تایپ کن یا با MIC بگو")
            return
        self.panel.api_key = key
        self.panel.ai_provider = self.provider.text
        self.panel.ai_model = self.model_in.text.strip()
        self.panel.ai_custom_url = self.url_in.text.strip()
        self.panel.save()
        self._set_events(None)
        self.summary.text = ""
        self.status.text = fa("در حال فکر کردن...")
        self.plan_btn.disabled = True
        threading.Thread(target=self._worker, args=(key, text), daemon=True).start()

    def _worker(self, key, text):
        try:
            result = ai.make_plan(
                key, text,
                provider=self.panel.ai_provider,
                model=self.panel.ai_model,
                custom_url=self.panel.ai_custom_url,
            )
        except ai.AIError as exc:
            message = str(exc)
            self._post(lambda: self._failed(message))
        except Exception as exc:
            message = f"AI: {exc}"
            self._post(lambda: self._failed(message))
        else:
            self._post(lambda: self._done(result))

    def _failed(self, message):
        self.plan_btn.disabled = False
        self.status.text = fa(message)
        if "no internet" in message:
            self.summary.text = fa("اتصال اینترنت/هات‌اسپات را بررسی کن و دوباره PLAN بزن.")

    def _done(self, result):
        self.plan_btn.disabled = False
        self._set_events(result.events)
        lines = []
        if result.note:
            lines.append(f"AI note: {result.note}")
        lines += [f"! {w}" for w in result.warnings]
        if result.events:
            self.status.text = fa("برنامه آماده است؛ RUN بزن")
            lines.append(summarize(result.events, limit=8))
        else:
            self.status.text = fa("هوش مصنوعی برنامه‌ای نساخت")
        self.summary.text = fa("\n".join(lines))

    def _run(self):
        if self.events:
            self.dismiss()
            self.panel.run_events(self.events)

    def _save(self):
        if self.events:
            name = self.panel.library.add("AI", self.events, "ai")
            self.status.text = fa(f"ذخیره شد: {name}")
