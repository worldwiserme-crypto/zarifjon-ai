"""Ajratilgan faktlar ustida ishlash: maxfiylikni yashirish, tekshirish, birlashtirish, hisoblash.
Bu yerda AI YO'Q: hammasi oddiy kod. AI faqat gapdan maydonlarni ajratadi."""
import difflib
import html
import re
from datetime import date, datetime, timedelta

from docgen import clean_text, number_to_words, fmt_sum

STR_FIELDS = {"korxona_nomi": 150, "hudud": 100, "direktor_fio": 150, "qaror_raqami": 30,
              "ishtirokchi_fio": 150, "yuridik_manzil": 300, "kadastr_raqami": 50, "asosiy_faoliyat": 300}
INT_FIELDS = ("eski_fond", "yangi_fond", "hissa", "muddat_son")
LIST_FIELDS = ("qoshimcha_faoliyat",)
NAME_FIELDS = ("korxona_nomi", "direktor_fio", "ishtirokchi_fio")        # gapda borligi tekshiriladi
PERSON_FIELDS = ("direktor_fio", "ishtirokchi_fio")                      # kamida 2 so'z
ALL_FIELDS = ("korxona_nomi", "stir", "hudud", "yuridik_manzil", "kadastr_raqami", "asosiy_faoliyat",
              "qoshimcha_faoliyat", "ishtirokchi_fio", "direktor_fio", "qaror_raqami", "sana",
              "eski_fond", "yangi_fond", "hissa", "muddat_son")
LABELS = {
    "korxona_nomi": "Korxona nomi", "stir": "STIR", "hudud": "Hudud", "yuridik_manzil": "Yuridik manzil",
    "kadastr_raqami": "Kadastr raqami", "asosiy_faoliyat": "Asosiy faoliyat turi",
    "qoshimcha_faoliyat": "Qo'shimcha faoliyat", "ishtirokchi_fio": "Ta'sischi F.I.Sh.",
    "direktor_fio": "Direktor F.I.Sh.", "qaror_raqami": "Qaror raqami", "sana": "Qaror sanasi",
    "eski_fond": "Amaldagi ustav fondi", "yangi_fond": "Yangi ustav fondi", "hissa": "Qo'shimcha hissa",
    "muddat_son": "Muddat",
}
# Chatda HECH QACHON olinmaydi (faqat formada): pasport seriya/raqami, JShShIR, pasport berilgan sana/organ,
# tug'ilgan sana, ishtirokchining yashash manzili.
DEFAULT_MUDDAT = 30


# ───────────── MAXFIYLIKNI YASHIRISH (OpenAI'ga yuborishdan oldin) ─────────────
_PASSPORT = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\s?\d{7}(?!\d)")
_DIGITRUN = re.compile(r"\d(?:[\d ]*\d)?")


def redact(text: str) -> tuple[str, bool]:
    """Pasport (AA 1234567) va 14+ raqamli ketma-ketlikni (JShShIR) yashiradi."""
    found = False

    def _p(_m):
        nonlocal found
        found = True
        return "[yashirildi]"

    def _d(m):
        nonlocal found
        if len(re.sub(r"\D", "", m.group(0))) >= 14:
            found = True
            return "[yashirildi]"
        return m.group(0)

    text = _PASSPORT.sub(_p, text)
    text = _DIGITRUN.sub(_d, text)
    return text, found


# ───────────── MATNNI SOLISHTIRISH (soxta qiymatlarni ushlash) ─────────────
_CYR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "э": "e", "ё": "yo", "ж": "j", "з": "z",
        "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s",
        "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "ъ": "'", "ь": "", "ы": "i",
        "ю": "yu", "я": "ya", "ў": "o'", "қ": "q", "ғ": "g'", "ҳ": "h"}
_NUMWORDS = ("nol", "bir", "ikki", "uch", "to'rt", "besh", "olti", "yetti", "sakkiz", "to'qqiz", "o'n",
             "yigirma", "o'ttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson", "to'qson", "yuz",
             "ming", "million", "mln", "milliard", "mlrd", "mil", "yarim")


def norm(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"[ʻʼ’‘`´]", "'", t)
    t = "".join(_CYR.get(c, c) for c in t)
    return re.sub(r"[^a-z0-9' ]+", " ", t)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", norm(text))


def grounded_name(value: str, text: str) -> bool:
    """Ajratilgan nomning har bir so'zi gapda (imlo yaqinligi bilan) bormi."""
    vt = [t for t in _tokens(value) if len(t) >= 3]
    tt = set(_tokens(text))
    if not vt or not tt:
        return False
    for t in vt:
        if t in tt or difflib.get_close_matches(t, tt, n=1, cutoff=0.75):
            continue
        return False
    return True


def has_number_signal(text: str) -> bool:
    n = norm(text)
    return any(ch.isdigit() for ch in n) or any(w in n for w in _NUMWORDS)


def clean_company(name: str) -> str:
    name = re.sub(r"(?i)\b(mchj|ооо|mas'uliyati cheklangan jamiyati)\b", " ", name)
    name = name.strip().strip("«»\"“”'`").strip()
    return re.sub(r"\s+", " ", name)


# ───────────── AI JAVOBINI TOZALASH ─────────────
def sanitize(obj: dict, text: str, today: date | None = None) -> tuple[dict, list[str]]:
    """Faqat tekshiruvdan o'tgan faktlarni qaytaradi. Shubhali qiymat tashlab yuboriladi."""
    today = today or date.today()
    out, notes = {}, []
    if not isinstance(obj, dict):
        return out, notes

    for k, maxlen in STR_FIELDS.items():
        v = obj.get(k)
        if not isinstance(v, str):
            continue
        v = clean_text(v, maxlen)
        if k == "korxona_nomi":
            v = clean_company(v)
        if not v:
            continue
        if k in NAME_FIELDS and not grounded_name(v, text):
            notes.append(f"{LABELS[k]} gapda topilmadi, qayta ayting")
            continue
        if k in PERSON_FIELDS and len(v.split()) < 2:
            notes.append(f"{LABELS[k]}: familiya va ismni to'liq ayting")
            continue
        if k == "qaror_raqami" and (not any(c.isdigit() for c in v) or not has_number_signal(text)):
            continue
        if k == "kadastr_raqami" and not any(c.isdigit() for c in v):
            continue
        out[k] = v

    stir = obj.get("stir")
    if isinstance(stir, str) and stir.strip():
        digits = re.sub(r"\D", "", stir)
        if len(digits) == 9 and has_number_signal(text):
            out["stir"] = digits
        else:
            notes.append("STIR aniq 9 ta raqam bo'lishi kerak, qayta ayting")

    for k in LIST_FIELDS:
        items = obj.get(k)
        if isinstance(items, list):
            cleaned = []
            for it in items[:20]:
                if isinstance(it, str):
                    t = clean_text(it, 300)
                    if t and t not in cleaned:
                        cleaned.append(t)
            if cleaned:
                out[k] = cleaned

    for k in INT_FIELDS:
        v = obj.get(k)
        if isinstance(v, bool) or not isinstance(v, int):
            continue
        hi = 3650 if k == "muddat_son" else 10**13
        if not (0 < v <= hi):
            continue
        if not has_number_signal(text):
            continue
        out[k] = v

    s = obj.get("sana")
    if isinstance(s, str):
        try:
            d = datetime.strptime(s[:10], "%Y-%m-%d").date()
            if today - timedelta(days=400) <= d <= today + timedelta(days=400):
                out["sana"] = d.isoformat()
            else:
                notes.append("Sana juda uzoqda, qayta ayting")
        except ValueError:
            pass
    return out, notes


# ───────────── BIRLASHTIRISH VA HISOBLASH ─────────────
def merge(state: dict, new: dict) -> list[str]:
    """Yangi faktlarni qoralamaga qo'shadi (oxirgi aytilgani ustun; ro'yxatlar birlashadi).
    O'zgargan kalitlarni qaytaradi."""
    changed = []
    for k in ALL_FIELDS:
        if k not in new or new[k] in (None, [], ""):
            continue
        if k in LIST_FIELDS:
            cur = list(state.get(k) or [])
            add = [x for x in new[k] if x not in cur]
            if add:
                state[k] = cur + add
                changed.append(k)
        elif state.get(k) != new[k]:
            state[k] = new[k]
            changed.append(k)
    return changed


def build_view(state: dict, today: date | None = None) -> dict:
    """Qoralamadan yakuniy ko'rinish: hisoblangan summalar, standart qiymatlar, ziddiyat."""
    today = today or date.today()
    v = {k: state.get(k) for k in ALL_FIELDS}
    v["qoshimcha_faoliyat"] = list(v.get("qoshimcha_faoliyat") or [])
    computed, conflict = set(), None
    e, y, h = v["eski_fond"], v["yangi_fond"], v["hissa"]

    if e and y and y <= e:
        conflict = (f"Yangi ustav fondi ({fmt_sum(y)}) amaldagidan ({fmt_sum(e)}) katta bo'lishi kerak. "
                    "Qaysi summa to'g'ri?")
    elif e and h and y and e + h != y:
        conflict = (f"Summalar mos kelmadi: {fmt_sum(e)} + {fmt_sum(h)} = {fmt_sum(e + h)}, "
                    f"lekin yangi fond {fmt_sum(y)} deb aytildi. Qaysi biri to'g'ri?")
    if conflict:
        v["yangi_fond"] = v["hissa"] = None
    else:
        if e and h and not y:
            v["yangi_fond"] = e + h; computed.add("yangi_fond")
        elif e and y and not h:
            v["hissa"] = y - e; computed.add("hissa")
        elif h and y and not e and y > h:
            v["eski_fond"] = y - h; computed.add("eski_fond")

    defaults = set()
    if not v["sana"]:
        v["sana"] = today.isoformat(); defaults.add("sana")
    if not v["muddat_son"]:
        v["muddat_son"] = DEFAULT_MUDDAT; defaults.add("muddat_son")
    return {"v": v, "computed": computed, "defaults": defaults, "conflict": conflict}


def missing(view: dict) -> tuple[list[str], list[str]]:
    """(majburiy yetishmaydigan, so'raladigan qo'shimcha) maydon nomlari."""
    v = view["v"]
    critical = [k for k in ("korxona_nomi", "eski_fond", "hissa") if not v.get(k)]
    extra = [k for k in ("ishtirokchi_fio", "direktor_fio", "qaror_raqami", "hudud", "yuridik_manzil",
                         "stir", "asosiy_faoliyat") if not v.get(k)]
    return critical, extra


def is_ready(view: dict) -> bool:
    return not view["conflict"] and not missing(view)[0]


# ───────────── SAQLANGAN KORXONANI TOPISH ─────────────
def match_entity(name: str, entities: list):
    """Gapdagi nomga eng yaqin saqlangan korxonani topadi (yaqinlik >= 0.85)."""
    n = " ".join(_tokens(name))
    best, best_r = None, 0.0
    for e in entities:
        r = difflib.SequenceMatcher(None, n, " ".join(_tokens(e.name))).ratio()
        if r > best_r:
            best, best_r = e, r
    return best if best_r >= 0.85 else None


# ───────────── CHIQISH: xabar matni va forma ma'lumoti ─────────────
def _money(n: int) -> str:
    return f"<b>{fmt_sum(n)} so'm</b> <i>({html.escape(number_to_words(n))})</i>"


def render_summary(view: dict, entity_name: str | None = None) -> str:
    v, comp, dflt = view["v"], view["computed"], view["defaults"]
    esc = html.escape
    lines = []
    if v["korxona_nomi"]:
        lines.append(f"• Korxona: <b>{esc(v['korxona_nomi'])}</b>" + (" <i>(saqlangan korxona)</i>" if entity_name else ""))
    if v["stir"]:
        lines.append(f"• STIR: <b>{esc(v['stir'])}</b>")
    if v["ishtirokchi_fio"]:
        lines.append(f"• Ta'sischi: <b>{esc(v['ishtirokchi_fio'])}</b>")
    if v["direktor_fio"]:
        lines.append(f"• Direktor: <b>{esc(v['direktor_fio'])}</b>")
    if v["eski_fond"]:
        lines.append(f"• Amaldagi ustav fondi: {_money(v['eski_fond'])}" + (" <i>(hisoblandi)</i>" if "eski_fond" in comp else ""))
    if v["hissa"]:
        lines.append(f"• Qo'shimcha hissa: {_money(v['hissa'])}" + (" <i>(hisoblandi)</i>" if "hissa" in comp else ""))
    if v["yangi_fond"]:
        lines.append(f"• Yangi ustav fondi: {_money(v['yangi_fond'])}" + (" <i>(hisoblandi)</i>" if "yangi_fond" in comp else ""))
    if v["qaror_raqami"]:
        lines.append(f"• Qaror raqami: <b>{esc(v['qaror_raqami'])}</b>")
    lines.append(f"• Qaror sanasi: <b>{esc(v['sana'])}</b>" + (" <i>(bugun, standart)</i>" if "sana" in dflt else ""))
    if v["hudud"]:
        lines.append(f"• Hudud: <b>{esc(v['hudud'])}</b>")
    if v["yuridik_manzil"]:
        lines.append(f"• Yuridik manzil: <b>{esc(v['yuridik_manzil'])}</b>")
    if v["kadastr_raqami"]:
        lines.append(f"• Kadastr: <b>{esc(v['kadastr_raqami'])}</b>")
    if v["asosiy_faoliyat"]:
        lines.append(f"• Asosiy faoliyat: <b>{esc(v['asosiy_faoliyat'])}</b>")
    if v["qoshimcha_faoliyat"]:
        lines.append("• Qo'shimcha faoliyat: " + "; ".join(f"<b>{esc(x)}</b>" for x in v["qoshimcha_faoliyat"]))
    lines.append(f"• Muddat: <b>{v['muddat_son']} kun</b>" + (" <i>(standart)</i>" if "muddat_son" in dflt else ""))
    return "\n".join(lines)


def form_prefill(draft: dict, today: date | None = None) -> dict:
    """WebApp formasini oldindan to'ldirish uchun ma'lumot (maxfiy maydonlarsiz)."""
    view = build_view(draft.get("facts", {}), today)
    v = view["v"]
    ent = draft.get("entity") or {}
    out = {
        "korxona_nomi": v["korxona_nomi"], "korxona_nomi_ru": ent.get("korxona_nomi_ru"),
        "stir": v["stir"] or ent.get("stir"), "hudud": v["hudud"] or ent.get("hudud"),
        "yuridik_manzil": v["yuridik_manzil"] or ent.get("yuridik_manzil"),
        "kadastr_raqami": v["kadastr_raqami"] or ent.get("kadastr_raqami"),
        "asosiy_faoliyat": v["asosiy_faoliyat"] or ent.get("asosiy_faoliyat"),
        "qoshimcha_faoliyat": v["qoshimcha_faoliyat"] or ent.get("qoshimcha_faoliyat") or [],
        "ishtirokchi_fio": v["ishtirokchi_fio"],
        "direktor_fio": v["direktor_fio"] or ent.get("direktor_fio"),
        "qaror_raqami": v["qaror_raqami"], "sana": v["sana"],
        "eski_fond": v["eski_fond"], "hissa": v["hissa"], "muddat_son": v["muddat_son"],
    }
    return {k: val for k, val in out.items() if val not in (None, "")}
