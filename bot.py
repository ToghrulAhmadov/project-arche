import os
import re
import asyncio
from dotenv import load_dotenv
from google import genai
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, ContextTypes

load_dotenv("config.env")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = int(os.getenv("TELEGRAM_ADMIN_ID", "0"))
GEMINI_KEY = os.getenv("GEMINI_API_KEY")

client = genai.Client(api_key=GEMINI_KEY)
PENDING_CHANGES = {}

def is_admin(user_id: int) -> bool:
    return ADMIN_ID == 0 or user_id == ADMIN_ID

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await update.message.reply_text(
        "🤖 **Project Arche Avtonom İdarəetmə Mərkəzi**\n\n"
        "Komandalar:\n"
        "• `/build <fayl_adı> <tapşırıq>` — AI agentinə kod yazdır və faylı yenilə\n"
        "  _Məsələn:_ `/build frontend.py düymə xətasını düzəlt və dizaynı gözəlləşdir`\n"
        "• `/status` — Layihədəki faylları göstər",
        parse_mode="Markdown"
    )

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    files = [f for f in os.listdir(".") if f.endswith(".py")]
    await update.message.reply_text("📂 Layihə faylları:\n" + "\n".join(f"• `{f}`" for f in files), parse_mode="Markdown")

async def build_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return

    args = context.args
    if len(args) < 2:
        await update.message.reply_text("⚠️ İstifadə qaydası:\n`/build frontend.py <nə etmək lazımdır>`", parse_mode="Markdown")
        return

    target_file = args[0]
    task_desc = " ".join(args[1:])

    if not target_file.endswith(".py"):
        await update.message.reply_text("⚠️ Yalnız `.py` faylları yenilənə bilər (məsələn: `frontend.py` və ya `app.py`).", parse_mode="Markdown")
        return

    existing_code = ""
    if os.path.exists(target_file):
        with open(target_file, "r", encoding="utf-8") as f:
            existing_code = f.read()

    msg = await update.message.reply_text(f"⏳ Developer Agent `{target_file}` üzərində işləyir...", parse_mode="Markdown")

    prompt = (
        f"Sən Project Arche layihəsinin Senior Python Developer agentisən.\n"
        f"Hədəf fayl: {target_file}\n"
        f"İstifadəçinin tapşırığı: {task_desc}\n\n"
        f"QAYDALAR:\n"
        f"1. Yalnız tam, işlək, xətasız Python kodu qaytar.\n"
        f"2. Streamlit versiyası köhnə olduğu üçün st.image() içində 'use_column_width=True' istifadə et, st.button() içində isə 'use_container_width' və ya 'use_column_width' YAZMA.\n"
        f"3. Heç bir izahat yazma, yalnız ```python ... ``` bloku içində tam fayl kodunu ver.\n\n"
        f"Mövcud faylın kodu:\n```python\n{existing_code}\n```"
    )

    try:
        response = await asyncio.to_thread(
            client.models.generate_content,
            model="gemini-3.5-flash",
            contents=prompt
        )
        raw = response.text or ""
        match = re.search(r"```python\s*(.*?)\s*```", raw, re.DOTALL)
        new_code = match.group(1) if match else raw.strip()

        req_id = str(update.message.message_id)
        PENDING_CHANGES[req_id] = {"file": target_file, "code": new_code}

        keyboard = [[
            InlineKeyboardButton("✅ Təsdiqlə və Yaz", callback_data=f"approve_{req_id}"),
            InlineKeyboardButton("❌ Ləğv et", callback_data=f"reject_{req_id}")
        ]]
        await msg.edit_text(
            f"✅ Developer Agent `{target_file}` üçün yeni kodu hazırladı ({len(new_code)} simvol).\n"
            f"Fayla yazılsın?",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown"
        )
    except Exception as e:
        await msg.edit_text(f"❌ Xəta baş verdi: {e}")

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(query.from_user.id):
        return

    action, req_id = query.data.split("_", 1)
    item = PENDING_CHANGES.pop(req_id, None)

    if not item:
        await query.edit_message_text("⚠️ Bu sorğunun vaxtı bitib.")
        return

    if action == "approve":
        with open(item["file"], "w", encoding="utf-8") as f:
            f.write(item["code"])
        await query.edit_message_text(
            f"🚀 `{item['file']}` uğurla yeniləndi!\n"
            f"Brauzerdə səhifəni yeniləyib nəticəyə baxa bilərsiniz.",
            parse_mode="Markdown"
        )
    else:
        await query.edit_message_text("🛑 Dəyişiklik ləğv edildi.")

if __name__ == "__main__":
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("build", build_cmd))
    app.add_handler(CallbackQueryHandler(button_callback))
    print("🤖 Project Arche Avtonom Bot işə düşdü...")
    app.run_polling()