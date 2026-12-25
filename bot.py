import io
import os
import re

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = "6477046912:AAEiX6nK57suerrzpV2rNpfJnAKKaOKmNA8"
API_BASE = "https://api.anyone.ai/v1"  # адрес шлюза, если он другой - поменяй здесь
TG_LIMIT = 4000
CODE_RE = re.compile(r"```(\w+)?\n(.*?)```", re.S)
EXT = {
    "python": "py", "py": "py", "javascript": "js", "js": "js",
    "typescript": "ts", "ts": "ts", "html": "html", "css": "css",
    "json": "json", "bash": "sh", "sh": "sh", "sql": "sql",
}


def detect_provider(text: str):
    if text.startswith("sk-ant-"):
        return "anthropic"
    if text.startswith("sk-"):
        return "openai"
    return None


async def fetch_models(provider: str, key: str) -> list[str]:
    async with httpx.AsyncClient(timeout=30) as c:
        if provider == "openai":
            r = await c.get(
                f"{API_BASE}/models",
                headers={"Authorization": f"Bearer {key}"},
            )
            r.raise_for_status()
            return sorted(m["id"] for m in r.json()["data"])
        r = await c.get(
            "https://api.anthropic.com/v1/models",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        )
        r.raise_for_status()
        return [m["id"] for m in r.json()["data"]]


async def chat(provider: str, key: str, model: str, messages: list[dict]) -> str:
    async with httpx.AsyncClient(timeout=120) as c:
        if provider == "openai":
            r = await c.post(
                f"{API_BASE}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "messages": messages},
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        r = await c.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={"model": model, "max_tokens": 4096, "messages": messages},
        )
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json()["content"] if b["type"] == "text")


def split_text(text: str, size: int = TG_LIMIT):
    while text:
        yield text[:size]
        text = text[size:]


async def send_answer(message, text: str):
    blocks = CODE_RE.findall(text)
    if blocks:
        prose = CODE_RE.sub("", text).strip()
        for i, (lang, code) in enumerate(blocks, 1):
            ext = EXT.get((lang or "").lower(), "txt")
            buf = io.BytesIO(code.encode("utf-8"))
            buf.name = f"code_{i}.{ext}"
            await message.reply_document(document=buf, caption=f"Файл {i}")
        text = prose or "Код отправлен файлами выше."
    for chunk in split_text(text):
        await message.reply_text(chunk)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Пришли API-ключ OpenAI (sk-...) или Anthropic (sk-ant-...), "
        "и я покажу доступные модели. Потом можно просто писать сообщения."
    )


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    provider = detect_provider(text)
    if not provider and "provider" not in context.user_data and " " not in text and len(text) > 20:
        provider = "openai"  # шлюз работает в формате OpenAI

    if provider:
        try:
            models = await fetch_models(provider, text)
        except Exception as e:
            await update.message.reply_text(f"Не удалось получить модели: {e}")
            return
        if not models:
            await update.message.reply_text("Ключ рабочий, но моделей не найдено.")
            return
        context.user_data.update(provider=provider, key=text, history=[], models=models[:30])
        try:
            await update.message.delete()
        except Exception:
            pass
        kb = [
            [InlineKeyboardButton(m, callback_data=f"m:{i}")]
            for i, m in enumerate(context.user_data["models"])
        ]
        await update.effective_chat.send_message(
            "Доступные модели, выбери одну:", reply_markup=InlineKeyboardMarkup(kb)
        )
        return

    if "provider" not in context.user_data:
        await update.message.reply_text("Сначала пришли API-ключ.")
        return
    if "model" not in context.user_data:
        await update.message.reply_text("Сначала выбери модель.")
        return

    history = context.user_data["history"]
    history.append({"role": "user", "content": text})
    try:
        answer = await chat(
            context.user_data["provider"],
            context.user_data["key"],
            context.user_data["model"],
            history,
        )
    except Exception as e:
        history.pop()
        await update.message.reply_text(f"Ошибка API: {e}")
        return

    history.append({"role": "assistant", "content": answer})
    await send_answer(update.message, answer)


async def on_model(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    idx = int(q.data.split(":")[1])
    model = context.user_data["models"][idx]
    context.user_data["model"] = model
    context.user_data["history"] = []
    await q.message.reply_text(f"Выбрана модель: {model}. Пиши сообщения.")


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(on_model, pattern=r"^m:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.run_polling()


if __name__ == "__main__":
    main()
