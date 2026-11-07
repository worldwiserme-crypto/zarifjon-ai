import base64, io, re, logging
from docx import Document
from docx.shared import Pt, Cm, Twips
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from lxml import etree
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

F   = "Times New Roman"
FS  = Pt(11)
F14 = Pt(14)
F12 = Pt(12)

TAB_POS_TWIPS = 4228            # 7.46 sm
WORK_INDENT = Cm(2.62)
LABEL_SPACE = Pt(8)
WORK_SPACE = Pt(4)


# ──────────────────────────────────────────────────────────────
#  LOTIN → KIRILL
# ──────────────────────────────────────────────────────────────
def _is_cyrillic_char(c: str) -> bool:
    return '\u0400' <= c <= '\u04FF'

def _has_cyrillic(text: str) -> bool:
    return any(_is_cyrillic_char(c) for c in text)

def _normalize_apostrophe(text: str) -> str:
    for ch in ['\u2018', '\u2019', '\u02BC', '\u02BB', '\u0060', '\u00B4', '\u0027']:
        text = text.replace(ch, "'")
    return text

_DIGRAPHS = [
    ('SH', 'Ш'), ('CH', 'Ч'), ('NG', 'НГ'), ('TS', 'Ц'),
    ('YA', 'Я'), ('YO', 'Ё'), ('YU', 'Ю'), ('YE', 'Е'),
    ('Sh', 'Ш'), ('Ch', 'Ч'), ('Ng', 'Нг'), ('Ts', 'Ц'),
    ('Ya', 'Я'), ('Yo', 'Ё'), ('Yu', 'Ю'), ('Ye', 'Е'),
    ('sh', 'ш'), ('ch', 'ч'), ('ng', 'нг'), ('ts', 'ц'),
    ('ya', 'я'), ('yo', 'ё'), ('yu', 'ю'), ('ye', 'е'),
]
_APOS_PAIRS = [("O'", 'Ў'), ("G'", 'Ғ'), ("o'", 'ў'), ("g'", 'ғ')]
_SINGLES = {
    'A': 'А', 'B': 'Б', 'D': 'Д', 'E': 'Е', 'F': 'Ф', 'G': 'Г',
    'H': 'Ҳ', 'I': 'И', 'J': 'Ж', 'K': 'К', 'L': 'Л', 'M': 'М',
    'N': 'Н', 'O': 'О', 'P': 'П', 'Q': 'Қ', 'R': 'Р', 'S': 'С',
    'T': 'Т', 'U': 'У', 'V': 'В', 'X': 'Х', 'Y': 'Й', 'Z': 'З',
    'a': 'а', 'b': 'б', 'd': 'д', 'e': 'е', 'f': 'ф', 'g': 'г',
    'h': 'ҳ', 'i': 'и', 'j': 'ж', 'k': 'к', 'l': 'л', 'm': 'м',
    'n': 'н', 'o': 'о', 'p': 'п', 'q': 'қ', 'r': 'р', 's': 'с',
    't': 'т', 'u': 'у', 'v': 'в', 'x': 'х', 'y': 'й', 'z': 'з',
    "'": 'ъ',
}

def _word_lat_to_cyr(word: str) -> str:
    if _has_cyrillic(word):
        return word
    s = _normalize_apostrophe(word)
    for lat, cyr in _APOS_PAIRS:
        s = s.replace(lat, cyr)
    for lat, cyr in _DIGRAPHS:
        s = s.replace(lat, cyr)

    out = []
    for i, ch in enumerate(s):
        # So'z boshidagi E/e -> Э/э (Эшматов, этган)
        if ch in ('E', 'e') and (i == 0 or not s[i - 1].isalpha()):
            out.append('Э' if ch == 'E' else 'э')
        else:
            out.append(_SINGLES.get(ch, ch))
    return ''.join(out)


def lat_to_cyr(text: str) -> str:
    if not text:
        return text
    cyr_count = sum(1 for c in text if _is_cyrillic_char(c))
    lat_count = sum(1 for c in text if c.isalpha() and not _is_cyrillic_char(c))
    if cyr_count > lat_count:
        return text
    parts = re.split(r'(\s+)', text)
    return ''.join(_word_lat_to_cyr(p) if p.strip() else p for p in parts)


def apply_script(data: dict, script: str) -> dict:
    if script != 'cyr':
        return data
    TEXT_FIELDS = [
        'fullname', 'birthplace', 'nationality', 'party',
        'edu_level', 'university', 'speciality',
        'science_degree', 'science_title', 'military_rank',
        'langs', 'awards', 'departmental_awards', 'deputy',
        'address', 'current_job', 'job_year',
    ]
    result = dict(data)
    for field in TEXT_FIELDS:
        val = result.get(field)
        if isinstance(val, str):
            result[field] = lat_to_cyr(val)
        elif isinstance(val, list):
            result[field] = [lat_to_cyr(v) if isinstance(v, str) else v for v in val]
    result['work_history'] = [
        {k: lat_to_cyr(v) if isinstance(v, str) else v for k, v in w.items()}
        for w in result.get('work_history', []) if isinstance(w, dict)
    ]
    result['relatives'] = [
        {k: lat_to_cyr(v) if isinstance(v, str) else v for k, v in r.items()}
        for r in result.get('relatives', []) if isinstance(r, dict)
    ]
    return result


# ──────────────────────────────────────────────────────────────
#  FONT / PARAGRAF YORDAMCHILARI
# ──────────────────────────────────────────────────────────────
def _set_rfonts(r_pr, name=F):
    rFonts = r_pr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = OxmlElement('w:rFonts')
        r_pr.insert(0, rFonts)
    for attr in ('ascii', 'hAnsi', 'cs', 'eastAsia'):
        rFonts.set(qn(f'w:{attr}'), name)


def _font(run, bold=False, size=None):
    run.font.name = F
    _set_rfonts(run._element.get_or_add_rPr())
    run.font.size = size or FS
    run.font.bold = bold


def _run(p, text, bold=False, size=None):
    r = p.add_run(text)
    _font(r, bold=bold, size=size)
    return r


def _add_tab_stop(p, pos_twips):
    # python-docx API: w:tabs elementini sxemadagi to'g'ri joyga qo'yadi
    # (qo'lda append qilish Word'da "buzilgan fayl" xatosini berishi mumkin)
    p.paragraph_format.tab_stops.add_tab_stop(Twips(pos_twips))


# ──────────────────────────────────────────────────────────────
#  RASM: har qanday formatni 3x4 JPEG ga keltirish
# ──────────────────────────────────────────────────────────────
def prepare_photo(photo_b64: str) -> bytes | None:
    try:
        raw = base64.b64decode(photo_b64.split(",")[-1])
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")

        w, h = img.size
        target = 3 / 4
        if w / h > target:
            nw = int(h * target)
            left = (w - nw) // 2
            img = img.crop((left, 0, left + nw, h))
        else:
            nh = int(w / target)
            top = int((h - nh) * 0.2)      # yuzni ushlab qolish uchun yuqoriga siljitilgan
            img = img.crop((0, top, w, top + nh))

        if img.size[0] > 600:
            img = img.resize((600, 800), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        return buf.getvalue()
    except Exception as e:
        logger.warning(f"Rasmni qayta ishlab bo'lmadi: {e}")
        return None


def add_floating_image(paragraph, image_bytes, width_cm=3.0, height_cm=4.0):
    run = paragraph.add_run()
    run.add_picture(io.BytesIO(image_bytes), width=Cm(width_cm), height=Cm(height_cm))

    inline = run._element.xpath('.//wp:inline')
    if not inline:
        return
    inline = inline[0]

    cx = str(int(Cm(width_cm)))
    cy = str(int(Cm(height_cm)))
    blip = inline.xpath('.//a:blip')
    r_embed = blip[0].get(qn('r:embed')) if blip else ""

    anchor_xml = f'''<wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
    xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
    xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"
    xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    behindDoc="0" distT="0" distB="0" distL="114300" distR="0"
    simplePos="0" locked="0" layoutInCell="1" allowOverlap="1" relativeHeight="2">
  <wp:simplePos x="0" y="0"/>
  <wp:positionH relativeFrom="margin"><wp:align>right</wp:align></wp:positionH>
  <wp:positionV relativeFrom="margin"><wp:align>top</wp:align></wp:positionV>
  <wp:extent cx="{cx}" cy="{cy}"/>
  <wp:effectExtent l="0" t="0" r="0" b="0"/>
  <wp:wrapSquare wrapText="bothSides"/>
  <wp:docPr id="100" name="Photo1"/>
  <wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>
  <a:graphic>
    <a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
      <pic:pic>
        <pic:nvPicPr>
          <pic:cNvPr id="100" name="Photo1"/>
          <pic:cNvPicPr><a:picLocks noChangeAspect="1" noChangeArrowheads="1"/></pic:cNvPicPr>
        </pic:nvPicPr>
        <pic:blipFill>
          <a:blip r:embed="{r_embed}"/>
          <a:stretch><a:fillRect/></a:stretch>
        </pic:blipFill>
        <pic:spPr bwMode="auto">
          <a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>
          <a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
        </pic:spPr>
      </pic:pic>
    </a:graphicData>
  </a:graphic>
</wp:anchor>'''
    inline.getparent().replace(inline, etree.fromstring(anchor_xml))


# ──────────────────────────────────────────────────────────────
#  JADVAL YORDAMCHILARI
# ──────────────────────────────────────────────────────────────
def _cell_borders(cell):
    tcPr = cell._tc.get_or_add_tcPr()
    for old in tcPr.findall(qn("w:tcBorders")):
        tcPr.remove(old)
    cb = OxmlElement("w:tcBorders")
    for s in ["top", "left", "bottom", "right"]:
        b = OxmlElement(f"w:{s}")
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), "4")
        b.set(qn("w:space"), "0")
        b.set(qn("w:color"), "000000")
        cb.append(b)
    # tcBorders tcW dan keyin, shd/vAlign dan oldin turishi shart
    tcW = tcPr.find(qn("w:tcW"))
    if tcW is not None:
        tcW.addnext(cb)
    else:
        tcPr.insert(0, cb)


def _cell_para(cell, text, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, size=None):
    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(1)
    _run(p, text or "—", bold=bold, size=size or FS)


def _fmt_work_line(w, L):
    f, t = w.get("from", ""), w.get("to", "")
    org, pos = w.get("org", ""), w.get("pos", "")
    hv_variants = ("h.v.", "х.в.", "х.в", "ҳ.в.", "ҳ.в", "hozirgi vaqtgacha")
    if f and t and t.lower() not in hv_variants:
        prefix = L(f"{f}-{t} yy. - ", f"{f}-{t} йй. - ")
    elif f and t:
        prefix = L(f"{f} y. -  h.v.  - ", f"{f} й. -  ҳ.в.  - ")
    elif f:
        prefix = L(f"{f} y. - ", f"{f} й. - ")
    else:
        prefix = ""
    body = org + (f" {pos}" if pos else "")
    return prefix + body


# ──────────────────────────────────────────────────────────────
#  ASOSIY GENERATOR
# ──────────────────────────────────────────────────────────────
def generate(data: dict, output_path: str, script: str = 'lat'):
    data = apply_script(data, script)
    doc = Document()

    sec = doc.sections[0]
    sec.page_width = Cm(21)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(1.5)
    sec.bottom_margin = Cm(1.0)
    sec.left_margin = Cm(2.0)
    sec.right_margin = Cm(1.0)

    doc.styles["Normal"].font.name = F
    doc.styles["Normal"].font.size = FS
    _set_rfonts(doc.styles["Normal"]._element.get_or_add_rPr())

    fullname = data.get("fullname", "")
    job_year = data.get("job_year", "")
    current_job = data.get("current_job", "")
    photo_b64 = data.get("photo_base64", "")

    bd = data.get("birthdate", "")
    if bd and "-" in bd:
        try:
            y, m, d = bd.split("-")
            bd = f"{d}.{m}.{y}"
        except ValueError:
            pass
    langs = data.get("langs", [])
    langs_str = ", ".join(langs) if isinstance(langs, list) else str(langs)

    IS_CYR = script == "cyr"
    YOQ = "йўқ" if IS_CYR else "yo'q"
    def L(lat, cyr): return cyr if IS_CYR else lat

    # ═══ 1-SAHIFA ═══
    p0 = doc.add_paragraph()
    p0.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p0.paragraph_format.space_before = Pt(0)
    p0.paragraph_format.space_after = Pt(0)
    if photo_b64:
        img_bytes = prepare_photo(photo_b64)
        if img_bytes:
            try:
                add_floating_image(p0, img_bytes, width_cm=3.0, height_cm=4.0)
            except Exception as e:
                logger.warning(f"Rasmni joylab bo'lmadi: {e}")
    _run(p0, L("MA'LUMOTNOMA", "МАЪЛУМОТНОМА"), bold=True, size=F14)

    p1 = doc.add_paragraph()
    p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p1.paragraph_format.space_before = Pt(0)
    p1.paragraph_format.space_after = Pt(0)
    _run(p1, fullname, bold=True, size=F14)

    doc.add_paragraph().paragraph_format.space_before = Pt(0)

    for txt in (job_year, current_job):
        if txt:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            _run(p, txt, size=FS)

    def add_label_row(l1, l2=None):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = LABEL_SPACE
        p.paragraph_format.space_after = Pt(0)
        _add_tab_stop(p, TAB_POS_TWIPS)
        _run(p, l1, bold=True)
        if l2:
            _run(p, "\t")
            _run(p, l2, bold=True)

    def _hang_to_tab(p):
        # Uzun matn keyingi qatorga o'tsa, 2-ustun chizig'idan davom etadi
        p.paragraph_format.left_indent = Twips(TAB_POS_TWIPS)
        p.paragraph_format.first_line_indent = Twips(-TAB_POS_TWIPS)

    def add_value_row(v1, v2=None):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        if v2 is not None:
            _hang_to_tab(p)
        _add_tab_stop(p, TAB_POS_TWIPS)
        _run(p, v1 or "—")
        if v2 is not None:
            _run(p, "\t")
            _run(p, v2 or "—")

    def add_inline_pair(label, val):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = LABEL_SPACE
        p.paragraph_format.space_after = Pt(0)
        _hang_to_tab(p)
        _add_tab_stop(p, TAB_POS_TWIPS)
        _run(p, label, bold=True)
        _run(p, "\t")
        _run(p, val or "—")

    def add_full_label(label):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = LABEL_SPACE
        p.paragraph_format.space_after = Pt(0)
        _run(p, label, bold=True)

    def add_full_value(val, hanging=None):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        if hanging:
            p.paragraph_format.left_indent = hanging
            p.paragraph_format.first_line_indent = -hanging
        _run(p, val or "—")

    add_label_row(L("Tug'ilgan yili:", "Туғилган йили:"), L("Tug'ilgan joyi:", "Туғилган жойи:"))
    add_value_row(bd, data.get("birthplace", ""))

    add_label_row(L("Millati:", "Миллати:"), L("Partiyaviyligi:", "Партиявийлиги:"))
    add_value_row(data.get("nationality", "o'zbek"), data.get("party", YOQ))

    add_label_row(L("Ma'lumoti:", "Маълумоти:"), L("Tamomlagan:", "Тамомлаган:"))
    add_value_row(data.get("edu_level", ""), data.get("university", ""))

    add_inline_pair(L("Ma'lumoti bo'yicha mutaxassisligi:", "Маълумоти бўйича мутахассислиги:"),
                    data.get("speciality", "") or "—")

    add_label_row(L("Ilmiy darajasi:", "Илмий даражаси:"), L("Ilmiy unvoni:", "Илмий унвони:"))
    add_value_row(data.get("science_degree", YOQ), data.get("science_title", YOQ))

    add_label_row(L("Qaysi chet tillarini biladi:", "Қайси чет тилларини билади:"),
                  L("Harbiy (maxsus) unvoni:", "Ҳарбий (махсус) унвони:"))
    add_value_row(langs_str or YOQ, data.get("military_rank", YOQ))

    add_full_label(L("Davlat mukofotlari va premiyalari bilan taqdirlangan (qanaqa):",
                     "Давлат мукофотлари ва премиялари билан тақдирланганми (қанақа):"))
    add_full_value(data.get("awards", YOQ))

    add_full_label(L("Idoraviy mukofotlar bilan taqdirlangan (qanaqa):",
                     "Идоравий мукофотлар билан тақдирланганми (қанақа):"))
    add_full_value(data.get("departmental_awards", YOQ))

    add_full_label(L("Xalq deputatlari, respublika, viloyat, shahar va tuman Kengashi deputatimi yoki boshqa",
                     "Халқ депутатлари, республика, вилоят, шаҳар ва туман Кенгаши депутатими ёки бошқа"))
    p_dep2 = doc.add_paragraph()
    p_dep2.paragraph_format.space_before = Pt(0)
    p_dep2.paragraph_format.space_after = Pt(0)
    _run(p_dep2, L("saylanadigan organlarning a'zosimi (to'liq ko'rsatilishi lozim):",
                   "сайланадиган органларнинг аъзосими (тўлиқ кўрсатилиши лозим):"), bold=True)
    add_full_value(data.get("deputy", YOQ), hanging=Cm(2.49))

    # ═══ MEHNAT FAOLIYATI ═══
    p_mf = doc.add_paragraph()
    p_mf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_mf.paragraph_format.space_before = Pt(6)
    p_mf.paragraph_format.space_after = Pt(0)
    _run(p_mf, L("MEHNAT FAOLIYATI", "МЕҲНАТ ФАОЛИЯТИ"), bold=True, size=F14)

    for w in data.get("work_history", []):
        line = _fmt_work_line(w, L) if isinstance(w, dict) else str(w)
        if line.strip():
            p = doc.add_paragraph()
            p.paragraph_format.space_before = WORK_SPACE
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.left_indent = WORK_INDENT
            p.paragraph_format.first_line_indent = -WORK_INDENT
            _run(p, line)

    phones = data.get("phones", {})
    tel = []
    if phones.get("me"):     tel.append(phones["me"])
    if phones.get("father"): tel.append(L("ota: ", "ота: ") + phones["father"])
    if phones.get("mother"): tel.append(L("ona: ", "она: ") + phones["mother"])
    if tel:
        p_tel = doc.add_paragraph()
        p_tel.paragraph_format.space_before = Pt(10)
        p_tel.paragraph_format.space_after = Pt(0)
        _run(p_tel, L("Tel.: ", "Тел.: ") + "     ".join(tel), bold=True)

    # ═══ 2-SAHIFA: QARINDOSHLAR ═══
    doc.add_page_break()

    p_rel_title = doc.add_paragraph()
    p_rel_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_rel_title.paragraph_format.space_before = Pt(0)
    p_rel_title.paragraph_format.space_after = Pt(0)
    _run(p_rel_title, fullname + L("ning yaqin qarindoshlari haqida", "нинг яқин қариндошлари ҳақида"),
         bold=True, size=F12)

    p_rel_sub = doc.add_paragraph()
    p_rel_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_rel_sub.paragraph_format.space_before = Pt(0)
    p_rel_sub.paragraph_format.space_after = Pt(6)
    _run(p_rel_sub, L("MA'LUMOT", "МАЪЛУМОТ"), bold=True, size=F12)

    relatives = data.get("relatives", [])
    if relatives:
        rt = doc.add_table(rows=1, cols=5)
        rt.style = "Table Grid"
        rt.alignment = WD_TABLE_ALIGNMENT.CENTER
        rt.autofit = False
        # Jami = 18.0 sm (sahifa ish kengligi: 21 - 2 - 1)
        widths = [Cm(2.6), Cm(3.6), Cm(3.3), Cm(4.7), Cm(3.8)]
        for i, w in enumerate(widths):
            rt.columns[i].width = w

        headers = (["Қариндош-\nлиги", "Фамилияси, исми\nва отасининг исми",
                    "Туғилган йили\nва жойи", "Иш жойи ва лавозими", "Турар жойи"] if IS_CYR else
                   ["Qarindosh-\nligi", "Familiyasi, ismi\nva otasining ismi",
                    "Tug'ilgan yili\nva joyi", "Ish joyi va lavozimi", "Turar joyi"])

        for i, h in enumerate(headers):
            rt.cell(0, i).width = widths[i]
            _cell_borders(rt.cell(0, i))
            _cell_para(rt.cell(0, i), h, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)

        for rel in relatives:
            row = rt.add_row()
            byear, bplace = rel.get("byear", ""), rel.get("bplace", "")
            if byear and bplace:
                birth = L(f"{byear} yil,\n{bplace}", f"{byear} йил,\n{bplace}")
            else:
                birth = byear or bplace
            vals = [rel.get("rel", ""), rel.get("fio", ""), birth, rel.get("job", ""), rel.get("addr", "")]
            for i, v in enumerate(vals):
                row.cells[i].width = widths[i]
                _cell_borders(row.cells[i])
                if i == 0:
                    _cell_para(row.cells[i], v, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
                elif i == 2:
                    _cell_para(row.cells[i], v, align=WD_ALIGN_PARAGRAPH.CENTER)
                else:
                    _cell_para(row.cells[i], v)

    doc.save(output_path)
