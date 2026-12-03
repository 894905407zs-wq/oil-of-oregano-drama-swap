#!/usr/bin/env python3
"""Pixel-accurate original-style subtitle renderer for Oil of Oregano-drama-swap.

Grafted from `oil-of-oregano-song-swap/scripts/caption_render.py` and upgraded for
short-form drama ads:

1. NEVER copies raw pixels via LaMa matte subtraction (avoids ghosted boxes, cut words,
   and pouch-print bleed) and NEVER invents Whisper captions on shots that had none
   (e.g. sticker-only CTA shots like `LINK BELOW`).
2. Reads the exact frame-by-frame subtitle timeline directly from each segment's
   untouched source clip (`RUN/master-clean.mp4` + cached Apple Vision / RapidOCR scan).
3. Auto-calibrates film-wide style directly from source pixels, supporting BOTH:
   - Word-highlight karaoke captions (e.g. bold ALL-CAPS white + dark outline/shadow +
     vivid colored rounded pill behind ANY active spoken word on 1- or 2-line captions);
   - Fixed-baseline black-outlined captions (e.g. CapCut/TikTok Helvetica Neue Medium
     + 2px black stroke + soft shadow, locked film-wide center & baseline, outline-ring
     verified over bright pouches/tables).
4. Applies exact case- & punctuation-preserving word rewrites from `plan/segments.json`
   (e.g. `RESILIA.` -> `NUTRISECRET.`) while keeping the highlight pill locked onto the
   exact replaced word(s) at the original video's frame timing.
"""
from __future__ import annotations

import oscompat  # noqa: E402,F401
import difflib
import json
import re
import subprocess
import tempfile
from collections import Counter
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import caption_clean as cc
import competitor as comp
import media_pipeline as media

SCHEMA = 'drama-caption-render-v2'
MIN_EVENT = 2
FLICKER = 8

# Candidate fonts for karaoke bold/heavy captions (tested by exact width + cap-height pixel fit)
KARAOKE_FONT_CANDIDATES = [
    ('/System/Library/Fonts/Supplemental/Arial Black.ttf', 0),
    ('/System/Library/Fonts/Avenir Next.ttc', 8),            # Avenir Next Heavy
    ('/System/Library/Fonts/Avenir Next.ttc', 0),            # Avenir Next Bold
    ('/System/Library/Fonts/HelveticaNeue.ttc', 1),          # Helvetica Neue Bold
    ('/System/Library/Fonts/Supplemental/Arial Bold.ttf', 0),
    ('/System/Library/Fonts/HelveticaNeue.ttc', 9),          # Helvetica Neue Condensed Black
    ('C:/Windows/Fonts/ariblk.ttf', 0),
    ('C:/Windows/Fonts/arialbd.ttf', 0),
    ('C:/Windows/Fonts/segoeuib.ttf', 0),
    (str(Path(__file__).resolve().parents[1] / 'assets/fonts/LiberationSans-Bold.ttf'), 0),
]

# Candidate fonts for fixed-baseline black-outlined captions (exact graft from oil-of-oregano-song-swap)
OUTLINE_FONT_CANDIDATES = [
    ('/System/Library/Fonts/HelveticaNeue.ttc', 10),         # Helvetica Neue Medium
    ('/System/Library/Fonts/HelveticaNeue.ttc', 0),          # Helvetica Neue Regular
    ('/System/Library/Fonts/Supplemental/Arial.ttf', 0),     # Arial Regular
    ('/System/Library/Fonts/HelveticaNeue.ttc', 1),          # Helvetica Neue Bold
    ('/System/Library/Fonts/Supplemental/Arial Bold.ttf', 0),
    ('/System/Library/Fonts/Helvetica.ttc', 0),
    ('C:/Windows/Fonts/arial.ttf', 0),
    ('C:/Windows/Fonts/arialbd.ttf', 0),
    ('C:/Windows/Fonts/segoeui.ttf', 0),
    (str(Path(__file__).resolve().parents[1] / 'assets/fonts/LiberationSans-Bold.ttf'), 0),
]

COMMON_SHORT_WORDS = {
    'a', 'i', 'in', 'on', 'of', 'to', 'no', 'so', 'go', 'do', 'my', 'me', 'we', 'he', 'up', 'at', 'by', 'or', 'if', 'it', 'is', 'as', 'be',
    'the', 'and', 'for', 'but', 'not', 'you', 'all', 'can', 'had', 'her', 'was', 'one', 'our', 'out', 'day', 'get', 'has', 'him', 'his',
    'how', 'man', 'new', 'now', 'old', 'see', 'two', 'way', 'who', 'did', 'its', 'let', 'put', 'say', 'she', 'too', 'use', 'off',
    'stop', 'week', 'same', 'good', 'back', 'long', 'take', 'took', 'held', 'came', 'went', 'said', 'made', 'more', 'most', 'only', 'over',
    'such', 'than', 'that', 'them', 'then', 'this', 'time', 'very', 'when', 'will', 'with', 'your', 'from', 'have', 'been', 'into', 'just',
    'like', 'look', 'make', 'much', 'must', 'name', 'need', 'next', 'open', 'part', 'real', 'rest', 'room', 'side', 'some', 'tell', 'they',
    'want', 'well', 'were', 'what', 'work', 'year', 'body', 'life', 'home', 'love', 'face', 'hand', 'head', 'mind', 'felt', 'down', 'write',
    'sale', 'ends', 'today', 'right', 'weeks', 'years', 'first', 'still', 'stock', 'night', 'pouch', 'house', 'woman', 'women', 'after',
    'about', 'every', 'never', 'other', 'there', 'their', 'these', 'thing', 'think', 'three', 'under', 'where', 'which', 'while', 'world',
    'would', 'could', 'going', 'being', 'doing', 'taken', 'given', 'found', 'heard', 'built', 'clean', 'clear', 'quiet', 'sleep', 'slept',
    'drain', 'trend', 'watch', 'order', 'month', 'glass', 'water', 'known', 'knows', 'tried', 'takes', 'stuff', 'works', 'every', 'morning',
}

STOP = {
    'and', 'the', 'for', 'from', 'her', 'his', 'you', 'your', 'with', 'out', 'off', 'one', 'are', 'was', 'but', 'not', 'its', 'that', 'this',
    'de', 'la', 'el', 'en', 'un', 'una', 'con', 'por', 'para', 'del', 'los', 'las', 'al', 'que', 'tus', 'sus', 'mis',
}


def tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9áéíóúñüÁÉÍÓÚÑÜ'%]+", text or '')


def _norm(tok: str) -> str:
    return re.sub(r"[^a-z0-9áéíóúñü'%]", '', (tok or '').lower())


def match_case(old: str, new: str) -> str:
    if old.isupper() and len(old) > 1:
        return new.upper()
    if old[:1].isupper():
        return ' '.join('NutriSecret' if w.lower() == 'nutrisecret' else (w[:1].upper() + w[1:]) for w in new.split())
    return new.lower() if old.islower() else new


def load_font(style: dict, size: float | None = None) -> ImageFont.FreeTypeFont:
    sz = max(8, int(round(size if size is not None else style.get('font_size', 32))))
    fp = style.get('font_path')
    idx = int(style.get('font_index', 0))
    if fp and Path(fp).is_file():
        return ImageFont.truetype(fp, sz, index=idx)
    cands = OUTLINE_FONT_CANDIDATES if style.get('outlined') else KARAOKE_FONT_CANDIDATES
    for p, i in cands:
        if Path(p).is_file():
            return ImageFont.truetype(p, sz, index=i)
    return ImageFont.load_default()


def strokes(white: np.ndarray) -> np.ndarray:
    """White pixels that are letter strokes (solid bright backgrounds wider than a stroke removed)."""
    m = white.astype(np.uint8)
    solid = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((11, 11), np.uint8))
    return white & ~cv2.dilate(solid, np.ones((3, 3), np.uint8)).astype(bool)


def measure_outline(crop: np.ndarray, white: np.ndarray) -> tuple[bool, float]:
    """Detect whether white letter strokes are surrounded by a crisp dark outline."""
    if white.sum() < 12:
        return False, 0.0
    m = white.astype(np.uint8)
    outer = cv2.dilate(m, np.ones((5, 5), np.uint8)).astype(bool)
    inner = cv2.dilate(m, np.ones((3, 3), np.uint8)).astype(bool)
    ring = outer & ~white
    if ring.sum() < 12:
        return False, 0.0
    luma = crop.max(axis=2)
    dark_ratio = float((luma[ring] <= 75).mean())
    tight_ring = inner & ~white
    tight_dark = float((luma[tight_ring] <= 90).mean()) if tight_ring.any() else dark_ratio
    return (dark_ratio >= 0.38 or tight_dark >= 0.48), max(dark_ratio, tight_dark)


def box_colour(frame: np.ndarray, box) -> np.ndarray | None:
    """Median RGB of saturated highlight pill inside box if >= 18% of box is saturated non-skin highlight."""
    H, W = frame.shape[:2]
    x, y, w, h = [int(round(v)) for v in box]
    x0, y0 = max(0, x - 6), max(0, y - 8)
    x1, y1 = min(W, x + w + 6), min(H, y + h + 8)
    patch = frame[y0:y1, x0:x1].reshape(-1, 3).astype(np.int16)
    if len(patch) < 20:
        return None
    sat = patch.max(1) - patch.min(1)
    # Vivid highlight pill (high saturation, bright max channel)
    bright = patch.max(1) >= 130
    coloured = patch[(sat >= 85) & bright]
    if len(coloured) < max(35, patch.shape[0] * 0.14):
        return None
    # Verify colour cluster tightness (a solid highlight pill has tight RGB std; skin/leaves/backgrounds vary wildly)
    med = np.median(coloured, axis=0)
    close = np.abs(coloured - med).max(axis=1) <= 45
    if close.mean() < 0.55 or close.sum() < 35:
        return None
    return np.median(coloured[close], axis=0)


def _runs(cols: np.ndarray, gap: int) -> list[tuple[int, int]]:
    idx = np.flatnonzero(cols)
    if not len(idx):
        return []
    out, a, p = [], int(idx[0]), int(idx[0])
    for c in idx[1:]:
        c = int(c)
        if c - p > gap:
            out.append((a, p + 1))
            a = c
        p = c
    out.append((a, p + 1))
    return out


def _seg_vocab(seg: dict, extra_brands: set[str]) -> list[str]:
    words: list[str] = ['Carvacrol', 'Oregano', 'Thymoquinone', 'NutriSecret', 'Ethiopian', 'Softgels']
    for sp in seg.get('speech') or []:
        words.extend(tokens(sp.get('text') or ''))
    rw = seg.get('rewrites') or {}
    for r in (rw.get('dialogue') or []) + (rw.get('vo') or []):
        words.extend(tokens(r.get('original') or ''))
        words.extend(tokens(r.get('rewrite') or ''))
    for b in extra_brands:
        words.extend(tokens(b))
    # Remove known Whisper ASR misspellings of carvacrol/oregano so canonical spellings win
    bad_asr = {'carvankal', 'carvancryl', 'carvancrol', 'carvancol', 'organo'}
    words = [w for w in words if w.lower() not in bad_asr]
    return list(dict.fromkeys(words))


def _seg_mapping(seg: dict, extra_brands: set[str], target_brand: str = 'NutriSecret') -> dict[str, str]:
    """Build {old_lower: new_word} mapping for this segment from rewrites + competitor brand names."""
    out: dict[str, str] = {}
    for b in extra_brands:
        b_clean = b.strip()
        if b_clean and len(b_clean) >= 4:
            out[b_clean.lower()] = target_brand
    # Common ASR/OCR variants of competitor brand
    for k in list(out.keys()):
        if k == 'resilia':
            for v in ('recilia', 'resillia', 'resilaia', 'resilias'):
                out.setdefault(v, target_brand)
    rw = seg.get('rewrites') or {}
    for r in (rw.get('dialogue') or []) + (rw.get('vo') or []):
        a = tokens(r.get('original') or '')
        b = tokens(r.get('rewrite') or '')
        for tag, i0, i1, j0, j1 in difflib.SequenceMatcher(None, [t.lower() for t in a], [t.lower() for t in b], autojunk=False).get_opcodes():
            if tag != 'replace':
                continue
            old, new = a[i0:i1], b[j0:j1]
            phrase_k = ' '.join(old).lower()
            phrase_v = ' '.join(new)
            if phrase_k and phrase_v and phrase_k != phrase_v.lower():
                if ' ' in phrase_k or (len(phrase_k) >= 3 and phrase_k not in STOP):
                    out[phrase_k] = phrase_v
            if len(old) == len(new) and len(old) <= 2:
                for o, n in zip(old, new):
                    ol = o.lower()
                    if len(ol) >= 3 and ol not in STOP and ol != n.lower():
                        out[ol] = n
    return out


def _says_spoken(text: str, spoken_set: set[str]) -> bool:
    ws = [_norm(t) for t in text.split()]
    ws = [w for w in ws if w]
    if not ws:
        return False
    long_ws = [w for w in ws if len(w) >= 3]
    if long_ws:
        for w in long_ws:
            if w in spoken_set:
                return True
            if any(abs(len(w) - len(s)) <= 2 and difflib.SequenceMatcher(None, w, s).ratio() >= 0.76 for s in spoken_set if len(s) >= 3):
                return True
        return False
    return all(w in spoken_set or w in COMMON_SHORT_WORDS for w in ws)


def _is_product_print_only(text: str, spoken_set: set[str]) -> bool:
    """Reject packaging print (like '60 SOFTGELS', 'DIETARY SUPPLEMENT', 'LINK BELOW', 'OIL OF OREGANO',
    'WITH BLACK SEED', 'RESILIA / OIL OF') when it is NOT spoken in this segment."""
    low = text.strip().lower()
    pouch_phrases = (
        'dietary supplement', 'softgels', 'link below', 'money-back', 'money back',
        'equivalent', 'botanical formula', 'third-party', 'with black seed',
        'oil of oregano', 'oil of', 'uil of',
    )
    if any(p in low for p in pouch_phrases):
        # Allow only if full spoken overlap (e.g. "oregano oil" vs pouch "oil of oregano")
        if not _says_spoken(text, spoken_set) or any(p in low for p in ('oil of', 'uil of', 'with black seed', 'dietary supplement', 'link below')):
            return True
    # Single-word packaging labels if not spoken
    ws = [_norm(t) for t in text.split() if _norm(t)]
    if not ws:
        return True
    banned = {_norm(w) for p in cc.PRODUCT_WORDS for w in p.split() if len(_norm(w)) >= 4} - spoken_set
    if all(w in banned for w in ws):
        return True
    return False


def _preserve_punct_case(raw_tok: str, target_word: str, force_upper: bool = False) -> str:
    m = re.match(r'^([^A-Za-z0-9áéíóúñüÁÉÍÓÚÑÜ%]*)(.*?)([^A-Za-z0-9áéíóúñüÁÉÍÓÚÑÜ%]*)$', raw_tok)
    if not m:
        return target_word.upper() if force_upper else target_word
    lead, core, trail = m.groups()
    # Collapse accidental double punctuation like ".."
    trail = re.sub(r'([,.!?])\1+$', r'\1', trail)
    if not core:
        return raw_tok
    if force_upper or (core.isupper() and len(core) > 1):
        fixed = target_word.upper()
    elif core[:1].isupper() and core[1:].islower():
        fixed = 'NutriSecret' if target_word.lower() == 'nutrisecret' else (target_word[:1].upper() + target_word[1:])
    else:
        fixed = match_case(core, target_word)
    return f'{lead}{fixed}{trail}'


def _looks_like_clean_word(core: str) -> bool:
    if not core or len(core) > 22:
        return False
    if re.fullmatch(r'\d+(?:%|-[A-Za-zÁÉÍÓÚÑÜáéíóúñü]+)?', core):
        return True
    if not re.fullmatch(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü][A-Za-z'áéíóúñüÁÉÍÓÚÑÜ-]*", core):
        return False
    low = core.lower()
    if len(low) >= 3 and not re.search(r'[aeiouyáéíóúü]', low):
        return False
    if re.search(r'([a-z])\1\1', low):
        return False
    return True


def clean_line(text: str, words: list[str], verified_caption: bool = False, force_upper: bool = False) -> str:
    """Clean OCR caption line against segment speech vocabulary while preserving exact punctuation & apostrophes."""
    lower = {w.lower(): w for w in words}
    raw_text = re.sub(r'\s*[•·|]\s*$', '', (text or '').strip())
    raw_text = raw_text.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
    out: list[str] = []
    # Common OCR noise strip (stray ® / © / ™ misread from punctuation)
    raw_text = re.sub(r'[®©™]+', '.', raw_text)
    toks = raw_text.split()
    for idx, tok in enumerate(toks):
        if tok in ('|', 'l', 'L', '1') and ('i' in lower or force_upper) and len(toks) >= 2:
            out.append('I')
            continue
        if idx == 0 and tok == 'U' and 'i' in lower and 'u' not in lower and len(toks) >= 2:
            out.append('I')
            continue
        m = re.match(r'^([^A-Za-z0-9áéíóúñüÁÉÍÓÚÑÜ%]*)(.*?)([^A-Za-z0-9áéíóúñüÁÉÍÓÚÑÜ%]*)$', tok)
        lead, core, trail = m.groups() if m else ('', tok, '')
        lead = re.sub(r'^[-–—•·]+', '', lead)
        trail = re.sub(r'([,.!?])\1+$', r'\1', trail)
        if core.endswith("'s") and trail == "'":
            trail = ''
        if not core:
            continue
        key = core.lower()
        # Preserve hyphenated compounds (HIGH-END, 30-DAY) and percentages (70%) verbatim
        if re.fullmatch(r'\d+%', core) or re.fullmatch(r'[A-Za-z0-9]+-[A-Za-z0-9]+', core):
            val = core.upper() if force_upper else core
            out.append(f'{lead}{val}{trail}')
            continue
        # Fix common OCR contraction drop ("ITS" -> "IT'S" when "it's" is spoken)
        if key == 'its' and "it's" in lower:
            out.append(_preserve_punct_case(f'{lead}{core}{trail}', "it's", force_upper=force_upper))
            continue
        if key == 'dont' and "don't" in lower:
            out.append(_preserve_punct_case(f'{lead}{core}{trail}', "don't", force_upper=force_upper))
            continue
        if key == 'aint' and "ain't" in lower:
            out.append(_preserve_punct_case(f'{lead}{core}{trail}', "ain't", force_upper=force_upper))
            continue
        if key in lower:
            val = lower[key].upper() if force_upper else (core if not (idx > 0 and core == 'It' and lower[key] == 'it') else 'it')
            out.append(f'{lead}{val}{trail}')
            continue
        # Fix OCR trailing noise glued to a spoken word (e.g. "AND1" -> "AND", "OREGANO@S" -> "OREGANO")
        prefix_hit = next(
            (w for w in sorted(lower, key=len, reverse=True)
             if len(w) >= 3 and key.startswith(w) and len(key) - len(w) <= 3
             and (not key[len(w):].isalpha() or key[len(w):] in ('s', 'ss', 'as', 'a'))),
            None,
        )
        if prefix_hit and key != prefix_hit + 's':
            out.append(_preserve_punct_case(f'{lead}{core[:len(prefix_hit)]}{trail}', lower[prefix_hit], force_upper=force_upper))
            continue
        # Fuzzy match against spoken vocabulary (high threshold so valid distinct words aren't mutated)
        best = max(lower, key=lambda w: difflib.SequenceMatcher(None, key, w).ratio(), default=None)
        ratio = difflib.SequenceMatcher(None, key, best).ratio() if best else 0.0
        if best and ratio >= 0.78 and abs(len(key) - len(best)) <= 2:
            if verified_caption and ratio < 0.88 and key in COMMON_SHORT_WORDS:
                val = core.upper() if force_upper else core
                out.append(f'{lead}{val}{trail}')
            else:
                out.append(_preserve_punct_case(f'{lead}{core}{trail}', lower[best], force_upper=force_upper))
            continue
        if verified_caption and (key in COMMON_SHORT_WORDS or _looks_like_clean_word(core)):
            val = core.upper() if force_upper else core
            out.append(f'{lead}{val}{trail}')
    return ' '.join(out)


def remap_with_lit(text: str, lit_idx: int | None, mapping: dict[str, str]) -> tuple[str, int | None]:
    """Replace old brand/product words in `text` while keeping `lit_idx` locked on the replaced word."""
    if not mapping or not text:
        return text, lit_idx
    toks = text.split()
    cur_lit = lit_idx
    for _ in range(4):
        low = [_norm(t) for t in toks]
        best = None
        for k, v in mapping.items():
            kt, vt = k.split(), v.split()
            for i in range(len(kt)):
                for p in range(len(low)):
                    n = 0
                    while i + n < len(kt) and p + n < len(low) and kt[i + n] == low[p + n]:
                        n += 1
                    if n and any(len(w) >= 3 and w not in STOP for w in kt[i:i + n]) and (best is None or n > best[0]):
                        best = (n, p, i, kt, vt)
        if not best:
            break
        n, p, i, kt, vt = best
        a = round(i * len(vt) / len(kt))
        b = max(a + 1, round((i + n) * len(vt) / len(kt)))
        new = list(vt[a:b] or vt[-1:])
        old = toks[p:p + n]
        lead = re.match(r'^([^A-Za-z0-9áéíóúñüÁÉÍÓÚÑÜ]*)', old[0]).group(1)
        tail = old[-1][len(old[-1].rstrip(',.!?"\'')):]
        if all(o.isupper() and len(_norm(o)) > 1 for o in old):
            new = [w.upper() for w in new]
        elif all(o[:1].isupper() for o in old if _norm(o)):
            new = ['NutriSecret' if w.lower() == 'nutrisecret' else (w[:1].upper() + w[1:]) for w in new]
        elif old[0][:1].isupper():
            new = [('NutriSecret' if new[0].lower() == 'nutrisecret' else (new[0][:1].upper() + new[0][1:]))] + [
                'NutriSecret' if w.lower() == 'nutrisecret' else w.lower() for w in new[1:]
            ]
        else:
            new = ['NutriSecret' if w.lower() == 'nutrisecret' else w.lower() for w in new]
        new[0] = lead + new[0]
        new[-1] += tail
        # Update lit_idx if it falls in or after replaced span
        if cur_lit is not None:
            if p <= cur_lit < p + n:
                cur_lit = p + min(len(new) - 1, cur_lit - p)
            elif cur_lit >= p + n:
                cur_lit += len(new) - n
        toks = toks[:p] + new + toks[p + n:]
    return ' '.join(toks), cur_lit


def rows_of(dets: list[dict]) -> list[dict]:
    """Group horizontally adjacent OCR detections on the same visual line into single rows."""
    rows: list[dict] = []
    for d in sorted(dets, key=lambda d: (d['bbox'][1], d['bbox'][0])):
        x, y, w, h = d['bbox']
        placed = False
        for r in rows:
            rx, ry, rw, rh = r['bbox']
            ov = min(y + h, ry + rh) - max(y, ry)
            if ov >= 0.45 * min(h, rh):
                nx, ny = min(x, rx), min(y, ry)
                r['bbox'] = [nx, ny, max(x + w, rx + rw) - nx, max(y + h, ry + rh) - ny]
                r['parts'].append(d)
                placed = True
                break
        if not placed:
            rows.append({'bbox': list(d['bbox']), 'parts': [d]})
    for r in rows:
        r['parts'].sort(key=lambda p: p['bbox'][0])
        r['text'] = ' '.join(p['text'].strip() for p in r['parts'] if p['text'].strip())
    rows.sort(key=lambda r: r['bbox'][1] + r['bbox'][3] / 2.0)
    return rows


def detect_row_highlight(frame: np.ndarray, row_box, words: list[str], highlight_rgb: tuple[int, int, int] | None,
                         font_ref: ImageFont.FreeTypeFont | None = None) -> dict:
    """Measure pixel state of one caption row: white strokes, black outline, ink fill ratio, and EXACT active highlighted word index."""
    H, W = frame.shape[:2]
    x, y, w, h = [int(round(v)) for v in row_box]
    X0, Y0 = max(0, x - 18), max(0, y - 18)
    X1, Y1 = min(W, x + w + 18), min(H, y + h + 18)
    crop = frame[Y0:Y1, X0:X1].astype(np.int16)
    if crop.size == 0 or w <= 0 or h <= 0:
        return {'valid': False}
    spread = crop.max(axis=2) - crop.min(axis=2)
    white_full = (crop.min(axis=2) >= 195) & (spread <= 36)
    # Clamp strictly to the OCR row box (+/- 3px) so nearby white shirts/pouches NEVER distort width/height or lit_idx!
    bx0, by0 = max(0, x - X0 - 3), max(0, y - Y0 - 3)
    bx1, by1 = min(crop.shape[1], x - X0 + w + 3), min(crop.shape[0], y - Y0 + h + 3)
    box_mask = np.zeros(white_full.shape, bool)
    box_mask[by0:by1, bx0:bx1] = True
    # Reject dark text printed on a bright white pouch/paper surface (e.g. Resilia pouch 'OIL OF OREGANO')
    raw_bright_bg = float(((crop[by0:by1, bx0:bx1].min(axis=2) >= 195) & (spread[by0:by1, bx0:bx1] <= 35)).mean())
    white = strokes(white_full) & box_mask
    white_strict = strokes((crop.min(axis=2) >= 215) & (spread <= 32)) & box_mask

    lit_idx = None
    box_h = pad_x = pad_y = None
    hmask = np.zeros(white.shape, bool)
    if highlight_rgb is not None:
        h_arr = np.array(highlight_rgb, np.int16)
        dist = np.abs(crop - h_arr).max(axis=2)
        sat = crop.max(axis=2) - crop.min(axis=2)
        hmask = (dist <= 52) & (sat >= 65)
        # Find horizontal runs of highlight pill columns
        col_frac = hmask.mean(axis=0)
        hruns = _runs(col_frac >= 0.28, gap=6)
        best_pill = None
        for hx0, hx1 in hruns:
            if hx1 - hx0 < 14:
                continue
            sub = hmask[:, hx0:hx1]
            rys = np.flatnonzero(sub.mean(axis=1) >= 0.35)
            if len(rys) < max(12, int(h * 0.7)):
                continue
            hy0, hy1 = int(rys[0]), int(rys[-1])
            score = (hx1 - hx0) * (hy1 - hy0)
            if best_pill is None or score > best_pill[0]:
                best_pill = (score, hx0, hy0, hx1, hy1)
        if best_pill is not None and words:
            _, hx0, hy0, hx1, hy1 = best_pill
            box_h = int(hy1 - hy0 + 1)
            # Measure exact letter extent inside the pill using strict white pixels for accurate pad_x / pad_y
            w_in = white_strict[hy0:hy1 + 1, hx0:hx1]
            wy, wx = np.nonzero(w_in)
            if len(wy) >= 8:
                pad_y = float(((hy1 - hy0) - (wy.max() - wy.min())) / 2.0)
                pad_x = float(((hx1 - hx0 - 1) - (wx.max() - wx.min())) / 2.0)
            # Map pill horizontal span to exact word index:
            # When fitted font is available, center words at W/2 (or OCR box center) directly to avoid white-background drift!
            px0, px1 = X0 + hx0, X0 + hx1
            pcx = (px0 + px1) / 2.0
            if font_ref is not None:
                sp = font_ref.getlength(' ')
                wws = [max(4.0, font_ref.getlength(wd)) for wd in words]
                tot = sum(wws) + sp * max(0, len(words) - 1)
                ocr_cx = x + w / 2.0
                row_cx = (W / 2.0) if abs(ocr_cx - W / 2.0) <= 28.0 else ocr_cx
                cur_x = row_cx - tot / 2.0
                scale = 1.0
            else:
                row_left = float(x)
                row_span = max(1.0, float(w))
                sp = 1.0
                wws = [max(1.0, float(len(wd))) for wd in words]
                tot = sum(wws) + sp * max(0, len(words) - 1)
                scale = row_span / max(1.0, tot)
                cur_x = row_left
            best_i, best_ov = None, -1e9
            for wi, ww in enumerate(wws):
                wx0 = cur_x
                wx1 = cur_x + ww * scale
                cur_x = wx1 + sp * scale
                ov = min(wx1, px1) - max(wx0, px0)
                dist_c = abs((wx0 + wx1) / 2.0 - pcx)
                metric = ov - 0.35 * dist_c
                if metric > best_ov:
                    best_ov = metric
                    best_i = wi
            if best_i is not None:
                lit_idx = best_i

    # Measure black outline on non-pill white strokes so the bright blue pill doesn't hide the dark stroke!
    non_pill_white = white & ~cv2.dilate(hmask.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    has_outline, dark_ratio = measure_outline(crop, non_pill_white if non_pill_white.sum() >= 16 else white)

    inner_white = float(white[by0:by1, bx0:bx1].mean())
    if raw_bright_bg > 0.52 and not has_outline and lit_idx is None:
        return {'valid': False}
    valid = bool((has_outline and inner_white >= 0.025) or (lit_idx is not None and inner_white >= 0.015) or (inner_white >= 0.05 and inner_white <= 0.58))
    if not valid:
        return {'valid': False}

    ys_w, xs_w = np.nonzero(white_strict if white_strict.sum() >= 12 else white)
    if not len(ys_w):
        return {'valid': False}
    w_top = int(Y0 + ys_w.min())
    w_bot = int(Y0 + ys_w.max())
    w_left = int(X0 + xs_w.min())
    w_right = int(X0 + xs_w.max())
    # Measure true un-eroded white ink ratio inside the tight letter bbox (heavy fonts like Arial Black / Avenir Next Heavy ~0.44+)
    raw_white_box = ((crop.min(axis=2) >= 215) & (spread <= 32)) & box_mask
    tight_box = raw_white_box[ys_w.min():ys_w.max() + 1, xs_w.min():xs_w.max() + 1]
    ink_ratio = float(tight_box.mean()) if tight_box.size else 0.42
    return {
        'valid': True,
        'outlined': has_outline,
        'dark_ratio': dark_ratio,
        'lit_idx': lit_idx,
        'box_h': box_h,
        'pad_x': pad_x,
        'pad_y': pad_y,
        'letter': int(w_bot - w_top + 1),
        'w_top': w_top,
        'w_bot': w_bot,
        'w_width': int(w_right - w_left + 1),
        'w_cx': (w_left + w_right) / 2.0,
        'w_cy': (w_top + w_bot) / 2.0,
        'ink_ratio': ink_ratio,
    }


def frames_of(video: Path):
    cap = cv2.VideoCapture(str(video))
    while True:
        ok, f = cap.read()
        if not ok:
            break
        yield f[:, :, ::-1]
    cap.release()


def _source_clip_and_scan(run: Path, master: Path, seg: dict, fps: float):
    """Ensure untouched source clip & cached OCR scan exist for segment `seg`."""
    gid = seg['id']
    a, b = int(seg['in_frame']), int(seg['out_frame'])
    n_frames = max(1, b - a)
    work = run / 'captions' / 'src_scans'
    work.mkdir(parents=True, exist_ok=True)
    # Reuse existing RUN/clips/G##.hq.mp4 if exact frame count matches
    clip = run / 'clips' / f'{gid}.hq.mp4'
    if not clip.is_file() or abs(int(media.probe(str(clip)).get('frame_count') or 0) - n_frames) > 2:
        clip = work / f'{gid}.src.mp4'
        if not clip.is_file() or abs(int(media.probe(str(clip)).get('frame_count') or 0) - n_frames) > 2:
            subprocess.run([
                media.binary('ffmpeg'), '-v', 'error', '-y',
                '-ss', f'{a / fps:.6f}', '-i', str(master), '-frames:v', str(n_frames),
                '-an', '-c:v', 'libx264', '-crf', '10', '-pix_fmt', 'yuv420p', str(clip),
            ], check=True)
    scan_json = work / f'{gid}.ocr.json'
    if scan_json.is_file():
        scan = json.loads(scan_json.read_text(encoding='utf-8'))
        if abs(int(scan.get('frame_count') or 0) - n_frames) <= 2:
            return clip, scan
    scan = cc._scan(clip, work / f'{gid}.work')
    scan_json.write_text(json.dumps(scan, ensure_ascii=False), encoding='utf-8')
    return clip, scan


def _filter_caption_detections(scan: dict, spoken_set: set[str], film_band_y: float | None = None,
                               max_dy: float | None = None) -> dict[int, list[dict]]:
    """Filter OCR detections down to real subtitle lines in the subtitle band."""
    W, H = int(scan['width']), int(scan['height'])
    cands = []
    for d in scan.get('detections') or []:
        if d.get('confidence', 1.0) < 0.55:
            continue
        x, y, w, h = d['bbox']
        if h < max(14, int(H * 0.011)) or h > int(H * 0.075):
            continue
        cy = y + h / 2.0
        cx = x + w / 2.0
        if cy < H * 0.18 or cy > H * 0.93:
            continue
        if abs(cx - W / 2.0) > W * 0.36:
            continue
        txt = (d.get('text') or '').strip()
        if not txt:
            continue
        if _is_product_print_only(txt, spoken_set):
            continue
        if film_band_y is not None:
            dy_lim = max_dy if max_dy is not None else max(75.0, H * 0.085)
            if abs(cy - film_band_y) > dy_lim:
                continue
        else:
            if not _says_spoken(txt, spoken_set):
                continue
        cands.append(d)
    if not cands:
        return {}
    if film_band_y is None:
        med_y = float(np.median([d['bbox'][1] + d['bbox'][3] / 2.0 for d in cands]))
        cands = [d for d in cands if abs((d['bbox'][1] + d['bbox'][3] / 2.0) - med_y) <= max(75.0, H * 0.085)]
    per: dict[int, list[dict]] = {}
    for d in cands:
        per.setdefault(int(d['frame']), []).append(d)
    # Bridge brief 1-3 frame OCR gaps
    fkeys = sorted(per)
    for f0, f1 in zip(fkeys, fkeys[1:]):
        if 1 < f1 - f0 <= 3:
            for fm in range(f0 + 1, f1):
                per[fm] = per[f0 if fm - f0 <= f1 - fm else f1]
    return per


def _probe_film_style(seg_sources: list[tuple[dict, Path, dict, dict[int, list[dict]]]]):
    """Detect film-wide subtitle mode (karaoke highlight pill vs black-outlined), band Y, uppercase, and highlight RGB."""
    band_ys = []
    hi_colors = []
    outline_votes = []
    upper_votes = []
    W, H = 720, 1280
    for seg, clip, scan, per in seg_sources:
        W, H = int(scan['width']), int(scan['height'])
        if not per:
            continue
        fkeys = sorted(per)
        want = set(fkeys[::max(1, len(fkeys) // 10)])
        for k, frame in enumerate(frames_of(clip)):
            if k not in want:
                continue
            for r in rows_of(per[k]):
                bx = r['bbox']
                band_ys.append(bx[1] + bx[3] / 2.0)
                letters = re.findall(r'[A-Za-z]', r['text'])
                if len(letters) >= 4:
                    upper_votes.append(sum(c.isupper() for c in letters) / len(letters) >= 0.8)
                hc = box_colour(frame, bx)
                if hc is not None:
                    hi_colors.append(hc)
                # Check dark outline
                x, y, w, h = [int(round(v)) for v in bx]
                X0, Y0 = max(0, x - 6), max(0, y - 6)
                X1, Y1 = min(W, x + w + 6), min(H, y + h + 6)
                crop = frame[Y0:Y1, X0:X1].astype(np.int16)
                if crop.size:
                    sp = crop.max(2) - crop.min(2)
                    wh = strokes((crop.min(2) >= 185) & (sp <= 38))
                    ol, _ = measure_outline(crop, wh)
                    outline_votes.append(ol)
    film_band_y = float(np.median(band_ys)) if band_ys else round(H * 0.77, 1)
    has_highlight = len(hi_colors) >= 3
    hi_rgb = tuple(int(round(v)) for v in np.median(hi_colors, axis=0)) if has_highlight else None
    film_outlined = (not has_highlight) and len(outline_votes) >= 3 and (sum(outline_votes) >= len(outline_votes) * 0.45)
    has_stroke = len(outline_votes) >= 2 and (sum(outline_votes) >= len(outline_votes) * 0.35)
    all_upper = bool(upper_votes) and (sum(upper_votes) >= len(upper_votes) * 0.7)
    return {
        'W': W, 'H': H,
        'film_band_y': film_band_y,
        'outlined': film_outlined,
        'has_stroke': has_stroke,
        'highlight': hi_rgb,
        'uppercase': all_upper,
    }


def _fit_style(samples: list[dict], probe: dict) -> dict:
    """Pixel-fit exact font family, size, stroke width, shadow, highlight box padding, and locked vertical anchor."""
    W, H = probe['W'], probe['H']
    outlined = probe['outlined']
    hi_rgb = probe['highlight']
    cands = OUTLINE_FONT_CANDIDATES if outlined else KARAOKE_FONT_CANDIDATES
    avail = [(fp, idx) for fp, idx in cands if Path(fp).is_file()]

    # Deduplicate by row text using median measured width & height
    clean = [s for s in samples if s.get('w_width') and s.get('letter') and len(s['text']) >= 5]
    if not clean:
        clean = [s for s in samples if s.get('w_width') and s.get('letter')]
    by_txt: dict[str, list[dict]] = {}
    for s in clean:
        by_txt.setdefault(s['text'], []).append(s)
    agg = [{
        'text': txt,
        'w_width': float(np.median([g['w_width'] for g in grp])),
        'letter': float(np.median([g['letter'] for g in grp])),
        'w_top': float(np.median([g['w_top'] for g in grp])),
        'w_bot': float(np.median([g['w_bot'] for g in grp])),
        'w_cx': float(np.median([g['w_cx'] for g in grp])),
        'w_cy': float(np.median([g['w_cy'] for g in grp])),
        'ink_ratio': float(np.median([g.get('ink_ratio', 0.35) for g in grp])),
        'n_rows': int(round(float(np.median([g.get('n_rows', 1) for g in grp])))),
        'row_idx': int(round(float(np.median([g.get('row_idx', 0) for g in grp])))),
    } for txt, grp in by_txt.items()]

    def _font_ink_ratio(f, text):
        l, t, r, b = f.getbbox(text, anchor='ls')
        w_b, h_b = max(1, int(r - l)), max(1, int(b - t))
        im = Image.new('L', (w_b + 4, h_b + 4), 0)
        ImageDraw.Draw(im).text((2 - l, 2 - t), text, font=f, fill=255, anchor='ls')
        arr = np.asarray(im) >= 128
        return float(arr[2:2 + h_b, 2:2 + w_b].mean())

    dummy = ImageDraw.Draw(Image.new('L', (10, 10)))
    best_fit = None
    sz_lo, sz_hi = (18, 42) if outlined else (22, 54)
    med_src_ink = float(np.median([g['ink_ratio'] for g in agg[:25]])) if agg else 0.38
    sample_txts = [g['text'] for g in agg[:12]]
    for rank, (fp, idx) in enumerate(avail[:6]):
        for sz in range(sz_lo, sz_hi):
            try:
                f = ImageFont.truetype(fp, sz, index=idx)
            except Exception:
                break
            w_errs, h_errs = [], []
            for g in agg[:35]:
                l, t, r, b = dummy.textbbox((0, 0), g['text'], font=f, anchor='ls')
                w_errs.append(abs((r - l) - g['w_width']) / max(40.0, g['w_width']))
                h_errs.append(abs((b - t) - g['letter']) / max(12.0, g['letter']))
            if not w_errs:
                continue
            cand_ink = float(np.median([_font_ink_ratio(f, t) for t in sample_txts])) if sample_txts else med_src_ink
            ink_err = abs(cand_ink - med_src_ink)
            score = float(np.median(w_errs)) + 1.35 * float(np.median(h_errs)) + 0.9 * ink_err + rank * 0.006
            if best_fit is None or score < best_fit[0]:
                best_fit = (score, fp, idx, sz)

    if best_fit:
        _, fp, idx, sz = best_fit
    else:
        fp, idx, sz = (avail[0][0], avail[0][1], 24 if outlined else 40) if avail else (None, 0, 32)

    f = ImageFont.truetype(fp, sz, index=idx) if fp else load_font({'outlined': outlined}, sz)
    cap = dummy.textbbox((0, 0), 'H', font=f, anchor='ls')
    cap_h = float(cap[3] - cap[1])

    # Measure film-wide vertical centers for 1-line and 2-line captions, plus line pitch
    cxs = [g['w_cx'] for g in agg]
    med_cx = float(np.median(cxs)) if cxs else W / 2.0
    fixed_cx = round(W / 2.0, 1) if abs(med_cx - W / 2.0) <= 28.0 else round(med_cx, 1)

    single_cys = [s['w_cy'] for s in samples if s.get('n_rows') == 1 and s.get('w_cy')]
    two_pitches = [s['pair_pitch'] for s in samples if s.get('pair_pitch')]
    two_mids = [s['pair_mid_y'] for s in samples if s.get('pair_mid_y')]
    all_cys = single_cys + two_mids
    fixed_centre_y = round(float(np.median(all_cys)), 1) if all_cys else round(probe['film_band_y'], 1)
    line_pitch = round(float(np.median(two_pitches)), 1) if two_pitches else round(cap_h * 1.52, 1)

    # Exact baseline for single-line outlined captions (song-swap formula)
    base_ys = []
    for g in agg:
        if g['n_rows'] == 1:
            l, t, r, b = dummy.textbbox((0, 0), g['text'], font=f, anchor='ls')
            base_ys.append(g['w_top'] - t - 1.0)
    fixed_base_y = round(float(np.median(base_ys)), 1) if base_ys else round(fixed_centre_y + cap_h / 2.0, 1)

    box_hs = [s['box_h'] for s in samples if s.get('box_h')]
    pad_xs = [s['pad_x'] for s in samples if s.get('pad_x') is not None and 4 <= s['pad_x'] <= 22]
    pad_ys = [s['pad_y'] for s in samples if s.get('pad_y') is not None and 4 <= s['pad_y'] <= 22]
    box_h = round(float(np.median(box_hs)), 1) if box_hs else round(cap_h * 1.80, 1)
    pad_x = round(max(cap_h * 0.34, float(np.median(pad_xs))) if pad_xs else cap_h * 0.36, 1)
    pad_y = round(float(np.median(pad_ys)), 1) if pad_ys else round((box_h - cap_h) / 2.0, 1)
    radius = round(min(box_h * 0.20, max(5.0, box_h * 0.17)), 1)
    # Outlined-only films (CapCut/TikTok/song-swap) use crisp black outer stroke;
    # Karaoke highlight-pill films use pure solid chunky white letters + soft drop shadow (no inner black outline eating the letters!)
    sw = max(2, int(round(sz * 0.083))) if outlined else 0
    return {
        'schema': SCHEMA,
        'outlined': outlined,
        'uppercase': probe['uppercase'],
        'font_path': fp,
        'font_index': idx,
        'font_size': float(sz),
        'cap_height': round(cap_h, 1),
        'stroke_width': sw,
        'shadow_alpha': 95 if outlined else 185,
        'fixed_cx': fixed_cx,
        'fixed_centre_y': fixed_centre_y,
        'fixed_base_y': fixed_base_y,
        'line_pitch': line_pitch,
        'highlight': list(hi_rgb) if hi_rgb else None,
        'box_height': box_h,
        'pad_x': pad_x,
        'pad_y': pad_y,
        'radius': radius,
    }


def _extract_segment_timeline(seg: dict, clip: Path, scan: dict, per: dict[int, list[dict]],
                              probe: dict, extra_brands: set[str], font_ref=None):
    """Extract frame-by-frame cleaned lines + active highlighted word index for one segment."""
    vocab = _seg_vocab(seg, extra_brands)
    force_upper = probe['uppercase']
    outlined = probe['outlined']
    hi_rgb = probe['highlight']
    n_src = int(seg['out_frame']) - int(seg['in_frame'])

    timeline = []
    samples = []
    for k, frame in enumerate(frames_of(clip)):
        if k >= n_src:
            break
        raw_rows = rows_of(per.get(k, []))
        kept = []
        for r in raw_rows:
            txt = clean_line(r['text'], vocab, verified_caption=True, force_upper=force_upper)
            if not txt:
                continue
            words = txt.split()
            st = detect_row_highlight(frame, r['bbox'], words, hi_rgb, font_ref=font_ref)
            if not st.get('valid'):
                continue
            if outlined and not st.get('outlined'):
                continue
            # For karaoke highlight-box films, block stray packaging print by requiring spoken overlap or active pill
            if not outlined and st['lit_idx'] is None and not _says_spoken(txt, {_norm(w) for w in vocab if _norm(w)}):
                continue
            kept.append({
                'text': txt,
                'lit_idx': st['lit_idx'],
                'cx': st['w_cx'],
                'cy': st['w_cy'],
                'st': st,
            })
        # Deduplicate accidental duplicate rows at identical Y
        kept.sort(key=lambda r: r['cy'])
        if len(kept) > 2:
            # Keep top 2 rows closest to film_band_y
            kept.sort(key=lambda r: abs(r['cy'] - probe['film_band_y']))
            kept = sorted(kept[:2], key=lambda r: r['cy'])
        # Collect style samples
        n_rows = len(kept)
        pair_pitch = (kept[1]['cy'] - kept[0]['cy']) if n_rows == 2 and 18 <= (kept[1]['cy'] - kept[0]['cy']) <= 95 else None
        pair_mid_y = ((kept[0]['cy'] + kept[1]['cy']) / 2.0) if pair_pitch is not None else None
        for r_i, kr in enumerate(kept):
            st = kr['st']
            if st.get('letter'):
                samples.append({
                    'text': kr['text'],
                    'letter': st['letter'],
                    'w_top': st['w_top'],
                    'w_bot': st['w_bot'],
                    'w_width': st['w_width'],
                    'w_cx': st['w_cx'],
                    'w_cy': st['w_cy'],
                    'box_h': st['box_h'],
                    'pad_x': st['pad_x'],
                    'pad_y': st['pad_y'],
                    'outlined': st['outlined'],
                    'ink_ratio': st.get('ink_ratio', 0.35),
                    'n_rows': n_rows,
                    'row_idx': r_i,
                    'pair_pitch': pair_pitch,
                    'pair_mid_y': pair_mid_y,
                })
        timeline.append({
            'k': k,
            'lines': [{'text': kr['text'], 'lit_idx': kr['lit_idx'], 'cx': kr['cx'], 'cy': kr['cy']} for kr in kept],
        })
    return timeline, samples


def _stabilize_timeline(timeline: list[dict], outlined: bool = False) -> list[dict]:
    """Remove brief OCR flickers while preserving crisp frame-accurate word-highlight (`lit_idx`) transitions."""
    if not timeline:
        return timeline

    # Step 1: Group consecutive frames by TEXT ONLY (ignoring lit_idx) to stabilize text blocks across word highlights
    def text_key(lines):
        return tuple(ln['text'] for ln in lines)

    def norm_key(tk):
        return ' '.join(re.sub(r'[^a-z0-9%]', '', t.lower()) for t in tk)

    blocks = []
    for item in timeline:
        tk = text_key(item['lines'])
        if blocks and blocks[-1]['tk'] == tk:
            blocks[-1]['frames'].append(item)
        else:
            blocks.append({'tk': tk, 'frames': [item]})

    # Bridge empty OCR blips <= 4 frames between identical/similar blocks
    for i in range(1, len(blocks) - 1):
        p, e, n = blocks[i - 1], blocks[i], blocks[i + 1]
        if not e['tk'] and p['tk'] and n['tk'] and len(e['frames']) <= 4:
            if p['tk'] == n['tk'] or difflib.SequenceMatcher(None, norm_key(p['tk']), norm_key(n['tk'])).ratio() >= 0.82:
                # Fill from predecessor's last frame
                tmpl = p['frames'][-1]['lines']
                for it in e['frames']:
                    it['lines'] = [dict(ln) for ln in tmpl]
                e['tk'] = p['tk']

    # Re-join identical adjacent blocks
    joined = []
    for b in blocks:
        if joined and joined[-1]['tk'] == b['tk']:
            joined[-1]['frames'].extend(b['frames'])
        else:
            joined.append(b)

    # Collapse short OCR text variants (<= 6 frames) flanked by or adjacent to a dominant highly-similar block
    changed = True
    while changed:
        changed = False
        for i in range(len(joined)):
            if not joined[i]['tk']:
                continue
            cur = joined[i]
            if len(cur['frames']) > FLICKER:
                continue
            nk = norm_key(cur['tk'])
            # Prefer matching neighbor with longer duration
            best_nb = None
            for ni in (i - 1, i + 1):
                if 0 <= ni < len(joined) and joined[ni]['tk']:
                    nb = joined[ni]
                    if len(nb['frames']) < len(cur['frames']):
                        continue
                    nnk = norm_key(nb['tk'])
                    sim = difflib.SequenceMatcher(None, nk, nnk).ratio() if (nk and nnk) else 0.0
                    is_sub = bool(nk and nnk) and (nk in nnk or nnk in nk)
                    if sim >= 0.72 or (len(cur['frames']) <= 3 and is_sub):
                        if best_nb is None or len(nb['frames']) > len(best_nb['frames']):
                            best_nb = nb
            if best_nb is not None:
                # Replace text in cur['frames'] with best_nb's text while remapping lit_idx if word counts match
                target_lines = best_nb['frames'][0]['lines']
                for it in cur['frames']:
                    new_lines = []
                    for r_i, tln in enumerate(target_lines):
                        lit = None
                        if r_i < len(it['lines']):
                            old_lit = it['lines'][r_i]['lit_idx']
                            if old_lit is not None and old_lit < len(tln['text'].split()):
                                lit = old_lit
                        new_lines.append({**tln, 'lit_idx': lit})
                    it['lines'] = new_lines
                cur['tk'] = best_nb['tk']
                changed = True
                break
        if changed:
            rejoined = []
            for b in joined:
                if rejoined and rejoined[-1]['tk'] == b['tk']:
                    rejoined[-1]['frames'].extend(b['frames'])
                else:
                    rejoined.append(b)
            joined = rejoined

    # Step 2: Within each stable text block, smooth 1-frame lit_idx blips (A - B - A -> A - A - A)
    for b in joined:
        if not b['tk']:
            continue
        frs = b['frames']
        for i in range(1, len(frs) - 1):
            p_lits = tuple(ln['lit_idx'] for ln in frs[i - 1]['lines'])
            c_lits = tuple(ln['lit_idx'] for ln in frs[i]['lines'])
            n_lits = tuple(ln['lit_idx'] for ln in frs[i + 1]['lines'])
            if p_lits == n_lits and c_lits != p_lits:
                for ln, pl in zip(frs[i]['lines'], p_lits):
                    ln['lit_idx'] = pl
        # Ensure at most ONE word highlighted across the whole 2-line caption block per frame
        for it in frs:
            lit_rows = [ri for ri, ln in enumerate(it['lines']) if ln['lit_idx'] is not None]
            if len(lit_rows) > 1:
                for ri in lit_rows[:-1]:
                    it['lines'][ri]['lit_idx'] = None

    return timeline


def draw_lines(img: Image.Image, lines: list[dict], style: dict, mapping: dict[str, str]) -> Image.Image:
    """Render pixel-accurate captions matching the source film's exact font, size, outline, shadow, highlight pill & position."""
    if not lines:
        return img
    f = load_font(style)
    sw = int(style.get('stroke_width', 2))
    sh_alpha = int(style.get('shadow_alpha', 100))
    fixed_cx = float(style.get('fixed_cx', img.size[0] / 2.0))
    fixed_cy = float(style.get('fixed_centre_y', img.size[1] * 0.775))
    fixed_base = float(style.get('fixed_base_y', fixed_cy + style.get('cap_height', 24) / 2.0))
    pitch = float(style.get('line_pitch', style.get('font_size', 32) * 1.25))
    cap = f.getbbox('H', anchor='ls')
    cap_h = float(cap[3] - cap[1])
    half_cap = cap_h / 2.0

    # Apply word rewrite mapping to each line while keeping lit_idx locked onto the active word
    rendered = []
    n_lines = len(lines)
    for idx, ln in enumerate(lines):
        txt, lit_idx = remap_with_lit(ln['text'], ln.get('lit_idx'), mapping)
        txt = txt.strip()
        if not txt:
            continue
        words = txt.split()
        if lit_idx is not None and (lit_idx < 0 or lit_idx >= len(words)):
            lit_idx = None
        if style.get('outlined'):
            base = fixed_base if n_lines == 1 else (fixed_base + (idx - (n_lines - 1) / 2.0) * pitch)
        else:
            row_cy = fixed_cy if n_lines == 1 else (fixed_cy + (idx - (n_lines - 1) / 2.0) * pitch)
            base = row_cy + half_cap
        rendered.append((words, lit_idx, fixed_cx, base))

    if not rendered:
        return img

    # Compute exact per-word x coordinates for each row
    space_w = f.getlength(' ')
    plan = []
    for words, lit_idx, cx, base in rendered:
        widths = [f.getlength(w) for w in words]
        total_w = sum(widths) + space_w * max(0, len(words) - 1)
        x = cx - total_w / 2.0
        xs = []
        for ww in widths:
            xs.append(x)
            x += ww + space_w
        plan.append((words, widths, xs, base, lit_idx))

    # 1. Soft drop shadow behind text (drawn before highlight pill & text)
    if sh_alpha > 0:
        shadow = Image.new('L', img.size, 0)
        sd = ImageDraw.Draw(shadow)
        sh_sw = max(1, sw) if style.get('outlined') else 2
        for words, widths, xs, base, lit_idx in plan:
            for wi, (wd, x0) in enumerate(zip(words, xs)):
                sd.text((x0, base + 2), wd, font=f, fill=sh_alpha, anchor='ls',
                        stroke_width=sh_sw, stroke_fill=sh_alpha)
        img.paste(Image.new('RGB', img.size, (0, 0, 0)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(2.0 if not style.get('outlined') else 1.2)))

    draw = ImageDraw.Draw(img)

    # 2. Highlight rounded pill behind the EXACT active spoken word (any word index on any line!)
    hi = style.get('highlight')
    if hi and not style.get('outlined'):
        hi_rgb = tuple(int(c) for c in hi)
        bh = float(style.get('box_height', cap_h * 1.75))
        px = float(style.get('pad_x', cap_h * 0.34))
        rad = max(3, int(round(float(style.get('radius', bh * 0.18)))))
        for words, widths, xs, base, lit_idx in plan:
            if lit_idx is not None and 0 <= lit_idx < len(words):
                l, t, r, b = f.getbbox(words[lit_idx], anchor='ls')
                wx0 = xs[lit_idx] + l
                wx1 = xs[lit_idx] + r
                top = base - half_cap - bh / 2.0
                draw.rounded_rectangle(
                    [wx0 - px, top, wx1 + px, top + bh],
                    radius=rad,
                    fill=hi_rgb,
                )

    # 3. Crisp white text (with black outer stroke ONLY in outlined mode; pure solid chunky white in karaoke mode)
    for words, widths, xs, base, lit_idx in plan:
        for wi, (wd, x0) in enumerate(zip(words, xs)):
            if sw > 0:
                draw.text((x0, base), wd, font=f, fill=(255, 255, 255), anchor='ls',
                          stroke_width=sw, stroke_fill=(0, 0, 0))
            else:
                draw.text((x0, base), wd, font=f, fill=(255, 255, 255), anchor='ls')
    return img


def render_clip(base_video: Path, out_video: Path, timeline: list[dict], src_fps: float,
                clip_in: float, clip_out: float, style: dict, mapping: dict[str, str],
                src_clip: Path | None = None, preview_pair_out: Path | None = None) -> dict:
    """Burn exact source-timeline captions onto `base_video` into `out_video` (lossless audio copy)."""
    info = media.probe(str(base_video))
    W, H = int(info['video']['width']), int(info['video']['height'])
    cand_fps_str = str(info['fps'])
    cand_fps = float(Fraction(cand_fps_str))
    n_src = len(timeline)

    # Pre-check if any frame in [clip_in, clip_out] actually carries a caption
    has_any = any(bool(t['lines']) for t in timeline)
    if not has_any:
        return {'frames': 0, 'frames_captioned': 0, 'events': [], 'method': 'none (source shot has no captions)'}

    dec = subprocess.Popen(
        [media.binary('ffmpeg'), '-v', 'error', '-i', str(base_video), '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
        stdout=subprocess.PIPE,
    )
    enc = subprocess.Popen(
        [media.binary('ffmpeg'), '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
         '-s', f'{W}x{H}', '-r', cand_fps_str, '-i', '-',
         '-i', str(base_video), '-map', '0:v:0', '-map', '1:a:0?',
         '-c:v', 'libx264', '-preset', 'medium', '-crf', '12', '-pix_fmt', 'yuv420p',
         '-c:a', 'copy', '-movflags', '+faststart', str(out_video)],
        stdin=subprocess.PIPE,
    )
    frame_bytes = W * H * 3
    f_idx = 0
    captioned = 0
    best_preview = None
    while True:
        buf = dec.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        t_s = f_idx / cand_fps
        k = int(round(t_s * src_fps))
        lines = timeline[k]['lines'] if (0 <= k < n_src) else []
        if lines:
            arr = np.frombuffer(buf, np.uint8).reshape(H, W, 3).copy()
            img = draw_lines(Image.fromarray(arr), lines, style, mapping)
            arr_out = np.asarray(img)
            enc.stdin.write(arr_out.tobytes())
            captioned += 1
            # Save a representative mid-caption frame (prefer one with a rewritten word or active highlight)
            has_hi = any(ln.get('lit_idx') is not None for ln in lines)
            has_rw = any(remap_with_lit(ln['text'], ln.get('lit_idx'), mapping)[0] != ln['text'] for ln in lines)
            prio = (2 if has_rw else 0) + (1 if has_hi else 0)
            if preview_pair_out is not None and (best_preview is None or prio > best_preview[0] or (prio == best_preview[0] and k < n_src * 0.65 and best_preview[1] < k)):
                best_preview = (prio, k, arr_out.copy())
        else:
            enc.stdin.write(buf)
        f_idx += 1
    enc.stdin.close()
    enc.wait()
    dec.wait()
    if enc.returncode or dec.returncode:
        raise RuntimeError(f'caption_render encode failed on {base_video.name}')

    # Optional side-by-side preview crop (source on left vs rendered on right)
    if preview_pair_out is not None and best_preview is not None and src_clip is not None and src_clip.is_file():
        _, pk, rendered_rgb = best_preview
        cap = cv2.VideoCapture(str(src_clip))
        cap.set(cv2.CAP_PROP_POS_FRAMES, pk)
        ok, src_bgr = cap.read()
        cap.release()
        if ok:
            src_rgb = src_bgr[:, :, ::-1]
            if src_rgb.shape[:2] != rendered_rgb.shape[:2]:
                src_rgb = cv2.resize(src_rgb, (W, H))
            y0, y1 = max(0, int(H * 0.52)), min(H, int(H * 0.92))
            pair = np.hstack([src_rgb[y0:y1], rendered_rgb[y0:y1]])
            preview_pair_out.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(pair).save(preview_pair_out, quality=92)

    # Summarize unique text events for selections.json / reporting
    ev_summary = []
    last_txt = None
    for t in timeline:
        if not t['lines']:
            last_txt = None
            continue
        joined = ' / '.join(remap_with_lit(ln['text'], ln.get('lit_idx'), mapping)[0] for ln in t['lines'])
        if joined != last_txt:
            ev_summary.append({'t': round(t['k'] / src_fps, 2), 'text': joined})
            last_txt = joined

    return {
        'frames': f_idx,
        'frames_captioned': captioned,
        'events': ev_summary,
        'method': 'pixel-matched source timeline (caption_render)',
    }


def apply_run(run: Path, state: dict, plan: dict, sel: dict, only_segments: set[str] | None = None,
              remeasure: bool = False) -> tuple[dict, dict]:
    """Calibrate film-wide caption style and burn pixel-accurate rewritten captions onto selected generated clips."""
    fps = float(Fraction(str(plan.get('fps') or 30)))
    master = Path(state['stages']['prepare']['working_master']['path'])
    if (state.get('stages') or {}).get('watermark', {}).get('working_master'):
        master = Path(state['stages']['watermark']['working_master']['path'])
    brands = {b.strip() for b in ((comp.active(run) or {}).get('brand_names') or []) if b.strip()}
    target_segs = [g for g in plan['segments'] if (sel.get(g['id']) or {}).get('picture') != 'source' and (sel.get(g['id']) or {}).get('job')]
    if not target_segs:
        return {}, {}

    # Pass 1: Collect untouched source clips, OCR scans, and initial subtitle-band detections for ALL generated segments
    seg_sources = []
    for seg in target_segs:
        clip, scan = _source_clip_and_scan(run, master, seg, fps)
        spoken_set = {_norm(w) for w in _seg_vocab(seg, brands) if _norm(w)}
        per_init = _filter_caption_detections(scan, spoken_set)
        seg_sources.append((seg, clip, scan, per_init))

    probe = _probe_film_style(seg_sources)

    # Pass 2: Re-filter with film-wide locked subtitle band (rescues ASR-missed / bright-background lines)
    timelines = {}
    all_samples = []
    for seg, clip, scan, _ in seg_sources:
        spoken_set = {_norm(w) for w in _seg_vocab(seg, brands) if _norm(w)}
        per = _filter_caption_detections(scan, spoken_set, film_band_y=probe['film_band_y'])
        tl, samples = _extract_segment_timeline(seg, clip, scan, per, probe, brands)
        timelines[seg['id']] = (clip, tl)
        all_samples.extend(samples)

    style_path = run / 'captions' / 'style_v2.json'
    style_path.parent.mkdir(parents=True, exist_ok=True)
    if remeasure or not style_path.is_file() or all_samples:
        style = _fit_style(all_samples, probe)
        style_path.write_text(json.dumps(style, ensure_ascii=False, indent=2), encoding='utf-8')
    else:
        style = json.loads(style_path.read_text(encoding='utf-8'))

    # Pass 3: Re-run highlight word alignment with the EXACT fitted font for pixel-accurate lit_idx, then stabilize
    fitted_font = load_font(style)
    for seg, clip, scan, _ in seg_sources:
        if only_segments and seg['id'] not in only_segments:
            continue
        spoken_set = {_norm(w) for w in _seg_vocab(seg, brands) if _norm(w)}
        per = _filter_caption_detections(scan, spoken_set, film_band_y=probe['film_band_y'])
        tl, _ = _extract_segment_timeline(seg, clip, scan, per, probe, brands, font_ref=fitted_font)
        timelines[seg['id']] = (clip, _stabilize_timeline(tl, outlined=style['outlined']))

    # Pass 4: Render onto each selected generated clip + generate side-by-side comparison tiles
    report = {}
    preview_tiles = []
    for seg in target_segs:
        gid = seg['id']
        if only_segments and gid not in only_segments:
            continue
        s = sel[gid]
        base = Path((s.get('media_uncaptioned') or s['media'])['path'])
        clip, tl = timelines[gid]
        mapping = _seg_mapping(seg, brands, target_brand='NutriSecret')
        final = base.with_name(base.stem + '.captioned.mp4')
        part = final.with_name(final.stem + '.part.mp4')
        pair_img = run / 'captions' / 'pairs' / f'{gid}.jpg'
        rec = render_clip(
            base, part, tl, fps, float(s.get('clip_in') or 0.0), float(s.get('clip_out') or seg['duration_s']),
            style, mapping, src_clip=clip, preview_pair_out=pair_img,
        )
        if rec['frames_captioned'] == 0:
            part.unlink(missing_ok=True)
            s.pop('captions', None)
            s['media'] = s.get('media_uncaptioned') or s['media']
            s.pop('media_uncaptioned', None)
            report[gid] = {'method': rec['method'], 'frames_captioned': 0}
            continue
        oscompat.replace(part, final)
        s['media_uncaptioned'] = {'path': str(base.resolve()), 'sha256': media.file_sha256(str(base))}
        s['media'] = {'path': str(final.resolve()), 'sha256': media.file_sha256(str(final))}
        s['captions'] = {'style': str(style_path), **rec}
        report[gid] = {
            'method': rec['method'],
            'frames_captioned': rec['frames_captioned'],
            'events': [e['text'] for e in rec['events'][:12]],
        }
        if pair_img.is_file():
            preview_tiles.append((gid, pair_img))

    # Stitch side-by-side preview sheet (Original left | Rendered right)
    if preview_tiles:
        imgs = []
        for gid, p in preview_tiles:
            im = Image.open(p).convert('RGB')
            d = ImageDraw.Draw(im)
            d.rectangle([0, 0, 220, 34], fill=(0, 0, 0))
            d.text((8, 6), f'{gid}  ORIG (L) | NEW (R)', fill=(255, 230, 80))
            imgs.append(im)
        W0, H0 = imgs[0].size
        cols = 2
        rows_n = (len(imgs) + cols - 1) // cols
        sheet = Image.new('RGB', (W0 * cols, H0 * rows_n), (18, 18, 18))
        for i, im in enumerate(imgs):
            if im.size != (W0, H0):
                im = im.resize((W0, H0))
            sheet.paste(im, ((i % cols) * W0, (i // cols) * H0))
        sheet.save(run / 'captions' / 'preview_compare.jpg', quality=92)

    return style, report
