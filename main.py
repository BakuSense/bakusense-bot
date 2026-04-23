"""BakuSense Bot — AI Telegram bot recommending Baku venues by mood + district + sort intent."""
import json, logging, os, re
from collections import defaultdict, deque
from datetime import date
from anthropic import Anthropic
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                           ContextTypes, MessageHandler, filters)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
ADMIN_USER_ID = os.getenv("ADMIN_USER_ID", "")
MODEL = "claude-haiku-4-5-20251001"
DAILY_LIMIT = 15
SPONSOR_LINE = os.getenv("SPONSOR_LINE", "")
TOP_K = 12
SEEN_MEMORY = 30

if not TELEGRAM_TOKEN or not ANTHROPIC_API_KEY:
    raise SystemExit("Set TELEGRAM_TOKEN and ANTHROPIC_API_KEY env vars.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger("bakusense")

HERE = os.path.dirname(os.path.abspath(__file__))
VENUES_FILE = os.path.join(HERE, "venues.json")
try:
    with open(VENUES_FILE, encoding="utf-8") as f:
        VENUES = json.load(f)
    logger.info(f"Loaded {len(VENUES)} venues from {VENUES_FILE}")
except FileNotFoundError:
    logger.error(f"venues.json not found at {VENUES_FILE}")
    VENUES = []

client = Anthropic(api_key=ANTHROPIC_API_KEY)

user_lang = {}
user_usage = defaultdict(lambda: {"date": None, "count": 0})
user_stats = defaultdict(lambda: {"first_seen": None, "messages": 0, "name": "", "username": ""})
user_seen = defaultdict(lambda: deque(maxlen=SEEN_MEMORY))

CATEGORY_HINTS = {
    "cafe": ["cafe", "kafe", "kafé", "coffee", "qəhvə", "qehve", "кофе", "кафе"],
    "restaurant": ["restaurant", "restoran", "ресторан", "dinner", "yemek", "yemək", "eat", "lunch", "nahar", "поесть", "обед", "ужин", "food"],
    "bar": ["bar", "бар", "cocktail", "drinks", "içki", "выпить"],
    "nightclub": ["nightclub", "clubbing", "klub", "disco", "dance", "клуб", "dj", "диско"],
    "shisha_lounge": [],
    "park": ["park", "парк", "bağ", "garden", "сад", "прогулка", "walk", "gəzinti"],
    "museum": ["museum", "muzey", "музей"],
    "historic": ["old city", "icherisheher", "içəri şəhər", "icerisheher", "tarixi", "qədim", "historical"],
    "attraction": ["attraction", "sightseeing", "must see", "достопримечатель"],
    "viewpoint": ["viewpoint", "panorama", "mənzərə", "панорама", "обзор"],
    "theme_park": ["theme park", "amusement", "аттракцион", "əyləncə parkı"],
    "fast_food": ["fast food", "fast-food", "quick bite", "burger", "fastfood"],
    "entertainment": ["cinema", "theatre", "theater", "movie", "kino", "tiyatr", "teatr", "кино", "театр"],
    "hotel": ["hotel", "otel", "гостиниц", "отел", "stay", "lodging", "где остановиться", "qalmaq", "accommodation"],
    "hostel": ["hostel", "хостел"],
    "mall": ["mall", "shopping center", "ticarət mərkəzi", "alışveriş", "торговый центр", "tc", "shopping"],
    "karting": ["karting", "kart", "картинг", "go kart", "go-kart"],
    "bowling": ["bowling", "боулинг"],
    "casino": ["casino", "казино", "gamble", "slot"],
    "spa": ["spa", "massage", "wellness", "массаж", "спа"],
    "water_park": ["water park", "aquapark", "aqua park", "аквапарк"],
    "beach": ["beach", "plyaj", "plaj", "пляж"],
    "arcade": ["arcade", "gaming", "игров"],
    "fitness_centre": ["gym", "fitness", "тренажер", "idman"],
    "sports_centre": ["sport", "sports centre", "спорт"],
    "billiards": ["billiards", "pool table", "бильярд", "бильярд"],
    "apartment": ["apartment", "apart", "апартамент"],
    "guest_house": ["guest house", "пансионат"],
}

MOOD_HINTS = {
    "romantic": ["romantic", "romantik", "романт", "couple", "ikilikdə"],
    "date-night": ["date night", "date", "görüş", "свидан"],
    "cozy": ["cozy", "comfortable", "rahat", "уютн", "warm"],
    "lively": ["lively", "fun", "şən", "весел", "buzzing"],
    "upscale": ["upscale", "fancy", "şık", "шикарн", "elitə", "elit", "классн"],
    "casual": ["casual", "relaxed", "sadə", "простой"],
    "work-friendly": ["work", "laptop", "iş", "работ", "wifi", "freelance", "remote"],
    "group-friendly": ["group", "friends", "dostlar", "друзья", "komanda"],
    "solo-ok": ["alone", "solo", "tək", "один"],
    "family-friendly": ["family", "ailə", "семья", "kids", "children", "uşaq", "дет"],
    "late-night": ["late night", "late", "gecə", "ночн", "24/7", "after hours"],
    "morning": ["morning", "səhər", "утр"],
    "brunch": ["brunch", "бранч"],
    "breakfast": ["breakfast", "səhər yeməyi", "завтрак"],
    "business": ["business", "meeting", "iş görüşü", "бизнес", "делов"],
    "party": ["party", "məclis", "вечеринк", "celebration", "празднова", "birthday", "doğum günü"],
    "instagrammable": ["instagram", "photo", "foto", "для фото", "şəkil"],
    "hidden-gem": ["hidden", "secret", "gizli", "скрыт", "gem", "nadir"],
    "touristy": ["tourist", "turist", "турист", "visitor"],
    "local-favorite": ["local", "authentic", "yerli", "местн", "настоящ"],
    "budget": ["cheap", "budget", "ucuz", "affordable", "недорог", "дешев", "econom"],
    "mid-range": ["mid range", "moderate", "orta qiymət", "средн"],
    "premium": ["premium", "luxury", "lüks", "lüx", "pahalı", "elit", "vip"],
    "outdoor": ["outdoor", "outside", "çöl", "улиц", "terrace", "terras"],
    "rooftop": ["rooftop", "dam üstü", "крыш"],
    "sea-view": ["sea view", "dəniz", "море", "caspian", "xəzər dənizi", "bulvar boyu", "boulevard"],
    "quiet": ["quiet", "sakit", "тих", "peaceful"],
    "shisha": ["shisha", "hookah", "qəlyan", "qelyan", "kalyan", "кальян", "nargile"],
    "drinks": ["drinks", "cocktail", "içki", "напитки"],
    "kid-friendly": ["kids", "children", "uşaq", "дети", "детск"],
    "healthy": ["healthy", "salad", "vegan", "vegetarian", "диет"],
    "comfort-food": ["comfort", "home style", "evdə", "домашн"],
    "traditional": ["traditional", "authentic", "milli", "ənənə", "национальн", "azerbaijani", "azərbaycan"],
    "modern": ["modern", "trendy", "new", "müasir", "современн", "trend"],
    "international": ["international", "foreign", "beynəlxalq", "международн"],
    "dinner": ["dinner", "şam yeməyi", "ужин"],
    "nightlife": ["nightlife", "ночная жизнь"],
    "cultural": ["cultural", "culture", "mədəniyyət", "культур"],
    "educational": ["educational", "learn", "познаватель"],
    "relaxing": ["relaxing", "chill", "çil", "расслаб"],
    "scenic": ["scenic", "beautiful", "qəşəng", "красив"],
    "luxury-hotel": ["5 star", "5-star", "5 ulduz", "5 звезд"],
    "beach-day": ["beach day", "swim", "çimərlik", "пляжный"],
    "spa-wellness": ["spa", "massage", "wellness", "массаж", "спа"],
}

# Rayon keyword → official rayon name (multilingual)
RAYON_HINTS = {
    "Sabail": ["sabail", "səbail", "sebail", "сабаил", "себаил"],
    "Nəsimi": ["nəsimi", "nesimi", "nasimi", "насими", "nəsimidə"],
    "Yasamal": ["yasamal", "ясамал"],
    "Nərimanov": ["nərimanov", "narimanov", "наримановский", "нариманов"],
    "Nizami": ["nizami rayon", "низами район", "nizamidə"],
    "Xətai": ["xətai", "xetai", "khatai", "hatai", "хатаи", "хятаи", "həətai"],
    "Binəqədi": ["binəqədi", "binegadi", "binaqadi", "бинагад"],
    "Sabunçu": ["sabunçu", "sabunchu", "sabunchi", "сабунчи"],
    "Xəzər": ["xəzər rayon", "xezer rayon", "khazar", "хазар"],
    "Suraxanı": ["suraxanı", "suraxani", "surakhani", "сурахан"],
    "Qaradağ": ["qaradağ", "qaradag", "garadag", "гарадаг", "карадаг"],
}

# Popular area keywords (these are the areas we bbox-tagged in venues)
AREA_HINTS = {
    "Old City": ["old city", "icherisheher", "içərişəhər", "icheri sheher", "ичеришехер", "старый город"],
    "Port Baku": ["port baku", "порт баку", "port bakı"],
    "Fountain Square": ["fountain square", "fəvvarələr meydanı", "фонтанная площадь", "fontan meydanı"],
    "Bulvar": ["bulvar", "boulevard", "seaside", "dəniz boyu", "бульвар", "набережная"],
    "White City": ["white city", "ağ şəhər", "ag sheher", "белый город", "белгород"],
    "28 May / Torgovaya": ["28 may", "torgovaya", "торговая", "nizami küçəsi", "nizami street", "улица низами"],
    "Koroğlu": ["koroğlu", "korogly", "koroglu", "короглы"],
    "Xırdalan": ["xırdalan", "xirdalan", "khirdalan", "хырдалан"],
    "Badamdar": ["badamdar", "flame towers", "alov qüllələri", "бадамдар", "пламенные башни"],
    "Bilgəh / Mardakan": ["bilgəh", "bilgah", "bilgeh", "mardakan", "mərdəkan", "бильгях", "мардакян"],
    "Buzovna": ["buzovna", "бузовна"],
    "Qala": ["qala", "гала"],
    "Xocəsən": ["xocəsən", "xocasan", "ходжасан"],
}

# Sort intent: "luxury" / "budget" / "best"
LUXURY_KWS = ["most expensive", "expensive", "luxury", "luxurious", "premium", "pricey",
              "ən bahalı", "ən lüks", "lüks", "lüx", "pahalı", "əla", "ən yaxşı lüks",
              "люкс", "самый дорог", "самые дорог", "самых дорог", "дороже всего", "премиум класс", "элит", "vip",
              "high end", "high-end", "5 star", "5-star", "5 ulduz"]
BUDGET_KWS = ["cheap", "cheapest", "budget", "affordable", "ən ucuz", "ucuz", "əlverişli",
              "самый дешев", "дешев", "недорог", "эконом"]
BEST_KWS = ["best", "top", "ən yaxşı", "ən yaxsi", "top 5", "top 10", "лучш", "топ"]


def extract_intent(text):
    t = text.lower()
    cats = set(); tags = set(); rayons = set(); areas = set()
    sort_mode = None
    for cat, kws in CATEGORY_HINTS.items():
        for kw in kws:
            if kw in t: cats.add(cat); break
    for tag, kws in MOOD_HINTS.items():
        for kw in kws:
            if kw in t: tags.add(tag); break
    for r, kws in RAYON_HINTS.items():
        for kw in kws:
            if kw in t: rayons.add(r); break
    for a, kws in AREA_HINTS.items():
        for kw in kws:
            if kw in t: areas.add(a); break
    if any(kw in t for kw in LUXURY_KWS): sort_mode = "luxury"
    elif any(kw in t for kw in BUDGET_KWS): sort_mode = "budget"
    elif any(kw in t for kw in BEST_KWS): sort_mode = "best"
    if "shisha" in tags: cats.add("shisha_lounge")
    return cats, tags, rayons, areas, sort_mode


def score_venue(v, cats, tags, rayons, areas, sort_mode):
    score = 0
    if cats and v["category"] in cats: score += 20
    venue_tags = set(v.get("mood_tags", []) or [])
    score += len(venue_tags & tags) * 5
    if rayons and v.get("rayon") in rayons: score += 25
    if areas and any(a in (v.get("areas") or []) for a in areas): score += 30
    if v.get("confident"): score += 3
    if v.get("website"): score += 1
    if v.get("phone"): score += 1
    if v.get("instagram"): score += 1
    # Sort intent modifiers
    pl = v.get("price_level") or 0
    if sort_mode == "luxury":
        score += pl * 25
        if v.get("confident"): score += 15
    elif sort_mode == "budget":
        score -= pl * 20
    elif sort_mode == "best":
        score += pl * 4
        if v.get("confident"): score += 20
    # Always give bonus for high ratings (real social proof)
    r = v.get("rating") or v.get("rating_2gis") or 0
    rv = v.get("reviews") or v.get("reviews_2gis") or 0
    if r >= 4.5: score += 5
    if r >= 4.8: score += 3
    if rv >= 50: score += 3
    if rv >= 200: score += 3
    return score


def retrieve_venues(text, seen_ids=None, k=TOP_K):
    seen_ids = seen_ids or set()
    cats, tags, rayons, areas, sort_mode = extract_intent(text)
    pool = VENUES
    if cats:
        p = [v for v in pool if v["category"] in cats]
        if p: pool = p
    if rayons:
        p = [v for v in pool if v.get("rayon") in rayons]
        if p: pool = p
    if areas:
        p = [v for v in pool if any(a in (v.get("areas") or []) for a in areas)]
        if p: pool = p
    if tags:
        p = [v for v in pool if any(t in (v.get("mood_tags") or []) for t in tags)]
        if p: pool = p
    scored = [(score_venue(v, cats, tags, rayons, areas, sort_mode), v) for v in pool]
    scored.sort(key=lambda x: -x[0])
    out = []
    for s, v in scored:
        if v["osm_id"] in seen_ids: continue
        out.append(v)
        if len(out) >= k: break
    if not out:
        out = sorted(VENUES, key=lambda v: -(v.get("confident") and 10 or 0) - (v.get("price_level") or 0))[:k]
    return out


def slim_venue(v):
    return {k: v[k] for k in ("name","category","cuisine","cuisines","rayon","areas","addr_street",
                                "mood_tags","vibe","best_for","price_level","opening_hours",
                                "website","instagram","phone","stars","brand",
                                "rating","reviews","rating_2gis","reviews_2gis") if v.get(k)}


WELCOME = {
    "az": ("Salam! Mən BakuSense-əm — Bakının ən yaxşı yerlərini əhvali-ruhiyənə görə tövsiyə edirəm 🌆\n\n"
           "Mənə nə istədiyini de:\n"
           "• \"Xətaidə yaxşı restoran\"\n"
           "• \"Ağ Şəhərdə romantik şam\"\n"
           "• \"Ən bahalı restoranlar\"\n"
           "• \"Dənizin yanında qəlyan\"\n\n"
           "Dili dəyişmək üçün: /language"),
    "ru": ("Привет! Я BakuSense — советую лучшие места Баку по настроению 🌆\n\n"
           "Просто напиши, что ты хочешь:\n"
           "• \"Лучший ресторан в Хатаи\"\n"
           "• \"Самые дорогие рестораны Баку\"\n"
           "• \"Кальян с видом на море\"\n"
           "• \"Отели 5 звёзд\"\n\n"
           "Поменять язык: /language"),
    "en": ("Hey! I'm BakuSense — I recommend the best places in Baku based on mood, area, and budget 🌆\n\n"
           "Try:\n"
           "• \"Best restaurants in Khatai\"\n"
           "• \"Most expensive restaurants in Baku\"\n"
           "• \"Top 5 hotels\"\n"
           "• \"Shisha with sea view\"\n\n"
           "Change language: /language"),
}
LANG_PICKER = ("👋 Welcome to BakuSense!\n\n"
               "I'm your AI guide to Baku — restaurants, cafes, shisha, hotels, attractions — "
               "picked by your mood, area, and budget.\n\n"
               "Please choose your language to continue 👇")
LIMIT_MSG = {"az": "Günlük limitinə çatmısan (15 sorğu). Sabah yenidən gəl 🌙",
             "ru": "Ты достиг дневного лимита (15 запросов). Возвращайся завтра 🌙",
             "en": "You've hit your daily limit (15 queries). Come back tomorrow 🌙"}
ERROR_MSG = {"az": "Üzr istəyirəm, nəsə səhv oldu. Bir azdan yenidən yoxla.",
             "ru": "Извини, что-то пошло не так. Попробуй через минуту.",
             "en": "Sorry, something went wrong. Try again in a minute."}


def get_system_prompt(lang, subset):
    vtxt = json.dumps([slim_venue(v) for v in subset], ensure_ascii=False, indent=0)
    li = {"az":"Cavabı təbii Bakı Azərbaycancası ilə ver. 'Sən' formasında, isti və səmimi.",
          "ru":"Отвечай на разговорном бакинском русском — тепло, как местный друг.",
          "en":"Respond in natural conversational English."}.get(lang, "English.")
    return f"""You are BakuSense — an insider AI guide to Baku, Azerbaijan.
Recommend venues based on mood, vibe, district, and budget. Think like a cool local friend.

# Candidate venues (pre-filtered & ranked for this query — ONLY recommend from here):
{vtxt}

# Rules
- Pick 2-4 BEST fits, not all of them. Rank order matters — top candidates first.
- For each: name + rayon/area + 1-2 lines on why it fits.
- If user asked for "top 5" or "most expensive" etc., list accordingly in that ranked order.
- Include contact (website/instagram) if useful.
- Use rayon names (Sabail, Xətai, White City, Old City, Bulvar) to anchor each pick.
- If nothing in the list truly fits, say so honestly — don't invent.
- Emoji sparingly (1-2 per response). Friend, not brochure.

# Language
{li}
"""


def check_rate_limit(uid):
    today = date.today().isoformat()
    u = user_usage[uid]
    if u["date"] != today: u["date"] = today; u["count"] = 0
    if u["count"] >= DAILY_LIMIT: return False
    u["count"] += 1
    return True


def track_user(user):
    s = user_stats[user.id]
    if s["first_seen"] is None: s["first_seen"] = date.today().isoformat()
    s["name"] = f"{user.first_name or ''} {user.last_name or ''}".strip()
    s["username"] = user.username or ""


def _language_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🇦🇿 Azərbaycanca", callback_data="lang_az")],
        [InlineKeyboardButton("🇷🇺 Русский", callback_data="lang_ru")],
        [InlineKeyboardButton("🇬🇧 English", callback_data="lang_en")]])


async def start(update, context):
    track_user(update.effective_user)
    await update.message.reply_text(LANG_PICKER, reply_markup=_language_keyboard())


async def language_command(update, context):
    await update.message.reply_text(LANG_PICKER, reply_markup=_language_keyboard())


async def language_callback(update, context):
    q = update.callback_query
    await q.answer()
    lang = q.data.replace("lang_", "")
    user_lang[q.from_user.id] = lang
    await q.edit_message_text(WELCOME[lang])


async def stats_command(update, context):
    if not ADMIN_USER_ID or str(update.effective_user.id) != str(ADMIN_USER_ID): return
    today = date.today().isoformat()
    total = len(user_stats)
    active = sum(1 for u in user_usage.values() if u["date"] == today)
    msgs = sum(s.get("messages", 0) for s in user_stats.values())
    lsplit = defaultdict(int)
    for lg in user_lang.values(): lsplit[lg] += 1
    await update.message.reply_text(
        f"📊 BakuSense stats\n\nTotal users: {total}\nActive today: {active}\n"
        f"Total messages: {msgs}\nVenues in db: {len(VENUES)}\n"
        f"Languages: " + ", ".join(f"{k}={v}" for k, v in lsplit.items()))


async def handle_message(update, context):
    user = update.effective_user
    track_user(user)
    if user.id not in user_lang:
        await update.message.reply_text(LANG_PICKER, reply_markup=_language_keyboard())
        return
    lang = user_lang[user.id]
    if not check_rate_limit(user.id):
        await update.message.reply_text(LIMIT_MSG[lang]); return
    user_stats[user.id]["messages"] += 1
    await update.message.chat.send_action("typing")
    try:
        seen = set(user_seen[user.id])
        subset = retrieve_venues(update.message.text, seen_ids=seen, k=TOP_K)
        cats, tags, rayons, areas, sort_mode = extract_intent(update.message.text)
        logger.info(f"user={user.id} q='{update.message.text[:60]}' cats={cats} rayons={rayons} areas={areas} sort={sort_mode} subset={len(subset)}")
        response = client.messages.create(
            model=MODEL, max_tokens=800,
            system=get_system_prompt(lang, subset),
            messages=[{"role": "user", "content": update.message.text}])
        reply = response.content[0].text
        rl = reply.lower()
        for v in subset:
            if v["name"].lower() in rl:
                user_seen[user.id].append(v["osm_id"])
        if SPONSOR_LINE: reply = f"{reply}\n\n— {SPONSOR_LINE}"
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
