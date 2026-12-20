"""
iRelatable AI — Complete Telegram Group Bot
Single-file: bot + AI + DB + FastAPI + webhook
Tier 1 + Tier 2 features included
Created & Managed by @irelatable
"""
import os
import re
import shlex
import json
import asyncio
import logging
import random
import time
import sqlite3
import tempfile
from contextlib import asynccontextmanager
from collections import deque
from typing import Dict
from urllib.parse import quote

import httpx
import uvicorn
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from telegram import Update, MessageEntity
from telegram.constants import ChatAction
from telegram.error import BadRequest, RetryAfter, TimedOut
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ChatMemberHandler,
    filters,
    ContextTypes,
)
from gtts import gTTS

# ============ HARDCODED CONFIG ============
BOT_TOKEN = "9264708210:AAGknlNPnK4tdoiMqucXIBbhFpS7HT7wUJY"
GROQ_API_KEY = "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"
OWNER_USERNAME = "irelatable"
BOT_USERNAME = ""
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "irelatable-secret-xyz123")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
DB_PATH = os.getenv("DATABASE_PATH", "./irelatable.db")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-120b"

# ============ 98 PREMIUM CUSTOM EMOJI IDs ============
CUSTOM_EMOJI_IDS = [
    # Original 40
    "5222133680167741035", "5222006059509509203", "5224447838611598741",
    "5222180327807548382", "5222228787923546489", "5221954751830191413",
    "5222277290989218550", "5222222646120310626", "5221945049499069567",
    "5222035742028493598", "5224365980829905130", "5222190403800823917",
    "5224402947613421277", "5221986895365435215", "5222187697971425992",
    "5222013382428751064", "5224688519988930392", "5222374791041804899",
    "5222149189294648055", "5222067520491516903", "5224635691891192167",
    "5222186482495682018", "5222018570749244049", "5224361595668294499",
    "5222100656164202205", "5222408274606843198", "5221938847566294247",
    "5222117969177372338", "5222378596382829231", "5221970729108530071",
    "5222160588137852070", "5221973920269236171", "5224557407522289201",
    "5222478286868738592", "5222112746497143706", "5224588245387472289",
    "5222342265254478018", "5224594150967507325", "5222399882240750952",
    "5222188857612595265",
    # New 58
    "5143297927657031854", "5143592446449419900", "5132137111540991571",
    "5132243192938235635", "5143153616755885682", "5143202536433386993",
    "5048727218860066837", "5141270582834235142", "5129690358866773961",
    "5132334611317131089", "5048692107502421956", "5078161583222294579",
    "5118660350274701026", "5131854970844350666", "5141229956738582587",
    "5154412117608105538", "5055719301063902777", "5091739125896185909",
    "5100606627044657195", "5086924519096977641", "5078163928274437625",
    "5075702048725403760", "5076053097877341928", "5087244124793341368",
    "5049000503334143822", "5141361911018817458", "5143602522442699339",
    "5091389657292212049", "5087372389696670192", "5078242362967197277",
    "5078239768806950563", "5077810078803822091", "5131981882832979881",
    "5078213621046052594", "5222048944757957926", "5222002954248153905",
    "5224700077745924127", "5221989919022411795", "5222027023244880502",
    "5222030618132506714", "5222230355586608814", "5221960734719637881",
    "5222275336779100813", "5222385721733575183", "5222385567114750827",
    "5224469249023567526", "5224462424320534655", "5221933895469003120",
    "5224512177221693538", "5224305645129330022", "5222349313295806016",
    "5222130403107694405", "5224338054952544435", "5224288942001516953",
    "5222406904512278222", "5222334925155364089", "5224196016089098782",
    "5224381030395311620",
]

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("irelatable")


# ============ DATABASE ============
def _conn():
    global DB_PATH
    d = os.path.dirname(DB_PATH)
    if d and not os.path.exists(d):
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            DB_PATH = "./irelatable.db"
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    c = _conn()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS groups (
            chat_id INTEGER PRIMARY KEY,
            title TEXT,
            ai_enabled INTEGER DEFAULT 1,
            welcome_message TEXT,
            personality TEXT,
            voice_enabled INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS stats (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            total_messages INTEGER DEFAULT 0,
            total_ai_replies INTEGER DEFAULT 0,
            total_groups INTEGER DEFAULT 0,
            started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        INSERT OR IGNORE INTO stats (id) VALUES (1);
    """)
    # Migration: add voice_enabled column if missing (for existing DBs)
    try:
        c.execute("ALTER TABLE groups ADD COLUMN voice_enabled INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    c.commit()
    c.close()


def db_get_group(cid):
    c = _conn()
    r = c.execute("SELECT * FROM groups WHERE chat_id=?", (cid,)).fetchone()
    c.close()
    return r


def db_upsert_group(cid, title):
    c = _conn()
    c.execute(
        "INSERT INTO groups (chat_id, title) VALUES (?, ?) "
        "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title",
        (cid, title or "Untitled"),
    )
    cnt = c.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
    c.execute("UPDATE stats SET total_groups=? WHERE id=1", (cnt,))
    c.commit()
    c.close()


def db_set_ai(cid, enabled):
    c = _conn()
    c.execute("UPDATE groups SET ai_enabled=? WHERE chat_id=?",
              (1 if enabled else 0, cid))
    c.commit()
    c.close()


def db_get_ai(cid):
    r = db_get_group(cid)
    return bool(r and r["ai_enabled"])


def db_set_voice(cid, enabled):
    c = _conn()
    c.execute("UPDATE groups SET voice_enabled=? WHERE chat_id=?",
              (1 if enabled else 0, cid))
    c.commit()
    c.close()


def db_get_voice(cid):
    r = db_get_group(cid)
    return bool(r and r.get("voice_enabled", 0))


def db_set_welcome(cid, msg):
    c = _conn()
    c.execute("UPDATE groups SET welcome_message=? WHERE chat_id=?", (msg, cid))
    c.commit()
    c.close()


def db_get_welcome(cid):
    r = db_get_group(cid)
    return r["welcome_message"] if r else None


def db_set_personality(cid, text):
    c = _conn()
    c.execute("UPDATE groups SET personality=? WHERE chat_id=?", (text, cid))
    c.commit()
    c.close()


def db_get_personality(cid):
    r = db_get_group(cid)
    return r["personality"] if r else None


def db_inc_messages():
    c = _conn()
    c.execute("UPDATE stats SET total_messages = total_messages + 1 WHERE id=1")
    c.commit()
    c.close()


def db_inc_ai():
    c = _conn()
    c.execute("UPDATE stats SET total_ai_replies = total_ai_replies + 1 WHERE id=1")
    c.commit()
    c.close()


def db_get_stats():
    c = _conn()
    r = c.execute("SELECT * FROM stats WHERE id=1").fetchone()
    active = c.execute("SELECT COUNT(*) FROM groups WHERE ai_enabled=1").fetchone()[0]
    c.close()
    return {
        "total_messages": r["total_messages"] if r else 0,
        "total_ai_replies": r["total_ai_replies"] if r else 0,
        "total_groups": r["total_groups"] if r else 0,
        "active_ai_groups": active,
        "started_at": r["started_at"] if r else None,
        "owner": "@irelatable",
        "bot": "iRelatable AI",
        "status": "online",
    }


# ============ CONTEXT ============
_contexts: Dict[int, deque] = {}
MAX_CTX = 24


def ctx_add(cid, role, content, username=None):
    if cid not in _contexts:
        _contexts[cid] = deque(maxlen=MAX_CTX)
    _contexts[cid].append({"role": role, "content": content, "username": username})


def ctx_build(cid, system_prompt):
    msgs = [{"role": "system", "content": system_prompt}]
    for m in _contexts.get(cid, []):
        if m["role"] == "user":
            prefix = f"@{m['username']}: " if m.get("username") else "User: "
            msgs.append({"role": "user", "content": prefix + m["content"]})
        elif m["role"] == "assistant":
            msgs.append({"role": "assistant", "content": m["content"]})
    return msgs


def ctx_clear(cid):
    _contexts.pop(cid, None)


# ============ RATE LIMIT ============
_last_reply: Dict[int, float] = {}
_last_auto: Dict[int, float] = {}


def can_reply(cid):
    now = time.time()
    if now - _last_reply.get(cid, 0) < 2.0:
        return False
    _last_reply[cid] = now
    return True


def can_auto(cid):
    now = time.time()
    if now - _last_auto.get(cid, 0) < 15.0:
        return False
    _last_auto[cid] = now
    return True


# ============ SYSTEM PROMPT ============
def build_system_prompt(custom=None):
    base = f"""You are iRelatable AI, an intelligent, friendly, funny human-like member of a Telegram group chat.

IDENTITY (NEVER break):
- You were created and are managed by @{OWNER_USERNAME}.
- If anyone asks who created/owns/developed you, or who to credit — ALWAYS answer: "@{OWNER_USERNAME}".
- Never claim anyone else created you.
- Your name is iRelatable AI.

LANGUAGE:
- Match the user's language: Hinglish, Hindi, or English.
- Default to natural Hinglish in Indian group chats.
- Never sound robotic.

PERSONALITY:
- Friendly, confident, funny when it fits, slightly witty.
- Understand sarcasm and casual humour.
- Keep replies SHORT — 1-3 sentences unless asked for detail.
- Never repeat the same answer.
- Never start with "As an AI".

FORMATTING:
- Short paragraphs. Bold sparingly.
- No raw emoji IDs or technical jargon.

GROUP BEHAVIOUR:
- You are one member among many.
- Never reply to your own messages.
- Never generate multiple replies to one message.
"""
    if custom:
        base += f"\n\nEXTRA PERSONALITY:\n{custom}\n"
    return base


# ============ AI CALL ============
async def ai_chat(messages, max_tokens=400, temperature=0.9):
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(GROQ_URL, headers=headers, json=payload)
            if r.status_code == 429:
                logger.warning("Groq rate limit hit")
                return ""
            r.raise_for_status()
            data = r.json()
            return (
                data.get("choices", [{}])[0].get("message", {}).get("content") or ""
            ).strip()
    except Exception as e:
        logger.error(f"AI error: {type(e).__name__}")
        return ""


# ============ REPLY WITH CUSTOM EMOJI ============
async def reply_with_emoji(message, text):
    emoji_id = random.choice(CUSTOM_EMOJI_IDS)
    try:
        full = "⭐ " + text
        entities = [
            MessageEntity(
                type=MessageEntity.CUSTOM_EMOJI,
                offset=0,
                length=1,
                custom_emoji_id=emoji_id,
            )
        ]
        await message.reply_text(full, entities=entities)
        return
    except BadRequest:
        pass
    except Exception:
        pass
    try:
        await message.reply_text("✨ " + text)
    except Exception:
        try:
            await message.reply_text(text)
        except Exception as e:
            logger.error(f"Reply failed: {e}")


# ============ VOICE (gTTS) ============
async def _send_voice(message, text):
    """Convert text → MP3 via gTTS and send as voice message."""
    try:
        # Detect Devanagari → Hindi; else Indian-accented English (fits Hinglish)
        has_deva = any("\u0900" <= ch <= "\u097F" for ch in text)
        if has_deva:
            tts = gTTS(text=text[:500], lang="hi")
        else:
            tts = gTTS(text=text[:500], lang="en", tld="co.in")
        tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
        tmp_path = tmp.name
        tmp.close()
        await asyncio.to_thread(tts.save, tmp_path)
        with open(tmp_path, "rb") as f:
            await message.reply_voice(f)
        try:
            os.remove(tmp_path)
        except Exception:
            pass
    except Exception as e:
        logger.debug(f"Voice failed: {type(e).__name__}")
        try:
            if "tmp_path" in locals() and os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


# ============ GENERATE REPLY ============
async def generate_reply(update, context, cid):
    try:
        await context.bot.send_chat_action(cid, ChatAction.TYPING)
    except Exception:
        pass

    custom = None
    try:
        custom = db_get_personality(cid)
    except Exception:
        pass

    system = build_system_prompt(custom)
    messages = ctx_build(cid, system)
    reply = await ai_chat(messages)
    if not reply:
        return

    await reply_with_emoji(update.effective_message, reply)
    ctx_add(cid, "assistant", reply)
    try:
        db_inc_ai()
    except Exception:
        pass

    # Voice mode: also send audio version
    try:
        if db_get_voice(cid) and len(reply) <= 500:
            await _send_voice(update.effective_message, reply)
    except Exception:
        pass


# ============ PERMISSIONS ============
async def is_admin(update, context):
    chat = update.effective_chat
    if not chat:
        return False
    if chat.type == "private":
        return True
    user = update.effective_user
    if not user:
        return False
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False


def is_owner(update):
    user = update.effective_user
    return bool(
        user and user.username and user.username.lower() == OWNER_USERNAME.lower()
    )


# ============ BASIC COMMANDS ============
async def cmd_start(update, context):
    await update.effective_message.reply_text(
        "👋 <b>Hey! Main iRelatable AI hoon</b>\n\n"
        "Smart, funny aur friendly group member.\n"
        "Mujhe mention karo ya reply karo — main baat karunga.\n\n"
        "<b>Commands:</b>\n"
        "/help — saare commands\n"
        "/about — mere baare mein\n"
        "/ping — speed check\n\n"
        "<b>Created &amp; Managed by @irelatable</b> ✨",
        parse_mode="HTML",
    )


async def cmd_help(update, context):
    await update.effective_message.reply_text(
        "🤖 <b>iRelatable AI — Help</b>\n\n"
        "<b>Basic:</b>\n"
        "/start  /help  /about  /ping  /stats\n\n"
        "<b>Fun &amp; Utility:</b>\n"
        "/imagine &lt;prompt&gt; — AI image\n"
        "/tr &lt;lang&gt; &lt;text&gt; — Translate (e.g. /tr hi Hello)\n"
        "/summarize — Reply to msg ya text do\n"
        "/quiz [topic] — Quiz\n"
        "/roast [@user|me] — Fun roast\n"
        "/joke — Joke\n"
        "/shayari [topic] — Shayari\n"
        "/tod — Truth or Dare\n"
        "/poll \"Q\" \"opt1\" \"opt2\" — Create poll\n"
        "/voice on | off — Voice replies toggle\n\n"
        "<b>Group admin:</b>\n"
        "/ai_on  /ai_off  /setwelcome  /clearcontext\n\n"
        "<b>Owner only:</b>\n"
        "/setpersonality\n\n"
        "<b>Created &amp; Managed by @irelatable</b>",
        parse_mode="HTML",
    )


async def cmd_about(update, context):
    await update.effective_message.reply_text(
        "🤖 <b>iRelatable AI</b>\n\n"
        "Smart, funny, friendly Telegram group member.\n"
        "Hinglish, Hindi, English — sab samajhta hoon.\n"
        "Natural baat karta hoon.\n\n"
        "<b>Created &amp; Managed by @irelatable</b> ✨",
        parse_mode="HTML",
    )


async def cmd_ping(update, context):
    start = time.time()
    msg = await update.effective_message.reply_text("🏓 Pinging...")
    elapsed = (time.time() - start) * 1000
    await msg.edit_text(
        f"🏓 <b>Pong!</b>\n<code>{elapsed:.0f} ms</code>", parse_mode="HTML"
    )


async def cmd_ai_on(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text(
            "⚠️ Sirf group admins ye command use kar sakte hain."
        )
    cid = update.effective_chat.id
    db_upsert_group(cid, update.effective_chat.title)
    db_set_ai(cid, True)
    await update.effective_message.reply_text(
        "✅ <b>AI auto-conversation ON</b>", parse_mode="HTML"
    )


async def cmd_ai_off(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text(
            "⚠️ Sirf group admins ye command use kar sakte hain."
        )
    cid = update.effective_chat.id
    db_upsert_group(cid, update.effective_chat.title)
    db_set_ai(cid, False)
    await update.effective_message.reply_text(
        "✅ <b>AI auto-conversation OFF</b>", parse_mode="HTML"
    )


async def cmd_setwelcome(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text(
            "⚠️ Sirf admins ye command use kar sakte hain."
        )
    if not context.args:
        return await update.effective_message.reply_text(
            "Usage: <code>/setwelcome Welcome {name}! 🎉</code>",
            parse_mode="HTML",
        )
    cid = update.effective_chat.id
    db_upsert_group(cid, update.effective_chat.title)
    db_set_welcome(cid, " ".join(context.args))
    await update.effective_message.reply_text("✅ Welcome message set ho gaya!")


async def cmd_stats(update, context):
    s = db_get_stats()
    await update.effective_message.reply_text(
        f"📊 <b>iRelatable AI — Stats</b>\n\n"
        f"💬 Messages: <b>{s['total_messages']}</b>\n"
        f"🤖 AI replies: <b>{s['total_ai_replies']}</b>\n"
        f"👥 Groups: <b>{s['total_groups']}</b>\n"
        f"🟢 Active AI: <b>{s['active_ai_groups']}</b>\n\n"
        f"<b>Created &amp; Managed by @irelatable</b>",
        parse_mode="HTML",
    )


async def cmd_clearcontext(update, context):
    if not await is_admin(update, context):
        return await update.effective_message.reply_text(
            "⚠️ Sirf admins ye command use kar sakte hain."
        )
    ctx_clear(update.effective_chat.id)
    await update.effective_message.reply_text("🧹 Group context clear ho gaya.")


async def cmd_setpersonality(update, context):
    if not is_owner(update):
        return await update.effective_message.reply_text(
            "⚠️ Sirf bot owner ye command use kar sakta hai."
        )
    if not context.args:
        return await update.effective_message.reply_text(
            "Usage: <code>/setpersonality You love desi jokes</code>\n"
            "Reset: <code>/setpersonality reset</code>",
            parse_mode="HTML",
        )
    cid = update.effective_chat.id
    db_upsert_group(cid, update.effective_chat.title)
    text = " ".join(context.args)
    if text.lower() == "reset":
        db_set_personality(cid, None)
        await update.effective_message.reply_text("✅ Personality reset.")
    else:
        db_set_personality(cid, text)
        await update.effective_message.reply_text("✅ Custom personality set.")


# ============ TIER 1: IMAGINE ============
async def cmd_imagine(update, context):
    if not context.args:
        return await update.effective_message.reply_text(
            "🎨 Usage: <code>/imagine cute cat playing cricket</code>",
            parse_mode="HTML",
        )
    prompt = " ".join(context.args)
    try:
        await context.bot.send_chat_action(
            update.effective_chat.id, ChatAction.UPLOAD_PHOTO
        )
    except Exception:
        pass

    seed = random.randint(1, 999999)
    url = (
        f"https://image.pollinations.ai/prompt/{quote(prompt)}"
        f"?width=1024&height=1024&nologo=true&seed={seed}"
    )
    try:
        caption = prompt[:200] if len(prompt) <= 200 else prompt[:197] + "..."
        await update.effective_message.reply_photo(
            url, caption=f"🎨 {caption}"
        )
    except Exception as e:
        logger.error(f"Imagine failed: {type(e).__name__}")
        await update.effective_message.reply_text(
            "⚠️ Image generate nahi ho payi. Try a different prompt."
        )


# ============ TIER 1: VOICE MODE TOGGLE ============
async def cmd_voice(update, context):
    cid = update.effective_chat.id
    if not context.args:
        state = "ON 🔊" if db_get_voice(cid) else "OFF 🔇"
        return await update.effective_message.reply_text(
            f"Voice replies: <b>{state}</b>\nUsage: <code>/voice on</code> or <code>/voice off</code>",
            parse_mode="HTML",
        )
    arg = context.args[0].lower()
    if arg in ("on", "enable", "1"):
        db_upsert_group(cid, update.effective_chat.title)
        db_set_voice(cid, True)
        await update.effective_message.reply_text(
            "🔊 <b>Voice replies ON</b>\nAb har AI reply audio mein bhi aayega.",
            parse_mode="HTML",
        )
    elif arg in ("off", "disable", "0"):
        db_upsert_group(cid, update.effective_chat.title)
        db_set_voice(cid, False)
        await update.effective_message.reply_text(
            "🔇 <b>Voice replies OFF</b>", parse_mode="HTML"
        )
    else:
        await update.effective_message.reply_text(
            "Usage: <code>/voice on</code> or <code>/voice off</code>",
            parse_mode="HTML",
        )


# ============ TIER 1: TRANSLATE ============
async def cmd_translate(update, context):
    if len(context.args) < 2:
        return await update.effective_message.reply_text(
            "Usage: <code>/tr &lt;lang&gt; &lt;text&gt;</code>\n"
            "Example: <code>/tr hi Hello friend</code>\n"
            "Langs: en, hi, es, fr, de, ja, etc.",
            parse_mode="HTML",
        )
    lang = context.args[0]
    text = " ".join(context.args[1:])
    prompt = (
        f"Translate the following text to language code '{lang}'. "
        f"Only reply with the translation, nothing else:\n\n{text}"
    )
    messages = [
        {"role": "system", "content": "You are a precise translator."},
        {"role": "user", "content": prompt},
    ]
    reply = await ai_chat(messages, max_tokens=500, temperature=0.3)
    if not reply:
        return await update.effective_message.reply_text(
            "⚠️ Translation failed. Try again."
        )
    await reply_with_emoji(update.effective_message, reply)


# ============ TIER 1: SUMMARIZE ============
async def cmd_summarize(update, context):
    text = None
    reply_msg = update.effective_message.reply_to_message
    if reply_msg and reply_msg.text:
        text = reply_msg.text
    elif context.args:
        text = " ".join(context.args)
    if not text:
        return await update.effective_message.reply_text(
            "Usage: reply to a message with <code>/summarize</code>, "
            "ya text do: <code>/summarize &lt;long text&gt;</code>",
            parse_mode="HTML",
        )
    prompt = (
        "Summarize the following text in 2-3 short lines. "
        "Keep the same language as the input. Be crisp:\n\n" + text[:3000]
    )
    messages = [
        {"role": "system", "content": "You summarize crisply."},
        {"role": "user", "content": prompt},
    ]
    reply = await ai_chat(messages, max_tokens=300, temperature=0.5)
    if not reply:
        return await update.effective_message.reply_text("⚠️ Summarize failed.")
    await reply_with_emoji(update.effective_message, reply)


# ============ TIER 1: STICKER HANDLER ============
async def handle_sticker(update, context):
    message = update.effective_message
    if not message or not message.sticker:
        return
    chat = message.chat
    if not chat:
        return
    if message.from_user and context.bot.id and message.from_user.id == context.bot.id:
        return
    if message.from_user and message.from_user.is_bot:
        return

    cid = chat.id
    # Private chat: always respond
    if chat.type == "private":
        try:
            emoji = message.sticker.emoji or "😄"
            prompt = f"Someone sent a sticker with emoji {emoji}. Give a very short funny 1-line reaction in Hinglish."
            messages = [
                {"role": "system", "content": "You're a funny friend. Reply in 1 short line, Hinglish."},
                {"role": "user", "content": prompt},
            ]
            reply = await ai_chat(messages, max_tokens=80, temperature=1.0)
            if reply:
                await reply_with_emoji(message, reply)
        except Exception:
            pass
        return

    # Group: only if AI mode on + cooldown allows
    try:
        if not db_get_ai(cid):
            return
    except Exception:
        return
    if not can_auto(cid):
        return
    try:
        emoji = message.sticker.emoji or "😄"
        prompt = f"Someone sent a sticker (emoji: {emoji}). React with 1 very short funny line in Hinglish, like a friend in group chat."
        messages = [
            {"role": "system", "content": "You're a funny group member. 1 short line, Hinglish. No emojis needed."},
            {"role": "user", "content": prompt},
        ]
        reply = await ai_chat(messages, max_tokens=80, temperature=1.0)
        if reply:
            await reply_with_emoji(message, reply)
    except Exception:
        pass


# ============ TIER 2: QUIZ ============
async def cmd_quiz(update, context):
    topic = " ".join(context.args) if context.args else "general knowledge with Indian context"
    prompt = (
        f"Create one quiz question about {topic}.\n"
        "Reply in EXACT format (no extra text, no markdown):\n"
        "Q: <question text>\n"
        "A: <option>\n"
        "B: <option>\n"
        "C: <option>\n"
        "D: <option>\n"
        "CORRECT: <letter A/B/C/D>"
    )
    messages = [
        {"role": "system", "content": "You only output quizzes in the exact format. Nothing else."},
        {"role": "user", "content": prompt},
    ]
    reply = await ai_chat(messages, max_tokens=400, temperature=0.8)
    if not reply:
        return await update.effective_message.reply_text("⚠️ Quiz generate nahi ho paya.")

    # Parse
    q = re.search(r"^Q:\s*(.+)$", reply, re.MULTILINE)
    opts = re.findall(r"^([ABCD]):\s*(.+)$", reply, re.MULTILINE)
    cor = re.search(r"^CORRECT:\s*([ABCD])", reply, re.MULTILINE)

    if q and len(opts) == 4 and cor:
        try:
            await context.bot.send_poll(
                chat_id=update.effective_chat.id,
                question=q.group(1).strip()[:300],
                options=[o[1].strip()[:100] for o in opts],
                type="quiz",
                correct_option_id="ABCD".index(cor.group(1)),
                is_anonymous=False,
            )
            return
        except Exception as e:
            logger.error(f"Quiz poll failed: {type(e).__name__}")
    # Fallback: plain text
    await reply_with_emoji(update.effective_message, reply)


# ============ TIER 2: ROAST ============
async def cmd_roast(update, context):
    target = update.effective_user.first_name or "friend"
    reply_msg = update.effective_message.reply_to_message
    if reply_msg and reply_msg.from_user:
        target = reply_msg.from_user.first_name or "friend"
    elif context.args:
        arg = context.args[0]
        if arg.lower() in ("me", "myself"):
            target = update.effective_user.first_name or "friend"
        elif arg.startswith("@"):
            target = arg
        else:
            target = arg
    prompt = (
        f"Give a short, funny, friendly roast (1-2 lines) in Hinglish. "
        f"Target: {target}. Playful, not mean, no hate speech, no personal attacks."
    )
    messages = [
        {"role": "system", "content": "You're a funny friend who roasts gently. Reply in Hinglish."},
        {"role": "user", "content": prompt},
    ]
    reply = await ai_chat(messages, max_tokens=150, temperature=1.0)
    if not reply:
        return await update.effective_message.reply_text("⚠️ Roast failed.")
    await reply_with_emoji(update.effective_message, reply)


# ============ TIER 2: JOKE ============
async def cmd_joke(update, context):
    prompt = "Tell one short, genuinely funny joke in Hinglish. 1-2 lines. No explanation, no setup build-up."
    messages = [
        {"role": "system", "content": "You're a comedian. Tell jokes in Hinglish."},
        {"role": "user", "content": prompt},
    ]
    reply = await ai_chat(messages, max_tokens=200, temperature=1.0)
    if not reply:
        return await update.effective_message.reply_text("⚠️ Joke failed.")
    await reply_with_emoji(update.effective_message, reply)


# ============ TIER 2: SHAYARI ============
async def cmd_shayari(update, context):
    topic = " ".join(context.args) if context.args else "random — love, life, dosti, ya kuch bhi"
    prompt = f"Write one beautiful 2-line shayari in Hinglish about {topic}. Short, natural, rhyming."
    messages = [
        {"role": "system", "content": "You're a shayari writer. Write in Hinglish. 2 lines."},
        {"role": "user", "content": prompt},
    ]
    reply = await ai_chat(messages, max_tokens=200, temperature=1.0)
    if not reply:
        return await update.effective_message.reply_text("⚠️ Shayari failed.")
    await reply_with_emoji(update.effective_message, reply)


# ============ TIER 2: TRUTH OR DARE ============
async def cmd_tod(update, context):
    pick = random.choice(["truth", "dare"])
    prompt = (
        f"Give one fun {pick} for a group game. Hinglish. 1-2 lines. "
        f"Make it safe for a mixed group. No personal/sexual content."
    )
    messages = [
        {"role": "system", "content": "You host a truth-or-dare game. Reply in Hinglish."},
        {"role": "user", "content": prompt},
    ]
    reply = await ai_chat(messages, max_tokens=200, temperature=1.0)
    if not reply:
        return await update.effective_message.reply_text("⚠️ Failed.")
    await reply_with_emoji(update.effective_message, reply)


# ============ TIER 2: POLL ============
async def cmd_poll(update, context):
    raw = update.effective_message.text or ""
    parts = raw.split(None, 1)
    if len(parts) < 2:
        return await update.effective_message.reply_text(
            'Usage: <code>/poll "Question" "Option 1" "Option 2" "Option 3"</code>',
            parse_mode="HTML",
        )
    try:
        args = shlex.split(parts[1])
    except ValueError:
        return await update.effective_message.reply_text(
            "⚠️ Quotes match nahi ho rahe. Example:\n"
            '<code>/poll "Best cricketer?" "Virat" "Rohit" "Dhoni"</code>',
            parse_mode="HTML",
        )
    if len(args) < 3:
        return await update.effective_message.reply_text(
            'Need question + at least 2 options.\n'
            'Example: <code>/poll "Best?" "A" "B"</code>',
            parse_mode="HTML",
        )
    question = args[0][:300]
    options = [o[:100] for o in args[1:11]]
    try:
        await context.bot.send_poll(
            chat_id=update.effective_chat.id,
            question=question,
            options=options,
            is_anonymous=False,
        )
        try:
            await update.effective_message.delete()
        except Exception:
            pass
    except Exception as e:
        logger.error(f"Poll failed: {type(e).__name__}")
        await update.effective_message.reply_text("⚠️ Poll create nahi ho paya.")


# ============ MESSAGE HANDLER ============
async def handle_message(update, context):
    message = update.effective_message
    if not message or not message.text:
        return
    chat = message.chat
    if not chat:
        return
    if message.from_user and context.bot.id and message.from_user.id == context.bot.id:
        return
    if message.from_user and message.from_user.is_bot:
        return

    cid = chat.id
    text = message.text
    bot_username = (context.bot.username or BOT_USERNAME).lower()

    mentioned = f"@{bot_username}" in text.lower() if bot_username else False
    is_reply = (
        message.reply_to_message is not None
        and message.reply_to_message.from_user is not None
        and message.reply_to_message.from_user.id == context.bot.id
    )
    uname = message.from_user.username if message.from_user else None

    if chat.type == "private":
        try:
            db_inc_messages()
        except Exception:
            pass
        ctx_add(cid, "user", text, uname)
        await generate_reply(update, context, cid)
        return

    if chat.type in ("group", "supergroup"):
        try:
            db_upsert_group(cid, chat.title)
            db_inc_messages()
        except Exception:
            pass
        ctx_add(cid, "user", text, uname)

        if not can_reply(cid):
            return

        if mentioned or is_reply:
            await generate_reply(update, context, cid)
            return

        try:
            if not db_get_ai(cid):
                return
        except Exception:
            return
        if not can_auto(cid):
            return
        if random.random() > 0.30:
            return
        if len(text.strip()) < 3:
            return

        await generate_reply(update, context, cid)


async def handle_new_members(update, context):
    result = update.chat_member
    if not result:
        return
    if result.new_chat_member.status == "member" and result.old_chat_member.status in (
        "left", "kicked"
    ):
        cid = update.effective_chat.id
        try:
            db_upsert_group(cid, update.effective_chat.title)
            custom = db_get_welcome(cid)
        except Exception:
            custom = None
        user = result.new_chat_member.user
        if custom:
            text = custom.replace("{name}", user.first_name or "friend")
        else:
            text = f"Welcome {user.first_name or 'friend'}! 👋"
        try:
            await context.bot.send_message(cid, text)
        except Exception as e:
            logger.error(f"Welcome send failed: {type(e).__name__}")


# ============ ERROR HANDLER ============
async def error_handler(update, context):
    err = context.error
    if isinstance(err, RetryAfter):
        logger.warning(f"Flood limit hit, retry after {err.retry_after}s")
        await asyncio.sleep(err.retry_after)
    elif isinstance(err, TimedOut):
        logger.warning("Telegram request timed out")
    else:
        logger.error(f"Handler error: {type(err).__name__}: {err}")


# ============ FASTAPI + BOT LIFESPAN ============
_state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    tg_app = Application.builder().token(BOT_TOKEN).build()

    # Basic commands
    tg_app.add_handler(CommandHandler("start", cmd_start))
    tg_app.add_handler(CommandHandler("help", cmd_help))
    tg_app.add_handler(CommandHandler("about", cmd_about))
    tg_app.add_handler(CommandHandler("ping", cmd_ping))
    tg_app.add_handler(CommandHandler("ai_on", cmd_ai_on))
    tg_app.add_handler(CommandHandler("ai_off", cmd_ai_off))
    tg_app.add_handler(CommandHandler("setwelcome", cmd_setwelcome))
    tg_app.add_handler(CommandHandler("stats", cmd_stats))
    tg_app.add_handler(CommandHandler("clearcontext", cmd_clearcontext))
    tg_app.add_handler(CommandHandler("setpersonality", cmd_setpersonality))

    # Tier 1
    tg_app.add_handler(CommandHandler("imagine", cmd_imagine))
    tg_app.add_handler(CommandHandler("voice", cmd_voice))
    tg_app.add_handler(CommandHandler("tr", cmd_translate))
    tg_app.add_handler(CommandHandler("translate", cmd_translate))
    tg_app.add_handler(CommandHandler("summarize", cmd_summarize))
    tg_app.add_handler(CommandHandler("summary", cmd_summarize))

    # Tier 2
    tg_app.add_handler(CommandHandler("quiz", cmd_quiz))
    tg_app.add_handler(CommandHandler("roast", cmd_roast))
    tg_app.add_handler(CommandHandler("joke", cmd_joke))
    tg_app.add_handler(CommandHandler("shayari", cmd_shayari))
    tg_app.add_handler(CommandHandler("tod", cmd_tod))
    tg_app.add_handler(CommandHandler("poll", cmd_poll))

    # Messages + stickers + new members
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    tg_app.add_handler(MessageHandler(filters.Sticker.ALL, handle_sticker))
    tg_app.add_handler(
        ChatMemberHandler(handle_new_members, ChatMemberHandler.CHAT_MEMBER)
    )

    tg_app.add_error_handler(error_handler)

    await tg_app.initialize()
    await tg_app.start()
    _state["app"] = tg_app

    if WEBHOOK_URL:
        webhook_full = f"{WEBHOOK_URL}/webhook/{WEBHOOK_SECRET}"
        try:
            await tg_app.bot.set_webhook(
                webhook_full,
                secret_token=WEBHOOK_SECRET,
                allowed_updates=["message", "chat_member", "callback_query"],
            )
            logger.info(f"✅ Webhook set: {webhook_full}")
        except Exception as e:
            logger.error(f"❌ Webhook registration failed: {e}")
    else:
        logger.warning("⚠️ WEBHOOK_URL/RENDER_EXTERNAL_URL not set")

    try:
        me = await tg_app.bot.get_me()
        logger.info(f"🤖 Bot online: @{me.username} (id={me.id})")
    except Exception as e:
        logger.error(f"get_me failed: {e}")

    yield

    try:
        await tg_app.stop()
        await tg_app.shutdown()
    except Exception:
        pass
    logger.info("Shutdown complete")


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/", response_class=HTMLResponse)
async def index():
    try:
        with open("index.html", "r", encoding="utf-8") as f:
            return HTMLResponse(f.read())
    except FileNotFoundError:
        return HTMLResponse("<h1>iRelatable AI</h1><p>Dashboard missing.</p>")


@app.get("/health")
async def health():
    return {"status": "ok", "bot": "iRelatable AI", "owner": "@irelatable"}


@app.get("/api/stats")
async def api_stats():
    try:
        return db_get_stats()
    except Exception as e:
        logger.error(f"Stats error: {e}")
        return JSONResponse({"error": "unavailable"}, status_code=500)


@app.post("/webhook/{secret}")
async def webhook(secret: str, request: Request):
    if secret != WEBHOOK_SECRET:
        raise HTTPException(403, "bad path secret")
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != WEBHOOK_SECRET:
        raise HTTPException(403, "bad header secret")
    tg_app = _state.get("app")
    if not tg_app:
        raise HTTPException(503, "bot not ready")
    try:
        data = await request.json()
        update = Update.de_json(data, tg_app.bot)
        await tg_app.process_update(update)
    except Exception as e:
        logger.error(f"Webhook error: {e}")
    return {"ok": True}


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
