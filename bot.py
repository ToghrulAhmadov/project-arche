import os
import re
import base64
import asyncio
import requests
import streamlit as st
import types
import time
import traceback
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


def run_qa_tests(target_file: str, code: str):
    """
    Autonomous QA Tester Agent:
    1. Sintaksis yoxlaması (compile).
    2. Müvəqqəti modul kimi yüklənməsi və icrası.
    3. app.py faylı üçün scrape_turbo_az funksiyasının test edilməsi və vaxtın ölçülməsi.
    """
    start_time = time.time()
    
    # 1. Sintaksis yoxlaması
    try:
        compile(code, target_file, "exec")
    except Exception as e:
        return False, f"Sintaksis Xətası (Compile Error):\n{e}", 0.0

    # 2. Dinamik modul yükləməsi və icra testi
    try:
        mod_name = f"qa_temp_{target_file.replace('.', '_')}"
        module = types.ModuleType(mod_name)
        module.__file__ = target_file
        
        # Modul kontekstində kodu icra edirik
        exec(code, module.__dict__)

        # 3. Target test: app.py faylında scrape_turbo_az funksiyasının testi
        if target_file == "app.py" and hasattr(module, "scrape_turbo_az"):
            scrape_fn = getattr(module, "scrape_turbo_az")
            if callable(scrape_fn):
                if asyncio.iscoroutinefunction(scrape_fn):
                    asyncio.run(scrape_fn())
                else:
                    scrape_fn()

        elapsed_time = round(time.time() - start_time, 2)
        return True, "Bütün testlər uğurla keçdi.", elapsed_time
    except Exception as e:
        elapsed_time = round(time.time() - start_time, 2)
        err_msg = f"İcra Xətası (Runtime Error):\n{e}\n\nTraceback:\n{traceback.format_exc()}"
        return False, err_msg, elapsed_time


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
    msg = await update.message.reply_text(f"⏳ `{target_file}` faylı işlənir...", parse_mode="Markdown")

    try:
        existing_code, sha = await asyncio.to_thread(get_github_file, target_file)
        
        current_code = existing_code
        last_error = ""
        max_attempts = 3
        test_passed = False
        exec_time = 0.0
        final_code = ""

        for attempt in range(1, max_attempts + 1):
            await msg.edit_text(f"🤖 **Developer Agent** kodu yazır/düzəldir... (Cəhd {attempt}/{max_attempts})", parse_mode="Markdown")

            if attempt == 1:
                prompt = (
                    f"Sən Senior Python Developer agentisən. Fayl: {target_file}\nTapşırıq: {task_desc}\n"
                    f"Qayda: Yalnız işlək tam Python kodu qaytar (