"""
iRelatable AI — Complete Telegram Group Bot
Single-file version: bot + AI + DB + FastAPI + webhook
Created & Managed by @irelatable
"""
import os
import logging
import random
import time
import sqlite3
from contextlib import asynccontextmanager
from collections import deque
from typing import Dict

import httpx
import uvicorn
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from telegram import Update, MessageEntity
from telegram.constants import ChatAction
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ChatMemberHandler,
    filters,
    ContextTypes,
)

# ============ HARDCODED CONFIG (as requested) ============
BOT_TOKEN = "9264708210:AAGknlNPnK4tdoiMqucXIBbhFpS7HT7wUJY"
GROQ_API_KEY = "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"
OWNER_USERNAME = "irelatable"
BOT_USERNAME = ""  # auto-fetched from Telegram at runtime
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "irelatable-secret-xyz123")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
DB_PATH = os.getenv("DATABASE_PATH", "/data/irelatable.db")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-120b"

CUSTOM_EMOJI_IDS = [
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
            personality TEXT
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
    c.commit()
    c.close()


def db_get_group(chat_id):
    c = _conn()
    r = c.execute("SELECT * FROM groups WHERE chat_id=?", (chat_id,)).fetchone()
    c.close()
    return r


def db_upsert_group(chat_id, title):
    c = _conn()
    c.execute(
        "INSERT INTO groups (chat_id, title) VALUES (?, ?) "
        "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title",
        (chat_id, title or "Untitled"),
    )
    cnt = c.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
    c.execute("UPDATE stats SET total_groups=? WHERE id=1", (cnt,))
    c.commit()
    c.close()


def db_set_ai(chat_id, enabled):
    c = _conn()
    c.execute("UPDATE groups SET ai_enabled=? WHERE chat_id=?",
              (1 if enabled else 0, chat_id))
    c.commit()
    c.close()


def db_get_ai(chat_id):
    r = db_get_group(chat_id)
    return bool(r and r["ai_enabled"])


def db_set_welcome(chat_id, msg):
    c = _conn()
    c.execute("UPDATE groups SET welcome_message=? WHERE chat_id=?", (msg, chat_id))
    c.commit()
    c.close()


def db_get_welcome(chat_id):
    r = db_get_group(chat_id)
    return r["welcome_message"] if r else None


def db_set_personality(chat_id, text):
    c = _conn()
    c.execute("UPDATE groups SET personality=? WHERE chat_id=?", (text, chat_id))
    c.commit()
    c.close()


def db_get_personality(chat_id):
    r = db_get_group(chat_id)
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


def ctx_add(chat_id, role, content, username=None):
    if chat_id not in _contexts:
        _contexts[chat_id] = deque(maxlen=MAX_CTX)
    _contexts[chat_id].append({"role": role, "content": content, "username": username})


def ctx_build(chat_id, system_prompt):
    msgs = [{"role": "system", "content": system_prompt}]
    for m in _contexts.get(chat_id, []):
        if m["role"] == "user":
            prefix = f"@{m['username']}: " if m.get("username") else "User: "
            msgs.append({"role": "user", "content": prefix + m["content"]})
        elif m["role"] == "assistant":
            msgs.append({"role": "assistant", "content": m["content"]})
    return msgs


def ctx_clear(chat_id):
    _contexts.pop(chat_id, None)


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
async def ai_chat(messages, max_tokens=400):
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.9,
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


# ============ REPLY WITH CUSTOM EMOJI (with fallback) ============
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
    # Fallback to regular emoji
    try:
        await message.reply_text("✨ " + text)
    except Exception:
        try:
            await message.reply_text(text)
        except Exception as e:
            logger.error(f"Reply failed: {e}")


# ============ GENERATE REPLY ============
async def generate_reply(update, context, chat_id):
    try:
        await context.bot.send_chat_action(chat_id, ChatAction.TYPING)
    except Exception:
        pass

    custom = None
    try:
        custom = db_get_personality(chat_id)
    except Exception:
        pass

    system = build_system_prompt(custom)
    messages = ctx_build(chat_id, system)
    reply = await ai_chat(messages)
    if not reply:
        return

    await reply_with_emoji(update.effective_message, reply)
    ctx_add(chat_id, "assistant", reply)
    try:
        db_inc_ai()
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


# ============ COMMANDS ============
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
        "<b>Group admin:</b>\n"
        "/ai_on — Auto AI ON\n"
        "/ai_off — Auto AI OFF\n"
        "/setwelcome — Welcome message set\n"
        "/clearcontext — Context clear\n\n"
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
        f"🏓 <b>Pong!</b>\n<code>{elapsed:.0f} ms</code>",
        parse_mode="HTML",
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


# ============ MESSAGE HANDLER ============
async def handle_message(update, context):
    message = update.effective_message
    if not message or not message.text:
        return
    chat = message.chat
    if not chat:
        return
    # Ignore own messages
    if message.from_user and context.bot.id and message.from_user.id == context.bot.id:
        return
    # Ignore other bots (prevent bot-to-bot loops)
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

    # Private chat
    if chat.type == "private":
        try:
            db_inc_messages()
        except Exception:
            pass
        ctx_add(cid, "user", text, uname)
        await generate_reply(update, context, cid)
        return

    # Group / supergroup
    if chat.type in ("group", "supergroup"):
        try:
            db_upsert_group(cid, chat.title)
            db_inc_messages()
        except Exception:
            pass
        ctx_add(cid, "user", text, uname)

        if not can_reply(cid):
            return

        # Direct mention or reply to bot → always respond
        if mentioned or is_reply:
            await generate_reply(update, context, cid)
            return

        # Auto mode
        try:
            if not db_get_ai(cid):
                return
        except Exception:
            return

        if not can_auto(cid):
            return

        # Don't reply to every message — ~30% chance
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
        "left",
        "kicked",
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
            logger.error(f"Welcome send failed: {e}")


# ============ FASTAPI + BOT LIFESPAN ============
_state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    tg_app = Application.builder().token(BOT_TOKEN).build()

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
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    tg_app.add_handler(
        ChatMemberHandler(handle_new_members, ChatMemberHandler.CHAT_MEMBER)
    )

    await tg_app.initialize()
    await tg_app.start()
    _state["app"] = tg_app

    # Register webhook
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
