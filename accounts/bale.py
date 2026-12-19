"""یکپارچه‌سازی پیام‌رسان بله (Bale Bot API) برای اتصال حساب و تغییر رمز عبور.

تنظیمات لازم در فایل .env:
    BALE_BOT_TOKEN=توکن_ربات_بله
    BALE_BOT_USERNAME=نام_کاربری_ربات_بله   (اختیاری، برای نمایش لینک مستقیم در صفحه حساب من)
"""
from __future__ import annotations

import json
import os
import secrets
import urllib.error
import urllib.request
from typing import Any

from django.core import signing

BALE_API_BASE = "https://tapi.bale.ai"
BALE_LINK_SALT = "accounts.bale_link"
BALE_OTP_SALT = "accounts.bale_otp"
BALE_CODES_FILE = "/tmp/warehouse_bale_codes.json"


def get_bot_token() -> str:
    return os.environ.get("BALE_BOT_TOKEN", "").strip()


def get_bot_username() -> str:
    return os.environ.get("BALE_BOT_USERNAME", "").strip().lstrip("@")


def _api_call(method: str, payload: dict[str, Any] | None = None, timeout: int = 8) -> dict[str, Any]:
    token = get_bot_token()
    if not token:
        return {"ok": False, "description": "توکن ربات بله (BALE_BOT_TOKEN) در .env تنظیم نشده است."}
    url = f"{BALE_API_BASE}/bot{token}/{method}"
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        return {"ok": False, "description": f"HTTP {exc.code}: {body}"}
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return {"ok": False, "description": str(exc)}


def send_bale_message(chat_id: str | int, text: str) -> tuple[bool, str]:
    """ارسال پیام متنی به کاربر در پیام‌رسان بله."""
    res = _api_call("sendMessage", {"chat_id": str(chat_id), "text": text})
    if res.get("ok"):
        return True, ""
    return False, res.get("description") or "خطا در ارسال پیام بله"


def _save_code_mapping(code: str, chat_id: str) -> None:
    try:
        data = json.loads(open(BALE_CODES_FILE, encoding="utf-8").read())
    except (OSError, ValueError):
        data = {}
    data[code.strip().upper()] = str(chat_id)
    with open(BALE_CODES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)


def find_chat_id_for_code(link_code: str) -> str | None:
    """بررسی پیام‌های اخیر ربات بله برای یافتن کد اتصال ارسال‌شده توسط کاربر."""
    target = link_code.strip().upper()
    try:
        data = json.loads(open(BALE_CODES_FILE, encoding="utf-8").read())
        if target in data:
            return str(data[target])
    except (OSError, ValueError):
        pass

    res = _api_call("getUpdates", {"limit": 50})
    if not res.get("ok"):
        return None
    for update in reversed(res.get("result") or []):
        msg = update.get("message") or {}
        text = (msg.get("text") or "").strip().upper()
        # پشتیبانی از ارسال مستقیم کد یا /start CODE
        if text == target or text == f"/START {target}":
            chat = msg.get("chat") or {}
            chat_id = chat.get("id")
            if chat_id is not None:
                return str(chat_id)
    return None


def poll_once(offset: int | None = None) -> int | None:
    """یک دور بررسی پیام‌های جدید بله و پاسخ خودکار به کاربران."""
    payload: dict[str, Any] = {"limit": 50, "timeout": 5}
    if offset is not None:
        payload["offset"] = offset
    res = _api_call("getUpdates", payload, timeout=10)
    if not res.get("ok"):
        return offset
    next_offset = offset
    for update in res.get("result") or []:
        uid = update.get("update_id")
        if uid is not None:
            next_offset = uid + 1
        msg = update.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        text = (msg.get("text") or "").strip()
        if not chat_id or not text:
            continue
        upper = text.upper()
        if upper == "/START":
            send_bale_message(
                chat_id,
                "سلام! به ربات سامانه انبار شرکت خوش آمدید.\n"
                "لطفاً کد اتصال دریافت‌شده از بخش «حساب من» را اینجا ارسال کنید.",
            )
        elif upper.startswith("ANBAR-") or upper.startswith("/START ANBAR-"):
            code = upper.replace("/START ", "", 1).strip()
            _save_code_mapping(code, str(chat_id))
            send_bale_message(
                chat_id,
                "ممنون! کد اتصال شما دریافت شد.\n"
                "اکنون به سامانه انبار برگردید و دکمه «بررسی اتصال بله» را بزنید.",
            )
        else:
            send_bale_message(
                chat_id,
                "پیام شما دریافت شد. برای اتصال حساب، کد «ANBAR-...» را از بخش «حساب من» در سامانه ارسال کنید.",
            )
    return next_offset


def make_link_code(user_id: int) -> str:
    """ساخت کد کوتاه یکتا برای اتصال حساب کاربری به ربات بله."""
    nonce = secrets.token_hex(3).upper()
    return f"ANBAR-{user_id}-{nonce}"


def generate_otp_token(user_id: int) -> tuple[str, str]:
    """تولید کد ۶ رقمی یک‌بارمصرف و توکن امضاشده (معتبر برای ۱۰ دقیقه)."""
    code = f"{secrets.randbelow(1000000):06d}"
    token = signing.dumps({"uid": user_id, "code": code}, salt=BALE_OTP_SALT)
    return code, token


def verify_otp_token(token: str, user_id: int, code: str) -> bool:
    """اعتبارسنجی کد ۶ رقمی واردشده توسط کاربر."""
    try:
        data = signing.loads(token, salt=BALE_OTP_SALT, max_age=600)
    except (signing.SignatureExpired, signing.BadSignature):
        return False
    return data.get("uid") == user_id and secrets.compare_digest(
        str(data.get("code", "")), str(code).strip()
    )
