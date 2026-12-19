#!/usr/bin/env python3
"""مدیریت گرافیکی سرور انبار شرکت (راه‌اندازی، توقف، اتواستارت و نصب آیکون دسکتاپ).

اجرای گرافیکی:
    .venv/bin/python warehouse_server_manager.py

نصب آیکون روی دسکتاپ و منوی برنامه‌ها:
    .venv/bin/python warehouse_server_manager.py --install

اجرای خودکار بدون پنجره (برای Autostart):
    .venv/bin/python warehouse_server_manager.py --start-headless
"""
from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VENV_PYTHON = BASE_DIR / ".venv" / "bin" / "python"
VENV_GUNICORN = BASE_DIR / ".venv" / "bin" / "gunicorn"
PID_FILE = BASE_DIR / ".warehouse_server.pid"
BALE_PID_FILE = BASE_DIR / ".warehouse_bale_bot.pid"
LOG_FILE = BASE_DIR / "server.out.log"
ERR_FILE = BASE_DIR / "server.err.log"
ENV_FILE = BASE_DIR / ".env"
PGDATA_DIR = Path.home() / ".local" / "share" / "warehouse_pgdata"

SERVER_PORT = 8011
APP_ID = "warehouse-server"
APP_TITLE = "مدیریت سرور انبار شرکت"

DESKTOP_FILE = Path.home() / "Desktop" / f"{APP_ID}.desktop"
APPLICATIONS_FILE = (
    Path.home() / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
)
AUTOSTART_FILE = Path.home() / ".config" / "autostart" / f"{APP_ID}.desktop"


def get_python_executable() -> str:
    if VENV_PYTHON.exists():
        return str(VENV_PYTHON)
    return sys.executable


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def ensure_allowed_host(ip: str) -> None:
    if not ip:
        return
    existing = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    lines = existing.splitlines()
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.strip().startswith("DJANGO_ALLOWED_HOSTS="):
            _, val = line.split("=", 1)
            hosts = [h.strip() for h in val.split(",") if h.strip()]
            for required in ("localhost", "127.0.0.1", ip):
                if required not in hosts:
                    hosts.append(required)
            new_lines.append("DJANGO_ALLOWED_HOSTS=" + ",".join(hosts))
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        hosts = ["localhost", "127.0.0.1"]
        if ip not in hosts:
            hosts.append(ip)
        new_lines.insert(0, "DJANGO_ALLOWED_HOSTS=" + ",".join(hosts))
    ENV_FILE.write_text("\n".join(new_lines).strip() + "\n", encoding="utf-8")


def read_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None


def is_process_running(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_server_running() -> bool:
    pid = read_pid()
    if is_process_running(pid):
        return True
    try:
        with socket.create_connection(("127.0.0.1", SERVER_PORT), timeout=0.5):
            return True
    except OSError:
        return False


def uses_system_postgres() -> bool:
    if not ENV_FILE.exists():
        return False
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("DATABASE_URL=") and ":5432/" in line:
            return True
    return False


def start_server(log_fn=print) -> tuple[bool, str]:
    py = get_python_executable()
    lan_ip = get_lan_ip()
    ensure_allowed_host(lan_ip)

    if is_server_running():
        msg = f"سرور از قبل در حال اجرا است: http://{lan_ip}:{SERVER_PORT}"
        log_fn(msg)
        return True, msg

    if uses_system_postgres():
        log_fn("۱. در حال بررسی اتصال به PostgreSQL سیستمی...")
        try:
            with socket.create_connection(("127.0.0.1", 5432), timeout=2):
                pass
        except OSError as exc:
            log_fn(f"خطا: سرویس PostgreSQL سیستمی در دسترس نیست:\n{exc}")
            return False, "سرویس PostgreSQL سیستمی در حال اجرا نیست"
    else:
        log_fn("۱. در حال راه‌اندازی پایگاه‌داده PostgreSQL محلی...")
        pg_res = subprocess.run(
            [
                py,
                str(BASE_DIR / "scripts" / "dev_postgres.py"),
                "--pgdata",
                str(PGDATA_DIR),
                "start",
                "--write-env",
            ],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
        )
        if pg_res.returncode != 0:
            err = (pg_res.stderr or pg_res.stdout).strip()
            log_fn(f"خطا در راه‌اندازی پایگاه‌داده:\n{err}")
            return False, "خطا در راه‌اندازی پایگاه‌داده (جزئیات در گزارش)"

    log_fn("۲. در حال بررسی مایگریشن‌ها و فایل‌های استاتیک...")
    subprocess.run(
        [py, str(BASE_DIR / "manage.py"), "migrate", "--noinput"],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [py, str(BASE_DIR / "manage.py"), "collectstatic", "--noinput"],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
    )

    log_fn(f"۳. در حال راه‌اندازی وب‌سرور روی پورت {SERVER_PORT}...")
    if VENV_GUNICORN.exists():
        cmd = [
            str(VENV_GUNICORN),
            "config.wsgi:application",
            "--bind",
            f"0.0.0.0:{SERVER_PORT}",
            "--workers",
            "3",
            "--threads",
            "2",
            "--timeout",
            "120",
            "--pid",
            str(PID_FILE),
            "--daemon",
            "--access-logfile",
            str(LOG_FILE),
            "--error-logfile",
            str(ERR_FILE),
        ]
        res = subprocess.run(cmd, cwd=str(BASE_DIR), capture_output=True, text=True)
        if res.returncode != 0:
            err = (res.stderr or res.stdout).strip()
            log_fn(f"خطا در اجرای Gunicorn:\n{err}")
            return False, "خطا در اجرای وب‌سرور"
    else:
        with LOG_FILE.open("ab") as out_f, ERR_FILE.open("ab") as err_f:
            proc = subprocess.Popen(
                [
                    py,
                    str(BASE_DIR / "manage.py"),
                    "runserver",
                    f"0.0.0.0:{SERVER_PORT}",
                    "--noreload",
                ],
                cwd=str(BASE_DIR),
                stdout=out_f,
                stderr=err_f,
                start_new_session=True,
            )
            PID_FILE.write_text(str(proc.pid), encoding="utf-8")

    for _ in range(20):
        if is_server_running():
            # راه‌اندازی ربات پاسخگوی بله در پس‌زمینه
            bale_proc = subprocess.Popen(
                [py, str(BASE_DIR / "manage.py"), "run_bale_bot"],
                cwd=str(BASE_DIR),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            BALE_PID_FILE.write_text(str(bale_proc.pid), encoding="utf-8")
            msg = f"سرور با موفقیت راه‌اندازی شد: http://{lan_ip}:{SERVER_PORT}"
            log_fn(msg)
            return True, msg
        time.sleep(0.3)

    log_fn("سرور شروع شد اما پورت هنوز پاسخ نداد. فایل server.err.log را بررسی کنید.")
    return False, "پاسخ از سرور دریافت نشد"


def stop_server(log_fn=print) -> tuple[bool, str]:
    py = get_python_executable()
    pid = read_pid()
    if is_process_running(pid):
        log_fn(f"۱. در حال توقف وب‌سرور (PID={pid})...")
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(15):
                if not is_process_running(pid):
                    break
                time.sleep(0.2)
            if is_process_running(pid):
                os.kill(pid, signal.SIGKILL)
        except OSError as exc:
            log_fn(f"هشدار هنگام توقف وب‌سرور: {exc}")
    if PID_FILE.exists():
        try:
            PID_FILE.unlink()
        except OSError:
            pass

    if BALE_PID_FILE.exists():
        try:
            bale_pid = int(BALE_PID_FILE.read_text(encoding="utf-8").strip())
            if is_process_running(bale_pid):
                os.kill(bale_pid, signal.SIGTERM)
            BALE_PID_FILE.unlink()
        except (ValueError, OSError):
            pass

    if not uses_system_postgres():
        log_fn("۲. در حال توقف پایگاه‌داده PostgreSQL محلی...")
        pg_res = subprocess.run(
            [
                py,
                str(BASE_DIR / "scripts" / "dev_postgres.py"),
                "--pgdata",
                str(PGDATA_DIR),
                "stop",
            ],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
        )
        if pg_res.stdout.strip():
            log_fn(pg_res.stdout.strip())

    msg = "سرور با موفقیت متوقف شد."
    log_fn(msg)
    return True, msg


def is_autostart_enabled() -> bool:
    return AUTOSTART_FILE.exists()


def set_autostart(enabled: bool) -> None:
    if enabled:
        AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
        py = get_python_executable()
        script = str(Path(__file__).resolve())
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={APP_TITLE} (Autostart)\n"
            "Comment=راه‌اندازی خودکار سرور انبار شرکت هنگام روشن شدن سیستم\n"
            f'Exec="{py}" "{script}" --start-headless\n'
            f"Path={BASE_DIR}\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        AUTOSTART_FILE.write_text(content, encoding="utf-8")
        AUTOSTART_FILE.chmod(0o755)
    else:
        if AUTOSTART_FILE.exists():
            AUTOSTART_FILE.unlink()


def install_desktop_shortcuts() -> list[Path]:
    py = get_python_executable()
    script = str(Path(__file__).resolve())
    content = (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        f"Name={APP_TITLE}\n"
        "Comment=راه‌اندازی و مدیریت سرور انبار شرکت\n"
        f'Exec="{py}" "{script}"\n'
        f"Path={BASE_DIR}\n"
        "Icon=network-server\n"
        "Terminal=false\n"
        "Categories=Utility;Network;\n"
    )

    created: list[Path] = []
    for target in (DESKTOP_FILE, APPLICATIONS_FILE):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        target.chmod(0o755)
        created.append(target)

    # علامت‌گذاری فایل دسکتاپ به عنوان امن در اوبونتو (GNOME)
    if DESKTOP_FILE.exists():
        subprocess.run(
            ["gio", "set", str(DESKTOP_FILE), "metadata::trusted", "true"],
            capture_output=True,
        )
    return created


def fa(text: str) -> str:
    """چسباندن حروف فارسی و راست‌به‌چپ کردن متن برای نمایش صحیح در Tkinter لینوکس."""
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display

        return "\n".join(
            get_display(arabic_reshaper.reshape(line)) if line.strip() else line
            for line in text.splitlines()
        )
    except ImportError:
        return text


def launch_gui() -> None:
    import tkinter as tk
    from tkinter import messagebox, scrolledtext

    root = tk.Tk()
    root.title(APP_TITLE)
    root.geometry("500x430")
    root.resizable(False, False)
    root.configure(bg="#f4f6f9")

    lan_ip = get_lan_ip()

    header = tk.Label(
        root,
        text=fa("مدیریت سرور انبار شرکت"),
        font=("DejaVu Sans", 15, "bold"),
        bg="#f4f6f9",
        fg="#1f2937",
    )
    header.pack(pady=(16, 4))

    url_label = tk.Label(
        root,
        text=fa(f"آدرس شبکه: http://{lan_ip}:{SERVER_PORT}"),
        font=("DejaVu Sans", 10),
        bg="#f4f6f9",
        fg="#4b5563",
    )
    url_label.pack(pady=(0, 10))

    status_var = tk.StringVar(value=fa("در حال بررسی وضعیت..."))
    status_label = tk.Label(
        root,
        textvariable=status_var,
        font=("DejaVu Sans", 11, "bold"),
        bg="#e5e7eb",
        fg="#111827",
        width=34,
        pady=8,
    )
    status_label.pack(pady=(0, 14))

    btn_frame = tk.Frame(root, bg="#f4f6f9")
    btn_frame.pack(pady=4)

    def append_log(message: str) -> None:
        def _write():
            log_box.configure(state="normal")
            log_box.insert(tk.END, fa(message) + "\n")
            log_box.see(tk.END)
            log_box.configure(state="disabled")

        root.after(0, _write)

    def refresh_status() -> None:
        running = is_server_running()
        if running:
            status_var.set(fa("وضعیت سرور: روشن (در حال اجرا)"))
            status_label.configure(bg="#dcfce7", fg="#166534")
            start_btn.configure(state="disabled")
            stop_btn.configure(state="normal")
        else:
            status_var.set(fa("وضعیت سرور: خاموش"))
            status_label.configure(bg="#fee2e2", fg="#991b1b")
            start_btn.configure(state="normal")
            stop_btn.configure(state="disabled")

    def run_in_thread(fn) -> None:
        start_btn.configure(state="disabled")
        stop_btn.configure(state="disabled")

        def _worker():
            ok, msg = fn(append_log)
            root.after(0, refresh_status)
            if not ok:
                root.after(0, lambda: messagebox.showerror("خطا", fa(msg)))

        threading.Thread(target=_worker, daemon=True).start()

    start_btn = tk.Button(
        btn_frame,
        text=fa("راه‌اندازی سرور"),
        font=("DejaVu Sans", 11, "bold"),
        bg="#16a34a",
        fg="white",
        activebackground="#15803d",
        activeforeground="white",
        width=16,
        pady=8,
        relief="flat",
        cursor="hand2",
        command=lambda: run_in_thread(start_server),
    )
    start_btn.grid(row=0, column=1, padx=8)

    stop_btn = tk.Button(
        btn_frame,
        text=fa("توقف سرور"),
        font=("DejaVu Sans", 11, "bold"),
        bg="#dc2626",
        fg="white",
        activebackground="#b91c1c",
        activeforeground="white",
        width=16,
        pady=8,
        relief="flat",
        cursor="hand2",
        command=lambda: run_in_thread(stop_server),
    )
    stop_btn.grid(row=0, column=0, padx=8)

    autostart_var = tk.BooleanVar(value=is_autostart_enabled())

    def on_toggle_autostart() -> None:
        enabled = autostart_var.get()
        try:
            set_autostart(enabled)
            if enabled:
                append_log("اتواستارت فعال شد: با هر بار روشن شدن سیستم، سرور خودکار اجرا می‌شود.")
            else:
                append_log("اتواستارت غیرفعال شد.")
        except OSError as exc:
            autostart_var.set(not enabled)
            messagebox.showerror("خطا", fa(f"خطا در تنظیم اتواستارت:\n{exc}"))

    autostart_cb = tk.Checkbutton(
        root,
        text=fa("اجرای خودکار سرور هنگام روشن شدن سیستم (Autostart)"),
        variable=autostart_var,
        command=on_toggle_autostart,
        font=("DejaVu Sans", 10),
        bg="#f4f6f9",
        fg="#1f2937",
        activebackground="#f4f6f9",
        cursor="hand2",
    )
    autostart_cb.pack(pady=(12, 6))

    def on_install_icon() -> None:
        try:
            paths = install_desktop_shortcuts()
            append_log("آیکون روی دسکتاپ و منوی برنامه‌ها نصب شد:")
            for p in paths:
                append_log(f"  - {p}")
            messagebox.showinfo(
                "نصب انجام شد",
                fa("آیکون برنامه با موفقیت روی دسکتاپ ساخته شد."),
            )
        except OSError as exc:
            messagebox.showerror("خطا", fa(f"خطا در ساخت آیکون:\n{exc}"))

    install_btn = tk.Button(
        root,
        text=fa("ساخت / بروزرسانی آیکون دسکتاپ"),
        font=("DejaVu Sans", 9),
        bg="#2563eb",
        fg="white",
        activebackground="#1d4ed8",
        activeforeground="white",
        pady=4,
        padx=12,
        relief="flat",
        cursor="hand2",
        command=on_install_icon,
    )
    install_btn.pack(pady=(0, 10))

    log_box = scrolledtext.ScrolledText(
        root,
        height=8,
        width=58,
        font=("DejaVu Sans Mono", 9),
        state="disabled",
        bg="#111827",
        fg="#e5e7eb",
    )
    log_box.pack(padx=14, pady=(0, 12))

    refresh_status()
    root.mainloop()


def main() -> int:
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument(
        "--install",
        action="store_true",
        help="ساخت آیکون روی دسکتاپ و منوی برنامه‌ها",
    )
    parser.add_argument(
        "--start-headless",
        action="store_true",
        help="راه‌اندازی سرور بدون باز کردن پنجره گرافیکی",
    )
    parser.add_argument(
        "--stop-headless",
        action="store_true",
        help="توقف سرور بدون باز کردن پنجره گرافیکی",
    )
    args = parser.parse_args()

    if args.install:
        paths = install_desktop_shortcuts()
        for p in paths:
            print(f"نصب شد: {p}")
        return 0
    if args.start_headless:
        ok, _ = start_server()
        return 0 if ok else 1
    if args.stop_headless:
        ok, _ = stop_server()
        return 0 if ok else 1

    launch_gui()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
