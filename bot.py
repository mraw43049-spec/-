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

from telegram import InlineKeyboardButton as _TelegramInlineKeyboardButton, InlineKeyboardMarkup, Update, InputFile, InputMediaPhoto, MessageEntity, User as TgUser, BotCommand, BotCommandScopeAllPrivateChats, MenuButtonCommands, WebAppInfo
from telegram.error import RetryAfter, Forbidden, BadRequest, TimedOut, NetworkError, Conflict
from telegram.ext import (
    ApplicationBuilder, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ChatMemberHandler,
    ContextTypes, MessageHandler, filters, ExtBot
)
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
        if re.fullmatch(r"/?(?:پت|پتم|پت\s+من|پت‌ها|حیوان|حیوون)(?:@\w+)?", (update.effective_message.text or '').strip()):
            await pet_command(update, context)
        return
    context.user_data.pop('pet_rename_wait', None)
    name = (update.effective_message.text or '').strip()
    if not name or len(name) > 12:
        await update.effective_message.reply_text('⛔ اسم باید بین ۱ تا ۱۲ حرف باشد. دوباره «پت» را باز کن و تغییر اسم را بزن.')
        return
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


async def pet_hunger_reminder_job(context):
    """یادآوری خصوصی با کول‌داون؛ خطای ارسال برای کاربر مسدودکننده نادیده گرفته می‌شود."""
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
                InlineKeyboardButton("↩️ نه", 
