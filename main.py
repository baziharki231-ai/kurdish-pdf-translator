

import os
import re
import asyncio
import logging
import tempfile
from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display

from openai import OpenAI
from pypdf import PdfReader

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    PageBreak
)
from reportlab.lib import colors
from xml.sax.saxutils import escape

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

# =========================
# SETTINGS
# =========================

TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
OPENAI_API_KEY = os.environ["OPENAI_API_KEY"]

MODEL = os.getenv("OPENAI_MODEL", "gpt-6.2-astra")

MAX_FILE_SIZE = 19 * 1024 * 1024
MAX_PAGES = 200
CHUNK_SIZE = 4500

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

logger = logging.getLogger(__name__)

client = OpenAI(api_key=OPENAI_API_KEY)

# =========================
# FONT
# =========================

FONT_PATH = os.getenv(
    "FONT_PATH",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf"
)

if not os.path.exists(FONT_PATH):
    raise FileNotFoundError(
        f"Kurdish font not found: {FONT_PATH}"
    )

pdfmetrics.registerFont(
    TTFont("KurdishFont", FONT_PATH)
)

# =========================
# TRANSLATION
# =========================

def split_text(text, limit=CHUNK_SIZE):
    paragraphs = text.splitlines()
    chunks = []
    current = ""

    for paragraph in paragraphs:
        paragraph = paragraph.strip()

        if not paragraph:
            continue

        while len(paragraph) > limit:
            if current:
                chunks.append(current)
                current = ""

            chunks.append(paragraph[:limit])
            paragraph = paragraph[limit:]

        if len(current) + len(paragraph) + 1 > limit:
            if current:
                chunks.append(current)
            current = paragraph
        else:
            current += "\n" + paragraph if current else paragraph

    if current:
        chunks.append(current)

    return chunks


def translate_chunk(text):
    response = client.responses.create(
        model=MODEL,
        instructions="""
You are a professional English-to-Kurdish Sorani translator.

Translate the entire supplied text into natural,
accurate Kurdish Sorani.

Rules:
- Use Kurdish Sorani script, not Kurmanji.
- Preserve the original meaning.
- Do not summarize or omit anything.
- Preserve headings, numbers, examples and lists.
- Keep technical terms accurate.
- Translate English explanations into Kurdish.
- Keep names, formulas and code unchanged when appropriate.
- Return only the translated text.
""",
        input=text
    )

    return response.output_text.strip()


# =========================
# PDF GENERATOR
# =========================

def prepare_kurdish(text):
    reshaped = arabic_reshaper.reshape(text)
    return get_display(reshaped)


def create_pdf(pages, output_path):
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        title="Kurdish Sorani Translation"
    )

    style = ParagraphStyle(
        "Kurdish",
        fontName="KurdishFont",
        fontSize=11,
        leading=20,
        alignment=TA_RIGHT,
        textColor=colors.black,
        spaceAfter=9
    )

    heading_style = ParagraphStyle(
        "Heading",
        parent=style,
        fontSize=15,
        leading=24,
        textColor=colors.darkblue,
        spaceAfter=14
    )

    story = []

    story.append(
        Paragraph(
            prepare_kurdish("وەرگێڕانی کوردی سۆرانی"),
            heading_style
        )
    )

    story.append(Spacer(1, 10))

    for page_number, page_text in enumerate(pages):

        paragraphs = page_text.split("\n")

        for paragraph in paragraphs:
            paragraph = paragraph.strip()

            if not paragraph:
                story.append(Spacer(1, 5))
                continue

            safe_text = escape(paragraph)
            shaped_text = prepare_kurdish(safe_text)

            story.append(
                Paragraph(shaped_text, style)
            )

        if page_number < len(pages) - 1:
            story.append(PageBreak())

    doc.build(story)


# =========================
# PDF TRANSLATION
# =========================

def translate_pdf(input_path, output_path, progress_callback=None):

    reader = PdfReader(str(input_path))

    if reader.is_encrypted:
        raise ValueError(
            "ئەم PDF ـە پارێزراوە بە وشەی نهێنی."
        )

    if len(reader.pages) > MAX_PAGES:
        raise ValueError(
            f"زۆرترین ژمارەی لاپەڕە {MAX_PAGES} ـە."
        )

    translated_pages = []

    total_pages = len(reader.pages)

    for index, page in enumerate(reader.pages):

        original_text = page.extract_text() or ""

        if not original_text.strip():
            translated_pages.append(
                "ئەم لاپەڕەیە دەقی خوێندراوەی تێدا نەدۆزرایەوە."
            )
            continue

        chunks = split_text(original_text)
        translated_chunks = []

        for chunk in chunks:
            translated_chunks.append(
                translate_chunk(chunk)
            )

        translated_pages.append(
            "\n\n".join(translated_chunks)
        )

        if progress_callback:
            progress_callback(index + 1, total_pages)

    create_pdf(translated_pages, output_path)


# =========================
# TELEGRAM COMMANDS
# =========================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = """
سڵاو! 👋

بەخێربێیت بۆ Kurdish PDF Translator.

📚 ئەم بۆتە PDF ـی ئینگلیزی دەگۆڕێت بۆ کوردی سۆرانی.

شێوازی بەکارهێنان:

1. فایلێکی PDF بنێرە.
2. چاوەڕێی وەرگێڕان بکە.
3. PDF ـی کوردی وەربگرە.

تێبینی:
- تەنها PDF ـی دەقخوێندراو.
- زۆرترین قەبارە: 19MB
- زۆرترین لاپەڕە: 200

ئێستا PDF ـەکەت بنێرە. ❤️
"""

    await update.message.reply_text(message)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "بۆ وەرگێڕان، فایلێکی PDF بنێرە.\n"
        "بۆ دەستپێکردن /start بنووسە."
    )


async def handle_pdf(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = update.message
    document = message.document

    if not document:
        return

    if not document.file_name.lower().endswith(".pdf"):
        await message.reply_text(
            "تکایە تەنها فایلێکی PDF بنێرە."
        )
        return

    if document.file_size > MAX_FILE_SIZE:
        await message.reply_text(
            "قەبارەی فایل زۆرە. زۆرترین قەبارە 19MB ـە."
        )
        return

    status = await message.reply_text(
        "📥 فایلەکەت وەرگیرا.\n"
        "تکایە چاوەڕێ بکە..."
    )

    try:

        with tempfile.TemporaryDirectory() as temp_dir:

            input_path = Path(temp_dir) / "original.pdf"
            output_path = Path(temp_dir) / "kurdish.pdf"

            telegram_file = await context.bot.get_file(
                document.file_id
            )

            await telegram_file.download_to_drive(
                custom_path=input_path
            )

            await status.edit_text(
                "🧠 AI دەقی PDF ـەکە دەخوێنێتەوە و وەریدەگێڕێت.\n"
                "تکایە چاوەڕێ بکە..."
            )

            await asyncio.to_thread(
                translate_pdf,
                input_path,
                output_path
            )

            await status.edit_text(
                "📄 وەرگێڕان تەواو بوو!\n"
                "PDF ـی کوردی ئامادەیە."
            )

            with open(output_path, "rb") as pdf_file:
                await message.reply_document(
                    document=pdf_file,
                    filename="Kurdish_Sorani_Translation.pdf",
                    caption="❤️ PDF ـی وەرگێڕدراو بە کوردی سۆرانی"
                )

    except Exception as error:

        logger.exception("PDF translation failed")

        await status.edit_text(
            "❌ کێشەیەک ڕوویدا لە وەرگێڕانی فایلەکە.\n"
            "تکایە PDF ـێکی تر تاقی بکەرەوە.\n\n"
            f"هۆکار: {str(error)[:700]}"
        )


async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "تکایە فایلێکی PDF بنێرە بۆ وەرگێڕان."
    )


# =========================
# MAIN
# =========================

def main():

    app = (
        ApplicationBuilder()
        .token(TELEGRAM_TOKEN)
        .build()
    )

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("help", help_command)
    )

    app.add_handler(
        MessageHandler(
            filters.Document.ALL,
            handle_pdf
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            unknown_message
        )
    )

    logger.info("Kurdish PDF Translator started!")

    app.run_polling()


if __name__ == "__main__":
    main()
