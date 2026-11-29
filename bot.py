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

# Limiti yüksək olan Lite model istifadə olunur
MODEL_NAME = "gemini-3.5-flash-lite"
client = genai.Client(api_key=GEMINI_KEY)
PENDING_CHANGES = {}


def github_api_url(path: str) -> str:
    return f"https://github.com{path}"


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
        "message": f"QA Verified update: {path}",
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
        return False, f"Sintaksis xətası (sətir {e.lineno}): {e.msg}"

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
                return False, f"0 elan tapıldı (vaxt: {elapsed}s). Xarici IP bloklanmış ola bilər."

            return True, f"✅ QA Keçdi! ({ads_count} elan, orta: {avg_p} AZN, {elapsed}s)"
        except Exception as e:
            return False, f"İcra xətası: {e}"
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

    return True, "✅ Sintaksis Testi Keçdi!"


async def process_task(update: Update, raw_text: str):
    msg = await update.message.reply_text("⏳ Sorğu icra olunur...")
    try:
        lower_text = raw_text.lower()

        # API sorğusu xərcləmədən birbaşa test rejimi
        if any(w in lower_text for w in ["test et", "diaqnostika", "yoxla"]):
            app_code, _ = await asyncio.to_thread(get_github_file, "app.py")
            front_code, _ = await asyncio.to_thread(get_github_file, "frontend.py")
            _, rep1 = await asyncio.to_thread(run_qa_test, "app.py", app_code)
            _, rep2 = await asyncio.to_thread(run_qa_test, "frontend.py", front_code)
            await msg.edit_text(f"📋 **Diaqnostika:**\n\n• `app.py`: {rep1}\n• `frontend.py`: {rep2}", parse_mode="Markdown")
            return

        # Hədəf faylı API işlətmədən təyin edirik (kvotaya qənaət)
        target_file = "frontend.py" if any(w in lower_text for w in ["frontend", "dizayn", "ekran", "düymə"]) else "app.py"
        existing_code, sha = await asyncio.to_thread(get_github_file, target_file)

        feedback = ""
        new_code = ""
        qa_report = ""
        passed = False

        # Maksimum 2 cəhd (limitə düşməmək üçün)
        for attempt in range(1, 3):
            await msg.edit_text(f"🔄 Cəhd {attempt}/2: `{target_file}` yazılır...", parse_mode="Markdown")
            prompt = (
                f"Sən Senior Python Developer agentisən. Fayl: {target_file}\n"
                f"Tapşırıq: {raw_text}\n"
                "QAYDALAR:\n"
                "1. Yalnız işlək tam Python kodu qaytar (```python ... ``` bloku içində).\n"
                "2. Bütün mövcud funksiyaları və adlarını (məsələn scrape_turbo_az) qoru.\n"
                "3. HTTP sorğularında mütləq timeout=15 və real Chrome User-Agent istifadə et.\n"
                f"{feedback}\nMövcud kod:\n```python\n{existing_code}\n```"
            )
            response = await asyncio.wait_for(
                asyncio.to_thread(client.models.generate_content, model=MODEL_NAME, contents=prompt),
                timeout=45.0
            )
            raw = response.text or ""
            match = re.search(r"```python\s*(.*?)\s*```", raw, re.DOTALL)
            new_code = match.group(1) if match else raw.strip()

            passed, qa_report = await asyncio.to_thread(run_qa_test, target_file, new_code)
            if passed:
                break
            feedback = f"\n⚠️ ƏVVƏLKİ CƏHDDƏ XƏTA OLDU: {qa_report}\nBunu düzəlt!\n"

        req_id = str(update.message.message_id)
        PENDING_CHANGES[req_id] = {"file": target_file, "code": new_code, "sha": sha}

        # QA uğursuz olsa belə, məcburi yükləmə düyməsi veririk ki, əməyiniz itməsin
        status_header = f"🎯 **`{target_file}` Hazırdır!**" if passed else f"⚠️ **QA Xəbərdarlığı (`{target_file}`):**"
        keyboard = [[
            InlineKeyboardButton("✅ GitHub-a Yaz", callback_data=f"approve_{req_id}"),
            InlineKeyboardButton("❌ Ləğv et", callback_data=f"reject_{req_id}")
        ]]
        await msg.edit_text(
            f"{status_header}\n\n{qa_report}\n\nCanlı sayta göndərilsin?",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown"
        )
    except asyncio.TimeoutError:
        await msg.edit_text("⏱️ Gemini API cavabı 45 saniyədən çox çəkdiyi üçün dayandırıldı.")
    except Exception as e:
        await msg.edit_text(f"❌ Sistem Xətası: {e}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(
        "🤖 **Project Arche Bot Aktivdir!**\n\n"
        "• _test et_ — Mövcud kodu yoxlayır (API limiti xərcləmir)\n"
        "• _scrape_turbo_az funksiyasını düzəlt_ — Kodu yeniləyir",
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
        ok = await asyncio.to_thread(update_github_file, item["file"], item["code"], item["sha"])
        if ok:
            await query.edit_message_text(f"🚀 **`{item['file']}` uğurla GitHub-a yükləndi!**\nStreamlit ~1 dəqiqəyə yenilənəcək.", parse_mode="Markdown")
        else:
            await query.edit_message_text("❌ GitHub-a yazılarkən xəta baş verdi (GITHUB_TOKEN yoxlayın).")
    else:
        await query.edit_message_text("🗑️ Dəyişiklik ləğv edildi.")


def run_bot():
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    run_bot()

def run_bot():
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.run_polling(drop_pending_updates=True)


def run_bot_forever():
    while True:
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            run_bot()
        except Exception as e:
            print(f"Bot xətası, 5 saniyəyə yenidən qoşulur: {e}")
            time.sleep(5)


if __name__ == "__main__":
    run_bot_forever()
