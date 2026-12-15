
import os
import asyncio
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import requests

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

# =====================================
# SETTINGS
# =====================================

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]

SYMBOL = "XAUUSD"

# 10 pips = $1.00
PIP_SIZE = 0.10

# Target = 100 pips = $10
TARGET_PIPS = 100
TARGET_DISTANCE = TARGET_PIPS * PIP_SIZE

POLL_SECONDS = 2

PRICE_URL = "https://biquote.io/api/XAUUSD"

DB_PATH = os.getenv("DB_PATH", "/data/tracker.db")

Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

logger = logging.getLogger(__name__)

tasks = {}


# =====================================
# DATABASE
# =====================================

def db():

    return sqlite3.connect(DB_PATH)


def init_db():

    with db() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS trades (
                chat_id INTEGER PRIMARY KEY,
                side TEXT NOT NULL,
                entry REAL NOT NULL,
                target REAL NOT NULL,
                lowest REAL NOT NULL,
                highest REAL NOT NULL,
                source TEXT,
                started_at TEXT
            )
        """)


def save_trade(chat_id, side, entry, target, lowest,
               highest, source, started_at):

    with db() as conn:

        conn.execute("""
            INSERT OR REPLACE INTO trades
            (chat_id, side, entry, target, lowest,
             highest, source, started_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            chat_id, side, entry, target, lowest,
            highest, source, started_at
        ))


def get_trade(chat_id):

    with db() as conn:

        row = conn.execute(
            "SELECT * FROM trades WHERE chat_id=?",
            (chat_id,)
        ).fetchone()

    return row


def get_all_trades():

    with db() as conn:

        return conn.execute(
            "SELECT * FROM trades"
        ).fetchall()


def delete_trade(chat_id):

    with db() as conn:

        conn.execute(
            "DELETE FROM trades WHERE chat_id=?",
            (chat_id,)
        )


# =====================================
# LIVE PRICE
# =====================================

def get_live_price():

    response = requests.get(
        PRICE_URL,
        params={"allowStale": "false"},
        timeout=10
    )

    response.raise_for_status()

    data = response.json()

    if data.get("marketState") != "open":
        raise ValueError("MARKET_CLOSED")

    if data.get("stale") is True:
        raise ValueError("STALE_PRICE")

    bid = float(data["bid"])
    ask = float(data["ask"])

    if bid <= 0 or ask <= 0 or ask < bid:
        raise ValueError("INVALID_PRICE")

    return {
        "bid": bid,
        "ask": ask,
        "mid": (bid + ask) / 2,
        "source": data.get("source", "Unknown"),
        "timestamp": data.get("timestamp", "")
    }


# =====================================
# FORMAT
# =====================================

def fmt(price):

    return f"{price:.2f}"


def pip_count(distance):

    return round(distance / PIP_SIZE)


# =====================================
# START BUY / SELL
# =====================================

async def start_trade(update, side):

    chat_id = update.effective_chat.id

    if get_trade(chat_id):

        await update.message.reply_text(
            "⚠️ تریدێکی چالاکت هەیە.\n"
            "بۆ وەستاندنی بنووسە /cancel\n"
            "بۆ زانینی دۆخ بنووسە /status"
        )

        return

    status = await update.message.reply_text(
        "📡 دەگەڕێم بەدوای نرخی ڕاستەوخۆی زێڕ..."
    )

    try:

        quote = await asyncio.to_thread(get_live_price)

        bid = quote["bid"]
        ask = quote["ask"]

        if side == "BUY":

            entry = ask
            target = entry + TARGET_DISTANCE

        else:

            entry = bid
            target = entry - TARGET_DISTANCE

        started_at = datetime.now(
            timezone.utc
        ).isoformat()

        save_trade(
            chat_id=chat_id,
            side=side,
            entry=entry,
            target=target,
            lowest=bid,
            highest=ask,
            source=quote["source"],
            started_at=started_at
        )

        if side == "BUY":

            direction = "🟢 BUY / کڕین"

        else:

            direction = "🔴 SELL / فرۆشتن"

        await status.edit_text(
            f"✅ {direction}\n\n"
            f"Symbol: XAUUSD\n"
            f"Entry: {fmt(entry)}\n"
            f"Take Profit: {fmt(target)}\n"
            f"Target: {TARGET_PIPS} pips\n"
            f"Stop Loss: NONE\n\n"
            f"Bid: {fmt(bid)}\n"
            f"Ask: {fmt(ask)}\n\n"
            f"📡 Source: {quote['source']}\n"
            f"⏳ بەدواداچوون دەستی پێکرد.\n\n"
            f"بۆ وەستاندن: /cancel"
        )

        tasks[chat_id] = asyncio.create_task(
            monitor_trade(chat_id, update.get_bot())
        )

    except Exception as error:

        logger.exception("Cannot start trade")

        if str(error) == "MARKET_CLOSED":
            msg = "بازاڕ داخراوە یان نرخی نوێ بەردەست نییە."
        else:
            msg = "نەتوانرا نرخی ڕاستەوخۆ وەربگیرێت."

        await status.edit_text(
            f"❌ {msg}\n"
            "تکایە دواتر دووبارە هەوڵ بدە."
        )


# =====================================
# MONITOR TRADE
# =====================================

async def monitor_trade(chat_id, bot):

    failures = 0
    warned = False

    try:

        while True:

            trade = get_trade(chat_id)

            if not trade:
                break

            (
                _,
                side,
                entry,
                target,
                lowest,
                highest,
                source,
                started_at
            ) = trade

            try:

                quote = await asyncio.to_thread(
                    get_live_price
                )

                failures = 0
                warned = False

                bid = quote["bid"]
                ask = quote["ask"]

                lowest = min(lowest, bid)
                highest = max(highest, ask)

                save_trade(
                    chat_id,
                    side,
                    entry,
                    target,
                    lowest,
                    highest,
                    quote["source"],
                    started_at
                )

                # BUY: target reached when BID
                # reaches target.

                if side == "BUY" and bid >= target:

                    adverse = pip_count(
                        entry - lowest
                    )

                    delete_trade(chat_id)

                    await bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "🎯 BUY TARGET HIT!\n\n"
                            f"Entry: {fmt(entry)}\n"
                            f"Target: {fmt(target)}\n"
                            f"Current Bid: {fmt(bid)}\n\n"
                            f"Lowest recorded price: {fmt(lowest)}\n"
                            f"Maximum adverse move: {adverse} pips\n\n"
                            "✅ بەدواداچوون تەواو بوو.\n"
                            "⏳ چاوەڕێی Buying یان Selling ی نوێم."
                        )
                    )

                    break

                # SELL: target reached when ASK
                # reaches target.

                if side == "SELL" and ask <= target:

                    adverse = pip_count(
                        highest - entry
                    )

                    delete_trade(chat_id)

                    await bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "🎯 SELL TARGET HIT!\n\n"
                            f"Entry: {fmt(entry)}\n"
                            f"Target: {fmt(target)}\n"
                            f"Current Ask: {fmt(ask)}\n\n"
                            f"Highest recorded price: {fmt(highest)}\n"
                            f"Maximum adverse move: {adverse} pips\n\n"
                            "✅ بەدواداچوون تەواو بوو.\n"
                            "⏳ چاوەڕێی Buying یان Selling ی نوێم."
                        )
                    )

                    break

            except Exception as error:

                failures += 1

                logger.warning(
                    "Price fetch failed: %s",
                    error
                )

                if not warned:

                    await bot.send_message(
                        chat_id=chat_id,
                        text=(
                            "⚠️ نرخی نوێ بەردەست نییە.\n"
                            "بەدواداچوون هێشتا چالاکە، "
                            "بەڵام تا نرخی پشتڕاستکراو نەگات "
                            "ناتوانم تارگێت پشتڕاست بکەمەوە."
                        )
                    )

                    warned = True

            await asyncio.sleep(POLL_SECONDS)

    except asyncio.CancelledError:

        raise

    finally:

        tasks.pop(chat_id, None)


# =====================================
# TELEGRAM COMMANDS
# =====================================

async def start(update, context):

    await update.message.reply_text(
        "👋 بەخێربێیت بۆ XAUUSD Trading Tracker\n\n"
        "🟢 Buying = کڕین\n"
        "🔴 Selling = فرۆشتن\n\n"
        "Target: 100 pips\n"
        "10 pips = $1\n"
        "Stop Loss: NONE\n\n"
        "فەرمانەکان:\n"
        "/status - دۆخی ترید\n"
        "/cancel - وەستاندنی بەدواداچوون\n\n"
        "⚠️ ئەم بۆتە هیچ ئۆردەرێک ناکات."
    )


async def status(update, context):

    chat_id = update.effective_chat.id

    trade = get_trade(chat_id)

    if not trade:

        await update.message.reply_text(
            "⏳ هیچ تریدێکی چالاک نییە.\n"
            "Buying یان Selling بنووسە."
        )

        return

    (
        _,
        side,
        entry,
        target,
        lowest,
        highest,
        source,
        started_at
    ) = trade

    if side == "BUY":

        adverse = pip_count(entry - lowest)

    else:

        adverse = pip_count(highest - entry)

    await update.message.reply_text(
        f"📊 XAUUSD STATUS\n\n"
        f"Side: {side}\n"
        f"Entry: {fmt(entry)}\n"
        f"Target: {fmt(target)}\n"
        f"Target pips: {TARGET_PIPS}\n"
        f"Stop Loss: NONE\n\n"
        f"Lowest recorded: {fmt(lowest)}\n"
        f"Highest recorded: {fmt(highest)}\n"
        f"Maximum adverse move: {adverse} pips\n\n"
        f"Source: {source}\n"
        f"Started: {started_at}\n"
        f"Tracking: {'ACTIVE' if chat_id in tasks else 'WAITING'}"
    )


async def cancel(update, context):

    chat_id = update.effective_chat.id

    if not get_trade(chat_id):

        await update.message.reply_text(
            "هیچ تریدێکی چالاکت نییە."
        )

        return

    task = tasks.get(chat_id)

    if task:
        task.cancel()

    delete_trade(chat_id)

    await update.message.reply_text(
        "🛑 بەدواداچوون وەستا.\n\n"
        "هیچ ئۆردەرێک نەکراوەتەوە.\n"
        "⏳ چاوەڕێی فەرمانی نوێم:\n"
        "Buying یان Selling"
    )


# =====================================
# TEXT COMMANDS
# =====================================

async def handle_text(update, context):

    text = update.message.text.strip().lower()

    if text == "buying":

        await start_trade(update, "BUY")

    elif text == "selling":

        await start_trade(update, "SELL")

    else:

        await update.message.reply_text(
            "فەرمانی دروست بنووسە:\n\n"
            "Buying\n"
            "Selling\n\n"
            "یان /status و /cancel"
        )


# =====================================
# RESTORE AFTER RESTART
# =====================================

async def post_init(app):

    init_db()

    for trade in get_all_trades():

        chat_id = trade[0]

        if chat_id not in tasks:

            tasks[chat_id] = asyncio.create_task(
                monitor_trade(chat_id, app.bot)
            )

    logger.info("Trading tracker started.")


# =====================================
# MAIN
# =====================================

def main():

    app = (
        ApplicationBuilder()
        .token(TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("status", status)
    )

    app.add_handler(
        CommandHandler("cancel", cancel)
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_text
        )
    )

    app.run_polling()


if __name__ == "__main__":
    main()
