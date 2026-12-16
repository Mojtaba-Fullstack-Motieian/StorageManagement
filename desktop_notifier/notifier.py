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
from tkinter import messagebox, ttk
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener
import winreg
import winsound


APP_DIR = Path(os.environ["LOCALAPPDATA"]) / "WarehouseNotifier"
CONFIG = APP_DIR / "session.dat"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "WarehouseNotifier"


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
        self.save()

    def save(self):
        cookies = [{name: getattr(cookie, name) for name in ("version", "name", "value", "port", "port_specified", "domain", "domain_specified", "domain_initial_dot", "path", "path_specified", "secure", "expires", "discard", "comment", "comment_url", "rfc2109")} | {"rest": cookie._rest} for cookie in self.jar]
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG.write_bytes(protect(json.dumps({"url": self.url, "cookies": cookies}).encode("utf-8")))

    def load(self):
        data = json.loads(protect(CONFIG.read_bytes(), decrypt=True).decode("utf-8"))
        self.url = normalize_url(data["url"])
        for cookie in data["cookies"]:
            self.jar.set_cookie(http.cookiejar.Cookie(**cookie))
        session = self.request("/desktop-api/session/")
        self.csrf = session["csrf_token"]
        if not session["authenticated"]:
            raise ValueError("نشست ورود منقضی شده است؛ دوباره وارد شوید.")


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("اعلان‌های انبار")
        self.root.geometry("430x270")
        self.root.protocol("WM_DELETE_WINDOW", self.root.iconify)
        self.client = Client()
        self.events = queue.Queue()
        self.commands = queue.Queue()
        self.pending = {}
        self.seen = set()
        self.popup = None
        self.busy = False
        self.server = tk.StringVar()
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.status = tk.StringVar(value="برای اتصال وارد شوید.")
        self.startup = tk.BooleanVar(value=True)
        frame = ttk.Frame(self.root, padding=12)
        frame.pack(fill="both", expand=True)
        for label, variable, show in (("آدرس سرور یا IP", self.server, ""), ("نام کاربری", self.username, ""), ("گذرواژه", self.password, "*")):
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=label, width=19, anchor="e").pack(side="right")
            ttk.Entry(row, textvariable=variable, show=show).pack(side="right", fill="x", expand=True)
        ttk.Checkbutton(frame, text="اجرای خودکار هنگام ورود به ویندوز", variable=self.startup, command=self.set_startup).pack(anchor="e", pady=5)
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="ورود و اتصال", command=self.connect).pack(side="right", padx=3)
        ttk.Button(buttons, text="خروج از حساب", command=self.signout).pack(side="right", padx=3)
        ttk.Button(buttons, text="بستن برنامه", command=self.root.destroy).pack(side="left")
        ttk.Label(frame, textvariable=self.status, wraplength=390).pack(pady=10)
        threading.Thread(target=self.worker, daemon=True).start()
        self.root.after(200, self.drain)
        self.commands.put(("restore",))
        if "--background" in sys.argv:
            self.root.iconify()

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
        self.commands.put(("logout",))

    def worker(self):
        connected = False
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
                        self.client.login(*command[1:])
                        connected = True
                        self.events.put(("connected", self.client.url))
                        next_poll = 0
                    elif action == "restore" and CONFIG.exists():
                        self.client.load()
                        connected = True
                        self.events.put(("connected", self.client.url))
                    elif action == "logout":
                        if connected:
                            self.client.request("/desktop-api/session/", "DELETE")
                        CONFIG.unlink(missing_ok=True)
                        connected = False
                        self.events.put(("logged_out",))
                    elif action == "ack" and connected:
                        self.client.request(f"/desktop-api/notifications/{command[1]}/acknowledge/", "POST", {})
                        self.events.put(("ack", command[1]))
                if connected and time.monotonic() >= next_poll:
                    rows = self.client.request("/desktop-api/notifications/")["notifications"]
                    self.events.put(("rows", rows))
                    next_poll = time.monotonic() + 10
            except Exception as exc:
                if isinstance(exc, HTTPError) and exc.code == 401:
                    connected = False
                    self.events.put(("error", "ورود منقضی شده یا نام کاربری و گذرواژه نادرست است."))
                else:
                    self.events.put(("error", f"خطای ارتباط با سرور: {exc}"))
                next_poll = time.monotonic() + 10

    def drain(self):
        while not self.events.empty():
            event = self.events.get_nowait()
            if event[0] == "connected":
                self.busy = False
                self.pending.clear()
                self.seen.clear()
                if self.popup:
                    self.popup.destroy()
                    self.popup = None
                self.server.set(event[1])
                self.status.set("متصل؛ اعلان‌ها هر ۱۰ ثانیه بررسی می‌شوند.")
                self.set_startup()
            elif event[0] == "error":
                self.busy = False
                self.status.set(event[1])
                self.root.deiconify()
                if self.popup:
                    self.popup.lift()
            elif event[0] == "logged_out":
                self.pending.clear()
                self.seen.clear()
                if self.popup:
                    self.popup.destroy()
                    self.popup = None
                self.status.set("از حساب خارج شدید.")
            elif event[0] == "rows":
                for row in event[1]:
                    self.pending[row["id"]] = row
                    if row["id"] not in self.seen:
                        self.seen.add(row["id"])
                        threading.Thread(target=self.sound, daemon=True).start()
                self.show_next()
            elif event[0] == "ack":
                self.pending.pop(event[1], None)
                if self.popup:
                    self.popup.destroy()
                    self.popup = None
                self.show_next()
        self.root.after(200, self.drain)

    @staticmethod
    def sound():
        for _ in range(3):
            winsound.Beep(880, 700)
            time.sleep(0.3)

    def show_next(self):
        if self.popup or not self.pending:
            return
        row = next(iter(self.pending.values()))
        self.popup = tk.Toplevel(self.root)
        self.popup.title("اعلان جدید انبار")
        self.popup.attributes("-topmost", True)
        self.popup.protocol("WM_DELETE_WINDOW", lambda: None)
        self.popup.geometry("380x170")
        ttk.Label(self.popup, text=f"{row['message']}\n{row['record']}", wraplength=340, justify="center").pack(expand=True, padx=15, pady=15)
        ttk.Button(self.popup, text="تأیید دریافت (Acknowledge)", command=lambda: self.commands.put(("ack", row["id"]))).pack(pady=10)
        self.popup.lift()


if __name__ == "__main__":
    App().root.mainloop()
