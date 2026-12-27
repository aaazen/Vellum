"""Replace selected prose on a copy while retaining original PDF vector graphics."""

import re
from io import BytesIO
from pathlib import Path
from provider import Problem
from functools import lru_cache
from statistics import median

import pymupdf as pdf

FONT = pdf.Font("china-s")
LATIN_FONT = None
MATH_MODE = "original"
MATH_FONTS = {}
DOC_MATH_FONTS = {}
DOC_ROLE_FONTS = {}
SCALE = 1
FACES = {
    "heiti": ("/System/Library/Fonts/STHeiti Light.ttc", "STHeitiSC-Light"),
    "songti": ("/System/Library/Fonts/Supplemental/Songti.ttc", "STSongti-SC-Regular"),
    "wenkai": ("~/.cache/babeldoc/fonts/LXGWWenKaiGB-Regular.1.520.ttf", None),
}
LATIN_FACES = {
    "times": ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", None),
    "georgia": ("/System/Library/Fonts/Supplemental/Georgia.ttf", None),
    "palatino": ("/System/Library/Fonts/Palatino.ttc", "Palatino-Roman"),
    "charter": ("/System/Library/Fonts/Supplemental/Charter.ttc", "Charter-Roman"),
    "helvetica": ("/System/Library/Fonts/HelveticaNeue.ttc", "HelveticaNeue"),
    "arial": ("/System/Library/Fonts/Supplemental/Arial.ttf", None),
    "avenir": ("/System/Library/Fonts/Avenir Next.ttc", "AvenirNext-Regular"),
    "courier": ("/System/Library/Fonts/Supplemental/Courier New.ttf", None),
}
_STIX_MATH = ("/System/Library/Fonts/Supplemental/STIXTwoMath.otf", None)
_STIX_ITAL = ("/System/Library/Fonts/Supplemental/STIXTwoText-Italic.ttf", None)
_STIX_TEXT = ("/System/Library/Fonts/Supplemental/STIXTwoText.ttf", None)
MATH_FACES = {
    "stix": (_STIX_ITAL, _STIX_TEXT, _STIX_MATH),
    "times": (
        ("/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf", None),
        ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", None),
        _STIX_MATH,
    ),
    "georgia": (
        ("/System/Library/Fonts/Supplemental/Georgia Italic.ttf", None),
        ("/System/Library/Fonts/Supplemental/Georgia.ttf", None),
        _STIX_MATH,
    ),
    "palatino": (
        ("/System/Library/Fonts/Palatino.ttc", "Palatino-Italic"),
        ("/System/Library/Fonts/Palatino.ttc", "Palatino-Roman"),
        _STIX_MATH,
    ),
    "charter": (
        ("/System/Library/Fonts/Supplemental/Charter.ttc", "Charter-Italic"),
        ("/System/Library/Fonts/Supplemental/Charter.ttc", "Charter-Roman"),
        _STIX_MATH,
    ),
}
BB_MAP = {"R": "ℝ", "Z": "ℤ", "N": "ℕ", "C": "ℂ", "Q": "ℚ", "E": "𝔼", "P": "ℙ", "F": "𝔽"}
MATH_EXTRA_CHARS = (
    " ∈×≤≥±≈≠∞∑∏∫∂∇⊕⊗⊙∪∩→←∀∃ℝℤℕℂℚ𝔼ℙ𝔽"
    "αβγδεζηθικλμνξπρστυφχψωΑΒΓΔΘΛΞΠΣΦΨΩ"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-=()[].,/:"
)
DOC_MATH_RE = re.compile(
    r"(?:cmmi|cmsy|cmex|msbm|msam|cmr[0-9]|cmmib|cmbsy|eufm|eusm|lmmath|mtmi|mtsy|mtex|"
    r"txmi|txsy|pxmi|pxsy|rtxmi|zplm|stix|cambria|dejavumath|texgyre.*math|math|symbol)",
    re.I,
)
DOC_BB_RE = re.compile(r"(?:msbm|bbm|dsrom|doublestroke)", re.I)
DOC_SYM_RE = re.compile(r"(?:cmsy|cmex|msam|mtsy|txsy|pxsy|symbol|stix.*math|dejavumath)", re.I)
DOC_ITAL_RE = re.compile(r"(?:cmmi|cmmib|mtmi|txmi|pxmi|rtxmi|ital|oblique)", re.I)
DOC_ROMAN_RE = re.compile(r"(?:^cmr[0-9]|nimbusrom.*regu$|times.*psmt$|stix.*text)", re.I)


def extract_doc_math_fonts(doc):
    by_name = {}
    by_role = {"bb": [], "sym": [], "italic": [], "roman": []}
    if doc is None:
        return by_name, by_role
    seen = set()
    for page in doc:
        for xref, _ext, _ftype, fname, *_ in page.get_fonts():
            if xref in seen:
                continue
            seen.add(xref)
            base = fname.split("+", 1)[-1] if "+" in fname else fname
            if not DOC_MATH_RE.search(base):
                continue
            try:
                _name, _fext, _fsub, buf = doc.extract_font(xref)
                if not buf:
                    continue
                font = pdf.Font(fontbuffer=buf)
                if not font.is_writable:
                    continue
            except Exception:
                continue
            by_name.setdefault(base, []).append(font)
            if DOC_BB_RE.search(base):
                by_role["bb"].append((base, font))
            elif DOC_SYM_RE.search(base):
                by_role["sym"].append((base, font))
            elif DOC_ITAL_RE.search(base):
                by_role["italic"].append((base, font))
            elif DOC_ROMAN_RE.search(base):
                by_role["roman"].append((base, font))
    # Prefer 10pt optical size fonts first as default role fallbacks
    def _rank(item):
        name = item[0].lower()
        return (0 if "10" in name else 1 if "9" in name else 2, len(name), name)

    role_lists = {
        role: [f for _, f in sorted(items, key=_rank)]
        for role, items in by_role.items()
    }
    return by_name, role_lists


def _load_subset_font(path, face, text):
    from fontTools import subset
    from fontTools.ttLib import TTCollection, TTFont

    try:
        if face:
            with TTCollection(path, lazy=True) as collection:
                index = next(
                    i
                    for i, f in enumerate(collection.fonts)
                    if f["name"].getDebugName(6) == face
                )
        else:
            index = 0
        with TTFont(path, fontNumber=index) as font:
            if font["OS/2"].fsType & 0x302:
                raise ValueError("font embedding restricted")
            sub = subset.Subsetter()
            sub.populate(text=text + " ")
            sub.subset(font)
            buffer = BytesIO()
            font.save(buffer)
            loaded = pdf.Font(fontbuffer=buffer.getvalue())
            if not loaded.is_writable:
                raise ValueError("unsupported font")
            return loaded
    except Exception as exc:
        raise Problem("所选字体无法嵌入，请改用默认字体。") from exc


def _load_math_font_pack(spec_tuple, text, optional=False):
    italic_spec, roman_spec, sym_spec = spec_tuple
    pack = {}
    pool = (text or "") + MATH_EXTRA_CHARS
    for role, (fp, face) in (
        ("italic", italic_spec),
        ("roman", roman_spec),
        ("sym", sym_spec),
    ):
        path = Path(fp).expanduser()
        if not path.is_file():
            if optional:
                continue
            raise Problem("未安装所选公式字体，请改用保持原文公式字体。")
        if text or optional:
            try:
                pack[role] = _load_subset_font(path, face, pool)
            except Problem:
                if not optional:
                    raise
    return pack


def configure_font(name, scale, text="", latin="same", math="original", source_doc=None):
    # Each job runs in its own process. Only embed glyphs used by this paper.
    global FONT, LATIN_FONT, MATH_MODE, MATH_FONTS, DOC_MATH_FONTS, DOC_ROLE_FONTS, SCALE
    if scale not in (90, 100, 110, 120):
        raise Problem("无效的字号比例。")
    SCALE = scale / 100
    width.cache_clear()
    if name == "default":
        FONT = pdf.Font("china-s")
    else:
        if name not in FACES:
            raise Problem("无效的中文字体。")
        path, face = FACES[name]
        path = Path(path).expanduser()
        if not path.is_file():
            raise Problem("未安装所选中文字体，请改用内置中文字体。")
        if text:
            FONT = _load_subset_font(path, face, text)
    if not latin or latin == "same":
        LATIN_FONT = None
    else:
        if latin not in LATIN_FACES:
            raise Problem("无效的英文字体。")
        latin_path, latin_face = LATIN_FACES[latin]
        latin_path = Path(latin_path).expanduser()
        if not latin_path.is_file():
            raise Problem("未安装所选英文字体，请改用跟随中文字体。")
        LATIN_FONT = _load_subset_font(latin_path, latin_face, text) if text else None

    if not math:
        math = "original"
    if math not in ("original", "same") and math not in MATH_FACES:
        raise Problem("无效的公式字体。")
    MATH_MODE = math
    MATH_FONTS = {}
    DOC_MATH_FONTS = {}
    DOC_ROLE_FONTS = {}
    if math == "same":
        return
    if math == "original":
        if source_doc is not None:
            DOC_MATH_FONTS, DOC_ROLE_FONTS = extract_doc_math_fonts(source_doc)
        if text:
            MATH_FONTS = _load_math_font_pack(MATH_FACES["stix"], text, optional=True)
    else:
        spec = MATH_FACES[math]
        for fp, _ in spec:
            if not Path(fp).expanduser().is_file():
                raise Problem("未安装所选公式字体，请改用保持原文公式字体。")
        if text:
            MATH_FONTS = _load_math_font_pack(spec, text, optional=False)


_BRACE = r"(?:[^{}]|\{[^{}]*\})+"
WORDS = re.compile(
    rf"[A-Za-zα-ωΑ-Ω0-9]+(?:[.\-:/][A-Za-z0-9]+)*(?:(?:\^\{{{_BRACE}\}}|_\{{{_BRACE}\}})+)"
    rf"|\^\{{{_BRACE}\}}|_\{{{_BRACE}\}}"
    r"|\\frac\{[^{}]+\}\{[^{}]+\}"
    r"|[A-Za-z0-9]+(?:[.\-:/][a-zA-Z0-9]+)*"
    r"|.",
    re.S,
)
SCRIPT_SEG = re.compile(rf"(\^\{{{_BRACE}\}}|_\{{{_BRACE}\}})")
FRAC_SEG = re.compile(r"(\\frac\{[^{}]+\}\{[^{}]+\})")
SCRIPT_SCALE = 0.68
FRAC_SCALE = 0.76
MATH_SYM_CHARS = set("∈×≤≥±≈≠∞∑∏∫∂∇⊕⊗⊙∪∩→←∀∃−ℝℤℕℂℚ𝔼αβγδεζηθικλμνξπρστυφχψωΑΒΓΔΘΛΞΠΣΦΨΩ")
REF_HEADING = re.compile(
    r"^(?:(?:[0-9.]+|[IVX]+)\s+)?(?:references|bibliography|literature cited|参考文献)\b",
    re.I,
)
REF_ENTRY = re.compile(r"^\[([0-9]{1,3})\]\s+\S")


def _resolve_math_char(ch, orig_font, role):
    if ch.isspace():
        f = MATH_FONTS.get("roman") or LATIN_FONT or FONT
        return ch, f
    cp = ord(ch)
    if MATH_MODE == "original":
        # 1. Exact original PDF font (e.g. CMMI10, CMMI7, CMSY10, MSBM10, CMR10)
        if orig_font:
            for f in DOC_MATH_FONTS.get(orig_font, ()):
                if f.has_glyph(cp):
                    return ch, f
            fam = re.sub(r"[0-9]+$", "", orig_font)
            if fam:
                for name, flist in DOC_MATH_FONTS.items():
                    if name != orig_font and re.sub(r"[0-9]+$", "", name) == fam:
                        for f in flist:
                            if f.has_glyph(cp):
                                return ch, f
        # 2. Document-level original math font matching the same role
        for f in DOC_ROLE_FONTS.get(role, ()):
            if f.has_glyph(cp):
                return ch, f
    # 3. Configured/fallback math font pack (STIX Two Math, Times Italic, etc.)
    if role == "bb" and ch in BB_MAP:
        mapped = BB_MAP[ch]
        sym_f = MATH_FONTS.get("sym")
        if sym_f is not None and sym_f.has_glyph(ord(mapped)):
            return mapped, sym_f
    order = (
        ("sym", "italic", "roman")
        if role in ("sym", "bb")
        else (("italic", "sym", "roman") if role == "italic" else ("roman", "sym", "italic"))
    )
    for rkey in order:
        f = MATH_FONTS.get(rkey)
        if f is not None and f.has_glyph(cp):
            return ch, f
    if LATIN_FONT is not None and _use_latin(ch):
        return ch, LATIN_FONT
    return ch, FONT


def _is_heuristic_math(tok):
    return (
        "^{" in tok
        or "_{" in tok
        or "\\frac{" in tok
        or any(ch in MATH_SYM_CHARS for ch in tok)
    )


def _guess_char_role(ch, is_bb_r=False):
    if is_bb_r and ch == "R":
        return "bb"
    if ch in MATH_SYM_CHARS:
        if "α" <= ch <= "ω" or "Α" <= ch <= "Ω":
            return "italic"
        return "sym"
    if ch.isalpha():
        return "italic"
    return "roman"


def _char_runs_for_math(text, scale, y_ratio, is_bb_first=False, orig_runs=None):
    """Build flat (text, font, scale, y_ratio) runs for a math substring."""
    use_math = MATH_MODE != "same" and (bool(DOC_MATH_FONTS) or bool(MATH_FONTS))
    pieces = []
    if orig_runs and use_math:
        for seg_text, _k, orig_font, role in orig_runs:
            for ch in seg_text:
                c_role = role
                if role != "bb" and ch in MATH_SYM_CHARS and not ("α" <= ch <= "ω" or "Α" <= ch <= "Ω"):
                    c_role = "sym"
                elif role == "italic" and (ch.isdigit() or ch in "[]()=,/+-"):
                    c_role = "roman"
                out_ch, font = _resolve_math_char(ch, orig_font, c_role)
                if (
                    pieces
                    and pieces[-1][1] is font
                    and pieces[-1][2] == scale
                    and pieces[-1][3] == y_ratio
                ):
                    pieces[-1] = (pieces[-1][0] + out_ch, font, scale, y_ratio)
                else:
                    pieces.append((out_ch, font, scale, y_ratio))
        return pieces
    if use_math:
        for idx_c, ch in enumerate(text):
            role = _guess_char_role(ch, is_bb_r=(is_bb_first and idx_c == 0))
            out_ch, font = _resolve_math_char(ch, "", role)
            if (
                pieces
                and pieces[-1][1] is font
                and pieces[-1][2] == scale
                and pieces[-1][3] == y_ratio
            ):
                pieces[-1] = (pieces[-1][0] + out_ch, font, scale, y_ratio)
            else:
                pieces.append((out_ch, font, scale, y_ratio))
        return pieces
    for run_text, font in split_runs(text):
        pieces.append((run_text, font, scale, y_ratio))
    return pieces


def _runs_width(runs):
    return sum(font.text_length(txt, fontsize=scale) for txt, font, scale, _ in runs)


def _frac_item(frac_str, parent_kind, parent_scale, formulas):
    m = re.fullmatch(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", frac_str)
    if not m:
        return None
    num_txt, den_txt = m.group(1), m.group(2)
    fscale = parent_scale * FRAC_SCALE
    num_orig = den_orig = None
    if formulas and frac_str in formulas:
        entry = formulas[frac_str]
        if entry and len(entry[0]) >= 5 and entry[0][3] == "frac":
            num_orig, den_orig = entry[0][4]
    bar_y_ratio = (
        -0.48 if parent_kind == "sup" else (0.04 if parent_kind == "sub" else -0.28)
    )
    num_y_ratio = bar_y_ratio - 0.12 - 0.06 * fscale
    den_y_ratio = bar_y_ratio + 0.72 * fscale + 0.04
    num_runs = _char_runs_for_math(num_txt, fscale, num_y_ratio, orig_runs=num_orig)
    den_runs = _char_runs_for_math(den_txt, fscale, den_y_ratio, orig_runs=den_orig)
    w_num = _runs_width(num_runs)
    w_den = _runs_width(den_runs)
    pad = 0.09 * parent_scale
    total_w = max(w_num, w_den) + 2 * pad
    return (
        "frac",
        {
            "plain": f"({num_txt}/{den_txt})",
            "num_runs": num_runs,
            "den_runs": den_runs,
            "w_num": w_num,
            "w_den": w_den,
            "width": total_w,
            "pad": pad,
            "bar_y_ratio": bar_y_ratio,
        },
    )


def _token_pieces(tok, formulas=None):
    """Return list of draw items: either (text, font, scale, y_ratio) or ('frac', dict)."""
    use_math = MATH_MODE != "same" and (bool(DOC_MATH_FONTS) or bool(MATH_FONTS))
    has_frac = "\\frac{" in tok

    if not has_frac and use_math and formulas and tok in formulas:
        runs = formulas[tok]
        pieces = []
        for entry in runs:
            seg_text, kind, orig_font, role = entry[:4]
            scale = 1.0 if kind == "normal" else SCRIPT_SCALE
            y_ratio = -0.34 if kind == "sup" else (0.18 if kind == "sub" else 0.0)
            for ch in seg_text:
                c_role = role
                if role != "bb" and ch in MATH_SYM_CHARS and not ("α" <= ch <= "ω" or "Α" <= ch <= "Ω"):
                    c_role = "sym"
                elif role == "italic" and (ch.isdigit() or ch in "[]()=,/+-"):
                    c_role = "roman"
                out_ch, font = _resolve_math_char(ch, orig_font, c_role)
                if (
                    pieces
                    and pieces[-1][1] is font
                    and pieces[-1][2] == scale
                    and pieces[-1][3] == y_ratio
                ):
                    pieces[-1] = (pieces[-1][0] + out_ch, font, scale, y_ratio)
                else:
                    pieces.append((out_ch, font, scale, y_ratio))
        if pieces:
            return pieces

    if has_frac or (use_math and _is_heuristic_math(tok)):
        is_bb_r = bool(re.match(r"^R\^\{[^}]*(?:×|\\frac)", tok))
        pieces = []
        for seg_text, kind in parse_script_segments(tok):
            scale = 1.0 if kind == "normal" else SCRIPT_SCALE
            y_ratio = -0.34 if kind == "sup" else (0.18 if kind == "sub" else 0.0)
            if "\\frac{" in seg_text:
                for sub_part in FRAC_SEG.split(seg_text):
                    if not sub_part:
                        continue
                    if sub_part.startswith("\\frac{"):
                        fi = _frac_item(sub_part, kind, scale, formulas)
                        if fi is not None:
                            pieces.append(fi)
                            continue
                    pieces.extend(_char_runs_for_math(sub_part, scale, y_ratio))
            else:
                pieces.extend(
                    _char_runs_for_math(
                        seg_text, scale, y_ratio, is_bb_first=(is_bb_r and kind == "normal")
                    )
                )
        if pieces:
            return pieces

    pieces = []
    for seg_text, kind in parse_script_segments(tok):
        scale = 1.0 if kind == "normal" else SCRIPT_SCALE
        y_ratio = -0.34 if kind == "sup" else (0.18 if kind == "sub" else 0.0)
        for run_text, font in split_runs(seg_text):
            pieces.append((run_text, font, scale, y_ratio))
    return pieces


def token_width(word, formulas=None):
    if (
        "\\frac{" in word
        or (
            MATH_MODE != "same"
            and (bool(DOC_MATH_FONTS) or bool(MATH_FONTS))
            and ((formulas and word in formulas) or _is_heuristic_math(word))
        )
    ):
        total = 0.0
        for item in _token_pieces(word, formulas):
            if len(item) == 2 and item[0] == "frac":
                total += item[1]["width"]
            else:
                txt, font, scale, _ = item
                total += font.text_length(txt, fontsize=scale)
        return total
    return width(word)


def parse_script_segments(text):
    if "^" not in text and "_" not in text:
        return [(text, "normal")] if text else []
    out = []
    for part in SCRIPT_SEG.split(text):
        if not part:
            continue
        if len(part) >= 4 and part.startswith("^{") and part.endswith("}"):
            out.append((part[2:-1], "sup"))
        elif len(part) >= 4 and part.startswith("_{") and part.endswith("}"):
            out.append((part[2:-1], "sub"))
        else:
            out.append((part, "normal"))
    return out


def _use_latin(ch):
    if LATIN_FONT is None:
        return False
    cp = ord(ch)
    return (
        0x20 <= cp <= 0x7E
        or 0x00A0 <= cp <= 0x024F
        or 0x0370 <= cp <= 0x03FF
    ) and bool(LATIN_FONT.has_glyph(cp))


def split_runs(text):
    if LATIN_FONT is None or not text:
        return [(text, FONT)] if text else []
    runs = []
    cur = []
    cur_latin = None
    for ch in text:
        is_lat = _use_latin(ch)
        if cur_latin is None or is_lat == cur_latin:
            cur.append(ch)
            cur_latin = is_lat
        else:
            runs.append(("".join(cur), LATIN_FONT if cur_latin else FONT))
            cur = [ch]
            cur_latin = is_lat
    if cur:
        runs.append(("".join(cur), LATIN_FONT if cur_latin else FONT))
    return runs


@lru_cache(maxsize=4096)
def width(word):
    total = 0.0
    for seg_text, kind in parse_script_segments(word):
        scale = 1.0 if kind == "normal" else SCRIPT_SCALE
        if LATIN_FONT is None:
            total += FONT.text_length(seg_text, fontsize=scale)
        else:
            total += sum(
                font.text_length(seg, fontsize=scale)
                for seg, font in split_runs(seg_text)
            )
    return total


def wrap(text, limit, first_indent=0.0, formulas=None):
    lines = []
    current = ""
    used = 0.0
    cur_limit = max(limit - first_indent, limit * 0.45) if first_indent > 0 else limit
    for part in WORDS.findall(text):
        w_part = token_width(part, formulas)
        items = [part] if w_part <= cur_limit else list(part)
        for word in items:
            w_word = w_part if len(items) == 1 else token_width(word, formulas)
            if current and used + w_word > cur_limit:
                carry = ""
                if word[0] in "，。、：；！？）】》”’)]" or current[-1] in "（【《“‘([":
                    before = WORDS.findall(current.rstrip())
                    if (
                        len(before) > 1
                        and token_width(before[-1], formulas) + w_word <= limit
                    ):
                        carry = before[-1]
                        current = "".join(before[:-1])
                lines.append(current.rstrip())
                current = carry
                used = token_width(carry, formulas) if carry else 0.0
                cur_limit = limit
            if not current and word.isspace():
                continue
            current += word
            used += w_word
    if current:
        lines.append(current.rstrip())
    return lines


def should_indent(p):
    text = getattr(p, "text", "") or ""
    if not text or len(p.lines) < 2:
        return False
    # Mid-sentence continuations from previous column/page stay flush left.
    if text[0].islower():
        return False
    # Bullets and explicit list items stay flush left.
    if re.match(r"^(?:[•●▪◦‣–—\-*]|\([0-9a-zA-Z]+\))\s*", text):
        return False
    return True


def fit(box, text, size, first_indent=0.0, formulas=None):
    base = min(12, size * 1.04)
    minimum = max(5.5, base * 0.64)
    size = base * SCALE
    while size >= minimum:
        rows = wrap(text, box.width / size, first_indent=first_indent, formulas=formulas)
        if (1 + (len(rows) - 1) * 1.24) * size <= box.height + 0.35:
            return size, rows
        size -= 0.2
    return None


def redact_span(page, rect):
    # Redact each span's interior so tall drop caps and raised/lowered inline
    # formula scripts are completely removed without clipping adjacent lines.
    h = rect.height
    w = rect.width
    if h <= 0.2 or w <= 0.2:
        return
    dy = min(h * 0.14, 1.4)
    dx = min(w * 0.02, 0.2)
    page.add_redact_annot(
        pdf.Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 - dx, rect.y1 - dy),
        fill=False,
        cross_out=False,
    )


def redact(page, rect):
    # Thin interior stripes for margin line numbers or fallback line rects.
    y = (rect.y0 + rect.y1) / 2
    page.add_redact_annot(
        pdf.Rect(rect.x0 + 0.05, y - 0.48, rect.x1 - 0.05, y + 0.48),
        fill=False,
        cross_out=False,
    )


def _portable_link(lk):
    kind = lk.get("kind")
    if kind in (pdf.LINK_GOTO, pdf.LINK_NAMED):
        page_num = lk.get("page")
        if isinstance(page_num, int) and page_num >= 0:
            to = lk.get("to")
            pt = pdf.Point(to) if to is not None else pdf.Point(0, 0)
            return {"kind": pdf.LINK_GOTO, "page": page_num, "to": pt}
    elif kind == pdf.LINK_URI and lk.get("uri"):
        return {"kind": pdf.LINK_URI, "uri": lk["uri"]}
    return None


def build_reference_index(doc):
    """Index numbered reference entries [N] -> (page_index, Point) for clickable citations."""
    refs = {}
    in_refs = False
    for page in doc:
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                txt = "".join(s["text"] for s in line["spans"]).strip()
                if not txt:
                    continue
                if len(txt) < 36 and REF_HEADING.match(txt):
                    in_refs = True
                    continue
                if in_refs:
                    m = REF_ENTRY.match(txt)
                    if m and m.group(1) not in refs:
                        r = pdf.Rect(line["bbox"])
                        refs[m.group(1)] = (
                            page.number,
                            pdf.Point(r.x0, max(0.0, r.y0 - 4.0)),
                        )
    return refs


def _write_justified_row(
    writer, row, x0, y, target_width, size, justify, formulas=None, frac_lines_out=None
):
    tokens = WORDS.findall(row)
    if not tokens:
        return "", []
    measured = [token_width(tok, formulas) * size for tok in tokens]
    total_w = sum(measured)
    extra = 0.0
    if justify and len(tokens) > 1:
        slack = target_width - total_w
        if 0 < slack < target_width * 0.26:
            # Distribute slack across gaps without breaking Latin words or scripts.
            extra = min(slack / (len(tokens) - 1), size * 0.35)
    x = x0
    plain_parts = []
    boxes = []
    pos = 0
    for idx, tok in enumerate(tokens):
        for item in _token_pieces(tok, formulas):
            if len(item) == 2 and item[0] == "frac":
                fd = item[1]
                fw = fd["width"] * size
                pad_px = fd["pad"] * size
                x_start = x
                # Draw numerator centered
                nx = x + (fw - fd["w_num"] * size) * 0.5
                for rtxt, rfont, rscale, ry in fd["num_runs"]:
                    writer.append((nx, y + size * ry), rtxt, font=rfont, fontsize=size * rscale)
                    nx += rfont.text_length(rtxt, fontsize=size * rscale)
                # Draw denominator centered
                dx = x + (fw - fd["w_den"] * size) * 0.5
                for rtxt, rfont, rscale, ry in fd["den_runs"]:
                    writer.append((dx, y + size * ry), rtxt, font=rfont, fontsize=size * rscale)
                    dx += rfont.text_length(rtxt, fontsize=size * rscale)
                # Record vector fraction bar
                if frac_lines_out is not None:
                    by = y + size * fd["bar_y_ratio"]
                    frac_lines_out.append(
                        (x + pad_px * 0.6, by, x + fw - pad_px * 0.6, by)
                    )
                x += fw
                ptxt = fd["plain"]
                end_pos = pos + len(ptxt)
                boxes.append(
                    (pos, end_pos, pdf.Rect(x_start, y - size * 0.95, x, y + size * 0.25))
                )
                plain_parts.append(ptxt)
                pos = end_pos
            else:
                run_text, font, scale, y_ratio = item
                seg_size = size * scale
                y_off = size * y_ratio
                x_start = x
                writer.append((x, y + y_off), run_text, font=font, fontsize=seg_size)
                x += font.text_length(run_text, fontsize=seg_size)
                end_pos = pos + len(run_text)
                boxes.append(
                    (
                        pos,
                        end_pos,
                        pdf.Rect(x_start, y - size * 0.85, x, y + size * 0.25),
                    )
                )
                plain_parts.append(run_text)
                pos = end_pos
        if extra and idx < len(tokens) - 1:
            x += extra
    return "".join(plain_parts), boxes


def _range_rect(boxes, start, end):
    rect = None
    for b_start, b_end, b_rect in boxes:
        if b_end <= start or b_start >= end:
            continue
        if b_start >= start and b_end <= end:
            part = b_rect
        else:
            span = max(1, b_end - b_start)
            f0 = max(0.0, (start - b_start) / span)
            f1 = min(1.0, (end - b_start) / span)
            part = pdf.Rect(
                b_rect.x0 + b_rect.width * f0,
                b_rect.y0,
                b_rect.x0 + b_rect.width * f1,
                b_rect.y1,
            )
        rect = part if rect is None else (rect | part)
    return rect


def _attach_paragraph_links(page, row_records, orig_entries, ref_index):
    num_targets = {}
    if ref_index:
        for num, (pg, pt) in ref_index.items():
            num_targets[num] = {"kind": pdf.LINK_GOTO, "page": pg, "to": pt}
    text_links = []
    for anchor, target in orig_entries:
        clean = anchor.strip()
        if target["kind"] == pdf.LINK_GOTO and re.fullmatch(
            r"[\[\]()0-9,\s–\-;]+", clean
        ):
            for num in re.findall(r"[0-9]{1,3}", clean):
                num_targets[num] = target
        else:
            key = clean.strip("[]().,;: ")
            if len(key) >= 3:
                text_links.append((key, target))

    placed = []

    def add_link(rect, target):
        if rect is None or rect.is_empty or rect.width < 1 or rect.height < 1:
            return
        if any((rect & r).get_area() > 0.5 * min(rect.get_area(), r.get_area()) for r in placed):
            return
        placed.append(rect)
        link = dict(target)
        link["from"] = rect
        page.insert_link(link)

    for plain_row, boxes in row_records:
        if not plain_row or not boxes:
            continue
        # 1. Bracketed numeric citations like [52], [3], [15, 16], [1]–[4]
        if num_targets:
            for m in re.finditer(r"\[([0-9,\s–\-;]+)\]", plain_row):
                nums = list(re.finditer(r"[0-9]{1,3}", m.group(1)))
                if len(nums) == 1:
                    num = nums[0].group(0)
                    if num in num_targets:
                        add_link(_range_rect(boxes, m.start(), m.end()), num_targets[num])
                else:
                    base = m.start(1)
                    for nm in nums:
                        num = nm.group(0)
                        if num in num_targets:
                            add_link(
                                _range_rect(boxes, base + nm.start(), base + nm.end()),
                                num_targets[num],
                            )
        # 2. Relocated author-year, URL, and named section/figure/equation links
        for key, target in text_links:
            flags = 0 if target["kind"] == pdf.LINK_URI else re.I
            for m in re.finditer(re.escape(key), plain_row, flags):
                add_link(_range_rect(boxes, m.start(), m.end()), target)


def replace(page, paragraphs, numbers, translations, ref_index=None):
    # Extract and remove stale link annotations inside translated paragraphs before redaction.
    para_links = {p.key: [] for p in paragraphs if p.key in translations}
    if para_links:
        for lk in page.get_links():
            target = _portable_link(lk)
            if not target:
                continue
            lrect = pdf.Rect(lk["from"])
            lc = (lrect.tl + lrect.br) * 0.5
            for p in paragraphs:
                if p.key not in para_links:
                    continue
                if lc in (p.box + (-2, -2, 2, 2)):
                    anchor = page.get_text("text", clip=lrect).strip()
                    para_links[p.key].append((anchor, target))
                    page.delete_link(lk)
                    break

    writer = pdf.TextWriter(page.rect)
    rendered = []
    rendered_rows = {}
    old_frac_bars = []
    new_frac_bars = []
    prev_box = None
    prev_bottom = None
    prev_size = None
    for p in paragraphs:
        if p.key not in translations:
            prev_box = None
            prev_bottom = None
            continue
        r = pdf.Rect(p.box)
        line_size = median(l.size for l in p.lines)
        # Flow directly adjacent paragraphs in the same column to eliminate large
        # inter-paragraph voids caused by Chinese being more concise than English.
        y_top = r.y0
        if (
            prev_box is not None
            and prev_bottom is not None
            and abs(r.x0 - prev_box.x0) < 18
            and abs(r.x1 - prev_box.x1) < 18
            and -2.0 <= r.y0 - prev_box.y1 <= (prev_size or line_size) * 1.9
        ):
            flow_y = prev_bottom + (prev_size or line_size) * 0.55
            if flow_y < r.y0:
                y_top = flow_y
        draw_box = pdf.Rect(r.x0, y_top, r.x1, r.y1)
        p_formulas = getattr(p, "formulas", None)
        first_indent = 2.0 if should_indent(p) else 0.0
        fitted = fit(
            draw_box,
            translations[p.key],
            line_size,
            first_indent=first_indent,
            formulas=p_formulas,
        )
        if not fitted and first_indent:
            first_indent = 0.0
            fitted = fit(
                draw_box,
                translations[p.key],
                line_size,
                first_indent=0.0,
                formulas=p_formulas,
            )
        if not fitted:
            prev_box = None
            prev_bottom = None
            continue
        size, rows = fitted
        for l in p.lines:
            spans = getattr(l, "spans", None)
            if spans:
                for sr in spans:
                    redact_span(page, sr)
            else:
                redact_span(page, l.rect)
        for sr in getattr(p, "extra_redacts", None) or ():
            redact_span(page, sr)
        for fb in getattr(p, "frac_bars", None) or ():
            old_frac_bars.append(fb)
        leading = min(size * 1.38, (draw_box.height - size) / max(1, len(rows) - 1))
        row_records = []
        for i, row in enumerate(rows):
            indent_px = first_indent * size if i == 0 else 0.0
            x0 = draw_box.x0 + indent_px
            y = draw_box.y0 + size * 0.85 + leading * i
            justify = i < len(rows) - 1
            row_records.append(
                _write_justified_row(
                    writer,
                    row,
                    x0,
                    y,
                    draw_box.width - indent_px,
                    size,
                    justify,
                    formulas=p_formulas,
                    frac_lines_out=new_frac_bars,
                )
            )
        rendered_rows[p.key] = row_records
        prev_box = r
        prev_bottom = draw_box.y0 + size + leading * max(0, len(rows) - 1)
        prev_size = size
        rendered.append(p.key)
    for l in numbers:
        redact(page, l.rect)
    if numbers or rendered:
        page.apply_redactions(images=0, graphics=0, text=0)
    if old_frac_bars:
        for fb in old_frac_bars:
            cover = pdf.Rect(fb.x0 - 0.6, fb.y0 - 0.7, fb.x1 + 0.6, fb.y1 + 0.7)
            page.draw_rect(cover, color=None, fill=(1, 1, 1))
    if rendered:
        writer.write_text(page, color=(0.06, 0.065, 0.08))
        for x0, y0, x1, y1 in new_frac_bars:
            page.draw_line(
                pdf.Point(x0, y0),
                pdf.Point(x1, y1),
                color=(0.06, 0.065, 0.08),
                width=0.38,
            )
        for key in rendered:
            if para_links.get(key) or ref_index:
                _attach_paragraph_links(
                    page, rendered_rows[key], para_links.get(key, ()), ref_index
                )
    return rendered


def _copy_links_dual(dual, pair):
    page_count = len(pair[0])
    for index in range(page_count):
        w = pair[0][index].rect.width
        out_page = dual[index]
        for n, src_doc in enumerate(pair):
            x_shift = w * n
            for lk in src_doc[index].get_links():
                target = _portable_link(lk)
                if not target:
                    continue
                fr = pdf.Rect(lk["from"])
                new_lk = dict(target)
                new_lk["from"] = pdf.Rect(fr.x0 + x_shift, fr.y0, fr.x1 + x_shift, fr.y1)
                if new_lk["kind"] == pdf.LINK_GOTO:
                    dest_pg = new_lk["page"]
                    if not (0 <= dest_pg < len(dual)):
                        continue
                    dest_w = pair[0][dest_pg].rect.width
                    pt = new_lk["to"]
                    new_lk["to"] = pdf.Point(pt.x + dest_w * n, pt.y)
                out_page.insert_link(new_lk)


def _copy_links_alternating(alt, original, translated):
    page_count = len(original)
    for index in range(page_count):
        for side, src_doc in enumerate((original, translated)):
            out_page = alt[index * 2 + side]
            for lk in src_doc[index].get_links():
                target = _portable_link(lk)
                if not target:
                    continue
                new_lk = dict(target)
                new_lk["from"] = pdf.Rect(lk["from"])
                if new_lk["kind"] == pdf.LINK_GOTO:
                    dest = new_lk["page"]
                    if not (0 <= dest < page_count):
                        continue
                    new_lk["page"] = dest * 2 + side
                out_page.insert_link(new_lk)


def _copy_links_columns(out_doc, pair):
    page_count = len(pair[0])
    for index in range(page_count):
        r = pair[0][index].rect
        hw = r.width * 0.5
        clips = (pdf.Rect(0, 0, hw, r.height), pdf.Rect(hw, 0, r.width, r.height))
        for col_idx, clip in enumerate(clips):
            out_page = out_doc[index * 2 + col_idx]
            for n, src_doc in enumerate(pair):
                x_shift = hw * n - clip.x0
                for lk in src_doc[index].get_links():
                    target = _portable_link(lk)
                    if not target:
                        continue
                    fr = pdf.Rect(lk["from"])
                    fc = (fr.tl + fr.br) * 0.5
                    if fc not in clip:
                        continue
                    clipped = fr & clip
                    if clipped.is_empty:
                        continue
                    new_lk = dict(target)
                    new_lk["from"] = pdf.Rect(
                        clipped.x0 + x_shift,
                        clipped.y0,
                        clipped.x1 + x_shift,
                        clipped.y1,
                    )
                    if new_lk["kind"] == pdf.LINK_GOTO:
                        dest_pg = new_lk["page"]
                        if not (0 <= dest_pg < page_count):
                            continue
                        dest_hw = pair[0][dest_pg].rect.width * 0.5
                        pt = new_lk["to"]
                        dest_col = 1 if pt.x >= dest_hw else 0
                        new_lk["page"] = dest_pg * 2 + dest_col
                        new_lk["to"] = pdf.Point(
                            pt.x - (dest_hw if dest_col else 0.0) + dest_hw * n,
                            pt.y,
                        )
                    out_page.insert_link(new_lk)


def save_outputs(
    original, translated, folder, formats, prefix="Codex", dual_order="en-zh"
):
    if dual_order not in ("en-zh", "zh-en"):
        raise Problem("无效的双语对照顺序。")
    pair = (translated, original) if dual_order == "zh-en" else (original, translated)
    # PyMuPDF garbage=3 renumbers objects. A live page handle can then point
    # at the wrong stream, so finish copying pages before compacting the source.
    for name in sorted(formats, key=lambda name: name == "mono"):
        path = folder / f"{prefix}-{name}.pdf"
        if name == "mono":
            translated.save(path, garbage=3, deflate=True)
        else:
            with pdf.open() as dual:
                for index, page in enumerate(original):
                    r = page.rect
                    if name == "alternating":
                        for doc in [original, translated]:
                            dual.insert_pdf(
                                doc, from_page=index, to_page=index, links=False
                            )
                    else:
                        clips = [r]
                        if name == "columns":
                            clips = [
                                pdf.Rect(0, 0, r.width * 0.5, r.height),
                                pdf.Rect(r.width * 0.5, 0, r.width, r.height),
                            ]
                        for clip in clips:
                            w, h = clip.width, clip.height
                            out = dual.new_page(width=w * 2, height=h)
                            for n, doc in enumerate(pair):
                                if doc[index].get_contents():
                                    out.show_pdf_page(
                                        pdf.Rect(w * n, 0, w * (n + 1), h),
                                        doc,
                                        index,
                                        clip=clip,
                                    )
                if name == "dual":
                    _copy_links_dual(dual, pair)
                elif name == "alternating":
                    _copy_links_alternating(dual, original, translated)
                elif name == "columns":
                    _copy_links_columns(dual, pair)
                dual.save(path, garbage=3, deflate=True)
        with pdf.open(path) as check:
            if len(check) != len(original) * (
                2 if name in ("alternating", "columns") else 1
            ):
                raise ValueError("Unexpected page count")
    return [f"{prefix}-{name}.pdf" for name in formats]
