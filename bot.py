import os
import re
import time
import base64
import asyncio
import importlib.util
import tempfile
import requests
import streamlit as st
from google import genai
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters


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
    headers = {"Authorization": "token " + GITHUB_TOKEN, "Accept": "application/vnd.github.v3+json"}
    r = requests.get(url, headers=headers, timeout=15)
    if r.status_code == 200:
        data = r.json()
        content = base64.b64decode(data.get("content", "")).decode("utf-8")
        return content, data.get("sha")
    return "", None


def update_github_file(path: str, new_code: str, sha: str = None):
    url = github_api_url(path)
    headers = {"Authorization": "token " + GITHUB_TOKEN, "Accept": "application/vnd.github.v3+json"}
    payload = {
        "message": "QA Verified update: " + path,
        "content": base64.b64encode(new_code.encode("utf-8")).decode("utf-8")
    }
    if sha:
        payload["sha"] = sha
    r = requests.put(url, json=payload, headers=headers, timeout=15)
    return r.status_code in (200, 201)


def run_qa_test(target_file: str, code_str: str):
    try:
        compile(code_str, target_file, "exec")
    except SyntaxError as e:
        return False, "Sintaksis xətası (sətir " + str(e.lineno) + "): " + str(e.msg)

    if target_file == "app.py":
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp:
                tmp.write(code_str)
                tmp_path = tmp.name

            spec = importlib.util.spec_from_file_location("qa_test_app", tmp_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            if not hasattr(mod, "scrape_turbo_az"):
                return False, "scrape_turbo_az funksiyası tapılmadı."

            t0 = time.perf_counter()
            res = mod.scrape_turbo_az("Kia Sorento 2013")
            elapsed = round(time.perf_counter() - t0, 2)

            ads_count = len(res.get("ads", [])) if isinstance(res, dict) else 0
            avg_p = res.get("average_price_azn", 0) if isinstance(res, dict) else 0

            if ads_count == 0 or avg_p == 0:
                return False, "Real test uğursuz oldu: Kia Sorento 2013 üçün 0 elan tapıldı (vaxt: " + str(elapsed) + "s)."

            return True, "✅ QA Test Keçdi! (Kia Sorento 2013: " + str(ads_count) + " elan, orta qiymət: " + str(avg_p) + " AZN, sürət: " + str(elapsed) + "s)"
        except Exception as e:
            return False, "İcra zamanı xəta: " + str(e)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

    return True, "✅ QA Sintaksis Testi Keçdi!"


async def process_task(update: Update, raw_text: str):
    msg = await update.message.reply_text("⏳ Sorğu analiz edilir və QA testindən keçirilir...")
    try:
        router_prompt = (
            "İstifadəçi mesajı: " + raw_text + "\n"
            "Yalnız bu formatda 2 sətir cavab ver:\n"
            "ACTION: TEST və ya EDIT\n"
            "FILE: app.py və ya frontend.py"
        )
        r_res = await asyncio.to_thread(client.models.generate_content, model="gemini-3.5-flash", contents=router_prompt)
        r_text = (r_res.text or "").upper()

        if "ACTION: TEST" in r_text:
            app_code, _ = await asyncio.to_thread(get_github_file, "app.py")
            front_code, _ = await asyncio.to_thread(get_github_file, "frontend.py")
            _, rep1 = await asyncio.to_thread(run_qa_test, "app.py", app_code)
            _, rep2 = await asyncio.to_thread(run_qa_test, "frontend.py", front_code)
            await msg.edit_text("📋 **Diaqnostika Hesabatı:**\n\n• `app.py`: " + rep1 + "\n• `frontend.py`: " + rep2, parse_mode="Markdown")
            return

        target_file = "frontend.py" if "FRONTEND.PY" in r_text else "app.py"
        existing_code, sha = await asyncio.to_thread(get_github_file, target_file)

        feedback = ""
        new_code = ""
        qa_report = ""
        passed = False

        for attempt in range(1, 4):
            await msg.edit_text("🔄 Cəhd " + str(attempt) + "/3: `" + target_file + "` yazılır və test edilir...", parse_mode="Markdown")
            prompt = (
                "Sən Senior Python Developer agentisən. Fayl: " + target_file + "\n"
                "Tapşırıq: " + raw_text + "\n"
                "QAYDALAR:\n"
                "1. Yalnız işlək tam Python kodu qaytar (```python ... ``` bloku içində).\n"
                "2. Streamlit-də st.image() üçün use_column_width=True yaz, st.button() üçün ölçü parametri yazma.\n"
                "3. Bütün mövcud funksiyaları qoru.\n"
                + feedback +
                "\nMövcud kod:\n```python\n" + existing_code + "\n```"
            )
            response = await asyncio.to_thread(client.models.generate_content, model="gemini-3.5-flash", contents=prompt)
            raw = response.text or ""
            match = re.search(r"```python\s*(.*?)\s*```", raw, re.DOTALL)
            new_code = match.group(1) if match else raw.strip()

            passed, qa_report = await asyncio.to_thread(run_qa_test, target_file, new_code)
            if passed:
                break
            feedback = "\n⚠️ ƏVVƏLKİ CƏHDDƏ QA TESTİ UĞURSUZ OLDU: " + qa_report + "\nBu xətanı tam düzəlt!\n"

        if not passed:
            await msg.edit_text("❌ QA Tester 3 cəhddən sonra kodu rədd etdi:\n" + qa_report)
            return

        req_id = str(update.message.message_id)
        PENDING_CHANGES[req_id] = {"file": target_file, "code": new_code, "sha": sha}

        keyboard = [[
            InlineKeyboardButton("✅ Təsdiqlə və GitHub-a Yaz", callback_data="approve_" + req_id),
            InlineKeyboardButton("❌ Ləğv et", callback_data="reject_" + req_id)
        ]]
        await msg.edit_text(
            "🎯 **`" + target_file + "` Hazırdır!**\n\n" + qa_report + "\n\nCanlı sayta göndərilsin?",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown"
        )
    except Exception as e:
        await msg.edit_text("❌ Sistem Xətası: " + str(e))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(
        "🤖 **Project Arche Avtonom Bot Hazırdır!**\n\n"
        "Heç bir əmr yazmadan adi dildə yazın:\n"
        "• _proqramı test et gör xəta nədir_\n"
        "• _sorento 2013 axtarışını düzəlt və sürətləndir_",
        parse_mode="Markdown"
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    text = (update.message.text or "").strip()
    if text.startswith("/build"):
        text = text.replace("/build", "", 1).strip()
    if text:
        await process_task(update, text)


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_admin(query.from_user.id):
        return

    action, req_id = query.data.split("_", 1)
    item = PENDING_CHANGES.pop(req_id, None)
    if not item:
        await query.edit_message_text("⚠️ Sorğunun vaxtı bitib.")
        return

    if action == "approve":
        ok = await asyncio.to_thread(update_github_file, item.get("file"), item.get("code"), item.get("sha"))
        if ok:
            await query.edit_message_text("🚀 `" + item.get("file") + "` yeniləndi! Saytda yoxlaya bilərsiniz.", parse_mode="Markdown")
        else:
            await query.edit_message_text("❌ GitHub xətası! GITHUB_TOKEN yoxlayın.")
    else:
        await query.edit_message_text("🛑 Ləğv edildi.")


def run_bot_forever():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("build", handle_text))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.run_polling(stop_signals=None)
