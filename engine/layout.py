"""Local DocLayout-YOLO inference and conservative text-only selection."""

import ast
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median

import pymupdf as pdf

MODEL = "doclayout_yolo_docstructbench_imgsz1024.onnx"
PROTECTED = {
    "figure",
    "table",
    "figure_caption",
    "table_caption",
    "table_footnote",
    "formula_caption",
    "isolate_formula",
}
END = re.compile(
    r"^(?:(?:[0-9.]+|[IVX]+)\s+)?(?:references|bibliography|acknowledg[e]?ments?|appendi(?:x|ces)|supplementary material|literature cited|参考文献|致谢|附录)\b",
    re.I,
)
CAPTION = re.compile(
    r"^(?:fig(?:ure)?\.?|table|algorithm|scheme|listing)\s*([0-9]+|[IVX]+)\s*[.:：\-]",
    re.I,
)


METADATA = re.compile(
    r"\b(?:contributed equally|corresponding authors?|author contributions?|"
    r"(?:is|are) with the (?:school|department|college|institute|state key)|"
    r"(?:this (?:work|study|research)|the authors?).{0,20}(?:supported|funded|sponsored)|"
    r"copyright|creative commons|all rights reserved|publication date|article history|"
    r"authorized licensed use|manuscript received|accepted for publication)\b|"
    r"^(?:code|project(?: page)?|data)\s*(?:is available|[-—:])?\s*https?://|\.{5}",
    re.I,
)
AFFILIATION = re.compile(
    r"\b(?:universit(?:y|ies)|institute of|department of|college of|school of|laboratory of|"
    r"faculty of|academy of|research center|research centre|research lab|orcid)\b",
    re.I,
)


class Layout:
    def __init__(self, model):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        opts.intra_op_num_threads = 4
        self.session = ort.InferenceSession(
            str(model), opts, providers=["CPUExecutionProvider"]
        )
        meta = self.session.get_modelmeta().custom_metadata_map
        self.names = ast.literal_eval(meta["names"])
        self.stride = int(meta["stride"])

    def predict(self, page):
        import numpy as np
        from PIL import Image
        pix = page.get_pixmap(dpi=72, alpha=False, annots=False)
        w, h = pix.width, pix.height
        scale = 1024 / max(h, w)
        nw, nh = round(w * scale), round(h * scale)
        dx, dy = (1024 - nw) % self.stride, (1024 - nh) % self.stride
        im = Image.frombytes("RGB", (w, h), pix.samples).resize(
            (nw, nh), Image.Resampling.BILINEAR
        )
        inp = np.full((nh + dy, nw + dx, 3), 114, dtype=np.uint8)
        x, y = dx // 2, dy // 2
        inp[y : y + nh, x : x + nw] = np.asarray(im)[:, :, ::-1]
        data = inp.transpose(2, 0, 1)[None].astype(np.float32) / 255
        out = self.session.run(None, {"images": data})[0][0]
        return [
            (
                self.names[int(i)],
                pdf.Rect(
                    (l - x) / scale, (t - y) / scale, (r - x) / scale, (b - y) / scale
                ),
            )
            for l, t, r, b, conf, i in out
            if conf > 0.25
        ]


MATH_FONT_RE = re.compile(
    r"(?:cmmi|cmsy|cmex|msbm|msam|cmmib|cmbsy|eufm|eusm|lmmath|mtmi|mtsy|mtex|"
    r"txmi|txsy|pxmi|pxsy|rtxmi|zplm|stix.*math|cambria.*math|dejavumath|"
    r"texgyre.*math|math|symbol)",
    re.I,
)
BB_FONT_RE = re.compile(r"(?:msbm|bbm|dsrom|doublestroke)", re.I)
SYM_FONT_RE = re.compile(r"(?:cmsy|cmex|msam|mtsy|txsy|pxsy|symbol)", re.I)
ITALIC_FONT_RE = re.compile(r"(?:cmmi|cmmib|mtmi|txmi|pxmi|rtxmi|ital|oblique)", re.I)
CMR_FONT_RE = re.compile(r"^cmr[0-9]+$", re.I)
MATH_CHARS = set("∈×≤≥±≈≠∞∑∏∫∂∇⊕⊗⊙∪∩→←∀∃ℝℤℕℂℚ𝔼αβγδεζηθικλμνξπρστυφχψωΑΒΓΔΘΛΞΠΣΦΨΩ")


def _strip_subset(font_name):
    return font_name.split("+", 1)[-1] if "+" in font_name else font_name


def _math_role(font_name, flags, text):
    base = _strip_subset(font_name)
    if BB_FONT_RE.search(base):
        return "bb"
    if SYM_FONT_RE.search(base) or any(ch in MATH_CHARS for ch in text):
        if any("α" <= ch <= "ω" or "Α" <= ch <= "Ω" for ch in text):
            return "italic"
        return "sym"
    if re.fullmatch(r"[\d\s.,()\[\]{}=+/\\:\-–]+", text):
        return "roman"
    if (flags & 2) or ITALIC_FONT_RE.search(base):
        return "italic"
    return "roman"


@dataclass
class Line:
    rect: pdf.Rect
    text: str
    size: float
    bold: bool
    spans: list = None
    math_atoms: dict = None
    frac_bars: list = None
    is_math_line: bool = False


@dataclass
class Paragraph:
    key: str
    lines: list
    text: str
    extra_redacts: list = None
    formulas: dict = None
    frac_bars: list = None

    @property
    def box(self):
        r = pdf.Rect(self.lines[0].rect)
        for line in self.lines[1:]:
            r |= line.rect
        return r


def center(r):
    return (r.tl + r.br) * 0.5


def _classify_script(span, base_size, base_y):
    txt = span["text"].strip()
    if (
        not txt
        or len(txt) > 64
        or (not txt.startswith("\\frac{") and ("{" in txt or "}" in txt))
    ):
        return "normal"
    oy = span["origin"][1]
    # Raised tall delimiters like \left( \right) wrapping a superscript fraction
    if txt in ("(", ")", "[", "]") and (base_y - oy) > base_size * 0.25:
        return "sup"
    if span["size"] > base_size * 0.85:
        return "normal"
    if (span["flags"] & 1) or (base_y - oy) > base_size * 0.16:
        return "sup"
    if (oy - base_y) > base_size * 0.10 and span["bbox"][1] > base_y - base_size * 0.6:
        return "sub"
    return "normal"


def _is_math_span(span, body_font):
    base = _strip_subset(span.get("font", ""))
    txt = span["text"].strip()
    if not txt:
        return False
    if MATH_FONT_RE.search(base):
        return True
    if body_font and CMR_FONT_RE.match(base) and not CMR_FONT_RE.match(body_font):
        return True
    if any(ch in MATH_CHARS for ch in txt):
        return True
    if (
        len(txt) == 1
        and txt.isalpha()
        and (span["flags"] & 2)
        and txt not in ("a", "I", "A")
    ):
        return True
    return False


def _extract_inline_fractions(page, blocks, protected, body):
    """Detect horizontal vector fraction bars and collapse their num/den spans."""
    bars = []
    for dr in page.get_drawings():
        rr = dr.get("rect")
        if rr is None:
            continue
        if not (3.0 <= rr.width <= 95.0 and rr.height <= 1.6):
            continue
        if protected and any(center(rr) in b for b in protected):
            continue
        bars.append(pdf.Rect(rr))
    if not bars:
        return set(), []

    raw_spans = []
    for bi, b in enumerate(blocks):
        for li, l in enumerate(b.get("lines", [])):
            if l["dir"][0] < 0.99:
                continue
            for si, s in enumerate(l.get("spans", [])):
                t = s["text"].strip()
                if not t:
                    continue
                sr = pdf.Rect(s["bbox"])
                if sr.is_empty:
                    continue
                raw_spans.append((bi, li, si, s, sr))

    used = set()
    frac_lines = []
    for bar in sorted(bars, key=lambda r: (round(r.y0, 1), r.x0)):
        num_items = []
        den_items = []
        for bi, li, si, s, sr in raw_spans:
            key = (bi, li, si)
            if key in used:
                continue
            if s["size"] > body * 0.88:
                continue
            cx = (sr.x0 + sr.x1) * 0.5
            cy = (sr.y0 + sr.y1) * 0.5
            if not (bar.x0 - 2.0 <= cx <= bar.x1 + 2.0):
                continue
            if bar.y0 - body * 1.15 <= sr.y0 and sr.y1 <= bar.y1 + 2.5 and cy < bar.y0:
                num_items.append((sr.x0, key, s, sr))
            elif bar.y0 - 2.0 <= sr.y0 <= bar.y1 + body * 0.55 and cy > bar.y1:
                den_items.append((sr.x0, key, s, sr))
        if not num_items or not den_items:
            continue
        num_items.sort(key=lambda x: x[0])
        den_items.sort(key=lambda x: x[0])
        num_text = "".join(item[2]["text"].strip() for item in num_items)
        den_text = "".join(item[2]["text"].strip() for item in den_items)
        if (
            not num_text
            or not den_text
            or len(num_text) > 28
            or len(den_text) > 28
            or "{" in num_text
            or "}" in num_text
            or "{" in den_text
            or "}" in den_text
        ):
            continue
        all_items = num_items + den_items
        for item in all_items:
            used.add(item[1])
        box = pdf.Rect(bar)
        span_rects = []
        for _, _, _, sr in all_items:
            box |= sr
            span_rects.append(sr)
        num_runs = [
            (
                item[2]["text"].strip(),
                "normal",
                _strip_subset(item[2].get("font", "")),
                _math_role(
                    item[2].get("font", ""),
                    item[2].get("flags", 0),
                    item[2]["text"].strip(),
                ),
            )
            for item in num_items
        ]
        den_runs = [
            (
                item[2]["text"].strip(),
                "normal",
                _strip_subset(item[2].get("font", "")),
                _math_role(
                    item[2].get("font", ""),
                    item[2].get("flags", 0),
                    item[2]["text"].strip(),
                ),
            )
            for item in den_items
        ]
        frac_str = f"\\frac{{{num_text}}}{{{den_text}}}"
        max_sz = max(item[2]["size"] for item in all_items)
        eff_sz = min(body * 0.72, max_sz * 1.35)
        frac_lines.append(
            Line(
                box,
                frac_str,
                eff_sz,
                False,
                span_rects,
                {frac_str: [(frac_str, "normal", "", "frac", (num_runs, den_runs))]},
                [bar],
                is_math_line=True,
            )
        )
    return used, frac_lines


def split_lines(page, protected=None, body=None):
    # Number columns can be in their own text stream, or share a line with prose.
    blocks = page.get_text("dict", flags=pdf.TEXT_PRESERVE_WHITESPACE, sort=False)[
        "blocks"
    ]
    font_counts = Counter()
    size_counts = Counter()
    for b in blocks:
        for l in b.get("lines", []):
            for s in l.get("spans", []):
                t = s["text"].strip()
                if len(t) > 12:
                    font_counts[_strip_subset(s.get("font", ""))] += len(t)
                    size_counts[round(s["size"], 1)] += len(t)
    body_font = font_counts.most_common(1)[0][0] if font_counts else ""
    est_body = body or (size_counts.most_common(1)[0][0] if size_counts else 10.0)

    frac_used, frac_lines = _extract_inline_fractions(
        page, blocks, protected or (), est_body
    )

    lines = list(frac_lines)
    for bi, b in enumerate(blocks):
        for li, l in enumerate(b.get("lines", [])):
            if l["dir"][0] < 0.99:
                continue
            spans = [
                s
                for si, s in enumerate(l["spans"])
                if s["text"].strip() and (bi, li, si) not in frac_used
            ]
            while spans:
                n = len(spans)
                for i in range(1, n):
                    a, b = spans[i - 1 : i + 1]
                    if (
                        b["bbox"][0] - a["bbox"][2] > 3
                        and (a["text"].strip().isdigit() or b["text"].strip().isdigit())
                        and min(a["size"], b["size"]) < 0.9 * max(a["size"], b["size"])
                    ):
                        n = i
                        break
                part, spans = spans[:n], spans[n:]
                r = pdf.Rect(part[0]["bbox"])
                non_delim = [
                    s for s in part if s["text"].strip() not in ("(", ")", "[", "]")
                ]
                main_pool = non_delim or part
                main = max(main_pool, key=lambda s: len(s["text"]))
                base_size = main["size"]
                normal_origins = [
                    s["origin"][1]
                    for s in main_pool
                    if s["size"] >= base_size * 0.88 and s["text"].strip()
                ]
                base_y = median(normal_origins) if normal_origins else main["origin"][1]
                text = ""
                span_rects = []
                math_atoms = {}
                cur_script = "normal"
                script_buf = ""
                script_runs = []
                # Track the immediately preceding base token (for X_{i}, R^{...}, etc.)
                last_base_text = ""
                last_base_run = None
                cur_atom_key = ""
                cur_atom_runs = None
                all_math = True

                def flush_script():
                    nonlocal text, cur_script, script_buf, script_runs
                    nonlocal cur_atom_key, cur_atom_runs, last_base_text, last_base_run
                    if cur_script != "normal" and script_buf:
                        mark = "^" if cur_script == "sup" else "_"
                        piece = f"{mark}{{{script_buf}}}"
                        text += piece
                        if cur_atom_runs is not None:
                            cur_atom_key += piece
                            cur_atom_runs.extend(script_runs)
                            math_atoms[cur_atom_key] = list(cur_atom_runs)
                        elif last_base_text and last_base_run is not None:
                            cur_atom_key = last_base_text + piece
                            cur_atom_runs = [last_base_run] + list(script_runs)
                            math_atoms[cur_atom_key] = list(cur_atom_runs)
                        else:
                            math_atoms[piece] = list(script_runs)
                    cur_script = "normal"
                    script_buf = ""
                    script_runs = []

                for idx_s, s in enumerate(part):
                    sr = pdf.Rect(s["bbox"])
                    if not sr.is_empty:
                        span_rects.append(sr)
                    sfont = _strip_subset(s.get("font", ""))
                    sflags = s.get("flags", 0)
                    if not _is_math_span(s, body_font):
                        all_math = False
                    kind = (
                        _classify_script(s, base_size, base_y)
                        if (idx_s > 0 or len(part) > 1)
                        else "normal"
                    )
                    if kind != "normal":
                        stxt = s["text"].strip()
                        srun = (stxt, kind, sfont, _math_role(sfont, sflags, stxt))
                        if cur_script == kind:
                            if (
                                sr.x0 - r.x1 > s["size"] * 0.25
                                and script_buf
                                and not script_buf.endswith(" ")
                            ):
                                script_buf += " "
                                script_runs.append((" ", kind, sfont, "roman"))
                            script_buf += stxt
                            script_runs.append(srun)
                        else:
                            flush_script()
                            cur_script = kind
                            script_buf = stxt
                            script_runs = [srun]
                    else:
                        had_script = cur_script != "normal"
                        flush_script()
                        cur_atom_key = ""
                        cur_atom_runs = None
                        if (
                            text
                            and not text.endswith(" ")
                            and not s["text"].startswith(" ")
                            and (
                                (sr.x0 - r.x1 > s["size"] * 0.15)
                                or (had_script and sr.x0 - r.x1 > s["size"] * 0.10)
                            )
                        ):
                            text += " "
                        text += s["text"]
                        stxt = s["text"].strip()
                        if stxt:
                            tail = re.search(r"([A-Za-zα-ωΑ-Ω0-9]+)$", stxt)
                            if tail:
                                tval = tail.group(1)
                                last_base_text = tval
                                last_base_run = (
                                    tval,
                                    "normal",
                                    sfont,
                                    _math_role(sfont, sflags, tval),
                                )
                            else:
                                last_base_text = ""
                                last_base_run = None
                            if _is_math_span(s, body_font):
                                for m in re.finditer(
                                    r"[A-Za-zα-ωΑ-Ω]+|[∈×≤≥±≈≠∞∑∏∫∂∇⊕⊗⊙∪∩→←∀∃=]",
                                    stxt,
                                ):
                                    tok = m.group(0)
                                    if (
                                        len(tok) == 1
                                        and tok in ("a", "I", "A")
                                        and not MATH_FONT_RE.search(sfont)
                                    ):
                                        continue
                                    if len(tok) <= 4 or any(
                                        ch in MATH_CHARS for ch in tok
                                    ):
                                        trole = _math_role(sfont, sflags, tok)
                                        math_atoms.setdefault(
                                            tok, [(tok, "normal", sfont, trole)]
                                        )
                    r |= sr
                flush_script()
                if not r.is_empty:
                    lines.append(
                        Line(
                            r,
                            text.strip(),
                            base_size,
                            bool(main["flags"] & 16),
                            span_rects,
                            math_atoms or None,
                            None,
                            is_math_line=all_math and base_size <= est_body * 0.85,
                        )
                    )
    return lines


def line_numbers(lines, width, body, exclusions):
    groups = defaultdict(list)
    for i, l in enumerate(lines):
        r = l.rect
        if not re.fullmatch("[0-9]{1,5}", l.text) or l.size > body * 0.9:
            continue
        if not (
            r.x1 < width * 0.14 or r.x0 > width * 0.86 or abs(r.x0 / width - 0.5) < 0.04
        ):
            continue
        if any(center(r) in box for box in exclusions):
            continue
        for edge, x in enumerate([r.x0, r.x1]):
            groups[edge, round(x / 2), round(l.size)].append((r.y0, int(l.text), i))
    found = set()
    for rows in groups.values():
        rows.sort()
        for step in (1, 5, 10):
            run = []
            for a, b in zip(rows, rows[1:]):
                if b[1] - a[1] == step and 0.55 * body < b[0] - a[0] < body * step * 6:
                    if not run:
                        run.append(a[2])
                    run.append(b[2])
                    if len(run) >= 4:
                        found.update(run)
                else:
                    run = []
    return found


def _is_dropcap(line, body):
    return (
        len(line.text) == 1
        and line.text.isupper()
        and line.size >= body * 1.7
    )


def merge_rows(parts, body=10.0):
    rows = []

    anchors = [l for l in parts if not l.is_math_line or l.size > body * 0.85]
    scripts = [l for l in parts if l.is_math_line and l.size <= body * 0.85]

    def sort_key(l):
        y = l.rect.y0 + body * 0.5 if _is_dropcap(l, body) else center(l.rect).y
        return (round(y), l.rect.x0)

    for line in sorted(anchors, key=sort_key):
        if rows:
            anchor = max(rows[-1], key=lambda x: len(x.text))
            ay = anchor.rect.y0 + body * 0.5 if _is_dropcap(anchor, body) else center(anchor.rect).y
            ly = line.rect.y0 + body * 0.5 if _is_dropcap(line, body) else center(line.rect).y
            tol = max(anchor.size if not _is_dropcap(anchor, body) else body, line.size if not _is_dropcap(line, body) else body) * 0.48
            drop_pair = (
                _is_dropcap(anchor, body)
                and len(rows[-1]) == 1
                and line.rect.x0 > anchor.rect.x0
                and abs(line.rect.y0 - anchor.rect.y0) < body * 0.9
            )
            if abs(ay - ly) < tol or drop_pair:
                rows[-1].append(line)
                continue
        rows.append([line])

    # Attach each small math/fraction fragment to its host prose row
    for sc in sorted(scripts, key=sort_key):
        sc_cy = center(sc.rect).y
        best_idx = None
        best_score = 1e9
        for idx, row in enumerate(rows):
            row_cy = median(
                l.rect.y0 + body * 0.5 if _is_dropcap(l, body) else center(l.rect).y
                for l in row
            )
            row_y0 = min(l.rect.y0 for l in row)
            row_y1 = max(l.rect.y1 for l in row)
            if sc.rect.y1 < row_y0 - 2.5 or sc.rect.y0 > row_y1 + 2.5:
                continue
            x_conflict = any(
                min(sc.rect.x1, l.rect.x1) - max(sc.rect.x0, l.rect.x0) > 2.0
                for l in row
            )
            dist = abs(sc_cy - row_cy) + (20.0 if x_conflict else 0.0)
            if dist < best_score:
                best_score = dist
                best_idx = idx
        if best_idx is not None:
            rows[best_idx].append(sc)
        else:
            rows.append([sc])

    rows.sort(key=lambda row: min(l.rect.y0 for l in row))

    for row in rows:
        row.sort(key=lambda l: l.rect.x0)
        normal_sizes = [
            l.size
            for l in row
            if not _is_dropcap(l, body) and not l.is_math_line
        ]
        if not normal_sizes:
            normal_sizes = [l.size for l in row if not _is_dropcap(l, body)]
        row_size = median(normal_sizes) if normal_sizes else median(l.size for l in row)
        base_lines = [
            l
            for l in row
            if not _is_dropcap(l, body)
            and not l.is_math_line
            and l.size >= row_size * 0.85
        ]
        row_mid = (
            median(center(l.rect).y for l in base_lines)
            if base_lines
            else center(row[0].rect).y
        )
        r = pdf.Rect(row[0].rect)
        text = ""
        all_spans = []
        merged_atoms = {}
        all_bars = []
        prev_dropcap = False
        cur_script_kind = None
        for l in row:
            cur_dropcap = _is_dropcap(l, body)
            if l.spans:
                all_spans.extend(l.spans)
            else:
                all_spans.append(l.rect)
            if l.math_atoms:
                merged_atoms.update(l.math_atoms)
            if l.frac_bars:
                all_bars.extend(l.frac_bars)
            piece = l.text
            is_inline_script = False
            script_mark = None
            is_frac = piece.startswith("\\frac{") and piece.endswith("}")
            if (
                not cur_dropcap
                and (l.size <= row_size * 0.82 or l.is_math_line)
                and (is_frac or (len(piece) <= 32 and "{" not in piece and "}" not in piece))
                and text
            ):
                dy = center(l.rect).y - row_mid
                if dy < -row_size * 0.12 or (is_frac and l.rect.y0 < row_mid - row_size * 0.2):
                    script_mark = "^"
                    is_inline_script = True
                elif dy > row_size * 0.14:
                    script_mark = "_"
                    is_inline_script = True
            if is_inline_script and script_mark:
                if cur_script_kind == script_mark and text.endswith("}"):
                    text = text[:-1] + piece + "}"
                else:
                    text += f"{script_mark}{{{piece}}}"
                cur_script_kind = script_mark
            elif (
                cur_script_kind
                and piece.startswith(f"{cur_script_kind}{{")
                and text.endswith("}")
            ):
                m = re.match(
                    r"^(\^|_)\{((?:[^{}]|\{[^{}]*\})+)\}(.*)$", piece, re.S
                )
                if m and m.group(1) == cur_script_kind:
                    text = text[:-1] + m.group(2) + "}" + m.group(3)
                    cur_script_kind = None if m.group(3).strip() else cur_script_kind
                else:
                    text += piece
                    cur_script_kind = None
            else:
                if (
                    text
                    and not (prev_dropcap and piece and piece[0].isupper())
                    and l.rect.x0 - r.x1 > l.size * 0.14
                ):
                    text += " "
                text += piece
                cur_script_kind = (
                    "^"
                    if re.search(r"\^\{(?:[^{}]|\{[^{}]*\})+\}$", text)
                    else (
                        "_"
                        if re.search(r"_\{(?:[^{}]|\{[^{}]*\})+\}$", text)
                        else None
                    )
                )
            r |= l.rect
            prev_dropcap = cur_dropcap
        yield Line(
            r,
            text,
            row_size,
            all(l.bold for l in row),
            all_spans,
            merged_atoms or None,
            all_bars or None,
        )


def join_text(rows):
    text = ""
    for l in rows:
        if (
            text.endswith("-")
            and l.text[0].islower()
            and re.search(r"[a-z]{2}-$", text)
        ):
            text = text[:-1]
        elif text:
            text += " "
        text += l.text
    return re.sub(r"\s+", " ", text).strip()


def reading_key(r, w):
    return (int(r.x0 >= w * 0.47), r.y0, r.x0)


def select(page, model, ended=False):
    w, h = page.rect.width, page.rect.height
    layouts = model.predict(page)
    protected = [r for label, r in layouts if label in PROTECTED]
    boxes = [r for label, r in layouts if label == "plain text"]
    lines = split_lines(page, protected=protected)
    if not lines:
        return [], [], ended, True
    sizes = Counter()
    for l in lines:
        if len(l.text) > 15 and not any(center(l.rect) in b for b in protected):
            sizes[round(l.size, 1)] += len(l.text)
    body = sizes.most_common(1)[0][0] if sizes else 10
    numbers = line_numbers(lines, w, body, protected)
    nums = [lines[i] for i in sorted(numbers)]
    # Academic first pages often classify author lists as ordinary prose.
    abstract_y = min(
        (l.rect.y0 for l in lines if re.match(r"^abstract\b", l.text, re.I)), default=0
    )
    groups = defaultdict(list)
    cutoff = (2, h, w)
    for i, l in enumerate(lines):
        r = l.rect
        if i in numbers or any(center(r) in b for b in protected):
            continue
        if (
            len(l.text) < 64
            and END.match(l.text)
            and (l.bold or len(l.text.split()) <= 4)
        ):
            cutoff = min(cutoff, reading_key(r, w))
        if (
            page.number == 0
            and abstract_y
            and r.y1 < abstract_y - 1
            and r.y0 < h * 0.55
        ):
            continue
        if ended or r.y1 < h * 0.035 or r.y0 > h * 0.955:
            continue
        candidates = [(b.get_area(), j) for j, b in enumerate(boxes) if center(r) in b]
        if candidates:
            groups[min(candidates)[1]].append(l)
    result = []
    for j in sorted(groups, key=lambda k: reading_key(boxes[k], w)):
        rows = list(merge_rows(groups[j], body))
        block_text = join_text(rows)
        abstract = block_text.lower().startswith("abstract")
        if METADATA.search(block_text) or CAPTION.match(block_text):
            continue
        # Skip pseudocode / algorithm listing blocks misclassified as plain text.
        if (
            ("←" in block_text and ("▷" in block_text or "Return" in block_text or sum(bool(re.match(r"^[0-9]+:\s", r.text)) for r in rows) >= 2))
            or sum(bool(re.match(r"^[0-9]+:\s", r.text)) for r in rows) >= 3
        ):
            continue
        if (
            page.number == 0
            and not abstract
            and (
                AFFILIATION.search(block_text)
                or (
                    rows[0].rect.y0 < h * 0.38
                    and len(rows) <= 3
                    and not re.search(r"[.!?]($| )", block_text)
                )
            )
        ):
            continue
        chunks = []
        for row in rows:
            if reading_key(row.rect, w) >= cutoff:
                break
            if (
                not chunks
                or row.rect.y0 - chunks[-1][-1].rect.y1 > body * 0.72
                or len(chunks[-1]) > 45
            ):
                chunks.append([])
            chunks[-1].append(row)
        for chunk in chunks:
            text = join_text(chunk)
            if (
                reading_key(chunk[0].rect, w) >= cutoff
                or CAPTION.match(text)
                or END.match(text)
                or re.match(
                    r"^(?:key\s*words|index terms|copyright|arxiv:|doi:|received\b|©)",
                    text,
                    re.I,
                )
                or "@" in text
                or len(re.findall("[A-Za-z]{2,}", text)) < 4
                or (not abstract and all(l.bold for l in chunk) and len(chunk) < 5)
                or median(l.size for l in chunk) < 0.78 * body
                or (len(chunk) == 1 and (chunk[0].size > body * 1.08 or "=" in text))
                or (
                    not abstract
                    and page.number == 0
                    and chunk[0].rect.y0 < h * 0.21
                    and len(chunk) < 5
                )
            ):
                continue
            formulas = {}
            frac_bars = []
            for ln in chunk:
                if ln.math_atoms:
                    formulas.update(ln.math_atoms)
                if ln.frac_bars:
                    frac_bars.extend(ln.frac_bars)
            p = Paragraph(
                f"p{page.number + 1}-{len(result) + 1}",
                chunk,
                text,
                formulas=formulas or None,
                frac_bars=frac_bars or None,
            )
            if any((p.box & b).get_area() > 0.03 * p.box.get_area() for b in protected):
                continue
            # Collect any stray tiny superscript/subscript spans sitting inside p.box.
            assigned = {id(sr) for ln in chunk for sr in (ln.spans or ())}
            extras = []
            for idx_l, ln in enumerate(lines):
                if idx_l in numbers or ln.size >= body * 0.85:
                    continue
                if any(center(ln.rect) in b for b in protected):
                    continue
                for sr in ln.spans or (ln.rect,):
                    if id(sr) not in assigned and center(sr) in p.box:
                        extras.append(sr)
            if extras:
                p.extra_redacts = extras
            result.append(p)
    return result, nums, ended or cutoff[0] < 2, False
