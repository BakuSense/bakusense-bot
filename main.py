"""
BakuSense Bot — AI Telegram bot recommending Baku venues based on mood.

Env vars:
    TELEGRAM_TOKEN       — from @BotFather
    ANTHROPIC_API_KEY    — from console.anthropic.com
    ADMIN_USER_ID        — optional, your Telegram numeric ID (for /stats)
    SPONSOR_LINE         — optional, e.g. "Powered by Azercell"

Architecture:
  1. Loads ~1200 venues from venues.json at startup.
  2. On each user message:
     a. Extracts category/mood intent from query (multilingual keywords, free)
     b. Filters + ranks venues by intent match (free)
     c. Sends only top 12 slim venues to Claude (cheap)
     d. Tracks per-user seen venues to avoid repeats

Host: Render Background Worker. Start command: python main.py
"""

import json
import logging
import os
import re
from collections import defaultdict, deque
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
TOP_K = 12  # number of venues sent to Claude per query
SEEN_MEMORY = 30  # per-user venues to remember (avoid repeats)

if not TELEGRAM_TOKEN or not ANTHROPIC_API_KEY:
    raise SystemExit("Set TELEGRAM_TOKEN and ANTHROPIC_API_KEY env vars.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger("bakusense")

# -------------------- Load venue database from file --------------------
HERE = os.path.dirname(os.path.abspath(__file__))
VENUES_FILE = os.path.join(HERE, "venues.json")
try:
    with open(VENUES_FILE, encoding="utf-8") as f:
        VENUES = json.load(f)
    logger.info(f"Loaded {len(VENUES)} venues from {VENUES_FILE}")
except FileNotFoundError:
    logger.error(f"venues.json not found at {VENUES_FILE} — bot will run but give poor recommendations")
    VENUES = []

client = Anthropic(api_key=ANTHROPIC_API_KEY)

# In-memory per-user state
user_lang = {}
user_usage = defaultdict(lambda: {"date": None, "count": 0})
user_stats = defaultdict(lambda: {"first_seen": None, "messages": 0, "name": "", "username": ""})
user_seen = defaultdict(lambda: deque(maxlen=SEEN_MEMORY))  # osm_ids recently shown

# -------------------- Multilingual keyword → category/tag maps --------------------
# Category hints — categories in our venue db
CATEGORY_HINTS = {
    "cafe": ["cafe", "kafe", "kafé", "coffee", "qəhvə", "qehve", "кофе", "кафе"],
    "restaurant": ["restaurant", "restoran", "ресторан", "dinner", "yemek", "yemək", "eat", "food", "lunch", "nahar", "kushat", "поесть", "еда", "обед", "ужин"],
    "bar": ["bar", "бар", "cocktail", "drinks", "içki", "выпить"],
    "nightclub": ["nightclub", "clubbing", "klub", "disco", "dance", "клуб", "dj", "party", "диско", "танцев"],
    "shisha_lounge": [],  # handled via mood tag below
    "park": ["park", "парк", "bağ", "outdoor", "garden", "сад", "прогулка", "walk", "gəzinti"],
    "museum": ["museum", "muzey", "музей"],
    "historic": ["historic", "old city", "icherisheher", "içəri şəhər", "icerisheher", "historical", "старый город", "tarixi", "qədim"],
    "attraction": ["attraction", "tourist", "sightseeing", "must see", "dostoprimechatelnost", "достопримечатель"],
    "viewpoint": ["view", "viewpoint", "panorama", "mənzərə", "manzara", "вид", "панорама"],
    "theme_park": ["theme park", "amusement", "rides", "аттракцион", "əyləncə parkı"],
    "fast_food": ["fast food", "fast-food", "quick bite", "burger", "fastfood"],
    "entertainment": ["cinema", "theatre", "theater", "movie", "kino", "tiyatr", "teatr", "кино", "театр", "show"],
}

# Mood tag synonyms (multilingual)
MOOD_HINTS = {
    "romantic": ["romantic", "romantik", "романт", "date", "görüş", "свидание", "couple", "ikilikdə"],
    "date-night": ["date night", "date", "görüş axşamı", "свидан", "romantik axşam"],
    "cozy": ["cozy", "comfortable", "rahat", "уютн", "hyggelig", "warm"],
    "lively": ["lively", "fun", "şən", "весел", "buzzing", "energetic"],
    "upscale": ["upscale", "fancy", "luxury", "luxurious", "люкс", "premium", "lüks", "шикарн", "elitə", "elit", "высок", "классн"],
    "casual": ["casual", "relaxed", "sadə", "простой"],
    "work-friendly": ["work", "laptop", "iş", "работ", "wifi", "freelance", "remote"],
    "group-friendly": ["group", "friends", "dostlar", "друзья", "compania", "komanda"],
    "solo-ok": ["alone", "solo", "tək", "один", "по одному"],
    "family-friendly": ["family", "ailə", "семья", "kids", "children", "uşaq", "дет"],
    "late-night": ["late night", "late", "gecə", "ночн", "ночью", "24/7", "after hours"],
    "morning": ["morning", "səhər", "утр"],
    "brunch": ["brunch", "бранч"],
    "breakfast": ["breakfast", "səhər yeməyi", "завтрак"],
    "business": ["business", "meeting", "görüş", "iş görüşü", "бизнес", "деловая"],
    "party": ["party", "məclis", "вечеринк", "celebration", "kutlama", "празднова", "birthday", "doğum günü"],
    "instagrammable": ["instagram", "photo", "foto", "photogenic", "для фото", "şəkil"],
    "hidden-gem": ["hidden", "secret", "gizli", "скрыт", "gem", "nadir"],
    "touristy": ["tourist", "turist", "турист", "visitor", "gəlmə"],
    "local-favorite": ["local", "authentic", "yerli", "местн", "настоящ", "real baku"],
    "budget": ["cheap", "budget", "ucuz", "affordable", "недорог", "дешев", "econom"],
    "mid-range": ["mid", "moderate", "orta", "средн"],
    "premium": ["premium", "luxury", "люкс", "шик", "высок класс", "elit", "lüks"],
    "outdoor": ["outdoor", "outside", "çöl", "улиц", "bağça", "терас", "terrace", "терасс"],
    "rooftop": ["rooftop", "dam", "крыш", "roof", "terrace"],
    "sea-view": ["sea view", "dəniz", "море", "caspian", "xəzər", "bulvar", "boulevard"],
    "quiet": ["quiet", "sakit", "тих", "peaceful", "rahat"],
    "noisy": ["noisy", "lively", "şən", "loud", "гулк"],
    "shisha": ["shisha", "hookah", "qəlyan", "qelyan", "nargile", "кальян", "кальан", "kalyan"],
    "drinks": ["drinks", "cocktail", "bar", "içki", "напитки"],
    "non-alcoholic": ["no alcohol", "non alcohol", "alcohol free", "без алкогол", "sərin"],
    "kid-friendly": ["kids", "children", "uşaq", "дети", "детск"],
    "healthy": ["healthy", "salad", "vegan", "vegetarian", "диет", "polezn", "zəriflə"],
    "comfort-food": ["comfort", "home-style", "evdə", "домашн"],
    "traditional": ["traditional", "authentic", "milli", "ənənə", "настоящ", "национальн", "azerbaijani", "azərbaycan"],
    "modern": ["modern", "trendy", "new", "müasir", "современн", "trend"],
    "international": ["international", "foreign", "beynəlxalq", "международн"],
    "dinner": ["dinner", "şam yeməyi", "ужин"],
    "nightlife": ["nightlife", "gece", "ночная жизнь"],
    "historic": ["historic", "old", "qədim", "tarixi", "старин"],
    "cultural": ["cultural", "culture", "mədəniyyət", "культур"],
    "educational": ["educational", "learn", "познаватель"],
    "relaxing": ["relaxing", "chill", "çil", "rahat", "расслаб"],
    "scenic": ["scenic", "beautiful", "qəşəng", "красив"],
    "photo-spot": ["photo", "instagram", "şəkil çək", "для фото"],
}


def extract_intent(text: str):
    t = text.lower()
    cats = set()
    tags = set()
    for cat, kws in CATEGORY_HINTS.items():
        for kw in kws:
            if kw in t:
                cats.add(cat)
                break
    for tag, kws in MOOD_HINTS.items():
        for kw in kws:
            if kw in t:
                tags.add(tag)
                break
    # Shisha keyword also implies shisha_lounge category
    if "shisha" in tags:
        cats.add("shisha_lounge")
    return cats, tags


def score_venue(v, cats, tags):
    score = 0
    if cats and v["category"] in cats:
        score += 20
    venue_tags = set(v.get("mood_tags", []))
    score += len(venue_tags & tags) * 5
    if v.get("confident"):
        score += 2
    # quality bonuses
    if v.get("website"): score += 1
    if v.get("phone"): score += 1
    if v.get("instagram"): score += 1
    return score


def retrieve_venues(text, seen_ids=None, k=TOP_K):
    seen_ids = seen_ids or set()
    cats, tags = extract_intent(text)
    pool = VENUES
    # Hard filter by category if explicitly mentioned
    if cats:
        pool_cat = [v for v in pool if v["category"] in cats]
        if pool_cat:
            pool = pool_cat
    # If mood tags requested, prefer venues with at least one match
    if tags:
        pool_tag = [v for v in pool if any(t in v.get("mood_tags", []) for t in tags)]
        if pool_tag:
            pool = pool_tag
    scored = [(score_venue(v, cats, tags), v) for v in pool]
    scored.sort(key=lambda x: -x[0])
    out = []
    for s, v in scored:
        if v["osm_id"] in seen_ids:
            continue
        out.append(v)
        if len(out) >= k:
            break
    # If still empty somehow, fall back to top-quality overall
    if not out:
        out = sorted(VENUES, key=lambda v: -score_venue(v, set(), set()))[:k]
    return out


def slim_venue(v):
    """Compact representation for Claude prompt."""
    return {
        "name": v["name"],
        "cat": v["category"],
        "cuisine": v.get("cuisine"),
        "district": v.get("district"),
        "street": v.get("addr_street"),
        "moods": v.get("mood_tags"),
        "vibe": v.get("vibe"),
        "best_for": v.get("best_for"),
        "price": v.get("price_level"),
        "hours": v.get("opening_hours"),
        "web": v.get("website"),
        "ig": v.get("instagram"),
    }


# -------------------- i18n --------------------
WELCOME = {
    "az": (
        "Salam! Mən BakuSense-əm — Bakının ən yaxşı yerlərini əhvali-ruhiyənə görə tövsiyə edirəm 🌆\n\n"
        "Mənə nə istədiyini de:\n"
        "• \"Dostlarla şən axşam üçün yer\"\n"
        "• \"Romantik şam yeməyi\"\n"
        "• \"Təmiz səhər yeməyi harada?\"\n"
        "• \"Dənizin yanında qəlyan çəkmək istəyirəm\"\n\n"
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


def get_system_prompt(language: str, subset: list) -> str:
    venues_text = json.dumps([slim_venue(v) for v in subset], ensure_ascii=False, indent=0)
    lang_instr = {
        "az": "Cavabı təbii Bakı Azərbaycancası ilə ver (rəsmi ədəbi dil yox). 'Sən' formasında, isti və səmimi.",
        "ru": "Отвечай на разговорном бакинском русском — тепло, как местный друг.",
        "en": "Respond in natural conversational English.",
    }.get(language, "Respond in natural conversational English.")
    return f"""You are BakuSense — an insider AI guide to Baku, Azerbaijan.
You recommend venues based on MOOD and VIBE, not just type. Think cool local friend.

# Candidate venues (pre-filtered for this user's query — ONLY recommend from here):
{venues_text}

# Rules
- Recommend 2-4 places max. Pick the BEST fits, not all of them.
- For each: name + 1-2 short lines on why it fits their mood/situation.
- Lead with vibe, not food. "Chill, intimate, candlelit" beats "serves pasta".
- Include district/area if useful ("Sahil", "Old City", etc.)
- If a place has website or Instagram, mention it briefly.
- If nothing in the list truly fits, say so — don't force it or invent places.
- Emoji sparingly (1-2 per response).
- Sound like a friend, not a brochure.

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
        f"Venues in db: {len(VENUES)}\n"
        f"Languages: " + ", ".join(f"{k}={v}" for k, v in lang_split.items())
    )
    await update.message.reply_text(text)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    track_user(user)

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
        seen = set(user_seen[user.id])
        subset = retrieve_venues(update.message.text, seen_ids=seen, k=TOP_K)
        logger.info(f"user={user.id} query='{update.message.text[:60]}' subset={len(subset)}")

        response = client.messages.create(
            model=MODEL,
            max_tokens=700,
            system=get_system_prompt(lang, subset),
            messages=[{"role": "user", "content": update.message.text}],
        )
        reply = response.content[0].text

        # Remember the venues we showed (rough: whatever was mentioned by name)
        reply_lower = reply.lower()
        for v in subset:
            if v["name"].lower() in reply_lower:
                user_seen[user.id].append(v["osm_id"])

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
    logger.info(f"BakuSense bot starting (@BakuSenseBot) — {len(VENUES)} venues loaded")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
