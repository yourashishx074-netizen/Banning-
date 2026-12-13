import asyncio
import hashlib
import html
import logging
import os
import re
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

# ═══════════════════════ CONFIG (env variables) ═══════════════════════
BOT_TOKEN = os.environ["BOT_TOKEN"]
MONGO_URI = os.environ["MONGO_URI"]
DB_NAME = os.getenv("DB_NAME", "ashish_ban_bot")
ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()
}
VIDEO_URL = os.getenv("VIDEO_URL", "https://files.catbox.moe/tn7qox.mp4")
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/ll_ASHISH_SUPPORT_ll")
MASTER_URL = os.getenv("MASTER_URL", "https://t.me/your_username")
HOME_URL = os.getenv("HOME_URL", "https://t.me/your_channel")

CREDIT_PER_REFER = 1      # 1 refer  = 1 credit
CREDITS_PER_POWER = 5     # 5 credit = 1 ban power
CANCEL_TEXT = "❌ ᴄᴀɴᴄᴇʟ"
# ═══════════════════════════════════════════════════════════════════════

users = AsyncIOMotorClient(MONGO_URI)[DB_NAME]["users"]


# ───────────────────────────── helpers ─────────────────────────────
def esc(t) -> str:
    return html.escape(str(t))


def mention(user) -> str:
    # naam ek hi line me rahe isliye 20 chars tak cut
    name = (user.first_name or "User")[:20]
    return f'<a href="tg://user?id={user.id}">{esc(name)}</a>'


async def safe_edit(q, text, markup=None):
    try:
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


def back_kb(extra=None) -> InlineKeyboardMarkup:
    rows = [extra] if extra else []
    rows.append([InlineKeyboardButton("⌯ ʙᴀᴄᴋ ᴛᴏ ᴍᴀɪɴ ᴍᴇɴᴜ ⌯", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def balance_text(u: dict) -> str:
    return (
        "╭───「 𝐌ʏ 𝐂ʀᴇᴅɪᴛ 𝐁ᴀʟᴀɴᴄᴇ 」───╮\n\n"
        f"⊙ ᴛᴏᴛᴀʟ ᴄʀᴇᴅɪᴛs : <b>{u.get('credits', 0)}</b>\n\n"
        f"⊙ ʀᴇғᴇʀʀᴀʟ ᴄʀᴇᴅɪᴛs : <b>{u.get('ref_credits', 0)}</b>\n\n"
        f"⊙ sᴜᴄᴄᴇssғᴜʟ ʀᴇғᴇʀʀᴀʟs : <b>{u.get('ref_count', 0)}</b>\n\n"
        f"⊙ ʙᴀɴ ᴘᴏᴡᴇʀ : <b>{u.get('power', 0)}</b>\n\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
        "⌯ ᴇᴀʀɴ ᴍᴏʀᴇ ᴄʀᴇᴅɪᴛs ʙʏ ɪɴᴠɪᴛɪɴɢ ғʀɪᴇɴᴅs!\n"
        f"⌯ {CREDITS_PER_POWER} ᴄʀᴇᴅɪᴛs = 1 ʙᴀɴ ᴘᴏᴡᴇʀ"
    )


# ───────────────────────────── block gate ─────────────────────────────
async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    if not u or u.id in ADMIN_IDS:
        return
    doc = await users.find_one({"_id": u.id}, {"blocked": 1})
    if doc and doc.get("blocked"):
        raise ApplicationHandlerStop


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
    if is_new and referrer:
        await users.update_one(
            {"_id": referrer},
            {
                "$inc": {
                    "credits": CREDIT_PER_REFER,
                    "ref_credits": CREDIT_PER_REFER,
                    "ref_count": 1,
                }
            },
        )
        try:
            await context.bot.send_message(
                referrer,
                f"🎉 <b>ɴᴀʏᴀ ʀᴇғᴇʀ!</b> {mention(user)} ᴊᴏɪɴ ʜᴜᴀ.\n"
                f"⊙ +{CREDIT_PER_REFER} ᴄʀᴇᴅɪᴛ ᴍɪʟ ɢᴀʏᴀ ✅",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

    # 1) video upar
    try:
        await context.bot.send_video(chat_id, VIDEO_URL)
    except Exception as e:
        log.warning("video send failed: %s", e)
    # 2) neeche info + buttons
    await context.bot.send_message(
        chat_id,
        welcome_text(user, context.bot.first_name),
        parse_mode=ParseMode.HTML,
        reply_markup=main_kb(),
        disable_web_page_preview=True,
    )


# ───────────────────────────── user buttons ─────────────────────────────
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = q.from_user
    data = q.data
    await ensure_user(user)
    u = await get_user(user.id)

    if data == "home":
        context.user_data.pop("awaiting", None)
        await q.answer()
        await safe_edit(q, welcome_text(user, context.bot.first_name), main_kb())

    elif data == "balance":
        await q.answer()
        kb = back_kb([InlineKeyboardButton("⌯ ʀᴇᴅᴇᴇᴍ ᴘᴏᴡᴇʀ ⌯", callback_data="redeem")])
        await safe_edit(q, balance_text(u), kb)

    elif data == "redeem":
        gain = u.get("credits", 0) // CREDITS_PER_POWER
        if gain < 1:
            await q.answer(
                f"❌ {CREDITS_PER_POWER} credit chahiye 1 power ke liye. Refer karke kamao!",
                show_alert=True,
            )
            return
        u = await users.find_one_and_update(
            {"_id": user.id, "credits": {"$gte": gain * CREDITS_PER_POWER}},
            {"$inc": {"credits": -gain * CREDITS_PER_POWER, "power": gain}},
            return_document=ReturnDocument.AFTER,
        )
        await q.answer(f"✅ +{gain} ʙᴀɴ ᴘᴏᴡᴇʀ ᴍɪʟɪ!", show_alert=True)
        if u:
            kb = back_kb([InlineKeyboardButton("⌯ ʀᴇᴅᴇᴇᴍ ᴘᴏᴡᴇʀ ⌯", callback_data="redeem")])
            await safe_edit(q, balance_text(u), kb)

    elif data == "refer":
        await q.answer()
        link = f"https://t.me/{context.bot.username}?start=ref_{user.id}"
        text = (
            "╭────「 𝐑ᴇғᴇʀ & 𝐄ᴀʀɴ 」────╮\n\n"
            "⊙ ɪɴᴠɪᴛᴇ ғʀɪᴇɴᴅs & ᴇᴀʀɴ ʀᴇᴡᴀʀᴅs!\n\n"
            f"⌯ ʀᴇғᴇʀ ʟɪɴᴋ: {esc(link)}\n"
            f"⌯ ᴛᴏᴛᴀʟ ʀᴇғᴇʀʀᴀʟs: <b>{u.get('ref_count', 0)}</b>\n\n"
            "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
            f"⌯ 1 ʀᴇғᴇʀ = {CREDIT_PER_REFER} ᴄʀᴇᴅɪᴛ • "
            f"{CREDITS_PER_POWER} ᴄʀᴇᴅɪᴛ = 1 ʙᴀɴ ᴘᴏᴡᴇʀ\n\n"
        )
        share = (
            "https://t.me/share/url?url="
            + link
            + "&text=Join%20this%20powerful%20banning%20bot!"
        )
        kb = back_kb([InlineKeyboardButton("⌯ sʜᴀʀᴇ ʟɪɴᴋ ⌯", url=share)])
        await safe_edit(q, text, kb)

    elif data == "ban":
        if u.get("power", 0) < 1:
            await q.answer(
                "❌ Ban power nahi hai! Refer karke credit kamao, "
                f"{CREDITS_PER_POWER} credit = 1 power.",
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
async def run_ban(update: Update, context: ContextTypes.DEFAULT_TYPE, label: str, target_id=None):
    user = update.effective_user
    msg = update.effective_message
    context.user_data.pop("awaiting", None)

    if target_id is not None:
        if target_id == user.id:
            await msg.reply_text("😅 ᴋʜᴜᴅ ᴋᴏ ʙᴀɴ? ɴᴀʜɪ ʜᴏɢᴀ.", reply_markup=ReplyKeyboardRemove())
            return
        if target_id in ADMIN_IDS or target_id == context.bot.id:
            await msg.reply_text("🛡 ʏᴇ ᴛᴀʀɢᴇᴛ ᴘʀᴏᴛᴇᴄᴛᴇᴅ ʜᴀɪ.", reply_markup=ReplyKeyboardRemove())
            return

    after = await users.find_one_and_update(
        {"_id": user.id, "power": {"$gte": 1}},
        {"$inc": {"power": -1, "bans_done": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if not after:
        await msg.reply_text("❌ ʙᴀɴ ᴘᴏᴡᴇʀ ᴋʜᴀᴛᴀᴍ.", reply_markup=ReplyKeyboardRemove())
        return

    await msg.reply_text("⌯ ᴛᴀʀɢᴇᴛ ʟᴏᴄᴋ ʜᴏ ɢᴀʏᴀ 🎯", reply_markup=ReplyKeyboardRemove())
    status = await msg.reply_text("🔍 ᴛᴀʀɢᴇᴛ sᴄᴀɴ ʜᴏ ʀᴀʜᴀ ʜᴀɪ...")
    for step in (
        "📡 sᴇʀᴠᴇʀ ᴄᴏɴɴᴇᴄᴛ ʜᴏ ʀᴀʜᴀ ʜᴀɪ... 20%",
        "⚙️ ʙᴀɴ ʀᴇǫᴜᴇsᴛ ᴘʀᴏᴄᴇss ʜᴏ ʀᴀʜɪ ʜᴀɪ... 55%",
        "🔨 ʙᴀɴ ʜᴀᴍᴍᴇʀ ᴛᴀɪʏᴀᴀʀ... 90%",
    ):
        await asyncio.sleep(1.3)
        try:
            await status.edit_text(step)
        except BadRequest:
            pass
    await asyncio.sleep(1.3)

    id_line = f"⊙ ɪᴅ : <code>{target_id}</code>\n\n" if target_id else ""
    await status.edit_text(
        "╭───「 𝐁ᴀɴ 𝐑ᴇsᴜʟᴛ 」───╮\n\n"
        f"⊙ ᴛᴀʀɢᴇᴛ : <b>{esc(label)}</b>\n\n"
        f"{id_line}"
        "⊙ sᴛᴀᴛᴜs : ʙᴀɴɴᴇᴅ 🔨\n\n"
        f"⊙ ʙᴀɴ ᴘᴏᴡᴇʀ ʙᴀᴄʜɪ : <b>{after['power']}</b>\n\n"
        "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
        "⌯ <i>ɴᴏᴛᴇ: sɪᴍᴜʟᴀᴛᴇᴅ ʙᴀɴ (ᴇɴᴛᴇʀᴛᴀɪɴᴍᴇɴᴛ) — "
        "ᴋɪsɪ ᴀsʟɪ ᴀᴄᴄᴏᴜɴᴛ ᴋᴏ ᴋᴏɪ ᴀsᴀʀ ɴᴀʜɪ ᴘᴀᴅᴛᴀ.</i>",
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


# ───────────────────────────── ADMIN PANEL ─────────────────────────────
ADMIN_PROMPTS = {
    "addcredit": "➕ <b>ᴀᴅᴅ ᴄʀᴇᴅɪᴛs</b>\n\nFormat: <code>user_id amount</code>\nExample: <code>123456789 10</code>",
    "rmcredit": "➖ <b>ʀᴇᴍᴏᴠᴇ ᴄʀᴇᴅɪᴛs</b>\n\nFormat: <code>user_id amount</code>",
    "addpower": "⚡ <b>ᴀᴅᴅ ʙᴀɴ ᴘᴏᴡᴇʀ</b>\n\nFormat: <code>user_id amount</code>",
    "rmpower": "🔻 <b>ʀᴇᴍᴏᴠᴇ ʙᴀɴ ᴘᴏᴡᴇʀ</b>\n\nFormat: <code>user_id amount</code>",
    "info": "🔎 <b>ᴜsᴇʀ ɪɴғᴏ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>",
    "block": "🚫 <b>ʙʟᴏᴄᴋ ᴜsᴇʀ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>",
    "unblock": "✅ <b>ᴜɴʙʟᴏᴄᴋ ᴜsᴇʀ</b>\n\nFormat: <code>user_id</code> ya <code>@username</code>",
    "broadcast": "📢 <b>ʙʀᴏᴀᴅᴄᴀsᴛ</b>\n\nAb wo message bhejo (text/photo/video) jo sabko bhejna hai.",
}


def admin_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardButton
    return InlineKeyboardMarkup(
        [
            [b("📊 sᴛᴀᴛs", callback_data="adm:stats"), b("🔎 ᴜsᴇʀ ɪɴғᴏ", callback_data="adm:info")],
            [b("➕ ᴀᴅᴅ ᴄʀᴇᴅɪᴛ", callback_data="adm:addcredit"), b("➖ ʀᴇᴍᴏᴠᴇ ᴄʀᴇᴅɪᴛ", callback_data="adm:rmcredit")],
            [b("⚡ ᴀᴅᴅ ᴘᴏᴡᴇʀ", callback_data="adm:addpower"), b("🔻 ʀᴇᴍᴏᴠᴇ ᴘᴏᴡᴇʀ", callback_data="adm:rmpower")],
            [b("🚫 ʙʟᴏᴄᴋ", callback_data="adm:block"), b("✅ ᴜɴʙʟᴏᴄᴋ", callback_data="adm:unblock")],
            [b("📢 ʙʀᴏᴀᴅᴄᴀsᴛ", callback_data="adm:broadcast")],
            [b("✖️ ᴄʟᴏsᴇ", callback_data="adm:close")],
        ]
    )


def admin_back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("⌯ ʙᴀᴄᴋ ᴛᴏ ᴀᴅᴍɪɴ ᴘᴀɴᴇʟ ⌯", callback_data="adm:panel")]]
    )


ADMIN_HEADER = "╭───「 𝐀ᴅᴍɪɴ 𝐏ᴀɴᴇʟ 」───╮\n\n⊙ ᴡᴇʟᴄᴏᴍᴇ ᴍᴀsᴛᴇʀ 👑\n\n╰━━━━━━━━━━━━━━━━╯"


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    context.user_data.pop("admin_action", None)
    await update.message.reply_text(ADMIN_HEADER, reply_markup=admin_kb())


async def on_admin_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Not allowed", show_alert=True)
        return
    await q.answer()
    action = q.data.split(":", 1)[1]

    if action == "panel":
        context.user_data.pop("admin_action", None)
        await safe_edit(q, ADMIN_HEADER, admin_kb())
    elif action == "close":
        context.user_data.pop("admin_action", None)
        await q.message.delete()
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
        await safe_edit(
            q,
            "📊 <b>ʙᴏᴛ sᴛᴀᴛs</b>\n\n"
            f"👥 Total users: <b>{total}</b>\n"
            f"🚫 Blocked: <b>{blocked}</b>\n"
            f"💰 Credits in circulation: <b>{a.get('credits', 0)}</b>\n"
            f"⚡ Ban power in circulation: <b>{a.get('power', 0)}</b>\n"
            f"🔨 Total bans done: <b>{a.get('bans', 0)}</b>\n"
            f"🔗 Total referrals: <b>{a.get('refs', 0)}</b>",
            admin_back_kb(),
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
        except (Forbidden, BadRequest):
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
    back = admin_back_kb()

    if act == "broadcast":
        context.application.create_task(do_broadcast(context, msg))
        await msg.reply_text("📢 Broadcast start ho gaya...")
        return

    parts = (msg.text or "").split()
    if not parts:
        await msg.reply_text("❌ Format galat hai.", reply_markup=back)
        return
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
            parse_mode=ParseMode.HTML,
            reply_markup=back,
        )
        return

    if act in ("block", "unblock"):
        await users.update_one({"_id": uid}, {"$set": {"blocked": act == "block"}})
        await msg.reply_text(
            f"{'🚫 Blocked' if act == 'block' else '✅ Unblocked'}: <code>{uid}</code>",
            parse_mode=ParseMode.HTML,
            reply_markup=back,
        )
        return

    # credit / power adjust
    if len(parts) < 2 or not parts[1].isdigit() or int(parts[1]) <= 0:
        await msg.reply_text("❌ Amount galat hai. Format: <code>user_id amount</code>", parse_mode=ParseMode.HTML, reply_markup=back)
        return
    amount = int(parts[1])
    field = "credits" if act in ("addcredit", "rmcredit") else "power"
    adding = act in ("addcredit", "addpower")
    new_val = target.get(field, 0) + amount if adding else max(0, target.get(field, 0) - amount)
    await users.update_one({"_id": uid}, {"$set": {field: new_val}})
    label = "ᴄʀᴇᴅɪᴛs" if field == "credits" else "ʙᴀɴ ᴘᴏᴡᴇʀ"
    await msg.reply_text(
        f"✅ Done! <code>{uid}</code> ᴋᴀ {label}: <b>{new_val}</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=back,
    )
    if adding:
        try:
            await context.bot.send_message(
                uid, f"🎁 ᴀᴅᴍɪɴ ɴᴇ ᴀᴀᴘᴋᴏ <b>{amount}</b> {label} ᴅɪʏᴇ!", parse_mode=ParseMode.HTML
            )
        except Exception:
            pass


# ───────────────────────────── text router ─────────────────────────────
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    text = (update.effective_message.text or "").strip()

    act = context.user_data.get("admin_action")
    if act and user.id in ADMIN_IDS:
        context.user_data.pop("admin_action", None)
        await handle_admin_input(update, context, act)
        return

    if text == CANCEL_TEXT:
        context.user_data.pop("awaiting", None)
        await update.effective_message.reply_text(
            "✅ ᴄᴀɴᴄᴇʟʟᴇᴅ.", reply_markup=ReplyKeyboardRemove()
        )
        await context.bot.send_message(
            update.effective_chat.id,
            welcome_text(user, context.bot.first_name),
            parse_mode=ParseMode.HTML,
            reply_markup=main_kb(),
            disable_web_page_preview=True,
        )
        return

    if context.user_data.get("awaiting") == "target":
        if re.fullmatch(r"@?[A-Za-z0-9_]{4,32}", text):
            label = text if text.startswith("@") else f"@{text}"
            await run_ban(update, context, label)
        else:
            await update.effective_message.reply_text(
                "⌯ ᴛᴀʀɢᴇᴛ ᴀᴅᴅ ʙᴜᴛᴛᴏɴ ᴅᴀʙᴀᴏ ʏᴀ ᴠᴀʟɪᴅ @ᴜsᴇʀɴᴀᴍᴇ ʙʜᴇᴊᴏ."
            )


# ───────────────────────────── main ─────────────────────────────
def main():
    # Python 3.14 me default event loop nahi milta, isliye khud bana do
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())

    app = Application.builder().token(BOT_TOKEN).build()
    private = filters.ChatType.PRIVATE

    app.add_handler(TypeHandler(Update, gate), group=-1)
    app.add_handler(CommandHandler("start", start, filters=private))
    app.add_handler(CommandHandler("admin", admin_cmd, filters=private))
    app.add_handler(CallbackQueryHandler(on_admin_button, pattern=r"^adm:"))
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^(home|balance|redeem|refer|ban)$"))
    app.add_handler(MessageHandler(filters.StatusUpdate.USERS_SHARED & private, on_users_shared))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & private, on_text))
    # admin broadcast ke liye non-text (photo/video) bhi
    app.add_handler(
        MessageHandler(
            (filters.PHOTO | filters.VIDEO | filters.Document.ALL | filters.ANIMATION) & private,
            lambda u, c: _admin_media(u, c),
        )
    )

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


async def _admin_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if (
        update.effective_user.id in ADMIN_IDS
        and context.user_data.get("admin_action") == "broadcast"
    ):
        context.user_data.pop("admin_action", None)
        await handle_admin_input(update, context, "broadcast")


if __name__ == "__main__":
    main()
