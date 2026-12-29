"""تم زمستونی همهٔ پیام‌های ربات. برای خاموش کردن: WINTER_THEME=0"""
import logging
import os
import re

from telegram.ext import ExtBot

# اولین بخشی که کلمه‌اش در متن باشد انتخاب می‌شود.
THEMES = (
    (("زندان", "حبس", "قاچاق"), "⛓️🥶 امشب سلول‌ها حسابی سرده"),
    (("کارخونه", "کارخانه", "تولید"), "🏭❄️ دودکش کارخونه وسط برف روشنه"),
    (("شکار", "یخچال"), "🌲🌨 رد پای شکار روی برف مونده"),
    (("بانک", "انتقال", "کارت به کارت"), "🏦⛄ آدم‌برفی نگهبان خزانه‌ست"),
    (("فروشگاه", "شاپ", "سفارش", "خرید"), "🎁🎄 بازار کریسمس روباهیو بازه"),
    (("حمله", "جغد"), "🦉🌌 شب‌های بلند زمستونه، مراقب باش"),
    (("ازدواج", "خواستگاری", "دوست", "نینی"), "🧣💞 کنار شومینه دل‌ها گرم می‌شه"),
    (("بازی", "گردونه", "کازینو", "قرعه", "پلینکو"), "🎅🎲 جشن زمستونی روباهیو"),
    (("روباه", "روبی", "پت"), "🦊🧣 روباهیو شال‌گردنشو پوشیده"),
)
DEFAULT_LINE = "❄️☃️ زمستون روباهیو"
LIMITS = {"text": 4096, "caption": 1024}
PERSIAN = re.compile(r"[\u0600-\u06FF]")
ALL_LINES = tuple(line for _, line in THEMES) + (DEFAULT_LINE,)


def winterize(text, limit=4096):
    """یک خط زمستونی به انتهای متن اضافه می‌کند (جای entityها تغییر نمی‌کند)."""
    # ایموجی‌ها و پیام‌های خیلی کوتاه دست‌نخورده می‌مانند تا انیمیشن‌شان خراب نشود.
    if not isinstance(text, str) or len(text) < 25 or not PERSIAN.search(text):
        return text
    if any(line in text for line in ALL_LINES):
        return text
    line = next((l for keys, l in THEMES if any(k in text for k in keys)), DEFAULT_LINE)
    result = f"{text}\n\n{line}"
    # طول تلگرام بر اساس UTF-16 است.
    return result if len(result.encode("utf-16-le")) // 2 <= limit else text


def install_winter_theme():
    if os.getenv("WINTER_THEME", "1") == "0" or getattr(ExtBot, "_winter_installed", False):
        return
    original = ExtBot._do_post

    async def _do_post(self, endpoint, data, *args, **kwargs):
        try:
            if endpoint.startswith(("send", "edit")):
                for key, limit in LIMITS.items():
                    if key in data:
                        data[key] = winterize(data[key], limit)
        except Exception:
            logging.getLogger(__name__).exception("winter theme failed")
        return await original(self, endpoint, data, *args, **kwargs)

    ExtBot._do_post = _do_post
    ExtBot._winter_installed = True
