"""Pereregistratsiya: MChJ (yagona ishtirokchi) ustav fondini oshirish.
Modul: son->so'z, WebApp ma'lumotini o'qish, tekshiruvlar, kontekst yig'ish, shablonni to'ldirish.
AI hech qachon bu yerdagi hisob-kitoblarni bajarmaydi — hammasi oddiy kod."""
import re
from datetime import date, datetime, timedelta
from docxtpl import DocxTemplate

# ───────────── SON -> SO'Z (o'zbekcha, lotin) ─────────────
_ONES = ["", "bir", "ikki", "uch", "to'rt", "besh", "olti", "yetti", "sakkiz", "to'qqiz"]
_TENS = ["", "o'n", "yigirma", "o'ttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson", "to'qson"]
_SCALES = [(10**12, "trillion"), (10**9, "milliard"), (10**6, "million"), (10**3, "ming")]


def _below_1000(n: int) -> str:
    parts = []
    h, r = divmod(n, 100)
    if h:
        parts += [_ONES[h], "yuz"]
    t, o = divmod(r, 10)
    if t:
        parts.append(_TENS[t])
    if o:
        parts.append(_ONES[o])
    return " ".join(parts)


def number_to_words(n: int, apos: str = "'") -> str:
    """50000000 -> 'ellik million'. 100 -> 'bir yuz', 1000 -> 'bir ming'."""
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise ValueError("Son butun va manfiy bo'lmasligi kerak")
    if n == 0:
        return "nol"
    parts = []
    for val, name in _SCALES:
        q, n = divmod(n, val)
        if q:
            parts += [_below_1000(q), name]
    if n:
        parts.append(_below_1000(n))
    return " ".join(parts).replace("'", apos)


def fmt_sum(n: int) -> str:
    return f"{n:,}".replace(",", " ")


# ───────────── MATN TOZALASH ─────────────
class ValidationError(ValueError):
    pass


_MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun",
           "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"]
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def clean_digits(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def clean_text(s, maxlen: int = 300) -> str:
    """Boshqaruv belgilarini olib tashlaydi (XML'ni buzmasligi uchun), bo'shliqlarni yig'adi."""
    s = _CTRL.sub(" ", str(s if s is not None else ""))
    return re.sub(r"\s+", " ", s).strip()[:maxlen]


def norm_apos(t: str) -> str:
    """o', g' (har qanday apostrof) -> o‘ g‘ ; boshqa apostroflar -> ’ (shablon bilan bir xil)."""
    t = re.sub(r"([OoGg])['`ʻʼ’‘´]", lambda m: m.group(1) + "‘", t)
    return re.sub(r"['`ʼ´]", "’", t)


def _norm_ctx(v):
    if isinstance(v, str):
        return norm_apos(v)
    if isinstance(v, list):
        return [_norm_ctx(i) for i in v]
    return v


# ───────────── WEBAPP MA'LUMOTINI O'QISH ─────────────
def _to_int(v, label: str) -> int:
    d = clean_digits(v)
    if not d:
        raise ValidationError(f"{label}: son kiriting")
    if len(d) > 15:
        raise ValidationError(f"{label}: son juda katta")
    return int(d)


def _to_date(v, label: str) -> date:
    try:
        return datetime.strptime(str(v or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError(f"{label}: sana noto'g'ri")


def from_webapp(p) -> dict:
    """WebApp'dan kelgan xom JSON -> ichki ma'lumot (sana, son turlari bilan)."""
    if not isinstance(p, dict):
        raise ValidationError("Ma'lumot noto'g'ri formatda")
    s = lambda k, n=300: clean_text(p.get(k), n)
    faoliyat = p.get("qoshimcha_faoliyat")
    faoliyat = faoliyat if isinstance(faoliyat, list) else []
    hujjat = s("hujjat_turi", 20)
    if hujjat not in ("pasport", "ID-karta"):
        raise ValidationError("Hujjat turi: 'pasport' yoki 'ID-karta' tanlang")
    return {
        "korxona_nomi": s("korxona_nomi", 150),
        "korxona_nomi_ru": s("korxona_nomi_ru", 150),
        "hudud": s("hudud", 100),
        "stir": clean_digits(p.get("stir"))[:9],
        "yuridik_manzil": s("yuridik_manzil", 300),
        "kadastr_raqami": s("kadastr_raqami", 50),
        "asosiy_faoliyat": s("asosiy_faoliyat", 300),
        "qoshimcha_faoliyat": [t for t in (clean_text(x, 300) for x in faoliyat[:40]
                                           if isinstance(x, str)) if t],
        "direktor_fio": s("direktor_fio", 150),
        "qaror_raqami": s("qaror_raqami", 30),
        "sana": _to_date(p.get("sana"), "Qaror sanasi"),
        "ishtirokchi_fio": s("ishtirokchi_fio", 150),
        "hujjat_turi": hujjat,
        "pasport_seriya_raqam": s("pasport_seriya_raqam", 20).upper(),
        "pasport_berilgan_sana": _to_date(p.get("pasport_berilgan_sana"), "Pasport berilgan sana"),
        "pasport_bergan_organ": s("pasport_bergan_organ", 200),
        "tugilgan_sana": _to_date(p.get("tugilgan_sana"), "Tug'ilgan sana"),
        "jshshir": clean_digits(p.get("jshshir"))[:20],
        "ishtirokchi_manzil": s("ishtirokchi_manzil", 300),
        "eski_fond": _to_int(p.get("eski_fond"), "Eski ustav fondi"),
        "hissa": _to_int(p.get("hissa"), "Qo'shimcha hissa"),
        "hissa_turi": "pul",                      # 1-versiya: faqat pul
        "muddat_son": _to_int(p.get("muddat_son") or 30, "Muddat"),
        "muddat_birlik": "kun",
    }


ENTITY_KEYS = ("korxona_nomi", "korxona_nomi_ru", "hudud", "stir", "yuridik_manzil",
               "kadastr_raqami", "asosiy_faoliyat", "qoshimcha_faoliyat", "direktor_fio")


def entity_data(d: dict) -> dict:
    """Bazaga saqlanadigan qism: faqat korxona. Ishtirokchining pasport/JShShIR/manzili YO'Q."""
    return {k: d.get(k) for k in ENTITY_KEYS}


# ───────────── TEKSHIRUVLAR ─────────────
def validate(d: dict, today: date | None = None) -> list[str]:
    """Xatolar ro'yxatini qaytaradi (bo'sh ro'yxat = hammasi joyida)."""
    today = today or date.today()
    e = []

    def need(key, label):
        if not str(d.get(key) or "").strip():
            e.append(f"{label} kiritilmagan")

    for key, label in (("korxona_nomi", "Korxona nomi"), ("hudud", "Hudud"),
                       ("qaror_raqami", "Qaror raqami"), ("yuridik_manzil", "Yuridik manzil"),
                       ("asosiy_faoliyat", "Asosiy faoliyat turi"),
                       ("ishtirokchi_manzil", "Ishtirokchining yashash manzili"),
                       ("pasport_bergan_organ", "Pasportni bergan organ")):
        need(key, label)
    for key, label in (("ishtirokchi_fio", "Ishtirokchi F.I.Sh."), ("direktor_fio", "Direktor F.I.Sh.")):
        if len(str(d.get(key) or "").split()) < 2:
            e.append(f"{label}: familiya va ismni to'liq kiriting")

    if not re.fullmatch(r"[A-Z]{2}\s?\d{7}", str(d.get("pasport_seriya_raqam") or "").strip().upper()):
        e.append("Pasport/ID: 2 ta lotin harfi + 7 ta raqam bo'lishi kerak (masalan AA 1234567)")
    if len(clean_digits(d.get("jshshir"))) != 14:
        e.append("JShShIR aniq 14 ta raqam bo'lishi kerak")
    if len(clean_digits(d.get("stir"))) != 9:
        e.append("STIR aniq 9 ta raqam bo'lishi kerak")

    for key, label in (("eski_fond", "Eski ustav fondi"), ("hissa", "Qo'shimcha hissa")):
        v = d.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
            e.append(f"{label}: musbat butun son kerak")

    for key, label in (("sana", "Qaror sanasi"), ("pasport_berilgan_sana", "Pasport berilgan sana"),
                       ("tugilgan_sana", "Tug'ilgan sana")):
        if not isinstance(d.get(key), date):
            e.append(f"{label}: sana kerak")
    sana, tug, bers = d.get("sana"), d.get("tugilgan_sana"), d.get("pasport_berilgan_sana")
    if isinstance(sana, date) and sana > today + timedelta(days=366):
        e.append("Qaror sanasi juda uzoq kelajakda")
    if isinstance(tug, date) and (tug >= today or tug.year < 1900):
        e.append("Tug'ilgan sana noto'g'ri")
    if isinstance(bers, date) and bers > today:
        e.append("Pasport berilgan sana kelajakda bo'lishi mumkin emas")
    if isinstance(bers, date) and isinstance(tug, date) and bers <= tug:
        e.append("Pasport berilgan sana tug'ilgan sanadan keyin bo'lishi kerak")

    if d.get("hissa_turi", "pul") not in ("pul", "mol-mulk"):
        e.append("Hissa turi: 'pul' yoki 'mol-mulk'")
    ms = d.get("muddat_son")
    if ms is not None and (not isinstance(ms, int) or ms <= 0):
        e.append("Muddat: musbat butun son kerak")
    return e


# ───────────── KONTEKST ─────────────
def _date_dmy(x: date) -> str:
    return x.strftime("%d.%m.%Y")


def build_context(d: dict, apos: str = "‘") -> dict:
    errs = validate(d)
    if errs:
        raise ValidationError("; ".join(errs))
    eski, hissa = d["eski_fond"], d["hissa"]
    yangi = eski + hissa
    s: date = d["sana"]
    turi = d.get("hissa_turi", "pul")
    unit = d.get("muddat_birlik", "kun")
    muddat_son = d.get("muddat_son", 30)
    muddat = (f"{muddat_son} ({number_to_words(muddat_son, apos)}) kalendar kuni" if unit == "kun"
              else f"{muddat_son} ({number_to_words(muddat_son, apos)}) oy")
    ctx = {
        "korxona_nomi": d["korxona_nomi"].strip().strip("«»\"“”"),
        "korxona_nomi_ru": (d.get("korxona_nomi_ru") or d["korxona_nomi"]).strip().strip("«»\"“”"),
        "hudud": d["hudud"].strip(),
        "qaror_raqami": str(d["qaror_raqami"]).strip(),
        "sana_yil": str(s.year), "sana_kun": f"{s.day:02d}", "sana_oy": _MONTHS[s.month - 1],
        "ishtirokchi_fio": d["ishtirokchi_fio"].strip(),
        "hujjat_turi": d.get("hujjat_turi", "pasport"),
        "pasport_seriya_raqam": re.sub(r"\s+", " ", d["pasport_seriya_raqam"].strip().upper()),
        "pasport_berilgan_sana": _date_dmy(d["pasport_berilgan_sana"]),
        "pasport_bergan_organ": d["pasport_bergan_organ"].strip(),
        "tugilgan_sana": _date_dmy(d["tugilgan_sana"]),
        "jshshir": clean_digits(d["jshshir"]),
        "ishtirokchi_manzil": d["ishtirokchi_manzil"].strip(),
        "direktor_fio": d["direktor_fio"].strip(),
        "yuridik_manzil": d.get("yuridik_manzil", "").strip(),
        "kadastr_raqami": d.get("kadastr_raqami", "").strip(),
        "asosiy_faoliyat": d.get("asosiy_faoliyat", "").strip(),
        "qoshimcha_faoliyat": [f.strip() for f in d.get("qoshimcha_faoliyat", []) if f.strip()],
        # hisoblanadigan maydonlar (AI emas, kod)
        "eski_fond": fmt_sum(eski), "eski_fond_soz": number_to_words(eski, apos),
        "hissa": fmt_sum(hissa), "hissa_soz": number_to_words(hissa, apos),
        "yangi_fond": fmt_sum(yangi), "yangi_fond_soz": number_to_words(yangi, apos),
        "hissa_usuli": d.get("hissa_usuli") or "pul mablag'larini Jamiyatning hisob-kitob raqamiga o'tkazish yo'li bilan",
        "hissa_mol_mulk": turi == "mol-mulk",
        "muddat": muddat,
    }
    return {k: _norm_ctx(v) for k, v in ctx.items()}


def render(template_path: str, ctx: dict, out_path: str):
    tpl = DocxTemplate(template_path)
    tpl.render(ctx, autoescape=True)
    tpl.save(out_path)


def render_package(d: dict, qaror_tpl: str, ustav_tpl: str, out_dir: str) -> list[str]:
    """[qaror.docx, ustav.docx] yo'llarini qaytaradi."""
    import os
    os.makedirs(out_dir, exist_ok=True)
    ctx = build_context(d)
    out = []
    for tpl, name in ((qaror_tpl, "qaror.docx"), (ustav_tpl, "ustav.docx")):
        p = os.path.join(out_dir, name)
        render(tpl, ctx, p)
        out.append(p)
    return out
