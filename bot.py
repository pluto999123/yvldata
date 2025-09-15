#!/usr/bin/env python3
"""
final_bot.py
Full-feature Telegram bot:
- /start with referral deep-links
- Welcome message & menu layout (as requested)
- Deposit flow (USD amount -> choose crypto) -> admin approve/deny
- Admin panel: add cards (store sensitive details in DB; post safe info to stock channel)
- Shop: listing, filter by BIN and site, pagination, buy flow (deduct balance, deliver card)
- Profile & Orders: paginated (10 per page)
- Referrals: $1 per referral
- SQLite persistence (yvl.db by default)
"""

import os
import re
import sqlite3
import math
import logging
from decimal import Decimal, InvalidOperation
from datetime import datetime
from dotenv import load_dotenv
import telebot
from telebot import types

# ---------- Config ----------
ENV_PATH = os.path.join(os.getcwd(), "yvl.env")
load_dotenv(dotenv_path=ENV_PATH)

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN missing in yvl.env")

ADMIN_IDS = []
raw_admins = os.getenv("ADMIN_IDS", "").strip()
if raw_admins:
    for part in raw_admins.split(","):
        part = part.strip()
        if part:
            try:
                ADMIN_IDS.append(int(part))
            except:
                pass

SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME")  # e.g. yvlsupport
POST_CHANNEL = os.getenv("POST_CHANNEL")  # e.g. @YVLDataStock
BTC_ADDRESS = os.getenv("BTC_ADDRESS")
LTC_ADDRESS = os.getenv("LTC_ADDRESS")
SOL_ADDRESS = os.getenv("SOL_ADDRESS")
DB_PATH = os.getenv("DB_PATH", "yvl.db")

# ---------- Logging ----------
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# ---------- Bot ----------
bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
# --- ADMIN: Add card ---
@bot.message_handler(commands=["addcard"])
@bot.message_handler(func=lambda m: m.text == "➕ Add Card")
def admin_add_card(message):
    if str(message.from_user.id) not in [str(a) for a in ADMIN_IDS]:
        bot.reply_to(message, "❌ You are not authorized to use this command.")
        return

    bot.send_message(
        message.chat.id,
        "Send card details in this format:\n\n"
        "`site | number | exp | cvv | balance | price`\n\n"
        "Example:\n`Amazon | 4111111111111111 | 12/25 | 123 | $100 | 50`",
        parse_mode="Markdown"
    )


@bot.message_handler(func=lambda m: m.text and "|" in m.text and len(m.text.split("|")) == 6 and not m.text.startswith("/"))
def save_card(message):
    if str(message.from_user.id) not in [str(a) for a in ADMIN_IDS]:
        return  # ignore non-admins

    try:
        site, number, exp, cvv, balance, price = [x.strip() for x in message.text.split("|")]
        card_id = insert_card(site, number, exp, cvv, balance, price)

        # ✅ confirm to admin
        bot.send_message(
            message.chat.id,
            f"✅ Card saved to DB with ID `{card_id}`",
            parse_mode="Markdown"
        )

        # 📢 Post safe info to stock channel
        if POST_CHANNEL:
            safe_text = (
                f"🆕 New Stock Added!\n\n"
                f"💳 Site: {site}\n"
                f"💵 Balance: {balance}\n"
                f"💲 Price: ${price}\n"
                f"ID: {card_id}\n\n"
            )
            try:
                print(f"➡️ Posting to channel {POST_CHANNEL}:")
                print(safe_text)
                bot.send_message(POST_CHANNEL, safe_text, parse_mode="HTML")
            except Exception as e:
                print("❌ Could not post to stock channel:", e)
        else:
            print("⚠️ POST_CHANNEL not set")

    except Exception as e:
        import traceback
        print("❌ ERROR in save_card:", e)
        traceback.print_exc()
        bot.send_message(
            message.chat.id,
            f"❌ Error saving card: {e}"
        )


# ---------- Database ----------
# ---------- Database ----------
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cursor = conn.cursor()

def ensure_column(table, column, coltype):
    cursor.execute(f"PRAGMA table_info({table})")
    cols = [row[1] for row in cursor.fetchall()]
    if column not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")
        print(f"Added missing column {column} to {table}")

# --- Ensure tables exist ---
cursor.execute("""
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT
)
""")
cursor.execute("""
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    card_id INTEGER,
    price REAL,
    created_at TEXT
)
""")
cursor.execute("""
CREATE TABLE IF NOT EXISTS deposits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    usd_amount REAL,
    coin TEXT,
    created_at TEXT
)
""")

# --- Ensure all required columns exist ---
ensure_column("cards", "site", "TEXT")
ensure_column("cards", "number", "TEXT")
ensure_column("cards", "exp", "TEXT")
ensure_column("cards", "cvv", "TEXT")
ensure_column("cards", "created_at", "TEXT")
ensure_column("cards", "balance", "TEXT")
ensure_column("cards", "price", "REAL")
ensure_column("cards", "available", "INTEGER DEFAULT 1")

ensure_column("deposits", "status", "TEXT DEFAULT 'waiting'")

conn.commit()

# ---------- Helpers ----------
def safe_decimal(s):
    try:
        return Decimal(str(s))
    except (InvalidOperation, ValueError, TypeError):
        return None

def ensure_user(user_id, referrer_payload=None):
    cursor.execute("INSERT OR IGNORE INTO users (user_id, balance, referrer_id, referrals_count, created_at) VALUES (?, ?, ?, ?, ?)",
                   (user_id, 0.0, None, 0, datetime.utcnow().isoformat()))
    conn.commit()
    # if payload (referrer id) provided, credit once if valid and user had no referrer set
    if referrer_payload:
        try:
            referrer_id = int(referrer_payload)
            if referrer_id != user_id:
                # check user currently has no referrer
                cursor.execute("SELECT referrer_id FROM users WHERE user_id=?", (user_id,))
                row = cursor.fetchone()
                if row and row[0] is None:
                    # ensure referrer exists
                    cursor.execute("SELECT user_id FROM users WHERE user_id=?", (referrer_id,))
                    if cursor.fetchone():
                        # set referrer and credit
                        cursor.execute("UPDATE users SET referrer_id=?, referrals_count = referrals_count + 1 WHERE user_id=?", (referrer_id, user_id))
                        # credit $1 to referrer
                        cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (1.0, referrer_id))
                        cursor.execute("INSERT INTO referrals (referrer_id, referred_user_id, reward, created_at) VALUES (?, ?, ?, ?)",
                                       (referrer_id, user_id, 1.0, datetime.utcnow().isoformat()))
                        conn.commit()
                        try:
                            bot.send_message(referrer_id, f"🎉 You earned $1 for referring user {user_id}!")
                        except Exception:
                            pass
        except Exception:
            pass

def get_user_row(user_id):
    cursor.execute("SELECT user_id, balance, referrer_id, referrals_count FROM users WHERE user_id=?", (user_id,))
    row = cursor.fetchone()
    if not row:
        ensure_user(user_id)
        cursor.execute("SELECT user_id, balance, referrer_id, referrals_count FROM users WHERE user_id=?", (user_id,))
        row = cursor.fetchone()
    return {"user_id": row[0], "balance": Decimal(str(row[1])).quantize(Decimal("0.01")), "referrer_id": row[2], "referrals_count": row[3]}

def add_balance(user_id, amount):
    # amount can be Decimal or number
    amt = Decimal(str(amount))
    cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (float(amt), user_id))
    conn.commit()
    return get_user_row(user_id)["balance"]

def set_deposit(deposit_id, status):
    cursor.execute("UPDATE deposits SET status=? WHERE id=?", (status, deposit_id))
    conn.commit()

def insert_deposit(user_id, usd_amount, coin):
    cursor.execute("INSERT INTO deposits (user_id, usd_amount, coin, status, createdt_at) VALUES (?, ?, ?, ?, ?)",
                   (user_id, float(usd_amount), coin, "pending", datetime.utcnow().isoformat()))
    conn.commit()
    return cursor.lastrowid

def insert_card(site, number, exp, cvv, balance, price):
    try:
        cursor.execute("""
            INSERT INTO cards (site, number, exp, cvv, card_balance, price, status, available, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'available', 1, ?)
        """, (site, number, exp, cvv, balance, price, datetime.utcnow().isoformat()))
        conn.commit()
        card_id = cursor.lastrowid
        logger.info(f"✅ Card inserted ID {card_id}: {site} | {balance} | ${price}")
        return card_id
    except Exception as e:
        logger.error(f"❌ ERROR inserting card: {e}")
        raise


def list_cards(filter_site=None, filter_bin=None, only_available=True, limit=10, offset=0):
    q = "SELECT id, site, card_balance, price, status FROM cards WHERE 1=1"
    params = []

    if filter_site:
        q += " AND site LIKE ?"
        params.append(f"%{filter_site}%")
    if filter_bin:
        q += " AND number LIKE ?"
        params.append(f"{filter_bin}%")
    if only_available:
        q += " AND status='available'"

    q += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    cursor.execute(q, params)
    return cursor.fetchall()
    return rows

def fetch_card_full(card_id):
    cursor.execute("SELECT id, site, bin, number, exp, cvv, card_balance, price, available FROM cards WHERE id=?", (card_id,))
    r = cursor.fetchone()
    return r

def mark_card_sold(card_id, user_id):
    cursor.execute("UPDATE cards SET available=0 WHERE id=?", (card_id,))
    # create order logged with price at time of sale
    cursor.execute("SELECT price FROM cards WHERE id=?", (card_id,))
    row = cursor.fetchone()
    price = float(row[0]) if row else 0.0
    cursor.execute("INSERT INTO orders (user_id, card_id, price, created_at) VALUES (?, ?, ?, ?)", (user_id, card_id, price, datetime.utcnow().isoformat()))
    conn.commit()

def get_orders_for_user(user_id):
    cursor.execute("SELECT orders.id, cards.site, orders.price, orders.created_at FROM orders JOIN cards ON orders.card_id = cards.id WHERE orders.user_id=? ORDER BY orders.created_at DESC", (user_id,))
    rows = cursor.fetchall()
    return [{"id": r[0], "item": r[1], "price": float(r[2]), "date": r[3]} for r in rows]

# ---------- Keyboards ----------
def main_menu_keyboard(user_id):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("🛒 Shop")
    kb.row("👤 Profile", "📦 Orders", "💰 Deposit")
    kb.row("🛟 Support", "👥 Referrals")
    kb.row("📢 Stock Updates")
    if user_id in ADMIN_IDS:
        kb.row("⚙️ Admin Panel")
    return kb

# Inline helper
def inline_back_menu():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 Back", callback_data="menu_back"))
    return kb

# ---------- States (in-memory ephemeral) ----------
# deposit: chat_id -> {"step":"await_amount"|"await_crypto", "amount":Decimal}
DEPOSIT_STATE = {}
# admin add card states: admin_id -> {"step":..., "buffer": {...}}
ADMIN_STATE = {}
# shop filter states: chat_id -> {"site": str or None, "bin": str or None, "page": int}
SHOP_STATE = {}

# ---------- /start with referral payload ----------
@bot.message_handler(commands=["start"])
def cmd_start(message):
    args = message.text.split()
    payload = None
    if len(args) > 1:
        payload = args[1]  # usually inviter id
    user_id = message.from_user.id
    ensure_user(user_id, referrer_payload=payload)
    # present welcome message exactly as requested
    row = get_user_row(user_id)
    balance = row["balance"]
    welcome_text = (
        "🌟 Welcome to YVL DATABASE BOT 🌟\n\n"
        "💳 Buy cards instantly\n"
        "💰 Deposit securely\n"
        "📦 Track your orders\n\n"
        f"💳 Balance: ${balance:.2f}\n\n"
        "Use the menu below to get started!"
    )
    kb = main_menu_keyboard(user_id)
    bot.send_message(message.chat.id, welcome_text, reply_markup=kb)

## ---------- Shop Start ----------
@bot.message_handler(func=lambda m: m.text in ["🛒 Shop", "Shop"])
def shop_start(m):
    send_shop(m.chat.id, 0, None, None)  # fixed

# ---------- Shop Pagination (callback) ----------
def send_shop(chat_id, page=0, filter_site=None, filter_bin=None):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    per_page = 5
    params = []
    q = "SELECT id, site, bin, balance, price FROM cards WHERE available=1"

    if filter_site:
        q += " AND LOWER(site)=LOWER(?)"
        params.append(filter_site)
    if filter_bin:
        q += " AND bin LIKE ?"
        params.append(f"{filter_bin}%")

    q += " LIMIT ? OFFSET ?"
    params.extend([per_page, page * per_page])
    cursor.execute(q, params)
    rows = cursor.fetchall()

    # Count total
    q_count = "SELECT COUNT(*) FROM cards WHERE available=1"
    params_count = []
    if filter_site:
        q_count += " AND LOWER(site)=LOWER(?)"
        params_count.append(filter_site)
    if filter_bin:
        q_count += " AND bin LIKE ?"
        params_count.append(f"{filter_bin}%")

    cursor.execute(q_count, params_count)
    total = cursor.fetchone()[0]

    conn.close()

    if not rows:
        bot.send_message(chat_id, "❌ No cards found.")
        return

    # Send each card separately with Buy button
    for i, (card_id, site, bin_val, balance, price) in enumerate(rows, start=1+page*per_page):
        text = (
            f"#{i} | <b>{site}</b>\n"
            f"BIN: <code>{bin_val or 'N/A'}</code>\n"
            f"Balance: ${balance}\n"
            f"Price: ${price}\n"
            f"ID: <code>{card_id}</code>"
        )

        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🛒 Buy", callback_data=f"buy_{card_id}"))

        bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")

    # Pagination buttons
    kb_nav = types.InlineKeyboardMarkup()
    if page > 0:
        kb_nav.add(types.InlineKeyboardButton("⬅️ Prev", callback_data=f"shop_page_{page-1}_{filter_site or ''}_{filter_bin or ''}"))
    if (page+1) * per_page < total:
        kb_nav.add(types.InlineKeyboardButton("➡️ Next", callback_data=f"shop_page_{page+1}_{filter_site or ''}_{filter_bin or ''}"))

    if kb_nav.keyboard:
        bot.send_message(chat_id, "🔄 Navigate pages:", reply_markup=kb_nav)


    # Fetch paginated rows (only required columns)
    q = """
        SELECT id, bin, card_balance, price
        FROM cards
        WHERE available=1
    """
    if filter_site:
        q += " AND LOWER(site)=LOWER(?)"
    if filter_bin:
        q += " AND bin LIKE ?"
    q += " ORDER BY id DESC LIMIT ? OFFSET ?"

    cursor.execute(q, params + [per_page, offset])
    rows = cursor.fetchall()

    text = f"📄 Page {page+1}/{max(1, -(-total // per_page))} | Updated: {datetime.utcnow().strftime('%H:%M:%S')}\n"
    kb = types.InlineKeyboardMarkup()

    for i, (card_id, bin_val, balance, price) in enumerate(rows, start=1 + page * per_page):
        text += f"\n#{i} | {bin_val}\n💵 Balance: ${balance}\n💲 Price: ${price}\n"
        kb.add(types.InlineKeyboardButton(f"🛒 Buy #{i}", callback_data=f"buy_{card_id}"))

    # Navigation
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ Prev", callback_data=f"shop_page_{page-1}"))
    if (page+1) * per_page < total:
        nav.append(types.InlineKeyboardButton("➡️ Next", callback_data=f"shop_page_{page+1}"))
    if nav:
        kb.row(*nav)

    # Other buttons
    kb.row(types.InlineKeyboardButton("🏠 Main Menu", callback_data="back_to_main"))
    kb.row(types.InlineKeyboardButton("🔄 Refresh", callback_data=f"shop_page_{page}"))

    conn.close()

    bot.send_message(chat_id, text, reply_markup=kb)

    # --- Build message text ---
    text = f"🧾 Page {page+1}/{math.ceil(total/per_page) or 1} | Updated: {datetime.utcnow().strftime('%H:%M:%S')}\n\n"
    for i, (card_id, bin_val, balance, price) in enumerate(rows, start=1+page*per_page):
        text += f"{i}. {bin_val}xx ${balance}\n"

    # --- Build keyboard ---
    kb_nav = types.InlineKeyboardMarkup()

    # Pagination buttons
    nav_row = []
    if page > 0:
        nav_row.append(types.InlineKeyboardButton("⏮ First", callback_data="shop_page_0__"))
        nav_row.append(types.InlineKeyboardButton("⬅️ Back", callback_data=f"shop_page_{page-1}_{filter_site or ''}_{filter_bin or ''}"))
    if (page+1) * per_page < total:
        nav_row.append(types.InlineKeyboardButton("Next ➡️", callback_data=f"shop_page_{page+1}_{filter_site or ''}_{filter_bin or ''}"))
        last_page = math.ceil(total/per_page) - 1
        nav_row.append(types.InlineKeyboardButton("⏭ Last", callback_data=f"shop_page_{last_page}_{filter_site or ''}_{filter_bin or ''}"))
    if nav_row:
        kb_nav.row(*nav_row)

    # Footer row
    kb_nav.row(
        types.InlineKeyboardButton("🏠 Main Menu", callback_data="main_menu"),
        types.InlineKeyboardButton("🔄 Refresh", callback_data=f"shop_refresh_{page}_{filter_site or ''}_{filter_bin or ''}")
    )

    bot.send_message(chat_id, text, reply_markup=kb_nav)



@bot.callback_query_handler(func=lambda c: c.data == "filter_bin")
def cb_filter_bin(call: types.CallbackQuery):
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, "Enter BIN (first 4-6 digits) to filter:")
    bot.register_next_step_handler(msg, process_filter_bin)

def process_filter_bin(message):
    bin_input = re.sub(r"\D", "", message.text.strip())
    if not bin_input:
        bot.send_message(message.chat.id, "Invalid BIN. Returning to shop.", reply_markup=main_menu_keyboard(message.from_user.id))
        return
    SHOP_STATE[message.chat.id] = {"site": None, "bin": bin_input, "page": 0}
    send_shop_page(message.chat.id, message.from_user.id, 0, None, bin_input)

@bot.callback_query_handler(func=lambda c: c.data == "filter_site")
def cb_filter_site(call: types.CallbackQuery):
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, "Enter site name to filter (exact site name):")
    bot.register_next_step_handler(msg, process_filter_site)

def process_filter_site(message):
    site = message.text.strip()
    if not site:
        bot.send_message(message.chat.id, "Invalid site. Returning to shop.", reply_markup=main_menu_keyboard(message.from_user.id))
        return
    SHOP_STATE[message.chat.id] = {"site": site, "bin": None, "page": 0}
    send_shop_page(message.chat.id, message.from_user.id, 0, site, None)

@bot.callback_query_handler(func=lambda c: c.data and (c.data.startswith("info_") or c.data.startswith("buy_")))
def cb_card_info_or_buy(call: types.CallbackQuery):
    data = call.data
    if data.startswith("info_"):
        cid = int(data.split("_",1)[1])
        card = fetch_card_full(cid)
        if not card:
            bot.answer_callback_query(call.id, "Card not found")
            return
        _, site, bin6, number, exp, cvv, card_balance, price, available = card
        text = f"Site: {site}\nBIN: {bin6}\nBalance: {card_balance}\nPrice: ${price:.2f}\nStatus: {'Available' if available else 'Sold'}"
        bot.send_message(call.message.chat.id, text)
        bot.answer_callback_query(call.id)
        return
    # buy
    cid = int(data.split("_",1)[1])
    card = fetch_card_full(cid)
    if not card:
        bot.answer_callback_query(call.id, "Card not found")
        return
    _, site, bin6, number, exp, cvv, card_balance, price, available = card
    if not available:
        bot.answer_callback_query(call.id, "Card no longer available")
        return
    user_id = call.from_user.id
    row = get_user_row(user_id)
    balance = row["balance"]
    price_dec = Decimal(str(price))
    if balance < price_dec:
        bot.answer_callback_query(call.id, "Insufficient balance")
        return
    # deduct and mark sold
    new_bal = (balance - price_dec).quantize(Decimal("0.01"))
    cursor.execute("UPDATE users SET balance=? WHERE user_id=?", (float(new_bal), user_id))
    mark_card_sold(cid, user_id)
    # send card details privately
    full_card_text = f"✅ Purchase successful!\n\nSite: {site}\nCard: <code>{number}</code>\nExp: {exp}\nCVV: {cvv}\nBalance: {card_balance}\nPrice: ${price_dec:.2f}"
    try:
        bot.send_message(user_id, full_card_text, parse_mode="HTML")
    except Exception as e:
        logger.exception("failed to send user card details: %s", e)
    # notify admin about purchase
    for admin in ADMIN_IDS:
        try:
            bot.send_message(admin, f"🛒 Card purchased\nUser: {call.from_user.first_name} (@{call.from_user.username})\nID: {user_id}\nCard ID: {cid} Site: {site} Price: ${price_dec:.2f}")
        except Exception:
            pass
    bot.answer_callback_query(call.id, "Purchase complete. Check your DM for card details.")

@bot.callback_query_handler(func=lambda c: c.data == "menu_back")
def cb_menu_back(call: types.CallbackQuery):
    bot.delete_message(call.message.chat.id, call.message.message_id)
    kb = main_menu_keyboard(call.from_user.id)
    bot.send_message(call.message.chat.id, "Back to menu", reply_markup=kb)
    bot.answer_callback_query(call.id)
# --- Handle Buy Button ---
@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("buy_"))
def handle_buy(call):
    card_id = int(call.data.split("_")[1])

    cursor.execute("SELECT site, card_balance, price, status FROM cards WHERE id=?", (card_id,))
    row = cursor.fetchone()
    if not row:
        bot.answer_callback_query(call.id, "❌ Card not found")
        return

    site, balance, price, status = row
    user_id = call.from_user.id

    # check user balance
    cursor.execute("SELECT balance FROM users WHERE id=?", (user_id,))
    u = cursor.fetchone()
    if not u or u[0] < price:
        bot.answer_callback_query(call.id, "❌ Not enough balance")
        return

    # deduct balance & mark card sold
    cursor.execute("UPDATE users SET balance = balance - ? WHERE id=?", (price, user_id))
    cursor.execute("UPDATE cards SET available=0, status='sold' WHERE id=?", (card_id,))
    cursor.execute(
        "INSERT INTO orders (user_id, card_id, price, created_at) VALUES (?, ?, ?, ?)",
        (user_id, card_id, price, datetime.utcnow().isoformat())
    )
    conn.commit()

    bot.answer_callback_query(call.id, "✅ Purchase successful!")
    bot.send_message(
        call.message.chat.id,
        f"✅ You bought {site} card\nBalance: {balance}\nPrice: ${price}\n\nCheck your orders in /orders."
    )

# ---------- Profile and Orders ----------
@bot.message_handler(func=lambda m: m.text == "👤 Profile")
def profile_handler(m):
    user_id = m.from_user.id
    ensure_user(user_id)
    row = get_user_row(user_id)
    referrals_count = row["referrals_count"]
    balance = row["balance"]
    recent = get_orders_for_user(user_id)[:10]
    if recent:
        lines = [f"{i+1}. {o['item']} — ${o['price']:.2f} — {o['date']}" for i, o in enumerate(recent)]
        orders_text = "\n".join(lines)
    else:
        orders_text = "No purchases yet."
    text = f"👤 Profile\n\n💳 Balance: ${balance:.2f}\n👥 Referrals: {referrals_count}\n\n🛒 Recent Purchases:\n{orders_text}"
    kb = types.InlineKeyboardMarkup()
    if len(get_orders_for_user(user_id)) > 10:
        kb.add(types.InlineKeyboardButton("➡️ View Orders", callback_data="orders_page_0"))
    kb.add(types.InlineKeyboardButton("🔙 Back", callback_data="menu_back"))
    bot.send_message(m.chat.id, text, reply_markup=kb)

@bot.message_handler(func=lambda m: m.text == "📦 Orders")
def orders_handler(m):
    send_orders_page(m.chat.id, m.from_user.id, 0)

def send_orders_page(chat_id, user_id, page):
    per_page = 10
    orders = get_orders_for_user(user_id)
    start = page * per_page
    end = start + per_page
    page_orders = orders[start:end]
    if not page_orders:
        bot.send_message(chat_id, "📦 You have no past orders.", reply_markup=main_menu_keyboard(user_id))
        return
    lines = []
    for i, o in enumerate(page_orders, start=start+1):
        lines.append(f"{i}. {o['item']} — ${o['price']:.2f} — {o['date']}")
    text = "📦 Your Orders:\n\n" + "\n".join(lines)
    kb = types.InlineKeyboardMarkup()
    if start > 0:
        kb.add(types.InlineKeyboardButton("⬅️ Prev", callback_data=f"orders_page_{page-1}"))
    if end < len(orders):
        kb.add(types.InlineKeyboardButton("Next ➡️", callback_data=f"orders_page_{page+1}"))
    kb.add(types.InlineKeyboardButton("🔙 Back", callback_data="menu_back"))
    bot.send_message(chat_id, text, reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("orders_page_"))
def cb_orders_page(call: types.CallbackQuery):
    try:
        page = int(call.data.split("_")[-1])
    except:
        page = 0
    bot.delete_message(call.message.chat.id, call.message.message_id)
    send_orders_page(call.message.chat.id, call.from_user.id, page)

# ---------- Deposit flow (works for both button + inline) ----------
@bot.message_handler(func=lambda m: m.text == "💰 Deposit")
def deposit_start(m_or_call):
    # Works for both normal message and inline callback
    if hasattr(m_or_call, "data"):  # it's a callback query
        chat_id = m_or_call.message.chat.id
        user = m_or_call.from_user
    else:  # it's a message
        chat_id = m_or_call.chat.id
        user = m_or_call.from_user

    # Ask for USD amount
    bot.send_message(
        chat_id,
        "💵 Enter the USD amount you want to deposit (example: 20.00):"
    )
    DEPOSIT_STATE[chat_id] = {"step": "await_amount", "user_id": user.id}


@bot.message_handler(func=lambda m: m.chat.id in DEPOSIT_STATE and DEPOSIT_STATE[m.chat.id].get("step") == "await_amount")
def process_deposit_amount(message):
    try:
        amt = Decimal(str(message.text.strip()))
    except Exception:
        bot.send_message(message.chat.id, "❌ Invalid amount. Please send a numeric USD amount.")
        DEPOSIT_STATE.pop(message.chat.id, None)
        return

    if amt <= 0:
        bot.send_message(message.chat.id, "❌ Amount must be greater than 0.")
        DEPOSIT_STATE.pop(message.chat.id, None)
        return

    # Save amount and move to next step
    DEPOSIT_STATE[message.chat.id] = {"step": "await_crypto", "amount": float(amt), "user_id": message.from_user.id}

    kb = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    kb.row("BTC", "LTC", "SOL")
    kb.row("❌ Cancel")

    bot.send_message(message.chat.id, "Select the crypto you'll use to send funds:", reply_markup=kb)


@bot.message_handler(func=lambda m: m.chat.id in DEPOSIT_STATE and DEPOSIT_STATE[m.chat.id].get("step") == "await_crypto")
def process_deposit_crypto(message):
    choice = message.text.strip().upper()
    if choice not in ["BTC", "LTC", "SOL"]:
        bot.send_message(message.chat.id, "❌ Invalid choice. Please select BTC, LTC, or SOL.")
        return

    state = DEPOSIT_STATE.pop(message.chat.id)
    usd_amount = state["amount"]

    # TODO: Replace with your actual wallet addresses
    addresses = {
        "BTC": "bc1q47834v9tthl748c2sw6335ps7myzqse5shdw9l",
        "LTC": "Lhh67kxTjf6Mn6Nn3z7MTnSrrVZ9TdWqn9",
        "SOL": "GYATwc4Kwfha9aRuu4bsgeL3Ye8jbtwGxnSsNM5433Tz"
    }

    address = addresses[choice]

    # Save deposit request in DB
    cursor.execute(
        "INSERT INTO deposits (user_id, usd_amount, coin, status) VALUES (?, ?, ?, ?)",
        (state["user_id"], usd_amount, choice, "pending")
    )
    conn.commit()
    dep_id = cursor.lastrowid

    # Show payment instructions
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("✅ I Paid", callback_data=f"paid_{dep_id}"))
    bot.send_message(
        message.chat.id,
        f"💰 Deposit Request Created!\n\n"
        f"Amount: ${usd_amount}\n"
        f"Coin: {choice}\n"
        f"Send to this address:\n`{address}`\n\n"
        f"After sending, click *I Paid*.",
        parse_mode="Markdown",
        reply_markup=kb
    )

# ---------- Handle "I Paid" Button ----------
@bot.callback_query_handler(func=lambda call: call.data.startswith("paid_"))
def handle_paid(call):
    deposit_id = int(call.data.split("_", 1)[1])

    # mark deposit as pending
    set_deposit(deposit_id, "pending")

    bot.answer_callback_query(call.id, "Deposit marked as pending ✅")
    bot.send_message(call.from_user.id, "⏳ Thank you! Your deposit is now pending review.")

    # notify admins with approve/deny buttons
    cursor.execute("SELECT user_id, usd_amount, coin FROM deposits WHERE id=?", (deposit_id,))
    row = cursor.fetchone()
    if not row:
        return
    user_id, usd_amount, coin = row

    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton("✅ Approve", callback_data=f"approve_deposit_{deposit_id}"),
        types.InlineKeyboardButton("❌ Deny", callback_data=f"reject_deposit_{deposit_id}")
    )

    for admin in ADMIN_IDS:
        try:
            bot.send_message(
                admin,
                f"📩 Deposit #{deposit_id}\n"
                f"User ID: {user_id}\n"
                f"Amount: ${usd_amount}\n"
                f"Crypto: {coin}",
                reply_markup=kb
            )
        except Exception:
            pass

# ---------- Admin approves/denies deposits ----------
@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("approve_deposit_"))
def approve_deposit(call):
    dep_id = int(call.data.split("_")[2])

    # get deposit
    cursor.execute("SELECT user_id, usd_amount, coin FROM deposits WHERE id=?", (dep_id,))
    row = cursor.fetchone()
    if not row:
        bot.answer_callback_query(call.id, "❌ Deposit not found")
        return

    user_id, usd_amount, coin = row

    # mark approved
    cursor.execute("UPDATE deposits SET status='approved' WHERE id=?", (dep_id,))
    conn.commit()

    # credit balance (assuming you have users table with balance)
    cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (usd_amount, user_id))
    conn.commit()

    bot.answer_callback_query(call.id, "✅ Deposit approved")
    bot.send_message(user_id, f"✅ Your deposit of ${usd_amount} in {coin} has been approved and added to your balance!")

    # optional: notify admin
    bot.send_message(call.message.chat.id, f"✅ Deposit #{dep_id} approved and credited.")


# ---------- Admin Panel: add card, view inventory ----------
@bot.message_handler(func=lambda m: m.text == "⚙️ Admin Panel")
def open_admin_panel(m):
    if m.from_user.id not in ADMIN_IDS:
        bot.send_message(m.chat.id, "❌ You are not authorized.")
        return

    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("➕ Add Card", "📩 Pending Deposits")
    kb.row("📊 Stats", "⬅️ Back")
    bot.send_message(m.chat.id, "⚙️ Admin Panel:", reply_markup=kb)


@bot.message_handler(func=lambda m: m.text == "📩 Pending Deposits")
def show_pending_deposits(message):
    if message.from_user.id not in ADMIN_IDS:
        bot.send_message(message.chat.id, "❌ You are not authorized.")
        return

    cursor.execute("SELECT id, user_id, usd_amount, coin FROM deposits WHERE status='pending'")
    rows = cursor.fetchall()

    if not rows:
        bot.send_message(message.chat.id, "✅ No pending deposits.")
        return

    for dep_id, user_id, usd_amount, coin in rows:
        kb = types.InlineKeyboardMarkup()
        kb.add(
            types.InlineKeyboardButton("✅ Approve", callback_data=f"approve_deposit_{dep_id}"),
            types.InlineKeyboardButton("❌ Deny", callback_data=f"reject_deposit_{dep_id}")
        )
        bot.send_message(
            message.chat.id,
            f"📩 Deposit #{dep_id}\nUser ID: {user_id}\nAmount: ${usd_amount}\nCoin: {coin}",
            reply_markup=kb
        )

@bot.message_handler(func=lambda m: m.from_user.id in ADMIN_STATE and ADMIN_STATE[m.from_user.id].get("step") == "await_site")
def admin_add_card_site(m):
    ADMIN_STATE[m.from_user.id]["site"] = m.text.strip()
    ADMIN_STATE[m.from_user.id]["step"] = "await_number"
    bot.send_message(m.chat.id, "Enter card data in this format:\n<number> | <MM/YY> | <CVV>\nExample: 4111 1111 1111 1111 | 12/25 | 123")

@bot.message_handler(func=lambda m: m.from_user.id in ADMIN_STATE and ADMIN_STATE[m.from_user.id].get("step") == "await_number")
def admin_add_card_number(m):
    ADMIN_STATE[m.from_user.id]["number"] = m.text.strip()
    ADMIN_STATE[m.from_user.id]["step"] = "await_card_balance"
    bot.send_message(m.chat.id, "Enter card balance (e.g. $200 or 200):")

@bot.message_handler(func=lambda m: m.from_user.id in ADMIN_STATE and ADMIN_STATE[m.from_user.id].get("step") == "await_card_balance")
def admin_add_card_balance(m):
    ADMIN_STATE[m.from_user.id]["card_balance"] = m.text.strip()
    ADMIN_STATE[m.from_user.id]["step"] = "await_price"
    bot.send_message(m.chat.id, "Enter sale price (USD) for this card (e.g. 50):")

@bot.message_handler(func=lambda m: m.from_user.id in ADMIN_STATE and ADMIN_STATE[m.from_user.id].get("step") == "await_price")
def admin_add_card_price(m):
    try:
        price = float(re.sub(r"[^0-9.]", "", m.text.strip()))
    except:
        bot.send_message(m.chat.id, "Invalid price. Canceling.")
        ADMIN_STATE.pop(m.from_user.id, None)
        return

    # Save the price into state
    ADMIN_STATE[m.from_user.id]["price"] = price
    bot.send_message(m.chat.id, f"Price set to ${price:.2f}. Please confirm.")
    

# new handler for confirm_card
@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_card"))
@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_card"))
def confirm_card_handler(call):
    data = ADMIN_STATE.get(call.from_user.id, {})
    site = data.get("site")
    number_raw = data.get("number")

    try:
        parts = [p.strip() for p in number_raw.split("|")]
        number = parts[0]
        exp = parts[1] if len(parts) > 1 else ""
        cvv = parts[2] if len(parts) > 2 else ""
    except Exception:
        number = number_raw
        exp = ""
        cvv = ""

    card_balance = data.get("card_balance", "")
    price = data.get("price", 0)

    # Insert card into DB
    card_id = insert_card(site, number, exp, cvv, card_balance, price)

    # Clean number and extract BIN
    clean_number = re.sub(r"\D", "", number)
    bin_number = clean_number[:6] if len(clean_number) >= 6 else clean_number

       

# ---------- Support, Referrals, Stock Updates ----------
@bot.message_handler(func=lambda m: m.text == "🛟 Support")
def support_handler(m):
    if SUPPORT_USERNAME:
        bot.send_message(m.chat.id, f"🛟 Support: https://t.me/{SUPPORT_USERNAME}")
    else:
        bot.send_message(m.chat.id, "Support not configured.")

@bot.message_handler(func=lambda m: m.text == "👥 Referrals")
def referrals_handler(m):
    ensure_user(m.from_user.id)
    row = get_user_row(m.from_user.id)
    referrals_count = row["referrals_count"]
    bot_info = bot.get_me()
    bot_username = bot_info.username or ""
    link = f"https://t.me/{bot_username}?start={m.from_user.id}"
    bot.send_message(m.chat.id, f"👥 Invite friends and earn $1 per referral!\n\nYour referrals: {referrals_count}\nYour link: {link}")

@bot.message_handler(func=lambda m: m.text == "📢 Stock Updates")
def stock_updates_handler(m):
    if POST_CHANNEL:
        bot.send_message(m.chat.id, f"📢 Stock updates: https://t.me/{POST_CHANNEL.lstrip('@')}")
    else:
        bot.send_message(m.chat.id, "Stock updates channel not configured.")

# ---------- Safe polling ----------

@bot.message_handler(func=lambda m: m.text == "📥 Deposits")
def admin_view_deposits(m):
    if m.from_user.id not in ADMIN_IDS:
        return

    cursor.execute("SELECT id, user_id, amount, crypto, status, created_at FROM deposits ORDER BY created_at DESC LIMIT 20")
    rows = cursor.fetchall()

    if not rows:
        bot.send_message(m.chat.id, "📥 No deposit requests found.")
        return

    text_lines = []
    for dep_id, user_id, amount, crypto, status, created_at in rows:
        text_lines.append(
            f"🆔 {dep_id} | 👤 {user_id} | 💵 {amount} {crypto} | 📌 {status} | 🕒 {created_at}"
        )

    bot.send_message(m.chat.id, "📥 Latest Deposits:\n\n" + "\n".join(text_lines))


@bot.message_handler(func=lambda m: m.text == "⬅️ Back")
def admin_back_to_main(m):
    try:
        cmd_start(m)
    except Exception:
        bot.send_message(m.chat.id, "/start")

@bot.message_handler(func=lambda m: m.text == "⏳ Pending Deposits")
def admin_pending_deposits(m):
    if m.from_user.id not in ADMIN_IDS:
        return
    try:
        cursor.execute("SELECT id, user_id, amount, crypto, created_at FROM deposits WHERE status = 'pending' ORDER BY created_at ASC")
        rows = cursor.fetchall()
    except Exception:
        bot.send_message(m.chat.id, "❌ Failed to fetch deposits.")
        return

    if not rows:
        bot.send_message(m.chat.id, "✅ No pending deposits.")
        return

    for dep_id, user_id, amount, crypto, created_at in rows:
        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton("✅ Approve", callback_data=f"approve_deposit:{dep_id}"),
            types.InlineKeyboardButton("❌ Deny", callback_data=f"deny_deposit:{dep_id}")
        )
        bot.send_message(
            m.chat.id,
            f"🆔 {dep_id} | 👤 {user_id}\n💵 {amount} {crypto}\n🕒 {created_at}\nStatus: ⏳ Pending",
            reply_markup=markup
        )

@bot.callback_query_handler(func=lambda call: call.data.startswith("approve_deposit:") or call.data.startswith("deny_deposit:"))
def handle_deposit_action(call):
    try:
        action, dep_str = call.data.split(":")
        dep_id = int(dep_str)
    except Exception:
        bot.answer_callback_query(call.id, "Invalid action")
        return

    try:
        cursor.execute("SELECT user_id, amount, crypto FROM deposits WHERE id=? AND status='pending'", (dep_id,))
        deposit = cursor.fetchone()
    except Exception:
        bot.answer_callback_query(call.id, "Failed to fetch deposit")
        return

    if not deposit:
        bot.answer_callback_query(call.id, "❌ Deposit not found or already processed.")
        return

    user_id, amount, crypto = deposit

    if action == "approve_deposit":
        try:
            cursor.execute("UPDATE deposits SET status='approved' WHERE id=?", (dep_id,))
            cursor.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (amount, user_id))
            conn.commit()
        except Exception:
            bot.answer_callback_query(call.id, "Failed to approve (DB error)")
            return

        try:
            bot.send_message(user_id, f"✅ Your deposit #{dep_id} of {amount} {crypto} has been approved and your balance updated.")
        except Exception:
            pass

        try:
            bot.edit_message_text(f"✅ Deposit {dep_id} approved.", call.message.chat.id, call.message.message_id)
        except Exception:
            pass

        bot.answer_callback_query(call.id, "Deposit approved.")

    else:
        try:
            cursor.execute("UPDATE deposits SET status='denied' WHERE id=?", (dep_id,))
            conn.commit()
        except Exception:
            bot.answer_callback_query(call.id, "Failed to deny (DB error)")
            return

        try:
            bot.send_message(user_id, f"❌ Your deposit #{dep_id} of {amount} {crypto} has been denied. Please contact support if needed.")
        except Exception:
            pass

        try:
            bot.edit_message_text(f"❌ Deposit {dep_id} denied.", call.message.chat.id, call.message.message_id)
        except Exception:
            pass

        bot.answer_callback_query(call.id, "Deposit denied.")
        # ---------- Main Menu & Refresh (Reply Buttons) ----------
@bot.message_handler(func=lambda m: m.text in ["🏠 Main Menu", "🔄 Refresh"])
def back_to_main_menu(message):
    bot.send_message(
        message.chat.id,
        "🏠 Main Menu",
        reply_markup=main_menu_keyboard(message.from_user.id)
    )

# ---------- Inline Back to Main Menu ----------
@bot.callback_query_handler(func=lambda c: c.data == "back_to_main")
def inline_back_to_main(call):
    bot.edit_message_text(
        "🏠 Main Menu",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=main_menu_keyboard(call.from_user.id)
    )

if __name__ == "__main__":
    logger.info("Bot starting...")
    try:
        bot.infinity_polling(timeout=60, long_polling_timeout=60)
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
    except Exception:
        logger.exception("Bot crashed")