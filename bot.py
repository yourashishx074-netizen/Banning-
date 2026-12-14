import asyncio
import hashlib
import html
import logging
import os
import random
import re
import secrets
import string
import time
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestUsers,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s", level=logging.INFO
)
log = logging.getLogger("ashish-ban-bot")
VERSION = "v5-force-join"

# ═══════════════════════ CONFIG (env variables) ═══════════════════════
BOT_TOKEN = os.environ["BOT_TOKEN"]
MONGO_URI = os.environ["MONGO_URI"]
DB_NAME = os.getenv("DB_NAME", "ashish_ban_bot")
# ADMIN_IDS = OWNER(s). Owner ke paas poora control + admin add/remove ki power
OWNER_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()
}
VIDEO_URL = os.getenv("VIDEO_URL", "https://files.catbox.moe/tn7qox.mp4")
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/ll_ASHISH_SUPPORT_ll")
MASTER_URL = os.getenv("MASTER_URL", "https://t.me/ll_YOUR_NAGUMO_ll")
HOME_URL = os.getenv("HOME_URL", "https://t.me/OFFICIAL_RINGA_GC")
LOG_CHAT_ID = os.getenv("LOG_CHAT_ID", "")  # optional: naye users ka log

CANCEL_TEXT = "❌ ᴄᴀɴᴄᴇʟ"
# ═══════════════════════════════════════════════════════════════════════

_db = AsyncIOMotorClient(MONGO_URI)[DB_NAME]
users = _db["users"]
codes = _db["codes"]
admins_col = _db["admins"]
cfg = _db["config"]

# runtime state (startup pe DB se load hota hai)
SETTINGS = {"refer_reward": 1, "credits_per_power": 5}
DB_ADMINS: set = set()
VIDEO_CACHE = {"file_id": None}


def is_owner(uid: int) -> bool:
    return uid in OWNER_IDS


def is_admin(uid: int) -> bool:
    return uid in OWNER_IDS or uid in DB_ADMINS


async def load_state(app):
    doc = await cfg.find_one({"_id": "main"}) or {}
    SETTINGS["refer_reward"] = int(doc.get("refer_reward", 1))
    SETTINGS["credits_per_power"] = int(doc.get("credits_per_power", 5))
    if doc.get("video_url") == VIDEO_URL:
        VIDEO_CACHE["file_id"] = doc.get("video_file_id")
    FORCE["enabled"] = bool(doc.get("force_enabled", True))
    FORCE["pic"] = doc.get("force_pic")
    for k, v in (doc.get("force_ids") or {}).items():
        if k in FORCE["ids"] and v:
            FORCE["ids"][k] = _parse_chat_id(v)
    async for a in admins_col.find({}):
        DB_ADMINS.add(a["_id"])
    log.info("BOT VERSION: %s | settings=%s | admins=%s", VERSION, SETTINGS, len(DB_ADMINS))


# ───────────────────────────── helpers ─────────────────────────────
def esc(t) -> str:
    return html.escape(str(t))


def mention(user) -> str:
    # naam ek hi line me rahe isliye 20 chars tak cut
    name = (user.first_name or "User")[:20]
    return f'<a href="tg://user?id={user.id}">{esc(name)}</a>'


async def safe_edit(q, text, markup=None):
    """Video wale message pe caption edit, normal message pe text edit."""
    m = q.message
    try:
        if m.video or m.animation or m.photo or m.document:
            await q.edit_message_caption(
                caption=text, parse_mode=ParseMode.HTML, reply_markup=markup
            )
        else:
            await q.edit_message_text(
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
                disable_web_page_preview=True,
            )
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            log.warning("edit failed: %s", e)


async def ensure_user(user, referrer=None) -> bool:
    """Returns True if user is new."""
    res = await users.update_one(
        {"_id": user.id},
        {
            "$setOnInsert": {
                "credits": 0,
                "ref_credits": 0,
                "ref_count": 0,
                "power": 0,
                "bans_done": 0,
                "blocked": False,
                "referred_by": referrer,
                "joined": datetime.now(timezone.utc),
            },
            "$set": {
                "name": user.first_name or "",
                "username": (user.username or "").lower(),
            },
        },
        upsert=True,
    )
    return res.upserted_id is not None


async def get_user(uid):
    return await users.find_one({"_id": uid})


# ───────────────────────────── texts / keyboards ─────────────────────────────
def welcome_text(user, bot_name: str) -> str:
    return (
        "╭────「 ɪɴғᴏʀᴍᴀᴛɪᴏɴ 」─────╮\n"
        f"┆ ʜᴇʏ, {mention(user)}\n"
        f"┆ ɪ'ᴍ ˹ {esc(bot_name)} ˼\n"
        "╰━━━━━━━━━━━━━━━━━━━━━╯\n\n"
        "𝗔 𝗣𝗢𝗪𝗘𝗥𝗙𝗨𝗟 𝗧𝗘𝗟𝗘𝗚𝗥𝗔𝗠 𝗕𝗔𝗡𝗡𝗜𝗡𝗚 𝗕𝗢𝗧. "
        "𝗘𝗔𝗥𝗡 𝗖𝗥𝗘𝗗𝗜𝗧𝗦 𝗕𝗬 𝗜𝗡𝗩𝗜𝗧𝗜𝗡𝗚 𝗙𝗥𝗜𝗘𝗡𝗗𝗦.\n\n"
        "•──────────────────────•\n"
        f'⌯ ᴩᴏᴡєʀєᴅ ʙʏ »  <a href="{esc(MASTER_URL)}">𓍼 ໋݊♩ 𝛢 𝐒 𝐇 𝐈 𝐒 𝐇‌ ᯤ‌™</a>\n'
        "•──────────────────────•"
    )


def main_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⌯ sᴛᴀʀᴛ ʙᴀɴɴɪɴɢ ⌯", callback_data="ban")],
            [
                InlineKeyboardButton("ʀєғєʀ", callback_data="refer"),
                InlineKeyboardButton("ʙᴀʟᴀɴᴄє", callback_data="balance"),
            ],
            [
                InlineKeyboardButton("sυᴘᴘσʀᴛ", url=SUPPORT_URL),
                InlineKeyboardButton("ϻʏ ʜσϻє", url=HOME_URL),
            ],
            [InlineKeyboardButton("⌯ ϻʏ ϻᴀsᴛєʀ ⌯", url=MASTER_URL)],
        ]
    )


def back_kb(extra_rows=None) -> InlineKeyboardMarkup:
    rows = list(extra_rows or [])
    rows.append([InlineKeyboardButton("⌯ ʙᴀᴄᴋ ᴛᴏ ᴍᴀɪɴ ᴍᴇɴᴜ ⌯", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def balance_text(u: dict) -> str:
    return (
        "╭──「 𝐌ʏ 𝐂ʀᴇᴅɪᴛ 𝐁ᴀʟᴀɴᴄᴇ 」──╮\n\n"
        f"⊙ ᴛᴏᴛᴀʟ ᴄʀᴇᴅɪᴛs : {u.get('credits', 0)}\n"
        f"⊙ ʀᴇғᴇʀʀᴀʟ ᴄʀᴇᴅɪᴛs : {u.get('ref_credits', 0)}\n"
        f"⊙ sᴜᴄᴄᴇssғᴜʟ ʀᴇғᴇʀʀᴀʟs : {u.get('ref_count', 0)}\n"
        f"⊙ ʙᴀɴ ᴘᴏᴡᴇʀ : {u.get('power', 0)}\n\n"
        "⌯ ᴇᴀʀɴ ᴍᴏʀᴇ ᴄʀᴇᴅɪᴛs ʙʏ ɪɴᴠɪᴛɪɴɢ ғʀɪᴇɴᴅs!\n"
        f"⌯ {SETTINGS['credits_per_power']} ᴄʀᴇᴅɪᴛs = 1 ʙᴀɴ ᴘᴏᴡᴇʀ (ᴀᴜᴛᴏ)"
    )


def balance_kb() -> InlineKeyboardMarkup:
    return back_kb(
        [
            [InlineKeyboardButton("🎟 ʀᴇᴅᴇᴇᴍ ᴄᴏᴅᴇ", callback_data="code")],
        ]
    )


async def send_welcome(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user):
    """Video + welcome message + buttons EK hi message me."""
    text = welcome_text(user, context.bot.first_name)
    candidates = []
    if VIDEO_CACHE["file_id"]:
        candidates.append(VIDEO_CACHE["file_id"])
    candidates.append(VIDEO_URL)

    for src in candidates:
        try:
            m = await context.bot.send_video(
                chat_id,
                src,
                caption=text,
                parse_mode=ParseMode.HTML,
                reply_markup=main_kb(),
                supports_streaming=True,
            )
            if m.video and m.video.file_id != VIDEO_CACHE["file_id"]:
                VIDEO_CACHE["file_id"] = m.video.file_id
                await cfg.update_one(
                    {"_id": "main"},
                    {"$set": {"video_file_id": m.video.file_id, "video_url": VIDEO_URL}},
                    upsert=True,
                )
            return
        except Exception as e:
            log.warning("send_video failed (%s): %s", str(src)[:40], e)
            if src == VIDEO_CACHE["file_id"]:
                VIDEO_CACHE["file_id"] = None

    # last fallback: sirf text
    await context.bot.send_message(
        chat_id,
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=main_kb(),
        disable_web_page_preview=True,
    )


async def auto_convert(uid: int) -> int:
    """Credits ko apne aap ban power me badal do (5 credit = 1 power)."""
    cpp = SETTINGS["credits_per_power"]
    u = await users.find_one({"_id": uid}, {"credits": 1})
    if not u:
        return 0
    gain = u.get("credits", 0) // cpp
    if gain < 1:
        return 0
    res = await users.update_one(
        {"_id": uid, "credits": {"$gte": gain * cpp}},
        {"$inc": {"credits": -gain * cpp, "power": gain}},
    )
    return gain if res.modified_count else 0


# ───────────────────────────── block gate ─────────────────────────────
async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    if not u or is_admin(u.id):
        return
    doc = await users.find_one({"_id": u.id}, {"blocked": 1})
    if doc and doc.get("blocked"):
        raise ApplicationHandlerStop


# ═══════════════════════════ FORCE JOIN ═══════════════════════════
FORCE_CHANNELS = [
    {"key": "support", "name": "˹ 𝐀ꜱʜɪꜱʜ ꭙ 𝐒ᴜᴘᴘᴏʀᴛ ˼", "url": SUPPORT_URL},
    {"key": "lord", "name": "˹ 𝐓ᴇᴀᴍ ꭙ 𝐋ᴏʀᴅ ˼", "url": "https://t.me/+YJKYR4usf2wwMTIx"},
    {"key": "copyright", "name": "˹ 𝐂ᴏᴘʏʀɪɢʜᴛꜱ ˼", "url": "https://t.me/+R0ufwyDXmQswMDlk"},
]
GATED_BUTTONS = {"ban", "refer", "balance", "code"}


def _parse_chat_id(v):
    if v is None:
        return None
    v = str(v).strip()
    if not v or v.lower() == "none":
        return None
    if v.lstrip("-").isdigit():
        return int(v)
    return v if v.startswith("@") else "@" + v


FORCE = {
    "enabled": True,
    "pic": None,
    # Support public username hai, isliye auto check ho jata hai.
    # Lord / Copyright private hain -> /setchannel se chat id set karo.
    "ids": {
        "support": _parse_chat_id(os.getenv("FORCE_SUPPORT_ID", "@ll_ASHISH_SUPPORT_ll")),
        "lord": _parse_chat_id(os.getenv("FORCE_LORD_ID")),
        "copyright": _parse_chat_id(os.getenv("FORCE_COPYRIGHT_ID")),
    },
}


async def check_member(bot, chat_id, uid):
    """True = joined, False = not joined, None = check nahi ho paya."""
    if not chat_id:
        return None
    try:
        m = await bot.get_chat_member(chat_id, uid)
        if m.status == "restricted":
            return bool(getattr(m, "is_member", True))
        return m.status in ("member", "administrator", "creator")
    except (BadRequest, Forbidden) as e:
        log.warning("force-join check failed for %s: %s", chat_id, e)
        return None
    except Exception as e:
        log.warning("force-join check error for %s: %s", chat_id, e)
        return None


async def missing_channels(bot, uid):
    res = await asyncio.gather(
        *[check_member(bot, FORCE["ids"].get(c["key"]), uid) for c in FORCE_CHANNELS]
    )
    return [c for c, r in zip(FORCE_CHANNELS, res) if r is False]


def force_text() -> str:
    links = "\n".join(
        f'➜ <a href="{esc(c["url"])}">{c["name"]}</a>' for c in FORCE_CHANNELS
    )
    return (
        "๏ ʏᴏᴜ ᴍᴜsᴛ ᴊᴏɪɴ ᴛʜᴇ ғᴏʟʟᴏᴡɪɴɢ ᴄʜᴀɴɴᴇʟs ʙᴇғᴏʀᴇ ᴜsɪɴɢ ᴛʜɪs ʙᴏᴛ.\n\n"
        f"{links}\n\n"
        "๏ ᴀғᴛᴇʀ ᴊᴏɪɴɪɴɢ ᴀʟʟ ᴄʜᴀɴɴᴇʟs, ᴄʟɪᴄᴋ ᴏɴ ᴄʜᴇᴄᴋ ᴊᴏɪɴ ᴛᴏ ᴠᴇʀɪғʏ "
        "ʏᴏᴜʀ ᴍᴇᴍʙᴇʀsʜɪᴘ. ❤️‍🔥❤️‍🔥"
    )


def force_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardButton
    s, l, c = FORCE_CHANNELS
    return InlineKeyboardMarkup(
        [
            [b(s["name"], url=s["url"])],
            [b(l["name"], url=l["url"]), b(c["name"], url=c["url"])],
            [b("˹ 𝐕ᴇʀɪғɪᴄᴀᴛɪᴏɴ ˼", callback_data="fj_verify")],
        ]
    )


async def send_force_join(context: ContextTypes.DEFAULT_TYPE, chat_id: int):
    text, kb = force_text(), force_kb()
    if FORCE["pic"]:
        try:
            await context.bot.send_photo(
                chat_id, FORCE["pic"], caption=text, parse_mode=ParseMode.HTML, reply_markup=kb
            )
            return
        except Exception as e:
            log.warning("force pic send failed: %s", e)
    await context.bot.send_message(
        chat_id, text, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True
    )


async def on_verify(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = q.from_user
    missing = [] if is_admin(user.id) else await missing_channels(context.bot, user.id)
    if missing:
        names = ", ".join(
            re.sub(r"[˹˼]", "", c["name"]).strip() for c in missing
        )
        await q.answer(
            "❌ ᴘʟᴇᴀsᴇ ᴊᴏɪɴ ᴀʟʟ ᴛʜᴇ ᴄʜᴀɴɴᴇʟs ʙᴇʟᴏᴡ ғɪʀsᴛ.\n\nMissing: " + names,
            show_alert=True,
        )
        return
    await q.answer("✅ ᴠᴇʀɪғɪᴄᴀᴛɪᴏɴ sᴜᴄᴄᴇssғᴜʟ!", show_alert=True)
    try:
        await q.message.delete()
    except Exception:
        pass
    await send_welcome(context, q.message.chat_id, user)


async def add_force_pic_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    context.user_data["admin_action"] = "forcepic"
    await update.message.reply_text(
        "🖼 ᴀʙ ᴡᴏ ᴘɪᴄᴛᴜʀᴇ (photo) ʙʜᴇᴊᴏ ᴊᴏ ғᴏʀᴄᴇ ᴊᴏɪɴ ᴍᴇ ᴅɪᴋʜɴɪ ʜᴀɪ."
    )


async def remove_force_pic_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    FORCE["pic"] = None
    await cfg.update_one({"_id": "main"}, {"$unset": {"force_pic": ""}}, upsert=True)
    await update.message.reply_text("🗑 Force join pic hata di gayi (ab sirf text aayega).")


async def force_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    arg = (context.args[0].lower() if context.args else "")
    if arg not in ("on", "off"):
        await update.message.reply_text(
            f"Force join abhi: {'ON ✅' if FORCE['enabled'] else 'OFF ❌'}\nUse: /force on  ya  /force off"
        )
        return
    FORCE["enabled"] = arg == "on"
    await cfg.update_one({"_id": "main"}, {"$set": {"force_enabled": FORCE["enabled"]}}, upsert=True)
    await update.message.reply_text(f"Force join {'ON ✅' if FORCE['enabled'] else 'OFF ❌'}")


async def _probe(bot, chat_id) -> str:
    if not chat_id:
        return "⚠️ ID set nahi hai (check skip hoga)"
    try:
        m = await bot.get_chat_member(chat_id, bot.id)
        if m.status in ("administrator", "creator"):
            return "✅ OK (bot admin hai)"
        return "❌ Bot admin nahi hai"
    except Exception as e:
        return f"❌ Access nahi: {str(e)[:60]}"


async def setchannel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    keys = [c["key"] for c in FORCE_CHANNELS]
    if len(context.args) != 2 or context.args[0].lower() not in keys:
        await update.message.reply_text(
            "Use: /setchannel <name> <chat_id>\n"
            f"name = {' / '.join(keys)}\n"
            "Example: /setchannel lord -1001234567890"
        )
        return
    key = context.args[0].lower()
    cid = _parse_chat_id(context.args[1])
    FORCE["ids"][key] = cid
    await cfg.update_one({"_id": "main"}, {"$set": {f"force_ids.{key}": cid}}, upsert=True)
    await update.message.reply_text(f"Saved: {key} = {cid}\n{await _probe(context.bot, cid)}")


async def force_status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    lines = [f"Force join: {'ON ✅' if FORCE['enabled'] else 'OFF ❌'}", f"Pic: {'set ✅' if FORCE['pic'] else 'nahi hai'}", ""]
    for c in FORCE_CHANNELS:
        cid = FORCE["ids"].get(c["key"])
        lines.append(f"{c['key']}: {cid}\n   {await _probe(context.bot, cid)}")
    await update.message.reply_text("\n".join(lines))


async def chatid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Channel/group me bot ko admin banao aur wahan /chatid likho."""
    chat = update.effective_chat
    await context.bot.send_message(
        chat.id, f"Chat ID: <code>{chat.id}</code>", parse_mode=ParseMode.HTML
    )


# ───────────────────────────── /start ─────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat_id = update.effective_chat.id
    context.user_data.clear()

    referrer = None
    if context.args and context.args[0].startswith("ref_"):
        raw = context.args[0][4:]
        if raw.isdigit() and int(raw) != user.id:
            if await users.find_one({"_id": int(raw)}, {"_id": 1}):
                referrer = int(raw)

    is_new = await ensure_user(user, referrer)
    if is_new:
        if LOG_CHAT_ID:
            try:
                await context.bot.send_message(
                    int(LOG_CHAT_ID),
                    f"🆕 New user: {mention(user)} (<code>{user.id}</code>)"
                    + (f"\n🔗 Referred by: <code>{referrer}</code>" if referrer else ""),
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
        if referrer:
            reward = SETTINGS["refer_reward"]
            await users.update_one(
                {"_id": referrer},
                {"$inc": {"credits": reward, "ref_credits": reward, "ref_count": 1}},
            )
            gained = await auto_convert(referrer)
            try:
                await context.bot.send_message(
                    referrer,
                    f"🎉 <b>ɴᴀʏᴀ ʀᴇғᴇʀ!</b> {mention(user)} ᴊᴏɪɴ ʜᴜᴀ.\n"
                    f"⊙ +{reward} ᴄʀᴇᴅɪᴛ ᴍɪʟ ɢᴀʏᴀ ✅"
                    + (f"\n⊙ +{gained} ʙᴀɴ ᴘᴏᴡᴇʀ ᴀᴜᴛᴏ ᴍɪʟɪ ⚡" if gained else ""),
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass

    await send_welcome(context, chat_id, user)


# ───────────────────────────── redeem code (user side) ─────────────────────────────
async def redeem_code(uid: int, raw: str) -> str:
    code = raw.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
        return "❌ <b>ɪɴᴠᴀʟɪᴅ ᴄᴏᴅᴇ.</b> Sahi code bhejo."

    doc = await codes.find_one_and_update(
        {
            "_id": code,
            "used_by": {"$ne": uid},
            "$expr": {"$lt": [{"$size": "$used_by"}, "$max_uses"]},
        },
        {"$push": {"used_by": uid}},
        return_document=ReturnDocument.BEFORE,
    )
    if not doc:
        exists = await codes.find_one({"_id": code})
        if not exists:
            return "❌ <b>ᴄᴏᴅᴇ ɴᴀʜɪ ᴍɪʟᴀ.</b> Spelling check karo."
        if uid in exists.get("used_by", []):
            return "⚠️ <b>ᴀᴀᴘɴᴇ ʏᴇ ᴄᴏᴅᴇ ᴘᴀʜʟᴇ ʜɪ ʀᴇᴅᴇᴇᴍ ᴋᴀʀ ʟɪʏᴀ.</b>"
        return "⌛ <b>ʏᴇ ᴄᴏᴅᴇ ᴋʜᴀᴛᴀᴍ ʜᴏ ᴄʜᴜᴋᴀ ʜᴀɪ</b> (limit full)."

    field = "credits" if doc["kind"] == "credits" else "power"
    await users.update_one({"_id": uid}, {"$inc": {field: doc["amount"]}})
    gained = await auto_convert(uid) if field == "credits" else 0
    label = "ᴄʀᴇᴅɪᴛs" if field == "credits" else "ʙᴀɴ ᴘᴏᴡᴇʀ"
    return (
        "╭───「 𝐂ᴏᴅᴇ 𝐑ᴇᴅᴇᴇᴍᴇᴅ ✅ 」───╮\n\n"
        f"⊙ ᴄᴏᴅᴇ : <code>{esc(code)}</code>\n\n"
        f"⊙ ʀᴇᴡᴀʀᴅ : <b>+{doc['amount']}</b> {label}\n\n"
        + (f"⊙ ᴀᴜᴛᴏ ᴄᴏɴᴠᴇʀᴛᴇᴅ : <b>+{gained}</b> ʙᴀɴ ᴘᴏᴡᴇʀ\n\n" if gained else "")
        +
        "╰━━━━━━━━━━━━━━━━━━━━╯"
    )


async def redeem_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await ensure_user(update.effective_user)
    if not context.args:
        await update.message.reply_text("Use: /redeem CODE")
        return
    text = await redeem_code(update.effective_user.id, context.args[0])
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=back_kb())


# ───────────────────────────── user buttons ─────────────────────────────
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = q.from_user
    data = q.data
    await ensure_user(user)
    u = await get_user(user.id)
    cpp = SETTINGS["credits_per_power"]

    # force join: start banning / refer / balance pe pehle channel join check
    if data in GATED_BUTTONS and FORCE["enabled"] and not is_admin(user.id):
        if await missing_channels(context.bot, user.id):
            await q.answer()
            context.user_data.pop("awaiting", None)
            await send_force_join(context, q.message.chat_id)
            return

    if data == "home":
        context.user_data.pop("awaiting", None)
        await q.answer()
        m = q.message
        if m.video or m.animation or m.photo:
            await safe_edit(q, welcome_text(user, context.bot.first_name), main_kb())
        else:
            try:
                await m.delete()
            except Exception:
                pass
            await send_welcome(context, m.chat_id, user)

    elif data == "balance":
        context.user_data.pop("awaiting", None)
        await q.answer()
        await safe_edit(q, balance_text(u), balance_kb())

    elif data == "code":
        await q.answer()
        context.user_data["awaiting"] = "code"
        await safe_edit(
            q,
            "╭───「 𝐑ᴇᴅᴇᴇᴍ 𝐂ᴏᴅᴇ 」───╮\n\n"
            "⊙ ᴀᴀᴘᴋᴀ ʀᴇᴅᴇᴇᴍ ᴄᴏᴅᴇ ᴀʙ ᴄʜᴀᴛ ᴍᴇ ʙʜᴇᴊᴏ 👇\n\n"
            "╰━━━━━━━━━━━━━━━━━━━━╯",
            back_kb(),
        )

    elif data == "refer":
        context.user_data.pop("awaiting", None)
        await q.answer()
        link = f"https://t.me/{context.bot.username}?start=ref_{user.id}"
        text = (
            "╭────「 𝐑ᴇғᴇʀ & 𝐄ᴀʀɴ 」────╮\n\n"
            "⊙ ɪɴᴠɪᴛᴇ ғʀɪᴇɴᴅs & ᴇᴀʀɴ ʀᴇᴡᴀʀᴅs!\n\n"
            f"⌯ ʀᴇғᴇʀ ʟɪɴᴋ: {esc(link)}\n"
            f"⌯ ᴛᴏᴛᴀʟ ʀᴇғᴇʀʀᴀʟs: <b>{u.get('ref_count', 0)}</b>\n\n"
            "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
            f"⌯ 1 ʀᴇғᴇʀ = {SETTINGS['refer_reward']} ᴄʀᴇᴅɪᴛ • "
            f"{cpp} ᴄʀᴇᴅɪᴛ = 1 ʙᴀɴ ᴘᴏᴡᴇʀ"
        )
        share = (
            "https://t.me/share/url?url="
            + link
            + "&text=Join%20this%20powerful%20banning%20bot!"
        )
        await safe_edit(
            q, text, back_kb([[InlineKeyboardButton("⌯ sʜᴀʀᴇ ʟɪɴᴋ ⌯", url=share)]])
        )

    elif data == "ban":
        if u.get("power", 0) < 1:
            await q.answer(
                "❌ Ban power nahi hai! Refer karke credit kamao, "
                f"{cpp} credit = 1 power.",
                show_alert=True,
            )
            return
        await q.answer()
        context.user_data["awaiting"] = "target"
        kb = ReplyKeyboardMarkup(
            [
                [
                    KeyboardButton(
                        "⌯ ᴀᴅᴅ ᴛᴀʀɢᴇᴛ ⌯",
                        request_users=KeyboardButtonRequestUsers(
                            request_id=1,
                            user_is_bot=False,
                            max_quantity=1,
                            request_name=True,
                            request_username=True,
                        ),
                    )
                ],
                [KeyboardButton(CANCEL_TEXT)],
            ],
            resize_keyboard=True,
            one_time_keyboard=True,
        )
        await context.bot.send_message(
            q.message.chat_id,
            "╭────「 𝐒ᴛᴀʀᴛ 𝐁ᴀɴɴɪɴɢ 」────╮\n\n"
            f"⊙ ʙᴀɴ ᴘᴏᴡᴇʀ : <b>{u.get('power', 0)}</b>\n\n"
            "⌯ ɴᴇᴇᴄʜᴇ <b>ᴀᴅᴅ ᴛᴀʀɢᴇᴛ</b> ᴘᴇ ᴄʟɪᴄᴋ ᴋᴀʀᴋᴇ ᴛᴀʀɢᴇᴛ ᴄʜᴏᴏsᴇ ᴋᴀʀᴏ\n"
            "⌯ ʏᴀ @ᴜsᴇʀɴᴀᴍᴇ ʙʜᴇᴊ ᴅᴏ\n\n"
            "╰━━━━━━━━━━━━━━━━━━━━╯",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )


# ───────────────────────────── ban flow ─────────────────────────────
# ═══════════════════ LIVE REPORTING ANIMATION (simulated) ═══════════════════
# Telegram jaise official report categories (har run me kam se kam 4 aate hain)
OFFICIAL_TYPES = [
    "ᴄᴏᴘʏʀɪɢʜᴛ", "ғᴀᴋᴇ ᴀᴄᴄᴏᴜɴᴛ", "ᴏᴛʜᴇʀ", "sᴘᴀᴍ", "ʜᴀᴛᴇ sᴘᴇᴇᴄʜ",
]
REPORT_TYPES = OFFICIAL_TYPES + [
    # classic
    "sᴄᴀᴍ", "ʜᴀʀᴀssᴍᴇɴᴛ", "ʙᴏᴛ ᴀᴄᴛɪᴠɪᴛʏ", "ɪᴍᴘᴇʀsᴏɴᴀᴛɪᴏɴ", "ᴀᴅs sᴘᴀᴍ",
    "ᴘʜɪsʜɪɴɢ", "ᴛᴏxɪᴄ ʙᴇʜᴀᴠɪᴏᴜʀ", "ғʟᴏᴏᴅɪɴɢ", "ʀᴜʟᴇ ᴠɪᴏʟᴀᴛɪᴏɴ",
    "ᴍɪsʟᴇᴀᴅɪɴɢ ʟɪɴᴋs",
    # heavy sounding
    "ᴍᴀss ᴅᴍ sᴘᴀᴍ", "ᴄʜᴀɴɴᴇʟ ʜɪᴊᴀᴄᴋɪɴɢ", "ғᴀᴋᴇ ɢɪᴠᴇᴀᴡᴀʏ", "ᴘɪʀᴀᴄʏ ʟɪɴᴋs",
    "ᴄʜᴇᴀᴛɪɴɢ ʟɪɴᴋs", "ᴄʀʏᴘᴛᴏ sᴄᴀᴍ", "ᴘᴀɪᴅ ᴘʀᴏᴍᴏ sᴘᴀᴍ", "ɢʀᴏᴜᴘ ʀᴀɪᴅɪɴɢ",
    "ɴᴀᴍᴇ sᴛᴇᴀʟɪɴɢ", "ɪɴᴠɪᴛᴇ ᴀʙᴜsᴇ", "ʙᴏᴛ ɴᴇᴛᴡᴏʀᴋ", "ʟɪɴᴋ ғʟᴏᴏᴅɪɴɢ",
    "ᴍᴀʟɪᴄɪᴏᴜs ᴀᴅs", "ғᴀᴋᴇ ᴏғғᴇʀs",
    # extra real-sounding
    "ᴄᴏɴᴛᴇɴᴛ ᴛʜᴇғᴛ", "ʙʀᴀɴᴅ ɪᴍᴘᴇʀsᴏɴᴀᴛɪᴏɴ", "ᴍɪsʟᴇᴀᴅɪɴɢ ɪɴғᴏ",
    "ᴀᴜᴛᴏ ғᴏʀᴡᴀʀᴅ sᴘᴀᴍ", "ғᴀᴋᴇ ᴠᴇʀɪғɪᴄᴀᴛɪᴏɴ", "sᴘᴀᴍ ʙᴏᴛ ɪɴᴠɪᴛᴇs",
    "ᴍᴇᴍᴇ ʀᴀɪᴅɪɴɢ", "ᴇᴍᴏᴊɪ sᴘᴀᴍ", "ɢʀᴏᴜᴘ ʙᴏᴏsᴛ sᴄᴀᴍ", "ʀᴀɴᴅᴏᴍ ʟɪɴᴋs",
]
MOD_NAMES = ["ᴀʀʏᴀɴ", "sᴀʀᴀʜ", "ᴋᴀʙᴇᴇʀ", "ᴍɪʀᴀ", "ᴠɪᴋʀᴀᴍ", "ɴᴇʜᴀ", "ʀᴏʜᴀɴ"]
PRIORITIES = ["ʜɪɢʜ", "ᴄʀɪᴛɪᴄᴀʟ", "ᴜʀɢᴇɴᴛ"]
NODES = ["ɴᴏᴅᴇ-03", "ɴᴏᴅᴇ-07", "ɴᴏᴅᴇ-11", "ɴᴏᴅᴇ-14", "ɴᴏᴅᴇ-21"]
METHOD_LINE = "⌯ ʙᴀɴɴɪɴɢ ᴍᴇᴛʜᴏᴅ : <i>ʟɪᴠᴇ sɪᴍᴜʟᴀᴛɪᴏɴ ᴇɴɢɪɴᴇ</i>"
OUTCOME_LINE = "⌯ ᴏᴜᴛᴄᴏᴍᴇ : <i>ғᴏʀ ғᴜɴ ᴏɴʟʏ • ɴᴏ ʀᴇᴀʟ ᴀᴄᴛɪᴏɴ</i>"


def bar(pct: int) -> str:
    f = pct // 10
    return "█" * f + "░" * (10 - f)


def lr_frame(label: str, pct: int, lines) -> str:
    body = "\n".join(lines)
    return (
        "╭──「 𝐋ɪᴠᴇ 𝐑ᴇᴘᴏʀᴛɪɴɢ 」──╮\n\n"
        f"⌯ ᴛᴀʀɢᴇᴛ : <b>{esc(label)}</b>\n"
        f"{body}\n\n"
        f"<code>{bar(pct)}</code> <b>{pct}%</b>\n"
        "╰━━━━━━━━━━━━━━━━━━╯\n"
        + METHOD_LINE
    )


def rank_for(n: int) -> str:
    if n >= 40:
        return "ʟᴇɢᴇɴᴅ ʀᴇᴘᴏʀᴛᴇʀ ★★★★★"
    if n >= 15:
        return "ᴇʟɪᴛᴇ ʀᴇᴘᴏʀᴛᴇʀ ★★★★"
    if n >= 5:
        return "ᴘʀᴏ ʀᴇᴘᴏʀᴛᴇʀ ★★★"
    return "ʀᴏᴏᴋɪᴇ ʀᴇᴘᴏʀᴛᴇʀ ★"


def make_script(total: int):
    """Har baar random case id, 12 report types, mod, speed, node — sab alag."""
    case = f"#BN-{random.randint(10000, 99999)}"
    others = [x for x in REPORT_TYPES if x not in OFFICIAL_TYPES]
    t = random.sample(OFFICIAL_TYPES, 4) + random.sample(others, 8)
    random.shuffle(t)
    mod = random.choice(MOD_NAMES)
    node = random.choice(NODES)
    ping = random.randint(28, 85)
    speed = round(random.uniform(2.5, 9.9), 1)
    mods_active = random.randint(2, 4)
    prio = random.choice(PRIORITIES)

    # reports sent counter: hamesha badhta hua, total tak
    counts = []
    prev = 2
    for frac in (0.12, 0.28, 0.48, 0.66, 0.84):
        prev = max(prev + 1, int(total * frac))
        counts.append(prev)
    c4, c5, c6, c7, c8 = counts

    def row(i, done):
        return f"▸ #{i} ➜ {t[i - 1]} ··· {'✔' if done else '⟳'}"

    def rows(a, b):
        return [row(i, i < b) for i in range(a, b + 1)]

    frames = [
        (0, ["⌯ ᴄᴏɴɴᴇᴄᴛɪɴɢ ᴛᴏ ᴍᴏᴅᴇʀᴀᴛɪᴏɴ ǫᴜᴇᴜᴇ ⟳"]),
        (
            12,
            [
                "◈ ǫᴜᴇᴜᴇ : ᴄᴏɴɴᴇᴄᴛᴇᴅ ✔",
                f"◈ ɴᴏᴅᴇ : {node} • ᴘɪɴɢ {ping}ᴍs",
                f"◈ ᴄᴀsᴇ ɪᴅ : <code>{case}</code>",
            ],
        ),
        (24, rows(1, 4)),
        (38, rows(3, 6) + ["", f"◈ ʀᴇᴘᴏʀᴛs sᴇɴᴛ : <b>{c4}</b>"]),
        (52, rows(6, 9) + ["", f"◈ ʀᴇᴘᴏʀᴛs sᴇɴᴛ : <b>{c5}</b>"]),
        (66, rows(9, 12) + ["", f"◈ ʀᴇᴘᴏʀᴛs sᴇɴᴛ : <b>{c6}</b>"]),
        (
            78,
            [
                "",
                f"◈ ʀᴇᴘᴏʀᴛs sᴇɴᴛ : <b>{c7}</b>",
                f"◈ sᴘᴇᴇᴅ : <b>{speed}/sᴇᴄ</b>",
                f"◈ ᴍᴏᴅs ᴀᴄᴛɪᴠᴇ : <b>{mods_active}</b>",
                f"◈ ᴘʀɪᴏʀɪᴛʏ : <b>{prio}</b>",
                f"◈ ᴛᴏᴘ ᴛʏᴘᴇ : <b>{t[0]}</b>",
            ],
        ),
        (
            88,
            [
                "",
                f"◈ ʀᴇᴘᴏʀᴛs sᴇɴᴛ : <b>{c8}</b>",
                f"◈ ᴍᴏᴅ_{mod} : ʀᴇᴠɪᴇᴡɪɴɢ ⟳",
                "◈ ᴀɢʀᴇᴇᴅ : <b>4/7</b>",
            ],
        ),
    ]
    if random.random() < 0.10:  # rare twist
        frames.append(
            (
                88,
                [
                    "",
                    "◈ ᴛᴀʀɢᴇᴛ ɴᴇ ᴀᴘᴘᴇᴀʟ ᴋɪʏᴀ ⟳",
                    "◈ ᴀᴘᴘᴇᴀʟ : <b>✘ ʀᴇᴊᴇᴄᴛᴇᴅ</b>",
                    "◈ ʀᴇᴘᴏʀᴛs ʀᴇsᴜᴍᴇ ʜᴏ ʀᴀʜᴇ ʜᴀɪɴ ➜",
                ],
            )
        )
    frames.append(
        (
            96,
            [
                "",
                f"◈ ʀᴇᴘᴏʀᴛs sᴇɴᴛ : <b>{total}</b>",
                "◈ ᴀɢʀᴇᴇᴅ : <b>7/7 ✔</b>",
                "◈ sᴛᴀᴛᴜs : <b>ʀᴇᴘᴏʀᴛɪɴɢ sᴜᴄᴄᴇssғᴜʟ ●</b>",
            ],
        )
    )
    return case, frames


async def run_ban(update: Update, context: ContextTypes.DEFAULT_TYPE, label: str, target_id=None):
    user = update.effective_user
    msg = update.effective_message
    context.user_data.pop("awaiting", None)

    if target_id is not None:
        if target_id == user.id:
            await msg.reply_text("ᴋʜᴜᴅ ᴋᴏ ʀᴇᴘᴏʀᴛ ɴᴀʜɪ ʜᴏɢᴀ ✘", reply_markup=ReplyKeyboardRemove())
            return
        if is_admin(target_id) or target_id == context.bot.id:
            await msg.reply_text("ʏᴇ ᴛᴀʀɢᴇᴛ ᴘʀᴏᴛᴇᴄᴛᴇᴅ ʜᴀɪ ✘", reply_markup=ReplyKeyboardRemove())
            return

    after = await users.find_one_and_update(
        {"_id": user.id, "power": {"$gte": 1}},
        {"$inc": {"power": -1, "bans_done": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if not after:
        await msg.reply_text("ʙᴀɴ ᴘᴏᴡᴇʀ ᴋʜᴀᴛᴀᴍ ✘", reply_markup=ReplyKeyboardRemove())
        return

    await msg.reply_text("⌯ ᴛᴀʀɢᴇᴛ ʟᴏᴄᴋᴇᴅ ✔", reply_markup=ReplyKeyboardRemove())

    total = random.randint(20, 99)  # har baar alag amount
    case, frames = make_script(total)
    started = time.monotonic()

    status = await msg.reply_text(
        lr_frame(label, frames[0][0], frames[0][1]), parse_mode=ParseMode.HTML
    )
    for pct, lines in frames[1:]:
        await asyncio.sleep(1.0)
        try:
            await status.edit_text(lr_frame(label, pct, lines), parse_mode=ParseMode.HTML)
        except (BadRequest, RetryAfter):
            pass
    await asyncio.sleep(1.2)
    elapsed = time.monotonic() - started

    id_line = f"⌯ ɪᴅ : <code>{target_id}</code>\n" if target_id else ""
    await status.edit_text(
        "╭「 𝐑ᴇᴘᴏʀᴛɪɴɢ 𝐒ᴜᴄᴄᴇss 」╮\n\n"
        "✦ ʀᴇᴘᴏʀᴛɪɴɢ ᴄᴏᴍᴘʟᴇᴛᴇ ✦\n\n"
        f"⌯ ᴛᴀʀɢᴇᴛ : <b>{esc(label)}</b>\n"
        f"{id_line}"
        f"⌯ ᴄᴀsᴇ : <code>{case}</code>\n"
        f"⌯ ᴛᴏᴛᴀʟ ʀᴇᴘᴏʀᴛs : <b>{total}</b>\n"
        f"⌯ ᴛɪᴍᴇ : <b>{elapsed:.1f}s</b>\n\n"
        f"<code>{bar(100)}</code> <b>100%</b>\n\n"
        "⌯ ᴏᴜᴛᴄᴏᴍᴇ : <i>ʀᴇᴘᴏʀᴛ sɪᴍᴜʟᴀᴛɪᴏɴ ᴄᴏᴍᴘʟᴇᴛᴇ</i> ✔\n\n"
        "⌯ ɴᴏᴛᴇ : <i>⌯ ɴᴏᴛᴇ : ᴛᴀʀɢᴇᴛ ʀᴇᴠɪᴇᴡ ᴡɪʟʟ ʙᴇ ᴄᴏᴍᴘʟᴇᴛᴇᴅ ᴡɪᴛʜɪɴ 24–48 ʜᴏᴜʀs..</i>\n"
        "╰━━━━━━━━━━━━━━━━━━╯",
        parse_mode=ParseMode.HTML,
        reply_markup=back_kb(),
    )


async def on_users_shared(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("awaiting") != "target":
        return
    shared = update.effective_message.users_shared
    if not shared or not shared.users:
        return
    su = shared.users[0]
    label = su.first_name or (f"@{su.username}" if su.username else str(su.user_id))
    if su.username:
        label = f"{label} (@{su.username})" if su.first_name else f"@{su.username}"
    await run_ban(update, context, label, su.user_id)


# ═══════════════════════════ ADMIN PANEL ═══════════════════════════
OWNER_ONLY = {"addadmin", "rmadmin", "listadmin", "setrefer", "setcpp"}

ADMIN_PROMPTS = {
    "addcredit": "➕ <b>ᴀᴅᴅ ᴄʀᴇᴅɪᴛs</b>\n\nFormat: <code>user_id amount</code>\nExample: <code>123456789 10</code>",
    "rmcredit": "➖ <b>ʀᴇᴍᴏᴠᴇ ᴄʀᴇᴅɪᴛs</b>\n\nFormat: <code>user_id amount</code>",
    "addpower": "⚡ <b>ᴀᴅᴅ ʙᴀɴ ᴘᴏᴡᴇʀ</b>\n\nFormat: <code>user_id amount</code>",
    "rmpower": "🔻 <b>ʀᴇᴍᴏᴠᴇ ʙᴀɴ ᴘᴏᴡᴇʀ</b>\n\nFormat: <code>user_id amount</code>",
    "info": "🔎 <b>ᴜsᴇʀ ɪɴғᴏ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>",
    "block": "🚫 <b>ʙʟᴏᴄᴋ ᴜsᴇʀ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>",
    "unblock": "✅ <b>ᴜɴʙʟᴏᴄᴋ ᴜsᴇʀ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>",
    "broadcast": "📢 <b>ʙʀᴏᴀᴅᴄᴀsᴛ</b>\n\nAb wo message bhejo (text/photo/video) jo sabko bhejna hai.",
    "gencode": (
        "🎟 <b>ɢᴇɴᴇʀᴀᴛᴇ ʀᴇᴅᴇᴇᴍ ᴄᴏᴅᴇ</b>\n\n"
        "Format: <code>type amount max_uses [CUSTOMCODE]</code>\n"
        "type = <code>credits</code> ya <code>power</code>\n\n"
        "Examples:\n"
        "<code>credits 10 5</code>  → 10 credit, 5 log use kar sakte\n"
        "<code>power 1 1 FREEBAN</code>  → custom code, 1 banda"
    ),
    "delcode": "🗑 <b>ᴅᴇʟᴇᴛᴇ ᴄᴏᴅᴇ</b>\n\nFormat: <code>CODE</code>",
    "addadmin": "👑 <b>ᴀᴅᴅ ᴀᴅᴍɪɴ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>\n(Us user ne bot start kiya hona chahiye)",
    "rmadmin": "🗑 <b>ʀᴇᴍᴏᴠᴇ ᴀᴅᴍɪɴ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>",
    "setrefer": "🎁 <b>sᴇᴛ ʀᴇғᴇʀ ʀᴇᴡᴀʀᴅ</b>\n\nEk refer pe kitne credit milein? Number bhejo.",
    "setcpp": "⚙️ <b>sᴇᴛ ᴄʀᴇᴅɪᴛs ᴘᴇʀ ᴘᴏᴡᴇʀ</b>\n\nKitne credit = 1 ban power? Number bhejo.",
}


def admin_kb(uid: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardButton
    rows = [
        [b("📊 sᴛᴀᴛs", callback_data="adm:stats"), b("🔎 ᴜsᴇʀ ɪɴғᴏ", callback_data="adm:info")],
        [b("➕ ᴀᴅᴅ ᴄʀᴇᴅɪᴛ", callback_data="adm:addcredit"), b("➖ ʀᴇᴍᴏᴠᴇ ᴄʀᴇᴅɪᴛ", callback_data="adm:rmcredit")],
        [b("⚡ ᴀᴅᴅ ᴘᴏᴡᴇʀ", callback_data="adm:addpower"), b("🔻 ʀᴇᴍᴏᴠᴇ ᴘᴏᴡᴇʀ", callback_data="adm:rmpower")],
        [b("🎟 ɢᴇɴ ᴄᴏᴅᴇ", callback_data="adm:gencode"), b("📋 ᴄᴏᴅᴇs ʟɪsᴛ", callback_data="adm:listcodes")],
        [b("🗑 ᴅᴇʟ ᴄᴏᴅᴇ", callback_data="adm:delcode"), b("📢 ʙʀᴏᴀᴅᴄᴀsᴛ", callback_data="adm:broadcast")],
        [b("🚫 ʙʟᴏᴄᴋ", callback_data="adm:block"), b("✅ ᴜɴʙʟᴏᴄᴋ", callback_data="adm:unblock")],
    ]
    if is_owner(uid):
        rows += [
            [b("👑 ᴀᴅᴅ ᴀᴅᴍɪɴ", callback_data="adm:addadmin"), b("🗑 ʀᴇᴍᴏᴠᴇ ᴀᴅᴍɪɴ", callback_data="adm:rmadmin")],
            [b("📜 ᴀᴅᴍɪɴ ʟɪsᴛ", callback_data="adm:listadmin"), b("⚙️ sᴇᴛᴛɪɴɢs", callback_data="adm:settings")],
        ]
    rows.append([b("✖️ ᴄʟᴏsᴇ", callback_data="adm:close")])
    return InlineKeyboardMarkup(rows)


def admin_back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("⌯ ʙᴀᴄᴋ ᴛᴏ ᴀᴅᴍɪɴ ᴘᴀɴᴇʟ ⌯", callback_data="adm:panel")]]
    )


def admin_header(uid: int) -> str:
    role = "ᴏᴡɴᴇʀ 👑" if is_owner(uid) else "ᴀᴅᴍɪɴ 🛡"
    return (
        "╭───「 𝐀ᴅᴍɪɴ 𝐏ᴀɴᴇʟ 」───╮\n\n"
        f"⊙ ʀᴏʟᴇ : {role}\n\n"
        "╰━━━━━━━━━━━━━━━━╯"
    )


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        return  # normal users ko kuch nahi dikhega
    context.user_data.pop("admin_action", None)
    await update.message.reply_text(
        admin_header(uid), parse_mode=ParseMode.HTML, reply_markup=admin_kb(uid)
    )


async def on_admin_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    if not is_admin(uid):
        await q.answer("Not allowed", show_alert=True)
        return
    await q.answer()
    action = q.data.split(":", 1)[1]

    if action in OWNER_ONLY or action == "settings":
        if not is_owner(uid):
            await q.answer("Sirf owner ke liye", show_alert=True)
            return

    if action == "panel":
        context.user_data.pop("admin_action", None)
        await safe_edit(q, admin_header(uid), admin_kb(uid))

    elif action == "close":
        context.user_data.pop("admin_action", None)
        try:
            await q.message.delete()
        except Exception:
            pass

    elif action == "stats":
        agg = await users.aggregate(
            [
                {
                    "$group": {
                        "_id": None,
                        "credits": {"$sum": "$credits"},
                        "power": {"$sum": "$power"},
                        "bans": {"$sum": "$bans_done"},
                        "refs": {"$sum": "$ref_count"},
                    }
                }
            ]
        ).to_list(1)
        a = agg[0] if agg else {}
        total = await users.count_documents({})
        blocked = await users.count_documents({"blocked": True})
        ncodes = await codes.count_documents({})
        top = []
        async for d in users.find({"ref_count": {"$gt": 0}}).sort("ref_count", -1).limit(5):
            nm = esc(d.get("name") or d["_id"])
            top.append(f"• {nm} (<code>{d['_id']}</code>) — {d['ref_count']}")
        await safe_edit(
            q,
            "📊 <b>ʙᴏᴛ sᴛᴀᴛs</b>\n\n"
            f"👥 Total users: <b>{total}</b>\n"
            f"🚫 Blocked: <b>{blocked}</b>\n"
            f"💰 Credits in circulation: <b>{a.get('credits', 0)}</b>\n"
            f"⚡ Ban power in circulation: <b>{a.get('power', 0)}</b>\n"
            f"🔨 Total bans done: <b>{a.get('bans', 0)}</b>\n"
            f"🔗 Total referrals: <b>{a.get('refs', 0)}</b>\n"
            f"🎟 Redeem codes: <b>{ncodes}</b>\n\n"
            "🏆 <b>ᴛᴏᴘ ʀᴇғᴇʀʀᴇʀs</b>\n" + ("\n".join(top) if top else "—"),
            admin_back_kb(),
        )

    elif action == "listcodes":
        lines = []
        async for c in codes.find({}).sort("created", -1).limit(20):
            lines.append(
                f"<code>{esc(c['_id'])}</code> — {c['amount']} {c['kind']} "
                f"({len(c.get('used_by', []))}/{c['max_uses']})"
            )
        await safe_edit(
            q,
            "📋 <b>ʀᴇᴅᴇᴇᴍ ᴄᴏᴅᴇs</b> (latest 20)\n\n" + ("\n".join(lines) if lines else "Koi code nahi hai."),
            admin_back_kb(),
        )

    elif action == "listadmin":
        lines = [f"👑 Owner: <code>{i}</code>" for i in sorted(OWNER_IDS)]
        lines += [f"🛡 Admin: <code>{i}</code>" for i in sorted(DB_ADMINS)]
        await safe_edit(q, "📜 <b>ᴀᴅᴍɪɴ ʟɪsᴛ</b>\n\n" + "\n".join(lines), admin_back_kb())

    elif action == "settings":
        b = InlineKeyboardButton
        kb = InlineKeyboardMarkup(
            [
                [b("🎁 sᴇᴛ ʀᴇғᴇʀ ʀᴇᴡᴀʀᴅ", callback_data="adm:setrefer")],
                [b("⚙️ sᴇᴛ ᴄʀᴇᴅɪᴛs/ᴘᴏᴡᴇʀ", callback_data="adm:setcpp")],
                [b("⌯ ʙᴀᴄᴋ ᴛᴏ ᴀᴅᴍɪɴ ᴘᴀɴᴇʟ ⌯", callback_data="adm:panel")],
            ]
        )
        await safe_edit(
            q,
            "⚙️ <b>sᴇᴛᴛɪɴɢs</b>\n\n"
            f"🎁 Refer reward: <b>{SETTINGS['refer_reward']}</b> credit\n"
            f"⚡ 1 ban power = <b>{SETTINGS['credits_per_power']}</b> credits",
            kb,
        )

    elif action in ADMIN_PROMPTS:
        context.user_data["admin_action"] = action
        await safe_edit(q, ADMIN_PROMPTS[action], admin_back_kb())


async def resolve_target(token: str):
    token = token.strip()
    if token.lstrip("-").isdigit():
        return int(token)
    doc = await users.find_one({"username": token.lstrip("@").lower()}, {"_id": 1})
    return doc["_id"] if doc else None


async def do_broadcast(context: ContextTypes.DEFAULT_TYPE, msg):
    sent = failed = 0
    async for doc in users.find({"blocked": {"$ne": True}}, {"_id": 1}):
        try:
            await context.bot.copy_message(doc["_id"], msg.chat_id, msg.message_id)
            sent += 1
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            try:
                await context.bot.copy_message(doc["_id"], msg.chat_id, msg.message_id)
                sent += 1
            except Exception:
                failed += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.06)
    await context.bot.send_message(
        msg.chat_id,
        f"📢 Broadcast done ✅\nSent: {sent}\nFailed: {failed}",
        reply_markup=admin_back_kb(),
    )


async def handle_admin_input(update: Update, context: ContextTypes.DEFAULT_TYPE, act: str):
    msg = update.effective_message
    me = update.effective_user.id
    back = admin_back_kb()
    H = ParseMode.HTML
    text = (msg.text or "").strip()
    parts = text.split()

    if act in OWNER_ONLY and not is_owner(me):
        return

    if act == "broadcast":
        context.application.create_task(do_broadcast(context, msg))
        await msg.reply_text("📢 Broadcast start ho gaya...")
        return

    if not parts:
        await msg.reply_text("❌ Format galat hai.", reply_markup=back)
        return

    # ---------- settings ----------
    if act in ("setrefer", "setcpp"):
        if not parts[0].isdigit() or int(parts[0]) < 1:
            await msg.reply_text("❌ 1 ya usse bada number bhejo.", reply_markup=back)
            return
        key = "refer_reward" if act == "setrefer" else "credits_per_power"
        SETTINGS[key] = int(parts[0])
        await cfg.update_one({"_id": "main"}, {"$set": {key: SETTINGS[key]}}, upsert=True)
        await msg.reply_text(f"✅ Updated! {key} = <b>{SETTINGS[key]}</b>", parse_mode=H, reply_markup=back)
        return

    # ---------- redeem codes ----------
    if act == "gencode":
        if len(parts) < 3:
            await msg.reply_text("❌ Format: <code>type amount max_uses [CODE]</code>", parse_mode=H, reply_markup=back)
            return
        kind_raw = parts[0].lower()
        if kind_raw in ("credit", "credits", "c"):
            kind = "credits"
        elif kind_raw in ("power", "p", "ban"):
            kind = "power"
        else:
            await msg.reply_text("❌ type sirf <code>credits</code> ya <code>power</code>.", parse_mode=H, reply_markup=back)
            return
        if not (parts[1].isdigit() and parts[2].isdigit()) or int(parts[1]) < 1 or int(parts[2]) < 1:
            await msg.reply_text("❌ amount aur max_uses 1 ya usse bade number hone chahiye.", reply_markup=back)
            return
        if len(parts) >= 4:
            code = parts[3].upper()
            if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
                await msg.reply_text("❌ Code me sirf A-Z, 0-9, - _ (3-32 chars).", reply_markup=back)
                return
        else:
            alphabet = string.ascii_uppercase + string.digits
            code = "ASH-" + "".join(secrets.choice(alphabet) for _ in range(8))
        if await codes.find_one({"_id": code}, {"_id": 1}):
            await msg.reply_text("❌ Ye code pehle se hai. Dusra naam do.", reply_markup=back)
            return
        await codes.insert_one(
            {
                "_id": code,
                "kind": kind,
                "amount": int(parts[1]),
                "max_uses": int(parts[2]),
                "used_by": [],
                "created_by": me,
                "created": datetime.now(timezone.utc),
            }
        )
        await msg.reply_text(
            "🎟 <b>ᴄᴏᴅᴇ ʙᴀɴ ɢᴀʏᴀ ✅</b>\n\n"
            f"Code: <code>{code}</code>\n"
            f"Reward: <b>{parts[1]}</b> {kind}\n"
            f"Max uses: <b>{parts[2]}</b>\n\n"
            "User ko bolo: ᴀʙ Balance → Redeem Code, ya <code>/redeem " + code + "</code>",
            parse_mode=H,
            reply_markup=back,
        )
        return

    if act == "delcode":
        res = await codes.delete_one({"_id": parts[0].upper()})
        await msg.reply_text("🗑 Deleted ✅" if res.deleted_count else "❌ Code nahi mila.", reply_markup=back)
        return

    # ---------- admin manage ----------
    if act in ("addadmin", "rmadmin"):
        uid = await resolve_target(parts[0])
        if uid is None:
            await msg.reply_text("❌ User nahi mila (usne bot start kiya hona chahiye).", reply_markup=back)
            return
        if act == "addadmin":
            if is_owner(uid):
                await msg.reply_text("👑 Ye already owner hai.", reply_markup=back)
                return
            await admins_col.update_one({"_id": uid}, {"$set": {"added_by": me}}, upsert=True)
            DB_ADMINS.add(uid)
            await msg.reply_text(f"✅ <code>{uid}</code> ab admin hai.", parse_mode=H, reply_markup=back)
            try:
                await context.bot.send_message(uid, "🛡 Aap ab bot ke <b>ᴀᴅᴍɪɴ</b> ban gaye! /admin likho.", parse_mode=H)
            except Exception:
                pass
        else:
            if is_owner(uid):
                await msg.reply_text("❌ Owner ko remove nahi kar sakte.", reply_markup=back)
                return
            await admins_col.delete_one({"_id": uid})
            DB_ADMINS.discard(uid)
            await msg.reply_text(f"🗑 <code>{uid}</code> admin list se hata diya.", parse_mode=H, reply_markup=back)
        return

    # ---------- user based actions ----------
    uid = await resolve_target(parts[0])
    if uid is None:
        await msg.reply_text("❌ User nahi mila (usne bot start kiya hona chahiye).", reply_markup=back)
        return
    target = await get_user(uid)
    if not target:
        await msg.reply_text("❌ Ye user database me nahi hai.", reply_markup=back)
        return

    if act == "info":
        await msg.reply_text(
            "🔎 <b>ᴜsᴇʀ ɪɴғᴏ</b>\n\n"
            f"ID: <code>{uid}</code>\n"
            f"Name: {esc(target.get('name', ''))}\n"
            f"Username: @{esc(target.get('username', '')) or '—'}\n"
            f"Credits: <b>{target.get('credits', 0)}</b>\n"
            f"Ref credits: <b>{target.get('ref_credits', 0)}</b>\n"
            f"Referrals: <b>{target.get('ref_count', 0)}</b>\n"
            f"Ban power: <b>{target.get('power', 0)}</b>\n"
            f"Bans done: <b>{target.get('bans_done', 0)}</b>\n"
            f"Blocked: <b>{'Yes' if target.get('blocked') else 'No'}</b>",
            parse_mode=H,
            reply_markup=back,
        )
        return

    if act in ("block", "unblock"):
        if act == "block" and is_admin(uid):
            await msg.reply_text("❌ Admin/Owner ko block nahi kar sakte.", reply_markup=back)
            return
        await users.update_one({"_id": uid}, {"$set": {"blocked": act == "block"}})
        await msg.reply_text(
            f"{'🚫 Blocked' if act == 'block' else '✅ Unblocked'}: <code>{uid}</code>",
            parse_mode=H,
            reply_markup=back,
        )
        return

    # credit / power adjust
    if len(parts) < 2 or not parts[1].isdigit() or int(parts[1]) <= 0:
        await msg.reply_text("❌ Amount galat hai. Format: <code>user_id amount</code>", parse_mode=H, reply_markup=back)
        return
    amount = int(parts[1])
    field = "credits" if act in ("addcredit", "rmcredit") else "power"
    adding = act in ("addcredit", "addpower")
    new_val = target.get(field, 0) + amount if adding else max(0, target.get(field, 0) - amount)
    await users.update_one({"_id": uid}, {"$set": {field: new_val}})
    converted = await auto_convert(uid) if (field == "credits" and adding) else 0
    label = "ᴄʀᴇᴅɪᴛs" if field == "credits" else "ʙᴀɴ ᴘᴏᴡᴇʀ"
    await msg.reply_text(
        f"✅ Done! <code>{uid}</code> ᴋᴀ {label}: <b>{new_val}</b>"
        + (f"\n⚡ ᴀᴜᴛᴏ ᴄᴏɴᴠᴇʀᴛᴇᴅ: +{converted} ʙᴀɴ ᴘᴏᴡᴇʀ" if converted else ""),
        parse_mode=H,
        reply_markup=back,
    )
    if adding:
        try:
            await context.bot.send_message(
                uid, f"🎁 ᴀᴅᴍɪɴ ɴᴇ ᴀᴀᴘᴋᴏ <b>{amount}</b> {label} ᴅɪʏᴇ!", parse_mode=H
            )
        except Exception:
            pass


# ───────────────────────────── text router ─────────────────────────────
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    text = (update.effective_message.text or "").strip()

    act = context.user_data.get("admin_action")
    if act == "forcepic" and is_admin(user.id):
        await update.effective_message.reply_text("🖼 Photo bhejo (text nahi). Cancel ke liye /start.")
        return
    if act and is_admin(user.id):
        context.user_data.pop("admin_action", None)
        await handle_admin_input(update, context, act)
        return

    if text == CANCEL_TEXT:
        context.user_data.pop("awaiting", None)
        await update.effective_message.reply_text(
            "✅ ᴄᴀɴᴄᴇʟʟᴇᴅ.", reply_markup=ReplyKeyboardRemove()
        )
        await send_welcome(context, update.effective_chat.id, user)
        return

    awaiting = context.user_data.get("awaiting")

    if awaiting == "code":
        context.user_data.pop("awaiting", None)
        await ensure_user(user)
        result = await redeem_code(user.id, text)
        await update.effective_message.reply_text(
            result, parse_mode=ParseMode.HTML, reply_markup=back_kb()
        )
        return

    if awaiting == "target":
        if re.fullmatch(r"@?[A-Za-z0-9_]{4,32}", text):
            label = text if text.startswith("@") else f"@{text}"
            await run_ban(update, context, label)
        else:
            await update.effective_message.reply_text(
                "⌯ ᴛᴀʀɢᴇᴛ ᴀᴅᴅ ʙᴜᴛᴛᴏɴ ᴅᴀʙᴀᴏ ʏᴀ ᴠᴀʟɪᴅ @ᴜsᴇʀɴᴀᴍᴇ ʙʜᴇᴊᴏ."
            )


async def on_admin_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_admin(uid):
        return
    msg = update.effective_message
    act = context.user_data.get("admin_action")

    if act == "forcepic":
        if not msg.photo:
            await msg.reply_text("❌ Sirf photo bhejo (file/video nahi).")
            return
        fid = msg.photo[-1].file_id
        FORCE["pic"] = fid
        await cfg.update_one({"_id": "main"}, {"$set": {"force_pic": fid}}, upsert=True)
        context.user_data.pop("admin_action", None)
        await msg.reply_text("✅ Force join pic save ho gayi. Preview:")
        await send_force_join(context, msg.chat_id)
        return

    if act == "broadcast":
        context.user_data.pop("admin_action", None)
        await handle_admin_input(update, context, "broadcast")


async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
    log.error("Unhandled error", exc_info=context.error)


# ───────────────────────────── main ─────────────────────────────
def main():
    # Python 3.14 me default event loop nahi milta, isliye khud bana do
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())

    app = Application.builder().token(BOT_TOKEN).post_init(load_state).build()
    private = filters.ChatType.PRIVATE

    app.add_handler(TypeHandler(Update, gate), group=-1)
    app.add_handler(CommandHandler("start", start, filters=private))
    app.add_handler(CommandHandler("admin", admin_cmd, filters=private))
    app.add_handler(CommandHandler("redeem", redeem_cmd, filters=private))
    app.add_handler(CommandHandler("add_force_pic", add_force_pic_cmd, filters=private))
    app.add_handler(CommandHandler("remove_force_pic", remove_force_pic_cmd, filters=private))
    app.add_handler(CommandHandler("force", force_cmd, filters=private))
    app.add_handler(CommandHandler("setchannel", setchannel_cmd, filters=private))
    app.add_handler(CommandHandler("force_status", force_status_cmd, filters=private))
    app.add_handler(CommandHandler("chatid", chatid_cmd))
    app.add_handler(
        MessageHandler(filters.UpdateType.CHANNEL_POST & filters.Regex(r"^/chatid"), chatid_cmd)
    )
    app.add_handler(CallbackQueryHandler(on_verify, pattern=r"^fj_verify$"))
    app.add_handler(CallbackQueryHandler(on_admin_button, pattern=r"^adm:"))
    app.add_handler(
        CallbackQueryHandler(on_button, pattern=r"^(home|balance|code|refer|ban)$")
    )
    app.add_handler(MessageHandler(filters.StatusUpdate.USERS_SHARED & private, on_users_shared))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & private, on_text))
    app.add_handler(
        MessageHandler(
            (filters.PHOTO | filters.VIDEO | filters.Document.ALL | filters.ANIMATION) & private,
            on_admin_media,
        )
    )
    app.add_error_handler(on_error)

    base_url = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL")
    if base_url:
        port = int(os.getenv("PORT", "10000"))
        path = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()[:32]
        log.info("Starting webhook on port %s", port)
        app.run_webhook(
            listen="0.0.0.0",
            port=port,
            url_path=path,
            webhook_url=f"{base_url.rstrip('/')}/{path}",
            drop_pending_updates=True,
            allowed_updates=Update.ALL_TYPES,
        )
    else:
        log.info("Starting polling (local mode)")
        app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
