import asyncio
from types import SimpleNamespace
import io
import json
import logging
import os
import random
import re
import secrets
import threading
import time
import hmac
import hashlib
from datetime import datetime, timezone, timedelta

from telegram import InlineKeyboardButton as _TelegramInlineKeyboardButton, InlineKeyboardMarkup, Update, InputFile, InputMediaPhoto, MessageEntity, User as TgUser, BotCommand, BotCommandScopeAllPrivateChats, MenuButtonWebApp, WebAppInfo
from telegram.error import RetryAfter, Forbidden, BadRequest, TimedOut, NetworkError, Conflict
from telegram.ext import (
    ApplicationBuilder, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ChatMemberHandler,
    ContextTypes, MessageHandler, filters, ExtBot, TypeHandler
)
from winter import install_winter_theme
install_winter_theme()
from telegram.request import HTTPXRequest
from telegram import LabeledPrice
from telegram.ext import PreCheckoutQueryHandler


# Telegram inline-button color policy (Bot API button styles).
# Keep this wrapper local to each module so existing button callbacks stay unchanged.
def InlineKeyboardButton(text, *args, **kwargs):
    """Apply consistent Telegram Bot API button colors without changing callbacks.

    Confirm/accept = green; negative/back/cancel = red; fox/factory = red;
    all other callback buttons = blue. Explicit caller styles always win.
    """
    _text = str(text or '').strip().lower()
    _callback = kwargs.get('callback_data')
    if _callback is not None and 'style' not in kwargs:
        _cb = str(_callback).lower()
        _negative = any(word in _text for word in ('❌', '🚫', '✖', 'رد', 'خیر', 'لغو', 'بازگشت', 'برگشت', 'انصراف', 'حذف', 'نه'))
        _positive = any(word in _text for word in ('✅', 'تأیید', 'تایید', 'بله', 'قبول', 'approve', 'confirm'))
        _negative_cb = any(token in _cb for token in (':no:', ':reject:', ':cancel', ':back:', ':dismiss:', 'renameno', 'genderno', 'resetno'))
        _positive_cb = any(token in _cb for token in (':yes:', ':confirm:', ':approve:', ':accept:', 'renameyes', 'genderyes', 'resetyes'))
        if _negative or _negative_cb:
            kwargs['style'] = 'danger'
        elif _positive or _positive_cb:
            kwargs['style'] = 'success'
        elif _cb.startswith(('fox:', 'factory:')):
            kwargs['style'] = 'danger'
        elif _cb.startswith('bank:') and (':withdraw:' in _cb or _cb.startswith('bank:w:') or ':cancel' in _cb):
            kwargs['style'] = 'danger'
        else:
            kwargs['style'] = 'primary'
    return _TelegramInlineKeyboardButton(text, *args, **kwargs)

# جلوگیری از قفل شدن کل ربات: اگه ردیفی از دیتابیس قفل باشه، حداکثر ۳ ثانیه صبر کن و بعد خطا بده.
from sqlalchemy import event as _sa_event
from sqlalchemy.pool import Pool as _SAPool


@_sa_event.listens_for(_SAPool, "connect")
def _set_lock_timeout(dbapi_connection, connection_record):
    if "psycopg" not in type(dbapi_connection).__module__:
        return  # فقط PostgreSQL
    cursor = dbapi_connection.cursor()
    cursor.execute("SET lock_timeout = '3s'")
    cursor.close()
    dbapi_connection.commit()


from config import (
    ADMIN_IDS, BOT_TOKEN, CLAIM_COOLDOWN_SECONDS, CLAIM_KEYWORD, REFERRAL_REWARD,
    CLAIM_POINTS_MAX, CLAIM_POINTS_MIN, REQUIRED_CHANNEL, REQUIRED_CHANNEL_URL,
    REQUIRED_CHANNEL_2, REQUIRED_CHANNEL_2_URL, DATABASE_URL
)
import selfbot
from database import (
    Challenge, FoxHunt, GroupChat, InjuredFox, User, BankAccount, BankTransaction, RubyTable, RubySmuggling, JailWallMemory,
    FootballMatch, FootballPrediction, GiftOrder, FactoryOrder, FactoryInventory, MarketPrice, Referral, PointsPurchase, LevelPurchase, PointsShopOrder, FriendRequest, Friendship, CityDonation, CityMarketItem, RubyEgg, CityMemberPresence, GiftCode, GiftCodeRedemption, FoxMoodSong, FoxMoodChannel, MediaRotation, RubyMarriage, RubyBaby, RubyEmojiItem, RubyLuckyBag, RubyOwl, Giveaway, GiveawayEntry, RecoveryCode, Base, get_session, init_db
)
import attack_owl
import bridge
import education as education_module
from education import education_command, education_topic, education_answer, education_unlock, education_certificate, education_profile_line, eduq_button, eduq_admin_button, handle_edu_question_text, start_design_question, EducationProgress, EduUserQuestion, TOPICS
from ruby_emojis import emoji_command, emoji_callback, emoji_action, emoji_transfer_text, CATEGORIES as RUBY_EMOJI_CATEGORIES
from game_logic import (
    GAME_EMOJIS, GAME_NAMES_FA, HUNT_ITEMS, fox_level_reward,
    fox_production_interval, fox_production_per_second, fox_rank, fox_upgrade_cost, fox_storage_capacity, get_level_for_points,
    get_unlocked_games, points_to_next_level, points_needed_for_level,
    FRIDGE_UNLOCK_LEVEL, FRIDGE_MAX_LEVEL, fridge_capacity, fridge_upgrade_cost, fridge_cook_seconds,
    FACTORY_UNLOCK_LEVEL, FACTORY_BUILD_COST, FACTORY_BUILD_SECONDS, FACTORY_STORAGE_MAX_LEVEL,
    FACTORY_MACHINE_MAX_LEVEL, FACTORY_WORKERS_MAX_LEVEL, FACTORY_TIERS, FACTORY_TIERS_BY_KEY,
    FACTORY_ITEM_INDEX, factory_storage_capacity, factory_machine_hours_for_100, factory_workers_capacity,
    factory_upgrade_cost, factory_unlocked_tiers, factory_order_plan,
    FACTORY_MARKET_UPDATE_SECONDS, factory_market_roll_price
)

# ---------- چیدمان دکمه‌ها: افقی ولی همیشه کامل (بدون نصفه‌شدن متن) ----------
KB_ROW_WIDTH = 28        # عرض تقریبی یک ردیف (به تعداد حرف)؛ هر دکمه‌ی کنار هم سهم برابر از این دارد
KB_PAIR_MAX_LEN = 10     # دکمه‌های تکی کوتاه‌تر از این، دوتا دوتا کنار هم می‌آیند (مثل کارخونه)
_KB_SKIP_MERGE_WORDS = ("بازگشت", "برگشت", "انصراف", "لغو")


def _kb_btn_len(btn):
    t = getattr(btn, "text", "") or ""
    for ch in ("\ufe0f", "\u200d", "\u200c"):
        t = t.replace(ch, "")
    return len(t)


def _kb_mergeable(btn):
    if not getattr(btn, "callback_data", None) or getattr(btn, "url", None) or getattr(btn, "web_app", None):
        return False
    if _kb_btn_len(btn) > KB_PAIR_MAX_LEN:
        return False
    return not any(w in (btn.text or "") for w in _KB_SKIP_MERGE_WORDS)


def reflow_keyboard_rows(rows):
    out = []
    for row in rows:
        row = list(row)
        n = len(row)
        # ردیفی که متن دکمه‌هایش توی نصف/یک‌سوم عرض جا نمی‌شود: هر دکمه تمام‌عرض می‌شود تا کامل دیده شود
        if n > 1 and max(_kb_btn_len(b) for b in row) > KB_ROW_WIDTH // n:
            out.extend([b] for b in row)
        else:
            out.append(row)
    res, i = [], 0
    while i < len(out):
        r = out[i]
        if (len(r) == 1 and _kb_mergeable(r[0]) and i + 1 < len(out)
                and len(out[i + 1]) == 1 and _kb_mergeable(out[i + 1][0])):
            res.append([r[0], out[i + 1][0]])
            i += 2
        else:
            res.append(r)
            i += 1
    return res


_orig_ikm_init = InlineKeyboardMarkup.__init__


def _patched_ikm_init(self, inline_keyboard, *args, **kwargs):
    try:
        inline_keyboard = reflow_keyboard_rows(inline_keyboard)
    except Exception:
        pass
    _orig_ikm_init(self, inline_keyboard, *args, **kwargs)


InlineKeyboardMarkup.__init__ = _patched_ikm_init


# ---------- بازار و نوسانت: نوسان واقعی قیمت هر ۲۵ دقیقه ----------
# (جایگزین نسخه‌ی game_logic؛ قیمت هر محصول مستقل تعیین می‌شود و گاهی تا کمترین قیمت هم می‌افتد)
FACTORY_MARKET_UPDATE_SECONDS = 25 * 60
FACTORY_MARKET_MIN_RATIO = 0.5   # کمترین قیمت بازار = ۵۰٪ سقف قیمت محصول؛ برای تغییر کمترین قیمت همین عدد را عوض کن


def factory_market_roll_price(ceiling):
    ceiling = max(1, int(ceiling or 1))
    lo = max(1, int(ceiling * FACTORY_MARKET_MIN_RATIO))
    if lo >= ceiling:
        return ceiling
    span = ceiling - lo
    r = random.random()
    if r < 0.08:       # ۸٪: دقیقاً کمترین قیمت
        return lo
    if r < 0.28:       # ۲۰٪: نزدیک کمترین قیمت
        return lo + int(span * random.uniform(0.0, 0.12))
    if r < 0.78:       # ۵۰٪: قیمت میانی
        return lo + int(span * random.uniform(0.12, 0.70))
    return lo + int(span * random.uniform(0.70, 1.0))   # ۲۲٪: قیمت بالا

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # توکن توی لاگ چاپ نشه
logger = logging.getLogger(__name__)

FOX_UNLOCK_LEVEL = 3
MARRIAGE_UNLOCK_LEVEL = 3
MARRIAGE_PROPOSAL_HOURS = 12
MARRIAGE_DIVORCE_WAIT_HOURS = 24
MARRIAGE_REJOIN_LOCK_HOURS = 14
MARRIAGE_DIVORCE_JAIL_MINUTES = 30  # دیگر استفاده نمی‌شود؛ طلاق دیگر زندان ندارد (رایگان و بدون زندان)
MARRIAGE_DIVORCE_FINE = 50_000  # دیگر استفاده نمی‌شود؛ طلاق رایگان است
RELATION_COOLDOWN_SECONDS = 7 * 60
PREGNANCY_RELATION = 30
BIRTH_RELATION = 50
POST_ABORT_BIRTH_ACTIONS = 30  # بعد از سقط، با این تعداد حال/بوسه/بغل یک نینی جدید مستقیم ساخته می‌شود
BABY_HUNGER_SECONDS = 23 * 60
BABY_PRODUCTION_SECONDS = 1
BABY_MAX_LEVEL = 10
BABY_MILK_COOLDOWN_SECONDS = 3 * 60 * 60  # مادر هر ۳ ساعت یک‌بار می‌تواند به نینی شیر بدهد
BABY_MILK_COST = 0  # شیر دادن رایگان است؛ فقط محدودیت زمانی (کول‌داون) دارد
BABY_LEVELS = {}
for _lv in range(1, BABY_MAX_LEVEL + 1):
    if _lv == 1:
        BABY_LEVELS[_lv] = {"upgrade_cost": 50_000, "capacity": 17_000, "rate": 3}
    elif _lv == 2:
        BABY_LEVELS[_lv] = {"upgrade_cost": 100_000, "capacity": 43_000, "rate": 5}
    elif _lv == 10:
        BABY_LEVELS[_lv] = {"upgrade_cost": 1_000_000, "capacity": 350_000, "rate": 12}
    else:
        t = (_lv - 2) / 8
        BABY_LEVELS[_lv] = {"upgrade_cost": round(100_000 + t * 900_000), "capacity": round(43_000 + t * 307_000), "rate": round(5 + t * 7, 2)}

FOX_MAX_LEVEL = 25
VIP_SKIN_LIGHTNING = 'lightning'
VIP_SKIN_PRICE = 7_500_000
VIP_SKIN_BONUS_PER_SECOND = 5  # اسکین رعد و برق: +5 روب‌پوینت در ثانیه
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VIP_SKIN_MALE_IMAGE = os.path.join(BASE_DIR, 'vip_lightning_male.png')
VIP_SKIN_FEMALE_IMAGE = os.path.join(BASE_DIR, 'vip_lightning_female.png')
VIP_SKIN_ICE = 'ice'
VIP_ICE_PRICE = 10_000_000
VIP_ICE_FRIDGE_BONUS = 1                  # اسکین یخی: +۱ ظرفیت یخچال (فقط وقتی فعال است)
VIP_ICE_FACTORY_REDUCE_SECONDS = 10 * 60  # اسکین یخی: ۱۰ دقیقه کمتر برای تولید کارخونه
FOX_HUNGER_INTERVAL_SECONDS = 35 * 60  # هر ۳۵ دقیقه یک واحد غذا از شکم روباه کم می‌شود (پایه).
VIP_SKIN_VAMPIRE = 'vampire'
VIP_VAMPIRE_PRICE = 50_000_000
VIP_VAMPIRE_BANK_RATE = 0.05              # اسکین خون‌آشامی: سود بانک ۵٪ (پایه ۳٪)
VIP_VAMPIRE_SMUGGLE_REFUND_RATE = 0.25    # اسکین خون‌آشامی: ۲۵٪ مبلغ قاچاق لورفته برمی‌گردد
# کازینو فعال است. برای خاموش کردنش در آینده: در Railway متغیر CASINO_DISABLED=1 بگذار.
CASINO_DISABLED = os.getenv("CASINO_DISABLED", "0").strip().lower() not in ("0", "false", "no", "off")
VIP_SKIN_BASKETBALL = 'basketball'
# اسکین‌های رایگان: برای روباه همه در دسترس‌اند (نیازی به خرید نیست)، هیچ قدرتی ندارند و فقط ظاهری‌اند.
# کاربر خودش با دکمه‌ی 🟢/🔴 در بخش VIP فعال/غیرفعال می‌کند.
VIP_FREE_SKINS = (VIP_SKIN_BASKETBALL,)
VIP_SKIN_FIRE = 'fire'
VIP_FIRE_PRICE = 20_000_000
VIP_FIRE_HUNGER_INTERVAL_SECONDS = 40 * 60  # اسکین آتشین: هر ۴۰ دقیقه (به‌جای ۳۵) یک واحد غذا کم می‌شود
VIP_SKINS = {
    VIP_SKIN_LIGHTNING: {
        'title': '⚡ اسکین رعد و برق',
        'button': '⚡ اسکین رعد و برق',
        'price': VIP_SKIN_PRICE,
        'abilities': [f"⚡ تولید روب‌پوینت روباه در هر ثانیه +{VIP_SKIN_BONUS_PER_SECOND} روب‌پوینت بیشتر می‌شود."],
        'images': {
            'male': os.path.join(BASE_DIR, 'vip_lightning_male.png'),
            'female': os.path.join(BASE_DIR, 'vip_lightning_female.png'),
        },
    },
    VIP_SKIN_ICE: {
        'title': '❄ اسکین یخی',
        'button': 'اسکین یخی❄',
        'price': VIP_ICE_PRICE,
        'abilities': [
            f"🧊 {VIP_ICE_FRIDGE_BONUS} ظرفیت رایگان به یخچال روبی اضافه می‌شود.",
            f"🏭 {VIP_ICE_FACTORY_REDUCE_SECONDS // 60} دقیقه از زمان تولید محصولات کارخونه کم می‌شود.",
        ],
        'note': "با غیرفعال کردن اسکین، ظرفیت اضافه‌ی یخچال و کاهش زمان کارخونه برداشته می‌شود "
                "(آیتم‌های داخل یخچال حذف نمی‌شوند، ولی تا وقتی جا خالی نشده چیز جدیدی نمی‌تونی بندازی).",
        'images': {
            'male': os.path.join(BASE_DIR, 'vip_ice_male.png'),
            'female': os.path.join(BASE_DIR, 'vip_ice_female.png'),
        },
    },
    VIP_SKIN_FIRE: {
        'title': '🔥 اسکین آتشین',
        'button': 'اسکین آتشین🔥',
        'price': VIP_FIRE_PRICE,
        'abilities': [
            "🛡 حمله‌ی بقیه‌ی کاربرها روی تو بی‌اثره و آتش‌های روباه از حملات نجاتت میدن.",
            f"🍖 غذای روباه هر {VIP_FIRE_HUNGER_INTERVAL_SECONDS // 60} دقیقه یک واحد کم میشه (به‌جای {FOX_HUNGER_INTERVAL_SECONDS // 60} دقیقه).",
        ],
        'note': "با غیرفعال کردن اسکین، حمله دوباره روی تو اثر داره و گرسنگی روباه به حالت عادی برمی‌گرده.",
        'images': {
            'male': os.path.join(BASE_DIR, 'vip_fire_male.png'),
            'female': os.path.join(BASE_DIR, 'vip_fire_female.png'),
        },
    },
    VIP_SKIN_BASKETBALL: {
        'title': '🏀 اسکین بسکتبالیست',
        'button': 'اسکین بسکتبالیست🏀 (رایگان)',
        'price': 0,
        'free': True,
        'abilities': [],
        'note': 'این اسکین کاملاً رایگانه و فقط ظاهر روباهت رو عوض می‌کنه؛ هیچ قدرتی نداره. '
                'وقتی فعاله، به‌جای عکس پروفایل تلگرامت توی «روبام / روباش» نشون داده می‌شه.',
        'images': {
            'male': os.path.join(BASE_DIR, 'vip_basketball_male.jpg'),
            'female': os.path.join(BASE_DIR, 'vip_basketball_female.jpg'),
        },
    },
    VIP_SKIN_VAMPIRE: {
        'title': '🧛🏻‍♀️ اسکین خون‌آشامی',
        'button': 'اسکین خون‌آشامی🧛🏻‍♀️',
        'price': VIP_VAMPIRE_PRICE,
        'abilities': [
            f"🏦 سود بانک روبی {int(VIP_VAMPIRE_BANK_RATE * 100)}٪ می‌شود (به‌جای ۳٪).",
            f"🥷 اگه تو قاچاق روبی گیر بیفتی، {int(VIP_VAMPIRE_SMUGGLE_REFUND_RATE * 100)}٪ از مبلغ اون قاچاق به حسابت برمی‌گرده.",
            "🛡 روباهت هیچ‌وقت مریض نمی‌شه.",
        ],
        'note': "با غیرفعال کردن اسکین، سود بانک و قاچاق به حالت عادی برمی‌گردن و روباهت دوباره می‌تونه مریض بشه "
                "(اولین مریضی ۴۸ ساعت بعد از غیرفعال کردن).",
        'images': {
            'male': os.path.join(BASE_DIR, 'vip_vampire_male.png'),
            'female': os.path.join(BASE_DIR, 'vip_vampire_female.png'),
        },
    },
}


def vip_owned_skins(user):
    """اسکین‌های خریداری‌شده + اسکین‌های رایگان (که برای همه در دسترس‌اند)."""
    raw = (getattr(user, 'fox_skin', '') or '')
    out = []
    for k in raw.split(','):
        k = k.strip()
        if k in VIP_SKINS and k not in out:
            out.append(k)
    for k in VIP_FREE_SKINS:
        if k not in out:
            out.append(k)
    return out


def vip_active_skins(user):
    """لیست اسکین‌های فعال به ترتیب فعال‌سازی (آخری همونیه که روی پنل روباه نشون داده می‌شه)."""
    owned = vip_owned_skins(user)
    raw = getattr(user, 'fox_skins_active', None)
    if raw is None:  # داده‌ی قدیمی: فقط ستون fox_skin_active وجود داشت
        return [k for k in owned if k not in VIP_FREE_SKINS] if int(getattr(user, 'fox_skin_active', 0) or 0) == 1 else []
    out = []
    for k in raw.split(','):
        k = k.strip()
        if k in owned and k not in out:
            out.append(k)
    # فقط یک اسکین می‌تواند هم‌زمان فعال باشد؛ آخرین مورد معتبر، اسکین فعال است.
    return out[-1:] if out else []


def vip_set_skins(user, owned, active):
    all_owned = set(owned) | set(VIP_FREE_SKINS)   # اسکین رایگان همیشه قابل فعال شدن است
    owned = [k for k in owned if k not in VIP_FREE_SKINS]   # اسکین رایگان در ستون fox_skin ذخیره نمی‌شود؛ همیشه در دسترس است
    user.fox_skin = ','.join(owned)
    active = list(dict.fromkeys(k for k in active if k in all_owned))[-1:] if active else []
    user.fox_skins_active = ','.join(active)
    user.fox_skin_active = 1 if active else 0


import pets as pets_mod


def _pet_bar(v):
    n = max(0, min(10, int(round(v / 10.0))))
    return "▰" * n + "▱" * (10 - n)


def pet_panel_text(user, user_name=''):
    st = pets_mod.pet_status(user, user_name)
    if not st:
        first = pets_mod.PETS[pets_mod.PET_ORDER[0]]
        return (f"🐾 پت روبی\n\nهنوز پت نداری!\n{first['emoji']} {first['name']} رایگانه؛ "
                f"دکمه‌ی پایین رو بزن و برش دار ⬇️")
    if st['level'] >= st['max_level']:
        lvl_line = f"⭐ لول {st['level']}  {_pet_bar(100)} حداکثر"
    else:
        pct = int(round(st['xp_frac'] * 100))
        lvl_line = f"⭐ لول {st['level']}  {_pet_bar(pct)} {pct}٪"
    return "\n".join([
        f"{st['emoji']} {st['name']}" + (f" ({st['type_name']})" if st['name'] != st['type_name'] else "") + f" — {st['title']}", "",
        lvl_line,
        f"🍖 سیری  {_pet_bar(st['satiety'])} {st['satiety']}٪",
        f"💖 حال    {_pet_bar(st['mood'])} {st['mood']}٪",
        "",
        f"💬 «{st['say']}»", "",
        f"💰 روب‌پوینت تو: {int(user.fox_points or 0):,}",
        f"🏷 لقب: {st.get('evolution_title', st['type_name'])}",
        "✏️ برای تغییر اسم، از دکمه‌ی همین پنل استفاده کن.",
        "🐾 پت‌های دیگه‌ات رو از دکمه‌های پایین انتخاب کن یا پت جدید بخر.",
    ])


def pet_panel_keyboard(user):
    uid = user.telegram_id
    rows = []
    active = pets_mod.pet_active(user)
    if active:
        food_key = pets_mod.FAVORITE_FOODS[active]
        food = pets_mod.FOODS[food_key]
        price = pets_mod.PET_FEED_PRICE[active]
        wait = pets_mod.PET_FEED_COOLDOWN[active]
        rows.append([InlineKeyboardButton(f"{food['emoji']} {food['name']} (هر {wait//60} دقیقه رایگان)", callback_data=f"pet:feed:{food_key}:{uid}")])
        rows.append([InlineKeyboardButton(f"⚡ غذای فوری ({price:,} روب‌پوینت)", callback_data=f"pet:feedpaid:{food_key}:{uid}")])
        rows.append([InlineKeyboardButton("🤗 نوازش", callback_data=f"pet:play:x:{uid}"),
                     InlineKeyboardButton("⚔️ نبرد", callback_data=f"pet:bt:x:{uid}")])
        rows.append([InlineKeyboardButton("✏️ تغییر اسم پت", callback_data=f"pet:ren:x:{uid}")])
        rows.append([InlineKeyboardButton("🎁 هدیه‌ی روزانه", callback_data=f"pet:gift:x:{uid}"),
                     InlineKeyboardButton("🔔 یادآوری گرسنگی: "+("روشن" if int(getattr(user,'pet_hunger_reminders',1) or 0) else "خاموش"), callback_data=f"pet:rem:x:{uid}")])
        # پت‌های من: بقیه‌ی پت‌های خریداری‌شده برای جابه‌جایی
        others = [k for k in pets_mod.pet_owned_keys(user) if k != active]
        for i in range(0, len(others), 2):
            rows.append([InlineKeyboardButton(f"🐾 {pets_mod.PETS[k]['emoji']} {pets_mod.PETS[k]['name']}", callback_data=f"pet:sel:{k}:{uid}") for k in others[i:i+2]])
    # خرید پت‌های دیگه (همه‌ی پت‌های نخریده، نه فقط پت بعدی)
    for k in pets_mod.pet_unowned_keys(user):
        p = pets_mod.PETS[k]
        if not active and p['price'] == 0:
            rows.append([InlineKeyboardButton(f"{p['emoji']} {p['name']} رو بگیر (رایگان)", callback_data=f"pet:yes:{k}:{uid}")])
        elif active:
            rows.append([InlineKeyboardButton(f"🛒 {p['emoji']} {p['name']} ({p['price']:,})", callback_data=f"pet:ask:{k}:{uid}")])
    return InlineKeyboardMarkup(rows)


def pet_confirm_text(user, key):
    p = pets_mod.PETS[key]
    lines = [f"{p['emoji']} {p['name']}", "", p['about'], "", f"💰 قیمت: {p['price']:,} روب‌پوینت",
             "", "✅ پت‌های قبلی‌ات حذف نمی‌شن؛ هر وقت خواستی می‌تونی بینشون جابه‌جا بشی.", "مطمئنی؟"]
    return "\n".join(lines)


def pet_confirm_keyboard(key, uid):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ آره بخرش", callback_data=f"pet:yes:{key}:{uid}")],
        [InlineKeyboardButton("❌ نه منصرف شدم", callback_data=f"pet:home:x:{uid}")],
    ])


def _pet_panel_photo(user):
    key = pets_mod.pet_active(user) or pets_mod.PET_ORDER[0]
    return pets_mod.pet_image_path(key)


async def pet_command(update, context):
    """«پت» / /pet → فقط پنل پتِ خود کاربر."""
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        text = pet_panel_text(user, update.effective_user.first_name or '')
        kb = pet_panel_keyboard(user)
        photo = _pet_panel_photo(user)
    finally:
        session.close()
    msg = update.effective_message
    if photo and os.path.exists(photo):
        try:
            with open(photo, "rb") as f:
                await msg.reply_photo(photo=InputFile(f), caption=text, reply_markup=kb)
            return
        except Exception as exc:
            logger.warning("pet panel photo failed: %s", exc)
    await msg.reply_text(text, reply_markup=kb)


async def petname_command(update, context):
    if not await require_membership(update, context):
        return
    name = " ".join(context.args or [])
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        ok, msg = pets_mod.pet_rename(user, name) if name.strip() else (False, "اسم رو بنویس؛ مثلاً: /petname میمی")
        if ok:
            session.commit()
    finally:
        session.close()
    await update.effective_message.reply_text(("✅ " if ok else "⛔ ") + msg)


async def pet_rename_text_handler(update, context):
    if not context.user_data.get('pet_rename_wait'):
        return
    context.user_data.pop('pet_rename_wait', None)
    name = (update.effective_message.text or '').strip()
    if not name or len(name) > 12:
        await update.effective_message.reply_text('⛔ اسم باید بین ۱ تا ۱۲ حرف باشد. دوباره «پت» را باز کن و تغییر اسم را بزن.')
        raise ApplicationHandlerStop
    context.user_data['pet_rename_pending'] = name
    try: await update.effective_message.delete()   # پیام اسم پاک می‌شه تا همه‌چیز داخل پنل بمونه
    except Exception: pass
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        text = f"✏️ تأیید تغییر اسم پت\n\nاسم جدید: «{name}»\n\nتغییرش بدم؟"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton('✅ بله، تغییر بده', callback_data=f'pet:renameyes:x:{user.telegram_id}'), InlineKeyboardButton('❌ لغو', callback_data=f'pet:renameno:x:{user.telegram_id}')]])
        
        panel_chat = context.user_data.get('pet_panel_chat_id')
        panel_mid = context.user_data.get('pet_panel_message_id')
        if panel_chat and panel_mid:
            try:
                await context.bot.edit_message_caption(chat_id=panel_chat, message_id=panel_mid, caption=text, reply_markup=kb)
            except Exception:
                try: await context.bot.edit_message_text(chat_id=panel_chat, message_id=panel_mid, text=text, reply_markup=kb)
                except Exception: await update.effective_message.reply_text(text, reply_markup=kb)
        else:
            await update.effective_message.reply_text(text, reply_markup=kb)
    finally:
        session.close()
    raise ApplicationHandlerStop


async def pet_hunger_reminder_job(context):
    """یادآوری خصوصی با کول‌داون؛ خطای ارسال برای کاربر مسدودکننده نادیده گرفته می‌شود."""
    if bot_is_off():
        return
    session = get_session()
    now = int(time.time())
    try:
        users = session.query(User).filter(User.pet_active != '').all()
        for user in users:
            st = pets_mod.pet_status(user, user.first_name or '')
            if not st: continue
            if not int(getattr(user, 'pet_hunger_reminders', 1) or 0): continue
            if st['satiety'] >= pets_mod.PET_REMINDER_THRESHOLD: continue
            if now - int(getattr(user, 'pet_last_hunger_reminder_at', 0) or 0) < pets_mod.PET_REMINDER_COOLDOWN: continue
            msg = pets_mod.pet_say(st['key'], 'hungry', st['name'], user.first_name or '')
            try:
                await context.bot.send_message(chat_id=user.telegram_id, text='🐾 ' + msg + '\n\nبرای رسیدگی بنویس «پت» یا دکمه‌ی مینی‌اپ رو باز کن.')
                user.pet_last_hunger_reminder_at = now
                session.commit()
            except Exception:
                session.rollback()
    finally:
        session.close()


async def pet_button(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if not await require_membership(update, context):
        return
    action = parts[1] if len(parts) > 1 else ''
    arg = parts[2] if len(parts) > 2 else 'x'
    if len(parts) > 3 and parts[3].isdigit() and int(parts[3]) != q.from_user.id:
        await q.answer("این پنل مال یه نفر دیگه‌ست؛ خودت بنویس «پت» 🐾", show_alert=True)
        return
    session = get_session()
    try:
        user = get_or_create_user(session, q.from_user)
        uname = q.from_user.first_name or ''
        uid = user.telegram_id

        async def _refresh(same_photo=True):
            await vip_show(q, pet_panel_text(user, uname), pet_panel_keyboard(user),
                           photo_path=_pet_panel_photo(user), same_photo=same_photo)

        if action == 'home':
            await q.answer()
            await _refresh(same_photo=False)
            return
        if action == 'ren':
            if q.message.chat.type != 'private':
                await q.answer('برای تغییر اسم، توی پیوی ربات بنویس «پت» 🐾', show_alert=True)
                return
            context.user_data['pet_rename_wait'] = True
            context.user_data['pet_panel_message_id'] = q.message.message_id
            context.user_data['pet_panel_chat_id'] = q.message.chat_id
            context.user_data.pop('pet_rename_pending', None)
            await q.answer()
            await vip_show(q, '✏️ تغییر اسم پت\n\nاسم جدید رو در پیام بعدی بفرست (حداکثر ۱۲ حرف).\nبعد از ارسال، تأیید داخل همین پنل نمایش داده می‌شه.', InlineKeyboardMarkup([[InlineKeyboardButton('❌ لغو', callback_data=f'pet:renameno:x:{uid}')]]), photo_path=_pet_panel_photo(user), same_photo=False)
            return
        if action == 'renameyes':
            name = context.user_data.pop('pet_rename_pending', None)
            if not name:
                await q.answer('درخواست تغییر اسم منقضی شده؛ دوباره تلاش کن.', show_alert=True)
                await _refresh(same_photo=False)
                return
            ok, msg = pets_mod.pet_rename(user, name)
            if ok: session.commit()
            await q.answer(('✅ ' if ok else '⛔ ') + msg)
            await _refresh(same_photo=False)   # تأیید و اسم جدید داخل همین پنل
            return
        if action == 'renameno':
            context.user_data.pop('pet_rename_wait', None)
            context.user_data.pop('pet_rename_pending', None)
            await q.answer('تغییر اسم لغو شد.')
            await _refresh(same_photo=False)
            return
        if action == 'gift':
            ok, msg = pets_mod.pet_daily_gift(user)
            if ok: session.commit()
            await q.answer('🎁 هدیه رسید!' if ok else msg, show_alert=True)
            if ok:
                try: await q.message.reply_text(msg, reply_to_message_id=q.message.message_id)
                except Exception: pass
                await _refresh(same_photo=True)
            return
        if action == 'rem':
            enabled = pets_mod.pet_toggle_reminders(user)
            session.commit()
            await q.answer('یادآوری گرسنگی روشن شد 🔔' if enabled else 'یادآوری گرسنگی خاموش شد 🔕', show_alert=True)
            await _refresh(same_photo=True)
            return
        if action == 'bt':
            await q.answer("⚔️ نبرد به‌زودی میاد! 🔜", show_alert=True)
            return
        if action in ('feed', 'feedpaid', 'play'):
            ok, msg = pets_mod.pet_feed(user, arg, uname, paid=(action == 'feedpaid')) if action in ('feed', 'feedpaid') else pets_mod.pet_play(user, uname)
            if not ok:
                await q.answer("⛔ " + msg, show_alert=True)
                return
            session.commit()
            await q.answer()
            # جواب روی همون پیام پنل (ریپلای) + به‌روز شدن نوارها
            try:
                await q.message.reply_text(msg, reply_to_message_id=q.message.message_id)
            except Exception as exc:
                logger.warning("pet reply failed: %s", exc)
            await _refresh(same_photo=True)
            return
        if arg not in pets_mod.PETS:
            await q.answer(); return
        if action == 'sel':
            ok, msg = pets_mod.pet_set_active(user, arg)
            if not ok:
                await q.answer("⛔ " + msg, show_alert=True)
                return
            session.commit()
            await q.answer("✅ " + msg)
            await _refresh(same_photo=False)
            return
        if action == 'ask':
            ok, msg = pets_mod.pet_can_buy(user, arg)
            if not ok:
                await q.answer("⛔ " + msg, show_alert=True)
                return
            await q.answer()
            await vip_show(q, pet_confirm_text(user, arg), pet_confirm_keyboard(arg, uid),
                           photo_path=pets_mod.pet_image_path(arg), same_photo=False)
            return
        if action == 'yes':
            ok, msg = pets_mod.pet_buy(user, arg)
            if not ok:
                await q.answer("⛔ " + msg, show_alert=True)
                return
            session.commit()
            await q.answer("🎉 " + msg, show_alert=True)
            await _refresh(same_photo=False)
            return
        await q.answer()
    finally:
        session.close()


def get_or_create_group_chat(session, chat_id, title=None):
    """گپ را برمی‌گرداند و اگه نبود می‌سازد؛ در برابر درخواست‌های هم‌زمان (race) ایمن است
    (قبلاً دو پیام هم‌زمان از یک گپ جدید باعث خطای duplicate key روی group_chats می‌شد)."""
    from sqlalchemy.exc import IntegrityError
    row = session.get(GroupChat, chat_id)
    if row is not None:
        return row, False
    try:
        with session.begin_nested():
            row = GroupChat(chat_id=chat_id, title=title or "گپ", active=1)
            session.add(row)
            session.flush()
        return row, True
    except IntegrityError:
        session.expire_all()
        row = session.get(GroupChat, chat_id)
        if row is None:
            raise
        return row, False


def vip_rate_bonus(user):
    return VIP_SKIN_BONUS_PER_SECOND if VIP_SKIN_LIGHTNING in vip_active_skins(user) else 0


def vip_fridge_capacity(user, level=None):
    cap = fridge_capacity(user.fridge_level if level is None else level)
    if VIP_SKIN_ICE in vip_active_skins(user):
        cap += VIP_ICE_FRIDGE_BONUS
    return cap


def vip_hunger_interval(user):
    """فاصله‌ی کم شدن یک واحد غذا؛ با اسکین آتشین فعال ۴۰ دقیقه، وگرنه ۳۵ دقیقه."""
    if VIP_SKIN_FIRE in vip_active_skins(user):
        return VIP_FIRE_HUNGER_INTERVAL_SECONDS
    return FOX_HUNGER_INTERVAL_SECONDS


def vip_bank_rate(user):
    return VIP_VAMPIRE_BANK_RATE if VIP_SKIN_VAMPIRE in vip_active_skins(user) else BANK_INTEREST_RATE


def vip_no_sickness(user):
    return VIP_SKIN_VAMPIRE in vip_active_skins(user)


def vip_smuggle_refund(user, reward):
    if VIP_SKIN_VAMPIRE in vip_active_skins(user):
        return int(int(reward) * VIP_VAMPIRE_SMUGGLE_REFUND_RATE)
    return 0


def vip_attack_shielded(user):
    return VIP_SKIN_FIRE in vip_active_skins(user)


def vip_factory_seconds(user, seconds):
    seconds = int(seconds)
    if VIP_SKIN_ICE in vip_active_skins(user):
        return max(60, seconds - VIP_ICE_FACTORY_REDUCE_SECONDS)
    return seconds
# روباه زخمی: پایه هر ۱۲۰ دقیقه؛ به ازای هر سطح ارتقای شهر روبی، ۵ دقیقه زودتر می‌آید
# (سطح ۱ = ۱۲۰ دقیقه، سطح ۲ = ۱۱۵ دقیقه، سطح ۳ = ۱۱۰ دقیقه و ... سطح ۱۰ = ۷۵ دقیقه).
INJURED_FOX_BASE_INTERVAL_MINUTES = 120
INJURED_FOX_LEVEL_REDUCTION_MINUTES = 5
INJURED_FOX_MIN_INTERVAL_MINUTES = 5  # سقف حداقلی برای جلوگیری از بمباران پیام در سطوح خیلی بالا
INJURED_FOX_INTERVAL = INJURED_FOX_BASE_INTERVAL_MINUTES * 60  # (نگه‌داشته‌شده برای سازگاری با کدهای قدیمی)
INJURED_FOX_COST = 10
INJURED_FOX_REWARD_MIN = 200
INJURED_FOX_REWARD_MAX = 2000
INJURED_FOX_MAX_CLAIMS = 5
INJURED_FOX_EVENT_TIMEOUT = 3 * 60
FOX_CLAIM_COOLDOWN = 5 * 60
HUNT_COOLDOWN = 15 * 60
HUNT_DECISION_TIMEOUT = 120
TRANSFER_COOLDOWN = 60
BANK_CARD_TRANSFER_COOLDOWN = 5 * 60
BANK_CARD_TRANSFER_FEE_RATE = 0.05
TRANSFER_MAX = 500_000
ATTACK_COOLDOWN_SECONDS = 45 * 60
ATTACK_STEAL_RATE = 0.02  # ۲ درصد
WHEEL_COOLDOWN = 24 * 60 * 60
WHEEL_REWARDS = [100, 250, 350, 450, 0, 500, 750, 1000]
WHEEL_LABELS = ['100 روب پوینت', '250 روب پوینت', '350 روب پوینت', '450 روب پوینت', 'پوچ', '500 روب پوینت', '750 روب پوینت', '1000 روب پوینت']
RUBY_MAX_ENTRY = 2_500_000
CASINO_MAX_ENTRY = 5_000_000
BACKUP_INTERVAL_SECONDS = 24 * 60 * 60  # هر ۲۴ ساعت یک بکاپ خودکار برای ادمین‌ها فرستاده می‌شود

# ---------- مریضی روباه ----------
FOX_SICK_UNLOCK_LEVEL = 6
FOX_SICK_INTERVAL_SECONDS = 48 * 60 * 60  # هر ۴۸ ساعت یک‌بار روباه مریض می‌شود.
FOX_SICK_REASONS = ["سرماخوردگی", "خوردن غذای فاسد", "خستگی بیش از حد", "سرمازدگی توی جنگل", "دل‌درد ناگهانی"]
FOX_REST_DURATION_SECONDS = 30 * 60
# درمان‌ها: قیمت «کل دوره» است (یک‌بار موقع خرید کم می‌شود)، نه هر دوز.
FOX_TREATMENTS = {
    'pill':   {'emoji': '💊', 'name': 'قرص',   'price': 5000,  'doses': 3, 'interval': 3 * 60},
    'syrup':  {'emoji': '🧴', 'name': 'شربت',  'price': 7500,  'doses': 3, 'interval': 2 * 60},
    'potion': {'emoji': '🥣', 'name': 'معجون', 'price': 10000, 'doses': 1, 'interval': 0},
    'rest':   {'emoji': '💤', 'name': 'استراحت کردن', 'price': 0, 'doses': 0, 'interval': 0},
}
FOX_SICK_IMAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fox_sick.jpg')
_FOX_SICK_FILE_ID = None

# ---------- ظرفیت شکم روباه: شروع ۳، با هر ارتقای روباه ۱ تا بالا می‌ره، سقف ۱۵ ----------
FOX_BELLY_MIN_CAPACITY = 3
FOX_BELLY_MAX_CAPACITY = 15


def fox_belly_capacity_for(fox_level):
    return max(FOX_BELLY_MIN_CAPACITY, min(FOX_BELLY_MAX_CAPACITY, FOX_BELLY_MIN_CAPACITY + int(fox_level or 1) - 1))


def fox_belly_cap(user):
    return fox_belly_capacity_for(getattr(user, "fox_level", 1))


# ---------- قاچاق روباهیو ----------
SMUGGLING_UNLOCK_LEVEL = 8
SMUGGLING_MIN = 3
SMUGGLING_MAX = 15
SMUGGLING_PRICE_PER_FOX = 5000
SMUGGLING_PRICE_PER_OWL = 7000       # سقف دستمزد هر جغد پیرِ قاچاق‌شده
SMUGGLING_BASE_SECONDS = 60 * 60
SMUGGLING_EXTRA_PER_FOX = 20 * 60
SMUGGLING_FINE = 25000
SMUGGLING_RISK_STEP_PERCENT = 5.0    # هر روباه ۵٪ ریسک اضافه می‌کند (به کاربر نشان داده نمی‌شود)
SMUGGLING_MAX_RISK_PERCENT = 75.0    # ۱۵ روباه = ۷۵٪
SMUGGLING_JAIL_SECONDS = 60 * 60
SPAM_WINDOW_SECONDS = 10
SPAM_MESSAGE_LIMIT = 6
SPAM_JAIL_SECONDS = 15 * 60
SPAM_FINE = 750


def smuggling_risk_percent(count):
    """۳ روباه = ۱۵٪ ... ۱۰ روباه = ۵۰٪ ... ۱۵ روباه = ۷۵٪. فقط داخلی است و به کاربر نشان داده نمی‌شود."""
    count = max(1, int(count or 1))
    return min(SMUGGLING_MAX_RISK_PERCENT, count * SMUGGLING_RISK_STEP_PERCENT)


# ---------- کارخونه روبی ----------
FACTORY_PERCENT_OPTIONS = [25, 50, 75, 100]

# زمان جدید تولید ۱۰۰٪ در حالت حداکثر بودن دستگاه تولید
# طبق تنظیم جدید کارخانه: ۱۰ ساعت و ۴۵ دقیقه
FACTORY_MAX_100_SECONDS = 10 * 60 * 60 + 45 * 60

def factory_effective_100_seconds(machine_level):
    """زمان واقعی تولید ۱۰۰٪؛ در لول آخر طبق تنظیم جدید ۱۰:۴۵ است."""
    level = max(1, min(FACTORY_MACHINE_MAX_LEVEL, int(machine_level or 1)))
    if level >= FACTORY_MACHINE_MAX_LEVEL:
        return FACTORY_MAX_100_SECONDS
    return int(factory_machine_hours_for_100(level) * 3600)

def factory_effective_plan(item_key, percent, storage_level, machine_level):
    """پلن تولید با زمان اصلاح‌شده‌ی دستگاه در لول آخر."""
    plan = dict(factory_order_plan(item_key, int(percent), storage_level, machine_level))
    old_100 = max(1, int(factory_machine_hours_for_100(machine_level) * 3600))
    new_100 = factory_effective_100_seconds(machine_level)
    if new_100 != old_100:
        plan["seconds"] = max(1, round(int(plan.get("seconds", 1)) * new_100 / old_100))
    return plan


# ---------- ابزارهای عمومی ----------

def now_utc():
    return datetime.now(timezone.utc)


def aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def seconds_left(dt, duration):
    if dt is None:
        return 0
    return max(0, int(duration - (now_utc() - aware(dt)).total_seconds()))


def format_duration(seconds):
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} ساعت و {m} دقیقه"
    if m:
        return f"{m} دقیقه و {s} ثانیه"
    return f"{s} ثانیه"


FA_DIGITS_TABLE = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def to_fa_digits(value):
    return str(value).translate(FA_DIGITS_TABLE)


def gregorian_to_jalali(gy, gm, gd):
    """تبدیل تاریخ میلادی به شمسی (الگوریتم استاندارد تقویم جلالی)."""
    g_days_in_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    j_days_in_month = [31, 31, 31, 31, 31, 31, 30, 30, 30, 30, 30, 29]
    gy2 = gy - 1600
    gm2 = gm - 1
    gd2 = gd - 1
    g_day_no = 365 * gy2 + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
    for i in range(gm2):
        g_day_no += g_days_in_month[i]
    if gm2 > 1 and ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)):
        g_day_no += 1
    g_day_no += gd2
    j_day_no = g_day_no - 79
    j_np = j_day_no // 12053
    j_day_no %= 12053
    jy = 979 + 33 * j_np + 4 * (j_day_no // 1461)
    j_day_no %= 1461
    if j_day_no >= 366:
        jy += (j_day_no - 1) // 365
        j_day_no = (j_day_no - 1) % 365
    jm, jd = 12, j_day_no + 1
    for i in range(11):
        if j_day_no < j_days_in_month[i]:
            jm = i + 1
            jd = j_day_no + 1
            break
        j_day_no -= j_days_in_month[i]
    return jy, jm, jd


def tehran_dt(dt):
    """زمان یو‌تی‌سی را به وقت محلی تهران (UTC+3:30) می‌برد."""
    base = aware(dt) if dt is not None else now_utc()
    return base + timedelta(hours=3, minutes=30)


def jalali_datetime_str(dt):
    jy, jm, jd = gregorian_to_jalali(dt.year, dt.month, dt.day)
    return to_fa_digits(f"{jy:04d}/{jm:02d}/{jd:02d}  {dt.hour:02d}:{dt.minute:02d}")


def mask_telegram_id(uid):
    s = str(uid)
    if len(s) <= 4:
        return "*" * len(s)
    return s[:2] + "*" * (len(s) - 4) + s[-2:]


def reply_kwargs(message):
    # پاسخ همیشه به پیام همان کاربر متصل می‌شود.
    return {"reply_to_message_id": message.message_id}

# ---------- نام‌های آبی و کلیک‌پذیر (TEXT_MENTION) ----------
# هر جا اسم یک کاربر داخل «متن» پیام می‌آید با user_mention(...) / mention_of(...) نوشته می‌شود.
# این توابع دور اسم چند نشانه‌ی نامرئی می‌گذارند و wrapper پایین (روی ExtBot) قبل از ارسال به تلگرام
# آن‌ها را به entity از نوع text_mention تبدیل می‌کند: اسم آبی می‌شود و با لمس آن، پروفایل
# تلگرامی همان کاربر باز می‌شود. متن دکمه‌ها و alert ها همیشه ساده (بدون لینک) می‌مانند.
_M_OPEN = '\u2063'
_M_SEP = '\u2064'
_M_CLOSE = '\u2063'
_MENTION_RE = re.compile('\u2063(-?\\d+)\u2064(.*?)\u2063', re.S)
_MAX_ENTITIES = 100
_RLM = '\u200f'   # Right-to-Left Mark

def _u16len(s):
    return len(s.encode('utf-16-le')) // 2

def _clean_mention_name(name):
    return str(name).replace(_M_OPEN, '').replace(_M_SEP, '')

def mention_of(user_id, name=None):
    name = _clean_mention_name(name if name not in (None, '') else user_id)
    return f"{_M_OPEN}{int(user_id)}{_M_SEP}{name}{_M_CLOSE}"

def strip_mentions(text):
    """نشانه‌ها را برمی‌دارد و فقط اسم را نگه می‌دارد (برای دکمه‌ها، alert ها و جاهایی که entity ندارند)."""
    if not isinstance(text, str) or _M_OPEN not in text:
        return text
    text = _MENTION_RE.sub(lambda m: m.group(2), text)
    return text.replace(_M_OPEN, '').replace(_M_SEP, '')

def extract_mentions(text):
    """(متن تمیز، لیست entity) را برمی‌گرداند؛ offset ها بر اساس UTF-16 هستند."""
    if not isinstance(text, str) or _M_OPEN not in text:
        return text, None
    out = []; ents = []; pos = 0; off = 0
    for m in _MENTION_RE.finditer(text):
        seg = text[pos:m.start()]
        out.append(seg); off += _u16len(seg)
        name = m.group(2)
        # نشانه‌ی نامرئی راست‌به‌چپ (RLM) قبل و بعد از اسم: وگرنه اگه اسم/یوزرنیم انگلیسی باشه و اول خط بیاد،
        # تلگرام کل خط رو چپ‌به‌راست می‌چینه و تگ آبی هم چپ‌به‌راست دیده می‌شه.
        out.append(_RLM); off += 1
        if name and len(ents) < _MAX_ENTITIES:
            ents.append(MessageEntity(type=MessageEntity.TEXT_MENTION, offset=off, length=_u16len(name),
                                      user=TgUser(id=int(m.group(1)), first_name=name[:64] or 'user', is_bot=False)))
        out.append(name); off += _u16len(name)
        out.append(_RLM); off += 1
        pos = m.end()
    out.append(text[pos:])
    clean = ''.join(out).replace(_M_OPEN, '').replace(_M_SEP, '')
    return clean, (ents or None)

def code_span_entities(text, targets, base_entities=None):
    """
    entity های CODE (کپی با لمس) برای هر مورد در targets که داخل text پیدا بشه می‌سازد
    (هر مورد از جایی که مورد قبلی تمام شده به بعد جست‌وجو می‌شود تا با موارد تکراری اشتباه نگیرد).
    base_entities (مثلاً entity های TEXT_MENTION قبلاً ساخته‌شده) هم به خروجی اضافه می‌شود.
    """
    ents = list(base_entities or [])
    pos = 0
    for target in targets:
        if not target:
            continue
        target = str(target)
        idx = text.find(target, pos)
        if idx == -1:
            continue
        ents.append(MessageEntity(type=MessageEntity.CODE, offset=_u16len(text[:idx]), length=_u16len(target)))
        pos = idx + len(target)
    return ents or None

def compose_copyable(text, targets):
    """
    متن ممکن است شامل نشانه‌های منشن (mention_of) باشد. این تابع متن تمیز (بدون نشانه) و
    لیست entity (هم منشن‌های آبی و هم CODE برای هر مورد در targets که قابل کپی با لمس شود)
    را برمی‌گرداند تا مستقیم به reply_text/edit_message_text با پارامتر entities داده شود.
    """
    clean, mention_ents = extract_mentions(text)
    return clean, code_span_entities(clean, targets, mention_ents)

def _wrap_bot_method(name, text_key, ent_key, pos):
    orig = getattr(ExtBot, name)
    async def wrapper(self, *args, **kwargs):
        args = list(args)
        where = None; text = None
        if text_key in kwargs:
            where = 'kw'; text = kwargs[text_key]
        elif pos is not None and len(args) > pos:
            where = 'pos'; text = args[pos]
        if not (isinstance(text, str) and _M_OPEN in text):
            return await orig(self, *args, **kwargs)
        clean, ents = extract_mentions(text)
        if ent_key is None or kwargs.get(ent_key):
            ents = None    # برای alert ها entity معنا ندارد؛ اگر خودمان entity داده باشیم دست نمی‌زنیم
        def call(t, e):
            a = list(args); k = dict(kwargs)
            if where == 'kw': k[text_key] = t
            else: a[pos] = t
            if e: k[ent_key] = e
            return orig(self, *a, **k)
        if ents:
            try:
                return await call(clean, ents)
            except BadRequest as e:
                # مثلاً کاربری که تلگرام نمی‌شناسد؛ پیام باید حتماً برود، حتی بدون لینک.
                logger.warning('text_mention rejected (%s); retrying without entities', e)
        return await call(clean, None)
    wrapper.__name__ = getattr(orig, '__name__', name)
    setattr(ExtBot, name, wrapper)

def install_mention_support():
    if getattr(ExtBot, '_fox_mentions_installed', False):
        return
    _wrap_bot_method('send_message', 'text', 'entities', 1)
    _wrap_bot_method('edit_message_text', 'text', 'entities', 0)
    _wrap_bot_method('send_photo', 'caption', 'caption_entities', 2)
    _wrap_bot_method('send_document', 'caption', 'caption_entities', 2)
    _wrap_bot_method('edit_message_caption', 'caption', 'caption_entities', 3)
    _wrap_bot_method('answer_callback_query', 'text', None, 1)
    ExtBot._fox_mentions_installed = True

install_mention_support()

# ---------- عضویت اجباری ----------

# ---------- کانال‌های اجباری (قابل مدیریت از پنل پشتیبانی) ----------
# بار اول، کانال‌های config.py داخل دیتابیس کپی می‌شن؛ از اون به بعد پشتیبانی از /admin → «📢 کانال‌های اجباری»
# اضافه/حذف می‌کنه و config.py فقط نقش مقدار اولیه رو داره.
from database import engine as _rc_engine

RC_MAX = 5
_RC_TTL = 30
_RC_CACHE = {"t": 0.0, "rows": None}


def _rc_defaults():
    out = []
    for chat, url, label in (
        (REQUIRED_CHANNEL, REQUIRED_CHANNEL_URL, "📢 عضویت در کانال اصلی"),
        (REQUIRED_CHANNEL_2, REQUIRED_CHANNEL_2_URL, "🎁 عضویت در کانال هدایا"),
    ):
        if chat:
            out.append((str(chat), url or "", label))
    return out


def _rc_api_chat(chat):
    chat = str(chat)
    return int(chat) if re.fullmatch(r"-?\d+", chat) else chat


def rc_init():
    from sqlalchemy import text as _t
    try:
        with _rc_engine.begin() as conn:
            conn.execute(_t("CREATE TABLE IF NOT EXISTS rc_required_channels (chat TEXT PRIMARY KEY, url TEXT, label TEXT, pos INTEGER)"))
            conn.execute(_t("CREATE TABLE IF NOT EXISTS rc_flags (skey TEXT PRIMARY KEY, svalue TEXT)"))
            seeded = conn.execute(_t("SELECT svalue FROM rc_flags WHERE skey = 'seeded'")).first()
            if not seeded:
                for i, (chat, url, label) in enumerate(_rc_defaults()):
                    conn.execute(
                        _t("INSERT INTO rc_required_channels (chat, url, label, pos) VALUES (:c, :u, :l, :p)"),
                        {"c": chat, "u": url, "l": label, "p": i},
                    )
                conn.execute(_t("INSERT INTO rc_flags (skey, svalue) VALUES ('seeded', '1')"))
        _RC_CACHE["rows"] = None
    except Exception:
        logger.exception("required channels table init failed; using config defaults")


def get_required_channels(force=False):
    """لیست (chat, url, label) کانال‌های اجباری فعلی."""
    now = time.time()
    if not force and _RC_CACHE["rows"] is not None and now - _RC_CACHE["t"] < _RC_TTL:
        return list(_RC_CACHE["rows"])
    from sqlalchemy import text as _t
    try:
        with _rc_engine.connect() as conn:
            rows = conn.execute(_t("SELECT chat, url, label FROM rc_required_channels ORDER BY pos, chat")).fetchall()
        result = [(_rc_api_chat(r[0]), r[1] or "", r[2] or "📢 عضویت در کانال") for r in rows]
    except Exception:
        logger.exception("could not read required channels; using config defaults")
        result = [(_rc_api_chat(c), u, l) for c, u, l in _rc_defaults()]
    _RC_CACHE["rows"] = result
    _RC_CACHE["t"] = now
    return list(result)


def rc_add(channels):
    from sqlalchemy import text as _t
    with _rc_engine.begin() as conn:
        pos = conn.execute(_t("SELECT COALESCE(MAX(pos), -1) FROM rc_required_channels")).scalar()
        pos = -1 if pos is None else int(pos)
        for c in channels:
            pos += 1
            conn.execute(
                _t("INSERT INTO rc_required_channels (chat, url, label, pos) VALUES (:c, :u, :l, :p)"),
                {"c": str(c["chat"]), "u": c.get("url") or "", "l": c["label"], "p": pos},
            )
    _RC_CACHE["rows"] = None


def rc_remove(chat):
    from sqlalchemy import text as _t
    with _rc_engine.begin() as conn:
        conn.execute(_t("DELETE FROM rc_required_channels WHERE chat = :c"), {"c": str(chat)})
    _RC_CACHE["rows"] = None


def rc_panel():
    chans = get_required_channels(force=True)
    lines = ["📢 کانال‌های اجباری ربات", ""]
    if chans:
        lines.append(f"کاربرها باید توی این {len(chans)} کانال عضو باشن تا از ربات استفاده کنن:")
        lines.append("")
        for i, (chat, _url, label) in enumerate(chans, 1):
            lines.append(f"{i}. {label} ({chat})")
    else:
        lines.append("⚠️ الان هیچ کانال اجباری‌ای تنظیم نشده؛ همه بدون عضویت می‌تونن از ربات استفاده کنن.")
    lines += ["", f"حداکثر {RC_MAX} کانال.", "⚠️ ربات باید توی همه‌ی این کانال‌ها ادمین باشه."]
    rows = [[InlineKeyboardButton(f"🗑 حذف: {label[:28]}", callback_data=f"reqch:del:{chat}")] for chat, _u, label in chans]
    if len(chans) < RC_MAX:
        rows.append([InlineKeyboardButton("➕ افزودن کانال", callback_data="reqch:add")])
    rows.append([InlineKeyboardButton("🔙 پنل مدیریت", callback_data="admin:back")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def reqch_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id):
        await q.answer("دسترسی نداری.", show_alert=True)
        return
    data = q.data or ""
    if data in ("admin:reqch", "reqch:home"):
        if str(context.user_data.get("admin_action", "")).startswith("reqch"):
            context.user_data.pop("admin_action", None)
        await q.answer()
        text, kb = rc_panel()
        await _edit_or_send(q, text, kb)
        return
    if data == "reqch:add":
        if len(get_required_channels(force=True)) >= RC_MAX:
            await q.answer(f"حداکثر {RC_MAX} کانال مجازه؛ اول یکی رو حذف کن.", show_alert=True)
            return
        context.user_data["admin_action"] = "reqch:add"
        context.user_data["reqch_panel"] = (q.message.chat_id, q.message.message_id)
        await q.answer()
        await _edit_or_send(
            q,
            "📢 افزودن کانال اجباری\n\nهر کانال رو توی یک خط بفرست:\n"
            "• کانال عمومی: @username یا https://t.me/username\n"
            "• کانال خصوصی: آیدی عددی + لینک دعوت توی یک خط\n"
            "  مثال: -1001234567890 https://t.me/+AbCdEf\n\n"
            "⚠️ ربات باید توی کانال ادمین باشه، وگرنه ثبت نمی‌شه.",
            InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="reqch:home")]]),
        )
        return
    if data.startswith("reqch:delyes:"):
        rc_remove(data[len("reqch:delyes:"):])
        await q.answer("🗑 حذف شد.")
        text, kb = rc_panel()
        await _edit_or_send(q, text, kb)
        return
    if data.startswith("reqch:del:"):
        chat = data[len("reqch:del:"):]
        await q.answer()
        await _edit_or_send(
            q,
            f"🗑 مطمئنی این کانال از لیست اجباری‌ها حذف بشه؟\n\n{chat}",
            InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ بله، حذف کن", callback_data=f"reqch:delyes:{chat}"),
                InlineKeyboardButton("↩️ نه", callback_data="reqch:home"),
            ]]),
        )
        return
    await q.answer()


async def reqch_handle_text(update, context, text):
    msg = update.message
    ref = context.user_data.get("reqch_panel")
    wait = await msg.reply_text("⏳ دارم کانال‌ها رو چک می‌کنم...")
    channels, errors = await gw_parse_channels(context.bot, text)
    try:
        await wait.delete()
    except Exception:
        pass
    if errors or not channels:
        context.user_data["admin_action"] = "reqch:add"
        await msg.reply_text(
            ("\n".join(errors) if errors else "❌ هیچ کانال معتبری پیدا نشد.")
            + "\n\nدوباره بفرست یا توی پنل «🔙 بازگشت» رو بزن.",
            **reply_kwargs(msg),
        )
        return
    existing = {str(c[0]) for c in get_required_channels(force=True)}
    new = [c for c in channels if str(c["chat"]) not in existing]
    if len(existing) + len(new) > RC_MAX:
        context.user_data["admin_action"] = "reqch:add"
        await msg.reply_text(
            f"❌ حداکثر {RC_MAX} کانال مجازه (الان {len(existing)} تا داری). تعداد کمتری بفرست.",
            **reply_kwargs(msg),
        )
        return
    if new:
        rc_add([
            {"chat": c["chat"], "url": c.get("url") or "", "label": f"📢 عضویت در {c.get('title') or c['chat']}"}
            for c in new
        ])
    context.user_data.pop("reqch_panel", None)
    ptext, kb = rc_panel()
    note = f"✅ {len(new)} کانال اضافه شد." if new else "ℹ️ همه‌ی این کانال‌ها از قبل توی لیست بودن."
    sent = False
    if ref:
        try:
            await context.bot.edit_message_text(chat_id=ref[0], message_id=ref[1], text=note + "\n\n" + ptext, reply_markup=kb)
            sent = True
        except Exception:
            pass
    if not sent:
        await msg.reply_text(note + "\n\n" + ptext, reply_markup=kb)


async def is_member(bot, user_id: int, channel=None) -> bool:
    channel = channel or REQUIRED_CHANNEL
    try:
        m = await bot.get_chat_member(channel, user_id)
        return m.status in ("member", "administrator", "creator") or bool(getattr(m, "is_member", False))
    except Exception as e:
        logger.warning("Membership check failed for %s: %s", channel, e)
        return False


async def is_member_all(bot, user_id: int) -> bool:
    for channel, _url, _label in get_required_channels():
        if not channel:
            continue
        if not await is_member(bot, user_id, channel):
            return False
    return True


def join_keyboard():
    rows = [[InlineKeyboardButton(label, url=url)] for channel, url, label in get_required_channels() if channel and url]
    rows.append([InlineKeyboardButton("✅ عضو شدم، بررسی کن", callback_data="check_membership")])
    return InlineKeyboardMarkup(rows)


async def require_membership(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    # هر زمان ربات یک پیام/دستور از گروه دریافت کرد، گروه را برای رویدادهای دوره‌ای ثبت کن.
    if update.effective_chat and update.effective_chat.type in ("group", "supergroup"):
        session = get_session()
        try:
            row, _created = get_or_create_group_chat(session, update.effective_chat.id, update.effective_chat.title)
            if not _created:
                row.active = 1
                row.title = update.effective_chat.title or row.title
            session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()
    user = update.effective_user
    if user is None:
        return False
    if user.id in ADMIN_IDS:
        return True
    if await is_member_all(context.bot, user.id):
        return True
    text = "🔒 برای استفاده از ربات اول باید عضو کانال‌های زیر بشی.\n\nبعد از عضویت روی «عضو شدم، بررسی کن» بزن."
    if update.callback_query:
        await update.callback_query.answer("🔒 اول باید عضو کانال‌های اجباری بشی.", show_alert=True)
        # توی گروه پیام اصلی (جغد، روباه زخمی، پنل‌ها) نباید با پیام عضویت جایگزین بشه؛ فقط توی پیوی ادیت می‌شه
        _cq_msg = update.callback_query.message
        if _cq_msg is not None and getattr(_cq_msg.chat, "type", "private") == "private":
            try:
                await _cq_msg.edit_text(text, reply_markup=join_keyboard())
            except Exception:
                pass
    elif update.message:
        await update.message.reply_text(text, reply_markup=join_keyboard(), **reply_kwargs(update.message))
    return False

# ---------- کاربران ----------

def user_level_requirement(level):
    """تعداد روب‌روب تجمعی لازم برای رسیدن به هر سطح کاربر."""
    level = max(1, int(level))
    req = {
        1: 0, 2: 5, 3: 15, 4: 40, 5: 70, 6: 115, 7: 175, 8: 250,
        9: 350, 10: 500, 11: 700, 12: 950, 13: 1250, 14: 1650,
        15: 2150, 16: 2600, 17: 3600, 18: 4600, 19: 5800, 20: 7250,
    }
    if level <= 20:
        return req[level]
    # ادامه نامحدود بعد از سطح 20 با رشد تدریجی.
    value = req[20]
    step = 900
    for lv in range(21, level + 1):
        value += step
        step += 250
    return value

def user_level_from_roobrub(count):
    count=max(0,int(count or 0))
    level=1
    while user_level_requirement(level+1)<=count:
        level+=1
    return level

def get_or_create_user(session, tg_user):
    user = session.get(User, tg_user.id)
    if user is None:
        user = User(
            telegram_id=tg_user.id,
            username=tg_user.username,
            first_name=tg_user.first_name,
            points=0,
            total_earned=0,
            level=1,
            fox_name="مکار",
            fox_level=1,
            fox_belly=3,
            fox_belly_capacity=3,
            fox_points=0,
            fox_storage=0,
            fox_total_earned=0,
            fox_production_remainder=0.0,
        fox_claim_count=0, hunt_count=0, fox_rescued_count=0, fox_prestige_count=0,
            fox_last_hunger_at=now_utc(),
            wheel_last_spin_at=None,
            wheel_last_reward=None,
        )
        session.add(user)
        session.commit()
    else:
        changed = False
        if user.username != tg_user.username:
            user.username = tg_user.username; changed = True
        if user.first_name != tg_user.first_name:
            user.first_name = tg_user.first_name; changed = True
        if not user.fox_name:
            user.fox_name = "مکار"; changed = True
        if not user.fox_level or user.fox_level < 1:
            user.fox_level = 1; changed = True
        if user.fox_belly is None:
            user.fox_belly = 3; changed = True
        _belly_cap = fox_belly_capacity_for(user.fox_level)
        if user.fox_belly_capacity != _belly_cap:
            user.fox_belly_capacity = _belly_cap; changed = True   # ظرفیت همیشه از روی لول روباه محاسبه می‌شود (سقف ۱۵)
        if int(user.fox_belly or 0) > _belly_cap:
            user.fox_belly = _belly_cap; changed = True
        if user.fox_points is None:
            user.fox_points = 0; changed = True
        if user.fox_storage is None:
            user.fox_storage = 0; changed = True
        if user.fox_total_earned is None:
            user.fox_total_earned = 0; changed = True
        if user.fox_production_remainder is None:
            user.fox_production_remainder = 0.0; changed = True
        if user.fox_claim_count is None: user.fox_claim_count = 0; changed = True
        if user.hunt_count is None: user.hunt_count = 0; changed = True
        if user.fox_rescued_count is None: user.fox_rescued_count = 0; changed = True
        if user.fox_prestige_count is None: user.fox_prestige_count = 0; changed = True
        if user.fox_last_hunger_at is None: user.fox_last_hunger_at = now_utc(); changed = True
        if not hasattr(user, 'wheel_last_spin_at'): pass
        if user.wheel_last_reward is None: user.wheel_last_reward = None
        calculated = user_level_from_roobrub(user.fox_claim_count or 0)
        if user.level != calculated:
            user.level = calculated; changed = True
        if changed:
            session.commit()
    return user


def get_or_create_user_by_id(session, telegram_id):
    """برای مواردی که فقط آیدی عددی کاربر داریم و آبجکت تلگرامش رو نداریم (مثلاً گیرنده روب پوینت)."""
    user = session.get(User, telegram_id)
    if user is None:
        user = User(
            telegram_id=telegram_id,
            username=None,
            first_name=None,
            points=0,
            total_earned=0,
            level=1,
            fox_name="مکار",
            fox_level=1,
            fox_belly=3,
            fox_belly_capacity=3,
            fox_points=0,
            fox_storage=0,
            fox_total_earned=0,
            fox_production_remainder=0.0,
            fox_claim_count=0, hunt_count=0, fox_rescued_count=0, fox_prestige_count=0,
            fox_last_hunger_at=now_utc(),
            wheel_last_spin_at=None,
            wheel_last_reward=None,
        )
        session.add(user)
        session.commit()
    return user


def add_points(session, user, amount):
    user.points = max(0, user.points + amount)
    if amount > 0:
        user.total_earned += amount
    old = user.level
    user.level = user_level_from_roobrub(user.fox_claim_count or 0)
    return old, user.level


def apply_level_rewards(session, user, old_level, new_level):
    """جایزه روب‌پوینت هر لول؛ فقط برای لول‌های جدید و حداکثر تا 35."""
    rewards = []
    if new_level <= old_level:
        return rewards
    start = max(2, old_level + 1)
    end = new_level
    for lvl in range(start, end + 1):
        reward = fox_level_reward(lvl)
        user.fox_points += reward
        rewards.append((lvl, reward))
    return rewards

# ---------- مریضی روباه ----------

def clear_fox_sickness(user):
    user.fox_sick_since = None
    user.fox_sick_reason = None
    user.fox_sick_treatment = None
    user.fox_sick_doses_given = 0
    user.fox_sick_next_dose_at = None
    user.fox_sick_rest_until = None
    user.fox_sick_rx_code = None
    user.fox_sick_prescribed = None


def _start_fox_sickness(user, now):
    user.fox_sick_since = now
    user.fox_sick_reason = random.choice(FOX_SICK_REASONS)
    user.fox_sick_treatment = None
    user.fox_sick_doses_given = 0
    user.fox_sick_next_dose_at = None
    user.fox_sick_rest_until = None
    user.fox_sick_rx_code = None
    user.fox_sick_prescribed = None
    user.fox_last_sick_at = now


def sync_fox_sickness(user):
    """وضعیت مریضی روباه رو با گذر زمان به‌روز می‌کنه: اگه استراحتش تموم شده خودش خوب می‌شه،
    همون لحظه‌ای که کاربر برای اولین بار لول 6 بشه روباه مریض می‌شه، و از اون به بعد هر بار
    که خوب بشه، دقیقاً 48 ساعت بعد دوباره مریض می‌شه (این چرخه تا آخر ادامه داره).
    مقدار برگشتی یعنی چیزی تغییر کرده یا نه."""
    if (user.level or 1) < FOX_SICK_UNLOCK_LEVEL and not user.fox_sick_since:
        return False   # (اگه پشتیبانی دستی مریضش کرده باشه، حتی زیر لول 6 هم باید درمان و خوب‌شدن کار کنه)
    now = now_utc()
    if vip_no_sickness(user):
        # اسکین خون‌آشامی فعال: روباه هیچ‌وقت مریض نمی‌شود (اگه از قبل مریض بوده، خوب می‌شود).
        if user.fox_sick_since:
            clear_fox_sickness(user)
            return True
        return False
    if user.fox_sick_since:
        if user.fox_sick_treatment == 'rest' and user.fox_sick_rest_until and now >= aware(user.fox_sick_rest_until):
            clear_fox_sickness(user)
            user.fox_last_sick_at = now
            return True
        return False
    last = aware(user.fox_last_sick_at)
    if last is None:
        # اولین باری که کاربر به لول 6 می‌رسه، همون لحظه روباه مریض می‌شه.
        _start_fox_sickness(user, now)
        return True
    if (now - last).total_seconds() >= FOX_SICK_INTERVAL_SECONDS:
        _start_fox_sickness(user, now)
        return True
    return False


# ---- پنل مریضی: عکس + دکتر + داروخونه (همه توی یک پنل) ----

def fox_sick_state(user):
    if user.fox_sick_treatment in ('pill', 'syrup'): return 'dose'
    if user.fox_sick_treatment == 'rest': return 'rest'
    if user.fox_sick_prescribed: return 'buy'
    if user.fox_sick_rx_code: return 'rx'
    return 'start'


_DOC_GREETINGS = [
    "👨🏻‍⚕️ سلام! روباهت رو معاینه کردم.",
    "👨🏻‍⚕️ بفرما بشین؛ روباهت رو با دقت بررسی کردم.",
    "👨🏻‍⚕️ خوش اومدی! معاینه‌ی روباهت تموم شد.",
    "👨🏻‍⚕️ سلام دوست من، نتیجه‌ی معاینه آماده‌ست.",
    "👨🏻‍⚕️ نگران نباش، روباهت رو کامل چک کردم.",
    "👨🏻‍⚕️ درود! تازه از معاینه‌ی روباهت فارغ شدم.",
    "👨🏻‍⚕️ سلام! بعد از چند تا آزمایش سریع، نتیجه رو بهت می‌گم.",
    "👨🏻‍⚕️ قدم روی چشم! روباهت رو معاینه کردم.",
]
_DOC_DIAGNOSES = [
    "🔍 تشخیص: روباهت به‌خاطر {r} مریض شده.",
    "🔍 بعد از معاینه معلوم شد روباهت به‌خاطر {r} حالش بده.",
    "🔍 نتیجه‌ی آزمایش: {r} باعث شده روباهت بیمار بشه.",
    "🔍 علائم نشون می‌ده بیماری روباهت از {r} شروع شده.",
    "🔍 تشخیص من اینه: روباهت درگیر عوارض {r} شده.",
    "🔍 مشکل روباهت از {r} ناشی شده و باید درمان بشه.",
    "🔍 طبق بررسی‌هام، {r} روباهت رو از پا انداخته.",
    "🔍 گزارش معاینه: روباهت بعد از {r} علائم بیماری نشون داده.",
]
_DOC_RX_LABELS = ["📝 نسخه‌ی پزشک:", "📋 کد نسخه‌ی تو:", "🧾 شماره‌ی نسخه:", "📄 نسخه‌ی روباهت:"]
_DOC_CLOSINGS = [
    "🏥 این نسخه رو به داروخونه بده تا روباهت خوب بشه!",
    "🏥 با این نسخه برو داروخونه تا درمان روباهت شروع بشه!",
    "🏥 نسخه رو به داروخونه نشون بده؛ بعدش روباهت زود خوب می‌شه!",
    "🏥 این کد رو به داروخونه بگو تا داروی روباهت رو بدن!",
    "🏥 زودتر نسخه رو به داروخونه برسون تا روباهت سر پا بشه!",
    "🏥 حالا با این نسخه برو داروخونه؛ روباهت منتظرته!",
]


def _sick_tokens(reason, code):
    """متن دکتر به‌صورت تکه‌های کوچک (برای انیمیشن تایپ). کد نسخه یک تکه‌ی کامل و تک‌فاصله (قابل کپی) است.
    متن هر بار فرق می‌کند؛ از روی خود کد نسخه انتخاب می‌شود تا هر بار نمایش پنل یک متن ثابت بماند."""
    import html as _html
    c = (str(code) + "000000")[:6]
    d = [int(x) if x.isdigit() else 0 for x in c]
    greeting = _DOC_GREETINGS[(d[0] * 10 + d[1]) % len(_DOC_GREETINGS)]
    diagnosis = _DOC_DIAGNOSES[(d[2] * 10 + d[3]) % len(_DOC_DIAGNOSES)].format(r=reason)
    label = _DOC_RX_LABELS[(d[4] + d[0]) % len(_DOC_RX_LABELS)]
    closing = _DOC_CLOSINGS[(d[5] * 10 + d[1]) % len(_DOC_CLOSINGS)]
    temp = f"{38 + (d[3] % 3)}.{d[4]}"
    pulse = 95 + d[5] * 4 + d[2]
    pre = (f"╭━━  🩺 مطب دکتر روباهیو  ━━╮\n\n"
           f"{greeting}\n\n"
           f"{diagnosis}\n"
           f"🌡 تب: {temp} درجه  |  💓 نبض: {pulse}\n\n"
           f"{label}\n")
    post = f"\n\n{closing}"
    toks = [_html.escape(t) for t in re.findall(r'\S+\s*', pre)]
    toks.append(f"<code>{code}</code>\n\n")
    toks += [_html.escape(t) for t in re.findall(r'\S+\s*', post)]
    return toks


def fox_doctor_text(user):
    return ''.join(_sick_tokens(user.fox_sick_reason or "یه دلیل نامعلوم", user.fox_sick_rx_code or "------"))


def _nice_duration(sec):
    sec = int(sec)
    return f"{sec // 60} دقیقه" if sec % 60 == 0 else format_duration(sec)


def _treatment_details(t):
    info = FOX_TREATMENTS[t]
    if t == 'pill':
        return f"💊 قرص — {info['doses']} عدد؛ هر {_nice_duration(info['interval'])} یکی"
    if t == 'syrup':
        return f"🧴 شربت — {info['doses']} نوبت؛ هر {_nice_duration(info['interval'])} یک بار"
    if t == 'potion':
        return "🥣 معجون — فقط ۱ بار"
    return f"💤 استراحت کردن — رایگان؛ {_nice_duration(FOX_REST_DURATION_SECONDS)} روباهت می‌خوابه و بعدش خودکار خوب می‌شه"


def fox_sick_view(user, note=''):
    """(متن HTML، کیبورد) مناسب مرحله‌ی فعلی درمان؛ از روی دیتابیس ساخته می‌شود."""
    uid = user.telegram_id
    state = fox_sick_state(user)
    if state == 'start':
        return ("<b>روباه شما مریض شده است 🤒 برای بهبود باید به دکتر مراجعه کنی</b>",
                InlineKeyboardMarkup([[InlineKeyboardButton("مراجعه به پزشک🩺", callback_data=f"foxsick:doctor:{uid}")]]))
    if state == 'rx':
        return (fox_doctor_text(user),
                InlineKeyboardMarkup([[InlineKeyboardButton("رفتن به داروخونه🌡", callback_data=f"foxsick:pharm:{uid}")]]))
    if state == 'buy':
        t = user.fox_sick_prescribed
        info = FOX_TREATMENTS[t]
        price_line = f"💰 قیمت کل: {info['price']:,} روب‌پوینت" if info['price'] else "💰 قیمت: رایگان"
        if t == 'potion' and int(user.potion_count or 0) > 0:
            label = "🥣 استفاده از معجون موجودی"
            price_line = "💰 معجون توی انبارت هست؛ رایگان مصرف می‌شه"
        elif t == 'rest':
            label = "💤 شروع استراحت"
        else:
            label = f"💳 خرید {info['emoji']} ({info['price']:,})"
        return (f"{note}╭━━  🏥 داروخونه روباهیو  ━━╮\n\n"
                f"✅ نسخه تأیید شد.\n"
                f"🩺 دکتر برای روباهت این رو تجویز کرده:\n\n"
                f"{_treatment_details(t)}\n{price_line}",
                InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=f"foxsick:buy:{uid}")]]))
    if state == 'dose':
        t = user.fox_sick_treatment
        info = FOX_TREATMENTS[t]
        given = int(user.fox_sick_doses_given or 0)
        txt = f"{note}{info['emoji']} درمان با {info['name']}\n\n✅ دوز {given}/{info['doses']} داده شد.\n"
        nxt = aware(user.fox_sick_next_dose_at)
        if nxt and now_utc() < nxt:
            txt += f"⏳ دوز بعدی {format_duration(int((nxt - now_utc()).total_seconds()))} دیگه."
        else:
            txt += "👇 دوز بعدی رو بده."
        return (txt, InlineKeyboardMarkup([[InlineKeyboardButton(f"{info['emoji']} دادن {info['name']}", callback_data=f"foxsick:dose:{uid}")]]))
    # rest
    remaining = max(0, int((aware(user.fox_sick_rest_until) - now_utc()).total_seconds())) if user.fox_sick_rest_until else 0
    return (f"{note}💤❄️ روباهت کنار شومینه خوابیده؛ {format_duration(remaining)} دیگه خودش خوب می‌شه.",
            InlineKeyboardMarkup([[InlineKeyboardButton("🔄 بررسی", callback_data=f"foxsick:back:{uid}")]]))


async def sick_edit(bot, chat_id, mid, is_photo, text, kb=None):
    """پنل مریضی (عکس‌دار → کپشن، بدون عکس → متن) را ویرایش می‌کند."""
    try:
        if is_photo:
            await bot.edit_message_caption(chat_id=chat_id, message_id=mid, caption=text, parse_mode='HTML', reply_markup=kb)
        else:
            await bot.edit_message_text(chat_id=chat_id, message_id=mid, text=text, parse_mode='HTML', reply_markup=kb)
        return True
    except BadRequest as e:
        if 'not modified' in str(e).lower(): return True
        logger.warning("sick panel edit failed: %s", e)
    except Exception as e:
        logger.warning("sick panel edit failed: %s", e)
    return False


async def send_fox_sick_panel(message, user):
    """پنل مریضی را با عکس (حجم کم، با file_id کش‌شده) می‌فرستد؛ اگر عکس نبود فقط متن."""
    global _FOX_SICK_FILE_ID
    text, kb = fox_sick_view(user)
    kw = reply_kwargs(message)
    try:
        if _FOX_SICK_FILE_ID:
            await message.reply_photo(_FOX_SICK_FILE_ID, caption=text, parse_mode='HTML', reply_markup=kb, **kw)
            return
        if os.path.exists(FOX_SICK_IMAGE):
            with open(FOX_SICK_IMAGE, 'rb') as fh:
                sent = await message.reply_photo(fh, caption=text, parse_mode='HTML', reply_markup=kb, **kw)
            if sent and sent.photo: _FOX_SICK_FILE_ID = sent.photo[-1].file_id
            return
    except Exception as e:
        logger.warning("sick panel photo failed: %s", e)
        _FOX_SICK_FILE_ID = None
    await message.reply_text(text, parse_mode='HTML', reply_markup=kb, **kw)


async def guard_fox_sickness(update, context, session, user):
    """اگه روباه مریضه، پنل درمان رو نشون می‌ده و True برمی‌گردونه (یعنی کار دیگه‌ای انجام نشه)."""
    if sync_fox_sickness(user):
        session.commit()
    if not user.fox_sick_since:
        return False
    if update.message:
        await send_fox_sick_panel(update.message, user)
    elif update.callback_query:
        await update.callback_query.answer("🤒 روباهت مریضه؛ اول درمانش کن.", show_alert=True)
    return True


async def _fox_doctor_typing(bot, chat_id, mid, is_photo, user_data, reason, code):
    """متن دکتر را تکه‌تکه می‌نویسد (انگار یک نفر داره تایپ می‌کنه)."""
    try:
        toks = _sick_tokens(reason, code)
        steps = 10
        size = max(1, -(-len(toks) // steps))
        k = size
        while k < len(toks):
            ok = await sick_edit(bot, chat_id, mid, is_photo, ''.join(toks[:k]) + " ▌", None)
            if not ok: break
            await asyncio.sleep(1.2)
            k += size
    except Exception as e:
        logger.warning("doctor typing: %s", e)
    finally:
        user_data.pop('sick_busy', None)
    text = ''.join(_sick_tokens(reason, code))
    uid = user_data.get('_sick_uid')
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("رفتن به داروخونه🌡", callback_data=f"foxsick:pharm:{uid}")]])
    await sick_edit(bot, chat_id, mid, is_photo, text, kb)


async def _fox_walk_to_pharmacy(bot, chat_id, mid, is_photo, user_data, uid):
    try:
        await asyncio.sleep(5)
        user_data['sick_rx_wait'] = {'chat': chat_id, 'mid': mid, 'photo': is_photo}
        await sick_edit(bot, chat_id, mid, is_photo,
                        "🏥 داروخونه روباهیو\n\n📝 لطفاً نسخه پزشک رو وارد کن (کد ۶ رقمی).\n✍️ کد رو در جواب همین پنل بفرست.",
                        InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"foxsick:back:{uid}")]]))
    finally:
        user_data.pop('sick_busy', None)


async def fox_sick_rest_done(context):
    d = context.job.data or {}
    session = get_session()
    try:
        user = session.query(User).filter(User.telegram_id == d.get('uid')).first()
        if not user: return
        if sync_fox_sickness(user): session.commit()
        if user.fox_sick_since: return
    finally:
        session.close()
    await sick_edit(context.bot, d['chat'], d['mid'], d.get('photo', False), "🎉 روباهت از خواب بیدار شد و کامل خوب شد!", None)


def _pick_prescription(user):
    pts = int(user.fox_points or 0)
    opts = [k for k, v in FOX_TREATMENTS.items()
            if v['price'] <= pts or k == 'rest' or (k == 'potion' and int(user.potion_count or 0) > 0)]
    return random.choice(opts)


async def fox_sickness_button(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if len(parts) != 3: return
    _, choice, owner_s = parts
    owner_id = int(owner_s)
    if q.from_user.id != owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.", show_alert=True); return
    if not await require_membership(update, context): return
    chat_id = q.message.chat_id; mid = q.message.message_id; is_photo = bool(q.message.photo)
    ud = context.user_data
    session = get_session()
    try:
        user = get_or_create_user(session, q.from_user)
        sync_fox_sickness(user)
        if not user.fox_sick_since:
            session.commit()
            await q.answer("🎉 روباهت از قبل خوب شده!", show_alert=True)
            await sick_edit(context.bot, chat_id, mid, is_photo, "🎉 روباهت خوبه و آماده‌ی کاره!", None)
            return
        now = now_utc()
        state = fox_sick_state(user)

        async def show(note=''):
            t, k = fox_sick_view(user, note)
            await sick_edit(context.bot, chat_id, mid, is_photo, t, k)

        if ud.get('sick_busy') and choice in ('doctor', 'pharm'):
            await q.answer(); return

        if choice in ('back', 'pill', 'syrup', 'potion', 'rest'):
            ud.pop('sick_rx_wait', None); ud.pop('sick_rx_ok', None)
            await q.answer(); await show(); return

        if choice == 'doctor':
            if state != 'start':
                await q.answer(); await show(); return
            code = ''.join(secrets.choice('0123456789') for _ in range(6))
            user.fox_sick_rx_code = code
            session.commit()
            await q.answer()
            ud['sick_busy'] = True; ud['_sick_uid'] = owner_id
            asyncio.create_task(_fox_doctor_typing(context.bot, chat_id, mid, is_photo, ud, user.fox_sick_reason or "یه دلیل نامعلوم", code))
            return

        if choice == 'pharm':
            if state != 'rx':
                await q.answer(); await show(); return
            await q.answer()
            ud['sick_busy'] = True
            await sick_edit(context.bot, chat_id, mid, is_photo, "🚶 شما درحال رفتن به داروخونه هستید...", None)
            asyncio.create_task(_fox_walk_to_pharmacy(context.bot, chat_id, mid, is_photo, ud, owner_id))
            return

        if choice in ('rxyes', 'rxno'):
            if state != 'rx' or not ud.get('sick_rx_ok'):
                await q.answer(); await show(); return
            ud.pop('sick_rx_ok', None)
            if choice == 'rxno':
                ud['sick_rx_wait'] = {'chat': chat_id, 'mid': mid, 'photo': is_photo}
                await q.answer()
                await sick_edit(context.bot, chat_id, mid, is_photo,
                                "🏥 داروخونه روباهیو\n\n📝 لطفاً نسخه پزشک رو وارد کن (کد ۶ رقمی).\n✍️ کد رو در جواب همین پنل بفرست.",
                                InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"foxsick:back:{owner_id}")]]))
                return
            user.fox_sick_prescribed = _pick_prescription(user)
            session.commit()
            await q.answer(); await show(); return

        if choice == 'buy':
            if state != 'buy':
                await q.answer(); await show(); return
            t = user.fox_sick_prescribed
            info = FOX_TREATMENTS[t]
            if t == 'potion' and int(user.potion_count or 0) > 0:
                user.potion_count -= 1
            elif info['price'] > 0:
                if int(user.fox_points or 0) < info['price']:
                    await q.answer(f"❌ روب‌پوینت کافی نداری؛ {info['price']:,} لازمه.", show_alert=True); return
                user.fox_points -= info['price']
            user.fox_sick_prescribed = None
            if t == 'rest':
                user.fox_sick_treatment = 'rest'
                user.fox_sick_rest_until = now + timedelta(seconds=FOX_REST_DURATION_SECONDS)
                session.commit()
                await q.answer("💤 روباهت خوابید.")
                try:
                    context.job_queue.run_once(fox_sick_rest_done, FOX_REST_DURATION_SECONDS + 2,
                                               data={'uid': owner_id, 'chat': chat_id, 'mid': mid, 'photo': is_photo})
                except Exception as e:
                    logger.warning("rest job: %s", e)
                await show(); return
            if t == 'potion':
                clear_fox_sickness(user); user.fox_last_sick_at = now
                session.commit()
                await q.answer("🥣 روباهت کامل خوب شد!")
                await sick_edit(context.bot, chat_id, mid, is_photo, "🎉 روباهت با معجون 🥣 کامل خوب شد!", None); return
            user.fox_sick_treatment = t
            user.fox_sick_doses_given = 0
            user.fox_sick_next_dose_at = None
            session.commit()
            await q.answer("✅ خریدی!")
            await show("✅ دارو رو خریدی.\n\n"); return

        if choice == 'dose':
            if state != 'dose':
                await q.answer(); await show(); return
            t = user.fox_sick_treatment
            info = FOX_TREATMENTS[t]
            nxt = aware(user.fox_sick_next_dose_at)
            if nxt and now < nxt:
                await q.answer(f"🧣 هنوز داره گرم می‌شه! {format_duration(int((nxt - now).total_seconds()))} دیگه دوباره می‌تونی بدی.", show_alert=True); return
            user.fox_sick_doses_given = int(user.fox_sick_doses_given or 0) + 1
            user.fox_sick_next_dose_at = now + timedelta(seconds=info['interval'])
            if user.fox_sick_doses_given >= info['doses']:
                clear_fox_sickness(user); user.fox_last_sick_at = now
                session.commit()
                await q.answer("🎉 روباهت خوب شد!")
                await sick_edit(context.bot, chat_id, mid, is_photo, f"{info['emoji']} دوز آخر رو دادی و روباهت کامل خوب شد! 🎉", None); return
            session.commit()
            await q.answer(f"{info['emoji']} دادی!")
            await show(); return
    finally:
        session.close()


async def sick_rx_text(update, context):
    """کد ۶ رقمی نسخه را (در جواب پنل داروخونه) می‌گیرد و تأیید را توی همون پنل نشان می‌دهد."""
    wait = context.user_data.get('sick_rx_wait')
    msg = update.message
    if not wait or not msg or not msg.text or not update.effective_user: return
    if update.effective_chat.id != wait['chat']: return
    t = msg.text.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    if not re.fullmatch(r'\d{6}', t): return
    uid = update.effective_user.id
    session = get_session()
    try:
        user = session.get(User, uid)
        if not user: return
        if not user.fox_sick_since or fox_sick_state(user) != 'rx':
            context.user_data.pop('sick_rx_wait', None); return
        if t != (user.fox_sick_rx_code or ''):
            await sick_edit(context.bot, wait['chat'], wait['mid'], wait.get('photo', False),
                            "❌ کد نسخه اشتباهه.\n\n📝 دوباره کد ۶ رقمی رو در جواب همین پنل بفرست.",
                            InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"foxsick:back:{uid}")]]))
            raise ApplicationHandlerStop
        context.user_data.pop('sick_rx_wait', None)
        context.user_data['sick_rx_ok'] = True
        await sick_edit(context.bot, wait['chat'], wait['mid'], wait.get('photo', False),
                        f"🏥 داروخونه روباهیو\n\n🔢 کد نسخه: <code>{t}</code>\n\n❓ آیا مطمئن هستید این نسخه پزشک شماست؟",
                        InlineKeyboardMarkup([[InlineKeyboardButton("✅ بله", callback_data=f"foxsick:rxyes:{uid}"),
                                               InlineKeyboardButton("❌ خیر", callback_data=f"foxsick:rxno:{uid}")]]))
        raise ApplicationHandlerStop
    finally:
        session.close()

# ---------- زندان روبی و قاچاق روباهیو ----------
def _jail_time_left(user):
    if not user.jail_until:
        return 0
    return max(0, int((aware(user.jail_until) - now_utc()).total_seconds()))


def jail_duration_text(seconds):
    seconds=max(0,int(seconds))
    m,s=divmod(seconds,60); h,m=divmod(m,60)
    if h: return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def jail_keyboard(user_id, payable=True):
    rows = [[InlineKeyboardButton("✏️ نوشتن خاطره", callback_data=f"jail:memory:{user_id}")]]
    if payable:   # حبس پشتیبانی جریمه ندارد؛ دکمه‌ی پرداخت جریمه فقط برای حبس‌های دارای جریمه است
        rows.append([InlineKeyboardButton("💸 پرداخت جریمه", callback_data=f"jail:pay:{user_id}")])
        rows.append([InlineKeyboardButton("💳 پرداخت با کارت بانکی", callback_data=f"jail:bank:{user_id}")])
    return InlineKeyboardMarkup(rows)


def jail_wall_memory_text(session, user):
    row=session.query(JailWallMemory).filter(JailWallMemory.author_id != user.telegram_id).order_by(JailWallMemory.created_at.desc()).first()
    if row:
        memory=row.text
        author=f"{row.author_id}"
    else:
        memory="هنوز خاطره‌ای از روباه‌های دیگر روی دیوار نوشته نشده."
        author="—"
    arrested=jalali_datetime_str(tehran_dt(user.jail_arrested_at)) if user.jail_arrested_at else "—"
    total=session.query(User).filter(User.jail_until != None).count()
    left=_jail_time_left(user)
    fine=int(user.jail_fine or 0)
    if fine > 0:
        fine_block=(f"🏦 جریمه نقدی : {fine:,} روب‌پوینت 🪙\\n"
                    "┘─ میتونید با پرداخت جریمه از زندان آزاد شوید\\n\\n")
    else:
        fine_block=("🔒 این حبس توسط پشتیبانی اعمال شده و جریمه نقدی ندارد\\n"
                    "┘─ فقط با پایان مدت حبس یا آزادی توسط پشتیبانی آزاد می‌شوی\\n\\n")
    return (\
        "🦊 زندان روبی ⛓️\\n\\n"
        "🚨 شما روباه بدی بودین و زندانی شدید ❗️\\n\\n"
        f"📝 دلیل حبس : {user.jail_reason or 'تخلف در روباهیو'}\\n"
        f"⏳ مدت حبس : {jail_duration_text(left)}\\n"
        f"{fine_block}"
        f"👮 دستگیر شده در : {arrested}\\n\\n"
        f"👥 تعداد کل زندانیان : {total}\\n\\n"
        "✏️ خاطرات نوشته شده روی دیوار سلول\\n"
        f"✍️ خاطره : {memory}\\n"
        f"┘─ نوشته شده توسط : {author}"
    ).replace("\\n", "\n")


def free_jail_text():
    return "🦊 زندان روبی ⛓️\\n\\n😇 شما روباهی ناناز و خوبی هستی!\\nآزادانه و بدون هیچ مشکلی زندانی نیستی، پس با خیال راحت روب روب کن!".replace("\\n", "\n")


async def jail_command(update, context):
    if not await require_membership(update, context): return
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        if not await _active_jail(session,user):
            await update.message.reply_text(free_jail_text(), **reply_kwargs(update.message)); return
        text=jail_wall_memory_text(session,user)
        kb=jail_keyboard(user.telegram_id, payable=int(user.jail_fine or 0) > 0)
    finally: session.close()
    await update.message.reply_text(text,reply_markup=kb,**reply_kwargs(update.message))


async def jail_button(update,context):
    q=update.callback_query
    parts=(q.data or '').split(':')
    if len(parts)!=3: return
    action=parts[1]; owner_id=int(parts[2])
    if q.from_user.id!=owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.",show_alert=True); return
    session=get_session()
    try:
        user=get_or_create_user(session,q.from_user)
        if not await _active_jail(session,user):
            await q.answer("😇 دیگر زندانی نیستی.",show_alert=True); return
        if action=='memory':
            context.user_data['jail_memory_wait']=True
            await q.answer()
            await q.message.reply_text("✏️ خاطره‌ای کوتاه برای دیوار زندان بنویس؛ خاطره‌ات برای یک زندانی دیگر نمایش داده می‌شود.")
            return
        if action=='bank':
            fine=int(user.jail_fine or 0)
            if fine<=0:
                await q.answer("🔒 این حبس توسط پشتیبانی است و با پرداخت جریمه باز نمی‌شود.",show_alert=True); return
            account=session.query(BankAccount).filter(BankAccount.user_id==user.telegram_id).first()
            if not account:
                await q.answer("🏦 حساب بانکی روبی نداری؛ از «پرداخت جریمه» با روب‌پوینت کیف پولت استفاده کن.",show_alert=True); return
            apply_bank_interest(account,session); session.commit()
            context.user_data.pop('fine_bank_wait',None)
            context.user_data['jail_bank_wait']=True
            _clean,_ents=bank_send_kwargs(user,account,fine_bank_prompt_text(fine,int(user.fox_points or 0),int(account.balance or 0),"⛓️ جریمه‌ی زندان"))
            await q.answer()
            await q.message.edit_text(_clean,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت",callback_data=f"jail:bankcancel:{owner_id}")]]),entities=_ents)
            return
        if action=='bankcancel':
            context.user_data.pop('jail_bank_wait',None)
            await q.answer()
            await q.message.edit_text(jail_wall_memory_text(session,user),reply_markup=jail_keyboard(user.telegram_id,payable=int(user.jail_fine or 0)>0))
            return
        if action=='pay':
            fine=int(user.jail_fine or 0)
            if fine<=0:
                await q.answer("🔒 این حبس توسط پشتیبانی است و با پرداخت جریمه باز نمی‌شود.",show_alert=True); return
            if int(user.fox_points or 0)<fine:
                await q.answer(f"❌ روب‌پوینت کافی نداری. جریمه: {fine:,}",show_alert=True); return
            user.fox_points-=fine
            user.jail_until=None; user.jail_reason=None; user.jail_fine=0; user.jail_arrested_at=None
            session.commit()
            await q.answer("✅ جریمه پرداخت شد و آزاد شدی!")
            await q.message.edit_text(free_jail_text())
    finally: session.close()


async def handle_jail_memory_text(update,context):
    if not update.message or not update.message.text or not context.user_data.get('jail_memory_wait'):
        return False
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        if not await _active_jail(session,user):
            context.user_data.pop('jail_memory_wait',None); return False
        text=update.message.text.strip()
        # هر کاربر در کل فقط یک بار اجازه‌ی نوشتن خاطره روی دیوار زندان را دارد.
        already = session.query(JailWallMemory).filter(JailWallMemory.author_id == user.telegram_id).first()
        if already:
            context.user_data.pop('jail_memory_wait',None)
            await update.message.reply_text('🧱 تو قبلاً خاطره‌ات را روی دیوار زندان نوشته‌ای؛ هر کاربر فقط یک بار می‌تواند بنویسد.', **reply_kwargs(update.message))
            return True
        if len(text)<2 or len(text)>300:
            await update.message.reply_text("❌ خاطره باید بین ۲ تا ۳۰۰ کاراکتر باشد.",**reply_kwargs(update.message)); return True
        session.add(JailWallMemory(author_id=user.telegram_id,text=text,created_at=now_utc()))
        session.commit(); context.user_data.pop('jail_memory_wait',None)
        await update.message.reply_text("✍️ خاطره‌ات روی دیوار سلول نوشته شد. برای یک زندانی دیگر نمایش داده می‌شود.",**reply_kwargs(update.message))
        return True
    finally: session.close()


async def complete_smuggling(session, record):
    """نتیجه‌ی قاچاق فقط وقتی تعیین می‌شود که کاربر خودش «قاچاق روبی» را بنویسد (هیچ پیام یا تسویه‌ی خودکاری نیست).
    موفق: وضعیت ready می‌شود و کاربر باید دکمه‌ی «دریافت دستمزد» را بزند. ناموفق: همان لحظه زندان."""
    if record.status!='pending' or now_utc() < aware(record.completes_at): return None
    user=session.get(User,record.user_id)
    if not user:
        record.status='success'; record.reward=0; session.commit(); return None
    if random.random()*100 < smuggling_risk_percent(record.count):
        record.status='caught'
        record.reward=vip_smuggle_refund(user, int(record.count)*smuggling_price(record))   # اسکین خون‌آشامی: ۲۵٪ برمی‌گردد
        if record.reward > 0:
            user.fox_points=int(user.fox_points or 0)+int(record.reward)
        user.jail_until=now_utc()+timedelta(seconds=SMUGGLING_JAIL_SECONDS)
        user.jail_reason=('قاچاق کردن جغدهای پیر و بدبخت' if getattr(record,'kind','fox')=='owl' else 'قاچاق کردن روباه های بی گناه')
        user.jail_fine=SMUGGLING_FINE
        user.jail_arrested_at=now_utc()
        session.commit()
        return ('caught',user,record)
    record.status='ready'; record.reward=int(record.count)*smuggling_price(record)
    session.commit()
    return ('success',user,record)


def smuggling_price(rec_or_kind):
    kind=rec_or_kind if isinstance(rec_or_kind,str) else getattr(rec_or_kind,'kind','fox')
    return SMUGGLING_PRICE_PER_OWL if kind=='owl' else SMUGGLING_PRICE_PER_FOX


def smuggling_stock(user,kind):
    return int(user.owl_catch_count or 0) if kind=='owl' else int(user.injured_fox_stock or 0)


def smuggling_success_text(rec):
    if getattr(rec,'kind','fox')=='owl':
        return (f"🦉 قاچاق جغد پیر با موفقیت انجام شد! 🥷\n\n🦉 {rec.count} جغد قاچاق شد.\n"
                f"💰 دستمزد: {int(rec.reward):,} روب‌پوینت 🪙\n\n👇 برای گرفتن دستمزد دکمه‌ی زیر رو بزن")
    return (f"🦊 قاچاق روباهیو با موفقیت انجام شد! 🥷\n\n🥩 {rec.count} روباه قاچاق شد.\n"
            f"💰 دستمزد: {int(rec.reward):,} روب‌پوینت 🪙\n\n👇 برای گرفتن دستمزد دکمه‌ی زیر رو بزن")


def smuggling_success_keyboard(user_id, rec_id):
    return InlineKeyboardMarkup([[InlineKeyboardButton("💰 دریافت دستمزد", callback_data=f"smuggle:claim:{user_id}:{rec_id}")]])


def smuggling_caught_text(rec):
    refund=int(rec.reward or 0)
    if getattr(rec,'kind','fox')=='owl':
        base=("فکر کردی با قاچاق کردن این جغدای پیر و بدبخت به جایی میرسی؟ تو گیر افتادی🚔⛓️\n\n"
              "برای دیدن سلولت بنویس «زندان روبی».")
    else:
        base=("روباه زرنگ و باهوش فکر کردی با قاچاق هم نوعات موفق میشی؟ تو گیر افتادی🚔⛓️\n\n"
              "برای دیدن سلولت بنویس «زندان روبی».")
    return base+(f"\n\n🧛🏻‍♀️ اسکین خون‌آشامی: {refund:,} روب‌پوینت (۲۵٪ مبلغ قاچاق) به حسابت برگشت." if refund else "")


def smuggling_status_text(user,record):
    left=max(0,int((aware(record.completes_at)-now_utc()).total_seconds()))
    if getattr(record,'kind','fox')=='owl':
        return (f"🦉 قاچاق جغد پیر 🥷\n\n✨ تعداد جغدهای قاچاقی : {record.count} / {SMUGGLING_MAX}\n"
                f"🦉 تعداد کل جغدهای تو : {int(user.owl_catch_count or 0)}\n\n"
                f"⏳ زمان باقی‌مانده : {jail_duration_text(left)}\n\n"
                "┘─ ❓ اگه گیر بیوفتی، میوفتی زندان و هیچی گیرت نمیاد")
    return (f"🦊 قاچاق روباهیو 🥷\n\n✨ تعداد روباه های قاچاقی : {record.count} / {SMUGGLING_MAX}\n"
            f"🩹 تعداد کل روباه های زخمی : {int(user.injured_fox_stock or 0)}\n\n"
            f"⏳ زمان باقی‌مانده : {jail_duration_text(left)}\n\n"
            "┘─ ❓ اگه گیر بیوفتی، میوفتی زندان و هیچی گیرت نمیاد")


def smuggling_select_text(user,count,kind='fox'):
    duration=SMUGGLING_BASE_SECONDS+(count-SMUGGLING_MIN)*SMUGGLING_EXTRA_PER_FOX
    if kind=='owl':
        return (f"🦉 قاچاق جغد پیر 🥷\n\n✨ تعداد جغدهای قاچاقی : {count} / {SMUGGLING_MAX}\n"
                f"🦉 تعداد کل جغدهای تو : {int(user.owl_catch_count or 0)}\n\n"
                f"⏳ زمان مورد نیاز قاچاق : {jail_duration_text(duration)}\n\n"
                "┘─ ❓ اگه گیر بیوفتی، میوفتی زندان و هیچی گیرت نمیاد\n\n"
                "➕ جهت افزودن تعداد جغدهای قاچاقی\n➖ جهت کاهش تعداد جغدهای قاچاقی\n➰ جهت افزودن تمامی جغدهای قاچاقی")
    return (f"🦊 قاچاق روباهیو 🥷\n\n✨ تعداد روباه های قاچاقی : {count} / {SMUGGLING_MAX}\n"
            f"🩹 تعداد کل روباه های زخمی : {int(user.injured_fox_stock or 0)}\n\n"
            f"⏳ زمان مورد نیاز قاچاق : {jail_duration_text(duration)}\n\n"
            "┘─ ❓ اگه گیر بیوفتی، میوفتی زندان و هیچی گیرت نمیاد\n\n"
            "➕ جهت افزودن تعداد روباه های قاچاقی\n➖ جهت کاهش تعداد روباه های قاچاقی\n➰ جهت افزودن تمامی روباه های قاچاقی")


def smuggling_menu_text(user):
    return ("🥷 قاچاق روبی\n\nچی رو می‌خوای قاچاق کنی؟\n\n"
            f"🩹 روباه زخمی: {int(user.injured_fox_stock or 0)} تا\n"
            f"🦉 جغد پیر: {int(user.owl_catch_count or 0)} تا\n\n"
            f"✨ حداقل {SMUGGLING_MIN} و حداکثر {SMUGGLING_MAX} تا در هر قاچاق.")


def smuggling_menu_keyboard(user_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🦊 قاچاق روباه زخمی",callback_data=f"smuggle:pickfox:{user_id}:0")],
        [InlineKeyboardButton("🦉 قاچاق جغد پیر",callback_data=f"smuggle:pickowl:{user_id}:0")],
    ])


def smuggling_keyboard(user_id,count,kind='fox'):
    p='o' if kind=='owl' else ''
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕",callback_data=f"smuggle:{p}plus:{user_id}:{count}"),InlineKeyboardButton("➖",callback_data=f"smuggle:{p}minus:{user_id}:{count}"),InlineKeyboardButton("➰",callback_data=f"smuggle:{p}all:{user_id}:{count}")],
        [InlineKeyboardButton("✅ تایید قاچاق",callback_data=f"smuggle:{p}confirm:{user_id}:{count}")],
        [InlineKeyboardButton("🔙 بازگشت",callback_data=f"smuggle:menu:{user_id}:0")],
    ])


async def smuggling_command(update,context):
    if not await require_membership(update,context): return
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        if user.level<SMUGGLING_UNLOCK_LEVEL:
            await update.message.reply_text(f"🔒 قاچاق روبی از سطح {SMUGGLING_UNLOCK_LEVEL} باز می‌شود.\\n⭐ سطح فعلی تو: {user.level}".replace("\\n","\n"),**reply_kwargs(update.message)); return
        pending=session.query(RubySmuggling).filter(RubySmuggling.user_id==user.telegram_id,RubySmuggling.status.in_(('pending','ready'))).order_by(RubySmuggling.id.desc()).first()
        if pending:
            if pending.status=='pending':
                result=await complete_smuggling(session,pending)
                if result is None:
                    await update.message.reply_text(smuggling_status_text(user,pending),**reply_kwargs(update.message)); return
                if result[0]=='caught':
                    await update.message.reply_text(smuggling_caught_text(result[2]),**reply_kwargs(update.message)); return
            # موفق (و هنوز دستمزد گرفته نشده)
            await update.message.reply_text(smuggling_success_text(pending),reply_markup=smuggling_success_keyboard(user.telegram_id,pending.id),**reply_kwargs(update.message)); return
        await update.message.reply_text(smuggling_menu_text(user),reply_markup=smuggling_menu_keyboard(user.telegram_id),**reply_kwargs(update.message))
    finally: session.close()


async def smuggling_button(update,context):
    q=update.callback_query
    parts=(q.data or '').split(':')
    if len(parts)!=4:return
    _,action,owner_s,count_s=parts; owner_id=int(owner_s); count=int(count_s)
    if q.from_user.id!=owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.",show_alert=True);return
    # جغد: همون دکمه‌ها با پیشوند o (oplus/ominus/oall/oconfirm) ؛ انتخاب نوع: pickfox / pickowl ؛ برگشت به منو: menu
    kind='fox'
    if action in ('oplus','ominus','oall','oconfirm','pickowl'):
        kind='owl'; action={'oplus':'plus','ominus':'minus','oall':'all','oconfirm':'confirm','pickowl':'pick'}[action]
    elif action=='pickfox':
        action='pick'
    session=get_session()
    try:
        user=get_or_create_user(session,q.from_user)
        if user.level<SMUGGLING_UNLOCK_LEVEL:
            await q.answer("🔒 این بخش از سطح ۸ باز می‌شود.",show_alert=True);return
        if action=='claim':
            rec=session.query(RubySmuggling).filter(RubySmuggling.id==count,RubySmuggling.user_id==owner_id).with_for_update().first()
            if not rec or rec.status!='ready':
                await q.answer("این دستمزد قبلاً دریافت شده یا در دسترس نیست.",show_alert=True);return
            reward=int(rec.reward or 0)
            user.fox_points=int(user.fox_points or 0)+reward
            rec.status='success'
            session.commit()
            await q.answer("💰 دستمزد دریافت شد!")
            await q.message.edit_text(f"✅ دستمزد قاچاق دریافت شد!\n\n💰 +{reward:,} روب‌پوینت 🪙\n👛 موجودی فعلی: {int(user.fox_points or 0):,} 🦊")
            return
        if session.query(RubySmuggling).filter(RubySmuggling.user_id==owner_id,RubySmuggling.status.in_(('pending','ready'))).first():
            await q.answer("⏳ یک قاچاق در جریان داری؛ برای دیدن وضعیتش بنویس «قاچاق روبی».",show_alert=True);return
        if action=='menu':
            await q.answer()
            await q.message.edit_text(smuggling_menu_text(user),reply_markup=smuggling_menu_keyboard(owner_id));return
        stock=smuggling_stock(user,kind)
        noun='جغد' if kind=='owl' else 'روباه زخمی'
        if action=='pick':
            if stock<SMUGGLING_MIN:
                await q.answer(f"{'🦉' if kind=='owl' else '🩹'} فقط {stock} {noun} داری.\n❌ حداقل {SMUGGLING_MIN} تا لازمه.",show_alert=True);return
            await q.answer()
            count=SMUGGLING_MIN
            await q.message.edit_text(smuggling_select_text(user,count,kind),reply_markup=smuggling_keyboard(owner_id,count,kind));return
        if action in ('plus','minus','all'):
            if action=='plus': count=min(SMUGGLING_MAX,count+1)
            elif action=='minus': count=max(SMUGGLING_MIN,count-1)
            else: count=min(SMUGGLING_MAX,stock)
            await q.answer()
            await q.message.edit_text(smuggling_select_text(user,count,kind),reply_markup=smuggling_keyboard(owner_id,count,kind));return
        if action=='confirm':
            if count<SMUGGLING_MIN or count>SMUGGLING_MAX or count>stock:
                await q.answer("❌ تعداد کافی نیست یا خارج از محدوده است.",show_alert=True);return
            duration=SMUGGLING_BASE_SECONDS+(count-SMUGGLING_MIN)*SMUGGLING_EXTRA_PER_FOX
            started=now_utc(); complete=started+timedelta(seconds=duration)
            if kind=='owl': user.owl_catch_count=stock-count
            else: user.injured_fox_stock=stock-count
            rec=RubySmuggling(user_id=owner_id,count=count,risk_percent=smuggling_risk_percent(count),duration_seconds=duration,started_at=started,completes_at=complete,status='pending',kind=kind,created_at=started)
            session.add(rec);session.commit()
            await q.answer("🥷 قاچاق شروع شد!")
            await q.message.edit_text(smuggling_status_text(user,rec))
    finally: session.close()

# ---------- پروفایل و منو ----------


# حداقل تعداد اعضای گروه برای اینکه ربات در گروه فعال بماند.
MIN_GROUP_MEMBERS = 20

# فهرست یکپارچه‌ی راهنما؛ هم در پیام خوش‌آمدگویی و هم در دکمه‌های راهنمای کامل استفاده می‌شود.
GUIDE_TOPICS = [
    ("💰 روب روب",
     "با «روب روب» روب‌پوینت جمع می‌کنی و سطح کاربرت بالا می‌ره.\n\n"
     "📌 دستور (یکی از این‌ها):\n<code>روب روب</code>\n<code>هور هور</code>\n<code>عو عو</code>\n\n"
     "┘─ از سطح ۱ فعاله.\n"
     "┘─ هر بار یک مقدار تصادفی روب‌پوینت می‌گیری.\n"
     "┘─ زمان انتظار پایه ۵ دقیقه‌ست؛ هر سطح شهرِ گپ ۱۰ ثانیه از این زمان کم می‌کنه (حداقل ۳۰ ثانیه).\n"
     "┘─ هر روب روب یک واحد به شمارنده‌ی روب‌روب‌هات اضافه می‌کنه و سطح کاربرت از همین شمارنده مشخص می‌شه."),
    ("📈 سطح و بخش‌های بازشونده",
     "سطح کاربرت از تعداد روب‌روب‌هات مشخص می‌شه:\n"
     "┘─ سطح ۲: ۵ روب روب\n┘─ سطح ۳: ۱۵\n┘─ سطح ۴: ۴۰\n┘─ سطح ۵: ۷۰\n┘─ سطح ۶: ۱۱۵\n┘─ سطح ۷: ۱۷۵\n┘─ سطح ۸: ۲۵۰\n┘─ سطح ۹: ۳۵۰\n┘─ سطح ۱۰: ۵۰۰\n(بعد از ۱۰ هم ادامه داره)\n\n"
     "🔓 بخش‌ها از این سطح‌ها باز می‌شن:\n"
     "┘─ سطح ۱: روب روب\n┘─ سطح ۲: شکار و انتقال روب‌پوینت\n┘─ سطح ۳: روباه، بازی روبی، ازدواج و نینی\n"
     "┘─ سطح ۴: بانک\n┘─ سطح ۵: کازینو\n┘─ سطح ۶: از اینجا به بعد روباهت ممکنه مریض بشه\n"
     "┘─ سطح ۷: یخچال\n┘─ سطح ۸: قاچاق\n┘─ سطح ۱۰: کارخونه\n\n"
     "🎁 هر سطح جدید جایزه‌ی روب‌پوینت هم داره.\n\n📌 دستور دیدن سطح و پروفایلت:\n<code>روبام</code>"),
    ("🏹 شکار",
     "هر چند دقیقه یک بار می‌تونی با روباهت شکار کنی.\n\n"
     "📌 دستور:\n<code>شکار</code>\n\n"
     "┘─ از سطح ۲ فعاله.\n┘─ بین دو شکار ۱۵ دقیقه صبر کن.\n"
     "┘─ بعد از نوشتن دستور، ایموجی طعمه میاد و ۳ ثانیه بعدش نتیجه رو می‌بینی. ۱۲۰ ثانیه وقت داری تصمیم بگیری:\n"
     "   🦊 دادن به روباه: ارزش غذایی‌ش به شکم روباهت اضافه می‌شه\n"
     "   💰 فروختن: ارزش فروشش به روب‌پوینتت اضافه می‌شه\n"
     "   🍼 دادن به نینی: فقط اگه نینی داری\n"
     "   ❄️ انداختن در یخچال روبی: برای بعد نگهش می‌داری\n\n"
     "🎯 طعمه‌ها (ارزش غذایی / ارزش فروش):\n"
     "🦌 آهو ۵ / ۹٬۰۰۰ — 🐇 خرگوش و 🐓 خروس ۴ / ۷٬۰۰۰ — 🦡 راکون ۳ / ۵٬۰۰۰ — 🦆 اردک و 🐿 سنجاب ۲ / ۳٬۰۰۰ — 🐭 موش، 🐤 جوجه، 🐟 ماهی، 🥕 هویج و 🦗 ملخ ۱ / ۱٬۰۰۰\n\n"
     "🪤 مرگ موش: اگه شکارت هنوز صبر داره و «مرگ موش» داری (از مارکت روبی)، دکمه‌ی «استفاده از مرگِ موش» میاد و درجا یک موش 🐭 شکار می‌کنی."),
    ("🦊 پنل روباه",
     "روباه شخصی خودته؛ خودش روب‌پوینت تولید می‌کنه و توی انبارش جمع می‌شه.\n\n"
     "📌 دستور (یکی از این‌ها):\n<code>روباه</code>\n<code>روبی</code>\n<code>روباهیو</code>\n\n"
     "┘─ از سطح ۳ فعاله.\n"
     "┘─ 🍖 شکم: هر ۳۵ دقیقه یک واحد غذا کم می‌شه و روباه برای تولید حداقل ۲ غذا لازم داره. غذا از «شکار» و یخچال تأمین می‌شه.\n"
     "┘─ 📦 ظرفیت انبار: وقتی پر بشه تولید متوقف می‌شه؛ باید برداشت بزنی.\n\n"
     "🔘 دکمه‌های پنل:\n"
     "┘─ 🧲 برداشت روب پوینت ها: موجودی انبار به کیف پولت اضافه می‌شه.\n"
     "┘─ ⭐ ارتقای سطح روباه: با روب‌پوینت؛ تا سطح ۲۵. با هر ارتقا ظرفیت شکم یکی بیشتر می‌شه (تا ۱۵).\n"
     "┘─ ✏️ تغییر نام: اسم جدید رو بفرست (حداکثر ۱۶ کاراکتر) و تأیید کن.\n"
     "┘─ ⚧ تغییر جنسیت: زن یا مرد؛ بعد تأیید."),
    ("🤒 مریضی روباه",
     "از سطح ۶ به بعد، هر ۴۸ ساعت یک بار روباهت مریض می‌شه. تا وقتی مریضه، بخش‌های ربات برات کار نمی‌کنن و فقط پنل درمان میاد.\n\n"
     "🩺 مراحل درمان (همه توی همون پنل):\n"
     "1️⃣ دکمه‌ی «مراجعه به پزشک🩺» رو بزن؛ دکتر تشخیص بیماری و یک کد ۶ رقمی نسخه می‌نویسه (کد قابل کپیه).\n"
     "2️⃣ «رفتن به داروخونه🌡» رو بزن؛ ۵ ثانیه بعد داروخونه ازت نسخه می‌خواد.\n"
     "3️⃣ کد ۶ رقمی رو توی جواب همون پنل بفرست و تأیید کن.\n"
     "4️⃣ داروخونه به‌صورت شانسی فقط یکی از این‌ها رو تجویز می‌کنه:\n"
     "   💊 قرص: ۳ عدد، هر ۳ دقیقه یکی — جمعاً ۵٬۰۰۰ روب‌پوینت\n"
     "   🧴 شربت: ۳ نوبت، هر ۲ دقیقه یک بار — جمعاً ۷٬۵۰۰ روب‌پوینت\n"
     "   🥣 معجون: فقط یک بار — ۱۰٬۰۰۰ روب‌پوینت (اگه معجون داری رایگان مصرف می‌شه)\n"
     "   💤 استراحت: رایگان؛ ۳۰ دقیقه روباهت می‌خوابه و خودکار خوب می‌شه\n"
     "5️⃣ دارو رو بخر و دوزها رو با دکمه‌ی «دادن» (با رعایت فاصله) بده.\n\n"
     "ℹ️ داروخونه فقط چیزی تجویز می‌کنه که پولش رو داشته باشی؛ «استراحت» همیشه ممکنه."),
    ("🧊 یخچال روبی",
     "جایی برای نگه‌داشتن شکارها و تخم‌مرغ‌هات.\n\n"
     "📌 دستور:\n<code>یخچال روبی</code>\n\n"
     "┘─ از سطح ۷ فعاله.\n"
     "┘─ ظرفیت اولیه ۱ جاست و با هر ارتقا یک جای دیگه اضافه می‌شه (تا سطح ۶).\n"
     "┘─ هزینه‌ی ارتقا: سطح ۲ رایگان، سطح ۳: ۲۵۰٬۰۰۰، سطح ۴: ۳۷۵٬۰۰۰، سطح ۵: ۵۰۰٬۰۰۰، سطح ۶: ۷۵۰٬۰۰۰ روب‌پوینت.\n"
     "┘─ طعمه‌ها رو از نتیجه‌ی شکار با دکمه‌ی «انداختن در یخچال روبی» توش می‌ذاری.\n"
     "┘─ برای هر آیتم داخل یخچال: 🦊 دادن به روباه، 💰 فروختن و 🔥 پختن (زمان پخت به ارزش غذایی بستگی داره) هست.\n"
     "┘─ 🥚 تخم‌مرغ (از مارکت روبی): خام ۵ و پخته ۱۱ ارزش غذایی داره؛ پختنش ۵ دقیقه طول می‌کشه."),
    ("🏭 کارخونه روبی",
     "کارخونه‌ی خودت؛ محصول تولید می‌کنی و با قیمت روز بازار می‌فروشی.\n\n"
     "📌 دستور:\n<code>کارخونه روبی</code>\n<code>کارخونه</code>\n\n"
     "┘─ از سطح ۱۰ فعاله؛ اول باید کارخونه رو تعمیر کنی (۱۰٬۰۰۰ روب‌پوینت).\n"
     "┘─ 🪄 تولید: خط تولید و محصول رو انتخاب کن و درصد ساخت (۲۵، ۵۰، ۷۵ یا ۱۰۰٪) رو بزن. هزینه قبل از شروع کم می‌شه و بعد از پایان باید محصول رو برداشت کنی.\n"
     "┘─ خط‌ها بر اساس کل محصولی که تولید کردی باز می‌شن: ساعت از ۷۵ هزار، ساندویچ از ۱۵۰ هزار، ابزار موسیقی از ۲۰۰ هزار، ماهواره از ۲۵۰ هزار، کشتی از ۴۰۰ هزار.\n"
     "┘─ ⬆️ ارتقا: «دستگاه‌های تولید» (تا سطح ۱۵، زمان تولید رو کم می‌کنه)، «کارکنان» (تا سطح ۱۵؛ هر کارگر یک سفارش هم‌زمان رو می‌گیره) و «انبار».\n"
     "┘─ 🩹 با هر ارتقای کارکنان می‌تونی یک روباه زخمی از موجودیت به کارکنان اضافه کنی.\n"
     "┘─ 📉 قیمت بازار هر ۲۵ دقیقه عوض می‌شه.\n"
     "┘─ ❌ لغو سفارش در حال تولید: کل روب‌پوینت پرداختی برمی‌گرده.\n"
     "┘─ در بالاترین سطح، تولید ۱۰۰٪ ده ساعت و ۴۵ دقیقه طول می‌کشه."),
    ("🏦 بانک روبی",
     "حساب بانکی برای پس‌انداز، سود و انتقال کارت‌به‌کارت.\n\n"
     "📌 دستور:\n<code>بانک روبی</code>\n<code>بانک</code>\n\n"
     "┘─ از سطح ۴ فعاله.\n"
     "┘─ افتتاح حساب: ۵٬۰۰۰ روب‌پوینت. تغییر شماره حساب: ۱٬۰۰۰ روب‌پوینت.\n"
     "┘─ 💰 سود: هر ۱۲ ساعت ۳٪ (با اسکین خون‌آشام ۵٪).\n"
     "┘─ ➕ واریز: مبلغ رو توی جواب همون پنل بفرست و تأیید کن.\n"
     "┘─ ➖ برداشت: ۲۵، ۵۰، ۷۵ یا ۱۰۰٪ موجودی بانک.\n"
     "┘─ 💳 کارت‌به‌کارت: مبلغ و شماره حساب مقصد رو با یک فاصله بفرست؛ مثال: <code>500 123456789000</code>. هر ۵ دقیقه یک بار و با ۵٪ کارمزد.\n"
     "┘─ 📄 تراکنش‌ها: تاریخچه‌ی کارهات.\n"
     "┘─ جریمه‌ی زندان رو هم می‌تونی از بانک بدی."),
    ("💸 انتقال روب‌پوینت",
     "ارسال روب‌پوینت به یک کاربر دیگه.\n\n"
     "📌 دستور (روی پیام گیرنده ریپلای کن):\n<code>انتقال روب پوینت 50</code>\n\n"
     "┘─ از سطح ۲ فعاله.\n┘─ سقف هر انتقال ۵۰۰٬۰۰۰ روب‌پوینته و بین دو انتقال ۶۰ ثانیه صبر لازمه.\n"
     "┘─ مبلغ رو می‌تونی خلاصه بنویسی: <code>5k</code> یا <code>5کا</code> (هزار)، <code>1m</code> یا <code>1م</code> یا <code>1میل</code> (میلیون).\n"
     "┘─ بعد از نوشتن دستور، دکمه‌ی «✅ تایید» میاد و با تأیید انتقال انجام می‌شه."),
    ("🎮 بازی روبی",
     "بازی‌های دونفره و گروهی با شرط روب‌پوینت (اختیاری).\n\n"
     "📌 دستور:\n<code>بازی روبی</code>\n\n"
     "┘─ از سطح ۳ فعاله.\n"
     "┘─ 🧩 دوز XO: ۲ نفر\n┘─ 🔫 سنگ کاغذ قیچی: ۲ نفر، ۵ راند\n┘─ 🎯 دارت: ۲ تا ۴ نفر\n┘─ 🏀 بسکتبال: ۲ تا ۳ نفر\n┘─ 🎳 بولینگ: ۲ تا ۴ نفر\n"
     "┘─ بازی رو انتخاب کن، مبلغ ورودی رو بذار (حداکثر ۲٬۵۰۰٬۰۰۰) و بقیه با دکمه‌ی «پیوستن» وارد میز می‌شن.\n"
     "┘─ برای دارت، بسکتبال و بولینگ باید ایموجی همون بازی رو (🎯 🏀 🎳) در جواب پنل بفرستی.\n"
     "┘─ بین دو بازی ۹۰ ثانیه صبر لازمه."),
    ("🃏 کازینو روبی",
     "قمارهای روبی با میز و شرط روب‌پوینت.\n\n"
     "📌 دستور:\n<code>کازینو روبی</code>\n<code>کازینو</code>\n\n"
     "┘─ از سطح ۵ فعاله.\n"
     "┘─ 🎰 اسلات: ۱ تا ۳ نفر\n┘─ 🎲 تاس: ۱ تا ۲ نفر (تکی فرد/زوج با ضریب ۱٫۹)\n┘─ 🐇 خرگوش خور: ۲ نفر\n┘─ 🃏 بازی دوتایی‌ها: ۲ نفر\n┘─ 💥 بمب: ۱ نفر (حداقل ورودی ۵٬۰۰۰)\n┘─ 🔴 پلینکو: مبلغ‌های ۱٬۰۰۰ / ۵٬۰۰۰ / ۲۵٬۰۰۰ / ۱۰۰٬۰۰۰ / ۵۰۰٬۰۰۰\n"
     "┘─ حداقل ورودی ۵۰۰ و حداکثر ۵٬۰۰۰٬۰۰۰ روب‌پوینته.\n"
     "┘─ بین دو بازی ۴ دقیقه صبر لازمه.\n"
     "┘─ اگه کازینو در حال تعمیر باشه، پیام «غیرفعال» می‌بینی."),
    ("⚽ پیش‌بینی فوتبال",
     "نتیجه‌ی بازی‌های باز رو پیش‌بینی کن و جایزه بگیر.\n\n"
     "📌 دستور (یکی از این‌ها):\n<code>پیش بینی</code>\n<code>پیش بینی روبی</code>\n<code>پیش بینی فوتبال</code>\n\n"
     "┘─ بازی فعال برات میاد؛ ➕ برد میزبان، 🟰 مساوی یا ➖ برد میهمان رو انتخاب کن و بعدش نتیجه‌ی دقیق (مثلاً 1-0) رو بزن یا بنویس.\n"
     "┘─ برای هر بازی فقط یک بار می‌تونی پیش‌بینی کنی.\n"
     "┘─ جایزه‌ی هر بازی رو پشتیبانی مشخص می‌کنه و بعد از تایید پیش‌بینی درستت به حسابت میاد."),
    ("👤 پروفایل (روبام / روباش)",
     "پروفایل روبی؛ سطح، پیشرفت تا سطح بعد، رتبه‌هات و روباه.\n\n"
     "📌 دستور پروفایل خودت:\n<code>روبام</code>\n\n"
     "📌 دستور پروفایل کاربر دیگه (روی پیامش ریپلای کن):\n<code>روباش</code>\n\n"
     "┘─ با دکمه‌ی «🔒 قفل کردن پروفایل» می‌تونی نذاری بقیه پروفایلت رو ببینن."),
    ("🏆 لیدر برد",
     "رتبه‌بندی ۱۰۰ نفر برتر، ۱۰ نفر در هر صفحه.\n\n"
     "📌 دستور:\n<code>لیدر برد</code>\n<code>لیدربرد</code>\n\n"
     "دسته‌ها:\n┘─ 👑 رفرال‌ها\n┘─ 💰 روب پوینت\n┘─ 🎃 روباه‌های زخمی\n┘─ ⚔️ شکار\n┘─ 🐾 روب روب\n┘─ 🎓 بیشترین پاسخ درست درس\n\n"
     "🏙 رتبه‌بندی شهرها هم از پنل شهر روبی در دسترسه (شکارها، روب روب‌ها، خزانه و جمعیت)."),
    ("🎡 گردونه",
     "هر ۲۴ ساعت یک بار گردونه‌ی شانس رو بچرخون.\n\n"
     "📌 دستور:\n<code>گردونه</code>\n<code>چرخ شانس</code>\n\n"
     "🎁 جایزه‌های ممکن: ۱۰۰ - ۲۵۰ - ۳۵۰ - ۴۵۰ - ۵۰۰ - ۷۵۰ - ۱٬۰۰۰ روب‌پوینت یا «پوچ»؛ به‌صورت تصادفی انتخاب می‌شه.\n"
     "┘─ اگه زود باشه، زمان باقی‌مونده نشونت داده می‌شه."),
    ("👥 دوست روبی",
     "لیست دوستان روباهیو؛ بین دوستا می‌تونید پیام و روب‌پوینت بفرستید.\n\n"
     "📌 دستور:\n<code>دوست روبی</code>\n<code>فرند روب</code>\n<code>دوست روباهیو</code>\n\n"
     "┘─ ➕ افزودن دوست: آیدی عددی یا @شناسه‌ی دوستت رو بفرست.\n"
     "┘─ حداکثر ۳ دوست داری.\n"
     "┘─ توی پنل هر دوست: 💰 ارسال روب‌پوینت، 💬 پیام و حذف دوست. بین اقدام‌ها ۳۰ دقیقه فاصله هست."),
    ("🎁 کد هدیه",
     "کد جایزه یا هدیه داری؟ این‌جا وارد کن.\n\n"
     "📌 دستور:\n<code>کد هدیه</code>\n<code>کد جایزه</code>\n\n"
     "┘─ دکمه‌ی زیر پنل رو بزن و کد رو در جواب همون پنل بفرست.\n"
     "┘─ هر کد محدودیت استفاده و زمان خودش رو داره."),
    ("🛒 شاپ روبی",
     "فروشگاه روبی؛ گیفت تلگرام و کمد VIP.\n\n"
     "📌 دستور (یکی از این‌ها):\n<code>شاپ روبی</code>\n<code>فروشگاه روبی</code>\n<code>/shop</code>\n\n"
     "┘─ 🎁 خرید گیفت استارزی: ۱۵ استارزی ۶۰٬۰۰۰ تومان، ۲۵ استارزی ۹۸٬۰۰۰ تومان، ۵۰ استارزی ۲۰۰٬۰۰۰ تومان؛ مدل گیفت رو انتخاب کن و طبق مراحل پرداخت کن.\n"
     "┘─ کمد VIP 🪄 (اسکین‌های روباه):\n"
     "   ⚡ رعد و برق (۷٬۵۰۰٬۰۰۰): ۵ روب‌پوینت بیشتر در ثانیه\n"
     "   ❄️ یخی (۱۰٬۰۰۰٬۰۰۰): ۱ جای رایگان یخچال و ۱۰ دقیقه کمتر برای تولید کارخونه\n"
     "   🔥 آتشین (۲۰٬۰۰۰٬۰۰۰): حمله روی تو بی‌اثره و گرسنگی روباه هر ۴۰ دقیقه (به‌جای ۳۵)\n"
     "   🧛 خون‌آشام (۵۰٬۰۰۰٬۰۰۰): سود بانک ۵٪، ۲۵٪ پول قاچاق لورفته برمی‌گرده و روباهت مریض نمی‌شه\n"
     "   🏀 بسکتبال: رایگان"),
    ("🦉 جغد روبی",
     "هر ۲ ساعت یک جغد مرموز و پیر توی گپ ظاهر می‌شه.\n\n"
     "📌 دستور اطلاعات و لیدربرد جغد:\n<code>جغد روبی</code>\n<code>جغد</code>\n\n"
     "┘─ از بین ۶ گزینه‌ی زیر پیام جغد، جواب درست جمع رو بزن؛ اولین نفر جغد رو می‌گیره (۱۲۰ ثانیه وقت هست).\n"
     "┘─ هر کاربر روزی حداکثر ۷ جغد می‌تونه بگیره.\n"
     "┘─ جغدها توی موجودیت جمع می‌شن؛ برای قاچاق استفاده می‌شن و می‌تونی انتقالشون بدی.\n\n"
     "📌 انتقال جغد (روی پیام گیرنده ریپلای کن):\n<code>انتقال جغد 1</code>"),
    ("🩹 روباه زخمی",
     "گاهی توی گپ یک روباه زخمی پیدا می‌شه که کسی باید نجاتش بده.\n\n"
     "┘─ دکمه‌ی نجات رو بزن؛ هر تلاش ۱۰ روب‌پوینت هزینه داره و ۳ تلاش هست.\n"
     "┘─ هر کی نجاتش بده یک روباه زخمی به موجودیش اضافه می‌شه + ۲۰۰ تا ۲٬۰۰۰ روب‌پوینت جایزه + چند روب روب رایگان.\n"
     "┘─ هر روباه زخمی به جمعیت شهر گپ اضافه می‌شه.\n"
     "┘─ روباه‌های زخمی برای قاچاق و ارتقای کارکنان کارخونه استفاده می‌شن.\n"
     "┘─ تعداد دفعات ظاهر شدن با سطح شهر گپ بیشتر می‌شه."),
    ("🥷 قاچاق روبی",
     "روباه زخمی یا جغد پیر رو قاچاق کن و دستمزد بگیر.\n\n"
     "📌 دستور:\n<code>قاچاق روبی</code>\n<code>قاچاق روباهیو</code>\n\n"
     "┘─ از سطح ۸ فعاله.\n"
     "┘─ نوع (روباه زخمی یا جغد پیر) رو انتخاب کن، با ➕ ➖ ➰ تعداد رو مشخص کن (۳ تا ۱۵) و «✅ تایید قاچاق» رو بزن.\n"
     "┘─ هر روباه ۵٬۰۰۰ و هر جغد تا ۷٬۰۰۰ روب‌پوینت دستمزد داره.\n"
     "┘─ هر چی تعداد بیشتری قاچاق کنی، ریسک گیر افتادن بیشتر می‌شه و زمان هم طولانی‌تر می‌شه.\n"
     "┘─ بعد از پایان زمان باید دوباره دستور «قاچاق روبی» رو بنویسی تا نتیجه رو ببینی و دستمزدت رو بگیری.\n"
     "┘─ اگه گیر بیفتی زندانی می‌شی و جریمه می‌شی."),
    ("⛓️ زندان روبی",
     "اگه توی قاچاق گیر بیفتی یا خیلی اسپم کنی، موقتاً زندانی می‌شی.\n\n"
     "📌 دستور:\n<code>زندان روبی</code>\n<code>زندان روباهیو</code>\n\n"
     "┘─ قاچاق لورفته: ۱ ساعت زندان و ۲۵٬۰۰۰ روب‌پوینت جریمه.\n"
     "┘─ اسپم (۶ پیام در ۱۰ ثانیه): ۱۵ دقیقه زندان و ۷۵۰ روب‌پوینت جریمه.\n"
     "┘─ توی زندان فقط پنل زندان، نوشتن خاطره و پرداخت جریمه کار می‌کنه.\n"
     "┘─ پرداخت جریمه: با روب‌پوینت کیف پول یا از بانک روبی.\n"
     "┘─ ✏️ خاطره: یک متن کوتاه می‌نویسی و برای یک زندانی دیگه روی دیوار زندان نمایش داده می‌شه.\n"
     "┘─ حبسی که پشتیبانی داده باشه با پرداخت جریمه باز نمی‌شه."),
    ("⚔️ حمله",
     "با حمله، بخشی از روب‌پوینت یک کاربر رو می‌دزدی.\n\n"
     "📌 دستور (روی پیام هدف ریپلای کن):\n<code>حمله</code>\n<code>اتک</code>\n<code>attack</code>\n\n"
     "┘─ هر حمله ۲٪ از روب‌پوینت هدف رو به تو منتقل می‌کنه.\n"
     "┘─ بین دو حمله ۴۵ دقیقه صبر لازمه.\n"
     "┘─ اگه هدف جغد داشته باشه، ۳۰ دقیقه فرصت داره تصمیم بگیره حمله رو بپذیره یا محافظت کنه.\n"
     "┘─ اسکین آتشین حمله رو بی‌اثر می‌کنه.\n"
     "┘─ حمله به خودت، ربات یا تیم پشتیبانی ممکن نیست."),
    ("🏙 شهر روبی",
     "هر گروه یک شهر داره که با فعالیت اعضا رشد می‌کنه (فقط توی گروه).\n\n"
     "📌 دستور:\n<code>شهر روبی</code>\n<code>شهر روباهیو</code>\n\n"
     "┘─ شهر ۱۰ سطح داره. برای رفتن به سطح بعد باید روب‌روب‌ها، روباه‌های زخمی نجات‌یافته، شکارها و دارایی خزانه به حد لازم برسن؛ هر سطح نیازش بیشتر می‌شه.\n"
     "┘─ 🏦 خزانه: اعضا با دکمه‌ی دونیت روب‌پوینت به خزانه می‌دن (مبلغ رو در جواب همون پنل می‌فرستی و تأیید می‌کنی). وقتی شهر ارتقا پیدا کنه، دونیت‌کننده‌ها ۲۰۰ روب‌پوینت پاداش می‌گیرن.\n"
     "┘─ ⏳ هر سطح شهر زمان انتظار روب روب رو ۱۰ ثانیه کم می‌کنه.\n"
     "┘─ 🏆 رتبه‌بندی شهرها: شکارها، روب روب‌ها، خزانه و جمعیت."),
    ("🦁 شهردار روبی",
     "مدیر شهر و مارکت گپ (فقط توی گروه).\n\n"
     "📌 دستور:\n<code>شهردار روبی</code>\n<code>شهردار</code>\n\n"
     "┘─ از سطح ۵ شهر فعال می‌شه.\n"
     "┘─ شهردار اولیه، سازنده‌ی خود گروهه.\n"
     "┘─ شهردار مارکت رو مدیریت می‌کنه و می‌تونه شهرداری رو به شخص دیگه‌ای واگذار کنه (دکمه‌ی «⚙️ تنظیمات شهرداری» فقط برای خود شهرداره).\n"
     "┘─ نامزد شهرداری باید حداقل ۳ روز توی گپ فعال بوده باشه."),
    ("🛍 مارکت روبی",
     "فروشگاه شهر؛ از این‌جا آیتم می‌خری (فقط توی گروه، از سطح ۵ شهر).\n\n"
     "📌 دستور:\n<code>مارکت روبی</code>\n<code>مارکت</code>\n\n"
     "┘─ 🥚 تخم مرغ: خام ۵ و پخته ۱۱ ارزش غذایی؛ داخل یخچال میره.\n"
     "┘─ 🦊 روباه زخمی: به موجودی روباه‌های زخمیت اضافه می‌شه.\n"
     "┘─ 🥣 معجون: روباه مریض رو کامل خوب می‌کنه و برای سقط نینی هم مصرف می‌شه.\n"
     "┘─ 🪤 مرگ موش: وقتی شکارت صبر داره، درجا یک موش شکار می‌کنی.\n"
     "┘─ 🤑 مالیات شهرداری ۵٪ هست که علاوه بر قیمت از خریدار کم می‌شه.\n"
     "┘─ قیمت و موجودی هر آیتم داخل پنل مارکت نوشته شده."),
    ("🔗 رفرال",
     "دوستات رو دعوت کن و روب‌پوینت بگیر.\n\n"
     "📌 دستور:\n<code>رفرال</code>\n<code>زیرمجموعه</code>\n<code>زیرمجموعه گیری</code>\n\n"
     "┘─ لینک اختصاصی خودت رو می‌گیری؛ هر کی با اون لینک وارد ربات بشه، بعد از تأیید پشتیبانی ۲۰٬۰۰۰ روب‌پوینت به تو می‌رسه.\n"
     "┘─ تعداد کل، تأییدشده و در انتظار تأیید توی همون پنل نمایش داده می‌شه."),
    ("💕 ازدواج روبی",
     "ازدواج دو روباه؛ با رابطه و بعد هم نینی.\n\n"
     "📌 دستور:\n<code>ازدواج روبی</code>\n\n"
     "از سطح ۳ فعاله. مراحل:\n"
     "1️⃣ توی پنل هدیه رو انتخاب و بخر: هدیه ۱۰۰٬۰۰۰ - دسته گل ۲۰۰٬۰۰۰ - شکلات ۲۵۰٬۰۰۰ - حلقه ۳۰۰٬۰۰۰ روب‌پوینت.\n"
     "2️⃣ روی پیام خانم موردنظر ریپلای کن و بنویس:\n<code>ازدواج</code>\n"
     "3️⃣ خانم ۱۲ ساعت وقت داره با دکمه‌ی «قبول» یا «رد» جواب بده.\n\n"
     "💞 بعد از ازدواج: روی پیام همسرت ریپلای کن و یکی از این‌ها رو بنویس (هر ۷ دقیقه یک بار):\n<code>حال</code>\n<code>بوسه</code>\n<code>بغل</code>\n"
     "┘─ یا از پنل دکمه‌ی «بوس همسر💋» رو بزن.\n"
     "┘─ 💰 «انتقال روب‌پوینت به همسر» هم توی پنل هست.\n"
     "┘─ 🤰 با رابطه‌ی ۳۰ بارداری شروع می‌شه و با رابطه‌ی ۵۰ نینی به دنیا میاد؛ می‌تونی بارداری رو ادامه بدی یا «☠️ سقط» کنی (با معجون).\n"
     "┘─ 💔 طلاق: ۲۴ ساعت بعد از ازدواج ممکنه و رایگانه. بعد از طلاق، ۱۴ ساعت نمی‌تونی دوباره ازدواج کنی."),
    ("🍼 نینی روبی",
     "بچه‌ی زوج‌های روبی؛ خودش روب‌پوینت تولید می‌کنه.\n\n"
     "📌 دستور:\n<code>نینی روبی</code>\n<code>نینی روباه</code>\n\n"
     "┘─ بعد از تولد (رابطه‌ی ۵۰) فعال می‌شه؛ برای دیدنش ازدواج فعال لازمه.\n"
     "┘─ 🍼 شیر دادن: فقط مادر می‌تونه، رایگانه و هر ۳ ساعت یک بار.\n"
     "┘─ 🍖 شکم نینی خالی بشه تولیدش متوقف می‌شه؛ با شیر یا «دادن به نینی» از نتیجه‌ی شکار پرش کن.\n"
     "┘─ ✏️ تغییر اسم نینی و ⬆️ ارتقای نینی (تا سطح ۱۰).\n"
     "┘─ 💰 برداشت روب‌پوینت نینی از همون پنل."),
    ("🎶 روباهیو حال",
     "ربات از حال‌وهوات می‌پرسه و آهنگ مناسب پیشنهاد می‌ده.\n\n"
     "📌 دستور:\n<code>روباهیو حال</code>\n\n"
     "┘─ ۵ سؤال کوتاه جواب می‌دی و ربات بر اساس جواب‌هات یک آهنگ مناسب حالت می‌فرسته.\n"
     "┘─ حال‌ها: شاد، آروم، غمگین، پرانرژی، عاشقانه و عصبی."),
    ("😎 ایموجی روبی",
     "ایموجی/شکلک‌های مخصوص روباهیو.\n\n"
     "📌 دستور:\n<code>ایموجی روبی</code>\n<code>شکلک روبی</code>\n\n"
     "┘─ ایموجی‌ها دسته‌بندی دارن؛ دسته و آیتم رو انتخاب کن، بخر، انتخاب کن (فعالش کن)، بفروش یا به کاربر دیگه انتقال بده.\n"
     "┘─ دکمه‌ی «انبار» ایموجی‌های خریداری‌شده‌ت رو نشون می‌ده و می‌تونی ارتقاشون بدی."),
    ("🎓 روباهیو درس",
     "بخش آموزشی؛ سؤال درسی جواب می‌دی و توی لیدربرد «بیشترین پاسخ درست» رتبه می‌گیری.\n\n"
     "📌 دستور:\n<code>روباهیو درس</code>\n\n"
     "┘─ توی گروه لینک ورود به پیوی یا مینی‌اپ درس میاد و توی پیوی، پنل درس مستقیم باز می‌شه.\n\n"
     "✍️ طراحی سؤال (فقط توی پیوی ربات):\n<code>طراحی سوال</code>\n"
     "┘─ سؤال خودت رو می‌سازی تا بقیه جواب بدن؛ اسم طراح سؤال هم نمایش داده می‌شه."),
    ("🌍 پرچم",
     "پرچم کشورت رو کنار اسمت نمایش بده.\n\n"
     "📌 دستور:\n<code>پرچم</code>\n\n"
     "┘─ از لیست، پرچم موردنظرت رو انتخاب کن؛ توی نمایش‌های داخل ربات کنار نامت دیده می‌شه.\n"
     "┘─ با «❌ حذف پرچم» برش می‌داری."),
    ("🔗 روباهیو وصل شو",
     "وصل کردن موقت دو گروه برای گفت‌وگو.\n\n"
     "📌 دستور (توی گروه):\n<code>روباهیو وصل شو</code>\n\n"
     "┘─ ربات برای گروه‌های دیگه دعوت می‌فرسته؛ اولین گروهی که دکمه‌ی «بله، در رو باز کن» رو بزنه وصل می‌شه.\n"
     "┘─ ۳۰ دقیقه فرصت گفت‌وگو دارید. فقط پیامی که روی پیام گروه مقابل (یا پیام «وصل شدید») ریپلای شده باشه رد می‌شه.\n"
     "┘─ لینک و یوزرنیم رد نمی‌شه.\n"
     "┘─ زیر هر پیام رسیده دکمه‌ی «گزارش» هست و گزارش‌ها برای پشتیبانی می‌ره.\n"
     "┘─ ادمین‌های هر گروه می‌تونن با «پایان گفت و گو» زودتر قطعش کنن."),
    ("🎰 قرعه‌کشی",
     "قرعه‌کشی‌های ربات که پشتیبانی راه می‌ندازه.\n\n"
     "📌 دستور:\n<code>/giveaway</code>\n\n"
     "┘─ پشتیبانی قرعه‌کشی می‌سازه و لینکش رو می‌ذاره.\n"
     "┘─ از لینک وارد ربات می‌شی، شرایط (مثل عضویت در کانال‌ها و کپچا) رو انجام می‌دی و شرکت می‌کنی.\n"
     "┘─ برنده‌ها بعد از پایان زمان قرعه‌کشی به‌صورت تصادفی انتخاب می‌شن."),
    ("💼 کیف روب پوینت",
     "گاهی با فعالیت اعضا توی گپ، یک کیف شانسی ظاهر می‌شه.\n\n"
     "┘─ بعد از رد و بدل شدن حدود ۴۰ پیام توی گپ، با یک احتمال کیف می‌افته؛ بین دو کیف حداقل ۱ ساعت فاصله هست.\n"
     "┘─ کیف فقط ۱۰ دقیقه موجوده؛ اگه کسی بازش نکنه جمع می‌شه.\n"
     "┘─ کسی که اول بازش کنه یک مبلغ تصادفی می‌گیره: ممکنه پوچ باشه، از چند صد تا چند هزار روب‌پوینت جایزه داشته باشه یا حتی کمی از موجودیت کم بشه 😅"),
    ("🔐 بازیابی اکانت",
     "اکانتت رو به یک حساب تلگرام دیگه منتقل کن.\n\n"
     "📌 دستور (فقط پیوی ربات):\n<code>/account_recovery</code>\n<code>/بازیابی اکانت</code>\n\n"
     "┘─ «🔐 دریافت کد» رو بزن؛ یک کد ۱۶ رقمی تصادفی می‌گیری که فقط ۳ ساعت اعتبار داره.\n"
     "┘─ توی حساب جدید «⌨️ وارد کردن کد» رو بزن و کد رو وارد کن.\n"
     "⚠️ کد بازیابی رو به هیچ‌کس نده؛ هر کی کد معتبر رو داشته باشه می‌تونه همه‌ی اطلاعات اکانتت رو منتقل کنه."),
    ("🆘 پشتیبانی",
     "ارتباط با تیم پشتیبانی ربات.\n\n"
     "📌 دستور (یکی از این‌ها):\n<code>پشتیبانی</code>\n<code>ارتباط با پشتیبانی</code>\n\n"
     "┘─ دکمه‌ی «📩 ارسال تیکت» رو بزن، پیامت رو بنویس و بفرست؛ پاسخ پشتیبانی همین‌جا برات ارسال می‌شه.\n"
     "┘─ با دکمه‌ی «🆔 آیدی پشتیبانی» هم می‌تونی مستقیم به پشتیبانی پیام بدی."),
    ("🚀 مینی اپ",
     "نسخه‌ی گرافیکی بازی توی خود تلگرام.\n\n"
     "┘─ از دکمه‌ی «🚀 ورود به مینی اپ» توی پیام /start وارد می‌شی.\n"
     "┘─ پروفایل روباه، دکمه‌های برداشت و ارتقا، لیدربرد و چت‌روم و درس رو اون‌جا داری."),
    ("➕ افزودن ربات به گروه",
     "برای کار کردن ربات توی گروهت:\n\n"
     "┘─ گروه باید بیشتر از ۲۰ عضو داشته باشه؛ توی گروه‌های کوچیک‌تر ربات خودش خارج می‌شه.\n"
     "┘─ ربات رو ادمین گروه کن تا همه‌ی پیام‌ها رو ببینه (یا Privacy ربات خاموش باشه).\n"
     "┘─ لینک افزودن ربات رو توی پیام /start داری.\n"
     "┘─ پشتیبانی می‌تونه هر بخش رو برای یک گپ غیرفعال یا دوباره فعال کنه."),
]




MINI_APP_URL = os.environ.get("MINI_APP_URL", "https://web-production-a8598.up.railway.app").strip().rstrip("/")

def miniapp_url(view=None):
    return MINI_APP_URL + (("?view=" + view) if view else "") if MINI_APP_URL else ""

def miniapp_button(view=None, text="🎄 ورود به مینی اپ"):
    url = miniapp_url(view)
    return InlineKeyboardButton(text, web_app=WebAppInfo(url=url)) if url else None

# منوهای پیوی که معادلشان در مینی‌اپ هست؛ به‌جای پنل داخل بات، دکمهٔ مینی‌اپ نمایش داده می‌شود.
PRIVATE_MINIAPP_MENU_RE = re.compile(
    r"^\s*(?:"
    r"/(?:fox|pets?|shop|leaderboard|games)(?:@\w+)?"
    r"|/?(?:🦊 )?(?:روباه(?: روباه)?|روبی|روباهیو)"
    r"|/?(?:پت|پتم|پت من|پت‌ها|حیوان|حیوون)"
    r"|/?(?:🎁 )?(?:شاپ|فروشگاه) روبی"
    r"|/?(?:لیدربرد|لیدر برد|[Ll]eaderboard)"
    r"|/?(?:🎡 )?(?:گردونه|چرخ شانس|چرخ)"
    r"|/?(?:🏦 )?بانک(?: روبی)?"
    r"|/?کازینو(?: روبی)?"
    r")\s*$"
)


async def private_miniapp_menu_gate(update, context):
    button = miniapp_button()
    if not button:
        return  # بدون آدرس مینی‌اپ، همان منوهای قبلی کار می‌کنند
    await update.message.reply_text(
        "❄️ این بخش داخل مینی‌اپه، بیا کنار شومینه 👇",
        reply_markup=InlineKeyboardMarkup([[button]]),
    )
    raise ApplicationHandlerStop


def welcome_text():
    return (
        "🎄❄️ کریسمس مبارک! به دنیای زمستونی روباهیو خوش اومدی 🦊🎅\n\n"
        "من یه روباه بازیگوشم که میام توی گروهت زندگی می‌کنم؛ "
        "بچه‌های گروه با نوشتن «روب روب» بهم غذا می‌دن، روب‌پوینت جمع می‌کنن، "
        "می‌رن شکار، بازی‌های گروهی راه می‌ندازن و برای رتبه‌ی اول توی لیدربرد رقابت می‌کنن.\n\n"
        "🐾 چیزهایی که می‌تونی توی گروهت باهام تجربه کنی:\n"
        "• جمع کردن روب‌پوینت و بالا رفتن لول\n"
        "• داشتن روباه شخصی خودت، تغذیه و ارتقاش\n"
        "• رفتن به شکار و نجات روباه‌های زخمی\n"
        "• بازی‌های گروهی (دوز، سنگ‌کاغذقیچی، دارت، بسکتبال، بولینگ)\n"
        "• بانک روبی برای پس‌انداز و انتقال پوینت\n"
        "• گردونه‌ی شانس روزانه و جدول امتیازات\n\n"
        f"⚠️ نکته: من فقط توی گروه‌های بالای {MIN_GROUP_MEMBERS} نفر مستقر می‌شم؛ "
        "اگه گروهت کوچیک‌تر باشه خودم به‌آرومی از گروه خارج می‌شم.\n\n"
        "☃️ برای شروع، منو به گروهت اضافه کن یا وارد مینی‌اپ شو 👇\n📖 راهنمای کامل: /help"
    )


def welcome_keyboard(context):
    rows = []
    username = getattr(context.bot, "username", None)
    if username:
        rows.append([InlineKeyboardButton("➕ افزودن من به گروه", url=f"https://t.me/{username}?startgroup=true")])
    wb = miniapp_button(text="🎄 ورود به مینی اپ")
    if wb: rows.append([wb])
    else: rows.append([InlineKeyboardButton("📖 راهنمای کامل ❓", callback_data="guide:main")])
    return InlineKeyboardMarkup(rows)


def guide_list_text():
    return ("📖 راهنمای کامل ربات روباهیو 🦊\n\n"
            "هر بخشی رو که می‌خوای لمس کن؛ توضیح کامل و دستورش اون‌جاست.\n"
            "💡 دستورها رو لمس کنی کپی می‌شن.")


def guide_list_keyboard():
    rows, row = [], []
    for i, (title, _desc) in enumerate(GUIDE_TOPICS):
        row.append(InlineKeyboardButton(title, callback_data=f"guide:item:{i}"))
        if len(row) == 2:
            rows.append(row); row = []
    if row: rows.append(row)
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="guide:home")])
    return InlineKeyboardMarkup(rows)


def guide_item_text(idx):
    title, desc = GUIDE_TOPICS[idx]
    return f"<b>{title}</b>\n\n{desc}"


def guide_item_keyboard(idx):
    nav = []
    if idx > 0:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"guide:item:{idx - 1}"))
    if idx < len(GUIDE_TOPICS) - 1:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"guide:item:{idx + 1}"))
    rows = [nav] if nav else []
    rows.append([InlineKeyboardButton("🔙 بازگشت به راهنما", callback_data="guide:main")])
    return InlineKeyboardMarkup(rows)


async def help_command(update, context):
    if not await require_membership(update, context):
        return
    await update.message.reply_text(guide_list_text(), reply_markup=guide_list_keyboard(), **reply_kwargs(update.message))


async def start_command(update, context):
    # پیلود رفرال رو همین اول ذخیره می‌کنیم؛ چون اگه کاربر هنوز عضو کانال‌ها نباشه،
    # require_membership همینجا برمی‌گرده و قبلاً کد رفرال اصلاً پردازش نمی‌شد.
    if context.args:
        payload = context.args[0].strip()
        gw_m = re.fullmatch(r"gw_(\d+)(?:_(\d+))?", payload)
        if gw_m:
            # لینک قرعه‌کشی: کانال‌های اجباری مخصوص خودش رو داره، پس از چک عضویتِ اصلیِ ربات رد می‌شه.
            await giveaway_start(update, context, int(gw_m.group(1)), int(gw_m.group(2)) if gw_m.group(2) else None)
            return
        if re.fullmatch(r"ref_\d+", payload):
            context.user_data['pending_referral'] = payload
    if not await require_membership(update, context):
        return
    # لینک «⚽ پیش‌بینی» زیر پست کانال اصلی: start=fb_<id>
    if context.args:
        fb_m = re.fullmatch(r"fb_(\d+)", context.args[0].strip())
        if fb_m:
            await football_open_from_link(update, context, int(fb_m.group(1)))
            return
    # لینک «طراحی سؤال» مستقیماً کاربر را به جریان خصوصی طراحی سؤال می‌برد.
    if context.args and context.args[0].strip().lower() == "design_question":
        if await start_design_question(update, context):
            return
    # لینک «روباهیو درس» از گروه مستقیماً پنل درس را در پیوی باز می‌کند؛ کاربر لازم نیست دوباره تایپ کند.
    if context.args and context.args[0].strip().lower() == "edu_panel":
        session = get_session()
        try:
            get_or_create_user(session, update.effective_user)
        finally:
            session.close()
        await education_command(update, context)
        return
    if context.args and context.args[0].strip().lower() == "recovery":
        await recovery_command(update, context)
        return
    # لینک «درس در مینی‌اپ» از گروه: پیام خصوصی با دکمه‌ی باز کردن مینی‌اپ درس (web_app فقط در پیوی کار می‌کند).
    if context.args and context.args[0].strip().lower() == "edu_app":
        session = get_session()
        try:
            get_or_create_user(session, update.effective_user)
        finally:
            session.close()
        _row = education_module.edu_miniapp_row()
        await update.message.reply_text(
            "🚀 برای باز کردن درس در مینی‌اپ، دکمه‌ی زیر را بزن 👇",
            reply_markup=InlineKeyboardMarkup([_row] if _row else []),
        )
        await education_command(update, context)
        return
    session = get_session()
    try:
        existing = session.get(User, update.effective_user.id)
        user = get_or_create_user(session, update.effective_user)
        payload = context.user_data.pop('pending_referral', None)
        if existing is None and payload:
            await handle_referral_signup(session, user, payload, context)
    finally:
        session.close()
    await update.message.reply_text(welcome_text(), reply_markup=welcome_keyboard(context), **reply_kwargs(update.message))


async def handle_referral_signup(session, new_user, payload, context):
    """وقتی کاربر جدید از لینک اختصاصی یکی دیگه وارد می‌شه، یک زیرمجموعه‌ی در-انتظار-تایید می‌سازه."""
    m = re.fullmatch(r"ref_(\d+)", (payload or "").strip())
    if not m:
        return
    referrer_id = int(m.group(1))
    if referrer_id == new_user.telegram_id:
        return
    referrer = session.get(User, referrer_id)
    if referrer is None:
        return
    already = session.query(Referral).filter(Referral.referred_id == new_user.telegram_id).first()
    if already:
        return
    referral = Referral(referrer_id=referrer_id, referred_id=new_user.telegram_id, status="pending")
    session.add(referral)
    session.commit()
    referred_display = (
        f"@{new_user.username}" if new_user.username else mention_of(new_user.telegram_id, new_user.first_name or "کاربر ناشناس")
    )
    referrer_display = (
        f"@{referrer.username}" if referrer.username else mention_of(referrer.telegram_id, referrer.first_name or "کاربر ناشناس")
    )
    # آمار معرف (کل/تاییدشده/در انتظار) رو همینجا حساب می‌کنیم تا هم توی پیام ادمین
    # برای تصمیم‌گیری نشون داده بشه، هم برای خود معرف فرستاده بشه؛ چون قبلاً معرف
    # هیچ اطلاعی از ثبت شدن زیرمجموعه‌ش نمی‌گرفت و فقط پیام ادمین می‌رفت.
    total = session.query(Referral).filter(Referral.referrer_id == referrer_id).count()
    approved = session.query(Referral).filter(Referral.referrer_id == referrer_id, Referral.status == "approved").count()
    pending = session.query(Referral).filter(Referral.referrer_id == referrer_id, Referral.status == "pending").count()
    caption = (
        "🔗 زیرمجموعه‌ی جدید در انتظار تایید\n\n"
        f"👤 معرف: {referrer_display} (آیدی: {referrer_id})\n"
        f"🆕 کاربر جدید: {referred_display}\n\n"
        f"📊 آمار این معرف: {total:,} کل | {approved:,} تاییدشده | {pending:,} در انتظار\n"
        f"💰 در صورت تایید، {REFERRAL_REWARD:,} روب‌پوینت به معرف داده می‌شه."
    )
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ تایید", callback_data=f"ref:approve:{referral.id}"),
        InlineKeyboardButton("❌ رد", callback_data=f"ref:reject:{referral.id}"),
    ]])
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(chat_id=admin_id, text=caption, reply_markup=kb)
        except Exception:
            logger.warning("ارسال زیرمجموعه‌ی جدید به ادمین %s ناموفق بود", admin_id)
    # به خودِ معرف هم خبر بدیم که دعوتش ثبت شده و در انتظار تاییده، وگرنه معرف تا وقتی
    # خودش دستی /رفرال رو نزنه، هیچ‌وقت متوجه نمی‌شه که کسی با لینکش وارد شده.
    try:
        await context.bot.send_message(
            chat_id=referrer_id,
            text=(
                f"🔗 {referred_display} با لینک اختصاصی تو وارد ربات شد!\n"
                "⏳ این زیرمجموعه الان در انتظار تایید پشتیبانیه.\n\n"
                f"👥 کل زیرمجموعه: {total:,}\n"
                f"✅ تاییدشده: {approved:,}\n"
                f"⏳ در انتظار تایید: {pending:,}"
            )
        )
    except Exception:
        logger.info("اطلاع‌رسانی آمار زیرمجموعه به معرف %s ناموفق بود", referrer_id)


async def referral_admin_button(update, context):
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id not in ADMIN_IDS:
        await q.answer("⛔️ این دکمه فقط برای پشتیبانیه.", show_alert=True)
        return
    m = re.fullmatch(r"ref:(approve|reject):(\d+)", q.data or "")
    if not m:
        await q.answer()
        return
    action, referral_id = m.group(1), int(m.group(2))
    session = get_session()
    try:
        referral = session.get(Referral, referral_id)
        if not referral:
            await q.answer("این زیرمجموعه دیگه پیدا نشد.", show_alert=True)
            return
        if referral.status != "pending":
            await q.answer("قبلاً روی این زیرمجموعه تصمیم گرفته شده.", show_alert=True)
            return
        referred = session.get(User, referral.referred_id)
        referrer = session.get(User, referral.referrer_id)
        referred_display = (
            f"@{referred.username}" if referred and referred.username else (mention_of(referred.telegram_id, referred.first_name) if referred else "کاربر ناشناس")
        )
        referrer_display = (
            f"@{referrer.username}" if referrer and referrer.username else (mention_of(referrer.telegram_id, referrer.first_name) if referrer else "کاربر ناشناس")
        )
        if action == "approve":
            referral.status = "approved"
            referral.reward = REFERRAL_REWARD
            referral.decided_at = now_utc()
            referral.decided_by = q.from_user.id
            if referrer:
                referrer.fox_points = (referrer.fox_points or 0) + REFERRAL_REWARD
            session.commit()
            await q.answer("✅ تایید شد.", show_alert=True)
            try:
                await q.message.edit_text(
                    f"✅ زیرمجموعه تایید شد.\n\n👤 معرف: {referrer_display}\n🆕 کاربر: {referred_display}\n"
                    f"💰 {REFERRAL_REWARD:,} روب‌پوینت به معرف اضافه شد."
                )
            except Exception:
                pass
            if referrer:
                try:
                    await context.bot.send_message(
                        chat_id=referrer.telegram_id,
                        text=f"🎉 زیرمجموعه‌ی تو تایید شد و {REFERRAL_REWARD:,} روب‌پوینت گرفتی!"
                    )
                except Exception:
                    pass
        else:
            referral.status = "rejected"
            referral.decided_at = now_utc()
            referral.decided_by = q.from_user.id
            session.commit()
            await q.answer("❌ رد شد.", show_alert=True)
            try:
                await q.message.edit_text(
                    f"❌ زیرمجموعه رد شد.\n\n👤 معرف: {referrer_display}\n🆕 کاربر: {referred_display}"
                )
            except Exception:
                pass
    finally:
        session.close()


def referral_text(user, session, bot_username):
    total = session.query(Referral).filter(Referral.referrer_id == user.telegram_id).count()
    approved = session.query(Referral).filter(Referral.referrer_id == user.telegram_id, Referral.status == "approved").count()
    pending = session.query(Referral).filter(Referral.referrer_id == user.telegram_id, Referral.status == "pending").count()
    earned = approved * REFERRAL_REWARD
    link = f"https://t.me/{bot_username}?start=ref_{user.telegram_id}" if bot_username else "لینک بعد از تنظیم یوزرنیم ربات فعال می‌شه."
    return (
        "🔗 زیرمجموعه‌گیری روباهیو\n\n"
        "هر کسی با لینک اختصاصی خودت وارد ربات بشه، بعد از تایید پشتیبانی "
        f"{REFERRAL_REWARD:,} روب‌پوینت بهت می‌ده!\n\n"
        f"🔗 لینک اختصاصی تو:\n{link}\n\n"
        f"👥 کل زیرمجموعه: {total:,}\n"
        f"✅ تاییدشده: {approved:,}\n"
        f"⏳ در انتظار تایید: {pending:,}\n"
        f"💰 روب‌پوینت کسب‌شده از زیرمجموعه: {earned:,}"
    )


async def referral_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        bot_username = getattr(context.bot, "username", None)
        text = referral_text(user, session, bot_username)
    finally:
        session.close()
    await update.message.reply_text(text, **reply_kwargs(update.message))


async def guide_callback(update, context):
    q = update.callback_query
    data = q.data or ""
    if data == "guide:home":
        await q.answer()
        try:
            await q.message.edit_text(welcome_text(), reply_markup=welcome_keyboard(context))
        except Exception:
            pass
        return
    if data == "guide:main":
        await q.answer()
        try:
            await q.message.edit_text(guide_list_text(), reply_markup=guide_list_keyboard())
        except Exception:
            pass
        return
    m = re.fullmatch(r"guide:item:(\d+)", data)
    if m:
        idx = int(m.group(1))
        if 0 <= idx < len(GUIDE_TOPICS):
            await q.answer()
            try:
                await q.message.edit_text(guide_item_text(idx), reply_markup=guide_item_keyboard(idx), parse_mode="HTML")
            except Exception:
                pass
        return


async def profile_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        next_level, remaining = points_to_next_level(user.points)
        next_text = f"{remaining} پوینت تا لول {next_level}" if next_level else "🏆 بالاترین لول فعلی"
        unlocked = get_unlocked_games(user.level)
        games = "، ".join(GAME_NAMES_FA[g] for g in unlocked) if unlocked else "هنوز بازی‌ای باز نشده"
        text = (
            f"👤 آمار {mention_of(user.telegram_id, user.first_name or 'کاربر')}\n\n"
            f"💰 پوینت فعلی: {user.points}\n📈 پوینت کسب‌شده: {user.total_earned}\n"
            f"⭐ سطح: {user.level}\n⏳ {next_text}\n🎮 بازی‌های باز: {games}" + (f"\n🐾 پت: {pets_mod.PETS[pets_mod.pet_active(user)]['emoji']} لول {pets_mod.pet_status(user, user.first_name or "")['level']}" if pets_mod.pet_active(user) else "\n🐾 پت: هنوز پت نگرفتی")
        )
    finally:
        session.close()
    await update.message.reply_text(text, **reply_kwargs(update.message))


async def games_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        unlocked = get_unlocked_games(user.level)
    finally:
        session.close()
    await update.message.reply_text(
        "🎮 منوی بازی\n\n" +
        "\n".join(f"• {GAME_NAMES_FA[g]} {GAME_EMOJIS[g]}" for g in unlocked) +
        "\n\n👥 بازی دونفره در گروه:\n"
        "روی پیام حریف ریپلای کن و /challenge dice بفرست.",
        **reply_kwargs(update.message)
    )


async def ruby_games_command(update, context):
    if not await require_membership(update, context): return
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        if await guard_fox_sickness(update, context, session, user): return
        if user.level<3:
            await update.message.reply_text("🔒 پیوستن و ساخت بازی روبی از لول 3 باز می‌شود.",**reply_kwargs(update.message)); return
    finally: session.close()
    owner_id=update.effective_user.id
    kb=InlineKeyboardMarkup([
        [InlineKeyboardButton("🧩 بازی روبی دوز XO",callback_data=f"rg:xo:{owner_id}")],
        [InlineKeyboardButton("🔫 بازی روبی سنگ کاغذ قیچی",callback_data=f"rg:rps:{owner_id}")],
        [InlineKeyboardButton("🎯 بازی روبی دارت",callback_data=f"rg:darts:{owner_id}")],
        [InlineKeyboardButton("🏀 بازی روبی بسکتبال",callback_data=f"rg:basketball:{owner_id}")],
        [InlineKeyboardButton("🎳 بازی روبی بولینگ",callback_data=f"rg:bowling:{owner_id}")],
    ])
    await update.message.reply_text("🕹 بازی های روبی 🦊\n\n❗️ لطفا بازی مورد نظر را انتخاب کنید ⬇️\n\n🧩 بازی روبی دوز XO\n┘─ محدودیت بازیکن : 2 روباه🦊\n\n🔫 بازی روبی سنگ کاغذ قیچی\n┘─ محدودیت بازیکن : 2 روباه🦊\n\n🎯 بازی روبی دارت\n┘─ محدودیت بازیکن : 2 - 4 روباه🦊\n\n🏀 بازی روبی بسکتبال\n┘─ محدودیت بازیکن : 2 - 3 روباه🦊\n\n🎳 بازی روبی بولینگ\n┘─ محدودیت بازیکن : 2 - 4 روباه🦊\n\n⛔️ فقط خودت می‌تونی روی این پنل بزنی.",reply_markup=kb,**reply_kwargs(update.message))


CASINO_DISABLED_TEXT = "🃏 کازینو روبی فعلاً غیرفعال است و در حال تعمیر می‌باشد 🛠\nبه‌زودی دوباره باز می‌شود."


async def casino_disabled_gate(update, context):
    """کازینو کلاً خاموش است: ساخت میز، انتخاب بازی و پیوستن به میزهای کازینو بسته می‌شود.
    بازی‌های نیمه‌تمام (حرکت‌ها/برداشت) بسته نمی‌شوند تا پول کسی گیر نکند."""
    if not CASINO_DISABLED:
        return
    q = update.callback_query
    if not q or not q.data:
        return
    data = q.data
    if data.startswith("rjoin:"):
        session = get_session()
        try:
            t = session.get(RubyTable, int(data.split(":")[1]))
            if not t or not str(t.game_type or "").startswith("cz_"):
                return
            if t.status == "open":
                t.status = "expired"
                await _refund_ruby_table(session, t)
                session.commit()
        except Exception as exc:
            logger.warning("casino gate rjoin failed: %s", exc)
            return
        finally:
            session.close()
    try:
        await q.answer("🃏 کازینو روبی فعلاً غیرفعال است و در حال تعمیر می‌باشد 🛠", show_alert=True)
    except Exception:
        pass
    raise ApplicationHandlerStop


async def casino_command(update, context):
    if not await require_membership(update, context): return
    owner_id=update.effective_user.id
    rocket_owner = _rkt_allowed(owner_id)
    if CASINO_DISABLED and not rocket_owner:
        await update.message.reply_text(CASINO_DISABLED_TEXT, **reply_kwargs(update.message)); return
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        if not rocket_owner and await guard_fox_sickness(update, context, session, user): return
        if user.level<CASINO_UNLOCK_LEVEL and not rocket_owner:
            await update.message.reply_text(f"🔒 کازینو روبی از سطح {CASINO_UNLOCK_LEVEL} باز می‌شود.\n⭐ سطح فعلی تو: {user.level}",**reply_kwargs(update.message)); return
    finally: session.close()
    kb=_casino_menu_kb(owner_id)
    await update.message.reply_text(f"🃏 کازینو روبی🦊\n\n❗️ لطفا قمار مورد نظر را انتخاب کنید ⬇️\n\n🎰 اسلات\n┘─ محدودیت بازیکن : 1 - 3 روباه🦊\n┘─ ۲ نفر یا بیشتر: بالاترین امتیاز تنها برنده‌ی کل جایزه‌ست\n\n🎲 تاس\n┘─ محدودیت بازیکن : 1 - 2 روباه🦊\n┘─ دو نفره: قانون بازی رو سازنده‌ی میز انتخاب می‌کنه و برای هر دو نفر یکسانه\n\n🐇 خرگوش خور\n┘─ محدودیت بازیکن : 2 - 2 روباه🦊\n\n🃏 بازی دوتایی‌ها\n┘─ محدودیت بازیکن : 2 روباه🦊 · 16 خانه · 8 جفت\n┘─ زمان هر نوبت: 60 ثانیه\n\n💥 بمب\n┘─ یک‌نفره · ۱۲ خانه · ۳ بمب رندوم\n┘─ هر خانه‌ی سالم: ۲۵٪ اضافه روی مبلغ ورودی (تجمعی)؛ با بمب، جایزه صفر\n\n🔴 پلینکو\n┘─ یک‌نفره · ۱۴ ردیف · حالت آرام و وحشی · نتیجه به‌صورت گیف\n┘─ ضریب تا ۲۰ برابر مبلغ شرط!\n\n⛔️ فقط خودت می‌تونی روی این پنل بزنی.",reply_markup=kb,**reply_kwargs(update.message))

RUBY_GAME_CONFIG={
    # key: (نام, حداقل بازیکن, حداکثر بازیکن, امکان مبلغ ورودی)
    "xo":("🧩 بازی روبی دوز XO",2,2,True),"rps":("🔫 بازی روبی سنگ کاغذ قیچی",2,2,True),
    "darts":("🎯 بازی روبی دارت",2,4,True),"basketball":("🏀 بازی روبی بسکتبال",2,3,True),"bowling":("🎳 بازی روبی بولینگ",2,4,True),
    "cz_wheel":("🎰 اسلات",1,3,True),"cz_dice":("🎲 تاس",1,2,True),"cz_rabbit":("🐇 خرگوش خور",2,2,True),
    "cz_pairs":("🃏 بازی دوتایی‌ها",2,2,True),"cz_bomb":("💥 بمب",1,1,True),
}
CASINO_UNLOCK_LEVEL = 5

# ایموجی مخصوص هر بازی روبی که کاربر باید خودش با ریپلای روی پنل بفرستد.
RUBY_GAME_EMOJI={"darts":"🎯","basketball":"🏀","bowling":"🎳","cz_dice":"🎲","cz_wheel":"🎰"}
RUBY_EMOJI_TO_GAME={v:k for k,v in RUBY_GAME_EMOJI.items()}

# شرط‌بندی تاس کازینو: در حالت دو نفره از بین 4 گزینه یکی رو سازنده انتخاب می‌کنه؛
# نقطه‌مقابلش خودکار برای حریف می‌شه (فرد↔زوج ، بالاترین تاس↔پایین‌ترین تاس).
# در حالت تکی فقط فرد/زوج معنا داره.
DICE_BET_LABELS = {"odd": "🔢 فرد", "even": "🔢 زوج", "high": "⬆️ بالاترین تاس", "low": "⬇️ پایین‌ترین تاس"}
DICE_BET_COMPLEMENT = {"odd": "even", "even": "odd", "high": "low", "low": "high"}   # فقط برای میزهای قدیمی
# دو نفره: سازنده‌ی میز «قانون بازی» را انتخاب می‌کند و همان قانون برای هر دو نفر اجرا می‌شود
# (مثلاً «بزرگ‌ترین عدد برنده است» یعنی هر کس تاسش بزرگ‌تر بود برنده است؛ نه اینکه یک نفر بالا و دیگری پایین بگیرد).
DICE_RULE_LABELS = {"high": "⬆️ بزرگ‌ترین عدد برنده است", "low": "⬇️ کوچک‌ترین عدد برنده است"}

def dice_rule_winner(rule, a, b, va, vb):
    """قانون مشترک؛ آیدی برنده را برمی‌گرداند (یا None اگر مساوی)."""
    if va == vb: return None
    if rule == 'high': return a if va > vb else b
    if rule == 'low': return a if va < vb else b
    return None
DICE_SOLO_WIN_MULTIPLIER = 1.9  # ضریب برد بازی تکی تاس (فرد/زوج)

def dice_bet_wins(bet, my_value, other_value):
    if bet == 'odd': return (my_value + other_value) % 2 == 1
    if bet == 'even': return (my_value + other_value) % 2 == 0
    if bet == 'high': return my_value > other_value
    if bet == 'low': return my_value < other_value
    return False

# اسلات: بر اساس اسلات‌ماشین تلگرام (dice.value از 1 تا 64).
# value=43 یعنی سه‌تا لیمو 🍋 و value=64 یعنی سه‌تا هفت 7️⃣ (جکپات).
# ضرایب اسلات تک‌نفره بر اساس امتیاز نهایی
# دیکد مقدار اسلات‌ماشین تلگرام (1 تا 64) به سه مهره‌ی هر ردیف.
# فرمول استاندارد: v=value-1 در مبنای 4 نوشته می‌شه؛ رقم‌ها: 0=BAR ، 1=🍇 ، 2=🍋 ، 3=7️⃣
WHEEL_REEL_SYMBOL = {0: "bar", 1: "🍇", 2: "🍋", 3: "7️⃣"}
WHEEL_REEL_POINTS = {0: 0, 1: 7, 2: 15, 3: 20}

def wheel_decode(value):
    v = value - 1
    d1 = v % 4; v //= 4
    d2 = v % 4; v //= 4
    d3 = v % 4
    return [d1, d2, d3]

def wheel_score(value):
    digits = wheel_decode(value)
    points = sum(WHEEL_REEL_POINTS[d] for d in digits)
    combo = " ".join(WHEEL_REEL_SYMBOL[d] for d in digits)
    return points, combo

def wheel_last_reel_is_bar(value):
    """اگه رول آخر (سومین مهره) bar باشه، جایزه همیشه صفره؛ فارغ از امتیاز کل."""
    return WHEEL_REEL_SYMBOL[wheel_decode(value)[-1]] == "bar"

def wheel_is_jackpot(value):
    """دقیقاً سه‌تا 7️⃣ (بیشترین مقدار اسلات‌ماشین یعنی 64)."""
    return value == 64

RUBY_COOLDOWN_SECONDS = 90
CASINO_COOLDOWN_SECONDS = 4 * 60

RPS_CHOICES = {"rock": "✊", "paper": "🖐", "scissors": "✌️"}
RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
RPS_TOTAL_ROUNDS = 5

XO_LINES = [(0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6)]

def ruby_cooldown_remaining(user, game_key=None):
    last = aware(user.last_casino_game_at if game_key and game_key.startswith('cz_') and hasattr(user, 'last_casino_game_at') else user.last_ruby_game_at)
    if not last:
        return 0
    cooldown = CASINO_COOLDOWN_SECONDS if game_key and game_key.startswith('cz_') else RUBY_COOLDOWN_SECONDS
    remaining = cooldown - (now_utc()-last).total_seconds()
    return max(0, int(remaining))

def max_entry_for_game(key):
    return CASINO_MAX_ENTRY if key.startswith('cz_') else RUBY_MAX_ENTRY

# حداقل ورودی بمب بالاتره: با جایزه‌ی ثابت +۵٬۰۰۰ خانه‌ی ۴، ورودی کم برای کاربر سود تضمینی می‌شد.
BOMB_MIN_ENTRY = 5000

def min_entry_for_game(key):
    return BOMB_MIN_ENTRY if key == 'cz_bomb' else CASINO_MIN_ENTRY

def profile_buttons(ids, names_by_id=None):
    names_by_id = names_by_id or {}
    rows=[]
    for uid in ids:
        rows.append([InlineKeyboardButton(f"👤 {strip_mentions(names_by_id.get(uid, str(uid)))}", url=f"tg://user?id={uid}")])
    return rows

def ruby_table_keyboard(table_id):
    return InlineKeyboardMarkup([[InlineKeyboardButton("🎮 شرکت کردن در بازی",callback_data=f"rjoin:{table_id}")]])

def rps_keyboard(tid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(RPS_CHOICES['rock'],callback_data=f"rrps:{tid}:rock"),
        InlineKeyboardButton(RPS_CHOICES['paper'],callback_data=f"rrps:{tid}:paper"),
        InlineKeyboardButton(RPS_CHOICES['scissors'],callback_data=f"rrps:{tid}:scissors"),
    ]])

RPS_ROUND_TIMEOUT_SECONDS = 60

def render_rps_panel(tid,name,pot_line,ids,names_by_id,state,extra=""):
    wins=state.get('wins',{})
    starter=state.get('starter')
    lines=[]
    for uid in ids:
        tag=" 🎬 (شروع‌کننده این راند)" if uid==starter else ""
        lines.append(f"👤 {names_by_id.get(uid,str(uid))} — {wins.get(str(uid),0)} برد{tag}")
    pending=[uid for uid in ids if str(uid) not in state.get('choices',{})]
    wait_line=("\n\n⏳ در انتظار انتخاب: "+"، ".join(names_by_id.get(uid,str(uid)) for uid in pending)) if pending else ""
    extra_block=f"{extra}\n\n" if extra else ""
    text=(f"🕹 {name}\n\n🎮 بازی در جریانه!{pot_line}\n\n"
          f"{extra_block}"
          f"🔁 راند {state.get('round',1)} از {RPS_TOTAL_ROUNDS}\n\n"+"\n".join(lines)+wait_line+
          f"\n\n⏱ هر بازیکن {RPS_ROUND_TIMEOUT_SECONDS} ثانیه وقت داره انتخاب کنه؛ اگه ننداخت بازنده‌ی راند می‌شه.")
    return text,rps_keyboard(tid)

def xo_keyboard(tid,board):
    rows=[]
    for r in range(3):
        row=[]
        for c in range(3):
            i=r*3+c
            label=board[i] if board[i] else "◻️"
            row.append(InlineKeyboardButton(label,callback_data=f"rxo:{tid}:{i}"))
        rows.append(row)
    return InlineKeyboardMarkup(rows)

def render_xo_panel(tid,name,pot_line,ids,names_by_id,state):
    turn_id=state['turn']; turn_symbol=state['symbols'].get(str(turn_id),'?')
    lines=[f"{state['symbols'].get(str(uid),'?')} — {names_by_id.get(uid,str(uid))}" for uid in ids]
    text=(f"🕹 {name}\n\n🎮 بازی در جریانه!{pot_line}\n\n"+"\n".join(lines)+
          f"\n\n▶️ نوبت: {names_by_id.get(turn_id,str(turn_id))} ({turn_symbol})\n⏱ زمان باقی‌مانده نوبت: {ruby_turn_remaining(state)} ثانیه")
    return text,xo_keyboard(tid,state['board'])

def ruby_turn_remaining(state):
    raw=state.get('turn_started_at')
    if not raw: return 60
    try:
        started=datetime.fromisoformat(raw)
        if started.tzinfo is None: started=started.replace(tzinfo=timezone.utc)
        return max(0,int(60-(now_utc()-started).total_seconds()))
    except Exception: return 60

async def ruby_simple_turn_timeout(context):
    tid=int(context.job.data['tid']); token=context.job.data.get('token')
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type not in ('xo','cz_rabbit'): return
        state=json.loads(t.state or '{}')
        if token and state.get('turn_token')!=token: return
        if ruby_turn_remaining(state)>0:
            context.job_queue.run_once(ruby_simple_turn_timeout,ruby_turn_remaining(state),data={'tid':tid,'token':state.get('turn_token')}); return
        ids=[int(x) for x in (t.players or '').split(',') if x]; current=state.get('turn')
        if current not in ids: return
        winner=[x for x in ids if x!=current][0]
        t.status='finished'; pot=t.pot or 0
        if pot:
            u=session.get(User,winner)
            if u: u.fox_points=(u.fox_points or 0)+pot
        state['turn_token']=None; t.state=json.dumps(state); session.commit()
        players=[session.get(User,i) for i in ids]; names={u.telegram_id:user_mention(u) for u in players if u}
        chat_id=t.chat_id; message_id=t.message_id; name=RUBY_GAME_CONFIG[t.game_type][0]
    finally: session.close()
    text=f"🕹 {name}\n\n⏰ نوبت {names.get(current,str(current))} تمام شد و در ۶۰ ثانیه حرکت نکرد.\n🏆 {names.get(winner,str(winner))} برنده شد!"+(f"\n💰 جایزه: {pot:,} روب‌پوینت" if pot else '')
    try: await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=None)
    except Exception: pass

def xo_winner_symbol(board):
    for a,b,c in XO_LINES:
        if board[a] and board[a]==board[b]==board[c]:
            return board[a]
    return None

RABBIT_CELLS = 20  # تعداد خونه‌های بازی خرگوش خور

def rabbit_keyboard(tid, state):
    revealed = set(state.get('revealed') or [])
    rows=[]
    for r in range(4):
        row=[]
        for c in range(5):
            i = r*5+c
            label = "🐇" if i in revealed else str(i+1)
            row.append(InlineKeyboardButton(label, callback_data=f"rrabbit:{tid}:{i}"))
        rows.append(row)
    return InlineKeyboardMarkup(rows)

def render_rabbit_panel(tid,name,pot_line,ids,names_by_id,state):
    phase = state.get('phase','plant')
    if phase=='plant':
        planted = list(state.get('paws',{}).keys())
        waiting = [names_by_id.get(uid,str(uid)) for uid in ids if str(uid) not in planted]
        text = (
            f"🕹 {name}\n\n🐾 هر بازیکن باید مخفیانه یکی از خونه‌ها رو به‌عنوان پنجه‌ش انتخاب کنه.{pot_line}\n\n"
            "روی یکی از خونه‌ها بزن؛ فقط خودت می‌فهمی کجا گذاشتی 🤫\n\n"
            f"⏳ در انتظار: {'، '.join(waiting) if waiting else '...'}"
        )
    else:
        turn_id = state.get('turn')
        text = (
            f"🕹 {name}\n\n🎮 مرحله‌ی شکار شروع شد!{pot_line}\n\n"
            "روی خونه‌ها بزن تا خرگوش پیدا کنی؛ هرکی پنجه🐾 رو پیدا کنه می‌بازه!\n\n"
            f"▶️ نوبت: {names_by_id.get(turn_id,str(turn_id))}\n⏱ زمان باقی‌مانده نوبت: {ruby_turn_remaining(state)} ثانیه"
        )
    return text,rabbit_keyboard(tid,state)


# ---------- بازی دوتایی‌ها 🃏 ----------
PAIRS_TOTAL_CELLS = 16   # ۴×۴
PAIRS_TOTAL_PAIRS = 8
PAIRS_TURN_SECONDS = 60
PAIRS_MISMATCH_REVEAL_SECONDS = 1.3
PAIRS_SYMBOLS = ["🍒","🍋","🍇","🍉","🍊","🥝","🍎","🍓","🍌","🥥","🍍","🥕","🌟","💎","🦊"]

def pairs_keyboard(tid, state):
    deck = state.get("deck", [])
    matched = set(state.get("matched", []))
    opened = set(state.get("open", []))
    rows=[]
    n=len(deck) or PAIRS_TOTAL_CELLS
    cols=4 if n<=16 else 6      # بازی‌های قدیمیِ ۳۰ خانه‌ای که وسطشان دیپلوی شد هم درست نمایش داده شوند
    for r in range((n+cols-1)//cols):
        row=[]
        for c in range(cols):
            i=r*cols+c
            if i>=n: break
            label=deck[i] if i in matched or i in opened else "❔"
            row.append(InlineKeyboardButton(label, callback_data=f"rpairs:{tid}:{i}"))
        rows.append(row)
    return InlineKeyboardMarkup(rows)

def pairs_remaining_seconds(state):
    raw=state.get("turn_started_at")
    if not raw:
        return PAIRS_TURN_SECONDS
    try:
        started=datetime.fromisoformat(raw)
        if started.tzinfo is None:
            started=started.replace(tzinfo=timezone.utc)
        elapsed=(now_utc()-started).total_seconds()
        return max(0, int(PAIRS_TURN_SECONDS-elapsed))
    except Exception:
        return PAIRS_TURN_SECONDS

def render_pairs_panel(tid, name, pot_line, ids, names_by_id, state, extra=""):
    turn=state.get("turn")
    scores=state.get("scores",{})
    remaining=pairs_remaining_seconds(state)
    matched=len(state.get("matched",[]))
    score_lines="\n".join(
        f"{i+1}️⃣ {names_by_id.get(uid,str(uid))} — {scores.get(str(uid),0)} جفت"
        for i,uid in enumerate(ids)
    )
    text=(
        f"🃏 {name}\n\n🎮 بازی دوتایی‌ها در جریانه!{pot_line}\n"
        f"🧩 خانه‌ها: {matched}/{len(state.get('deck') or []) or PAIRS_TOTAL_CELLS} باز شده\n\n"
        f"{score_lines}\n\n▶️ نوبت: {names_by_id.get(turn,str(turn))}\n"
        f"⏱ زمان باقی‌مانده نوبت: {remaining} ثانیه"
        + (f"\n\n{extra}" if extra else "")
    )
    return text,pairs_keyboard(tid,state)

async def _pairs_refresh(context, tid, token):
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='cz_pairs':
            return
        state=json.loads(t.state or '{}')
        if state.get("turn_token")!=token:
            return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        players=[session.get(User,i) for i in ids]
        names={u.telegram_id:user_mention(u) for u in players if u}
        text,kb=render_pairs_panel(t.id,RUBY_GAME_CONFIG['cz_pairs'][0],
            f"\n🏆 جایزه میز: {t.pot:,} روب‌پوینت" if t.entry_amount>0 else "",
            ids,names,state)
        chat_id=t.chat_id; message_id=t.message_id
    finally:
        session.close()
    try:
        await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
    except Exception:
        pass
    if context.job_queue:
        left=pairs_remaining_seconds(state)
        if left>0:
            context.job_queue.run_once(_pairs_refresh,min(5,left),data={"tid":tid,"token":token})

async def pairs_turn_timeout(context):
    data=context.job.data
    tid=int(data["tid"]); token=data["token"]
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='cz_pairs':
            return
        state=json.loads(t.state or '{}')
        if state.get("turn_token")!=token:
            return
        if state.get("lock"):
            # این نوبت درست همین حین نمایش دو کارت نامنقی تموم شده؛ کمی بعد دوباره چک کن
            # (خودِ pairs_mismatch_next_turn به‌زودی توکن رو عوض می‌کنه یا نوبت واقعاً تمومه)
            if context.job_queue:
                context.job_queue.run_once(pairs_turn_timeout,PAIRS_MISMATCH_REVEAL_SECONDS+0.5,data=data)
            return
        left=pairs_remaining_seconds(state)
        if left>0:
            if context.job_queue:
                context.job_queue.run_once(pairs_turn_timeout,left,data=data)
            return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        current=state.get("turn")
        if current not in ids or len(ids)<2:
            return
        winner=[uid for uid in ids if uid!=current][0]
        t.status='finished'
        state["turn_token"]=None
        pot=t.pot or 0
        if pot:
            u=session.get(User,winner)
            if u: u.fox_points=(u.fox_points or 0)+pot
        t.state=json.dumps(state)
        players=[session.get(User,i) for i in ids]
        names={u.telegram_id:user_mention(u) for u in players if u}
        chat_id=t.chat_id; message_id=t.message_id
        scores=state.get("scores",{})
        session.commit()
    finally:
        session.close()
    score_lines="\n".join(f"👤 {names.get(uid,str(uid))} — {scores.get(str(uid),0)} جفت" for uid in ids)
    text=(f"🃏 {RUBY_GAME_CONFIG['cz_pairs'][0]}\n\n⏰ نوبت {names.get(current,str(current))} تمام شد و در {PAIRS_TURN_SECONDS} ثانیه حرکت نکرد.\n"
          f"🏁 بازی تمام شد!\n\n{score_lines}\n\n🏆 {names.get(winner,str(winner))} برنده شد!"
          + (f"\n💰 جایزه: {pot:,} روب‌پوینت" if pot else ""))
    try:
        await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=None)
    except Exception:
        pass

async def pairs_mismatch_next_turn(context):
    data=context.job.data
    tid=int(data["tid"]); token=data["token"]
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='cz_pairs':
            return
        state=json.loads(t.state or '{}')
        if state.get("turn_token")!=token or not state.get("lock"):
            return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        current=state.get("turn")
        other=[uid for uid in ids if uid!=current][0]
        state["open"]=[]
        state["lock"]=False
        state["turn"]=other
        state["turn_started_at"]=now_utc().isoformat()
        state["turn_token"]=f"{tid}-{other}-{int(now_utc().timestamp()*1000)}"
        t.state=json.dumps(state)
        players=[session.get(User,i) for i in ids]
        names={u.telegram_id:user_mention(u) for u in players if u}
        chat_id=t.chat_id; message_id=t.message_id; newtoken=state["turn_token"]
        pot=t.pot; entry=t.entry_amount
        session.commit()
    finally:
        session.close()
    text,kb=render_pairs_panel(tid,RUBY_GAME_CONFIG['cz_pairs'][0],
        f"\n🏆 جایزه میز: {pot:,} روب‌پوینت" if entry>0 else "",ids,names,state,
        extra=f"❌ جفت نشد؛ نوبت {names.get(other,str(other))} است.")
    try:
        await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
    except Exception:
        pass
    if context.job_queue:
        context.job_queue.run_once(pairs_turn_timeout,PAIRS_TURN_SECONDS,data={"tid":tid,"token":newtoken})
        context.job_queue.run_once(_pairs_refresh,1,data={"tid":tid,"token":newtoken})

async def ruby_pairs_move(update,context):
    q=update.callback_query
    try:
        _,tid_s,cell_s=q.data.split(":"); tid=int(tid_s); cell=int(cell_s)
    except Exception:
        return
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='cz_pairs':
            await q.answer("بازی فعال نیست.",show_alert=True); return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        uid=q.from_user.id
        if uid not in ids:
            await q.answer("تو بازیکن این میز نیستی.",show_alert=True); return
        state=json.loads(t.state or '{}')
        if state.get("turn")!=uid:
            await q.answer("⏳ نوبت تو نیست.",show_alert=True); return
        if state.get("lock"):
            await q.answer("⏳ نتیجه این دو کارت در حال نمایش است.",show_alert=True); return
        if pairs_remaining_seconds(state)<=0:
            await q.answer("⏰ زمان این نوبت تمام شده؛ صبر کن تا نوبت بعدی شروع شود.",show_alert=True); return
        original_token=state.get("turn_token")
        deck=state.get("deck",[])
        matched=set(state.get("matched",[]))
        opened=list(state.get("open",[]))
        if cell in matched or cell in opened:
            await q.answer("این خانه قابل انتخاب نیست.",show_alert=True); return
        opened.append(cell)
        state["open"]=opened
        extra=""
        finished=False
        winner_ids=[]
        if len(opened)==2:
            a,b=opened
            if deck[a]==deck[b]:
                matched.update(opened)
                state["matched"]=list(sorted(matched))
                state["open"]=[]
                state.setdefault("scores",{})
                state["scores"][str(uid)]=state["scores"].get(str(uid),0)+1
                extra=f"🎯 {deck[a]} جفت شد! +1 جفت برای {user_mention(session.get(User,uid))}"
                if len(matched)>=len(deck):
                    finished=True
                    t.status='finished'
                    best=max(state["scores"].values())
                    winner_ids=[int(k) for k,v in state["scores"].items() if v==best]
                    if t.pot>0 and winner_ids:
                        share=t.pot//len(winner_ids)
                        for wid in winner_ids:
                            u=session.get(User,wid)
                            if u: u.fox_points=(u.fox_points or 0)+share
                    state["turn_token"]=None
                else:
                    # پیدا کردن جفت، نوبت همان بازیکن باقی می‌ماند
                    state["turn"]=uid
                    state["turn_started_at"]=now_utc().isoformat()
                    state["turn_token"]=f"{tid}-{uid}-{int(now_utc().timestamp()*1000)}"
            else:
                state["lock"]=True
                extra=f"❌ {deck[a]} و {deck[b]} جفت نبودند."
        t.state=json.dumps(state)
        players=[session.get(User,i) for i in ids]
        names={u.telegram_id:user_mention(u) for u in players if u}
        chat_id=t.chat_id; message_id=t.message_id
        state_snapshot=state.copy()
        pot=t.pot or 0; entry=t.entry_amount
        newtoken=state.get("turn_token")
        session.commit()
    finally:
        session.close()

    await q.answer()
    pot_line=f"\n🏆 جایزه میز: {pot:,} روب‌پوینت" if entry>0 else ""
    if finished:
        score_lines="\n".join(f"👤 {names.get(uid,str(uid))} — {state_snapshot['scores'].get(str(uid),0)} جفت" for uid in ids)
        if len(winner_ids)==1:
            result=(f"🏆 {names.get(winner_ids[0],str(winner_ids[0]))} برنده شد و {pot:,} روب‌پوینت گرفت! 🎉"
                    if pot>0 else f"🏆 {names.get(winner_ids[0],str(winner_ids[0]))} برنده شد! 🎉")
        else:
            share=pot//len(winner_ids) if winner_ids else 0
            result=f"🤝 مساوی شد؛ {', '.join(names.get(x,str(x)) for x in winner_ids)} برنده شدند."
            if pot>0: result+=f" هر نفر {share:,} روب‌پوینت گرفت."
        text=f"🃏 {RUBY_GAME_CONFIG['cz_pairs'][0]}\n\n🏁 بازی تمام شد!\n\n{score_lines}\n\n{result}"
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=None)
        except Exception:
            pass
        return

    text,kb=render_pairs_panel(tid,RUBY_GAME_CONFIG['cz_pairs'][0],pot_line,ids,names,state_snapshot,extra=extra)
    try:
        await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
    except Exception:
        pass
    if state_snapshot.get("lock"):
        if context.job_queue:
            context.job_queue.run_once(pairs_mismatch_next_turn,PAIRS_MISMATCH_REVEAL_SECONDS,
                                       data={"tid":tid,"token":state_snapshot["turn_token"]})
    elif newtoken and newtoken!=original_token and context.job_queue:
        # فقط وقتی نوبت واقعاً عوض شده (جفت پیدا شد) تایمر و رفرش جدید بساز؛
        # برای «باز کردن کارت اول» توکن عوض نمی‌شه و تایمرِ همون نوبت که از قبل زمان‌بندی شده کافیه
        # (ساختن تایمر تکراری با توکن قدیمی همون چیزیه که باعث گیر کردن گاه‌به‌گاه میز می‌شد)
        context.job_queue.run_once(pairs_turn_timeout,PAIRS_TURN_SECONDS,data={"tid":tid,"token":newtoken})
        context.job_queue.run_once(_pairs_refresh,1,data={"tid":tid,"token":newtoken})

def create_pairs_state(ids):
    deck=[]
    for symbol in random.sample(PAIRS_SYMBOLS,PAIRS_TOTAL_PAIRS):
        deck.extend([symbol,symbol])
    random.shuffle(deck)
    starter=ids[0]
    token=f"starter-{starter}-{int(now_utc().timestamp()*1000)}"
    return {"deck":deck,"matched":[],"open":[],"scores":{str(uid):0 for uid in ids},
            "turn":starter,"turn_started_at":now_utc().isoformat(),"turn_token":token,"lock":False}

async def ruby_game_select(update,context):
    q=update.callback_query
    parts=q.data.split(":")
    if len(parts)!=3: return
    _,key,owner_s=parts; owner_id=int(owner_s)
    if q.from_user.id!=owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.",show_alert=True); return
    if not await require_membership(update,context): return
    await casino_game_select(q,context,key,owner_id)

# ── پنل جدید ساخت میز کازینو: چک‌لیستی با ✅/❌ به‌جای ویزارد خطی ──
CASINO_MIN_ENTRY = 500

def casino_setup_panel(key, state):
    name,minp,maxp,allow_fee=RUBY_GAME_CONFIG[key]
    icon = '🃏' if key.startswith('cz_') else '🕹' 
    owner_id=state['owner_id']
    amount=state.get('amount')
    count=state.get('count')
    fixed_count = (minp==maxp)
    if fixed_count and count is None:
        count = minp
    rows=[]
    amt_label = f"✅ مبلغ ورودی: {amount:,} روب‌پوینت" if amount is not None else "💰 انتخاب مبلغ ورودی ❌"
    rows.append([InlineKeyboardButton(amt_label, callback_data=f"csetup:amount:{key}:{owner_id}")])
    if not fixed_count and amount is not None:
        cnt_label = f"✅ تعداد بازیکن: {count} نفر" if count is not None else "👥 تعیین تعداد بازیکن ❌"
        rows.append([InlineKeyboardButton(cnt_label, callback_data=f"csetup:count:{key}:{owner_id}")])
    ready = amount is not None and (fixed_count or count is not None)
    if ready:
        if key=='cz_dice':
            if count<=1:
                bet_keys=['odd','even']; labels=DICE_BET_LABELS
            else:
                bet_keys=['high','low']; labels=DICE_RULE_LABELS
            for b in bet_keys:
                rows.append([InlineKeyboardButton(labels[b], callback_data=f"rdicebet:{count}:{amount}:{owner_id}:{b}")])
        else:
            rows.append([InlineKeyboardButton("🛠 ساخت میز بازی ✅", callback_data=f"rcreate:{key}:{count}:{amount}:{owner_id}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"csetup:back:{key}:{owner_id}")])
    text=f"{icon} {name}\n\n👇 مراحل ساخت میز رو کامل کن:"
    if fixed_count:
        text += f"\n👥 تعداد بازیکن: {count} نفر (ثابت)"
    elif count is not None:
        text += f"\n👥 تعداد بازیکن: {count} نفر"
    if amount is not None:
        text += f"\n💰 مبلغ ورودی: {amount:,} روب‌پوینت"
    return text, InlineKeyboardMarkup(rows)

async def casino_game_select(q, context, key, owner_id):
    name,minp,maxp,allow_fee=RUBY_GAME_CONFIG[key]
    session=get_session()
    try:
        user=get_or_create_user(session,q.from_user)
        remaining=ruby_cooldown_remaining(user, key)
    finally: session.close()
    if remaining>0:
        cd_secs = CASINO_COOLDOWN_SECONDS if key.startswith('cz_') else RUBY_COOLDOWN_SECONDS
        await q.answer(f"🥶 دستات یخ زده! هر {cd_secs} ثانیه فقط یک‌بار می‌تونی بازی بسازی/وارد بشی. {remaining} ثانیه دیگه صبر کن.",show_alert=True); return
    await q.answer()
    chat_id=q.message.chat_id; message_id=q.message.message_id
    state={'key':key,'owner_id':owner_id,'chat_id':chat_id,'message_id':message_id,'amount':None,'count':None,'awaiting':None}
    context.user_data['casino_setup']=state
    text,kb=casino_setup_panel(key,state)
    try: await q.message.edit_text(text,reply_markup=kb)
    except Exception: pass

def _casino_menu_kb(owner_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎰 اسلات",callback_data=f"rg:cz_wheel:{owner_id}")],
        [InlineKeyboardButton("🎲 تاس",callback_data=f"rg:cz_dice:{owner_id}")],
        [InlineKeyboardButton("🐇 خرگوش خور",callback_data=f"rg:cz_rabbit:{owner_id}")],
        [InlineKeyboardButton("🃏 بازی دوتایی‌ها",callback_data=f"rg:cz_pairs:{owner_id}")],
        [InlineKeyboardButton("💥 بمب",callback_data=f"rg:cz_bomb:{owner_id}")],
        [InlineKeyboardButton("🔴 پلینکو",callback_data=f"plk:open:{owner_id}")],
    ] + ([[InlineKeyboardButton("🚀 موشک",callback_data=f"rkt:open:{owner_id}")]] if _rkt_allowed(owner_id) else []))


# ── 🔴 پلینکو (کازینو) ──
# گفتن «کازینو» → دکمه‌ی «🔴 پلینکو» → انتخاب حالت (آرام/وحشی) و مبلغ → پرتاب → نتیجه به‌صورت گیف.
import plinko_core
import plinko_gif

from database import engine as _plk_engine
plinko_core.ensure_table(_plk_engine)
PLK_AMOUNTS = [1000, 5000, 25000, 100000, 500000]
_PLK_BUSY = set()
_PLK_LAST = {}


def _plk_state(context, owner_id):
    st = context.user_data.get('plinko')
    if not st or st.get('owner_id') != owner_id:
        st = {'owner_id': owner_id, 'mode': plinko_core.DEFAULT_MODE, 'amount': None, 'awaiting': None}
        context.user_data['plinko'] = st
    return st


def _plk_reply_kw(q):
    """همه‌ی پیام‌های پلینکو روی پیام کاربر ریپلای می‌شن (اگه اون پیام نبود، روی پنل)."""
    m = q.message
    rt = getattr(m, 'reply_to_message', None)
    return {'reply_to_message_id': (rt.message_id if rt else m.message_id), 'allow_sending_without_reply': True}


def plinko_guard(session, user):
    """شرط‌های کازینو (همون بمب): بن، زندان، لول، مریضی. متن خطا یا None."""
    if int(getattr(user, 'is_banned', 0) or 0):
        return "⛔ دسترسی‌ات به ربات بسته شده."
    ju = getattr(user, 'jail_until', None)
    if ju and now_utc() < aware(ju):
        return "⛓️ زندانی هستی! تا پایان حبس از کازینو محرومی."
    if int(user.level or 1) < CASINO_UNLOCK_LEVEL:
        return f"🔒 کازینو روبی از سطح {CASINO_UNLOCK_LEVEL} باز می‌شود. (سطح تو: {int(user.level or 1)})"
    try:
        sync_fox_sickness(user)
    except Exception:
        pass
    if user.fox_sick_since:
        session.commit()
        return "🤒 روباهت مریضه؛ اول درمانش کن."
    return None


def plinko_panel(owner_id, st, points, used):
    mode = plinko_core.MODES[st['mode']]
    amount = st.get('amount')
    lim = '∞' if admin_only(owner_id) else mode['daily_limit']
    txt = ("🔴 پلینکو 🦊\n\n"
           f"🎛 حالت: {mode['title']} ({mode['sub']})\n"
           f"🎯 امروز: {used}/{lim} بار\n"
           f"💰 موجودی کیف پول: {points:,} روب‌پوینت\n"
           f"💵 مبلغ شرط: {(f'{amount:,} روب‌پوینت') if amount else 'انتخاب نشده ❌'}\n\n"
           "ضریب خانه‌ها (از چپ به راست):\n" + " | ".join(f"{m:g}×" for m in mode['mult']) +
           f"\n\nحداقل شرط {plinko_core.MIN_ENTRY:,} و سقف {mode['max_entry']:,} روب‌پوینت.\n"
           "⛔️ فقط خودت می‌تونی روی این پنل بزنی.")
    rows = []
    rows.append([InlineKeyboardButton(("✅ " if k == st['mode'] else "") + v['title'], callback_data=f"plk:mode:{k}:{owner_id}")
                 for k, v in plinko_core.MODES.items()])
    row = []
    for a in PLK_AMOUNTS:
        row.append(InlineKeyboardButton(("✅ " if amount == a else "") + f"{a:,}", callback_data=f"plk:amt:{a}:{owner_id}"))
        if len(row) == 3:
            rows.append(row); row = []
    if row: rows.append(row)
    rows.append([InlineKeyboardButton("✏️ مبلغ دلخواه", callback_data=f"plk:custom:{owner_id}")])
    if amount:
        rows.append([InlineKeyboardButton("🎯 پرتاب توپ", callback_data=f"plk:drop:{owner_id}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"plk:back:{owner_id}")])
    return txt, InlineKeyboardMarkup(rows)


def _plk_panel_data(user_id, st):
    session = get_session()
    try:
        u = session.get(User, user_id)
        pts = int(u.fox_points or 0) if u else 0
        used = plinko_core.daily_used(session, user_id, st['mode'])
    finally:
        session.close()
    return plinko_panel(user_id, st, pts, used)


async def plinko_callback(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if len(parts) < 3:
        return
    try:
        owner_id = int(parts[-1])
    except ValueError:
        return
    action = parts[1]
    arg = parts[2] if len(parts) == 4 else None
    if q.from_user.id != owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.", show_alert=True); return
    if not await require_membership(update, context): return
    if CASINO_DISABLED:
        await q.answer("🃏 کازینو روبی فعلاً غیرفعال است و در حال تعمیر می‌باشد 🛠", show_alert=True); return
    st = _plk_state(context, owner_id)

    async def show_panel(edit=True, msg=None):
        txt, kb = _plk_panel_data(owner_id, st)
        if edit:
            try: await (msg or q.message).edit_text(txt, reply_markup=kb)
            except Exception: pass
        else:
            await context.bot.send_message(q.message.chat_id, txt, reply_markup=kb, **_plk_reply_kw(q))

    if action == 'back':
        context.user_data.pop('plinko', None)
        await q.answer()
        try: await q.message.edit_text('🃏 کازینو روبی🦊\n\n❗️ قمار مورد نظر را انتخاب کن:', reply_markup=_casino_menu_kb(owner_id))
        except Exception: pass
        return
    if action == 'open':
        session = get_session()
        try:
            user = get_or_create_user(session, q.from_user)
            err = plinko_guard(session, user)
        finally: session.close()
        if err:
            await q.answer(err, show_alert=True); return
        await q.answer()
        st['awaiting'] = None
        await show_panel(); return
    if action == 'mode':
        if arg in plinko_core.MODES:
            st['mode'] = arg
            cap = plinko_core.MODES[arg]['max_entry']
            if st.get('amount') and int(st['amount']) > cap:
                st['amount'] = cap      # مبلغ از سقف حالت جدید بیشتر بود → روی سقف همون حالت می‌ذاریم
        await q.answer(); await show_panel(); return
    if action == 'amt':
        try: a = int(arg)
        except Exception: await q.answer(); return
        st['amount'] = a if plinko_core.MIN_ENTRY <= a <= plinko_core.MODES[st['mode']]['max_entry'] else st.get('amount')
        await q.answer(); await show_panel(); return
    if action == 'custom':
        st['awaiting'] = 'amount'
        st['chat_id'] = q.message.chat_id; st['message_id'] = q.message.message_id
        await q.answer()
        try:
            await q.message.edit_text(
                "🔴 پلینکو 🦊\n\n💰 مبلغ شرط رو بفرست (روب‌پوینت).\n"
                f"حداقل: {plinko_core.MIN_ENTRY:,} · سقف حالت {plinko_core.MODES[st['mode']]['title']}: {plinko_core.MODES[st['mode']]['max_entry']:,}\n"
                "مثال: 50k / 50کا / 2م / 200000\n\n👇 همین‌جا فقط عدد رو بفرست.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"plk:cancel:{owner_id}")]]))
        except Exception: pass
        return
    if action == 'cancel':
        st['awaiting'] = None
        await q.answer(); await show_panel(); return
    if action == 'panel':        # از زیر گیف نتیجه: تنظیمات
        await q.answer()
        try: await q.message.edit_reply_markup(reply_markup=None)
        except Exception: pass
        await show_panel(edit=False); return
    if action in ('drop', 'again'):
        if action == 'again' and arg and '-' in arg:
            m_, a_ = arg.split('-', 1)
            if m_ in plinko_core.MODES:
                st['mode'] = m_
            try: st['amount'] = int(a_)
            except Exception: pass
        if not st.get('amount'):
            await q.answer("اول مبلغ شرط رو انتخاب کن.", show_alert=True); return
        await plinko_play(q, context, owner_id, st, from_result=(action == 'again'))
        return


async def handle_plinko_entry_text(update, context):
    st = context.user_data.get('plinko')
    if not st or st.get('awaiting') != 'amount' or update.effective_user.id != st.get('owner_id'):
        return False
    if not await require_membership(update, context): return True
    try:
        amount = parse_amount(update.message.text)
        if amount <= 0: raise ValueError
    except Exception:
        await update.message.reply_text("❌ مبلغ نامعتبره؛ یک عدد بفرست (مثلاً 5000 یا 50k).", **reply_kwargs(update.message)); return True
    _cap = plinko_core.MODES[st['mode']]['max_entry']
    if amount < plinko_core.MIN_ENTRY or amount > _cap:
        await update.message.reply_text(f"❌ مبلغ باید بین {plinko_core.MIN_ENTRY:,} و {_cap:,} روب‌پوینت باشه (سقف حالت {plinko_core.MODES[st['mode']]['title']}).", **reply_kwargs(update.message)); return True
    st['amount'] = amount; st['awaiting'] = None
    txt, kb = _plk_panel_data(st['owner_id'], st)
    try:
        await context.bot.edit_message_text(chat_id=st['chat_id'], message_id=st['message_id'], text=txt, reply_markup=kb)
    except Exception:
        await update.message.reply_text(txt, reply_markup=kb)
    return True


async def plinko_play(q, context, owner_id, st, from_result=False):
    uid = owner_id
    if uid in _PLK_BUSY:
        await q.answer("⏳ توپ قبلی هنوز در حال سقوطه.", show_alert=True); return
    _PLK_BUSY.add(uid)
    try:
        mode_key, amount = st['mode'], int(st['amount'])
        mode = plinko_core.MODES[mode_key]
        session = get_session()
        try:
            user = session.query(User).filter(User.telegram_id == uid).with_for_update().first()
            if not user:
                await q.answer("اول ربات رو استارت کن.", show_alert=True); return
            err = plinko_guard(session, user)
            if err:
                await q.answer(err, show_alert=True); return
            if amount < plinko_core.MIN_ENTRY or amount > mode['max_entry']:
                await q.answer(f"مبلغ شرط معتبر نیست. سقف حالت {mode['title']}: {mode['max_entry']:,} روب‌پوینت.", show_alert=True); return
            used = plinko_core.daily_used(session, uid, mode_key)
            unlimited = admin_only(uid)
            if not unlimited and used >= mode['daily_limit']:
                await q.answer(f"⏰ سهمیهٔ امروز حالت «{mode['title']}» تموم شده ({mode['daily_limit']} بار). فردا دوباره بیا.", show_alert=True); return
            wait_left = plinko_core.cooldown_left(session, uid)
            if wait_left > 0:
                await q.answer(f"🥶 توپ پلینکو یخ زده؛ {wait_left} ثانیه‌ی دیگه می‌تونی دوباره بازی کنی.", show_alert=True); return
            if int(user.fox_points or 0) < amount:
                await q.answer(f"❌ روب‌پوینت کافی نداری. موجودی: {int(user.fox_points or 0):,}", show_alert=True); return
            path, slot = plinko_core.roll()
            mult = float(mode['mult'][slot])
            pay = plinko_core.payout(amount, mult)
            user.fox_points = int(user.fox_points or 0) - amount + pay
            plinko_core.daily_inc(session, uid, mode_key)
            plinko_core.cooldown_start(session, uid)
            balance = int(user.fox_points or 0)
            session.commit()
        finally:
            session.close()
        await q.answer("🔴 توپ پرتاب شد!")
        # پنل/دکمه‌های قبلی بسته می‌شن تا دو بار کلیک نشه
        try:
            if from_result:
                await q.message.edit_reply_markup(reply_markup=None)
            else:
                await q.message.edit_text("🔴 پلینکو 🦊\n\n⚪ توپ در حال سقوطه…")
        except Exception:
            pass
        profit = pay - amount
        calc = (f"🧮 {amount:,} × {mult:g} = {pay:,} روب‌پوینت\n" +
                (f"📈 سود خالص: {profit:,}" if profit > 0 else (f"📉 زیان خالص: {abs(profit):,}" if profit < 0 else "➖ سود و زیان: صفر")))
        caption = (f"🔴 پلینکو · حالت {mode['title']}\n\n{plinko_core.result_text(amount, mult, pay)}\n\n{calc}\n"
                   f"💼 موجودی کیف پول: {balance:,} روب‌پوینت\n🎯 امروز: {used + 1}/{'∞' if unlimited else mode['daily_limit']}\n"
                   f"⏳ پلینکوی بعدی {int(plinko_core.COOLDOWN)} ثانیه‌ی دیگه")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"🔁 دوباره ({amount:,})", callback_data=f"plk:again:{mode_key}-{amount}:{owner_id}")],
            [InlineKeyboardButton("⚙️ تنظیمات", callback_data=f"plk:panel:{owner_id}"), InlineKeyboardButton("🔙 کازینو", callback_data=f"plk:back:{owner_id}")],
        ])
        chat_id = q.message.chat_id
        sent = None
        wait_caption = f"🔴 پلینکو · حالت {mode['title']}\n\n⚪ توپ در حال سقوطه…"
        try:
            gif = await asyncio.to_thread(plinko_gif.build_gif, path, mode['mult'], amount, pay)
            bio = io.BytesIO(gif); bio.name = "plinko.gif"
            # اول فقط گیف می‌آد (بدون نتیجه)؛ متن نتیجه و دکمه‌ها بعد از تموم شدن انیمیشن جایگزین کپشن می‌شن
            sent = await context.bot.send_animation(chat_id, animation=bio, caption=wait_caption, width=plinko_gif.OW, height=plinko_gif.OH, **_plk_reply_kw(q))
        except Exception as exc:
            logger.warning("plinko gif failed: %s", exc)
        if sent is None:
            await context.bot.send_message(chat_id, caption, reply_markup=kb, **_plk_reply_kw(q))
        else:
            async def _reveal(msg=sent):
                await asyncio.sleep(plinko_core.ANIM_SECONDS)
                try:
                    await context.bot.edit_message_caption(chat_id, msg.message_id, caption=caption, reply_markup=kb)
                except Exception as exc2:
                    logger.warning("plinko reveal edit failed: %s", exc2)
                    try: await context.bot.send_message(chat_id, caption, reply_markup=kb, reply_to_message_id=msg.message_id, allow_sending_without_reply=True)
                    except Exception: pass
            context.application.create_task(_reveal())
        if not from_result:
            try: await q.message.delete()
            except Exception: pass
    finally:
        _PLK_BUSY.discard(uid)


# ── 🚀 موشک (کازینو) ──
# گفتن «کازینو» → دکمه‌ی «🚀 موشک» → مبلغ شرط (روب‌پوینت) + ضریب هدف → پرتاب → نتیجه به‌صورت گیف.
# شمارنده از −۱٫۵ شروع می‌شه تا ×۱۰۰؛ اگه موشک قبل از سقوط به ضریب هدف (حداقل ×۱٫۲) برسه «ورودی × هدف» می‌گیری، وگرنه ورودی می‌سوزه.
# برای همه‌ی کاربرها بازه؛ ۳۰ ثانیه بعد از پایان هر گیف می‌شه دوباره پرتاب کرد.
import time as _rkt_time
import rocket_core
import rocket_gif

rocket_core.ensure_table(_plk_engine)
RKT_AMOUNTS = [100000, 500000, 1000000, 2000000, 5000000]
RKT_TARGETS = [1.2, 1.5, 2, 5, 10]
_RKT_BUSY = set()
_RKT_NEXT = {}   # uid -> زمانی که دوباره می‌تونه پرتاب کنه (۳۰ ثانیه بعد از پایان گیف)


ROCKET_ALLOWED_USER_ID = 7287316708
def _rkt_allowed(uid):
    try:
        return int(uid) == ROCKET_ALLOWED_USER_ID
    except (TypeError, ValueError):
        return False


def _rkt_state(context, owner_id):
    st = context.user_data.get('rocket')
    if not st or st.get('owner_id') != owner_id:
        st = {'owner_id': owner_id, 'amount': 1000000, 'target': 2.0, 'awaiting': None}
        context.user_data['rocket'] = st
    return st


def _rkt_fmt_t(t):
    return f"{float(t):g}"


def _rkt_parse_target(raw):
    s = str(raw or '').strip().lower()
    s = s.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫،,', '01234567890123456789...'))
    s = s.replace('×', '').replace('x', '').replace('ایکس', '').strip()
    t = round(float(s), 2)
    return t


def _rkt_panel(owner_id, st, points):
    amount, target = st.get('amount'), st.get('target')
    chance = ''
    if amount and target:
        pay = rocket_core.payout(int(amount), float(target))
        win_p = min(99.0, (1.0 - rocket_core.EDGE) / float(target) * 100.0)
        chance = (f"\n🏆 اگه موشک به ×{_rkt_fmt_t(target)} برسه: {pay:,} روب‌پوینت (سود {pay - int(amount):,})"
                  f"\n🎲 شانس رسیدن ≈ {win_p:.0f}٪")
    txt = ("🚀 موشک 🦊\n\n"
           f"💰 موجودی کیف پول: {points:,} روب‌پوینت\n"
           f"💵 مبلغ شرط: {(f'{int(amount):,} روب‌پوینت') if amount else 'انتخاب نشده ❌'}\n"
           f"🎯 ضریب هدف: {('×' + _rkt_fmt_t(target)) if target else 'انتخاب نشده ❌'}"
           f"{chance}\n\n"
           f"موشک از ×۱٫۰۰ شروع می‌شه و تا ×{rocket_core.MAX_MULT:g} بالا می‌ره. اگه قبل از سقوط به ضریب هدفت برسه، «شرط × ضریب هدف» رو می‌گیری؛ وگرنه شرطت می‌سوزه.\n"
           f"حداقل شرط {rocket_core.MIN_ENTRY:,} و سقف {rocket_core.MAX_ENTRY:,} روب‌پوینت · ضریب هدف از ×{rocket_core.MIN_TARGET:g} (کمتر از این مجاز نیست) تا ×{rocket_core.MAX_MULT:g}.\n"
           f"⏱ هر {rocket_core.COOLDOWN:g} ثانیه بعد از پایان پرواز می‌تونی دوباره پرتاب کنی.\n"
           "⛔️ فقط خودت می‌تونی روی این پنل بزنی.")
    rows = []
    row = []
    for a in RKT_AMOUNTS:
        row.append(InlineKeyboardButton(("✅ " if amount == a else "") + f"{a:,}", callback_data=f"rkt:amt:{a}:{owner_id}"))
        if len(row) == 3:
            rows.append(row); row = []
    if row: rows.append(row)
    rows.append([InlineKeyboardButton("✏️ مبلغ دلخواه", callback_data=f"rkt:custom:{owner_id}")])
    rows.append([InlineKeyboardButton(("✅ " if target is not None and abs(float(target) - t) < 1e-9 else "") + f"×{_rkt_fmt_t(t)}",
                                      callback_data=f"rkt:tgt:{_rkt_fmt_t(t)}:{owner_id}") for t in RKT_TARGETS])
    rows.append([InlineKeyboardButton("✏️ ضریب دلخواه", callback_data=f"rkt:tcustom:{owner_id}")])
    if amount and target:
        rows.append([InlineKeyboardButton("🚀 پرتاب موشک", callback_data=f"rkt:go:{owner_id}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"rkt:back:{owner_id}")])
    return txt, InlineKeyboardMarkup(rows)


def _rkt_panel_data(user_id, st):
    session = get_session()
    try:
        u = session.get(User, user_id)
        pts = int(u.fox_points or 0) if u else 0
    finally:
        session.close()
    return _rkt_panel(user_id, st, pts)


async def rocket_callback(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if len(parts) < 3:
        return
    try:
        owner_id = int(parts[-1])
    except ValueError:
        return
    action = parts[1]
    arg = parts[2] if len(parts) == 4 else None
    if q.from_user.id != owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.", show_alert=True); return
    if not _rkt_allowed(owner_id):
        await q.answer("🚧 بازی موشک فعلاً فقط برای یک حساب فعاله.", show_alert=True); return
    if not await require_membership(update, context): return
    if CASINO_DISABLED:
        await q.answer("🃏 کازینو روبی فعلاً غیرفعال است و در حال تعمیر می‌باشد 🛠", show_alert=True); return
    st = _rkt_state(context, owner_id)

    async def show_panel(edit=True):
        txt, kb = _rkt_panel_data(owner_id, st)
        if edit:
            try: await q.message.edit_text(txt, reply_markup=kb)
            except Exception: pass
        else:
            await context.bot.send_message(q.message.chat_id, txt, reply_markup=kb, **_plk_reply_kw(q))

    if action == 'back':
        context.user_data.pop('rocket', None)
        await q.answer()
        try: await q.message.edit_text('🃏 کازینو روبی🦊\n\n❗️ قمار مورد نظر را انتخاب کن:', reply_markup=_casino_menu_kb(owner_id))
        except Exception: pass
        return
    if action == 'open':
        session = get_session()
        try:
            user = get_or_create_user(session, q.from_user)
            err = plinko_guard(session, user)
        finally: session.close()
        if err:
            await q.answer(err, show_alert=True); return
        await q.answer()
        st['awaiting'] = None
        await show_panel(); return
    if action == 'amt':
        try: a = int(arg)
        except Exception: await q.answer(); return
        if rocket_core.MIN_ENTRY <= a <= rocket_core.MAX_ENTRY: st['amount'] = a
        await q.answer(); await show_panel(); return
    if action == 'tgt':
        try: t = round(float(arg), 2)
        except Exception: await q.answer(); return
        if rocket_core.valid_target(t): st['target'] = t
        await q.answer(); await show_panel(); return
    if action in ('custom', 'tcustom'):
        st['awaiting'] = 'amount' if action == 'custom' else 'target'
        st['chat_id'] = q.message.chat_id; st['message_id'] = q.message.message_id
        await q.answer()
        if action == 'custom':
            body = ("💰 مبلغ شرط رو بفرست (روب‌پوینت).\n"
                    f"حداقل: {rocket_core.MIN_ENTRY:,} · سقف: {rocket_core.MAX_ENTRY:,}\n"
                    "مثال: 1m / 1م / 750k / 2000000")
        else:
            body = ("🎯 ضریب هدف رو بفرست.\n"
                    f"از ×{rocket_core.MIN_TARGET:g} تا ×{rocket_core.MAX_MULT:g} (حداکثر دو رقم اعشار)\n"
                    "مثال: 2 / 2.5 / 3.75")
        try:
            await q.message.edit_text(f"🚀 موشک 🦊\n\n{body}\n\n👇 همین‌جا فقط عدد رو بفرست.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"rkt:cancel:{owner_id}")]]))
        except Exception: pass
        return
    if action == 'cancel':
        st['awaiting'] = None
        await q.answer(); await show_panel(); return
    if action == 'panel':        # از زیر گیف نتیجه: تنظیمات
        await q.answer()
        try: await q.message.edit_reply_markup(reply_markup=None)
        except Exception: pass
        await show_panel(edit=False); return
    if action in ('go', 'again'):
        if action == 'again' and arg and '-' in arg:
            a_, t_ = arg.split('-', 1)
            try: st['amount'] = int(a_); st['target'] = round(float(t_), 2)
            except Exception: pass
        if not st.get('amount') or not st.get('target'):
            await q.answer("اول مبلغ شرط و ضریب هدف رو انتخاب کن.", show_alert=True); return
        await rocket_play(q, context, owner_id, st, from_result=(action == 'again'))
        return


async def handle_rocket_entry_text(update, context):
    st = context.user_data.get('rocket')
    if not st or st.get('awaiting') not in ('amount', 'target') or update.effective_user.id != st.get('owner_id'):
        return False
    if not _rkt_allowed(update.effective_user.id): return False
    if not await require_membership(update, context): return True
    if st['awaiting'] == 'amount':
        try:
            amount = parse_amount(update.message.text)
            if amount <= 0: raise ValueError
        except Exception:
            await update.message.reply_text("❌ مبلغ نامعتبره؛ یک عدد بفرست (مثلاً 1m یا 500k).", **reply_kwargs(update.message)); return True
        if amount < rocket_core.MIN_ENTRY or amount > rocket_core.MAX_ENTRY:
            await update.message.reply_text(f"❌ مبلغ باید بین {rocket_core.MIN_ENTRY:,} و {rocket_core.MAX_ENTRY:,} روب‌پوینت باشه.", **reply_kwargs(update.message)); return True
        st['amount'] = amount
    else:
        try:
            t = _rkt_parse_target(update.message.text)
            if not rocket_core.valid_target(t): raise ValueError
        except Exception:
            await update.message.reply_text(f"❌ ضریب نامعتبره؛ عددی بین {rocket_core.MIN_TARGET:g} و {rocket_core.MAX_MULT:g} بفرست (مثلاً 2.5).", **reply_kwargs(update.message)); return True
        st['target'] = t
    st['awaiting'] = None
    txt, kb = _rkt_panel_data(st['owner_id'], st)
    try:
        await context.bot.edit_message_text(chat_id=st['chat_id'], message_id=st['message_id'], text=txt, reply_markup=kb)
    except Exception:
        await update.message.reply_text(txt, reply_markup=kb)
    return True


async def rocket_play(q, context, owner_id, st, from_result=False):
    uid = owner_id
    if uid in _RKT_BUSY:
        await q.answer("⏳ موشک قبلی هنوز در حال پروازه.", show_alert=True); return
    _wait_left = float(_RKT_NEXT.get(uid, 0)) - _rkt_time.time()
    if _wait_left > 0:
        await q.answer(f"🚀❄️ موتور موشک یخ زده! {int(_wait_left) + 1} ثانیه‌ی دیگه می‌تونی دوباره پرتاب کنی.", show_alert=True); return
    _RKT_BUSY.add(uid)
    try:
        amount, target = int(st['amount']), round(float(st['target']), 2)
        session = get_session()
        try:
            user = session.query(User).filter(User.telegram_id == uid).with_for_update().first()
            if not user:
                await q.answer("اول ربات رو استارت کن.", show_alert=True); return
            err = plinko_guard(session, user)
            if err:
                await q.answer(err, show_alert=True); return
            if amount < rocket_core.MIN_ENTRY or amount > rocket_core.MAX_ENTRY:
                await q.answer(f"مبلغ شرط باید بین {rocket_core.MIN_ENTRY:,} و {rocket_core.MAX_ENTRY:,} روب‌پوینت باشه.", show_alert=True); return
            if not rocket_core.valid_target(target):
                await q.answer(f"ضریب هدف باید بین ×{rocket_core.MIN_TARGET:g} و ×{rocket_core.MAX_MULT:g} باشه.", show_alert=True); return
            if int(user.fox_points or 0) < amount:
                await q.answer(f"❌ روب‌پوینت کافی نداری. موجودی: {int(user.fox_points or 0):,}", show_alert=True); return
            cp = rocket_core.roll_crash()
            win = rocket_core.is_win(cp, target)
            pay = rocket_core.payout(amount, target) if win else 0
            user.fox_points = int(user.fox_points or 0) - amount + pay
            rocket_core.record_solo(session, uid, amount, target, cp, 'cashed' if win else 'crashed', target if win else cp, pay)
            balance = int(user.fox_points or 0)
            session.commit()
        finally:
            session.close()
        _RKT_NEXT[uid] = _rkt_time.time() + 90      # موقت تا ساخت گیف؛ بعدش دقیق می‌شه (۳۰ ثانیه بعد از پایان گیف)
        await q.answer("🚀 موشک پرتاب شد!")
        try:
            if from_result:
                await q.message.edit_reply_markup(reply_markup=None)
            else:
                await q.message.edit_text("🚀 موشک 🦊\n\n🔥 موشک در حال پروازه…")
        except Exception:
            pass
        shown_cp = min(cp, rocket_core.MAX_MULT)
        profit = pay - amount
        if win:
            head = f"🎉 موشک به ×{_rkt_fmt_t(target)} رسید! {profit:,} روب‌پوینت سود کردی."
            fly = (f"🚀 موشک تا سقف ×{rocket_core.MAX_MULT:g} رفت." if cp >= rocket_core.MAX_MULT else f"🚀 موشک تا ×{shown_cp:g} پرواز کرد و بعدش سقوط کرد.")
        else:
            head = f"💥 موشک تو ×{shown_cp:g} سقوط کرد؛ به ×{_rkt_fmt_t(target)} نرسید و {amount:,} روب‌پوینت سوخت."
            fly = ""
        calc = (f"🧮 {amount:,} × {_rkt_fmt_t(target)} = {pay:,} روب‌پوینت\n📈 سود خالص: {profit:,}" if win else f"📉 زیان خالص: {amount:,} روب‌پوینت")
        caption = (f"🚀 موشک\n\n{head}\n{fly}\n\n{calc}\n💼 موجودی کیف پول: {balance:,} روب‌پوینت").replace("\n\n\n", "\n\n")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"🔁 دوباره ({amount:,} روی ×{_rkt_fmt_t(target)})", callback_data=f"rkt:again:{amount}-{_rkt_fmt_t(target)}:{owner_id}")],
            [InlineKeyboardButton("⚙️ تنظیمات", callback_data=f"rkt:panel:{owner_id}"), InlineKeyboardButton("🔙 کازینو", callback_data=f"rkt:back:{owner_id}")],
        ])
        chat_id = q.message.chat_id
        sent = None
        anim_secs = 4.0
        wait_caption = f"🚀 موشک\n\n🎯 هدف: ×{_rkt_fmt_t(target)} · شرط: {amount:,} روب‌پوینت\n🔥 موشک در حال پروازه…"
        try:
            gif, anim_secs = await asyncio.to_thread(rocket_gif.build_gif, cp, target, amount, pay, rocket_core.MAX_MULT)
            bio = io.BytesIO(gif); bio.name = "rocket.gif"
            sent = await context.bot.send_animation(chat_id, animation=bio, caption=wait_caption, width=rocket_gif.OW, height=rocket_gif.OH, **_plk_reply_kw(q))
        except Exception as exc:
            logger.warning("rocket gif failed: %s", exc)
        _RKT_NEXT[uid] = _rkt_time.time() + (anim_secs + 0.6 if sent is not None else 0.0) + rocket_core.COOLDOWN
        if sent is None:
            await context.bot.send_message(chat_id, caption, reply_markup=kb, **_plk_reply_kw(q))
        else:
            async def _reveal(msg=sent, wait_s=anim_secs):
                await asyncio.sleep(wait_s + 0.6)
                try:
                    await context.bot.edit_message_caption(chat_id, msg.message_id, caption=caption, reply_markup=kb)
                except Exception as exc2:
                    logger.warning("rocket reveal edit failed: %s", exc2)
                    try: await context.bot.send_message(chat_id, caption, reply_markup=kb, reply_to_message_id=msg.message_id, allow_sending_without_reply=True)
                    except Exception: pass
            context.application.create_task(_reveal())
        if not from_result:
            try: await q.message.delete()
            except Exception: pass
    finally:
        _RKT_BUSY.discard(uid)


def _ruby_games_menu_kb(owner_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🧩 بازی روبی دوز XO",callback_data=f"rg:xo:{owner_id}")],
        [InlineKeyboardButton("🔫 بازی روبی سنگ کاغذ قیچی",callback_data=f"rg:rps:{owner_id}")],
        [InlineKeyboardButton("🎯 بازی روبی دارت",callback_data=f"rg:darts:{owner_id}")],
        [InlineKeyboardButton("🏀 بازی روبی بسکتبال",callback_data=f"rg:basketball:{owner_id}")],
        [InlineKeyboardButton("🎳 بازی روبی بولینگ",callback_data=f"rg:bowling:{owner_id}")],
    ])

async def casino_setup_callback(update,context):
    q=update.callback_query
    parts=q.data.split(":")
    if len(parts)==5 and parts[1]=='setcount':
        _,_,key,n_s,owner_s=parts; action='setcount'; n=int(n_s); owner_id=int(owner_s)
    elif len(parts)==4:
        _,action,key,owner_s=parts; owner_id=int(owner_s); n=None
    else:
        return
    if key not in RUBY_GAME_CONFIG: return
    if q.from_user.id!=owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.",show_alert=True); return
    if not await require_membership(update,context): return
    name,minp,maxp,allow_fee=RUBY_GAME_CONFIG[key]
    icon = '🃏' if key.startswith('cz_') else '🕹'
    state=context.user_data.get('casino_setup')
    if not state or state.get('key')!=key or state.get('owner_id')!=owner_id:
        state={'key':key,'owner_id':owner_id,'chat_id':q.message.chat_id,'message_id':q.message.message_id,'amount':None,'count':None,'awaiting':None}
        context.user_data['casino_setup']=state
    await q.answer()
    if action=='back':
        context.user_data.pop('casino_setup',None)
        if key.startswith('cz_'):
            try: await q.message.edit_text('🃏 کازینو روبی🦊\n\n❗️ قمار مورد نظر را انتخاب کن:',reply_markup=_casino_menu_kb(owner_id))
            except Exception: pass
        else:
            try: await q.message.edit_text('🕹 بازی‌های روبی🦊\n\n❗️ بازی مورد نظر را انتخاب کن:',reply_markup=_ruby_games_menu_kb(owner_id))
            except Exception: pass
        return
    if action=='amount':
        state['awaiting']='amount'
        try:
            await q.message.edit_text(
                f"{icon} {name}\n\n💰 مبلغ ورودی هر نفر رو بفرست (روب‌پوینت).\n"
                f"حداقل: {min_entry_for_game(key):,} روب‌پوینت\nسقف مجاز: {max_entry_for_game(key):,} روب‌پوینت.\n"
                "مثال: 50k / 50کا / 50م / 200000\n\n"
                "👇 جواب این پیام رو (یا فقط عدد رو) در همین چت بفرست.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت",callback_data=f"csetup:cancelamount:{key}:{owner_id}")]])
            )
        except Exception: pass
        return
    if action=='cancelamount':
        state['awaiting']=None
        text,kb=casino_setup_panel(key,state)
        try: await q.message.edit_text(text,reply_markup=kb)
        except Exception: pass
        return
    if action=='count':
        if minp==maxp: return
        btn_row=[InlineKeyboardButton(f"{n2} نفر",callback_data=f"csetup:setcount:{key}:{n2}:{owner_id}") for n2 in range(minp,maxp+1)]
        kb=InlineKeyboardMarkup([btn_row,[InlineKeyboardButton("🔙 بازگشت",callback_data=f"csetup:cancelcount:{key}:{owner_id}")]])
        try: await q.message.edit_text(f"{icon} {name}\n\n👥 میز رو برای چند نفر بچینم؟",reply_markup=kb)
        except Exception: pass
        return
    if action=='cancelcount':
        text,kb=casino_setup_panel(key,state)
        try: await q.message.edit_text(text,reply_markup=kb)
        except Exception: pass
        return
    if action=='setcount':
        state['count']=n
        text,kb=casino_setup_panel(key,state)
        try: await q.message.edit_text(text,reply_markup=kb)
        except Exception: pass
        return

async def handle_casino_entry_text(update,context):
    state=context.user_data.get('casino_setup')
    if not state or state.get('awaiting')!='amount': return False
    if CASINO_DISABLED and str(state.get('key','')).startswith('cz_'):
        context.user_data.pop('casino_setup',None); return False
    if update.effective_user.id!=state.get('owner_id'):
        return False
    if not await require_membership(update,context): return True
    key=state['key']; chat_id=state['chat_id']; message_id=state['message_id']; owner_id=state['owner_id']
    try:
        amount=parse_amount(update.message.text)
        if amount<0: raise ValueError
    except Exception:
        await update.message.reply_text("❌ مبلغ نامعتبره؛ یک عدد بفرست (مثلاً 500 یا 50000).",**reply_kwargs(update.message)); return True
    if amount<min_entry_for_game(key):
        await update.message.reply_text(f"❌ حداقل مبلغ ورودی این بازی {min_entry_for_game(key):,} روب‌پوینته.",**reply_kwargs(update.message)); return True
    if amount>max_entry_for_game(key):
        await update.message.reply_text(f"❌ سقف مبلغ ورودی {max_entry_for_game(key):,} روب‌پوینته.",**reply_kwargs(update.message)); return True
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        if (user.fox_points or 0)<amount:
            await update.message.reply_text(f"❌ روب‌پوینت کافی نداری.\n💰 موجودی: {int(user.fox_points or 0):,}",**reply_kwargs(update.message)); return True
    finally: session.close()
    state['amount']=amount; state['awaiting']=None
    text,kb=casino_setup_panel(key,state)
    try:
        await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
    except Exception: pass
    return True

async def ruby_create_table(update,context):
    q=update.callback_query
    parts=q.data.split(":")
    if len(parts)!=5: return
    _,key,count,amount,owner_s=parts; count=int(count); amount=int(amount); owner_id=int(owner_s)
    if q.from_user.id!=owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.",show_alert=True); return
    if not await require_membership(update,context): return
    name,minp,maxp,allow_fee=RUBY_GAME_CONFIG[key]
    session=get_session()
    try:
        user=get_or_create_user(session,q.from_user)
        remaining=ruby_cooldown_remaining(user, key)
        if remaining>0:
            await q.answer(f"🥶 دستات یخ زده! {remaining} ثانیه دیگه صبر کن تا بتونی دوباره بازی روبی بسازی.",show_alert=True); return
        if amount>0 and (user.fox_points or 0)<amount:
            await q.answer("❌ روب‌پوینت کافی نداری.",show_alert=True); return
        if amount>0:
            user.fox_points-=amount
        if key.startswith('cz_'):
            user.last_casino_game_at = now_utc()
        else:
            user.last_ruby_game_at = now_utc()
        table=RubyTable(chat_id=q.message.chat_id,game_type=key,creator_id=user.telegram_id,max_players=count,entry_amount=amount,pot=amount,players=str(user.telegram_id),status='open',message_id=q.message.message_id,created_at=now_utc())
        session.add(table); session.commit(); tid=table.id
        creator_name=user_mention(user)
    finally: session.close()
    await q.answer("میز ساخته شد!")
    fee_line = "🏆 بازی رایگان روبی" if amount<=0 else f"💰 مبلغ ورودی: {amount:,} روب‌پوینت 🪙\n🏆 جایزه کل میز: {amount*count:,} روب‌پوینت"
    if count<=1:
        # بازی تکی: نیازی به پیوستن کسی نیست، همون لحظه شروع می‌شه.
        session=get_session()
        try:
            t=session.get(RubyTable,tid)
            t.status='active'
            if key=='cz_rabbit':
                t.state=json.dumps({"phase":"plant","paws":{},"revealed":[],"turn_started_at":now_utc().isoformat(),"turn_token":f"{t.id}-{owner_id}-{int(now_utc().timestamp()*1000)}"})
            session.commit()
        finally: session.close()
        if key=='cz_bomb':
            session=get_session()
            try:
                t=session.get(RubyTable,tid); t.state=json.dumps({'bombs':random.sample(range(BOMB_CELLS),BOMB_COUNT),'revealed':[],'safe':0,'ended':None}); session.commit()
            finally: session.close()
            await q.message.edit_text(f"🕹 {name}\n\n🎮 بازی شروع شد!\n{fee_line}\n\n{bomb_text({'safe':0},name,amount)}", reply_markup=bomb_keyboard(tid, {'revealed':[],'safe':0}, owner_id))
            return
        if key in RUBY_GAME_EMOJI:
            emoji=RUBY_GAME_EMOJI.get(key)
            move_line=f"\n\nروی همین پیام ریپلای کن و ایموجی {emoji} رو بفرست تا بچرخونی/بندازی."
            _txt=f"🕹 {name}\n\n🎮 بازی شروع شد!\n{fee_line}{move_line}"
            _clean,_ents=compose_copyable(_txt,[emoji])
            await q.message.edit_text(_clean,reply_markup=None,entities=_ents)
        else:
            await q.message.edit_text(f"🕹 {name}\n\n🎮 بازی شروع شد!\n{fee_line}",reply_markup=None)
        return
    await q.message.edit_text(f"🕹 {name}\n\n{fee_line}\n\n1️⃣ بازیکن : {creator_name}\n" + "\n".join(f"{i}️⃣ بازیکن : …" for i in range(2,count+1)) + "\n\n⏳ این میز بازی فقط 60 ثانیه اعتبار دارد…",reply_markup=ruby_table_keyboard(tid))
    context.job_queue.run_once(expire_ruby_table,60,data=tid) if context.job_queue else None

async def ruby_dice_bet_select(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if len(parts) != 5: return
    _, count, amount, owner_s, bet = parts
    count = int(count); amount = int(amount); owner_id = int(owner_s)
    if bet not in DICE_BET_COMPLEMENT: return
    if (count <= 1 and bet not in ('odd', 'even')) or (count > 1 and bet not in DICE_RULE_LABELS):
        await q.answer("❌ این گزینه برای این میز در دسترس نیست؛ دوباره میز رو بساز.", show_alert=True); return
    if q.from_user.id != owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.", show_alert=True); return
    if not await require_membership(update, context): return
    key = 'cz_dice'
    name, minp, maxp, allow_fee = RUBY_GAME_CONFIG[key]
    session = get_session()
    try:
        user = get_or_create_user(session, q.from_user)
        remaining = ruby_cooldown_remaining(user, key)
        if remaining > 0:
            await q.answer(f"🥶 دستات یخ زده! {remaining} ثانیه دیگه صبر کن تا بتونی دوباره بازی روبی بسازی.", show_alert=True); return
        if amount > 0 and (user.fox_points or 0) < amount:
            await q.answer("❌ روب‌پوینت کافی نداری.", show_alert=True); return
        if amount > 0:
            user.fox_points -= amount
        if key.startswith('cz_'):
            user.last_casino_game_at = now_utc()
        else:
            user.last_ruby_game_at = now_utc()
        table = RubyTable(chat_id=q.message.chat_id, game_type=key, creator_id=user.telegram_id, max_players=count,
                           entry_amount=amount, pot=amount, players=str(user.telegram_id), status='open',
                           message_id=q.message.message_id, created_at=now_utc(),
                           state=json.dumps({"bets": {str(user.telegram_id): bet}} if count <= 1 else {"bets": {}, "rule": bet}))
        session.add(table); session.commit(); tid = table.id
        creator_name = user_mention(user)
    finally:
        session.close()
    await q.answer("میز ساخته شد!")
    fee_line = "🏆 بازی رایگان روبی" if amount <= 0 else f"💰 مبلغ ورودی: {amount:,} روب‌پوینت 🪙\n🏆 جایزه کل میز: {amount*count:,} روب‌پوینت"
    bet_line = f"\n🎲 شرط تو: {DICE_BET_LABELS[bet]}" if count <= 1 else f"\n🎲 قانون بازی (برای هر دو نفر): {DICE_RULE_LABELS[bet]}"
    if count <= 1:
        session = get_session()
        try:
            t = session.get(RubyTable, tid)
            t.status = 'active'
            session.commit()
        finally:
            session.close()
        emoji = RUBY_GAME_EMOJI.get(key)
        move_line = f"\n\nروی همین پیام ریپلای کن و ایموجی {emoji} رو بفرست تا بندازی."
        _txt=f"🕹 {name}\n\n🎮 بازی شروع شد!\n{fee_line}{bet_line}{move_line}"
        _clean,_ents=compose_copyable(_txt,[emoji])
        await q.message.edit_text(_clean, reply_markup=None, entities=_ents)
        return
    await q.message.edit_text(
        f"🕹 {name}\n\n{fee_line}{bet_line}\n\n1️⃣ بازیکن : {creator_name}\n" +
        "\n".join(f"{i}️⃣ بازیکن : …" for i in range(2, count+1)) +
        "\n\n⏳ این میز بازی فقط 60 ثانیه اعتبار دارد…",
        reply_markup=ruby_table_keyboard(tid)
    )
    context.job_queue.run_once(expire_ruby_table, 60, data=tid) if context.job_queue else None


async def _refund_ruby_table(session,t):
    """مبلغ ورودی همه بازیکنانی که تا الان وارد میز شده‌اند را برمی‌گرداند."""
    if not t.entry_amount: return
    ids=[int(x) for x in (t.players or '').split(',') if x]
    for uid in ids:
        u=session.get(User,uid)
        if u: u.fox_points=(u.fox_points or 0)+t.entry_amount

async def expire_ruby_table(context):
    tid=int(context.job.data); session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='open':
            return
        t.status='expired'
        refunded=bool(t.entry_amount)
        await _refund_ruby_table(session,t)
        session.commit()
        chat_id=t.chat_id; message_id=t.message_id; name=RUBY_GAME_CONFIG[t.game_type][0]
    finally:
        session.close()
    note="\n💰 مبلغ ورودی همه بازیکنان به موجودیشون برگشت داده شد." if refunded else ""
    text=f"🕹 {name}\n\n⏰ مهلت این میز تمام شد و بسته شد.{note}"
    try:
        if message_id:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text)
        else:
            await context.bot.send_message(chat_id=chat_id,text=text)
    except Exception:
        pass

async def ruby_join_table(update,context):
    q=update.callback_query; tid=int(q.data.split(":")[1]); session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='open' or (now_utc()-aware(t.created_at)).total_seconds()>60:
            if t and t.status=='open':
                t.status='expired'; await _refund_ruby_table(session,t); session.commit()
            await q.answer("⏰ این میز دیگر فعال نیست.",show_alert=True); return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        if q.from_user.id in ids: await q.answer("قبلاً وارد شده‌ای.",show_alert=True); return
        if len(ids)>=t.max_players: await q.answer("میز پر شده است.",show_alert=True); return
        joiner=get_or_create_user(session,q.from_user)
        remaining=ruby_cooldown_remaining(joiner, t.game_type)
        if remaining>0:
            await q.answer(f"🥶 دستات یخ زده! {remaining} ثانیه دیگه صبر کن تا بتونی دوباره وارد بازی روبی بشی.",show_alert=True); return
        if t.entry_amount>0 and (joiner.fox_points or 0)<t.entry_amount:
            await q.answer(f"❌ برای ورود {t.entry_amount:,} روب‌پوینت لازم داری.",show_alert=True); return
        if t.entry_amount>0:
            joiner.fox_points-=t.entry_amount; t.pot=(t.pot or 0)+t.entry_amount
        if t.game_type.startswith('cz_'):
            joiner.last_casino_game_at = now_utc()
        else:
            joiner.last_ruby_game_at = now_utc()
        ids.append(q.from_user.id); t.players=','.join(map(str,ids))
        game_type=t.game_type
        if len(ids)>=t.max_players:
            t.status='active'
            if game_type=='rps':
                # شروع‌کننده اولین راند، همیشه سازنده میز است (اولین نفر در لیست بازیکنان).
                t.state=json.dumps({"round":1,"wins":{str(i):0 for i in ids},"choices":{},"starter":ids[0]})
            elif game_type=='xo':
                t.state=json.dumps({"board":[""]*9,"turn":ids[0],"turn_started_at":now_utc().isoformat(),"turn_token":f"{t.id}-{ids[0]}-{int(now_utc().timestamp()*1000)}","symbols":{str(ids[0]):"❌",str(ids[1]):"⭕"}})
            elif game_type=='cz_rabbit':
                t.state=json.dumps({"phase":"plant","paws":{},"revealed":[],"turn_started_at":now_utc().isoformat(),"turn_token":f"{t.id}-{ids[0]}-{int(now_utc().timestamp()*1000)}"})
            elif game_type=='cz_pairs':
                t.state=json.dumps(create_pairs_state(ids))
            elif game_type=='cz_dice':
                st=json.loads(t.state or '{}'); bets=st.get('bets',{})
                creator_bet=bets.get(str(ids[0]))
                if not st.get('rule'):
                    if creator_bet in DICE_RULE_LABELS:
                        st['rule']=creator_bet; bets={}      # میز قدیمی: همان قانون سازنده برای هر دو نفر
                    elif creator_bet:
                        bets[str(q.from_user.id)]=DICE_BET_COMPLEMENT.get(creator_bet,creator_bet)
                st['bets']=bets
                t.state=json.dumps(st)
        session.commit(); players=[session.get(User,i) for i in ids]; name=RUBY_GAME_CONFIG[t.game_type][0]; pot=t.pot; entry=t.entry_amount; state_raw=t.state; tid_=t.id
    finally: session.close()
    await q.answer("🎮 وارد بازی شدی!")
    if len(ids)>=t.max_players:
        pot_line = f"\n🏆 جایزه میز: {pot:,} روب‌پوینت" if entry>0 else ""
        names_by_id={u.telegram_id:user_mention(u) for u in players if u}
        if game_type in RUBY_GAME_EMOJI:
            emoji=RUBY_GAME_EMOJI.get(game_type)
            move_line = (f"\n\nنوبت چرخوندنه! روی همین پیام ریپلای کن و ایموجی {emoji} رو بفرست تا خودت بچرخونی."
                         if game_type=='cz_wheel' else f"\n\nنوبت پرتابه! روی همین پیام ریپلای کن و ایموجی {emoji} رو بفرست تا خودت پرتاب کنی.")
            if game_type=='cz_dice':
                _st=json.loads(state_raw or '{}'); bets=_st.get('bets',{}); rule=_st.get('rule')
                if rule in DICE_RULE_LABELS:
                    pot_line += f"\n🎲 قانون بازی (برای هر دو نفر): {DICE_RULE_LABELS[rule]}"
                    player_lines='\n'.join(f"{i+1}️⃣ بازیکن : {user_mention(u)} — ⏳ در انتظار پرتاب" for i,u in enumerate(players))
                else:
                    player_lines='\n'.join(f"{i+1}️⃣ بازیکن : {user_mention(u)} — {DICE_BET_LABELS.get(bets.get(str(u.telegram_id)),'?')} — ⏳ در انتظار پرتاب" for i,u in enumerate(players))
            elif game_type=='cz_wheel':
                if len(ids)>1: pot_line += "\n🎰 بالاترین امتیاز اسلات، تنها برنده‌ی کل جایزه‌ست!"
                player_lines='\n'.join(f"{i+1}️⃣ بازیکن : {user_mention(u)} — ⏳ در انتظار چرخوندن" for i,u in enumerate(players))
            else:
                player_lines='\n'.join(f"{i+1}️⃣ بازیکن : {user_mention(u)} — ⏳ در انتظار پرتاب" for i,u in enumerate(players))
            _txt=f"🕹 {name}\n\n🎮 بازی شروع شد!{pot_line}\n\n"+player_lines+move_line
            _clean,_ents=compose_copyable(_txt,[emoji])
            await q.message.edit_text(
                _clean,
                reply_markup=None,
                entities=_ents
            )
        elif game_type=='rps':
            state=json.loads(state_raw or '{}')
            text,kb=render_rps_panel(tid_,name,pot_line,ids,names_by_id,state)
            await q.message.edit_text(text,reply_markup=kb)
            if context.job_queue:
                context.job_queue.run_once(rps_round_timeout,RPS_ROUND_TIMEOUT_SECONDS,data={'tid':tid_,'round':1})
        elif game_type=='xo':
            state=json.loads(state_raw or '{}')
            text,kb=render_xo_panel(tid_,name,pot_line,ids,names_by_id,state)
            await q.message.edit_text(text,reply_markup=kb)
            if context.job_queue:
                context.job_queue.run_once(ruby_simple_turn_timeout,ruby_turn_remaining(state),data={'tid':tid_,'token':state.get('turn_token')})
        elif game_type=='cz_rabbit':
            state=json.loads(state_raw or '{}')
            text,kb=render_rabbit_panel(tid_,name,pot_line,ids,names_by_id,state)
            await q.message.edit_text(text,reply_markup=kb)
            if context.job_queue and state.get('phase')=='hunt':
                context.job_queue.run_once(ruby_simple_turn_timeout,ruby_turn_remaining(state),data={'tid':tid_,'token':state.get('turn_token')})
        elif game_type=='cz_pairs':
            state=json.loads(state_raw or '{}')
            text,kb=render_pairs_panel(tid_,name,pot_line,ids,names_by_id,state)
            await q.message.edit_text(text,reply_markup=kb)
            if context.job_queue:
                token=state.get('turn_token')
                context.job_queue.run_once(pairs_turn_timeout,PAIRS_TURN_SECONDS,data={'tid':tid_,'token':token})
                context.job_queue.run_once(_pairs_refresh,1,data={'tid':tid_,'token':token})
    else:
        await q.message.edit_text(f"🕹 {name}\n\n"+'\n'.join(f"{i+1}️⃣ بازیکن : {user_mention(u) if u else '…'}" for i,u in enumerate(players))+"\n\n⏳ منتظر بازیکن بعدی…",reply_markup=ruby_table_keyboard(tid))

async def ruby_rps_choice(update,context):
    q=update.callback_query; _,tid_s,choice=q.data.split(":"); tid=int(tid_s)
    if choice not in RPS_CHOICES:
        await q.answer(); return
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='rps':
            await q.answer("بازی فعال نیست.",show_alert=True); return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        if q.from_user.id not in ids:
            await q.answer("تو بازیکن این میز نیستی.",show_alert=True); return
        state=json.loads(t.state or '{}'); state.setdefault('choices',{}); state.setdefault('wins',{}); state.setdefault('round',1)
        uid_str=str(q.from_user.id)
        if uid_str in state['choices']:
            await q.answer("قبلاً انتخابتو کردی؛ منتظر حریف باش.",show_alert=True); return
        starter=state.get('starter')
        if starter and uid_str!=str(starter) and str(starter) not in state['choices']:
            starter_user=session.get(User,int(starter))
            starter_name=user_display_name(starter_user) if starter_user else "حریفت"
            await q.answer(f"⏳ چون راند قبل رو برده، اول باید {starter_name} انتخابشو بزنه؛ صبر کن.",show_alert=True); return
        state['choices'][uid_str]=choice
        round_complete = all(str(i) in state['choices'] for i in ids)
        round_no=state['round']; ca=cb=None; round_winner=None; match_finished=False; winners=None; pot=0
        if round_complete:
            ca=state['choices'][str(ids[0])]; cb=state['choices'][str(ids[1])]
            if ca==cb: round_winner=None
            elif RPS_BEATS[ca]==cb: round_winner=ids[0]
            else: round_winner=ids[1]
            if round_winner:
                state['wins'][str(round_winner)]=state['wins'].get(str(round_winner),0)+1
                # راند بعدی رو کسی شروع می‌کنه که راند قبل رو برده
                state['starter']=round_winner
            state['round']+=1; state['choices']={}
            if state['round']>RPS_TOTAL_ROUNDS:
                match_finished=True; t.status='finished'
                wins=state['wins']; best=max(wins.values()) if wins else 0
                winners=[int(u) for u,v in wins.items() if v==best] if wins else []
                pot=t.pot or 0
                if pot>0 and winners:
                    share=pot//len(winners)
                    for uid in winners:
                        u=session.get(User,uid)
                        if u: u.fox_points=(u.fox_points or 0)+share
        wins_snapshot=dict(state.get('wins',{}))
        t.state=json.dumps(state)
        players=[session.get(User,i) for i in ids]
        names_by_id={u.telegram_id:user_mention(u) for u in players if u}
        name=RUBY_GAME_CONFIG['rps'][0]; entry=t.entry_amount; pot_total=t.pot; chat_id=t.chat_id; message_id=t.message_id
        state_snapshot=dict(state); tid_=t.id
        session.commit()
    finally:
        session.close()

    await q.answer("راند تموم شد!" if round_complete else "انتخابت ثبت شد؛ منتظر حریف بمون.")
    pot_line=f"\n🏆 جایزه میز: {pot_total:,} روب‌پوینت" if entry>0 else ""

    if round_complete:
        if round_winner:
            reveal=(f"🔁 نتیجه راند {round_no}: {names_by_id.get(ids[0])} {RPS_CHOICES[ca]}"
                    f"  در برابر  {names_by_id.get(ids[1])} {RPS_CHOICES[cb]}\n"
                    f"🏅 برنده راند: {names_by_id.get(round_winner)}")
        else:
            reveal=(f"🔁 نتیجه راند {round_no}: {names_by_id.get(ids[0])} {RPS_CHOICES[ca]}"
                    f"  در برابر  {names_by_id.get(ids[1])} {RPS_CHOICES[cb]}\n🤝 راند مساوی شد")
    else:
        reveal=""

    if match_finished:
        score_lines=[f"👤 {names_by_id.get(uid,str(uid))} — {wins_snapshot.get(str(uid),0)} برد" for uid in ids]
        if winners and pot_total>0:
            share=pot_total//len(winners)
            wnames=[names_by_id.get(uid,str(uid)) for uid in winners]
            if len(winners)==1:
                result_line=f"🏆 {wnames[0]} برنده شد و {share:,} روب‌پوینت گرفت! 🎉"
            else:
                result_line=f"🤝 مساوی شد بین {', '.join(wnames)}؛ هرکدوم {share:,} روب‌پوینت گرفتن."
        else:
            result_line="🏁 بازی تموم شد."
        text=(f"🕹 {name}\n\n"+(reveal+"\n\n" if reveal else "")+"\n".join(score_lines)+f"\n\n{result_line}")
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=None)
        except Exception:
            pass
    else:
        text,kb=render_rps_panel(tid_,name,pot_line,ids,names_by_id,state_snapshot,extra=reveal)
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
        except Exception:
            pass
        if round_complete and context.job_queue:
            context.job_queue.run_once(rps_round_timeout,RPS_ROUND_TIMEOUT_SECONDS,data={'tid':tid_,'round':state_snapshot['round']})

async def rps_round_timeout(context):
    """
    اگه یکی از بازیکن‌ها تو مهلت 60 ثانیه‌ای انتخابشو نزنه، بازنده‌ی همون راند میشه
    و طرف مقابل برنده‌ی راند و شروع‌کننده‌ی راند بعدی می‌شه. اگه هیچ‌کدوم انتخاب
    نکنن، میز لغو و مبلغ ورودی (در صورت وجود) برگردانده می‌شود.
    """
    data=context.job.data; tid=data['tid']; round_no=data['round']
    session=get_session()
    cancelled=False; match_finished=False; winners=None; loser=None; winner=None; round_completed_no=None
    wins_snapshot=None; state_snapshot=None
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='rps':
            return
        state=json.loads(t.state or '{}')
        if state.get('round')!=round_no:
            return  # راند قبلاً به‌صورت عادی جلو رفته؛ این تایمر دیگه معتبر نیست
        ids=[int(x) for x in (t.players or '').split(',') if x]
        state.setdefault('choices',{}); state.setdefault('wins',{})
        missing=[uid for uid in ids if str(uid) not in state['choices']]
        if not missing:
            return
        players=[session.get(User,i) for i in ids]
        names_by_id={u.telegram_id:user_mention(u) for u in players if u}
        name=RUBY_GAME_CONFIG['rps'][0]; entry=t.entry_amount; chat_id=t.chat_id; message_id=t.message_id
        pot_total=t.pot

        if len(missing)==len(ids):
            cancelled=True
            t.status='finished'
            await _refund_ruby_table(session,t)
        else:
            loser=missing[0]; winner=[i for i in ids if i!=loser][0]
            state['wins'][str(winner)]=state['wins'].get(str(winner),0)+1
            state['starter']=winner
            round_completed_no=state['round']
            state['round']+=1; state['choices']={}
            if state['round']>RPS_TOTAL_ROUNDS:
                match_finished=True; t.status='finished'
                wins=state['wins']; best=max(wins.values()) if wins else 0
                winners=[int(u) for u,v in wins.items() if v==best] if wins else []
                pot_total=t.pot or 0
                if pot_total>0 and winners:
                    share=pot_total//len(winners)
                    for uid in winners:
                        u=session.get(User,uid)
                        if u: u.fox_points=(u.fox_points or 0)+share
            wins_snapshot=dict(state.get('wins',{}))
            t.state=json.dumps(state)
            state_snapshot=dict(state)
        session.commit()
    finally:
        session.close()

    if cancelled:
        refund_note="\n💰 مبلغ ورودی به موجودی هر دو نفر برگشت داده شد." if entry>0 else ""
        text=f"🕹 {name}\n\n⏰ هیچ‌کدوم از بازیکن‌ها تو {RPS_ROUND_TIMEOUT_SECONDS} ثانیه انتخابی نکردن؛ بازی لغو شد.{refund_note}"
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=None)
        except Exception:
            pass
        return

    pot_line=f"\n🏆 جایزه میز: {pot_total:,} روب‌پوینت" if entry>0 else ""
    reveal=(f"⏱ {names_by_id.get(loser,str(loser))} تو {RPS_ROUND_TIMEOUT_SECONDS} ثانیه انتخاب نکرد و بازنده‌ی راند {round_completed_no} شد.\n"
            f"🏅 برنده راند: {names_by_id.get(winner,str(winner))}")

    if match_finished:
        score_lines=[f"👤 {names_by_id.get(uid,str(uid))} — {wins_snapshot.get(str(uid),0)} برد" for uid in ids]
        if winners and pot_total>0:
            share=pot_total//len(winners)
            wnames=[names_by_id.get(uid,str(uid)) for uid in winners]
            if len(winners)==1:
                result_line=f"🏆 {wnames[0]} برنده شد و {share:,} روب‌پوینت گرفت! 🎉"
            else:
                result_line=f"🤝 مساوی شد بین {', '.join(wnames)}؛ هرکدوم {share:,} روب‌پوینت گرفتن."
        else:
            result_line="🏁 بازی تموم شد."
        text=(f"🕹 {name}\n\n{reveal}\n\n"+"\n".join(score_lines)+f"\n\n{result_line}")
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=None)
        except Exception:
            pass
    else:
        text,kb=render_rps_panel(tid,name,pot_line,ids,names_by_id,state_snapshot,extra=reveal)
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
        except Exception:
            pass
        if context.job_queue:
            context.job_queue.run_once(rps_round_timeout,RPS_ROUND_TIMEOUT_SECONDS,data={'tid':tid,'round':state_snapshot['round']})

async def ruby_xo_move(update,context):
    q=update.callback_query; _,tid_s,cell_s=q.data.split(":"); tid=int(tid_s); cell=int(cell_s)
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='xo':
            await q.answer("بازی فعال نیست.",show_alert=True); return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        if q.from_user.id not in ids:
            await q.answer("تو بازیکن این میز نیستی.",show_alert=True); return
        state=json.loads(t.state or '{}')
        if ruby_turn_remaining(state)<=0:
            await q.answer('⏰ ۶۰ ثانیه‌ات تمام شده.',show_alert=True); return
        if state.get('turn')!=q.from_user.id:
            await q.answer("نوبت تو نیست؛ صبر کن.",show_alert=True); return
        board=state['board']
        if board[cell]:
            await q.answer("این خونه قبلاً پر شده.",show_alert=True); return
        symbol=state['symbols'][str(q.from_user.id)]
        board[cell]=symbol
        other_id=[i for i in ids if i!=q.from_user.id][0]
        win_symbol=xo_winner_symbol(board)
        draw = (not win_symbol) and all(board)
        match_finished=False; winner_id=None; pot=0
        if win_symbol or draw:
            match_finished=True; t.status='finished'
            pot=t.pot or 0
            if win_symbol:
                winner_id=q.from_user.id
                if pot>0:
                    u=session.get(User,winner_id)
                    if u: u.fox_points=(u.fox_points or 0)+pot
            else:
                if pot>0:
                    share=pot//2
                    for uid in ids:
                        u=session.get(User,uid)
                        if u: u.fox_points=(u.fox_points or 0)+share
        else:
            state['turn']=other_id
            state['turn_started_at']=now_utc().isoformat()
            state['turn_token']=f"{tid}-{other_id}-{int(now_utc().timestamp()*1000)}"
        state['board']=board
        t.state=json.dumps(state)
        players=[session.get(User,i) for i in ids]
        names_by_id={u.telegram_id:user_mention(u) for u in players if u}
        name=RUBY_GAME_CONFIG['xo'][0]; entry=t.entry_amount; pot_total=t.pot; chat_id=t.chat_id; message_id=t.message_id
        state_snapshot=dict(state); state_snapshot['board']=list(board); tid_=t.id
        session.commit()
    finally:
        session.close()

    await q.answer()
    pot_line=f"\n🏆 جایزه میز: {pot_total:,} روب‌پوینت" if entry>0 else ""
    if match_finished:
        lines=[f"{state_snapshot['symbols'].get(str(uid),'?')} — {names_by_id.get(uid,str(uid))}" for uid in ids]
        if winner_id and pot_total>0:
            result_line=f"🏆 {names_by_id.get(winner_id)} برنده شد و {pot_total:,} روب‌پوینت گرفت! 🎉"
        elif winner_id:
            result_line=f"🏆 {names_by_id.get(winner_id)} برنده شد!"
        elif pot_total>0:
            share=pot_total//2
            result_line=f"🤝 بازی مساوی شد؛ هرکدوم {share:,} روب‌پوینت گرفتن."
        else:
            result_line="🤝 بازی مساوی شد."
        text=f"🕹 {name}\n\n"+"\n".join(lines)+f"\n\n{result_line}"
        kb=xo_keyboard(tid_,state_snapshot['board'])
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
        except Exception:
            pass
    else:
        text,kb=render_xo_panel(tid_,name,pot_line,ids,names_by_id,state_snapshot)
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
        except Exception:
            pass
        if context.job_queue:
            context.job_queue.run_once(ruby_simple_turn_timeout,ruby_turn_remaining(state_snapshot),data={'tid':tid_,'token':state_snapshot.get('turn_token')})

async def ruby_rabbit_choice(update,context):
    q=update.callback_query; _,tid_s,cell_s=q.data.split(":"); tid=int(tid_s); cell=int(cell_s)
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='cz_rabbit':
            await q.answer("بازی فعال نیست.",show_alert=True); return
        ids=[int(x) for x in (t.players or '').split(',') if x]
        uid=q.from_user.id
        if uid not in ids:
            await q.answer("تو بازیکن این میز نیستی.",show_alert=True); return
        state=json.loads(t.state or '{}')
        name=RUBY_GAME_CONFIG['cz_rabbit'][0]; entry=t.entry_amount; chat_id=t.chat_id; message_id=t.message_id

        if state.get('phase')=='plant':
            if str(uid) in state.get('paws',{}):
                await q.answer("قبلاً پنجه‌تو گذاشتی؛ صبر کن حریفت هم بذاره.",show_alert=True); return
            state.setdefault('paws',{})[str(uid)]=cell
            if len(state['paws'])>=len(ids):
                state['phase']='hunt'; state['turn']=ids[0]; state['revealed']=[]; state['turn_started_at']=now_utc().isoformat(); state['turn_token']=f"{t.id}-{ids[0]}-{int(now_utc().timestamp()*1000)}"
            t.state=json.dumps(state)
            players=[session.get(User,i) for i in ids]
            names_by_id={u.telegram_id:user_mention(u) for u in players if u}
            pot_total=t.pot; state_snapshot=dict(state); tid_=t.id
            session.commit()
            await q.answer(f"🐾 پنجه‌ات رو مخفیانه تو خونه {cell+1} گذاشتی!",show_alert=True)
            pot_line=f"\n🏆 جایزه میز: {pot_total:,} روب‌پوینت" if entry>0 else ""
            text,kb=render_rabbit_panel(tid_,name,pot_line,ids,names_by_id,state_snapshot)
            try:
                await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
            except Exception:
                pass
            return

        # مرحله شکار
        if ruby_turn_remaining(state)<=0:
            await q.answer('⏰ ۶۰ ثانیه‌ات تمام شده.',show_alert=True); return
        if state.get('turn')!=uid:
            await q.answer("نوبت تو نیست؛ صبر کن.",show_alert=True); return
        revealed=set(state.get('revealed') or [])
        if cell in revealed:
            await q.answer("این خونه قبلاً باز شده.",show_alert=True); return
        paws=state.get('paws',{})
        if paws.get(str(uid))==cell:
            await q.answer("این خونه پنجه‌ی خودته؛ نمی‌تونی همونجا رو بزنی.",show_alert=True); return
        hit_paw = cell in paws.values()
        match_finished=False; loser_id=None; winner_id=None; pot=0
        if hit_paw:
            match_finished=True; t.status='finished'
            pot=t.pot or 0
            loser_id=uid
            winner_id=[i for i in ids if i!=uid][0]
            if pot>0:
                w=session.get(User,winner_id)
                if w: w.fox_points=(w.fox_points or 0)+pot
        else:
            revealed.add(cell)
            state['revealed']=list(revealed)
            other_id=[i for i in ids if i!=uid][0]
            state['turn']=other_id
            state['turn_started_at']=now_utc().isoformat()
            state['turn_token']=f"{tid}-{other_id}-{int(now_utc().timestamp()*1000)}"
        t.state=json.dumps(state)
        players=[session.get(User,i) for i in ids]
        names_by_id={u.telegram_id:user_mention(u) for u in players if u}
        pot_total=t.pot; state_snapshot=dict(state); tid_=t.id
        session.commit()
    finally:
        session.close()

    await q.answer()
    pot_line=f"\n🏆 جایزه میز: {pot_total:,} روب‌پوینت" if entry>0 else ""
    if match_finished:
        paw_lines=[f"🐾 خونه {c+1} — پنجه {names_by_id.get(int(uidk),uidk)}" for uidk,c in paws.items()]
        result_line = (
            f"😵 {names_by_id.get(loser_id)} پنجه رو پیدا کرد و باخت!\n"
            f"🏆 {names_by_id.get(winner_id)} برنده شد" + (f" و {pot_total:,} روب‌پوینت گرفت! 🎉" if pot_total>0 else "!")
        )
        text=f"🕹 {name}\n\n"+"\n".join(paw_lines)+f"\n\n{result_line}"
        kb=rabbit_keyboard(tid_, {"revealed": list(range(RABBIT_CELLS))})
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
        except Exception:
            pass
    else:
        text,kb=render_rabbit_panel(tid_,name,pot_line,ids,names_by_id,state_snapshot)
        try:
            await context.bot.edit_message_text(chat_id=chat_id,message_id=message_id,text=text,reply_markup=kb)
        except Exception:
            pass
        if context.job_queue and not match_finished:
            context.job_queue.run_once(ruby_simple_turn_timeout,ruby_turn_remaining(state_snapshot),data={'tid':tid_,'token':state_snapshot.get('turn_token')})

def _parse_ruby_scores(raw):
    scores={}
    for pair in (raw or '').split(','):
        if ':' in pair:
            uid,val=pair.split(':'); scores[int(uid)]=int(val)
    return scores

BOMB_CELLS = 12
BOMB_COUNT = 3
# هر خانه‌ی سالم دقیقاً ۰٫۲۵ (۲۵٪) به مبلغ ورودی اضافه می‌کند؛ این مقدار به‌صورت خطی روی هم جمع می‌شود.
BOMB_SAFE_CELLS = BOMB_CELLS - BOMB_COUNT  # ۹ خانه‌ی سالم
# جایزه‌ی بمب (هم تو بات هم تو مینی‌اپ یکسانه):
#  خانه‌ی سالم ۱ تا ۴: این مبلغِ ثابت به مبلغ ورودی اضافه می‌شه (نه تجمعی؛ همون عدد خانه‌ی فعلی).
#  خانه‌ی سالم ۵ تا ۹: ضریب روی (مبلغ ورودی + ۵٬۰۰۰) ضرب می‌شه.
BOMB_BONUS_STEPS = {1: 250, 2: 500, 3: 700, 4: 5000}
BOMB_MULTIPLIERS = {5: 1.5, 6: 1.7, 7: 2.0, 8: 2.5, 9: 3.0}

def bomb_total(safe, entry=0):
    """کل مبلغی که با «کافیه» به کاربر برمی‌گرده (ورودی + جایزه)."""
    safe = max(0, min(int(safe or 0), BOMB_SAFE_CELLS))
    entry = max(0, int(entry or 0))
    if entry <= 0 or safe <= 0:
        return entry
    if safe in BOMB_BONUS_STEPS:
        return entry + BOMB_BONUS_STEPS[safe]
    return int(round((entry + BOMB_BONUS_STEPS[4]) * BOMB_MULTIPLIERS[safe]))

def bomb_reward(safe, entry=0):
    """جایزه‌ی اضافه‌شده به ورودی (کل دریافتی منهای ورودی)."""
    entry = max(0, int(entry or 0))
    if entry <= 0:
        return 0
    return bomb_total(safe, entry) - entry

def bomb_bonus_rate(safe):
    """برای نمایش: ضریب فعلی (کل دریافتی ÷ ورودی) وقتی ورودی ۱ باشه؛ فقط در متن بات استفاده می‌شه."""
    safe = max(0, min(int(safe or 0), BOMB_SAFE_CELLS))
    return BOMB_MULTIPLIERS.get(safe, 0)

def bomb_keyboard(tid, state, owner_id):
    revealed = set(state.get("revealed", []))
    rows=[]
    for r in range(3):
        row=[]
        for c in range(4):
            i=r*4+c
            label="✅" if i in revealed else "❔"
            row.append(InlineKeyboardButton(label, callback_data=f"rbomb:cell:{tid}:{i}:{owner_id}"))
        rows.append(row)
    rows.append([InlineKeyboardButton("کافیه ✅", callback_data=f"rbomb:cashout:{tid}:{owner_id}")])
    return InlineKeyboardMarkup(rows)

def bomb_text(state, name, entry):
    safe=int(state.get("safe",0)); reward=bomb_reward(safe, entry)
    total=int(entry or 0)+reward
    if safe in BOMB_BONUS_STEPS:
        step_text = f"+{BOMB_BONUS_STEPS[safe]:,} روب‌پوینت"
    elif safe in BOMB_MULTIPLIERS:
        step_text = f"ضریب ×{BOMB_MULTIPLIERS[safe]:g}"
    else:
        step_text = "—"
    return (f"💥 {name}\n\n🧩 خانه‌های سالم: {safe}/{BOMB_CELLS-BOMB_COUNT}\n"
            f"💰 مبلغ ورودی: {int(entry or 0):,} روب‌پوینت\n"
            f"📈 پاداش فعلی: {step_text}\n"
            f"💵 دریافتی در صورت «کافیه»: {total:,} روب‌پوینت\n"
            "⚠️ سه بمب مخفی‌اند؛ پیدا کردن بمب بازی را تمام می‌کند و جایزه‌ای نمی‌گیری.\n"
            "📈 پاداش خانه‌ها: ۱) +۲۵۰  ۲) +۵۰۰  ۳) +۷۰۰  ۴) +۵٬۰۰۰  ۵) ×۱٫۵  ۶) ×۱٫۷  ۷) ×۲  ۸) ×۲٫۵  ۹) ×۳ (ضریب‌ها روی ورودی + ۵٬۰۰۰)")

async def ruby_bomb_button(update, context):
    q=update.callback_query; parts=q.data.split(":")
    if parts[1] == 'cell':
        if len(parts) != 5: return
        _, action, tid_s, idx_s, owner_s = parts
    else:
        if len(parts) != 4: return
        _, action, tid_s, owner_s = parts
        idx_s = None
    tid=int(tid_s); owner=int(owner_s)
    if q.from_user.id!=owner:
        await q.answer("⛔ این بازی برای کاربر دیگری است.", show_alert=True); return
    session=get_session()
    try:
        t=session.get(RubyTable,tid)
        if not t or t.status!='active' or t.game_type!='cz_bomb':
            await q.answer("این بازی تمام شده.", show_alert=True); return
        state=json.loads(t.state or '{}')
        if action=='cashout':
            reward=bomb_reward(state.get('safe',0), t.entry_amount)
            payout=int(t.entry_amount or 0)+int(reward)
            t.status='finished'; state['ended']='cashout'
            u=session.get(User,owner)
            if u: u.fox_points=(u.fox_points or 0)+payout
            session.commit(); text=bomb_text(state,RUBY_GAME_CONFIG['cz_bomb'][0],t.entry_amount)+f"\n\n✅ از بازی خارج شدی و {payout:,} روب‌پوینت (ورودی + جایزه) گرفتی."; chat_id=t.chat_id; mid=t.message_id
            await q.answer();
        else:
            idx=int(idx_s)
            if idx<0 or idx>=BOMB_CELLS or idx in state.get('revealed',[]):
                await q.answer("این خانه قبلاً باز شده.", show_alert=True); return
            if idx in state.get('bombs',[]):
                t.status='finished'; state['ended']='bomb'; state['bomb_hit']=idx
                session.commit(); text=bomb_text(state,RUBY_GAME_CONFIG['cz_bomb'][0],t.entry_amount)+"\n\n💥 بمب پیدا شد! بازی تمام شد و جایزه‌ای دریافت نکردی."; chat_id=t.chat_id; mid=t.message_id
                await q.answer("💥 بمب!", show_alert=True)
            else:
                state.setdefault('revealed',[]).append(idx); state['safe']=int(state.get('safe',0))+1
                reward=bomb_reward(state['safe'], t.entry_amount)
                if state['safe']>=BOMB_CELLS-BOMB_COUNT:
                    t.status='finished'; state['ended']='all_safe'; u=session.get(User,owner)
                    payout=int(t.entry_amount or 0)+int(reward)
                    if u: u.fox_points=(u.fox_points or 0)+payout
                    session.commit(); text=bomb_text(state,RUBY_GAME_CONFIG['cz_bomb'][0],t.entry_amount)+f"\n\n🏆 همه خانه‌های سالم پیدا شد! دریافتی کل (ورودی + جایزه): {payout:,} روب‌پوینت"; chat_id=t.chat_id; mid=t.message_id
                else:
                    t.state=json.dumps(state); session.commit(); text=bomb_text(state,RUBY_GAME_CONFIG['cz_bomb'][0],t.entry_amount); chat_id=t.chat_id; mid=t.message_id
                await q.answer(f"✅ خانه سالم بود! جایزه کل: {reward:,}", show_alert=True)
        kb=None if t.status=='finished' else bomb_keyboard(tid,state,owner)
    finally: session.close()
    try: await context.bot.edit_message_text(chat_id=chat_id,message_id=mid,text=text,reply_markup=kb)
    except Exception: pass

async def ruby_dice_reply(update, context):
    """
    کاربر خودش با ریپلای روی پنل بازی روبی، ایموجی بازی (🎯/🏀/🎳/🎲/🎰) رو می‌فرسته و
    تلگرام خودش انیمیشن پرتاب رو برای همون کاربر نشون می‌ده. ما فقط نتیجه رو
    می‌خونیم و همون یک پیام پنل بازی رو ویرایش می‌کنیم؛ پیام جدیدی ارسال نمی‌شود.
    """
    msg = update.message
    if not msg or not msg.reply_to_message or not msg.dice:
        return
    game_type = RUBY_EMOJI_TO_GAME.get(msg.dice.emoji)
    if not game_type:
        return
    reply_id = msg.reply_to_message.message_id
    value = msg.dice.value
    session = get_session()
    try:
        t = session.query(RubyTable).filter_by(
            chat_id=msg.chat_id, message_id=reply_id, status='active', game_type=game_type
        ).first()
        if not t:
            return
        ids = [int(x) for x in (t.players or '').split(',') if x]
        if msg.from_user.id not in ids:
            return
        scores = _parse_ruby_scores(t.scores)
        if msg.from_user.id in scores:
            return
        scores[msg.from_user.id] = value
        t.scores = ','.join(f"{u}:{v}" for u, v in scores.items())
        finished = all(i in scores for i in ids)

        if game_type == 'cz_wheel':
            wheel_wins = {}; wheel_multipliers = {}; wheel_winner = None; wheel_tiebreak = False; wheel_pot = t.pot or 0
            wheel_multi = len(ids) > 1
            if finished:
                t.status = 'finished'
                if wheel_multi:
                    # چندنفره: بالاترین امتیاز اسلات تنها برنده‌ی کل جایزه‌ی میزه.
                    # اگه امتیاز بالاترین‌ها برابر بود، بین همون‌ها قرعه‌کشی می‌شه تا حتماً یک نفر برنده بشه.
                    pts_by = {uid: wheel_score(v)[0] for uid, v in scores.items()}
                    best = max(pts_by.values())
                    top = [uid for uid, p in pts_by.items() if p == best]
                    wheel_tiebreak = len(top) > 1
                    wheel_winner = random.choice(top) if wheel_tiebreak else top[0]
                    wheel_wins[wheel_winner] = wheel_pot
                    if wheel_pot > 0:
                        u = session.get(User, wheel_winner)
                        if u: u.fox_points = (u.fox_points or 0) + wheel_pot
                else:
                    # تک‌نفره: ضریب دقیق بر اساس امتیاز نهایی
                    for uid, v in scores.items():
                        pts, _combo = wheel_score(v)
                        if wheel_last_reel_is_bar(v):
                            multiplier = 0.0
                        elif pts >= 55:
                            multiplier = 2.5
                        elif pts >= 45:
                            multiplier = 1.8
                        elif pts >= 35:
                            multiplier = 1.2
                        elif pts >= 30:
                            multiplier = 1.0
                        elif pts >= 20:
                            multiplier = 0.5
                        else:
                            multiplier = 0.0
                        wheel_multipliers[uid] = multiplier
                        win_amount = int(round(t.entry_amount * multiplier))
                        if win_amount > 0:
                            wheel_wins[uid] = win_amount
                            u = session.get(User, uid)
                            if u: u.fox_points = (u.fox_points or 0) + win_amount
            players = [session.get(User, i) for i in ids]
            name = RUBY_GAME_CONFIG[t.game_type][0]
            entry = t.entry_amount; chat_id = t.chat_id; message_id = t.message_id
            names_by_id = {u.telegram_id: user_mention(u) for u in players if u}
        elif game_type == 'cz_dice':
            _st = json.loads(t.state or '{}'); bets = _st.get('bets', {}); rule = _st.get('rule')
            dice_wins = {}; tie = False
            if finished:
                t.status = 'finished'
                if len(ids) == 1:
                    uid = ids[0]; my_val = scores[uid]
                    won = (bets.get(str(uid)) == 'odd') == (my_val % 2 == 1)
                    if won and t.entry_amount > 0:
                        win_amount = int(round(t.entry_amount * DICE_SOLO_WIN_MULTIPLIER))
                        dice_wins[uid] = win_amount
                        u = session.get(User, uid)
                        if u: u.fox_points = (u.fox_points or 0) + win_amount
                    elif won:
                        dice_wins[uid] = 0
                else:
                    a, b = ids[0], ids[1]
                    pot = t.pot or 0
                    if rule in DICE_RULE_LABELS:
                        # قانون مشترک: هر دو نفر با یک معیار مقایسه می‌شوند
                        w = dice_rule_winner(rule, a, b, scores[a], scores[b])
                        win_a = (w == a); win_b = (w == b)
                    else:
                        win_a = dice_bet_wins(bets.get(str(a)), scores[a], scores[b])
                        win_b = dice_bet_wins(bets.get(str(b)), scores[b], scores[a])
                    if win_a and not win_b:
                        dice_wins[a] = pot
                        u = session.get(User, a)
                        if u and pot > 0: u.fox_points = (u.fox_points or 0) + pot
                    elif win_b and not win_a:
                        dice_wins[b] = pot
                        u = session.get(User, b)
                        if u and pot > 0: u.fox_points = (u.fox_points or 0) + pot
                    else:
                        tie = True
                        if t.entry_amount > 0:
                            for uid in ids:
                                u = session.get(User, uid)
                                if u: u.fox_points = (u.fox_points or 0) + t.entry_amount
            players = [session.get(User, i) for i in ids]
            name = RUBY_GAME_CONFIG[t.game_type][0]
            entry = t.entry_amount; chat_id = t.chat_id; message_id = t.message_id; dice_pot = t.pot or 0
            names_by_id = {u.telegram_id: user_mention(u) for u in players if u}
        else:
            winners = None; pot = 0
            if finished:
                t.status = 'finished'
                best = max(scores.values())
                winners = [u for u, v in scores.items() if v == best]
                pot = t.pot or 0
                if pot > 0 and winners:
                    share = pot // len(winners)
                    for uid in winners:
                        u = session.get(User, uid)
                        if u: u.fox_points = (u.fox_points or 0) + share
            players = [session.get(User, i) for i in ids]
            name = RUBY_GAME_CONFIG[t.game_type][0]
            entry = t.entry_amount; chat_id = t.chat_id; message_id = t.message_id
            names_by_id = {u.telegram_id: user_mention(u) for u in players if u}
        session.commit()
    finally:
        session.close()

    if game_type == 'cz_wheel':
        lines = []
        for i, uid in enumerate(ids):
            uname = names_by_id.get(uid, str(uid))
            if uid in scores:
                _pts, combo = wheel_score(scores[uid])
                if wheel_multi:
                    if finished:
                        mark = "🏆" if uid == wheel_winner else "❌"
                        lines.append(f"{i+1}️⃣ {uname} — امتیاز کل: {_pts} {mark}")
                    else:
                        lines.append(f"{i+1}️⃣ {uname} — امتیاز کل: {_pts}")
                elif uid in wheel_multipliers:
                    mult = wheel_multipliers[uid]
                    reward = wheel_wins.get(uid, 0)
                    if reward > 0:
                        lines.append(f"{i+1}️⃣ {uname} — امتیاز کل: {_pts} | ضریب {mult:g} 🎉 برد {reward:,} روب‌پوینت")
                    else:
                        lines.append(f"{i+1}️⃣ {uname} — امتیاز کل: {_pts} | ضریب {mult:g} ❌ بدون جایزه")
                else:
                    lines.append(f"{i+1}️⃣ {uname} — امتیاز کل: {_pts} ❌ باخت")
            else:
                lines.append(f"{i+1}️⃣ {uname} — ⏳ در انتظار چرخوندن")
        if wheel_multi:
            pot_txt = f"\n🏆 جایزه میز: {wheel_pot:,} روب‌پوینت" if wheel_pot > 0 else ""
            if not finished:
                text = (
                    f"🕹 {name}\n\n🎰 هرکس اسلات رو می‌چرخونه؛ بالاترین امتیاز تنها برنده‌ی میزه!{pot_txt}\n\n"
                    + "\n".join(lines) +
                    "\n\n🎰 نفرات بعدی: روی همین پیام ریپلای کن و ایموجی 🎰 رو بفرست."
                )
            else:
                wname = names_by_id.get(wheel_winner, str(wheel_winner))
                prize = f" و {wheel_pot:,} روب‌پوینت گرفت" if wheel_pot > 0 else ""
                tb = "\n\n🎲 امتیاز بالاترین‌ها برابر بود؛ برنده با قرعه‌کشی مشخص شد." if wheel_tiebreak else ""
                text = f"🕹 {name}\n\n" + "\n".join(lines) + tb + f"\n\n🏆 {wname} برنده شد{prize}! 🎉"
        elif not finished:
            text = (
                f"🕹 {name}\n\n🎰 اگه شانس بیاری جایزه می‌گیری؛ 7️⃣7️⃣7️⃣ یعنی جکپات کامل 🎉\n\n"
                + "\n".join(lines) +
                "\n\n🎰 برای چرخوندن: روی همین پیام ریپلای کن و ایموجی 🎰 رو بفرست."
            )
        else:
            text = f"🕹 {name}\n\n" + "\n".join(lines) + "\n\n🏁 بازی تموم شد."
        _clean, _ents = compose_copyable(text, ["🎰"])
        try:
            await context.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=_clean, entities=_ents)
        except Exception:
            pass
        return

    if game_type == 'cz_dice':
        pot_line = f"\n🏆 جایزه میز: {dice_pot:,} روب‌پوینت" if entry > 0 and len(ids) > 1 else ""
        if rule in DICE_RULE_LABELS:
            pot_line += f"\n🎲 قانون بازی (برای هر دو نفر): {DICE_RULE_LABELS[rule]}"
        lines = []
        for i, uid in enumerate(ids):
            uname = names_by_id.get(uid, str(uid))
            bet_label = '' if rule in DICE_RULE_LABELS else f" — {DICE_BET_LABELS.get(bets.get(str(uid)), '?')}"
            if uid in scores:
                lines.append(f"{i+1}️⃣ {uname}{bet_label} — عدد {scores[uid]} 🎲")
            else:
                lines.append(f"{i+1}️⃣ {uname}{bet_label} — ⏳ در انتظار پرتاب")
        emoji = RUBY_GAME_EMOJI.get(game_type)
        if not finished:
            text = (
                f"🕹 {name}\n\n🎮 بازی در جریانه!{pot_line}\n\n" + "\n".join(lines) +
                f"\n\nنفرات بعدی: روی همین پیام ریپلای کن و ایموجی {emoji} رو بفرست."
            )
        elif len(ids) == 1:
            uid = ids[0]
            if uid in dice_wins and dice_wins[uid] > 0:
                text = f"🕹 {name}\n\n" + "\n".join(lines) + f"\n\n🎉 برنده شدی و {dice_wins[uid]:,} روب‌پوینت گرفتی!"
            elif uid in dice_wins:
                text = f"🕹 {name}\n\n" + "\n".join(lines) + "\n\n🎉 شرطت درست بود!"
            else:
                text = f"🕹 {name}\n\n" + "\n".join(lines) + "\n\n❌ شرطت درست از آب درنیومد؛ باختی."
        elif tie:
            text = f"🕹 {name}\n\n" + "\n".join(lines) + "\n\n🤝 مساوی شد؛ مبلغ ورودی به هر دو برگشت داده شد."
        else:
            winner_uid = next(iter(dice_wins), None)
            wname = names_by_id.get(winner_uid, str(winner_uid))
            text = f"🕹 {name}\n\n" + "\n".join(lines) + f"\n\n🏆 {wname} برنده شد و {dice_wins[winner_uid]:,} روب‌پوینت گرفت! 🎉"
        _clean, _ents = compose_copyable(text, [emoji])
        try:
            await context.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=_clean, entities=_ents)
        except Exception:
            pass
        return

    pot_line = f"\n🏆 جایزه میز: {pot:,} روب‌پوینت" if entry > 0 else ""
    lines = []
    for i, uid in enumerate(ids):
        uname = names_by_id.get(uid, str(uid))
        if uid in scores:
            lines.append(f"{i+1}️⃣ {uname} — عدد {scores[uid]} 🎯")
        else:
            lines.append(f"{i+1}️⃣ {uname} — ⏳ در انتظار پرتاب")

    if not finished:
        emoji = RUBY_GAME_EMOJI.get(game_type)
        text = (
            f"🕹 {name}\n\n🎮 بازی در جریانه!{pot_line}\n\n" + "\n".join(lines) +
            f"\n\nنفرات بعدی: روی همین پیام ریپلای کن و ایموجی {emoji} رو بفرست."
        )
    else:
        if winners and pot > 0:
            share = pot // len(winners)
            wnames = [names_by_id.get(uid, str(uid)) for uid in winners]
            if len(winners) == 1:
                result_line = f"🏆 {wnames[0]} برنده شد و {share:,} روب‌پوینت گرفت! 🎉"
            else:
                result_line = f"🤝 مساوی شد بین {', '.join(wnames)}؛ هرکدوم {share:,} روب‌پوینت گرفتن."
        else:
            result_line = "🏁 بازی تموم شد."
        text = f"🕹 {name}\n\n" + "\n".join(lines) + f"\n\n{result_line}"

    _clean, _ents = compose_copyable(text, [RUBY_GAME_EMOJI.get(game_type)])
    try:
        await context.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=_clean, entities=_ents)
    except Exception:
        pass

async def game_command(update, context):
    await games_command(update, context)

# ---------- گردونه روزانه روبی ----------

async def wheel_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        if await guard_fox_sickness(update, context, session, user): return
        last = aware(user.wheel_last_spin_at)
        if last is not None:
            remaining = WHEEL_COOLDOWN - (now_utc() - last).total_seconds()
            if remaining > 0:
                await update.message.reply_text(
                    "🐾 حالا روب روب کن؛ برای گردونه هنوز زوده عزیزم🐾\n\n"
                    f"❄️ گردونه یخ زده! یخش باز می‌شه تا: {format_duration(remaining)} دیگر",
                    **reply_kwargs(update.message)
                )
                return

        reward = random.choice(WHEEL_REWARDS)
        user.wheel_last_spin_at = now_utc()
        user.wheel_last_reward = reward
        if reward > 0:
            user.fox_points = int(user.fox_points or 0) + reward
        session.commit()
        new_balance = int(user.fox_points or 0)
    except Exception:
        session.rollback()
        logger.exception("daily wheel failed")
        await update.message.reply_text("❌ گردونه فعلاً با مشکل روبه‌رو شد؛ دوباره تلاش کن.", **reply_kwargs(update.message))
        return
    finally:
        session.close()

    reward_text = "پوچ 😢" if reward == 0 else f"+{reward:,} روب پوینت 🪙"
    await update.message.reply_text(
        "🎡 گردونه روبی 🦊\n\n"
        f"🏆 برنده شدی: {reward_text}\n"
        f"💰 موجودی روب‌پوینت: {new_balance:,}\n\n"
        "⏱ گردونه بعدی: 24 ساعت دیگر",
        **reply_kwargs(update.message)
    )


# ---------- روباه ----------

def fox_keyboard(user_id, user_level, fox_level=None, fox_prestige_count=0):
    # تنظیمات نام و جنسیت مستقیماً در همان پنل روباه قرار دارند؛ پنل جداگانه ساخته نمی‌شود.
    rows=[[InlineKeyboardButton("🧲 برداشت روب پوینت ها",callback_data=f"fox:collect:{user_id}")]]
    lvl = max(1, min(FOX_MAX_LEVEL, int(fox_level or 1)))
    if lvl < FOX_MAX_LEVEL:
        rows.append([InlineKeyboardButton("⭐ ارتقای سطح روباه",callback_data=f"fox:upgrade:{user_id}")])
    rows.append([
        InlineKeyboardButton("✏️ تغییر نام", callback_data=f"fox:rename:{user_id}"),
        InlineKeyboardButton("⚧ تغییر جنسیت", callback_data=f"fox:gendermenu:{user_id}"),
    ])
    return InlineKeyboardMarkup(rows)

def fox_edit_menu_keyboard(user_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🐾 تغییر نام روبی",callback_data=f"fox:rename:{user_id}")],
        [InlineKeyboardButton("⚧ تغییر جنسیت",callback_data=f"fox:gendermenu:{user_id}")],
    ])

def fox_gender_pick_keyboard(user_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("♀️ زن",callback_data=f"fox:genderpick_female:{user_id}"),
        InlineKeyboardButton("♂️ مرد",callback_data=f"fox:genderpick_male:{user_id}"),
    ],[InlineKeyboardButton("🔙 بازگشت",callback_data=f"fox:renamemenu:{user_id}")]])

def fox_gender_confirm_keyboard(user_id, gender):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ بله",callback_data=f"fox:genderyes_{gender}:{user_id}"),
        InlineKeyboardButton("❌ خیر",callback_data=f"fox:genderno_{gender}:{user_id}"),
    ]])

def fox_rename_confirm_keyboard(user_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ بله",callback_data=f"fox:renameyes:{user_id}"),
        InlineKeyboardButton("❌ خیر",callback_data=f"fox:renameno:{user_id}"),
    ]])

def fox_gender_label(gender):
    return {"male":"مرد 👦","female":"زن 👧"}.get((gender or "").strip(), "نامشخص")


async def _safe_edit(message, text, markup=None):
    """ویرایش پیام پنل؛ خطای «message is not modified» نادیده گرفته می‌شود.
    اگر پنل عکس (اسکین VIP) داشته باشد، متن به‌صورت کپشن زیر عکس ویرایش می‌شود."""
    try:
        if getattr(message, 'photo', None):
            await message.edit_caption(caption=text[:1024], reply_markup=markup)
        else:
            await message.edit_text(text, reply_markup=markup)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            raise


async def _panel_edit(message, text, reply_markup=None):
    await _safe_edit(message, text, reply_markup)


async def fox_show_panel(message, user, note=None):
    """پنل اصلی روباه را در همان پیام (ویرایش درجا) نشان می‌دهد؛ note یک خط وضعیت زیر پنل است."""
    text = fox_profile_text(user) + (f"\n\n{note}" if note else "")
    await _safe_edit(message, text, fox_keyboard(user.telegram_id, user.level, user.fox_level, user.fox_prestige_count))


def fox_profile_text(user):
    lvl = max(1, min(FOX_MAX_LEVEL, int(user.fox_level or 1)))
    belly_cap = fox_belly_cap(user)
    storage_cap = fox_storage_capacity(lvl)
    storage = min(storage_cap, int(user.fox_storage or 0))
    produced_total = int(user.fox_total_earned or 0)
    rate = int(fox_production_per_second(lvl))
    rate += vip_rate_bonus(user)
    lines = [
        f"🦊 روباه {user.fox_name or 'مکار'}",
        "",
        f"💕 نام : {user.fox_name or 'مکار'}",
        f"⚧ جنسیت : {fox_gender_label(user.fox_gender)}",
        f"🍖 شکم : {int(user.fox_belly or 0)} / {belly_cap}",
        "",
        f"🌟 مقام : {fox_rank(lvl)}",
        f"⭐️ سطح : {lvl} / {FOX_MAX_LEVEL}",
        "",
        f"💰 روب پوینت های تولید شده : {produced_total:,} 🪙",
        f"💫 تولید روب پوینت در ثانیه : {rate:,} 🪙",
        f"📦 ظرفیت : {storage:,} / {storage_cap:,} 🪙",
    ]
    if storage >= storage_cap:
        lines += ["", "🔴 ظرفیت پره! تا برداشت نزنی روباه دوباره کار نمی‌کنه."]
    if int(user.fox_belly or 0) < 2:
        lines += ["", "😡 شکم روباه حداقل باید 2 غذا داشته باشه تا تولید کنه."]
    if lvl >= FOX_MAX_LEVEL:
        lines += ["", "🏆 روباه به آخرین سطح رسیده!"]
    else:
        lines += ["", f"⭐ هزینه ارتقای بعدی: {fox_upgrade_cost(lvl):,} روب‌پوینت"]
    return "\n".join(lines)


def settle_fox_hunger(user):
    """هر vip_hunger_interval(user) (پایه ۳۵ دقیقه؛ با اسکین آتشین ۴۰ دقیقه) یک واحد غذا از شکم روباه کم می‌شود؛
    این کار مدام و بدون توقف ادامه دارد (زیر صفر نمی‌رود)."""
    now = now_utc()
    if user.fox_last_hunger_at is None:
        user.fox_last_hunger_at = now
        return 0
    elapsed = max(0.0, (now - aware(user.fox_last_hunger_at)).total_seconds())
    interval = vip_hunger_interval(user)
    intervals = int(elapsed // interval)
    if intervals <= 0:
        return 0
    belly = max(0, int(user.fox_belly or 0))
    lost = min(belly, intervals)
    user.fox_belly = belly - lost
    # ساعت را فقط به اندازه‌ی بازه‌های کامل‌شده جلو می‌بریم (نه تا "now")
    # تا باقیمانده‌ی زمانِ ناقص برای بازه‌ی بعدی از دست نرود؛ حتی وقتی شکم
    # صفر است ساعت باید جلو برود، وگرنه با اولین غذا چند بازه‌ی قبلی یکجا کم می‌شود.
    user.fox_last_hunger_at = aware(user.fox_last_hunger_at) + timedelta(seconds=intervals * interval)
    return lost


def _fox_active_seconds(user, start, now):
    """چند ثانیه از بازه‌ی [start, now] شکم روباه حداقل ۲ واحد غذا داشته است.
    گرسنگی روی شبکه‌ی زمانی fox_last_hunger_at + k*۳۵دقیقه کم می‌شود؛ پس زمانی که شکم
    به زیر ۲ می‌رسد از قبل معلوم است و تولید تا همان لحظه حساب می‌شود."""
    belly = max(0, int(user.fox_belly or 0))
    if belly < 2:
        return 0.0
    hunger_at = aware(user.fox_last_hunger_at) or now
    starve_at = hunger_at + timedelta(seconds=(belly - 1) * vip_hunger_interval(user))
    end = min(now, starve_at)
    return max(0.0, (end - start).total_seconds())


def _fox_produce(user, now):
    level = max(1, min(FOX_MAX_LEVEL, int(user.fox_level or 1)))
    storage_cap = fox_storage_capacity(level)
    storage = max(0, int(user.fox_storage or 0))

    if user.fox_production_remainder is None or user.fox_production_remainder < 0:
        user.fox_production_remainder = 0.0

    # اگر ظرفیت پر است، هیچ زمان/تولید معوقی جمع نشود.
    if storage >= storage_cap:
        user.fox_last_production_at = now
        user.fox_production_remainder = 0.0
        return 0.0

    # اولین اجرای سیستم یا داده‌ی قدیمیِ بدون timestamp: از همین لحظه شروع کن.
    if user.fox_last_production_at is None:
        user.fox_last_production_at = now
        user.fox_production_remainder = 0.0
        return 0.0

    # شکم کمتر از 2 باشد، تولید متوقف است و زمان معوق جمع نمی‌شود.
    if (user.fox_belly or 0) < 2:
        user.fox_last_production_at = now
        user.fox_production_remainder = 0.0
        return 0.0

    start = aware(user.fox_last_production_at)
    # فقط مدتی حساب می‌شود که شکم واقعاً غذا داشته (قبل از کم شدن گرسنگی)
    elapsed = _fox_active_seconds(user, start, now)
    rate = fox_production_per_second(level)
    rate += vip_rate_bonus(user)

    room = max(0, storage_cap - storage)
    total = float(user.fox_production_remainder or 0.0) + elapsed * rate
    whole = min(room, int(total))

    if whole >= room:
        # مخزن همین الان پر شد؛ باقی‌مانده‌ی زمان عمداً دور ریخته می‌شود
        user.fox_production_remainder = 0.0
    else:
        user.fox_production_remainder = total - whole
    user.fox_last_production_at = now
    return float(max(0, whole))


def update_fox_production(user):
    """
    تولید امن روباه:
    - لول 1 تا 20: به‌ترتیب 1 تا 20 روب‌پوینت در ثانیه.
    - لول 21 تا 25 نیز دقیقاً 20 در ثانیه.
    - تولید هیچ‌وقت از فضای خالی مخزن بیشتر محاسبه نمی‌شود.
    - وقتی مخزن پر است، زمان تولید فریز می‌شود.
    - تولید ابتدا با شکمِ «قبل از گرسنگی» حساب می‌شود و بعد گرسنگی اعمال می‌شود؛
      (قبلاً برعکس بود و اگر کاربر چند ساعت سر نمی‌زد، شکم اول خالی می‌شد و کل
      مدتی که روباه سیر بود بدون تولید حساب می‌شد.)
    """
    now = now_utc()
    if user.fox_last_hunger_at is None:
        user.fox_last_hunger_at = now
    produced = _fox_produce(user, now)
    settle_fox_hunger(user)
    return produced

def settle_fox_production(user):
    """محاسبه تولید معوق روباه و ذخیره آن در انبار روباه تا سقف ظرفیت (جدا از موجودی قابل‌خرج کاربر)."""
    produced = update_fox_production(user)
    if produced <= 0:
        return 0
    cap = fox_storage_capacity(max(1, min(FOX_MAX_LEVEL, int(user.fox_level or 1))))
    current = int(user.fox_storage or 0)
    room = max(0, cap - current)
    add = min(room, int(produced))
    if add > 0:
        user.fox_storage = current + add
        user.fox_total_earned = int(user.fox_total_earned or 0) + add
    return add

def next_fox_point_seconds(user):
    if (user.fox_belly or 0) < 2:
        return 0
    rate = fox_production_per_second(max(1, min(FOX_MAX_LEVEL, int(user.fox_level or 1))))
    rate += vip_rate_bonus(user)
    if rate <= 0:
        return 0
    remainder = float(user.fox_production_remainder or 0.0)
    needed = max(0.0, 1.0 - remainder)
    return max(1, int(needed / rate))

async def restore_fox_panel(bot, chat_id, message_id, owner_id, delay=4):
    await asyncio.sleep(delay)
    session=get_session()
    try:
        user=session.get(User,owner_id)
        if not user or user.level<FOX_UNLOCK_LEVEL:return
        settle_fox_production(user);session.commit();text=fox_profile_text(user);markup=fox_keyboard(user.telegram_id,user.level,user.fox_level,user.fox_prestige_count)
    finally:session.close()
    try:await bot.edit_message_text(text=text,chat_id=chat_id,message_id=message_id,reply_markup=markup)
    except Exception as e:
        logger.debug("restore fox panel: %s",e)
        # پنل عکس‌دار (اسکین VIP) متن ندارد؛ به‌جاش کپشن برمی‌گردد.
        try:await bot.edit_message_caption(chat_id=chat_id,message_id=message_id,caption=text[:1024],reply_markup=markup)
        except Exception as e2:logger.debug("restore fox panel caption: %s",e2)


async def fox_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        if await guard_fox_sickness(update, context, session, user): return
        if user.level < FOX_UNLOCK_LEVEL:
            await update.message.reply_text(
                f"🔒 روباه در سطح {FOX_UNLOCK_LEVEL} باز می‌شود.\n"
                f"⭐ سطح فعلی تو: {user.level}", **reply_kwargs(update.message)
            )
            return
        settle_fox_production(user)
        session.commit()
        text = fox_profile_text(user)
        owner_level=user.level; owner_fox_level=user.fox_level; owner_prestige=user.fox_prestige_count
        _active_skins = vip_active_skins(user)
        skin_key = _active_skins[-1] if _active_skins else ''
        skin_gender = user.fox_gender if skin_key else ''
    finally:
        session.close()
    skin_path = vip_image_path(skin_key, skin_gender) if skin_key and skin_gender in ('male', 'female') else None
    markup = fox_keyboard(update.effective_user.id, owner_level, owner_fox_level, owner_prestige)
    if skin_path and os.path.exists(skin_path):
        try:
            with open(skin_path, "rb") as photo_file:
                await update.message.reply_photo(photo=InputFile(photo_file), caption=text, reply_markup=markup, **reply_kwargs(update.message))
            return
        except Exception as e:
            logger.warning("fox skin photo send failed for user %s: %s", update.effective_user.id, e)
    await update.message.reply_text(text, reply_markup=markup, **reply_kwargs(update.message))


async def fox_button(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if len(parts) != 3:
        return
    _, action, owner_s = parts
    owner_id = int(owner_s)
    if q.from_user.id != owner_id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.", show_alert=True)
        return
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, q.from_user)
        if user.level < FOX_UNLOCK_LEVEL:
            await q.answer("روباه از سطح 3 باز می‌شود.", show_alert=True)
            return
        settle_fox_production(user)
        if action == "collect":
            amount = int(user.fox_storage or 0)
            user.fox_points = int(user.fox_points or 0) + amount
            user.fox_storage = 0
            # برداشت = شروع یک چرخه‌ی کاملاً جدید؛ هیچ زمان قدیمی منتقل نمی‌شود.
            user.fox_last_production_at = now_utc()
            user.fox_production_remainder = 0.0
            session.commit()
            await q.answer()
            await _panel_edit(q.message, f"💰 {amount:,} روب‌پوینت برداشت شد و به موجودیت اضافه شد.")
            asyncio.create_task(restore_fox_panel(context.bot,q.message.chat_id,q.message.message_id,user.telegram_id,delay=5))
            return
        if action == "upgrade":
            lvl = max(1, min(FOX_MAX_LEVEL, int(user.fox_level or 1)))
            if lvl >= FOX_MAX_LEVEL:
                await q.answer("🏆 روباه به آخرین سطح (25) رسیده است.", show_alert=True)
            else:
                cost = fox_upgrade_cost(lvl)
                if user.fox_points < cost:
                    await q.answer(f"روب‌پوینت کافی نیست. {cost:,.0f} لازم داری.", show_alert=True)
                else:
                    user.fox_points -= cost
                    user.fox_level += 1
                    # با هر ارتقا یک جای غذا به ظرفیت شکم اضافه می‌شود؛ سقف 15 است.
                    user.fox_belly_capacity = fox_belly_capacity_for(user.fox_level)
                    user.fox_last_production_at = now_utc()
                    session.commit()
                    await q.answer(f"🦊 روباه رفت لول {user.fox_level}!", show_alert=True)
                    await _panel_edit(q.message, fox_profile_text(user) + f"\n\n🎉 روباه به لول {user.fox_level} رسید!\n🏅 مقام جدید: {fox_rank(user.fox_level)}")
                    asyncio.create_task(restore_fox_panel(context.bot,q.message.chat_id,q.message.message_id,user.telegram_id))
                    return
        elif action in ("resetask", "resetyes", "resetno"):
            await q.answer("ℹ️ روباه حالا حداکثر تا سطح 25 ارتقا پیدا می‌کنه و ریست چرخه‌ای نداره.", show_alert=True)
            await _panel_edit(q.message, fox_profile_text(user), reply_markup=fox_keyboard(user.telegram_id, user.level, user.fox_level, user.fox_prestige_count))
            return
        elif action == "hunt":
            await handle_hunt_request(q, session, user, context)
            return
        elif action == "fridge":
            if user.level < FRIDGE_UNLOCK_LEVEL:
                await q.answer(f"❄️ یخچال روبی در سطح {FRIDGE_UNLOCK_LEVEL} باز می‌شود.", show_alert=True)
                return
            items = settle_all_fridge_items(session, user.telegram_id)
            session.commit()
            await q.answer()
            await q.message.reply_text(fridge_text(user, items), reply_markup=fridge_keyboard(user, items))
            return
        elif action == "renamemenu":
            # سازگاری با دکمه‌های نسخه‌های قدیمی؛ تنظیمات اکنون در همان پنل هستند.
            await q.answer()
            await _panel_edit(q.message, fox_profile_text(user), reply_markup=fox_keyboard(user.telegram_id, user.level, user.fox_level, user.fox_prestige_count))
            return
        elif action == "rename":
            context.user_data["fox_rename"] = True
            context.user_data.pop("fox_rename_pending", None)
            context.user_data["fox_panel_ref"] = (q.message.chat_id, q.message.message_id)
            await q.answer()
            await _safe_edit(
                q.message,
                fox_profile_text(user) + "\n\n✏️ اسم جدید روباه را بفرست.\nحداکثر 16 کاراکتر.",
                InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"fox:renameno:{user.telegram_id}")]]),
            )
            return
        elif action == "renameyes":
            pending = context.user_data.pop("fox_rename_pending", None)
            if not pending:
                await q.answer("⛔ درخواستی برای تغییر نام پیدا نشد.", show_alert=True)
                return
            user.fox_name = pending
            session.commit()
            context.user_data.pop("fox_panel_ref", None)
            await q.answer("✅ اسم روباه تغییر کرد.")
            await fox_show_panel(q.message, user, f"✅ اسم روباه تغییر کرد به: 🦊 {pending}")
            return
        elif action == "renameno":
            context.user_data.pop("fox_rename_pending", None)
            context.user_data.pop("fox_rename", None)
            context.user_data.pop("fox_panel_ref", None)
            await q.answer("لغو شد.")
            await fox_show_panel(q.message, user, "❌ تغییر اسم لغو شد.")
            return
        elif action == "gendermenu":
            await q.answer()
            await _safe_edit(
                q.message,
                fox_profile_text(user) + "\n\n⚧ جنسیت روباه را انتخاب کن:",
                fox_gender_pick_keyboard(user.telegram_id),
            )
            return
        elif action in ("genderpick_male", "genderpick_female"):
            gender = "male" if action == "genderpick_male" else "female"
            await q.answer()
            await _safe_edit(
                q.message,
                fox_profile_text(user) + f"\n\n❓ آیا مطمئنی می‌خوای جنسیت روباه رو «{fox_gender_label(gender)}» کنی؟",
                fox_gender_confirm_keyboard(user.telegram_id, gender),
            )
            return
        elif action in ("genderyes_male", "genderyes_female"):
            gender = "male" if action == "genderyes_male" else "female"
            if active_marriage(session, user.telegram_id):
                await q.answer("💍 بعد از ازدواج تغییر جنسیت روباه ممنوع است.", show_alert=True); return
            user.fox_gender = gender
            session.commit()
            await q.answer("✅ جنسیت روباه تغییر کرد.")
            await fox_show_panel(q.message, user, f"✅ جنسیت روباه شد: {fox_gender_label(gender)}")
            return
        elif action in ("genderno_male", "genderno_female"):
            await q.answer("لغو شد.")
            await fox_show_panel(q.message, user, "❌ تغییر جنسیت لغو شد.")
            return
        session.commit()
    finally:
        session.close()
    await q.answer()

# ---------- شکار ----------

def hunt_result_keyboard(hunt_id, user_id, has_baby):
    rows = [
        [InlineKeyboardButton("🦊 دادن به روباه", callback_data=f"hunt:feed:{hunt_id}:{user_id}"), InlineKeyboardButton("💰 فروختن", callback_data=f"hunt:sell:{hunt_id}:{user_id}")],
    ]
    if has_baby:
        rows.append([InlineKeyboardButton("دادن به نینی🍼", callback_data=f"hunt:baby:{hunt_id}:{user_id}")])
    rows.append([InlineKeyboardButton("❄️ انداختن در یخچال روبی", callback_data=f"hunt:fridge:{hunt_id}:{user_id}")])
    return InlineKeyboardMarkup(rows)


def user_has_baby(session, uid):
    m = active_marriage(session, uid)
    return bool(m and m.baby_id)


async def handle_hunt_request(q, session, user, context):
    remaining = seconds_left(user.last_hunt_at, HUNT_COOLDOWN)
    if remaining:
        await q.answer(f"🌨 کولاکه! {format_duration(remaining)} دیگه هوا صاف می‌شه و می‌تونی بری شکار.", show_alert=True)
        return
    emoji = random.choice(list(HUNT_ITEMS.keys()))
    item = HUNT_ITEMS[emoji]
    weight = round(random.uniform(item["weight_min"], item["weight_max"]), 2)
    hunt = FoxHunt(user_id=user.telegram_id, emoji=emoji, item_name=item["name"], nutrition=item["nutrition"], sell_value=item["sell"], status="pending", weight=weight)
    user.last_hunt_at = now_utc()
    user.hunt_count=(user.hunt_count or 0)+1
    session.add(hunt)
    chat = q.message.chat if q.message else None
    if chat: bump_city_stat(session, chat.id, chat.title, city_hunt_total=1)
    session.commit()
    kb = hunt_result_keyboard(hunt.id, user.telegram_id, user_has_baby(session, user.telegram_id))
    await q.answer()
    emoji_msg = await q.message.reply_text(emoji)
    await asyncio.sleep(3)
    await emoji_msg.reply_text(
        f"🎯 شما {item['name']} را شکار کردید!\n🍖 ارزش غذایی: {item['nutrition']}\n💰 ارزش فروش: {item['sell']:,} روب‌پوینت\n\nچه کار خواهید کرد؟\n⏱ 120 ثانیه فرصت تصمیم‌گیری دارید وگرنه شکار می‌پره.",
        reply_markup=kb
    )
    if chat: await maybe_level_up_city(context, chat.id)


async def hunt_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        if await guard_fox_sickness(update, context, session, user): return
        if user.level < 2:
            await update.message.reply_text("🔒 شکار از سطح 2 باز می‌شود.", **reply_kwargs(update.message))
            return
        remaining = seconds_left(user.last_hunt_at, HUNT_COOLDOWN)
        if remaining:
            kb = None
            if int(user.ratkiller_count or 0) > 0:
                kb = InlineKeyboardMarkup([[InlineKeyboardButton(
                    "استفاده از مرگِ موش🕸", callback_data=f"ratkiller:use:{user.telegram_id}"
                )]])
            await update.message.reply_text(
                f"🌨 جنگل رو کولاک گرفته! {format_duration(remaining)} دیگه هوا صاف می‌شه و می‌تونی بری شکار.",
                reply_markup=kb, **reply_kwargs(update.message)
            )
            return
        # اینجا همان منطق دکمه شکار، اما با پیام واقعیِ ریپلای‌شده اجرا می‌شود.
        emoji = random.choice(list(HUNT_ITEMS.keys()))
        item = HUNT_ITEMS[emoji]
        weight = round(random.uniform(item["weight_min"], item["weight_max"]), 2)
        hunt = FoxHunt(user_id=user.telegram_id, emoji=emoji, item_name=item["name"], nutrition=item["nutrition"], sell_value=item["sell"], status="pending", weight=weight)
        user.last_hunt_at = now_utc()
        user.hunt_count = (user.hunt_count or 0) + 1
        session.add(hunt)
        chat = update.effective_chat
        if chat: bump_city_stat(session, chat.id, chat.title, city_hunt_total=1)
        session.commit()
        kb = hunt_result_keyboard(hunt.id, user.telegram_id, user_has_baby(session, user.telegram_id))
        emoji_msg = await update.message.reply_text(emoji, **reply_kwargs(update.message))
        await asyncio.sleep(3)
        await emoji_msg.reply_text(
            f"🎯 شما {item['name']} را شکار کردید!\n🍖 ارزش غذایی: {item['nutrition']}\n💰 ارزش فروش: {item['sell']:,} روب‌پوینت\n\nچه کار خواهید کرد؟\n⏱ 120 ثانیه فرصت تصمیم‌گیری دارید وگرنه شکار می‌پره.",
            reply_markup=kb
        )
    finally:
        session.close()
    if update.effective_chat: await maybe_level_up_city(context, update.effective_chat.id)


async def ratkiller_use_button(update, context):
    """دکمه‌ی «استفاده از مرگِ موش🕸» که زیر پیام «شکار بعدی ... دیگر» می‌آید:
    وقتی شکار هنوز روی کول‌داون است، با مصرف یک مرگ موش خریداری‌شده، درجا فقط یک موش🐭 شکار می‌کند."""
    q = update.callback_query
    parts = q.data.split(":")
    if len(parts) != 3:
        return
    owner_id = int(parts[2])
    if q.from_user.id != owner_id:
        await q.answer("⛔ این دکمه برای کاربر دیگری است.", show_alert=True); return
    session = get_session()
    try:
        user = session.get(User, owner_id)
        if not user or int(user.ratkiller_count or 0) <= 0:
            await q.answer("🪤 مرگ موشی نداری؛ اول از مارکت روبی بخر.", show_alert=True); return
        emoji = "🐭"
        item = HUNT_ITEMS[emoji]
        weight = round(random.uniform(item["weight_min"], item["weight_max"]), 2)
        hunt = FoxHunt(user_id=user.telegram_id, emoji=emoji, item_name=item["name"], nutrition=item["nutrition"], sell_value=item["sell"], status="pending", weight=weight)
        user.ratkiller_count -= 1
        user.hunt_count = (user.hunt_count or 0) + 1
        session.add(hunt)
        chat = update.effective_chat
        if chat: bump_city_stat(session, chat.id, chat.title, city_hunt_total=1)
        session.commit()
        kb = hunt_result_keyboard(hunt.id, user.telegram_id, user_has_baby(session, user.telegram_id))
    finally:
        session.close()
    await q.answer("🪤 مرگ موش استفاده شد!")
    try:
        await q.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await q.message.reply_text(
        f"🪤 با مرگ موش درجا شکار کردی!\n\n🎯 شما {item['name']} را شکار کردید!\n🍖 ارزش غذایی: {item['nutrition']}\n💰 ارزش فروش: {item['sell']:,} روب‌پوینت\n\nچه کار خواهید کرد؟\n⏱ 120 ثانیه فرصت تصمیم‌گیری دارید وگرنه شکار می‌پره.",
        reply_markup=kb
    )
    if update.effective_chat: await maybe_level_up_city(context, update.effective_chat.id)


async def hunt_button(update, context):
    q = update.callback_query
    try:
        _, action, hid_s, owner_s = q.data.split(":")
        hid, owner_id = int(hid_s), int(owner_s)
    except Exception:
        return
    if q.from_user.id != owner_id:
        await q.answer("⛔ این شکار برای کاربر دیگری است.", show_alert=True)
        return
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        hunt = session.get(FoxHunt, hid)
        user = session.get(User, owner_id)
        if not hunt or not user or hunt.status != "pending":
            await q.answer("این شکار دیگر فعال نیست.", show_alert=True)
            return
        if (now_utc() - aware(hunt.created_at)).total_seconds() > HUNT_DECISION_TIMEOUT:
            hunt.status = "expired"
            session.commit()
            await q.answer("⏰ فرصت تصمیم‌گیری تمام شد؛ شکار پرید!", show_alert=True)
            return
        settle_fox_production(user)
        if action == "feed":
            cap = fox_belly_cap(user)
            if int(hunt.nutrition or 0) > cap:
                # هر لول روباه ۱ جای غذا به شکمش اضافه می‌کنه؛ این شکار برای شکم فعلی روباه خیلی بزرگه.
                cur_lvl = int(user.fox_level or 1)
                need_lvl = cur_lvl + (int(hunt.nutrition or 0) - cap)
                await q.answer(
                    f"🦊 این شکار برای روباه لول {need_lvl} میاد! روباهت هنوز لول {cur_lvl}ـه و نمی‌تونه بخوردش.\n\n💸 شکار رو بفروش.",
                    show_alert=True)
                return
            old = user.fox_belly
            user.fox_belly = min(cap, user.fox_belly + hunt.nutrition)
            hunt.status = "fed"
            session.commit()
            await q.answer("🦊 شکار به روباه داده شد!")
            await q.message.edit_text(
                f"🦊 {hunt.emoji} {hunt.item_name} به روباه داده شد.\n"
                f"🍖 شکم روباه: {old}/{cap} → {user.fox_belly}/{cap}\n\n"
                f"⚡ تولید روب‌پوینت وقتی شکم حداقل ۲ واحد غذا داشته باشد فعال است."
            )
        elif action == "sell":
            user.fox_points += hunt.sell_value
            hunt.status = "sold"
            session.commit()
            await q.answer("💰 فروخته شد!")
            await q.message.edit_text(f"💰 {hunt.emoji} {hunt.item_name} فروخته شد و {hunt.sell_value:,} روب پوینت گرفتی.\n🪙 موجودی روب‌پوینت: {int(user.fox_points):,}")
        elif action == "baby":
            m = active_marriage(session, user.telegram_id)
            baby = session.get(RubyBaby, m.baby_id) if (m and m.baby_id) else None
            if not baby:
                await q.answer("🍼 نینی‌ای برای دادن این شکار وجود ندارد.", show_alert=True)
                return
            baby_settle(session, baby)
            cap = int(baby.belly_capacity or 1)
            before = int(baby.belly or 0)
            baby.belly = min(cap, before + int(hunt.nutrition or 0))
            hunt.status = "babyfed"
            session.commit()
            await q.answer("🍼 شکار به نینی داده شد!")
            await q.message.edit_text(
                f"🍼 {hunt.emoji} {hunt.item_name} به نینی داده شد.\n"
                f"🍖 شکم نینی: {before}/{cap} → {baby.belly}/{cap}"
            )
        elif action == "fridge":
            if user.level < FRIDGE_UNLOCK_LEVEL:
                await q.answer(f"❄️ یخچال روبی در سطح {FRIDGE_UNLOCK_LEVEL} باز می‌شود.", show_alert=True)
                return
            cap = vip_fridge_capacity(user)
            current_count = session.query(FoxHunt).filter(FoxHunt.user_id == user.telegram_id, FoxHunt.status == "fridge").count()
            if current_count >= cap:
                await q.answer(f"❄️ یخچال پر است! ({current_count}/{cap}) اول یه چیزی رو بفروش یا بخور.", show_alert=True)
                return
            hunt.status = "fridge"
            hunt.cooked = 0
            hunt.cooking_started_at = None
            session.commit()
            await q.answer("❄️ داخل یخچال روبی قرار گرفت!")
            await q.message.edit_text(f"❄️ {hunt.emoji} {hunt.item_name} داخل یخچال روبی ذخیره شد. ({current_count + 1}/{cap})")
    finally:
        session.close()

# ---------- یخچال روبی ----------

FRIDGE_SEPARATOR = "〰️〰️〰️〰️〰️〰️〰️"


def settle_fridge_item(hunt):
    """اگر آیتمی در حال پخت بوده و زمانش تموم شده، ارزش غذایی و ارزش فروشش دو برابر می‌شود."""
    if hunt.status == "fridge" and not hunt.cooked and hunt.cooking_started_at:
        duration = fridge_cook_seconds(hunt.nutrition)
        if (now_utc() - aware(hunt.cooking_started_at)).total_seconds() >= duration:
            hunt.nutrition = int(hunt.nutrition) * 2
            hunt.sell_value = int(hunt.sell_value) * 2
            hunt.cooked = 1
            hunt.cooking_started_at = None
    return hunt


def settle_all_fridge_items(session, user_id):
    items = session.query(FoxHunt).filter(FoxHunt.user_id == user_id, FoxHunt.status == "fridge").order_by(FoxHunt.id.desc()).all()
    for it in items:
        settle_fridge_item(it)
    return items


def fridge_cook_remaining(hunt):
    if hunt.status == "fridge" and not hunt.cooked and hunt.cooking_started_at:
        duration = fridge_cook_seconds(hunt.nutrition)
        left = duration - (now_utc() - aware(hunt.cooking_started_at)).total_seconds()
        return max(0, int(left))
    return 0


def fridge_item_block(hunt):
    item = HUNT_ITEMS.get(hunt.emoji, {})
    rarity = item.get("rarity", "معمولی")
    rarity_emoji = item.get("rarity_emoji", "⚪️")
    if hunt.cooked:
        state = "پخته"
    elif hunt.cooking_started_at:
        state = "در حال پخت"
    else:
        state = "خام"
    weight = hunt.weight if hunt.weight is not None else 0.0
    lines = [
        f"{hunt.emoji} {hunt.item_name} | {rarity} {rarity_emoji} | ({state})",
        f"┘─ ⚖️ وزن : {weight:g} کیلو",
        f"┘─ 💰 ارزش : {hunt.sell_value:,} 🪙",
        f"┘─ 🍖 ارزش غذایی : {hunt.nutrition}",
    ]
    if state == "در حال پخت":
        lines.append(f"┘─ 🔥 باقی‌مانده تا پخت : {format_duration(fridge_cook_remaining(hunt))}")
    return "\n".join(lines)


def fridge_text(user, items):
    level = max(1, min(FRIDGE_MAX_LEVEL, int(user.fridge_level or 1)))
    cap = vip_fridge_capacity(user, level)
    egg_session = get_session()
    try:
        egg_count = egg_session.query(RubyEgg).filter(RubyEgg.user_id == user.telegram_id).count()
    finally:
        egg_session.close()
    lines = [
        f"❄️ یخچال روبی {user_mention(user)}",
        "",
        f"⭐️ سطح یخچال : {level} / {FRIDGE_MAX_LEVEL}",
        "",
        f"🧊 ظرفیت یخچال : {len(items) + egg_count} / {cap}",
        f"🥚 تخم مرغ : {egg_count:,}",
        "",
        FRIDGE_SEPARATOR,
    ]
    if not items:
        lines += ["", "یخچال فعلاً خالی است.", "", FRIDGE_SEPARATOR]
    else:
        for hunt in items:
            lines += ["", fridge_item_block(hunt), "", FRIDGE_SEPARATOR]
    lines += ["", f"🥚 تخم مرغ‌ها: {egg_count:,} عدد | خام: ۵ ارزش غذایی | پخته: ۱۱ | پخت: ۵ دقیقه", ""]
    if level >= FRIDGE_MAX_LEVEL:
        lines += ["", "✨ یخچال در آخرین سطح ممکن میباشد."]
    else:
        cost = fridge_upgrade_cost(level)
        cost_text = "رایگان 🎁" if cost == 0 else f"{cost:,} روب‌پوینت"
        lines += ["", f"⭐ ارتقای بعدی یخچال : {cost_text} (+۱ جای جدید)"]
    return "\n".join(lines)


def fridge_keyboard(user, items):
    owner_id = user.telegram_id
    rows, row = [], []
    for idx, hunt in enumerate(items, start=1):
        row.append(InlineKeyboardButton(str(idx), callback_data=f"fridge:item:{hunt.id}:{owner_id}"))
        if len(row) == 5:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    level = max(1, min(FRIDGE_MAX_LEVEL, int(user.fridge_level or 1)))
    egg_session = get_session()
    try:
        egg_count = egg_session.query(RubyEgg).filter(RubyEgg.user_id == owner_id).count()
    finally:
        egg_session.close()
    if egg_count:
        rows.append([InlineKeyboardButton(f"🥚 تخم مرغ‌ها ({egg_count:,})", callback_data=f"rubyegg:list:0:{owner_id}")])
    if level < FRIDGE_MAX_LEVEL:
        cost = fridge_upgrade_cost(level)
        cost_label = "رایگان 🎁" if cost == 0 else f"{cost:,} روب‌پوینت"
        rows.append([InlineKeyboardButton(f"⭐ ارتقای یخچال ({cost_label})", callback_data=f"fridge:upgrade:0:{owner_id}")])
    return InlineKeyboardMarkup(rows) if rows else None


def fridge_item_keyboard(hunt, owner_id):
    rows = []
    if hunt.cooked:
        rows.append([
            InlineKeyboardButton("🦊 دادن به روباه", callback_data=f"fridge:feed:{hunt.id}:{owner_id}"),
            InlineKeyboardButton("💰 فروختن", callback_data=f"fridge:sell:{hunt.id}:{owner_id}"),
        ])
    elif hunt.cooking_started_at:
        rows.append([InlineKeyboardButton("🔄 بررسی وضعیت پخت", callback_data=f"fridge:item:{hunt.id}:{owner_id}")])
    else:
        rows.append([
            InlineKeyboardButton("🔥 پختن", callback_data=f"fridge:cook:{hunt.id}:{owner_id}"),
        ])
        rows.append([
            InlineKeyboardButton("🦊 دادن به روباه", callback_data=f"fridge:feed:{hunt.id}:{owner_id}"),
            InlineKeyboardButton("💰 فروختن", callback_data=f"fridge:sell:{hunt.id}:{owner_id}"),
        ])
    rows.append([InlineKeyboardButton("🔙 بازگشت به یخچال", callback_data=f"fridge:view:0:{owner_id}")])
    return InlineKeyboardMarkup(rows)


async def fridge_button(update, context):
    q = update.callback_query
    try:
        _, action, arg1_s, owner_s = q.data.split(":")
        arg1, owner_id = int(arg1_s), int(owner_s)
    except Exception:
        return
    if q.from_user.id != owner_id:
        await q.answer("⛔ این یخچال برای کاربر دیگری است.", show_alert=True)
        return
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = session.get(User, owner_id)
        if not user:
            await q.answer("کاربر پیدا نشد.", show_alert=True)
            return
        if user.level < FRIDGE_UNLOCK_LEVEL:
            await q.answer(f"❄️ یخچال روبی در سطح {FRIDGE_UNLOCK_LEVEL} باز می‌شود.", show_alert=True)
            return
        if action == "view":
            items = settle_all_fridge_items(session, user.telegram_id)
            session.commit()
            await q.answer()
            await q.message.edit_text(fridge_text(user, items), reply_markup=fridge_keyboard(user, items))
            return
        if action == "upgrade":
            level = max(1, min(FRIDGE_MAX_LEVEL, int(user.fridge_level or 1)))
            if level >= FRIDGE_MAX_LEVEL:
                await q.answer("✨ یخچال به آخرین سطح رسیده است.", show_alert=True)
                return
            cost = fridge_upgrade_cost(level)
            if cost and (user.fox_points or 0) < cost:
                await q.answer(f"روب‌پوینت کافی نیست. {cost:,} روب‌پوینت لازم داری.", show_alert=True)
                return
            if cost:
                user.fox_points -= cost
            user.fridge_level = level + 1
            session.commit()
            items = settle_all_fridge_items(session, user.telegram_id)
            session.commit()
            await q.answer(f"❄️ یخچال ارتقا پیدا کرد! سطح {user.fridge_level}", show_alert=True)
            await q.message.edit_text(fridge_text(user, items), reply_markup=fridge_keyboard(user, items))
            return
        # از اینجا به بعد، اکشن‌ها مربوط به یک آیتم مشخص داخل یخچال هستند.
        hunt = session.get(FoxHunt, arg1)
        if not hunt or hunt.user_id != owner_id or hunt.status != "fridge":
            await q.answer("این آیتم دیگر در یخچال نیست.", show_alert=True)
            return
        settle_fridge_item(hunt)
        if action == "item":
            session.commit()
            await q.answer()
            await q.message.edit_text(fridge_item_block(hunt), reply_markup=fridge_item_keyboard(hunt, owner_id))
            return
        if action == "cook":
            if hunt.cooked:
                await q.answer("🍖 این آیتم قبلاً پخته شده.", show_alert=True)
            elif hunt.cooking_started_at:
                remaining = fridge_cook_remaining(hunt)
                await q.answer(f"🔥 کنار شومینه در حال پخته. {format_duration(remaining)} مانده.", show_alert=True)
            else:
                hunt.cooking_started_at = now_utc()
                session.commit()
                duration = fridge_cook_seconds(hunt.nutrition)
                await q.answer(f"🔥 پخت شروع شد! {format_duration(duration)} طول می‌کشد.", show_alert=True)
            await q.message.edit_text(fridge_item_block(hunt), reply_markup=fridge_item_keyboard(hunt, owner_id))
            return
        if action == "sell":
            sold_value = hunt.sell_value
            sold_name = f"{hunt.emoji} {hunt.item_name}"
            user.fox_points = (user.fox_points or 0) + sold_value
            hunt.status = "sold"
            hunt.cooking_started_at = None
            session.commit()
            items = settle_all_fridge_items(session, user.telegram_id)
            session.commit()
            await q.answer("💰 فروخته شد!")
            await q.message.edit_text(
                f"💰 {sold_name} فروخته شد و {sold_value:,} روب‌پوینت گرفتی.\n"
                f"🪙 موجودی روب‌پوینت: {int(user.fox_points):,}\n\n" + fridge_text(user, items),
                reply_markup=fridge_keyboard(user, items)
            )
            return
        if action == "feed":
            settle_fox_production(user)
            fed_name = f"{hunt.emoji} {hunt.item_name}"
            old = user.fox_belly
            cap = fox_belly_cap(user)
            user.fox_belly = min(cap, user.fox_belly + hunt.nutrition)
            hunt.status = "fed"
            hunt.cooking_started_at = None
            session.commit()
            items = settle_all_fridge_items(session, user.telegram_id)
            session.commit()
            await q.answer("🦊 شکار به روباه داده شد!")
            await q.message.edit_text(
                f"🦊 {fed_name} به روباه داده شد.\n"
                f"🍖 شکم روباه: {old}/{cap} → {user.fox_belly}/{cap}\n\n" + fridge_text(user, items),
                reply_markup=fridge_keyboard(user, items)
            )
            return
    finally:
        session.close()
    await q.answer()


# ---------- تخم مرغ مارکت / یخچال ----------
RUBY_EGG_COOK_SECONDS = 5 * 60

def ruby_egg_remaining(egg):
    if egg.cooked or not egg.cooking_started_at:
        return 0
    return max(0, int(RUBY_EGG_COOK_SECONDS - (now_utc() - aware(egg.cooking_started_at)).total_seconds()))

def settle_ruby_egg(egg):
    if not egg.cooked and egg.cooking_started_at and ruby_egg_remaining(egg) <= 0:
        egg.cooked = 1
        egg.cooking_started_at = None
    return egg

def ruby_egg_label(egg):
    settle_ruby_egg(egg)
    if egg.cooked:
        return "پخته 🍳"
    if egg.cooking_started_at:
        return f"در حال پخت 🔥 ({format_duration(ruby_egg_remaining(egg))})"
    return "خام 🥚"

def ruby_eggs_keyboard(eggs, user_id):
    rows=[]
    for egg in eggs:
        settle_ruby_egg(egg)
        rows.append([InlineKeyboardButton(
            f"#{egg.id} {ruby_egg_label(egg)}",
            callback_data=f"rubyegg:item:{egg.id}:{user_id}"
        )])
    rows.append([InlineKeyboardButton("🔙 بازگشت به یخچال", callback_data=f"rubyegg:back:0:{user_id}")])
    return InlineKeyboardMarkup(rows)

async def ruby_egg_button(update, context):
    q=update.callback_query
    try:
        _,action,arg_s,user_s=q.data.split(":")
        arg=int(arg_s); user_id=int(user_s)
    except Exception:
        return
    if q.from_user.id != user_id:
        await q.answer("⛔ این یخچال برای کاربر دیگری است.",show_alert=True); return
    session=get_session()
    try:
        user=session.get(User,user_id)
        if not user:
            await q.answer("❌ کاربر پیدا نشد.",show_alert=True); return
        if action=="back":
            items=settle_all_fridge_items(session,user_id)
            session.commit()
            eggs=session.query(RubyEgg).filter(RubyEgg.user_id==user_id).order_by(RubyEgg.id.asc()).all()
            for egg in eggs: settle_ruby_egg(egg)
            session.commit()
            await q.answer()
            await q.message.edit_text(fridge_text(user,items),reply_markup=fridge_keyboard(user,items))
            return
        if action=="list":
            # دکمه‌ی «🥚 تخم مرغ‌ها» آرگومان 0 می‌فرستد (تخم مرغ مشخصی ندارد)؛
            # پس باید قبل از جست‌وجوی یک تخم مرغ خاص رسیدگی شود.
            eggs=session.query(RubyEgg).filter(RubyEgg.user_id==user_id).order_by(RubyEgg.id.asc()).all()
            for e in eggs: settle_ruby_egg(e)
            session.commit()
            await q.answer()
            await q.message.edit_text(
                f"🥚 تخم مرغ‌های یخچال\n\n🧮 تعداد : {len(eggs):,}\n🚫 تخم‌مرغ خام و پخته قابل فروش نیست.",
                reply_markup=ruby_eggs_keyboard(eggs,user_id)
            )
            return
        egg=session.get(RubyEgg,arg)
        if not egg or egg.user_id!=user_id:
            await q.answer("❌ این تخم‌مرغ پیدا نشد.",show_alert=True); return
        settle_ruby_egg(egg)
        if action=="item":
            state=ruby_egg_label(egg)
            text=(f"🥚 تخم مرغ #{egg.id}\n\n"
                  f"📌 وضعیت : {state}\n"
                  f"🍖 ارزش غذایی : {11 if egg.cooked else 5}\n"
                  "🚫 فروش این تخم‌مرغ ممکن نیست.")
            rows=[]
            if not egg.cooked and not egg.cooking_started_at:
                rows.append([InlineKeyboardButton("🔥 پختن (۵ دقیقه)",callback_data=f"rubyegg:cook:{egg.id}:{user_id}")])
            if egg.cooking_started_at:
                rows.append([InlineKeyboardButton("🔄 بررسی پخت",callback_data=f"rubyegg:item:{egg.id}:{user_id}")])
            rows.append([InlineKeyboardButton("🦊 دادن به روباه",callback_data=f"rubyegg:feed:{egg.id}:{user_id}")])
            rows.append([InlineKeyboardButton("🔙 تخم مرغ‌ها",callback_data=f"rubyegg:list:0:{user_id}")])
            session.commit()
            await q.answer()
            await q.message.edit_text(text,reply_markup=InlineKeyboardMarkup(rows))
            return
        if action=="cook":
            if egg.cooked:
                await q.answer("🍳 این تخم‌مرغ قبلاً پخته شده.",show_alert=True); return
            if egg.cooking_started_at:
                await q.answer(f"🔥 در حال پخت است؛ {format_duration(ruby_egg_remaining(egg))} مانده.",show_alert=True); return
            egg.cooking_started_at=now_utc()
            session.commit()
            await q.answer("🔥 پخت تخم‌مرغ شروع شد؛ ۵ دقیقه زمان می‌برد.",show_alert=True)
            await q.message.edit_text(
                f"🥚 تخم مرغ #{egg.id}\n\n🔥 پخت شروع شد.\n⏳ زمان پخت: ۵ دقیقه\n🍖 ارزش غذایی بعد از پخت: ۱۱",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 بررسی پخت",callback_data=f"rubyegg:item:{egg.id}:{user_id}")],
                    [InlineKeyboardButton("🔙 تخم مرغ‌ها",callback_data=f"rubyegg:list:0:{user_id}")]
                ])
            )
            return
        if action=="feed":
            settle_fox_production(user)
            if user.fox_belly >= fox_belly_cap(user):
                await q.answer("🦊 شکم روباه پر است.",show_alert=True); return
            nutrition=11 if egg.cooked else 5
            old=user.fox_belly
            cap=fox_belly_cap(user)
            user.fox_belly=min(cap,old+nutrition)
            session.delete(egg)
            session.commit()
            await q.answer("🦊 تخم‌مرغ به روباه داده شد!")
            await q.message.edit_text(
                f"🦊 تخم‌مرغ {'پخته' if nutrition==11 else 'خام'} به روباه داده شد.\n"
                f"🍖 شکم روباه: {old}/{cap} → {user.fox_belly}/{cap}\n\n"
                "🚫 تخم‌مرغ قابل فروش نیست.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 یخچال",callback_data=f"rubyegg:back:0:{user_id}")]])
            )
            return
    finally:
        session.close()
    await q.answer()

# ---------- جمع‌آوری روب‌پوینت ----------

FOX_CLAIM_ALIASES={"روب روب","هور هور","عو عو","روب روب!","هور هور!","عو عو!"}

async def collect_fox_points(update,context):
    if not await require_membership(update,context):return
    session=get_session()
    chat=update.effective_chat
    try:
        user=get_or_create_user(session,update.effective_user)
        if await guard_fox_sickness(update, context, session, user): return
        if user.level<1:
            await update.message.reply_text("🔒 دریافت روب‌پوینت از سطح 1 باز می‌شود.",**reply_kwargs(update.message));return
        claim_cooldown = city_claim_cooldown(session, chat.id if chat else None)
        left=seconds_left(user.last_fox_claim_at,claim_cooldown)
        if left:
            await update.message.reply_text(f"❄️☃️ روباهت زیر برف گیر کرده! {format_duration(left)} دیگه برفا رو کنار می‌زنه و می‌تونی دوباره «روب روب» کنی.",**reply_kwargs(update.message));return
        earned=random.randint(CLAIM_POINTS_MIN,CLAIM_POINTS_MAX)
        old_level=user.level
        user.fox_points+=earned;user.fox_total_earned+=earned;user.fox_claim_count=(user.fox_claim_count or 0)+1;user.last_fox_claim_at=now_utc()
        user.level=user_level_from_roobrub(user.fox_claim_count)
        rewards=apply_level_rewards(session,user,old_level,user.level)
        if chat: bump_city_stat(session, chat.id, chat.title, city_claim_total=1)
        session.commit()
        text=f"🎁 از زیر برف +{earned:,} روب‌پوینت دریافت کردی!\n💰 موجودی روب‌پوینت: {user.fox_points:,}\n🐾 روب روب‌ها: {user.fox_claim_count:,}\n☃️ روب روب بعدی: {format_duration(claim_cooldown)} دیگه"
        if user.level>old_level: text += "\n\n"+level_up_message(old_level,user.level,rewards)
        await update.message.reply_text(text,**reply_kwargs(update.message))
    finally:session.close()
    if chat: await maybe_level_up_city(context, chat.id)

# ---------- تغییر نام روباه ----------

async def handle_bank_text(update, context):
    action=context.user_data.get('bank_action')
    if not action: return False
    context.user_data.pop('bank_action',None)
    if not await require_membership(update,context): return True
    ref=context.user_data.get('bank_panel_ref')
    back_kb=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت',callback_data=f'bank:back:{update.effective_user.id}')]])
    async def show(text, kb=None):
        # همه‌ی مراحل (مبلغ، تأیید، خطا) توی همون پنل بانک ویرایش می‌شن؛ اگه پنل در دسترس نبود پیام تازه می‌ره.
        if ref:
            try:
                await context.bot.edit_message_text(chat_id=ref[0],message_id=ref[1],text=text,reply_markup=kb)
                return
            except BadRequest as e:
                if 'not modified' in str(e).lower(): return
                logger.warning('bank panel edit failed: %s',e)
            except Exception as e:
                logger.warning('bank panel edit failed: %s',e)
        await update.message.reply_text(text,reply_markup=kb,**reply_kwargs(update.message))
    async def retry(text):
        context.user_data['bank_action']=action
        await show(text,back_kb)
    err=None
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user); account=session.query(BankAccount).filter(BankAccount.user_id==user.telegram_id).first()
        if not account: await show('ابتدا بانک روبی را افتتاح کن.'); return True
        if action=='deposit':
            amount=parse_amount(update.message.text)
            if amount<=0 or user.fox_points<amount:
                await retry('❌ روب‌پوینت کافی نیست.\n\n➕ مبلغ واریز را دوباره بفرست.'); return True
            # مرحله‌ی تایید: تا «بله» نزنه چیزی واریز نمی‌شود
            context.user_data['pending_bank_deposit']=amount
            kb=InlineKeyboardMarkup([[
                InlineKeyboardButton('✅ بله',callback_data=f'bankdep:yes:{user.telegram_id}'),
                InlineKeyboardButton('❌ خیر',callback_data=f'bankdep:no:{user.telegram_id}')
            ]])
            await show(f'🦊 واریز به بانک 🏦\n\n❓ آیا از واریز {amount:,} روب‌پوینت به حساب بانکی خود مطمئن هستید؟\n\n💳 حساب: {account.account_number}\n💰 موجودی کیف پول: {int(user.fox_points or 0):,} روب‌پوینت',kb); return True
        else:
            parts=update.message.text.split()
            if len(parts)!=2: raise ValueError
            amount=parse_amount(parts[0]); dest=parts[1]
            target=session.get(BankAccount,dest)
            if not target or target.user_id==user.telegram_id or amount<=0:
                raise ValueError
            left=seconds_left(account.last_card_transfer_at, BANK_CARD_TRANSFER_COOLDOWN)
            if left:
                await show(f'⏳ کارت به کارت بعدی {format_duration(left)} دیگر فعال می‌شود.',back_kb)
                return True
            fee=max(1, int(amount * BANK_CARD_TRANSFER_FEE_RATE))
            total=amount+fee
            if account.balance < total:
                await show(f'❌ موجودی بانک کافی نیست.\n💰 مبلغ انتقال: {amount:,}\n💳 کارمزد 5٪: {fee:,}\n📌 مجموع برداشت: {total:,} روب‌پوینت',back_kb)
                return True
            target_user=session.get(User,target.user_id)
            context.user_data['pending_bank_transfer']={
                'dest':dest,'amount':amount,'fee':fee,'total':total,
                'target_user_id':target.user_id
            }
            kb=InlineKeyboardMarkup([[
                InlineKeyboardButton('✅ بله',callback_data=f'bankconfirm:yes:{user.telegram_id}'),
                InlineKeyboardButton('❌ خیر',callback_data=f'bankconfirm:no:{user.telegram_id}')
            ]])
            msg=(f'🦊 کارت به کارت روبی 💳\n\n❓ آیا از انتقال اطمینان دارید؟\n\n'
                 f'💰 مبلغ دریافتی گیرنده: {amount:,} روب‌پوینت\n'
                 f'💳 کارمزد 5٪: {fee:,} روب‌پوینت\n'
                 f'📤 مجموع کسر از بانک: {total:,} روب‌پوینت\n'
                 f'💳 حساب مقصد: {dest}\n👤 گیرنده: {user_mention(target_user)}\n'
                 f'⏱ محدودیت: هر 5 دقیقه یک کارت به کارت')
            await show(msg,kb); return True
    except Exception:
        session.rollback(); err='❌ فرمت یا موجودی/حساب مقصد نادرست است.'
    finally: session.close()
    await retry(err); return True

async def handle_fox_rename_text(update, context):
    if not context.user_data.get("fox_rename"):
        return False
    ref = context.user_data.get("fox_panel_ref")
    # اسم فقط در همان چتی که پنل باز شده قبول می‌شود، نه هر پیام دیگری در جای دیگر.
    if ref and update.effective_chat and update.effective_chat.id != ref[0]:
        return False
    if not await require_membership(update, context):
        context.user_data.pop("fox_rename", None)
        return True
    uid = update.effective_user.id
    name = (update.message.text or "").strip()

    async def show(text, markup):
        # همان پیام پنل روباه را ویرایش می‌کند؛ اگر پیام دیگر در دسترس نبود، پیام تازه می‌فرستد.
        if ref:
            try:
                await context.bot.edit_message_text(chat_id=ref[0], message_id=ref[1], text=text, reply_markup=markup)
                return
            except BadRequest as e:
                logger.warning("fox rename panel edit failed: %s", e)
        await update.message.reply_text(text, reply_markup=markup, **reply_kwargs(update.message))

    if not name or len(name) > 16:
        await show(
            "❌ اسم باید بین 1 تا 16 کاراکتر باشد.\n✏️ دوباره اسم روباه را بفرست.",
            InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"fox:renameno:{uid}")]]),
        )
        return True
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        if user.level < FOX_UNLOCK_LEVEL:
            context.user_data.pop("fox_rename", None)
            await update.message.reply_text("🔒 روباه در سطح 3 باز می‌شود.", **reply_kwargs(update.message))
            return True
    finally:
        session.close()
    context.user_data.pop("fox_rename", None)
    context.user_data["fox_rename_pending"] = name
    await show(f"❓ آیا مطمئنی می‌خوای اسم روباه رو به «{name}» تغییر بدی؟", fox_rename_confirm_keyboard(uid))
    return True

async def fridge_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        if await guard_fox_sickness(update, context, session, user): return
        if user.level < FRIDGE_UNLOCK_LEVEL:
            await update.message.reply_text(f"❄️ یخچال روبی در سطح {FRIDGE_UNLOCK_LEVEL} باز می‌شود.", **reply_kwargs(update.message))
            return
        items = settle_all_fridge_items(session, user.telegram_id)
        session.commit()
        text = fridge_text(user, items)
        markup = fridge_keyboard(user, items)
    finally:
        session.close()
    await update.message.reply_text(text, reply_markup=markup, **reply_kwargs(update.message))


# ---------- کارخونه روبی ----------

def factory_is_admin_account(user):
    return int(user.telegram_id) in ADMIN_IDS


def factory_settle_orders(session, user_id):
    """سفارش‌هایی که زمانشون تموم شده رو فقط برمی‌گردونه؛ جمع‌آوریشون دستیه (دکمه‌ی برداشت)."""
    return (
        session.query(FactoryOrder)
        .filter(FactoryOrder.user_id == user_id, FactoryOrder.collected == 0)
        .order_by(FactoryOrder.id.asc())
        .all()
    )


def factory_active_order_for_item(session, user_id, item_key):
    """اگه از این محصول یک سفارش تمام‌نشده (هنوز جمع‌آوری‌نشده) داشته باشه برش می‌گردونه."""
    return (
        session.query(FactoryOrder)
        .filter(FactoryOrder.user_id == user_id, FactoryOrder.item_key == item_key, FactoryOrder.collected == 0)
        .order_by(FactoryOrder.id.asc())
        .first()
    )


def factory_storage_used(orders):
    return sum(int(o.quantity or 0) for o in orders)


def factory_inventory_total(session, user_id):
    """تعداد کل محصولاتی که الان داخل «انبار محصول» (آماده‌ی فروش) هستند."""
    rows = session.query(FactoryInventory).filter(
        FactoryInventory.user_id == user_id, FactoryInventory.quantity > 0
    ).all()
    return sum(int(r.quantity or 0) for r in rows)


def factory_storage_used_total(session, user_id, orders):
    """فضای پُرشده‌ی انبار = سفارش‌های درحال تولید/آماده‌ی برداشت + محصولاتِ فروخته‌نشده داخل انبار."""
    return factory_storage_used(orders) + factory_inventory_total(session, user_id)


def factory_is_ready(user):
    if not user.factory_built:
        return False
    if factory_is_admin_account(user):
        return True
    if not user.factory_build_started_at:
        return False
    return (now_utc() - aware(user.factory_build_started_at)).total_seconds() >= FACTORY_BUILD_SECONDS


def factory_build_remaining(user):
    if not user.factory_build_started_at:
        return 0
    return seconds_left(user.factory_build_started_at, FACTORY_BUILD_SECONDS)


def factory_produced_total_of(user):
    if factory_is_admin_account(user):
        return max(int(user.factory_produced_total or 0), FACTORY_TIERS[-1]["unlock_produced"])
    return int(user.factory_produced_total or 0)


def factory_intro_text(user):
    return (
        "🦊 کارخونه روبی 🏭\n\n"
        f"از سطح {FACTORY_UNLOCK_LEVEL} می‌تونی کارخونه‌ی خودتو تعمیر کنی و ازش تولید و فروش داشته باشی.\n\n"
        f"💰 هزینه‌ی تعمیر: {FACTORY_BUILD_COST:,} روب‌پوینت\n"
        f"⏳ زمان آماده‌سازی بعد از تعمیر: {format_duration(FACTORY_BUILD_SECONDS)}"
    )


def factory_building_text(user):
    remaining = factory_build_remaining(user)
    return (
        "🔧 کارخونه روبی در حال تعمیره...\n\n"
        f"⏳ تا افتتاح: {format_duration(remaining)}"
    )


def factory_staff_info(user):
    """(روباه زخمیِ اضافه‌شده به کارکنان، جای خالیِ باز، موجودی روباه زخمی کاربر).
    هر ارتقای کارکنان یک جای خالی باز می‌کند؛ کاربر می‌تواند با هر ارتقا یک روباه زخمی به کارکنان اضافه کند."""
    workers_level = max(1, min(FACTORY_WORKERS_MAX_LEVEL, int(user.factory_workers_level or 1)))
    max_slots = workers_level - 1
    staff = max(0, min(max_slots, int(user.factory_staff_foxes or 0)))
    return staff, max_slots - staff, int(user.injured_fox_stock or 0)


def factory_panel_text(user, orders):
    _s = get_session()
    try:
        used = factory_storage_used_total(_s, user.telegram_id, orders)
    finally:
        _s.close()
    storage_level = max(1, min(FACTORY_STORAGE_MAX_LEVEL, int(user.factory_storage_level or 1)))
    workers_level = max(1, min(FACTORY_WORKERS_MAX_LEVEL, int(user.factory_workers_level or 1)))
    machine_level = max(1, min(FACTORY_MACHINE_MAX_LEVEL, int(user.factory_machine_level or 1)))
    capacity = factory_storage_capacity(storage_level)
    workers_cap = factory_workers_capacity(workers_level)
    active_count = len(orders)
    hours_100 = factory_effective_100_seconds(machine_level) / 3600
    produced = factory_produced_total_of(user)
    return (
        "🦊 کارخونه روبی 🏭\n\n"
        f"💼 مدیر کارخونه : {user_mention(user)}\n\n"
        "🧳 انبار کارخونه\n"
        f"┘─ 🔺 ظرفیت انبار : {used:,} / {capacity:,} محصول\n"
        f"┘─ ⭐️ سطح : {storage_level}\n\n"
        "🤒 کارگران کارخونه\n"
        f"┘─ 🦊 تعداد کارگران : {active_count} / {workers_cap} روباه\n"
        f"┘─ 🩹 روباه زخمی در کارکنان : {factory_staff_info(user)[0]}\n"
        f"┘─ ⭐️ سطح : {workers_level}\n\n"
        "🖨 دستگاه های تولید\n"
        f"┘─ ⏳ زمان تولید محصول (۱۰۰٪) : {format_duration(hours_100 * 3600)}\n"
        f"┘─ ⭐️ سطح : {machine_level}\n\n"
        f"🌟 سطح کارخونه : {machine_level}\n"
        f"‏┘─ 🌡{produced:,} محصول تولید شده\n\n"
        "🧮 شما درحال مدیریت کارخانه خود میباشید."
    )


def factory_guide_text(page):
    pages = {
        1: (
            "🏭 راهنمای کارخانه روبی — ۱/۳\n\n"
            "🪄 تولید: از بخش تولید، خط و محصول را انتخاب کن و درصد ساخت را بزن. وقتی محصولی درحال تولید است، دکمه به «درحال تولید⏳» تبدیل می‌شود و فقط وضعیت همان محصول را نشان می‌دهد.\n"
            "💰 هزینه: روب‌پوینت قبل از شروع سفارش کم می‌شود.\n"
            "🦊 کارگران: هر کارگر یک سفارش هم‌زمان را پشتیبانی می‌کند. کارکنان تا سطح ۱۵ ارتقا می‌خورند و با هر ارتقا می‌توانی یک 🩹 روباه زخمی هم به کارکنان اضافه کنی.\n"
            "🧳 انبار: ظرفیت سفارش‌های درحال تولید به سطح انبار بستگی دارد."
        ),
        2: (
            "🏭 راهنمای کارخانه روبی — ۲/۳\n\n"
            "⏳ اگر دوباره روی محصولی که درحال تولید است بزنی، وضعیت همان سفارش نمایش داده می‌شود: محصول، مقدار ساخته‌شده، زمان گذشته، زمان باقی‌مانده و درصد پیشرفت.\n\n"
            "❌ تایید: سفارش لغو می‌شود و کل روب‌پوینت پرداخت‌شده برمی‌گردد.\n"
            "↩️ بازگشت: به صفحه اصلی کارخانه برمی‌گردی و تولید بدون تغییر ادامه دارد."
        ),
        3: (
            "🏭 راهنمای کارخانه روبی — ۳/۳\n\n"
            "📉 بازار و نوسانت: محصولات آماده‌شده را از اینجا می‌بینی و با قیمت روز بازار می‌فروشی.\n"
            "📈 قیمت بازار هر ۲۵ دقیقه تغییر می‌کند.\n"
            "⬆️ ارتقا کارخونه: کارکنان، انبار و دستگاه‌های تولید همه این‌جا هستند؛ ارتقای دستگاه زمان تولید را کمتر می‌کند.\n"
            "🔥 در حداکثر سطح کارخانه، زمان تولید ۱۰۰٪ برابر ۱۰ ساعت و ۴۵ دقیقه است.\n\n"
            "💡 نکته: بعد از تمام شدن تولید، محصول را برداشت کن تا وارد انبار محصول شود."
        ),
    }
    return pages.get(int(page or 1), pages[1])

def factory_guide_keyboard(page, owner_id):
    page = int(page or 1)
    rows = []
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"factory:guide:{page-1}:{owner_id}"))
    if page < 3:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"factory:guide:{page+1}:{owner_id}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🏭 بازگشت به کارخانه", callback_data=f"factory:home:0:{owner_id}")])
    return InlineKeyboardMarkup(rows)


def factory_producing_orders(orders):
    """سفارش‌هایی که همین الان درحال تولیدن (هنوز تموم نشدن)."""
    out = []
    for o in (orders or []):
        total = max(1, (aware(o.ready_at) - aware(o.started_at)).total_seconds())
        if seconds_left(o.started_at, total) > 0:
            out.append(o)
    return out


def factory_upgrade_menu_text(user):
    return ("⬆️ ارتقا کارخونه\n\n"
            f"🦊 کارکنان: سطح {max(1, int(user.factory_workers_level or 1))}\n"
            f"🛖 انبار: سطح {max(1, int(user.factory_storage_level or 1))}\n"
            f"🖨 دستگاه های تولید: سطح {max(1, int(user.factory_machine_level or 1))}\n\n"
            "یکی از بخش‌ها رو برای ارتقا انتخاب کن:")


def factory_upgrade_menu_keyboard(owner_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("کارکنان🦊", callback_data=f"factory:menu:workers:{owner_id}")],
        [InlineKeyboardButton("انبار🛖", callback_data=f"factory:menu:storage:{owner_id}")],
        [InlineKeyboardButton("دستگاه های تولید 🖨", callback_data=f"factory:menu:machine:{owner_id}")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:home:0:{owner_id}")],
    ])


def factory_home_keyboard(owner_id, orders=None):
    rows = []
    if orders:
        for o in orders:
            remaining = seconds_left(o.started_at, (aware(o.ready_at) - aware(o.started_at)).total_seconds())
            if remaining <= 0:
                info = FACTORY_ITEM_INDEX.get(o.item_key, {"name": o.item_key})
                rows.append([InlineKeyboardButton(
                    f"📦 برداشت {o.item_key} {info['name']} ({o.quantity:,} عدد)",
                    callback_data=f"factory:collect:{o.id}:{owner_id}"
                )])
    producing = factory_producing_orders(orders)
    prod_label = "درحال تولید⏳" if producing else "تولید🪄"
    rows += [
        [
            InlineKeyboardButton(prod_label, callback_data=f"factory:menu:production:{owner_id}"),
            InlineKeyboardButton("راهنما❔", callback_data=f"factory:guide:1:{owner_id}"),
        ],
        [InlineKeyboardButton("بازار و نوسانت📉", callback_data=f"factory:wh:0:{owner_id}")],
        [InlineKeyboardButton("ارتقا کارخونه⬆️", callback_data=f"factory:menu:upgrade:{owner_id}")],
    ]
    return InlineKeyboardMarkup(rows)


def factory_get_or_create_market_price(session, item_key):
    """قیمت روز یک محصول رو برمی‌گردونه؛ اگه هنوز ردیفی نداشته باشه، با سقف قیمت قبلی می‌سازدش."""
    row = session.get(MarketPrice, item_key)
    if row:
        return row
    info = FACTORY_ITEM_INDEX.get(item_key, {})
    ceiling = int(info.get("sell") or 1)
    price = factory_market_roll_price(ceiling)
    row = MarketPrice(item_key=item_key, price=price, high_price=price, low_price=price, updated_at=now_utc())
    session.add(row)
    session.commit()
    return row


def factory_market_item_keys(session, user_id):
    """فقط محصول‌هایی که الان درحال تولید یا داخل انبار محصول (تولیدشده) هستن، به ترتیب خطوط تولید."""
    inv_map = {r.item_key: int(r.quantity or 0) for r in session.query(FactoryInventory).filter(
        FactoryInventory.user_id == user_id, FactoryInventory.quantity > 0).all()}
    prod_map = {}
    for o in session.query(FactoryOrder).filter(FactoryOrder.user_id == user_id, FactoryOrder.collected == 0).all():
        prod_map[o.item_key] = prod_map.get(o.item_key, 0) + int(o.quantity or 0)
    keys = [k for k in FACTORY_ITEM_INDEX if k in inv_map or k in prod_map]
    return keys, inv_map, prod_map


def factory_warehouse_text(user, session):
    keys, inv_map, prod_map = factory_market_item_keys(session, user.telegram_id)
    lines = ["📦 انبار و بازار کارخونه", "", "قیمت هر محصول هر ۲۵ دقیقه یک بار تو بازار تغییر می‌کنه.", ""]
    if not keys:
        lines.append("فعلاً محصولی درحال تولید یا داخل انبار نداری.")
        return "\n".join(lines)
    for emoji in keys:
        info = FACTORY_ITEM_INDEX[emoji]
        price_row = factory_get_or_create_market_price(session, emoji)
        extra = f" | ⏳ درحال تولید: {prod_map[emoji]:,}" if emoji in prod_map else ""
        lines.append(
            f"┘─ {emoji} {info['name']} | موجودی: {inv_map.get(emoji, 0):,}{extra} | 💰 قیمت الان: {price_row.price:,} | "
            f"📈 بیشترین قیمت: {price_row.high_price:,} | 📉 کمترین قیمت: {price_row.low_price:,}"
        )
    return "\n".join(lines)


def factory_warehouse_keyboard(user, session, owner_id):
    keys, inv_map, prod_map = factory_market_item_keys(session, user.telegram_id)
    rows = []
    for emoji in keys:
        qty = inv_map.get(emoji, 0)
        if qty > 0:
            name = FACTORY_ITEM_INDEX[emoji]["name"]
            rows.append([InlineKeyboardButton(
                f"💰 فروش {emoji} {name} ({qty:,} عدد)", callback_data=f"factory:sell:{emoji}:{owner_id}"
            )])
    if inv_map:
        rows.append([InlineKeyboardButton("💰 فروش کل انبار", callback_data=f"factory:sellall:0:{owner_id}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:home:0:{owner_id}")])
    return InlineKeyboardMarkup(rows)


def factory_build_keyboard(owner_id):
    return InlineKeyboardMarkup([[InlineKeyboardButton(
        f"🔧 تعمیر کارخونه ({FACTORY_BUILD_COST:,} روب‌پوینت)", callback_data=f"factory:build:0:{owner_id}"
    )]])


def factory_production_menu_text(user):
    produced = factory_produced_total_of(user)
    lines = ["🪄 خط‌های تولید کارخونه:", ""]
    for t in FACTORY_TIERS:
        if produced >= t["unlock_produced"]:
            lines.append(f"✅ {t['title']}")
        else:
            lines.append(f"🔒 {t['title']} (نیازمند {t['unlock_produced']:,} محصول تولیدشده)")
    return "\n".join(lines)


def factory_production_menu_keyboard(user, owner_id):
    produced = factory_produced_total_of(user)
    rows = []
    for t in FACTORY_TIERS:
        if produced >= t["unlock_produced"]:
            rows.append([InlineKeyboardButton(t["title"], callback_data=f"factory:tier:{t['key']}:{owner_id}")])
        else:
            rows.append([InlineKeyboardButton(f"🔒 {t['title']}", callback_data=f"factory:locked:0:{owner_id}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:home:0:{owner_id}")])
    return InlineKeyboardMarkup(rows)


def factory_tier_text(tier):
    lines = [f"{tier['title']}", "", "یکی از محصولات این خط تولید رو انتخاب کن:", ""]
    for emoji, name, cost, sell in tier["items"]:
        lines.append(f"{emoji} {name} | ساخت هر عدد: {cost:,} روب‌پوینت | سقف فروش هر عدد: {sell:,} روب‌پوینت")
    return "\n".join(lines)


def factory_tier_keyboard(tier, owner_id):
    rows = [[InlineKeyboardButton(f"{emoji} {name}", callback_data=f"factory:item:{tier['key']}:{emoji}:{owner_id}")]
            for emoji, name, cost, sell in tier["items"]]
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:menu:newprod:{owner_id}")])
    return InlineKeyboardMarkup(rows)


def factory_item_text(item_key, user):
    info = FACTORY_ITEM_INDEX[item_key]
    storage_level = max(1, min(FACTORY_STORAGE_MAX_LEVEL, int(user.factory_storage_level or 1)))
    machine_level = max(1, min(FACTORY_MACHINE_MAX_LEVEL, int(user.factory_machine_level or 1)))
    lines = [f"{item_key} {info['name']}", ""]
    for p in FACTORY_PERCENT_OPTIONS:
        plan = factory_effective_plan(item_key, p, storage_level, machine_level)
        lines.append(
            f"┘─ {p}٪ : {plan['quantity']:,} عدد | هزینه: {plan['cost']:,} روب‌پوینت | "
            f"زمان: {format_duration(vip_factory_seconds(user, plan['seconds']))} | ارزش فروش: {plan['sell_total']:,} روب‌پوینت"
        )
    return "\n".join(lines)


def factory_item_keyboard(tier_key, item_key, owner_id):
    row = [InlineKeyboardButton(f"{p}٪", callback_data=f"factory:pct:{tier_key}:{item_key}:{p}:{owner_id}")
           for p in FACTORY_PERCENT_OPTIONS]
    return InlineKeyboardMarkup([row, [InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:tier:{tier_key}:{owner_id}")]])


def factory_progress_bar(percent, length=5):
    percent = max(0, min(100, int(percent or 0)))
    filled = max(0, min(length, round(percent / 100 * length)))
    return "▰" * filled + "▱" * (length - filled)


def factory_producing_status_text(user, order):
    info = FACTORY_ITEM_INDEX.get(order.item_key, {"name": order.item_key})
    total_seconds = max(1, (aware(order.ready_at) - aware(order.started_at)).total_seconds())
    remaining = seconds_left(order.started_at, total_seconds)
    percent = int(round((total_seconds - remaining) / total_seconds * 100))
    percent = max(0, min(100, percent))
    bar = factory_progress_bar(percent)
    remaining_text = "تکمیل شد ✅" if remaining <= 0 else format_duration(remaining)
    made = order.quantity if remaining <= 0 else min(order.quantity, int(order.quantity * percent / 100))
    elapsed_text = format_duration(max(0, int(total_seconds - remaining)))
    return (
        "🦊 کارخونه روبی 🏭\n\n"
        f"💼 مدیر کارخونه : {user_mention(user)}\n\n"
        f"✨ محصول درحال تولید: {order.item_key} {info['name']}\n"
        f"┘─ 📦 مقدار تولید: {order.quantity:,} عدد\n"
        f"┘─ 🏭 ساخته شده تا الان: {made:,} / {order.quantity:,} عدد\n"
        f"┘─ ⏱ زمان گذشته: {elapsed_text}\n"
        f"┘─ ⏳ زمان باقی مانده: {remaining_text}\n"
        f"┘─ ✅ پیشرفت: {bar} | {percent}%\n\n"
        "⚠️ با «تایید» تولید لغو می‌شود و تمام روب‌پوینت هزینه‌ی این سفارش برمی‌گردد.\n"
        "با «بازگشت» فقط به صفحه اصلی کارخانه می‌روی و تولید ادامه پیدا می‌کند."
    )


def factory_producing_status_keyboard(order, owner_id, can_add=False):
    rows = [[
        InlineKeyboardButton("✅ تایید", callback_data=f"factory:cancelorder:{order.id}:{owner_id}"),
        InlineKeyboardButton("↩️ بازگشت", callback_data=f"factory:home:0:{owner_id}"),
    ]]
    if can_add:
        rows.append([InlineKeyboardButton("➕ تولید محصول دیگر", callback_data=f"factory:menu:newprod:{owner_id}")])
    return InlineKeyboardMarkup(rows)


def factory_orders_text(orders):
    if not orders:
        return "\n\nفعلاً هیچ سفارش تولیدی در جریان نیست."
    lines = ["", "📦 سفارش‌های تولید:"]
    for o in orders:
        info = FACTORY_ITEM_INDEX.get(o.item_key, {"name": o.item_key})
        remaining = seconds_left(o.started_at, (aware(o.ready_at) - aware(o.started_at)).total_seconds())
        if remaining <= 0:
            state = "✅ آماده‌ی برداشت"
        else:
            state = f"⏳ {format_duration(remaining)} مانده"
        lines.append(f"┘─ {o.item_key} {info['name']} × {o.quantity:,} — {state}")
    return "\n".join(lines)


def factory_orders_keyboard(orders, owner_id):
    rows = []
    for o in orders:
        remaining = seconds_left(o.started_at, (aware(o.ready_at) - aware(o.started_at)).total_seconds())
        if remaining <= 0:
            info = FACTORY_ITEM_INDEX.get(o.item_key, {"name": o.item_key})
            rows.append([InlineKeyboardButton(
                f"💰 برداشت {o.item_key} {info['name']} ({o.sell_total:,} روب‌پوینت)",
                callback_data=f"factory:collect:{o.id}:{owner_id}"
            )])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:home:0:{owner_id}")])
    return InlineKeyboardMarkup(rows)


def factory_upgrade_text(kind, user):
    if kind == "storage":
        level = max(1, min(FACTORY_STORAGE_MAX_LEVEL, int(user.factory_storage_level or 1)))
        cap = factory_storage_capacity(level)
        cost = factory_upgrade_cost(level, FACTORY_STORAGE_MAX_LEVEL)
        title = "🧳 انبار کارخونه"
        cur = f"ظرفیت فعلی: {cap:,} محصول"
        nxt = f"ظرفیت بعدی: {factory_storage_capacity(level + 1):,} محصول" if cost else ""
    elif kind == "workers":
        level = max(1, min(FACTORY_WORKERS_MAX_LEVEL, int(user.factory_workers_level or 1)))
        cap = factory_workers_capacity(level)
        cost = factory_upgrade_cost(level, FACTORY_WORKERS_MAX_LEVEL)
        title = "🤒 کارگران کارخونه"
        _staff, _free, _stock = factory_staff_info(user)
        cur = (f"تعداد کارگر فعلی: {cap} روباه\n"
               f"🩹 روباه زخمی در کارکنان: {_staff}\n"
               f"🩹 موجودی روباه زخمی تو: {_stock}")
        if _free > 0:
            cur += f"\n\n✅ {_free} جای خالی برای اضافه‌کردن روباه زخمی به کارکنان داری."
        nxt = f"تعداد کارگر بعدی: {factory_workers_capacity(level + 1)} روباه" if cost else ""
    else:
        level = max(1, min(FACTORY_MACHINE_MAX_LEVEL, int(user.factory_machine_level or 1)))
        hours = factory_effective_100_seconds(level) / 3600
        cost = factory_upgrade_cost(level, FACTORY_MACHINE_MAX_LEVEL)
        title = "🖨 دستگاه های تولید"
        cur = f"زمان تولید ۱۰۰٪ فعلی: {format_duration(hours * 3600)}"
        nxt = f"زمان تولید ۱۰۰٪ بعدی: {format_duration(factory_effective_100_seconds(level + 1))}" if cost else ""
    lines = [title, "", f"⭐ سطح فعلی: {level}", cur]
    if cost:
        lines += ["", nxt, f"💰 هزینه‌ی ارتقا: {cost:,} روب‌پوینت"]
    else:
        lines += ["", "✨ این بخش در آخرین سطح ممکنه."]
    return "\n".join(lines)


def factory_upgrade_keyboard(kind, user, owner_id):
    max_level = {"storage": FACTORY_STORAGE_MAX_LEVEL, "workers": FACTORY_WORKERS_MAX_LEVEL, "machine": FACTORY_MACHINE_MAX_LEVEL}[kind]
    level_attr = {"storage": "factory_storage_level", "workers": "factory_workers_level", "machine": "factory_machine_level"}[kind]
    level = max(1, min(max_level, int(getattr(user, level_attr) or 1)))
    rows = []
    cost = factory_upgrade_cost(level, max_level)
    if cost:
        rows.append([InlineKeyboardButton(f"⭐ ارتقا ({cost:,} روب‌پوینت)", callback_data=f"factory:upg:{kind}:{owner_id}")])
    if kind == "workers" and factory_staff_info(user)[1] > 0:
        rows.append([InlineKeyboardButton("🩹 اضافه کردن روباه زخمی به کارکنان", callback_data=f"factory:addfox:workers:{owner_id}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:menu:upgrade:{owner_id}")])
    return InlineKeyboardMarkup(rows)


async def update_market_prices_job(context):
    """هر ۲۵ دقیقه قیمت همه‌ی محصولات کارخونه رو تصادفی توی بازه‌ی مجاز عوض می‌کند."""
    session = get_session()
    try:
        for item_key, info in FACTORY_ITEM_INDEX.items():
            ceiling = int(info.get("sell") or 1)
            new_price = factory_market_roll_price(ceiling)
            row = session.get(MarketPrice, item_key)
            if row and row.updated_at and (now_utc() - aware(row.updated_at)).total_seconds() < FACTORY_MARKET_UPDATE_SECONDS - 300:
                continue   # بعد از ری‌استارت بات، قیمتی که تازه عوض شده دوباره عوض نمی‌شود
            if not row:
                row = MarketPrice(
                    item_key=item_key, price=new_price, high_price=new_price, low_price=new_price, updated_at=now_utc()
                )
                session.add(row)
            else:
                row.price = new_price
                row.high_price = max(int(row.high_price or new_price), new_price)
                row.low_price = min(int(row.low_price or new_price), new_price)
                row.updated_at = now_utc()
        session.commit()
    except Exception as e:
        logger.exception("update_market_prices_job failed: %s", e)
        session.rollback()
    finally:
        session.close()


async def factory_command(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        if user.level < FACTORY_UNLOCK_LEVEL:
            await update.message.reply_text(
                f"🏭 کارخونه روبی از سطح {FACTORY_UNLOCK_LEVEL} باز می‌شود.\n⭐ سطح فعلی تو: {user.level}",
                **reply_kwargs(update.message)
            )
            return
        if factory_is_admin_account(user) and not user.factory_built:
            user.factory_built = 1
            user.factory_build_started_at = now_utc() - timedelta(seconds=FACTORY_BUILD_SECONDS)
            session.commit()
        if not user.factory_built:
            text, markup = factory_intro_text(user), factory_build_keyboard(user.telegram_id)
        elif not factory_is_ready(user):
            text, markup = factory_building_text(user), None
        else:
            orders = factory_settle_orders(session, user.telegram_id)
            text = factory_panel_text(user, orders) + factory_orders_text(orders)
            markup = factory_home_keyboard(user.telegram_id, orders)
    finally:
        session.close()
    await update.message.reply_text(text, reply_markup=markup, **reply_kwargs(update.message))


async def factory_button(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    try:
        owner_id = int(parts[-1])
    except Exception:
        await q.answer()
        return
    if q.from_user.id != owner_id:
        await q.answer("⛔ این کارخونه برای کاربر دیگری است.", show_alert=True)
        return
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = session.get(User, owner_id)
        if not user:
            await q.answer("کاربر پیدا نشد.", show_alert=True)
            return
        if user.level < FACTORY_UNLOCK_LEVEL:
            await q.answer(f"🏭 کارخونه روبی از سطح {FACTORY_UNLOCK_LEVEL} باز می‌شود.", show_alert=True)
            return
        action = parts[1]

        if action == "locked":
            await q.answer("🔒 این خط تولید هنوز باز نشده.", show_alert=True)
            return

        if action == "build":
            if user.factory_built:
                await q.answer("کارخونه قبلاً تعمیر شده.", show_alert=True)
                return
            if (user.fox_points or 0) < FACTORY_BUILD_COST:
                await q.answer(f"روب‌پوینت کافی نیست. {FACTORY_BUILD_COST:,} روب‌پوینت لازم داری.", show_alert=True)
                return
            user.fox_points -= FACTORY_BUILD_COST
            user.factory_built = 1
            user.factory_build_started_at = now_utc()
            session.commit()
            await q.answer("🔧 تعمیر کارخونه شروع شد!", show_alert=True)
            await q.message.edit_text(factory_building_text(user), reply_markup=None)
            return

        if not user.factory_built:
            await q.answer("هنوز کارخونه رو تعمیر نکردی.", show_alert=True)
            return
        if not factory_is_ready(user):
            await q.answer("کارخونه هنوز آماده‌ی افتتاح نیست.", show_alert=True)
            await q.message.edit_text(factory_building_text(user), reply_markup=None)
            return

        if action == "home":
            orders = factory_settle_orders(session, user.telegram_id)
            await q.answer()
            await q.message.edit_text(
                factory_panel_text(user, orders) + factory_orders_text(orders),
                reply_markup=factory_home_keyboard(owner_id, orders)
            )
            return

        if action == "guide":
            page = int(parts[2]) if len(parts) > 2 else 1
            await q.answer()
            await q.message.edit_text(factory_guide_text(page), reply_markup=factory_guide_keyboard(page, owner_id))
            return

        if action == "menu":
            kind = parts[2]
            if kind == "production":
                await q.answer()
                orders = factory_settle_orders(session, user.telegram_id)
                producing = factory_producing_orders(orders)
                workers_cap = factory_workers_capacity(max(1, min(FACTORY_WORKERS_MAX_LEVEL, int(user.factory_workers_level or 1))))
                can_add = len(orders) < workers_cap
                if len(producing) == 1:
                    # فقط همون محصولِ درحال تولید (بدون خط‌های تولید)
                    await q.message.edit_text(
                        factory_producing_status_text(user, producing[0]),
                        reply_markup=factory_producing_status_keyboard(producing[0], owner_id, can_add))
                elif len(producing) > 1:
                    rows = []
                    for o in producing:
                        info = FACTORY_ITEM_INDEX.get(o.item_key, {"name": o.item_key})
                        rows.append([InlineKeyboardButton(f"⏳ {o.item_key} {info['name']} × {o.quantity:,}",
                                                          callback_data=f"factory:order:{o.id}:{owner_id}")])
                    if can_add:
                        rows.append([InlineKeyboardButton("➕ تولید محصول دیگر", callback_data=f"factory:menu:newprod:{owner_id}")])
                    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=f"factory:home:0:{owner_id}")])
                    await q.message.edit_text("⏳ محصول‌های درحال تولید:\n\nروی هرکدوم بزنی وضعیتش رو می‌بینی.",
                                              reply_markup=InlineKeyboardMarkup(rows))
                else:
                    await q.message.edit_text(factory_production_menu_text(user), reply_markup=factory_production_menu_keyboard(user, owner_id))
            elif kind == "newprod":
                await q.answer()
                await q.message.edit_text(factory_production_menu_text(user), reply_markup=factory_production_menu_keyboard(user, owner_id))
            elif kind == "upgrade":
                await q.answer()
                await q.message.edit_text(factory_upgrade_menu_text(user), reply_markup=factory_upgrade_menu_keyboard(owner_id))
            elif kind in ("storage", "workers", "machine"):
                await q.answer()
                await q.message.edit_text(factory_upgrade_text(kind, user), reply_markup=factory_upgrade_keyboard(kind, user, owner_id))
            return

        if action == "order":
            o = session.get(FactoryOrder, int(parts[2]))
            if not o or o.user_id != owner_id or o.collected:
                await q.answer("این سفارش دیگر در دسترس نیست.", show_alert=True)
                return
            await q.answer()
            await q.message.edit_text(factory_producing_status_text(user, o),
                                      reply_markup=factory_producing_status_keyboard(o, owner_id))
            return

        if action == "tier":
            tier_key = parts[2]
            tier = FACTORY_TIERS_BY_KEY.get(tier_key)
            produced = factory_produced_total_of(user)
            if not tier or produced < tier["unlock_produced"]:
                await q.answer("🔒 این خط تولید هنوز باز نشده.", show_alert=True)
                return
            await q.answer()
            await q.message.edit_text(factory_tier_text(tier), reply_markup=factory_tier_keyboard(tier, owner_id))
            return

        if action == "item":
            tier_key, item_key = parts[2], parts[3]
            tier = FACTORY_TIERS_BY_KEY.get(tier_key)
            produced = factory_produced_total_of(user)
            if not tier or produced < tier["unlock_produced"] or item_key not in FACTORY_ITEM_INDEX:
                await q.answer("🔒 این خط تولید هنوز باز نشده.", show_alert=True)
                return
            active_order = factory_active_order_for_item(session, owner_id, item_key)
            await q.answer()
            if active_order:
                await q.message.edit_text(
                    factory_producing_status_text(user, active_order),
                    reply_markup=factory_producing_status_keyboard(active_order, owner_id)
                )
                return
            await q.message.edit_text(factory_item_text(item_key, user), reply_markup=factory_item_keyboard(tier_key, item_key, owner_id))
            return

        if action in ("pct", "mk"):
            tier_key, item_key, percent_s = parts[2], parts[3], parts[4]
            tier = FACTORY_TIERS_BY_KEY.get(tier_key)
            produced = factory_produced_total_of(user)
            if not tier or produced < tier["unlock_produced"] or item_key not in FACTORY_ITEM_INDEX:
                await q.answer("🔒 این خط تولید هنوز باز نشده.", show_alert=True)
                return
            active_order = factory_active_order_for_item(session, owner_id, item_key)
            if active_order:
                await q.answer("⏳ از این محصول همین الان یک سفارش در حال تولیده.", show_alert=True)
                await q.message.edit_text(
                    factory_producing_status_text(user, active_order),
                    reply_markup=factory_producing_status_keyboard(active_order, owner_id)
                )
                return
            orders = factory_settle_orders(session, user.telegram_id)
            workers_level = max(1, min(FACTORY_WORKERS_MAX_LEVEL, int(user.factory_workers_level or 1)))
            workers_cap = factory_workers_capacity(workers_level)
            if len(orders) >= workers_cap:
                await q.answer("🦊 همه‌ی کارگرها مشغول‌اند. یک سفارش رو برداشت کن یا کارگر بیشتری استخدام کن.", show_alert=True)
                return
            storage_level = max(1, min(FACTORY_STORAGE_MAX_LEVEL, int(user.factory_storage_level or 1)))
            machine_level = max(1, min(FACTORY_MACHINE_MAX_LEVEL, int(user.factory_machine_level or 1)))
            plan = factory_effective_plan(item_key, int(percent_s), storage_level, machine_level)
            capacity = factory_storage_capacity(storage_level)
            used = factory_storage_used_total(session, owner_id, orders)
            if used + plan["quantity"] > capacity:
                _inv_now = factory_inventory_total(session, owner_id)
                if _inv_now > 0:
                    await q.answer(
                        "🧳 انبار کارخونه پره و محصول تو انباره!\n"
                        "اول از «بازار و نوسانت📉» محصول قبلی رو بفروش، بعد محصول جدید بساز.",
                        show_alert=True)
                else:
                    await q.answer("🧳 انبار کارخونه جا نداره. اول انبار رو ارتقا بده یا سفارش‌های آماده رو بردار.", show_alert=True)
                return
            if (user.fox_points or 0) < plan["cost"]:
                await q.answer(f"روب‌پوینت کافی نیست. {plan['cost']:,} روب‌پوینت لازم داری.", show_alert=True)
                return
            if action == "pct":
                # مرحله‌ی تایید: هنوز چیزی ساخته یا کم نمی‌شود
                _info = FACTORY_ITEM_INDEX[item_key]
                await q.answer()
                await q.message.edit_text(
                    f"❓ آیا از ساخت {item_key} {_info['name']} ({int(percent_s)}٪) به قیمت {plan['cost']:,} روب‌پوینت مطمئن هستید؟\n\n"
                    f"📦 تعداد: {plan['quantity']:,} عدد\n"
                    f"⏳ زمان تولید: {format_duration(vip_factory_seconds(user, plan['seconds']))}\n"
                    f"💰 موجودی شما: {int(user.fox_points or 0):,} روب‌پوینت",
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("✅ بله", callback_data=f"factory:mk:{tier_key}:{item_key}:{percent_s}:{owner_id}"),
                        InlineKeyboardButton("❌ خیر", callback_data=f"factory:item:{tier_key}:{item_key}:{owner_id}"),
                    ]])
                )
                return
            user.fox_points -= plan["cost"]
            order = FactoryOrder(
                user_id=user.telegram_id, tier_key=tier_key, item_key=item_key, percent=int(percent_s),
                quantity=plan["quantity"], cost_paid=plan["cost"], sell_total=plan["sell_total"],
                started_at=now_utc(), ready_at=now_utc() + timedelta(seconds=vip_factory_seconds(user, plan["seconds"])), collected=0,
            )
            session.add(order)
            session.commit()
            orders = factory_settle_orders(session, user.telegram_id)
            await q.answer(f"🏭 تولید {item_key} شروع شد!", show_alert=True)
            await q.message.edit_text(
                factory_panel_text(user, orders) + factory_orders_text(orders),
                reply_markup=factory_home_keyboard(owner_id, orders)
            )
            return

        if action == "collect":
            order_id = int(parts[2])
            order = session.get(FactoryOrder, order_id)
            if not order or order.user_id != owner_id or order.collected:
                await q.answer("این سفارش دیگر در دسترس نیست.", show_alert=True)
                return
            if now_utc() < aware(order.ready_at):
                await q.answer("⏳ هنوز آماده نشده.", show_alert=True)
                return
            order.collected = 1
            inv = session.get(FactoryInventory, (owner_id, order.item_key))
            if inv:
                inv.quantity = int(inv.quantity or 0) + order.quantity
            else:
                inv = FactoryInventory(user_id=owner_id, item_key=order.item_key, quantity=order.quantity)
                session.add(inv)
            user.factory_produced_total = int(user.factory_produced_total or 0) + order.quantity
            session.commit()
            orders = factory_settle_orders(session, user.telegram_id)
            info = FACTORY_ITEM_INDEX.get(order.item_key, {"name": order.item_key})
            await q.answer(f"📦 {order.quantity:,} عدد {info['name']} به انبار محصول اضافه شد!", show_alert=True)
            await q.message.edit_text(
                f"📦 {order.item_key} {info['name']} × {order.quantity:,} به انبار محصول اضافه شد.\n"
                "برای فروش با قیمت روز بازار، وارد «📦 انبار محصول» شو.\n\n"
                + factory_panel_text(user, orders) + factory_orders_text(orders),
                reply_markup=factory_home_keyboard(owner_id, orders)
            )
            return

        if action == "cancelorder":
            order_id = int(parts[2])
            order = session.get(FactoryOrder, order_id)
            if not order or order.user_id != owner_id or order.collected:
                cur_orders = factory_settle_orders(session, user.telegram_id)
                await q.answer("این سفارش دیگر در دسترس نیست.", show_alert=True)
                await q.message.edit_text(
                    factory_panel_text(user, cur_orders) + factory_orders_text(cur_orders),
                    reply_markup=factory_home_keyboard(owner_id, cur_orders)
                )
                return
            info = FACTORY_ITEM_INDEX.get(order.item_key, {"name": order.item_key})
            refund = int(order.cost_paid or 0)
            user.fox_points = (user.fox_points or 0) + refund
            session.delete(order)
            session.commit()
            orders = factory_settle_orders(session, user.telegram_id)
            await q.answer(f"❌ تولید {info['name']} لغو شد؛ {refund:,} روب‌پوینت برگشت.", show_alert=True)
            await q.message.edit_text(
                factory_panel_text(user, orders) + factory_orders_text(orders),
                reply_markup=factory_home_keyboard(owner_id, orders)
            )
            return

        if action == "wh":
            await q.answer()
            await q.message.edit_text(
                factory_warehouse_text(user, session),
                reply_markup=factory_warehouse_keyboard(user, session, owner_id)
            )
            return

        if action in ("sell", "sellok"):
            item_key = parts[2]
            inv = session.get(FactoryInventory, (owner_id, item_key))
            qty = int(inv.quantity or 0) if inv else 0
            if qty <= 0:
                await q.answer("از این محصول چیزی تو انبار نداری.", show_alert=True)
                return
            price_row = factory_get_or_create_market_price(session, item_key)
            cur_price = int(price_row.price)
            info = FACTORY_ITEM_INDEX.get(item_key, {"name": item_key})
            if action == "sell":
                # مرحله‌ی تایید: هنوز چیزی فروخته نمی‌شود
                total = qty * cur_price
                await q.answer()
                await q.message.edit_text(
                    "🦊 کارخونه روبی🏭\n\n"
                    f"💼 مدیر کارخونه : {user_mention(user)}\n\n"
                    f"✨ محصول انتخابی : {item_key} {info['name']}\n"
                    f"┘─ 🔻 تعداد : {qty:,}\n\n"
                    f"🛍 قیمت بازار : {cur_price:,}\n"
                    f"┘─ 💰 قیمت کل : {total:,}🪙\n\n"
                    "❓ آیا از فروش این محصول با توجه به قیمت فعلی بازار اطمینان دارید ؟",
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("بله بفروش", callback_data=f"factory:sellok:{item_key}:{cur_price}:{owner_id}"),
                        InlineKeyboardButton("بازگشت", callback_data=f"factory:home:0:{owner_id}"),
                    ]])
                )
                return
            # sellok: اگه قیمت بازار بین نمایش پیام تایید و زدن دکمه عوض شده، دوباره با قیمت جدید تایید می‌گیریم
            try:
                shown_price = int(parts[3])
            except Exception:
                shown_price = cur_price
            if shown_price != cur_price:
                await q.answer("📉 قیمت بازار تغییر کرد؛ دوباره بررسی کن.", show_alert=True)
                total = qty * cur_price
                await q.message.edit_text(
                    "🦊 کارخونه روبی🏭\n\n"
                    f"💼 مدیر کارخونه : {user_mention(user)}\n\n"
                    f"✨ محصول انتخابی : {item_key} {info['name']}\n"
                    f"┘─ 🔻 تعداد : {qty:,}\n\n"
                    f"🛍 قیمت بازار : {cur_price:,}\n"
                    f"┘─ 💰 قیمت کل : {total:,}🪙\n\n"
                    "❓ آیا از فروش این محصول با توجه به قیمت فعلی بازار اطمینان دارید ؟",
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("بله بفروش", callback_data=f"factory:sellok:{item_key}:{cur_price}:{owner_id}"),
                        InlineKeyboardButton("بازگشت", callback_data=f"factory:home:0:{owner_id}"),
                    ]])
                )
                return
            total = qty * cur_price
            inv.quantity = 0
            user.fox_points = (user.fox_points or 0) + total
            session.commit()
            await q.answer(f"💰 {qty:,} عدد {info['name']} به قیمت {cur_price:,} فروخته شد؛ +{total:,} روب‌پوینت!", show_alert=True)
            orders = factory_settle_orders(session, user.telegram_id)
            await q.message.edit_text(
                factory_panel_text(user, orders) + factory_orders_text(orders),
                reply_markup=factory_home_keyboard(owner_id, orders)
            )
            return

        if action == "sellall":
            inv_rows = session.query(FactoryInventory).filter(
                FactoryInventory.user_id == owner_id, FactoryInventory.quantity > 0
            ).all()
            if not inv_rows:
                await q.answer("انبار محصولت خالیه.", show_alert=True)
                return
            total = 0
            for inv in inv_rows:
                price_row = factory_get_or_create_market_price(session, inv.item_key)
                total += int(inv.quantity) * int(price_row.price)
                inv.quantity = 0
            user.fox_points = (user.fox_points or 0) + total
            session.commit()
            await q.answer(f"💰 کل انبار فروخته شد؛ +{total:,} روب‌پوینت!", show_alert=True)
            await q.message.edit_text(
                factory_warehouse_text(user, session),
                reply_markup=factory_warehouse_keyboard(user, session, owner_id)
            )
            return

        if action == "upg":
            kind = parts[2]
            max_level = {"storage": FACTORY_STORAGE_MAX_LEVEL, "workers": FACTORY_WORKERS_MAX_LEVEL, "machine": FACTORY_MACHINE_MAX_LEVEL}[kind]
            level_attr = {"storage": "factory_storage_level", "workers": "factory_workers_level", "machine": "factory_machine_level"}[kind]
            level = max(1, min(max_level, int(getattr(user, level_attr) or 1)))
            cost = factory_upgrade_cost(level, max_level)
            if not cost:
                await q.answer("✨ این بخش در آخرین سطح ممکنه.", show_alert=True)
                return
            if (user.fox_points or 0) < cost:
                await q.answer(f"روب‌پوینت کافی نیست. {cost:,} روب‌پوینت لازم داری.", show_alert=True)
                return
            user.fox_points -= cost
            setattr(user, level_attr, level + 1)
            session.commit()
            await q.answer("⭐ ارتقا با موفقیت انجام شد!" + ("\n🩹 حالا می‌تونی یه روباه زخمی به کارکنان اضافه کنی." if kind == "workers" else ""), show_alert=True)
            await q.message.edit_text(factory_upgrade_text(kind, user), reply_markup=factory_upgrade_keyboard(kind, user, owner_id))
            return

        if action == "addfox":
            _staff, _free, _stock = factory_staff_info(user)
            if _free <= 0:
                await q.answer("هر ارتقای کارکنان فقط یک جا برای روباه زخمی باز می‌کنه؛ اول کارکنان رو ارتقا بده.", show_alert=True)
                return
            if _stock <= 0:
                await q.answer("🩹 روباه زخمی نداری! اول توی گپ‌ها یکی رو نجات بده.", show_alert=True)
                return
            user.injured_fox_stock = _stock - 1
            user.factory_staff_foxes = _staff + 1
            session.commit()
            await q.answer("🩹 یه روباه زخمی به کارکنان کارخونه اضافه شد!", show_alert=True)
            await q.message.edit_text(factory_upgrade_text("workers", user), reply_markup=factory_upgrade_keyboard("workers", user, owner_id))
            return
    finally:
        session.close()
    await q.answer()


# ---------- روباه زخمی در گپ ----------

INJURED_FOX_TRAPPED_IMAGE = os.path.join(BASE_DIR, "injured_fox_trapped.png")
INJURED_FOX_RESCUED_IMAGE = os.path.join(BASE_DIR, "injured_fox_rescued.png")


def injured_fox_keyboard(event_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🦊 نجات", callback_data=f"injured:rescue:{event_id}")]
    ])


def injured_fox_text(attempts=0):
    return (
        "🦊 روباه زخمی پیدا شده، کسی نیست نجاتش بده 😢\n\n"
        f"🛟 تلاش‌ها: {attempts}/3\n"
        f"💰 هزینه هر تلاش: {INJURED_FOX_COST} روب‌پوینت"
    )



async def bot_joined_group(update, context):
    cm = update.my_chat_member
    if not cm or cm.chat.type not in ("group", "supergroup"):
        return
    if cm.new_chat_member.status not in ("member", "administrator"):
        return
    old_status = cm.old_chat_member.status if cm.old_chat_member else None
    # فقط زمانی که ربات تازه به گروه اضافه شده (نه صرفا ارتقا به ادمین) تعداد اعضا چک می‌شود.
    if old_status in (None, "left", "kicked"):
        member_count = None
        try:
            member_count = await context.bot.get_chat_member_count(cm.chat.id)
        except Exception as e:
            logger.warning("get_chat_member_count failed: %s", e)
        if member_count is not None and member_count <= MIN_GROUP_MEMBERS:
            try:
                await context.bot.send_message(
                    chat_id=cm.chat.id,
                    text=(
                        f"🦊 ببخشید، روباهیو فقط توی گروه‌های بالای {MIN_GROUP_MEMBERS} نفر فعالیت می‌کنه.\n"
                        f"این گروه الان {member_count} عضو داره.\n"
                        "هروقت گروهت بزرگ‌تر شد، دوباره اضافه‌م کن! 🌸"
                    ),
                )
            except Exception:
                pass
            try:
                await context.bot.leave_chat(cm.chat.id)
            except Exception as e:
                logger.warning("leave_chat failed: %s", e)
            return
    session = get_session()
    try:
        row, _created = get_or_create_group_chat(session, cm.chat.id, cm.chat.title)
        if not _created:
            row.active = 1
            row.title = cm.chat.title or row.title
        session.commit()
    finally:
        session.close()
    schedule_injured_fox_job(context.application, cm.chat.id, 1)
    schedule_owl_job(context.application, cm.chat.id, first_delay=5)
    try:
        await context.bot.send_message(chat_id=cm.chat.id, text="یه روباه مکار و باهوش اینجاست 🦊 نمی‌خوای روب روب کنی براش💲🎃")
    except Exception:
        pass

async def register_group_chat(update, context):
    chat = update.effective_chat
    if not chat or chat.type not in ("group", "supergroup"):
        return
    session = get_session()
    trigger_lucky_bag = False
    try:
        row, is_new = get_or_create_group_chat(session, chat.id, chat.title)
        if not is_new:
            row.title = chat.title or row.title
            row.active = 1
        # ---- کیف روب پوینت: شمارش شلوغی گپ برای انداختن اتفاق رندوم ----
        if not is_new:
            row.lucky_bag_msg_counter = int(row.lucky_bag_msg_counter or 0) + 1
            if row.lucky_bag_msg_counter >= LUCKY_BAG_MESSAGE_THRESHOLD:
                row.lucky_bag_msg_counter = 0
                cooldown_ok = (not row.last_lucky_bag_at) or (now_utc() - aware(row.last_lucky_bag_at)).total_seconds() >= LUCKY_BAG_COOLDOWN_MINUTES * 60
                if cooldown_ok and not is_feature_disabled(chat.id, 'lucky_bag') and random.random() < LUCKY_BAG_TRIGGER_CHANCE:
                    row.last_lucky_bag_at = now_utc()
                    trigger_lucky_bag = True
        session.commit()
        if is_new:
            schedule_injured_fox_job(context.application, chat.id, row.city_level or 1)
            schedule_owl_job(context.application, chat.id, first_delay=5)
            try:
                await context.bot.send_message(chat_id=chat.id, text="یه روباه مکار و باهوش اینجاست 🦊 نمی‌خوای روب روب کنی براش💲🎃")
            except Exception:
                pass
    except Exception as e:
        session.rollback()
        logger.warning("register group failed: %s", e)
    finally:
        session.close()
    if trigger_lucky_bag:
        await post_lucky_bag_event(context, chat.id)


# ── کیف روب پوینت: اتفاق رندوم گروهی؛ تو گپ‌های شلوغ خودش سروکله‌اش پیدا میشه ──
LUCKY_BAG_MESSAGE_THRESHOLD = 40      # این‌قدر پیام تو گپ رد و بدل بشه، شانسش رو امتحان می‌کنیم
LUCKY_BAG_COOLDOWN_MINUTES = 60       # حداقل فاصله بین دو کیف تو یک گپ
LUCKY_BAG_TRIGGER_CHANCE = 0.35       # حتی وقتی شرایط جوره، فقط با این احتمال واقعاً می‌افته
LUCKY_BAG_EXPIRE_MINUTES = 10         # اگه کسی بازش نکنه، بعد این‌مدت جمعش می‌کنیم
LUCKY_BAG_OUTCOMES = [
    # (وزن شانس, حداقل مبلغ, حداکثر مبلغ) — مبلغ منفی یعنی از موجودی کم میشه
    (20, 0, 0),
    (40, 500, 2000),
    (25, 2000, 6000),
    (10, 6000, 12000),
    (5, -3000, -500),
]

def roll_lucky_bag_amount():
    weights = [w for w, _, _ in LUCKY_BAG_OUTCOMES]
    _, lo, hi = random.choices(LUCKY_BAG_OUTCOMES, weights=weights, k=1)[0]
    if lo == hi:
        return lo
    step = 50
    return random.randint(lo // step, hi // step) * step

def lucky_bag_keyboard(bag_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🎒 بازش می‌کنم", callback_data=f"luckybag:open:{bag_id}"),
        InlineKeyboardButton("🙅 بازش نمی‌کنم", callback_data=f"luckybag:skip:{bag_id}"),
    ]])

async def post_lucky_bag_event(context, chat_id):
    try:
        session = get_session()
        try:
            bag = RubyLuckyBag(chat_id=chat_id, status='pending')
            session.add(bag); session.commit(); bag_id = bag.id
        finally:
            session.close()
        msg = await context.bot.send_message(
            chat_id=chat_id,
            text="🎒 یه کیف روب پوینت وسط گپ افتاده!\n\n❓ بازش می‌کنی؟ شانسیه... ممکنه جایزه بگیری، ممکنه هم یه‌کم ازت کم بشه!",
            reply_markup=lucky_bag_keyboard(bag_id),
        )
        session = get_session()
        try:
            bag = session.get(RubyLuckyBag, bag_id)
            if bag:
                bag.message_id = msg.message_id
                session.commit()
        finally:
            session.close()
        if context.application and context.application.job_queue:
            context.application.job_queue.run_once(
                expire_lucky_bag_job, LUCKY_BAG_EXPIRE_MINUTES * 60,
                data={'bag_id': bag_id, 'chat_id': chat_id, 'message_id': msg.message_id},
                name=f"luckybag-expire-{bag_id}",
            )
    except Exception as e:
        logger.warning("post lucky bag failed in %s: %s", chat_id, e)

async def expire_lucky_bag_job(context):
    data = context.job.data
    session = get_session()
    try:
        bag = session.get(RubyLuckyBag, data['bag_id'])
        if not bag or bag.status != 'pending':
            return
        bag.status = 'expired'
        session.commit()
    finally:
        session.close()
    try:
        await context.bot.edit_message_text(chat_id=data['chat_id'], message_id=data['message_id'], text="🎒 کیف روب پوینت رو کسی برنداشت... موند برای دفعه‌ی بعد 😌")
    except Exception:
        pass

async def lucky_bag_button(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if len(parts) != 3:
        return
    _, action, bag_s = parts
    try:
        bag_id = int(bag_s)
    except Exception:
        return

    if not await require_membership(update, context):
        return

    session = get_session()
    try:
        bag = session.query(RubyLuckyBag).filter(
            RubyLuckyBag.id == bag_id
        ).with_for_update().first()
        if not bag:
            await q.answer("این کیف پیدا نشد.", show_alert=True)
            return

        user = get_or_create_user(session, q.from_user)
        raw_skipped = (bag.skipped_user_ids or "").strip()
        skipped_ids = {x for x in raw_skipped.split(",") if x}

        if action == 'skip':
            if bag.status != 'pending':
                await q.answer("این کیف دیگر قابل انتخاب نیست.", show_alert=True)
                return
            skipped_ids.add(str(user.telegram_id))
            bag.skipped_user_ids = ",".join(sorted(skipped_ids))
            session.commit()
            await q.answer("🙅 ثبت شد؛ تو دیگر نمی‌تونی این کیف را باز کنی.")
            return

        if action != 'open':
            return

        if bag.status != 'pending':
            await q.answer("😅 دیر کردی، یکی دیگه زودتر بازش کرد.", show_alert=True)
            return

        if str(user.telegram_id) in skipped_ids:
            await q.answer("🙅 تو قبلاً برای این کیف «بازش نمی‌کنم» زدی و دیگه نمی‌تونی بازش کنی.", show_alert=True)
            return

        amount = roll_lucky_bag_amount()
        if amount < 0 and (user.fox_points or 0) < abs(amount):
            amount = -int(user.fox_points or 0)

        user.fox_points = (user.fox_points or 0) + amount
        bag.status = 'opened'
        bag.winner_id = user.telegram_id
        bag.amount = amount

        total_opened = int(session.query(RubyLuckyBag).filter(
            RubyLuckyBag.winner_id == user.telegram_id,
            RubyLuckyBag.status == 'opened'
        ).count()) + 1

        display = user_mention(user)
        session.commit()
    finally:
        session.close()

    await q.answer()
    if amount > 0:
        prize = f"+{amount:,} روب‌پوینت 🪙"
    elif amount < 0:
        prize = f"-{abs(amount):,} روب‌پوینت 🪙"
    else:
        prize = "0 روب‌پوینت 🪙"

    result_text = (
        f"{display} یک کیف را باز کرد\n"
        f"جایزه کیف🎁: {prize}\n"
        f"مجموع کیف های باز کرده💼: {total_opened:,}"
    )
    try:
        await q.message.edit_text(result_text)
    except Exception:
        pass


def injured_fox_interval_seconds(city_level):
    """فاصلهٔ زمانی روباه زخمی بر اساس سطح شهر روبی: پایه ۱۲۰ دقیقه، هر سطح ۵ دقیقه زودتر."""
    level = max(1, int(city_level or 1))
    minutes = INJURED_FOX_BASE_INTERVAL_MINUTES - INJURED_FOX_LEVEL_REDUCTION_MINUTES * (level - 1)
    minutes = max(INJURED_FOX_MIN_INTERVAL_MINUTES, minutes)
    return minutes * 60


def _resume_delay(model, chat_id, interval):
    """ثانیه‌ی باقی‌مانده تا رویداد بعدیِ یک گپ، از روی زمان آخرین رویداد ثبت‌شده در دیتابیس.
    اگه رویدادی نبوده یا موعدش گذشته باشه، یه تأخیر کوتاه تصادفی (۵ تا ۱۲۰ ثانیه) برمی‌گردونه تا گپ‌ها هم‌زمان نشن."""
    session = get_session()
    try:
        row = (session.query(model.created_at).filter(model.chat_id == chat_id)
               .order_by(model.created_at.desc()).first())
    except Exception:
        row = None
    finally:
        session.close()
    if row and row[0] is not None:
        remaining = interval - (now_utc() - aware(row[0])).total_seconds()
        if remaining > 0:
            return int(remaining) + 1
    return random.randint(5, min(interval, 120))


def schedule_injured_fox_job(application, chat_id, city_level=1, first_delay=None):
    """جاب روباه زخمی مخصوص یک گپ را (دوباره) زمان‌بندی می‌کند؛ نسخهٔ قبلی همان گپ حذف می‌شود."""
    job_queue = application.job_queue if application else None
    if job_queue is None:
        return
    job_name = f"injured-fox-{chat_id}"
    for job in job_queue.get_jobs_by_name(job_name):
        job.schedule_removal()
    interval = injured_fox_interval_seconds(city_level)
    if first_delay is None:
        # کمی پخش تصادفی بین گپ‌ها تا همه دقیقاً هم‌زمان با هم روباه نفرستند.
        first_delay = random.randint(5, min(interval, 120))
    job_queue.run_repeating(
        post_injured_fox_job,
        interval=interval,
        first=first_delay,
        name=job_name,
        chat_id=chat_id,
        data={"chat_id": chat_id},
    )


def schedule_all_injured_fox_jobs(application):
    """موقع استارت ربات، برای همهٔ گپ‌های فعال، جاب روباه زخمی با فاصلهٔ متناسب با سطح شهرشان می‌سازد."""
    session = get_session()
    try:
        chats = session.query(GroupChat).filter(GroupChat.active == 1).all()
        rows = [(c.chat_id, c.city_level or 1) for c in chats]
    finally:
        session.close()
    for chat_id, city_level in rows:
        # تایمر از اول شروع نمی‌شه: از روی زمان آخرین روباهِ همین گپ ادامه می‌دیم (دیپلوی تایمر رو ریست نکنه).
        delay = _resume_delay(InjuredFox, chat_id, injured_fox_interval_seconds(city_level))
        schedule_injured_fox_job(application, chat_id, city_level, first_delay=delay)


async def post_injured_fox_job(context):
    if bot_is_off():
        return
    chat_id = context.job.chat_id
    if is_feature_disabled(chat_id, 'injured_fox'):
        return
    try:
        required = random.randint(1, 4)  # 1/2/3 = نجات در همان تلاش؛ 4 = هر سه تلاش ناموفق
        session = get_session()
        try:
            event = InjuredFox(chat_id=chat_id, required_attempts=required, attempts=0, status="pending", attempt_log="")
            session.add(event)
            session.commit()
            event_id = event.id
        finally:
            session.close()

        with open(INJURED_FOX_TRAPPED_IMAGE, "rb") as photo:
            msg = await context.bot.send_photo(
                chat_id=chat_id,
                photo=InputFile(photo),
                caption=injured_fox_text(0),
                reply_markup=injured_fox_keyboard(event_id),
            )
        session = get_session()
        try:
            event = session.get(InjuredFox, event_id)
            if event:
                event.message_id = msg.message_id
                session.commit()
        finally:
            session.close()
    except Exception as e:
        logger.warning("post injured fox failed in %s: %s", chat_id, e)
        # گروهی که ربات ازش حذف شده/پاک شده: غیرفعالش کن و جابش رو بردار تا هر ۲ ساعت خطا نده.
        _msg = str(e).lower()
        if isinstance(e, Forbidden) or "chat not found" in _msg or "bot was kicked" in _msg or "bot is not a member" in _msg:
            try:
                for _j in context.application.job_queue.get_jobs_by_name(f"injured-fox-{chat_id}"):
                    _j.schedule_removal()
                _s = get_session()
                try:
                    _gc = _s.get(GroupChat, chat_id)
                    if _gc:
                        _gc.active = 0
                    _s.commit()
                finally:
                    _s.close()
                logger.info("chat %s deactivated (bot removed)", chat_id)
            except Exception:
                logger.exception("deactivate chat %s failed", chat_id)


# ---------- جغد روبی: هر ۲ ساعت (۱۲۰ دقیقه) یک جغد مرموز می‌آید؛ اولی که رمز را ریپلای کند می‌بردش ----------
OWL_INTERVAL_SECONDS = 120 * 60     # ۲ ساعت
OWL_CATCH_WINDOW_SECONDS = 120
OWL_DAILY_LIMIT = 7

def make_owl_math():
    # رمز جغد: جمع دو عدد پنج‌رقمی (مثلاً 40001 + 50006)؛ جواب در دیتابیس ذخیره می‌شود.
    a = random.randint(10000, 49999)
    b = random.randint(10000, 49999)
    return f"{a} + {b}", str(a + b)


OWL_OPTIONS_COUNT = 6
_OWL_WRONG_TRIES = {}   # owl_id -> {user_id}  (هر کاربر برای هر جغد فقط یک شانس داره)


def make_owl_options(answer):
    """۶ گزینه: یکی جواب درست و ۵ تای دیگه اشتباه ولی شبیه جواب (به‌هم‌ریخته)."""
    ans = int(answer)
    wrong = set()
    deltas = [1, -1, 10, -10, 100, -100, 1000, -1000, 10000, -10000, 2, -2, 9, -9, 11, -11, 90, -90, 110, -110]
    random.shuffle(deltas)
    for d in deltas:
        v = ans + d
        if v > 0 and v != ans:
            wrong.add(v)
        if len(wrong) >= OWL_OPTIONS_COUNT - 1:
            break
    while len(wrong) < OWL_OPTIONS_COUNT - 1:
        v = ans + random.randint(-5000, 5000)
        if v > 0 and v != ans:
            wrong.add(v)
    opts = list(wrong) + [ans]
    random.shuffle(opts)
    return [str(o) for o in opts]


def owl_keyboard(owl_id, answer):
    opts = make_owl_options(answer)
    rows = [
        [InlineKeyboardButton(opts[i], callback_data=f"owlans:{owl_id}:{opts[i]}") for i in range(0, 3)],
        [InlineKeyboardButton(opts[i], callback_data=f"owlans:{owl_id}:{opts[i]}") for i in range(3, 6)],
    ]
    return InlineKeyboardMarkup(rows)

def normalize_math_answer(value):
    if value is None:
        return ""
    value = str(value).strip().replace(",", "").replace("٬", "").replace(" ", "")
    return value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))

def owl_daily_caught_count(session, user_id, now=None):
    now = now or now_utc()
    # روز بازی بر اساس UTC محاسبه می‌شود تا ری‌استارت/دیپلوی باعث ریست شدن شمارنده نشود.
    start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    return int(session.query(RubyOwl).filter(
        RubyOwl.winner_id == int(user_id),
        RubyOwl.status == "caught",
        RubyOwl.created_at >= start,
    ).count())

def owl_next_remaining_seconds(session, chat_id):
    latest = (session.query(RubyOwl)
              .filter(RubyOwl.chat_id == chat_id)
              .order_by(RubyOwl.created_at.desc())
              .first())
    if not latest or not latest.created_at:
        return OWL_INTERVAL_SECONDS
    remaining = OWL_INTERVAL_SECONDS - int((now_utc() - aware(latest.created_at)).total_seconds())
    return max(0, remaining)

def format_minutes_seconds(seconds):
    seconds = max(0, int(seconds))
    return seconds // 60, seconds % 60


def schedule_owl_job(application, chat_id, first_delay=None):
    """جاب جغد مخصوص یک گپ را (دوباره) زمان‌بندی می‌کند؛ نسخهٔ قبلی همان گپ حذف می‌شود."""
    job_queue = application.job_queue if application else None
    if job_queue is None:
        return
    job_name = f"owl-{chat_id}"
    for job in job_queue.get_jobs_by_name(job_name):
        job.schedule_removal()
    if first_delay is None:
        first_delay = random.randint(5, min(OWL_INTERVAL_SECONDS, 120))
    job_queue.run_repeating(
        post_owl_job,
        interval=OWL_INTERVAL_SECONDS,
        first=first_delay,
        name=job_name,
        chat_id=chat_id,
        data={"chat_id": chat_id},
    )


def schedule_all_owl_jobs(application, first_delay=None):
    """موقع استارت ربات، برای همهٔ گپ‌های فعال، جاب جغد می‌سازد.
    first_delay=5 یعنی همون لحظه‌ی دیپلوی، اولین جغد تقریباً فوری میاد (برای فعال‌سازی این آپدیت)."""
    session = get_session()
    try:
        chat_ids = [c.chat_id for c in session.query(GroupChat).filter(GroupChat.active == 1).all()]
    finally:
        session.close()
    for chat_id in chat_ids:
        # first_delay=None → از روی زمان آخرین جغدِ همین گپ ادامه می‌دیم؛ عدد ثابت فقط برای فعال‌سازی دستیه.
        delay = first_delay if first_delay is not None else _resume_delay(RubyOwl, chat_id, OWL_INTERVAL_SECONDS)
        schedule_owl_job(application, chat_id, first_delay=delay)


OWL_IMAGE = os.path.join(BASE_DIR, "owl_night.jpg")


def owl_text(equation):
    return (
        "<b>یک جغد مرموز و پیر پیدا شد🦉</b>\n\n"
        f"<b>رمز: <tg-spoiler>{equation}</tg-spoiler></b>\n\n"
        "<b>جواب درست رو از بین گزینه‌های زیر انتخاب کن؛ اولین نفری که گزینه‌ی درست رو بزنه جغد مال اونه🔖🦉</b>\n\n"
        "<b>این جغد 120 ثانیه وقت گرفتن دارد وگرنه میپرد...</b>"
    )


async def owl_edit_panel(bot, chat_id, message_id, text):
    """پنل جغد عکس‌دار است؛ کپشنش ادیت می‌شود (اگه عکس نبود، متن)."""
    try:
        await bot.edit_message_caption(chat_id=chat_id, message_id=message_id, caption=text, reply_markup=None)
        return True
    except Exception:
        pass
    try:
        await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, reply_markup=None)
        return True
    except Exception:
        return False


async def post_owl_job(context):
    if bot_is_off():
        return
    chat_id = context.job.chat_id
    if is_feature_disabled(chat_id, 'owl'):
        return
    try:
        equation, answer = make_owl_math()
        session = get_session()
        try:
            owl = RubyOwl(chat_id=chat_id, code_emoji=answer, status="pending")
            session.add(owl)
            session.commit()
            owl_id = owl.id
        finally:
            session.close()
        # همه‌چیز توی یک پنل: متن + ۶ دکمه‌ی گزینه
        kb = owl_keyboard(owl_id, answer)
        msg = None
        if os.path.exists(OWL_IMAGE):
            try:
                with open(OWL_IMAGE, "rb") as _f:
                    msg = await context.bot.send_photo(
                        chat_id=chat_id, photo=_f, caption=owl_text(equation),
                        parse_mode="HTML", reply_markup=kb,
                    )
            except Exception as _e:
                logger.warning("owl photo failed in %s: %s", chat_id, _e)
                msg = None
        if msg is None:
            msg = await context.bot.send_message(
                chat_id=chat_id, text=owl_text(equation), parse_mode="HTML", reply_markup=kb,
            )
        session = get_session()
        try:
            owl = session.get(RubyOwl, owl_id)
            if owl:
                owl.message_id = msg.message_id
                session.commit()
        finally:
            session.close()
        if context.application and context.application.job_queue:
            context.application.job_queue.run_once(
                expire_owl_job, OWL_CATCH_WINDOW_SECONDS, data={"owl_id": owl_id}
            )
    except Exception as e:
        logger.warning("post owl failed in %s: %s", chat_id, e)


async def expire_owl_job(context):
    data = context.job.data
    session = get_session()
    try:
        owl = session.get(RubyOwl, data["owl_id"])
        if not owl or owl.status != "pending":
            return
        owl.status = "expired"
        session.commit()
        chat_id, message_id = owl.chat_id, owl.message_id
    finally:
        session.close()
    _OWL_WRONG_TRIES.pop(data["owl_id"], None)
    if not await owl_edit_panel(context.bot, chat_id, message_id, "🦉 جغد پرید... کسی نتونست بگیرتش."):
        try:
            await context.bot.send_message(chat_id=chat_id, text="🦉 جغد پرید...", reply_to_message_id=message_id)
        except Exception:
            pass


async def handle_owl_catch_text(update, context):
    """دیگه جغد با ریپلای گرفته نمی‌شه؛ فقط با دکمه‌ها (owl_answer_button)."""
    return False


async def owl_answer_button(update, context):
    """کاربر یکی از ۶ گزینه‌ی جغد رو زد. اولین نفری که گزینه‌ی درست رو بزنه جغد مال اونه."""
    q = update.callback_query
    try:
        _, owl_id_s, chosen = q.data.split(":", 2)
        owl_id = int(owl_id_s)
    except Exception:
        await q.answer("درخواست نامعتبر است.", show_alert=True)
        return
    # عضو کانال‌های اجباری نباشه: نه جغد، نه هیچی (پیام گروه دست نمی‌خوره)
    if not await require_membership(update, context):
        return
    tg_user = q.from_user
    chosen = normalize_math_answer(chosen)

    session = get_session()
    try:
        owl = (session.query(RubyOwl).filter(RubyOwl.id == owl_id).with_for_update().first())
        if not owl or owl.status != "pending":
            if owl and owl.status == "caught":
                await q.answer("🦉 این جغد قبلاً توسط یک نفر دیگه گرفته شد.", show_alert=True)
            else:
                await q.answer("🦉 این جغد پرید...", show_alert=True)
            return

        tries = _OWL_WRONG_TRIES.setdefault(owl_id, set())
        if tg_user.id in tries:
            await q.answer("❌ تو یک بار اشتباه زدی؛ برای این جغد فقط یک شانس داشتی.", show_alert=True)
            return

        if chosen != normalize_math_answer(owl.code_emoji):
            tries.add(tg_user.id)
            await q.answer("❌ جواب اشتباه بود!", show_alert=True)
            return

        get_or_create_user(session, tg_user)
        # قفل ردیف کاربر برای جلوگیری از دور زدن سقف روزانه
        user = session.query(User).filter(User.telegram_id == tg_user.id).with_for_update().first()
        daily_count = owl_daily_caught_count(session, user.telegram_id)
        if daily_count >= OWL_DAILY_LIMIT:
            # جغد مصرف نمی‌شه؛ بقیه هنوز می‌تونن بگیرنش
            await q.answer(
                f"⛔ سهمیه شکار جغد امروزت کامل شده ({daily_count}/{OWL_DAILY_LIMIT}). فردا دوباره بیا 🦉",
                show_alert=True)
            return

        owl.status = "caught"
        owl.winner_id = tg_user.id
        user.owl_catch_count = (user.owl_catch_count or 0) + 1
        total_owls = int(user.owl_catch_count or 0)
        daily_count += 1
        remaining = owl_next_remaining_seconds(session, owl.chat_id)
        minutes, seconds = format_minutes_seconds(remaining)
        chat_id, message_id = owl.chat_id, owl.message_id
        session.commit()
        actor = user_mention(user)
        text = (
            f"{actor} +1جغد را به دام انداخت🕸🦉\n"
            f"مجموع جغد ها: {total_owls:,}\n"
            f"تعداد {daily_count}/{OWL_DAILY_LIMIT}\n"
            f"🦉❄️ جغد توی برف گیر کرده؛ می‌رسه تا {minutes} دقیقه و {seconds} ثانیه دیگر..."
        )
    finally:
        session.close()

    _OWL_WRONG_TRIES.pop(owl_id, None)
    await q.answer("🦉 جغد مال تو شد!")
    if not await owl_edit_panel(context.bot, chat_id, message_id, text):
        try:
            await context.bot.send_message(chat_id=chat_id, text=text, reply_to_message_id=message_id)
        except Exception:
            pass


def build_owl_leaderboard_text(session, page=1):
    OWL_TITLES = {1: "👑 جغدشاه", 2: "🥈 جغدگیر برتر", 3: "🥉 جغدگیر توانا"}
    users = (session.query(User)
             .filter(User.owl_catch_count > 0, _no_admins())
             .order_by(User.owl_catch_count.desc(), User.telegram_id.asc())
             .limit(LEADERBOARD_LIMIT).all())
    entries = []
    for i, u in enumerate(users, 1):
        title = OWL_TITLES.get(i)
        prefix = f"{title} " if title else ""
        entries.append(f"{i}. {prefix}{user_mention(u)} — {int(u.owl_catch_count or 0):,} جغد🦉")
    return _render_leaderboard_page("🦉 لیدر برد جغد روبی", entries, page)


def owl_leaderboard_keyboard(page, total_pages):
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("⬅️ قبلی", callback_data=f"owllb:{page-1}"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("بعدی ➡️", callback_data=f"owllb:{page+1}"))
    rows = [nav] if nav else []
    return InlineKeyboardMarkup(rows) if rows else None


async def owl_command(update, context):
    if not await require_membership(update, context): return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        caught_today = owl_daily_caught_count(session, user.telegram_id)
        remaining = owl_next_remaining_seconds(session, update.effective_chat.id) if update.effective_chat and update.effective_chat.type in ("group", "supergroup") else OWL_INTERVAL_SECONDS
    finally:
        session.close()
    minutes, seconds = format_minutes_seconds(remaining)
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🏆 لیدر برد جغد روبی", callback_data="owllb:1")]])
    await update.message.reply_text(
        "🦉 هر ۲ ساعت یک جغد مرموز و پیر تو گپ پیدا می‌شه؛ هر کی سریع‌تر گزینه‌ی درستِ جواب جمع رو بزنه، می‌بردش.\n\n"
        f"🦉 جغدهای شکارشده توسط تو امروز: {caught_today}/{OWL_DAILY_LIMIT}\n"
        f"🦉❄️ جغد توی برف گیر کرده؛ می‌رسه تا: {minutes} دقیقه و {seconds} ثانیه",
        reply_markup=kb, **reply_kwargs(update.message)
    )


async def owl_leaderboard_button(update, context):
    q = update.callback_query
    try:
        page = int(q.data.split(":")[1])
    except Exception:
        page = 1
    session = get_session()
    try:
        text, page, total_pages = build_owl_leaderboard_text(session, page)
    finally:
        session.close()
    kb = owl_leaderboard_keyboard(page, total_pages)
    await q.answer()
    try:
        await q.message.edit_text(text, reply_markup=kb)
    except Exception as e:
        if 'not modified' not in str(e).lower():
            logger.warning("owl leaderboard edit failed: %s", e)


# ---------- انتقال جغد 🦉 ----------

async def owl_transfer_command(update, context):
    if not await require_membership(update, context):
        return
    if not update.message.reply_to_message or not update.message.reply_to_message.from_user:
        await update.message.reply_text("👥 برای انتقال، روی پیام کاربر موردنظر ریپلای کن و بنویس: انتقال جغد 1", **reply_kwargs(update.message))
        return
    raw_amount = context.args[-1] if context.args else context.user_data.pop("owl_transfer_amount", None)
    if raw_amount is None:
        await update.message.reply_text("فرمت: انتقال جغد 1", **reply_kwargs(update.message))
        return
    try:
        amount = parse_amount(raw_amount)
    except ValueError:
        await update.message.reply_text("❌ مقدار انتقال باید عدد باشد.", **reply_kwargs(update.message))
        return
    target = update.message.reply_to_message.from_user
    if target.id == update.effective_user.id or target.is_bot:
        await update.message.reply_text("❌ انتقال به خودت یا ربات مجاز نیست.", **reply_kwargs(update.message))
        return
    if amount <= 0:
        await update.message.reply_text("❌ مقدار انتقال باید حداقل ۱ جغد باشد.", **reply_kwargs(update.message))
        return
    session = get_session()
    try:
        sender = get_or_create_user(session, update.effective_user)
        receiver = get_or_create_user(session, target)
        if int(sender.owl_catch_count or 0) < amount:
            await update.message.reply_text(f"❌ جغد کافی نداری. موجودی: {int(sender.owl_catch_count or 0):,} 🦉", **reply_kwargs(update.message))
            return
        session.commit()
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تایید", callback_data=f"owltransfer:yes:{sender.telegram_id}:{receiver.telegram_id}:{amount}"), InlineKeyboardButton("❌ لغو", callback_data=f"owltransfer:no:{sender.telegram_id}:{receiver.telegram_id}:{amount}")]])
        await update.message.reply_text(
            f"🦉 انتقال جغد\n\n🦊 فرستنده: {mention_of(sender.telegram_id, sender.first_name or sender.telegram_id)}\n👤 گیرنده: {mention_of(receiver.telegram_id, receiver.first_name or receiver.telegram_id)}\n🔢 مقدار: {amount:,} 🦉\n\nتایید می‌کنی؟",
            reply_markup=kb, **reply_kwargs(update.message)
        )
    finally:
        session.close()


async def owl_transfer_button(update, context):
    q = update.callback_query
    try:
        _, action, sender_s, receiver_s, amount_s = q.data.split(":")
        sender_id, receiver_id, amount = int(sender_s), int(receiver_s), int(amount_s)
    except Exception:
        return
    if q.from_user.id != sender_id:
        await q.answer("⛔ این انتقال برای کاربر دیگری است.", show_alert=True)
        return
    session = get_session()
    try:
        sender = session.get(User, sender_id)
        receiver = session.get(User, receiver_id)
        if not sender or not receiver:
            await q.answer("کاربر پیدا نشد.", show_alert=True); return
        if action == "no":
            await q.answer("انتقال لغو شد.")
            await q.message.edit_text("❌ انتقال جغد لغو شد.")
            return
        if int(sender.owl_catch_count or 0) < amount:
            await q.answer("جغد کافی نیست.", show_alert=True); return
        sender.owl_catch_count -= amount
        receiver.owl_catch_count = (receiver.owl_catch_count or 0) + amount
        session.commit()
        await q.answer("✅ انتقال انجام شد!")
        await q.message.edit_text(f"✅ {amount:,} 🦉 جغد با موفقیت انتقال یافت.\n👤 گیرنده: {user_mention(receiver)}")
        await notify_user_private(context.bot, receiver.telegram_id, f"🦉 {amount:,} جغد از طرف {user_mention(sender)} برای شما ارسال شد.")
    finally:
        session.close()


async def injured_fox_button(update, context):
    q = update.callback_query
    try:
        _, action, event_id_s = q.data.split(":")
        event_id = int(event_id_s)
    except Exception:
        await q.answer("درخواست نامعتبر است.", show_alert=True)
        return
    if action != "rescue":
        return
    if not await require_membership(update, context):
        return

    session = get_session()
    try:
        event = session.get(InjuredFox, event_id)
        if event and event.status == "pending" and (now_utc() - aware(event.created_at)).total_seconds() > INJURED_FOX_EVENT_TIMEOUT:
            event.status = "dead"
            session.commit()
        if not event or event.status != "pending":
            await q.answer("این روباه دیگر قابل نجات نیست.", show_alert=True)
            return
        if event.attempts >= 3:
            await q.answer("تمام تلاش‌ها انجام شده است.", show_alert=True)
            return

        user = get_or_create_user(session, q.from_user)
        if (user.fox_points or 0) < INJURED_FOX_COST:
            await q.answer("❌ برای نجات روباه حداقل 10 روب‌پوینت لازم داری.", show_alert=True)
            return

        user.fox_points -= INJURED_FOX_COST
        event.attempts += 1
        attempt = event.attempts
        actor = user_mention(user)
        log = (event.attempt_log or "")
        event.attempt_log = (log + "\n" if log else "") + f"تلاش {attempt}: {actor} (آیدی {user.telegram_id})"

        if attempt >= event.required_attempts and attempt <= 3:
            event.status = "rescued"
            event.rescuer_id = user.telegram_id
            user.fox_rescued_count = (user.fox_rescued_count or 0) + 1
            user.injured_fox_stock = (user.injured_fox_stock or 0) + 1
            reward = random.randint(INJURED_FOX_REWARD_MIN, INJURED_FOX_REWARD_MAX)
            claims = random.randint(1, INJURED_FOX_MAX_CLAIMS)
            user.fox_points += reward
            user.fox_claim_count = (user.fox_claim_count or 0) + claims
            bump_city_stat(session, event.chat_id, city_rescued_total=1, city_claim_total=claims)
            session.commit()
            rescuer_name = user_mention(user)
            text = (
                f"🦊 روباه زخمی پس از {attempt} تلاش نجات پیدا کرد 😇🦊\n\n"
                f"👤 {rescuer_name} روباه زخمی را نجات داد.\n\n"
                f"💝 پاداش ⬇️\n"
                f"┘─ +{reward:,} روب‌پوینت 🪙\n"
                f"┘─ روباه زخمی برای شما {claims} بار روب روب کرد 🐾\n\n📋 تلاش‌ها:\n{event.attempt_log}"
            )
            message_id = event.message_id
        else:
            if attempt == 1:
                text = injured_fox_text(1) + f"\n\n🏹 شکارچی درحال نزدیک شدن است و روباه هنوز نجات پیدا نکرده 😢\n\n📋 تلاش‌ها:\n{event.attempt_log}"
            elif attempt == 2:
                text = injured_fox_text(2) + f"\n\n🐺 گله گرگ به روباه زخمی درحال نزدیک شدن است و کسی روباه زخمی را نجات نداد 😢\n\n📋 تلاش‌ها:\n{event.attempt_log}"
            else:
                event.status = "dead"
                text = f"💔 روباه در اثر افتادن در تله جان داد 😢\n\n📋 تلاش‌ها:\n{event.attempt_log}"
            session.commit()
            message_id = event.message_id
    finally:
        # مقادیر لازم را قبل از بستن session نگه می‌داریم؛ SQLAlchemy بعد از commit
        # ممکن است attributeهای event را expire کند.
        if event is None:
            final_status = "missing"
            final_chat_id = q.message.chat_id
            final_event_id = event_id
            final_message_id = None
        else:
            final_status = event.status
            final_chat_id = event.chat_id
            final_event_id = event.id
            final_message_id = message_id
        session.close()

    await q.answer("🦊 نجات موفق بود!" if final_status == "rescued" else "تلاش انجام شد.")
    try:
        if final_status == "rescued":
            # اول تلاش می‌کنیم همان پیام را از عکس «گرفتار» به عکس «نجات‌یافته»
            # تبدیل کنیم. برای بعضی نسخه‌ها/شرایط Telegram، ویرایش media ممکن
            # است خطا بدهد؛ در آن حالت حتماً fallback اجرا می‌شود تا کاربر
            # عکس نجات‌یافته + متن پاداش را از دست ندهد.
            try:
                with open(INJURED_FOX_RESCUED_IMAGE, "rb") as photo:
                    photo_input = InputFile(photo, filename=INJURED_FOX_RESCUED_IMAGE)
                    _cap, _cap_ents = extract_mentions(text)
                    media = InputMediaPhoto(media=photo_input, caption=_cap, caption_entities=_cap_ents)
                    await context.bot.edit_message_media(
                        chat_id=final_chat_id,
                        message_id=final_message_id,
                        media=media,
                        reply_markup=None,
                    )
            except Exception as edit_error:
                logger.warning("edit rescued fox media failed; using send fallback: %s", edit_error)
                # fallback مطمئن: پیام قدیمی را حذف و پیام نجات را با عکس دوم می‌فرستیم.
                try:
                    await context.bot.delete_message(
                        chat_id=final_chat_id, message_id=final_message_id
                    )
                except Exception as delete_error:
                    logger.warning("could not delete trapped fox message: %s", delete_error)
                with open(INJURED_FOX_RESCUED_IMAGE, "rb") as photo:
                    await context.bot.send_photo(
                        chat_id=final_chat_id,
                        photo=InputFile(photo, filename=INJURED_FOX_RESCUED_IMAGE),
                        caption=text,
                    )
        elif final_status == "dead":
            await context.bot.edit_message_caption(
                chat_id=final_chat_id,
                message_id=final_message_id,
                caption=text,
                reply_markup=None,
            )
        else:
            await context.bot.edit_message_caption(
                chat_id=final_chat_id,
                message_id=final_message_id,
                caption=text,
                reply_markup=injured_fox_keyboard(final_event_id),
            )
    except Exception as e:
        logger.warning("update injured fox message failed: %s", e)
    if final_status == "rescued":
        await maybe_level_up_city(context, final_chat_id)

# ---------- بانک روبی ----------

BANK_OPEN_COST = 5000
BANK_CHANGE_COST = 1000
BANK_INTEREST_RATE = 0.03
BANK_INTEREST_INTERVAL_SECONDS = 12 * 60 * 60

def ensure_bank(session, user):
    account = session.query(BankAccount).filter(BankAccount.user_id == user.telegram_id).first()
    if account is None:
        if (user.fox_points or 0) < BANK_OPEN_COST:
            return None, False
        user.fox_points -= BANK_OPEN_COST
        import secrets
        for _ in range(20):
            number = ''.join(str(secrets.randbelow(10)) for _ in range(12))
            if not session.get(BankAccount, number): break
        account = BankAccount(account_number=number, user_id=user.telegram_id, balance=0, last_interest_at=now_utc(), last_card_transfer_at=None)
        session.add(account)
        session.flush()
        session.add(BankTransaction(account_number=number, direction='fee', amount=BANK_OPEN_COST, description='افتتاح شعبه بانک'))
    return account, True

def apply_bank_interest(account, session):
    # سود ۳٪ (با اسکین خون‌آشامی ۵٪) به ازای هر 12 ساعت کامل؛ اگر چند بازه گذشته باشد، سود مرکب اعمال می‌شود.
    now = now_utc()
    try:
        _owner = session.get(User, account.user_id)
        rate = vip_bank_rate(_owner) if _owner else BANK_INTEREST_RATE
    except Exception:
        rate = BANK_INTEREST_RATE
    if not account.last_interest_at:
        account.last_interest_at = now
        return 0
    elapsed=(now-aware(account.last_interest_at)).total_seconds()
    if elapsed < BANK_INTEREST_INTERVAL_SECONDS or account.balance <= 0:
        return 0
    periods=int(elapsed//BANK_INTEREST_INTERVAL_SECONDS)
    gain=int(account.balance*((1+rate)**periods-1))
    if gain>0:
        account.balance += gain
        session.add(BankTransaction(
            account_number=account.account_number,
            direction='interest',
            amount=gain,
            description=f'سود بانکی {periods} بازه 12 ساعته'
        ))
    account.last_interest_at=now
    return gain

def bank_keyboard(account):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('➖ برداشت',callback_data=f'bank:withdraw:{account.user_id}'), InlineKeyboardButton('➕ واریز',callback_data=f'bank:deposit:{account.user_id}')],
        [InlineKeyboardButton('💳 کارت به کارت روبی🦊',callback_data=f'bank:transfer:{account.user_id}'), InlineKeyboardButton('📃 تراکنش‌ها',callback_data=f'bank:transactions:{account.user_id}')],
        [InlineKeyboardButton('➿ تغییر حساب روبی',callback_data=f'bank:change:{account.user_id}')],
    ])

def bank_text(user, account):
    principal=int(account.balance or 0)
    _rate = vip_bank_rate(user)
    estimated=int(principal * _rate)
    total=principal + estimated
    return (f'🦊 بانک روبی 🏦\n\n💳 شماره کارت (برای کپی لمس کن): {account.account_number}\n👤 به نام: {user_mention(user)}\n\n💰 موجودی حساب: {principal:,} روب‌پوینت\n\n🤑 محاسبه سود دوره بعد\n┘─ درصد سود: {int(round(_rate*100))}٪\n┘─ مبلغ سود: {estimated:,} روب‌پوینت\n┘─ مبلغ کل با سود: {total:,} روب‌پوینت\n┘─ زمان محاسبه: هر ۱۲ ساعت\n\n❗️ برای مدیریت حساب بانکی از گزینه‌های زیر استفاده کن.')

def bank_send_kwargs(user, account, extra_text=''):
    """متن پنل بانک + هر پسوندی که به آن اضافه شده را می‌سازد و entity کپی‌شدنی شماره کارت را هم می‌سازد."""
    text = bank_text(user, account) + extra_text
    clean, ents = compose_copyable(text, [account.account_number])
    return clean, ents

def parse_amount(raw):
    trans=str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
    s=str(raw).strip().lower().translate(trans).replace(',','').replace('٬','').replace('٫','.')
    mult=1
    for suffix, factor in (("میل",1_000_000),("m",1_000_000),("م",1_000_000),("کی",1_000),("کا",1_000),("k",1_000)):
        if s.endswith(suffix):
            mult=factor; s=s[:-len(suffix)]; break
    if not s.isdigit(): raise ValueError
    return int(s)*mult


async def bank_command(update,context):
    if not await require_membership(update,context): return
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        if await guard_fox_sickness(update, context, session, user): return
        if user.level<4:
            await update.message.reply_text('🔒 بانک روبی از لول 4 باز می‌شود.',**reply_kwargs(update.message)); return
        account,ok=ensure_bank(session,user)
        if not ok:
            await update.message.reply_text('❌ برای افتتاح شعبه بانک 5,000 روب‌پوینت لازم داری.',**reply_kwargs(update.message)); return
        apply_bank_interest(account,session); session.commit()
        clean,ents=bank_send_kwargs(user,account); kb=bank_keyboard(account)
    finally: session.close()
    await update.message.reply_text(clean,reply_markup=kb,entities=ents,**reply_kwargs(update.message))

async def bank_button(update,context):
    q=update.callback_query
    try: _,action,uid_s=q.data.split(':'); uid=int(uid_s)
    except: return
    if q.from_user.id!=uid: await q.answer('⛔ این پنل برای کاربر دیگری است.',show_alert=True); return
    session=get_session()
    try:
        user=get_or_create_user(session,q.from_user); account=session.query(BankAccount).filter(BankAccount.user_id==uid).first()
        if not account:
            await q.answer('ابتدا شعبه بانک را افتتاح کن.',show_alert=True); return
        apply_bank_interest(account,session); session.commit()
        if action=='withdraw':
            kb=InlineKeyboardMarkup([[InlineKeyboardButton('25٪',callback_data=f'bank:w:{uid}:25'),InlineKeyboardButton('50٪',callback_data=f'bank:w:{uid}:50')],[InlineKeyboardButton('75٪',callback_data=f'bank:w:{uid}:75'),InlineKeyboardButton('100٪',callback_data=f'bank:w:{uid}:100')],[InlineKeyboardButton('🔙 بازگشت',callback_data=f'bank:back:{uid}')]])
            await q.answer(); await q.message.edit_text('❗️ برای مدیریت حساب بانکی از گزینه‌های زیر استفاده کن.\n\n➖ درصد برداشت را انتخاب کن:',reply_markup=kb); return
        if action=='w': return
        if action=='back':
            context.user_data.pop('bank_action',None)
            await q.answer()
            _clean,_ents=bank_send_kwargs(user,account)
            await q.message.edit_text(_clean,reply_markup=bank_keyboard(account),entities=_ents); return
        if action=='deposit':
            context.user_data['bank_action']='deposit'; context.user_data['bank_panel_ref']=(q.message.chat_id,q.message.message_id); await q.answer()
            await q.message.edit_text('➕ مبلغ واریز را در جواب همین پنل بفرست.\nمثال: 50k / 50کا / 50میل / 50م / 50m',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت',callback_data=f'bank:back:{uid}')]])); return
        if action=='transfer':
            context.user_data['bank_action']='transfer'; context.user_data['bank_panel_ref']=(q.message.chat_id,q.message.message_id); await q.answer()
            await q.message.edit_text('🦊 کارت به کارت روبی 💳\n\n🔺 مبلغ و شماره حساب مقصد را در جواب همین پنل بفرست.\nمثال: 500 123456789000\n\n⏱ هر 5 دقیقه یک‌بار · کارمزد 5٪',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت',callback_data=f'bank:back:{uid}')]])); return
        if action=='transactions':
            rows=session.query(BankTransaction).filter(BankTransaction.account_number==account.account_number).order_by(BankTransaction.id.desc()).limit(10).all()
            txt='📃 آخرین تراکنش‌ها\n\n' + ('\n'.join(f"{r.created_at:%Y-%m-%d %H:%M} | {('به حساب ' + str(r.counterparty_user_id)) if r.direction in ('card_out','card_transfer_out') else ('از حساب ' + str(r.counterparty_user_id)) if r.counterparty_user_id else r.description or r.direction} | {r.amount:,} 🪙" for r in rows[:3]) if rows else 'تراکنشی ثبت نشده است.')
            _clean,_ents=bank_send_kwargs(user,account,'\n\n'+txt)
            await q.answer(); await q.message.edit_text(_clean,reply_markup=bank_keyboard(account),entities=_ents); return
        if action=='copy':
            await q.answer()
            await q.message.reply_text(f"📋 شماره حساب روبی برای کپی:\n`{account.account_number}`", parse_mode='Markdown')
            return
        if action=='change':
            if user.fox_points < BANK_CHANGE_COST:
                await q.answer('❌ برای تغییر شماره کارت ۱٬۰۰۰ روب‌پوینت لازم داری.',show_alert=True); return
            await q.answer()
            await q.message.reply_text(
                f'⚠️ آیا از تغییر شماره کارت خود مطمئن هستید؟\n\n💳 شماره فعلی: {account.account_number}\n💰 هزینه تغییر: {BANK_CHANGE_COST:,} روب‌پوینت',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ بله، تغییر بده',callback_data=f'bankchange:yes:{uid}'), InlineKeyboardButton('❌ خیر',callback_data=f'bankchange:no:{uid}')]]))
            return
    finally: session.close()

async def bank_change_confirm(update, context):
    q=update.callback_query
    try: _,action,uid_s=q.data.split(':'); uid=int(uid_s)
    except Exception: return
    if q.from_user.id != uid:
        await q.answer('⛔ این تأیید برای کاربر دیگری است.', show_alert=True); return
    if action == 'no':
        await q.answer('لغو شد.')
        try: await q.edit_message_text('❌ تغییر شماره کارت لغو شد.')
        except Exception: pass
        return
    session=get_session()
    try:
        user=session.get(User,uid); account=session.query(BankAccount).filter(BankAccount.user_id==uid).first()
        if not user or not account:
            await q.answer('حساب بانکی پیدا نشد.',show_alert=True); return
        if int(user.fox_points or 0) < BANK_CHANGE_COST:
            await q.answer('❌ روب‌پوینت کافی نیست.',show_alert=True); return
        import secrets
        oldnum=account.account_number
        newnum=''.join(str(secrets.randbelow(10)) for _ in range(12))
        while session.get(BankAccount,newnum): newnum=''.join(str(secrets.randbelow(10)) for _ in range(12))
        user.fox_points -= BANK_CHANGE_COST
        account.account_number=newnum
        session.query(BankTransaction).filter(BankTransaction.account_number==oldnum).update({BankTransaction.account_number:newnum}, synchronize_session=False)
        session.add(BankTransaction(account_number=newnum,direction='fee',amount=BANK_CHANGE_COST,description='هزینه تغییر شماره کارت'))
        session.commit()
    finally: session.close()
    await q.answer('✅ شماره کارت تغییر کرد.')
    try:
        await q.edit_message_text(f'✅ شماره کارت روبی با موفقیت تغییر کرد.\n\n💳 شماره کارت جدید (برای کپی لمس کن):\n`{newnum}`\n💸 هزینه: {BANK_CHANGE_COST:,} روب‌پوینت',parse_mode='Markdown')
    except Exception: pass

async def bank_deposit_confirm(update, context):
    q=update.callback_query
    try: _,action,uid_s=q.data.split(":"); uid=int(uid_s)
    except Exception: return
    if q.from_user.id!=uid:
        await q.answer("⛔ این تأیید برای کاربر دیگری است.",show_alert=True); return
    amount=context.user_data.get("pending_bank_deposit")
    if not amount:
        await q.answer("این واریز دیگر فعال نیست.",show_alert=True); return
    if action=="no":
        context.user_data.pop("pending_bank_deposit",None)
        await q.answer("لغو شد."); await q.message.edit_text("❌ واریز به بانک لغو شد."); return
    session=get_session()
    try:
        user=session.query(User).filter(User.telegram_id==uid).with_for_update().first()
        account=session.query(BankAccount).filter(BankAccount.user_id==uid).with_for_update().first()
        if not user or not account:
            context.user_data.pop("pending_bank_deposit",None)
            await q.answer("🏦 حساب بانکی پیدا نشد.",show_alert=True); return
        amount=int(amount)
        if amount<=0 or int(user.fox_points or 0)<amount:
            context.user_data.pop("pending_bank_deposit",None)
            await q.answer("❌ روب‌پوینت کافی نیست.",show_alert=True); return
        apply_bank_interest(account,session)
        user.fox_points=int(user.fox_points or 0)-amount
        account.balance=int(account.balance or 0)+amount
        session.add(BankTransaction(account_number=account.account_number,direction='deposit',amount=amount,description='واریز به بانک'))
        session.commit()
        context.user_data.pop("pending_bank_deposit",None)
        _clean,_ents=bank_send_kwargs(user,account,'\n\n➕ واریز انجام شد.')
        await q.answer("واریز انجام شد.")
        await q.message.edit_text(_clean,reply_markup=bank_keyboard(account),entities=_ents)
    finally: session.close()

async def bank_transfer_confirm(update, context):
    q=update.callback_query
    try: _,action,uid_s=q.data.split(":"); uid=int(uid_s)
    except Exception: return
    if q.from_user.id!=uid:
        await q.answer("⛔ این تأیید برای کاربر دیگری است.",show_alert=True); return
    pending=context.user_data.get("pending_bank_transfer")
    if not pending:
        await q.answer("این انتقال دیگر فعال نیست.",show_alert=True); return
    if action=="no":
        context.user_data.pop("pending_bank_transfer",None)
        await q.answer("لغو شد."); await q.message.edit_text("❌ کارت به کارت لغو شد."); return
    session=get_session()
    try:
        user=session.get(User,uid); account=session.query(BankAccount).filter(BankAccount.user_id==uid).first()
        dest=pending['dest']; amount=int(pending['amount']); fee=int(pending.get('fee', max(1,int(amount*BANK_CARD_TRANSFER_FEE_RATE))))
        total=int(pending.get('total', amount+fee)); target=session.get(BankAccount,dest)
        if not user or not account or not target or target.user_id==uid:
            await q.answer("❌ حساب مبدأ یا مقصد نامعتبر است.",show_alert=True); return
        left=seconds_left(account.last_card_transfer_at, BANK_CARD_TRANSFER_COOLDOWN)
        if left:
            await q.answer(f"❄️ کارت‌خوان یخ زده! {format_duration(left)} دیگه دوباره کار می‌کنه.",show_alert=True); return
        if account.balance<total:
            await q.answer("❌ موجودی بانک برای مبلغ + کارمزد کافی نیست.",show_alert=True); return
        target_user=session.get(User,target.user_id)
        account.balance-=total
        target.balance+=amount
        account.last_card_transfer_at=now_utc()
        session.add(BankTransaction(account_number=account.account_number,counterparty_account=dest,counterparty_user_id=target.user_id,direction='card_out',amount=amount,description=f'کارت به کارت (کارمزد 5٪: {fee:,})'))
        session.add(BankTransaction(account_number=account.account_number,direction='fee',amount=fee,description='کارمزد 5٪ کارت به کارت'))
        session.add(BankTransaction(account_number=dest,counterparty_account=account.account_number,counterparty_user_id=uid,direction='card_in',amount=amount,description='کارت به کارت'))
        session.commit(); context.user_data.pop('pending_bank_transfer',None)
        await q.answer("✅ کارت به کارت انجام شد!")
        await q.message.edit_text(
            f"✅ {amount:,} روب‌پوینت با موفقیت کارت به کارت شد.\n"
            f"💳 کارمزد 5٪: {fee:,}\n📤 مجموع کسرشده: {total:,}\n"
            f"💳 حساب مقصد: {dest}\n👤 گیرنده: {user_mention(target_user)}\n"
            f"🏦 موجودی جدید بانک: {account.balance:,}\n⏱ کارت به کارت بعدی: 5 دقیقه دیگر"
        )
        await notify_user_private(context.bot, target_user.telegram_id, f"💳 {amount:,} روب‌پوینت به حساب روبی شما واریز شد.\n👤 فرستنده: {user_mention(user)}\n💳 حساب شما: {dest}")
    finally: session.close()

async def bank_withdraw_button(update,context):
    q=update.callback_query
    _,_,uid_s,pct_s=q.data.split(':'); uid=int(uid_s); pct=int(pct_s)
    if q.from_user.id!=uid: await q.answer('⛔ این پنل برای تو نیست.',show_alert=True); return
    session=get_session()
    try:
        user=session.get(User,uid); account=session.query(BankAccount).filter(BankAccount.user_id==uid).first()
        amount=(account.balance*pct)//100
        if amount<=0: await q.answer('موجودی کافی نیست.',show_alert=True); return
        account.balance-=amount; user.fox_points+=amount; session.add(BankTransaction(account_number=account.account_number,direction='withdraw',amount=amount,description=f'برداشت {pct}%')); session.commit()
        _clean,_ents=bank_send_kwargs(user,account)
        await q.answer('برداشت انجام شد.'); await q.message.edit_text(_clean,reply_markup=bank_keyboard(account),entities=_ents)
    finally: session.close()

# ---------- فروشگاه گیفت روبی ----------

GIFT_TIERS = {
    "15": {
        "tier_label": "گیفت 15 استارزی",
        "price": 66850,
        "options": {
            "teddy": {"name": "تدی", "emoji": "🧸"},
            "heart": {"name": "قلب", "emoji": "💝"},
        },
    },
    "25": {
        "tier_label": "گیفت 25 استارزی",
        "price": 111500,
        "options": {
            "box": {"name": "کادو", "emoji": "🎁"},
            "rose": {"name": "گل رز", "emoji": "🌹"},
        },
    },
    "50": {
        "tier_label": "گیفت 50 استارزی",
        "price": 223000,
        "options": {
            "cake": {"name": "کیک", "emoji": "🎂"},
            "bouquet": {"name": "دسته گل", "emoji": "💐"},
            "rocket": {"name": "سفینه", "emoji": "🚀"},
            "champagne": {"name": "شامپاین", "emoji": "🍾"},
        },
    },
}
def current_gift_tier_price(tier_key, fallback):
    """Read the shared Mini App price table so admin edits apply to the bot too."""
    try:
        from database import engine as _shared_engine
        from sqlalchemy import text as _sql_text
        price_key = {"15":"stars_15", "25":"stars_25", "50":"stars_50"}.get(str(tier_key))
        if not price_key: return int(fallback)
        with _shared_engine.connect() as _conn:
            _row = _conn.execute(_sql_text("SELECT price_toman FROM miniapp_store_prices WHERE item_key=:k"), {"k":price_key}).first()
            if _row and _row[0] is not None: return int(_row[0])
    except Exception:
        pass
    return int(fallback)

GIFT_CARD_NUMBER = "6219861851160068"
GIFT_CARD_OWNER = "ظریفی"
GIFT_CHANNEL_USERNAME = "@foxfrenzy_gift"
GIFT_MAX_QTY = 20
GIFT_NO_TEXT_KEYBOARD = InlineKeyboardMarkup([[InlineKeyboardButton("🚫 بدون متن", callback_data="gift:notext:0:0")]])


def gift_option_label(tier, option_key):
    opt = GIFT_TIERS[tier]["options"][option_key]
    return f"{opt['emoji']} {opt['name']}"


def gift_shop_text():
    return "🎁 فروشگاه روبی\n\nیکی از بخش‌های زیر رو انتخاب کن ⬇️"


def gift_shop_keyboard():
    rows = [
        [InlineKeyboardButton("🎁 خرید گیفت استارزی", callback_data="gift:tiers:0:0")],
        [InlineKeyboardButton("⭐ خرید سطح (لول)", callback_data="flvl:shop:0")],
        [InlineKeyboardButton("💲 خرید روب پوینت", callback_data="rpts:shop:0")],
        [InlineKeyboardButton("کمد VIP 🪄", callback_data="vip:home")],
    ]
    return InlineKeyboardMarkup(rows)


def gift_tiers_text():
    lines = ["🎁 خرید گیفت استارزی", "", "یکی از تعرفه‌های استارزی رو انتخاب کن ⬇️", ""]
    for key, tier in GIFT_TIERS.items():
        icons = " ".join(o["emoji"] for o in tier["options"].values())
        price = current_gift_tier_price(key, tier["price"])
        lines.append(f"┘─ {tier['tier_label']} {icons} — {price:,} تومان")
    return "\n".join(lines)


def gift_tiers_keyboard():
    rows = [
        [InlineKeyboardButton(f"{tier['tier_label']} ({current_gift_tier_price(key, tier['price']):,} تومان)", callback_data=f"gift:pick:{key}:0")]
        for key, tier in GIFT_TIERS.items()
    ]
    rows.append([InlineKeyboardButton("🔙 بازگشت به فروشگاه", callback_data="gift:backshop:0:0")])
    rows.append([InlineKeyboardButton("❌ لغو خرید", callback_data="gift:backshop:0:0")])
    return InlineKeyboardMarkup(rows)


def gift_options_text(tier):
    t = GIFT_TIERS[tier]
    return f"{t['tier_label']}\n\n🎨 یکی از طرح‌های گیفت رو انتخاب کن ⬇️"


def gift_options_keyboard(tier):
    t = GIFT_TIERS[tier]
    rows = [
        [InlineKeyboardButton(gift_option_label(tier, key), callback_data=f"gift:opt:{tier}:{key}")]
        for key in t["options"]
    ]
    rows.append([InlineKeyboardButton("🔙 بازگشت به تعرفه‌ها", callback_data="gift:backtiers:0:0")])
    rows.append([InlineKeyboardButton("❌ لغو خرید", callback_data="gift:backshop:0:0")])
    return InlineKeyboardMarkup(rows)


def gift_qty_text(tier, option_key, qty):
    t = GIFT_TIERS[tier]
    label = gift_option_label(tier, option_key)
    return (
        f"{t['tier_label']} — {label}\n\n"
        f"🔢 تعداد رو با دکمه‌های ➖ و ➕ تنظیم کن.\n"
        f"💳 قیمت واحد: {current_gift_tier_price(tier, t['price']):,} تومان\n"
        f"💰 جمع کل ({qty} عدد): {current_gift_tier_price(tier, t['price']) * qty:,} تومان\n\n"
        f"وقتی تعداد درست بود، روی «✅ تایید تعداد» بزن."
    )


def gift_qty_keyboard(tier, option_key, qty):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("➖", callback_data=f"gift:qty:{tier}:dec"),
            InlineKeyboardButton(str(qty), callback_data="gift:noop:0:0"),
            InlineKeyboardButton("➕", callback_data=f"gift:qty:{tier}:inc"),
        ],
        [InlineKeyboardButton("✅ تایید تعداد", callback_data=f"gift:qtyok:{tier}:0")],
        [InlineKeyboardButton("🔙 بازگشت به طرح‌ها", callback_data=f"gift:backopt:{tier}:0")],
        [InlineKeyboardButton("❌ لغو خرید", callback_data="gift:backshop:0:0")],
    ])


def normalize_tg_username(text):
    """شناسه کاربری تلگرام را از ورودی کاربر پاک‌سازی می‌کند (بدون @ و حروف کوچک). نامعتبر → None."""
    t = (text or "").strip()
    t = re.sub(r"^(?:https?://)?(?:t\.me|telegram\.me)/", "", t, flags=re.I).strip().lstrip("@").strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", t):
        return t.lower()
    return None


def find_user_by_username(session, username):
    from sqlalchemy import func as _sa_func
    if not username:
        return None
    return session.query(User).filter(_sa_func.lower(User.username) == username.lower()).first()


def mask_username(username):
    u = str(username or "")
    if len(u) <= 3:
        return "*" * len(u)
    return "@" + u[:2] + "*" * (len(u) - 3) + u[-1:]


def fake_receipt_ban_keyboard(user_id, extra_rows=None):
    """دکمهٔ بن کاربر برای پشتیبانی؛ بن فقط با تصمیم پشتیبانی انجام می‌شود، نه خودکار توسط ربات."""
    rows = list(extra_rows or [])
    rows.append([InlineKeyboardButton("🚫 بن کاربر (رسید فیک)", callback_data=f"fakeban:{int(user_id)}")])
    return InlineKeyboardMarkup(rows)


def gift_order_summary_text(flow):
    tier = GIFT_TIERS[flow["gift_type"]]
    label = gift_option_label(flow["gift_type"], flow["gift_option"])
    qty = flow["qty"]
    unit_price = current_gift_tier_price(flow["gift_type"], tier["price"])
    total = unit_price * qty
    gift_text_display = flow.get("gift_text") or "بدون متن"
    return (
        f"🧾 خلاصه سفارش\n\n"
        f"🎁 گیفت: {tier['tier_label']} — {label} × {qty}\n"
        f"👤 شناسه کاربری گیرنده: @{flow['recipient_username']}\n"
        f"📝 متن گیفت: {gift_text_display}\n"
        f"💰 مبلغ قابل پرداخت: {total:,} تومان\n\n"
        f"💳 پرداخت کارت به کارت به شماره کارت زیر:\n"
        f"{GIFT_CARD_NUMBER}\n"
        f"به نام: {GIFT_CARD_OWNER}\n\n"
        f"بعد از واریز، عکس رسیدِ پرداخت رو همینجا بفرست.\n\n"
        f"⚠️ توجه: فقط عکس رسید واقعی پرداخت رو بفرست.\n"
        f"🚫 اگه رسید فیک (جعلی) بفرستی، توسط پشتیبانی به‌طور دائم از ربات بن می‌شی."
    )


# ---------- VIP اسکین‌های روباه 🪄 ----------

def vip_home_keyboard():
    rows = [[InlineKeyboardButton(s['button'], callback_data=f"vip:skin:{k}")] for k, s in VIP_SKINS.items()]
    rows.append([InlineKeyboardButton("🔙 بازگشت به فروشگاه", callback_data="vip:back")])
    return InlineKeyboardMarkup(rows)


def vip_gender_keyboard(key):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("♂️ مرد", callback_data=f"vip:gender:{key}:male"),
            InlineKeyboardButton("♀️ زن", callback_data=f"vip:gender:{key}:female"),
        ],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="vip:home")],
    ])


def vip_skin_keyboard(user, key, gender):
    owned = key in vip_owned_skins(user)
    active = key in vip_active_skins(user)
    if not owned:
        first = InlineKeyboardButton("🛒 بخرش", callback_data=f"vip:buy:{key}:{gender}")
    elif active:
        first = InlineKeyboardButton("🔴 غیرفعال کردن اسکین", callback_data=f"vip:off:{key}:{gender}")
    else:
        first = InlineKeyboardButton("🟢 فعال کردن اسکین", callback_data=f"vip:on:{key}:{gender}")
    return InlineKeyboardMarkup([
        [first],
        [InlineKeyboardButton("🔙 بازگشت به VIP", callback_data="vip:home")],
    ])


def vip_confirm_keyboard(key, gender):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ بله دوسش دارم", callback_data=f"vip:confirm:yes:{key}:{gender}")],
        [InlineKeyboardButton("❌ نه منصرف شدم", callback_data=f"vip:confirm:no:{key}:{gender}")],
    ])


def vip_home_text():
    lines = [
        "✨ کمد VIP 🪄 روبی", "",
        "اسکین‌های ویژه روباه اینجاست!",
        "اسکین‌ها ظاهر روباه رو عوض می‌کنن و توانایی‌های ویژه بهش اضافه می‌کنن.",
        "یکی رو انتخاب کن تا عکس و توضیحاتش رو ببینی ⬇️", "",
    ]
    for s in VIP_SKINS.values():
        lines.append(f"{s['title']} — " + ("🎁 رایگان" if s.get('free') else f"💰 {s['price']:,} روب‌پوینت"))
    return "\n".join(lines)


def vip_gender_text(user, key):
    return (
        f"{VIP_SKINS[key]['title']}\n\n"
        f"⚧ جنسیت فعلی روباه شما: {fox_gender_label(user.fox_gender)}\n\n"
        "جنسیت روباه شما چیست؟"
    )


def vip_skin_text(key, gender, user=None):
    s = VIP_SKINS[key]
    gender_label = "مرد ♂️" if gender == "male" else "زن ♀️"
    lines = [
        s['title'], "",
        f"🦊 مدل: روباه {gender_label}",
    ]
    if s['abilities']:
        lines += ["✨ توانایی‌ها (فقط وقتی اسکین فعال باشد):"]
        lines += [f"   {a}" for a in s['abilities']]
    else:
        lines += ["✨ این اسکین فقط ظاهریه و هیچ قدرتی نداره."]
    if s.get('note'):
        lines += ["", f"ℹ️ {s['note']}"]
    lines += ["", "🎁 قیمت: رایگان" if s.get('free') else f"💰 قیمت: {s['price']:,} روب‌پوینت"]
    if user is not None and key in vip_owned_skins(user):
        state = "🟢 فعال" if key in vip_active_skins(user) else "⚪ غیرفعال"
        lines += ["", f"✅ این اسکین رو داری — وضعیت: {state}"]
    return "\n".join(lines)


def vip_image_path(key, gender):
    return VIP_SKINS[key]['images'].get('male' if gender == 'male' else 'female')


async def vip_show(q, text, markup, photo_path=None, same_photo=False):
    """پنل VIP را در همان پیام نشان می‌دهد: عکس اسکین + توضیحات به‌صورت کپشن زیر عکس."""
    msg = q.message
    has_photo = bool(getattr(msg, 'photo', None))

    async def _replace_message(send):
        await send()
        try:
            await msg.delete()
        except Exception:
            pass

    if photo_path and os.path.exists(photo_path):
        try:
            if has_photo and same_photo:
                await msg.edit_caption(caption=text, reply_markup=markup)
            elif has_photo:
                with open(photo_path, "rb") as f:
                    await msg.edit_media(media=InputMediaPhoto(media=InputFile(f), caption=text), reply_markup=markup)
            else:
                async def _send():
                    with open(photo_path, "rb") as f:
                        await msg.reply_photo(photo=InputFile(f), caption=text, reply_markup=markup)
                await _replace_message(_send)
            return
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            logger.warning("VIP skin photo panel failed: %s", exc)
        except Exception as exc:
            logger.warning("VIP skin photo panel failed: %s", exc)
    # بدون عکس (یا اگر ارسال عکس شکست خورد): پنل متنی
    try:
        if has_photo:
            await _replace_message(lambda: msg.reply_text(text, reply_markup=markup))
        else:
            await msg.edit_text(text, reply_markup=markup)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            logger.warning("VIP text panel failed: %s", exc)


def vip_settle_production(user):
    """قبل از عوض شدن اسکین، تولید معوق با نرخ قبلی حساب شود تا بونوس عقب‌رو/جلو‌رو نشود."""
    try:
        settle_fox_production(user)
    except Exception as exc:
        logger.warning("VIP settle production failed: %s", exc)
    # سود بانکی معوق هم با نرخ قبلی حساب شود
    try:
        from sqlalchemy.orm import object_session
        _s = object_session(user)
        if _s is not None:
            _acc = _s.query(BankAccount).filter(BankAccount.user_id == user.telegram_id).first()
            if _acc:
                apply_bank_interest(_acc, _s)
    except Exception as exc:
        logger.warning("VIP settle bank interest failed: %s", exc)


async def vip_button(update, context):
    q = update.callback_query
    parts = q.data.split(":")
    if not await require_membership(update, context):
        return
    if len(parts) < 2:
        await q.answer(); return
    action = parts[1]
    # سازگاری با دکمه‌های قدیمی (قبل از اضافه شدن اسکین یخی) که کلید اسکین نداشتن
    if action == 'skin' and len(parts) == 2:
        parts = ['vip', 'home']; action = 'home'
    elif action in ('gender', 'buy') and len(parts) == 3:
        parts = ['vip', action, VIP_SKIN_LIGHTNING, parts[2]]
    elif action == 'confirm' and len(parts) == 4:
        parts = ['vip', 'confirm', parts[2], VIP_SKIN_LIGHTNING, parts[3]]
    session = get_session()
    try:
        user = get_or_create_user(session, q.from_user)
        if action == "home":
            await q.answer()
            await vip_show(q, vip_home_text(), vip_home_keyboard())
            return
        if action == "back":
            await q.answer()
            await vip_show(q, gift_shop_text(), gift_shop_keyboard())
            return
        if action == "skin":
            key = parts[2] if len(parts) == 3 else ''
            if key not in VIP_SKINS:
                await q.answer(); return
            if (user.fox_gender or '') not in ('male', 'female'):
                await q.answer("⚠️ اول جنسیت روباهت رو از پنل روباه مشخص کن.", show_alert=True)
                return
            await q.answer()
            await vip_show(q, vip_gender_text(user, key), vip_gender_keyboard(key))
            return

        # از اینجا به بعد: vip:<action>:<key>:<gender> (confirm یک بخش اضافه دارد)
        if action == 'confirm':
            if len(parts) != 5:
                await q.answer(); return
            decision, key, gender = parts[2], parts[3], parts[4]
        else:
            if len(parts) != 4:
                await q.answer(); return
            decision, key, gender = '', parts[2], parts[3]
        if key not in VIP_SKINS or gender not in ('male', 'female'):
            await q.answer(); return
        if gender != (user.fox_gender or ''):
            if (user.fox_gender or '') in ('male', 'female'):
                current = "مرد ♂️" if user.fox_gender == 'male' else "زن ♀️"
                await q.answer(f"⛔ روباه شما {current} است؛ اسکین جنسیت مقابل قابل استفاده نیست.", show_alert=True)
            else:
                await q.answer("⚠️ اول جنسیت روباهت رو از پنل روباه مشخص کن.", show_alert=True)
            return
        skin = VIP_SKINS[key]
        photo = vip_image_path(key, gender)
        owned = vip_owned_skins(user)
        active = vip_active_skins(user)

        if action == 'gender':
            await q.answer()
            await vip_show(q, vip_skin_text(key, gender, user), vip_skin_keyboard(user, key, gender), photo_path=photo)
            return

        if action == 'buy':
            if key in owned:
                await q.answer("✅ این اسکین رو از قبل داری.", show_alert=True)
                await vip_show(q, vip_skin_text(key, gender, user), vip_skin_keyboard(user, key, gender), photo_path=photo, same_photo=True)
                return
            await q.answer()
            await vip_show(
                q,
                f"{skin['title']}\n\n💰 قیمت: {skin['price']:,} روب‌پوینت\n\nآیا از خرید این اسکین مطمئن هستید؟",
                vip_confirm_keyboard(key, gender), photo_path=photo, same_photo=True,
            )
            return

        if action == 'confirm':
            if decision == 'no':
                await q.answer("خرید لغو شد.")
                await vip_show(q, vip_skin_text(key, gender, user), vip_skin_keyboard(user, key, gender), photo_path=photo, same_photo=True)
                return
            if decision == 'yes':
                if key in owned:
                    await q.answer("این اسکین رو از قبل داری.", show_alert=True); return
                if int(user.fox_points or 0) < skin['price']:
                    await q.answer(f"❌ روب‌پوینت کافی نداری. {skin['price']:,} روب‌پوینت لازم داری.", show_alert=True)
                    return
                if active:
                    await q.answer("⛔ اول اسکین فعال قبلی رو غیرفعال کن تا این اسکین فعال بشه.", show_alert=True)
                    return
                vip_settle_production(user)
                user.fox_points = int(user.fox_points or 0) - skin['price']
                vip_set_skins(user, owned + [key], [key])
                session.commit()
                await q.answer(f"🎉 {skin['title']} خریداری و فعال شد!", show_alert=True)
                await vip_show(q, vip_skin_text(key, gender, user), vip_skin_keyboard(user, key, gender), photo_path=photo, same_photo=True)
                return
            await q.answer(); return

        if action in ('on', 'off'):
            if key not in owned:
                await q.answer("⛔ این اسکین رو نخریدی.", show_alert=True); return
            if action == 'on':
                if key in active:
                    await q.answer("این اسکین الان فعاله.", show_alert=True)
                elif active:
                    await q.answer("⛔ اول اسکین فعال قبلی رو غیرفعال کن تا بتونی این اسکین رو فعال کنی.", show_alert=True)
                else:
                    vip_settle_production(user)
                    vip_set_skins(user, owned, [key])
                    session.commit()
                    await q.answer("🟢 اسکین فعال شد.")
            else:
                if key not in active:
                    await q.answer("این اسکین الان غیرفعاله.", show_alert=True)
                else:
                    vip_settle_production(user)
                    vip_set_skins(user, owned, [k for k in active if k != key])
                    if key == VIP_SKIN_VAMPIRE:
                        user.fox_last_sick_at = now_utc()   # چرخه‌ی ۴۸ ساعته‌ی مریضی از همین لحظه شروع می‌شود
                    session.commit()
                    await q.answer("🔴 اسکین غیرفعال شد.")
            await vip_show(q, vip_skin_text(key, gender, user), vip_skin_keyboard(user, key, gender), photo_path=photo, same_photo=True)
            return
        await q.answer()
    finally:
        session.close()


async def gift_shop_command(update, context):
    if not await require_membership(update, context):
        return
    context.user_data.pop("gift_flow", None)
    context.user_data.pop("points_flow", None)
    _clear_shop_flows(context)
    await update.message.reply_text(gift_shop_text(), reply_markup=gift_shop_keyboard(), **reply_kwargs(update.message))


async def gift_button(update, context):
    q = update.callback_query
    try:
        _, action, arg1, arg2 = q.data.split(":")
    except Exception:
        await q.answer()
        return
    if not await require_membership(update, context):
        return
    if action == "noop":
        await q.answer()
        return
    if action == "backshop":
        context.user_data.pop("gift_flow", None)
        context.user_data.pop("points_flow", None)
        _clear_shop_flows(context)
        await q.answer()
        await q.message.edit_text(gift_shop_text(), reply_markup=gift_shop_keyboard())
        return
    if action == "tiers":
        context.user_data.pop("gift_flow", None)
        await q.answer()
        await q.message.edit_text(gift_tiers_text(), reply_markup=gift_tiers_keyboard())
        return
    if action == "backtiers":
        context.user_data.pop("gift_flow", None)
        await q.answer()
        await q.message.edit_text(gift_tiers_text(), reply_markup=gift_tiers_keyboard())
        return
    if action == "backopt":
        tier = arg1
        if tier not in GIFT_TIERS:
            await q.answer()
            return
        context.user_data["gift_flow"] = {"stage": "options", "gift_type": tier}
        await q.answer()
        await q.message.edit_text(gift_options_text(tier), reply_markup=gift_options_keyboard(tier))
        return
    if action == "pick":
        tier = arg1
        if tier not in GIFT_TIERS:
            await q.answer()
            return
        context.user_data["gift_flow"] = {"stage": "options", "gift_type": tier}
        await q.answer()
        await q.message.edit_text(gift_options_text(tier), reply_markup=gift_options_keyboard(tier))
        return
    if action == "opt":
        tier, option_key = arg1, arg2
        if tier not in GIFT_TIERS or option_key not in GIFT_TIERS[tier]["options"]:
            await q.answer()
            return
        context.user_data["gift_flow"] = {"stage": "qty", "gift_type": tier, "gift_option": option_key, "qty": 1}
        await q.answer()
        await q.message.edit_text(gift_qty_text(tier, option_key, 1), reply_markup=gift_qty_keyboard(tier, option_key, 1))
        return
    if action == "qty":
        tier, direction = arg1, arg2
        flow = context.user_data.get("gift_flow") or {}
        if flow.get("gift_type") != tier or flow.get("stage") != "qty" or not flow.get("gift_option"):
            await q.answer("لطفاً دوباره از فروشگاه شروع کن.", show_alert=True)
            return
        option_key = flow["gift_option"]
        qty = flow.get("qty", 1)
        qty = min(GIFT_MAX_QTY, qty + 1) if direction == "inc" else max(1, qty - 1)
        flow["qty"] = qty
        context.user_data["gift_flow"] = flow
        await q.answer()
        await q.message.edit_text(gift_qty_text(tier, option_key, qty), reply_markup=gift_qty_keyboard(tier, option_key, qty))
        return
    if action == "qtyok":
        tier = arg1
        flow = context.user_data.get("gift_flow") or {}
        if flow.get("gift_type") != tier or not flow.get("gift_option"):
            await q.answer("لطفاً دوباره از فروشگاه شروع کن.", show_alert=True)
            return
        flow["stage"] = "await_recipient"
        flow["started_at"] = now_utc().isoformat()
        context.user_data["gift_flow"] = flow
        await q.answer()
        label = gift_option_label(tier, flow["gift_option"])
        await q.message.edit_text(
            f"{GIFT_TIERS[tier]['tier_label']} — {label} × {flow['qty']}\n\n"
            "👤 شناسه کاربری (یوزرنیم) گیرنده گیفت رو بفرست.\n"
            "مثال: @username\n\nبرای لغو، /cancelgift را بفرست."
        , reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ لغو خرید", callback_data="gift:backshop:0:0")]]))
        return
    if action == "notext":
        flow = context.user_data.get("gift_flow") or {}
        if flow.get("stage") != "await_text":
            await q.answer()
            return
        flow["gift_text"] = ""
        flow["stage"] = "await_receipt"
        context.user_data["gift_flow"] = flow
        await q.answer()
        await q.message.edit_text(gift_order_summary_text(flow))
        return
    await q.answer()


async def handle_gift_text(update, context):
    flow = context.user_data.get("gift_flow")
    if not flow or not update.message or not update.message.text:
        return False
    stage = flow.get("stage")
    if stage not in ("await_recipient", "await_text"):
        return False
    text = update.message.text.strip()
    if stage == "await_recipient":
        uname = normalize_tg_username(text)
        if not uname:
            await update.message.reply_text(
                "❗️ شناسه کاربری معتبر نیست. یوزرنیم تلگرام گیرنده رو بفرست؛ مثلاً @username",
                **reply_kwargs(update.message)
            )
            return True
        flow["recipient_username"] = uname
        flow["stage"] = "await_text"
        context.user_data["gift_flow"] = flow
        await update.message.reply_text(
            "📝 حالا متن گیفت رو بفرست؛ یعنی چی روی گیفت نوشته بشه.\n"
            "یا اگه نمی‌خوای متنی روی گیفت باشه، دکمه زیر رو بزن.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🚫 بدون متن", callback_data="gift:notext:0:0")], [InlineKeyboardButton("❌ لغو خرید", callback_data="gift:backshop:0:0")]]),
            **reply_kwargs(update.message)
        )
        return True
    if stage == "await_text":
        flow["gift_text"] = text[:300]
        flow["stage"] = "await_receipt"
        context.user_data["gift_flow"] = flow
        await update.message.reply_text(gift_order_summary_text(flow), **reply_kwargs(update.message))
        return True
    return False


async def finalize_gift_order(update, context, flow):
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        tier = GIFT_TIERS[flow["gift_type"]]
        option_key = flow["gift_option"]
        design_label = gift_option_label(flow["gift_type"], option_key)
        qty = flow["qty"]
        unit_price = current_gift_tier_price(flow["gift_type"], tier["price"])
        total = unit_price * qty
        try:
            started_at = datetime.fromisoformat(flow["started_at"])
        except Exception:
            started_at = now_utc()
        _rcpt = find_user_by_username(session, flow["recipient_username"])
        order = GiftOrder(
            user_id=user.telegram_id,
            recipient_id=int(_rcpt.telegram_id) if _rcpt else 0,
            recipient_username=flow["recipient_username"],
            gift_type=flow["gift_type"],
            gift_design=option_key,
            quantity=qty,
            unit_price=unit_price,
            total_price=total,
            gift_text=flow.get("gift_text") or "",
            receipt_file_id=update.message.photo[-1].file_id,
            status="pending",
            started_at=started_at,
        )
        session.add(order)
        session.commit()
        order_id = order.id
        context.user_data.pop("gift_flow", None)
        await update.message.reply_text(
            f"✅ سفارش شما ثبت شد (شماره سفارش: {order_id}).\n"
            f"تیم پشتیبانی رسیدت رو بررسی می‌کنه و به‌زودی گیفت برای @{order.recipient_username} ارسال می‌شه.",
            **reply_kwargs(update.message)
        )
        caption = (
            f"🆕 سفارش گیفت #{order_id}\n\n"
            f"🎁 نوع گیفت: {tier['tier_label']} — {design_label} × {qty}\n"
            f"💰 مبلغ: {total:,} تومان\n"
            f"👤 آیدی سفارش‌دهنده: {order.user_id}\n"
            f"🎯 گیرنده: @{order.recipient_username}\n"
            f"📝 متن گیفت: {order.gift_text or 'بدون متن'}\n"
            f"🕐 زمان سفارش: {jalali_datetime_str(tehran_dt(order.created_at))}"
        )
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_photo(chat_id=admin_id, photo=order.receipt_file_id, caption=caption,
                                             reply_markup=fake_receipt_ban_keyboard(order.user_id))
            except Exception:
                logger.warning("ارسال سفارش گیفت به ادمین %s ناموفق بود", admin_id)
        order.status = "delivered"
        order.delivered_at = now_utc()
        session.commit()
        elapsed = int((aware(order.delivered_at) - aware(order.started_at)).total_seconds()) if order.started_at else 0
        channel_text = (
            f"👍 سفارش {order_id} تحویل شد\n\n"
            f"🎁 گیفت: {tier['tier_label']} — {design_label} × {qty}\n"
            f"💳 {to_fa_digits(f'{total:,}')} تومان · کارت به کارت\n"
            f"⏰ از سفارش تا تحویل: {to_fa_digits(format_duration(elapsed))}\n"
            f" خریدار: {mask_telegram_id(order.user_id)}\n\n"
            f"⏳ {jalali_datetime_str(tehran_dt(order.delivered_at))}\n"
            f"تحویل داده شد\n\n"
            f"🛍 خرید از روباهیو🦊: @fox_119bot"
        )
        try:
            await context.bot.send_message(chat_id=GIFT_CHANNEL_USERNAME, text=channel_text)
        except Exception:
            logger.warning("ارسال پیام کانال گیفت ناموفق بود")
    finally:
        session.close()


async def gift_flow_gate(update, context):
    """وقتی کاربر منتظر ارسال رسیده: عکس یعنی ثبت سفارش، هر چیز دیگه فقط تذکر (بن با پشتیبانی)."""
    flow = context.user_data.get("gift_flow")
    if not flow or flow.get("stage") != "await_receipt":
        return
    if not update.message:
        return
    if update.message.photo:
        await finalize_gift_order(update, context, flow)
        raise ApplicationHandlerStop
    # غیر از عکس رسید: ربات مستقیم بن نمی‌کند؛ فقط تذکر می‌دهد. بن رسید فیک با پشتیبانی است.
    await update.message.reply_text(
        "⚠️ فقط عکس رسید پرداخت رو بفرست تا سفارش برای پشتیبانی ارسال بشه.\n"
        "🚫 رسید فیک (جعلی) باعث بن دائمی توسط پشتیبانی می‌شه.",
        **reply_kwargs(update.message)
    )
    raise ApplicationHandlerStop


# ---------- خرید روب پوینت 🦊 ----------

POINTS_PACKAGES = {
    "1": {"points": 250000, "price": 15000},
    "2": {"points": 500000, "price": 22000},
    "3": {"points": 1000000, "price": 45000},
    "4": {"points": 3000000, "price": 130000},
}
POINTS_CARD_NUMBER = GIFT_CARD_NUMBER
POINTS_CARD_OWNER = GIFT_CARD_OWNER
POINTS_CHANNEL_USERNAME = GIFT_CHANNEL_USERNAME
POINTS_SUPPORT_CONTACT = "@escotch"


def points_package_label(key):
    p = POINTS_PACKAGES[key]
    return f"{p['points']:,} روب پوینت — {p['price']:,} تومان"


def points_shop_text():
    return (
        "🦊 خرید روب پوینت\n\n"
        "یکی از بسته‌های زیر رو انتخاب کن ⬇️\n\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}"
    )


def points_shop_keyboard():
    rows = [
        [InlineKeyboardButton(points_package_label(key), callback_data=f"points:pick:{key}:0")]
        for key in POINTS_PACKAGES
    ]
    rows.append([InlineKeyboardButton("🔙 بازگشت به فروشگاه", callback_data="gift:backshop:0:0")])
    rows.append([InlineKeyboardButton("❌ لغو خرید", callback_data="gift:backshop:0:0")])
    return InlineKeyboardMarkup(rows)


def points_order_summary_text(flow):
    pkg = POINTS_PACKAGES[flow["package_key"]]
    return (
        f"🧾 خلاصه سفارش\n\n"
        f"🪙 روب پوینت: {pkg['points']:,}\n"
        f"👤 شناسه کاربری گیرنده: @{flow['recipient_username']}\n"
        f"💰 مبلغ قابل پرداخت: {pkg['price']:,} تومان\n\n"
        f"💳 پرداخت کارت به کارت به شماره کارت زیر:\n"
        f"{POINTS_CARD_NUMBER}\n"
        f"به نام: {POINTS_CARD_OWNER}\n\n"
        f"بعد از واریز، عکس رسیدِ پرداخت رو همینجا بفرست.\n\n"
        f"⚠️ توجه: فقط عکس رسید واقعی پرداخت رو بفرست تا سفارش برای پشتیبانی ارسال بشه.\n"
        f"🚫 اگه رسید فیک (جعلی) بفرستی، توسط پشتیبانی به‌طور دائم از ربات بن می‌شی.\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}"
    )


async def points_shop_entry(update, context):
    """ورود به بخش «خرید روب پوینت» از داخل فروشگاه روبی."""
    context.user_data.pop("points_flow", None)
    await update.callback_query.message.edit_text(points_shop_text(), reply_markup=points_shop_keyboard())


async def points_button(update, context):
    q = update.callback_query
    try:
        _, action, arg1, arg2 = q.data.split(":")
    except Exception:
        await q.answer()
        return
    if not await require_membership(update, context):
        return
    if action == "shop":
        context.user_data.pop("gift_flow", None)
        await q.answer()
        await points_shop_entry(update, context)
        return
    if action == "backshop":
        context.user_data.pop("points_flow", None)
        await q.answer()
        await q.message.edit_text(points_shop_text(), reply_markup=points_shop_keyboard())
        return
    if action == "pick":
        key = arg1
        if key not in POINTS_PACKAGES:
            await q.answer()
            return
        context.user_data["points_flow"] = {
            "stage": "await_recipient",
            "package_key": key,
            "started_at": now_utc().isoformat(),
        }
        await q.answer()
        pkg = POINTS_PACKAGES[key]
        await q.message.edit_text(
            f"🪙 بسته انتخابی: {pkg['points']:,} روب پوینت — {pkg['price']:,} تومان\n\n"
            "👤 شناسه کاربری (یوزرنیم) کسی که می‌خوای روب پوینت رو دریافت کنه بفرست.\n"
            "مثال: @username"
        )
        return
    await q.answer()


async def handle_points_text(update, context):
    flow = context.user_data.get("points_flow")
    if not flow or not update.message or not update.message.text:
        return False
    if flow.get("stage") != "await_recipient":
        return False
    text = update.message.text.strip()
    uname = normalize_tg_username(text)
    if not uname:
        await update.message.reply_text(
            "❗️ شناسه کاربری معتبر نیست. یوزرنیم تلگرام گیرنده رو بفرست؛ مثلاً @username",
            **reply_kwargs(update.message)
        )
        return True
    flow["recipient_username"] = uname
    flow["stage"] = "await_receipt"
    context.user_data["points_flow"] = flow
    await update.message.reply_text(points_order_summary_text(flow), **reply_kwargs(update.message))
    return True


def points_admin_caption(order):
    pkg = POINTS_PACKAGES[order.package_key]
    return (
        f"🆕 سفارش خرید روب پوینت #{order.id}\n\n"
        f"🪙 مقدار: {pkg['points']:,} روب پوینت\n"
        f"💰 مبلغ: {pkg['price']:,} تومان\n"
        f"👤 آیدی عددی سفارش‌دهنده: {order.user_id}\n"
        f"🎯 گیرنده: @{order.recipient_username}\n"
        f"🕐 زمان سفارش: {jalali_datetime_str(tehran_dt(order.created_at))}\n\n"
        f"⏳ وضعیت: در انتظار بررسی"
    )


def points_admin_keyboard(order_id, user_id=None):
    rows = [[
        InlineKeyboardButton("✅ تایید", callback_data=f"pts:approve:{order_id}"),
        InlineKeyboardButton("❌ رد", callback_data=f"pts:reject:{order_id}"),
    ]]
    if user_id:
        rows.append([InlineKeyboardButton("🚫 بن کاربر (رسید فیک)", callback_data=f"fakeban:{int(user_id)}")])
    return InlineKeyboardMarkup(rows)


def points_channel_text(order, status_line):
    pkg = POINTS_PACKAGES[order.package_key]
    return (
        f"🦊 سفارش خرید روب پوینت #{order.id}\n\n"
        f"🪙 مقدار: {pkg['points']:,} روب پوینت\n"
        f"💳 {pkg['price']:,} تومان · کارت به کارت\n"
        f"👤 سفارش‌دهنده: {mask_telegram_id(order.user_id)}\n"
        f"🎯 گیرنده: {mask_username(order.recipient_username)}\n"
        f"🕐 {jalali_datetime_str(tehran_dt(order.created_at))}\n\n"
        f"{status_line}\n\n"
        f"🛍 خرید از روباهیو🦊: @fox_119bot"
    )


async def finalize_points_order(update, context, flow):
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        pkg = POINTS_PACKAGES[flow["package_key"]]
        try:
            started_at = datetime.fromisoformat(flow["started_at"])
        except Exception:
            started_at = now_utc()
        _rcpt = find_user_by_username(session, flow["recipient_username"])
        order = PointsPurchase(
            user_id=user.telegram_id,
            recipient_id=int(_rcpt.telegram_id) if _rcpt else 0,
            recipient_username=flow["recipient_username"],
            package_key=flow["package_key"],
            points_amount=pkg["points"],
            price=pkg["price"],
            receipt_file_id=update.message.photo[-1].file_id,
            status="pending",
            started_at=started_at,
        )
        session.add(order)
        session.commit()
        order_id = order.id
        context.user_data.pop("points_flow", None)
        await update.message.reply_text(
            f"✅ شما روب پوینت سفارش داده‌اید (شماره سفارش: {order_id}).\n"
            f"⏳ منتظر تایید پشتیبانی باشید؛ به‌زودی {order.points_amount:,} روب پوینت به @{order.recipient_username} اضافه می‌شه.\n"
            f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}",
            **reply_kwargs(update.message)
        )
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_photo(
                    chat_id=admin_id,
                    photo=order.receipt_file_id,
                    caption=points_admin_caption(order),
                    reply_markup=points_admin_keyboard(order_id, order.user_id),
                )
            except Exception:
                logger.warning("ارسال سفارش خرید روب پوینت به ادمین %s ناموفق بود", admin_id)
        try:
            msg = await context.bot.send_message(
                chat_id=POINTS_CHANNEL_USERNAME,
                text=points_channel_text(order, "⏳ وضعیت: در حال بررسی")
            )
            order.channel_message_id = msg.message_id
            session.commit()
        except Exception:
            logger.warning("ارسال پیام کانال خرید روب پوینت ناموفق بود")
    finally:
        session.close()


async def points_flow_gate(update, context):
    """وقتی کاربر منتظر ارسال رسیده برای خرید روب پوینت: فقط عکس رسید پذیرفته می‌شه."""
    flow = context.user_data.get("points_flow")
    if not flow or flow.get("stage") != "await_receipt":
        return
    if not update.message:
        return
    if update.message.photo:
        await finalize_points_order(update, context, flow)
        raise ApplicationHandlerStop
    await update.message.reply_text(
        "⚠️ فقط عکس رسید پرداخت رو بفرست تا سفارش برای پشتیبانی ارسال بشه.",
        **reply_kwargs(update.message)
    )
    raise ApplicationHandlerStop


async def sick_then_purchase_gate(update, context):
    """هر دو گیت در یک هندلر؛ چون در هر گروه PTB فقط یک هندلر اجرا می‌شود."""
    await fox_sick_gate_message(update, context)
    msg = update.message
    # متن‌های داخل گپ نباید به‌خاطر خریدِ نیمه‌کاره بلوکه شوند
    if msg and msg.text and msg.chat.type != "private":
        return
    await purchase_flow_gate(update, context)


async def purchase_flow_gate(update, context):
    """گیت مشترک برای فلوهای «خرید گیفت استارزی» و «خرید روب پوینت».

    هر دو گیت قبلاً جدا و هر دو با filters.ALL روی گروه -9 ثبت شده بودند؛
    چون گروه‌های PTB فقط اولین هندلرِ match‌شده را اجرا می‌کنند و
    filters.ALL همیشه match می‌شود، gift_flow_gate همیشه زودتر اجرا و
    نوبت points_flow_gate هیچ‌وقت نمی‌رسید (حتی برای کاربرهایی که اصلاً
    gift_flow نداشتند). این تابع هر دو را به ترتیب داخل یک هندلر واحد
    صدا می‌زند تا هر دو فلو واقعاً بررسی شوند.
    """
    if not update.effective_user:      # پست کانال و ... کاربر ندارن
        return
    if context.user_data.get("gift_flow"):
        await gift_flow_gate(update, context)
        return
    if context.user_data.get("points_flow"):
        await points_flow_gate(update, context)
        return
    if context.user_data.get("flvl_flow"):
        await flvl_flow_gate(update, context)
        return
    if context.user_data.get("rpts_flow"):
        await rpts_flow_gate(update, context)
        return


async def fake_receipt_ban_button(update, context):
    """بن کاربر با رسید فیک؛ فقط پشتیبانی/ادمین می‌تواند بزند."""
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id not in ADMIN_IDS:
        await q.answer("⛔️ این دکمه فقط برای پشتیبانیه.", show_alert=True)
        return
    m = re.fullmatch(r"fakeban:(\d+)", q.data or "")
    if not m:
        await q.answer()
        return
    target_id = int(m.group(1))
    session = get_session()
    try:
        target = session.get(User, target_id)
        if not target:
            await q.answer("کاربر پیدا نشد.", show_alert=True)
            return
        if target_id in ADMIN_IDS:
            await q.answer("ادمین رو نمی‌شه بن کرد.", show_alert=True)
            return
        target.is_banned = 1
        session.commit()
    finally:
        session.close()
    await q.answer("🚫 کاربر بن شد.", show_alert=True)
    try:
        await q.message.edit_reply_markup(reply_markup=None)
        await q.message.reply_text(f"🚫 کاربر {target_id} توسط پشتیبانی به‌خاطر رسید فیک بن شد.")
    except Exception:
        pass
    try:
        await context.bot.send_message(chat_id=target_id, text="⛔️ به‌خاطر ارسال رسید فیک، توسط پشتیبانی به‌طور دائم از ربات بن شدی.")
    except Exception:
        pass


async def points_admin_button(update, context):
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id not in ADMIN_IDS:
        await q.answer("⛔️ این دکمه فقط برای پشتیبانیه.", show_alert=True)
        return
    m = re.fullmatch(r"pts:(approve|reject):(\d+)", q.data or "")
    if not m:
        await q.answer()
        return
    action, order_id = m.group(1), int(m.group(2))
    session = get_session()
    try:
        order = session.get(PointsPurchase, order_id)
        if not order:
            await q.answer("این سفارش دیگه پیدا نشد.", show_alert=True)
            return
        if order.status != "pending":
            await q.answer("قبلاً روی این سفارش تصمیم گرفته شده.", show_alert=True)
            return
        pkg = POINTS_PACKAGES[order.package_key]
        if action == "approve":
            recipient = session.get(User, order.recipient_id) if order.recipient_id else None
            if recipient is None:
                recipient = find_user_by_username(session, order.recipient_username)
            if recipient is None:
                await q.answer(
                    f"⚠️ کاربری با شناسه @{order.recipient_username} در ربات ثبت‌نام نکرده یا یوزرنیمش تغییر کرده؛ تایید انجام نشد.",
                    show_alert=True
                )
                return
            order.recipient_id = recipient.telegram_id
            recipient.fox_points = (recipient.fox_points or 0) + order.points_amount
            order.status = "approved"
            order.decided_at = now_utc()
            order.decided_by = q.from_user.id
            session.commit()
            await q.answer("✅ تایید شد.", show_alert=True)
            try:
                await q.message.edit_caption(caption=points_admin_caption(order) + "\n✅ تایید شد و پوینت واریز شد.")
            except Exception:
                pass
            try:
                await context.bot.send_message(
                    chat_id=order.user_id,
                    text=f"✅ سفارش شما (#{order.id}) تایید شد و {order.points_amount:,} روب پوینت به @{order.recipient_username} اضافه شد."
                )
            except Exception:
                pass
            if order.recipient_id != order.user_id:
                try:
                    await context.bot.send_message(
                        chat_id=order.recipient_id,
                        text=f"🎉 {order.points_amount:,} روب پوینت به حساب تو اضافه شد!"
                    )
                except Exception:
                    pass
            if order.channel_message_id:
                try:
                    await context.bot.edit_message_text(
                        chat_id=POINTS_CHANNEL_USERNAME,
                        message_id=order.channel_message_id,
                        text=points_channel_text(order, "✅ وضعیت: تایید شد و تحویل داده شد")
                    )
                except Exception:
                    pass
        else:
            order.status = "rejected"
            order.decided_at = now_utc()
            order.decided_by = q.from_user.id
            session.commit()
            await q.answer("❌ رد شد.", show_alert=True)
            try:
                await q.message.edit_caption(caption=points_admin_caption(order) + "\n❌ رد شد.")
            except Exception:
                pass
            try:
                await context.bot.send_message(
                    chat_id=order.user_id,
                    text=(
                        f"❌ سفارش شما (#{order.id}) رد شد.\n"
                        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}"
                    )
                )
            except Exception:
                pass
            if order.channel_message_id:
                try:
                    await context.bot.edit_message_text(
                        chat_id=POINTS_CHANNEL_USERNAME,
                        message_id=order.channel_message_id,
                        text=points_channel_text(order, "❌ وضعیت: رد شد")
                    )
                except Exception:
                    pass
    finally:
        session.close()


# ---------- پرداخت با استارز تلگرام ⭐ (XTR) ----------
# قیمت استارزی هر بسته = قیمت تومانی ÷ STARS_TOMAN_RATE (رو بالا گرد می‌شه). مقدار پیش‌فرض رو می‌تونی با
# متغیر محیطی STARS_TOMAN_RATE توی Railway عوض کنی، یا داخل هر بسته یک کلید "stars" بذاری تا قیمت ثابت داشته باشه.
import math as _math

STARS_TOMAN_RATE = max(1, int(os.environ.get("STARS_TOMAN_RATE", "4000") or 4000))
STARS_MAX_PER_INVOICE = max(1, int(os.environ.get("STARS_MAX_PER_INVOICE", "10000") or 10000))


def stars_for_toman(price):
    return max(1, int(_math.ceil(int(price) / STARS_TOMAN_RATE)))


def pkg_stars(pkg, qty=1):
    fixed = pkg.get("stars")
    if fixed:
        return int(fixed) * int(qty)
    return stars_for_toman(int(pkg["price"]) * int(qty))


def stars_available(stars):
    return 1 <= int(stars) <= STARS_MAX_PER_INVOICE


async def send_stars_invoice(bot, chat_id, title, description, payload, stars):
    title = title[:32]
    await bot.send_invoice(
        chat_id=chat_id,
        title=title,
        description=description[:255],
        payload=payload,
        provider_token="",            # برای استارز باید خالی باشه
        currency="XTR",
        prices=[LabeledPrice(title, int(stars))],
    )


_STARS_MODELS = {"lvl": LevelPurchase, "rpt": PointsShopOrder}


def _stars_payload_parse(payload):
    m = re.fullmatch(r"(lvl|rpt):(\d+)", payload or "")
    return (m.group(1), int(m.group(2))) if m else (None, None)


async def _try_refund_stars(context, user_id, charge_id):
    try:
        await context.bot.refund_star_payment(user_id=int(user_id), telegram_payment_charge_id=charge_id)
        return True, ""
    except Exception as e:  # noqa: BLE001
        logger.warning("refund_star_payment failed: %s", e)
        return False, str(e)


async def _notify_admins_text(context, text):
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(chat_id=admin_id, text=text)
        except Exception:
            logger.warning("ارسال پیام پرداخت استارزی به ادمین %s ناموفق بود", admin_id)


async def stars_precheckout(update, context):
    """تلگرام قبل از برداشت استارز می‌پرسه؛ باید تا ۱۰ ثانیه جواب بدیم."""
    q = update.pre_checkout_query
    if not q:
        return
    kind, oid = _stars_payload_parse(q.invoice_payload)
    if not kind:
        await q.answer(ok=False, error_message="این سفارش نامعتبره.")
        return
    session = get_session()
    try:
        order = session.get(_STARS_MODELS[kind], oid)
        if (
            order is None
            or int(order.user_id) != int(q.from_user.id)
            or order.status != "stars_pending"
            or q.currency != "XTR"
            or int(q.total_amount) != int(order.stars_amount or -1)
        ):
            await q.answer(ok=False, error_message="این سفارش دیگه معتبر نیست؛ از فروشگاه دوباره شروع کن.")
            return
        if kind == "lvl":
            buyer = session.get(User, order.user_id)
            if buyer is None or int(buyer.level or 1) >= int(order.target_level):
                await q.answer(ok=False, error_message="لول تو همین الان با این بسته برابره یا بالاتره؛ نیازی به پرداخت نیست.")
                return
        await q.answer(ok=True)
    except Exception:
        logger.exception("stars precheckout failed")
        try:
            await q.answer(ok=False, error_message="خطای موقت؛ چند لحظه بعد دوباره تلاش کن.")
        except Exception:
            pass
    finally:
        session.close()


async def stars_successful_payment(update, context):
    """بعد از پرداخت موفق: تحویل خودکار (لول یا روب پوینت). تکراری‌ها ایمن‌اند (idempotent)."""
    msg = update.message
    sp = msg.successful_payment if msg else None
    if not sp or sp.currency != "XTR":
        return
    kind, oid = _stars_payload_parse(sp.invoice_payload)
    if not kind:
        return
    charge_id = sp.telegram_payment_charge_id
    user_id = int(update.effective_user.id)
    user_msg = None
    admin_msg = None
    session = get_session()
    try:
        model = _STARS_MODELS[kind]
        order = session.query(model).filter(model.id == oid).with_for_update().first()
        if order is None or int(order.user_id) != user_id:
            ok, err = await _try_refund_stars(context, user_id, charge_id)
            admin_msg = (f"⚠️ پرداخت استارزی بدون سفارش معتبر ({sp.invoice_payload}) از کاربر {user_id}، {sp.total_amount} ⭐\n"
                         f"charge_id: {charge_id}\n" + ("↩️ خودکار ریفاند شد." if ok else f"❌ ریفاند خودکار نشد: {err}"))
            user_msg = "⚠️ سفارش این پرداخت پیدا نشد" + ("؛ استارزت برگشت داده شد." if ok else "؛ پشتیبانی بررسی می‌کنه.")
        elif order.status != "stars_pending":
            if order.charge_id == charge_id:
                pass   # همون آپدیت دوباره رسیده؛ قبلاً تحویل شده
            else:
                ok, err = await _try_refund_stars(context, user_id, charge_id)
                admin_msg = (f"⚠️ پرداخت استارزی تکراری برای سفارش {sp.invoice_payload} (کاربر {user_id}، {sp.total_amount} ⭐)\n"
                             f"charge_id: {charge_id}\n" + ("↩️ خودکار ریفاند شد." if ok else f"❌ ریفاند خودکار نشد: {err}"))
                user_msg = "⚠️ این سفارش قبلاً پرداخت شده بود" + ("؛ استارز این پرداخت برگشت داده شد." if ok else "؛ پشتیبانی بررسی می‌کنه.")
        else:
            try:
                buyer = session.get(User, order.user_id)
                if buyer is None:
                    raise RuntimeError("buyer not found")
                if kind == "lvl":
                    old_level = int(buyer.level or 1)
                    if old_level >= int(order.target_level):
                        ok, err = await _try_refund_stars(context, user_id, charge_id)
                        order.status = "refunded" if ok else "stars_error"
                        order.charge_id = charge_id
                        session.commit()
                        user_msg = (f"⚠️ لول تو همین الان {old_level}ـه و ارتقا معنی نداشت" +
                                    ("؛ استارزت برگشت داده شد." if ok else "؛ پشتیبانی بررسی می‌کنه."))
                        admin_msg = f"⚠️ پرداخت استارزی لول #{order.id} (کاربر {user_id}) وقتی لولش از قبل بالاتر بود؛ " + ("ریفاند شد." if ok else f"ریفاند ناموفق: {err}") + f"\ncharge_id: {charge_id}"
                    else:
                        buyer.level = int(order.target_level)
                        buyer.fox_claim_count = max(int(buyer.fox_claim_count or 0), user_level_requirement(int(order.target_level)))
                        rewards = apply_level_rewards(session, buyer, old_level, int(order.target_level))
                        order.status = "approved"
                        order.decided_at = now_utc()
                        order.decided_by = 0
                        order.charge_id = charge_id
                        session.commit()
                        user_msg = (
                            f"✅ پرداخت استارزی انجام شد (سفارش #{order.id}).\n"
                            f"🎉 لول تو از {old_level} به {order.target_level} رسید.\n\n"
                            f"🔓 قابلیت‌های این سطح:\n{level_capabilities(int(order.target_level))}"
                        )
                        if rewards:
                            user_msg += "\n\n" + level_up_message(old_level, int(order.target_level), rewards)
                        admin_msg = (f"⭐ پرداخت استارزی: لول {order.target_level} برای {user_id} (@{order.username or '—'})\n"
                                     f"{order.stars_amount} ⭐ · سفارش #{order.id} · تحویل خودکار انجام شد.\ncharge_id: {charge_id}")
                else:
                    buyer.fox_points = int(buyer.fox_points or 0) + int(order.points_amount)
                    order.status = "approved"
                    order.decided_at = now_utc()
                    order.decided_by = 0
                    order.charge_id = charge_id
                    session.commit()
                    user_msg = (f"✅ پرداخت استارزی انجام شد (سفارش #{order.id}).\n"
                                f"{order.points_amount:,} روب پوینت 💲 به حسابت اضافه شد.\n💰 موجودی جدید: {buyer.fox_points:,}")
                    admin_msg = (f"⭐ پرداخت استارزی: {order.points_amount:,} روب پوینت برای {user_id} (@{order.username or '—'})\n"
                                 f"{order.stars_amount} ⭐ · سفارش #{order.id} · تحویل خودکار انجام شد.\ncharge_id: {charge_id}")
            except Exception:
                logger.exception("stars delivery failed (order %s)", sp.invoice_payload)
                try:
                    session.rollback()
                    order = session.get(model, oid)
                    order.status = "stars_error"
                    order.charge_id = charge_id
                    session.commit()
                except Exception:
                    session.rollback()
                user_msg = (f"⚠️ پرداختت ثبت شد ولی تحویل خودکار مشکل داشت. به پشتیبانی بگو: {POINTS_SUPPORT_CONTACT}\n"
                            f"کد پیگیری: {charge_id}")
                admin_msg = (f"🚨 پرداخت استارزی انجام شد ولی تحویل خودکار خطا داد!\nسفارش {sp.invoice_payload} · کاربر {user_id} · {sp.total_amount} ⭐\n"
                             f"charge_id: {charge_id}\nدستی تحویل بده یا /refundstars {charge_id}")
    finally:
        session.close()
    if user_msg:
        try:
            await context.bot.send_message(chat_id=user_id, text=user_msg)
        except Exception:
            pass
    if admin_msg:
        await _notify_admins_text(context, admin_msg)
    raise ApplicationHandlerStop


async def paysupport_command(update, context):
    """تلگرام برای رباتی که استارز می‌گیره دستور /paysupport رو الزامی می‌دونه."""
    if not update.message:
        return
    await update.message.reply_text(
        "💬 پشتیبانی پرداخت\n\n"
        "اگه پرداخت استارزیت انجام شد ولی لول/روب پوینت نیومد، یا اشتباه پرداخت کردی، "
        f"کد پیگیری پرداخت (یا اسکرین‌شات) رو برای پشتیبانی بفرست: {POINTS_SUPPORT_CONTACT}",
        **reply_kwargs(update.message),
    )


async def refundstars_command(update, context):
    """فقط ادمین: /refundstars <charge_id> → استارز پرداخت‌شده رو به کاربر برمی‌گردونه."""
    if not update.message or not update.effective_user or not admin_only(update.effective_user.id):
        return
    cid = (context.args[0].strip() if context.args else "")
    if not cid:
        await update.message.reply_text("فرمت: /refundstars charge_id", **reply_kwargs(update.message))
        return
    session = get_session()
    try:
        order = None
        for model in (LevelPurchase, PointsShopOrder):
            order = session.query(model).filter(model.charge_id == cid).first()
            if order:
                break
        if order is None:
            await update.message.reply_text("❌ سفارشی با این charge_id پیدا نشد.", **reply_kwargs(update.message))
            return
        if order.status == "refunded":
            await update.message.reply_text("ℹ️ این پرداخت قبلاً ریفاند شده.", **reply_kwargs(update.message))
            return
        ok, err = await _try_refund_stars(context, order.user_id, cid)
        if not ok:
            await update.message.reply_text(f"❌ ریفاند ناموفق: {err}", **reply_kwargs(update.message))
            return
        was = order.status
        order.status = "refunded"
        session.commit()
        extra = "\n⚠️ سفارش قبلاً تحویل شده بود؛ لول/روب پوینت کاربر خودکار کم نمی‌شه، اگه لازمه دستی اصلاحش کن." if was == "approved" else ""
        await update.message.reply_text(f"✅ استارز به کاربر {order.user_id} برگشت داده شد.{extra}", **reply_kwargs(update.message))
    finally:
        session.close()


def flvl_method_text(pkg, user, stars_n):
    return (
        "🧾 خلاصه سفارش\n\n"
        f"⭐ خرید لول {pkg['level']}\n"
        f"📈 لول فعلی تو: {int(user.level or 1)} ← لول {pkg['level']}\n"
        f"💳 کارت به کارت: {pkg['price']:,} تومان\n"
        + (f"⭐ استارز تلگرام: {stars_n:,} استارز\n" if stars_available(stars_n) else "")
        + "\nروش پرداخت رو انتخاب کن ⬇️\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {FLVL_SUPPORT_CONTACT}"
    )


def rpts_method_text(flow):
    p = RPTS_PACKAGES[flow["package_key"]]
    qty = int(flow.get("qty", 1))
    stars_n = pkg_stars(p, qty)
    return (
        "🧾 خلاصه سفارش\n\n"
        f"💲 روب پوینت: {p['points'] * qty:,}" + (f" ({qty:,} × {p['points']:,})" if qty > 1 else "") + "\n"
        f"💳 کارت به کارت: {p['price'] * qty:,} تومان\n"
        + (f"⭐ استارز تلگرام: {stars_n:,} استارز\n" if stars_available(stars_n) else "")
        + "\nروش پرداخت رو انتخاب کن ⬇️\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}"
    )


def rpts_method_keyboard(flow):
    p = RPTS_PACKAGES[flow["package_key"]]
    stars_n = pkg_stars(p, int(flow.get("qty", 1)))
    rows = [[InlineKeyboardButton("💳 کارت به کارت", callback_data="rpts:card:0")]]
    if stars_available(stars_n):
        rows.append([InlineKeyboardButton(f"⭐ پرداخت با استارز — {stars_n:,} ⭐", callback_data="rpts:stars:0")])
    rows.append([InlineKeyboardButton("❌ لغو خرید", callback_data="rpts:cancel:0")])
    return InlineKeyboardMarkup(rows)


# ---------- خرید سطح (لول کل) 🦊 ----------

LEVEL_PACKAGES = {
    "10": {"level": 10, "price": 500000},
    "20": {"level": 20, "price": 850000},
}
FLVL_CARD_NUMBER = GIFT_CARD_NUMBER          # همان شماره کارت خرید گیفت
FLVL_CARD_OWNER = GIFT_CARD_OWNER
FLVL_SUPPORT_CONTACT = POINTS_SUPPORT_CONTACT


def buyer_identity_text(user):
    """شناسه خریدار برای پشتیبانی: آیدی عددی + یوزرنیم + نام."""
    uname = f"@{user.username}" if getattr(user, "username", None) else "ندارد"
    name = " ".join(x for x in [getattr(user, "first_name", None), getattr(user, "last_name", None)] if x) or "—"
    return f"🆔 آیدی عددی: {user.telegram_id}\n👤 شناسه کاربری: {uname}\n📛 نام: {name}"


def flvl_package_label(key):
    p = LEVEL_PACKAGES[key]
    return f"⭐ خرید لول {p['level']} — {p['price']:,} تومان"


def flvl_shop_text():
    return (
        "⭐ خرید سطح (لول)\n\n"
        "با خرید هر بسته، لول کل حساب تو مستقیم به همون لول می‌رسه.\n\n"
        + "\n".join(f"┘─ لول {p['level']} — {p['price']:,} تومان" for p in LEVEL_PACKAGES.values())
        + "\n\nیکی از گزینه‌ها رو انتخاب کن ⬇️\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {FLVL_SUPPORT_CONTACT}"
    )


def flvl_shop_keyboard():
    rows = [[InlineKeyboardButton(flvl_package_label(k), callback_data=f"flvl:pick:{k}")] for k in LEVEL_PACKAGES]
    rows.append([InlineKeyboardButton("🔙 بازگشت به فروشگاه", callback_data="gift:backshop:0:0")])
    return InlineKeyboardMarkup(rows)


def flvl_order_summary_text(flow, user):
    pkg = LEVEL_PACKAGES[flow["package_key"]]
    return (
        f"🧾 خلاصه سفارش\n\n"
        f"⭐ خرید لول {pkg['level']}\n"
        f"📈 لول فعلی تو: {int(user.level or 1)} ← لول {pkg['level']}\n"
        f"💰 مبلغ قابل پرداخت: {pkg['price']:,} تومان\n\n"
        f"💳 پرداخت کارت به کارت به شماره کارت زیر:\n"
        f"{FLVL_CARD_NUMBER}\n"
        f"به نام: {FLVL_CARD_OWNER}\n\n"
        f"بعد از واریز، عکس رسیدِ پرداخت رو همینجا بفرست تا سفارش برای پشتیبانی ارسال بشه.\n\n"
        f"⚠️ توجه: فقط عکس رسید واقعی پرداخت رو بفرست.\n"
        f"🚫 اگه رسید فیک (جعلی) بفرستی، توسط پشتیبانی به‌طور دائم از ربات بن می‌شی.\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {FLVL_SUPPORT_CONTACT}"
    )


def flvl_admin_caption(order, user=None):
    ident = buyer_identity_text(user) if user is not None else f"🆔 آیدی عددی: {order.user_id}\n👤 شناسه کاربری: {('@' + order.username) if order.username else 'ندارد'}"
    cur = f"\n📈 لول فعلی: {int(user.level or 1)}" if user is not None else ""
    return (
        f"🆕 سفارش خرید لول #{order.id}\n\n"
        f"⭐ لول درخواستی: {order.target_level}{cur}\n"
        f"💰 مبلغ: {order.price:,} تومان\n"
        f"{ident}\n"
        f"🕐 زمان سفارش: {jalali_datetime_str(tehran_dt(order.created_at))}\n\n"
        f"⏳ وضعیت: در انتظار بررسی"
    )


def flvl_admin_keyboard(order_id, user_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ تایید", callback_data=f"flvlad:approve:{order_id}"),
            InlineKeyboardButton("❌ رد", callback_data=f"flvlad:reject:{order_id}"),
        ],
        [InlineKeyboardButton("🚫 بن کاربر (رسید فیک)", callback_data=f"fakeban:{int(user_id)}")],
    ])


def _clear_shop_flows(context):
    for k in ("gift_flow", "points_flow", "flvl_flow", "rpts_flow"):
        context.user_data.pop(k, None)


async def flvl_button(update, context):
    q = update.callback_query
    try:
        _, action, arg = q.data.split(":")
    except Exception:
        await q.answer()
        return
    if not await require_membership(update, context):
        return
    if action == "shop":
        _clear_shop_flows(context)
        await q.answer()
        await q.message.edit_text(flvl_shop_text(), reply_markup=flvl_shop_keyboard())
        return
    if action == "cancel":
        _clear_shop_flows(context)
        await q.answer("❌ خرید لغو شد.")
        await q.message.edit_text(flvl_shop_text(), reply_markup=flvl_shop_keyboard())
        return
    if action in ("pick", "card", "stars"):
        pkg = LEVEL_PACKAGES.get(arg)
        if not pkg:
            await q.answer()
            return
        session = get_session()
        try:
            user = get_or_create_user(session, q.from_user)
            if int(user.level or 1) >= pkg["level"]:
                await q.answer(f"✅ لول تو همین الان {int(user.level or 1)}ـه و این بسته برات لازم نیست.", show_alert=True)
                return
            pending = session.query(LevelPurchase).filter(
                LevelPurchase.user_id == user.telegram_id, LevelPurchase.status == "pending"
            ).first()
            if pending:
                await q.answer(
                    f"⏳ سفارش قبلی شما (#{pending.id}) هنوز در انتظار بررسی پشتیبانیه. بعد از تعیین‌تکلیف می‌تونی سفارش جدید بدی.",
                    show_alert=True,
                )
                return
            stars_n = pkg_stars(pkg)
            if action == "pick":
                _clear_shop_flows(context)
                await q.answer()
                rows = [[InlineKeyboardButton("💳 کارت به کارت", callback_data=f"flvl:card:{arg}")]]
                if stars_available(stars_n):
                    rows.append([InlineKeyboardButton(f"⭐ پرداخت با استارز — {stars_n:,} ⭐", callback_data=f"flvl:stars:{arg}")])
                rows.append([InlineKeyboardButton("❌ لغو خرید", callback_data="flvl:cancel:0")])
                await q.message.edit_text(flvl_method_text(pkg, user, stars_n), reply_markup=InlineKeyboardMarkup(rows))
                return
            if action == "stars":
                if not stars_available(stars_n):
                    await q.answer("پرداخت استارزی برای این بسته فعال نیست؛ کارت‌به‌کارت رو بزن.", show_alert=True)
                    return
                order = session.query(LevelPurchase).filter(
                    LevelPurchase.user_id == user.telegram_id,
                    LevelPurchase.status == "stars_pending",
                    LevelPurchase.package_key == arg,
                ).first()
                if order is None:
                    order = LevelPurchase(
                        user_id=user.telegram_id, username=user.username, package_key=arg,
                        target_level=pkg["level"], price=pkg["price"], status="stars_pending",
                        payment_method="stars", stars_amount=stars_n, started_at=now_utc(),
                    )
                    session.add(order)
                else:
                    order.target_level = pkg["level"]
                    order.price = pkg["price"]
                    order.stars_amount = stars_n
                session.commit()
                oid = order.id
                _clear_shop_flows(context)
                await q.answer()
                try:
                    await send_stars_invoice(
                        context.bot, q.message.chat_id, f"خرید لول {pkg['level']}",
                        f"ارتقای لول کل حساب تو به لول {pkg['level']}", f"lvl:{oid}", stars_n,
                    )
                except Exception:
                    logger.exception("send_invoice (level) failed")
                    await q.message.reply_text("⚠️ ساخت فاکتور استارزی ناموفق بود؛ چند لحظه بعد دوباره امتحان کن یا کارت‌به‌کارت بزن.")
                    return
                await q.message.reply_text("⭐ فاکتور بالا رو با دکمه‌ی «پرداخت» تایید کن؛ بعد از پرداخت لولت بلافاصله تغییر می‌کنه.")
                return
            flow = {"stage": "await_receipt", "package_key": arg, "started_at": now_utc().isoformat()}
            _clear_shop_flows(context)
            context.user_data["flvl_flow"] = flow
            await q.answer()
            await q.message.edit_text(
                flvl_order_summary_text(flow, user),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ لغو خرید", callback_data="flvl:cancel:0")]]),
            )
        finally:
            session.close()
        return
    await q.answer()


async def finalize_flvl_order(update, context, flow):
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        pkg = LEVEL_PACKAGES.get(flow["package_key"])
        if not pkg:
            context.user_data.pop("flvl_flow", None)
            return
        try:
            started_at = datetime.fromisoformat(flow["started_at"])
        except Exception:
            started_at = now_utc()
        order = LevelPurchase(
            user_id=user.telegram_id,
            username=user.username,
            package_key=flow["package_key"],
            target_level=pkg["level"],
            price=pkg["price"],
            receipt_file_id=update.message.photo[-1].file_id,
            status="pending",
            started_at=started_at,
        )
        session.add(order)
        session.commit()
        order_id = order.id
        context.user_data.pop("flvl_flow", None)
        await update.message.reply_text(
            f"✅ سفارش خرید لول {order.target_level} ثبت شد (شماره سفارش: {order_id}).\n"
            f"⏳ منتظر تایید پشتیبانی باشید؛ بعد از تایید، لولت بلافاصله تغییر می‌کنه.\n"
            f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {FLVL_SUPPORT_CONTACT}",
            **reply_kwargs(update.message)
        )
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_photo(
                    chat_id=admin_id,
                    photo=order.receipt_file_id,
                    caption=flvl_admin_caption(order, user),
                    reply_markup=flvl_admin_keyboard(order_id, order.user_id),
                )
            except Exception:
                logger.warning("ارسال سفارش خرید لول به ادمین %s ناموفق بود", admin_id)
    finally:
        session.close()


async def _receipt_gate(update, context, flow_key, finalize):
    flow = context.user_data.get(flow_key)
    if not flow or flow.get("stage") != "await_receipt":
        return
    if not update.message:
        return
    if update.message.photo:
        await finalize(update, context, flow)
        raise ApplicationHandlerStop
    txt = (update.message.text or "").strip()
    if txt in {"لغو", "/cancel", "/cancelgift"}:
        context.user_data.pop(flow_key, None)
        await update.message.reply_text("❌ خرید لغو شد.", **reply_kwargs(update.message))
        raise ApplicationHandlerStop
    await update.message.reply_text(
        "⚠️ فقط عکس رسید پرداخت رو بفرست تا سفارش برای پشتیبانی ارسال بشه.\n"
        "🚫 رسید فیک (جعلی) باعث بن دائمی توسط پشتیبانی می‌شه.\n"
        "برای انصراف، «لغو» رو بفرست.",
        **reply_kwargs(update.message)
    )
    raise ApplicationHandlerStop


async def flvl_flow_gate(update, context):
    await _receipt_gate(update, context, "flvl_flow", finalize_flvl_order)


async def flvl_admin_button(update, context):
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id not in ADMIN_IDS:
        await q.answer("⛔️ این دکمه فقط برای پشتیبانیه.", show_alert=True)
        return
    m = re.fullmatch(r"flvlad:(approve|reject):(\d+)", q.data or "")
    if not m:
        await q.answer()
        return
    action, order_id = m.group(1), int(m.group(2))
    session = get_session()
    try:
        order = session.get(LevelPurchase, order_id)
        if not order:
            await q.answer("این سفارش دیگه پیدا نشد.", show_alert=True)
            return
        if order.status != "pending":
            await q.answer("قبلاً روی این سفارش تصمیم گرفته شده.", show_alert=True)
            return
        buyer = session.get(User, order.user_id)
        if action == "approve":
            if buyer is None:
                await q.answer("⚠️ کاربر سفارش‌دهنده پیدا نشد؛ تایید انجام نشد.", show_alert=True)
                return
            old_level = int(buyer.level or 1)
            if old_level >= order.target_level:
                await q.answer(
                    f"⚠️ لول این کاربر الان {old_level}ـه (≥ {order.target_level}) و ارتقا معنی نداره. اگه لازمه سفارش رو رد کن.",
                    show_alert=True,
                )
                return
            # دقیقاً مثل دستور ادمین «setlevel»: لول + تعداد روب‌روب لازم + جایزه‌های لول
            buyer.level = order.target_level
            buyer.fox_claim_count = max(int(buyer.fox_claim_count or 0), user_level_requirement(order.target_level))
            rewards = apply_level_rewards(session, buyer, old_level, order.target_level)
            order.status = "approved"
            order.decided_at = now_utc()
            order.decided_by = q.from_user.id
            session.commit()
            await q.answer("✅ تایید شد.", show_alert=True)
            try:
                await q.message.edit_caption(caption=flvl_admin_caption(order) + "\n✅ تایید شد و لول کاربر تنظیم شد.")
            except Exception:
                pass
            msg = (
                f"✅ سفارش شما (#{order.id}) تایید شد!\n"
                f"🎉 لول تو از {old_level} به {order.target_level} رسید.\n\n"
                f"🔓 قابلیت‌های این سطح:\n{level_capabilities(order.target_level)}"
            )
            if rewards:
                msg += "\n\n" + level_up_message(old_level, order.target_level, rewards)
            try:
                await context.bot.send_message(chat_id=order.user_id, text=msg)
            except Exception:
                pass
        else:
            order.status = "rejected"
            order.decided_at = now_utc()
            order.decided_by = q.from_user.id
            session.commit()
            await q.answer("❌ رد شد.", show_alert=True)
            try:
                await q.message.edit_caption(caption=flvl_admin_caption(order) + "\n❌ رد شد.")
            except Exception:
                pass
            try:
                await context.bot.send_message(
                    chat_id=order.user_id,
                    text=(
                        f"❌ سفارش شما (#{order.id}) رد شد.\n"
                        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {FLVL_SUPPORT_CONTACT}"
                    ),
                )
            except Exception:
                pass
    finally:
        session.close()


# ---------- خرید روب پوینت 💲 (با تعداد دلخواه) ----------

RPTS_PACKAGES = {
    "500k": {"points": 500000, "price": 55000, "qty": False},
    "1m": {"points": 1000000, "price": 95000, "qty": True},     # فقط بسته‌ی ۱ میلیونی ➖/➕ دارد
}


def rpts_label(key):
    p = RPTS_PACKAGES[key]
    return f"💲 {p['points']:,} روب پوینت — {p['price']:,} تومان"


def rpts_shop_text():
    return (
        "💲 خرید روب پوینت\n\n"
        + "\n".join(f"┘─ {p['points']:,} روب پوینت 💲 — {p['price']:,} تومان" for p in RPTS_PACKAGES.values())
        + "\n\nیکی از بسته‌ها رو انتخاب کن ⬇️\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}"
    )


def rpts_shop_keyboard():
    rows = [[InlineKeyboardButton(rpts_label(k), callback_data=f"rpts:pick:{k}")] for k in RPTS_PACKAGES]
    rows.append([InlineKeyboardButton("🔙 بازگشت به فروشگاه", callback_data="gift:backshop:0:0")])
    return InlineKeyboardMarkup(rows)


def rpts_qty_text(key, qty):
    p = RPTS_PACKAGES[key]
    return (
        f"💲 خرید روب پوینت\n\n"
        f"📦 بسته: {p['points']:,} روب پوینت — {p['price']:,} تومان\n"
        f"🔢 تعداد رو با ➖ و ➕ تنظیم کن (بدون سقف).\n\n"
        f"🪙 مجموع روب پوینت: {p['points'] * qty:,}\n"
        f"💰 مبلغ کل ({qty:,} عدد): {p['price'] * qty:,} تومان\n\n"
        f"وقتی تعداد درست بود، «✅ تایید تعداد» رو بزن."
    )


def rpts_qty_keyboard(qty):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("➖", callback_data="rpts:dec:1"),
            InlineKeyboardButton(f"{qty:,}", callback_data="rpts:noop:0"),
            InlineKeyboardButton("➕", callback_data="rpts:inc:1"),
        ],
        [
            InlineKeyboardButton("➖10", callback_data="rpts:dec:10"),
            InlineKeyboardButton("➕10", callback_data="rpts:inc:10"),
            InlineKeyboardButton("➖100", callback_data="rpts:dec:100"),
            InlineKeyboardButton("➕100", callback_data="rpts:inc:100"),
        ],
        [InlineKeyboardButton("✅ تایید تعداد", callback_data="rpts:ok:0")],
        [InlineKeyboardButton("🔙 بازگشت به بسته‌ها", callback_data="rpts:shop:0")],
        [InlineKeyboardButton("❌ لغو خرید", callback_data="rpts:cancel:0")],
    ])


def rpts_summary_text(flow):
    p = RPTS_PACKAGES[flow["package_key"]]
    qty = flow["qty"]
    return (
        f"🧾 خلاصه سفارش\n\n"
        f"💲 روب پوینت: {p['points'] * qty:,}"
        + (f" ({qty:,} × {p['points']:,})" if qty > 1 else "") + "\n"
        f"💰 مبلغ قابل پرداخت: {p['price'] * qty:,} تومان\n\n"
        f"💳 پرداخت کارت به کارت به شماره کارت زیر:\n"
        f"{FLVL_CARD_NUMBER}\n"
        f"به نام: {FLVL_CARD_OWNER}\n\n"
        f"بعد از واریز، عکس رسیدِ پرداخت رو همینجا بفرست تا سفارش برای پشتیبانی ارسال بشه.\n\n"
        f"⚠️ توجه: فقط عکس رسید واقعی پرداخت رو بفرست.\n"
        f"🚫 اگه رسید فیک (جعلی) بفرستی، توسط پشتیبانی به‌طور دائم از ربات بن می‌شی.\n"
        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}"
    )


def rpts_admin_caption(order, user=None):
    ident = buyer_identity_text(user) if user is not None else f"🆔 آیدی عددی: {order.user_id}\n👤 شناسه کاربری: {('@' + order.username) if order.username else 'ندارد'}"
    return (
        f"🆕 سفارش خرید روب پوینت #{order.id}\n\n"
        f"💲 مقدار: {order.points_amount:,} روب پوینت"
        + (f" ({order.quantity:,} × {order.unit_points:,})" if order.quantity > 1 else "") + "\n"
        f"💰 مبلغ: {order.price:,} تومان\n"
        f"{ident}\n"
        f"🕐 زمان سفارش: {jalali_datetime_str(tehran_dt(order.created_at))}\n\n"
        f"⏳ وضعیت: در انتظار بررسی"
    )


def rpts_admin_keyboard(order_id, user_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ تایید", callback_data=f"rptsad:approve:{order_id}"),
            InlineKeyboardButton("❌ رد", callback_data=f"rptsad:reject:{order_id}"),
        ],
        [InlineKeyboardButton("🚫 بن کاربر (رسید فیک)", callback_data=f"fakeban:{int(user_id)}")],
    ])


async def rpts_button(update, context):
    q = update.callback_query
    try:
        _, action, arg = q.data.split(":")
    except Exception:
        await q.answer()
        return
    if not await require_membership(update, context):
        return
    if action == "noop":
        await q.answer()
        return
    if action in ("shop", "cancel"):
        _clear_shop_flows(context)
        await q.answer("❌ خرید لغو شد." if action == "cancel" else None)
        await q.message.edit_text(rpts_shop_text(), reply_markup=rpts_shop_keyboard())
        return
    if action == "pick":
        p = RPTS_PACKAGES.get(arg)
        if not p:
            await q.answer()
            return
        _clear_shop_flows(context)
        if p["qty"]:
            context.user_data["rpts_flow"] = {"stage": "qty", "package_key": arg, "qty": 1}
            await q.answer()
            await q.message.edit_text(rpts_qty_text(arg, 1), reply_markup=rpts_qty_keyboard(1))
        else:
            flow = {"stage": "method", "package_key": arg, "qty": 1}
            context.user_data["rpts_flow"] = flow
            await q.answer()
            await q.message.edit_text(rpts_method_text(flow), reply_markup=rpts_method_keyboard(flow))
        return
    flow = context.user_data.get("rpts_flow") or {}
    if action in ("inc", "dec"):
        if flow.get("stage") != "qty":
            await q.answer("لطفاً دوباره از فروشگاه شروع کن.", show_alert=True)
            return
        try:
            step = max(1, int(arg))
        except Exception:
            step = 1
        qty = int(flow.get("qty", 1))
        qty = qty + step if action == "inc" else max(1, qty - step)
        if qty == flow.get("qty"):
            await q.answer("حداقل تعداد ۱ ـه.")
            return
        flow["qty"] = qty
        context.user_data["rpts_flow"] = flow
        await q.answer()
        await q.message.edit_text(rpts_qty_text(flow["package_key"], qty), reply_markup=rpts_qty_keyboard(qty))
        return
    if action == "ok":
        if flow.get("stage") != "qty":
            await q.answer("لطفاً دوباره از فروشگاه شروع کن.", show_alert=True)
            return
        flow["stage"] = "method"
        context.user_data["rpts_flow"] = flow
        await q.answer()
        await q.message.edit_text(rpts_method_text(flow), reply_markup=rpts_method_keyboard(flow))
        return
    if action in ("card", "stars"):
        if flow.get("stage") != "method":
            await q.answer("لطفاً دوباره از فروشگاه شروع کن.", show_alert=True)
            return
        p = RPTS_PACKAGES.get(flow.get("package_key"))
        if not p:
            await q.answer()
            return
        qty = max(1, int(flow.get("qty", 1)))
        if action == "card":
            flow["stage"] = "await_receipt"
            flow["started_at"] = now_utc().isoformat()
            context.user_data["rpts_flow"] = flow
            await q.answer()
            await q.message.edit_text(
                rpts_summary_text(flow),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ لغو خرید", callback_data="rpts:cancel:0")]]),
            )
            return
        stars_n = pkg_stars(p, qty)
        if not stars_available(stars_n):
            await q.answer("پرداخت استارزی برای این مقدار فعال نیست؛ کارت‌به‌کارت رو بزن.", show_alert=True)
            return
        session = get_session()
        try:
            user = get_or_create_user(session, q.from_user)
            order = session.query(PointsShopOrder).filter(
                PointsShopOrder.user_id == user.telegram_id,
                PointsShopOrder.status == "stars_pending",
                PointsShopOrder.package_key == flow["package_key"],
                PointsShopOrder.quantity == qty,
            ).first()
            if order is None:
                order = PointsShopOrder(
                    user_id=user.telegram_id, username=user.username, package_key=flow["package_key"],
                    unit_points=p["points"], quantity=qty, points_amount=p["points"] * qty,
                    price=p["price"] * qty, status="stars_pending", payment_method="stars",
                    stars_amount=stars_n, started_at=now_utc(),
                )
                session.add(order)
            else:
                order.stars_amount = stars_n
                order.price = p["price"] * qty
            session.commit()
            oid = order.id
        finally:
            session.close()
        _clear_shop_flows(context)
        await q.answer()
        try:
            await send_stars_invoice(
                context.bot, q.message.chat_id, f"{p['points'] * qty:,} روب پوینت",
                f"خرید {p['points'] * qty:,} روب پوینت برای حساب خودت", f"rpt:{oid}", stars_n,
            )
        except Exception:
            logger.exception("send_invoice (points) failed")
            await q.message.reply_text("⚠️ ساخت فاکتور استارزی ناموفق بود؛ چند لحظه بعد دوباره امتحان کن یا کارت‌به‌کارت بزن.")
            return
        await q.message.reply_text("⭐ فاکتور بالا رو با دکمه‌ی «پرداخت» تایید کن؛ بعد از پرداخت روب پوینت‌ها بلافاصله به حسابت اضافه می‌شن.")
        return
    await q.answer()


async def finalize_rpts_order(update, context, flow):
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        p = RPTS_PACKAGES.get(flow["package_key"])
        if not p:
            context.user_data.pop("rpts_flow", None)
            return
        qty = max(1, int(flow.get("qty", 1)))
        try:
            started_at = datetime.fromisoformat(flow["started_at"])
        except Exception:
            started_at = now_utc()
        order = PointsShopOrder(
            user_id=user.telegram_id,
            username=user.username,
            package_key=flow["package_key"],
            unit_points=p["points"],
            quantity=qty,
            points_amount=p["points"] * qty,
            price=p["price"] * qty,
            receipt_file_id=update.message.photo[-1].file_id,
            status="pending",
            started_at=started_at,
        )
        session.add(order)
        session.commit()
        order_id = order.id
        context.user_data.pop("rpts_flow", None)
        await update.message.reply_text(
            f"✅ سفارش خرید روب پوینت ثبت شد (شماره سفارش: {order_id}).\n"
            f"⏳ منتظر تایید پشتیبانی باشید؛ بعد از تایید {order.points_amount:,} روب پوینت به حسابت اضافه می‌شه.\n"
            f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}",
            **reply_kwargs(update.message)
        )
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_photo(
                    chat_id=admin_id,
                    photo=order.receipt_file_id,
                    caption=rpts_admin_caption(order, user),
                    reply_markup=rpts_admin_keyboard(order_id, order.user_id),
                )
            except Exception:
                logger.warning("ارسال سفارش خرید روب پوینت به ادمین %s ناموفق بود", admin_id)
    finally:
        session.close()


async def rpts_flow_gate(update, context):
    flow = context.user_data.get("rpts_flow")
    if not flow or flow.get("stage") not in ("await_receipt", "qty"):
        return
    if flow.get("stage") == "qty":
        return          # هنوز تعداد تایید نشده؛ پیام‌های عادی را مزاحم نشو
    await _receipt_gate(update, context, "rpts_flow", finalize_rpts_order)


async def rpts_admin_button(update, context):
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id not in ADMIN_IDS:
        await q.answer("⛔️ این دکمه فقط برای پشتیبانیه.", show_alert=True)
        return
    m = re.fullmatch(r"rptsad:(approve|reject):(\d+)", q.data or "")
    if not m:
        await q.answer()
        return
    action, order_id = m.group(1), int(m.group(2))
    session = get_session()
    try:
        order = session.get(PointsShopOrder, order_id)
        if not order:
            await q.answer("این سفارش دیگه پیدا نشد.", show_alert=True)
            return
        if order.status != "pending":
            await q.answer("قبلاً روی این سفارش تصمیم گرفته شده.", show_alert=True)
            return
        if action == "approve":
            buyer = session.get(User, order.user_id)
            if buyer is None:
                await q.answer("⚠️ کاربر سفارش‌دهنده پیدا نشد؛ تایید انجام نشد.", show_alert=True)
                return
            new_total = int(buyer.fox_points or 0) + int(order.points_amount)
            buyer.fox_points = new_total
            order.status = "approved"
            order.decided_at = now_utc()
            order.decided_by = q.from_user.id
            session.commit()
            await q.answer("✅ تایید شد.", show_alert=True)
            try:
                await q.message.edit_caption(caption=rpts_admin_caption(order) + "\n✅ تایید شد و روب پوینت واریز شد.")
            except Exception:
                pass
            try:
                await context.bot.send_message(
                    chat_id=order.user_id,
                    text=f"✅ سفارش شما (#{order.id}) تایید شد و {order.points_amount:,} روب پوینت 💲 به حسابت اضافه شد.\n💰 موجودی جدید: {buyer.fox_points:,}",
                )
            except Exception:
                pass
        else:
            order.status = "rejected"
            order.decided_at = now_utc()
            order.decided_by = q.from_user.id
            session.commit()
            await q.answer("❌ رد شد.", show_alert=True)
            try:
                await q.message.edit_caption(caption=rpts_admin_caption(order) + "\n❌ رد شد.")
            except Exception:
                pass
            try:
                await context.bot.send_message(
                    chat_id=order.user_id,
                    text=(
                        f"❌ سفارش شما (#{order.id}) رد شد.\n"
                        f"در صورت بروز مشکل با پشتیبانی تماس بگیرید: {POINTS_SUPPORT_CONTACT}"
                    ),
                )
            except Exception:
                pass
    finally:
        session.close()


async def _active_jail(session, user):
    if not user:
        return False
    until = getattr(user, "jail_until", None)
    if until and now_utc() < aware(until):
        return True
    if until:
        user.jail_until = None
        user.jail_reason = None
        user.jail_fine = 0
        user.jail_arrested_at = None
        session.commit()
    return False


def jail_block_text(user):
    left = _jail_time_left(user)
    return (
        "⛓️ زندانی هستی!\n\n"
        f"⏳ زمان باقی‌مانده: {jail_duration_text(left)}\n"
        '🔒 برای دیدن سلولت بنویس «زندان روبی».\n'
        "🚫 تا پایان حبس از دستورات روباهیو محرومی؛ ولی می‌تونی عادی چت کنی."
    )


# پیام‌های معمولی (مثل «سلام») نباید حبس روبی رو یادآوری کنن؛ این یادآوری فقط وقتی
# نشون داده می‌شه که کاربر واقعاً بخواد از یک دستور/بخش ربات استفاده کنه.
_JAIL_ACTIVE_FLOW_FLAGS = (
    'admin_action', 'baby_collect_confirm', 'baby_name_mid', 'bank_action',
    'city_donate_chat_id', 'city_donate_message_id', 'pending_city_donation', 'friend_action', 'friend_add_owner',
    'gift_code_flow', 'jail_memory_wait', 'marriage_abort_confirm', 'marriage_accept_confirm',
    'marriage_continue_confirm', 'marriage_divorce_confirm', 'marriage_proposal',
    'marriage_proposal_confirm', 'marriage_transfer_confirm', 'marriage_transfer_mid',
    'marriage_transfer_panel_ref', 'pending_bank_transfer', 'pending_bank_deposit', 'pending_referral', 'ruby_setup',
)
_JAIL_CLAIM_ALIASES = {'روب روب', 'هور هور', 'عو عو'}


def _looks_like_bot_command(text, context, include_flows=True):
    """آیا این متن واقعاً یک تلاش برای اجرای دستور/بخشی از ربات است؟ (نه یک پیام معمولی مثل «سلام»)
    include_flows=False: فقط خودِ دستورها حساب می‌شن (نه جریان‌های نیمه‌کاره‌ی قبلی)."""
    t = (text or '').strip()
    if not t:
        return False
    if t.startswith('/'):
        return True
    if t in _JAIL_CLAIM_ALIASES or (CLAIM_KEYWORD and t == CLAIM_KEYWORD):
        return True
    if t.lower() in ATTACK_KEYWORDS:
        return True
    if t in FOX_COMMAND_PHRASES:
        return True
    if _feature_key_for_text(t):
        return True
    if include_flows and any(context.user_data.get(k) for k in _JAIL_ACTIVE_FLOW_FLAGS):
        return True
    return False


async def ban_gate(update, context):
    """محرومیت قبلی + زندان روبی را قبل از تمام بخش‌های ربات اعمال می‌کند."""
    user_tg = update.effective_user
    if not user_tg or user_tg.id in ADMIN_IDS:
        return
    text = (update.message.text or "").strip() if update.message else ""
    jail_cmd = text in {"زندان روبی", "زندان روباهیو", "⛓️ زندان روبی"}
    session = get_session()
    try:
        u = session.get(User, user_tg.id)
        if not u:
            return
        # بن قبلی
        banned = bool(getattr(u, "is_banned", 0))
        if not banned and getattr(u, "banned_until", None):
            if now_utc() < aware(u.banned_until):
                banned = True
            else:
                u.banned_until = None
                session.commit()
        if banned:
            raise ApplicationHandlerStop

        # جریمه‌ی پشتیبانی: تا پرداخت نشه هیچ بخشی از ربات کار نمی‌کنه (فقط دکمه‌ی پرداخت).
        if int(getattr(u, "fine_amount", 0) or 0) > 0:
            msg = update.message
            if not msg:
                return
            # مرحله‌ی وارد کردن مبلغ برداشت از بانک برای پرداخت جریمه اجازه‌ی عبور دارد.
            if msg.text and context.user_data.get("fine_bank_wait"):
                return
            in_private = bool(update.effective_chat and update.effective_chat.type == "private")
            if in_private or (msg.text and _looks_like_bot_command(msg.text, context, include_flows=True)):
                _t = now_utc().timestamp()
                if _t - float(context.user_data.get("_fine_notice_at") or 0) >= 2:
                    context.user_data["_fine_notice_at"] = _t
                    if in_private:
                        await msg.reply_text(fine_block_text(u), reply_markup=fine_pay_keyboard(), **reply_kwargs(msg))
                    else:
                        await msg.reply_text("💸 جریمه‌ی پرداخت‌نشده داری؛ برای پرداخت وارد پیوی ربات شو.", **reply_kwargs(msg))
                raise ApplicationHandlerStop
            return

        # ضداسپم: ۶ پیام متنی در ۱۰ ثانیه = ۱۵ دقیقه زندان روبی.
        _already_jailed = bool(getattr(u, "jail_until", None) and now_utc() < aware(u.jail_until))
        if update.message and update.message.text and not jail_cmd and not _already_jailed and not context.user_data.get("jail_memory_wait"):
            now=now_utc()
            window=aware(getattr(u,"spam_window_at",None))
            if not window or (now-window).total_seconds()>SPAM_WINDOW_SECONDS:
                u.spam_window_at=now; u.spam_count=1
            else:
                u.spam_count=int(u.spam_count or 0)+1
            if u.spam_count>=SPAM_MESSAGE_LIMIT:
                u.spam_count=0; u.spam_window_at=None
                u.jail_until=now+timedelta(seconds=SPAM_JAIL_SECONDS)
                u.jail_reason="اسپم کردن پیام‌های ربات"
                u.jail_fine=SPAM_FINE
                u.jail_arrested_at=now
                session.commit()
                await update.message.reply_text("🚨 اسپم زیاد انجام دادی و گرگ‌های پلیس دستگیرت کردند!\n\n⛓️ مدت حبس: ۱۵ دقیقه\n🏦 جریمه: ۷۵۰ روب‌پوینت\n\nبرای ورود به سلول بنویس «زندان روبی».".replace("\\n","\n"),**reply_kwargs(update.message))
                raise ApplicationHandlerStop
            session.commit()

        jailed = await _active_jail(session, u)
        if jailed:
            # دستور زندان روبی و جریان نوشتن خاطره اجازه عبور دارند.
            if jail_cmd or context.user_data.get("jail_memory_wait") or context.user_data.get("jail_bank_wait"):
                return
            msg = update.message
            # ویرایش پیام، استیکر، عکس، ویس و ... دستور نیستن؛ بی‌صدا رد می‌شن.
            if not msg or not msg.text:
                return
            # پیام معمولی (مثل «سلام» یا چت عادی) هیچ پاسخ زندانی نمی‌گیره و عادی ادامه پیدا می‌کنه.
            if not _looks_like_bot_command(msg.text, context, include_flows=False):
                # اگه یه جریان نیمه‌کاره (بانک، ازدواج و ...) از قبل باز مونده بود، بی‌صدا لغوش می‌کنیم
                # تا ورودی‌ش داخل بخش‌های ربات اجرا نشه (و این پیام هم تکرارِ پیام زندان نمی‌گیره).
                had_flow = False
                for _k in _JAIL_ACTIVE_FLOW_FLAGS:
                    if context.user_data.pop(_k, None):
                        had_flow = True
                if had_flow:
                    raise ApplicationHandlerStop
                return
            # فقط وقتی واقعاً یه دستور روباهیو می‌نویسه، زندانی بودنش یادآوری می‌شه
            # (برای جلوگیری از اسپم، حداکثر هر ۲ ثانیه یک بار).
            _t = now_utc().timestamp()
            if _t - float(context.user_data.get("_jail_notice_at") or 0) >= 2:
                context.user_data["_jail_notice_at"] = _t
                await msg.reply_text(jail_block_text(u), **reply_kwargs(msg))
            raise ApplicationHandlerStop
    finally:
        session.close()


def fine_block_text(u):
    reason = (getattr(u, "fine_reason", None) or "").strip()
    return ("💸 شما جریمه‌ی پرداخت‌نشده دارید!\n\n"
            f"💰 مبلغ جریمه: {int(u.fine_amount or 0):,} روب‌پوینت\n"
            + (f"📝 دلیل: {reason}\n" if reason else "")
            + "\n🚫 تا زمانی که جریمه رو پرداخت نکنی به هیچ‌کدوم از امکانات ربات و مینی‌اپ دسترسی نداری.")


def fine_pay_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 پرداخت مستقیم جریمه", callback_data="fine:pay")],
        [InlineKeyboardButton("💳 پرداخت با کارت بانکی", callback_data="fine:bank")],
    ])


async def fine_callback_gate(update, context):
    """کاربر جریمه‌شده هیچ دکمه‌ای جز دکمه‌ی پرداخت جریمه نمی‌تونه بزنه."""
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id in ADMIN_IDS:
        return
    if (q.data or "").startswith("fine:"):
        return
    session = get_session()
    try:
        u = session.get(User, q.from_user.id)
        if not u or int(getattr(u, "fine_amount", 0) or 0) <= 0:
            return
        await q.answer("💸 اول باید جریمه‌ات رو پرداخت کنی.", show_alert=True)
        raise ApplicationHandlerStop
    finally:
        session.close()


async def fine_pay_callback(update, context):
    q = update.callback_query
    session = get_session()
    try:
        u = session.query(User).filter(User.telegram_id == q.from_user.id).with_for_update().first()
        fine = int(getattr(u, "fine_amount", 0) or 0) if u else 0
        if not u or fine <= 0:
            await q.answer("✅ جریمه‌ای نداری.", show_alert=True)
            try:
                await q.message.edit_text("✅ جریمه‌ای نداری؛ می‌تونی از ربات استفاده کنی.")
            except Exception:
                pass
            return
        have = int(u.fox_points or 0)
        if have < fine:
            await q.answer(f"❌ روب‌پوینت کافی نداری.\nجریمه: {fine:,}\nموجودی تو: {have:,}", show_alert=True)
            return
        u.fox_points = have - fine
        u.fine_amount = 0
        u.fine_reason = None
        u.fine_at = None
        session.commit()
        left = int(u.fox_points or 0)
    finally:
        session.close()
    await q.answer("✅ جریمه پرداخت شد.")
    try:
        await q.message.edit_text(f"✅ جریمه‌ات ({fine:,} روب‌پوینت) پرداخت شد و دسترسی‌هات برگشت.\n💰 موجودی فعلی: {left:,} 🦊")
    except Exception:
        pass
    for aid in ADMIN_IDS:
        await notify_user_private(context.bot, aid, f"💸 کاربر {q.from_user.id} جریمه‌اش ({fine:,} روب‌پوینت) رو پرداخت کرد.")


def fine_bank_prompt_text(fine, wallet, bank_balance, title):
    need = max(1, fine - wallet)
    return (f"\n\n💳 پرداخت با کارت بانکی\n"
            f"{title}: {fine:,} روب‌پوینت\n"
            f"👛 موجودی کیف پول: {wallet:,} روب‌پوینت\n"
            f"🏦 موجودی بانک: {bank_balance:,} روب‌پوینت\n\n"
            f"➖ مقدار برداشت را وارد کنید (حداقل {need:,}).\n"
            f"مثال: 5000 / 5k / 5کا")


async def fine_bank_callback(update, context):
    """دکمه‌ی «پرداخت با کارت بانکی» برای جریمه‌ی پشتیبانی + دکمه‌ی بازگشت."""
    q = update.callback_query
    action = (q.data or "").split(":")[1] if ":" in (q.data or "") else ""
    session = get_session()
    try:
        u = session.get(User, q.from_user.id)
        fine = int(getattr(u, "fine_amount", 0) or 0) if u else 0
        if fine <= 0:
            context.user_data.pop("fine_bank_wait", None)
            await q.answer("✅ جریمه‌ای نداری.", show_alert=True)
            try:
                await q.message.edit_text("✅ جریمه‌ای نداری؛ می‌تونی از ربات استفاده کنی.")
            except Exception:
                pass
            return
        if action == "back":
            context.user_data.pop("fine_bank_wait", None)
            await q.answer()
            await q.message.edit_text(fine_block_text(u), reply_markup=fine_pay_keyboard())
            return
        account = session.query(BankAccount).filter(BankAccount.user_id == u.telegram_id).first()
        if not account:
            await q.answer("🏦 حساب بانکی روبی نداری؛ از «پرداخت مستقیم جریمه» استفاده کن.", show_alert=True)
            return
        apply_bank_interest(account, session)
        session.commit()
        context.user_data["fine_bank_wait"] = True
        context.user_data.pop("jail_bank_wait", None)
        _clean, _ents = bank_send_kwargs(u, account, fine_bank_prompt_text(fine, int(u.fox_points or 0), int(account.balance or 0), "💸 مبلغ جریمه"))
        await q.answer()
        await q.message.edit_text(
            _clean,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="fine:back")]]),
            entities=_ents,
        )
    finally:
        session.close()


async def handle_fine_bank_text(update, context):
    """مبلغ برداشت از بانک را می‌گیرد، از حساب بانکی کم می‌کند و جریمه (پشتیبانی یا زندان) را می‌پردازد."""
    kind = "fine" if context.user_data.get("fine_bank_wait") else ("jail" if context.user_data.get("jail_bank_wait") else None)
    msg = update.message
    if not kind or not msg or not msg.text or not update.effective_user:
        return False
    flag = "fine_bank_wait" if kind == "fine" else "jail_bank_wait"
    paid_info = None
    reply = None
    session = get_session()
    try:
        u = session.query(User).filter(User.telegram_id == update.effective_user.id).with_for_update().first()
        if kind == "fine":
            fine = int(getattr(u, "fine_amount", 0) or 0) if u else 0
            active = fine > 0
        else:
            fine = int(getattr(u, "jail_fine", 0) or 0) if u else 0
            active = bool(u) and fine > 0 and await _active_jail(session, u)
        if not active:
            context.user_data.pop(flag, None)
            return False
        account = session.query(BankAccount).filter(BankAccount.user_id == u.telegram_id).with_for_update().first()
        if not account:
            context.user_data.pop(flag, None)
            await msg.reply_text("🏦 حساب بانکی روبی نداری.", **reply_kwargs(msg))
            return True
        apply_bank_interest(account, session)
        try:
            amount = parse_amount(msg.text)
        except ValueError:
            amount = 0
        wallet = int(u.fox_points or 0)
        balance = int(account.balance or 0)
        need = max(1, fine - wallet)
        if amount <= 0:
            session.commit()
            reply = "❌ مبلغ نامعتبره؛ فقط عدد وارد کن.\nمثال: 5000 / 5k / 5کا"
        elif amount > balance:
            session.commit()
            reply = f"❌ موجودی بانک کافی نیست.\n🏦 موجودی بانک: {balance:,} روب‌پوینت"
        elif amount < need:
            session.commit()
            reply = (f"❌ این مبلغ برای پرداخت جریمه کافی نیست.\n"
                     f"💸 جریمه: {fine:,}\n👛 کیف پول: {wallet:,}\n"
                     f"➖ حداقل مبلغ برداشت: {need:,} روب‌پوینت")
        else:
            account.balance = balance - amount
            u.fox_points = wallet + amount
            session.add(BankTransaction(account_number=account.account_number, direction="withdraw", amount=amount,
                                        description="برداشت برای پرداخت جریمه"))
            u.fox_points = int(u.fox_points) - fine
            if kind == "fine":
                u.fine_amount = 0
                u.fine_reason = None
                u.fine_at = None
            else:
                u.jail_until = None
                u.jail_reason = None
                u.jail_fine = 0
                u.jail_arrested_at = None
            session.commit()
            paid_info = (amount, fine, int(u.fox_points or 0), int(account.balance or 0))
    finally:
        session.close()
    if paid_info is None:
        await msg.reply_text(reply, **reply_kwargs(msg))
        return True
    context.user_data.pop(flag, None)
    amount, fine, left, bank_left = paid_info
    if kind == "fine":
        await msg.reply_text(
            f"✅ {amount:,} روب‌پوینت از بانکت برداشت شد و جریمه‌ات ({fine:,} روب‌پوینت) پرداخت شد؛ دسترسی‌هات برگشت.\n"
            f"👛 موجودی کیف پول: {left:,} 🦊\n🏦 موجودی بانک: {bank_left:,}",
            **reply_kwargs(msg))
        for aid in ADMIN_IDS:
            await notify_user_private(context.bot, aid, f"💸 کاربر {update.effective_user.id} جریمه‌اش ({fine:,} روب‌پوینت) رو با برداشت از بانک پرداخت کرد.")
    else:
        await msg.reply_text(
            f"✅ {amount:,} روب‌پوینت از بانکت برداشت شد و جریمه‌ات ({fine:,} روب‌پوینت) پرداخت شد.\n"
            f"👛 موجودی کیف پول: {left:,} 🦊\n🏦 موجودی بانک: {bank_left:,}\n\n"
            + free_jail_text(),
            **reply_kwargs(msg))
    return True


async def jail_callback_gate(update, context):
    """هیچ دکمه‌ای جز دکمه‌های خود زندان در زمان حبس قابل استفاده نیست."""
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id in ADMIN_IDS:
        return
    session = get_session()
    try:
        u = session.get(User, q.from_user.id)
        if not u or not await _active_jail(session, u):
            return
        if (q.data or "").startswith("jail:"):
            return
        await q.answer("⛓️ اول باید از زندان روبی آزاد شوی.", show_alert=True)
        raise ApplicationHandlerStop
    finally:
        session.close()


async def fox_sick_gate_callback(update, context):
    """روباه مریض = هیچ دکمه‌ای (بانک، مارکت، لیدربرد، کارخونه و ...) کار نمی‌کند؛ فقط درمان و پرداخت جریمه/زندان."""
    q = update.callback_query
    if not q or not q.from_user or q.from_user.id in ADMIN_IDS:
        return
    data = q.data or ""
    if data.startswith(("foxsick:", "fine:", "jail:")) or data == "check_membership":
        return
    session = get_session()
    try:
        u = session.get(User, q.from_user.id)
        if not u:
            return
        if sync_fox_sickness(u):
            session.commit()
        if not u.fox_sick_since:
            return
        await q.answer("🤒 روباهت مریضه؛ تا خوب نشه هیچ بخشی کار نمی‌کنه. اول درمانش کن.", show_alert=True)
        raise ApplicationHandlerStop
    finally:
        session.close()


async def fox_sick_gate_message(update, context):
    """روباه مریض = هیچ دستور/بخشی از ربات (بانک، مارکت، لیدربرد، کارخونه و ...) کار نمی‌کند؛ فقط پنل درمان نشان داده می‌شود."""
    msg = update.message
    if not msg or not msg.text or not update.effective_user or update.effective_user.id in ADMIN_IDS:
        return
    text = msg.text.strip()
    if text.split("@")[0].split(" ")[0] == "/start":
        return
    if not _looks_like_bot_command(text, context, include_flows=True):
        return
    session = get_session()
    try:
        u = session.get(User, update.effective_user.id)
        if not u:
            return
        if sync_fox_sickness(u):
            session.commit()
        if not u.fox_sick_since:
            return
        for _k in _JAIL_ACTIVE_FLOW_FLAGS:
            context.user_data.pop(_k, None)
        await send_fox_sick_panel(msg, u)
        raise ApplicationHandlerStop
    finally:
        session.close()


# ---------- حمله روبی ----------

ATTACK_KEYWORDS = {"حمله", "اتک", "attack"}

ATTACK_EMOJIS = ("💉", "🧨", "💣", "🚀", "💥", "⚡")

async def _attack_reply(msg, text):
    """مثل شکار: اول یک ایموجی تصادفی (انیمیشن) می‌آید، ۳ ثانیه بعد نتیجه‌ی حمله به‌صورت ریپلای روی همان ایموجی."""
    try:
        emoji_msg = await msg.reply_text(random.choice(ATTACK_EMOJIS), **reply_kwargs(msg))
    except Exception as e:
        logger.info("attack emoji send failed: %s", e)
        await msg.reply_text(text, **reply_kwargs(msg))
        return
    await asyncio.sleep(3)
    try:
        await emoji_msg.reply_text(text)
    except Exception:
        await msg.reply_text(text, **reply_kwargs(msg))


async def attack_command(update, context):
    if not await require_membership(update, context):
        return
    msg = update.message
    if not msg.reply_to_message or not msg.reply_to_message.from_user:
        await msg.reply_text("⚔️ برای حمله، روی پیام کاربر موردنظر ریپلای کن و بنویس «حمله».", **reply_kwargs(msg))
        return
    target_tg = msg.reply_to_message.from_user
    if target_tg.id == update.effective_user.id or target_tg.is_bot:
        await msg.reply_text("❌ نمی‌تونی به خودت یا ربات حمله کنی.", **reply_kwargs(msg))
        return
    if int(target_tg.id) in ADMIN_IDS:
        await msg.reply_text("شما نمیتوانی به تیم مدیریت حمله کنی⚠️", **reply_kwargs(msg))
        return
    session = get_session()
    try:
        attacker = get_or_create_user(session, update.effective_user)
        target = get_or_create_user(session, target_tg)
        left = seconds_left(attacker.last_attack_at, ATTACK_COOLDOWN_SECONDS)
        if left:
            await msg.reply_text(f"⛄ نیروهات زیر برف موندن! {format_duration(left)} دیگه می‌تونی دوباره حمله کنی.", **reply_kwargs(msg))
            return
        if vip_attack_shielded(target):
            attacker.last_attack_at = now_utc()
            session.commit()
            attacker_name = user_mention(attacker)
            target_name = user_mention(target)
            shielded = True
        else:
            shielded = False
            # هدف جغد داره → ۳۰ دقیقه فرصت داره تصمیم بگیره (محافظت / اجازه‌ی حمله)
            if int(target.owl_catch_count or 0) >= 1 and int(target.fox_points or 0) > 0:
                attacker.last_attack_at = now_utc()
                pending = attack_owl.create_pending(session, attacker, target, msg.chat_id, msg.message_id)
                session.commit()
                pending_id = pending.id
                owl_pending = True
            else:
                owl_pending = False
    finally:
        session.close()
    if not shielded and owl_pending:
        await asyncio.to_thread(attack_owl.send_decision_message, pending_id)
        return
    if shielded:
        await _attack_reply(
            msg,
            f"⚔️ {attacker_name} به {target_name} حمله کرد!\n\n"
            "🔥 آتش‌های روباه این فرد را از حملات نجات دادند 🔥"
        )
        return
    session = get_session()
    try:
        attacker = get_or_create_user(session, update.effective_user)
        target = get_or_create_user(session, target_tg)
        target_balance = int(target.fox_points or 0)
        stolen = int(target_balance * ATTACK_STEAL_RATE)
        attacker.last_attack_at = now_utc()
        if stolen > 0:
            target.fox_points = target_balance - stolen
            attacker.fox_points = int(attacker.fox_points or 0) + stolen
        session.commit()
        attacker_balance = int(attacker.fox_points or 0)
        target_balance_after = int(target.fox_points or 0)
        attacker_name = user_mention(attacker)
        target_name = user_mention(target)
    finally:
        session.close()
    if stolen > 0:
        text = (
            f"⚔️ {attacker_name} به {target_name} حمله کرد!\n\n"
            f"💰 مبلغ برداشت‌شده: {stolen:,} روب‌پوینت\n"
            f"🦊 موجودی حمله‌کننده: {attacker_balance:,} روب‌پوینت\n"
            f"🎯 موجودی حمله‌خورده: {target_balance_after:,} روب‌پوینت"
        )
    else:
        text = (
            f"⚔️ {attacker_name} به {target_name} حمله کرد!\n\n"
            f"❌ موجودی طرف مقابل خیلی کم بود و چیزی گرفته نشد."
        )
    await _attack_reply(msg, text)


async def attack_owl_button(update, context):
    """دکمه‌های تصمیم‌گیری هدفِ حمله: محافظت با جغد / اجازه‌ی حمله / بروزرسانی."""
    q = update.callback_query
    try:
        _, action, raw_id = q.data.split(":")
        att_id = int(raw_id)
    except Exception:
        await q.answer()
        return
    if action == "refresh":
        session = get_session()
        try:
            att = session.get(attack_owl.PendingAttack, att_id)
            if not att or att.status != "pending":
                await q.answer("این حمله تموم شده.", show_alert=True)
                return
            left = attack_owl.left_seconds(att)
        finally:
            session.close()
        await q.answer(f"⏳ زمان باقی‌مانده: {attack_owl.fmt_left(left)}", show_alert=True)
        await asyncio.to_thread(attack_owl.refresh_decision_message, att_id)
        return
    result = await asyncio.to_thread(attack_owl.resolve, att_id, action, q.from_user.id)
    if not result.get("ok"):
        await q.answer(result.get("error", "خطا"), show_alert=True)
        return
    await q.answer("🦉 جغدت ازت محافظت کرد!" if result["status"] == "protected" else "⚔️ حمله انجام شد.", show_alert=True)


async def expire_attacks_job(context):
    await asyncio.to_thread(attack_owl.resolve_expired)


# ---------- انتقال روب‌پوینت ----------

async def transfer_command(update, context):
    if not await require_membership(update, context):
        return
    if not update.message.reply_to_message or not update.message.reply_to_message.from_user:
        await update.message.reply_text("👥 برای انتقال، روی پیام کاربر موردنظر ریپلای کن و بنویس: انتقال روب پوینت 50", **reply_kwargs(update.message))
        return
    raw_amount = context.args[-1] if context.args else context.user_data.pop("transfer_amount", None)
    if raw_amount is None:
        await update.message.reply_text("فرمت: انتقال روب پوینت 50", **reply_kwargs(update.message))
        return
    try:
        amount = parse_amount(raw_amount)
    except ValueError:
        await update.message.reply_text("❌ مقدار انتقال باید عدد باشد.", **reply_kwargs(update.message))
        return
    target = update.message.reply_to_message.from_user
    if target.id == update.effective_user.id or target.is_bot:
        await update.message.reply_text("❌ انتقال به خودت یا ربات مجاز نیست.", **reply_kwargs(update.message))
        return
    if amount <= 0 or amount > TRANSFER_MAX:
        await update.message.reply_text(f"❌ سقف هر انتقال {TRANSFER_MAX:,} روب پوینت است.", **reply_kwargs(update.message))
        return
    session = get_session()
    try:
        sender = get_or_create_user(session, update.effective_user)
        receiver = get_or_create_user(session, target)
        if sender.level < 2:
            await update.message.reply_text("🔒 انتقال روب پوینت از سطح 2 باز می‌شود.", **reply_kwargs(update.message))
            return
        left = seconds_left(sender.last_transfer_at, TRANSFER_COOLDOWN)
        if left:
            await update.message.reply_text(f"🛷 سورتمه‌ی انتقال هنوز برنگشته! {format_duration(left)} دیگه می‌رسه.", **reply_kwargs(update.message))
            return
        settle_fox_production(sender)
        if sender.fox_points < amount:
            await update.message.reply_text(f"❌ روب‌پوینت کافی نیست. موجودی: {int(sender.fox_points):,}", **reply_kwargs(update.message))
            return
        session.commit()
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تایید", callback_data=f"transfer:yes:{sender.telegram_id}:{receiver.telegram_id}:{amount}"), InlineKeyboardButton("❌ لغو", callback_data=f"transfer:no:{sender.telegram_id}:{receiver.telegram_id}:{amount}")]])
        await update.message.reply_text(
            f"💸 انتقال روب پوینت\n\n🦊 فرستنده: {mention_of(sender.telegram_id, sender.first_name or sender.telegram_id)}\n👤 گیرنده: {mention_of(receiver.telegram_id, receiver.first_name or receiver.telegram_id)}\n💰 مقدار: {amount:,}\n\nتایید می‌کنی؟",
            reply_markup=kb, **reply_kwargs(update.message)
        )
    finally:
        session.close()


async def transfer_button(update, context):
    q = update.callback_query
    try:
        _, action, sender_s, receiver_s, amount_s = q.data.split(":")
        sender_id, receiver_id, amount = int(sender_s), int(receiver_s), int(amount_s)
    except Exception:
        return
    if q.from_user.id != sender_id:
        await q.answer("⛔ این انتقال برای کاربر دیگری است.", show_alert=True)
        return
    if amount <= 0 or sender_id == receiver_id:
        await q.answer("❌ انتقال نامعتبر است.", show_alert=True)
        return
    session = get_session()
    try:
        sender = session.get(User, sender_id)
        receiver = session.get(User, receiver_id)
        if not sender or not receiver:
            await q.answer("کاربر پیدا نشد.", show_alert=True); return
        if action == "no":
            await q.answer("انتقال لغو شد.")
            await q.message.edit_text("❌ انتقال روب پوینت لغو شد.")
            return
        if sender.level < 2:
            await q.answer("انتقال از سطح 2 باز می‌شود.", show_alert=True); return
        left = seconds_left(sender.last_transfer_at, TRANSFER_COOLDOWN)
        if left:
            await q.answer(f"🛷 سورتمه {format_duration(left)} دیگه برمی‌گرده.", show_alert=True); return
        settle_fox_production(sender)
        if sender.fox_points < amount:
            await q.answer("روب‌پوینت کافی نیست.", show_alert=True); return
        sender.fox_points -= amount
        receiver.fox_points += amount
        sender.last_transfer_at = now_utc()
        session.commit()
        await q.answer("✅ انتقال انجام شد!")
        await q.message.edit_text(f"✅ {amount:,} روب پوینت با موفقیت انتقال یافت.\n👤 گیرنده: {user_mention(receiver)}\n⏳ انتقال بعدی 1 دقیقه دیگر.")
        await notify_user_private(context.bot, receiver.telegram_id, f"💸 {amount:,} روب پوینت از طرف {user_mention(sender)} برای شما ارسال شد. 🦊")
    finally:
        session.close()

# ---------- سطح و قابلیت‌ها ----------

def level_capabilities(level):
    caps=["💰 روب روب / هور هور / عو عو"]
    if level >= 2: caps.append("🏹 شکار")
    if level >= 3: caps += ["🦊 روباه", "🎮 پیوستن به بازی", "🕹 ساخت بازی روبی"]
    if level >= 4: caps.append("🏦 بانک روبی")
    return "\n".join(caps) if caps else "🔒 قابلیت جدیدی هنوز باز نشده است."

def level_new_capabilities(level):
    """فقط قابلیت‌هایی که دقیقاً در همین سطح باز می‌شوند، نه کل قابلیت‌های تجمعی."""
    caps=[]
    if level == 1: caps.append("💰 روب روب / هور هور / عو عو")
    if level == 2: caps.append("🏹 شکار")
    if level == 3: caps += ["🦊 روباه", "🎮 پیوستن به بازی", "🕹 ساخت بازی روبی"]
    if level == 4: caps.append("🏦 بانک روبی")
    return "\n".join(caps) if caps else None

def level_up_message(old_level, new_level, rewards):
    parts=[]
    for lvl, reward in rewards:
        new_caps = level_new_capabilities(lvl)
        text = f"🎉 تبریک! به لول {lvl} صعود کردی!"
        if new_caps:
            text += f"\n\n🔓 قابلیت جدید باز شد:\n{new_caps}"
        text += f"\n\n💝 جایزه: +{reward:,} روب پوینت 🪙"
        parts.append(text)
    return "\n\n".join(parts)

# ---------- هور معمولی ----------

async def claim_points(update, context):
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        now = now_utc()
        if user.last_claim_at is not None:
            elapsed = (now - aware(user.last_claim_at)).total_seconds()
            if elapsed < CLAIM_COOLDOWN_SECONDS:
                await update.message.reply_text(f"❄️ هنوز زیر برفی! {format_duration(CLAIM_COOLDOWN_SECONDS - elapsed)} دیگه یخت آب می‌شه و دوباره می‌تونی بگیری.", **reply_kwargs(update.message))
                return
        earned = random.randint(CLAIM_POINTS_MIN, CLAIM_POINTS_MAX)
        user.points += earned
        user.total_earned += earned
        user.last_claim_at = now
        old_level = user.level
        user.level = user_level_from_roobrub(user.fox_claim_count or 0)
        rewards = []
        session.commit()
        text = f"⚡ +{earned} پوینت!\n💰 موجودی: {user.points}\n📈 کل کسب‌شده: {user.total_earned}"
        if user.level > old_level:
            text += "\n\n" + level_up_message(old_level, user.level, rewards)
        await update.message.reply_text(text, **reply_kwargs(update.message))
    finally:
        session.close()

# ---------- بازی قبلی ----------

async def challenge_command(update, context):
    if not await require_membership(update, context):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("روی پیام حریف ریپلای کن و بعد /challenge dice بفرست.", **reply_kwargs(update.message)); return
    if not context.args:
        await update.message.reply_text("نوع بازی: dice / darts / bowling / football", **reply_kwargs(update.message)); return
    game_type = context.args[0].lower()
    if game_type not in GAME_EMOJIS:
        await update.message.reply_text("بازی معتبر نیست.", **reply_kwargs(update.message)); return
    challenger = update.effective_user
    opponent = update.message.reply_to_message.from_user
    if opponent.id == challenger.id or opponent.is_bot:
        await update.message.reply_text("این کاربر نمی‌تونه حریف بازی باشه.", **reply_kwargs(update.message)); return
    session = get_session()
    try:
        cuser = get_or_create_user(session, challenger)
        if game_type not in get_unlocked_games(cuser.level):
            await update.message.reply_text("این بازی هنوز برای لولت باز نشده.", **reply_kwargs(update.message)); return
        get_or_create_user(session, opponent)
        challenge = Challenge(chat_id=update.effective_chat.id, game_type=game_type, player1_id=challenger.id, player2_id=opponent.id, status="pending")
        session.add(challenge); session.commit(); cid = challenge.id
    finally:
        session.close()
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ قبول می‌کنم", callback_data=f"accept:{cid}")]])
    await update.message.reply_text(f"🎮 {mention_of(challenger.telegram_id, challenger.first_name)} تو را به {GAME_NAMES_FA[game_type]} {GAME_EMOJIS[game_type]} دعوت کرد.", reply_markup=kb, **reply_kwargs(update.message))


async def accept_challenge(update, context):
    if not await require_membership(update, context): return
    q = update.callback_query; cid = int(q.data.split(":")[1])
    session = get_session()
    try:
        ch = session.get(Challenge, cid)
        if ch is None or ch.status != "pending": await q.answer("این دعوت منقضی شده.", show_alert=True); return
        if q.from_user.id != ch.player2_id: await q.answer("این دعوت برای تو نیست.", show_alert=True); return
        ch.status = "active"; session.commit(); game_type = ch.game_type
    finally: session.close()
    await q.answer("بازی شروع شد!")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🎮 بازیکن ۱", callback_data=f"throw:{cid}:1"), InlineKeyboardButton("🎮 بازیکن ۲", callback_data=f"throw:{cid}:2")]])
    await q.edit_message_text(f"{GAME_NAMES_FA[game_type]} {GAME_EMOJIS[game_type]} شروع شد!\nهر بازیکن فقط دکمه خودش را بزند.", reply_markup=kb)


async def throw_dice(update, context):
    if not await require_membership(update, context): return
    q = update.callback_query; _, cid_s, slot_s = q.data.split(":"); cid, slot = int(cid_s), int(slot_s)
    session = get_session()
    try:
        ch = session.get(Challenge, cid)
        if ch is None or ch.status != "active": await q.answer("بازی فعال نیست.", show_alert=True); return
        expected = ch.player1_id if slot == 1 else ch.player2_id
        if q.from_user.id != expected: await q.answer("این دکمه برای تو نیست.", show_alert=True); return
        old = ch.player1_score if slot == 1 else ch.player2_score
        if old is not None: await q.answer("قبلاً بازی کردی.", show_alert=True); return
        game_type, chat_id = ch.game_type, ch.chat_id
    finally: session.close()
    await q.answer(); msg = await context.bot.send_dice(chat_id=chat_id, emoji=GAME_EMOJIS[game_type]); value = msg.dice.value
    session = get_session()
    try:
        ch = session.get(Challenge, cid)
        if slot == 1: ch.player1_score = value
        else: ch.player2_score = value
        p1, p2 = ch.player1_score, ch.player2_score; finished = p1 is not None and p2 is not None
        if finished: ch.status = "finished"
        session.commit(); p1_id, p2_id = ch.player1_id, ch.player2_id
    finally: session.close()
    if not finished:
        await context.bot.send_message(chat_id=chat_id, text="✅ نتیجه ثبت شد؛ منتظر بازیکن بعدی..."); return
    if p1 > p2: winner, loser, text = p1_id, p2_id, f"🏆 بازیکن ۱ برنده شد! {p1} - {p2}"
    elif p2 > p1: winner, loser, text = p2_id, p1_id, f"🏆 بازیکن ۲ برنده شد! {p2} - {p1}"
    else: winner = loser = None; text = f"🤝 مساوی! {p1} - {p2}"
    session = get_session()
    try:
        if winner:
            wu, lu = session.get(User, winner), session.get(User, loser); oldw, neww = add_points(session, wu, 10); oldl, newl = add_points(session, lu, 3)
            apply_level_rewards(session, wu, oldw, neww); apply_level_rewards(session, lu, oldl, newl); session.commit(); text += "\n\n🎁 پاداش بازی: برنده +10 پوینت | بازنده +3 پوینت"
        else:
            u1, u2 = session.get(User, p1_id), session.get(User, p2_id); o1,n1=add_points(session,u1,5); o2,n2=add_points(session,u2,5); apply_level_rewards(session,u1,o1,n1); apply_level_rewards(session,u2,o2,n2); session.commit(); text += "\n\n🎁 پاداش مساوی: هر نفر +5 پوینت"
    finally: session.close()
    await context.bot.send_message(chat_id=chat_id, text=text)

# ---------- پنل ادمین ----------

async def notify_user_private(bot, user_id, text):
    try:
        await bot.send_message(chat_id=user_id, text=text)
    except Exception as e:
        logger.info("Could not notify user %s: %s", user_id, e)


async def _send_to_user_safe(bot, uid, text, max_retries=3, reply_markup=None):
    """
    ارسال پیام به یک کاربر، با احترام به محدودیت نرخ ارسال تلگرام (Flood control).
    اگه تلگرام بگه صبر کن (RetryAfter)، به‌جای اینکه فوراً «ناموفق» حساب بشه،
    همون مدت صبر می‌کنه و دوباره امتحان می‌کنه.
    """
    for attempt in range(max_retries):
        try:
            await bot.send_message(chat_id=uid, text=text, reply_markup=reply_markup)
            return True
        except RetryAfter as e:
            await asyncio.sleep(float(e.retry_after) + 0.5)
        except (Forbidden, BadRequest):
            # کاربر بات رو بلاک کرده یا چت دیگه معتبر نیست؛ تلاش دوباره فایده‌ای نداره.
            return False
        except (TimedOut, NetworkError):
            await asyncio.sleep(1.5)
        except Exception:
            return False
    return False


async def broadcast_to_users(bot, user_ids, text, delay=0.04, reply_markup=None):
    """
    پیام رو یکی‌یکی به کاربرا می‌فرسته، با یه فاصله‌ی کوچیک بین هر ارسال تا به
    محدودیت نرخ ارسال تلگرام (حدود ۳۰ پیام در ثانیه) نخوریم. قبلاً همه‌ی پیام‌ها
    پشت‌سرهم و بدون وقفه فرستاده می‌شدن؛ بعد از چند پیام اول تلگرام باقی
    ارسال‌ها رو با خطای Flood رد می‌کرد و اونا بی‌هیچ تلاش دوباره‌ای «ناموفق»
    حساب می‌شدن — همین باعث می‌شد پیام همگانی فقط برای چند نفر اول بره.
    """
    ok = fail = 0
    for uid in user_ids:
        sent = await _send_to_user_safe(bot, uid, text, reply_markup=reply_markup)
        if sent:
            ok += 1
        else:
            fail += 1
        await asyncio.sleep(delay)
    return ok, fail


def admin_only(user_id): return user_id in ADMIN_IDS

def build_backup_file():
    """
    یک فایل JSON از همه‌ی کاربران (روب‌پوینت، لول، امتیاز و ...) و حساب‌های
    بانکی می‌سازه. این فقط یک نسخه‌ی پشتیبان برای بازیابی دستیه؛ جای دیتابیس
    اصلی رو نمی‌گیره، ولی اگه یه جا دیتابیس زنده اشتباهی خالی/ریست بشه، با این
    فایل می‌شه اطلاعات روب‌پوینت و لول کاربرا رو دستی برگردوند.
    """
    session = get_session()
    try:
        users = session.query(User).all()
        data = {
            "generated_at": now_utc().isoformat(),
            "users_count": len(users),
            "users": [{
                "telegram_id": u.telegram_id,
                "username": u.username,
                "first_name": u.first_name,
                "points": u.points,
                "total_earned": u.total_earned,
                "level": u.level,
                "fox_name": u.fox_name,
                "fox_level": u.fox_level,
                "fox_belly": u.fox_belly,
                "fox_points": u.fox_points,
                "fox_total_earned": u.fox_total_earned,
                "fox_claim_count": u.fox_claim_count,
                "hunt_count": u.hunt_count,
                "fox_rescued_count": u.fox_rescued_count,
            } for u in users],
            "bank_accounts": [{
                "account_number": a.account_number,
                "user_id": a.user_id,
                "balance": a.balance,
            } for a in session.query(BankAccount).all()],
        }
    finally:
        session.close()
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    filename = f"backup_{now_utc().strftime('%Y%m%d_%H%M%S')}.json"
    return raw, filename

async def send_backup_to_admins(context, caption="📦 بکاپ خودکار روزانه"):
    try:
        raw, filename = build_backup_file()
    except Exception:
        logger.exception("backup build failed")
        return
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_document(chat_id=admin_id, document=io.BytesIO(raw), filename=filename, caption=caption)
        except Exception:
            pass  # یعنی اون ادمین هنوز پی‌وی ربات رو استارت نزده

async def daily_backup_job(context):
    await send_backup_to_admins(context)

# ---------- خاموش/روشن کردن کل ربات (فقط پشتیبانی) ----------
_BOT_POWER_SCOPE = "bot:power_off"   # توی دیتابیس می‌ماند تا با ری‌استارت هم حفظ شود
_bot_off_cache = None
BOT_OFF_TEXT = "🔧 ربات موقتاً خاموشه. بعداً دوباره امتحان کن."


def bot_is_off():
    global _bot_off_cache
    if _bot_off_cache is None:
        session = get_session()
        try:
            row = session.query(MediaRotation).filter(MediaRotation.scope == _BOT_POWER_SCOPE).first()
            _bot_off_cache = bool(row and row.played == "1")
        finally:
            session.close()
    return _bot_off_cache


def set_bot_off(off):
    global _bot_off_cache
    session = get_session()
    try:
        row = session.query(MediaRotation).filter(MediaRotation.scope == _BOT_POWER_SCOPE).first()
        value = "1" if off else "0"
        if row:
            row.played = value; row.updated_at = now_utc()
        else:
            session.add(MediaRotation(scope=_BOT_POWER_SCOPE, played=value))
        session.commit()
        _bot_off_cache = bool(off)
    finally:
        session.close()


async def bot_power_gate(update, context):
    """وقتی ربات خاموش است، جلوی همه به‌جز پشتیبانی را می‌گیرد."""
    if not bot_is_off():
        return
    user = update.effective_user
    if not user or user.id in ADMIN_IDS or update.my_chat_member:
        return
    msg = update.message
    if msg and msg.successful_payment:   # پولِ پرداخت‌شده نباید گم شود
        return
    try:
        if update.pre_checkout_query:
            await update.pre_checkout_query.answer(ok=False, error_message=BOT_OFF_TEXT)
        elif update.callback_query:
            await update.callback_query.answer(BOT_OFF_TEXT, show_alert=True)
        elif msg and (msg.chat.type == "private" or (msg.text or "").startswith("/")):
            await msg.reply_text(BOT_OFF_TEXT)
    except Exception:
        logger.debug("bot-off notice failed", exc_info=True)
    raise ApplicationHandlerStop


async def bot_power_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id):
        await q.answer("دسترسی نداری.", show_alert=True); return
    action = q.data.split(":")[1]
    if action == "ask":
        await q.answer()
        await q.message.reply_text("⚠️ ربات برای همه (به‌جز پشتیبانی) خاموش بشه؟", reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ بله، خاموش کن", callback_data="botpower:off"),
            InlineKeyboardButton("❌ لغو", callback_data="botpower:cancel"),
        ]]))
        return
    if action == "cancel":
        await q.answer("لغو شد.")
        await q.message.edit_text("لغو شد.")
        return
    set_bot_off(action == "off")
    await q.answer("انجام شد.")
    await q.message.edit_text("🔴 ربات خاموش شد." if action == "off" else "🟢 ربات روشن شد.", reply_markup=admin_main_keyboard())


def admin_main_keyboard():
    power = (InlineKeyboardButton("🟢 روشن کردن ربات", callback_data="botpower:on", style="success") if bot_is_off()
             else InlineKeyboardButton("🔴 خاموش کردن ربات", callback_data="botpower:ask", style="danger"))
    return InlineKeyboardMarkup([
        [power],
        [InlineKeyboardButton("📊 آمار کلی", callback_data="admin:stats")],
        [InlineKeyboardButton("👥 تعداد کاربران", callback_data="admin:users")],
        [InlineKeyboardButton("📣 پیام همگانی", callback_data="admin:broadcast")],
        [InlineKeyboardButton("📢 کانال‌های اجباری", callback_data="admin:reqch")],
        [InlineKeyboardButton("🦊 افزودن/کسر روب‌پوینت", callback_data="admin:addpoints")],
        [InlineKeyboardButton("🦉 افزودن/کسر جغد کاربر", callback_data="admin:addowls")],
        [InlineKeyboardButton("⭐ افزودن/کسر ستاره موشک", callback_data="admin:addrkstars")],
        [InlineKeyboardButton("💸 جریمه کردن کاربر", callback_data="admin:fineadd")],
        [InlineKeyboardButton("✅ لغو جریمه کاربر", callback_data="admin:finefree")],
        [InlineKeyboardButton("🎁 هدیه روب‌پوینت به همه", callback_data="admin:giftall")],
        [InlineKeyboardButton("🎟 ساخت کد هدیه", callback_data="admin:giftcode")],
        [InlineKeyboardButton("🎰 ساخت لینک قرعه‌کشی", callback_data="admin:gwcreate")],
        [InlineKeyboardButton("🏆 مدیریت قرعه‌کشی‌ها", callback_data="admin:gwmanage")],
        [InlineKeyboardButton("⭐ تنظیم سطح", callback_data="admin:setlevel")],
        [InlineKeyboardButton("🐾 تنظیم روب روب", callback_data="admin:setclaims")],
        [InlineKeyboardButton("📚 سوالات درس", callback_data="admin:eduq")],
        [InlineKeyboardButton("🍼 نینی روبی", callback_data="admin:baby")],
        [InlineKeyboardButton("💞 تنظیم رابطه ازدواج", callback_data="admin:marriage_relation")],
        [InlineKeyboardButton("⚽ پیش‌بینی فوتبال", callback_data="admin:football")],
        [InlineKeyboardButton("⛓️ زندان روبی", callback_data="admin:jailmenu")],
        [InlineKeyboardButton("🤖 سلف", callback_data="selfa:menu")],
        [InlineKeyboardButton("📦 دریافت بکاپ اطلاعات", callback_data="admin:backup")],
    ])


def jail_menu_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⛓️ انداختن کاربر در زندان", callback_data="admin:jailset:add")],
        [InlineKeyboardButton("✅ آزاد کردن کاربر", callback_data="admin:jailset:free")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin:back")],
    ])


async def admin_command(update, context):
    if not await require_membership(update, context): return
    if not admin_only(update.effective_user.id): await update.message.reply_text("⛔ دسترسی نداری.", **reply_kwargs(update.message)); return
    await update.message.reply_text("🛠 پنل مدیریت\n\nبرای عملیات متنی، بعد از زدن گزینه مربوطه مقدار را بفرست.", reply_markup=admin_main_keyboard(), **reply_kwargs(update.message))



def _eduq_admin_list_keyboard(status="pending", page=0):
    page=max(0,int(page)); per_page=5
    session=get_session()
    try:
        q=session.query(EduUserQuestion)
        if status == "all":
            q=q.filter(EduUserQuestion.status.in_(["pending", "approved"]))
        else:
            q=q.filter(EduUserQuestion.status==status)
        total=q.count()
        rows=q.order_by(EduUserQuestion.id.desc()).offset(page*per_page).limit(per_page).all()
    finally:
        session.close()
    buttons=[]
    for row in rows:
        title=TOPICS.get(row.topic,(row.topic,))[0]
        short=(row.question or "").replace("\n"," ")[:45]
        buttons.append([InlineKeyboardButton(
            f"Q{row.id} | {title} | {short}",
            callback_data=f"eduadmin:view:{row.id}"
        )])
    nav=[]
    if page>0: nav.append(InlineKeyboardButton("⬅️ قبلی", callback_data=f"eduadmin:list:{status}:{page-1}"))
    if (page+1)*per_page<total: nav.append(InlineKeyboardButton("بعدی ➡️", callback_data=f"eduadmin:list:{status}:{page+1}"))
    if nav: buttons.append(nav)
    buttons.append([
        InlineKeyboardButton("⏳ در انتظار", callback_data="eduadmin:list:pending:0"),
        InlineKeyboardButton("✅ تاییدشده", callback_data="eduadmin:list:approved:0"),
    ])
    buttons.append([
        InlineKeyboardButton("❌ ردشده", callback_data="eduadmin:list:rejected:0"),
        InlineKeyboardButton("📚 همه", callback_data="eduadmin:list:all:0"),
    ])
    buttons.append([InlineKeyboardButton("🔙 پنل مدیریت", callback_data="admin:back")])
    return InlineKeyboardMarkup(buttons), len(rows), total

async def eduq_admin_panel_message(message, status="pending", page=0):
    session=get_session()
    try:
        counts={
            st: session.query(EduUserQuestion).filter(EduUserQuestion.status==st).count()
            for st in ("pending","approved","rejected")
        }
        total=sum(counts.values())
    finally:
        session.close()
    kb, shown, filtered_total=_eduq_admin_list_keyboard(status,page)
    status_label={"pending":"در انتظار بررسی","approved":"تاییدشده","rejected":"ردشده","all":"همه"}[status]
    text=(
        "📚 پنل سوالات روباهیو درس\n\n"
        f"⏳ در انتظار: {counts['pending']:,}\n"
        f"✅ تاییدشده: {counts['approved']:,}\n"
        f"❌ ردشده: {counts['rejected']:,}\n"
        f"📦 مجموع: {total:,}\n\n"
        f"نمایش: {status_label} | صفحه {page+1}"
    )
    await message.reply_text(text, reply_markup=kb)

async def eduq_admin_panel_callback(update, context):
    q=update.callback_query
    if not admin_only(q.from_user.id):
        return await q.answer("⛔ فقط پشتیبانی دسترسی دارد.", show_alert=True)
    parts=(q.data or "").split(":")
    if len(parts)>=2 and parts[1]=="list":
        status=parts[2] if len(parts)>2 else "pending"
        page=int(parts[3]) if len(parts)>3 and parts[3].isdigit() else 0
        if status not in {"pending","approved","rejected","all"}:
            return await q.answer("انتخاب نامعتبر است.", show_alert=True)
        await q.answer()
        # برای جلوگیری از باقی ماندن چند پنل، همان پیام را ویرایش می‌کنیم.
        session=get_session()
        try:
            counts={st: session.query(EduUserQuestion).filter(EduUserQuestion.status==st).count() for st in ("pending","approved","rejected")}
            total=sum(counts.values())
        finally:
            session.close()
        kb, shown, filtered_total=_eduq_admin_list_keyboard(status,page)
        status_label={"pending":"در انتظار بررسی","approved":"تاییدشده","rejected":"ردشده","all":"همه"}[status]
        await q.edit_message_text(
            "📚 پنل سوالات روباهیو درس\n\n"
            f"⏳ در انتظار: {counts['pending']:,}\n"
            f"✅ تاییدشده: {counts['approved']:,}\n"
            f"❌ ردشده: {counts['rejected']:,}\n"
            f"📦 مجموع: {total:,}\n\n"
            f"نمایش: {status_label} | صفحه {page+1}",
            reply_markup=kb
        )
        return
    if len(parts)>=2 and parts[1]=="view" and len(parts)>2 and parts[2].isdigit():
        qid=int(parts[2]); session=get_session()
        try:
            row=session.get(EduUserQuestion,qid)
            if not row:
                return await q.answer("این سؤال پیدا نشد.", show_alert=True)
            author=session.get(User,row.author_id)
            title=TOPICS.get(row.topic,(row.topic,))[0]
            status={"pending":"⏳ در انتظار بررسی","approved":"✅ تاییدشده","rejected":"❌ ردشده"}.get(row.status,row.status)
            text=(
                f"📝 سؤال Q{row.id}\n\n📚 موضوع: {title}\n"
                f"👤 طراح: {user_mention(author) if author else row.author_id} | {row.author_id}\n\n"
                f"❓ {row.question}\n\n"
                f"✅ درست: {row.correct_opt}\n❌ نادرست ۱: {row.wrong1}\n❌ نادرست ۲: {row.wrong2}\n\n{status}"
            )
        finally:
            session.close()
        buttons=[]
        if row.status=="pending":
            buttons.append([
                InlineKeyboardButton(f"✅ تایید (+{education_module.USER_Q_REWARD:,})", callback_data=f"eduqa:ok:{row.id}"),
                InlineKeyboardButton("❌ رد", callback_data=f"eduqa:no:{row.id}")
            ])
        buttons.append([InlineKeyboardButton("🗑 حذف کامل از بات", callback_data=f"eduqa:delete:{row.id}")])
        buttons.append([InlineKeyboardButton("🔙 بازگشت به لیست", callback_data="eduadmin:list:pending:0")])
        await q.answer()
        await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons))
        return
    await q.answer()

async def admin_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id): await q.answer("دسترسی نداری.", show_alert=True); return
    action = q.data.split(":")[1]; await q.answer()
    if q.data == 'admin:back':
        await q.message.reply_text('🛠 پنل مدیریت', reply_markup=admin_main_keyboard()); return
    if action == 'babyrefresh' and len(q.data.split(':'))>=3:
        target_id=int(q.data.split(':')[2])
        session=get_session()
        try:
            target=session.get(User,target_id); m=active_marriage(session,target_id) if target else None; baby=session.get(RubyBaby,m.baby_id) if m and m.baby_id else None
            if not target or not m or not baby:
                await q.answer('نینی برای این کاربر پیدا نشد.',show_alert=True); return
            baby_settle(session,baby); session.commit(); male=session.get(User,m.male_id); female=session.get(User,m.female_id)
            text_out=(f'🍼 پنل پشتیبانی نینی روبی\n\n👤 پدر: {user_display_name(male) if male else m.male_id}\n👤 مادر: {user_display_name(female) if female else m.female_id}\n💞 رابطه والدین: {int(m.relation or 0)}\n\n{baby_upgrade_text(baby)}\n\n🍖 وضعیت تولید: {"فعال" if int(baby.belly or 0)>0 else "متوقف؛ شکم نینی خالیه"}')
            await q.message.edit_text(text_out, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔄 تازه‌سازی', callback_data=f'admin:babyrefresh:{target_id}')],[InlineKeyboardButton('🔙 پنل مدیریت', callback_data='admin:back')]]))
            return
        finally:
            session.close()
    if action == "stats":
        session=get_session()
        try:
            users=session.query(User).count(); points=sum((u.points or 0) for u in session.query(User).all()); earned=sum((u.total_earned or 0) for u in session.query(User).all()); games=session.query(Challenge).count(); fox=sum((u.fox_points or 0) for u in session.query(User).all())
            ref_total=session.query(Referral).count(); ref_approved=session.query(Referral).filter(Referral.status=="approved").count(); ref_pending=session.query(Referral).filter(Referral.status=="pending").count()
        finally: session.close()
        await q.message.reply_text(f"📊 آمار کلی\n\n👥 کاربران: {users}\n💰 پوینت معمولی: {points}\n📈 کل کسب‌شده: {earned}\n🦊 روب‌پوینت: {fox:,.2f}\n🎮 بازی‌ها: {games}\n\n🔗 زیرمجموعه‌گیری: {ref_total} کل | {ref_approved} تاییدشده | {ref_pending} در انتظار")
    elif action == "users":
        session=get_session()
        try: count=session.query(User).count()
        finally: session.close()
        await q.message.reply_text(f"👥 تعداد کاربران ثبت‌شده: {count}")
    elif action == "broadcast":
        await q.message.reply_text("📣 پیام همگانی — مقصد رو انتخاب کن:", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("👥 ارسال به گپ‌ها", callback_data="admin:broadcastgroups")],
            [InlineKeyboardButton("✉️ ارسال به پیوی کاربران", callback_data="admin:broadcastusers")],
        ]))
    elif action in ("broadcastgroups", "broadcastusers"):
        mode = "groups" if action == "broadcastgroups" else "users"
        context.user_data["admin_action"] = "broadcast:" + mode
        label = "گپ‌ها" if mode == "groups" else "پیوی کاربران"
        await q.message.reply_text(f"📣 پیام رو بفرست تا فقط به {label} ارسال بشه. متن یا مدیا با کپشن قابل قبوله.")
    elif action == "addpoints": context.user_data["admin_action"]="addpoints"; await q.message.reply_text("🦊 فرمت: آیدی عددی یا @شناسه کاربر + مقدار روب‌پوینت")
    elif action == "fineadd":
        context.user_data["admin_action"]="fine:add"
        await q.message.reply_text("💸 جریمه کردن کاربر\n\nفرمت: آیدی عددی + مبلغ (روب‌پوینت) + دلیل\nمثال: 123456789 5000 توهین به کاربرها\n\nتا پرداخت جریمه، کاربر به هیچ امکانی از ربات و مینی‌اپ دسترسی نداره.")
    elif action == "finefree":
        context.user_data["admin_action"]="fine:free"
        await q.message.reply_text("✅ لغو جریمه\n\nآیدی عددی کاربر رو بفرست.")
    elif action == "addrkstars": context.user_data["admin_action"]="addrkstars"; await q.message.reply_text("⭐ ستاره موشک\n\nفرمت: آیدی عددی (یا @شناسه) + تعداد ستاره\nمثال افزودن: 123456789 10\nمثال اعشاری: 123456789 2.5\nمثال کسر: 123456789 -3\n\n(دستور سریع: /givestars آیدی تعداد)")
    elif action == "addowls": context.user_data["admin_action"]="addowls"; await q.message.reply_text("🦉 فرمت: آیدی عددی یا @شناسه کاربر + تعداد جغد\nمثال افزودن: 123456789 5\nمثال کسر: 123456789 -3")
    elif action == "giftall":
        context.user_data["admin_action"]="giftall"
        await q.message.reply_text("🎁 چند روب‌پوینت به همه‌ی کاربرا هدیه داده بشه؟\nفقط عدد بفرست (مثلاً 500). برای کسر از همه، عدد منفی بفرست.")
    elif action == "gwcreate":
        await gw_start_create(update, context)
    elif action == "gwmanage":
        session=get_session()
        try:
            gw_text, gw_kb = gw_admin_list_markup(session)
        finally:
            session.close()
        await q.message.reply_text(gw_text, reply_markup=gw_kb)
    elif action == "giftcode":
        context.user_data.pop("admin_action", None)
        context.user_data["gc_draft"] = {}
        text, kb = gc_panel(context.user_data["gc_draft"])
        sent = await q.message.reply_text(text, reply_markup=kb)
        context.user_data["gc_draft"]["panel"] = (sent.chat_id, sent.message_id)
    elif action == "setlevel": context.user_data["admin_action"]="setlevel"; await q.message.reply_text("⭐ فرمت: آیدی عددی یا @شناسه کاربر + سطح")
    elif action == "setclaims": context.user_data["admin_action"]="setclaims"; await q.message.reply_text("🐾 فرمت: آیدی عددی یا @شناسه کاربر + تعداد روب روب\nمثال: 123456789 500\n(سطح کاربر هم بر اساس همین تعداد تنظیم می‌شود.)")
    elif action == "eduq":
        await eduq_admin_panel_message(q.message, "pending", 0)
    elif action == "baby":
        context.user_data['admin_action']='baby_lookup'
        await q.message.reply_text('🍼 پنل پشتیبانی نینی روبی\n\nآیدی عددی کاربر را بفرست.\nمثال: 7433300089')
    elif action == "marriage_relation":
        context.user_data['admin_action']='marriage_relation'
        await q.message.reply_text('💞 تنظیم رابطه ازدواج (فقط پشتیبانی)\n\nآیدی عددی یکی از دو همسر را بفرست.\nرابطه ازدواج فعال همان زوج روی 50 تنظیم می‌شود.')
    elif action == "jailmenu":
        await q.message.reply_text("⛓️ زندان روبی\n\nکاربر را با مدت و دلیل به زندان بینداز یا آزادش کن:", reply_markup=jail_menu_keyboard())
    elif action == "backup":
        raw, filename = build_backup_file()
        await q.message.reply_document(document=io.BytesIO(raw), filename=filename, caption="📦 بکاپ اطلاعات کاربران (دستی)")


JAIL_ADMIN_MAX_SECONDS = 365 * 24 * 3600
JAIL_ADMIN_UNITS = (
    (("دقیقه", "دقيقه", "دقایق", "minutes", "minute", "min", "m"), 60),
    (("ساعت", "hours", "hour", "hr", "h"), 3600),
    (("روز", "days", "day", "d"), 86400),
)
_JAIL_ADMIN_TR = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_JAIL_ADMIN_RE = re.compile(
    r"^(\d+)\s+(\d+(?:\.\d+)?)\s*("
    + "|".join(re.escape(w) for words, _ in JAIL_ADMIN_UNITS for w in words)
    + r")\s+(.+)$", re.I)


def admin_duration_label(seconds):
    seconds = max(0, int(seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    parts = []
    if d: parts.append(f"{d} روز")
    if h: parts.append(f"{h} ساعت")
    if m or not parts: parts.append(f"{m} دقیقه")
    return " و ".join(parts)


def admin_parse_jail_input(text):
    """«آیدی مدت دلیل» → (uid, seconds, reason)؛ در صورت غلط بودن ValueError با پیام فارسی می‌دهد.
    مدت: عدد + (دقیقه / ساعت / روز) مثل «2 ساعت» یا «30m» یا «۳ روز»؛ جدا یا چسبیده."""
    norm = " ".join((text or "").translate(_JAIL_ADMIN_TR).split())
    m = _JAIL_ADMIN_RE.match(norm)
    if not m:
        raise ValueError("❗️ فرمت اشتباه است.\n\nدرست: آیدی عددی + مدت + دلیل\nمثال: 123456789 2 ساعت اسپم در گپ\n(مدت: دقیقه / ساعت / روز)")
    uid = int(m.group(1))
    num = float(m.group(2))
    unit = m.group(3).lower()
    factor = next(f for words, f in JAIL_ADMIN_UNITS if unit in words)
    seconds = int(round(num * factor))
    reason = m.group(4).strip()
    if seconds < 60:
        raise ValueError("❗️ حداقل مدت زندان ۱ دقیقه است.")
    if seconds > JAIL_ADMIN_MAX_SECONDS:
        raise ValueError("❗️ حداکثر مدت زندان ۳۶۵ روز است.")
    if len(reason) < 2 or len(reason) > 200:
        raise ValueError("❗️ دلیل باید بین ۲ تا ۲۰۰ کاراکتر باشد.")
    return uid, seconds, reason


async def admin_jailset_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id):
        await q.answer("دسترسی نداری.", show_alert=True)
        return
    option = q.data.split(":")[2]
    if option not in ("add", "free"):
        await q.answer()
        return
    await q.answer()
    context.user_data["admin_action"] = f"jail:{option}"
    if option == "add":
        await q.message.reply_text(
            "⛓️ انداختن کاربر در زندان روبی\n\n"
            "در یک پیام بفرست: آیدی عددی + مدت + دلیل\n\n"
            "مثال‌ها:\n"
            "123456789 2 ساعت اسپم در گپ\n"
            "123456789 30 دقیقه توهین به بقیه\n"
            "123456789 3 روز تخلف تکراری\n\n"
            "مدت: دقیقه / ساعت / روز (حداکثر ۳۶۵ روز)"
        )
    else:
        await q.message.reply_text("✅ آزاد کردن کاربر\n\nآیدی عددی کاربر مورد نظر رو بفرست.")


async def _copy_to_chat_safe(bot, chat_id, from_chat_id, message_id, max_retries=3):
    for _ in range(max_retries):
        try:
            await bot.copy_message(chat_id=chat_id, from_chat_id=from_chat_id, message_id=message_id)
            return True
        except RetryAfter as e:
            await asyncio.sleep(float(e.retry_after) + 0.5)
        except (Forbidden, BadRequest):
            return False
        except (TimedOut, NetworkError):
            await asyncio.sleep(1.5)
        except Exception:
            return False
    return False


async def _admin_broadcast_task(bot, admin_chat, ids, from_chat_id, message_id):
    ok = fail = 0
    try:
        for cid in ids:
            if await _copy_to_chat_safe(bot, cid, from_chat_id, message_id):
                ok += 1
            else:
                fail += 1
            await asyncio.sleep(0.05)
    except Exception:
        logger.exception("admin broadcast failed")
    await notify_user_private(bot, admin_chat, f"✅ پیام همگانی تموم شد.\n📨 موفق: {ok:,}\n❌ ناموفق (بلاک/حذف حساب/خروج ربات): {fail:,}")


async def run_admin_broadcast(update, context, mode="all"):
    """پیام ادمین (متن یا مدیا، با فرمت تلگرام) رو عیناً کپی می‌کنه برای همه‌ی کاربرها و گپ‌ها."""
    msg = update.message
    session = get_session()
    try:
        users = [u.telegram_id for u in session.query(User).all()]
        groups = [c.chat_id for c in session.query(GroupChat).filter(GroupChat.active == 1).all()]
    finally:
        session.close()
    recipients = list(dict.fromkeys(users if mode == "users" else groups if mode == "groups" else users + groups))
    label = "گپ‌ها" if mode == "groups" else "پیوی کاربران" if mode == "users" else "کاربرها و گپ‌ها"
    await msg.reply_text(f"📣 ارسال به {len(recipients):,} مقصد ({label}) شروع شد؛ وقتی تموم شد گزارشش رو می‌فرستم.", **reply_kwargs(msg))
    task = asyncio.create_task(_admin_broadcast_task(context.bot, msg.chat_id, recipients, msg.chat_id, msg.message_id))
    _GW_TASKS.add(task)
    task.add_done_callback(_GW_TASKS.discard)


async def admin_broadcast_media(update, context):
    """مدیای ادمین وقتی توی حالت «پیام همگانی» باشه (بقیه‌ی حالت‌ها دست نمی‌خورن)."""
    if not update.message or not admin_only(update.effective_user.id):
        return
    action = context.user_data.get("admin_action", "")
    if str(action).startswith("football_ann:"):
        context.user_data.pop("admin_action", None)
        await football_ann_message(update, context, str(action))
        raise ApplicationHandlerStop
    if not str(action).startswith("broadcast"):
        return
    context.user_data.pop("admin_action", None)
    await run_admin_broadcast(update, context, mode=str(action).split(":", 1)[1] if ":" in str(action) else "all")
    raise ApplicationHandlerStop



# ---------- ستاره‌ی موشک: پشتیبانی با آیدی عددی به هر کسی ستاره می‌دهد/کم می‌کند ----------
def _rk_parse_stars_args(raw):
    """«آیدی تعداد» → (توکن, مقدار) یا None. ارقام فارسی و اعشار (۲.۵ یا ۲٫۵) پشتیبانی می‌شود."""
    t = (raw or "").translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫', '01234567890123456789.')).replace(',', '').replace('،', '')
    parts = t.split()
    if len(parts) != 2:
        return None
    try:
        val = round(float(parts[1]), 2)
    except ValueError:
        return None
    return parts[0].lstrip('@'), val

async def _rk_give_stars(update, context, raw):
    """True اگر پیام پردازش شد (حتی با خطا)."""
    msg = update.message
    parsed = _rk_parse_stars_args(raw)
    if not parsed or parsed[1] == 0 or abs(parsed[1]) > 1_000_000:
        await msg.reply_text("❗️ فرمت اشتباهه.\nدرست: آیدی عددی + تعداد ستاره\nمثال: 123456789 10  یا  123456789 -2.5", **reply_kwargs(msg))
        return False
    token, value = parsed
    session = get_session()
    try:
        user = session.get(User, int(token)) if token.isdigit() else session.query(User).filter(User.username.ilike(token)).first()
        if not user:
            await msg.reply_text("❌ کاربر با این آیدی یا شناسه پیدا نشد.", **reply_kwargs(msg))
            return False
        uid = int(user.telegram_id)
        old = round(float(user.rocket_stars or 0), 2)
        new = max(0.0, round(old + value, 2))
        user.rocket_stars = new
        session.commit()
    finally:
        session.close()
    await msg.reply_text(f"⭐ انجام شد.\n👤 {uid}\nستاره‌های موشک: {old:g} ← {new:g}", **reply_kwargs(msg))
    await notify_user_private(context.bot, uid, f"📢 اطلاعیه پشتیبانی\n\n⭐ ستاره‌های موشک شما توسط پشتیبانی تغییر کرد.\n⭐ مقدار قبلی: {old:g}\n⭐ مقدار جدید: {new:g}")
    return True

async def givestars_command(update, context):
    if not update.message or not update.effective_user or not admin_only(update.effective_user.id):
        return
    raw = " ".join(context.args or [])
    if not raw.strip():
        await update.message.reply_text("⭐ فرمت: /givestars آیدی_عددی تعداد\nمثال: /givestars 123456789 10\nکسر: /givestars 123456789 -2.5", **reply_kwargs(update.message))
        return
    await _rk_give_stars(update, context, raw)

async def admin_text(update, context):
    if not admin_only(update.effective_user.id): return
    action=context.user_data.get("admin_action")
    if not action: return False
    context.user_data.pop("admin_action",None); text=update.message.text.strip()
    context.user_data["ai_skip_msg"]=update.message.message_id   # همین پیام ورودی فرم ادمینه؛ چت هوشمند جوابش نده
    if action == 'baby_lookup':
        if not text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789')).isdigit():
            context.user_data['admin_action']='baby_lookup'; await update.message.reply_text('❗️ فقط آیدی عددی بفرست.'); return True
        target_id=int(text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789')))
        session=get_session()
        try:
            target=session.get(User,target_id); m=active_marriage(session,target_id) if target else None
            baby=session.get(RubyBaby,m.baby_id) if m and m.baby_id else None
            if not target:
                await update.message.reply_text('❌ کاربر پیدا نشد.'); return True
            if not m:
                await update.message.reply_text(f'🦊 کاربر {target_id} ازدواج فعال ندارد.'); return True
            if not baby:
                await update.message.reply_text(f'💕 ازدواج فعال است اما نینی روبی هنوز متولد نشده.\n👤 کاربر: {target_id}\n💞 رابطه: {int(m.relation or 0)}'); return True
            baby_settle(session,baby); session.commit()
            male=session.get(User,m.male_id); female=session.get(User,m.female_id)
            text_out=(f'🍼 پنل پشتیبانی نینی روبی\n\n👤 پدر: {user_display_name(male) if male else m.male_id}\n👤 مادر: {user_display_name(female) if female else m.female_id}\n💞 رابطه والدین: {int(m.relation or 0)}\n\n{baby_upgrade_text(baby)}\n\n🍖 وضعیت تولید: {"فعال" if int(baby.belly or 0)>0 else "متوقف؛ شکم نینی خالیه"}')
            await update.message.reply_text(text_out, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔄 تازه‌سازی', callback_data=f'admin:babyrefresh:{target_id}')],[InlineKeyboardButton('🔙 پنل مدیریت', callback_data='admin:back')]]))
            return True
        finally:
            session.close()
    if action == "marriage_relation":
        digits = text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789')).replace(',', '').replace('،','').strip()
        if not digits.isdigit():
            context.user_data['admin_action']='marriage_relation'
            await update.message.reply_text('❗️ فقط آیدی عددی کاربر را بفرست.')
            return True
        target_id=int(digits)
        session=get_session()
        try:
            target=session.get(User,target_id)
            m=active_marriage(session,target_id) if target else None
            if not target:
                context.user_data['admin_action']='marriage_relation'
                await update.message.reply_text('❌ کاربر پیدا نشد.')
                return True
            if not m:
                context.user_data['admin_action']='marriage_relation'
                await update.message.reply_text('❌ این کاربر ازدواج فعال ندارد.')
                return True
            m.relation=50
            m.last_relation_at=None
            session.commit()
            await update.message.reply_text(
                f'✅ رابطه ازدواج این زوج توسط پشتیبانی روی 50 تنظیم شد.\n\n'
                f'👤 طرف اول: {m.male_id}\n👤 طرف دوم: {m.female_id}\n💞 رابطه: 50'
            )
            return True
        finally:
            session.close()
    if str(action).startswith("broadcast"):
        await run_admin_broadcast(update, context, mode=str(action).split(":", 1)[1] if ":" in str(action) else "all"); return True
    if action == "giftall":
        cleaned = text.replace(",", "").replace("،", "").strip()
        if not cleaned.lstrip("-").isdigit():
            await update.message.reply_text("❗️ فقط یک عدد بفرست (مثلاً 500 یا 500-).", **reply_kwargs(update.message)); return
        amount = int(cleaned)
        if amount == 0:
            await update.message.reply_text("مقدار نمی‌تونه صفر باشه.", **reply_kwargs(update.message)); return
        session=get_session()
        try:
            users = session.query(User).all()
            for u in users:
                u.fox_points = max(0, int(u.fox_points or 0) + amount)
            session.commit()
            user_ids = [u.telegram_id for u in users]
        finally:
            session.close()
        count = len(user_ids)
        await update.message.reply_text(f"🎁 روب‌پوینت {count} کاربر آپدیت شد.\n📣 در حال اطلاع‌رسانی...", **reply_kwargs(update.message))
        if amount > 0:
            gift_text = f"🎉 هدیه‌ی پشتیبانی!\n\n🦊 {amount:,} روب‌پوینت به همه‌ی کاربرا هدیه داده شد و به حساب شما هم اضافه شد! 🦊"
        else:
            gift_text = f"📢 اطلاعیه پشتیبانی\n\n🦊 {abs(amount):,} روب‌پوینت از حساب همه‌ی کاربرا کسر شد."
        ok, fail = await broadcast_to_users(context.bot, user_ids, gift_text)
        await update.message.reply_text(f"✅ روب‌پوینت {count} کاربر آپدیت شد.\n📨 اطلاع‌رسانی موفق: {ok}\n❌ ناموفق (بلاک/حذف حساب): {fail}", **reply_kwargs(update.message)); return
    if action.startswith("gc_input:"):
        await gc_handle_input(update, context, action.split(":",1)[1], text); return
    if action.startswith("gw_input:"):
        await gw_handle_input(update, context, action.split(":",1)[1], text); return True
    if action == "fine:add":
        norm = text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
        m = re.match(r'^\s*(\d+)\s+([\d,،]+)\s*(.*)$', norm, re.S)
        if not m:
            context.user_data["admin_action"] = action
            await update.message.reply_text("❗️ فرمت اشتباهه.\nدرست: آیدی عددی + مبلغ + دلیل\nمثال: 123456789 5000 توهین به کاربرها", **reply_kwargs(update.message)); return
        uid = int(m.group(1)); amount = int(m.group(2).replace(',', '').replace('،', '')); reason = (m.group(3) or '').strip()[:200]
        if amount < 1 or amount > 1_000_000_000:
            context.user_data["admin_action"] = action
            await update.message.reply_text("❗️ مبلغ باید بین ۱ تا ۱,۰۰۰,۰۰۰,۰۰۰ باشه.", **reply_kwargs(update.message)); return
        if uid in ADMIN_IDS:
            context.user_data["admin_action"] = action
            await update.message.reply_text("⚠️ ادمین‌ها رو نمی‌شه جریمه کرد.", **reply_kwargs(update.message)); return
        session = get_session()
        try:
            user = session.get(User, uid)
            if not user:
                context.user_data["admin_action"] = action
                await update.message.reply_text("کاربر پیدا نشد.", **reply_kwargs(update.message)); return
            user.fine_amount = amount; user.fine_reason = reason or None; user.fine_at = now_utc()
            session.commit()
            notice = fine_block_text(user)
        finally:
            session.close()
        await update.message.reply_text(f"✅ کاربر {uid} به مبلغ {amount:,} روب‌پوینت جریمه شد.\nتا پرداخت، به هیچ بخشی دسترسی نداره.", **reply_kwargs(update.message))
        try:
            await context.bot.send_message(chat_id=uid, text="📢 اطلاعیه پشتیبانی\n\n" + notice, reply_markup=fine_pay_keyboard())
        except Exception:
            pass
        return
    if action == "fine:free":
        digits = text.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789')).strip()
        if not digits.isdigit():
            context.user_data["admin_action"] = action
            await update.message.reply_text("❗️ فقط آیدی عددی بفرست.", **reply_kwargs(update.message)); return
        uid = int(digits)
        session = get_session()
        try:
            user = session.get(User, uid)
            if not user:
                await update.message.reply_text("کاربر پیدا نشد.", **reply_kwargs(update.message)); return
            had = int(user.fine_amount or 0)
            user.fine_amount = 0; user.fine_reason = None; user.fine_at = None
            session.commit()
        finally:
            session.close()
        if not had:
            await update.message.reply_text(f"ℹ️ کاربر {uid} جریمه‌ای نداشت.", **reply_kwargs(update.message)); return
        await update.message.reply_text(f"✅ جریمه‌ی کاربر {uid} ({had:,} روب‌پوینت) لغو شد.", **reply_kwargs(update.message))
        await notify_user_private(context.bot, uid, "📢 اطلاعیه پشتیبانی\n\n✅ جریمه‌ی شما توسط پشتیبانی لغو شد و دسترسی‌هات برگشت.")
        return
    if action == "reqch:add":
        await reqch_handle_text(update, context, text); return True
    if action == "football_add_match":
        await football_add_match_text(update, context); return True
    if action.startswith("football_reward:"):
        await football_reward_text(update, context, action, text); return True
    if action.startswith("football_ann:"):
        await football_ann_message(update, context, action); return True
    if action == "jail:add":
        try:
            uid, seconds, reason = admin_parse_jail_input(text)
        except ValueError as e:
            context.user_data["admin_action"] = action   # ادمین بتواند همان‌جا دوباره بفرستد
            await update.message.reply_text(str(e), **reply_kwargs(update.message)); return
        if uid in ADMIN_IDS:
            context.user_data["admin_action"] = action
            await update.message.reply_text("⚠️ این کاربر ادمین است و زندان روی ادمین‌ها اعمال نمی‌شود.", **reply_kwargs(update.message)); return
        session=get_session()
        try:
            user=session.get(User,uid)
            if not user:
                context.user_data["admin_action"] = action
                await update.message.reply_text("کاربر پیدا نشد.", **reply_kwargs(update.message)); return
            now=now_utc(); until=now+timedelta(seconds=seconds)
            user.jail_until=until
            user.jail_reason=reason
            user.jail_fine=0          # حبس پشتیبانی جریمه‌ی نقدی ندارد و با پرداخت پول باز نمی‌شود
            user.jail_arrested_at=now
            session.commit()
        finally:
            session.close()
        label=admin_duration_label(seconds)
        until_text=jalali_datetime_str(tehran_dt(until))
        await update.message.reply_text(f"⛓️ کاربر {uid} به زندان روبی افتاد.\n⏳ مدت: {label}\n📝 دلیل: {reason}\nتا: {until_text}", **reply_kwargs(update.message))
        await notify_user_private(context.bot, uid, f"📢 اطلاعیه پشتیبانی\n\n⛓️ شما توسط پشتیبانی به زندان روبی انداخته شدید.\n📝 دلیل: {reason}\n⏳ مدت: {label}\nپایان حبس: {until_text}\n\nبرای دیدن سلولت بنویس «زندان روبی».")
        return
    if action == "jail:free":
        if not text.lstrip("-").isdigit():
            context.user_data["admin_action"] = action
            await update.message.reply_text("❗️ فقط آیدی عددی کاربر رو بفرست.", **reply_kwargs(update.message)); return
        uid = int(text)
        session=get_session()
        try:
            user=session.get(User,uid)
            if not user: await update.message.reply_text("کاربر پیدا نشد.", **reply_kwargs(update.message)); return
            was_jailed = bool(user.jail_until)
            was_banned = bool(user.is_banned) or bool(user.banned_until)
            user.jail_until=None; user.jail_reason=None; user.jail_fine=0; user.jail_arrested_at=None
            # محرومیت‌های قدیمی (بن) هم از همین‌جا برداشته می‌شود تا کسی برای همیشه گیر نکند.
            user.is_banned=0; user.banned_until=None
            session.commit()
        finally:
            session.close()
        if not was_jailed and not was_banned:
            await update.message.reply_text(f"ℹ️ کاربر {uid} زندانی یا محروم نبود.", **reply_kwargs(update.message)); return
        note = " (محرومیت قبلی هم برداشته شد)" if was_banned else ""
        await update.message.reply_text(f"✅ کاربر {uid} آزاد شد{note}.", **reply_kwargs(update.message))
        await notify_user_private(context.bot, uid, "📢 اطلاعیه پشتیبانی\n\n✅ شما از زندان روبی آزاد شدید و می‌تونید دوباره از ربات استفاده کنید.")
        return
    if action == "addrkstars":
        ok = await _rk_give_stars(update, context, text)
        if not ok: context.user_data["admin_action"] = "addrkstars"
        return True
    parts=text.split()
    if len(parts)!=2 or not all(p.lstrip("-").isdigit() for p in parts): await update.message.reply_text("فرمت اشتباه است.", **reply_kwargs(update.message)); return
    session=get_session()
    try:
        token=parts[0].lstrip('@')
        user_lookup=session.query(User).filter(User.username.ilike(token)).first() if not token.isdigit() else session.get(User,int(token))
        if not user_lookup:
            await update.message.reply_text("کاربر با این آیدی یا شناسه پیدا نشد.", **reply_kwargs(update.message)); return
        uid,value=user_lookup.telegram_id,int(parts[1])
    finally:
        session.close()
    session=get_session()
    try:
        user=session.get(User,uid)
        if not user: await update.message.reply_text("کاربر پیدا نشد.", **reply_kwargs(update.message)); return
        if action=="addpoints":
            old_points=int(user.fox_points or 0)
            user.fox_points=max(0,old_points+value)
            session.commit()
            await update.message.reply_text(f"🦊 انجام شد.\nروب‌پوینت کاربر: {user.fox_points:,}",**reply_kwargs(update.message))
            await notify_user_private(context.bot, uid, f"📢 اطلاعیه پشتیبانی\n\n🦊 روب‌پوینت‌های شما توسط پشتیبانی تغییر کرد.\n💰 مقدار قبلی: {old_points:,}\n💰 مقدار جدید: {user.fox_points:,}")
        elif action=="addowls":
            if abs(value)>100_000_000: await update.message.reply_text("عدد خیلی بزرگه (حداکثر ۱۰۰ میلیون).", **reply_kwargs(update.message)); return
            old_owls=int(user.owl_catch_count or 0)
            user.owl_catch_count=max(0,old_owls+value)
            session.commit()
            await update.message.reply_text(f"🦉 انجام شد.\nجغدهای کاربر: {old_owls:,} ← {user.owl_catch_count:,}",**reply_kwargs(update.message))
            await notify_user_private(context.bot, uid, f"📢 اطلاعیه پشتیبانی\n\n🦉 جغدهای شما توسط پشتیبانی تغییر کرد.\n🦉 تعداد قبلی: {old_owls:,}\n🦉 تعداد جدید: {user.owl_catch_count:,}")
        elif action=="setlevel":
            if value<1 or value>100: await update.message.reply_text("سطح باید بین 1 تا 100 باشد.", **reply_kwargs(update.message)); return
            old_level=int(user.level or 1)
            user.level=value
            user.fox_claim_count=max(int(user.fox_claim_count or 0),user_level_requirement(value))
            rewards=apply_level_rewards(session,user,old_level,value) if value>old_level else []
            session.commit()
            await update.message.reply_text(f"✅ سطح کاربر شد {user.level}\n🐾 روب روب‌ها: {user.fox_claim_count:,}", **reply_kwargs(update.message))
            msg=f"📢 اطلاعیه پشتیبانی\n\n⭐ سطح شما توسط پشتیبانی تغییر کرد.\nسطح قبلی: {old_level}\nسطح جدید: {value}\n\n🔓 قابلیت‌های این سطح:\n{level_capabilities(value)}"
            if rewards:
                msg += "\n\n" + level_up_message(old_level,value,rewards)
            await notify_user_private(context.bot, uid, msg)
        elif action=="setclaims":
            if value<0 or value>100_000_000: await update.message.reply_text("تعداد روب روب باید بین 0 تا 100,000,000 باشد.", **reply_kwargs(update.message)); return
            old_claims=int(user.fox_claim_count or 0)
            old_level=int(user.level or 1)
            user.fox_claim_count=value
            new_level=user_level_from_roobrub(value)     # سطح کاربر همیشه از تعداد روب روب محاسبه می‌شود
            user.level=new_level
            rewards=apply_level_rewards(session,user,old_level,new_level) if new_level>old_level else []
            session.commit()
            await update.message.reply_text(f"🐾 روب روب‌های کاربر: {old_claims:,} ← {value:,}\n⭐ سطح: {old_level} ← {new_level}", **reply_kwargs(update.message))
            msg=f"📢 اطلاعیه پشتیبانی\n\n🐾 روب روب‌های شما توسط پشتیبانی تنظیم شد.\nمقدار قبلی: {old_claims:,}\nمقدار جدید: {value:,}"
            if new_level!=old_level:
                msg+=f"\n\n⭐ سطح شما {old_level} ← {new_level}\n\n🔓 قابلیت‌های این سطح:\n{level_capabilities(new_level)}"
            if rewards:
                msg+="\n\n"+level_up_message(old_level,new_level,rewards)
            await notify_user_private(context.bot, uid, msg)
    finally: session.close()
    return True


# ---------- پیش‌بینی فوتبال ----------
FOOTBALL_PREDICTION_REWARD = 1500   # جایزه‌ی پیش‌فرض؛ فقط وقتی پشتیبانی برای بازی جایزه تنظیم نکرده
FOOTBALL_CHOICE_LABELS = {'home': 'برد میزبان', 'draw': 'مساوی', 'away': 'برد میهمان'}
FOOTBALL_SIGNS = {'home': '➕', 'draw': '🟰', 'away': '➖'}
FOOTBALL_SCORE_PRESETS = {
    'home': [(1, 0), (2, 0), (2, 1), (3, 0), (3, 1), (3, 2)],
    'draw': [(0, 0), (1, 1), (2, 2), (3, 3)],
    'away': [(0, 1), (0, 2), (1, 2), (0, 3), (1, 3), (2, 3)],
}
FOOTBALL_MAX_GOALS = 20
FOOTBALL_STATE_TTL = 600   # ثانیه؛ مهلت نوشتن نتیجه‌ی دقیق در پیوی
_FB_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def football_reward_of(m):
    try:
        r = int(getattr(m, 'reward', None) or 0)
    except Exception:
        r = 0
    return r if r > 0 else FOOTBALL_PREDICTION_REWARD


def football_choice_from_score(h, a):
    return 'home' if h > a else 'away' if h < a else 'draw'


def football_parse_score(text):
    """«۱-۰» / «1/0» / «2:1» → (2 عدد) یا None."""
    t = (text or "").translate(_FB_DIGITS).strip()
    mt = re.fullmatch(r"(\d{1,2})\s*[-/:–—−]\s*(\d{1,2})", t)
    if not mt:
        return None
    h, a = int(mt.group(1)), int(mt.group(2))
    if h > FOOTBALL_MAX_GOALS or a > FOOTBALL_MAX_GOALS:
        return None
    return h, a


def football_pick_text(m, choice, h=None, a=None):
    who = {'home': f"برد {m.team_home}", 'away': f"برد {m.team_away}", 'draw': "مساوی"}.get(choice, choice)
    if h is None or a is None:
        return who
    return f"{who} ({m.team_home} {h} - {a} {m.team_away})"


def _fb_pred_pick_text(m, p):
    return football_pick_text(m, p.choice, p.score_home, p.score_away)


def football_match_text(m):
    status_label = "🟢 باز برای پیش‌بینی" if (m.status or 'open') == 'open' else "🔴 بسته"
    return (f"⚽ {m.team_home} 🆚 {m.team_away}\n🕒 {m.match_time}\n"
            f"🎁 جایزه: {football_reward_of(m):,} روب‌پوینت\nوضعیت: {status_label}")


# ---------- پنل پشتیبانی ----------
def football_admin_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ افزودن بازی", callback_data="admin:football:add")],
        [InlineKeyboardButton("📋 لیست بازی‌ها", callback_data="admin:football:matches")],
        [InlineKeyboardButton("🗳 پیش‌بینی‌های در انتظار تایید", callback_data="admin:football:pending")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin:back")],
    ])


def _football_matches_admin_view(session):
    matches = session.query(FootballMatch).order_by(FootballMatch.id.desc()).limit(25).all()
    rows = []
    if not matches:
        text = "📋 هیچ بازی‌ای ثبت نشده."
    else:
        text = "📋 لیست بازی‌ها؛ برای تنظیم جایزه، متن/مدیا و ارسال به کانال روی بازی بزن:"
        for m in matches:
            icon = "🟢" if (m.status or 'open') == 'open' else "🔴"
            rows.append([InlineKeyboardButton(f"{icon} #{m.id} {m.team_home} 🆚 {m.team_away}"[:60],
                                              callback_data=f"admin:football:m:{m.id}")])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin:football")])
    return text, InlineKeyboardMarkup(rows)


def football_match_admin_view(m):
    is_open = (m.status or 'open') == 'open'
    reward_line = f"{int(m.reward):,} روب‌پوینت" if int(getattr(m, 'reward', 0) or 0) > 0 else f"پیش‌فرض ({FOOTBALL_PREDICTION_REWARD:,} روب‌پوینت)"
    text = (f"⚽ بازی #{m.id}\n\n{m.team_home} 🆚 {m.team_away}\n🕒 {m.match_time}\n"
            f"وضعیت: {'🟢 باز' if is_open else '🔴 بسته'}\n"
            f"🎁 جایزه: {reward_line}\n"
            f"📝 متن/مدیا: {'✅ تنظیم شده' if m.ann_message_id else '— (متن خودکار)'}\n"
            f"📢 کانال اصلی: {'✅ ارسال شده' if m.channel_message_id else '— ارسال نشده'}")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🎁 جایزه", callback_data=f"admin:football:rw:{m.id}"),
         InlineKeyboardButton("📝 متن/مدیا", callback_data=f"admin:football:an:{m.id}")],
        [InlineKeyboardButton("👁 پیش‌نمایش", callback_data=f"admin:football:pv:{m.id}"),
         InlineKeyboardButton("📢 ارسال به کانال اصلی", callback_data=f"admin:football:post:{m.id}")],
        [InlineKeyboardButton("📣 ارسال به گپ‌ها", callback_data=f"admin:football:grp:{m.id}")],
        [InlineKeyboardButton("🔒 بستن بازی" if is_open else "🔓 باز کردن بازی", callback_data=f"admin:football:toggle:{m.id}"),
         InlineKeyboardButton("🗑 حذف", callback_data=f"admin:football:del:{m.id}")],
        [InlineKeyboardButton("🔙 لیست بازی‌ها", callback_data="admin:football:matches")],
    ])
    return text, kb


def _football_pending_admin_view(session):
    preds = (session.query(FootballPrediction)
             .filter(FootballPrediction.status == 'pending')
             .order_by(FootballPrediction.id.asc()).limit(20).all())
    rows = []
    if not preds:
        text = "🗳 هیچ پیش‌بینی در انتظار تاییدی نیست."
    else:
        lines = ["🗳 پیش‌بینی‌های در انتظار تایید:\n"]
        for p in preds:
            m = session.get(FootballMatch, p.match_id)
            u = session.get(User, p.user_id)
            uname = user_mention(u) if u else str(p.user_id)
            match_label = f"{m.team_home} 🆚 {m.team_away}" if m else f"بازی #{p.match_id}"
            pick = _fb_pred_pick_text(m, p) if m else FOOTBALL_CHOICE_LABELS.get(p.choice, p.choice)
            lines.append(f"#{p.id} | 👤 {uname} | ⚽ {match_label} | 🔮 {pick}")
            rows.append([
                InlineKeyboardButton(f"✅ تایید #{p.id}", callback_data=f"admin:football:appr:{p.id}"),
                InlineKeyboardButton(f"❌ رد #{p.id}", callback_data=f"admin:football:rej:{p.id}"),
            ])
        text = "\n".join(lines)
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin:football")])
    return text, InlineKeyboardMarkup(rows)


async def _edit_or_send(q, text, kb):
    try:
        await q.message.edit_text(text, reply_markup=kb)
    except Exception:
        await q.message.reply_text(text, reply_markup=kb)


async def _football_channel_kb(bot, match_id):
    uname = await gw_bot_username(bot)
    return InlineKeyboardMarkup([[InlineKeyboardButton("⚽ پیش‌بینی", url=f"https://t.me/{uname}?start=fb_{int(match_id)}")]])


def football_auto_announce_text(m):
    return (f"⚽ پیش‌بینی بازی\n\n{m.team_home} 🆚 {m.team_away}\n🕒 {m.match_time}\n"
            f"🎁 جایزه: {football_reward_of(m):,} روب‌پوینت\n\n👇 نتیجه‌ی بازی رو پیش‌بینی کن")


async def _football_send_announce(bot, chat_id, m):
    """متن/مدیای پشتیبانی (یا متن خودکار) رو با دکمه‌ی «⚽ پیش‌بینی» زیرش می‌فرسته."""
    kb = await _football_channel_kb(bot, m.id)
    if m.ann_chat_id and m.ann_message_id:
        return await bot.copy_message(chat_id=chat_id, from_chat_id=int(m.ann_chat_id),
                                      message_id=int(m.ann_message_id), reply_markup=kb)
    return await bot.send_message(chat_id=chat_id, text=football_auto_announce_text(m), reply_markup=kb)


async def _football_groups_task(bot, admin_chat, chat_ids, snap):
    ok = fail = 0
    try:
        for cid in chat_ids:
            sent = False
            for _ in range(3):
                try:
                    await _football_send_announce(bot, cid, snap)
                    sent = True
                    break
                except RetryAfter as e:
                    await asyncio.sleep(float(e.retry_after) + 0.5)
                except (TimedOut, NetworkError):
                    await asyncio.sleep(1.5)
                except Exception:
                    break
            ok += 1 if sent else 0
            fail += 0 if sent else 1
            await asyncio.sleep(0.1)
    except Exception:
        logger.exception("football groups send failed")
    await notify_user_private(bot, admin_chat, f"✅ ارسال بازی به گپ‌ها تموم شد.\n📨 موفق: {ok:,}\n❌ ناموفق (ربات حذف شده/بسته/بدون دسترسی): {fail:,}")


async def admin_football_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id):
        await q.answer("دسترسی نداری.", show_alert=True); return
    data = q.data

    if data == "admin:back":
        await q.answer()
        await _edit_or_send(q, "🛠 پنل مدیریت\n\nبرای عملیات متنی، بعد از زدن گزینه مربوطه مقدار را بفرست.", admin_main_keyboard())
        return

    if data == "admin:football":
        await q.answer()
        await _edit_or_send(q, "⚽ مدیریت پیش‌بینی فوتبال", football_admin_keyboard())
        return

    if data == "admin:football:add":
        context.user_data["admin_action"] = "football_add_match"
        await q.answer()
        await q.message.reply_text(
            "➕ افزودن بازی فوتبال\n\nسه خط بفرست (هرکدوم تو یه خط):\n"
            "۱) نام تیم میزبان\n۲) نام تیم میهمان\n۳) تاریخ بازی\n\n"
            "مثال:\nبارسلونا\nرئال مادرید\n1405/08/10 - ساعت 22:00\n\n"
            "بعدش ازت جایزه‌ی بازی رو می‌پرسم."
        )
        return

    if data == "admin:football:matches":
        await q.answer()
        session = get_session()
        try:
            text, kb = _football_matches_admin_view(session)
        finally:
            session.close()
        await _edit_or_send(q, text, kb)
        return

    mt = re.fullmatch(r"admin:football:(m|rw|an|pv|post|grp|gok|toggle|del):(\d+)", data)
    if mt:
        op, match_id = mt.group(1), int(mt.group(2))
        session = get_session()
        try:
            m = session.get(FootballMatch, match_id)
            if not m:
                await q.answer("بازی پیدا نشد.", show_alert=True); return

            if op == "m":
                await q.answer()
                text, kb = football_match_admin_view(m)
                await _edit_or_send(q, text, kb)
                return

            if op == "rw":
                context.user_data["admin_action"] = f"football_reward:{match_id}"
                await q.answer()
                await q.message.reply_text(
                    f"🎁 جایزه‌ی بازی #{match_id} ({m.team_home} 🆚 {m.team_away})\n\n"
                    "مقدار جایزه رو به روب‌پوینت بفرست؛ مثلاً 5000\n"
                    f"برای جایزه‌ی پیش‌فرض ({FOOTBALL_PREDICTION_REWARD:,}) بنویس 0")
                return

            if op == "an":
                context.user_data["admin_action"] = f"football_ann:{match_id}"
                await q.answer()
                await q.message.reply_text(
                    f"📝 متن بازی #{match_id}\n\nمتن دلخواهت رو بفرست؛ می‌تونه فقط متن باشه یا عکس، ویدیو، فایل صوتی، ویس، گیف و... "
                    "(با کپشن). همین پیام عیناً با دکمه‌ی «⚽ پیش‌بینی» زیرش می‌ره کانال.")
                return

            if op == "pv":
                await q.answer()
                try:
                    await _football_send_announce(context.bot, q.message.chat_id, m)
                except Exception as e:  # noqa: BLE001
                    await q.message.reply_text(f"⚠️ پیش‌نمایش ساخته نشد: {str(e)[:150]}")
                return

            if op == "post":
                _rc_list = get_required_channels(force=True)
                if not _rc_list:
                    await q.answer("کانال اجباری تنظیم نشده.", show_alert=True); return
                try:
                    sent = await _football_send_announce(context.bot, _rc_list[0][0], m)
                except Exception as e:  # noqa: BLE001
                    logger.warning("football channel post failed: %s", e)
                    await q.answer("❌ ارسال به کانال نشد؛ ربات باید توی کانال ادمین باشه و پیام ذخیره‌شده پاک نشده باشه.", show_alert=True)
                    return
                m.channel_message_id = int(getattr(sent, "message_id", 0) or 0) or None
                session.commit()
                await q.answer("📢 توی کانال اصلی گذاشته شد.")
                text, kb = football_match_admin_view(m)
                await _edit_or_send(q, text, kb)
                return

            if op == "grp":
                n = session.query(GroupChat).filter(GroupChat.active == 1).count()
                await q.answer()
                if not n:
                    await q.message.reply_text("❌ هیچ گپ فعالی ثبت نشده.")
                    return
                await _edit_or_send(q, f"📣 متن/مدیای بازی #{match_id} (با دکمه‌ی «⚽ پیش‌بینی») برای {n:,} گپ فعال فرستاده بشه؟",
                                    InlineKeyboardMarkup([[InlineKeyboardButton("✅ بله، بفرست", callback_data=f"admin:football:gok:{match_id}"),
                                                           InlineKeyboardButton("لغو", callback_data=f"admin:football:m:{match_id}")]]))
                return

            if op == "gok":
                chat_ids = [c.chat_id for c in session.query(GroupChat).filter(GroupChat.active == 1).all()]
                snap = SimpleNamespace(id=m.id, team_home=m.team_home, team_away=m.team_away, match_time=m.match_time,
                                       reward=m.reward, ann_chat_id=m.ann_chat_id, ann_message_id=m.ann_message_id)
                await q.answer("📣 ارسال شروع شد.")
                await _edit_or_send(q, f"📣 ارسال به {len(chat_ids):,} گپ شروع شد؛ وقتی تموم شد گزارشش رو می‌فرستم.",
                                    InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازی", callback_data=f"admin:football:m:{match_id}")]]))
                task = asyncio.create_task(_football_groups_task(context.bot, q.message.chat_id, chat_ids, snap))
                _GW_TASKS.add(task)
                task.add_done_callback(_GW_TASKS.discard)
                return

            if op == "toggle":
                m.status = 'closed' if (m.status or 'open') == 'open' else 'open'
                session.commit()
                await q.answer("وضعیت بازی تغییر کرد.")
                text, kb = football_match_admin_view(m)
                await _edit_or_send(q, text, kb)
                return

            if op == "del":
                session.query(FootballPrediction).filter_by(match_id=match_id).delete()
                session.delete(m)
                session.commit()
                text, kb = _football_matches_admin_view(session)
                await q.answer("🗑 بازی حذف شد.")
                await _edit_or_send(q, text, kb)
                return
        finally:
            session.close()

    if data == "admin:football:pending":
        await q.answer()
        session = get_session()
        try:
            text, kb = _football_pending_admin_view(session)
        finally:
            session.close()
        await _edit_or_send(q, text, kb)
        return

    if data.startswith("admin:football:appr:") or data.startswith("admin:football:rej:"):
        approve = data.startswith("admin:football:appr:")
        pred_id = int(data.split(":")[3])
        session = get_session()
        notify_uid = None; notify_text = None
        try:
            p = session.get(FootballPrediction, pred_id)
            if not p or p.status != 'pending':
                await q.answer("این پیش‌بینی قبلاً بررسی شده.", show_alert=True); return
            m = session.get(FootballMatch, p.match_id)
            match_label = f"{m.team_home} 🆚 {m.team_away}" if m else f"بازی #{p.match_id}"
            reward = football_reward_of(m) if m else FOOTBALL_PREDICTION_REWARD
            if approve:
                user = session.get(User, p.user_id)
                if user:
                    user.fox_points = int(user.fox_points or 0) + reward
                p.status = 'approved'
                p.reward = reward
                notify_text = (
                    f"📢 اطلاعیه پشتیبانی\n\n✅ پیش‌بینی شما برای بازی {match_label} تایید شد!\n"
                    f"🎁 جایزه: {reward:,} روب‌پوینت به حسابت اضافه شد."
                )
            else:
                p.status = 'rejected'
                notify_text = f"📢 اطلاعیه پشتیبانی\n\n❌ پیش‌بینی شما برای بازی {match_label} رد شد."
            p.reviewed_at = now_utc()
            notify_uid = p.user_id
            session.commit()
            text, kb = _football_pending_admin_view(session)
        finally:
            session.close()
        await q.answer("✅ تایید شد." if approve else "❌ رد شد.")
        if notify_uid and notify_text:
            await notify_user_private(context.bot, notify_uid, notify_text)
        await _edit_or_send(q, text, kb)
        return


async def _football_show_admin_panel(message, match_id, prefix=""):
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m:
            await message.reply_text("❌ بازی پیدا نشد.", **reply_kwargs(message)); return
        text, kb = football_match_admin_view(m)
    finally:
        session.close()
    await message.reply_text(prefix + text, reply_markup=kb)


async def football_add_match_text(update, context):
    """پردازش متن سه‌خطی پشتیبانی برای افزودن بازی جدید (اسم میزبان، اسم میهمان، تاریخ)."""
    raw = update.message.text.strip()
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) < 3:
        context.user_data["admin_action"] = "football_add_match"   # همون‌جا دوباره بفرسته
        await update.message.reply_text(
            "❌ فرمت اشتباهه. سه خط بفرست:\nتیم میزبان\nتیم میهمان\nتاریخ بازی",
            **reply_kwargs(update.message)
        )
        return
    team_home, team_away, match_time = lines[0], lines[1], " ".join(lines[2:])
    session = get_session()
    try:
        m = FootballMatch(team_home=team_home, team_away=team_away, match_time=match_time,
                           status='open', created_by=update.effective_user.id)
        session.add(m)
        session.commit()
        match_id = m.id
    finally:
        session.close()
    context.user_data["admin_action"] = f"football_reward:{match_id}"
    await update.message.reply_text(
        f"✅ بازی #{match_id} اضافه شد.\n⚽ {team_home} 🆚 {team_away}\n🕒 {match_time}\n\n"
        f"🎁 حالا جایزه‌ی این بازی رو به روب‌پوینت بفرست؛ مثلاً 5000\n"
        f"(برای جایزه‌ی پیش‌فرض {FOOTBALL_PREDICTION_REWARD:,} بنویس 0)",
        **reply_kwargs(update.message)
    )


async def football_reward_text(update, context, action, text):
    """جایزه‌ی بازی (روب‌پوینت) رو از پشتیبانی می‌گیره."""
    match_id = int(action.split(":")[1])
    digits = text.translate(_FB_DIGITS).replace(",", "").replace("،", "").replace("٬", "").strip()
    if not digits.isdigit() or int(digits) > 1_000_000_000:
        context.user_data["admin_action"] = action
        await update.message.reply_text("❗️ فقط یه عدد بفرست؛ مثلاً 5000 (یا 0 برای جایزه‌ی پیش‌فرض).", **reply_kwargs(update.message))
        return
    value = int(digits)
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m:
            await update.message.reply_text("❌ بازی پیدا نشد.", **reply_kwargs(update.message)); return
        m.reward = value if value > 0 else None
        session.commit()
        reward = football_reward_of(m)
    finally:
        session.close()
    await _football_show_admin_panel(update.message, match_id, prefix=f"✅ جایزه‌ی بازی روی {reward:,} روب‌پوینت تنظیم شد.\n\n")


async def football_ann_message(update, context, action):
    """هر پیامی (متن/عکس/ویدیو/صدا/...) که پشتیبانی بفرسته، به‌عنوان متن بازی ذخیره می‌شه."""
    msg = update.message
    match_id = int(action.split(":")[1])
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m:
            await msg.reply_text("❌ بازی پیدا نشد.", **reply_kwargs(msg)); return
        m.ann_chat_id = int(msg.chat_id)
        m.ann_message_id = int(msg.message_id)
        session.commit()
    finally:
        session.close()
    await _football_show_admin_panel(msg, match_id, prefix="✅ متن/مدیای بازی ذخیره شد؛ با «👁 پیش‌نمایش» ببینش یا «📢 ارسال به کانال اصلی» بزن.\n\n")


# ---------- سمت کاربر ----------
def football_sign_screen(m, private):
    text = football_match_text(m) + "\n\n🔮 پیش‌بینیت رو انتخاب کن:"
    if private:
        text += "\n\n✍️ می‌تونی نتیجه‌ی دقیق رو هم همین‌جا بنویسی؛ مثلاً 1-0\n(عدد اول گل‌های میزبان، عدد دوم گل‌های میهمان)"
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"➕ برد {m.team_home}", callback_data=f"fbpred:pick:{m.id}:home")],
        [InlineKeyboardButton("🟰 مساوی", callback_data=f"fbpred:pick:{m.id}:draw")],
        [InlineKeyboardButton(f"➖ برد {m.team_away}", callback_data=f"fbpred:pick:{m.id}:away")],
    ])
    return text, kb


def football_score_screen(m, choice, private):
    text = (football_match_text(m) + f"\n\n🔮 انتخابت: {football_pick_text(m, choice)}\n\n"
            f"🎯 نتیجه‌ی دقیق رو انتخاب کن (ترتیب: {m.team_home} - {m.team_away}):")
    if private:
        text += "\n✍️ یا خودت بنویس؛ مثلاً 2-1"
    presets = FOOTBALL_SCORE_PRESETS[choice]
    rows, row = [], []
    for h, a in presets:
        row.append(InlineKeyboardButton(f"{h} - {a}", callback_data=f"fbpred:cf:{m.id}:{choice}:{h}:{a}"))
        if len(row) == 3:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("⏭ بدون نتیجه‌ی دقیق", callback_data=f"fbpred:cf:{m.id}:{choice}:x:x")])
    rows.append([InlineKeyboardButton("🔙 تغییر انتخاب", callback_data=f"fbpred:match:{m.id}")])
    return text, InlineKeyboardMarkup(rows)


def football_confirm_screen(m, choice, h, a):
    hs = None if h is None else int(h)
    as_ = None if a is None else int(a)
    text = (football_match_text(m) + f"\n\n🔮 پیش‌بینی تو: {football_pick_text(m, choice, hs, as_)}\n\n"
            "ثبت نهایی بشه؟ (بعد از ثبت قابل تغییر نیست)")
    hv = "x" if hs is None else hs
    av = "x" if as_ is None else as_
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ ثبت نهایی", callback_data=f"fbpred:ok:{m.id}:{choice}:{hv}:{av}")],
        [InlineKeyboardButton("🔙 تغییر", callback_data=f"fbpred:pick:{m.id}:{choice}")],
    ])
    return text, kb


def _football_set_state(context, match_id, choice=None):
    context.user_data['fb_pred'] = {"m": int(match_id), "choice": choice, "ts": now_utc().timestamp()}


def _football_open_matches(session):
    return (session.query(FootballMatch).filter(FootballMatch.status == 'open')
            .order_by(FootballMatch.id.desc()).limit(20).all())


async def _football_show_match_to_user(message, context, session, m, user, private):
    """صفحه‌ی بازی برای کاربر: اگه قبلاً پیش‌بینی کرده نتیجه‌ش رو نشون می‌ده، وگرنه انتخاب +/=/-."""
    existing = session.query(FootballPrediction).filter_by(match_id=m.id, user_id=user.telegram_id).first()
    if existing:
        await message.reply_text(
            football_match_text(m) + f"\n\n✅ قبلاً پیش‌بینی کردی: {_fb_pred_pick_text(m, existing)}",
            **reply_kwargs(message))
        return
    text, kb = football_sign_screen(m, private)
    if private:
        _football_set_state(context, m.id)
    await message.reply_text(text, reply_markup=kb, **reply_kwargs(message))


async def football_predict_command(update, context):
    if not await require_membership(update, context): return
    private = update.effective_chat.type == "private"
    session = get_session()
    try:
        matches = _football_open_matches(session)
        if not matches:
            await update.message.reply_text("⚽ فعلاً هیچ بازی‌ای برای پیش‌بینی باز نیست.", **reply_kwargs(update.message))
            return
        if len(matches) == 1:
            user = get_or_create_user(session, update.effective_user)
            await _football_show_match_to_user(update.message, context, session, matches[0], user, private)
            return
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"⚽ {m.team_home} 🆚 {m.team_away} | {m.match_time}"[:60], callback_data=f"fbpred:match:{m.id}")]
            for m in matches
        ])
    finally:
        session.close()
    await update.message.reply_text("⚽ پیش‌بینی فوتبال\n\nیه بازی رو انتخاب کن:", reply_markup=kb, **reply_kwargs(update.message))


async def football_open_from_link(update, context, match_id):
    """لینک «⚽ پیش‌بینی» زیر پست کانال (start=fb_<id>)."""
    private = update.effective_chat.type == "private"
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m or (m.status or 'open') != 'open':
            await update.message.reply_text("❌ این بازی دیگه برای پیش‌بینی باز نیست.", **reply_kwargs(update.message))
            return
        user = get_or_create_user(session, update.effective_user)
        await _football_show_match_to_user(update.message, context, session, m, user, private)
    finally:
        session.close()


async def football_predict_match_button(update, context):
    q = update.callback_query
    if not await require_membership(update, context): return
    try:
        match_id = int(q.data.split(":")[2])
    except Exception:
        return
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m or (m.status or 'open') != 'open':
            await q.answer("❌ این بازی دیگه برای پیش‌بینی باز نیست.", show_alert=True); return
        user = get_or_create_user(session, q.from_user)
        existing = session.query(FootballPrediction).filter_by(match_id=match_id, user_id=user.telegram_id).first()
        if existing:
            await q.answer("✅ قبلاً برای این بازی پیش‌بینی کردی.", show_alert=True); return
        private = q.message.chat.type == "private"
        text, kb = football_sign_screen(m, private)
        if private:
            _football_set_state(context, m.id)
    finally:
        session.close()
    await q.answer()
    await _edit_or_send(q, text, kb)


async def football_predict_pick_button(update, context):
    """انتخاب +/=/- → مرحله‌ی نتیجه‌ی دقیق."""
    q = update.callback_query
    if not await require_membership(update, context): return
    try:
        _, _, match_id_s, choice = q.data.split(":")
        match_id = int(match_id_s)
    except Exception:
        return
    if choice not in FOOTBALL_CHOICE_LABELS:
        return
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m or (m.status or 'open') != 'open':
            await q.answer("❌ این بازی دیگه برای پیش‌بینی باز نیست.", show_alert=True); return
        user = get_or_create_user(session, q.from_user)
        existing = session.query(FootballPrediction).filter_by(match_id=match_id, user_id=user.telegram_id).first()
        if existing:
            await q.answer("✅ قبلاً برای این بازی پیش‌بینی کردی.", show_alert=True); return
        private = q.message.chat.type == "private"
        text, kb = football_score_screen(m, choice, private)
        if private:
            _football_set_state(context, m.id, choice)
    finally:
        session.close()
    await q.answer()
    await _edit_or_send(q, text, kb)


def _football_parse_cb_score(h_s, a_s, choice):
    """(h, a) یا (None, None) برای «بدون نتیجه»؛ اگه با انتخاب نخونه False برمی‌گردونه."""
    if h_s == "x" or a_s == "x":
        return True, None, None
    h, a = int(h_s), int(a_s)
    if h > FOOTBALL_MAX_GOALS or a > FOOTBALL_MAX_GOALS or football_choice_from_score(h, a) != choice:
        return False, None, None
    return True, h, a


async def football_predict_confirm_button(update, context):
    q = update.callback_query
    if not await require_membership(update, context): return
    try:
        _, _, match_id_s, choice, h_s, a_s = q.data.split(":")
        match_id = int(match_id_s)
    except Exception:
        return
    good, h, a = _football_parse_cb_score(h_s, a_s, choice)
    if not good:
        await q.answer("❌ نتیجه با انتخابت نمی‌خونه.", show_alert=True); return
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m or (m.status or 'open') != 'open':
            await q.answer("❌ این بازی دیگه برای پیش‌بینی باز نیست.", show_alert=True); return
        user = get_or_create_user(session, q.from_user)
        if session.query(FootballPrediction).filter_by(match_id=match_id, user_id=user.telegram_id).first():
            await q.answer("✅ قبلاً برای این بازی پیش‌بینی کردی.", show_alert=True); return
        text, kb = football_confirm_screen(m, choice, h, a)
    finally:
        session.close()
    await q.answer()
    await _edit_or_send(q, text, kb)


async def football_predict_save_button(update, context):
    q = update.callback_query
    if not await require_membership(update, context): return
    try:
        _, _, match_id_s, choice, h_s, a_s = q.data.split(":")
        match_id = int(match_id_s)
    except Exception:
        return
    good, h, a = _football_parse_cb_score(h_s, a_s, choice)
    if not good:
        await q.answer("❌ نتیجه با انتخابت نمی‌خونه.", show_alert=True); return
    session = get_session()
    try:
        m = session.get(FootballMatch, match_id)
        if not m or (m.status or 'open') != 'open':
            await q.answer("❌ این بازی دیگه برای پیش‌بینی باز نیست.", show_alert=True); return
        user = get_or_create_user(session, q.from_user)
        existing = session.query(FootballPrediction).filter_by(match_id=match_id, user_id=user.telegram_id).first()
        if existing:
            await q.answer("✅ قبلاً برای این بازی پیش‌بینی کردی.", show_alert=True); return
        pred = FootballPrediction(match_id=match_id, user_id=user.telegram_id, choice=choice, status='pending',
                                  score_home=h, score_away=a)
        session.add(pred)
        session.commit()
        text = (
            f"✅ پیش‌بینی شما ثبت شد!\n\n⚽ {m.team_home} 🆚 {m.team_away}\n🕒 {m.match_time}\n"
            f"🔮 پیش‌بینی شما: {football_pick_text(m, choice, h, a)}\n\n"
            f"⏳ منتظر تایید پشتیبانی باش؛ در صورت تایید {football_reward_of(m):,} روب‌پوینت جایزه می‌گیری."
        )
    finally:
        session.close()
    context.user_data.pop('fb_pred', None)
    await q.answer("🔮 پیش‌بینیت ثبت شد!")
    try:
        await q.message.edit_text(text)
    except Exception:
        pass


async def football_score_text_handler(update, context):
    """نتیجه‌ی دقیق تایپی در پیوی (مثلاً 1-0)؛ فقط وقتی کاربر وسط پیش‌بینیه و متن شکل نتیجه/علامت داره دخالت می‌کنه."""
    msg = update.message
    if not msg or not msg.text or update.effective_chat.type != "private":
        return
    st = context.user_data.get('fb_pred')
    if not st:
        return
    if now_utc().timestamp() - float(st.get('ts', 0)) > FOOTBALL_STATE_TTL:
        context.user_data.pop('fb_pred', None)
        return
    t = msg.text.translate(_FB_DIGITS).strip()
    sign = {'+': 'home', '➕': 'home', '=': 'draw', '🟰': 'draw', '-': 'away', '➖': 'away'}.get(t)
    parsed = football_parse_score(t)
    if not sign and not parsed:
        return
    session = get_session()
    try:
        m = session.get(FootballMatch, int(st['m']))
        if not m or (m.status or 'open') != 'open':
            context.user_data.pop('fb_pred', None)
            await msg.reply_text("❌ این بازی دیگه برای پیش‌بینی باز نیست.", **reply_kwargs(msg))
            raise ApplicationHandlerStop
        user = get_or_create_user(session, update.effective_user)
        if session.query(FootballPrediction).filter_by(match_id=m.id, user_id=user.telegram_id).first():
            context.user_data.pop('fb_pred', None)
            await msg.reply_text("✅ قبلاً برای این بازی پیش‌بینی کردی.", **reply_kwargs(msg))
            raise ApplicationHandlerStop
        if parsed:
            h, a = parsed
            choice = football_choice_from_score(h, a)
            if st.get('choice') and st['choice'] != choice:
                await msg.reply_text(
                    f"❌ نتیجه‌ای که نوشتی ({football_pick_text(m, choice, h, a)}) با انتخابت ({football_pick_text(m, st['choice'])}) نمی‌خونه.\n"
                    "نتیجه‌ی درست رو بنویس یا با دکمه‌ها انتخاب کن.", **reply_kwargs(msg))
                raise ApplicationHandlerStop
            text, kb = football_confirm_screen(m, choice, h, a)
            _football_set_state(context, m.id, choice)
        else:
            text, kb = football_score_screen(m, sign, True)
            _football_set_state(context, m.id, sign)
    finally:
        session.close()
    await msg.reply_text(text, reply_markup=kb, **reply_kwargs(msg))
    raise ApplicationHandlerStop


async def membership_callback(update, context):
    q=update.callback_query
    if q.data!="check_membership": return
    if await is_member_all(context.bot,q.from_user.id):
        await q.answer("عضویت تأیید شد! 🎉")
        session = get_session()
        try:
            existing = session.get(User, q.from_user.id)
            user = get_or_create_user(session, q.from_user)
            payload = context.user_data.pop('pending_referral', None)
            if existing is None and payload:
                await handle_referral_signup(session, user, payload, context)
        finally:
            session.close()
        try:
            await q.message.edit_text(welcome_text(), reply_markup=welcome_keyboard(context))
        except Exception:
            await context.bot.send_message(chat_id=q.message.chat_id, text=welcome_text(), reply_markup=welcome_keyboard(context))
    else: await q.answer("هنوز عضویتت تأیید نشده.",show_alert=True)


FLAG_OPTIONS = [
    ("🇮🇷", "ایران"), ("🇦🇿", "آذربایجان"), ("🇹🇷", "ترکیه"), ("🇮🇶", "عراق"), ("🇦🇫", "افغانستان"),
    ("🇵🇰", "پاکستان"), ("🇮🇳", "هند"), ("🇨🇳", "چین"), ("🇯🇵", "ژاپن"), ("🇰🇷", "کره جنوبی"),
    ("🇷🇺", "روسیه"), ("🇺🇦", "اوکراین"), ("🇩🇪", "آلمان"), ("🇫🇷", "فرانسه"), ("🇬🇧", "بریتانیا"),
    ("🇮🇹", "ایتالیا"), ("🇪🇸", "اسپانیا"), ("🇵🇹", "پرتغال"), ("🇺🇸", "آمریکا"), ("🇨🇦", "کانادا"),
    ("🇧🇷", "برزیل"), ("🇦🇷", "آرژانتین"), ("🇲🇽", "مکزیک"), ("🇪🇬", "مصر"), ("🇸🇦", "عربستان"),
    ("🇦🇪", "امارات"), ("🇶🇦", "قطر"), ("🇿🇦", "آفریقای جنوبی"), ("🇦🇺", "استرالیا"), ("🇬🇷", "یونان"),
]

def user_display_name(user):
    base = user.username or user.first_name or str(user.telegram_id)
    flag = getattr(user, 'name_flag', '') or ''
    chosen = getattr(user, 'name_emoji', '') or ''
    return f"{chosen} {flag} {base}".strip()

async def flag_command(update, context):
    if not await require_membership(update, context): return
    rows=[]
    for i,(emoji,country) in enumerate(FLAG_OPTIONS):
        rows.append([InlineKeyboardButton(f"{emoji} {country}", callback_data=f"flag:set:{i}")])
    rows.append([InlineKeyboardButton("❌ حذف پرچم", callback_data="flag:clear:0")])
    await update.message.reply_text("🌍 پرچم روباهیو را انتخاب کن؛ کنار نامت در نمایش‌های داخل ربات دیده می‌شود.", reply_markup=InlineKeyboardMarkup(rows), **reply_kwargs(update.message))

async def flag_callback(update, context):
    q=update.callback_query; parts=q.data.split(":"); action=parts[1]; s=get_session()
    try:
        u=s.get(User,q.from_user.id)
        if not u: return await q.answer("ابتدا ربات را استارت کن.", show_alert=True)
        if action == 'clear': u.name_flag=''; label='بدون پرچم'
        else:
            idx=int(parts[2]);
            if idx<0 or idx>=len(FLAG_OPTIONS): return await q.answer("انتخاب نامعتبر است.",show_alert=True)
            u.name_flag=FLAG_OPTIONS[idx][0]; label=f"{u.name_flag} {FLAG_OPTIONS[idx][1]}"
        s.commit(); await q.answer("ذخیره شد ✅"); await q.edit_message_text(f"✅ انتخابت ذخیره شد: {label}\nاز این به بعد پرچم کنار نامت در بخش‌های نمایشی روبی می‌آید.")
    finally: s.close()

def _strip_rank_lines_for_support(text):
    """برای اکانت پشتیبانی خط‌های «🎖️ رتبه (N)» رو از پروفایل (روبام/روباش) حذف می‌کنه."""
    import re as _re
    out = []
    for ln in text.split("\n"):
        if _re.match(r"^\s*┘─ 🎖️ رتبه \([^)]*\)\s*$", ln):
            if out and out[-1].startswith("┐─"):
                out[-1] = "┘─" + out[-1][2:]
            continue
        out.append(ln)
    return "\n".join(out)

def user_mention(user):
    """اسم کاربر به‌صورت لینک آبی (فقط برای متن پیام‌ها؛ برای دکمه‌ها از user_display_name استفاده کن)."""
    return mention_of(user.telegram_id, user_display_name(user))
def _no_admins():
    """شرط SQL: اکانت‌های پشتیبانی (ADMIN_IDS) توی هیچ لیدربردی نمایش داده نمی‌شن."""
    return ~User.telegram_id.in_(list(ADMIN_IDS) or [0])
def ranking_position(session,field,value):return session.query(User).filter(getattr(User,field)>value,_no_admins()).count()+1
def fox_level_requirement(level):
    req={1:0,2:5,3:15,4:40,5:70,6:115,7:175,8:250,9:350,10:500,11:700,12:950,13:1250,14:1650,15:2150,16:2600,17:3600,18:4600,19:5800,20:7250}
    if level<=20:return req[level]
    value=7250;step=900
    for _ in range(21,level+1):value+=step;step+=250
    return value
_SKIN_FILE_IDS={}  # مسیر عکس اسکین -> file_id تلگرام (برای اینکه هر بار فایل دوباره آپلود نشود)

async def _reply_skin_photo(msg,path,caption,markup):
    """عکس اسکین را با کپشن (در صورت جا شدن) ارسال می‌کند. اگه کپشن از ۱۰۲۴ کاراکتر بلندتر بود، عکس و بعدش متن جدا می‌آید."""
    fid=_SKIN_FILE_IDS.get(path)
    long_caption=len(caption)>1024
    async def _send(photo):
        if long_caption:
            sent=await msg.reply_photo(photo=photo,**reply_kwargs(msg))
            await msg.reply_text(caption,reply_markup=markup,**reply_kwargs(msg))
        else:
            sent=await msg.reply_photo(photo=photo,caption=caption,reply_markup=markup,**reply_kwargs(msg))
        return sent
    if fid:
        try:
            await _send(fid);return
        except BadRequest as e:
            logger.info("skin file_id rejected (%s); re-uploading",e)
            _SKIN_FILE_IDS.pop(path,None)
    with open(path,"rb") as f:
        sent=await _send(InputFile(f))
    try:
        if sent.photo:_SKIN_FILE_IDS[path]=sent.photo[-1].file_id
    except Exception:pass

async def _send_roobam_panel(msg,text,label,uid,username,bot=None,skin_path=None,profile_locked=None):
    """همان متن روبام/روباش را با عکس پروفایل تلگرامی کاربر نشان می‌دهد؛ اگر عکس قابل دریافت نباشد، متن بدون عکس ارسال می‌شود."""
    label=strip_mentions(label) or str(uid)
    if profile_locked is not None:
        buttons = [[InlineKeyboardButton('🔓 باز کردن پروفایل' if profile_locked else '🔒 قفل کردن پروفایل', callback_data='profilelock:toggle')]]
        attempts=[InlineKeyboardMarkup(buttons)]
    else:
        attempts=[InlineKeyboardMarkup([[InlineKeyboardButton(label,url=f"tg://user?id={uid}")]])]
    if username:
        attempts.append(InlineKeyboardMarkup([[InlineKeyboardButton(label,url=f"https://t.me/{username}")]]))
    attempts.append(None)

    # اگه کاربر اسکین فعال دارد، عکس اسکین به‌جای عکس پروفایل تلگرام نشان داده می‌شود.
    if skin_path and os.path.exists(skin_path):
        for markup in attempts:
            try:
                await _reply_skin_photo(msg,skin_path,text,markup)
                return
            except BadRequest as e:
                logger.warning("roobam skin panel rejected (%s); retrying",e)
            except Exception as e:
                logger.warning("roobam skin panel failed: %s",e)
                break

    # وگرنه تلاش می‌کنیم عکس پروفایل تلگرام کاربر را بگیریم.
    photo_file_id=None
    if bot is not None:
        try:
            photos=await bot.get_user_profile_photos(user_id=uid, limit=1)
            if photos.total_count and photos.photos and photos.photos[0]:
                photo_file_id=photos.photos[0][-1].file_id
        except Exception as e:
            logger.info("could not read Telegram profile photo for %s: %s",uid,e)

    if photo_file_id:
        for markup in attempts:
            try:
                await msg.reply_photo(photo=photo_file_id, caption=text, reply_markup=markup, **reply_kwargs(msg))
                return
            except BadRequest as e:
                last_err=e
                logger.warning("roobam photo panel rejected (%s); retrying",e)

    last_err=None
    for markup in attempts:
        try:
            await msg.reply_text(text,reply_markup=markup,**reply_kwargs(msg))
            return
        except BadRequest as e:
            last_err=e
            logger.warning("roobam panel rejected (%s); retrying with simpler markup",e)
    try:
        await msg.chat.send_message(text)
    except Exception:
        logger.exception("roobam panel could not be sent: %s",last_err)


# ======================= ازدواج روبی 💕 =======================
MARRIAGE_PANEL_IMAGE = os.path.join(os.path.dirname(__file__), 'marriage_panel.png')
BABY_PANEL_IMAGE = os.path.join(os.path.dirname(__file__), 'baby_panel.png')  # عکس مخصوص نینی روباه؛ اگر فایل نبود، بدون عکس نمایش داده می‌شود (نه عکس ازدواج).

MARRIAGE_GIFTS = {
    "gift": ("🎁", "کادو"),
    "bouquet": ("💐", "دسته گل"),
    "ring": ("💍", "حلقه"),
    "chocolate": ("🍫", "شکلات"),
}
MARRIAGE_ACTIONS = {"حال", "بوسه", "بغل"}
MARRIAGE_GIFT_PRICES = {"gift": 100_000, "bouquet": 200_000, "chocolate": 250_000, "ring": 300_000}
MARRIAGE_TEMPLATES = {
    "حال": [
        "💞 {actor} به {target_word} حال داد 💝",
        "💞 {actor} یه حال خوب به {target_word} داد 💝",
    ],
    "بوسه": [
        "💞 {actor} نزدیک {target_word} شد و بوسش کرد 💋",
        "💞 {actor} آروم نزدیک {target_word} شد و یه بوسه داد 💋",
    ],
    "بغل": [
        "💞 {actor} یهو یواشکی از پشت {target_word} رو بغل کرد 🫂",
        "💞 {actor} رفت و {target_word} رو محکم بغل کرد 🫂",
    ],
}

def active_marriage(session, uid):
    return session.query(RubyMarriage).filter(
        RubyMarriage.status == "active",
        ((RubyMarriage.male_id == uid) | (RubyMarriage.female_id == uid))
    ).order_by(RubyMarriage.id.desc()).first()

def pending_marriage_for(session, uid):
    return session.query(RubyMarriage).filter(
        RubyMarriage.status == "pending",
        ((RubyMarriage.male_id == uid) | (RubyMarriage.female_id == uid))
    ).order_by(RubyMarriage.id.desc()).first()

def marriage_spouse_id(m, uid):
    return m.female_id if m.male_id == uid else m.male_id

def marriage_is_member(m, uid):
    return bool(m and uid in (m.male_id, m.female_id))

def marriage_gender_word(user):
    return "خانومیش" if user and user.fox_gender == "male" else "شوشوییش"

def marriage_target_word(user):
    return "خانومیش" if user and user.fox_gender == "male" else "شوشوییش"

def marriage_gift_item(session, male_id, gift_key):
    emoji, _ = MARRIAGE_GIFTS[gift_key]
    return session.query(RubyEmojiItem).filter(
        RubyEmojiItem.owner_id == male_id,
        RubyEmojiItem.emoji == emoji
    ).first()

def marriage_gift_catalog(emoji):
    """کلید و دسته‌ی یک شکلک را از کاتالوگ فروشگاه شکلک پیدا می‌کند."""
    for cat,(_,_,items) in RUBY_EMOJI_CATEGORIES.items():
        for i,e in enumerate(items):
            if e==emoji: return cat, f"{cat}:{i}"
    return None, None

def marriage_return_gift(session, m):
    """هدیه‌ی خواستگاریِ ردشده/منقضی‌شده را به انبار خواستگار برمی‌گرداند.
    اگر همان شکلک هنوز در انبارش باشد (درخواست‌های قدیمی)، دوباره اضافه نمی‌شود."""
    if not m or m.gift_item_key not in MARRIAGE_GIFTS: return False
    if marriage_gift_item(session, m.male_id, m.gift_item_key): return False
    emoji = m.gift_emoji or MARRIAGE_GIFTS[m.gift_item_key][0]
    cat, key = marriage_gift_catalog(emoji)
    if not key:
        cat, key = 'marriage', m.gift_item_key
    session.add(RubyEmojiItem(owner_id=m.male_id, item_key=key, emoji=emoji, category=cat))
    return True

def marriage_close_pending(session, m):
    """درخواست خواستگاریِ در انتظار را می‌بندد (رد/انقضا/خطا) و هدیه را برمی‌گرداند."""
    if not m or m.status != 'pending': return False
    m.status = 'divorced'; m.divorced_at = now_utc()
    return marriage_return_gift(session, m)

def marriage_expire_pending(session):
    """درخواست‌های منقضی‌شده را می‌بندد و لیست (male_id, emoji, returned) را برمی‌گرداند."""
    out = []
    for p in session.query(RubyMarriage).filter(RubyMarriage.status=='pending', RubyMarriage.expires_at != None).all():
        if now_utc() >= aware(p.expires_at):
            emoji = p.gift_emoji; male_id = p.male_id
            returned = marriage_close_pending(session, p)
            out.append((male_id, emoji, returned))
    session.commit()
    return out

async def marriage_expire_job(context):
    session = get_session()
    try:
        expired = marriage_expire_pending(session)
    except Exception:
        logger.exception("marriage expire job failed"); session.rollback(); expired = []
    finally:
        session.close()
    for male_id, emoji, returned in expired:
        try:
            await context.bot.send_message(male_id, f"⏰ خانم به درخواست ازدواجت جواب نداد و مهلت تمام شد.\n🎁 هدیه {emoji} به انبار شکلکت برگشت.")
        except Exception:
            pass

def marriage_relation_left(m):
    if not m or not m.last_relation_at: return 0
    return max(0, int(RELATION_COOLDOWN_SECONDS - (now_utc() - aware(m.last_relation_at)).total_seconds()))

def baby_settle(session, baby):
    """گرسنگی/تولید نینی را تا همین لحظه تسویه می‌کند.
    تولید فقط به شکم خودِ نینی بستگی دارد (دقیقاً مثل روباه بزرگ‌ها)؛
    دیگر به گرسنگی پدر/مادر ربطی ندارد.
    """
    now = now_utc()
    if not baby: return
    if not baby.last_hunger_at:
        baby.last_hunger_at = now
    elapsed = max(0, int((now - aware(baby.last_hunger_at)).total_seconds()))
    if elapsed >= BABY_HUNGER_SECONDS:
        loss = elapsed // BABY_HUNGER_SECONDS
        baby.belly = max(0, int(baby.belly or 0) - loss)
        baby.last_hunger_at = aware(baby.last_hunger_at) + timedelta(seconds=loss * BABY_HUNGER_SECONDS)

    if not baby.last_production_at:
        baby.last_production_at = now
    if int(baby.belly or 0) <= 0:
        baby.last_production_at = now
        return

    elapsed_p = max(0, (now - aware(baby.last_production_at)).total_seconds())
    if elapsed_p > 0 and int(baby.belly or 0) > 0:
        spec = BABY_LEVELS.get(int(baby.level or 1), BABY_LEVELS[1])
        amount = min(int(baby.points or 0) + int(elapsed_p * spec["rate"]), int(spec["capacity"]))
        baby.points = amount
    baby.last_production_at = now

def baby_upgrade_text(baby):
    spec = BABY_LEVELS.get(int(baby.level or 1), BABY_LEVELS[1])
    return (f"🍼 نینی روباه : {baby.name}\n"
            f"┘─ ⚧ جنسیت : {'پسر 👦🏻' if baby.gender == 'male' else 'دختر 👧🏻'}\n"
            f"┘─ ⭐ سطح : {baby.level}/10\n"
            f"┘─ 🍖 شکم : {int(baby.belly or 0)}/{int(baby.belly_capacity or 1)}\n"
            f"┘─ 💰 روب‌پوینت ذخیره : {int(baby.points or 0):,}/{int(spec['capacity']):,}\n"
            f"┘─ ⚡ تولید : {spec['rate']} روب‌پوینت در ثانیه")

def baby_panel_view(session, viewer, m, baby):
    """(متن، کیبورد) پنل مستقل «نینی روبی»؛ کاملاً جدا از پنل ازدواج (نه متن ازدواج، نه دکمه‌های ازدواج)."""
    baby_settle(session, baby); session.commit()
    prod_ok = int(baby.belly or 0) > 0
    lines = [baby_upgrade_text(baby), "",
             "🍖 وضعیت تولید : " + ("فعال" if prod_ok else "متوقف؛ شکم نینی خالیه — بهش شیر بده تا دوباره تولید کنه")]
    rows = []
    if viewer.telegram_id == m.female_id:
        remaining = seconds_left(baby.last_milk_at, BABY_MILK_COOLDOWN_SECONDS)
        label = "🍼 شیر دادن (رایگان)" if not remaining else f"🍼 شیر دادن ({format_duration(remaining)} دیگر)"
        rows.append([InlineKeyboardButton(label, callback_data=f"marriage:babymilk:{m.id}")])
    rows.append([InlineKeyboardButton("✏️ تغییر اسم نینی", callback_data=f"marriage:babyname:{m.id}")])
    if baby.level < BABY_MAX_LEVEL:
        rows.append([InlineKeyboardButton("⬆️ ارتقای نینی", callback_data=f"marriage:babyupgrade:{m.id}")])
    if baby.points > 0:
        rows.append([InlineKeyboardButton("💰 برداشت روب‌پوینت نینی", callback_data=f"marriage:babycollect:{m.id}")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)

def marriage_panel(session, viewer):
    m = active_marriage(session, viewer.telegram_id)
    if not m:
        pending = pending_marriage_for(session, viewer.telegram_id)
        if pending:
            other = session.get(User, marriage_spouse_id(pending, viewer.telegram_id))
            return ("💕 ازدواج روبی 💍\n\n"
                    f"⏳ یک درخواست ازدواج در انتظار پاسخ {user_mention(other) if other else 'کاربر'} است.\n"
                    f"⏱ مهلت پاسخ: تا {format_duration(max(0, int((aware(pending.expires_at)-now_utc()).total_seconds()))) if pending.expires_at else '۱۲ ساعت'}", None)
        return ("💕 ازدواج روبی 💍\n\n"
                f"🦊 روبی : {user_mention(viewer)}\n"
                "┘─ ❗️ وضعیت : مجرد\n\n"
                "✨ هنوز سینگل و تنهایی در شب کنار گرگ های وحشی به سر میبری😢\n"
                "┘─ ❓ هدیه را انتخاب و خریداری کن؛ سپس روی پیام خانم موردنظر ریپلای کن و «ازدواج» بنویس.", None)
    spouse_id = marriage_spouse_id(m, viewer.telegram_id); spouse = session.get(User, spouse_id)
    rel = int(m.relation or 0)
    gift = m.gift_emoji
    lines = ["💕 ازدواج روبی 💍", "", f"🦊 روبی : {user_mention(viewer)}", f"┘─ 💍 وضعیت : متاهل{gift}",
             f"❤️ همسر روبی : {user_mention(spouse) if spouse else spouse_id}", f"┘─ 💞 رابطه : {rel}"]
    if m.accepted_at:
        since = max(0, int((now_utc()-aware(m.accepted_at)).total_seconds()))
        if since < MARRIAGE_DIVORCE_WAIT_HOURS*3600:
            lines.append(f"┘─ ⏳ طلاق بعد از : {format_duration(MARRIAGE_DIVORCE_WAIT_HOURS*3600-since)}")
    if m.pregnancy_started_at and m.pregnancy_decision != "aborted" and not m.baby_id:
        lines += ["", f"🤰 بارداری : {'پسر 👦🏻' if m.pregnancy_gender == 'male' else 'دختر 👧🏻'}", "┘─ برای تصمیم بارداری از گزینه‌های پایین استفاده کن."]
    baby = session.get(RubyBaby, m.baby_id) if m.baby_id else None
    rows=[]
    if m.status == "active":
        left=marriage_relation_left(m)
        if left == 0:
            lines += ["", "💞 برای رابطه، روی پیام همسرت ریپلای کن و فقط یکی از این‌ها را بنویس: حال / بوسه / بغل"]
        else:
            lines += ["", f"⏳ رابطه بعدی: {format_duration(left)}"]
        rows.append([InlineKeyboardButton("💰 انتقال روب‌پوینت به همسر", callback_data=f"marriage:transfer:{m.id}")])
        rows.append([InlineKeyboardButton("بوس همسر💋", callback_data=f"marriage:kiss:{m.id}")])
        if baby:
            rows.append([InlineKeyboardButton("🍼 نینی روبی", callback_data=f"marriage:babyview:{m.id}")])
        if m.pregnancy_started_at and m.pregnancy_decision == "pending" and not m.baby_id:
            rows.append([InlineKeyboardButton("☠️ سقط نینی روباه", callback_data=f"marriage:abort:{m.id}"), InlineKeyboardButton("🧜🏻‍♀️ ادامه بارداری", callback_data=f"marriage:continue:{m.id}")])
        if m.accepted_at and (now_utc()-aware(m.accepted_at)).total_seconds() >= MARRIAGE_DIVORCE_WAIT_HOURS*3600:
            rows.append([InlineKeyboardButton("💔 طلاق", callback_data=f"marriage:divorce:{m.id}")])
    return "\n".join(lines), InlineKeyboardMarkup(rows) if rows else None

def marriage_single_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("خواستگاری با کادو🎁", callback_data="marriage:start:0:gift"), InlineKeyboardButton("خواستگاری با دسته گل💐", callback_data="marriage:start:0:bouquet")],
        [InlineKeyboardButton("خواستگاری با حلقه💍", callback_data="marriage:start:0:ring"), InlineKeyboardButton("خواستگاری با شکلات🍫", callback_data="marriage:start:0:chocolate")]
    ])

async def marriage_send_panel(message, text, kb):
    """پنل اصلی ازدواج را همراه تصویر ثابت ارسال می‌کند."""
    if os.path.exists(MARRIAGE_PANEL_IMAGE):
        try:
            with open(MARRIAGE_PANEL_IMAGE, 'rb') as fh:
                return await message.reply_photo(photo=fh, caption=text, reply_markup=kb, **reply_kwargs(message))
        except Exception as e:
            logger.warning("marriage panel image send failed: %s", e)
    return await message.reply_text(text, reply_markup=kb, **reply_kwargs(message))

async def baby_send_panel(message, text, kb):
    """پنل «نینی روبی» را با عکس مخصوص نینی می‌فرستد، نه عکس ازدواج زوج."""
    if os.path.exists(BABY_PANEL_IMAGE):
        try:
            with open(BABY_PANEL_IMAGE, 'rb') as fh:
                return await message.reply_photo(photo=fh, caption=text, reply_markup=kb, **reply_kwargs(message))
        except Exception as e:
            logger.warning("baby panel image send failed: %s", e)
    return await message.reply_text(text, reply_markup=kb, **reply_kwargs(message))

async def marriage_edit_panel(q, text, kb):
    """پنل ازدواج را بدون از بین بردن عکس اولیه به‌روزرسانی می‌کند."""
    try:
        if getattr(q.message, 'photo', None):
            return await q.message.edit_caption(caption=text, reply_markup=kb)
        return await q.message.edit_text(text, reply_markup=kb)
    except BadRequest as e:
        if 'not modified' in str(e).lower():
            return
        try:
            return await q.message.edit_text(text, reply_markup=kb)
        except Exception:
            logger.warning("marriage panel edit failed: %s", e)

async def marriage_command(update, context):
    if not await require_membership(update, context): return
    if update.effective_user is None: return
    session=get_session()
    try:
        user=get_or_create_user(session, update.effective_user)
        if int(user.level or 1) < MARRIAGE_UNLOCK_LEVEL:
            await update.message.reply_text("🔒 ازدواج روبی از سطح ۳ باز می‌شود.", **reply_kwargs(update.message)); return
        # مرحله‌های نیمه‌کاره‌ی قبلی پاک می‌شوند تا جلوی ریپلای حال/بوسه/بغل را نگیرند.
        for _k in ('marriage_proposal','marriage_proposal_confirm','marriage_transfer_mid','marriage_transfer_confirm','baby_name_mid'):
            context.user_data.pop(_k,None)
        # درخواست‌های منقضی بسته می‌شوند و هدیه‌شان به خواستگار برمی‌گردد.
        expired=marriage_expire_pending(session)
        text,kb=marriage_panel(session,user)
    finally: session.close()
    for _mid,_emoji,_returned in expired:
        try: await context.bot.send_message(_mid, f"⏰ خانم به درخواست ازدواجت جواب نداد و مهلت تمام شد.\n🎁 هدیه {_emoji} به انبار شکلکت برگشت.")
        except Exception: pass
    if kb is None and "مجرد" in text: kb=marriage_single_keyboard()
    await marriage_send_panel(update.message, text, kb)

async def marriage_callback(update, context):
    q=update.callback_query; parts=(q.data or '').split(':')
    if len(parts)<2: return
    action=parts[1]; uid=q.from_user.id
    async def _edit(text, reply_markup=None, **_kw):
        # پنل ازدواج عکس دارد؛ edit_text روی پیام عکس‌دار خطا می‌دهد و دکمه‌ها «هیچ کاری نمی‌کنند».
        # پس همه‌ی ویرایش‌ها از marriage_edit_panel می‌گذرند (هم عکس‌دار هم متنی).
        return await marriage_edit_panel(q, text, reply_markup)
    session=get_session()
    try:
        user=get_or_create_user(session,q.from_user)
        if action in ('courtprison','courtFine','courtLock'):
            if len(parts) < 4:
                return await q.answer('پنل نامعتبر است.', show_alert=True)
            target_id, chat_id = int(parts[2]), int(parts[3])
            if q.message.chat_id != chat_id or q.message.chat.type not in ('group','supergroup'):
                return await q.answer('این پنل فقط در گپ اصلی معتبر است.', show_alert=True)
            row = session.get(GroupChat, chat_id)
            if not row or not mayor_is_current(row, uid):
                return await q.answer('⛔ فقط شهردار همین گپ اجازه تصمیم دارد.', show_alert=True)
            target = session.get(User, target_id)
            if not target:
                return await q.answer('کاربر پیدا نشد.', show_alert=True)
            now = now_utc()
            if action == 'courtprison':
                target.jail_until = now + timedelta(minutes=15)
                target.jail_reason = 'تصمیم شهردار شهر روبی'
                target.jail_arrested_at = now
                target.jail_fine = int(target.jail_fine or 0)
                session.commit()
                await q.answer('⛓️ حبس ۱۵ دقیقه‌ای اعمال شد.')
                await _edit(f'⛓️ حکم شهردار اجرا شد.\n{user_mention(target)} به مدت ۱۵ دقیقه وارد زندان روبی شد.')
                return
            if action == 'courtFine':
                fine = 20_000
                available = max(0, int(target.fox_points or 0))
                paid = min(available, fine)
                target.fox_points = available - paid
                row.city_treasury = int(row.city_treasury or 0) + paid
                session.commit()
                await q.answer(f'💴 جریمه اعمال شد؛ {paid:,} به خزانه شهر رفت.', show_alert=True)
                await _edit(f'💴 حکم جریمه اجرا شد.\nکاربر: {user_mention(target)}\nجریمه: ۲۰٬۰۰۰ روب‌پوینت\nپرداخت‌شده از موجودی: {paid:,}\nبه خزانه شهر روبی منتقل شد: {paid:,}\n\nاگر موجودی کمتر از جریمه باشد، کسر فقط تا موجودی فعلی انجام می‌شود.')
                return
            target.marriage_lock_until = now + timedelta(hours=24)
            session.commit()
            await q.answer('🚫 محرومیت ۲۴ ساعته از ازدواج اعمال شد.')
            await _edit(f'🚫 حکم شهردار اجرا شد.\n{user_mention(target)} تا ۲۴ ساعت اجازه خواستگاری یا ازدواج ندارد.')
            return
        if int(user.level or 1) < MARRIAGE_UNLOCK_LEVEL:
            return await q.answer("🔒 ازدواج روبی از سطح ۳ باز می‌شود.",show_alert=True)
        if action in ('start','gift'):
            gift_key=parts[3] if len(parts)>3 else None
            if gift_key not in MARRIAGE_GIFTS: return await q.answer("گزینه نامعتبر است.",show_alert=True)
            if active_marriage(session,uid): return await q.answer("💍 تو همین حالا متاهلی.",show_alert=True)
            if pending_marriage_for(session,uid): return await q.answer("⏳ یک درخواست ازدواج در انتظار پاسخ است.",show_alert=True)
            item=marriage_gift_item(session,uid,gift_key)
            if not item:
                price=MARRIAGE_GIFT_PRICES[gift_key]
                emoji,label=MARRIAGE_GIFTS[gift_key]
                await q.answer()
                await _edit(f"💕 فروشگاه هدیه خواستگاری\n\n{emoji} {label}\n💰 قیمت: {price:,} روب‌پوینت\n🪙 موجودی تو: {int(user.fox_points or 0):,}\n\nخرید این هدیه را تأیید می‌کنی؟", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ خرید و ادامه',callback_data=f'marriage:buy:{gift_key}'),InlineKeyboardButton('❌ لغو',callback_data='marriage:cancel:0:x')]]))
                return
            context.user_data['marriage_proposal']={'gift_key':gift_key,'emoji':item.emoji}
            await q.answer()
            await _edit("💕 ازدواج روبی 💍\n\n🔺 خواستگاری روبی | انتخاب همدم زندگی\n\n❗️ روی پیام کاربر موردنظر ریپلای کن و دستور «ازدواج» را بفرست؛ یا آیدی عددی/@شناسه را در همین مرحله وارد کن.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('❌ لغو',callback_data='marriage:cancel:0:x')]]))
            return
        if action=='buy':
            gift_key=parts[2] if len(parts)>2 else ''
            if gift_key not in MARRIAGE_GIFTS: return await q.answer('هدیه نامعتبر است.',show_alert=True)
            if active_marriage(session,uid) or pending_marriage_for(session,uid): return await q.answer('در حال حاضر امکان خواستگاری نداری.',show_alert=True)
            price=MARRIAGE_GIFT_PRICES[gift_key]
            if int(user.fox_points or 0)<price: return await q.answer(f'روب‌پوینت کافی نیست؛ قیمت {price:,} است.',show_alert=True)
            emoji,label=MARRIAGE_GIFTS[gift_key]
            cat,item_key=marriage_gift_catalog(emoji)
            if not item_key:
                cat,item_key='marriage',gift_key
            user.fox_points-=price
            session.add(RubyEmojiItem(owner_id=uid,item_key=item_key,emoji=emoji,category=cat))
            session.commit()
            context.user_data['marriage_proposal']={'gift_key':gift_key,'emoji':emoji}
            await q.answer('✅ خرید انجام شد؛ حالا خواستگاری را ادامه بده.',show_alert=True)
            await _edit(f"💕 هدیه خریداری شد!\n\n🎁 {emoji} {label}\n💰 پرداخت‌شده: {price:,} روب‌پوینت\n🪙 موجودی: {int(user.fox_points or 0):,}\n\nبرای خواستگاری، روی پیام کاربر موردنظر ریپلای کن و «ازدواج» بنویس یا آیدی عددی/@شناسه را بفرست.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('❌ لغو',callback_data='marriage:cancel:0:x')]]))
            return
        if action=='cancel':
            context.user_data.pop('marriage_proposal',None); await q.answer('لغو شد.');
            text,kb=marriage_panel(session,user); await marriage_edit_panel(q,text,marriage_single_keyboard()); return
        if action=='proposalconfirm':
            mid=int(parts[2]); gift_key=parts[3] if len(parts)>3 else None
            data=context.user_data.get('marriage_proposal_confirm') or {}
            if mid != 0 or data.get('gift_key')!=gift_key: return await q.answer('درخواست منقضی شده.',show_alert=True)
            female_id=int(data.get('female_id',0)); male=get_or_create_user(session,q.from_user); female=session.get(User,female_id)
            if not female or int(female.level or 1)<MARRIAGE_UNLOCK_LEVEL:
                return await q.answer('❌ شرایط ازدواج دیگر برقرار نیست.',show_alert=True)
            if active_marriage(session,male.telegram_id) or active_marriage(session,female.telegram_id) or pending_marriage_for(session,male.telegram_id) or pending_marriage_for(session,female.telegram_id):
                return await q.answer('❌ یکی از دو نفر دیگر شرایط ازدواج ندارد.',show_alert=True)
            if getattr(female,'marriage_lock_until',None) and not admin_only(int(female.telegram_id)) and now_utc()<aware(female.marriage_lock_until): return await q.answer('⏳ این کاربر فعلاً از ازدواج دوباره محروم است.',show_alert=True)
            item=marriage_gift_item(session,male.telegram_id,gift_key)
            if not item: return await q.answer('❌ هدیه در انبارت نیست.',show_alert=True)
            m=RubyMarriage(male_id=male.telegram_id,female_id=female.telegram_id,gift_item_key=gift_key,gift_emoji=item.emoji,status='pending',expires_at=now_utc()+timedelta(hours=MARRIAGE_PROPOSAL_HOURS))
            # هدیه تا پاسخ خانم از انبار خواستگار نگه داشته می‌شود؛ رد/انقضا = برگشت، قبول = تحویل.
            session.add(m); session.delete(item); session.commit(); context.user_data.pop('marriage_proposal_confirm',None); context.user_data.pop('marriage_proposal',None)
            await q.answer('💌 درخواست ارسال شد!')
            _prop_text=f"💕 ازدواج روبی 💍\n\n{user_mention(male)} با {m.gift_emoji} از تو خواستگاری کرده است!\n⏳ ۱۲ ساعت فرصت داری.\n\nقبول می‌کنی؟"
            _prop_kb=InlineKeyboardMarkup([[InlineKeyboardButton('💍 قبول',callback_data=f'marriage:accept:{m.id}'),InlineKeyboardButton('❌ رد',callback_data=f'marriage:reject:{m.id}')]])
            _sent=False
            try:
                await context.bot.send_message(female.telegram_id,_prop_text,reply_markup=_prop_kb); _sent=True
            except Exception:
                _gcid=data.get('chat_id')
                if _gcid:
                    try:
                        await context.bot.send_message(_gcid,_prop_text,reply_markup=_prop_kb,reply_to_message_id=data.get('reply_to')); _sent=True
                    except Exception:
                        try: await context.bot.send_message(_gcid,_prop_text,reply_markup=_prop_kb); _sent=True
                        except Exception: _sent=False
            if not _sent:
                marriage_close_pending(session,m); session.commit(); await _edit(f'❌ نتوانستم درخواست را به پیوی او بفرستم؛ او باید ربات را استارت کرده باشد.\n🎁 هدیه {m.gift_emoji} به انبارت برگشت.'); return
            await _edit(f"💌 درخواست خواستگاری برای {user_mention(female)} ارسال شد.\n⏳ او ۱۲ ساعت برای پاسخ فرصت دارد.\n🎁 هدیه {m.gift_emoji} تا جواب او نگه داشته می‌شود؛ اگر رد کند یا جواب ندهد به انبارت برمی‌گردد.")
            return
        if action=='accept':
            mid=int(parts[2]); m=session.get(RubyMarriage,mid)
            if not m or m.status!='pending' or m.female_id!=uid: return await q.answer('این درخواست دیگر معتبر نیست.',show_alert=True)
            if m.expires_at and now_utc()>aware(m.expires_at): marriage_close_pending(session,m); session.commit(); return await q.answer('⏰ مهلت درخواست تمام شده.',show_alert=True)
            if active_marriage(session,uid): return await q.answer('💍 تو متاهلی.',show_alert=True)
            male=session.get(User,m.male_id); female=session.get(User,m.female_id)
            if not male or not female: marriage_close_pending(session,m); session.commit(); return await q.answer('❌ این درخواست دیگر معتبر نیست.',show_alert=True)
            # تأیید دوم برای قبول
            context.user_data['marriage_accept_confirm']=mid
            await q.answer(); await _edit(f"💕 ازدواج روبی 💍\n\nدرخواست {user_mention(male)} با هدیه {m.gift_emoji} برای توست.\n\n❓ قبول این ازدواج را تأیید می‌کنی؟", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ بله، ازدواج کنیم',callback_data=f'marriage:acceptyes:{mid}'),InlineKeyboardButton('❌ خیر',callback_data=f'marriage:reject:{mid}')]])); return
        if action=='acceptyes':
            mid=int(parts[2]); m=session.get(RubyMarriage,mid)
            if not m or m.status!='pending' or m.female_id!=uid: return await q.answer('درخواست پیدا نشد.',show_alert=True)
            if m.expires_at and now_utc()>aware(m.expires_at): marriage_close_pending(session,m); session.commit(); return await q.answer('⏰ مهلت درخواست تمام شده.',show_alert=True)
            if active_marriage(session,uid) or active_marriage(session,m.male_id): return await q.answer('یکی از دو نفر متاهل شده است.',show_alert=True)
            male=session.get(User,m.male_id); female=session.get(User,m.female_id)
            # هدیه از موقع خواستگاری نگه داشته شده؛ فقط درخواست‌های قدیمی ممکن است هنوز آن را در انبار داشته باشند.
            item=marriage_gift_item(session,m.male_id,m.gift_item_key)
            s2=now_utc(); m.status='active'; m.accepted_at=s2; m.last_relation_at=None
            if item: session.delete(item)
            session.commit()
            context.user_data.pop('marriage_accept_confirm',None)
            try: await context.bot.send_message(male.telegram_id,f"💕 ازدواج روبی 💍\n\nبا {user_mention(female)} ازدواج کردی!\n💝 هدیه ازدواج: {m.gift_emoji}")
            except Exception: pass
            await q.answer('💍 ازدواج با موفقیت انجام شد!'); text,kb=marriage_panel(session,female); await marriage_edit_panel(q,text,kb); return
        if action=='reject':
            mid=int(parts[2]); m=session.get(RubyMarriage,mid)
            if not m or m.status!='pending' or m.female_id!=uid: return await q.answer('درخواست پیدا نشد.',show_alert=True)
            male_id=m.male_id; gift_emoji=m.gift_emoji
            marriage_close_pending(session,m); session.commit()
            try: await context.bot.send_message(male_id,f'❌ درخواست ازدواجت رد شد.\n🎁 هدیه {gift_emoji} به انبار شکلکت برگشت.')
            except Exception: pass
            await q.answer('درخواست رد شد.'); await _edit('❌ درخواست ازدواج رد شد.'); return
        if len(parts)>=3: mid=int(parts[2])
        else: return await q.answer()
        m=session.get(RubyMarriage,mid)
        if not m or m.status!='active' or not marriage_is_member(m,uid): return await q.answer('این ازدواج دیگر فعال نیست.',show_alert=True)
        if action=='noop': return await q.answer(f'❄️ {format_duration(marriage_relation_left(m))} تا رابطه بعدی.',show_alert=True)
        if action=='kiss':
            msg,_err,spouse=await marriage_do_action(session,context,user,m,'بوسه')
            if _err: return await q.answer(_err,show_alert=True)
            await q.answer('💋')
            try: await q.message.reply_text(msg, reply_to_message_id=q.message.message_id)
            except Exception:
                try: await context.bot.send_message(q.message.chat_id,msg)
                except Exception: pass
            try:
                if spouse and int(spouse.telegram_id)!=int(q.message.chat_id): await context.bot.send_message(spouse.telegram_id,msg)
            except Exception: pass
            text2,kb2=marriage_panel(session,user); await marriage_edit_panel(q,text2,kb2); return
        if action=='transfer':
            context.user_data['marriage_transfer_mid']=mid
            context.user_data['marriage_transfer_panel_ref']=(q.message.chat_id,q.message.message_id)
            await q.answer()
            transfer_text=("💕 ازدواج روبی 💍\n\n"
                           "💰 انتقال روب‌پوینت به همسر\n\n"
                           "مقدار روب‌پوینتی که می‌خواهی برای همسرت بفرستی را فقط به عدد بفرست.\n"
                           "مثال: 50000\n\n"
                           "💞 این مرحله داخل همین پنل ازدواج انجام می‌شود.")
            await marriage_edit_panel(q,transfer_text,InlineKeyboardMarkup([[InlineKeyboardButton('❌ لغو', callback_data=f'marriage:back:{mid}:x')]]))
            return
        if action=='transferyes':
            data=context.user_data.get('marriage_transfer_confirm') or {}
            if int(data.get('mid',-1)) != mid: return await q.answer('این تأیید منقضی شده.',show_alert=True)
            amount=int(data.get('amount',0))
            if amount<=0 or int(user.fox_points or 0)<amount: return await q.answer('❌ موجودی روب‌پوینت کافی نیست.',show_alert=True)
            spouse=session.get(User,marriage_spouse_id(m,uid))
            if not spouse: return await q.answer('❌ همسر پیدا نشد.',show_alert=True)
            user.fox_points-=amount; spouse.fox_points=int(spouse.fox_points or 0)+amount; session.commit()
            context.user_data.pop('marriage_transfer_confirm',None); context.user_data.pop('marriage_transfer_mid',None); context.user_data.pop('marriage_transfer_panel_ref',None)
            try: await context.bot.send_message(spouse.telegram_id, f'💰 همسر روبی‌ات {user_mention(user)} برایت {amount:,} روب‌پوینت فرستاد.\n🪙 موجودی جدید: {int(spouse.fox_points or 0):,}')
            except Exception: pass
            await q.answer(f'✅ {amount:,} روب‌پوینت برای همسرت ارسال شد.')
            text2,kb2=marriage_panel(session,user); await marriage_edit_panel(q,text2,kb2); return
        if action=='action':
            return await q.answer('💞 برای انجام رابطه، روی پیام همسرت ریپلای کن و حال / بوسه / بغل را بنویس.',show_alert=True)
        if action=='actionyes':
            return await q.answer('💞 برای انجام رابطه، روی پیام همسرت ریپلای کن و حال / بوسه / بغل را بنویس.',show_alert=True)
        if action=='actionlegacy':
            kind=parts[3] if len(parts)>3 else ''
            left=marriage_relation_left(m)
            if left: return await q.answer(f'⏳ {format_duration(left)} مانده.',show_alert=True)
            spouse=session.get(User,marriage_spouse_id(m,uid)); actor=session.get(User,uid)
            m.relation=int(m.relation or 0)+1; m.last_relation_at=now_utc()
            if m.relation>=PREGNANCY_RELATION and not m.pregnancy_started_at and not m.baby_id:
                m.pregnancy_started_at=now_utc(); m.pregnancy_gender=random.choice(['male','female']); m.pregnancy_decision='pending'
            if m.relation>=BIRTH_RELATION and m.pregnancy_started_at and m.pregnancy_decision=='continue' and not m.baby_id:
                baby=RubyBaby(marriage_id=m.id,name='نینی روباه',gender=m.pregnancy_gender or random.choice(['male','female']),level=1,belly=1,belly_capacity=1,points=0,last_hunger_at=now_utc(),last_production_at=now_utc()); session.add(baby); session.flush(); m.baby_id=baby.id
            just_reborn=False
            # بعد از سقط قبلی: با ۳۰ تا حال/بوسه/بغل جدید، یک نینی روباه تازه مستقیم ساخته می‌شود.
            if m.pregnancy_decision=='aborted' and not m.baby_id:
                m.post_abort_actions=int(m.post_abort_actions or 0)+1
                if m.post_abort_actions>=POST_ABORT_BIRTH_ACTIONS:
                    m.post_abort_actions=0
                    m.pregnancy_gender=random.choice(['male','female'])
                    m.pregnancy_decision='continue'
                    m.pregnancy_started_at=now_utc()
                    baby=RubyBaby(marriage_id=m.id,name='نینی روباه',gender=m.pregnancy_gender,level=1,belly=1,belly_capacity=1,points=0,last_hunger_at=now_utc(),last_production_at=now_utc()); session.add(baby); session.flush(); m.baby_id=baby.id; just_reborn=True
            session.commit()
            target_word='خانومیش' if actor.fox_gender=='male' else 'شوشوییش'
            msg=random.choice(MARRIAGE_TEMPLATES[kind]).format(actor=user_mention(actor),target_word=target_word)
            if m.relation==PREGNANCY_RELATION:
                msg += f"\n\n🤰 {user_mention(spouse)}، شما از روباه {user_mention(actor)} باردار هستید!\n🍼 جنسیت نینی روباه: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}"
                try:
                    await context.bot.send_message(m.female_id, f"🤰 شما از روباه {user_mention(session.get(User,m.male_id))} باردار هستید!\n🍼 جنسیت نینی روباه: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}\n\nبرای تصمیم‌گیری وارد «ازدواج روبی» شو.")
                except Exception: pass
            if just_reborn:
                msg += f"\n\n🎉 نینی روباه جدیدتون متولد شد! 🍼\n⚧ جنسیت: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}"
                for _uid in (m.male_id,m.female_id):
                    try: await context.bot.send_message(_uid, f"🎉 نینی روباه جدیدتون متولد شد!\n⚧ جنسیت: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}")
                    except Exception: pass
            if m.relation==BIRTH_RELATION and m.baby_id:
                msg += f"\n\n🎉 نینی روباه شما متولد شد! 🍼\n⚧ جنسیت: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}"
                for _uid in (m.male_id,m.female_id):
                    try: await context.bot.send_message(_uid, f"🎉 نینی روباه شما متولد شد!\n⚧ جنسیت: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}")
                    except Exception: pass
            # هر اقدام رابطه‌ای به‌صورت خصوصی به همسر هم اطلاع داده می‌شود.
            try:
                await context.bot.send_message(spouse.telegram_id, f"📩 اطلاعیه همسر روبی\n\n{msg}")
            except Exception:
                pass
            await q.answer(f'💞 رابطه به {m.relation} رسید!'); ptxt,pkb=marriage_panel(session,actor); await marriage_edit_panel(q,msg+"\n\n"+ptxt,pkb); return
        if action=='babyview':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby: return await q.answer('🍼 نینی روباه هنوز متولد نشده.',show_alert=True)
            text2,kb2=baby_panel_view(session,user,m,baby)
            await q.answer()
            await baby_send_panel(q.message,text2,kb2)
            return
        if action=='babyhome':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby: return await q.answer('نینی وجود ندارد.',show_alert=True)
            text2,kb2=baby_panel_view(session,user,m,baby)
            await q.answer(); await marriage_edit_panel(q,text2,kb2); return
        if action=='babymilk':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby: return await q.answer('نینی روباه هنوز متولد نشده.',show_alert=True)
            if uid != m.female_id: return await q.answer('⛔ فقط مادر نینی می‌تواند بهش شیر بدهد.',show_alert=True)
            remaining = seconds_left(baby.last_milk_at, BABY_MILK_COOLDOWN_SECONDS)
            if remaining: return await q.answer(f'🍼❄️ شیر داره گرم می‌شه: {format_duration(remaining)} دیگر.',show_alert=True)
            baby_settle(session,baby)
            cap=int(baby.belly_capacity or 1)
            baby.belly=cap
            baby.last_milk_at=now_utc()
            session.commit()
            await q.answer('🍼 نینی شیر خورد و سیر شد!'); text,kb=baby_panel_view(session,user,m,baby); await marriage_edit_panel(q,text,kb); return
        if action=='babyname':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby: return await q.answer('نینی وجود ندارد.',show_alert=True)
            context.user_data['baby_name_mid']=m.id
            await q.answer(); await _edit(f"✏️ اسم نینی روباه\n\nاسم فعلی: {baby.name}\nاسم جدید را بفرست.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('❌ لغو',callback_data=f'marriage:babyhome:{m.id}:x')]])); return
        if action=='babyupgrade':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby or baby.level>=BABY_MAX_LEVEL: return await q.answer('🏆 نینی در آخرین سطح است.',show_alert=True)
            spec=BABY_LEVELS[baby.level]
            await q.answer(); await _edit(f"⬆️ ارتقای نینی روباه\n\nسطح فعلی: {baby.level}\nسطح بعد: {baby.level+1}\n💰 هزینه: {spec['upgrade_cost']:,}\n📦 ظرفیت بعدی: {BABY_LEVELS[baby.level+1]['capacity']:,}\n⚡ تولید بعدی: {BABY_LEVELS[baby.level+1]['rate']} در ثانیه\n\nتأیید می‌کنی؟",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ تأیید ارتقا',callback_data=f'marriage:babyupgradeyes:{m.id}'),InlineKeyboardButton('❌ خیر',callback_data=f'marriage:babyhome:{m.id}:x')]])); return
        if action=='babyupgradeyes':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby or baby.level>=BABY_MAX_LEVEL: return await q.answer('آخرین سطح است.',show_alert=True)
            spec=BABY_LEVELS[baby.level];
            # هزینه از هر دو والد مشترکاً گرفته نمی‌شود؛ والد اجراکننده پرداخت می‌کند.
            if int(user.fox_points or 0)<spec['upgrade_cost']: return await q.answer(f"❌ {spec['upgrade_cost']:,} روب‌پوینت لازم داری.",show_alert=True)
            user.fox_points-=spec['upgrade_cost']; baby.level+=1; baby.belly_capacity=baby.level; baby.belly=min(baby.belly,baby.belly_capacity); session.commit()
            await q.answer('🎉 نینی ارتقا پیدا کرد!'); text,kb=baby_panel_view(session,user,m,baby); await marriage_edit_panel(q,text,kb); return
        if action=='babycollect':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby: return await q.answer('نینی وجود ندارد.',show_alert=True)
            baby_settle(session,baby); amount=int(baby.points or 0)
            if amount<=0: return await q.answer('💰 فعلاً چیزی برای برداشت نیست.',show_alert=True)
            context.user_data['baby_collect_confirm']=m.id
            await q.answer(); await _edit(f'💰 برداشت نینی روباه\n\nمجموع قابل تقسیم: {amount:,} روب‌پوینت\nسهم هر والد تقریباً نصف است.\n\nتأیید می‌کنی؟',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ برداشت و تقسیم',callback_data=f'marriage:collectyes:{m.id}'),InlineKeyboardButton('❌ خیر',callback_data=f'marriage:babyhome:{m.id}:x')]])); return
        if action=='collectyes':
            baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
            if not baby or context.user_data.get('baby_collect_confirm')!=m.id: return await q.answer('این برداشت منقضی شده.',show_alert=True)
            context.user_data.pop('baby_collect_confirm',None); baby_settle(session,baby); amount=int(baby.points or 0)
            if amount<=0: return await q.answer('💰 فعلاً چیزی برای برداشت نیست.',show_alert=True)
            half=amount//2; other_amount=amount-half; user.fox_points=int(user.fox_points or 0)+half
            spouse=session.get(User,marriage_spouse_id(m,uid));
            if spouse: spouse.fox_points=int(spouse.fox_points or 0)+other_amount
            baby.points=0; baby.last_production_at=now_utc(); session.commit()
            try: await context.bot.send_message(spouse.telegram_id,f"🍼 برداشت نینی روباه انجام شد و سهم تو +{other_amount:,} روب‌پوینت شد.") if spouse else None
            except Exception: pass
            await q.answer(f'💰 سهم تو: +{half:,} روب‌پوینت'); text,kb=baby_panel_view(session,user,m,baby); await marriage_edit_panel(q,text,kb); return
        if action=='back':
            context.user_data.pop('marriage_transfer_mid',None); context.user_data.pop('marriage_transfer_confirm',None); context.user_data.pop('marriage_transfer_panel_ref',None)
            text,kb=marriage_panel(session,user); await q.answer(); await marriage_edit_panel(q,text,kb); return
        if action=='continue' or action=='abort':
            if uid != m.female_id: return await q.answer('⛔ فقط روباه زن می‌تواند درباره بارداری تصمیم بگیرد.',show_alert=True)
            if m.pregnancy_decision!='pending': return await q.answer('برای این بارداری تصمیم قبلاً ثبت شده.',show_alert=True)
            if action=='abort':
                # فقط زن می‌تواند سقط کند و باید معجون داشته باشد.
                if uid != m.female_id: return await q.answer('⛔ فقط روباه زن می‌تواند این تصمیم را بگیرد.',show_alert=True)
                potion=session.query(CityMarketItem).filter(CityMarketItem.item_key=='potion').filter(CityMarketItem.chat_id != 0).first()
                if int(user.potion_count or 0) <= 0:
                    return await q.answer('❌ برای سقط باید از قبل معجون 🥣 داشته باشی.',show_alert=True)
                context.user_data['marriage_abort_confirm']=mid
                return await _edit('☠️ سقط نینی روباه\n\nاین تصمیم برگشت‌پذیر نیست. تأیید می‌کنی؟',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('☠️ بله، سقط شود',callback_data=f'marriage:abortyes:{mid}'),InlineKeyboardButton('❌ خیر',callback_data=f'marriage:noop:{mid}')]]))
            context.user_data['marriage_continue_confirm']=mid
            return await _edit('🧜🏻‍♀️ ادامه بارداری\n\nتأیید می‌کنی بارداری ادامه پیدا کند؟',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('✅ بله',callback_data=f'marriage:continueyes:{mid}'),InlineKeyboardButton('❌ خیر',callback_data=f'marriage:noop:{mid}')]]))
        if action in ('continueyes','abortyes'):
            if action=='abortyes':
                if uid!=m.female_id or int(user.potion_count or 0)<=0: return await q.answer('❌ معجون کافی نیست.',show_alert=True)
                user.potion_count -= 1; m.pregnancy_decision='aborted'; m.post_abort_actions=0; session.commit(); await q.answer('سقط انجام شد.');
                try:
                    await context.bot.send_message(m.male_id, f"☠️ خبر بد!\n\n{user_mention(user)} بارداری نینی روباه‌تون رو سقط کرد.")
                except Exception:
                    pass
            else:
                m.pregnancy_decision='continue'; session.commit(); await q.answer('بارداری ادامه پیدا می‌کند.')
            text,kb=marriage_panel(session,user); await marriage_edit_panel(q,text,kb); return
        if action=='cheatdivorce':
            male=session.get(User,m.male_id); female=session.get(User,m.female_id)
            if m.baby_id:
                baby=session.get(RubyBaby,m.baby_id)
                if baby: session.delete(baby)
            for u in (male,female):
                if u and not admin_only(int(u.telegram_id)):
                    u.marriage_lock_until=now_utc()+timedelta(hours=MARRIAGE_REJOIN_LOCK_HOURS)
            m.status='divorced'; m.divorced_at=now_utc(); session.commit()
            for uid2 in (m.male_id,m.female_id):
                try: await context.bot.send_message(uid2,'💔 ازدواج روبی شما به‌خاطر خیانت پایان یافت.\n⏳ تا ۱۴ ساعت امکان ازدواج دوباره نداری.')
                except Exception: pass
            await q.answer('💔 طلاق ثبت شد.'); await _edit('💔 به‌خاطر خیانت طلاق گرفتی. متاسفیم برات 😢'); return
        if action=='cheatignore':
            await q.answer('باشه 😌'); await _edit('😌 بیخیال شدی؛ ازدواجت همچنان برقراره.'); return
        if action=='divorce':
            if not m.accepted_at or (now_utc()-aware(m.accepted_at)).total_seconds()<MARRIAGE_DIVORCE_WAIT_HOURS*3600: return await q.answer('⏳ تا ۲۴ ساعت از ازدواج نگذشته؛ طلاق ممکن نیست.',show_alert=True)
            context.user_data['marriage_divorce_confirm']=mid
            await q.answer(); await _edit('💔 طلاق\n\nطلاق باعث مجرد شدن هر دو نفر می‌شود و رایگان است؛ تا ۱۴ ساعت امکان ازدواج دوباره نخواهید داشت. اگر نینی داشته باشید، نینی هم حذف می‌شود.\n\nتأیید می‌کنی؟',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('💔 بله، طلاق',callback_data=f'marriage:divorceyes:{mid}'),InlineKeyboardButton('❌ خیر',callback_data=f'marriage:noop:{mid}')]])); return
        if action=='divorceyes':
            if not m.accepted_at or (now_utc()-aware(m.accepted_at)).total_seconds()<MARRIAGE_DIVORCE_WAIT_HOURS*3600: return await q.answer('هنوز ۲۴ ساعت کامل نشده.',show_alert=True)
            male=session.get(User,m.male_id); female=session.get(User,m.female_id)
            if m.baby_id:
                baby=session.get(RubyBaby,m.baby_id)
                if baby: session.delete(baby)
            for u in (male,female):
                if u and not admin_only(int(u.telegram_id)):
                    u.marriage_lock_until=now_utc()+timedelta(hours=MARRIAGE_REJOIN_LOCK_HOURS)
            m.status='divorced'; m.divorced_at=now_utc(); session.commit()
            for uid2 in (m.male_id,m.female_id):
                try: await context.bot.send_message(uid2,'💔 ازدواج روبی شما پایان یافت.\n⏳ تا ۱۴ ساعت امکان ازدواج دوباره نداری.')
                except Exception: pass
            await q.answer('💔 طلاق ثبت شد.'); await _edit('💔 طلاق ثبت شد؛ طلاق رایگان بود و هر دو نفر مجرد شدید.'); return
    finally:
        session.close()

async def marriage_do_action(session, context, user, m, text):
    """حال/بوسه/بغل را اعمال می‌کند؛ (msg, error, spouse) برمی‌گرداند. هم برای ریپلای متنی و هم دکمه‌ی بوس همسر."""
    spouse_id=marriage_spouse_id(m,user.telegram_id)
    left=marriage_relation_left(m)
    if left: return None, f'⏳ رابطه بعدی {format_duration(left)} دیگر.', None
    spouse=session.get(User,spouse_id)
    actor=user
    # فقط همان لحظه‌ای که بارداری/تولد واقعاً اتفاق می‌افتد پیام مخصوصش نمایش داده می‌شود؛
    # بعد از تولد، رابطه روی ۵۰ می‌ماند و این‌طوری همان پیام دوباره و دوباره تکرار نمی‌شود.
    just_pregnant=False; just_born=False
    m.relation=int(m.relation or 0)+1
    m.last_relation_at=now_utc()
    if m.relation>=PREGNANCY_RELATION and not m.pregnancy_started_at and not m.baby_id:
        m.pregnancy_started_at=now_utc(); m.pregnancy_gender=random.choice(['male','female']); m.pregnancy_decision='pending'; just_pregnant=True
    if m.relation>=BIRTH_RELATION and m.pregnancy_started_at and m.pregnancy_decision=='continue' and not m.baby_id:
        baby=RubyBaby(marriage_id=m.id,name='نینی روباه',gender=m.pregnancy_gender or random.choice(['male','female']),level=1,belly=1,belly_capacity=1,points=0,last_hunger_at=now_utc(),last_production_at=now_utc()); session.add(baby); session.flush(); m.baby_id=baby.id; just_born=True
    # بعد از سقط قبلی: با ۳۰ تا حال/بوسه/بغل جدید، یک نینی روباه تازه مستقیم ساخته می‌شود.
    if m.pregnancy_decision=='aborted' and not m.baby_id:
        m.post_abort_actions=int(m.post_abort_actions or 0)+1
        if m.post_abort_actions>=POST_ABORT_BIRTH_ACTIONS:
            m.post_abort_actions=0
            m.pregnancy_gender=random.choice(['male','female'])
            m.pregnancy_decision='continue'
            m.pregnancy_started_at=now_utc()
            baby=RubyBaby(marriage_id=m.id,name='نینی روباه',gender=m.pregnancy_gender,level=1,belly=1,belly_capacity=1,points=0,last_hunger_at=now_utc(),last_production_at=now_utc()); session.add(baby); session.flush(); m.baby_id=baby.id; just_born=True
    session.commit()
    target_word='خانومیش' if actor.fox_gender=='male' else 'شوشوییش'
    msg=random.choice(MARRIAGE_TEMPLATES[text]).format(actor=user_mention(actor),target_word=target_word)
    msg += f"\n\n💞 میزان رابطه: {int(m.relation)}"
    if just_pregnant:
        msg += f"\n\n🤰 {user_mention(spouse)}، شما از روباه {user_mention(actor)} باردار هستید!\n🍼 جنسیت نینی روباه: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}"
        try:
            await context.bot.send_message(m.female_id, f"🤰 شما از روباه {user_mention(session.get(User,m.male_id))} باردار هستید!\n🍼 جنسیت نینی روباه: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}\n\nبرای تصمیم‌گیری وارد «ازدواج روبی» شو.")
        except Exception: pass
    if just_born:
        msg += f"\n\n🎉 نینی روباه شما متولد شد! 🍼\n⚧ جنسیت: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}"
        for _uid in (m.male_id,m.female_id):
            try: await context.bot.send_message(_uid, f"🎉 نینی روباه شما متولد شد!\n⚧ جنسیت: {'پسر 👦🏻' if m.pregnancy_gender=='male' else 'دختر 👧🏻'}")
            except Exception: pass
    return msg, None, spouse

async def handle_marriage_text(update, context):
    if not update.message or not update.message.text: return False
    text=update.message.text.strip()
    # ریپلای «حال/بوسه/بغل» در گروه نباید به خاطر مرحله‌ی نیمه‌کاره‌ی قبلی (خواستگاری، انتقال، تغییر اسم نینی)
    # نادیده گرفته شود؛ آن مرحله‌ها فقط برای متن‌های عادی‌اند.
    is_group_action = (text in MARRIAGE_ACTIONS and update.effective_chat is not None
                       and update.effective_chat.type in ('group','supergroup'))
    # پاسخ به مرحله تغییر نام نینی
    name_mid=context.user_data.get('baby_name_mid')
    if name_mid and not is_group_action:
        if text.startswith('/'):
            return False
        session=get_session()
        try:
            m=session.get(RubyMarriage,int(name_mid)); user=session.get(User,update.effective_user.id); baby=session.get(RubyBaby,m.baby_id) if m and m.baby_id else None
            if not m or not user or not marriage_is_member(m,user.telegram_id) or not baby: return True
            clean=' '.join(text.split())[:20]
            if len(clean)<2: await update.message.reply_text('❌ اسم حداقل ۲ کاراکتر باشد.'); return True
            baby.name=clean; session.commit(); context.user_data.pop('baby_name_mid',None); text2,kb=baby_panel_view(session,user,m,baby); await baby_send_panel(update.message,'✅ اسم نینی تغییر کرد.\n\n'+text2,kb); return True
        finally: session.close()
    # پاسخ به مرحله انتخاب خواستگار
    prop=context.user_data.get('marriage_proposal')
    if prop and not is_group_action:
        if text.startswith('/') or text in MARRIAGE_ACTIONS: return False
        # اگر پنل در گروه باز شده، فقط آیدی عددی یا @شناسه را به‌عنوان انتخاب خانم قبول می‌کنیم
        # تا بقیه‌ی پیام‌های گروه اشتباه برداشت نشوند.
        _is_reply_marriage = (text=='ازدواج' and update.message.reply_to_message is not None and update.message.reply_to_message.from_user is not None)
        if update.effective_chat.type!='private' and not _is_reply_marriage and not re.fullmatch(r'\d{5,15}|@[A-Za-z0-9_]{4,32}', text): return False
        session=get_session()
        try:
            male=get_or_create_user(session,update.effective_user)
            if text.strip() == 'ازدواج' and update.message.reply_to_message and update.message.reply_to_message.from_user:
                target = update.message.reply_to_message.from_user
            else:
                raw=clean_friend_input(text)
                target=await resolve_friend_target(context.bot,raw)
            if not target: await update.message.reply_text('❌ کاربر پیدا نشد. آیدی عددی یا @شناسه درست بفرست.'); return True
            female=session.get(User,target.id)
            if not female:
                female=User(telegram_id=target.id,username=target.username,first_name=target.first_name); session.add(female); session.commit()
            if (update.effective_chat.type in ('group','supergroup') and male.fox_gender == female.fox_gender
                    and male.fox_gender in ('male','female')):
                row = session.get(GroupChat, update.effective_chat.id)
                if not row or not row.city_mayor_id:
                    await update.message.reply_text('⚖️ این درخواست نیازمند شهردار فعال شهر روبی در همین گپ است.'); return True
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton('⛓️ زندان ۱۵ دقیقه', callback_data=f'marriage:courtprison:{female.telegram_id}:{update.effective_chat.id}')],
                    [InlineKeyboardButton('💴 جریمه ۲۰٬۰۰۰ + دونیت شهر', callback_data=f'marriage:courtFine:{female.telegram_id}:{update.effective_chat.id}')],
                    [InlineKeyboardButton('🚫 محرومیت ازدواج ۲۴ ساعت', callback_data=f'marriage:courtLock:{female.telegram_id}:{update.effective_chat.id}')],
                ])
                await update.message.reply_text(
                    f'⚖️📜 درخواست ازدواج بین {user_mention(male)} و {user_mention(female)} برای بررسی شهردار شهر روبی ارسال شد.\n\n'
                    'شهردار در مورد این درخواست تصمیم خواهد گرفت. فقط شهردار همین گپ می‌تواند یکی از گزینه‌ها را انتخاب کند.',
                    reply_markup=kb, **reply_kwargs(update.message))
                context.user_data.pop('marriage_proposal', None)
                return True
            if int(female.level or 1)<MARRIAGE_UNLOCK_LEVEL: await update.message.reply_text('❌ سطح این کاربر برای ازدواج کافی نیست.'); return True
            if target.id==male.telegram_id or active_marriage(session,target.id) or pending_marriage_for(session,target.id): await update.message.reply_text('❌ این کاربر در حال حاضر شرایط ازدواج ندارد.'); return True
            if getattr(male,'marriage_lock_until',None) and not admin_only(int(male.telegram_id)) and now_utc()<aware(male.marriage_lock_until): await update.message.reply_text(f'⏳ تا {format_duration(int((aware(male.marriage_lock_until)-now_utc()).total_seconds()))} دیگر نمی‌توانی ازدواج کنی.'); return True
            if getattr(female,'marriage_lock_until',None) and not admin_only(int(female.telegram_id)) and now_utc()<aware(female.marriage_lock_until): await update.message.reply_text('⏳ این کاربر فعلاً از ازدواج دوباره محروم است.'); return True
            if not marriage_gift_item(session,male.telegram_id,prop['gift_key']): await update.message.reply_text('❌ هدیه‌ای که انتخاب کردی دیگر در انبارت نیست.'); return True
            context.user_data['marriage_proposal_confirm']={'female_id':female.telegram_id,'gift_key':prop['gift_key'],'emoji':prop['emoji'],'mid':0,
                'chat_id':(update.effective_chat.id if update.effective_chat.type!='private' else None),
                'reply_to':(update.message.reply_to_message.message_id if update.message.reply_to_message else None)}
            await update.message.reply_text(f"💕 تأیید خواستگاری\n\n👤 خانم : {user_mention(female)}\n🎁 هدیه : {prop['emoji']}\n⏳ مهلت پاسخ او : ۱۲ ساعت\n\nدرخواست خواستگاری ارسال شود؟",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('💌 بله، ارسال کن',callback_data=f"marriage:proposalconfirm:0:{prop['gift_key']}"),InlineKeyboardButton('❌ لغو',callback_data='marriage:cancel:0:x')]]))
            return True
        finally: session.close()
    # انتقال روب‌پوینت به همسر
    transfer_mid=context.user_data.get('marriage_transfer_mid')
    if transfer_mid and not is_group_action:
        cleaned=text.replace(',', '').replace('،','').translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789')).strip()
        if not cleaned.isdigit() or int(cleaned)<=0:
            await update.message.reply_text('❌ فقط یک مقدار مثبت روب‌پوینت بفرست.'); return True
        amount=int(cleaned)
        session=get_session()
        try:
            m=session.get(RubyMarriage,int(transfer_mid)); user=session.get(User,update.effective_user.id)
            if not m or m.status!='active' or not user or not marriage_is_member(m,user.telegram_id):
                context.user_data.pop('marriage_transfer_mid',None); return True
            if amount>int(user.fox_points or 0):
                await update.message.reply_text(f'❌ موجودی کافی نیست.\n🪙 موجودی: {int(user.fox_points or 0):,}'); return True
            spouse=session.get(User,marriage_spouse_id(m,user.telegram_id))
            if not spouse: return True
            context.user_data.pop('marriage_transfer_mid',None)
            context.user_data['marriage_transfer_confirm']={'mid':m.id,'amount':amount}
            panel_ref=context.user_data.get('marriage_transfer_panel_ref')
            confirm_text=(f'💕 ازدواج روبی 💍\n\n💰 انتقال روب‌پوینت به همسر\n\n'
                          f'گیرنده: {user_mention(spouse)}\nمقدار: {amount:,} روب‌پوینت\n\n'
                          f'❓ تأیید می‌کنی؟')
            kb=InlineKeyboardMarkup([[InlineKeyboardButton('✅ تأیید انتقال',callback_data=f'marriage:transferyes:{m.id}:x'),InlineKeyboardButton('❌ لغو',callback_data=f'marriage:back:{m.id}:x')]])
            try:
                if panel_ref:
                    chat_id,msg_id=panel_ref
                    await context.bot.edit_message_caption(chat_id=chat_id,message_id=msg_id,caption=confirm_text,reply_markup=kb)
                else:
                    await update.message.reply_text(confirm_text,reply_markup=kb)
            except Exception:
                try:
                    await update.message.reply_text(confirm_text,reply_markup=kb)
                except Exception:
                    pass
            return True
        finally:
            session.close()
    # تعاملات ازدواج فقط با ریپلای مستقیم روی پیام همسر انجام می‌شود.
    if text not in MARRIAGE_ACTIONS: return False
    if not update.effective_chat or update.effective_chat.type not in ('group','supergroup'):
        return False
    reply=update.message.reply_to_message
    if not reply or not reply.from_user:
        await update.message.reply_text('💞 برای انجام این کار باید روی پیام همسرت ریپلای کنی و حال / بوسه / بغل را بنویسی.')
        return True
    session=get_session()
    try:
        m=active_marriage(session,update.effective_user.id)
        if not m: return False
        user=session.get(User,update.effective_user.id)
        spouse_id=marriage_spouse_id(m,user.telegram_id)
        if int(reply.from_user.id) != int(spouse_id):
            # ریپلای حال/بوسه/بغل روی پیام یک نفر دیگر (نه همسر خودش) = خیانت!
            if int(reply.from_user.id) == int(user.telegram_id) or getattr(reply.from_user, 'is_bot', False):
                await update.message.reply_text('❌ این پیام متعلق به همسر روبی‌ات نیست.')
                return True
            possessive = 'خانمیت' if user.fox_gender == 'male' else 'شوشوییت'
            await update.message.reply_text(f'😎 هوی! تو داری به {possessive} خیانت می‌کنی، بهش خبر میدم!')
            try:
                target_tg = reply.from_user
                target_user = session.get(User, target_tg.id)
                target_name = user_display_name(target_user) if target_user else (target_tg.first_name or 'یک نفر دیگه')
                actor_word = 'شوهرت' if user.fox_gender == 'male' else 'خانمت'
                cheat_text = (
                    f"🚨 خبر بد!\n\n{actor_word} {user_display_name(user)} رفت رو پیام {target_name} "
                    f"و براش «{text}» فرستاد 😢\nانگار داره بهت خیانت می‌کنه...\n\nحالا می‌خوای چیکار کنی؟"
                )
                kb = InlineKeyboardMarkup([[
                    InlineKeyboardButton('💔 طلاق', callback_data=f'marriage:cheatdivorce:{m.id}'),
                    InlineKeyboardButton('😌 بیخیال', callback_data=f'marriage:cheatignore:{m.id}'),
                ]])
                if os.path.exists(MARRIAGE_PANEL_IMAGE):
                    with open(MARRIAGE_PANEL_IMAGE, 'rb') as fh:
                        await context.bot.send_photo(chat_id=spouse_id, photo=fh, caption=cheat_text, reply_markup=kb)
                else:
                    await context.bot.send_message(spouse_id, cheat_text, reply_markup=kb)
            except Exception:
                pass
            return True
        msg, _err, spouse = await marriage_do_action(session, context, user, m, text)
        if _err:
            await update.message.reply_text(_err)
            return True
        # متن اقدام + میزان رابطه با تصویر ازدواج روبی، دقیقاً به همان پیام همسر ریپلای می‌شود.
        try:
            await update.message.reply_text(msg, reply_to_message_id=reply.message_id)
        except Exception:
            await update.message.reply_text(msg,reply_to_message_id=reply.message_id)
        # اطلاع خصوصی به همسر هم ارسال می‌شود.
        try:
            await context.bot.send_message(spouse.telegram_id, msg)
        except Exception:
            pass
        return True
    finally: session.close()

async def baby_command(update, context):
    if not await require_membership(update, context): return
    if not update.effective_user or not update.message: return
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        m=active_marriage(session,user.telegram_id)
        if not m:
            await update.message.reply_text('💍 برای دیدن نینی روبی باید ازدواج فعال داشته باشی.', **reply_kwargs(update.message))
            return
        baby=session.get(RubyBaby,m.baby_id) if m.baby_id else None
        if not baby:
            await update.message.reply_text('🍼 نینی روبی هنوز متولد نشده است.', **reply_kwargs(update.message))
            return
        text,kb=baby_panel_view(session,user,m,baby)
    finally:
        session.close()
    await baby_send_panel(update.message,text,kb)


async def profile_lock_callback(update, context):
    q=update.callback_query
    if not q or not q.from_user: return
    session=get_session()
    try:
        user=session.get(User,q.from_user.id)
        if not user: return await q.answer('پروفایل پیدا نشد.',show_alert=True)
        user.fox_profile_locked = 0 if int(user.fox_profile_locked or 0) else 1
        session.commit(); locked=bool(user.fox_profile_locked)
        await q.answer('🔒 پروفایل قفل شد.' if locked else '🔓 پروفایل باز شد.',show_alert=True)
        # کیبورد پنل به‌روز شود، بدون دست‌کاری متن/عکس
        rows=[]
        if q.message.reply_markup:
            for row in q.message.reply_markup.inline_keyboard:
                new=[]
                for b in row:
                    if b.callback_data=='profilelock:toggle':
                        new.append(InlineKeyboardButton('🔓 باز کردن پروفایل' if locked else '🔒 قفل کردن پروفایل',callback_data='profilelock:toggle'))
                    else: new.append(b)
                rows.append(new)
        await q.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(rows))
    finally: session.close()

async def roobam_command(update,context):
    if not await require_membership(update,context):return
    target=update.message.reply_to_message.from_user if update.message.reply_to_message and update.message.reply_to_message.from_user else update.effective_user
    target_id=target.id;target_username=getattr(target,'username',None)
    session=get_session()
    try:
        user=get_or_create_user(session,target)
        if update.message.reply_to_message and (update.message.text or '').strip().startswith('روباش') and int(getattr(user,'fox_profile_locked',0) or 0):
            await update.message.reply_text('این کاربر پروفایل خود را قفل کرده است، از او بخواهید که پروفایلش را باز کند. 🔒🦾', **reply_kwargs(update.message)); return
        rp=ranking_position(session,'fox_points',user.fox_points or 0);rr=ranking_position(session,'fox_claim_count',user.fox_claim_count or 0);rs=ranking_position(session,'fox_rescued_count',user.fox_rescued_count or 0);ref_count=session.query(Referral).filter(Referral.referrer_id==user.telegram_id,Referral.status=='approved').count();ref_rank=session.query(Referral.referrer_id).filter(Referral.status=='approved').group_by(Referral.referrer_id).having(__import__('sqlalchemy').func.count(Referral.id)>ref_count).count()+1
        lvl=max(1,int(user.level or 1)); claim_count=int(user.fox_claim_count or 0); current_req=user_level_requirement(lvl); user_req=user_level_requirement(lvl+1); user_progress=max(0,claim_count-current_req); needed=max(0,user_req-current_req); n=15; f=n if needed==0 or user_progress>=needed else min(n,int(user_progress/needed*n)); bar='▰'*f+'▱'*(n-f)
        text=(f"╮──「 🦊 پروفایل روبی 🦊 」\n\n┐─ 👤 کاربر : {user_mention(user)}\n‏┘─ 🪪 آیدی : {user.telegram_id}\n\n"+f"┐─ 🦊 روباه : {user.fox_name or 'مکار'}\n┘─ ⚧ جنسیت روباه : {fox_gender_label(user.fox_gender)}\n\n"+f"┐─ 💰 روب پوینت ها : {int(user.fox_points or 0):,} 🪙\n┘─ 🎖️ رتبه ({rp:,})\n"+f"┐─ 🐾 روب روب ها : {int(user.fox_claim_count or 0):,}\n┘─ 🎖️ رتبه ({rr:,})\n\n"+f"┐─ 🦊 روباه های زخمی نجات یافته : {int(user.fox_rescued_count or 0):,}\n┘─ 🎖️ رتبه ({rs:,})\n\n"+f"┘─ 🦉 جغدهای شکارشده : {int(user.owl_catch_count or 0):,}\n\n"+f"┘─ 👑 رتبه رفرال ها : #{ref_rank:,} | {ref_count:,} نفر دعوت تاییدشده\n\n"+education_profile_line(session,user.telegram_id)+f"\n\n╰─ 💍 وضعیت ازدواج : {('متاهل'+active_marriage(session,user.telegram_id).gift_emoji) if active_marriage(session,user.telegram_id) else 'مجرد'}\n╯─ ⭐️ سطح : {lvl} | {max(0, needed-user_progress):,} / {needed:,} {bar}")
        if int(user.telegram_id) in ADMIN_IDS:
            text=_strip_rank_lines_for_support(text)
        label=user_display_name(user)
        _act=vip_active_skins(user);_sk=_act[-1] if _act else ''
        skin_path=vip_image_path(_sk,user.fox_gender) if _sk and (user.fox_gender or '') in ('male','female') else None
    finally:session.close()
    own_profile = (not (update.message.reply_to_message and update.message.reply_to_message.from_user) and (update.message.text or '').strip().startswith('روبام'))
    await _send_roobam_panel(update.message,text,label,target_id,target_username,context.bot,skin_path=skin_path,profile_locked=int(user.fox_profile_locked or 0) if own_profile else None)

# ---------- دوستان روباهیو 🦊 ----------
FRIEND_LIMIT = 3
FRIEND_ACTION_COOLDOWN = 30 * 60

def friendship_pair(a,b):
    return (a,b) if a < b else (b,a)

def get_friendship(session,a,b):
    x,y=friendship_pair(a,b)
    return session.query(Friendship).filter(Friendship.user1_id==x,Friendship.user2_id==y).first()

def friend_action_left(friendship, uid):
    last = friendship.last_action_user1_at if friendship.user1_id == uid else friendship.last_action_user2_at
    if not last: return 0
    return max(0,int(FRIEND_ACTION_COOLDOWN-(now_utc()-aware(last)).total_seconds()))

def friend_list(session, uid):
    rows=session.query(Friendship).filter((Friendship.user1_id==uid)|(Friendship.user2_id==uid)).all()
    out=[]
    for f in rows:
        other=f.user2_id if f.user1_id==uid else f.user1_id
        u=session.get(User,other)
        if u: out.append(u)
    return out

def friend_incoming(uid):
    """درخواست‌های دوستیِ در انتظار برای کاربر (حداکثر ۵ تا)."""
    session=get_session()
    try:
        rows=session.query(FriendRequest).filter(FriendRequest.receiver_id==uid,FriendRequest.status=='pending').order_by(FriendRequest.id).limit(5).all()
        out=[]
        for r in rows:
            s=session.get(User,r.sender_id)
            out.append((r.id, r.sender_id, user_display_name(s) if s else str(r.sender_id)))
        return out
    finally: session.close()

def friends_keyboard(uid, friends=None):
    rows=[]
    for f in (friends or []):
        rows.append([InlineKeyboardButton(f"🦊 {user_display_name(f)}",callback_data=f"friend:view:{uid}:{f.telegram_id}")])
    for rid,_sid,name in friend_incoming(uid):
        rows.append([InlineKeyboardButton(f"✅ قبول {name}",callback_data=f"friendaccept:{rid}"),InlineKeyboardButton("❌ رد",callback_data=f"friendreject:{rid}")])
    if len(friends or []) < FRIEND_LIMIT:
        rows.append([InlineKeyboardButton("➕ افزودن دوست",callback_data=f"friend:add:{uid}")])
    rows.append([InlineKeyboardButton("🔄 تازه‌سازی",callback_data=f"friend:home:{uid}")])
    return InlineKeyboardMarkup(rows)

def friends_panel_text(session, user):
    friends=friend_list(session,user.telegram_id)
    lines=[f"👥 دوستان روباهیو🦊 {len(friends)}/{FRIEND_LIMIT}",""]
    if not friends:
        lines.append("هنوز دوستی به لیستت اضافه نشده.")
    for i,f in enumerate(friends,1):
        rank=ranking_position(session,'fox_points',f.fox_points or 0)
        lines += [f"{i}. {user_mention(f)}",f"🪪 شناسه کاربری: @{f.username}" if f.username else f"🪪 آیدی عددی: {f.telegram_id}",f"🌍 رتبه جهانی روب‌پوینت: #{rank}",f"💰 روب‌پوینت: {int(f.fox_points or 0):,} 🪙",""]
    incoming=friend_incoming(user.telegram_id)
    if incoming:
        lines += ["📩 درخواست‌های دوستیِ منتظر تأیید:"] + [f"• {mention_of(sid,name)}" for _,sid,name in incoming] + [""]
    return '\n'.join(lines), friends

_FA_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789')

class TgIdentity:
    """یک شیء ساده شبیه telegram.User (id/username/first_name) تا get_or_create_user
    هم با کاربر دیتابیس و هم با Chat تلگرام کار کند. (باگ قبلی: مدل دیتابیس .id نداشت و
    get_or_create_user با AttributeError می‌ترکید و هیچ پیامی برنمی‌گشت.)"""
    def __init__(self, id, username=None, first_name=None):
        self.id=id; self.username=username; self.first_name=first_name

def clean_friend_input(raw):
    s=(raw or '').strip().translate(_FA_DIGITS)
    s=re.sub(r'^(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/','',s,flags=re.I)
    return s.strip().lstrip('@').strip()

async def resolve_friend_target(bot, raw):
    """آیدی عددی یا یوزرنیم → TgIdentity (یا None اگر پیدا نشد)."""
    from sqlalchemy import func as sa_func
    raw=clean_friend_input(raw)
    if raw.isdigit():
        if len(raw)>15: return None
    elif not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{3,31}',raw):
        return None
    session=get_session()
    try:
        if raw.isdigit():
            u=session.get(User,int(raw))
        else:
            u=session.query(User).filter(sa_func.lower(User.username)==raw.lower()).first()
        if u: return TgIdentity(u.telegram_id,u.username,u.first_name)
    finally: session.close()
    # کاربری که در دیتابیس نیست: فقط اگر تلگرام او را resolve کند (یعنی با ربات تعامل داشته).
    try: chat=await bot.get_chat(int(raw) if raw.isdigit() else '@'+raw)
    except Exception: return None
    if getattr(chat,'type',None)!='private': return None
    return TgIdentity(chat.id,getattr(chat,'username',None),getattr(chat,'first_name',None))

async def friends_command(update,context):
    if not await require_membership(update,context): return
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        text,friends=friends_panel_text(session,user)
    finally: session.close()
    await update.message.reply_text(text,reply_markup=friends_keyboard(user.telegram_id,friends),**reply_kwargs(update.message))

async def friend_request_button(update,context):
    q=update.callback_query; parts=(q.data or '').split(':')
    if len(parts)<3: return
    action=parts[1]; owner=int(parts[2])
    if q.from_user.id!=owner:
        await q.answer('⛔ این پنل برای کاربر دیگری است.',show_alert=True); return
    if action=='home':
        session=get_session()
        try:
            user=get_or_create_user(session,q.from_user); text,friends=friends_panel_text(session,user)
        finally: session.close()
        await q.answer()
        await q.message.edit_text(text,reply_markup=friends_keyboard(owner,friends)); return
    if action=='add':
        context.user_data['friend_add_owner']=owner
        await q.answer()
        await q.message.edit_text('➕ افزودن دوست روبی\n\nآیدی عددی یا شناسه کاربری دوستت را بفرست.\nمثال: 123456789 یا @username\n\n🔙 برای لغو بنویس: لغو')
        return
    if action=='view' and len(parts)==4:
        fid=int(parts[3]); session=get_session()
        try:
            user=get_or_create_user(session,q.from_user); f=session.get(User,fid); fs=get_friendship(session,owner,fid)
            if not f or not fs:
                await q.answer('❌ این کاربر در لیست دوستانت نیست.',show_alert=True); return
            rank=ranking_position(session,'fox_points',f.fox_points or 0); left=friend_action_left(fs,owner)
            text=(f"🦊 دوست روباهیو\n\n👤 {user_mention(f)}\n" + (f"🪪 شناسه کاربری: @{f.username}" if f.username else f"🪪 آیدی عددی: {f.telegram_id}") + f"\n🌍 رتبه جهانی: #{rank}\n💰 روب‌پوینت: {int(f.fox_points or 0):,} 🪙\n\n" + (f"⏳ تعامل بعدی با این دوست: {format_duration(left)}" if left else '✅ می‌تونی با این دوست تعامل کنی.'))
        finally: session.close()
        kb=InlineKeyboardMarkup([[InlineKeyboardButton('💰 ارسال روب‌پوینت',callback_data=f'friend:points:{owner}:{fid}')],[InlineKeyboardButton('💬 پیام',callback_data=f'friend:msg:{owner}:{fid}')],[InlineKeyboardButton('🗑 حذف از دوستان',callback_data=f'friend:remove:{owner}:{fid}')],[InlineKeyboardButton('🔙 دوستان',callback_data=f'friend:home:{owner}')]])
        await q.answer(); await marriage_edit_panel(q,text,kb); return
    if action=='remove' and len(parts)==4:
        fid=int(parts[3]); session=get_session()
        try:
            fs=get_friendship(session,owner,fid)
            if not fs:
                await q.answer('❌ این کاربر در لیست دوستانت نیست.',show_alert=True); return
            session.delete(fs); session.commit()
        finally: session.close()
        await q.answer('🗑 دوست حذف شد.')
        # رندر مجدد پنل با session تازه
        session=get_session()
        try:
            u=session.get(User,owner); text,friends=friends_panel_text(session,u)
        finally: session.close()
        await q.message.edit_text(text,reply_markup=friends_keyboard(owner,friends)); return
    if action in ('points','msg') and len(parts)==4:
        fid=int(parts[3]); context.user_data['friend_action']={'owner':owner,'friend_id':fid,'type':action,'message_id':q.message.message_id}
        await q.answer()
        prompt='💰 مقدار روب‌پوینت را بفرست:' if action=='points' else '💬 پیام کوتاهت را بفرست:'
        await q.message.edit_text(prompt+'\n\n🔙 برای لغو بنویس: لغو',reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت',callback_data=f'friend:view:{owner}:{fid}')]]))

async def friend_add_from_text(update,context,owner):
    """کاربر آیدی/یوزرنیم دوستش را فرستاده؛ درخواست را می‌سازد و به PV طرف مقابل می‌فرستد."""
    msg=update.message
    reply=lambda t: msg.reply_text(t,**reply_kwargs(msg))
    text=(msg.text or '').strip()
    if text=='لغو':
        context.user_data.pop('friend_add_owner',None); await friends_command(update,context); return True
    cleaned=clean_friend_input(text)
    # متنی که شکل آیدی/یوزرنیم ندارد (مثلاً فارسی یا چندکلمه‌ای) یعنی کاربر دستور دیگری داده؛
    # حالت افزودن دوست را ببند و اجازه بده بقیه‌ی هندلرها کارشان را بکنند.
    if not cleaned or ' ' in cleaned or not cleaned.isascii():
        context.user_data.pop('friend_add_owner',None); return False

    target_tg=await resolve_friend_target(context.bot,cleaned)
    if not target_tg:
        await reply('❌ کاربر پیدا نشد.\nمطمئن شو دوستت ربات را استارت کرده و آیدی عددی یا @username درست است.\n\nدوباره بفرست یا بنویس: لغو'); return True
    tid=target_tg.id
    if tid==owner:
        await reply('❌ نمی‌تونی خودت رو دوست اضافه کنی.\n\nآیدی دیگری بفرست یا بنویس: لغو'); return True

    problem=None; rid=None; target_existed=True
    session=get_session()
    try:
        me=get_or_create_user(session,update.effective_user); sender_name=user_mention(me)
        target_existed = session.get(User,tid) is not None
        target=get_or_create_user(session,target_tg); target_name=user_mention(target)
        if len(friend_list(session,owner))>=FRIEND_LIMIT:
            problem=f'❌ ظرفیت دوستانت پر شده؛ حداکثر {FRIEND_LIMIT} دوست.'
        elif get_friendship(session,owner,tid):
            problem='ℹ️ این کاربر از قبل دوستته.'
        elif len(friend_list(session,tid))>=FRIEND_LIMIT:
            problem='❌ ظرفیت دوستان اون کاربر پره.'
        elif session.query(FriendRequest).filter(FriendRequest.sender_id==owner,FriendRequest.receiver_id==tid,FriendRequest.status=='pending').first():
            problem='⏳ درخواست دوستی قبلاً ارسال شده؛ منتظر جواب اون کاربر باش.'
        elif session.query(FriendRequest).filter(FriendRequest.sender_id==tid,FriendRequest.receiver_id==owner,FriendRequest.status=='pending').first():
            problem='📩 اون کاربر قبلاً برای تو درخواست فرستاده؛ از پنل «دوست روبی» همون رو قبول کن.'
        else:
            req=FriendRequest(sender_id=owner,receiver_id=tid,status='pending',created_at=now_utc())
            session.add(req); session.commit(); rid=req.id
    finally: session.close()

    if problem:
        context.user_data.pop('friend_add_owner',None)
        await reply(problem); return True

    # درخواست باید داخل خود ربات (پیوی) برای طرف مقابل برود.
    kb=InlineKeyboardMarkup([[InlineKeyboardButton('✅ قبول درخواست',callback_data=f'friendaccept:{rid}'),InlineKeyboardButton('❌ رد درخواست',callback_data=f'friendreject:{rid}')]])
    try:
        await context.bot.send_message(tid,f'🦊 {sender_name} می‌خواد باهات دوست بشه!\n\nبا قبول درخواست، هر دوتون در لیست دوستان هم قرار می‌گیرید.',reply_markup=kb)
    except Exception as e:
        logger.warning('friend request DM to %s failed: %s',tid,e)
        s2=get_session()
        try:
            r=s2.get(FriendRequest,rid)
            if r: s2.delete(r); s2.commit()
            if not target_existed:   # کاربر ساختگیِ بی‌استفاده در دیتابیس نماند
                u=s2.get(User,tid)
                if u: s2.delete(u); s2.commit()
        finally: s2.close()
        context.user_data.pop('friend_add_owner',None)
        await reply('❌ درخواست ارسال نشد؛ این کاربر هنوز ربات را استارت نکرده یا ربات را بلاک کرده.\nبهش بگو اول ربات را در پیوی استارت کند، بعد دوباره امتحان کن.'); return True

    context.user_data.pop('friend_add_owner',None)
    await reply(f'📨 درخواست دوستی برای {target_name} ارسال شد.\nوقتی قبول یا رد کند، همین‌جا داخل ربات بهت خبر می‌دهم.')
    return True

async def handle_friend_text(update,context):
    # افزودن دوست
    owner=context.user_data.get('friend_add_owner')
    if owner:
        if update.effective_user.id!=owner:
            context.user_data.pop('friend_add_owner',None); return False
        try:
            return await friend_add_from_text(update,context,owner)
        except Exception:
            logger.exception('friend add failed')
            context.user_data.pop('friend_add_owner',None)
            await update.message.reply_text('⚠️ مشکلی پیش آمد؛ دوباره از پنل دوست روبی امتحان کن.',**reply_kwargs(update.message)); return True

    action=context.user_data.get('friend_action')
    if not action: return False
    text=update.message.text.strip()
    if text=='لغو':
        context.user_data.pop('friend_action',None); await friends_command(update,context); return True
    context.user_data.pop('friend_action',None)
    owner=action['owner']; fid=action['friend_id']
    if update.effective_user.id!=owner: return True
    session=get_session()
    try:
        fs=get_friendship(session,owner,fid)
        target=session.get(User,fid); me=session.get(User,owner)
        if not fs or not target:
            await update.message.reply_text('❌ دوستی پیدا نشد.',**reply_kwargs(update.message)); return True
        left=friend_action_left(fs,owner)
        if left:
            await update.message.reply_text(f'❄️ دوستت هنوز توی برفه؛ {format_duration(left)} دیگه صبر کن.',**reply_kwargs(update.message)); return True
        if action['type']=='points':
            amount=parse_amount(text)
            if amount<=0 or (me.fox_points or 0)<amount: raise ValueError
            me.fox_points-=amount; target.fox_points=(target.fox_points or 0)+amount
            now=now_utc()
            if fs.user1_id==owner: fs.last_action_user1_at=now
            else: fs.last_action_user2_at=now
            session.commit(); result=f'💰 {amount:,} روب‌پوینت به {user_mention(target)} فرستادی.'
        else:
            if len(text)<1 or len(text)>500: raise ValueError
            now=now_utc()
            if fs.user1_id==owner: fs.last_action_user1_at=now
            else: fs.last_action_user2_at=now
            session.commit(); result=f'💬 پیامت برای {user_mention(target)} ارسال شد.'
            await context.bot.send_message(fid,f'💬 پیام از {user_mention(me)}:\n\n{text}')
    except ValueError:
        await update.message.reply_text('❌ مقدار/متن نامعتبره.',**reply_kwargs(update.message)); return True
    finally: session.close()
    await update.message.reply_text(result,**reply_kwargs(update.message)); return True

async def friend_decision_button(update,context):
    q=update.callback_query; parts=q.data.split(':'); rid=int(parts[1]); accept=q.data.startswith('friendaccept:')
    session=get_session()
    try:
        req=session.get(FriendRequest,rid)
        if not req or req.status!='pending' or req.receiver_id!=q.from_user.id:
            await q.answer('❌ این درخواست دیگر فعال نیست.',show_alert=True); return
        # همه‌ی مقادیر لازم را قبل از commit/close بخوان (expire_on_commit → DetachedInstanceError).
        sender_id=req.sender_id; receiver_id=req.receiver_id
        sender=session.get(User,sender_id); receiver=session.get(User,receiver_id)
        sender_name=user_mention(sender) if sender else str(sender_id)
        receiver_name=user_mention(receiver) if receiver else str(receiver_id)
        if accept:
            if get_friendship(session,sender_id,receiver_id) is None:
                if len(friend_list(session,receiver_id))>=FRIEND_LIMIT:
                    await q.answer('❌ ظرفیت دوستانت پر شده.',show_alert=True); return
                if len(friend_list(session,sender_id))>=FRIEND_LIMIT:
                    await q.answer('❌ ظرفیت دوستان فرستنده پر شده.',show_alert=True); return
                a,b=friendship_pair(sender_id,receiver_id)
                session.add(Friendship(user1_id=a,user2_id=b,created_at=now_utc()))
            req.status='accepted'
        else:
            req.status='rejected'   # رد کردن به ظرفیت ربطی ندارد
        req.decided_at=now_utc(); session.commit()
    finally: session.close()
    await q.answer('✅ درخواست قبول شد!' if accept else '❌ درخواست رد شد.')
    try: await q.message.edit_text(f'✅ دوست شدین! حالا تو و {sender_name} در لیست دوستان همدیگه هستید.' if accept else f'❌ درخواست دوستی {sender_name} رد شد.')
    except Exception: pass
    # اطلاع به درخواست‌دهنده داخل خود ربات (پیوی)
    note=(f'🎉 {receiver_name} درخواست دوستی‌ات رو قبول کرد؛ حالا هر دو در لیست دوستان هم هستید.\nاز «دوست روبی» می‌تونی ببینیش.'
          if accept else f'ℹ️ {receiver_name} درخواست دوستی‌ات رو رد کرد.')
    try: await context.bot.send_message(sender_id,note)
    except Exception as e: logger.warning('friend decision DM to %s failed: %s',sender_id,e)

# ---------- شهر روبی ----------

CITY_BASE_REQ = {'points': 150, 'rescued': 5, 'hunts': 10, 'treasury': 100}
CITY_REQ_GROWTH = 1.5     # روب‌روب؛ مثل قبل
CITY_RESCUED_GROWTH = 2   # روباه زخمی در هر ارتقا ۲ برابر
CITY_HUNT_GROWTH = 2      # شکار در هر ارتقا ۲ برابر
# دارایی لازم خزانه برای رفتن از سطح N به N+1 (عدد ثابت برای هر سطح؛ برای تنظیم راحت‌تر جدول را عوض کن).
CITY_TREASURY_REQ = {
    1: 10_000,
    2: 50_000,
    3: 200_000,
    4: 750_000,
    5: 2_000_000,
    6: 5_000_000,       # ارتقا از سطح ۶ به ۷
    7: 12_000_000,
    8: 30_000_000,
    9: 75_000_000,      # ارتقا از سطح ۹ به آخرین سطح (۱۰)
}
CITY_MAX_LEVEL = 10         # آخرین سطح شهر ۱۰ است
CITY_CLAIM_COOLDOWN_BONUS = 10  # ثانیه کاهش در هر سطح شهر

def city_claim_cooldown(session, chat_id):
    """زمان روب‌روب بر اساس سطح شهر: سطح ۱=۵ دقیقه و هر سطح ۱۰ ثانیه کمتر، تا سطح ۱۰."""
    base = FOX_CLAIM_COOLDOWN
    if not is_group_chat_id(chat_id):
        return base
    row = session.get(GroupChat, chat_id)
    level = max(1, min(CITY_MAX_LEVEL, int(row.city_level or 1))) if row else 1
    reduction = (level - 1) * CITY_CLAIM_COOLDOWN_BONUS
    return max(30, base - reduction)
CITY_DONATE_REWARD = 200    # پاداش هر دونیت‌کننده هنگام ارتقای شهر

# ---------- شهردار و مارکت روبی ----------
CITY_MAYOR_UNLOCK_LEVEL = 5
CITY_MAYOR_MEMBERSHIP_SECONDS = 3 * 24 * 3600
CITY_MARKET_UNLOCK_LEVEL = 5
CITY_MARKET_TAX_RATE = 0.05
CITY_MARKET_BASE_PRICES = {
    'egg': 15_000,
    'injured_fox': 20_000,
    'potion': 35_000,
    'ratkiller': 5_000,
}
CITY_MARKET_NAMES = {
    'egg': 'تخم مرغ🥚',
    'injured_fox': 'روباه زخمی🦊',
    'potion': 'معجون🥣',
    'ratkiller': 'مرگ موش🪤',
}
CITY_MARKET_DESCRIPTIONS = {
    'egg': '🥚 تخم‌مرغ خام داخل یخچال میره؛ ارزش غذایی خام ۵ و بعد از پخت ۱۱ میشه.',
    'injured_fox': '🦊 روباه زخمی به موجودی روباه‌های زخمی تو اضافه می‌شود.',
    'potion': '🥣 یک معجون روباه مریض را کامل خوب می‌کند و برای سقط نینی روباه هم مصرف می‌شود.',
    'ratkiller': '🪤 وقتی زمان شکار تموم شده، با مرگ موش می‌تونی درجا فقط یک موش🐭 شکار کنی؛ هر مرگ موش فقط یک‌بار مصرف می‌شود.',
}

def city_requirements(level):
    """نیازمندی رفتن از سطح فعلی به سطح بعدی؛ شهر حداکثر سطح ۱۰ دارد."""
    level = max(1, int(level or 1))
    idx = level - 1
    return {
        'points': int(round(CITY_BASE_REQ['points'] * (CITY_REQ_GROWTH ** idx))),
        'rescued': int(round(CITY_BASE_REQ['rescued'] * (CITY_RESCUED_GROWTH ** idx))),
        'hunts': int(round(CITY_BASE_REQ['hunts'] * (CITY_HUNT_GROWTH ** idx))),
        'treasury': int(CITY_TREASURY_REQ.get(level, CITY_TREASURY_REQ[max(CITY_TREASURY_REQ)])),
    }

def fa_compact_number(n):
    """عدد را خلاصه می‌نویسد: هزار / میلیون / میلیارد (مثلاً 24.3 هزار، 5 میلیون، 1.25 میلیون)."""
    n = int(n or 0)
    a = abs(n)
    if a < 1000:
        return f"{n:,}"
    units = ((1_000, "هزار"), (1_000_000, "میلیون"), (1_000_000_000, "میلیارد"))
    idx = 0
    for i, (unit, _) in enumerate(units):
        if a >= unit:
            idx = i
    # اگه گرد کردن عدد رو به ۱۰۰۰ برسونه (مثل 999,999 → «1000 هزار») یک واحد بالاتر می‌رویم.
    while idx < len(units) - 1 and round(a / units[idx][0], 2) >= 1000:
        idx += 1
    unit, name = units[idx]
    s = f"{n / unit:.2f}".rstrip('0').rstrip('.')
    return f"{s} {name}"

def is_group_chat_id(chat_id):
    return bool(chat_id) and chat_id < 0

def city_ranking_position(session, field, value):
    return session.query(GroupChat).filter(getattr(GroupChat, field) > (value or 0)).count() + 1

def bump_city_stat(session, chat_id, chat_title=None, **deltas):
    """مقادیر شهرِ همون گپ رو با deltas افزایش می‌ده؛ فقط برای گروه/سوپرگروه (چون آیدی‌شون منفیه)."""
    if not is_group_chat_id(chat_id):
        return None
    row, _ = get_or_create_group_chat(session, chat_id, chat_title)
    if row.city_level is None:
        row.city_level = 1
    for field, delta in deltas.items():
        setattr(row, field, (getattr(row, field) or 0) + delta)
    return row

def city_keyboard(chat_id, level=1):
    rows=[]
    if int(level or 1) < CITY_MAX_LEVEL:
        rows.append([InlineKeyboardButton("🏦 دونیت به خزانه شهر", callback_data=f"citydonate:{chat_id}")])
    if int(level or 1) >= CITY_MARKET_UNLOCK_LEVEL:
        rows.append([InlineKeyboardButton("🛍 مارکت روبی", callback_data=f"rmarket:open:{chat_id}")])
    rows.append([InlineKeyboardButton("🥇 برترین دونیت های شهر", callback_data=f"citytop:{chat_id}")])
    return InlineKeyboardMarkup(rows)

def city_mayor_display_label(row):
    if row.city_mayor_id and row.city_mayor_name:
        return mention_of(row.city_mayor_id, row.city_mayor_name)
    if row.city_owner_name:
        who = mention_of(row.city_owner_id, row.city_owner_name) if row.city_owner_id else row.city_owner_name
        return who
    return "نامشخص"

def city_panel_text(session, row):
    level = row.city_level or 1
    claim_total = row.city_claim_total or 0
    rescued_total = row.city_rescued_total or 0
    hunt_total = row.city_hunt_total or 0
    treasury = row.city_treasury or 0
    r_claim = city_ranking_position(session, 'city_claim_total', claim_total)
    r_rescued = city_ranking_position(session, 'city_rescued_total', rescued_total)
    r_hunt = city_ranking_position(session, 'city_hunt_total', hunt_total)
    r_treasury = city_ranking_position(session, 'city_treasury', treasury)
    mayor = city_mayor_display_label(row)
    cooldown_reduction = (max(1, min(CITY_MAX_LEVEL, int(level))) - 1) * CITY_CLAIM_COOLDOWN_BONUS
    current_claim_cooldown = max(30, FOX_CLAIM_COOLDOWN - cooldown_reduction)
    mayor_hint = "\n┘─ 🦁 مدیریت شهرداری: «شهردار روبی»" if level >= CITY_MAYOR_UNLOCK_LEVEL else ""
    if level >= CITY_MAX_LEVEL:
        goals_block = "🏆 شهر به بالاترین سطح ممکن رسیده!"
    else:
        req = city_requirements(level)
        goals_block = (
            "🎯 هدف بعدی شهر برای ارتقا سطح ⬇️\n"
            f"┘─ 🐾 روب روب های مورد نیاز : {req['points']:,}\n"
            f"┘─ 🦊 روباه های زخمی مورد نیاز : {req['rescued']:,}\n"
            f"┘─ ⚔️ شکار های مورد نیاز : {req['hunts']:,}\n"
            f"┘─ 🏦 دارایی مورد نیاز خزانه : {fa_compact_number(req['treasury'])} روب پوینت 🪙"
        )
    return (
        f"🦊 شهر روبی {row.title or 'گپ'} 🏰\n\n"
        f"🦁 شهردار : {mayor}{mayor_hint}\n\n"
        f"⭐️ سطح شهر : {level}\n\n"
        f"🐾 روب روب ها : {fa_compact_number(claim_total)}\n"
        f"┘─ 🎖️ رتبه شهر از نظر روب روب کردن (#{r_claim:,})\n\n"
        f"🦊 جمعیت : {fa_compact_number(rescued_total)} روباه\n"
        f"┘─ 🎖️ رتبه شهر از نظر روباه های زخمی (#{r_rescued:,})\n\n"
        f"⚔️ شکار ها : {fa_compact_number(hunt_total)}\n"
        f"┘─ 🎖️ رتبه شهر از نظر شکار (#{r_hunt:,})\n\n"
        f"🏦 خزانه : {fa_compact_number(treasury)} 🪙\n"
        f"┘─ 🎖️ رتبه شهر از نظر خزانه (#{r_treasury:,})\n\n"
        "⏫ باف های شهر ⬇️\n"
        f"┘─ 🐾 زمان روب روب : {format_duration(current_claim_cooldown)} (کاهش {cooldown_reduction} ثانیه) ⏳\n"
        "┘─ 🦊 افزایش جمعیت شهر (روباه های زخمی)\n\n"
        f"{goals_block}"
    )

async def city_command(update, context):
    if not await require_membership(update, context): return
    chat = update.effective_chat
    if not chat or chat.type not in ("group", "supergroup"):
        await update.message.reply_text("🏙 شهر روبی فقط مخصوص گپ‌هاست؛ این دستور رو تو یه گروه بفرست.", **reply_kwargs(update.message))
        return
    session = get_session()
    try:
        row, _ = get_or_create_group_chat(session, chat.id, chat.title)
        row.title = chat.title or row.title
        if row.city_level is None:
            row.city_level = 1
        try:
            admins = await context.bot.get_chat_administrators(chat.id)
            creator = next((a for a in admins if a.status == "creator"), None)
            if creator:
                row.city_owner_id = creator.user.id
                row.city_owner_name = creator.user.full_name or (f"@{creator.user.username}" if creator.user.username else str(creator.user.id))
                if row.city_level >= CITY_MAYOR_UNLOCK_LEVEL and not row.city_mayor_id:
                    row.city_mayor_id = creator.user.id
                    row.city_mayor_name = row.city_owner_name
                    row.city_mayor_source = 'owner'
        except Exception:
            pass
        session.commit()
        text = city_panel_text(session, row)
    finally:
        session.close()
    await update.message.reply_text(text, reply_markup=city_keyboard(chat.id,row.city_level), **reply_kwargs(update.message))

async def city_donate_button(update, context):
    q = update.callback_query
    try:
        _, chat_id_s = q.data.split(":")
        chat_id = int(chat_id_s)
    except Exception:
        return
    if not await require_membership(update, context): return
    session=get_session()
    try:
        row=session.get(GroupChat, chat_id)
        if not row:
            await q.answer("❌ شهر پیدا نشد.", show_alert=True); return
        if (row.city_level or 1) >= CITY_MAX_LEVEL:
            await q.answer("🏆 شهر به آخرین سطح رسیده و دیگر دونیت لازم نیست.", show_alert=True); return
    finally: session.close()
    context.user_data['city_donate_chat_id'] = chat_id
    context.user_data['city_donate_message_id'] = q.message.message_id
    context.user_data['city_donate_panel_chat'] = q.message.chat_id
    context.user_data.pop('pending_city_donation', None)
    await q.answer()
    text="🏦 دونیت به خزانه شهر\n\n🏦 مبلغ دونیت را همینجا در پاسخ به این پنل بفرست.\nمثال: 5000 / 5k / 5کا"
    try: await q.message.edit_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت به شهر",callback_data=f"cityback:{chat_id}")]]))
    except Exception: pass

async def city_top_donors_button(update, context):
    q=update.callback_query
    try: chat_id=int(q.data.split(":")[1])
    except Exception: return
    if not await require_membership(update, context): return
    session=get_session()
    try:
        row=session.get(GroupChat,chat_id)
        if not row:
            await q.answer("❌ شهر پیدا نشد.",show_alert=True); return
        rows=(session.query(CityDonation.user_id, CityDonation.amount)
              .filter(CityDonation.chat_id==chat_id)
              .all())
        totals={}
        for uid,amount in rows: totals[int(uid)]=totals.get(int(uid),0)+int(amount or 0)
        ordered=sorted(((u,t) for u,t in totals.items() if u not in ADMIN_IDS), key=lambda x:(-x[1],x[0]))[:20]
        lines=[f"🥇 برترین دونیت های شهر «{row.title or 'گپ'}»\n"]
        if not ordered:
            lines.append("هنوز کسی به خزانه دونیت نکرده.")
        else:
            for i,(uid,total) in enumerate(ordered,1):
                u=session.get(User,uid)
                name=user_mention(u) if u else str(uid)
                lines.append(f"{i}. {name} — 🪙 {total:,} روب‌پوینت")
                lines.append("")
        text='\n'.join(lines)
        donor_names={uid:user_display_name(session.get(User,uid)) if session.get(User,uid) else str(uid) for uid,_ in ordered}
    finally: session.close()
    kb_rows=profile_buttons([uid for uid,_ in ordered], donor_names)
    kb_rows.append([InlineKeyboardButton("🔙 بازگشت به شهر",callback_data=f"cityback:{chat_id}")])
    await q.answer()
    try: await q.message.edit_text(text,reply_markup=InlineKeyboardMarkup(kb_rows))
    except Exception as e:
        # مثلاً کاربری که حریم خصوصی‌اش دکمه‌ی پروفایل رو رد می‌کنه؛ لیست نباید گم بشه
        logger.warning("city donors edit failed, retrying without profile buttons: %s", e)
        try: await q.message.edit_text(text,reply_markup=InlineKeyboardMarkup([kb_rows[-1]]))
        except Exception: pass

async def city_back_button(update, context):
    q=update.callback_query
    try: chat_id=int(q.data.split(":")[1])
    except Exception: return
    for _k in ('city_donate_chat_id','city_donate_message_id','city_donate_panel_chat','pending_city_donation'):
        context.user_data.pop(_k,None)
    session=get_session()
    try:
        row=session.get(GroupChat,chat_id)
        if not row: return
        text=city_panel_text(session,row)
    finally: session.close()
    await q.answer()
    try: await q.message.edit_text(text,reply_markup=city_keyboard(chat_id,row.city_level))
    except Exception: pass

async def handle_city_donate_text(update, context):
    chat_id = context.user_data.get('city_donate_chat_id')
    if not chat_id:
        return False
    context.user_data.pop('city_donate_chat_id', None)
    if not await require_membership(update, context): return True
    panel_mid=context.user_data.get('city_donate_message_id')
    panel_cid=context.user_data.get('city_donate_panel_chat') or update.effective_chat.id
    back_kb=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت به شهر",callback_data=f"cityback:{chat_id}")]])
    async def show(text, kb):
        # همه‌ی مراحل دونیت (مبلغ، تأیید، خطا) توی همون پنل ویرایش می‌شن.
        if panel_mid:
            try:
                await context.bot.edit_message_text(chat_id=panel_cid,message_id=panel_mid,text=text,reply_markup=kb)
                return
            except BadRequest as e:
                if 'not modified' in str(e).lower(): return
                logger.warning("city donate panel edit failed: %s", e)
            except Exception as e:
                logger.warning("city donate panel edit failed: %s", e)
        await update.message.reply_text(text, reply_markup=kb, **reply_kwargs(update.message))
    async def retry(text):
        context.user_data['city_donate_chat_id']=chat_id
        await show(text+"\n\n🏦 مبلغ دونیت را دوباره بفرست.", back_kb)
    try:
        amount = parse_amount(update.message.text)
    except Exception:
        await retry("❌ مبلغ نامعتبره؛ مثلاً بنویس: 5000 یا 5k"); return True
    if amount <= 0:
        await retry("❌ مبلغ نامعتبره."); return True
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        pts = int(user.fox_points or 0)
        row = session.get(GroupChat, chat_id)
        if not row:
            await show("❌ این گپ شهر نداره.", None); return True
        if pts < amount:
            await retry("❌ روب‌پوینت کافی نداری."); return True
    finally:
        session.close()
    context.user_data['pending_city_donation']={'chat_id':chat_id,'amount':amount}
    kb=InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ بله", callback_data=f"citydonconf:yes:{chat_id}"),
        InlineKeyboardButton("❌ خیر", callback_data=f"citydonconf:no:{chat_id}"),
    ]])
    await show(f"🏦 دونیت به خزانه شهر\n\n❓ آیا از دونیت {amount:,} روب‌پوینت به خزانه شهر مطمئنی؟\n💰 موجودی تو: {pts:,} روب‌پوینت", kb)
    return True

async def city_donate_confirm(update, context):
    q = update.callback_query
    try:
        _, ans, chat_id_s = q.data.split(":")
        chat_id = int(chat_id_s)
    except Exception:
        return
    pending = context.user_data.get('pending_city_donation')
    if not pending or int(pending.get('chat_id', 0)) != chat_id:
        await q.answer("این دونیت دیگر فعال نیست.", show_alert=True); return
    for _k in ('pending_city_donation','city_donate_message_id','city_donate_panel_chat','city_donate_chat_id'):
        context.user_data.pop(_k, None)
    if not await require_membership(update, context): return
    amount = int(pending['amount'])
    done = False; alert = None
    session = get_session()
    try:
        row = session.get(GroupChat, chat_id)
        user = get_or_create_user(session, q.from_user)
        if ans == 'yes' and row:
            if int(user.fox_points or 0) < amount:
                alert = "❌ روب‌پوینت کافی نداری."
            else:
                user.fox_points -= amount
                row.city_treasury = (row.city_treasury or 0) + amount
                donors = set(x for x in (row.city_donors or '').split(',') if x)
                donors.add(str(user.telegram_id))
                row.city_donors = ','.join(donors)
                session.add(CityDonation(chat_id=chat_id,user_id=user.telegram_id,amount=amount,created_at=now_utc()))
                session.commit()
                done = True
    finally:
        session.close()
    if done:
        await maybe_level_up_city(context, chat_id)
    session = get_session()
    try:
        row = session.get(GroupChat, chat_id)
        panel_text = city_panel_text(session, row) if row else "❌ شهر پیدا نشد."
        kb = city_keyboard(chat_id, row.city_level) if row else None
    finally:
        session.close()
    if done: await q.answer(f"🏦 {amount:,} روب‌پوینت به خزانه شهر دونیت شد!")
    elif alert: await q.answer(alert, show_alert=True)
    else: await q.answer("لغو شد.")
    try: await q.message.edit_text(panel_text, reply_markup=kb)
    except Exception: pass

async def maybe_level_up_city(context, chat_id):
    """اگه شهر به همه‌ی هدف‌های سطح بعد رسیده باشه، ارتقاش می‌ده، به دونیت‌کننده‌های این چرخه
    ۲۰۰ روب‌پوینت می‌ده و تو پیوی بهشون خبر می‌ده، و تو گپ تبریک می‌گه."""
    if not is_group_chat_id(chat_id):
        return
    session = get_session()
    new_level = None; donor_ids = []; chat_title = "گپ"
    try:
        row = session.get(GroupChat, chat_id)
        if not row:
            return
        if row.city_level is None:
            row.city_level = 1
        if row.city_level >= CITY_MAX_LEVEL:
            return
        req = city_requirements(row.city_level)
        if not ((row.city_claim_total or 0) >= req['points'] and (row.city_rescued_total or 0) >= req['rescued']
                and (row.city_hunt_total or 0) >= req['hunts'] and (row.city_treasury or 0) >= req['treasury']):
            return
        row.city_level += 1
        new_level = row.city_level
        if new_level >= CITY_MAYOR_UNLOCK_LEVEL and not row.city_mayor_id and row.city_owner_id:
            row.city_mayor_id = row.city_owner_id
            row.city_mayor_name = row.city_owner_name or str(row.city_owner_id)
            row.city_mayor_source = 'owner'
        donor_ids = [int(x) for x in (row.city_donors or '').split(',') if x]
        row.city_donors = ''
        chat_title = row.title or "گپ"
        for did in donor_ids:
            u = session.get(User, did)
            if u: u.fox_points = (u.fox_points or 0) + CITY_DONATE_REWARD
        session.commit()
    finally:
        session.close()
    if new_level is None:
        return
    # با ارتقای شهر، روباه زخمی ۵ دقیقه زودتر از قبل می‌آید.
    schedule_injured_fox_job(context.application, chat_id, new_level)
    try:
        await context.bot.send_message(
            chat_id,
            f"🎉🏙 تبریک میگم! شهر روبی «{chat_title}» به سطح {new_level} ارتقا پیدا کرد! 🥳\n"
            "همه‌ی اهالی گپ دست‌مریزاد 👏"
        )
    except Exception:
        pass
    for did in donor_ids:
        try:
            await context.bot.send_message(
                did,
                f"🎉 ممنون بابت دونیتت به خزانه‌ی شهر «{chat_title}»!\n"
                f"همین کمک باعث شد شهر بره سطح {new_level} و بابتش {CITY_DONATE_REWARD:,} روب‌پوینت بهت هدیه دادیم 🎁"
            )
        except Exception:
            pass

# ---------- شهردار روبی: بدون انتخابات ----------
def mayor_is_current(row, user_id):
    return bool(row and row.city_mayor_id and int(row.city_mayor_id) == int(user_id))

async def city_mayor_command(update, context):
    if not await require_membership(update, context):
        return
    chat = update.effective_chat
    if not chat or chat.type not in ("group", "supergroup"):
        await update.message.reply_text("🦁 شهردار روبی فقط مخصوص گپ‌هاست.", **reply_kwargs(update.message))
        return
    session = get_session()
    try:
        row, _ = get_or_create_group_chat(session, chat.id, chat.title)
        row.title = chat.title or row.title
        if row.city_level is None:
            row.city_level = 1
        # شهردار اولیه همیشه مالک/سازنده‌ی خود گپ است؛ فقط وقتی هنوز شهرداری تعیین نشده.
        try:
            admins = await context.bot.get_chat_administrators(chat.id)
            creator = next((a for a in admins if a.status == "creator"), None)
            if creator:
                row.city_owner_id = creator.user.id
                row.city_owner_name = creator.user.full_name or (f"@{creator.user.username}" if creator.user.username else str(creator.user.id))
                if row.city_level >= CITY_MAYOR_UNLOCK_LEVEL and not row.city_mayor_id:
                    row.city_mayor_id = creator.user.id
                    row.city_mayor_name = row.city_owner_name
                    row.city_mayor_source = 'owner'
        except Exception:
            pass
        session.commit()
        mayor_id = row.city_mayor_id
        mayor_name = row.city_mayor_name or row.city_owner_name or "نامشخص"
        lines = [
            f"🦁 شهردار روبی «{row.title or 'گپ'}»",
            "",
            f"👤 شهردار فعلی : {mention_of(mayor_id, mayor_name) if mayor_id else mayor_name}",
            f"⭐️ سطح شهر : {row.city_level or 1}",
        ]
        markup_rows = []
        if row.city_level >= CITY_MARKET_UNLOCK_LEVEL:
            lines.append(f"🏦 خزانه شهر : {(row.city_treasury or 0):,} 🪙")
            markup_rows.append([InlineKeyboardButton("🛍 مارکت روبی", callback_data=f"rmarket:open:{chat.id}")])
        if mayor_id == update.effective_user.id:
            lines.append("")
            lines.append("⚙️ فقط شهردار می‌تواند مدیریت مارکت و واگذاری شهرداری را انجام دهد.")
            markup_rows.append([InlineKeyboardButton("⚙️ تنظیمات شهرداری", callback_data=f"rmarket:settings:{chat.id}")])
        text="\n".join(lines)
        markup=InlineKeyboardMarkup(markup_rows) if markup_rows else None
    finally:
        session.close()
    await update.message.reply_text(text, reply_markup=markup, **reply_kwargs(update.message))

def market_get_items(session, chat_id):
    rows = session.query(CityMarketItem).filter(CityMarketItem.chat_id == chat_id).all()
    by_key = {r.item_key: r for r in rows}
    for key, base in CITY_MARKET_BASE_PRICES.items():
        if key not in by_key:
            row = CityMarketItem(chat_id=chat_id, item_key=key, quantity=0, price=base, updated_at=now_utc())
            session.add(row); by_key[key]=row
    return by_key

def market_tax(amount):
    return max(0, int(amount * CITY_MARKET_TAX_RATE))

CITY_MARKET_ITEM_CODES = {'egg': 'e', 'injured_fox': 'f', 'potion': 'p', 'ratkiller': 'r'}
CITY_MARKET_CODE_ITEMS = {v: k for k, v in CITY_MARKET_ITEM_CODES.items()}

def market_cb(action, chat_id, owner_id, item_key=None, qty=None):
    """callback_data پنل مارکت. آیدی صاحب پنل همیشه داخلش هست تا کاربر دیگه‌ای نتونه از پنل کس دیگه استفاده کنه.
    فرمت: rmarket:<action>:<chat_id>:<owner_id>[:<e|f>[:<qty>]]  (حداکثر حدود ۵۰ بایت؛ زیر سقف ۶۴ تلگرام)"""
    data = f"rmarket:{action}:{chat_id}:{owner_id}"
    if item_key is not None:
        data += f":{CITY_MARKET_ITEM_CODES[item_key]}"
        if qty is not None:
            data += f":{int(qty)}"
    return data

def market_text(session, row, buyer=None):
    items = market_get_items(session, row.chat_id)
    treasury = int(row.city_treasury or 0)
    lines = ["🛍 مارکت روبی", ""]
    if buyer:
        lines += [f"👤 پنل خرید : {buyer}", ""]
    lines += [
        "❓ یک محصول را جهت خرید انتخاب کنید ⬇️",
        "",
        "🤑 مالیات شهرداری : 5% (علاوه بر قیمت محصول از خریدار کسر می‌شود)",
        "",
        "〰️〰️〰️〰️〰️〰️〰️",
        "",
        f"تخم مرغ🥚",
        f"┘─ 🧮 موجودی : {int(items['egg'].quantity or 0):,}",
        f"┘─ 💰 قیمت : {int(items['egg'].price or CITY_MARKET_BASE_PRICES['egg']):,} 🪙",
        "",
        "🦊 روباه زخمی",
        f"┘─ 🧮 موجودی : {int(items['injured_fox'].quantity or 0):,}",
        f"┘─ 💰 قیمت : {int(items['injured_fox'].price or CITY_MARKET_BASE_PRICES['injured_fox']):,} 🪙",
        "",
        "🥣 معجون",
        f"┘─ 🧮 موجودی : {int(items['potion'].quantity or 0):,}",
        f"┘─ 💰 قیمت : {int(items['potion'].price or CITY_MARKET_BASE_PRICES['potion']):,} 🪙",
        "",
        "🪤 مرگ موش",
        f"┘─ 🧮 موجودی : {int(items['ratkiller'].quantity or 0):,}",
        f"┘─ 💰 قیمت : {int(items['ratkiller'].price or CITY_MARKET_BASE_PRICES['ratkiller']):,} 🪙",
        "",
        "〰️〰️〰️〰️〰️〰️〰️",
        "",
        f"🏦 خزانه شهر : {treasury:,} 🪙",
        "",
        "❗️ مسئولیت پر کردن مارکت بر عهده شهردار شهر میباشد.",
    ]
    return "\n".join(lines)

def market_cart_text(item_key, price, stock, qty):
    total = price * qty
    tax = market_tax(total)
    return (f"{CITY_MARKET_NAMES[item_key]}\n\n{CITY_MARKET_DESCRIPTIONS[item_key]}\n\n"
            f"🧮 تعداد : {qty:,}\n💰 قیمت واحد : {price:,} 🪙\n"
            f"💵 مبلغ کل : {total:,} 🪙\n🤑 مالیات شهرداری (5%) : {tax:,} 🪙\n"
            f"💳 پرداخت نهایی : {total + tax:,} 🪙\n"
            f"📦 موجودی مارکت : {stock:,}\n\n"
            "با ➕ تعداد را بیشتر و با ➖ کمتر کن.")

def market_buyer_keyboard(chat_id, owner_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("خرید تخم مرغ🥚", callback_data=market_cb("buy", chat_id, owner_id, "egg")),
         InlineKeyboardButton("خرید روباه زخمی🦊", callback_data=market_cb("buy", chat_id, owner_id, "injured_fox"))],
        [InlineKeyboardButton("خرید معجون🥣", callback_data=market_cb("buy", chat_id, owner_id, "potion")),
         InlineKeyboardButton("خرید مرگ موش🪤", callback_data=market_cb("buy", chat_id, owner_id, "ratkiller"))]
    ])

def market_settings_keyboard(chat_id, owner_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🥚 پر کردن تخم مرغ", callback_data=market_cb("stock", chat_id, owner_id, "egg")),
         InlineKeyboardButton("🦊 پر کردن روباه زخمی", callback_data=market_cb("stock", chat_id, owner_id, "injured_fox"))],
        [InlineKeyboardButton("🥣 پر کردن معجون", callback_data=market_cb("stock", chat_id, owner_id, "potion")),
         InlineKeyboardButton("🪤 پر کردن مرگ موش", callback_data=market_cb("stock", chat_id, owner_id, "ratkiller"))],
        [InlineKeyboardButton("🔁 واگذاری شهرداری", callback_data=market_cb("transfer", chat_id, owner_id))],
        [InlineKeyboardButton("🔙 مارکت روبی", callback_data=market_cb("open", chat_id, owner_id))]
    ])

def market_cart_keyboard(chat_id, owner_id, item_key, qty, max_qty):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➖", callback_data=market_cb("minus", chat_id, owner_id, item_key, qty)),
         InlineKeyboardButton(f"{qty:,}", callback_data=market_cb("noop", chat_id, owner_id)),
         InlineKeyboardButton("➕", callback_data=market_cb("plus", chat_id, owner_id, item_key, qty))],
        [InlineKeyboardButton("✅ تایید خرید", callback_data=market_cb("confirm", chat_id, owner_id, item_key, qty))],
        [InlineKeyboardButton("🔙 بازگشت", callback_data=market_cb("open", chat_id, owner_id))]
    ])

async def city_market_command(update, context):
    if not await require_membership(update, context):
        return
    chat=update.effective_chat
    if not chat or chat.type not in ("group","supergroup"):
        await update.message.reply_text("🛍 مارکت روبی فقط داخل گپ شهر فعال است.", **reply_kwargs(update.message)); return
    viewer=update.effective_user
    session=get_session()
    try:
        row=session.get(GroupChat,chat.id)
        if not row or (row.city_level or 1)<CITY_MARKET_UNLOCK_LEVEL:
            level=row.city_level if row else 1
            await update.message.reply_text(f"🔒 مارکت روبی از سطح شهر {CITY_MARKET_UNLOCK_LEVEL} باز می‌شود.\n⭐️ سطح فعلی شهر : {level}", **reply_kwargs(update.message)); return
        text=market_text(session,row,buyer=mention_of(viewer.id,viewer.full_name or viewer.first_name))
        session.commit()
    finally: session.close()
    # پنل مخصوص همین کاربر است (آیدی‌اش داخل دکمه‌ها هست)؛ بقیه‌ی اعضا فقط می‌بینند و نمی‌توانند بزنند.
    await update.message.reply_text(text,reply_markup=market_buyer_keyboard(chat.id,viewer.id),**reply_kwargs(update.message))

async def market_callback(update, context):
    q=update.callback_query
    parts=q.data.split(":")
    if len(parts)<3: return
    action=parts[1]
    try: chat_id=int(parts[2])
    except Exception: return
    clicker=q.from_user.id
    owner_id=None
    if len(parts)>=4:
        try: owner_id=int(parts[3])
        except Exception:
            await q.answer("♻️ این پنل قدیمی است؛ دوباره «مارکت روبی» را بفرست.",show_alert=True); return
    # دکمه‌های ورودی که داخل پنل شهر/شهردار (پیام مشترک) هستند owner ندارند؛ فقط «باز کردن مارکت» و «تنظیمات».
    entry = owner_id is None and action in ("open","settings")
    if owner_id is None and not entry:
        await q.answer("♻️ این پنل قدیمی است؛ دوباره «مارکت روبی» را بفرست.",show_alert=True); return
    if owner_id is not None and clicker != owner_id:
        await q.answer("⛔ این پنل مارکت برای کاربر دیگری است. برای خودت «مارکت روبی» را بفرست.",show_alert=True); return
    if not await require_membership(update,context): return
    owner_id = clicker  # از اینجا به بعد صاحب پنل همان کسی است که دکمه را زده
    spawn_new_panel=False
    session=get_session()
    try:
        row=session.get(GroupChat,chat_id)
        if not row or (row.city_level or 1)<CITY_MARKET_UNLOCK_LEVEL:
            await q.answer("🔒 مارکت هنوز باز نیست.",show_alert=True); return
        items=market_get_items(session,chat_id)
        user=get_or_create_user(session,q.from_user)
        buyer_label=mention_of(clicker,q.from_user.full_name or q.from_user.first_name)
        if action=="open":
            text=market_text(session,row,buyer=buyer_label)
            kb=market_buyer_keyboard(chat_id,owner_id)
            # از روی پیام مشترک (پنل شهر/شهردار) پیام جدید و مخصوص خودش ساخته می‌شود، نه ویرایش پیام مشترک.
            spawn_new_panel=entry
        elif action=="settings":
            if not mayor_is_current(row,clicker):
                await q.answer("⛔ فقط شهردار فعلی دسترسی دارد.",show_alert=True); return
            text=market_text(session,row)+"\n\n⚙️ تنظیمات شهرداری:"
            kb=market_settings_keyboard(chat_id,owner_id)
        elif action=="buy":
            item_key=CITY_MARKET_CODE_ITEMS.get(parts[4]) if len(parts)>4 else None
            item=items.get(item_key) if item_key else None
            if not item or int(item.quantity or 0)<=0:
                await q.answer("❌ موجودی این محصول در مارکت تمام شده.",show_alert=True); return
            text=market_cart_text(item_key,int(item.price),int(item.quantity),1)
            kb=market_cart_keyboard(chat_id,owner_id,item_key,1,int(item.quantity))
        elif action in ("plus","minus"):
            item_key=CITY_MARKET_CODE_ITEMS.get(parts[4]) if len(parts)>4 else None
            item=items.get(item_key) if item_key else None
            if not item: return
            try: qty=int(parts[5])
            except Exception: qty=1
            max_qty=int(item.quantity or 0)
            if max_qty<=0:
                await q.answer("❌ موجودی این محصول در مارکت تمام شده.",show_alert=True); return
            qty=min(max_qty,qty+1) if action=="plus" else max(1,qty-1)
            qty=max(1,min(qty,max_qty))
            text=market_cart_text(item_key,int(item.price),max_qty,qty)
            kb=market_cart_keyboard(chat_id,owner_id,item_key,qty,max_qty)
        elif action=="noop":
            await q.answer(); return
        elif action=="confirm":
            item_key=CITY_MARKET_CODE_ITEMS.get(parts[4]) if len(parts)>4 else None
            try: qty=max(1,int(parts[5]))
            except Exception: qty=1
            item=items.get(item_key) if item_key else None
            if not item or int(item.quantity or 0)<qty:
                await q.answer("❌ موجودی مارکت کافی نیست.",show_alert=True); return
            price=int(item.price or 0)
            total=price*qty                 # قیمت محصول
            tax=market_tax(total)           # مالیات ۵٪ که علاوه بر قیمت از خریدار کم می‌شود
            grand=total+tax                 # مجموع پرداختی خریدار
            if item_key == "egg":
                if user.level < FRIDGE_UNLOCK_LEVEL:
                    await q.answer(f"❌ برای خرید تخم‌مرغ باید یخچال روبی در سطح {FRIDGE_UNLOCK_LEVEL} برایت باز شده باشد.",show_alert=True); return
                cap=vip_fridge_capacity(user)
                used=session.query(FoxHunt).filter(FoxHunt.user_id==user.telegram_id,FoxHunt.status=="fridge").count()
                used += session.query(RubyEgg).filter(RubyEgg.user_id==user.telegram_id).count()
                if used + qty > cap:
                    await q.answer(f"❌ ظرفیت یخچالت کافی نیست. {qty:,} جای خالی لازم داری؛ ظرفیت: {used}/{cap}",show_alert=True); return
            if item_key == "potion" and qty > 20:
                await q.answer("❌ حداکثر ۲۰ معجون در هر خرید.",show_alert=True); return
            if item_key == "ratkiller" and qty > 20:
                await q.answer("❌ حداکثر ۲۰ مرگ موش در هر خرید.",show_alert=True); return
            if (user.fox_points or 0)<grand:
                await q.answer(f"❌ روب‌پوینت کافی نیست. {grand:,} 🪙 لازم داری (قیمت {total:,} + مالیات {tax:,}).",show_alert=True); return
            user.fox_points-=grand
            item.quantity-=qty
            # کل قیمت محصول به خزانه شهر می‌رسد و مالیات ۵٪ (که اضافه روی قیمت بود) مستقیم به شهردار.
            row.city_treasury=(row.city_treasury or 0)+total
            mayor=session.get(User,int(row.city_mayor_id)) if row.city_mayor_id else None
            if mayor:
                mayor.fox_points=(mayor.fox_points or 0)+tax
            else:
                row.city_treasury=(row.city_treasury or 0)+tax   # شهردار نداریم؛ مالیات گم نشود
            if item_key=="egg":
                for _ in range(qty):
                    session.add(RubyEgg(user_id=user.telegram_id,cooked=0,cooking_started_at=None,created_at=now_utc()))
            elif item_key=="potion":
                user.potion_count=(user.potion_count or 0)+qty
            elif item_key=="ratkiller":
                user.ratkiller_count=(user.ratkiller_count or 0)+qty
            else:
                user.injured_fox_stock=(user.injured_fox_stock or 0)+qty
                user.fox_rescued_count=(user.fox_rescued_count or 0)+qty
            session.commit()
            text=(f"✅ خرید با موفقیت انجام شد!\n\n"
                  f"🛍 محصول : {CITY_MARKET_NAMES[item_key]}\n"
                  f"🧮 تعداد : {qty:,}\n"
                  f"💰 قیمت محصول : {total:,} 🪙\n"
                  f"🤑 مالیات شهرداری : {tax:,} 🪙\n"
                  f"💳 مجموع پرداختی : {grand:,} 🪙\n"
                  f"🏦 خزانه شهر : {int(row.city_treasury):,} 🪙\n"
                  f"💰 موجودی تو : {int(user.fox_points):,} 🪙\n\n"
                  f"{CITY_MARKET_DESCRIPTIONS[item_key]}")
            kb=market_buyer_keyboard(chat_id,owner_id)
            mayor_id=row.city_mayor_id
            mayor_tax=tax
            buyer_name=user_display_name(user)
            market_title=row.title or "گپ"
            treasury_after=int(row.city_treasury or 0)
            session.close()
            await q.answer("✅ خرید انجام شد!")
            try:
                await q.message.edit_text(text,reply_markup=kb)
            except Exception: pass
            if mayor_id and mayor_tax:
                try:
                    await context.bot.send_message(
                        mayor_id,
                        f"🛍 اطلاعیه مارکت روبی «{market_title}»\n\n"
                        f"👤 خریدار : {buyer_name}\n"
                        f"📦 محصول : {CITY_MARKET_NAMES[item_key]}\n"
                        f"🧮 تعداد : {qty:,}\n"
                        f"💰 مبلغ خرید : {total:,} 🪙\n"
                        f"🤑 مالیات 5٪ شما : +{mayor_tax:,} 🪙\n"
                        f"🏦 خزانه شهر : {treasury_after:,} 🪙"
                    )
                except Exception: pass
            return
        elif action=="stock":
            if not mayor_is_current(row,clicker):
                await q.answer("⛔ فقط شهردار فعلی می‌تواند مارکت را پر کند.",show_alert=True); return
            item_key=CITY_MARKET_CODE_ITEMS.get(parts[4]) if len(parts)>4 else None
            item=items.get(item_key) if item_key else None
            if not item: return
            base=CITY_MARKET_BASE_PRICES[item_key]
            current=int(item.quantity or 0)
            text=(f"⚙️ پر کردن {CITY_MARKET_NAMES[item_key]}\n\n"
                  f"💰 قیمت اولیه هر عدد : {base:,} 🪙\n"
                  f"📈 قیمت فروش را شهردار می‌تواند بالاتر از قیمت اولیه تعیین کند.\n"
                  f"🏦 هزینه پر کردن از خزانه شهر پرداخت می‌شود.\n"
                  f"💳 خزانه فعلی : {int(row.city_treasury or 0):,} 🪙\n"
                  f"📦 موجودی فعلی : {current:,}\n\n"
                  "تعداد و قیمت را با پیام زیر وارد کن:\n"
                  f"مثال: 100 {base}\n"
                  "عدد اول = تعداد، عدد دوم = قیمت فروش هر عدد")
            context.user_data["rmarket_stock"]={"chat_id":chat_id,"item_key":item_key}
            await q.answer()
            try: await q.message.edit_text(text,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 تنظیمات",callback_data=market_cb("settings",chat_id,owner_id))]]))
            except Exception: pass
            return
        elif action=="transfer":
            if not mayor_is_current(row,clicker):
                await q.answer("⛔ فقط شهردار فعلی می‌تواند واگذاری کند.",show_alert=True); return
            context.user_data["rmarket_transfer_chat"]=chat_id
            text=("🔁 واگذاری شهرداری\n\n"
                  "آیدی عددی تلگرام یا شناسه کاربری فرد را بفرست.\n"
                  "فرد باید عضو همین گپ باشد و حداقل ۳ روز از اولین حضور ثبت‌شده‌اش توسط ربات گذشته باشد.")
            kb=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 تنظیمات",callback_data=market_cb("settings",chat_id,owner_id))]])
        else:
            return
        session.commit()
    finally:
        if session.is_active:
            session.close()
    await q.answer()
    if spawn_new_panel:
        try: await q.message.reply_text(text,reply_markup=kb)
        except Exception: pass
        return
    try: await q.message.edit_text(text,reply_markup=kb)
    except Exception: pass

async def handle_market_text(update, context):
    text=(update.message.text or "").strip()
    # تنظیم موجودی/قیمت توسط شهردار
    stock=context.user_data.get("rmarket_stock")
    if stock:
        context.user_data.pop("rmarket_stock",None)
        chat_id=int(stock["chat_id"]); item_key=stock["item_key"]
        if not update.effective_chat or update.effective_chat.id != chat_id:
            await update.message.reply_text("❌ این تنظیمات فقط داخل همان گپ قابل استفاده است.",**reply_kwargs(update.message)); return True
        session=get_session()
        try:
            row=session.get(GroupChat,chat_id)
            if not row or not mayor_is_current(row,update.effective_user.id):
                await update.message.reply_text("⛔ فقط شهردار فعلی می‌تواند مارکت را پر کند.",**reply_kwargs(update.message)); return True
            m=re.fullmatch(r"\s*([0-9۰-۹.,]+)\s+([0-9۰-۹.,]+)\s*",text)
            if not m:
                await update.message.reply_text("❌ فرمت درست: تعداد سپس قیمت. مثال: 100 15000",**reply_kwargs(update.message)); return True
            qty=parse_amount(m.group(1)); price=parse_amount(m.group(2))
            base=CITY_MARKET_BASE_PRICES[item_key]
            if qty<=0 or price<base:
                await update.message.reply_text(f"❌ تعداد باید مثبت و قیمت حداقل {base:,} 🪙 باشد.",**reply_kwargs(update.message)); return True
            cost=qty*base
            if int(row.city_treasury or 0)<cost:
                await update.message.reply_text(f"❌ خزانه شهر کافی نیست.\n🏦 هزینه پر کردن: {cost:,} 🪙\n💰 خزانه: {int(row.city_treasury or 0):,} 🪙",**reply_kwargs(update.message)); return True
            items=market_get_items(session,chat_id); item=items[item_key]
            row.city_treasury-=cost
            item.quantity=(item.quantity or 0)+qty
            item.price=price
            item.updated_at=now_utc()
            session.commit()
            await update.message.reply_text(
                f"✅ مارکت پر شد!\n\n{CITY_MARKET_NAMES[item_key]}\n"
                f"📦 مقدار اضافه‌شده : {qty:,}\n💰 قیمت فروش : {price:,} 🪙\n"
                f"🏦 هزینه از خزانه : {cost:,} 🪙\n🏦 خزانه جدید : {int(row.city_treasury):,} 🪙",
                **reply_kwargs(update.message))
        finally: session.close()
        return True
    transfer_chat=context.user_data.get("rmarket_transfer_chat")
    if transfer_chat:
        context.user_data.pop("rmarket_transfer_chat",None)
        chat_id=int(transfer_chat)
        if not update.effective_chat or update.effective_chat.id != chat_id:
            await update.message.reply_text("❌ واگذاری شهرداری فقط داخل همان گپ قابل استفاده است.",**reply_kwargs(update.message)); return True
        session=get_session()
        try:
            row=session.get(GroupChat,chat_id)
            if not row or not mayor_is_current(row,update.effective_user.id):
                await update.message.reply_text("⛔ فقط شهردار فعلی می‌تواند واگذاری کند.",**reply_kwargs(update.message)); return True
            candidate=None
            raw=text.strip()
            if raw.startswith("@"): raw=raw[1:]
            if raw.isdigit():
                candidate=session.get(User,int(raw))
            else:
                candidate=session.query(User).filter(User.username.ilike(raw)).first()
            if not candidate and raw.isdigit():
                try:
                    cm_probe=await context.bot.get_chat_member(chat_id,int(raw))
                    if cm_probe.status not in ("left","kicked"):
                        candidate=get_or_create_user(session,cm_probe.user)
                        session.flush()
                except Exception:
                    candidate=None
            if not candidate:
                await update.message.reply_text("❌ کاربر پیدا نشد. آیدی عددی یا شناسه کاربری معتبر وارد کن.",**reply_kwargs(update.message)); return True
            try:
                cm=await context.bot.get_chat_member(chat_id,candidate.telegram_id)
                if cm.status in ("left","kicked"):
                    await update.message.reply_text("❌ این فرد عضو همین گپ نیست.",**reply_kwargs(update.message)); return True
            except Exception:
                await update.message.reply_text("❌ عضویت این فرد در گپ قابل تأیید نیست.",**reply_kwargs(update.message)); return True
            presence=session.query(CityMemberPresence).filter_by(chat_id=chat_id,user_id=candidate.telegram_id).first()
            if not presence:
                presence=CityMemberPresence(chat_id=chat_id,user_id=candidate.telegram_id,first_seen_at=now_utc(),last_seen_at=now_utc())
                session.add(presence); session.commit()
            age=(now_utc()-aware(presence.first_seen_at)).total_seconds()
            if age < CITY_MAYOR_MEMBERSHIP_SECONDS:
                await update.message.reply_text(
                    f"❌ این فرد هنوز شرایط شهردار شدن را ندارد.\n⏳ زمان باقی‌مانده: {format_duration(CITY_MAYOR_MEMBERSHIP_SECONDS-age)}",
                    **reply_kwargs(update.message)); return True
            row.city_mayor_id=candidate.telegram_id
            row.city_mayor_name=user_display_name(candidate)
            row.city_mayor_source='transferred'
            session.commit()
            old_mayor=update.effective_user.id
            new_id=candidate.telegram_id
            new_name=row.city_mayor_name
            title=row.title or "گپ"
        finally: session.close()
        await update.message.reply_text(f"✅ شهرداری «{title}» واگذار شد.\n🦁 شهردار جدید: {mention_of(new_id,new_name)}\n❌ شهردار قبلی عزل شد.",**reply_kwargs(update.message))
        try: await context.bot.send_message(new_id,f"🎉 تبریک! از این لحظه شهردار روبی «{title}» هستی. 🦁🏰")
        except Exception: pass
        return True
    return False

CITY_LEADERBOARD_CATEGORIES = [
    ('city_hunt_total', '⚔️ شکارها'),
    ('city_claim_total', '🐾 روب روب ها'),
    ('city_treasury', '💰 خزانه'),
    ('city_rescued_total', '🦊 جمعیت شهر'),
]
CITY_LEADERBOARD_MAP = dict(CITY_LEADERBOARD_CATEGORIES)

LEADERBOARD_CATEGORIES = [
    ('referral_count', '👑 لیدر برد رفرال ها'),
    ('fox_points', '💰 روب پوینت 🦊'),
    ('fox_rescued_count', '🎃 روباه های زخمی'),
    ('hunt_count', '⚔️ شکار'),
    ('fox_claim_count', '🐾 روب روب'),
    ('edu_correct', '🎓 بیشترین پاسخ درست درس'),
]
LEADERBOARD_CATEGORY_MAP = dict(LEADERBOARD_CATEGORIES)

# لقب نفرات ۱ تا ۳ هر لیدر برد؛ هر دسته لقب‌های مخصوص به خودش را دارد.
LEADERBOARD_TITLES = {
    'referral_count':    {1: '👑 امپراتور رفرال', 2: '🥈 رفرال‌گیر برتر', 3: '🥉 رفرال‌گیر توانا'},
    'fox_points':        {1: '👑 ثروتمندترین روباه', 2: '🥈 روباه پولدار', 3: '🥉 روباه خوش‌دست'},
    'fox_rescued_count': {1: '👑 ناجی بزرگ روباه‌ها', 2: '🥈 ناجی برتر', 3: '🥉 ناجی توانا'},
    'hunt_count':        {1: '👑 شکارچی افسانه‌ای', 2: '🥈 شکارچی برتر', 3: '🥉 شکارچی توانا'},
    'fox_claim_count':   {1: '👑 روب‌روب‌کار برتر', 2: '🥈 روب‌روب‌کار توانا', 3: '🥉 روب‌روب‌کار فعال'},
    'edu_correct':       {1: '👑 نابغه‌ی کلاس', 2: '🥈 دانش‌آموز برتر', 3: '🥉 دانش‌آموز توانا'},
}
CITY_LEADERBOARD_TITLES = {
    'city_hunt_total':    {1: '👑 پایتخت شکار', 2: '🥈 شهر شکارچی', 3: '🥉 شهر شکار توانا'},
    'city_claim_total':   {1: '👑 شهر پرتلاش', 2: '🥈 شهر فعال', 3: '🥉 شهر کوشا'},
    'city_treasury':      {1: '👑 ثروتمندترین شهر', 2: '🥈 شهر پولدار', 3: '🥉 شهر مرفه'},
    'city_rescued_total': {1: '👑 پرجمعیت‌ترین شهر', 2: '🥈 شهر پرجمعیت', 3: '🥉 شهر رو به رشد'},
}

LEADERBOARD_LIMIT = 100      # حداکثر تعداد نفراتی که در رتبه‌بندی در نظر گرفته می‌شوند
LEADERBOARD_PAGE_SIZE = 10   # تعداد نفرات در هر صفحه


def leaderboard_city_keyboard():
    rows = [[InlineKeyboardButton(title, callback_data=f"lb:gcat:{field}:1")] for field, title in CITY_LEADERBOARD_CATEGORIES]
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="lb:root")])
    return InlineKeyboardMarkup(rows)


def leaderboard_root_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌍 لیدر برد جهانی", callback_data="lb:global")],
        [InlineKeyboardButton("👥 لیدر برد گروهی", callback_data="lb:group")],
    ])


def leaderboard_global_keyboard():
    rows = [[InlineKeyboardButton(title, callback_data=f"lb:cat:{field}:1")] for field, title in LEADERBOARD_CATEGORIES]
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="lb:root")])
    return InlineKeyboardMarkup(rows)


def _leaderboard_page_bounds(total_rows, page):
    """صفحه‌بندی بدون حذف هیچ نفری: تعداد صفحات از روی کل نفرات محاسبه می‌شود."""
    total_pages = max(1, -(-total_rows // LEADERBOARD_PAGE_SIZE))  # ceil division
    page = max(1, min(page, total_pages))
    start = (page - 1) * LEADERBOARD_PAGE_SIZE
    end = start + LEADERBOARD_PAGE_SIZE
    return start, end, page, total_pages


def _render_leaderboard_page(title, entries, page):
    """entries: لیست تاپل‌های (متن_ردیف) از قبل رتبه‌بندی‌شده برای کل ۱۰۰ نفر."""
    start, end, page, total_pages = _leaderboard_page_bounds(len(entries), page)
    page_rows = entries[start:end]
    lines = [f'╭──「 {title} 」', '']
    for row_text in page_rows:
        lines.append(row_text)
        lines.append('')  # کمی فاصله بین هر نفر و نفر بعدی
    if not page_rows:
        lines.append('هنوز کسی در این بخش رتبه‌ای ندارد.')
        lines.append('')
    lines.append(f'📄 صفحه {page} از {total_pages}')
    return '\n'.join(lines), page, total_pages


def build_city_leaderboard_text(session, field, title, page=1):
    rows = session.query(GroupChat).order_by(getattr(GroupChat, field).desc(), GroupChat.chat_id.asc()).limit(LEADERBOARD_LIMIT).all()
    titles = CITY_LEADERBOARD_TITLES.get(field, {})
    entries = []
    for i, r in enumerate(rows, 1):
        prefix = f'{titles[i]} ' if i in titles else ''
        entries.append(f'{i}. {prefix}{r.title or "گپ"} — {fa_compact_number(getattr(r, field) or 0)}')
    return _render_leaderboard_page(title, entries, page)


def _pet_leaderboard_badge(user):
    try:
        key = pets_mod.pet_active(user)
        if not key: return ''
        st = pets_mod.pet_status(user, user.first_name or '')
        return f" {pets_mod.PETS[key]['emoji']} لول {st['level']}"
    except Exception:
        return ''


def build_leaderboard_text(session, field, title, page=1):
    titles = LEADERBOARD_TITLES.get(field, {})
    def _pfx(i): return f'{titles[i]} ' if i in titles else ''
    if field == 'referral_count':
        counts = dict(session.query(Referral.referrer_id, __import__('sqlalchemy').func.count(Referral.id)).filter(Referral.status=='approved').group_by(Referral.referrer_id).all())
        users = session.query(User).filter(User.telegram_id.in_(list(counts.keys()) or [0]), _no_admins()).all()
        users.sort(key=lambda u:(-counts.get(u.telegram_id,0),u.telegram_id))
        users=users[:LEADERBOARD_LIMIT]
        entries=[f'{i}. {_pfx(i)}{user_mention(u)}{_pet_leaderboard_badge(u)} — {counts.get(u.telegram_id,0):,} رفرال' for i,u in enumerate(users,1)]
    elif field == 'edu_correct':
        rows = (session.query(User, EducationProgress.correct_answers)
                .join(EducationProgress, EducationProgress.user_id == User.telegram_id)
                .filter(EducationProgress.correct_answers > 0, _no_admins())
                .order_by(EducationProgress.correct_answers.desc(), User.telegram_id.asc())
                .limit(LEADERBOARD_LIMIT).all())
        entries = [f'{i}. {_pfx(i)}{user_mention(u)}{_pet_leaderboard_badge(u)} — {int(c or 0):,} پاسخ درست' for i, (u, c) in enumerate(rows, 1)]
    else:
        users = session.query(User).filter(_no_admins()).order_by(getattr(User, field).desc(), User.telegram_id.asc()).limit(LEADERBOARD_LIMIT).all()
        entries = [f'{i}. {_pfx(i)}{user_mention(u)}{_pet_leaderboard_badge(u)} — {int(getattr(u, field) or 0):,}' for i, u in enumerate(users, 1)]
    return _render_leaderboard_page(title, entries, page)


def leaderboard_profile_ids(session, field, page):
    if field == 'referral_count':
        counts=dict(session.query(Referral.referrer_id,__import__('sqlalchemy').func.count(Referral.id)).filter(Referral.status=='approved').group_by(Referral.referrer_id).all())
        users=session.query(User).filter(User.telegram_id.in_(list(counts.keys()) or [0]), _no_admins()).all()
        users.sort(key=lambda u:(-counts.get(u.telegram_id,0),u.telegram_id))
    elif field=='edu_correct':
        users=[u for u,_c in session.query(User,EducationProgress.correct_answers).join(EducationProgress,EducationProgress.user_id==User.telegram_id).filter(EducationProgress.correct_answers>0,_no_admins()).order_by(EducationProgress.correct_answers.desc(),User.telegram_id.asc()).limit(LEADERBOARD_LIMIT).all()]
    else:
        users=session.query(User).filter(_no_admins()).order_by(getattr(User,field).desc(),User.telegram_id.asc()).limit(LEADERBOARD_LIMIT).all()
    start=(page-1)*LEADERBOARD_PAGE_SIZE
    return users[start:start+LEADERBOARD_PAGE_SIZE]

def leaderboard_page_keyboard(kind, field, page, total_pages, back_data):
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("⬅️ قبلی", callback_data=f"lb:{kind}:{field}:{page-1}"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("بعدی ➡️", callback_data=f"lb:{kind}:{field}:{page+1}"))
    rows = []
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data=back_data)])
    return InlineKeyboardMarkup(rows)


async def leaderboard_command(update, context):
    if not await require_membership(update, context): return
    await update.message.reply_text(
        "🏆 لیدر برد کدوم بخش رو می‌خوای ببینی؟",
        reply_markup=leaderboard_root_keyboard(), **reply_kwargs(update.message)
    )

async def leaderboard_button(update, context):
    q = update.callback_query
    data = q.data
    if data == "lb:root":
        await q.answer()
        try: await q.message.edit_text("🏆 لیدر برد کدوم بخش رو می‌خوای ببینی؟", reply_markup=leaderboard_root_keyboard())
        except Exception: pass
        return
    if data == "lb:global":
        await q.answer()
        try: await q.message.edit_text("🌍 لیدر برد جهانی — کدوم رتبه‌بندی رو می‌خوای ببینی؟", reply_markup=leaderboard_global_keyboard())
        except Exception: pass
        return
    if data == "lb:group":
        await q.answer()
        try: await q.message.edit_text("👥 لیدر برد گروهی — کدوم رتبه‌بندی رو می‌خوای ببینی؟", reply_markup=leaderboard_city_keyboard())
        except Exception: pass
        return
    if data.startswith("lb:gcat:"):
        parts = data.split(":")
        field = parts[2]
        try:
            page = int(parts[3]) if len(parts) > 3 else 1
        except ValueError:
            page = 1
        if field not in CITY_LEADERBOARD_MAP:
            await q.answer(); return
        await q.answer()
        session = get_session()
        try:
            text, page, total_pages = build_city_leaderboard_text(session, field, CITY_LEADERBOARD_MAP[field], page)
        finally:
            session.close()
        kb = leaderboard_page_keyboard("gcat", field, page, total_pages, "lb:group")
        try: await q.message.edit_text(text, reply_markup=kb)
        except Exception as e:
            if 'not modified' not in str(e).lower(): logger.warning("leaderboard edit failed: %s", e)
        return
    if data.startswith("lb:cat:"):
        parts = data.split(":")
        field = parts[2]
        try:
            page = int(parts[3]) if len(parts) > 3 else 1
        except ValueError:
            page = 1
        if field not in LEADERBOARD_CATEGORY_MAP:
            await q.answer(); return
        await q.answer()
        session = get_session()
        try:
            text, page, total_pages = build_leaderboard_text(session, field, LEADERBOARD_CATEGORY_MAP[field], page)
        finally:
            session.close()
        kb = leaderboard_page_keyboard("cat", field, page, total_pages, "lb:global")
        try: await q.message.edit_text(text, reply_markup=kb)
        except Exception as e:
            if 'not modified' not in str(e).lower(): logger.warning("leaderboard edit failed: %s", e)
        return

# ---------- ساخت کد هدیه (پنل ادمین: ۴ گزینه) ----------
GC_FORMATS = {
    'mixed':   '🎲 تصادفی (حروف + عدد)',
    'digits':  '🔢 تصادفی فقط عدد',
    'letters': '🔤 تصادفی فقط حروف',
    'prefix':  '🏷 تصادفی با پیشوند دلخواه',
    'custom':  '✍️ کد دلخواه (خودم می‌نویسم)',
}
GC_MAX_PRESETS = [1, 10, 50, 100, 500]
GC_REWARD_PRESETS = [1000, 5000, 10000, 50000, 100000]
GC_TTL_PRESETS = [(3600, '۱ ساعت'), (6*3600, '۶ ساعت'), (86400, '۲۴ ساعت'), (7*86400, '۷ روز'), (30*86400, '۳۰ روز'), (0, '♾ بدون محدودیت')]
GC_RANDOM_LEN = 8
GC_ALPHABET_MIXED = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'   # بدون حروف/اعداد شبیه هم (O/0، I/1)
GC_ALPHABET_LETTERS = 'ABCDEFGHJKLMNPQRSTUVWXYZ'
GC_ALPHABET_DIGITS = '0123456789'
GC_MAX_REWARD = 2_000_000_000
GC_MAX_USES = 10_000_000

def gc_ttl_text(sec):
    if sec is None: return None
    if sec == 0: return '♾ بدون محدودیت'
    if sec % 86400 == 0: return f'{to_fa_digits(sec//86400)} روز'
    if sec % 3600 == 0: return f'{to_fa_digits(sec//3600)} ساعت'
    return format_duration(sec)

def gc_format_label(d):
    f = d.get('fmt')
    if f in ('mixed', 'digits', 'letters'): return GC_FORMATS[f]
    if f == 'prefix' and d.get('prefix'): return f"🏷 تصادفی با پیشوند {d['prefix']}-"
    if f == 'custom' and d.get('code'): return f"✍️ دلخواه: {d['code']}"
    return None

def gc_is_complete(d):
    return bool(gc_format_label(d)) and d.get('max') is not None and d.get('reward') is not None and d.get('ttl') is not None

def gc_panel(d):
    fmt = gc_format_label(d)
    mx, rw, ttl = d.get('max'), d.get('reward'), d.get('ttl')
    na = '❌ تنظیم نشده'
    lines = ['🎟 ساخت کد هدیه', '',
             f"🔤 فرمت کد: {fmt or na}",
             f"👥 حداکثر افراد: {f'{mx:,} نفر' if mx is not None else na}",
             f"💰 جایزه: {f'{rw:,} روب‌پوینت' if rw is not None else na}",
             f"⏳ زمان اعتبار: {gc_ttl_text(ttl) or na}", '']
    if gc_is_complete(d):
        lines.append('✅ همه‌ی موارد تنظیم شد؛ «ساخت کد» را بزن.')
    else:
        lines.append('هر گزینه را بزن و تنظیم کن؛ بعد از تکمیل هر ۴ مورد دکمه‌ی ساخت کد ظاهر می‌شود.')
    mark = lambda ok: '✅' if ok else '▫️'
    rows = [
        [InlineKeyboardButton(f"{mark(bool(fmt))} 🔤 فرمت کد", callback_data='gc:opt:fmt')],
        [InlineKeyboardButton(f"{mark(mx is not None)} 👥 حداکثر افراد", callback_data='gc:opt:max')],
        [InlineKeyboardButton(f"{mark(rw is not None)} 💰 جایزه روب‌پوینت", callback_data='gc:opt:reward')],
        [InlineKeyboardButton(f"{mark(ttl is not None)} ⏳ زمان", callback_data='gc:opt:ttl')],
    ]
    if gc_is_complete(d):
        rows.append([InlineKeyboardButton('🎟 ساخت کد', callback_data='gc:create')])
    rows.append([InlineKeyboardButton('❌ انصراف', callback_data='gc:cancel')])
    return '\n'.join(lines), InlineKeyboardMarkup(rows)

def gc_submenu(field):
    back = [InlineKeyboardButton('🔙 بازگشت', callback_data='gc:home')]
    if field == 'fmt':
        rows = [[InlineKeyboardButton(label, callback_data=f'gc:set:fmt:{key}')] for key, label in GC_FORMATS.items()]
        return '🔤 فرمت کد را انتخاب کن:', InlineKeyboardMarkup(rows + [back])
    if field == 'max':
        row = [InlineKeyboardButton(f'{n:,}', callback_data=f'gc:set:max:{n}') for n in GC_MAX_PRESETS]
        return '👥 حداکثر تعداد افرادی که می‌توانند از این کد استفاده کنند؟', InlineKeyboardMarkup([row, [InlineKeyboardButton('✍️ عدد دلخواه', callback_data='gc:set:max:custom')], back])
    if field == 'reward':
        rows = [[InlineKeyboardButton(f'{n:,}', callback_data=f'gc:set:reward:{n}')] for n in GC_REWARD_PRESETS]
        return '💰 جایزه‌ی هر نفر چند روب‌پوینت باشد؟', InlineKeyboardMarkup(rows + [[InlineKeyboardButton('✍️ عدد دلخواه', callback_data='gc:set:reward:custom')], back])
    rows = [[InlineKeyboardButton(label, callback_data=f'gc:set:ttl:{sec}')] for sec, label in GC_TTL_PRESETS]
    return '⏳ کد تا چه مدت (از لحظه‌ی ساخت) معتبر باشد؟', InlineKeyboardMarkup(rows + [[InlineKeyboardButton('✍️ دلخواه (بر حسب ساعت)', callback_data='gc:set:ttl:custom')], back])

GC_INPUT_PROMPTS = {
    'prefix': '🏷 پیشوند کد را بفرست (حروف انگلیسی/عدد/_ ؛ ۲ تا ۲۰ کاراکتر).\nمثال: FOX  ← کد نهایی مثل FOX-K7M2QX',
    'code':   '✍️ کد دلخواه را بفرست (حروف انگلیسی، عدد، _ یا - ؛ ۳ تا ۵۰ کاراکتر).\nمثال: FOX100',
    'max':    '👥 حداکثر تعداد افراد را به‌صورت عدد بفرست. مثال: 50',
    'reward': '💰 جایزه‌ی هر نفر را به‌صورت عدد بفرست. مثال: 5000 یا 5k',
    'ttl':    '⏳ مدت اعتبار را بر حسب «ساعت» بفرست. مثال: 48',
}

def gc_random_code(fmt, prefix=None):
    rnd = random.SystemRandom()
    if fmt == 'digits':  return ''.join(rnd.choice(GC_ALPHABET_DIGITS) for _ in range(GC_RANDOM_LEN))
    if fmt == 'letters': return ''.join(rnd.choice(GC_ALPHABET_LETTERS) for _ in range(GC_RANDOM_LEN))
    if fmt == 'prefix':  return f"{prefix}-" + ''.join(rnd.choice(GC_ALPHABET_MIXED) for _ in range(6))
    return ''.join(rnd.choice(GC_ALPHABET_MIXED) for _ in range(GC_RANDOM_LEN))

async def gc_show_panel(context, chat_id, message_id, d, fallback_message=None):
    """پنل را روی همان پیام ویرایش می‌کند؛ اگر نشد یک پنل تازه می‌فرستد."""
    text, kb = gc_panel(d)
    if chat_id and message_id:
        try:
            await context.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, reply_markup=kb); return
        except BadRequest as e:
            if 'not modified' in str(e).lower(): return
        except Exception: pass
    if fallback_message is not None:
        sent = await fallback_message.reply_text(text, reply_markup=kb)
        d['panel'] = (sent.chat_id, sent.message_id)

async def admin_giftcode_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id):
        await q.answer('دسترسی نداری.', show_alert=True); return
    await q.answer()
    parts = q.data.split(':'); action = parts[1]
    d = context.user_data.setdefault('gc_draft', {})
    d['panel'] = (q.message.chat_id, q.message.message_id)

    if action == 'cancel':
        context.user_data.pop('gc_draft', None)
        if str(context.user_data.get('admin_action', '')).startswith('gc_input:'): context.user_data.pop('admin_action', None)
        await q.message.edit_text('❌ ساخت کد هدیه لغو شد.'); return
    if action == 'home':
        if str(context.user_data.get('admin_action', '')).startswith('gc_input:'): context.user_data.pop('admin_action', None)
        text, kb = gc_panel(d); await q.message.edit_text(text, reply_markup=kb); return
    if action == 'opt' and len(parts) == 3 and parts[2] in ('fmt', 'max', 'reward', 'ttl'):
        text, kb = gc_submenu(parts[2]); await q.message.edit_text(text, reply_markup=kb); return
    if action == 'set' and len(parts) == 4:
        field, value = parts[2], parts[3]
        if field == 'fmt' and value in GC_FORMATS:
            d['fmt'] = value
            if value != 'prefix': d.pop('prefix', None)
            if value != 'custom': d.pop('code', None)
            if value in ('prefix', 'custom'):
                key = 'prefix' if value == 'prefix' else 'code'
                context.user_data['admin_action'] = f'gc_input:{key}'
                await q.message.edit_text(GC_INPUT_PROMPTS[key], reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='gc:home')]])); return
        elif field in ('max', 'reward', 'ttl'):
            if value == 'custom':
                context.user_data['admin_action'] = f'gc_input:{field}'
                await q.message.edit_text(GC_INPUT_PROMPTS[field], reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='gc:home')]])); return
            if not value.isdigit(): return
            d[field] = int(value)
        else:
            return
        text, kb = gc_panel(d); await q.message.edit_text(text, reply_markup=kb); return
    if action == 'create':
        await gc_create(update, context, d); return

async def gc_handle_input(update, context, field, text):
    """ورودی متنی ادمین برای گزینه‌های «دلخواه»."""
    d = context.user_data.setdefault('gc_draft', {})
    msg = update.message
    def retry(err):
        context.user_data['admin_action'] = f'gc_input:{field}'
        return msg.reply_text(err + '\n\nدوباره بفرست یا از پنل «بازگشت» را بزن.', **reply_kwargs(msg))
    raw = (text or '').strip()
    if field == 'prefix':
        v = raw.upper()
        if not re.fullmatch(r'[A-Z0-9_]{2,20}', v): await retry('❌ پیشوند فقط حروف انگلیسی، عدد یا _ و بین ۲ تا ۲۰ کاراکتر باشد.'); return
        d['prefix'] = v
    elif field == 'code':
        v = raw.upper()
        if not re.fullmatch(r'[A-Z0-9_-]{3,50}', v): await retry('❌ کد فقط از حروف انگلیسی، عدد، _ یا - و بین ۳ تا ۵۰ کاراکتر باشد.'); return
        session = get_session()
        try: exists = session.query(GiftCode).filter(GiftCode.code == v).first() is not None
        finally: session.close()
        if exists: await retry('❌ این کد قبلاً ساخته شده.'); return
        d['code'] = v
    else:
        try: n = parse_amount(raw)
        except Exception: await retry('❌ فقط عدد بفرست.'); return
        if field == 'max':
            if not (1 <= n <= GC_MAX_USES): await retry(f'❌ عدد باید بین ۱ تا {GC_MAX_USES:,} باشد.'); return
            d['max'] = n
        elif field == 'reward':
            if not (1 <= n <= GC_MAX_REWARD): await retry('❌ جایزه باید عددی مثبت (حداکثر ۲ میلیارد) باشد.'); return
            d['reward'] = n
        elif field == 'ttl':
            if not (1 <= n <= 24*365): await retry('❌ مدت باید بین ۱ تا ۸۷۶۰ ساعت باشد.'); return
            d['ttl'] = n * 3600
        else:
            return
    chat_id, message_id = d.get('panel', (None, None))
    await gc_show_panel(context, chat_id, message_id, d, fallback_message=msg)

async def gc_create(update, context, d):
    q = update.callback_query
    if not gc_is_complete(d):
        await q.message.reply_text('❌ هنوز همه‌ی ۴ گزینه تنظیم نشده.'); return
    code = None
    session = get_session()
    try:
        if d['fmt'] == 'custom':
            code = d['code']
            if session.query(GiftCode).filter(GiftCode.code == code).first():
                await q.message.reply_text('❌ این کد قبلاً ساخته شده؛ یک کد دیگر انتخاب کن.'); return
        else:
            for _ in range(30):
                cand = gc_random_code(d['fmt'], d.get('prefix'))
                if not session.query(GiftCode).filter(GiftCode.code == cand).first():
                    code = cand; break
            if not code:
                await q.message.reply_text('❌ ساخت کد تصادفی یکتا ممکن نشد؛ دوباره امتحان کن.'); return
        expires_at = now_utc() + timedelta(seconds=d['ttl']) if d['ttl'] > 0 else None
        session.add(GiftCode(code=code, reward=d['reward'], max_uses=d['max'], used_count=0, created_by=q.from_user.id,
                             active=1, created_at=now_utc(), expires_at=expires_at))
        session.commit()
        reward, max_uses, ttl = d['reward'], d['max'], d['ttl']
    finally: session.close()
    context.user_data.pop('gc_draft', None)
    head = '✅ کد هدیه ساخته شد!\n\n🎟 کد: '
    body = (f"\n🎁 جایزه: {reward:,} روب‌پوینت\n👥 ظرفیت: {max_uses:,} نفر\n"
            f"⏳ اعتبار: {gc_ttl_text(ttl)}\n🔒 هر حساب فقط یک‌بار\n\n👆 روی کد بزن تا کپی شود.")
    ents = [MessageEntity(type=MessageEntity.CODE, offset=_u16len(head), length=_u16len(code))]
    try:
        await q.message.edit_text(head + code + body, entities=ents)
    except Exception:
        await q.message.reply_text(head + code + body, entities=ents)

GIFT_CODE_PANEL_TEXT = ("🎁 کد هدیه\n\n❗ اگر کد جایزه یا هدیه دارید، دکمه زیر را بزنید و کد را با ریپلای روی پنل بفرستید.\n"
                       "└─ هر کد فقط یک‌بار برای هر حساب قابل استفاده است.\n"
                       "└─ برای انصراف دکمه زیر را بزنید")

async def gift_code_command(update, context):
    if not await require_membership(update, context): return
    context.user_data.pop('gift_code_flow',None)
    await update.message.reply_text(GIFT_CODE_PANEL_TEXT, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🎟 ورود کد',callback_data='giftcode:enter')],[InlineKeyboardButton('❌ انصراف',callback_data='giftcode:cancel')]]), **reply_kwargs(update.message))

async def gift_code_button(update, context):
    q=update.callback_query
    if q.from_user.id != getattr(q.message,'from_user',q.from_user).id and False: return
    action=q.data.split(':')[1]
    await q.answer()
    if action=='cancel':
        context.user_data.pop('gift_code_flow',None)
        await q.message.edit_text('❌ ورود کد هدیه لغو شد.')
        return
    context.user_data['gift_code_flow']={'panel_chat_id':q.message.chat_id,'panel_message_id':q.message.message_id,'user_id':q.from_user.id}
    await q.message.edit_text("🎁 ورود کد\n\n❗ کد را روی همین پنل ریپلای کنید.\n└─ فقط ریپلای خود شما روی همین پنل حساب می‌شود؛\n└─ برای انصراف دکمه زیر را بزنید.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('❌ انصراف',callback_data='giftcode:cancel')]]))

async def handle_gift_code_text(update, context):
    flow=context.user_data.get('gift_code_flow')
    if not flow or not update.message or not update.message.text: return False
    if update.effective_user.id != flow.get('user_id'): return False
    reply=update.message.reply_to_message
    if not reply or reply.message_id != flow.get('panel_message_id') or reply.chat_id != flow.get('panel_chat_id'):
        return False
    code=update.message.text.strip().upper()
    session=get_session()
    try:
        user=get_or_create_user(session,update.effective_user)
        gc=session.query(GiftCode).filter(GiftCode.code==code,GiftCode.active==1).first()
        if not gc:
            await update.message.reply_text('❌ این کد هدیه معتبر نیست یا غیرفعال شده.',**reply_kwargs(update.message)); return True
        if gc.expires_at and now_utc() > aware(gc.expires_at):
            gc.active=0; session.commit()
            await update.message.reply_text('⌛ مهلت استفاده از این کد تمام شده.',**reply_kwargs(update.message)); return True
        used=session.query(GiftCodeRedemption).filter(GiftCodeRedemption.code_id==gc.id,GiftCodeRedemption.user_id==user.telegram_id).first()
        if used:
            await update.message.reply_text('❌ این کد را قبلاً برای همین حساب استفاده کرده‌ای.',**reply_kwargs(update.message)); return True
        if gc.used_count >= gc.max_uses:
            gc.active=0; session.commit()
            await update.message.reply_text('❌ ظرفیت استفاده از این کد تمام شده.',**reply_kwargs(update.message)); return True
        user.fox_points=(user.fox_points or 0)+gc.reward
        gc.used_count += 1
        if gc.used_count >= gc.max_uses: gc.active=0
        session.add(GiftCodeRedemption(code_id=gc.id,user_id=user.telegram_id,redeemed_at=now_utc()))
        session.commit()
        # قبل از بستن session بخوان (بعد از commit مقادیر expire می‌شوند → DetachedInstanceError)
        remaining=max(0,gc.max_uses-gc.used_count); reward=gc.reward; new_balance=int(user.fox_points or 0)
    finally: session.close()
    context.user_data.pop('gift_code_flow',None)
    await update.message.reply_text(f'🎉 کد هدیه با موفقیت ثبت شد!\n\n🎁 جایزه: {reward:,} روب‌پوینت\n💰 موجودی جدید: {new_balance:,} روب‌پوینت\n👥 ظرفیت باقی‌مانده کد: {remaining:,}',**reply_kwargs(update.message))
    return True

# ---------- ابزارهای مشترک ----------
import time as _time
from collections import OrderedDict
from telegram import ChatPermissions

# ── استخراج مدیا از پیام (برای آهنگ‌های «روباهیو حال») ──
def fox_extract_media(m):
    """(نوع، file_id، file_unique_id، mime) از یک پیام تلگرام، یا None اگه مدیا نداشت."""
    if not m:
        return None
    if getattr(m, 'sticker', None):
        x = m.sticker; return 'sticker', x.file_id, x.file_unique_id, ''
    if getattr(m, 'animation', None):
        x = m.animation; return 'animation', x.file_id, x.file_unique_id, x.mime_type or ''
    if getattr(m, 'video', None):
        x = m.video; return 'video', x.file_id, x.file_unique_id, x.mime_type or ''
    if getattr(m, 'audio', None):
        x = m.audio; return 'audio', x.file_id, x.file_unique_id, x.mime_type or ''
    if getattr(m, 'voice', None):
        x = m.voice; return 'voice', x.file_id, x.file_unique_id, x.mime_type or ''
    if getattr(m, 'photo', None):
        x = m.photo[-1]; return 'photo', x.file_id, x.file_unique_id, 'image/jpeg'
    if getattr(m, 'document', None):
        x = m.document; return 'document', x.file_id, x.file_unique_id, x.mime_type or ''
    return None


# ── «روباهیو حال»: ۵ سوال ۳گزینه‌ای → آهنگِ متناسب با حال (آهنگ‌ها رو پشتیبانی اضافه می‌کنه) ──
FOX_MOODS = {
    'happy': ('😄', 'شاد'), 'calm': ('😌', 'آروم'), 'sad': ('😢', 'غمگین'),
    'energy': ('⚡', 'پرانرژی'), 'love': ('💕', 'عاشقانه'), 'rage': ('😤', 'عصبی'),
}
def _mood_norm(t):
    """نرمال‌سازی ساده‌ی کلمه‌های حال (ی/ک عربی، نیم‌فاصله، حروف بزرگ و کوچک)."""
    t = str(t or '').replace('\u200c', ' ').replace('ي', 'ی').replace('ك', 'ک').replace('ة', 'ه')
    return re.sub(r'\s+', ' ', t).strip().lower()


FOX_MOOD_WORDS = {_mood_norm(k): v for k, v in {
    'شاد': 'happy', 'خوشحال': 'happy', 'آروم': 'calm', 'آرام': 'calm', 'ریلکس': 'calm',
    'غمگین': 'sad', 'دلتنگ': 'sad', 'ناراحت': 'sad', 'پرانرژی': 'energy', 'انرژی': 'energy', 'هیجانی': 'energy',
    'عاشقانه': 'love', 'عاشق': 'love', 'عصبی': 'rage', 'خشمگین': 'rage', 'شاکی': 'rage', 'پر انرژی': 'energy',
}.items()}
# اگه برای یه حال آهنگی نبود، از نزدیک‌ترین حال‌ها انتخاب می‌شه
FOX_MOOD_NEAR = {
    'happy': ['energy', 'love', 'calm', 'rage', 'sad'], 'calm': ['love', 'sad', 'happy', 'energy', 'rage'],
    'sad': ['calm', 'love', 'rage', 'happy', 'energy'], 'energy': ['happy', 'rage', 'love', 'calm', 'sad'],
    'love': ['calm', 'happy', 'sad', 'energy', 'rage'], 'rage': ['energy', 'sad', 'calm', 'happy', 'love'],
}
MOOD_ADD_RE = re.compile(r'^(?:یاد\s*بگیر\s+)?آهنگ\s+حال[\s:：]+(?P<m>.+)$', re.S)
MOOD_LIST_RE = re.compile(r'^لیست\s+آهنگ\s+حال$')
MOOD_CHANNEL_RE = re.compile(r'^کانال\s+آهنگ(?:\s+(-?\d+))?$')
MOOD_DEL_RE = re.compile(r'^حذف\s+آهنگ\s+حال[\s:：]+(\d+)$')
MOOD_START_RE = re.compile(r'^(?:(?:روباهیو|روباه جون|روباه|روبی)\s+)?(?P<x>حال|حالم|حال من|حال و هوا|حال و هوام|حالمو خوب کن|حال منو خوب کن)$')
MOOD_USAGE = (
    "🎶 اضافه کردن آهنگ برای «روباهیو حال» (فقط ادمین، تو پیوی):\n\n"
    "آهنگ رو بفرست و تو کپشنش بنویس:\nآهنگ حال: شاد\n"
    "یا روی آهنگ ریپلای کن و بنویس: آهنگ حال: آروم، عاشقانه\n\n"
    "حال‌ها: شاد، آروم، غمگین، پرانرژی، عاشقانه، عصبی (می‌تونی چندتا رو با ویرگول بنویسی)\n"
    "لیست: لیست آهنگ حال   |   حذف: حذف آهنگ حال <شماره>"
)

# H/C/S/E/L/R = شاد/آروم/غمگین/پرانرژی/عاشقانه/عصبی
_H, _C, _S, _E, _L, _R = 'happy', 'calm', 'sad', 'energy', 'love', 'rage'
FOX_MOOD_QUESTIONS = [
    ("امروز چطور بود؟", (("عالی بود 😄", _H), ("معمولی و آروم 😌", _C), ("سنگین و خسته‌کننده 😔", _S))),
    ("الان دلت چی می‌خواد؟", (("رقصیدن و انرژی گرفتن 💃", _E), ("یه گوشه‌ی آروم با چای ☕", _C), ("یه بغل گرم 🫂", _L))),
    ("اگه حالت یه هوا بود کدوم بود؟", (("آفتابی ☀️", _H), ("بارونی 🌧", _S), ("طوفانی ⛈", _R))),
    ("الان بیشتر به کدوم نزدیکی؟", (("دلم گرفته 💔", _S), ("سرشار از انرژیم ⚡", _E), ("عاشقانه‌ام 💕", _L))),
    ("یه جمعه‌ی خالی رو چطور می‌گذرونی؟", (("با رفیقا می‌رم بیرون 🎉", _H), ("لم می‌دم و فیلم می‌بینم 🎬", _C), ("می‌دوم و ورزش سنگین می‌کنم 🏃", _E))),
    ("ذهنت الان شبیه چیه؟", (("یه دریای آروم 🌊", _C), ("یه آتشفشان 🌋", _R), ("یه بالن رنگی 🎈", _H))),
    ("کدوم جمله بیشتر به دلت می‌شینه؟", (("دلم برای یکی تنگ شده 🥺", _S), ("دلم یه عشق تازه می‌خواد 💘", _L), ("دلم می‌خواد داد بزنم 😤", _R))),
    ("صبح‌ت چطور شروع شد؟", (("با لبخند ☺️", _H), ("با خستگی 😴", _S), ("با یه دنیا کار و شلوغی 🏃‍♂️", _E))),
    ("الان تو ماشین بودی چی می‌خواستی؟", (("صدا تا آخر بلند 🔊", _E), ("شیشه پایین و آروم 🌬", _C), ("تنها و غرق فکر 🌙", _S))),
    ("یه کلمه برای الانت؟", (("سرخوش 🥳", _H), ("بی‌حوصله 😑", _R), ("دلتنگ 🍂", _S))),
    ("اگه الان کسی کنارت بود؟", (("می‌خندوندمش 😆", _H), ("دستش رو می‌گرفتم 🤝", _L), ("ساکت کنارش می‌نشستم 🕊", _C))),
    ("با کدوم رنگ بیشتر حال می‌کنی؟", (("نارنجی و زرد 🟠", _H), ("آبی و سبز 🔵", _C), ("قرمز و مشکی ⚫", _R))),
    ("شب‌ها ذهنت پیش چیه؟", (("فکر و خیالای زیاد 💭", _S), ("برنامه‌های فردا 📝", _E), ("خیال‌بافی درباره‌ی یه آدم خاص 💫", _L))),
    ("الان بدنت چی می‌خواد؟", (("تکون خوردن و ورزش 🏋️", _E), ("یه چرت آروم 🛌", _C), ("مشت زدن به کیسه‌ی بوکس 🥊", _R))),
    ("کدوم موقعیت رو انتخاب می‌کنی؟", (("یه پارتی شلوغ 🎊", _E), ("یه کافه‌ی خلوت ☕", _C), ("یه شب‌نشینی دو نفره 🕯", _L))),
    ("اگه احساست یه فیلم بود؟", (("کمدی 🎭", _H), ("درام غمگین 😢", _S), ("اکشن پرهیجان 💥", _E))),
    ("الان بیشتر چی کم داری؟", (("آرامش 🧘", _C), ("یه آدم که درکم کنه 🥲", _S), ("یه ماجراجویی تازه 🚀", _E))),
    ("کدوم شعار مال توئه؟", (("زندگی قشنگه 🌈", _H), ("هیچی مهم نیست 🙃", _R), ("عشق همه‌چیزه ❤️", _L))),
    ("آخرین بار کِی از ته دل خندیدی؟", (("همین امروز 😂", _H), ("خیلی وقته 😶", _S), ("حوصله‌ی خندیدن ندارم 😒", _R))),
    ("اگه یه سفر می‌رفتی کجا بود؟", (("کوه و طبیعت 🏔", _C), ("شهربازی و ماجراجویی 🎢", _E), ("یه شهر عاشقانه مثل پاریس 🗼", _L))),
    ("حالت با کدوم غذا جوره؟", (("پیتزا و خنده 🍕", _H), ("سوپ داغ و آروم 🍲", _C), ("شکلات تلخ و دلتنگی 🍫", _S))),
    ("الان گوشیت چی نشون می‌ده؟", (("پر از پیام و شلوغی 📱", _E), ("هیچ پیامی از اون آدم 😞", _S), ("یه پیام قشنگ 💌", _L))),
    ("کدوم کار رو ترجیح می‌دی؟", (("یه مسابقه‌ی سخت 🏆", _E), ("نقاشی یا کتاب خوندن 📚", _C), ("گفتن حرفای نگفته‌ی دلم 🗣", _R))),
    ("الان به چی نیاز داری؟", (("یه دل‌گرمی 🌷", _L), ("یه شارژ انرژی مثبت 🔋", _E), ("یه گریه‌ی درست‌حسابی 😭", _S))),
    ("کدوم صحنه رو بیشتر دوست داری؟", (("غروب کنار دریا 🌅", _C), ("وسط یه کنسرت شلوغ 🎤", _E), ("قدم زدن زیر بارون ☔", _S))),
    ("الان دوست داری چیکار کنی؟", (("برقصم 🕺", _H), ("بخوابم 😴", _C), ("همه‌چیز رو بشکنم 💢", _R))),
    ("یه روز کامل مال خودته:", (("پر از شوخی و بازی 🎮", _H), ("یه روز کاملاً عاشقانه ❤️‍🔥", _L), ("یه روز فقط استراحت 🛋", _C))),
    ("الان قلبت چطوره؟", (("سبک و شاد 🎈", _H), ("سنگین و پر 🪨", _S), ("تند و پرشور 🥁", _E))),
    ("دلت کدوم رو می‌خواد؟", (("یه قهوه‌ی تلخ و فکر 🌒", _S), ("یه خاطره‌ی خوب 📷", _L), ("یه شروع تازه 🌱", _H))),
    ("اگه حالت یه ترانه بود؟", (("تند و ریتمی 🥁", _E), ("ملایم و پیانویی 🎹", _C), ("پر از فریاد و گیتار 🎸", _R))),
]
FOX_MOOD_PER_GAME = 5
_MOOD_START_AT = {}          # user_id → زمان آخرین شروع (ضداسپم)
_MOOD_DONE = OrderedDict()   # (chat_id, message_id) → 1  (جلوگیری از دوبار فرستادن آهنگ با دوبل‌تپ)
_MOOD_LAST_SONG = {}         # user_id → id آخرین آهنگی که گرفته (تا پشت‌سرهم تکراری نیاد)


def mood_today():
    """شماره‌ی روز (به وقت ایران)؛ سوال‌ها هر روز عوض می‌شن."""
    return (datetime.now(timezone.utc) + timedelta(hours=3, minutes=30)).date().toordinal()


def _mood_order(cycle, n, per, slots):
    order = list(range(n)); random.Random(cycle).shuffle(order)
    if cycle > 0 and slots >= 3:
        prev = list(range(n)); random.Random(cycle - 1).shuffle(prev)
        prev_last = set(prev[(slots - 1) * per: slots * per])
        bad = [i for i in range(per) if order[i] in prev_last]
        spare = [j for j in range(per, (slots - 1) * per) if order[j] not in prev_last]
        for i, j in zip(bad, spare):
            order[i], order[j] = order[j], order[i]
    return order


def mood_questions_for(eday):
    """۵ سوال امروز. سوال‌ها به‌صورت چرخه‌ی چندروزه پخش می‌شن: تو یه چرخه هیچ سوالی تکرار نمی‌شه و دو روز پشت‌سرهم هم سوال مشترک ندارن."""
    n = len(FOX_MOOD_QUESTIONS); per = FOX_MOOD_PER_GAME
    slots = max(1, n // per)
    order = _mood_order(eday // slots, n, per, slots)
    s = eday % slots
    return [FOX_MOOD_QUESTIONS[i] for i in order[s * per:(s + 1) * per]]


def mood_result(qs, picks):
    """پرتکرارترین حال بین جواب‌ها؛ اگه مساوی شد حالِ جواب‌های آخرتر برنده‌ست."""
    tally = {}; last = {}
    for j, ch in enumerate(picks):
        mk = qs[j][1][int(ch)][1]
        tally[mk] = tally.get(mk, 0) + 1; last[mk] = j
    top = max(tally.values())
    return max([k for k, v in tally.items() if v == top], key=lambda k: last[k])


def mood_question_view(uid, eday, picks):
    qs = mood_questions_for(eday); step = len(picks); q = qs[step]
    text = (f"🦊 حالت رو بهم بگو تا آهنگ مخصوص خودت رو پیدا کنم!\n\n"
            f"❓ سوال {step + 1} از {len(qs)}:\n{q[0]}")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=f"md:{uid}:{eday}:{picks}:{k}")]
                               for k, (label, _) in enumerate(q[1])])
    return text, kb


def rotation_pick(scope, ids):
    """انتخاب نوبتی و بدون تکرار: از بین ids اولین آیتمی را برمی‌گرداند که در دور فعلی پخش نشده
    (به ترتیب شناسه). وقتی همه‌ی آیتم‌ها یک بار پخش شدند، دور از اول شروع می‌شود. وضعیت در
    دیتابیس نگه داشته می‌شود، پس با ری‌استارت/دیپلوی ربات هم از دست نمی‌رود."""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return None
    if len(ids) == 1:
        return ids[0]
    session = get_session()
    try:
        row = session.query(MediaRotation).filter(MediaRotation.scope == scope).with_for_update().first()
        played = set()
        if row and row.played:
            played = {int(x) for x in row.played.split(',') if x.strip().isdigit()}
        left = [i for i in ids if i not in played]
        if not left:                       # همه پخش شدن → دور تازه از اولین آیتم
            played = set()
            left = ids
        chosen = left[0]
        played = (played & set(ids)) | {chosen}
        value = ','.join(str(i) for i in sorted(played))
        if row:
            row.played = value; row.updated_at = now_utc()
        else:
            session.add(MediaRotation(scope=scope, played=value))
        session.commit()
        return chosen
    except Exception:
        session.rollback()
        logger.exception('rotation_pick failed (scope=%s)', scope)
        return random.choice(ids)
    finally:
        session.close()


def mood_pick_song(mood, uid):
    """آهنگی که به حال کاربر می‌خوره؛ اگه برای این حال آهنگی نبود از نزدیک‌ترین حال‌ها. None = هیچ آهنگی تو ربات نیست."""
    session = get_session()
    try:
        songs = [{'id': r.id, 'moods': set(x for x in (r.moods or '').split(',') if x), 'media_type': r.media_type,
                  'file_id': r.file_id, 'title': r.title or ''} for r in session.query(FoxMoodSong).all()]
    finally:
        session.close()
    if not songs:
        return None
    pool = []; scope = 'all'
    for mk in [mood] + FOX_MOOD_NEAR.get(mood, []):
        pool = [x for x in songs if mk in x['moods']]
        if pool:
            scope = mk
            break
    if not pool:
        pool = songs
    # نوبتی و بدون تکرار: تا همه‌ی آهنگ‌های این حال پخش نشدن تکراری نمیاد؛ بعدش از اول شروع می‌شه.
    chosen = rotation_pick(f'song:{scope}', [x['id'] for x in pool])
    return next((x for x in pool if x['id'] == chosen), pool[0])


def mood_is_start(text, chat_type):
    """«روباهیو حال» (تو گروه حتماً با اسم روباه؛ تو پیوی «حال» هم کافیه)."""
    n = _mood_norm(text)
    m = MOOD_START_RE.match(n)
    if not m:
        return False
    return chat_type == 'private' or n != m.group('x')


async def mood_start(update, context):
    msg = update.message; user = update.effective_user
    if not await require_membership(update, context):
        return
    now = _time.time()
    if now - _MOOD_START_AT.get(user.id, 0) < 15:
        return
    _MOOD_START_AT[user.id] = now
    if len(_MOOD_START_AT) > 5000:
        for k in sorted(_MOOD_START_AT, key=_MOOD_START_AT.get)[:2000]:
            _MOOD_START_AT.pop(k, None)
    session = get_session()
    try:
        has_songs = session.query(FoxMoodSong).count() > 0
    finally:
        session.close()
    if not has_songs:
        await msg.reply_text("🦊 هنوز پشتیبانی آهنگی برای این بخش اضافه نکرده؛ یه کم دیگه دوباره بیا 🎶", **reply_kwargs(msg)); return
    text, kb = mood_question_view(user.id, mood_today(), '')
    sent = await msg.reply_text(text, reply_markup=kb, **reply_kwargs(msg))


async def mood_button(update, context):
    q = update.callback_query
    m = re.fullmatch(r"md:(\d+):(\d+):([0-2]{0,4}):([0-2])", q.data or "")
    if not m:
        await q.answer(); return
    uid, eday, picks, k = int(m.group(1)), int(m.group(2)), m.group(3), m.group(4)
    if q.from_user.id != uid:
        await q.answer("⛔️ این سوال‌ها برای یکی دیگه‌ست؛ خودت بنویس «روباهیو حال» 🦊", show_alert=True); return
    qs = mood_questions_for(eday)
    if len(picks) >= len(qs):
        await q.answer(); return
    picks += k
    if len(picks) < len(qs):
        text, kb = mood_question_view(uid, eday, picks)
        await q.answer()
        try:
            await q.edit_message_text(text, reply_markup=kb)
        except BadRequest:
            pass
        return
    # جواب پنجم: آهنگ رو پیدا کن و بفرست
    key = (q.message.chat_id, q.message.message_id)
    if key in _MOOD_DONE:
        await q.answer(); return
    _MOOD_DONE[key] = 1
    while len(_MOOD_DONE) > 3000:
        _MOOD_DONE.popitem(last=False)
    mood = mood_result(qs, picks)
    emoji, label = FOX_MOODS[mood]
    song = mood_pick_song(mood, uid)
    if not song:
        await q.answer()
        try: await q.edit_message_text("🦊 هنوز آهنگی تو ربات نیست؛ به پشتیبانی بگو اضافه کنه 🎶")
        except BadRequest: pass
        return
    await q.answer("🎶 دارم آهنگت رو پیدا می‌کنم...")
    try:
        await q.edit_message_text(f"🦊 حالت شد: {emoji} {label}\n🎶 این آهنگ رو برات انتخاب کردم 👇")
    except BadRequest:
        pass
    caption = (f"🎵 {song['title']}\n\n" if song['title'] else "") + f"{emoji} حالت: {label}\nامیدوارم این حالتو خوب کنه🦊🥰"
    try:
        send = context.bot.send_audio if song['media_type'] == 'audio' else context.bot.send_document
        sent = await send(q.message.chat_id, song['file_id'], caption=caption[:1000], reply_to_message_id=q.message.message_id)
    except Exception:
        logger.exception('mood song send failed (id=%s)', song.get('id'))
        try: await q.edit_message_text("😅 نتونستم آهنگ رو بفرستم؛ به پشتیبانی بگو دوباره اضافه‌ش کنه.")
        except BadRequest: pass


def mood_is_audio(kind, mime):
    return kind == 'audio' or (kind == 'document' and (mime or '').lower().startswith('audio/'))


def mood_audio_title(media_msg):
    a = getattr(media_msg, 'audio', None); d = getattr(media_msg, 'document', None)
    if a is not None:
        title = ' - '.join(x for x in ((a.performer or '').strip(), (a.title or '').strip()) if x) or (a.file_name or '')
    else:
        title = (getattr(d, 'file_name', '') or '')
    return re.sub(r'\.(mp3|m4a|ogg|wav|flac)$', '', title, flags=re.I)[:100]


def mood_parse_moods(words):
    """لیست کلمه‌ها → (لیست حال‌های درست، اولین کلمه‌ی نامعتبر یا None)"""
    moods = []
    for w in words:
        w = (w or '').strip()
        if not w:
            continue
        mk = FOX_MOOD_WORDS.get(_mood_norm(w.replace('_', '').replace('\u200c', '')))
        if not mk:
            return moods, w
        if mk not in moods:
            moods.append(mk)
    return moods, None


def mood_song_upsert(kind, file_id, unique_id, moods, title, created_by, replace=False):
    """آهنگ رو با حال‌هاش ذخیره می‌کنه؛ اگه همین فایل قبلاً بوده حال‌ها ادغام می‌شن (replace=True: جایگزین). → (شماره، مجموع، حال‌های نهایی)"""
    session = get_session()
    try:
        row = session.query(FoxMoodSong).filter(FoxMoodSong.file_unique_id == unique_id).first() if unique_id else None
        if row:
            old = [x for x in (row.moods or '').split(',') if x]
            row.moods = ','.join(moods if replace else old + [x for x in moods if x not in old])
            if title and not row.title:
                row.title = title
        else:
            row = FoxMoodSong(moods=','.join(moods), media_type='audio' if kind == 'audio' else 'document', file_id=file_id,
                              file_unique_id=unique_id, title=title, created_by=created_by)
            session.add(row)
        session.commit(); rid = row.id
        final = [x for x in (row.moods or '').split(',') if x]
        total = session.query(FoxMoodSong).count()
    finally:
        session.close()
    return rid, total, final


async def fox_mood_song_add(update, context, media_msg, text):
    """ادمین: آهنگ حال: شاد، آروم (کپشنِ آهنگ یا ریپلای روی آهنگ)."""
    msg = update.message
    reply = lambda t: msg.reply_text(t, **reply_kwargs(msg))
    m = MOOD_ADD_RE.match((text or '').strip())
    info = fox_extract_media(media_msg)
    if not m:
        await reply("❌ فرمت اشتباهه.\n\n" + MOOD_USAGE); return
    if not info:
        await reply("❌ باید روی یه آهنگ ریپلای کنی، یا آهنگ رو با کپشن «آهنگ حال: شاد» بفرستی.\n\n" + MOOD_USAGE); return
    kind, file_id, unique_id, mime = info
    if not mood_is_audio(kind, mime):
        await reply("❌ این آهنگ (فایل صوتی) نیست. آهنگ رو به‌صورت Music یا فایل mp3 بفرست."); return
    words = re.split(r'[،,\s]+', m.group('m').replace('پر انرژی', 'پرانرژی'))
    moods, bad = mood_parse_moods(words)
    if bad:
        await reply(f"❌ «{bad}» حال نیست. حال‌های درست: " + "، ".join(v[1] for v in FOX_MOODS.values())); return
    if not moods:
        await reply("❌ حال رو بنویس.\n\n" + MOOD_USAGE); return
    title = mood_audio_title(media_msg)
    rid, total, final = mood_song_upsert(kind, file_id, unique_id, moods, title, update.effective_user.id)
    await reply(f"✅ 🎵 آهنگ اضافه شد! (شماره {rid})\n" + (f"📀 {title}\n" if title else "")
                + "🎭 حال: " + "، ".join(f"{FOX_MOODS[x][0]} {FOX_MOODS[x][1]}" for x in final)
                + f"\n\n📚 مجموع آهنگ‌ها: {total}\nحذف: حذف آهنگ حال {rid}")


# ── کانال آهنگ: آهنگ‌هایی که تو کانال (که ربات توش ادمینه) با هشتگ حال گذاشته می‌شن خودکار اضافه می‌شن ──
MOOD_CHANNEL_ENV = {int(x) for x in re.findall(r'-?\d+', os.getenv('MOOD_CHANNEL_IDS', ''))}
_MOOD_CH_CACHE = {'t': 0.0, 'ids': set()}
MOOD_CHANNEL_HELP = (
    "هر آهنگی (Music یا mp3) که تو این کانال بذاری و تو کپشنش هشتگ حال بنویسی خودکار به «روباهیو حال» اضافه می‌شه:\n"
    "#شاد #آروم #غمگین #پرانرژی #عاشقانه #عصبی (چند هشتگ = چند حال؛ ویرایش کپشن حال‌ها رو اصلاح می‌کنه)\n"
    "ربات با 👍 نشون می‌ده اضافه شد و با 🤔 یعنی هشتگ حال نداشت."
)


def mood_channel_ids():
    now = _time.time()
    if now - _MOOD_CH_CACHE['t'] > 60:
        session = get_session()
        try:
            ids = {int(r.chat_id) for r in session.query(FoxMoodChannel).all()}
        except Exception:
            logger.exception('load mood channels failed'); ids = set()
        finally:
            session.close()
        _MOOD_CH_CACHE.update(t=now, ids=ids | MOOD_CHANNEL_ENV)
    return _MOOD_CH_CACHE['ids']


def mood_channel_register(chat_id, title, added_by):
    session = get_session()
    try:
        row = session.get(FoxMoodChannel, chat_id)
        if row is None:
            session.add(FoxMoodChannel(chat_id=chat_id, title=title or '', added_by=added_by))
        else:
            row.title = title or row.title
        session.commit()
    finally:
        session.close()
    _MOOD_CH_CACHE['t'] = 0.0


async def mood_channel_member(update, context):
    """ربات تو یه کانال ادمین شد: فقط اگه اضافه‌کننده از ادمین‌های ربات باشه ثبتش می‌کنیم (نه هر کانالی)."""
    cm = update.my_chat_member
    if not cm or cm.chat.type != 'channel':
        return
    status = cm.new_chat_member.status
    if status in ('left', 'kicked'):
        session = get_session()
        try:
            row = session.get(FoxMoodChannel, cm.chat.id)
            if row:
                session.delete(row); session.commit()
        finally:
            session.close()
        _MOOD_CH_CACHE['t'] = 0.0
        return
    if status != 'administrator':
        return
    adder = cm.from_user
    if not adder or adder.id not in ADMIN_IDS:
        logger.info('mood channel ignored (added by non-admin): %s', cm.chat.id); return
    mood_channel_register(cm.chat.id, cm.chat.title, adder.id)
    try:
        await context.bot.send_message(adder.id, f"✅ کانال «{cm.chat.title}» برای «روباهیو حال» ثبت شد 🎶\n\n" + MOOD_CHANNEL_HELP)
    except Exception:
        pass


def mood_hashtag_moods(caption):
    """کپشن → (حال‌های درست از روی هشتگ‌ها). هشتگ ناشناس نادیده گرفته می‌شه."""
    moods = []
    for tag in re.findall(r'#([^\s#]+)', caption or ''):
        mk = FOX_MOOD_WORDS.get(_mood_norm(tag.replace('_', '').replace('\u200c', '')))
        if mk and mk not in moods:
            moods.append(mk)
    return moods


async def mood_channel_post(update, context):
    msg = update.channel_post or update.edited_channel_post
    if not msg or msg.chat_id not in mood_channel_ids():
        return
    info = fox_extract_media(msg)
    if not info or not mood_is_audio(info[0], info[3]):
        return
    kind, file_id, unique_id, mime = info
    moods = mood_hashtag_moods(msg.caption)
    react = '🤔'
    if moods:
        try:
            mood_song_upsert(kind, file_id, unique_id, moods, mood_audio_title(msg), None, replace=update.edited_channel_post is not None)
            react = '👍'
        except Exception:
            logger.exception('mood channel save failed')
    try:
        await context.bot.set_message_reaction(msg.chat_id, msg.message_id, reaction=react)
    except Exception:
        pass


async def fox_mood_media_caption(update, context):
    """ادمین تو پیوی فایل آهنگ رو با کپشن «آهنگ حال: شاد» فرستاده."""
    msg = update.message
    if not msg or not update.effective_user or not admin_only(update.effective_user.id):
        return
    if not fox_extract_media(msg):
        return
    cap = (msg.caption or '').strip()
    if MOOD_ADD_RE.match(cap):
        await fox_mood_song_add(update, context, msg, cap)


async def fox_mood_admin_command(update, context):
    """لیست آهنگ حال  /  حذف آهنگ حال <شماره>  /  آهنگ حال: شاد (ریپلای روی آهنگ)"""
    msg = update.message; text = re.sub(r'\s+', ' ', (msg.text or '').strip())
    reply = lambda t: msg.reply_text(t, **reply_kwargs(msg))
    if MOOD_LIST_RE.match(text):
        session = get_session()
        try:
            rows = [(r.id, r.title or 'بدون نام', [x for x in (r.moods or '').split(',') if x]) for r in session.query(FoxMoodSong).order_by(FoxMoodSong.id).all()]
        finally:
            session.close()
        if not rows:
            await reply("🎶 هنوز آهنگی برای «روباهیو حال» اضافه نشده.\n\n" + MOOD_USAGE); return
        lines = [f"{i}) 🎵 {t}\n    🎭 " + "، ".join(f"{FOX_MOODS[x][0]}{FOX_MOODS[x][1]}" for x in ms if x in FOX_MOODS) for i, t, ms in rows[-40:]]
        await reply(f"🎶 آهنگ‌های حال ({len(rows)} تا؛ آخرین ۴۰ تا):\n\n" + "\n\n".join(lines) + "\n\nحذف: حذف آهنگ حال <شماره>"); return
    m = MOOD_CHANNEL_RE.match(text)
    if m:
        if m.group(1):
            cid = int(m.group(1))
            try:
                ch = await context.bot.get_chat(cid)
                me = await context.bot.get_chat_member(cid, context.bot.id)
                if ch.type != 'channel' or me.status != 'administrator':
                    raise ValueError('not channel admin')
            except Exception:
                await reply("❌ کانال پیدا نشد یا ربات تو اون کانال ادمین نیست. اول ربات رو ادمین کانال کن."); return
            mood_channel_register(cid, ch.title, update.effective_user.id)
            await reply(f"✅ کانال «{ch.title}» ثبت شد 🎶\n\n" + MOOD_CHANNEL_HELP); return
        session = get_session()
        try:
            rows = [(r.chat_id, r.title or '') for r in session.query(FoxMoodChannel).all()]
        finally:
            session.close()
        lst = "\n".join(f"• {t} ({i})" for i, t in rows) or "هنوز کانالی ثبت نشده."
        await reply("📻 کانال‌های آهنگ:\n" + lst + "\n\n"
                    "ثبت: یه کانال (خصوصی هم می‌شه) بساز، ربات رو ادمینش کن (خودکار ثبت می‌شه؛ فقط وقتی تو ادمین ربات باشی).\n"
                    "اگه قبلاً ربات ادمین بوده: کانال آهنگ <آیدی عددی کانال، مثل -1001234567890>\n\n" + MOOD_CHANNEL_HELP); return
    m = MOOD_DEL_RE.match(text)
    if m:
        session = get_session()
        try:
            row = session.get(FoxMoodSong, int(m.group(1)))
            if not row:
                await reply("❌ همچین شماره‌ای پیدا نشد. «لیست آهنگ حال» رو ببین."); return
            session.delete(row); session.commit()
        finally:
            session.close()
        await reply("🗑 آهنگ حذف شد."); return
    await fox_mood_song_add(update, context, msg.reply_to_message, text)


# عبارت‌های دستور ربات (برای تشخیص اینکه پیام یک دستور است)
FOX_COMMAND_PHRASES = [
    "روبام", "روباش", "ایموجی روبی", "شکلک روبی", "گردونه", "چرخ شانس", "دوست روبی", "فرند روب", "دوست روباهیو", "کد هدیه", "کد جایزه",
    "لیدربرد", "لیدر برد", "شهر روبی", "شهر روباهیو", "شهر روباه", "شهردار روبی", "روباه", "روبی", "روباهیو",
    "زندان روبی", "زندان روباهیو", "قاچاق روبی", "قاچاق روباهیو", "شکار", "یخچال روبی", "کارخونه روبی", "کارخونه",
    "رفرال", "زیرمجموعه", "زیرمجموعه گیری", "بانک", "بانک روبی", "شاپ روبی", "فروشگاه روبی", "بازی روبی",
    "بازی های روبی", "کازینو روبی", "کازینو", "پیش بینی", "پیشبینی", "پیش بینی روبی", "پیشبینی روبی", "پیش بینی فوتبال", "روباهیو حال", "روب روب", "هور هور",
]
if CLAIM_KEYWORD and CLAIM_KEYWORD not in FOX_COMMAND_PHRASES:
    FOX_COMMAND_PHRASES.append(CLAIM_KEYWORD)
async def track_city_member_presence(update, context):
    """حضور اعضای گپ را برای شرط ۳ روز شهرداری ثبت می‌کند."""
    chat=update.effective_chat
    tg_user=update.effective_user
    if not chat or chat.type not in ("group","supergroup") or not tg_user or tg_user.is_bot:
        return
    session=get_session()
    try:
        row, _ = get_or_create_group_chat(session, chat.id, chat.title)
        presence=session.query(CityMemberPresence).filter_by(chat_id=chat.id,user_id=tg_user.id).first()
        now=now_utc()
        if presence:
            presence.last_seen_at=now
        else:
            session.add(CityMemberPresence(chat_id=chat.id,user_id=tg_user.id,first_seen_at=now,last_seen_at=now))
        session.commit()
    except Exception as e:
        session.rollback()
        logger.warning("track_city_member_presence failed: %s",e)
    finally:
        session.close()


# ---------- پشتیبانی مستقیم روبی ----------

SUPPORT_PANEL_TEXT = "🦊 بخش پشتیبانی را انتخاب کن:"

def support_panel_keyboard(uid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("📩 ارسال تیکت", callback_data=f"support:open:{uid}"),
        InlineKeyboardButton("🆔 آیدی پشتیبانی", url="https://t.me/escotch"),
    ]])

async def support_button(update, context):
    q=update.callback_query
    m=re.fullmatch(r"support:(open|cancel)(?::(\d+))?", q.data or "")
    if not m: return
    action,owner=m.group(1),m.group(2)
    if owner and int(owner) != q.from_user.id:
        await q.answer("⛔ این پنل برای کاربر دیگری است.", show_alert=True)
        return
    if action == "open":
        context.user_data["support_waiting"] = True
        context.user_data["support_panel_ref"] = (q.message.chat_id, q.message.message_id)
        await q.answer()
        await _safe_edit(
            q.message,
            "📩 متن تیکتت را بفرست؛ آیدی عددی و شناسه‌ات همراه پیام برای پشتیبانی ارسال می‌شود.",
            InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=f"support:cancel:{q.from_user.id}")]]),
        )
    else:
        context.user_data["support_waiting"] = False
        context.user_data.pop("support_panel_ref", None)
        await q.answer()
        await _safe_edit(q.message, SUPPORT_PANEL_TEXT, support_panel_keyboard(q.from_user.id))

async def support_admin_reply(update, context):
    """پاسخ ادمین به پیام پشتیبانی را به کاربر اصلی می‌رساند."""
    msg = update.message
    if not msg or not msg.reply_to_message or not admin_only(update.effective_user.id):
        return False
    mapping = context.application.bot_data.get("support_message_map", {})
    target_id = mapping.get(msg.reply_to_message.message_id)
    if not target_id:
        return False
    await context.bot.send_message(chat_id=int(target_id),
        text="📩 پاسخ پشتیبانی روبی:\n\n" + (msg.text or msg.caption or ""))
    await msg.reply_text("✅ پاسخ برای کاربر ارسال شد.")
    return True

async def support_text(update, context):
    """ثبت تیکت کاربر، ارسال به همه پشتیبان‌ها و نگه‌داشتن ارتباط پاسخ با کاربر."""
    if not update.message or not update.effective_user:
        return False
    text=(update.message.text or "").strip()
    if text in {"پشتیبانی", "پشتیبان", "ارتباط با پشتیبانی"}:
        # تیکت فقط بعد از زدن دکمه‌ی «ارسال تیکت» منتظر متن می‌شود، نه با خودِ باز شدن پنل.
        context.user_data["support_waiting"] = False
        context.user_data.pop("support_panel_ref", None)
        await update.message.reply_text(
            SUPPORT_PANEL_TEXT,
            reply_markup=support_panel_keyboard(update.effective_user.id),
            **reply_kwargs(update.message)
        )
        return True
    if not context.user_data.get("support_waiting"):
        return False
    ref=context.user_data.get("support_panel_ref")
    # متن تیکت فقط در همان چتی که پنل باز شده قبول می‌شود.
    if ref and update.effective_chat and update.effective_chat.id != ref[0]:
        return False

    context.user_data["support_waiting"] = False
    context.user_data.pop("support_panel_ref", None)
    u=update.effective_user
    username=("@" + u.username) if u.username else "ندارد"
    ticket_id=f"T{u.id}-{int(now_utc().timestamp())}"
    header=(
        f"📩 تیکت جدید پشتیبانی | {ticket_id}\n\n"
        f"🆔 آیدی عددی: {u.id}\n"
        f"👤 شناسه کاربری: {username}\n"
        f"📛 نام: {u.full_name}\n\n"
        f"💬 متن تیکت:\n{update.message.text or ''}\n\n"
        "↩️ برای پاسخ، روی همین پیام ریپلای کنید."
    )
    # صف داخلی برای جلوگیری از گم‌شدن تیکت در صورت خطای موقت ارسال
    queue=context.application.bot_data.setdefault("support_ticket_queue", [])
    queue.append({"ticket_id":ticket_id,"user_id":u.id,"username":username,"text":update.message.text or ""})
    delivered=0
    for aid in sorted(ADMIN_IDS):
        try:
            sent=await context.bot.send_message(chat_id=aid, text=header, disable_web_page_preview=True)
            context.application.bot_data.setdefault("support_message_map",{})[sent.message_id]=u.id
            delivered += 1
        except Exception as exc:
            logger.warning("support ticket delivery failed for admin %s: %s", aid, exc)
    if delivered:
        done_text="✅ تیکت برای پشتیبانی ارسال شد. در اسرع وقت جواب خواهد داد. منتظر بمانید."
    else:
        # تیکت در صف داخلی باقی می‌ماند تا با تنظیم صحیح ADMIN_IDS قابل پیگیری باشد.
        done_text="✅ تیکت شما ثبت شد و برای پشتیبانی در صف قرار گرفت. در اسرع وقت جواب خواهد داد. منتظر بمانید."
    # تأیید در همان پیام پنل پشتیبانی نوشته می‌شود؛ اگر آن پیام در دسترس نبود، پیام تازه.
    if ref:
        try:
            await context.bot.edit_message_text(chat_id=ref[0], message_id=ref[1], text=done_text, reply_markup=support_panel_keyboard(u.id))
            return True
        except BadRequest as e:
            logger.warning("support panel edit failed: %s", e)
    await update.message.reply_text(done_text, **reply_kwargs(update.message))
    return True

SICK_CMD_RE = re.compile(r'^(?:روباهیو|روباه|روبی)\s+مریض\s*کن$')

async def admin_make_sick_command(update, context):
    """پشتیبانی: ریپلای روی پیام یک کاربر + «روباهیو مریض کن» → روباهش درجا مریض می‌شود."""
    msg = update.message
    if not msg or not msg.text or not update.effective_user or not admin_only(update.effective_user.id):
        return
    text = re.sub(r'\s+', ' ', msg.text.replace('\u200c', ' ')).strip()
    if not SICK_CMD_RE.match(text):
        return
    reply = msg.reply_to_message
    if not reply or not reply.from_user:
        await msg.reply_text("🤒 برای مریض کردن روباه، روی پیام کاربر ریپلای کن و بنویس «روباهیو مریض کن».", **reply_kwargs(msg))
        raise ApplicationHandlerStop
    target_tg = reply.from_user
    err = None; target = None
    session = get_session()
    try:
        target = session.get(User, target_tg.id)
        if target_tg.is_bot or int(target_tg.id) in ADMIN_IDS:
            err = "❌ این کاربر ربات یا پشتیبانیه؛ روباهش مریض نمی‌شه."
        elif not target:
            err = "❌ این کاربر هنوز توی ربات ثبت‌نام نکرده."
        elif (target.level or 1) < FOX_UNLOCK_LEVEL:
            err = f"❌ روباه این کاربر هنوز باز نشده (از لول {FOX_UNLOCK_LEVEL} باز می‌شه)."
        elif vip_no_sickness(target):
            err = "🛡 این کاربر اسکین خون‌آشامی فعال داره و روباهش هیچ‌وقت مریض نمی‌شه."
        elif target.fox_sick_since:
            err = "🤒 روباه این کاربر از قبل مریضه."
        else:
            _start_fox_sickness(target, now_utc())
            session.commit()
            await send_fox_sick_panel(reply, target)
    finally:
        session.close()
    if err:
        await msg.reply_text(err, **reply_kwargs(msg))
    raise ApplicationHandlerStop


async def admin_message_router(update, context):
    """Single group-0 router for admin replies and admin panel text actions."""
    if await support_admin_reply(update, context):
        raise ApplicationHandlerStop
    if await admin_text(update, context):
        raise ApplicationHandlerStop
    # ادمین‌ها هم باید بتونن تیکت پشتیبانی خودشون رو بفرستن؛ چون این هندلر
    # در گروه ۰ زودتر از support_text اجرا می‌شه، اگه اینجا امتحانش نکنیم
    # پیام ادمین بدون هیچ پاسخی گم می‌شه. وقتی موفق می‌شه، پردازش را همینجا
    # با ApplicationHandlerStop متوقف می‌کنیم تا text_router (گروه ۲) دوباره
    # همون تیکت/پیام پشتیبانی را دوبار پردازش نکنه (باعث پیام تکراری می‌شد).
    if await support_text(update, context):
        raise ApplicationHandlerStop
    return False

async def handle_named_fox_text(update, context):
    """اگر کاربر نام روباه خودش را بنویسد، پنل روباه باز می‌شود.
    نمونه: «احمد» یا «احمد روباه» یا «روباه احمد».
    """
    if not update.message or not update.message.text:
        return False
    raw = update.message.text.strip()
    normalized = re.sub(r"\s+", " ", raw.replace("\u200c", " ")).strip().casefold()
    if not normalized or len(normalized) > 40:
        return False
    session = get_session()
    try:
        user = get_or_create_user(session, update.effective_user)
        name = (user.fox_name or "مکار").strip()
        name_norm = re.sub(r"\s+", " ", name.replace("\u200c", " ")).strip().casefold()
        candidates = {name_norm, f"{name_norm} روباه", f"روباه {name_norm}"}
        if normalized not in candidates:
            return False
    finally:
        session.close()
    await fox_command(update, context)
    return True

# ---------- غیرفعال‌سازی بخش‌های ربات در هر گپ (فقط پشتیبانی) ----------
# پشتیبانی (ADMIN_IDS) هیچ محدودیتی در هیچ بخش ربات ندارد و می‌تواند در هر گپی
# که ربات توشه با نوشتن «<اسم بخش> غیرفعال» آن بخش را فقط برای همان گپ خاموش کند
# و با «<اسم بخش> فعال» دوباره روشنش کند؛ این برای همه‌ی بخش‌های ربات کار می‌کند
# (نه فقط «روباه زخمی»).
FEATURE_DISPLAY_NAMES = {
    'injured_fox': 'روباه زخمی', 'casino': 'کازینو', 'games': 'بازی روبی',
    'marriage': 'ازدواج روبی', 'baby': 'نینی روبی', 'education': 'روباهیو درس',
    'hunt': 'شکار', 'smuggling': 'قاچاق روبی', 'jail': 'زندان روبی',
    'market': 'مارکت روبی', 'city': 'شهر روبی', 'bank': 'بانک روبی',
    'wheel': 'گردونه', 'referral': 'رفرال', 'leaderboard': 'لیدر برد',
    'friends': 'دوست روبی', 'gift_shop': 'شاپ روبی', 'gift_code': 'کد هدیه',
    'football': 'پیش بینی فوتبال', 'fridge': 'یخچال روبی', 'factory': 'کارخونه روبی',
    'mood': 'روباهیو حال', 'flag': 'پرچم', 'fox_panel': 'روباه', 'claim': 'روب روب',
    'city_mayor': 'شهردار روبی', 'emoji': 'ایموجی روبی',
    'lucky_bag': 'کیف روب پوینت', 'owl': 'جغد روبی',
}

# اسم‌های جایگزین که پشتیبانی ممکنه به‌جای اسم اصلی بنویسه (برای تشخیص دستور غیرفعال/فعال)
FEATURE_NAME_ALIASES = {
    'injured_fox': ['روباه زخمی'],
    'casino': ['کازینو', 'کازینو روبی'],
    'games': ['بازی روبی', 'بازی های روبی', 'بازی‌های روبی'],
    'marriage': ['ازدواج روبی', 'ازدواج'],
    'baby': ['نینی روبی', 'نینی روباه'],
    'education': ['روباهیو درس', 'آموزش روباهیو', 'درس'],
    'hunt': ['شکار'],
    'smuggling': ['قاچاق روبی', 'قاچاق روباهیو', 'قاچاق'],
    'jail': ['زندان روبی', 'زندان روباهیو'],
    'market': ['مارکت روبی', 'مارکت', 'بازار روبی'],
    'city': ['شهر روبی', 'شهر روباهیو'],
    'bank': ['بانک روبی', 'بانک'],
    'wheel': ['گردونه', 'چرخ شانس'],
    'referral': ['رفرال', 'زیرمجموعه گیری', 'زیرمجموعه'],
    'leaderboard': ['لیدر برد', 'لیدربرد'],
    'friends': ['دوست روبی', 'فرند روب', 'دوست روباهیو'],
    'gift_shop': ['شاپ روبی', 'فروشگاه روبی'],
    'gift_code': ['کد هدیه', 'کد جایزه'],
    'football': ['پیش بینی فوتبال', 'پیش بینی', 'پیش بینی روبی'],
    'fridge': ['یخچال روبی'],
    'factory': ['کارخونه روبی', 'کارخونه'],
    'mood': ['روباهیو حال'],
    'flag': ['پرچم'],
    'fox_panel': ['روباه', 'روبی', 'روباهیو'],
    'claim': ['روب روب', 'هور هور', 'عو عو'],
    'city_mayor': ['شهردار روبی', 'شهردار'],
    'lucky_bag': ['کیف روب پوینت', 'کیف پول روبی', 'کیف پول'],
    'emoji': ['ایموجی روبی', 'شکلک روبی'],
    'owl': ['جغد روبی', 'جغد'],
}

# متن‌های دقیقی که در پایین همین فایل برای رسیدن به هر بخش چک می‌شوند؛ اگر بخشی
# در یک گپ غیرفعال باشد، همین متن‌ها در آن گپ نادیده گرفته می‌شوند (انگار آن
# دستور اصلاً وجود ندارد).
FEATURE_TRIGGER_TEXTS = {
    'marriage': {"ازدواج روبی", "ازدواج روبی!", "💕 ازدواج روبی 💍"},
    'baby': {"نینی روبی", "نینی روباه", "🍼 نینی روبی"},
    'education': {"روباهیو درس", "روباهیو درس!", "طراحی سوال", "طراحی سؤال", "طرح سوال", "طرح سؤال", "✍️ طراحی سوال", "✍️ طراحی سؤال"},
    'flag': {"پرچم", "پرچم روباهیو", "🌍 پرچم"},
    'leaderboard': {"لیدر برد", "لیدربرد", "leaderboard", "Leaderboard"},
    'wheel': {"گردونه", "چرخ شانس", "🎡 گردونه", "🎡 چرخ شانس"},
    'friends': {"دوست روبی", "فرند روب", "دوست روباهیو", "فرند روبی", "friends"},
    'gift_code': {"کد هدیه", "کد جایزه", "gift code", "giftcode"},
    'city': {"شهر روبی", "شهر روباهیو", "شهر روباه", "🦊 شهر روبی", "شهر"},
    'market': {"مارکت روبی", "مارکت", "🛍 مارکت روبی"},
    'city_mayor': {"شهردار روبی", "شهردار", "🦁 شهردار روبی"},
    'fox_panel': {"روباه", "روباه روباه", "روبی", "روباهیو", "🦊 روباه", "🦊 روبی", "🦊 روباهیو"},
    'jail': {"زندان روبی", "زندان روباهیو", "⛓️ زندان روبی", "زندان"},
    'smuggling': {"قاچاق روبی", "قاچاق روباهیو", "🥷 قاچاق روبی", "🥷 قاچاق روباهیو", "قاچاق"},
    'hunt': {"شکار", "شکار!", "🏹 شکار"},
    'fridge': {"یخچال روبی", "🧊 یخچال روبی", "یخچال"},
    'factory': {"کارخونه روبی", "کارخونه روبی!", "کارخونه", "🏭 کارخونه روبی"},
    'referral': {"رفرال", "زیرمجموعه گیری", "زیر مجموعه گیری", "🔗 رفرال", "زیرمجموعه"},
    'bank': {"بانک", "بانک روبی", "🏦 بانک روبی"},
    'gift_shop': {"شاپ روبی", "فروشگاه روبی", "🎁 شاپ روبی", "🎁 فروشگاه روبی"},
    'friends': {"دوست روبی", "فرند روب", "دوست روباهیو", "فرند روبی", "friends", "دوست", "فرند"},
    'wheel': {"گردونه", "چرخ شانس", "🎡 گردونه", "🎡 چرخ شانس", "چرخ"},
    'games': {"بازی روبی", "بازی های روبی", "بازی‌های روبی", "🕹 بازی های روبی", "بازی"},
    'casino': {"کازینو روبی", "کازینو", "🃏 کازینو روبی"},
    'football': {"پیش بینی", "پیش بینی فوتبال", "پیش بینی روبی", "⚽ پیش بینی", "پیشبینی", "پیشبینی روبی"},
    'emoji': {"ایموجی روبی", "شکلک روبی"},
    'owl': {"جغد روبی", "جغد"},
}


def _feature_normalize(text):
    return re.sub(r"[\s\u200c]+", " ", (text or "").strip())


def get_disabled_features(chat_id):
    """ست کلید بخش‌های غیرفعال‌شده‌ی یک گپ."""
    session = get_session()
    try:
        row = session.get(GroupChat, chat_id)
        raw = (row.disabled_features or '') if row else ''
    except Exception:
        raw = ''
    finally:
        session.close()
    return {p.strip() for p in raw.split(',') if p.strip()}


def is_feature_disabled(chat_id, key):
    if not chat_id or not key:
        return False
    return key in get_disabled_features(chat_id)


def set_feature_disabled(chat_id, key, disabled):
    session = get_session()
    try:
        row, _ = get_or_create_group_chat(session, chat_id, 'گپ')
        current = {p.strip() for p in (row.disabled_features or '').split(',') if p.strip()}
        if disabled:
            current.add(key)
        else:
            current.discard(key)
        row.disabled_features = ','.join(sorted(current))
        session.commit()
    finally:
        session.close()


def feature_blocked(update, key):
    """آیا این بخش برای این گپ خاموش است؟ پشتیبانی (ADMIN_IDS) همیشه دسترسی کامل
    دارد و هیچ بخشی برایش محدود نمی‌شود."""
    chat = update.effective_chat
    user = update.effective_user
    if not chat or chat.type == 'private':
        return False
    if user and int(user.id) in ADMIN_IDS:
        return False
    return is_feature_disabled(chat.id, key)


def _feature_key_for_text(text):
    norm = _feature_normalize(text)
    for key, triggers in FEATURE_TRIGGER_TEXTS.items():
        if text in triggers or norm in triggers:
            return key
    return None


FEATURE_TOGGLE_RE = re.compile(r"^(?P<name>.+?)\s+(?P<state>غیرفعال|فعال)$")

# نگاشت اسم → کلید بخش برای دستور غیرفعال/فعال (طولانی‌ترین اسم اول تا اسم‌های
# هم‌پوشان با هم تداخل پیدا نکنن)
_FEATURE_NAME_TO_KEY = []
for _fkey, _fnames in FEATURE_NAME_ALIASES.items():
    for _fname in _fnames:
        _FEATURE_NAME_TO_KEY.append((_fname, _fkey))
_FEATURE_NAME_TO_KEY.sort(key=lambda x: -len(x[0]))


async def feature_toggle_command(update, context):
    """پشتیبانی با نوشتن «<اسم بخش> غیرفعال» یا «<اسم بخش> فعال» در هر گپی که ربات
    توشه، آن بخش را فقط برای همان گپ خاموش/روشن می‌کند. مثال: «روباه زخمی غیرفعال»."""
    msg = update.message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not msg.text or not chat or chat.type == 'private':
        return False
    if not user or int(user.id) not in ADMIN_IDS:
        return False
    text = _feature_normalize(msg.text)
    m = FEATURE_TOGGLE_RE.match(text)
    if not m:
        return False
    name = _feature_normalize(m.group('name'))
    disable = m.group('state') == 'غیرفعال'
    matched_key = None
    for candidate_name, key in _FEATURE_NAME_TO_KEY:
        if name == candidate_name:
            matched_key = key
            break
    if not matched_key:
        return False
    set_feature_disabled(chat.id, matched_key, disable)
    label = FEATURE_DISPLAY_NAMES.get(matched_key, name)
    if disable:
        await msg.reply_text(f"⛔️ بخش «{label}» در این گپ غیرفعال شد.", **reply_kwargs(msg))
    else:
        await msg.reply_text(f"✅ بخش «{label}» در این گپ دوباره فعال شد.", **reply_kwargs(msg))
    return True


_CMD_TRANSLATE = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه"})
_CMD_STRIP_RE = re.compile(r"[\u200d\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff\u064b-\u0652\u0640]")

def _cmd_norm(text):
    """متن دستور فارسی را برای مقایسه یکدست می‌کند (ی/ک عربی، نیم‌فاصله، علائم جهت، فاصله‌ها، علامت پایانی)."""
    t = (text or "").replace("\u200c", " ").translate(_CMD_TRANSLATE)
    t = _CMD_STRIP_RE.sub("", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t.rstrip("!.؟?،,… ").strip()

_EDU_TRIGGERS_NORM = {"روباهیو درس", "روباهیو درسی", "درس روباهیو", "آموزش روباهیو", "روباهیو آموزش"}

async def edu_early_handler(update, context):
    """مسیر مستقل «روباهیو درس» (گروه -7)؛ حتی اگر text_router به هر دلیل به آن نرسد."""
    m = update.message
    if not m or not m.text or _cmd_norm(m.text) not in _EDU_TRIGGERS_NORM: return
    if context.user_data.get("recovery_stage"): return
    try:
        if feature_blocked(update, "education"):
            return
        await education_command(update, context)
    except Exception:
        logger.exception("education early handler failed")
        try: await m.reply_text("❌ پنل درس الان باز نشد؛ چند لحظه بعد دوباره «روباهیو درس» را بنویس.", **reply_kwargs(m))
        except Exception: pass
    raise ApplicationHandlerStop

async def text_router(update, context):
    # «روباهیو درس» اول از همه بررسی می‌شود تا هیچ هندلر دیگری جلوی آن را نگیرد؛
    # در گروه لینک ورود به پیوی/مینی‌اپ می‌آید و در پیوی خود پنل درس باز می‌شود.
    try:
        _m = update.message
        if _m and _m.text and _cmd_norm(_m.text) in _EDU_TRIGGERS_NORM and not context.user_data.get("recovery_stage"):
            if feature_blocked(update, "education"):
                return
            await education_command(update, context)
            return
    except ApplicationHandlerStop:
        raise
    except Exception:
        logger.exception("education trigger failed")
    if await handle_recovery_text(update, context): return
    if await handle_fine_bank_text(update, context): return
    if await support_admin_reply(update, context): return
    if await support_text(update, context): return
    if await emoji_transfer_text(update, context): return
    if not update.message or not update.message.text: return
    if await handle_owl_catch_text(update, context): return
    if await bridge.handle_text(update, context): return
    if await feature_toggle_command(update, context): return
    if await handle_jail_memory_text(update, context): return
    if await handle_friend_text(update, context): return
    if await handle_gift_code_text(update, context): return
    if await handle_gift_text(update, context): return
    if await handle_points_text(update, context): return
    if await handle_bank_text(update, context): return
    if await handle_fox_rename_text(update, context): return
    if await handle_marriage_text(update, context): return
    if await handle_edu_question_text(update, context): return
    if await handle_plinko_entry_text(update, context): return
    if await handle_rocket_entry_text(update, context): return
    if await handle_casino_entry_text(update, context): return
    if await handle_market_text(update, context): return
    if await handle_city_donate_text(update, context): return
    text=update.message.text.strip()
    _feat_key = _feature_key_for_text(text)
    if _feat_key and feature_blocked(update, _feat_key):
        return
    if await handle_named_fox_text(update, context): return
    if text in {"ایموجی روبی", "شکلک روبی"}:
        await emoji_command(update, context); return
    if text in {"ازدواج روبی", "ازدواج روبی!", "💕 ازدواج روبی 💍"}: await marriage_command(update,context); return
    if text in {"نینی روبی", "نینی روباه", "🍼 نینی روبی"}: await baby_command(update,context); return
    if text in {"روباهیو درس", "روباهیو درس!"}:
        await education_command(update, context); return
    if text in {"طراحی سوال", "طراحی سؤال", "طرح سوال", "طرح سؤال", "✍️ طراحی سوال", "✍️ طراحی سؤال"}:
        if update.effective_chat and update.effective_chat.type != "private":
            me = await context.bot.get_me()
            await update.message.reply_text(
                "✍️ طراحی سؤال فقط در پیوی ربات انجام می‌شود.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✍️ طراحی سؤال در پیوی", url=f"https://t.me/{me.username}?start=design_question")]]),
                **reply_kwargs(update.message)
            )
        else:
            await start_design_question(update, context)
        return
    if text in {"پرچم", "پرچم روباهیو", "🌍 پرچم"}:
        await flag_command(update, context); return
    if text in FOX_CLAIM_ALIASES:
        await collect_fox_points(update,context); return
    if text in {"روبام","روبام!","روباش","روباش!"}: await roobam_command(update,context); return
    if text in {"گردونه", "چرخ شانس", "🎡 گردونه", "🎡 چرخ شانس"}: await wheel_command(update,context); return
    if text in {"دوست روبی","فرند روب","دوست روباهیو","فرند روبی","friends"}: await friends_command(update,context); return
    if text in {"کد هدیه","کد جایزه","gift code","giftcode"}: await gift_code_command(update,context); return
    if text in {"لیدر برد","لیدربرد","leaderboard","Leaderboard"}: await leaderboard_command(update,context); return
    if text in {"جغد روبی","جغد"}: await owl_command(update,context); return
    if text in {"شهر روبی","شهر روباهیو","شهر روباه","🦊 شهر روبی"}: await city_command(update,context); return
    if text in {"مارکت روبی","مارکت","🛍 مارکت روبی"}: await city_market_command(update,context); return
    if text in {"شهردار روبی","شهردار","🦁 شهردار روبی"}: await city_mayor_command(update,context); return
    if re.sub(r"\s+", " ", text) in {"روباه", "روباه روباه", "روبی", "روباهیو", "🦊 روباه", "🦊 روبی", "🦊 روباهیو"}:
        await fox_command(update, context); return
    if text in {"زندان روبی", "زندان روباهیو", "⛓️ زندان روبی"}:
        await jail_command(update, context); return
    if text in {"قاچاق روبی", "قاچاق روباهیو", "🥷 قاچاق روبی", "🥷 قاچاق روباهیو"}:
        await smuggling_command(update, context); return
    if text in {"شکار", "شکار!", "🏹 شکار"}:
        await hunt_command(update, context); return
    if text in {"یخچال روبی", "🧊 یخچال روبی"}:
        await fridge_command(update, context); return
    if text in {"کارخونه روبی", "کارخونه روبی!", "کارخونه", "🏭 کارخونه روبی"}:
        await factory_command(update, context); return
    if re.sub(r"[\s‌]+", " ", text) in {"رفرال", "زیرمجموعه گیری", "زیر مجموعه گیری", "🔗 رفرال", "زیرمجموعه"}:
        await referral_command(update, context); return
    if text in {"بانک", "بانک روبی", "🏦 بانک روبی"}:
        await bank_command(update, context); return
    if text in {"شاپ روبی", "فروشگاه روبی", "🎁 شاپ روبی", "🎁 فروشگاه روبی"}:
        await gift_shop_command(update, context); return
    if text in {"بازی روبی", "بازی های روبی", "بازی‌های روبی", "🕹 بازی های روبی"}:
        await ruby_games_command(update, context); return
    if text in {"کازینو روبی", "کازینو", "🃏 کازینو روبی"}:
        await casino_command(update, context); return
    if re.sub(r"[\s‌]+", " ", text) in {"پیش بینی", "پیش بینی فوتبال", "پیش بینی روبی", "⚽ پیش بینی", "پیشبینی", "پیشبینی روبی"}:
        await football_predict_command(update, context); return
    # انتقال روب پوینت 50 — فقط با ریپلای به گیرنده
    m = re.fullmatch(r"انتقال\s+روب\s+پوینت\s+([0-9۰-۹.,]+(?:k|کی|کا|m|م|میل)?)", text, re.I)
    if m:
        context.user_data["transfer_amount"] = m.group(1)
        await transfer_command(update, context); return
    # انتقال جغد 1 — فقط با ریپلای به گیرنده
    m = re.fullmatch(r"انتقال\s+جغد\s+([0-9۰-۹]+)", text, re.I)
    if m:
        context.user_data["owl_transfer_amount"] = m.group(1)
        await owl_transfer_command(update, context); return
    # حمله / اتک — فقط با ریپلای به فرد مورد نظر
    if text.strip().lower() in ATTACK_KEYWORDS:
        await attack_command(update, context); return
    # «روباهیو حال» → ۵ سوال و آهنگ مناسب حال کاربر
    if mood_is_start(text, update.effective_chat.type):
        await mood_start(update, context); return
    # مدیریت آهنگ‌های «روباهیو حال» (فقط ادمین، فقط پیوی)
    if update.effective_chat.type == "private" and admin_only(update.effective_user.id) and (
            MOOD_ADD_RE.match(text) or MOOD_LIST_RE.match(re.sub(r"\s+", " ", text)) or MOOD_DEL_RE.match(re.sub(r"\s+", " ", text))
            or MOOD_CHANNEL_RE.match(re.sub(r"\s+", " ", text))):
        await fox_mood_admin_command(update, context); return


async def persian_slash_router(update, context):
    """
    Telegram/Python-Telegram-Bot فقط command name های لاتین/ASCII را
    برای CommandHandler قبول می‌کند. بنابراین /روباه و سایر دستورهای
    فارسی را با MessageHandler پردازش می‌کنیم تا Railway موقع startup کرش نکند.
    """
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    # @BotUsername در انتهای command در گروه‌ها مجاز است.
    m = re.fullmatch(r"/(روباه(?:\s+روباه)?|روبی|روباهیو|شکار|یخچال|کارخونه(?:\s+روبی)?|روبام|روباش|لیدربرد|گردونه|چرخ|بازی(?:\s+روبی)?|کازینو(?:\s+روبی)?|شهر(?:\s+روبی)?|مارکت(?:\s+روبی)?|شهردار(?:\s+روبی)?|دوست(?:\s+روبی)?|فرند(?:\s+روب)?|قاچاق(?:\s+روبی|\s+روباهیو)?|زندان(?:\s+روبی|\s+روباهیو)?|رفرال|زیرمجموعه(?:\s+گیری)?|پرچم|بازیابی(?:\s+اکانت)?|قرعه(?:‌|\s)?کشی)(?:@\w+)?", text)
    if m:
        cmd = m.group(1)
        _slash_feat = _feature_key_for_text(cmd)
        if _slash_feat and feature_blocked(update, _slash_feat):
            return
        if cmd in {"روباه","روبی","روباهیو"}: await fox_command(update,context)
        elif cmd in {"کارخونه روبی","کارخونه"}: await factory_command(update,context)
        elif cmd in {"رفرال","زیرمجموعه","زیرمجموعه گیری"}: await referral_command(update,context)
        elif cmd in {"بازی روبی","بازی"}: await ruby_games_command(update,context)
        elif cmd in {"کازینو روبی","کازینو"}: await casino_command(update,context)
        elif cmd in {"مارکت روبی","مارکت"}: await city_market_command(update,context)
        elif cmd in {"گردونه","چرخ"}: await wheel_command(update,context)
        elif cmd in {"قاچاق روبی","قاچاق روباهیو","قاچاق"}: await smuggling_command(update,context)
        elif cmd in {"زندان روبی","زندان روباهیو","زندان"}: await jail_command(update,context)
        elif cmd=="شکار": await hunt_command(update,context)
        elif cmd=="یخچال": await fridge_command(update,context)
        elif cmd in {"روبام","روباش"}: await roobam_command(update,context)
        elif cmd in {"دوست روبی","دوست","فرند روب"}: await friends_command(update,context)
        elif cmd in {"کد هدیه","کد جایزه","giftcode"}: await gift_code_command(update,context)
        elif cmd in {"شهردار روبی","شهردار"}: await city_mayor_command(update,context)
        elif cmd == "پرچم": await flag_command(update,context)
        elif cmd in {"بازیابی اکانت","بازیابی"}: await recovery_command(update,context)
        elif cmd in {"قرعه‌کشی","قرعه کشی"}: await giveaway_command(update,context)
        elif cmd in {"شهر روبی","شهر"}: await city_command(update,context)
        else: await leaderboard_command(update,context)
        return

    # /انتقال روب پوینت 50 — انتقال همچنان فقط با Reply انجام می‌شود.
    m = re.fullmatch(r"/انتقال(?:@\w+)?(?:\s+روب\s+پوینت)?\s+([0-9,]+)", text)
    if m:
        context.user_data["transfer_amount"] = m.group(1)
        await transfer_command(update, context)



# ---------- بازیابی امن اکانت ----------
RECOVERY_TTL_SECONDS = 3 * 60 * 60
RECOVERY_CODE_LENGTH = 16

def _recovery_hash(code: str) -> str:
    secret = os.environ.get("RECOVERY_SECRET", BOT_TOKEN).encode("utf-8")
    return hmac.new(secret, code.encode("ascii"), hashlib.sha256).hexdigest()

def _new_recovery_code() -> str:
    return ''.join(secrets.choice("0123456789") for _ in range(RECOVERY_CODE_LENGTH))

def recovery_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔐 دریافت کد", callback_data="recovery:get")], [InlineKeyboardButton("⌨️ وارد کردن کد", callback_data="recovery:enter")]])

def recovery_text():
    return ("🔐 بازیابی اکانت\n\n"
            "هر کاربر یک کد بازیابی تصادفی دارد که فقط ۳ ساعت معتبر است. بعد از پایان ۳ ساعت، کد قبلی منقضی و یک کد تصادفی جدید برای همان کاربر ساخته می‌شود.\n\n"
            "⚠️ <b>هشدار خیلی مهم: کد بازیابی را به هیچ‌کس نده و برای هیچ‌کس ارسال نکن.</b>\n"
            "هرکس کد معتبر را داشته باشد می‌تواند همه اطلاعات اکانت را به حساب تلگرام خودش منتقل کند.\n\n⏳ اعتبار: ۳ ساعت")

async def recovery_command(update, context):
    if not update.message: return
    if update.effective_chat.type != "private":
        try:
            uname = getattr(context.bot, "username", None) or (await context.bot.get_me()).username
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔐 بازیابی اکانت در پیوی", url=f"https://t.me/{uname}?start=recovery")]])
            await update.message.reply_text("🔐 بازیابی اکانت فقط در پیوی ربات انجام می‌شود.", reply_markup=kb, **reply_kwargs(update.message))
        except Exception:
            logger.exception("recovery group notice failed")
        return
    await update.message.reply_text(recovery_text(), reply_markup=recovery_keyboard(), parse_mode="HTML", **reply_kwargs(update.message))

async def _get_or_rotate_recovery_code(session, user):
    now=now_utc(); exp=aware(user.recovery_code_expires_at)
    if user.recovery_code and exp and exp > now:
        # کد فعلی هنوز معتبر است؛ مطمئن می‌شویم ردیف تأییدش هم در جدول هست و باطل‌شده/منقضی نیست
        # (قبلاً کدِ نمایش‌داده‌شده با ردیف جدول هماهنگ نبود و موقع وارد کردن «منقضی» می‌شد).
        h=_recovery_hash(user.recovery_code)
        row=session.query(RecoveryCode).filter(RecoveryCode.code_hash==h).first()
        if row is None:
            session.add(RecoveryCode(owner_id=user.telegram_id, code_hash=h, expires_at=exp)); session.commit()
        elif row.used_at is not None or aware(row.expires_at) is None or aware(row.expires_at) <= now or row.owner_id != user.telegram_id:
            row.used_at=None; row.expires_at=exp; row.owner_id=user.telegram_id; session.commit()
        return user.recovery_code, exp
    code=_new_recovery_code(); exp=now+timedelta(seconds=RECOVERY_TTL_SECONDS)
    user.recovery_code=code; user.recovery_code_expires_at=exp
    session.query(RecoveryCode).filter(RecoveryCode.owner_id==user.telegram_id, RecoveryCode.used_at.is_(None)).update({"used_at":now}, synchronize_session=False)
    session.add(RecoveryCode(owner_id=user.telegram_id, code_hash=_recovery_hash(code), expires_at=exp)); session.commit()
    return code, exp

async def _recovery_show(q, context, text, parse_mode="HTML"):
    """پنل بازیابی را در همان پیام ویرایش می‌کند (دکمه‌های دریافت کد و وارد کردن کد همیشه کنار هم می‌مانند)."""
    kb=recovery_keyboard()
    try:
        await q.message.edit_text(text, reply_markup=kb, parse_mode=parse_mode)
        return True
    except BadRequest as e:
        if "not modified" in str(e).lower(): return True
        logger.warning("recovery panel edit failed: %s", e)
    except Exception:
        logger.exception("recovery panel edit failed")
    try:
        await context.bot.send_message(chat_id=q.from_user.id, text=text, reply_markup=kb, parse_mode=parse_mode)
        return True
    except Exception:
        logger.exception("recovery panel send failed")
    return False

async def recovery_callback(update, context):
    q=update.callback_query
    if not q: return
    if update.effective_chat is None or update.effective_chat.type!="private":
        await q.answer("🔐 بازیابی اکانت فقط در پیوی ربات کار می‌کند.", show_alert=True)
        return
    action=q.data.split(":",1)[1] if ":" in q.data else ""
    if action=="get":
        code=exp=None
        session=get_session()
        try:
            user=get_or_create_user(session, update.effective_user); code,exp=await _get_or_rotate_recovery_code(session,user)
        except Exception:
            session.rollback(); logger.exception("recovery: could not create code")
        finally: session.close()
        if not code:
            await q.answer("❌ ساخت کد انجام نشد؛ چند لحظه بعد دوباره امتحان کن.", show_alert=True)
            return
        context.user_data.pop("recovery_stage", None)
        total=max(60,int((exp-now_utc()).total_seconds())); hours=total//3600; mins=(total%3600)//60
        body=("🔐 بازیابی اکانت\n\n"
              f"🔑 کد بازیابی این اکانت:\n<code>{code}</code>\n\n⏳ اعتبار: حدود {hours} ساعت و {mins} دقیقه\n\n"
              "⚠️ <b>این کد را به هیچ‌کس ندهید.</b> هرکس آن را داشته باشد می‌تواند اطلاعات این اکانت را به حساب خودش منتقل کند.\n\n"
              "👤 اگر می‌خواهی اطلاعات یک اکانت دیگر را به همین حساب بیاوری، دکمه‌ی «وارد کردن کد» را بزن.")
        if await _recovery_show(q, context, body):
            await q.answer("کد فعال بازیابی آماده شد.")
        else:
            await q.answer(f"کد بازیابی: {code}", show_alert=True)
        return
    if action=="enter":
        context.user_data["recovery_stage"]="await_code"
        body=("⌨️ کد ۱۶ رقمی بازیابی را همین‌جا برای ربات بفرست.\n\n"
              "⚠️ <b>کد را فقط برای ربات بفرست و به هیچ‌کس نده.</b>\n"
              "با وارد کردن کد، اطلاعات اکانتِ صاحب کد به این حساب منتقل می‌شود.")
        await q.answer()
        await _recovery_show(q, context, body)
        return
    await q.answer()

def _transfer_all_user_data(session, source_id, target_id, recovery_row):
    if source_id==target_id: raise ValueError("source and target are identical")
    tables=[]
    for table in Base.metadata.sorted_tables:
        cols=[]
        for col in table.columns:
            for fk in col.foreign_keys:
                try:
                    if fk.column.table.name=="users" and fk.column.name=="telegram_id": cols.append(col.name); break
                except Exception: pass
        if cols and table.name!="users": tables.append((table,cols))
    try:
        from education import EducationProgress,EduUserQuestion
        tables += [(EducationProgress.__table__,["user_id"]),(EduUserQuestion.__table__,["author_id"])]
    except Exception: pass
    # هدف باید جای خود را به حساب بازیابی‌شده بدهد؛ داده‌های مالکیتی قبلی هدف حذف می‌شوند.
    seen=set()
    for table,cols in tables:
        if table.name in seen: continue
        seen.add(table.name)
        for col in cols: session.execute(table.delete().where(table.c[col]==target_id))
    # تمام داده‌های وابسته به حساب قدیمی به شناسه‌ی جدید منتقل می‌شوند.
    for table,cols in tables:
        for col in cols: session.execute(table.update().where(table.c[col]==source_id).values({col:target_id}))
    # شناسه‌های کاربر که در بعضی جدول‌ها FK رسمی ندارند اما به هویت کاربر مربوط‌اند.
    # این‌ها هم باید با بازیابی حساب به شناسه‌ی جدید منتقل شوند.
    extra_refs = {
        "group_chats": ("city_owner_id", "city_mayor_id"),
        "gift_codes": ("created_by",),
        "giveaways": ("created_by",),
        "giveaway_entries": ("inviter_id", "repeat_blocked_by"),
        "fox_mood_songs": ("created_by",),
        "fox_mood_channels": ("added_by",),
        "bank_transactions": ("counterparty_user_id",),
        "football_matches": ("created_by",),
        "gift_orders": ("recipient_id",),
        "points_purchases": ("recipient_id", "decided_by"),
        "referrals": ("decided_by",),
        "chat_bridges": ("requester_id", "partner_user_id", "ended_by"),
        "chat_bridge_messages": ("sender_id",),
        "bridge_bans": ("user_id", "banned_by"),
    }
    for table_name, cols in extra_refs.items():
        table = Base.metadata.tables.get(table_name)
        if table is None: continue
        for col in cols:
            if col in table.c:
                session.execute(table.update().where(table.c[col] == source_id).values({col: target_id}))
    source=session.get(User,source_id); target=session.get(User,target_id)
    if not source or not target: raise ValueError("account not found")
    for col in User.__table__.columns:
        n=col.name
        if n in {"telegram_id","username","first_name","recovery_code","recovery_code_expires_at"}: continue
        setattr(target,n,getattr(source,n))
    target.username=target.username or source.username; target.first_name=target.first_name or source.first_name
    target.recovery_code=None; target.recovery_code_expires_at=None
    if recovery_row: recovery_row.used_at=now_utc(); recovery_row.expires_at=now_utc()
    session.delete(source)

async def handle_recovery_text(update, context):
    if not update.message or update.effective_chat.type!="private" or context.user_data.get("recovery_stage")!="await_code": return False
    text=(update.message.text or "").strip()
    for a,b_ in zip("۰۱۲۳۴۵۶۷۸۹","0123456789"): text=text.replace(a,b_)
    for a,b_ in zip("٠١٢٣٤٥٦٧٨٩","0123456789"): text=text.replace(a,b_)
    text=re.sub(r"[\s\u200c\u200d\u200e\u200f\-–_]","",text)
    if not re.fullmatch(r"\d{16}",text):
        await update.message.reply_text("❌ کد باید دقیقاً ۱۶ رقم باشد. دوباره کد را بفرست (یا از پنل «بازیابی اکانت» دکمه‌ی وارد کردن کد را بزن).",**reply_kwargs(update.message)); return True
    session=get_session()
    try:
        now=now_utc(); row=None; owner=None; expired=False
        cand=session.query(RecoveryCode).filter(RecoveryCode.code_hash==_recovery_hash(text)).first()
        if cand is not None:
            ce=aware(cand.expires_at)
            if cand.used_at is None and ce is not None and ce>now:
                row=cand; owner=session.get(User,cand.owner_id)
            else: expired=True
        if owner is None:
            # راه دوم: خود کدِ ذخیره‌شده‌ی کاربر (اگر ردیف جدول با کد نمایش‌داده‌شده هماهنگ نباشد)
            u2=session.query(User).filter(User.recovery_code==text).first()
            if u2 is not None:
                e2=aware(u2.recovery_code_expires_at)
                if e2 is not None and e2>now: owner=u2; expired=False; row=cand if (cand is not None and cand.owner_id==u2.telegram_id) else None
                else: expired=True
        if owner is None:
            context.user_data.pop("recovery_stage",None)
            msg="❌ این کد منقضی یا باطل شده است. از اکانت قبلی دوباره «دریافت کد» را بزن." if expired else "❌ کد نامعتبر است. مطمئن شو همین ۱۶ رقم را از «دریافت کد» اکانت قبلی گرفته‌ای."
            await update.message.reply_text(msg,**reply_kwargs(update.message)); return True
        current=session.get(User,update.effective_user.id)
        if current and current.telegram_id==owner.telegram_id:
            context.user_data.pop("recovery_stage",None)
            await update.message.reply_text("ℹ️ این کد مربوط به همین اکانتی است که الان داخلش هستی. کد را باید از اکانت قبلی بگیری و اینجا وارد کنی.",**reply_kwargs(update.message)); return True
        context.user_data.pop("recovery_stage",None)
        if not current:
            current=User(telegram_id=update.effective_user.id,username=update.effective_user.username,first_name=update.effective_user.first_name); session.add(current); session.flush()
        source_id=owner.telegram_id
        _transfer_all_user_data(session,source_id,current.telegram_id,row)
        current.username=update.effective_user.username; current.first_name=update.effective_user.first_name
        session.commit()
        await update.message.reply_text("✅ <b>بازیابی کامل انجام شد.</b>\n\nهمه اطلاعات اکانت قبلی شامل موجودی‌ها، روباه، اسکین‌ها، بانک، پیشرفت درس و داده‌های وابسته به حساب منتقل شد.\n\n🔒 کد بلافاصله باطل شد.",parse_mode="HTML",**reply_kwargs(update.message))
    except Exception:
        session.rollback(); logger.exception("account recovery failed")
        context.user_data.pop("recovery_stage",None)
        await update.message.reply_text("❌ بازیابی انجام نشد؛ چون انتقال اتمیک است، اطلاعات هیچ‌کدام از حساب‌ها تغییر نکرده. دوباره امتحان کن.",**reply_kwargs(update.message))
    finally: session.close()
    return True


async def giveaway_command(update, context):
    if not update.message or update.effective_chat.type != "private":
        return
    if not await require_membership(update, context):
        return
    session = get_session()
    try:
        rows = session.query(Giveaway).filter(Giveaway.status == "active").order_by(Giveaway.ends_at.asc()).limit(10).all()
        if not rows:
            await update.message.reply_text("🎰 در حال حاضر قرعه‌کشی فعالی وجود ندارد.", **reply_kwargs(update.message))
            return
        lines = ["🎰 قرعه‌کشی‌های فعال", ""]
        buttons = []
        uname = await gw_bot_username(context.bot)
        for g in rows:
            lines.append(f"• {g.title}")
            buttons.append([InlineKeyboardButton(f"🎟 {g.title}", url=f"https://t.me/{uname}?start=gw_{g.id}")])
        await update.message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons), **reply_kwargs(update.message))
    finally:
        session.close()


async def on_error(update, context):
    """خطاهای کنترل‌نشده را واضح توی لاگ می‌نویسد (قبلاً هیچ error handler ثبت نشده بود)."""
    err = context.error
    if isinstance(err, Conflict):
        logger.error("⚠️ CONFLICT: یک نمونه‌ی دیگر از ربات با همین BOT_TOKEN دارد پولینگ می‌کند (سرور قبلی یا دیپلوی دوم). "
                     "فقط یکی باید روشن باشد؛ وگرنه آپدیت‌ها بین دو نمونه تقسیم می‌شود و ربات ناقص جواب می‌دهد.")
    elif isinstance(err, (NetworkError, TimedOut, RetryAfter)):
        logger.warning("Network/Telegram hiccup: %s", err)
    else:
        logger.error("Unhandled exception while processing update: %s", update, exc_info=err)


async def startup_selfcheck(application):
    """موقع بالا آمدن روی سرور جدید چند چیز مهم را چک و توی لاگ گزارش می‌کند."""
    bot = application.bot
    me = None
    try:
        me = await bot.get_me()
        logger.info("Bot identity: @%s (id %s)", me.username, me.id)
        wh = await bot.get_webhook_info()
        if wh.url:
            logger.warning("Webhook روی این توکن فعال بود (%s)؛ برای کار کردن پولینگ حذف شد.", wh.url)
            await bot.delete_webhook(drop_pending_updates=False)
    except Exception as exc:
        logger.exception("Startup check (getMe/webhook) failed — BOT_TOKEN اشتباه است؟ %s", exc)
    if not ADMIN_IDS:
        logger.warning("ADMIN_IDS خالی است؛ پنل ادمین/پشتیبانی و دستورهای پشتیبانی کار نمی‌کنند.")
    if me:
        for channel, _url, _label in get_required_channels(force=True):
            if not channel: continue
            try:
                m = await bot.get_chat_member(channel, me.id)
                if m.status not in ("administrator", "creator"):
                    logger.warning("ربات توی کانال %s ادمین نیست؛ چک عضویت اجباری برای همه خطا می‌دهد.", channel)
            except Exception as exc:
                logger.warning("نمی‌تونم کانال %s را چک کنم (%s)؛ مطمئن شو ربات ادمین همین کانال است و آیدی کانال درست است.", channel, exc)


async def post_init(application):
    """راه‌اندازی اولیه و تنظیم دکمهٔ مینی‌اپ کنار کادر پیام."""
    await startup_selfcheck(application)
    try: await selfbot.start_all(application)
    except Exception as exc: logger.warning("selfbot start_all failed: %s", exc)
    # منوی دستورها حذف شده؛ دکمهٔ کنار کادر پیام مستقیم مینی‌اپ را باز می‌کند.
    # خود دستورها (/start و ...) همچنان با تایپ کردن کار می‌کنند.
    url = miniapp_url()
    if not url.startswith("https://"):
        logger.warning("MINI_APP_URL is missing or not https; menu button left unchanged")
        return
    try:
        await application.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="🎄 مینی اپ", web_app=WebAppInfo(url=url))
        )
        await application.bot.delete_my_commands()
        await application.bot.delete_my_commands(scope=BotCommandScopeAllPrivateChats())
        logger.info("Mini app menu button configured: %s", url)
    except Exception as exc:
        logger.exception("Could not configure mini app menu button: %s", exc)


# ======================================================================
# 🎰 قرعه‌کشی: پشتیبانی لینک می‌سازه؛ کاربرها با تیکت و دعوت شرکت می‌کنن
# ======================================================================
from urllib.parse import quote as _gw_quote

GW_MAX_CHANNELS = 5
GW_MAX_TITLE = 60
GW_MAX_PRIZE = 120
GW_PARTICIPANT_PRESETS = [50, 100, 500, 1000, 5000]
GW_WINNER_PRESETS = [1, 2, 3, 5, 10]
GW_HOURS_PRESETS = [1, 6, 12, 24, 48, 72, 168]
GW_MAX_PARTICIPANTS = 1_000_000
GW_MAX_WINNERS = 100
GW_MAX_HOURS = 24 * 90
GW_CAPTCHA_MAX_FAILS = 3
GW_CAPTCHA_LOCK_SECONDS = 300
GW_CHECK_BATCH = 40          # هر دقیقه حداکثر این‌قدر شرکت‌کننده برای لفت‌دادن چک می‌شه
GW_PAGE = 10
_GW_TASKS = set()
GW_STATUS_LABEL = {'active': '🟢 فعال', 'drawing': '⏳ درحال قرعه‌کشی', 'finished': '✅ تمام‌شده', 'cancelled': '❌ لغوشده'}


# ---------- ابزارهای کمکی ----------
def gw_channels_of(g):
    try:
        data = json.loads(g.channels or '[]')
    except Exception:
        data = []
    return [c for c in data if isinstance(c, dict) and c.get('chat') not in (None, '')]


def gw_prizes_of(g):
    """جایزه‌ی هر برنده به ترتیب رتبه (برای قرعه‌کشی‌های قدیمی که یک جایزه‌ی مشترک دارن هم کار می‌کنه)."""
    try:
        p = json.loads(getattr(g, 'prizes', None) or '[]')
    except Exception:
        p = []
    p = [str(x) for x in p if str(x).strip()]
    n = max(1, int(g.winners_count or 1))
    if not p:
        p = [g.prize]
    if len(p) < n:
        p += [p[-1]] * (n - len(p))
    return p[:n]


def gw_prize_text(g, limit=10):
    p = gw_prizes_of(g)
    if len(set(p)) == 1:
        return f"🎁 جایزه هر برنده: {p[0]}" if len(p) > 1 else f"🎁 جایزه: {p[0]}"
    lines = ['🎁 جایزه‌ها:'] + [f"   {i}. {x}" for i, x in enumerate(p[:limit], 1)]
    if len(p) > limit:
        lines.append(f"   ... و {len(p) - limit} جایزه‌ی دیگه")
    return '\n'.join(lines)


def gw_prize_summary(prizes):
    return prizes[0] if len(set(prizes)) == 1 else ' | '.join(prizes)[:900]


def gw_reset_prizes_if_needed(d):
    if d.get('prizes') and d.get('winners') is not None and len(d['prizes']) != int(d['winners']):
        d.pop('prizes', None)
        d.pop('prize', None)
    d.pop('prizes_tmp', None)


def gw_announce(g, link):
    text = (f"🎰 {g.title}\n\n{gw_prize_text(g)}\n🏆 تعداد برنده: {g.winners_count}\n"
            f"⏳ زمان باقی‌مانده: {format_duration(gw_seconds_left(g))}\n\nبرای شرکت دکمه‌ی زیر رو بزن 👇")
    return text, InlineKeyboardMarkup([[InlineKeyboardButton('🎰 شرکت در قرعه‌کشی', url=link)]])


_GW_BC_RUNNING = set()


async def gw_broadcast_task(bot, gid, admin_chat, ids, text, kb):
    try:
        ok, fail = await broadcast_to_users(bot, ids, text, delay=0.05, reply_markup=kb)
        await notify_user_private(bot, admin_chat, f"✅ پیام همگانی قرعه‌کشی #{gid} تموم شد.\n📨 موفق: {ok:,}\n❌ ناموفق (بلاک/حذف/خروج ربات): {fail:,}")
    except Exception:
        logger.exception('giveaway broadcast failed')
    finally:
        _GW_BC_RUNNING.discard(gid)


def gw_seconds_left(g):
    return max(0, int((aware(g.ends_at) - now_utc()).total_seconds()))


def gw_is_open(g):
    return g is not None and g.status == 'active' and gw_seconds_left(g) > 0


def gw_hours_text(hours):
    hours = int(hours)
    if hours % 24 == 0:
        return f"{to_fa_digits(hours // 24)} روز"
    return f"{to_fa_digits(hours)} ساعت"


async def gw_bot_username(bot):
    try:
        if bot.username:
            return bot.username
    except Exception:
        pass
    try:
        return (await bot.get_me()).username
    except Exception:
        return "bot"


def gw_link(bot_username, gid, uid=None):
    base = f"https://t.me/{bot_username}?start=gw_{int(gid)}"
    return f"{base}_{int(uid)}" if uid else base


def gw_user_label(session, uid, admin=False):
    u = session.get(User, int(uid))
    if not u:
        return str(uid)
    name = strip_mentions(user_display_name(u))
    if not admin:
        return name
    extra = f" (@{u.username})" if u.username and u.username not in name else ""
    return f"{name}{extra} | {uid}"


# ---------- بررسی عضویت (سه‌حالته: True / False / None=نامشخص) ----------
async def gw_member_state(bot, chat, uid):
    """فقط وقتی تلگرام صریحاً بگه عضو نیست False می‌دیم؛ خطای موقت (قطعی، محدودیت نرخ، ...) = None،
    تا کسی به‌خاطر یک خطای شبکه از قرعه‌کشی حذف نشه."""
    try:
        m = await bot.get_chat_member(chat, int(uid))
    except BadRequest as e:
        low = str(e).lower()
        if 'user not found' in low or 'participant_id_invalid' in low:
            return False
        logger.warning("gw membership check failed for %s: %s", chat, e)
        return None
    except Exception as e:
        logger.warning("gw membership check failed for %s: %s", chat, e)
        return None
    st = getattr(m, 'status', '')
    if st in ('member', 'administrator', 'creator'):
        return True
    if st == 'restricted':
        return bool(getattr(m, 'is_member', False))
    return False


async def gw_missing_channels(bot, channels, uid):
    """(کانال‌هایی که عضو نیست، آیا بعضی‌ها نامشخص بودن؟)"""
    missing, unknown = [], False
    for c in channels:
        st = await gw_member_state(bot, c['chat'], uid)
        if st is False:
            missing.append(c)
        elif st is None:
            unknown = True
    return missing, unknown


# ---------- کپچای جمع ----------
def gw_make_captcha():
    rnd = random.SystemRandom()
    a, b = rnd.randint(3, 19), rnd.randint(3, 19)
    ans = a + b
    opts = {ans}
    while len(opts) < 6:
        v = ans + rnd.choice([-1, 1]) * rnd.randint(1, 7)
        if v > 0:
            opts.add(v)
    opts = list(opts)
    rnd.shuffle(opts)
    return a, b, ans, opts


# ---------- تیکت و رتبه‌بندی ----------
def gw_ranking(session, gid):
    """لیست شرکت‌کننده‌های فعال، مرتب‌شده بر اساس تیکت (بیشترین اول)."""
    entries = session.query(GiveawayEntry).filter(
        GiveawayEntry.giveaway_id == gid, GiveawayEntry.status == 'active').all()
    inv = {}
    for e in entries:
        if e.inviter_id:
            inv[e.inviter_id] = inv.get(e.inviter_id, 0) + 1
    rows = [{'uid': e.user_id, 'eid': e.id, 'invited': inv.get(e.user_id, 0), 'tickets': 1 + inv.get(e.user_id, 0)}
            for e in entries]
    rows.sort(key=lambda r: (-r['tickets'], r['eid']))
    return rows


def gw_tickets_of(session, gid, uid):
    """(تیکت‌ها، تعداد دعوت‌شده‌های فعال) برای یک کاربر."""
    entry = session.query(GiveawayEntry).filter(
        GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == int(uid)).first()
    invited = session.query(GiveawayEntry).filter(
        GiveawayEntry.giveaway_id == gid, GiveawayEntry.inviter_id == int(uid),
        GiveawayEntry.status == 'active').count()
    own = 1 if (entry and entry.status == 'active') else 0
    return own + invited, invited


def gw_active_count(session, gid):
    return session.query(GiveawayEntry).filter(
        GiveawayEntry.giveaway_id == gid, GiveawayEntry.status == 'active').count()


# ======================================================================
# پنل پشتیبانی: ساخت لینک قرعه‌کشی
# ======================================================================
def gw_draft_complete(d):
    return bool(d.get('title') and d.get('channels') and d.get('max') is not None and d.get('top') is not None
                and d.get('prizes') and d.get('winners') is not None and len(d['prizes']) == int(d['winners']) and d.get('hours') is not None)


def gw_draft_prizes_text(d, na):
    p = d.get('prizes')
    if not p:
        return na if d.get('winners') is not None else '❌ اول تعداد برنده رو تنظیم کن'
    return ''.join(f"\n   {i}. {x}" for i, x in enumerate(p[:10], 1)) + (f"\n   ... و {len(p) - 10} مورد دیگه" if len(p) > 10 else '')


def gw_create_panel(d):
    na = '❌ تنظیم نشده'
    chans = d.get('channels') or []
    chan_txt = ('، '.join(c.get('title') or str(c['chat']) for c in chans)) if chans else na
    top = d.get('top')
    top_txt = na if top is None else ('✅ بله' if top else '❌ خیر')
    lines = ['🎰 ساخت لینک قرعه‌کشی', '',
             f"📝 اسم قرعه‌کشی: {d.get('title') or na}",
             f"📢 کانال‌های اجباری: {chan_txt}",
             f"👥 تعداد شرکت‌کننده: {(str(d['max']) + ' نفر') if d.get('max') is not None else na}",
             f"🏆 نمایش لیست برترین‌ها برای کاربرها: {top_txt}",
             f"🥇 تعداد برنده: {(str(d['winners']) + ' نفر') if d.get('winners') is not None else na}",
             f"🎁 جایزه‌ها: {gw_draft_prizes_text(d, na)}",
             f"⏳ زمان قرعه‌کشی: {gw_hours_text(d['hours']) if d.get('hours') is not None else na}", '']
    if gw_draft_complete(d):
        lines.append('✅ همه‌ی موارد تنظیم شد؛ «ساخت لینک» رو بزن.')
    else:
        lines.append('هر گزینه رو بزن و تنظیم کن؛ بعد از تکمیل همه، دکمه‌ی ساخت لینک میاد.')
    mark = lambda ok: '✅' if ok else '▫️'
    rows = [
        [InlineKeyboardButton(f"{mark(bool(d.get('title')))} 📝 اسم قرعه‌کشی", callback_data='gwc:opt:title')],
        [InlineKeyboardButton(f"{mark(bool(chans))} 📢 کانال‌های اجباری", callback_data='gwc:opt:channels')],
        [InlineKeyboardButton(f"{mark(d.get('max') is not None)} 👥 تعداد شرکت‌کننده", callback_data='gwc:opt:max')],
        [InlineKeyboardButton(f"{mark(top is not None)} 🏆 نمایش لیست برترین‌ها", callback_data='gwc:opt:top')],
        [InlineKeyboardButton(f"{mark(d.get('winners') is not None)} 🥇 تعداد برنده", callback_data='gwc:opt:winners')],
        [InlineKeyboardButton(f"{mark(bool(d.get('prizes')))} 🎁 جایزه‌ی هر برنده", callback_data='gwc:opt:prize')],
        [InlineKeyboardButton(f"{mark(d.get('hours') is not None)} ⏳ زمان قرعه‌کشی", callback_data='gwc:opt:hours')],
    ]
    if gw_draft_complete(d):
        rows.append([InlineKeyboardButton('🎰 ساخت لینک', callback_data='gwc:create')])
    rows.append([InlineKeyboardButton('❌ انصراف', callback_data='gwc:cancel')])
    return '\n'.join(lines), InlineKeyboardMarkup(rows)


GW_INPUT_PROMPTS = {
    'title': '📝 اسم قرعه‌کشی رو بفرست (حداکثر ۶۰ کاراکتر).\nمثال: قرعه‌کشی ۱۰۰ هزار روب‌پوینتی',
    'channels': ('📢 کانال‌های اجباری این قرعه‌کشی رو بفرست؛ هر کانال توی یک خط (حداکثر ۵ کانال).\n\n'
                 '• کانال عمومی: @username یا https://t.me/username\n'
                 '• کانال خصوصی: آیدی عددی + لینک دعوت توی یک خط\n'
                 '  مثال: -1001234567890 https://t.me/+AbCdEf\n\n'
                 '⚠️ ربات باید توی همه‌ی این کانال‌ها ادمین باشه، وگرنه نمی‌تونه عضویت رو چک کنه.'),
    'max': '👥 تعداد شرکت‌کننده رو به‌صورت عدد بفرست. مثال: 300',
    'winners': '🥇 تعداد برنده‌ها رو به‌صورت عدد بفرست. مثال: 3',
    'hours': '⏳ مدت قرعه‌کشی رو بر حسب «ساعت» بفرست (از لحظه‌ی ساخت لینک). مثال: 48',
}


def gw_create_submenu(field):
    back = [InlineKeyboardButton('🔙 بازگشت', callback_data='gwc:home')]
    if field == 'channels':
        rows = [[InlineKeyboardButton('📌 همون کانال‌های اجباریِ خود ربات', callback_data='gwc:chdef')],
                [InlineKeyboardButton('✍️ نوشتن کانال‌ها', callback_data='gwc:set:channels:custom')], back]
        return '📢 کانال‌های اجباری قرعه‌کشی از کجا بیاد؟', InlineKeyboardMarkup(rows)
    if field == 'max':
        row = [InlineKeyboardButton(f'{n:,}', callback_data=f'gwc:set:max:{n}') for n in GW_PARTICIPANT_PRESETS]
        return '👥 حداکثر چند نفر بتونن شرکت کنن؟', InlineKeyboardMarkup([row, [InlineKeyboardButton('✍️ عدد دلخواه', callback_data='gwc:set:max:custom')], back])
    if field == 'top':
        rows = [[InlineKeyboardButton('✅ بله، نمایش بده', callback_data='gwc:set:top:1'),
                 InlineKeyboardButton('❌ خیر', callback_data='gwc:set:top:0')], back]
        return '🏆 لیست برترین‌ها (بیشترین تیکت) برای کاربرها هم نمایش داده بشه؟\n(پشتیبانی همیشه لیست رو می‌بینه.)', InlineKeyboardMarkup(rows)
    if field == 'winners':
        row = [InlineKeyboardButton(str(n), callback_data=f'gwc:set:winners:{n}') for n in GW_WINNER_PRESETS]
        return '🥇 چند نفر برنده داشته باشیم؟', InlineKeyboardMarkup([row, [InlineKeyboardButton('✍️ عدد دلخواه', callback_data='gwc:set:winners:custom')], back])
    if field == 'hours':
        rows, row = [], []
        for h in GW_HOURS_PRESETS:
            row.append(InlineKeyboardButton(gw_hours_text(h), callback_data=f'gwc:set:hours:{h}'))
            if len(row) == 3:
                rows.append(row); row = []
        if row:
            rows.append(row)
        rows.append([InlineKeyboardButton('✍️ دلخواه (ساعت)', callback_data='gwc:set:hours:custom')])
        return '⏳ قرعه‌کشی چند ساعت دیگه انجام بشه؟', InlineKeyboardMarkup(rows + [back])
    return GW_INPUT_PROMPTS.get(field, ''), InlineKeyboardMarkup([back])


async def gw_show_create_panel(context, chat_id, message_id, d, fallback_message=None):
    text, kb = gw_create_panel(d)
    if chat_id and message_id:
        try:
            await context.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, reply_markup=kb)
            return
        except BadRequest as e:
            if 'not modified' in str(e).lower():
                return
        except Exception:
            pass
    if fallback_message is not None:
        sent = await fallback_message.reply_text(text, reply_markup=kb)
        d['panel'] = (sent.chat_id, sent.message_id)


def gw_prize_prompt(d):
    n = int(d['winners'])
    k = len(d.get('prizes_tmp') or []) + 1
    left = n - k + 1
    extra = f"\n\n💡 می‌تونی همه‌ی {left} جایزه‌ی باقی‌مونده رو هم یکجا بفرستی؛ هر جایزه توی یک خط." if left > 1 else ''
    return f"🎁 جایزه‌ی نفر {k} (از {n}) رو بنویس (حداکثر {GW_MAX_PRIZE} کاراکتر).\nمثال: ۱۰۰٬۰۰۰ روب‌پوینت{extra}"


def gw_clear_input_state(context):
    if str(context.user_data.get('admin_action', '')).startswith('gw_input:'):
        context.user_data.pop('admin_action', None)


async def gw_parse_channels(bot, text):
    """متن چندخطی کانال‌ها → (لیست کانال‌های معتبر، لیست خطاها). ربات باید توی هر کانال ادمین باشه."""
    channels, errors, seen = [], [], set()
    me = None
    for raw in (text or '').replace('،', '\n').split('\n'):
        line = raw.strip()
        if not line:
            continue
        toks = line.split()
        tok, link = toks[0], (toks[1] if len(toks) > 1 else '')
        chat, url = None, ''
        m = re.fullmatch(r'(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,})/?', tok)
        if re.fullmatch(r'@[A-Za-z][A-Za-z0-9_]{3,}', tok):
            chat, url = tok, f"https://t.me/{tok[1:]}"
        elif m:
            chat, url = '@' + m.group(1), f"https://t.me/{m.group(1)}"
        elif re.fullmatch(r'-?\d{5,}', tok):
            chat = int(tok)
            if re.fullmatch(r'(?:https?://)?(?:t\.me|telegram\.me)/\S+', link):
                url = link if link.startswith('http') else 'https://' + link
            else:
                errors.append(f"❌ {tok}: برای کانال خصوصی لینک دعوت هم بنویس (مثلاً: {tok} https://t.me/+AbCdEf)")
                continue
        else:
            errors.append(f"❌ «{line[:40]}» شبیه آیدی/لینک کانال نیست.")
            continue
        if chat in seen:
            continue
        seen.add(chat)
        try:
            chat_obj = await bot.get_chat(chat)
            if me is None:
                me = await bot.get_me()
            bm = await bot.get_chat_member(chat, me.id)
        except Exception as e:
            errors.append(f"❌ {tok}: کانال پیدا نشد یا ربات توش نیست ({str(e)[:50]})")
            continue
        if getattr(bm, 'status', '') not in ('administrator', 'creator'):
            errors.append(f"❌ {tok}: ربات توی این کانال ادمین نیست.")
            continue
        channels.append({'chat': chat, 'url': url, 'title': (getattr(chat_obj, 'title', None) or str(chat))[:40]})
    if len(channels) > GW_MAX_CHANNELS:
        errors.append(f"❌ حداکثر {GW_MAX_CHANNELS} کانال مجازه.")
        channels = channels[:GW_MAX_CHANNELS]
    return channels, errors


async def gw_start_create(update, context):
    q = update.callback_query
    context.user_data.pop('admin_action', None)
    context.user_data['gw_draft'] = {}
    text, kb = gw_create_panel(context.user_data['gw_draft'])
    sent = await q.message.reply_text(text, reply_markup=kb)
    context.user_data['gw_draft']['panel'] = (sent.chat_id, sent.message_id)


async def gw_create_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id):
        await q.answer('دسترسی نداری.', show_alert=True)
        return
    await q.answer()
    parts = q.data.split(':')
    action = parts[1] if len(parts) > 1 else ''
    d = context.user_data.setdefault('gw_draft', {})
    d['panel'] = (q.message.chat_id, q.message.message_id)

    if action == 'cancel':
        context.user_data.pop('gw_draft', None)
        gw_clear_input_state(context)
        await q.message.edit_text('❌ ساخت قرعه‌کشی لغو شد.')
        return
    if action == 'home':
        gw_clear_input_state(context)
        text, kb = gw_create_panel(d)
        await q.message.edit_text(text, reply_markup=kb)
        return
    if action == 'opt' and len(parts) == 3 and parts[2] in ('title', 'channels', 'max', 'top', 'prize', 'winners', 'hours'):
        field = parts[2]
        if field == 'prize':
            if d.get('winners') is None:
                await q.answer('اول تعداد برنده رو تنظیم کن، بعد جایزه‌ی هر برنده رو.', show_alert=True)
                return
            d['prizes_tmp'] = []
            context.user_data['admin_action'] = 'gw_input:prize'
            await q.message.edit_text(gw_prize_prompt(d), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='gwc:home')]]))
            return
        if field == 'title':
            context.user_data['admin_action'] = f'gw_input:{field}'
            await q.message.edit_text(GW_INPUT_PROMPTS[field], reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='gwc:home')]]))
            return
        text, kb = gw_create_submenu(field)
        await q.message.edit_text(text, reply_markup=kb)
        return
    if action == 'chdef':
        chans = []
        for chat, url, label in get_required_channels(force=True):
            if chat:
                chans.append({'chat': chat, 'url': url or '', 'title': str(chat).lstrip('@')[:40]})
        if not chans:
            await q.answer('کانال اجباری برای خود ربات تنظیم نشده.', show_alert=True)
            return
        d['channels'] = chans
        text, kb = gw_create_panel(d)
        await q.message.edit_text(text, reply_markup=kb)
        return
    if action == 'set' and len(parts) == 4:
        field, value = parts[2], parts[3]
        if field not in ('channels', 'max', 'top', 'winners', 'hours'):
            return
        if value == 'custom':
            context.user_data['admin_action'] = f'gw_input:{field}'
            await q.message.edit_text(GW_INPUT_PROMPTS[field], reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data='gwc:home')]]))
            return
        if not value.isdigit():
            return
        n = int(value)
        if field == 'max' and 1 <= n <= GW_MAX_PARTICIPANTS:
            d['max'] = n
        elif field == 'top' and n in (0, 1):
            d['top'] = n
        elif field == 'winners' and 1 <= n <= GW_MAX_WINNERS:
            d['winners'] = n
            gw_reset_prizes_if_needed(d)
        elif field == 'hours' and 1 <= n <= GW_MAX_HOURS:
            d['hours'] = n
        else:
            return
        text, kb = gw_create_panel(d)
        await q.message.edit_text(text, reply_markup=kb)
        return
    if action == 'create':
        await gw_create(update, context, d)


async def gw_handle_input(update, context, field, text):
    d = context.user_data.setdefault('gw_draft', {})
    msg = update.message

    async def retry(err):
        context.user_data['admin_action'] = f'gw_input:{field}'
        await msg.reply_text(err + '\n\nدوباره بفرست یا از پنل «بازگشت» رو بزن.', **reply_kwargs(msg))

    raw = (text or '').strip()
    if field == 'title':
        if not (1 <= len(raw) <= GW_MAX_TITLE):
            await retry(f'❌ اسم باید بین ۱ تا {GW_MAX_TITLE} کاراکتر باشه.')
            return
        d['title'] = raw
    elif field == 'prize':
        if d.get('winners') is None:
            await retry('❌ اول تعداد برنده رو تنظیم کن.')
            return
        n = int(d['winners'])
        tmp = d.setdefault('prizes_tmp', [])
        lines = [l.strip() for l in raw.split('\n') if l.strip()]
        if not lines or any(len(l) > GW_MAX_PRIZE for l in lines):
            await retry(f'❌ هر جایزه باید بین ۱ تا {GW_MAX_PRIZE} کاراکتر باشه.')
            return
        if len(lines) > 1 and len(lines) != n - len(tmp):
            await retry(f'❌ باید دقیقاً {n - len(tmp)} جایزه (هر کدوم توی یک خط) بفرستی، یا یکی‌یکی بفرست.')
            return
        tmp.extend(lines)
        if len(tmp) < n:
            context.user_data['admin_action'] = 'gw_input:prize'
            await msg.reply_text(gw_prize_prompt(d), **reply_kwargs(msg))
            return
        d['prizes'] = list(tmp)
        d['prize'] = gw_prize_summary(d['prizes'])
        d.pop('prizes_tmp', None)
    elif field == 'channels':
        wait = await msg.reply_text('⏳ دارم کانال‌ها رو چک می‌کنم...')
        channels, errors = await gw_parse_channels(context.bot, raw)
        try:
            await wait.delete()
        except Exception:
            pass
        if errors:
            await retry('\n'.join(errors))
            return
        if not channels:
            await retry('❌ هیچ کانال معتبری پیدا نشد.')
            return
        d['channels'] = channels
    else:
        try:
            n = parse_amount(raw)
        except Exception:
            await retry('❌ فقط عدد بفرست.')
            return
        if field == 'max':
            if not (1 <= n <= GW_MAX_PARTICIPANTS):
                await retry(f'❌ عدد باید بین ۱ تا {GW_MAX_PARTICIPANTS:,} باشه.')
                return
            d['max'] = int(n)
        elif field == 'winners':
            if not (1 <= n <= GW_MAX_WINNERS):
                await retry(f'❌ تعداد برنده باید بین ۱ تا {GW_MAX_WINNERS} باشه.')
                return
            d['winners'] = int(n)
            gw_reset_prizes_if_needed(d)
        elif field == 'hours':
            if not (1 <= n <= GW_MAX_HOURS):
                await retry(f'❌ مدت باید بین ۱ تا {GW_MAX_HOURS} ساعت باشه.')
                return
            d['hours'] = int(n)
        else:
            return
    chat_id, message_id = d.get('panel', (None, None))
    await gw_show_create_panel(context, chat_id, message_id, d, fallback_message=msg)


async def gw_create(update, context, d):
    q = update.callback_query
    if not gw_draft_complete(d):
        await q.answer('اول همه‌ی گزینه‌ها رو تنظیم کن.', show_alert=True)
        return
    session = get_session()
    try:
        g = Giveaway(
            title=d['title'], prize=d['prize'], prizes=json.dumps(d['prizes'], ensure_ascii=False), winners_count=int(d['winners']), max_participants=int(d['max']),
            show_top=int(d['top']), channels=json.dumps(d['channels'], ensure_ascii=False),
            created_by=q.from_user.id, created_at=now_utc(),
            ends_at=now_utc() + timedelta(hours=int(d['hours'])), status='active',
            no_repeat_invites=1,      # قرعه‌کشی‌های جدید: یک نفر فقط یک‌بار برای یک دعوت‌کننده تیکت می‌شه
        )
        session.add(g)
        session.commit()
        gid = g.id
        title, prize_txt = g.title, gw_prize_text(g)
    except Exception:
        session.rollback()
        logger.exception('giveaway create failed')
        await q.answer('❌ ساخت قرعه‌کشی ناموفق بود.', show_alert=True)
        return
    finally:
        session.close()
    uname = await gw_bot_username(context.bot)
    link = gw_link(uname, gid)
    context.user_data.pop('gw_draft', None)
    gw_clear_input_state(context)
    await q.message.edit_text(
        f"✅ قرعه‌کشی ساخته شد!\n\n🎰 {title}\n{prize_txt}\n🏆 برنده‌ها: {d['winners']} نفر\n"
        f"👥 ظرفیت: {d['max']:,} نفر\n⏳ مدت: {gw_hours_text(d['hours'])}\n\n"
        f"🔗 لینک قرعه‌کشی:\n{link}\n\nاین لینک رو برای کاربرها بفرست.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton('📢 ارسال لینک در کانال‌های اجباری', callback_data=f'gwa:postch:{gid}')],
            [InlineKeyboardButton('📣 پیام همگانی قرعه‌کشی (گپ / پیوی)', callback_data=f'gwa:bc:{gid}')],
            [InlineKeyboardButton('🏆 مدیریت و لیست برترین‌ها', callback_data=f'gwa:view:{gid}')],
            [InlineKeyboardButton('🔙 پنل مدیریت', callback_data='admin:back')]]))


# ======================================================================
# پنل پشتیبانی: مدیریت قرعه‌کشی‌ها، لیست برترین‌ها و زیرمجموعه‌ها
# ======================================================================
def gw_admin_list_markup(session):
    rows_db = session.query(Giveaway).order_by(Giveaway.id.desc()).limit(15).all()
    rows = []
    for g in rows_db:
        icon = {'active': '🟢', 'drawing': '⏳', 'finished': '✅', 'cancelled': '❌'}.get(g.status, '▫️')
        rows.append([InlineKeyboardButton(f"{icon} #{g.id} {g.title[:30]}", callback_data=f"gwa:view:{g.id}")])
    rows.append([InlineKeyboardButton('🎰 ساخت لینک قرعه‌کشی', callback_data='admin:gwcreate')])
    rows.append([InlineKeyboardButton('🔙 پنل مدیریت', callback_data='admin:back')])
    return ('🏆 مدیریت قرعه‌کشی‌ها' if rows_db else '🏆 هنوز قرعه‌کشی‌ای نساختی.'), InlineKeyboardMarkup(rows)


def gw_admin_view(session, g, uname):
    total_active = gw_active_count(session, g.id)
    left = session.query(GiveawayEntry).filter(GiveawayEntry.giveaway_id == g.id, GiveawayEntry.status == 'left').count()
    rank = gw_ranking(session, g.id)
    tickets = sum(r['tickets'] for r in rank)
    if g.status == 'active':
        timing = f"⏳ باقی‌مانده: {format_duration(gw_seconds_left(g))}" if gw_seconds_left(g) > 0 else "⏳ زمانش تموم شده (درحال قرعه‌کشی)"
    else:
        timing = f"🏁 پایان: {aware(g.finished_at or g.ends_at).strftime('%Y-%m-%d %H:%M')} UTC"
    chans = '، '.join(c.get('title') or str(c['chat']) for c in gw_channels_of(g))
    lines = [f"🎰 {g.title} (#{g.id})", '',
             f"وضعیت: {GW_STATUS_LABEL.get(g.status, g.status)}", timing,
             gw_prize_text(g, 15), f"🥇 تعداد برنده: {g.winners_count}",
             f"👥 شرکت‌کننده‌ی فعال: {total_active:,} از {g.max_participants:,}",
             f"🚪 لفت‌داده‌ها: {left:,}", f"🎟 مجموع تیکت‌های فعال: {tickets:,}",
             f"📢 کانال‌ها: {chans}",
             f"🏆 نمایش لیست برترین‌ها برای کاربرها: {'✅ روشن' if g.show_top else '❌ خاموش'}", '',
             f"🔗 لینک: {gw_link(uname, g.id)}"]
    if g.status == 'finished' and g.winners:
        try:
            ws = json.loads(g.winners)
        except Exception:
            ws = []
        lines += ['', '🥇 برنده‌ها:'] + [f"{i}. {w.get('label') or w.get('uid')} — {w.get('tickets', 1)} تیکت — 🎁 {w.get('prize', '')}" for i, w in enumerate(ws, 1)]
    rows = []
    if g.status == 'active':
        rows.append([InlineKeyboardButton('📢 ارسال لینک در کانال‌های اجباری', callback_data=f'gwa:postch:{g.id}')])
        rows.append([InlineKeyboardButton('📣 پیام همگانی قرعه‌کشی (گپ / پیوی)', callback_data=f'gwa:bc:{g.id}')])
    rows += [[InlineKeyboardButton('🏆 لیست برترین‌ها', callback_data=f'gwa:top:{g.id}:0')],
            [InlineKeyboardButton(('🙈 مخفی کردن لیست از کاربرها' if g.show_top else '👁 نمایش لیست برای کاربرها'), callback_data=f'gwa:toggletop:{g.id}')]]
    if g.status == 'active':
        rows.append([InlineKeyboardButton('🎲 قرعه‌کشی همین الان', callback_data=f'gwa:draw:{g.id}'),
                     InlineKeyboardButton('❌ لغو قرعه‌کشی', callback_data=f'gwa:cancel:{g.id}')])
    rows.append([InlineKeyboardButton('🔄 تازه‌سازی', callback_data=f'gwa:view:{g.id}')])
    rows.append([InlineKeyboardButton('🔙 لیست قرعه‌کشی‌ها', callback_data='gwa:list')])
    return '\n'.join(lines), InlineKeyboardMarkup(rows)


def gw_admin_top(session, g, page):
    rank = gw_ranking(session, g.id)
    pages = max(1, (len(rank) + GW_PAGE - 1) // GW_PAGE)
    page = max(0, min(int(page), pages - 1))
    chunk = rank[page * GW_PAGE:(page + 1) * GW_PAGE]
    lines = [f"🏆 لیست برترین‌ها — {g.title}", f"(صفحه {page + 1} از {pages} | {len(rank):,} شرکت‌کننده)", '']
    rows = []
    if not chunk:
        lines.append('هنوز کسی ثبت‌نام نکرده.')
    for i, r in enumerate(chunk, page * GW_PAGE + 1):
        label = gw_user_label(session, r['uid'], admin=False)
        lines.append(f"{i}. {gw_user_label(session, r['uid'], admin=True)} — 🎟 {r['tickets']}")
        rows.append([InlineKeyboardButton(f"{i}. {label[:24]} — 🎟 {r['tickets']} 👥 {r['invited']}", callback_data=f"gwa:user:{g.id}:{r['uid']}:{page}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton('⬅️ قبلی', callback_data=f'gwa:top:{g.id}:{page - 1}'))
    if page < pages - 1:
        nav.append(InlineKeyboardButton('بعدی ➡️', callback_data=f'gwa:top:{g.id}:{page + 1}'))
    if nav:
        rows.append(nav)
    lines.append('')
    lines.append('روی اسم هر نفر بزن تا زیرمجموعه‌هاش رو ببینی.')
    rows.append([InlineKeyboardButton('🔙 بازگشت', callback_data=f'gwa:view:{g.id}')])
    return '\n'.join(lines), InlineKeyboardMarkup(rows)


def gw_admin_user(session, g, uid, page):
    tickets, invited = gw_tickets_of(session, g.id, uid)
    entry = session.query(GiveawayEntry).filter(GiveawayEntry.giveaway_id == g.id, GiveawayEntry.user_id == int(uid)).first()
    subs = session.query(GiveawayEntry).filter(GiveawayEntry.giveaway_id == g.id, GiveawayEntry.inviter_id == int(uid)).order_by(GiveawayEntry.id.asc()).all()
    status_icon = {'active': '✅ تیکت‌دار', 'left': '❌ لفت داده (تیکت حذف شد)', 'pending': '⏳ عضویت کامل نشده'}
    lines = [f"👤 {gw_user_label(session, uid, admin=True)}", '',
             f"🎟 مجموع تیکت: {tickets} (خودش: {1 if entry and entry.status == 'active' else 0} + زیرمجموعه‌ی فعال: {invited})"]
    if entry and entry.inviter_id:
        lines.append(f"🔗 دعوت‌شده توسط: {gw_user_label(session, entry.inviter_id, admin=True)}")
    if entry and entry.repeat_blocked_by:
        lines.append(f"🚫 با لینک {gw_user_label(session, entry.repeat_blocked_by, admin=True)} وارد شد ولی قبلاً برای اون تیکت شده بود؛ تیکتی حساب نشد.")
    lines += ['', f"👥 زیرمجموعه‌ها ({len(subs)} نفر):"]
    if not subs:
        lines.append('هنوز کسی با لینکش وارد نشده.')
    for e in subs[:40]:
        lines.append(f"• {gw_user_label(session, e.user_id, admin=True)} — {status_icon.get(e.status, e.status)}")
    if len(subs) > 40:
        lines.append(f"... و {len(subs) - 40} نفر دیگه")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton('🔙 لیست برترین‌ها', callback_data=f'gwa:top:{g.id}:{page}')]])
    return '\n'.join(lines), kb


async def gw_admin_callback(update, context):
    q = update.callback_query
    if not admin_only(q.from_user.id):
        await q.answer('دسترسی نداری.', show_alert=True)
        return
    parts = q.data.split(':')
    action = parts[1] if len(parts) > 1 else ''
    gid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
    uname = await gw_bot_username(context.bot)
    session = get_session()
    try:
        if action == 'list':
            await q.answer()
            text, kb = gw_admin_list_markup(session)
            await _edit_or_send(q, text, kb)
            return
        g = session.get(Giveaway, gid) if gid else None
        if not g:
            await q.answer('این قرعه‌کشی پیدا نشد.', show_alert=True)
            return
        if action == 'view':
            await q.answer()
            text, kb = gw_admin_view(session, g, uname)
            await _edit_or_send(q, text, kb)
        elif action == 'top':
            await q.answer()
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
            text, kb = gw_admin_top(session, g, page)
            await _edit_or_send(q, text, kb)
        elif action == 'user' and len(parts) >= 5 and parts[3].isdigit():
            await q.answer()
            text, kb = gw_admin_user(session, g, int(parts[3]), int(parts[4]) if parts[4].isdigit() else 0)
            await _edit_or_send(q, text, kb)
        elif action == 'toggletop':
            g.show_top = 0 if g.show_top else 1
            session.commit()
            await q.answer('✅ تغییر کرد.')
            text, kb = gw_admin_view(session, g, uname)
            await _edit_or_send(q, text, kb)
        elif action in ('draw', 'cancel'):
            if g.status != 'active':
                await q.answer('این قرعه‌کشی دیگه فعال نیست.', show_alert=True)
                return
            await q.answer()
            ask = ('🎲 مطمئنی همین الان قرعه‌کشی انجام بشه؟' if action == 'draw'
                   else '❌ مطمئنی قرعه‌کشی لغو بشه؟ (برنده‌ای انتخاب نمی‌شه)')
            await _edit_or_send(q, f"{ask}\n\n🎰 {g.title}", InlineKeyboardMarkup([[
                InlineKeyboardButton('✅ بله', callback_data=f'gwa:{action}yes:{g.id}'),
                InlineKeyboardButton('↩️ نه', callback_data=f'gwa:view:{g.id}')]]))
        elif action == 'drawyes':
            await q.answer('🎲 درحال قرعه‌کشی...')
            session.close()
            await gw_finish(context.bot, gid)
            session = get_session()
            g = session.get(Giveaway, gid)
            text, kb = gw_admin_view(session, g, uname)
            await _edit_or_send(q, text, kb)
        elif action == 'cancelyes':
            g = session.query(Giveaway).filter(Giveaway.id == gid).with_for_update().first()
            if g and g.status == 'active':
                g.status = 'cancelled'
                g.finished_at = now_utc()
                session.commit()
            await q.answer('❌ لغو شد.')
            text, kb = gw_admin_view(session, g, uname)
            await _edit_or_send(q, text, kb)
        elif action == 'postch':
            if not gw_is_open(g):
                await q.answer('این قرعه‌کشی دیگه فعال نیست.', show_alert=True)
                return
            await q.answer('⏳ درحال ارسال به کانال‌ها...')
            text, kb = gw_announce(g, gw_link(uname, g.id))
            chans = gw_channels_of(g)
            ok, fail = [], []
            for c in chans:
                name = c.get('title') or str(c['chat'])
                try:
                    await context.bot.send_message(chat_id=c['chat'], text=text, reply_markup=kb)
                    ok.append(name)
                except RetryAfter as e:
                    await asyncio.sleep(float(e.retry_after) + 0.5)
                    try:
                        await context.bot.send_message(chat_id=c['chat'], text=text, reply_markup=kb)
                        ok.append(name)
                    except Exception as e2:
                        fail.append(f"{name}: {str(e2)[:60]}")
                except Exception as e:
                    fail.append(f"{name}: {str(e)[:60]}")
            rep_lines = [f"📢 ارسال لینک قرعه‌کشی «{g.title}» به کانال‌ها:", '']
            rep_lines += [f"✅ {n}" for n in ok] + [f"❌ {n}" for n in fail]
            if fail:
                rep_lines += ['', 'برای کانال‌های ناموفق مطمئن شو ربات ادمینه و اجازه‌ی «ارسال پیام» داره.']
            await q.message.reply_text('\n'.join(rep_lines))
        elif action == 'bc':
            if not gw_is_open(g):
                await q.answer('این قرعه‌کشی دیگه فعال نیست.', show_alert=True)
                return
            await q.answer()
            n_users = session.query(User).count()
            n_groups = session.query(GroupChat).filter(GroupChat.active == 1).count()
            await _edit_or_send(q, f"📣 پیام همگانی قرعه‌کشی «{g.title}»\n\nپیام شامل اطلاعات قرعه‌کشی و دکمه‌ی شرکت هست. کجا بره؟",
                InlineKeyboardMarkup([
                    [InlineKeyboardButton(f"👥 فقط توی گپ‌ها ({n_groups:,})", callback_data=f'gwa:bcc:{g.id}:g')],
                    [InlineKeyboardButton(f"👤 فقط توی پیوی کاربرها ({n_users:,})", callback_data=f'gwa:bcc:{g.id}:u')],
                    [InlineKeyboardButton(f"🌐 هر دو ({n_groups + n_users:,})", callback_data=f'gwa:bcc:{g.id}:a')],
                    [InlineKeyboardButton('🔙 بازگشت', callback_data=f'gwa:view:{g.id}')]]))
        elif action == 'bcc' and len(parts) >= 4 and parts[3] in ('g', 'u', 'a'):
            if not gw_is_open(g):
                await q.answer('این قرعه‌کشی دیگه فعال نیست.', show_alert=True)
                return
            await q.answer()
            where = {'g': 'گپ‌ها', 'u': 'پیوی کاربرها', 'a': 'گپ‌ها و پیوی کاربرها'}[parts[3]]
            await _edit_or_send(q, f"⚠️ مطمئنی پیام قرعه‌کشی «{g.title}» برای {where} ارسال بشه؟\nارسال ممکنه چند دقیقه طول بکشه و برگشت نداره.",
                InlineKeyboardMarkup([[InlineKeyboardButton('✅ بله، بفرست', callback_data=f'gwa:bcgo:{g.id}:{parts[3]}'),
                                       InlineKeyboardButton('↩️ نه', callback_data=f'gwa:bc:{g.id}')]]))
        elif action == 'bcgo' and len(parts) >= 4 and parts[3] in ('g', 'u', 'a'):
            if not gw_is_open(g):
                await q.answer('این قرعه‌کشی دیگه فعال نیست.', show_alert=True)
                return
            if g.id in _GW_BC_RUNNING:
                await q.answer('یک ارسال همگانی برای این قرعه‌کشی همین الان درحال انجامه.', show_alert=True)
                return
            ids = []
            if parts[3] in ('g', 'a'):
                ids += [c.chat_id for c in session.query(GroupChat).filter(GroupChat.active == 1).all()]
            if parts[3] in ('u', 'a'):
                ids += [u.telegram_id for u in session.query(User).all()]
            ids = list(dict.fromkeys(ids))
            text, kb = gw_announce(g, gw_link(uname, g.id))
            _GW_BC_RUNNING.add(g.id)
            task = asyncio.create_task(gw_broadcast_task(context.bot, g.id, q.from_user.id, ids, text, kb))
            _GW_TASKS.add(task)
            task.add_done_callback(_GW_TASKS.discard)
            await q.answer('✅ ارسال شروع شد.')
            await _edit_or_send(q, f"📣 ارسال به {len(ids):,} مقصد شروع شد.\nوقتی تموم شد گزارشش برات میاد.",
                InlineKeyboardMarkup([[InlineKeyboardButton('🔙 مدیریت قرعه‌کشی', callback_data=f'gwa:view:{g.id}')]]))
        else:
            await q.answer()
    finally:
        session.close()


# ======================================================================
# سمت کاربر: ورود با لینک، عضویت، جمع، تیکت و لینک اختصاصی
# ======================================================================
def gw_info_text(session, g):
    return (f"🎰 {g.title}\n\n{gw_prize_text(g)}\n🏆 تعداد برنده: {g.winners_count}\n"
            f"⏳ زمان باقی‌مانده: {format_duration(gw_seconds_left(g))}\n"
            f"👥 شرکت‌کننده‌ها: {gw_active_count(session, g.id):,} از {g.max_participants:,}\n")


def gw_join_view(session, g, note=''):
    text = gw_info_text(session, g) + '\n'
    if note:
        text += note + '\n\n'
    text += ('برای شرکت توی قرعه‌کشی:\n1️⃣ توی کانال‌های زیر عضو شو\n2️⃣ دکمه‌ی «عضو شدم» رو بزن\n'
             '3️⃣ جواب جمع ساده رو انتخاب کن (برای اطمینان از اینکه ربات نیستی)\n4️⃣ تیکتت و لینک اختصاصیت رو بگیر!')
    rows = []
    for c in gw_channels_of(g):
        if c.get('url'):
            rows.append([InlineKeyboardButton(f"📢 {c.get('title') or 'عضویت در کانال'}", url=c['url'])])
    rows.append([InlineKeyboardButton('✅ عضو شدم، ادامه', callback_data=f'gwu:check:{g.id}')])
    return text, InlineKeyboardMarkup(rows)


def gw_ticket_view(session, g, uid, uname):
    tickets, invited = gw_tickets_of(session, g.id, uid)
    link = gw_link(uname, g.id, uid)
    text = (gw_info_text(session, g) +
            f"\n✅ تو توی قرعه‌کشی ثبت‌نام شدی!\n\n🎟 تیکت‌های تو: {tickets}\n👥 دعوت‌شده‌های فعال: {invited}\n\n"
            f"🔗 لینک اختصاصی تو:\n{link}\n\n"
            "هر نفر که با لینک تو وارد بشه و عضویتش رو کامل کنه ۱ تیکت برات میاره و همون لحظه بهت خبر می‌دم. "
            "اگه اون نفر از کانال‌ها لفت بده، تیکتش از تو حذف می‌شه." +
            ("\n\n⚠️ هر نفر فقط یک‌بار برای تو تیکت می‌شه: کسی که قبلاً توی قرعه‌کشی دیگه‌ای با لینک تو تیکت شده، این‌بار تیکتی برات نمیاره "
             "(خودش می‌تونه توی قرعه‌کشی شرکت کنه)." if int(getattr(g, 'no_repeat_invites', 0) or 0) else ""))
    share = f"https://t.me/share/url?url={_gw_quote(link, safe='')}&text={_gw_quote('توی قرعه‌کشی ' + g.title + ' شرکت کن! 🎁', safe='')}"
    rows = [[InlineKeyboardButton('📤 اشتراک‌گذاری لینک', url=share)]]
    if g.show_top:
        rows.append([InlineKeyboardButton('🏆 برترین‌ها', callback_data=f'gwu:top:{g.id}')])
    rows.append([InlineKeyboardButton('🔄 بروزرسانی', callback_data=f'gwu:me:{g.id}')])
    return text, InlineKeyboardMarkup(rows)


def gw_ended_text(session, g):
    if g.status == 'cancelled':
        return f"🎰 {g.title}\n\n❌ این قرعه‌کشی لغو شده."
    text = f"🎰 {g.title}\n\n{gw_prize_text(g)}\n🏁 این قرعه‌کشی تموم شده."
    if g.status == 'finished' and g.winners:
        try:
            ws = json.loads(g.winners)
        except Exception:
            ws = []
        if ws:
            text += '\n\n🥇 برنده‌ها:\n' + '\n'.join(f"{i}. {w.get('label') or w.get('uid')}" + (f" — 🎁 {w['prize']}" if w.get('prize') else '') for i, w in enumerate(ws, 1))
    elif g.status != 'finished':
        text += '\n⏳ نتیجه به‌زودی اعلام می‌شه.'
    return text


async def gw_reply(update, text, kb=None):
    q = update.callback_query
    if q:
        try:
            await q.message.edit_text(text, reply_markup=kb)
            return
        except BadRequest as e:
            if 'not modified' in str(e).lower():
                return
        except Exception:
            pass
        await q.message.reply_text(text, reply_markup=kb)
    elif update.message:
        await update.message.reply_text(text, reply_markup=kb, **reply_kwargs(update.message))


async def giveaway_start(update, context, gid, inviter_id):
    """ورود با لینک https://t.me/BOT?start=gw_<id>[_<دعوت‌کننده>]"""
    tg_user = update.effective_user
    uname = await gw_bot_username(context.bot)
    session = get_session()
    try:
        g = session.get(Giveaway, gid)
        if not g:
            await gw_reply(update, '❌ این قرعه‌کشی پیدا نشد.')
            return
        get_or_create_user(session, tg_user)
        if not gw_is_open(g):
            await gw_reply(update, gw_ended_text(session, g))
            return
        entry = session.query(GiveawayEntry).filter(
            GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == tg_user.id).first()
        if entry is None:
            if gw_active_count(session, gid) >= g.max_participants:
                await gw_reply(update, f"🎰 {g.title}\n\n😔 ظرفیت این قرعه‌کشی ({g.max_participants:,} نفر) تکمیل شده.")
                return
            valid_inviter = None
            if inviter_id and inviter_id != tg_user.id:
                inv_entry = session.query(GiveawayEntry).filter(
                    GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == inviter_id,
                    GiveawayEntry.status == 'active').first()
                if inv_entry:
                    valid_inviter = inviter_id
            entry = GiveawayEntry(giveaway_id=gid, user_id=tg_user.id, inviter_id=valid_inviter,
                                  status='pending', created_at=now_utc())
            session.add(entry)
            try:
                session.commit()
            except Exception:
                session.rollback()      # دو تا کلیک هم‌زمان: ردیف قبلاً ساخته شده
                entry = session.query(GiveawayEntry).filter(
                    GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == tg_user.id).first()
        if entry and entry.status == 'active':
            text, kb = gw_ticket_view(session, g, tg_user.id, uname)
        elif entry and entry.status == 'left':
            text, kb = gw_join_view(session, g, '⚠️ قبلاً از کانال‌ها لفت دادی و تیکتت حذف شده؛ دوباره عضو شو و «عضو شدم» رو بزن تا برگرده.')
        else:
            text, kb = gw_join_view(session, g)
    finally:
        session.close()
    await gw_reply(update, text, kb)


def gw_repeat_invite_used(session, g, entry):
    """قانون قرعه‌کشی‌های جدید: اگه «دعوت‌کننده ← این نفر» قبلاً توی یه قرعه‌کشیِ جدیدِ دیگه (غیر از لغوشده‌ها) تیکت شده باشه،
    فقط از زمان اضافه شدن این قانون حساب می‌شه؛ تیکت‌های قرعه‌کشی‌های قدیمی سابقه نیستن.
    این‌بار تیکتی برای دعوت‌کننده حساب نمی‌شه. خود این نفر می‌تونه عادی شرکت کنه و تیکتِ خودش رو داره.
    «تیکت شدن» یعنی اون ورودی عضویتش تایید شده بوده (verified_at) — چه هنوز فعال باشه چه لفت داده باشه."""
    if not int(getattr(g, 'no_repeat_invites', 0) or 0) or not entry.inviter_id:
        return False
    prev = (session.query(GiveawayEntry.id)
            .join(Giveaway, Giveaway.id == GiveawayEntry.giveaway_id)
            .filter(GiveawayEntry.user_id == entry.user_id,
                    GiveawayEntry.inviter_id == entry.inviter_id,
                    GiveawayEntry.giveaway_id != g.id,
                    GiveawayEntry.verified_at.is_not(None),
                    Giveaway.no_repeat_invites == 1,      # فقط قرعه‌کشی‌های جدید سابقه حساب می‌شن؛ قرعه‌کشی‌های قبلی از این قانون نیستن
                    Giveaway.status != 'cancelled')
            .first())
    return prev is not None


def gw_activate(session, g, entry):
    """ثبت‌نام/برگشت شرکت‌کننده. خروجی: 'new' برای بار اول، 'back' اگه قبلاً لفت داده بود،
    'blocked' اگه بار اول بوده ولی این نفر قبلاً برای همین دعوت‌کننده تیکت شده (تیکتی برای دعوت‌کننده حساب نمی‌شه)."""
    first = entry.verified_at is None
    blocked = False
    if first and gw_repeat_invite_used(session, g, entry):
        entry.repeat_blocked_by = entry.inviter_id
        entry.inviter_id = None           # از این‌جا به بعد برای هیچ‌کس تیکت حساب نمی‌شه (رتبه‌بندی و شمارش از inviter_id می‌خونن)
        blocked = True
    entry.status = 'active'
    entry.verified_at = entry.verified_at or now_utc()
    entry.left_at = None
    entry.captcha_answer = None
    entry.captcha_fails = 0
    entry.last_checked_at = now_utc()
    session.commit()
    if blocked:
        return 'blocked'
    return 'new' if first else 'back'


async def gw_notify_inviter(bot, gid, title, inviter_id, user_id, kind):
    """kind: new | back | left — به دعوت‌کننده خبر می‌ده و مجموع تیکتش رو می‌گه.
    فقط مقدار ساده می‌گیره (نه آبجکت ORM) چون سشن‌ها بعد از commit منقضی می‌شن."""
    if not inviter_id:
        return
    session = get_session()
    try:
        inv_entry = session.query(GiveawayEntry).filter(
            GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == inviter_id).first()
        if not inv_entry or inv_entry.status != 'active':
            return
        total, _ = gw_tickets_of(session, gid, inviter_id)
        name = gw_user_label(session, user_id, admin=False)
    finally:
        session.close()
    if kind == 'blocked':
        text = (f"ℹ️ {name} با لینک تو وارد قرعه‌کشی «{title}» شد، ولی قبلاً یک‌بار برای تو تیکت شده بود؛ این‌بار تیکتی برات حساب نمی‌شه.\n"
                f"(خودش می‌تونه عادی توی قرعه‌کشی شرکت کنه.)\n🎟 مجموع تیکت‌هات: {total}")
    elif kind == 'new':
        text = f"🎉 {name} با لینک تو وارد قرعه‌کشی «{title}» شد و عضویتش تایید شد!\n🎟 ۱ تیکت گرفتی. مجموع تیکت‌هات: {total}"
    elif kind == 'back':
        text = f"🔁 {name} دوباره توی کانال‌های قرعه‌کشی «{title}» عضو شد.\n🎟 ۱ تیکت برات برگشت. مجموع تیکت‌هات: {total}"
    else:
        text = f"⚠️ {name} از کانال‌های قرعه‌کشی «{title}» لفت داد و ۱ تیکت از تو حذف شد.\n🎟 مجموع تیکت‌هات: {total}"
    await notify_user_private(bot, inviter_id, text)


async def gw_user_callback(update, context):
    q = update.callback_query
    parts = (q.data or '').split(':')
    if len(parts) < 3 or not parts[2].isdigit():
        await q.answer()
        return
    action, gid = parts[1], int(parts[2])
    uid = q.from_user.id
    uname = await gw_bot_username(context.bot)
    session = get_session()
    try:
        g = session.get(Giveaway, gid)
        if not g:
            await q.answer('این قرعه‌کشی پیدا نشد.', show_alert=True)
            return
        entry = session.query(GiveawayEntry).filter(GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == uid).first()
        if action == 'top':
            if not g.show_top:
                await q.answer('لیست برترین‌ها برای این قرعه‌کشی نمایش داده نمی‌شه.', show_alert=True)
                return
            await q.answer()
            rank = gw_ranking(session, gid)
            lines = [f"🏆 برترین‌های قرعه‌کشی «{g.title}»", '']
            for i, r in enumerate(rank[:10], 1):
                lines.append(f"{i}. {gw_user_label(session, r['uid'])} — 🎟 {r['tickets']}")
            if not rank:
                lines.append('هنوز کسی ثبت‌نام نکرده.')
            mine = next((i for i, r in enumerate(rank, 1) if r['uid'] == uid), None)
            if mine:
                lines += ['', f"📍 رتبه‌ی تو: {mine} | 🎟 {rank[mine - 1]['tickets']} تیکت"]
            await gw_reply(update, '\n'.join(lines), InlineKeyboardMarkup([[InlineKeyboardButton('🔙 بازگشت', callback_data=f'gwu:me:{gid}')]]))
            return
        if not entry:
            await q.answer('اول با لینک قرعه‌کشی وارد شو.', show_alert=True)
            return
        if not gw_is_open(g):
            await q.answer()
            await gw_reply(update, gw_ended_text(session, g))
            return
        if action == 'me' and entry.status == 'active':
            await q.answer()
            text, kb = gw_ticket_view(session, g, uid, uname)
            await gw_reply(update, text, kb)
            return

        if action in ('check', 'me'):
            channels = gw_channels_of(g)
            session.close()
            missing, unknown = await gw_missing_channels(context.bot, channels, uid)
            session = get_session()
            g = session.get(Giveaway, gid)
            entry = session.query(GiveawayEntry).filter(GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == uid).first()
            if missing:
                await q.answer('هنوز عضو این کانال‌ها نشدی:\n' + '\n'.join('• ' + (c.get('title') or str(c['chat'])) for c in missing), show_alert=True)
                return
            if unknown:
                await q.answer('الان نتونستم عضویتت رو چک کنم؛ چند لحظه بعد دوباره بزن.', show_alert=True)
                return
            if entry.status == 'active':
                await q.answer()
                text, kb = gw_ticket_view(session, g, uid, uname)
                await gw_reply(update, text, kb)
                return
            if entry.verified_at is not None:
                # قبلاً کپچا رو رد کرده و فقط لفت داده بود؛ بدون کپچا برمی‌گرده
                if gw_active_count(session, gid) >= g.max_participants:
                    await q.answer('ظرفیت قرعه‌کشی تکمیل شده.', show_alert=True)
                    return
                kind = gw_activate(session, g, entry)
                await q.answer('✅ برگشتی!')
                text, kb = gw_ticket_view(session, g, uid, uname)
                inviter, title = (entry.repeat_blocked_by if kind == 'blocked' else entry.inviter_id), g.title
                session.close()
                await gw_reply(update, text, kb)
                await gw_notify_inviter(context.bot, gid, title, inviter, uid, kind)
                return
            if entry.locked_until and now_utc() < aware(entry.locked_until):
                left = int((aware(entry.locked_until) - now_utc()).total_seconds())
                await q.answer(f'⛔ چون چند بار اشتباه زدی، {format_duration(left)} دیگه صبر کن.', show_alert=True)
                return
            await q.answer()
            await gw_send_captcha(update, session, g, entry)
            return

        if action == 'ans' and len(parts) >= 4 and parts[3].lstrip('-').isdigit():
            if entry.status != 'pending' or entry.captcha_answer is None:
                await q.answer('این سوال دیگه معتبر نیست؛ «عضو شدم» رو دوباره بزن.', show_alert=True)
                return
            if entry.locked_until and now_utc() < aware(entry.locked_until):
                await q.answer('⛔ فعلاً قفلی؛ کمی بعد دوباره امتحان کن.', show_alert=True)
                return
            if int(parts[3]) != int(entry.captcha_answer):
                entry.captcha_fails = int(entry.captcha_fails or 0) + 1
                if entry.captcha_fails >= GW_CAPTCHA_MAX_FAILS:
                    entry.locked_until = now_utc() + timedelta(seconds=GW_CAPTCHA_LOCK_SECONDS)
                    entry.captcha_fails = 0
                    entry.captcha_answer = None
                    session.commit()
                    await q.answer(f'❌ اشتباه بود. {GW_CAPTCHA_LOCK_SECONDS // 60} دقیقه قفل شدی.', show_alert=True)
                    text, kb = gw_join_view(session, g, '⛔ چند بار اشتباه زدی؛ چند دقیقه دیگه دوباره امتحان کن.')
                    await gw_reply(update, text, kb)
                    return
                session.commit()
                await q.answer('❌ اشتباه بود؛ یه سوال جدید برات آوردم.', show_alert=True)
                await gw_send_captcha(update, session, g, entry)
                return
            if gw_active_count(session, gid) >= g.max_participants:
                await q.answer('ظرفیت قرعه‌کشی همین الان تکمیل شد 😔', show_alert=True)
                return
            kind = gw_activate(session, g, entry)
            await q.answer('✅ درسته! ثبت‌نام شدی 🎉')
            text, kb = gw_ticket_view(session, g, uid, uname)
            inviter, title = (entry.repeat_blocked_by if kind == 'blocked' else entry.inviter_id), g.title
            session.close()
            await gw_reply(update, text, kb)
            await gw_notify_inviter(context.bot, gid, title, inviter, uid, kind)
            return
        await q.answer()
    finally:
        try:
            session.close()
        except Exception:
            pass


async def gw_send_captcha(update, session, g, entry):
    a, b, ans, opts = gw_make_captcha()
    entry.captcha_answer = ans
    session.commit()
    row1 = [InlineKeyboardButton(to_fa_digits(v), callback_data=f'gwu:ans:{g.id}:{v}') for v in opts[:3]]
    row2 = [InlineKeyboardButton(to_fa_digits(v), callback_data=f'gwu:ans:{g.id}:{v}') for v in opts[3:]]
    text = (f"🤖 برای اطمینان از اینکه ربات نیستی، جواب این جمع رو انتخاب کن:\n\n"
            f"➕  {to_fa_digits(a)} + {to_fa_digits(b)} = ؟")
    await gw_reply(update, text, InlineKeyboardMarkup([row1, row2]))


# ======================================================================
# جاب‌ها: چک لفت‌دادن و انجام قرعه‌کشی
# ======================================================================
async def gw_leave_check_job(context):
    """هر دقیقه چند شرکت‌کننده‌ی فعال رو چک می‌کنه؛ اگه از کانال‌ها لفت داده باشه تیکتش حذف می‌شه."""
    if bot_is_off():
        return
    try:
        session = get_session()
        try:
            gids = [g.id for g in session.query(Giveaway).filter(Giveaway.status == 'active').all()]
            if not gids:
                return
            batch = (session.query(GiveawayEntry)
                     .filter(GiveawayEntry.giveaway_id.in_(gids), GiveawayEntry.status == 'active')
                     .order_by(GiveawayEntry.last_checked_at.asc()).limit(GW_CHECK_BATCH).all())
            todo = [(e.id, e.giveaway_id, e.user_id) for e in batch]
        finally:
            session.close()
        for eid, gid, uid in todo:
            session = get_session()
            try:
                g = session.get(Giveaway, gid)
                e = session.get(GiveawayEntry, eid)
                if not g or not e or e.status != 'active' or g.status != 'active':
                    continue
                channels = gw_channels_of(g)
            finally:
                session.close()
            missing, _unknown = await gw_missing_channels(context.bot, channels, uid)
            await gw_apply_check_result(context.bot, eid, bool(missing))
            await asyncio.sleep(0.05)
    except Exception:
        logger.exception('gw_leave_check_job failed')


async def gw_apply_check_result(bot, eid, left_now):
    session = get_session()
    try:
        e = session.query(GiveawayEntry).filter(GiveawayEntry.id == eid).with_for_update().first()
        if not e or e.status != 'active':
            return
        e.last_checked_at = now_utc()
        if not left_now:
            session.commit()
            return
        e.status = 'left'
        e.left_at = now_utc()
        session.commit()
        g = session.get(Giveaway, e.giveaway_id)
        title, gid, uid, inviter = g.title, g.id, e.user_id, e.inviter_id
    finally:
        session.close()
    await gw_notify_inviter(bot, gid, title, inviter, uid, 'left')
    await notify_user_private(
        bot, uid,
        f"⚠️ از کانال‌های قرعه‌کشی «{title}» خارج شدی؛ تیکتت (و تیکتی که برای دعوت‌کننده‌ات بود) حذف شد.\n"
        "برای برگشتن، دوباره عضو شو و «بروزرسانی» رو بزن.")


async def gw_draw_job(context):
    if bot_is_off():
        return
    try:
        session = get_session()
        try:
            due = [g.id for g in session.query(Giveaway).filter(Giveaway.status == 'active').all() if gw_seconds_left(g) <= 0]
        finally:
            session.close()
        for gid in due:
            await gw_finish(context.bot, gid)
    except Exception:
        logger.exception('gw_draw_job failed')


def gw_weighted_pick(pool, rnd=None):
    """pool: [(uid, tickets)] → یک uid به احتمال متناسب با تیکت‌ها."""
    rnd = rnd or random.SystemRandom()
    total = sum(max(0, t) for _u, t in pool)
    if total <= 0:
        return None
    x = rnd.uniform(0, total)
    acc = 0.0
    for uid, t in pool:
        acc += max(0, t)
        if x <= acc:
            return uid
    return pool[-1][0]


async def gw_finish(bot, gid):
    """قرعه‌کشی رو انجام می‌ده (فقط یک بار). هر برنده‌ی احتمالی قبل از اعلام دوباره از نظر عضویت چک می‌شه."""
    session = get_session()
    try:
        g = session.query(Giveaway).filter(Giveaway.id == gid).with_for_update().first()
        if not g or g.status != 'active':
            return None
        g.status = 'drawing'
        session.commit()
        channels = gw_channels_of(g)
        title, prizes, n_win, creator = g.title, gw_prizes_of(g), int(g.winners_count), g.created_by
        rank = gw_ranking(session, gid)
    finally:
        session.close()

    pool = [(r['uid'], r['tickets']) for r in rank]
    winners = []
    removed = []
    while pool and len(winners) < n_win:
        uid = gw_weighted_pick(pool)
        if uid is None:
            break
        missing, _unk = await gw_missing_channels(bot, channels, uid)
        if missing:          # وسط راه لفت داده؛ حذفش می‌کنیم و دوباره می‌کشیم
            removed.append(uid)
            pool = [(u, t) for u, t in pool if u != uid]
            continue
        tickets = next(t for u, t in pool if u == uid)
        winners.append({'uid': uid, 'tickets': tickets, 'prize': prizes[min(len(winners), len(prizes) - 1)]})
        pool = [(u, t) for u, t in pool if u != uid]

    session = get_session()
    try:
        for uid in removed:
            e = session.query(GiveawayEntry).filter(GiveawayEntry.giveaway_id == gid, GiveawayEntry.user_id == uid).first()
            if e and e.status == 'active':
                e.status = 'left'
                e.left_at = now_utc()
        for w in winners:
            w['label'] = gw_user_label(session, w['uid'], admin=False)
            w['admin_label'] = gw_user_label(session, w['uid'], admin=True)
        g = session.get(Giveaway, gid)
        g.status = 'finished'
        g.finished_at = now_utc()
        g.winners = json.dumps([{'uid': w['uid'], 'tickets': w['tickets'], 'label': w['label'], 'prize': w['prize']} for w in winners], ensure_ascii=False)
        session.commit()
        participants = [e.user_id for e in session.query(GiveawayEntry).filter(
            GiveawayEntry.giveaway_id == gid, GiveawayEntry.status == 'active').all()]
    finally:
        session.close()

    # اطلاع‌رسانی: برنده‌ها، پشتیبانی، و بقیه‌ی شرکت‌کننده‌ها
    names = '\n'.join(f"{i}. {w['label']} — 🎁 {w['prize']}" for i, w in enumerate(winners, 1)) or 'هیچ شرکت‌کننده‌ی واجد شرایطی نبود.'
    undelivered = []
    for i, w in enumerate(winners, 1):
        okmsg = await _send_to_user_safe(
            bot, w['uid'],
            f"🎉🎊 تبریک! 🎊🎉\n\n🏆 تو برنده‌ی نفر {i}ِ قرعه‌کشی «{title}» شدی!\n\n🎁 جایزه‌ی تو: {w['prize']}\n\nپشتیبانی برای تحویل جایزه باهات تماس می‌گیره. 🦊")
        if not okmsg:
            undelivered.append(w['admin_label'])
    admin_report = (f"🎰 نتیجه‌ی قرعه‌کشی «{title}» (#{gid})\n\n🥇 برنده‌ها:\n" +
                    ('\n'.join(f"{i}. {w['admin_label']} — 🎟 {w['tickets']} — 🎁 {w['prize']}" for i, w in enumerate(winners, 1)) or 'هیچ شرکت‌کننده‌ی واجد شرایطی نبود.'))
    if undelivered:
        admin_report += '\n\n⚠️ پیام تبریک به این برنده‌ها نرسید (ربات رو بلاک کردن)؛ خودتون خبرشون کنید:\n' + '\n'.join(undelivered)
    for aid in sorted(set(ADMIN_IDS) | {creator}):
        await notify_user_private(bot, aid, admin_report)
    if winners:
        res_text = f"🏁 نتیجه‌ی قرعه‌کشی «{title}»\n\n🥇 برنده‌ها:\n{names}\n\n🎉 به همه‌ی برنده‌ها تبریک می‌گیم!"
        for c in channels:
            try:
                await bot.send_message(chat_id=c['chat'], text=res_text)
            except Exception:
                pass
    winner_ids = {w['uid'] for w in winners}
    others = [u for u in participants if u not in winner_ids]
    if others:
        text = f"🏁 قرعه‌کشی «{title}» تموم شد!\n\n🥇 برنده‌ها:\n{names}\n\nمرسی که شرکت کردی 🦊"
        task = asyncio.create_task(broadcast_to_users(bot, others, text, delay=0.05))
        _GW_TASKS.add(task)
        task.add_done_callback(_GW_TASKS.discard)
    return winners


def _start_miniapp_http_server():
    """Serve the FastAPI mini-app on Railway's assigned port alongside the Telegram bot."""
    port = int(os.environ.get("PORT", "8080"))

    def _serve():
        try:
            import uvicorn
            logger.info("Starting Ruby mini-app HTTP server on 0.0.0.0:%s", port)
            uvicorn.run("main:app", host="0.0.0.0", port=port, log_level="info", access_log=False)
        except Exception:
            logger.exception("Mini-app HTTP server failed to start")

    thread = threading.Thread(target=_serve, name="miniapp-http-server", daemon=True)
    thread.start()
    return thread


# ───────── /تقویم : اعتبار سرور (فقط پشتیبانی) ─────────
SERVER_CAL_RE = r"^/تقویم(?:@\w+)?(?:\s|$)"


def _j2g(jy: int, jm: int, jd: int):
    """شمسی → میلادی؛ تاریخ ناموجود ValueError میده."""
    import datetime as _dt
    d = _dt.date(jy + 621, 3, 1)
    while d.year <= jy + 622:
        if gregorian_to_jalali(d.year, d.month, d.day) == (jy, jm, jd):
            return d
        d += _dt.timedelta(days=1)
    raise ValueError("bad jalali date")


def _cal_date(d) -> str:
    y, m, day = gregorian_to_jalali(d.year, d.month, d.day)
    return to_fa_digits(f"{y}/{m:02d}/{day:02d}")


async def railway_trial_info() -> tuple[int, float] | None:
    """(روزهای مونده‌ی Trial، اعتبار دلاری) از API خود Railway. None یعنی تنظیم نشده؛ خطا رو بالا میده."""
    token = os.environ.get("SERVER_API_TOKEN", "").strip()
    workspace = os.environ.get("SERVER_WORKSPACE_ID", "").strip()
    if not token:
        return None
    import httpx
    fields = "customer { trialDaysRemaining remainingUsageCreditBalance }"
    if workspace:
        query, variables = "query($id: String!) { workspace(workspaceId: $id) { " + fields + " } }", {"id": workspace}
    else:   # بدون آیدی: اولین Workspace اکانت (فقط با توکن اکانت)
        query, variables = "query { me { workspaces { " + fields + " } } }", {}
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post("https://backboard.railway.com/graphql/v2",
                              headers={"Authorization": f"Bearer {token}"},
                              json={"query": query, "variables": variables})
    data = r.json()
    if data.get("errors"):
        raise RuntimeError(str(data["errors"][0].get("message"))[:200])
    d = data["data"]
    c = (d["workspace"] if workspace else d["me"]["workspaces"][0])["customer"]
    return int(c["trialDaysRemaining"]), float(c["remainingUsageCreditBalance"])


def _cal_db(value: str | None = None) -> str | None:
    """ذخیره/خواندن تاریخ دستی سرور در دیتابیس."""
    from sqlalchemy import text
    db = get_session()
    try:
        db.execute(text("CREATE TABLE IF NOT EXISTS server_calendar (id INTEGER PRIMARY KEY, value TEXT NOT NULL)"))
        if value is not None:
            db.execute(text("INSERT INTO server_calendar (id, value) VALUES (1, :v) ON CONFLICT (id) DO UPDATE SET value = excluded.value"), {"v": value})
        row = db.execute(text("SELECT value FROM server_calendar WHERE id = 1")).fetchone()
        db.commit()
    finally:
        db.close()
    return row[0] if row else None


async def server_account_lines() -> str:
    """ایمیل اکانت Railway (از API) و GitHub (از Variables)."""
    import html
    rail = os.environ.get("SERVER_EMAIL", "").strip()
    token = os.environ.get("SERVER_API_TOKEN", "").strip()
    if not rail and token:
        try:
            import httpx
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.post("https://backboard.railway.com/graphql/v2",
                                      headers={"Authorization": f"Bearer {token}"},
                                      json={"query": "query { me { email } }"})
            rail = r.json()["data"]["me"]["email"]
        except Exception:
            logger.warning("railway email failed", exc_info=True)
    git = os.environ.get("GITHUB_EMAIL", "").strip()
    return (f"\n\n📧 Railway: <code>{html.escape(rail or 'ثبت نشده')}</code>"
            f"\n🐙 GitHub: <code>{html.escape(git or 'ثبت نشده')}</code>")


def server_calendar_text(start_iso: str, days: int, today) -> str:
    import datetime as _dt
    start = _dt.date.fromisoformat(start_iso)
    end = start + _dt.timedelta(days=days)
    passed = max(0, min(days, (today - start).days))
    left = max(0, (end - today).days)
    if today >= end:
        state = "🔴 اعتبار سرور تموم شده"
    elif today < start:
        state = "⚪️ هنوز فعال نشده"
    elif left <= 5:
        state = "🟠 رو به اتمام؛ زودتر تمدید کن"
    else:
        state = "🟢 فعال"
    return ("🗓 <b>تقویم سرور</b>\n\n"
            f"💳 اعتبار سرور: <b>{to_fa_digits(days)} روز</b>\n"
            f"⏳ روزهای مونده: <b>{to_fa_digits(left)} روز</b>\n"
            f"✅ روزهای رفته: <b>{to_fa_digits(passed)} روز</b>\n"
            f"🚀 فعال‌سازی: <b>{_cal_date(start)}</b>\n"
            f"🏁 پایان: <b>{_cal_date(end)}</b>\n\n{state}")


async def server_calendar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/تقویم → نمایش (همه‌ی پشتیبان‌ها). /تقویم 30 یا /تقویم 1405/10/01 30 → ثبت (فقط صاحب‌ها)."""
    import datetime as _dt
    msg, uid = update.effective_message, update.effective_user.id
    if uid not in ADMIN_IDS:
        return
    fa = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    args = (msg.text or "").translate(fa).split()[1:]
    today = tehran_dt(None).date()
    accounts = await server_account_lines()
    help_txt = ("برای ثبت یا تمدید:\n<code>/تقویم 30</code> (از امروز، ۳۰ روز)\n"
                "<code>/تقویم 1405/10/01 30</code> (از تاریخ دلخواه)")
    if args:
        try:
            if len(args) > 2:
                raise ValueError
            days = int(args[-1])
            if not 1 <= days <= 3650:
                raise ValueError
            start = today
            if len(args) == 2:
                y, m, d = (int(x) for x in re.split(r"[/-]", args[0]))
                start = _j2g(y, m, d) if 1300 <= y < 1700 else _dt.date(y, m, d)
                if not 2000 <= start.year <= 2100:
                    raise ValueError
        except ValueError:
            await msg.reply_text("❌ فرمت درست نیست.\n\n" + help_txt, parse_mode="HTML")
            return
        _cal_db(json.dumps({"start": start.isoformat(), "days": days}))
    else:
        try:
            info = await railway_trial_info()
        except Exception as e:
            logger.warning("railway api failed", exc_info=True)
            info = None
            await msg.reply_text(f"⚠️ خوندن از Railway ناموفق بود: {str(e)[:200]}")
        if info and info[0] > 0:
            left, credit = info
            total = max(30, left)   # Trial سی‌روزه‌ست
            start = today - _dt.timedelta(days=total - left)
            text = server_calendar_text(start.isoformat(), total, today)
            await msg.reply_text(text + f"\n💵 اعتبار مصرف: <b>${credit:.2f}</b>\n<i>خونده‌شده از Railway</i>" + accounts, parse_mode="HTML")
            return
    raw = _cal_db()
    if not raw:
        await msg.reply_text("🗓 هنوز تاریخ سرور ثبت نشده.\n\n" + help_txt + accounts, parse_mode="HTML")
        return
    cal = json.loads(raw)
    await msg.reply_text(server_calendar_text(cal["start"], int(cal["days"]), today) + accounts, parse_mode="HTML")


async def server_calendar_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user and update.effective_user.id in ADMIN_IDS:
        await server_calendar_cmd(update, context)
        raise ApplicationHandlerStop


def main():
    if not BOT_TOKEN: raise RuntimeError('BOT_TOKEN is missing. Add BOT_TOKEN in Railway Variables.')
    init_db()
    rc_init()
    education_module.mention_hook = user_mention   # اسمِ طراحِ سؤال به‌صورت لینک آبی نمایش داده شود
    # پیش‌فرض کتابخانه فقط ۱ کانکشن هم‌زمان به تلگرام باز می‌کند و آپدیت‌ها را یکی‌یکی
    # (سریالی) پردازش می‌کند؛ همین باعث می‌شد با زیاد شدن گپ‌ها و کاربران، کل ربات کند شود
    # چون هر پیام باید منتظر تمام‌شدن پردازش پیام قبلی (در هر گپی) می‌ماند.
    # اینجا هم استخر کانکشن API تلگرام را بزرگ‌تر می‌کنیم و هم پردازش هم‌زمان آپدیت‌ها را فعال می‌کنیم.
    request = HTTPXRequest(connection_pool_size=64, pool_timeout=20.0, connect_timeout=15.0, read_timeout=30.0, write_timeout=30.0)
    get_updates_request = HTTPXRequest(connection_pool_size=8, pool_timeout=20.0, connect_timeout=15.0, read_timeout=40.0, write_timeout=30.0)
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .request(request)
        .get_updates_request(get_updates_request)
        .concurrent_updates(64)
        .post_init(post_init)
        .build()
    )
    if app.job_queue is None:
        raise RuntimeError("JobQueue is unavailable. Install python-telegram-bot[job-queue].")
    app.add_error_handler(on_error)
    app.add_handler(TypeHandler(Update, bot_power_gate), group=-100)
    app.add_handler(CallbackQueryHandler(bot_power_callback, pattern=r"^botpower:(?:ask|on|off|cancel)$"))
    selfbot.register(app, ADMIN_IDS)
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE & filters.Regex(SERVER_CAL_RE), server_calendar_handler), group=-12)
    app.add_handler(MessageHandler(
        filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE & filters.Regex(PRIVATE_MINIAPP_MENU_RE),
        private_miniapp_menu_gate), group=-5)
    app.add_handler(CommandHandler("start",start_command))
    app.add_handler(CommandHandler("help",help_command))
    app.add_handler(CommandHandler("shop",gift_shop_command))
    app.add_handler(CommandHandler("profile",profile_command))
    app.add_handler(CommandHandler("games",games_command))
    app.add_handler(CommandHandler("game",game_command))
    app.add_handler(CommandHandler("challenge",challenge_command))
    app.add_handler(CommandHandler("admin",admin_command))
    app.add_handler(CommandHandler("givestars",givestars_command,filters=filters.User(user_id=list(ADMIN_IDS))))
    app.add_handler(CommandHandler("transfer",transfer_command))
    # پرداخت با استارز تلگرام: پیش‌تایید + تحویل بعد از پرداخت (قبل از همه‌ی گیت‌ها، تا پولِ کاربر هیچ‌وقت گیر نکنه)
    app.add_handler(PreCheckoutQueryHandler(stars_precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, stars_successful_payment), group=-11)
    app.add_handler(CommandHandler("paysupport", paysupport_command))
    app.add_handler(CommandHandler("refundstars", refundstars_command, filters=filters.User(user_id=list(ADMIN_IDS))))
    app.add_handler(CommandHandler("hunt",hunt_command))
    app.add_handler(CommandHandler("fox",fox_command))
    app.add_handler(CommandHandler(["pet","pets"],pet_command))
    app.add_handler(CommandHandler("petname",petname_command))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, pet_rename_text_handler), group=-4)
    app.add_handler(MessageHandler(filters.Regex(r"^/?(?:پت|پتم|پت\s+من|پت‌ها|حیوان|حیوون)(?:@\w+)?$"), pet_command), group=1)
    app.add_handler(CommandHandler("account_recovery", recovery_command))
    app.add_handler(CommandHandler("giveaway", giveaway_command))
    app.add_handler(CommandHandler("factory",factory_command))
    app.add_handler(CommandHandler("referral",referral_command))
    app.add_handler(CommandHandler("roobam",roobam_command))
    app.add_handler(CommandHandler("leaderboard",leaderboard_command))
    app.add_handler(CallbackQueryHandler(jail_callback_gate), group=-20)
    app.add_handler(CallbackQueryHandler(fine_callback_gate), group=-19)
    app.add_handler(CallbackQueryHandler(fox_sick_gate_callback), group=-18)
    app.add_handler(CallbackQueryHandler(fine_pay_callback, pattern=r"^fine:pay$"))
    app.add_handler(CallbackQueryHandler(fine_bank_callback, pattern=r"^fine:(?:bank|back)$"))
    app.add_handler(MessageHandler(~filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE & filters.User(user_id=list(ADMIN_IDS)), admin_broadcast_media), group=-5)
    app.add_handler(CallbackQueryHandler(support_button,pattern=r"^support:(?:open|cancel)(?::\d+)?$"))
    app.add_handler(CallbackQueryHandler(membership_callback,pattern=r"^check_membership$"))
    app.add_handler(CallbackQueryHandler(recovery_callback, pattern=r"^recovery:(?:get|enter)$"))
    app.add_handler(CallbackQueryHandler(guide_callback,pattern=r"^guide:(main|home|item:\d+)$"))
    app.add_handler(CallbackQueryHandler(admin_callback,pattern=r"^admin:(?:stats|users|broadcast|broadcastgroups|broadcastusers|addpoints|addowls|addrkstars|fineadd|finefree|giftall|giftcode|setlevel|setclaims|eduq|baby|marriage_relation|babyrefresh:\d+|jailmenu|gwcreate|gwmanage|backup|back)$"))
    app.add_handler(CallbackQueryHandler(admin_jailset_callback,pattern=r"^admin:jailset:(?:add|free)$"))
    app.add_handler(CallbackQueryHandler(reqch_callback,pattern=r"^(?:admin:reqch|reqch:[a-z]+(?::.+)?)$"))
    app.add_handler(CallbackQueryHandler(gw_create_callback,pattern=r"^gwc:(?:home|cancel|create|chdef|opt:[a-z]+|set:[a-z]+:[A-Za-z0-9]+)$"))
    app.add_handler(CallbackQueryHandler(gw_admin_callback,pattern=r"^gwa:(?:list|(?:view|top|toggletop|draw|drawyes|cancel|cancelyes|postch|bc):\d+(?::\d+)?|(?:bcc|bcgo):\d+:[gua]|user:\d+:\d+:\d+)$"))
    app.add_handler(CallbackQueryHandler(gw_user_callback,pattern=r"^gwu:(?:(?:check|me|top):\d+|ans:\d+:-?\d+)$"))
    app.add_handler(CallbackQueryHandler(accept_challenge,pattern=r"^accept:\d+$"))
    app.add_handler(CallbackQueryHandler(throw_dice,pattern=r"^throw:\d+:[12]$"))
    app.add_handler(CallbackQueryHandler(fox_button,pattern=r"^fox:(collect|upgrade|hunt|fridge|rename|renamemenu|renameyes|renameno|gendermenu|genderpick_male|genderpick_female|genderyes_male|genderyes_female|genderno_male|genderno_female|resetask|resetyes|resetno):\d+$"))
    app.add_handler(CallbackQueryHandler(hunt_button,pattern=r"^hunt:(feed|sell|fridge|baby):\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(ratkiller_use_button,pattern=r"^ratkiller:use:\d+$"))
    app.add_handler(CallbackQueryHandler(owl_leaderboard_button,pattern=r"^owllb:\d+$"))
    app.add_handler(CallbackQueryHandler(owl_answer_button,pattern=r"^owlans:\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(fridge_button,pattern=r"^fridge:(view|item|cook|sell|feed|upgrade):\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(factory_button,pattern=r"^factory:"))
    app.add_handler(CallbackQueryHandler(referral_admin_button,pattern=r"^ref:(approve|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(plinko_callback,pattern=r"^plk:(?:open|mode|amt|custom|cancel|panel|drop|again|back):(?:[A-Za-z0-9_-]+:)?\d+$"))
    app.add_handler(CallbackQueryHandler(rocket_callback,pattern=r"^rkt:(?:open|amt|tgt|custom|tcustom|cancel|panel|go|again|back):(?:[A-Za-z0-9_.-]+:)?\d+$"))
    app.add_handler(CallbackQueryHandler(ruby_game_select,pattern=r"^rg:(xo|rps|darts|basketball|bowling|cz_wheel|cz_dice|cz_rabbit|cz_pairs|cz_bomb):\d+$"))
    app.add_handler(CallbackQueryHandler(casino_setup_callback,pattern=r"^csetup:(?:amount|cancelamount|count|cancelcount|back):(?:xo|rps|darts|basketball|bowling|cz_wheel|cz_dice|cz_rabbit|cz_pairs|cz_bomb):\d+$"))
    app.add_handler(CallbackQueryHandler(casino_setup_callback,pattern=r"^csetup:setcount:(?:xo|rps|darts|basketball|bowling|cz_wheel|cz_dice|cz_rabbit|cz_pairs|cz_bomb):\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(ruby_create_table,pattern=r"^rcreate:(xo|rps|darts|basketball|bowling|cz_wheel|cz_rabbit|cz_pairs|cz_bomb):\d+:\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(ruby_dice_bet_select,pattern=r"^rdicebet:\d+:\d+:\d+:(odd|even|high|low)$"))
    app.add_handler(CallbackQueryHandler(ruby_join_table,pattern=r"^rjoin:\d+$"))
    app.add_handler(CallbackQueryHandler(ruby_rps_choice,pattern=r"^rrps:\d+:(rock|paper|scissors)$"))
    app.add_handler(CallbackQueryHandler(ruby_xo_move,pattern=r"^rxo:\d+:[0-8]$"))
    app.add_handler(CallbackQueryHandler(ruby_rabbit_choice,pattern=r"^rrabbit:\d+:(?:[0-9]|1[0-9])$"))
    app.add_handler(CallbackQueryHandler(ruby_bomb_button,pattern=r"^rbomb:(cell|cashout):\d+(?::\d+){1,2}$"))
    app.add_handler(CallbackQueryHandler(ruby_pairs_move,pattern=r"^rpairs:\d+:(?:[0-9]|1[0-9]|2[0-9])$"))
    app.add_handler(MessageHandler(filters.REPLY & filters.Dice.ALL, ruby_dice_reply), group=0)
    app.add_handler(CallbackQueryHandler(emoji_callback, pattern=r"^remoji:(home|storage):\d+$|^remoji:cat:[a-z_]+$"))
    app.add_handler(CallbackQueryHandler(emoji_callback, pattern=r"^remoji:item:[a-z_]+:\d+$"))
    app.add_handler(CallbackQueryHandler(emoji_action, pattern=r"^remoji:(buyyes|buyno|select|transfer|sell|sellyes|transferyes|transferno):[a-z_0-9]+:\d+$|^remoji:upgrade:\d+$"))
    app.add_handler(CallbackQueryHandler(marriage_callback, pattern=r"^marriage:(?:start|gift|buy|kiss|cancel|proposalconfirm|accept|acceptyes|reject|action|actionyes|noop|transfer|transferyes|babyview|babyhome|babymilk|babyname|babyupgrade|babyupgradeyes|babycollect|collectyes|back|continue|continueyes|abort|abortyes|divorce|divorceyes|cheatdivorce|cheatignore|courtprison|courtFine|courtLock):[^:]+(?::[^:]+)?$"))
    app.add_handler(CallbackQueryHandler(attack_owl_button, pattern=r"^atk:(protect|allow|refresh):\d+$"))
    app.add_handler(CallbackQueryHandler(education_topic, pattern=r"^edutopic:(general|religion|history_geo|literature|math_iq)$"))
    app.add_handler(CallbackQueryHandler(education_unlock, pattern=r"^eduunlock:(yes|no):(general|religion|history_geo|literature|math_iq)$"))
    app.add_handler(CallbackQueryHandler(education_certificate, pattern=r"^educert:(yes|no)$"))
    app.add_handler(CallbackQueryHandler(eduq_button, pattern=r"^eduq:"))
    app.add_handler(CallbackQueryHandler(eduq_admin_panel_callback, pattern=r"^eduadmin:(?:list:(?:pending|approved|rejected|all):\d+|view:\d+)$"))
    app.add_handler(CallbackQueryHandler(eduq_admin_button, pattern=r"^eduqa:(?:ok|no|delete):\d+$"))
    app.add_handler(CallbackQueryHandler(education_answer, pattern=r"^edu:(general|religion|history_geo|literature|math_iq):\d+:\d$"))
    app.add_handler(CallbackQueryHandler(flag_callback, pattern=r"^flag:(set|clear):\d+$"))
    app.add_handler(CallbackQueryHandler(bank_change_confirm,pattern=r"^bankchange:(yes|no):\d+$"))
    app.add_handler(CallbackQueryHandler(bank_transfer_confirm,pattern=r"^bankconfirm:(yes|no):\d+$"))
    app.add_handler(CallbackQueryHandler(bank_deposit_confirm,pattern=r"^bankdep:(yes|no):\d+$"))
    app.add_handler(CallbackQueryHandler(bank_withdraw_button,pattern=r"^bank:w:\d+:(?:25|50|75|100)$"))
    app.add_handler(CallbackQueryHandler(bank_button,pattern=r"^bank:(?:withdraw|deposit|transfer|transactions|change|copy|back):\d+$"))
    app.add_handler(CallbackQueryHandler(gift_code_button,pattern=r"^giftcode:(enter|cancel)$"))
    app.add_handler(CallbackQueryHandler(admin_giftcode_callback,pattern=r"^gc:(?:home|cancel|create|opt:(?:fmt|max|reward|ttl)|set:(?:fmt|max|reward|ttl):[A-Za-z0-9]+)$"))
    app.add_handler(CallbackQueryHandler(gift_button,pattern=r"^gift:(?:pick|opt|qty|qtyok|backshop|backopt|tiers|backtiers|notext|noop):[^:]+:[^:]+$"))
    app.add_handler(CallbackQueryHandler(points_button,pattern=r"^points:(?:shop|pick|backshop):[^:]+:[^:]+$"))
    app.add_handler(CallbackQueryHandler(vip_button,pattern=r"^vip:[a-z]+(?::[a-z]+){0,3}$"))
    app.add_handler(CallbackQueryHandler(pet_button,pattern=r"^pet:[a-z]+(?::[a-z0-9]+){0,2}$"))
    app.add_handler(CallbackQueryHandler(points_admin_button,pattern=r"^pts:(?:approve|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(flvl_button,pattern=r"^flvl:(?:shop|pick|card|stars|cancel):[^:]+$"))
    app.add_handler(CallbackQueryHandler(flvl_admin_button,pattern=r"^flvlad:(?:approve|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(rpts_button,pattern=r"^rpts:(?:shop|pick|inc|dec|ok|card|stars|cancel|noop):[^:]+$"))
    app.add_handler(CallbackQueryHandler(rpts_admin_button,pattern=r"^rptsad:(?:approve|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(fake_receipt_ban_button,pattern=r"^fakeban:\d+$"))
    app.add_handler(CallbackQueryHandler(transfer_button,pattern=r"^transfer:(yes|no):\d+:\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(owl_transfer_button,pattern=r"^owltransfer:(yes|no):\d+:\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(injured_fox_button,pattern=r"^injured:rescue:\d+$"))
    app.add_handler(CallbackQueryHandler(lucky_bag_button,pattern=r"^luckybag:(?:open|skip):\d+$"))
    app.add_handler(CallbackQueryHandler(fox_sickness_button,pattern=r"^foxsick:(doctor|pharm|rxyes|rxno|buy|dose|back|pill|syrup|potion|rest):\d+$"))
    app.add_handler(CallbackQueryHandler(jail_button,pattern=r"^jail:(memory|pay|bank|bankcancel):\d+$"))
    app.add_handler(CallbackQueryHandler(profile_lock_callback,pattern=r"^profilelock:toggle$"))
    app.add_handler(CallbackQueryHandler(smuggling_button,pattern=r"^smuggle:(plus|minus|all|confirm|claim|oplus|ominus|oall|oconfirm|pickfox|pickowl|menu):\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(friend_decision_button,pattern=r"^friend(?:accept|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(friend_request_button,pattern=r"^friend:(?:home|add|view|points|msg|remove):\d+(?::\d+)?$"))
    app.add_handler(CallbackQueryHandler(leaderboard_button,pattern=r"^lb:"))
    app.add_handler(CallbackQueryHandler(mood_button,pattern=r"^md:\d+:\d+:[0-2]{0,4}:[0-2]$"))
    app.add_handler(CallbackQueryHandler(city_donate_button,pattern=r"^citydonate:-?\d+$"))
    app.add_handler(CallbackQueryHandler(city_donate_confirm,pattern=r"^citydonconf:(?:yes|no):-?\d+$"))
    app.add_handler(CallbackQueryHandler(city_top_donors_button,pattern=r"^citytop:-?\d+$"))
    app.add_handler(CallbackQueryHandler(city_back_button,pattern=r"^cityback:-?\d+$"))
    app.add_handler(CallbackQueryHandler(market_callback,pattern=r"^rmarket:(?:open|settings|buy|plus|minus|noop|confirm|stock|transfer):-?\d+(?::[\w-]+)*$"))
    app.add_handler(CallbackQueryHandler(ruby_egg_button,pattern=r"^rubyegg:(?:item|cook|feed|list|back):\d+:\d+$"))
    app.add_handler(CallbackQueryHandler(admin_football_callback,pattern=r"^admin:(football(:.*)?|back)$"))
    app.add_handler(CallbackQueryHandler(football_predict_match_button,pattern=r"^fbpred:match:\d+$"))
    app.add_handler(CallbackQueryHandler(football_predict_pick_button,pattern=r"^fbpred:pick:\d+:(home|draw|away)$"))
    app.add_handler(CallbackQueryHandler(football_predict_confirm_button,pattern=r"^fbpred:cf:\d+:(home|draw|away):(\d{1,2}|x):(\d{1,2}|x)$"))
    app.add_handler(CallbackQueryHandler(football_predict_save_button,pattern=r"^fbpred:ok:\d+:(home|draw|away):(\d{1,2}|x):(\d{1,2}|x)$"))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, football_score_text_handler), group=-3)
    # دستورهای فارسی با MessageHandler ثبت می‌شوند؛ CommandHandler آن‌ها را رد می‌کند.
    app.add_handler(MessageHandler(filters.Regex(r"^/(?:روباه|روبی|روباهیو|شکار|یخچال|کارخونه(?:\s+روبی)?|روبام|روباش|لیدربرد|گردونه|چرخ|بازی(?:\s+روبی)?|کازینو(?:\s+روبی)?|شهر(?:\s+روبی)?|مارکت(?:\s+روبی)?|شهردار(?:\s+روبی)?|دوست(?:\s+روبی)?|فرند(?:\s+روب)?|قاچاق(?:\s+روبی|\s+روباهیو)?|زندان(?:\s+روبی|\s+روباهیو)?|روباه\s+روباه|رفرال|زیرمجموعه(?:\s+گیری)?|پرچم|بازیابی(?:\s+اکانت)?|قرعه(?:‌|\s)?کشی)(?:@\w+)?$") | filters.Regex(r"^/انتقال(?:@\w+)?(?:\s+روب\s+پوینت)?\s+[0-9,]+$"), persian_slash_router), group=1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.User(user_id=list(ADMIN_IDS)),admin_message_router),group=0)
    app.add_handler(MessageHandler(filters.ALL,ban_gate),group=-10)
    app.add_handler(MessageHandler(filters.ALL,sick_then_purchase_gate),group=-9)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,sick_rx_text),group=-8)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.User(user_id=list(ADMIN_IDS)),admin_make_sick_command),group=-6)
    app.add_handler(CallbackQueryHandler(casino_disabled_gate,pattern=r"^(?:rg:cz_|csetup:[a-z]+:cz_|csetup:setcount:cz_|rcreate:cz_|rdicebet:|rjoin:)"),group=-8)
    app.add_handler(MessageHandler(filters.Regex(rf"^{re.escape(CLAIM_KEYWORD)}$"),claim_points),group=1)
    app.add_handler(ChatMemberHandler(bot_joined_group, ChatMemberHandler.MY_CHAT_MEMBER), group=-2)
    app.add_handler(MessageHandler(filters.ALL & filters.ChatType.GROUPS, register_group_chat), group=-1)
    app.add_handler(MessageHandler(filters.ALL & filters.ChatType.GROUPS, track_city_member_presence), group=-2)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,edu_early_handler),group=-7)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,text_router),group=2)
    # ادمین تو پیوی فایل آهنگ رو با کپشن «آهنگ حال: ...» می‌فرسته → به آهنگ‌های «روباهیو حال» اضافه می‌شه
    app.add_handler(MessageHandler(
        (filters.AUDIO | filters.Document.ALL) & filters.ChatType.PRIVATE & filters.User(user_id=list(ADMIN_IDS)) & filters.CaptionRegex(r"^\s*(?:یاد\s*بگیر\s+)?آهنگ\s+حال"),
        fox_mood_media_caption), group=4)
    bridge.register(app)  # روباهیو وصل شو: وصل کردن موقت دو گپ
    # کانال آهنگ: ثبت کانال وقتی ادمین ربات، ربات رو ادمین کانال می‌کنه + آهنگ‌های کانال با هشتگ حال
    app.add_handler(ChatMemberHandler(mood_channel_member, ChatMemberHandler.MY_CHAT_MEMBER), group=-3)
    app.add_handler(MessageHandler(filters.UpdateType.CHANNEL_POSTS & (filters.AUDIO | filters.Document.ALL), mood_channel_post), group=6)
    if app.job_queue:
        # قاچاق دیگه خودکار تسویه نمی‌شه؛ کاربر باید خودش «قاچاق روبی» رو بنویسه تا نتیجه رو ببینه
        schedule_all_injured_fox_jobs(app)  # هر گپ جاب روباه زخمی مخصوص خودش را با فاصلهٔ متناسب با سطح شهرش می‌گیرد
        schedule_all_owl_jobs(app)  # تایمر جغد هر گپ از روی آخرین جغدش ادامه پیدا می‌کنه (دیپلوی ریستش نمی‌کنه)
        app.job_queue.run_repeating(pet_hunger_reminder_job, interval=300, first=30, name="pet-hunger-reminders")
        app.job_queue.run_repeating(update_market_prices_job, interval=FACTORY_MARKET_UPDATE_SECONDS, first=15, name="factory-market")
        app.job_queue.run_repeating(marriage_expire_job, interval=60, first=20, name="marriage-expire")
        app.job_queue.run_repeating(expire_attacks_job, interval=30, first=25, name="attack-owl-expire")
        app.job_queue.run_repeating(gw_draw_job, interval=20, first=30, name="giveaway-draw")
        app.job_queue.run_repeating(gw_leave_check_job, interval=60, first=40, name="giveaway-leave-check")
        if ADMIN_IDS:
            app.job_queue.run_repeating(daily_backup_job, interval=BACKUP_INTERVAL_SECONDS, first=60, name="daily-backup")
    db_kind = "PostgreSQL (پایدار ✅)" if DATABASE_URL.startswith("postgres") else "SQLite محلی (⚠️ روی Railway بدون Volume با هر دیپلوی پاک می‌شود)"
    logger.info(f"Database in use: {db_kind}")
    # Railway routes the mini-app domain to PORT. Start HTTP API in parallel with Telegram polling.
    _start_miniapp_http_server()
    logger.info("Bot started polling...")
    app.run_polling()


if __name__ == "__main__":
    main()
