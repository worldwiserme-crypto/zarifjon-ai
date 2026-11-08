"""Pereregistratsiya: MChJ (yagona ishtirokchi) ustav fondini oshirish.
Modul: son->so'z, tekshiruvlar (validatsiya), kontekst yig'ish, shablonni to'ldirish.
AI hech qachon bu yerdagi hisob-kitoblarni bajarmaydi — hammasi oddiy kod."""
import re
from datetime import date, datetime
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
    if t: parts.append(_TENS[t])
    if o: parts.append(_ONES[o])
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

# ───────────── TEKSHIRUVLAR ─────────────
class ValidationError(ValueError):
    pass

_MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun",
           "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"]

def clean_digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")

def validate(d: dict) -> list[str]:
    """Xatolar ro'yxatini qaytaradi (bo'sh ro'yxat = hammasi joyida)."""
    e = []
    if not (d.get("korxona_nomi") or "").strip(): e.append("Korxona nomi kiritilmagan")
    if not (d.get("ishtirokchi_fio") or "").strip(): e.append("Ishtirokchi F.I.Sh. kiritilmagan")
    if not (d.get("direktor_fio") or "").strip(): e.append("Direktor F.I.Sh. kiritilmagan")
    if not re.fullmatch(r"[A-Z]{2}\s?\d{7}", (d.get("pasport_seriya_raqam") or "").strip().upper()):
        e.append("Pasport/ID: 2 ta lotin harfi + 7 ta raqam bo'lishi kerak (masalan AA 1234567)")
    if len(clean_digits(d.get("jshshir"))) != 14:
        e.append("JShShIR aniq 14 ta raqam bo'lishi kerak")
    stir = d.get("stir")
    if stir and len(clean_digits(stir)) != 9:
        e.append("STIR aniq 9 ta raqam bo'lishi kerak")
    for key, label in (("eski_fond", "Eski ustav fondi"), ("hissa", "Qo'shimcha hissa")):
        v = d.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
            e.append(f"{label}: musbat butun son kerak")
    for key in ("sana", "pasport_berilgan_sana", "tugilgan_sana"):
        if not isinstance(d.get(key), date):
            e.append(f"{key}: sana kerak")
    if isinstance(d.get("sana"), date) and d["sana"] > date.today().replace(year=date.today().year + 1):
        e.append("Qaror sanasi juda uzoq kelajakda")
    if d.get("hissa_turi", "pul") not in ("pul", "mol-mulk"):
        e.append("Hissa turi: 'pul' yoki 'mol-mulk'")
    if d.get("muddat_son") is not None and (not isinstance(d["muddat_son"], int) or d["muddat_son"] <= 0):
        e.append("Muddat: musbat butun son kerak")
    return e

# ───────────── KONTEKST ─────────────
def norm_apos(t: str) -> str:
    """o', g' (har qanday apostrof) -> o‘ g‘ ; boshqa apostroflar -> ’ (shablon bilan bir xil)."""
    t = re.sub(r"([OoGg])['`ʻʼ’‘´]", lambda m: m.group(1) + "‘", t)
    return re.sub(r"['`ʼ´]", "’", t)

def _norm_ctx(v):
    if isinstance(v, str): return norm_apos(v)
    if isinstance(v, list): return [_norm_ctx(i) for i in v]
    return v

def _date_dmy(x: date) -> str:
    return x.strftime("%d.%m.%Y")

def build_context(d: dict, apos: str = "'") -> dict:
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
        "hissa_usuli": d.get("hissa_usuli") or "pul mablag'larini Jamiyatning hisob-kitob raqamiga o'tkazish yo'li bilan".replace("'", apos),
        "hissa_mol_mulk": turi == "mol-mulk",
        "muddat": muddat,
    }
    return {k: _norm_ctx(v) for k, v in ctx.items()}

def render(template_path: str, ctx: dict, out_path: str):
    tpl = DocxTemplate(template_path)
    tpl.render(ctx, autoescape=True)
    tpl.save(out_path)

def render_package(d: dict, qaror_tpl: str, ustav_tpl: str, out_dir: str) -> list[str]:
    import os
    os.makedirs(out_dir, exist_ok=True)
    out = []
    for tpl, name, apos in ((qaror_tpl, "qaror.docx", "‘"), (ustav_tpl, "ustav.docx", "‘")):
        ctx = build_context(d, apos=apos)
        p = os.path.join(out_dir, name)
        render(tpl, ctx, p)
        out.append(p)
    return out
