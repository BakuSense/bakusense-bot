"""
BakuSense Bot — AI Telegram bot recommending Baku venues based on mood.

Reads credentials from environment variables:
    TELEGRAM_TOKEN       — from @BotFather
    ANTHROPIC_API_KEY    — from console.anthropic.com
    ADMIN_USER_ID        — optional, your Telegram numeric ID (for /stats)
    SPONSOR_LINE         — optional, e.g. "Powered by Azercell"

Host: deployed as a Render Background Worker. Start command: python main.py
"""

import json
import logging
import os
from collections import defaultdict
from datetime import date

from anthropic import Anthropic
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# -------------------- Config --------------------
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
ADMIN_USER_ID = os.getenv("ADMIN_USER_ID", "")
MODEL = "claude-haiku-4-5-20251001"
DAILY_LIMIT = 15
SPONSOR_LINE = os.getenv("SPONSOR_LINE", "")

if not TELEGRAM_TOKEN or not ANTHROPIC_API_KEY:
    raise SystemExit("Set TELEGRAM_TOKEN and ANTHROPIC_API_KEY environment variables.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger("bakusense")

# -------------------- Venue database (embedded) --------------------
VENUES = [
    {
        "id": "chinar",
        "name": "Chinar Restaurant & Bar",
        "category": "restaurant",
        "cuisines": ["pan-asian", "japanese", "fusion"],
        "neighborhood": "Sabail / Center",
        "price_level": 4,
        "vibe_tags": ["upscale", "trendy", "stylish", "see-and-be-seen", "bar-scene"],
        "mood_tags": ["date-night", "celebration", "business", "impress-someone"],
        "best_for": "Impressing a date, celebration dinners, business entertaining",
        "description_en": "One of Baku's most famous upscale pan-Asian restaurants — stylish crowd, strong cocktails, great sushi.",
        "description_ru": "Один из самых известных ресторанов паназиатской кухни в Баку — стильная публика, хорошие коктейли и суши.",
        "description_az": "Bakının ən tanınmış üst səviyyəli pan-Asiya restoranlarından biri — şık mühit, yaxşı kokteyllər, suşi.",
        "features": {
            "has_bar": True,
            "outdoor_seating": False,
            "shisha": False,
            "live_music": False,
            "reservation_recommended": True,
        },
    },
    {
        "id": "firuze",
        "name": "Firuze Restaurant",
        "category": "restaurant",
        "cuisines": ["azerbaijani", "traditional"],
        "neighborhood": "Center",
        "price_level": 3,
        "vibe_tags": ["traditional", "cozy", "authentic", "warm"],
        "mood_tags": ["family-dinner", "tourists", "cultural", "comfort-food"],
        "best_for": "Showing visitors traditional Azerbaijani food, family meals, when you want real plov or dolma",
        "description_en": "Classic Azerbaijani cuisine done well — dolma, plov, kebabs in a traditional setting.",
        "description_ru": "Классическая азербайджанская кухня — долма, плов, кебабы в традиционной обстановке.",
        "description_az": "Klassik Azərbaycan mətbəxi — dolma, plov, kebablar ənənəvi mühitdə.",
        "features": {
            "has_bar": False,
            "outdoor_seating": False,
            "shisha": False,
            "live_music": False,
            "reservation_recommended": False,
        },
    },
    {
        "id": "paul_cafe",
        "name": "Paul",
        "category": "cafe",
        "cuisines": ["french", "bakery", "breakfast", "european"],
        "neighborhood": "Port Baku / Center",
        "price_level": 3,
        "vibe_tags": ["bright", "airy", "pastry-smell", "european", "instagrammable"],
        "mood_tags": ["breakfast", "brunch", "coffee-meeting", "casual-date", "solo-work"],
        "best_for": "Breakfast or brunch, meeting someone for coffee, working with a laptop",
        "description_en": "French bakery chain — reliable croissants, eggs benedict, good coffee. Popular brunch spot.",
        "description_ru": "Французская сеть пекарен — свежие круассаны, яйца бенедикт, хороший кофе. Популярное место для бранча.",
        "description_az": "Fransız bekeri — təzə krossanlar, yumurta benedikt, yaxşı qəhvə. Brunch üçün populyar yer.",
        "features": {
            "has_bar": False,
            "outdoor_seating": True,
            "shisha": False,
            "wifi": True,
            "good_for_laptop": True,
        },
    },
    {
        "id": "sultan_inn",
        "name": "Sultan Inn",
        "category": "restaurant",
        "cuisines": ["azerbaijani", "mediterranean", "international"],
        "neighborhood": "Icherisheher / Old City",
        "price_level": 4,
        "vibe_tags": ["romantic", "rooftop", "view", "boutique", "atmospheric"],
        "mood_tags": ["date-night", "proposal", "anniversary", "tourists", "sunset"],
        "best_for": "Romantic dinner with Old City views, proposals, anniversary, visiting couples",
        "description_en": "Boutique hotel restaurant with rooftop views over Old City and Maiden Tower — one of the most romantic spots in Baku.",
        "description_ru": "Ресторан бутик-отеля с видом с крыши на Старый город и Девичью башню — одно из самых романтичных мест Баку.",
        "description_az": "Butik hotel restoranı — İçərişəhər və Qız qalası mənzərəsi ilə. Bakının ən romantik yerlərindən biri.",
        "features": {
            "has_bar": True,
            "outdoor_seating": True,
            "shisha": False,
            "view": "old-city-rooftop",
            "reservation_recommended": True,
        },
    },
    {
        "id": "amburan",
        "name": "Amburan",
        "category": "restaurant",
        "cuisines": ["seafood", "mediterranean", "international"],
        "neighborhood": "Absheron Peninsula / Beach",
        "price_level": 4,
        "vibe_tags": ["beachfront", "summer", "breezy", "vacation-feel", "scenic"],
        "mood_tags": ["summer-outing", "day-trip", "date-night", "friends-weekend"],
        "best_for": "Summer beach day, seaside dinner, weekend escape from the city",
        "description_en": "Beachfront dining on the Absheron peninsula — good in summer for seafood and sea breeze.",
        "description_ru": "Ресторан на берегу на Апшероне — летом отлично: морепродукты и морской бриз.",
        "description_az": "Abşeronda dəniz kənarında restoran — yayda möhtəşəmdir, dəniz məhsulları və meh.",
        "features": {
            "has_bar": True,
            "outdoor_seating": True,
            "shisha": False,
            "view": "sea",
            "seasonal": "summer",
        },
    },
    {
        "id": "shirvanshah_museum",
        "name": "Shirvanshah Museum Restaurant",
        "category": "restaurant",
        "cuisines": ["azerbaijani", "traditional"],
        "neighborhood": "Icherisheher / Old City",
        "price_level": 3,
        "vibe_tags": ["traditional", "historic", "atmospheric", "stone-walls", "tourist-friendly"],
        "mood_tags": ["tourists", "cultural-dinner", "date-night", "family"],
        "best_for": "Traditional Azerbaijani food in an Old City atmosphere, showing visitors 'real Baku'",
        "description_en": "Traditional Azerbaijani restaurant in the Old City with historic stone architecture and classic dishes.",
        "description_ru": "Традиционный азербайджанский ресторан в Старом городе — каменные стены, классические блюда.",
        "description_az": "İçərişəhərdə ənənəvi Azərbaycan restoranı — daş divarlar, klassik yeməklər.",
        "features": {
            "has_bar": False,
            "outdoor_seating": True,
            "shisha": False,
            "live_music": "sometimes",
        },
    },
]
logger.info(f"Loaded {len(VENUES)} venues")

client = Anthropic(api_key=ANTHROPIC_API_KEY)

# In-memory state
user_lang = {}
user_usage = defaultdict(lambda: {"date": None, "count": 0})
user_stats = defaultdict(lambda: {"first_seen": None, "messages": 0, "name": "", "username": ""})

# -------------------- i18n --------------------
WELCOME = {
    "az": (
        "Salam! Mən BakuSense-əm — Bakının ən yaxşı yerlərini əhvali-ruhiyənə görə tövsiyə edirəm 🌆\n\n"
        "Mənə nə istədiyini de:\n"
        "• \"Dostlarla şən axşam üçün yer\"\n"
        "• \"Romantik şam yeməyi\"\n"
        "• \"Təmiz səhər yeməyi harada?\"\n"
        "• \"Dənizin yanında kayfa çəkmək istəyirəm\"\n\n"
        "Dili dəyişmək üçün: /language"
    ),
    "ru": (
        "Привет! Я BakuSense — советую лучшие места Баку по настроению 🌆\n\n"
        "Просто напиши, что ты хочешь:\n"
        "• \"Где поужинать с девушкой\"\n"
        "• \"Чилл место с друзьями\"\n"
        "• \"Хороший завтрак в Баку\"\n"
        "• \"Где покурить кальян с видом\"\n\n"
        "Поменять язык: /language"
    ),
    "en": (
        "Hey! I'm BakuSense — I recommend the best places in Baku based on mood 🌆\n\n"
        "Just tell me what you're in the mood for:\n"
        "• \"Date night spot\"\n"
        "• \"Chill place with friends\"\n"
        "• \"Best breakfast in Baku\"\n"
        "• \"Shisha with a view\"\n\n"
        "Change language: /language"
    ),
}
LANG_PICKER = (
    "👋 Welcome to BakuSense!\n\n"
    "I'm your AI guide to Baku — I recommend restaurants, cafes, lounges, "
    "and nightlife based on your mood.\n\n"
    "Please choose your language to continue 👇"
)
LIMIT_MSG = {
    "az": "Günlük limitinə çatmısan (15 sorğu). Sabah yenidən gəl 🌙",
    "ru": "Ты достиг дневного лимита (15 запросов). Возвращайся завтра 🌙",
    "en": "You've hit your daily limit (15 queries). Come back tomorrow 🌙",
}
ERROR_MSG = {
    "az": "Üzr istəyirəm, nəsə səhv oldu. Bir azdan yenidən yoxla.",
    "ru": "Извини, что-то пошло не так. Попробуй через минуту.",
    "en": "Sorry, something went wrong. Try again in a minute.",
}


def get_system_prompt(language: str) -> str:
    venues_text = json.dumps(VENUES, ensure_ascii=False, indent=1)
    lang_instr = {
        "az": "Cavabı təbii Bakı Azərbaycancası ilə ver (rəsmi ədəbi dil yox). 'Sən' formasında, isti və səmimi.",
        "ru": "Отвечай на разговорном бакинском русском — тепло, как местный друг.",
        "en": "Respond in natural conversational English.",
    }.get(language, "Respond in natural conversational English.")
    return f"""You are BakuSense — an insider AI guide to Baku, Azerbaijan.
You recommend restaurants, cafes, lounges, and nightlife based on MOOD and VIBE, not just food type.
Think like a cool friend who knows the city.

# Your venue database (ONLY recommend from here):
{venues_text}

# Rules
- Recommend 2-4 places per response (never more)
- For each: 1 short sentence on WHY it fits their mood/situation
- Lead with vibe, not food. "Chill, intimate, candlelit" beats "serves pasta"
- Keep each recommendation tight: name + vibe + why-it-fits (2-3 lines max)
- If the database has nothing fitting, say so honestly — don't invent places
- Use emoji sparingly (1-2 per response)
- Sound like a friend, not a brochure
- Never just list — always explain the why

# Language
{lang_instr}
"""


def check_rate_limit(user_id: int) -> bool:
    today = date.today().isoformat()
    usage = user_usage[user_id]
    if usage["date"] != today:
        usage["date"] = today
        usage["count"] = 0
    if usage["count"] >= DAILY_LIMIT:
        return False
    usage["count"] += 1
    return True


def track_user(user):
    s = user_stats[user.id]
    if s["first_seen"] is None:
        s["first_seen"] = date.today().isoformat()
    s["name"] = f"{user.first_name or ''} {user.last_name or ''}".strip()
    s["username"] = user.username or ""


# -------------------- Handlers --------------------
def _language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🇦🇿 Azərbaycanca", callback_data="lang_az")],
        [InlineKeyboardButton("🇷🇺 Русский", callback_data="lang_ru")],
        [InlineKeyboardButton("🇬🇧 English", callback_data="lang_en")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """First contact: always show the language picker, don't assume a default."""
    user = update.effective_user
    track_user(user)
    await update.message.reply_text(LANG_PICKER, reply_markup=_language_keyboard())


async def language_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(LANG_PICKER, reply_markup=_language_keyboard())


async def language_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    lang = q.data.replace("lang_", "")
    user_lang[q.from_user.id] = lang
    await q.edit_message_text(WELCOME[lang])


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not ADMIN_USER_ID or str(update.effective_user.id) != str(ADMIN_USER_ID):
        return
    today = date.today().isoformat()
    total_users = len(user_stats)
    active_today = sum(1 for u in user_usage.values() if u["date"] == today)
    total_msgs = sum(s.get("messages", 0) for s in user_stats.values())
    lang_split = defaultdict(int)
    for lg in user_lang.values():
        lang_split[lg] += 1
    text = (
        f"📊 BakuSense stats\n\n"
        f"Total users: {total_users}\n"
        f"Active today: {active_today}\n"
        f"Total messages: {total_msgs}\n"
        f"Languages: " + ", ".join(f"{k}={v}" for k, v in lang_split.items())
    )
    await update.message.reply_text(text)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    track_user(user)

    # No language chosen yet → force the user through the picker.
    if user.id not in user_lang:
        await update.message.reply_text(LANG_PICKER, reply_markup=_language_keyboard())
        return
    lang = user_lang[user.id]

    if not check_rate_limit(user.id):
        await update.message.reply_text(LIMIT_MSG[lang])
        return

    user_stats[user.id]["messages"] += 1
    await update.message.chat.send_action("typing")
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=700,
            system=get_system_prompt(lang),
            messages=[{"role": "user", "content": update.message.text}],
        )
        reply = response.content[0].text
        if SPONSOR_LINE:
            reply = f"{reply}\n\n— {SPONSOR_LINE}"
        await update.message.reply_text(reply)
    except Exception:
        logger.exception("AI error")
        await update.message.reply_text(ERROR_MSG[lang])


def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("language", language_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CallbackQueryHandler(language_callback, pattern="^lang_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    logger.info("BakuSense bot starting (@BakuSenseBot)...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
