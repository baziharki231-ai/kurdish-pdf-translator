
import os
import asyncio
import logging
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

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

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

# =================================
# SETTINGS
# =================================

TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
OPENAI_API_KEY = os.environ["OPENAI_API_KEY"]

MODEL = os.getenv("OPENAI_MODEL", "gpt-6.2-astra")

MAX_FILE_SIZE = 19 * 1024 * 1024
MAX_PAGES = 200
CHUNK_SIZE = 4500

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

client = OpenAI(
    api_key=OPENAI_API_KEY,
    timeout=120,
    max_retries=3
)

# =================================
# KURDISH FONT
# =================================

FONT_CANDIDATES = [
    os.getenv("FONT_PATH", ""),
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
]

FONT_PATH = next(
    (p for p in FONT_CANDIDATES if p and os.path.exists(p)),
    None
)

if not FONT_PATH:
    raise FileNotFoundError("Kurdish font not found!")

pdfmetrics.registerFont(
    TTFont("KurdishFont", FONT_PATH)
)

# =================================
# TEXT SPLITTER
# =================================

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


# =================================
# AI TRANSLATION
# =================================

def translate_chunk(text):

    response = client.responses.create(
        model=MODEL,

        instructions="""
You are an expert professional English to Kurdish Sorani translator.

Translate the complete text into natural and accurate Kurdish Sorani.

IMPORTANT RULES:

1. Use Kurdish Sorani script.
2. Never translate into Kurmanji.
3. Never summarize the text.
4. Never omit sentences or paragraphs.
5. Preserve the original meaning.
6. Preserve numbers, headings and lists.
7. Translate technical explanations accurately.
8. Keep formulas, URLs and code unchanged.
9. Use clear, natural Kurdish Sorani.
10. Return only the translated text.

""",

        input=text
    )

    result = response.output_text

    if not result or not result.strip():
        raise ValueError("AI returned an empty translation.")

    return result.strip()


# =================================
# KURDISH TEXT FORMAT
# =================================

def prepare_kurdish(text):

    reshaped = arabic_reshaper.reshape(text)

    return get_display(reshaped)


# =================================
# CREATE PDF
# =================================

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
        fontSize=16,
        leading=25,
        textColor=colors.darkblue,
        spaceAfter=15
    )

    story = []

    story.append(
        Paragraph(
            prepare_kurdish("وەرگێڕانی کوردی سۆرانی"),
            heading_style
        )
    )

    story.append(Spacer(1, 15))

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


# =================================
# TRANSLATE PDF
# =================================

def translate_pdf(input_path, output_path):

    reader = PdfReader(str(input_path))

    if reader.is_encrypted:
        raise ValueError(
            "ئەم PDF ـە بە وشەی نهێنی پارێزراوە."
        )

    total_pages = len(reader.pages)

    if total_pages == 0:
        raise ValueError("PDF ـەکە بەتاڵە.")

    if total_pages > MAX_PAGES:
        raise ValueError(
            f"زۆرترین ژمارەی لاپەڕە {MAX_PAGES} ـە."
        )

    translated_pages = []

    for index, page in enumerate(reader.pages):

        original_text = page.extract_text() or ""

        if not original_text.strip():

            translated_pages.append(
                "لە ئەم لاپەڕەیەدا دەقی خوێندراوە نەدۆزرایەوە. "
                "لەوانەیە لاپەڕەکە سکەنکراو بێت."
            )

            continue

        chunks = split_text(original_text)

        translated_chunks = []

        for chunk in chunks:

            translated = translate_chunk(chunk)

            translated_chunks.append(translated)

        translated_pages.append(
            "\n\n".join(translated_chunks)
        )

        logger.info(
            "Translated page %s of %s",
            index + 1,
            total_pages
        )

    create_pdf(translated_pages, output_path)


# =================================
# TELEGRAM START
# =================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    welcome = """
سڵاو! ❤️

بەخێربێیت بۆ Kurdish PDF Translator.

📚 ئەم بۆتە PDF ـی ئینگلیزی وەردەگێڕێت بۆ کوردی سۆرانی.

چۆن بەکاری بهێنیت؟

1️⃣ PDF ـەکەت بنێرە.
2️⃣ AI دەست بە وەرگێڕان دەکات.
3️⃣ PDF ـی کوردی وەردەگریت.

تایبەتمەندی:

✅ وەرگێڕانی بە AI
✅ زمانی کوردی سۆرانی
✅ دروستکردنی PDF
✅ پشتگیری تا 200 لاپەڕە

ئێستا فایلەکەت بنێرە.
"""

    await update.message.reply_text(welcome)


# =================================
# HELP
# =================================

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "📚 بۆ وەرگێڕان، فایلێکی PDF بنێرە.\n"
        "بۆ دەستپێکردن /start بنووسە."
    )


# =================================
# HANDLE PDF
# =================================

async def handle_pdf(update: Update, context: ContextTypes.DEFAULT_TYPE):

    message = update.message
    document = message.document

    if not document:
        return

    filename = document.file_name or ""

    if not filename.lower().endswith(".pdf"):

        await message.reply_text(
            "❌ تکایە فایلێکی PDF بنێرە."
        )

        return

    if document.file_size and document.file_size > MAX_FILE_SIZE:

        await message.reply_text(
            "❌ قەبارەی فایلەکە زۆرە.\n"
            "زۆرترین قەبارە 19MB ـە."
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
                "🧠 AI دەستی بە وەرگێڕان کردووە.\n"
                "تکایە چاوەڕێ بکە..."
            )

            await asyncio.to_thread(
                translate_pdf,
                input_path,
                output_path
            )

            if not output_path.exists():
                raise ValueError("PDF output was not created.")

            if output_path.stat().st_size == 0:
                raise ValueError("PDF output is empty.")

            await status.edit_text(
                "✅ وەرگێڕان تەواو بوو!\n"
                "ئێستا PDF ـەکەت دەنێرم."
            )

            with open(output_path, "rb") as pdf_file:

                await message.reply_document(
                    document=pdf_file,
                    filename="Kurdish_Sorani_Translation.pdf",
                    caption="❤️ PDF ـی وەرگێڕدراو بە کوردی سۆرانی"
                )

    except Exception:

        logger.exception("PDF translation error")

        await status.edit_text(
            "❌ کێشەیەک لە وەرگێڕاندا ڕوویدا.\n"
            "تکایە فایلەکە دووبارە تاقی بکەرەوە.\n"
            "ئەگەر کێشەکە بەردەوام بوو، پەیوەندی بە بەڕێوەبەری بوتەکە بکە."
        )


# =================================
# UNKNOWN MESSAGE
# =================================

async def unknown_message(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "تکایە فایلێکی PDF بنێرە بۆ وەرگێڕان. ❤️"
    )


# =================================
# MAIN
# =================================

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

    logger.info("Kurdish PDF Translator is running!")

    app.run_polling()


if __name__ == "__main__":
    main()
