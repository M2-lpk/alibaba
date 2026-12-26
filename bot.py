import json, os, re, time, logging
from datetime import date, datetime, timedelta
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("bot")

# ---------------- تنظیمات (همه داخل کد) ----------------
BOT_TOKEN = "9225525328:AAHbEm1HHJDDgSdl8mj_r6Nejw0co8-ysDc"
CHAT_ID = 158893761
ORIGINS = {                # مبداها: کد شهر -> اسم
    "91360000": "خلخال",
    "91310000": "اردبیل",
}
DESTINATION = "11320000"   # تهران
INTERVAL = 900             # ثانیه (۱۵ دقیقه)
STATE_FILE = "state.json"
API = ("https://ws.alibaba.ir/api/v2/bus/available?orginCityCode={o}&destinationCityCode={d}"
       "&requestDate={date}&passengerCount=1&serviceType=Bus")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.alibaba.ir",
    "Referer": "https://www.alibaba.ir/",
}
SEAT_KEYS = ("availableSeats", "availableSeat", "availableSeatCount", "remainingSeats", "remainingSeat")
PRICE_KEYS = ("price", "fare", "ticketPrice", "adultPrice")
KEYBOARD = {"keyboard": [["▶️ روشن", "⏹ خاموش"], ["🔎 چک الان", "📋 لیست"]], "resize_keyboard": True}
BUTTONS = {"▶️ روشن": "/on", "⏹ خاموش": "/off", "🔎 چک الان": "/check", "📋 لیست": "/list"}
HELP = """دستورها:
/add 1405-09-30  افزودن تاریخ (شمسی یا میلادی، چند تاریخ با فاصله)
/remove 1405-09-30  حذف تاریخ
/clear  پاک کردن همه تاریخ‌ها
/list  نمایش تاریخ‌ها
/on  روشن کردن جستجو (هر ۱۵ دقیقه)
/off  خاموش کردن
/check  یک بار همین الان چک کن
/status  وضعیت ربات"""

S = {"dates": [], "on": False, "last": 0.0, "notified": {}, "err": False}


# ---------------- تاریخ شمسی ----------------
def j2g(jy, jm, jd):
    jy += 1595
    days = -355668 + 365 * jy + (jy // 33) * 8 + ((jy % 33) + 3) // 4 + jd
    days += (jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186
    gy = 400 * (days // 146097); days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524); days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461); days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    leap = (gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0
    sal = [0, 31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gm < 13 and gd > sal[gm]:
        gd -= sal[gm]
        gm += 1
    return gy, gm, gd


def g2j(gy, gm, gd):
    gdm = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + gdm[gm - 1]
    jy = -1595 + 33 * (days // 12053); days %= 12053
    jy += 4 * (days // 1461); days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        return jy, 1 + days // 31, 1 + days % 31
    return jy, 7 + (days - 186) // 30, 1 + (days - 186) % 30


def parse_date(s):
    s = s.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s.strip())
    if not m:
        raise ValueError
    y, mo, d = map(int, m.groups())
    if y < 1700:  # شمسی
        if not (1 <= mo <= 12 and 1 <= d <= (31 if mo <= 6 else 30)):
            raise ValueError
        y, mo, d = j2g(y, mo, d)
    return date(y, mo, d)


def show(iso):
    g = date.fromisoformat(iso)
    jy, jm, jd = g2j(g.year, g.month, g.day)
    return f"{jy}/{jm:02}/{jd:02} ({iso})"


def today():  # به وقت ایران
    return (datetime.utcnow() + timedelta(hours=3, minutes=30)).date()


# ---------------- تلگرام ----------------
def tg(text, keyboard=False):
    body = {"chat_id": CHAT_ID, "text": text}
    if keyboard:
        body["reply_markup"] = KEYBOARD
    requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", json=body, timeout=20)


def get_updates(offset):
    r = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                     params={"timeout": 25, "offset": offset}, timeout=40)
    r.raise_for_status()
    return r.json().get("result", [])


# ---------------- ذخیره ----------------
def save():
    try:
        with open(STATE_FILE, "w") as f:
            json.dump({"dates": S["dates"], "on": S["on"]}, f)
    except Exception:
        log.exception("save")


def load():
    try:
        with open(STATE_FILE) as f:
            d = json.load(f)
        S["dates"], S["on"] = d.get("dates", []), d.get("on", False)
    except Exception:
        pass


# ---------------- علی‌بابا ----------------
def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def fetch(origin, iso):
    r = requests.get(API.format(o=origin, d=DESTINATION, date=iso), headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def analyze(data):
    res = data.get("result") if isinstance(data, dict) else None
    res = res if isinstance(res, dict) else {}
    status, next_date = res.get("routeAvailability"), res.get("firstNextAvailableDate")
    seats = []
    for d in walk(data):
        for k in SEAT_KEYS:
            v = d.get(k)
            if isinstance(v, (int, float)) and v > 0:
                seats.append((int(v), next((d[p] for p in PRICE_KEYS if p in d), "?")))
                break
    ok = bool(seats) or (status or "").lower() == "available"
    return ok, status, next_date, seats


def run_checks(manual=False):
    today_iso = today().isoformat()
    old = [d for d in S["dates"] if d < today_iso]
    if old:
        S["dates"] = [d for d in S["dates"] if d >= today_iso]
        save()
        tg("🗑 تاریخ‌های گذشته حذف شدند: " + "، ".join(show(d) for d in old))
    if not S["dates"]:
        if manual:
            tg("تاریخی ثبت نشده. با /add یک تاریخ اضافه کن.")
        return
    for iso in list(S["dates"]):
        for origin, city in ORIGINS.items():
            key = f"{origin}:{iso}"
            try:
                data = fetch(origin, iso)
                if S["err"]:
                    S["err"] = False
                    tg("✅ اتصال به علی‌بابا دوباره برقرار شد.")
                ok, status, next_date, seats = analyze(data)
                log.info("%s %s status=%s seats=%d", city, iso, status, len(seats))
                if manual:
                    extra = f" | اولین تاریخ بلیط‌دار: {next_date}" if next_date else ""
                    tg(f"{city} → تهران، {show(iso)}: {'✅ موجود' if ok else '❌ ناموجود'} ({status}){extra}")
                if ok and not S["notified"].get(key):
                    lines = [f"🚌 بلیط {city} → تهران، {show(iso)} موجوده!"]
                    lines += [f"- {n} صندلی، قیمت: {p}" for n, p in seats[:5]]
                    lines.append(f"https://www.alibaba.ir/bus/{origin}-THR?departing=" +
                                 "{}-{:02}-{:02}".format(*g2j(*map(int, iso.split("-")))))
                    tg("\n".join(lines))
                S["notified"][key] = ok
            except Exception as e:
                log.exception("check failed")
                if manual or not S["err"]:
                    tg(f"⚠️ خطا در اتصال به علی‌بابا: {e}")
                S["err"] = True
                return  # بقیه درخواست‌ها هم احتمالا همین خطا رو می‌دن


# ---------------- دستورها ----------------
def handle(text):
    text = BUTTONS.get(text.strip(), text.strip())
    parts = text.split()
    if not parts:
        return
    cmd, args = parts[0].split("@")[0].lower(), parts[1:]
    if cmd in ("/start", "/help"):
        tg(HELP, keyboard=True)
    elif cmd == "/add":
        if not args:
            return tg("مثال: /add 1405-09-30 1405-10-01")
        added, bad = [], []
        for a in args:
            try:
                d = parse_date(a)
                if d < today():
                    bad.append(f"{a} (گذشته)")
                    continue
                iso = d.isoformat()
                if iso not in S["dates"]:
                    S["dates"].append(iso)
                added.append(show(iso))
            except ValueError:
                bad.append(a)
        S["dates"].sort()
        save()
        tg(("➕ اضافه شد: " + "، ".join(added) if added else "") +
           ("\n❌ نامعتبر: " + "، ".join(bad) if bad else ""))
    elif cmd == "/remove":
        done = []
        for a in args:
            try:
                iso = parse_date(a).isoformat()
                if iso in S["dates"]:
                    S["dates"].remove(iso)
                    for origin in ORIGINS:
                        S["notified"].pop(f"{origin}:{iso}", None)
                    done.append(show(iso))
            except ValueError:
                pass
        save()
        tg("➖ حذف شد: " + "، ".join(done) if done else "چیزی برای حذف پیدا نشد.")
    elif cmd == "/clear":
        S["dates"], S["notified"] = [], {}
        save()
        tg("همه تاریخ‌ها پاک شد.")
    elif cmd == "/list":
        tg("📋 تاریخ‌ها:\n" + "\n".join(show(d) for d in S["dates"]) if S["dates"] else "تاریخی ثبت نشده.")
    elif cmd == "/on":
        if not S["dates"]:
            return tg("اول با /add تاریخ اضافه کن.")
        S["on"], S["last"], S["notified"] = True, 0.0, {}
        save()
        tg("▶️ جستجو روشن شد. هر ۱۵ دقیقه چک می‌کنم.")
    elif cmd == "/off":
        S["on"] = False
        save()
        tg("⏹ جستجو خاموش شد.")
    elif cmd == "/check":
        run_checks(manual=True)
    elif cmd == "/status":
        tg(f"وضعیت: {'🟢 روشن' if S['on'] else '🔴 خاموش'}\nتاریخ‌ها: " +
           ("، ".join(show(d) for d in S["dates"]) or "—"))


def main():
    load()
    tg("🤖 ربات آماده است.\n" + HELP + f"\n\nوضعیت: {'🟢 روشن' if S['on'] else '🔴 خاموش'}", keyboard=True)
    offset = None
    while True:
        try:
            for u in get_updates(offset):
                offset = u["update_id"] + 1
                msg = u.get("message") or {}
                if msg.get("chat", {}).get("id") == CHAT_ID and msg.get("text"):
                    handle(msg["text"])
        except Exception:
            log.exception("polling")
            time.sleep(5)
        if S["on"] and time.time() - S["last"] >= INTERVAL:
            S["last"] = time.time()
            run_checks()


if __name__ == "__main__":
    main()
