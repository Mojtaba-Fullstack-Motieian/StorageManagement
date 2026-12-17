import ctypes
import http.cookiejar
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener
import winreg
import winsound

import pystray
from PIL import Image, ImageDraw


APP_DIR = Path(os.environ["LOCALAPPDATA"]) / "WarehouseNotifier"
CONFIG = APP_DIR / "session.dat"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "WarehouseNotifier"
FONT_FAMILY = "Vazirmatn"
COLORS = {
    "background": "#eef2f8",
    "surface": "#ffffff",
    "ink": "#18253c",
    "muted": "#68758a",
    "border": "#d8e0ec",
    "primary": "#285cd8",
    "primary_hover": "#1e4bbb",
    "secondary": "#eaf0ff",
    "secondary_hover": "#dae5ff",
    "danger": "#fff0f1",
    "danger_hover": "#ffe1e4",
    "danger_text": "#b33a4d",
}


def load_fonts():
    resource_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for name in ("Vazirmatn-Regular.ttf", "Vazirmatn-Bold.ttf"):
        font_path = resource_dir / "fonts" / name
        if font_path.is_file():
            ctypes.windll.gdi32.AddFontResourceExW(str(font_path), 0x10, None)


def rounded_rectangle(canvas, x1, y1, x2, y2, radius, **options):
    return canvas.create_polygon(
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
        smooth=True, splinesteps=24, **options,
    )


def enable_clipboard(entry):
    def edit(action):
        try:
            if action == "select":
                entry.selection_range(0, tk.END)
                entry.icursor(tk.END)
            elif action in ("copy", "cut"):
                selected = entry.selection_get()
                entry.clipboard_clear()
                entry.clipboard_append(selected)
                if action == "cut":
                    entry.delete(tk.SEL_FIRST, tk.SEL_LAST)
            else:
                value = entry.clipboard_get()
                if entry.selection_present():
                    entry.delete(tk.SEL_FIRST, tk.SEL_LAST)
                entry.insert(tk.INSERT, value)
        except tk.TclError:
            pass

    def shortcut(event):
        action = {65: "select", 67: "copy", 86: "paste", 88: "cut"}.get(event.keycode)
        if action:
            edit(action)
            return "break"

    menu = tk.Menu(entry, tearoff=False, font=(FONT_FAMILY, 10))
    for label, action in (("چسباندن", "paste"), ("کپی", "copy"), ("برش", "cut"), ("انتخاب همه", "select")):
        menu.add_command(label=label, command=lambda selected=action: edit(selected))

    def show_menu(event):
        entry.focus_set()
        menu.tk_popup(event.x_root, event.y_root)
        menu.grab_release()
        return "break"

    entry.bind("<Control-KeyPress>", shortcut)
    entry.bind("<Button-3>", show_menu)


class RoundedEntry(tk.Canvas):
    def __init__(self, parent, variable, show=""):
        super().__init__(parent, height=43, background=COLORS["surface"], highlightthickness=0, bd=0)
        self.entry = tk.Entry(
            self, textvariable=variable, show=show, relief="flat", bd=0,
            font=(FONT_FAMILY, 11), background=COLORS["surface"], foreground=COLORS["ink"],
            insertbackground=COLORS["primary"], selectbackground=COLORS["primary"],
        )
        self.window = self.create_window(14, 21, window=self.entry, anchor="w")
        self.bind("<Configure>", self.redraw)
        self.entry.bind("<FocusIn>", self.redraw)
        self.entry.bind("<FocusOut>", self.redraw)
        enable_clipboard(self.entry)

    def redraw(self, event=None):
        width = self.winfo_width()
        self.delete("outline")
        border = COLORS["primary"] if self.entry.focus_get() == self.entry else COLORS["border"]
        rounded_rectangle(self, 1, 1, width - 1, 42, 10, fill=COLORS["surface"], outline=border, width=1.5, tags="outline")
        self.tag_lower("outline")
        self.itemconfigure(self.window, width=max(1, width - 28))


class RoundedButton(tk.Canvas):
    def __init__(self, parent, text, command, color, hover, foreground, width=130):
        super().__init__(parent, width=width, height=42, background=COLORS["surface"], highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
        self.text = text
        self.command = command
        self.color = color
        self.hover = hover
        self.foreground = foreground
        self.active = False
        self.bind("<Configure>", self.redraw)
        self.bind("<Enter>", lambda event: self.set_active(True))
        self.bind("<Leave>", lambda event: self.set_active(False))
        self.bind("<Button-1>", lambda event: self.command())
        self.bind("<Return>", lambda event: self.command())
        self.bind("<space>", lambda event: self.command())

    def set_active(self, active):
        self.active = active
        self.redraw()

    def redraw(self, event=None):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        rounded_rectangle(self, 1, 1, width - 1, height - 1, 10, fill=self.hover if self.active else self.color, outline="")
        self.create_text(width / 2, height / 2, text=self.text, fill=self.foreground, font=(FONT_FAMILY, 10, "bold"))


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_byte))]


def protect(data, decrypt=False):
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    output = Blob()
    crypt = ctypes.windll.crypt32
    if decrypt:
        result = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output))
    else:
        result = crypt.CryptProtectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output))
    if not result:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree(output.data)


def autostart(enabled):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            if getattr(sys, "frozen", False):
                command = subprocess.list2cmdline([sys.executable, "--background"])
            else:
                pythonw = str(Path(sys.executable).with_name("pythonw.exe"))
                command = subprocess.list2cmdline([pythonw, str(Path(__file__).resolve()), "--background"])
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


def normalize_url(value):
    value = value.strip().rstrip("/")
    if "://" not in value:
        value = "http://" + value
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("آدرس سرور معتبر نیست.")
    return value


class Client:
    def __init__(self):
        self.url = ""
        self.credentials = None
        self.jar = http.cookiejar.CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def request(self, path, method="GET", data=None):
        headers = {"Accept": "application/json"}
        payload = None
        if data is not None:
            payload = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if method != "GET":
            headers["X-CSRFToken"] = self.csrf
            headers["Referer"] = self.url + "/"
        req = Request(self.url + path, data=payload, headers=headers, method=method)
        with self.opener.open(req, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))

    def login(self, url, username, password):
        self.url = normalize_url(url)
        self.jar.clear()
        self.csrf = self.request("/desktop-api/session/")["csrf_token"]
        self.csrf = self.request("/desktop-api/session/", "POST", {"username": username, "password": password})["csrf_token"]
        self.credentials = {"username": username, "password": password}
        self.save()

    def save(self):
        cookies = [{name: getattr(cookie, name) for name in ("version", "name", "value", "port", "port_specified", "domain", "domain_specified", "domain_initial_dot", "path", "path_specified", "secure", "expires", "discard", "comment", "comment_url", "rfc2109")} | {"rest": cookie._rest} for cookie in self.jar]
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG.write_bytes(protect(json.dumps({"url": self.url, "cookies": cookies, "credentials": self.credentials}).encode("utf-8")))

    def load(self):
        data = json.loads(protect(CONFIG.read_bytes(), decrypt=True).decode("utf-8"))
        self.url = normalize_url(data["url"])
        self.credentials = data.get("credentials")
        if not self.credentials:
            raise ValueError("برای فعال‌شدن ورود خودکار، یک بار دوباره با نام کاربری و گذرواژه وارد شوید.")
        self.jar.clear()
        for cookie in data["cookies"]:
            self.jar.set_cookie(http.cookiejar.Cookie(**cookie))
        session = self.request("/desktop-api/session/")
        self.csrf = session["csrf_token"]
        if not session["authenticated"]:
            self.reauthenticate()

    def reauthenticate(self):
        if not self.credentials:
            raise ValueError("نشست ورود منقضی شده است؛ برای فعال‌شدن ورود خودکار دوباره وارد شوید.")
        self.login(self.url, self.credentials["username"], self.credentials["password"])


class App:
    def __init__(self):
        load_fonts()
        self.root = tk.Tk()
        self.root.title("اعلان‌های انبار")
        self.root.geometry("500x690")
        self.root.minsize(460, 660)
        self.root.configure(background=COLORS["background"])
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)
        self.client = Client()
        self.events = queue.Queue()
        self.commands = queue.Queue()
        self.pending = {}
        self.observed = set()
        self.pending_count = 0
        self.current_id = None
        self.ack_in_flight = False
        self.received_first_batch = False
        self.paused_until = 0
        self.sound_blocked = threading.Event()
        self.popup = None
        self.busy = False
        self.connected = False
        self.sounds = queue.Queue()
        self.server = tk.StringVar()
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.status = tk.StringVar(value="برای اتصال وارد شوید.")
        self.connection_title = tk.StringVar(value="به سامانه متصل هستید")
        self.startup = tk.BooleanVar(value=True)
        self.muted = tk.BooleanVar(value=False)
        self.pause_minutes = tk.StringVar(value="15")
        self.pause_status = tk.StringVar(value="اعلان‌ها فعال هستند.")
        self.popup_count = tk.StringVar()
        self.popup_message = tk.StringVar()
        self.login_page = tk.Frame(self.root, background=COLORS["background"])
        self.login_page.pack(fill="both", expand=True)
        header = tk.Frame(self.login_page, background=COLORS["background"])
        header.pack(fill="x", padx=32, pady=(25, 17))
        tk.Label(header, text="اعلان‌های انبار", font=(FONT_FAMILY, 20, "bold"), foreground=COLORS["ink"], background=COLORS["background"], anchor="e").pack(fill="x")
        tk.Label(header, text="اتصال به حساب کاربری و دریافت اعلان‌ها", font=(FONT_FAMILY, 10), foreground=COLORS["muted"], background=COLORS["background"], anchor="e").pack(fill="x", pady=(3, 0))
        frame = tk.Frame(self.login_page, background=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        frame.pack(fill="both", expand=True, padx=28, pady=(0, 26))
        content = tk.Frame(frame, background=COLORS["surface"])
        content.pack(fill="both", expand=True, padx=23, pady=19)
        for label, variable, show in (("آدرس سرور یا IP", self.server, ""), ("نام کاربری", self.username, ""), ("گذرواژه", self.password, "*")):
            tk.Label(content, text=label, font=(FONT_FAMILY, 10, "bold"), foreground=COLORS["ink"], background=COLORS["surface"], anchor="e").pack(fill="x", pady=(3, 4))
            RoundedEntry(content, variable, show).pack(fill="x", pady=(0, 10))
        tk.Checkbutton(content, text="اجرای خودکار هنگام ورود به ویندوز", variable=self.startup, command=self.set_startup, background=COLORS["surface"], activebackground=COLORS["surface"], foreground=COLORS["ink"], selectcolor=COLORS["surface"], font=(FONT_FAMILY, 10), anchor="e").pack(fill="x", pady=(2, 13))
        RoundedButton(content, "ورود و اتصال", self.connect, COLORS["primary"], COLORS["primary_hover"], "#ffffff").pack(fill="x", pady=(0, 9))
        buttons = tk.Frame(content, background=COLORS["surface"])
        buttons.pack(fill="x")
        buttons.columnconfigure((0, 1), weight=1, uniform="button")
        RoundedButton(buttons, "بستن برنامه", self.quit, COLORS["danger"], COLORS["danger_hover"], COLORS["danger_text"]).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        RoundedButton(buttons, "پنهان کردن", self.hide_window, COLORS["secondary"], COLORS["secondary_hover"], COLORS["primary"]).grid(row=0, column=1, sticky="ew", padx=(5, 0))
        tk.Label(content, textvariable=self.status, wraplength=390, justify="right", anchor="e", font=(FONT_FAMILY, 9), foreground=COLORS["muted"], background=COLORS["surface"]).pack(fill="x", pady=(13, 0))
        self.connected_page = tk.Frame(self.root, background=COLORS["background"])
        connected_card = tk.Frame(self.connected_page, background=COLORS["surface"], highlightbackground=COLORS["border"], highlightthickness=1)
        connected_card.pack(fill="both", expand=True, padx=28, pady=28)
        connected_content = tk.Frame(connected_card, background=COLORS["surface"])
        connected_content.pack(fill="both", expand=True, padx=24, pady=26)
        tk.Label(connected_content, text="✓", font=(FONT_FAMILY, 36, "bold"), foreground="#16835d", background=COLORS["surface"]).pack(pady=(5, 0))
        tk.Label(connected_content, textvariable=self.connection_title, font=(FONT_FAMILY, 18, "bold"), foreground=COLORS["ink"], background=COLORS["surface"]).pack(pady=(0, 8))
        tk.Label(connected_content, text="اعلان‌های شما به‌صورت خودکار بررسی می‌شوند.", font=(FONT_FAMILY, 10), foreground=COLORS["muted"], background=COLORS["surface"], wraplength=360).pack(pady=(0, 14))
        tk.Label(connected_content, textvariable=self.server, font=(FONT_FAMILY, 10), foreground=COLORS["primary"], background=COLORS["surface"], wraplength=360).pack()
        tk.Label(connected_content, textvariable=self.status, font=(FONT_FAMILY, 10), foreground=COLORS["muted"], background=COLORS["surface"], wraplength=360, justify="center").pack(pady=(12, 0))
        tk.Checkbutton(connected_content, text="اجرای خودکار هنگام ورود به ویندوز", variable=self.startup, command=self.set_startup, background=COLORS["surface"], activebackground=COLORS["surface"], foreground=COLORS["ink"], selectcolor=COLORS["surface"], font=(FONT_FAMILY, 10)).pack(pady=(8, 0))
        tk.Checkbutton(connected_content, text="بی‌صدا کردن اعلان‌ها", variable=self.muted, command=self.update_sound_block, background=COLORS["surface"], activebackground=COLORS["surface"], foreground=COLORS["ink"], selectcolor=COLORS["surface"], font=(FONT_FAMILY, 10)).pack(pady=(0, 5))
        pause_row = tk.Frame(connected_content, background=COLORS["surface"])
        pause_row.pack(fill="x")
        RoundedButton(pause_row, "توقف موقت", self.pause_notifications, COLORS["secondary"], COLORS["secondary_hover"], COLORS["primary"], width=120).pack(side="left")
        tk.Button(pause_row, text="فعال‌سازی", command=self.resume_notifications, relief="flat", cursor="hand2", foreground=COLORS["primary"], background=COLORS["surface"], font=(FONT_FAMILY, 9)).pack(side="left", padx=4)
        tk.Label(pause_row, text="دقیقه (حداکثر ۶۰)", font=(FONT_FAMILY, 9), background=COLORS["surface"], foreground=COLORS["ink"]).pack(side="right")
        tk.Spinbox(pause_row, from_=1, to=60, textvariable=self.pause_minutes, width=4, font=(FONT_FAMILY, 10)).pack(side="right", padx=6)
        tk.Label(connected_content, textvariable=self.pause_status, font=(FONT_FAMILY, 9), foreground=COLORS["muted"], background=COLORS["surface"]).pack(pady=(4, 8))
        RoundedButton(connected_content, "پنهان کردن در کنار ساعت", self.hide_window, COLORS["primary"], COLORS["primary_hover"], "#ffffff").pack(fill="x", pady=(0, 10))
        RoundedButton(connected_content, "خروج از حساب", self.signout, COLORS["danger"], COLORS["danger_hover"], COLORS["danger_text"]).pack(fill="x", pady=(0, 10))
        RoundedButton(connected_content, "بستن کامل برنامه", self.quit, COLORS["secondary"], COLORS["secondary_hover"], COLORS["primary"]).pack(fill="x")
        self.tray = self.create_tray()
        self.tray.run_detached()
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.sound_worker, daemon=True).start()
        self.root.after(200, self.drain)
        self.commands.put(("restore",))
        if "--background" in sys.argv:
            self.hide_window()

    def create_tray(self):
        icon_image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        drawing = ImageDraw.Draw(icon_image)
        drawing.rounded_rectangle((2, 2, 62, 62), radius=15, fill="#285cd8")
        drawing.polygon(((18, 44), (21, 38), (21, 27), (24, 19), (29, 16), (29, 12), (35, 12), (35, 16), (40, 19), (43, 27), (43, 38), (46, 44)), fill="white")
        drawing.ellipse((28, 46, 36, 54), fill="white")
        menu = pystray.Menu(
            pystray.MenuItem("نمایش برنامه", lambda icon, item: self.events.put(("show_window",)), default=True),
            pystray.MenuItem("بستن کامل برنامه", lambda icon, item: self.events.put(("quit",))),
        )
        return pystray.Icon("WarehouseNotifier", icon_image, "اعلان‌های انبار", menu)

    def hide_window(self):
        self.root.withdraw()

    def quit(self):
        if self.popup:
            self.popup.lift()
            return
        self.tray.stop()
        self.root.destroy()

    def show_page(self, connected):
        self.connected = connected
        self.login_page.pack_forget()
        self.connected_page.pack_forget()
        (self.connected_page if connected else self.login_page).pack(fill="both", expand=True)

    def sound_worker(self):
        while True:
            self.sounds.get()
            try:
                if not self.sound_blocked.is_set():
                    self.sound()
            except RuntimeError:
                pass

    def update_sound_block(self):
        if self.muted.get() or time.monotonic() < self.paused_until:
            self.sound_blocked.set()
        else:
            self.sound_blocked.clear()

    def pause_notifications(self):
        try:
            minutes = int(self.pause_minutes.get())
            if not 1 <= minutes <= 60:
                raise ValueError
        except ValueError:
            messagebox.showerror("زمان نامعتبر", "زمان توقف باید بین ۱ تا ۶۰ دقیقه باشد.")
            return
        self.paused_until = time.monotonic() + minutes * 60
        self.update_sound_block()
        self.update_pause()

    def update_pause(self):
        remaining = max(0, int(self.paused_until - time.monotonic() + 0.999))
        if remaining:
            self.pause_status.set(f"توقف اعلان‌های جدید: {remaining // 60:02d}:{remaining % 60:02d}")
        elif self.paused_until:
            self.paused_until = 0
            self.pause_status.set("اعلان‌ها فعال هستند.")
            self.update_sound_block()
            if self.pending and not self.popup:
                self.show_next()
                if not self.sound_blocked.is_set():
                    self.sounds.put(None)

    def resume_notifications(self):
        if self.paused_until:
            self.paused_until = time.monotonic() - 1
            self.update_pause()

    def set_startup(self):
        try:
            autostart(self.startup.get())
        except OSError as exc:
            messagebox.showerror("خطا", str(exc))

    def connect(self):
        if not self.busy:
            self.busy = True
            self.status.set("در حال اتصال...")
            self.commands.put(("login", self.server.get(), self.username.get(), self.password.get()))
            self.password.set("")

    def signout(self):
        if self.popup:
            self.popup.lift()
            return
        self.commands.put(("logout",))

    def worker(self):
        connected = False
        restoring = False
        last_notification_id = None
        next_poll = 0
        while True:
            try:
                command = self.commands.get(timeout=1)
            except queue.Empty:
                command = None
            try:
                if command:
                    action = command[0]
                    if action == "login":
                        connected = False
                        restoring = False
                        last_notification_id = None
                        self.client.login(*command[1:])
                        connected = True
                        self.events.put(("connected", self.client.url))
                        next_poll = 0
                    elif action == "restore" and CONFIG.exists():
                        restoring = True
                        next_poll = 0
                    elif action == "logout":
                        if connected:
                            try:
                                self.client.request("/desktop-api/session/", "DELETE")
                            except Exception:
                                pass
                        CONFIG.unlink(missing_ok=True)
                        connected = False
                        restoring = False
                        self.client.credentials = None
                        last_notification_id = None
                        self.events.put(("logged_out",))
                    elif action == "ack":
                        if not connected:
                            raise ConnectionError("server unavailable")
                        self.client.request(f"/desktop-api/notifications/{command[1]}/acknowledge/", "POST", {})
                        self.events.put(("ack", command[1]))
                        next_poll = 0
                if time.monotonic() >= next_poll and restoring:
                    self.client.load()
                    connected = True
                    restoring = False
                    self.events.put(("connected", self.client.url))
                if connected and time.monotonic() >= next_poll:
                    path = "/desktop-api/notifications/"
                    if last_notification_id is not None:
                        path += f"?after_id={last_notification_id}"
                    try:
                        result = self.client.request(path)
                    except HTTPError as exc:
                        if exc.code != 401:
                            raise
                        self.client.reauthenticate()
                        result = self.client.request(path)
                    latest_id = result.get("latest_id")
                    if latest_id is not None:
                        last_notification_id = max(last_notification_id or 0, latest_id)
                    elif last_notification_id is None and "latest_id" in result:
                        last_notification_id = 0
                    self.events.put(("rows", result["notifications"], result.get("count", len(result["notifications"])), result.get("new_count")))
                    next_poll = time.monotonic() + 10
            except Exception as exc:
                if isinstance(exc, HTTPError) and exc.code == 401:
                    connected = False
                    restoring = False
                    self.events.put(("error", "ورود منقضی شده یا نام کاربری و گذرواژه نادرست است.", True))
                elif isinstance(exc, HTTPError) and exc.code == 404:
                    self.events.put(("error", "مسیر اعلان در سرور پیدا نشد. نسخهٔ جدید سایت را نصب و سرور را مجدداً راه‌اندازی کنید و آدرس را بررسی کنید."))
                elif isinstance(exc, ValueError):
                    connected = False
                    restoring = False
                    self.events.put(("error", str(exc), True))
                else:
                    self.events.put(("error", "سرور در دسترس نیست؛ تلاش برای اتصال دوباره ادامه دارد."))
                next_poll = time.monotonic() + 10

    def drain(self):
        while not self.events.empty():
            event = self.events.get_nowait()
            if event[0] == "connected":
                self.busy = False
                self.pending.clear()
                self.observed.clear()
                self.received_first_batch = False
                self.pending_count = 0
                self.server.set(event[1])
                self.status.set("متصل؛ اعلان‌ها هر ۱۰ ثانیه بررسی می‌شوند.")
                self.connection_title.set("به سامانه متصل هستید")
                self.show_page(True)
                self.set_startup()
            elif event[0] == "error":
                self.busy = False
                self.ack_in_flight = False
                self.status.set(event[1])
                if self.connected:
                    self.connection_title.set("ارتباط با سرور برقرار نیست")
                if len(event) > 2 and event[2]:
                    self.show_page(False)
                if not self.connected:
                    self.root.deiconify()
                if self.popup:
                    self.popup.lift()
            elif event[0] == "logged_out":
                self.pending.clear()
                self.observed.clear()
                self.pending_count = 0
                self.received_first_batch = False
                self.status.set("از حساب خارج شدید.")
                self.show_page(False)
            elif event[0] == "rows":
                self.connection_title.set("به سامانه متصل هستید")
                self.status.set("متصل؛ اعلان‌ها هر ۱۰ ثانیه بررسی می‌شوند.")
                incoming = {row["id"]: row for row in event[1]}
                new_ids = set(incoming) - self.observed
                self.observed.update(incoming)
                self.pending = incoming
                self.pending_count = event[2]
                incoming_count = event[3] if len(event) > 3 and event[3] is not None else len(new_ids)
                if incoming_count and not self.sound_blocked.is_set():
                    sound_count = incoming_count if self.received_first_batch else 1
                    for _ in range(sound_count):
                        self.sounds.put(None)
                self.received_first_batch = True
                if self.current_id not in self.pending:
                    self.current_id = None
                if not self.pending and self.popup:
                    self.popup.destroy()
                    self.popup = None
                self.show_next()
            elif event[0] == "ack":
                self.ack_in_flight = False
                self.pending.pop(event[1], None)
                self.pending_count = max(0, self.pending_count - 1)
                self.current_id = None
                if self.popup and (not self.pending_count or time.monotonic() < self.paused_until):
                    self.popup.destroy()
                    self.popup = None
                elif self.popup and not self.pending:
                    self.popup_count.set(f"{self.pending_count} اعلان در انتظار تأیید")
                    self.popup_message.set("در حال دریافت اعلان بعدی...")
                self.show_next()
            elif event[0] == "show_window":
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            elif event[0] == "quit":
                if not self.popup:
                    self.quit()
                    return
                self.popup.lift()
        self.update_pause()
        self.root.after(200, self.drain)

    def sound(self):
        for _ in range(3):
            if self.sound_blocked.is_set():
                return
            winsound.Beep(880, 700)
            time.sleep(0.3)

    def show_next(self):
        if not self.pending:
            return
        if not self.popup and time.monotonic() < self.paused_until:
            return
        if self.current_id not in self.pending:
            self.current_id = next(iter(self.pending))
        row = self.pending[self.current_id]
        self.popup_count.set(f"{self.pending_count} اعلان در انتظار تأیید")
        self.popup_message.set(f"{row['message']}\n{row['record']}")
        if not self.popup:
            self.popup = tk.Toplevel(self.root)
            self.popup.title("اعلان جدید انبار")
            self.popup.overrideredirect(True)
            self.popup.attributes("-topmost", True)
            self.popup.geometry("410x240")
            self.popup.configure(background=COLORS["surface"], highlightbackground=COLORS["primary"], highlightthickness=1)
            tk.Label(self.popup, textvariable=self.popup_count, foreground=COLORS["primary"], background=COLORS["surface"], font=(FONT_FAMILY, 13, "bold")).pack(pady=(19, 0))
            tk.Label(self.popup, textvariable=self.popup_message, wraplength=360, justify="center", foreground=COLORS["ink"], background=COLORS["surface"], font=(FONT_FAMILY, 11)).pack(expand=True, padx=20, pady=8)
            RoundedButton(self.popup, "تأیید دریافت (Acknowledge)", self.acknowledge, COLORS["primary"], COLORS["primary_hover"], "#ffffff", width=240).pack(pady=(0, 18))
        self.popup.lift()

    def acknowledge(self):
        if self.current_id is not None and not self.ack_in_flight:
            self.ack_in_flight = True
            self.commands.put(("ack", self.current_id))


if __name__ == "__main__":
    App().root.mainloop()
