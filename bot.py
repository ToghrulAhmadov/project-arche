import os
import re
import base64
import asyncio
import requests
import streamlit as st
from google import genai
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, ContextTypes


def get_secret(key: str, default: str = "") -> str:
    return os.getenv(key) or st.secrets.get(key, default)


TELEGRAM_TOKEN = get_secret("TELEGRAM_BOT_TOKEN")
ADMIN_ID = int(get_secret("TELEGRAM_ADMIN_ID", "0"))
GEMINI_KEY = get_secret("GEMINI_API_KEY")
GITHUB_TOKEN = get_secret("GITHUB_TOKEN")

client = genai.Client(api_key=GEMINI_KEY)
PENDING_CHANGES = {}


def github_api_url(path: str) -> str:
    s = chr(47)
    host = ".".join(["api", "github", "com"])
    return "https:" + s + s + host + s + "repos" + s + "ToghrulAhmadov" + s + "project-arche" + s + "contents" + s + path


def is_admin(user_id: int) -> bool:
    return ADMIN_ID == 0 or user_id == ADMIN_ID


def get_github_file(path: str):
    url = github_api_url(path)
    headers = {"Authorization": f"token {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3+json"}
    r = requests.get(url, headers=headers, timeout=15)
    if r.status_code == 200:
        data = r.json()
        content = base64.b64decode(data.get("content", "")).decode("utf-8")
        return content, data.get("sha")
    return "", None


def update_github_file(path: str, new_code: str, sha: str = None):
    url = github_api_url(path)
    headers = {"Authorization": f"token {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3+json"}
    payload = {
        "message": f"Bot update: {path}",
        "content": base64.b64encode(new_code.encode("utf-8")).decode("utf-8")
    }
    if sha:
        payload["sha"] = sha
    r = requests.put(url, json=payload, headers=headers, timeout=15)
    return r.status_code in (200, 201)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(
        "🤖 **Project Arche Bot Hazırdır!**\n\n"
        "Yazın: `/build app.py <tapşırıq>`",
        parse_mode="Markdown"
    )


async def build_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    args = context.args or ()
    if len(args) < 2:
        await update.message.reply_text("⚠️ Yazın: `/build app.py <tapşırıq>`", parse_mode="Markdown")
        return

    target_file = next(iter(args))
    task_desc = " ".join(list(args)[1:])
    msg = await update.message.reply_text(f"⏳ `{target_file}` yenilənir...", parse_mode="Markdown")

    try:
        existing_code, sha = await asyncio.to_thread(get_github_file, target_file)
        prompt = (
            f"Sən Senior Python Developer agentisən. Fayl: {target_file}\nTapşırıq: {task_desc}\n"
            f"Qayda: Yalnız işlək tam Python kodu qaytar (```python ... ``` bloku içində).\n"
            f"Streamlit-də st.image() üçün 'use_column_width=True' yaz, st.button() üçün ölçü parametri yazma.\n"
            f"Mövcud kod:\n```python\n{existing_code}\n```"
        )

        response = await asyncio.to_thread(client.models.generate_content, model="gemini-3.5-flash", contents=prompt)
        raw = response.text or ""
        match = re.search(r"```python\s*(.*?)\s*```", raw, re.DOTALL)
        new_code = match.group(1) if match else raw.strip()

        req_id = str(update.message.message_id)
        PENDING_CHANGES[req_id] = {"file": target_file, "code": new_code, "sha": sha}

        keyboard = [[
            InlineKeyboardButton("✅ Təsdiqlə və Yenilə", callback_data=f"approve_{req_id}"),
            InlineKeyboardButton("❌ Ləğv et", callback_data=f"reject_{req_id}")
        ]]
        await msg.edit_text(
            f"✅ `{target_file}` hazırdır ({len(new_code)} simvol). Təsdiqləyirsiniz?",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown"
        )
    except Exception as e:
        await msg.edit_text(f"❌ Xəta: {e}")


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_admin(query.from_user.id):
        return

    action, req_id = query.data.split("_", 1)
    item = PENDING_CHANGES.pop(req_id, None)
    if not item:
        await query.edit_message_text("⚠️ Vaxtı bitib.")
        return

    if action == "approve":
        ok = await asyncio.to_thread(update_github_file, item.get("file"), item.get("code"), item.get("sha"))
        if ok:
            await query.edit_message_text(f"🚀 `{item.get('file')}` yeniləndi! Saytda yoxlaya bilərsiniz.", parse_mode="Markdown")
        else:
            await query.edit_message_text("❌ GitHub xətası! GITHUB_TOKEN yoxlayın.")
    else:
        await query.edit_message_text("🛑 Ləğv edildi.")


def run_bot_forever():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("build", build_cmd))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.run_polling(stop_signals=None)
