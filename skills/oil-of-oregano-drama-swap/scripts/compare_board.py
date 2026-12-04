#!/usr/bin/env python3
"""Side-by-side comparison board: the original film on the left, the delivered film on the right, played in sync
through the recut timeline, with every change marked on one time axis.

Single-page 3-column layout (2026-12-04 upgrade):
- Left sidebar (batch mode, --runs): vertical list of all videos in the batch — click to switch in place with no homepage jump.
- Top header center: live rewrite diff banner following the active/playing replaced segment (zero scrolling needed).
- Center stage: synced original vs delivered 9:16 players + timeline + controls + segment chips.
- Right sidebar: replaced segments list that auto-follows playback, each with an inline feedback input box + one-click copy/save.

    compare_board.py --run RUN [--out DIR] [--previous VIDEO --previous-timeline JSON --previous-label TEXT]
                     [--notes JSON]
    compare_board.py --runs RUN1 RUN2 ... --serve [--port 8765]

--notes is an optional {G##: {"issue": "...", "note": "..."}} written by the agent after reviewing: an issue turns the
segment red on the axis. Videos are copied (not moved); the source film is the one recorded at `init`.
"""
from __future__ import annotations
import oscompat  # noqa: E402,F401  (first import: UTF-8 mode on Windows, see oscompat.py)
import argparse, html, json, re, shutil, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(HERE))
import media_pipeline as media  # noqa: E402

KIND_LABEL = {'reuse': '共用结果', 'regen': '补做', 'replace': '生成换镜', 'issue': '仍有瑕疵', 'splice': '本地拼接',
              'audio': '只换声音', 'fix': '原片局部修补', 'source': '保留原片'}


def read(p): return json.loads(Path(p).read_text(encoding='utf-8'))


def paid_dependencies(job, ledgers, seen=None):
    """Paid leaves of a nested local splice, once per job, including native audio windows."""
    seen = set() if seen is None else seen
    if job in seen or job not in ledgers: return {}
    seen.add(job); ledger = ledgers[job]
    if ledger.get('provider') == 'reused_generation': return {}
    if ledger.get('provider') != 'local_splice': return {job: ledger}
    recipe = ledger.get('recipe') or {}
    refs = list(recipe.get('pictures') or []) + list(recipe.get('audio_windows') or []) + [recipe.get('audio') or {}]
    out = {}
    for ref in refs:
        source = str(ref.get('source') or '')
        key = source if source in ledgers else None
        if key is None:
            match = re.match(r'(.+?)-c\d+(?:\..*)?$', Path(source).name)
            key = match.group(1) if match else None
        if key: out.update(paid_dependencies(key, ledgers, seen))
    return out


def is_supplement(job, ledger):
    if (ledger.get('job') or {}).get('shot_regen'): return True
    match = re.search(r'-a(\d+)$', job)
    return bool(match and int(match.group(1)) > 1)


def sync_points(timeline, fps):
    """[[source_s, out_s], ...] breakpoints of the piecewise-linear source->output map."""
    pts = []
    for s in sorted(timeline['segments'], key=lambda x: x['out_in']):
        for a, b in ((s['source_in'], s['out_in']), (s['source_out'], s['out_out'])):
            p = [round(a / fps, 4), round(b / fps, 4)]
            if not pts or p != pts[-1]: pts.append(p)
    return pts


def to_out(pts, t):
    for (a0, b0), (a1, b1) in zip(pts, pts[1:]):
        if a0 <= t <= a1:
            return b0 + (b1 - b0) * ((t - a0) / (a1 - a0) if a1 > a0 else 0)
    return pts[-1][1] + (t - pts[-1][0])


def ranges_of(frames, fps, gap=3):
    out = []
    for f in sorted(set(frames)):
        if out and f - out[-1][1] <= gap: out[-1][1] = f
        else: out.append([f, f])
    return [[round(a / fps, 3), round((b + 1) / fps, 3)] for a, b in out]


def prompt_summary(text, reasons=None):
    m = re.search(r'的视频：(.+?)(?:，镜头顺序|。)', text or '')
    if m:
        return m.group(1)
    m2 = re.search(r'【生成目标】\s*\n([^\n]+)', text or '')
    if m2:
        line = m2.group(1).strip()
        return line[:120] + ('…' if len(line) > 120 else '')
    if reasons:
        clean = [re.sub(r'^(native|pro|agent):(?:visual|dialogue|vo)?:?', '', str(r)).strip() for r in reasons if r]
        joined = '；'.join(dict.fromkeys(clean))
        return joined[:120] + ('…' if len(joined) > 120 else '')
    return ''


def mute_windows(run, job_id):
    """Rewritten-word windows (seconds from the segment start) read from the muted reference file name."""
    job = run/'jobs'/f'{job_id}.json'
    if not job.is_file(): return []
    path = (read(job).get('references') or [{}])[0].get('path', '')
    m = re.search(r'muted-([\d._]+)\.mp4$', path)
    if not m: return []
    nums = [float(x) for x in m.group(1).split('_')]
    return [nums[i:i + 2] for i in range(0, len(nums) - 1, 2)]


def brand_meta(run, state):
    comp_name = 'Resilia'
    comp_wm = 'RESILIA'
    comp_p = run / 'detect' / 'competitor.json'
    if comp_p.is_file():
        try:
            cd = read(comp_p)
            bns = cd.get('brand_names') or []
            if bns:
                comp_name = str(bns[0])
            if cd.get('watermark_text'):
                comp_wm = str(cd['watermark_text'])
        except Exception:
            pass
    prod_name = 'NutriSecret Aged Odorless Garlic'
    prod_wm = 'NUTRISECRET'
    prof_p = Path((state.get('product_profile') or {}).get('path') or (SKILL / 'assets' / 'product' / 'profile.json'))
    if prof_p.is_file():
        try:
            pd = read(prof_p)
            if pd.get('name'):
                prod_name = str(pd['name'])
            first_tok = re.split(r'[\s®™]+', prod_name.strip())[0]
            if first_tok:
                prod_wm = first_tok.upper()
        except Exception:
            pass
    return {'competitor': comp_name, 'product': prod_name, 'competitorWm': comp_wm, 'productWm': prod_wm}


def segment_rows(run, plan, sel, timeline, fps, notes, ledgers):
    tl_by_pic = {s['picture_id']: s for s in timeline['segments'] if s.get('picture_id')}
    pts = sync_points(timeline, fps)
    rows = []
    # planned segments and the ones reused from a donor film (swap.py reuse), in film order
    for seg in sorted(list(plan['segments']) + list(plan.get('reused_segments') or []), key=lambda x: x['in_frame']):
        gid = seg['id']; s = sel.get(gid) or {}
        job = s.get('job') or f'{gid}-a1'
        led = ledgers.get(job) or {}
        provider = led.get('provider', 'apimart' if led else None)
        paid = paid_dependencies(job, ledgers)
        extra = {j: l for j, l in paid.items() if is_supplement(j, l)}
        src = [round(seg['in_frame'] / fps, 3), round(seg['out_frame'] / fps, 3)]
        t = tl_by_pic.get(gid)
        out = [round(t['out_in'] / fps, 3), round(t['out_out'] / fps, 3)] if t else [round(to_out(pts, src[0]), 3), round(to_out(pts, src[1]), 3)]
        n = int(job.rsplit('-a', 1)[1]) if '-a' in job else 1
        if s.get('picture') == 'source' and s.get('audio') == 'candidate': kind = 'audio'
        elif s.get('picture') == 'source': kind = 'fix' if (notes.get(gid) or {}).get('fix') else 'source'
        elif provider == 'local_splice':
            kind = 'regen' if extra else 'splice'
        elif provider == 'reused_generation': kind = 'reuse'
        elif n > 1 and provider in ('apimart', 'x100'): kind = 'regen'
        else: kind = 'replace'
        note = notes.get(gid) or {}
        issue = note.get('issue', '')
        model = (led.get('job') or {}).get('model') or ('local_splice' if provider == 'local_splice' else '')
        if provider == 'reused_generation': model = '共用已审定结果（零次 API 提交）'
        if provider == 'local_splice':
            model = 'local_splice ← ' + ' / '.join(sorted({(l.get('job') or {}).get('model', '') for l in paid.values()}))
        prompt = next((f for f in (run/'prompts'/f'{job}.final.txt', run/'prompts'/f'{gid}-a1.final.txt', run/'prompts'/f'{gid}-a1.txt') if f.is_file()), None)
        rw = seg.get('rewrites') or {}
        rewrites = [{'old': r['original'], 'new': r['rewrite']} for r in (rw.get('dialogue') or []) + (rw.get('vo') or []) if r.get('original') or r.get('rewrite')]
        mutes = [[round(src[0] + a, 3), round(src[0] + b, 3)] for a, b in mute_windows(run, job if kind != 'splice' else f'{gid}-a1')]
        if rewrites and not mutes:
            mutes = [src]
        rows.append({'slot': gid, 'job': job, 'kind': 'issue' if issue else kind, 'baseKind': kind, 'src': src, 'out': out,
                     'delta': round((out[1] - out[0]) - (src[1] - src[0]), 3), 'offsetAfter': round(out[1] - src[1], 3),
                     'what': prompt_summary(prompt.read_text(encoding='utf-8') if prompt else '', seg.get('reasons')),
                     'rewrites': rewrites,
                     'model': model, 'cost': sum(float(c.get('cost_usd') or 0) for l in paid.values() for c in (l.get('candidates') or {}).values()),
                     'regenCost': sum(float(c.get('cost_usd') or 0) for l in extra.values() for c in (l.get('candidates') or {}).values()), 'paidJobs': sorted(paid),
                     'credits': sum(float(c.get('cost_credits') or 0) for l in paid.values() for c in (l.get('candidates') or {}).values()),
                     'regenCredits': sum(float(c.get('cost_credits') or 0) for l in extra.values() for c in (l.get('candidates') or {}).values()),
                     'issue': issue, 'note': note.get('note') or s.get('note') or '',
                     'mutes': mutes})
    return rows


def render_page(payload, title):
    return (
        TEMPLATE
        .replace('__PAYLOAD__', json.dumps(payload, ensure_ascii=False).replace('</', '<\\/'))
        .replace('__TITLE__', html.escape(title))
    )


def build(a):
    run = Path(a.run).resolve(); state = read(run/'state.json')
    out_dir = Path(state['output_dir'])
    master = out_dir/'master.mp4'; timeline = read(str(master) + '.timeline.json')
    fps = float(timeline.get('source_fps') or 30)
    plan = read(run/'plan/segments.json'); sel = read(run/'plan/selections.json')
    notes = read(a.notes) if a.notes else (read(run/'plan/board_notes.json') if (run/'plan/board_notes.json').is_file() else {})
    ledgers = {p.stem: read(p) for p in (run/'generation/jobs').glob('*.json')}
    board = Path(a.out) if a.out else out_dir/'对比看板'
    (board/'media').mkdir(parents=True, exist_ok=True)

    def put(src, name):
        dst = board/'media'/name
        if not dst.is_file() or dst.stat().st_size != Path(src).stat().st_size or dst.stat().st_mtime < Path(src).stat().st_mtime:
            shutil.copy2(src, dst)
        return 'media/' + name
    rows = segment_rows(run, plan, sel, timeline, fps, notes, ledgers)
    pts = sync_points(timeline, fps)
    stamped = []
    scan = run/'watermark/scan.json'
    if scan.is_file() and (out_dir/'master.brand.json').is_file():      # original floating-watermark frames, source time
        stamped = ranges_of([d['frame'] for d in read(scan).get('detections') or [] if d.get('classification') == 'floating_overlay'], fps, gap=15)
    fix = out_dir/'master.fix.json'
    fixes = []
    if fix.is_file():
        inv = [[b, a] for a, b in pts]
        fixes = [[round(to_out(inv, j['f0'] / fps), 3), round(to_out(inv, (j['f1'] + 1) / fps), 3)] for j in read(fix).get('jobs') or []]
    src_info = media.probe(state['source']); out_info = media.probe(str(master))
    versions = [{'key': 'latest', 'label': a.latest_label, 'src': put(master, 'edited.mp4'), 'duration': out_info['video_duration'], 'sync': pts}]
    if a.previous:
        ptl = read(a.previous_timeline)
        versions.append({'key': 'previous', 'label': a.previous_label, 'src': put(a.previous, 'previous.mp4'),
                         'duration': media.probe(a.previous)['video_duration'], 'sync': sync_points(ptl, fps)})
    regen_cost = sum(r.get('regenCost', 0) for r in rows)
    regen_credits = sum(r.get('regenCredits', 0) for r in rows)
    total_cost = sum(float(c.get('cost_usd') or 0) for l in ledgers.values() for c in (l.get('candidates') or {}).values())
    total_credits = sum(float(c.get('cost_credits') or 0) for l in ledgers.values() for c in (l.get('candidates') or {}).values())
    bmeta = brand_meta(run, state)
    reused_only = bool(rows) and all(r['baseKind'] == 'reuse' for r in rows)
    data = {'title': a.title or Path(state['source']).stem, 'id': Path(state['source']).stem, 'fps': fps,
            'source': put(state['source'], 'original.mp4'), 'originalDuration': src_info['video_duration'],
            'versions': versions, 'rows': rows, 'stamped': stamped, 'fixes': fixes,
            'kindLabel': KIND_LABEL, 'brand': bmeta, 'reusedOnly': reused_only,
            'cost': {'total': round(total_cost, 2), 'totalCredits': round(total_credits, 1), 'regen': round(regen_cost, 2), 'regenCredits': round(regen_credits, 1)},
            'notices': [f"{r['slot']}：{r['issue']}" for r in rows if r['issue']]}
    (board/'board_data.json').write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    payload = {'batchTitle': data['title'], 'apiEnabled': False, 'boards': [data]}
    page = render_page(payload, data['title'])
    (board/'index.html').write_text(page, encoding='utf-8')
    print(json.dumps({'board': str(board/'index.html'), 'segments': len(rows), 'kinds': {k: sum(r['kind'] == k for r in rows) for k in KIND_LABEL}},
                     ensure_ascii=False, indent=1))
    return board.resolve()


def _load_board_data(bdir: Path):
    dj = bdir / 'board_data.json'
    if dj.is_file():
        return read(dj)
    idx = bdir / 'index.html'
    if idx.is_file():
        txt = idx.read_text(encoding='utf-8')
        m = re.search(r'<script type="application/json" id="data">([\s\S]*?)</script>', txt)
        if m:
            raw = json.loads(m.group(1).replace('<\\/', '</'))
            if isinstance(raw, dict) and 'boards' in raw and raw['boards']:
                return raw['boards'][0]
            return raw
    raise SystemExit(f'Cannot load board_data.json from {bdir}')


def _prefix_media(data: dict, prefix: str) -> dict:
    d = json.loads(json.dumps(data))
    p = prefix.rstrip('/') + '/'
    if d.get('source') and not str(d['source']).startswith(('http://', 'https://', '/')):
        d['source'] = p + str(d['source']).lstrip('/')
    for v in d.get('versions') or []:
        if v.get('src') and not str(v['src']).startswith(('http://', 'https://', '/')):
            v['src'] = p + str(v['src']).lstrip('/')
    return d


TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>换品对比 · __TITLE__</title>
<style>
:root{color-scheme:dark;--bg:#0f1211;--surface:#161a18;--panel:#1b201d;--line:#28312c;--line2:#34413a;--ink:#eef4f0;--muted:#9aa89f;--dim:#6f7f76;--accent:#a9e8c8;--accent-bg:#21372c;
--k-replace:#77ba95;--k-regen:#a993ef;--k-reuse:#68b8d6;--k-issue:#df8c82;--k-splice:#e2b168;--k-audio:#95abef;--k-fix:#7fc3c9;--k-source:#5d6a62;--k-mute:#f0d36b;--k-stamp:#d9dee0;--warn:#f0c36d}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:Inter,-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft Yahei",sans-serif;font-size:13px;display:flex;flex-direction:column;overflow:hidden}
button,select,textarea,input{font:inherit;color:inherit}
button{cursor:pointer}
button:focus-visible,select:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
h1,h2,p{margin:0}

/* TOP HEADER WITH LIVE REWRITE BAR */
.top{flex:none;display:grid;grid-template-columns:minmax(210px,auto) minmax(260px,1fr) auto;align-items:center;gap:12px;border-bottom:1px solid var(--line);padding:10px 16px;background:#131715;min-height:66px}
.brand-box{min-width:0}
h1{font-size:16px;font-weight:700;letter-spacing:-.02em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.meta{margin-top:3px;color:var(--muted);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

/* LIVE REWRITE BANNER IN HEADER CENTER */
.top-rw{display:flex;align-items:center;gap:10px;min-width:0;border:1px solid var(--line2);border-radius:9px;padding:7px 12px;background:#191f1c;min-height:46px;transition:border-color .15s,background .15s}
.top-rw.has-rw{border-color:#8b7537;background:linear-gradient(90deg,rgba(240,211,107,.13),rgba(169,232,200,.06))}
.top-rw-badge{flex:none;font-size:11px;font-weight:700;padding:3px 8px;border-radius:5px;background:#26302a;color:var(--muted);white-space:nowrap}
.top-rw.has-rw .top-rw-badge{background:var(--k-mute);color:#18160c}
.top-rw-body{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px;max-height:56px;overflow-y:auto;scrollbar-width:thin}
.top-rw-line{font-size:12.5px;line-height:1.38;display:flex;align-items:baseline;gap:6px;flex-wrap:wrap}
.top-rw-line .rw-old{color:#c9aba6;text-decoration:line-through}
.top-rw-line .rw-old mark{background:rgba(223,140,130,.24);color:#ffd0c9;padding:0 3px;border-radius:3px;text-decoration:line-through}
.top-rw-line .rw-arr{color:var(--dim);font-weight:700}
.top-rw-line .rw-new{color:#e7f7ee;font-weight:600}
.top-rw-line .rw-new mark{background:rgba(169,232,200,.24);color:#b7f5d5;padding:0 3px;border-radius:3px;font-weight:700}
.top-rw-empty{font-size:11.5px;color:var(--muted);display:flex;align-items:center;gap:5px;flex-wrap:wrap;line-height:1.45}
.rw-jump-pill{border:1px solid #4c4529;background:#252216;color:#f0d36b;border-radius:4px;padding:1px 6px;font-size:11px;font-weight:600}
.rw-jump-pill:hover{background:#35301d;border-color:#f0d36b}

.stats{display:flex;gap:6px;flex-wrap:nowrap}
.stat{border:1px solid var(--line);border-radius:7px;padding:5px 8px;background:var(--surface);min-width:74px}
.stat b{display:block;font-size:13px;font-variant-numeric:tabular-nums;white-space:nowrap}
.stat span{font-size:10px;color:var(--muted);white-space:nowrap}

/* 3-COLUMN APP SHELL */
.shell{flex:1;min-height:0;display:grid;grid-template-columns:228px minmax(0,1fr) 340px;gap:0;overflow:hidden}
.shell.single-mode{grid-template-columns:minmax(0,1fr) 340px}
.shell.single-mode .left-rail{display:none}

/* LEFT SIDEBAR: BATCH VIDEO LIST */
.left-rail{border-right:1px solid var(--line);background:#121614;display:flex;flex-direction:column;min-height:0}
.rail-head{flex:none;padding:10px 12px;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;gap:6px}
.rail-head h2{font-size:12.5px;font-weight:700;color:#dce8e0}
.rail-sub{font-size:11px;color:var(--muted)}
.video-list{flex:1;overflow-y:auto;padding:8px;display:flex;flex-direction:column;gap:6px;scrollbar-width:thin}
.v-item{width:100%;text-align:left;border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:var(--surface);transition:background .12s,border-color .12s;display:flex;flex-direction:column;gap:4px}
.v-item:hover{background:#1c231f;border-color:#3f5146}
.v-item.active{background:var(--accent-bg);border-color:var(--accent);box-shadow:inset 3px 0 0 var(--accent)}
.v-row1{display:flex;align-items:center;justify-content:space-between;gap:6px}
.v-idx{font-size:10px;font-weight:700;color:var(--muted);font-variant-numeric:tabular-nums;background:#232b26;padding:1px 5px;border-radius:4px}
.v-item.active .v-idx{background:var(--accent);color:#102118}
.v-id{font-size:12px;font-weight:650;font-variant-numeric:tabular-nums;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.v-fb-dot{flex:none;font-size:10px;font-weight:700;padding:1px 6px;border-radius:99px;background:rgba(240,195,109,.18);color:#f3cf7c;border:1px solid rgba(240,195,109,.45)}
.v-row2{display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:10.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.v-tag{font-size:10px;padding:0 5px;border-radius:4px;background:#222a25;color:#9eb0a5}
.v-tag.reuse{background:rgba(104,184,214,.15);color:#8fd3eb}

/* CENTER STAGE */
.center-stage{min-width:0;min-height:0;overflow-y:auto;padding:12px 14px 18px;display:flex;flex-direction:column;gap:10px;scrollbar-width:thin}
.players{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.player{border:1px solid var(--line);border-radius:10px;overflow:hidden;background:var(--surface);min-width:0}
.player-title{height:34px;padding:0 10px;display:flex;gap:6px;justify-content:space-between;align-items:center;border-bottom:1px solid var(--line)}
.player-label{display:flex;gap:6px;align-items:center;font-weight:650;font-size:12px;white-space:nowrap}
.player-label::before{content:"";width:6px;height:6px;border-radius:50%;background:#909f95}
.edited .player-label::before{background:var(--accent)}
.video-time{font-variant-numeric:tabular-nums;color:var(--muted);font-size:11px;white-space:nowrap}
.viewport{height:clamp(280px,calc(100dvh - 345px),620px);background:#090c0a;display:grid;place-items:center;cursor:pointer;position:relative}
video{position:absolute;inset:0;display:block;width:100%;height:100%;object-fit:contain;background:#090c0a}
.badge{position:absolute;left:8px;top:8px;font-size:11px;padding:2px 7px;border-radius:5px;background:rgba(16,19,18,.84);border:1px solid var(--line);pointer-events:none}
.ver{height:24px;border:1px solid #36413a;background:#202722;border-radius:5px;font-size:11px;padding:0 6px;max-width:58%}

.deck{border:1px solid var(--line);border-radius:10px;background:var(--surface);padding:8px 10px}
.lane{display:grid;grid-template-columns:56px minmax(0,1fr);align-items:center;gap:8px}
.lane-name{font-size:10px;color:var(--muted);text-align:right;white-space:nowrap}
.timeline{position:relative;height:28px}
.track{position:absolute;left:6px;right:6px;top:9px;height:10px;border-radius:4px;background:#2c3530;overflow:hidden;pointer-events:none}
.mark{position:absolute;top:0;height:100%;opacity:.92;border-left:1px solid rgba(255,255,255,.35)}
.playhead{position:absolute;top:4px;bottom:4px;width:2px;background:#fff;pointer-events:none;margin-left:-1px}
.timeline input{position:absolute;inset:0;width:100%;height:28px;margin:0;appearance:none;background:transparent;cursor:pointer}
.timeline input::-webkit-slider-runnable-track{height:28px;background:transparent}
.timeline input::-webkit-slider-thumb{appearance:none;width:4px;height:28px;background:transparent}
.timeline input::-moz-range-thumb{width:4px;height:28px;background:transparent;border:0}
.thin{position:relative;height:8px;margin:2px 6px}
.thin .bg{position:absolute;inset:0;border-radius:3px;background:#222927}
.thin .mark{border:0}
.delta-lane{position:relative;height:22px;margin:2px 6px}
.delta-lane svg{position:absolute;inset:0;width:100%;height:100%}
.toolbar{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding-top:6px}
.group{display:flex;align-items:center;gap:5px;flex-wrap:wrap}
.control{border:1px solid #36413a;background:#202722;border-radius:6px;height:30px;padding:0 10px;font-size:11.5px;white-space:nowrap}
.control:hover{background:#2a362e;border-color:#55705d}
.play{background:#b0eacb;border-color:#b0eacb;color:#17271e;min-width:72px;font-weight:700}
.play:hover{background:#caefda;color:#17271e}
.clock{font-variant-numeric:tabular-nums;font-size:11.5px;color:#dce9e1;white-space:nowrap}
.clock em{font-style:normal;color:var(--k-splice)}
.segmented{display:flex;gap:2px;background:#121713;border:1px solid #36413a;border-radius:6px;padding:2px}
.segmented button{border:0;background:transparent;color:var(--muted);font-size:11px;padding:4px 7px;border-radius:4px}
.segmented button[aria-pressed="true"]{color:#c8efda;background:#2a4737}
.rate{height:28px;padding:0 6px;background:#202722;border:1px solid #36413a;border-radius:6px;font-size:11px}
.chips{display:flex;gap:5px;overflow-x:auto;padding:7px 2px 2px;scrollbar-width:thin}
.chip{flex:none;height:24px;padding:0 7px;border:1px solid #35453b;border-radius:5px;background:#1b251e;font-size:11px;font-variant-numeric:tabular-nums;display:flex;align-items:center;gap:4px}
.chip i{width:6px;height:6px;border-radius:2px;display:inline-block}
.chip.active{background:#355344;border-color:#7fb197}
.chip.has-fb{border-color:#b79144}
.legend{display:flex;gap:10px;flex-wrap:wrap;color:var(--muted);font-size:10.5px;margin-top:6px}
.legend span{display:flex;align-items:center;gap:4px}
.legend i{width:8px;height:8px;border-radius:2px;display:inline-block}
.hint{font-size:10.5px;color:var(--dim);line-height:1.5;margin-top:5px}

/* RIGHT SIDEBAR: AUTO-FOLLOW REPLACED SEGMENTS + FEEDBACK INPUTS */
.right-rail{border-left:1px solid var(--line);background:#121614;display:flex;flex-direction:column;min-height:0}
.right-tools{flex:none;padding:8px 12px;border-bottom:1px solid var(--line);display:flex;flex-direction:column;gap:7px;background:#141917}
.right-tools-row{display:flex;align-items:center;justify-content:space-between;gap:6px}
.chk{display:flex;align-items:center;gap:5px;font-size:11px;color:var(--muted);cursor:pointer;user-select:none}
.chk input{accent-color:var(--accent);margin:0}
.btn-copy{width:100%;height:32px;border-radius:7px;border:1px solid #4d7d63;background:#213a2d;color:#d6f7e5;font-size:12px;font-weight:650;display:flex;align-items:center;justify-content:center;gap:6px}
.btn-copy:hover{background:#294938;border-color:var(--accent)}
.btn-copy.has-items{background:#2d523e;border-color:var(--accent)}
.btn-mini{height:24px;padding:0 8px;border:1px solid var(--line2);background:#1c221f;border-radius:5px;font-size:10.5px;color:var(--muted)}
.btn-mini:hover{color:var(--ink);border-color:#586e60}
.btn-mini.active{background:#2d3d33;color:var(--accent);border-color:var(--accent)}

.seg-list{flex:1;overflow-y:auto;padding:8px 10px 16px;display:flex;flex-direction:column;gap:8px;scrollbar-width:thin}
.seg-card{border:1px solid var(--line);border-radius:9px;background:var(--surface);padding:9px 10px;display:flex;flex-direction:column;gap:6px;transition:border-color .15s,background .15s,box-shadow .15s}
.seg-card:hover{border-color:#3e4f45}
.seg-card.active{border-color:var(--accent);background:#1a2620;box-shadow:0 0 0 1px rgba(169,232,200,.25)}
.seg-card.has-fb{border-left:3px solid var(--warn)}
.seg-card.active.has-fb{border-color:var(--accent);border-left:3px solid var(--warn)}
.seg-head{display:flex;align-items:center;justify-content:space-between;gap:6px;cursor:pointer}
.seg-head-l{display:flex;align-items:center;gap:6px;min-width:0}
.seg-id{font-weight:750;font-size:12.5px;color:var(--ink)}
.seg-time{font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums}
.seg-play{border:1px solid #35463b;background:#1e2822;color:#b9e6ce;border-radius:4px;padding:1px 6px;font-size:10.5px}
.seg-play:hover{background:#2c4034;border-color:var(--accent)}
.seg-rw-mini{font-size:11px;line-height:1.45;padding:4px 7px;border-radius:5px;background:rgba(240,211,107,.08);border:1px solid rgba(240,211,107,.24);color:#ebdca3}
.seg-rw-mini s{color:#a8918d}
.seg-what{font-size:11px;color:var(--muted);line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.seg-input{width:100%;min-height:46px;resize:vertical;border:1px solid #303a34;border-radius:6px;background:#101412;color:var(--ink);padding:6px 8px;font-size:12px;line-height:1.45}
.seg-input::placeholder{color:#617067}
.seg-input:focus{border-color:var(--accent);background:#0d110f}
.seg-card.has-fb .seg-input{border-color:#7d6635;background:#17150e}
.seg-foot{display:flex;align-items:center;justify-content:space-between;font-size:10px;color:var(--dim)}
.seg-saved{color:var(--warn)}

.notice{font-size:12px;line-height:1.6;color:#f2c3b9;background:#2b201e;border:1px solid #57392f;border-radius:8px;padding:8px 10px}
.notice ul{margin:4px 0 0;padding-left:16px}
details{border:1px solid var(--line);border-radius:9px;background:var(--surface)}
summary{padding:9px 12px;cursor:pointer;font-weight:650;font-size:12px;color:var(--muted)}
.table-wrap{overflow-x:auto;padding:0 6px 8px}
table{border-collapse:collapse;width:100%;font-size:11.5px;min-width:780px}
th,td{border-top:1px solid var(--line);padding:6px;text-align:left;vertical-align:top;line-height:1.45}
th{color:var(--muted);font-weight:600;font-size:10.5px;white-space:nowrap}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
tr.row{cursor:pointer}
tr.row:hover{background:#1f2622}
.tag{display:inline-block;padding:1px 5px;border-radius:4px;font-size:10px;color:#101312;white-space:nowrap;font-weight:650}
.rw{color:#e8d48f}.rw s{color:#9a8f86}
.pos{color:#f0c38a}.neg{color:#9ccbe8}.zero{color:var(--dim)}

.toast{position:fixed;bottom:18px;right:18px;background:#244433;border:1px solid var(--accent);color:#eefaf3;padding:9px 14px;border-radius:8px;font-size:12px;font-weight:600;box-shadow:0 8px 24px rgba(0,0,0,.45);opacity:0;transform:translateY(8px);pointer-events:none;transition:opacity .18s,transform .18s;z-index:99}
.toast.show{opacity:1;transform:translateY(0)}

@media(max-width:1180px){
  body{overflow:auto;height:auto}
  .top{grid-template-columns:1fr;gap:8px}
  .stats{flex-wrap:wrap}
  .shell,.shell.single-mode{grid-template-columns:1fr;overflow:visible}
  .left-rail{border-right:0;border-bottom:1px solid var(--line);max-height:220px}
  .right-rail{border-left:0;border-top:1px solid var(--line);max-height:520px}
  .viewport{height:auto;aspect-ratio:9/16;max-height:58svh}
}
</style>
</head>
<body>
<header class="top">
  <div class="brand-box"><h1 id="title"></h1><p class="meta" id="meta"></p></div>
  <div class="top-rw" id="top-rw" aria-live="polite">
    <span class="top-rw-badge" id="top-rw-badge">改词对照</span>
    <div class="top-rw-body" id="top-rw-body"></div>
  </div>
  <div class="stats" id="stats"></div>
</header>

<div class="shell" id="shell">
  <aside class="left-rail" id="left-rail">
    <div class="rail-head">
      <h2 id="left-title">批量视频</h2>
      <span class="rail-sub" id="left-sub"></span>
    </div>
    <div class="video-list" id="video-list"></div>
  </aside>

  <main class="center-stage">
    <div class="players">
      <section class="player">
        <div class="player-title"><span class="player-label">原片</span><span class="video-time" id="t-src"></span></div>
        <div class="viewport" data-play><video id="src" playsinline preload="auto"></video><span class="badge" id="b-src">原片</span></div>
      </section>
      <section class="player edited">
        <div class="player-title"><select class="ver" id="ver" aria-label="选择成片版本"></select><span class="video-time" id="t-out"></span></div>
        <div class="viewport" data-play><video id="out" playsinline preload="auto"></video><span class="badge" id="b-out"></span></div>
      </section>
    </div>

    <div class="deck">
      <div class="lane"><span class="lane-name">换了哪段</span>
        <div class="timeline"><div class="track" id="marks"></div><div class="playhead" id="ph"></div>
          <input id="seek" type="range" min="0" max="100" step="0.001" value="0" aria-label="按原片时间定位"></div></div>
      <div class="lane"><span class="lane-name">改词</span><div class="thin"><div class="bg"></div><div id="mutes"></div></div></div>
      <div class="lane"><span class="lane-name">水印盖章</span><div class="thin"><div class="bg"></div><div id="stamps"></div></div></div>
      <div class="lane"><span class="lane-name">时间差</span><div class="delta-lane" id="delta" title="对应段落在成片时间轴上提前或推后多少秒"></div></div>
      <div class="toolbar">
        <div class="group">
          <button class="control play" id="play">▶ 播放</button>
          <button class="control" id="prev" title="上一处改动">⟨ 上一处</button>
          <button class="control" id="next" title="下一处改动">下一处 ⟩</button>
          <span class="clock" id="clock"></span>
          <span class="clock" id="play-mode"></span>
        </div>
        <div class="group">
          <span style="font-size:11px;color:var(--muted)">声音</span>
          <div class="segmented" id="audio">
            <button data-a="src" aria-pressed="false">原片</button><button data-a="out" aria-pressed="true">成片</button><button data-a="mute" aria-pressed="false">静音</button>
          </div>
          <select class="rate" id="rate"><option>0.5</option><option>0.75</option><option selected>1</option><option>1.25</option><option>1.5</option></select>
        </div>
      </div>
      <div class="chips" id="chips"></div>
      <div class="legend" id="legend"></div>
      <p class="hint">空格播放/暂停，←/→ 跳上一处/下一处改动，Shift+←/→ 逐帧（在右侧输入框打字时自动屏蔽快捷键）。</p>
    </div>

    <div class="notice" id="notice" hidden></div>
    <details><summary>逐段技术明细（展开查看全表）</summary><div class="table-wrap"><table>
      <thead><tr><th>段</th><th>处理</th><th>原片</th><th>成片</th><th>时长差</th><th>之后累计</th><th>画面内容</th><th>改词</th><th>来源</th><th>说明 / 瑕疵</th></tr></thead>
      <tbody id="rows"></tbody></table></div></details>
  </main>

  <aside class="right-rail">
    <div class="rail-head">
      <h2 id="right-title">替换段审片</h2>
      <span class="rail-sub" id="right-sub"></span>
    </div>
    <div class="right-tools">
      <div class="right-tools-row">
        <label class="chk"><input type="checkbox" id="auto-follow" checked> 跟随播放自动跳转</label>
        <div style="display:flex;gap:4px">
          <button class="btn-mini" id="filter-fb" title="只看已填写修改意见的段">只看意见</button>
          <button class="btn-mini" id="clear-fb" title="清空当前视频意见">清空本片</button>
        </div>
      </div>
      <button class="btn-copy" id="copy-fb">📋 一键复制全部修改意见（0）</button>
    </div>
    <div class="seg-list" id="seg-list"></div>
  </aside>
</div>
<div class="toast" id="toast"></div>

<script type="application/json" id="data">__PAYLOAD__</script>
<script>
const P = JSON.parse(document.getElementById('data').textContent);
const BOARDS = P.boards || [P];
const $ = id => document.getElementById(id);
const src = $('src'), out = $('out');
const COLOR = k => getComputedStyle(document.documentElement).getPropertyValue('--k-' + k).trim() || '#77ba95';
const fmt = t => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = t - m * 60; return `${String(m).padStart(2,'0')}:${s.toFixed(2).padStart(5,'0')}`; };
const fmtShort = t => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = Math.floor(t - m * 60); return `${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`; };
const sgn = d => (d > 0.0005 ? '+' : d < -0.0005 ? '−' : '±') + Math.abs(d).toFixed(2) + ' 秒';
const esc = s => String(s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

// Highlight word-level diff between old and new rewrite lines
function diffPairHtml(oldStr, newStr) {
  const a = String(oldStr || '').trim().split(/\s+/).filter(Boolean);
  const b = String(newStr || '').trim().split(/\s+/).filter(Boolean);
  let i = 0;
  while (i < a.length && i < b.length && a[i].toLowerCase() === b[i].toLowerCase()) i++;
  let j = 0;
  while (j < a.length - i && j < b.length - i && a[a.length - 1 - j].toLowerCase() === b[b.length - 1 - j].toLowerCase()) j++;
  const wrap = (arr, start, end) => {
    const pre = arr.slice(0, start).map(esc).join(' ');
    const mid = arr.slice(start, arr.length - end).map(esc).join(' ');
    const suf = end > 0 ? arr.slice(arr.length - end).map(esc).join(' ') : '';
    return [pre, mid ? `<mark>${mid}</mark>` : '', suf].filter(Boolean).join(' ');
  };
  return `<span class="rw-old">${wrap(a, i, j) || esc(oldStr)}</span><span class="rw-arr">→</span><span class="rw-new">${wrap(b, i, j) || esc(newStr)}</span>`;
}

// Persistent feedback store: { [videoId]: { [slot]: text } }
const LS_KEY = 'garlic_drama_board_feedback_v1:' + BOARDS.map(b => b.id).join(',');
let feedback = {};
try { feedback = JSON.parse(localStorage.getItem(LS_KEY) || '{}') || {}; } catch { feedback = {}; }
let saveTimer = null;
function persistFeedback() {
  try { localStorage.setItem(LS_KEY, JSON.stringify(feedback)); } catch {}
  if (!P.apiEnabled) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    fetch('/api/feedback', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(feedback) }).catch(() => {});
  }, 280);
}
if (P.apiEnabled) {
  fetch('/api/feedback').then(r => r.ok ? r.json() : null).then(serverData => {
    if (!serverData || typeof serverData !== 'object') return;
    let merged = false;
    for (const [vid, segs] of Object.entries(serverData)) {
      if (!segs || typeof segs !== 'object') continue;
      feedback[vid] = feedback[vid] || {};
      for (const [slot, txt] of Object.entries(segs)) {
        if (txt && !feedback[vid][slot]) { feedback[vid][slot] = txt; merged = true; }
      }
    }
    if (merged) {
      try { localStorage.setItem(LS_KEY, JSON.stringify(feedback)); } catch {}
      renderVideoList();
      renderSegCards();
      updateCopyButton();
    }
  }).catch(() => {});
}

function getFb(vid, slot) { return ((feedback[vid] || {})[slot] || '').trim(); }
function setFb(vid, slot, val) {
  feedback[vid] = feedback[vid] || {};
  if (val.trim()) feedback[vid][slot] = val;
  else delete feedback[vid][slot];
  if (Object.keys(feedback[vid]).length === 0) delete feedback[vid];
  persistFeedback();
}
function videoFbCount(vid) { return Object.values(feedback[vid] || {}).filter(v => String(v || '').trim()).length; }
function totalFbCount() { return BOARDS.reduce((s, b) => s + videoFbCount(b.id), 0); }

let toastTimer = null;
function showToast(msg) {
  const t = $('toast'); t.textContent = msg; t.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), 2200);
}

// Active state
let activeBoardIdx = 0;
let D = BOARDS[0];
let V = D.versions[0];
let changed = [];
let dur = D.originalDuration;
let playing = false;
let audioSide = 'out';
let lastPlaybackSpan = null;
let lastActiveSlot = null;
let onlyFbFilter = false;

const outDur = () => V.duration;
const leadVideo = () => audioSide === 'src' ? src : out;
const cur = () => audioSide === 'src' ? src.currentTime : map(V.sync, out.currentTime, true);

function map(pts, t, inv) {
  const a = inv ? 1 : 0, b = inv ? 0 : 1;
  for (let i = 1; i < pts.length; i++) {
    const p = pts[i - 1], q = pts[i];
    if (t <= q[a] || i === pts.length - 1) {
      const span = q[a] - p[a];
      return span > 0 ? p[b] + (q[b] - p[b]) * (t - p[a]) / span : p[b];
    }
  }
  return t;
}
const rowAt = t => D.rows.find(r => t >= r.src[0] && t < r.src[1]);

function playbackSpan(pts, time, leadOut) {
  const a = leadOut ? 1 : 0, b = 1 - a;
  let span = null;
  for (let i = 1; i < pts.length; i++) {
    const p = pts[i - 1], q = pts[i];
    if (q[a] <= p[a] || q[b] <= p[b]) continue;
    span = { index: i, start: p[a], end: q[a], otherStart: p[b], otherEnd: q[b] };
    if (time < q[a] - 1e-6) break;
  }
  return span;
}
function applyPlaybackRate() {
  const rate = Number($('rate').value) || 1;
  src.playbackRate = rate; out.playbackRate = rate;
  return rate;
}
function startVideo(video) {
  const result = video.play();
  if (result && result.catch) result.catch(() => { if (video === leadVideo()) play(false); });
}
function syncFollower(force = false) {
  const lead = leadVideo(), follower = lead === out ? src : out;
  const span = playbackSpan(V.sync, lead.currentTime, lead === out);
  if (!span) return;
  const elapsed = Math.max(0, lead.currentTime - span.start);
  const otherDuration = span.otherEnd - span.otherStart;
  const hold = elapsed >= otherDuration - 0.005;
  const target = hold ? span.otherEnd - Math.min(1 / D.fps, otherDuration / 2) : span.otherStart + elapsed;
  const key = `${audioSide}:${span.index}`;
  if (force || key !== lastPlaybackSpan || Math.abs(follower.currentTime - target) > 0.18) follower.currentTime = target;
  lastPlaybackSpan = key;
  if (hold) follower.pause();
  else if (playing && follower.paused) startVideo(follower);
  $('play-mode').textContent = hold ? `${lead === out ? '原片' : '成片'}本段已播完，等待${lead === out ? '成片' : '原片'}` : '';
}
function seekTo(t) {
  t = Math.min(Math.max(0, t), Math.max(0.05, dur - 0.05));
  src.currentTime = t;
  out.currentTime = Math.min(map(V.sync, t), Math.max(0.05, outDur() - 0.05));
  lastPlaybackSpan = null;
  if (playing) syncFollower(true);
  ui();
}
function jump(r, autoPlay = false) {
  if (!r) return;
  seekTo(r.src[0] + 0.02);
  if (autoPlay && !playing) play(true);
}

// Left sidebar: batch videos
function renderVideoList() {
  $('shell').classList.toggle('single-mode', BOARDS.length <= 1);
  if (BOARDS.length <= 1) return;
  const totalFb = totalFbCount();
  $('left-title').textContent = `批量视频 (${BOARDS.length})`;
  $('left-sub').textContent = totalFb ? `${totalFb} 条意见` : '点击即切换';
  $('video-list').innerHTML = BOARDS.map((b, i) => {
    const ch = b.rows.filter(r => r.baseKind !== 'source' || r.kind === 'issue');
    const rwCnt = ch.filter(r => r.rewrites && r.rewrites.length).length;
    const fbCnt = videoFbCount(b.id);
    const active = i === activeBoardIdx ? ' active' : '';
    const roleTag = b.reusedOnly ? '<span class="v-tag reuse">复用</span>' : '<span class="v-tag">代表片</span>';
    return `<button class="v-item${active}" data-b="${i}">
      <div class="v-row1">
        <span class="v-idx">${String(i + 1).padStart(2, '0')}</span>
        <span class="v-id" title="${esc(b.title)}">${esc(b.title)}</span>
        ${fbCnt ? `<span class="v-fb-dot">${fbCnt} 意见</span>` : ''}
      </div>
      <div class="v-row2">
        <span>${fmtShort(b.originalDuration)} · ${ch.length}段${rwCnt ? ` · ${rwCnt}改词` : ''}</span>
        ${roleTag}
      </div>
    </button>`;
  }).join('');
}
$('video-list').onclick = e => {
  const btn = e.target.closest('.v-item');
  if (!btn) return;
  const idx = +btn.dataset.b;
  if (idx !== activeBoardIdx) loadBoard(idx);
};

// Top header stats
function stats() {
  const replaced = changed.reduce((s, r) => s + (r.src[1] - r.src[0]), 0);
  const brand = D.brand || {};
  const comp = brand.competitor || 'Resilia';
  const prod = brand.product || 'NutriSecret Aged Odorless Garlic';
  const items = [
    [fmtShort(dur), '原片'], [fmtShort(outDur()), '成片 (' + sgn(outDur() - dur).replace(' 秒', 's') + ')'],
    [changed.length + ' 段', '替换段'], [(replaced / dur * 100).toFixed(1) + '%', '改动占比'],
    [D.rows.filter(r => r.baseKind === 'regen').length + ' 段', '含补做'],
    [D.rows.filter(r => r.issue).length + ' 处', '瑕疵']];
  $('stats').innerHTML = items.map(([b, s]) => `<div class="stat"><b>${b}</b><span>${s}</span></div>`).join('');
  const costTxt = D.cost.totalCredits ? `${D.cost.totalCredits} 积分` : `$${(D.cost.total || 0).toFixed(2)}`;
  $('meta').textContent = `${D.id} · ${comp} → ${prod} · ${D.reusedOnly ? '零费复用' : '消耗 ' + costTxt}`;
}

// Top live rewrite banner
function renderTopRewrite(r) {
  const box = $('top-rw'), badge = $('top-rw-badge'), body = $('top-rw-body');
  const rwSegs = changed.filter(x => x.rewrites && x.rewrites.length);
  if (r && r.rewrites && r.rewrites.length) {
    box.classList.add('has-rw');
    badge.textContent = `${r.slot} 改词`;
    body.innerHTML = r.rewrites.map(x => `<div class="top-rw-line">${diffPairHtml(x.old, x.new)}</div>`).join('');
    return;
  }
  box.classList.remove('has-rw');
  if (r && (r.baseKind !== 'source' || r.kind === 'issue')) {
    badge.textContent = `${r.slot} · 纯换画面`;
    const nextRw = rwSegs.find(x => x.src[0] > r.src[0]);
    body.innerHTML = `<div class="top-rw-empty"><span>当前段原声保留，无口播改词。</span>` +
      (rwSegs.length ? `<span>本片改词段：</span>` + rwSegs.map(x => `<button class="rw-jump-pill" data-slot="${esc(x.slot)}">${esc(x.slot)}</button>`).join('') : '<span>本片无口播改词</span>') +
      (nextRw ? `<button class="rw-jump-pill" data-slot="${esc(nextRw.slot)}">跳下一改词 ${esc(nextRw.slot)} ⟩</button>` : '') + `</div>`;
  } else {
    badge.textContent = '原片画面';
    body.innerHTML = `<div class="top-rw-empty"><span>当前播放原片。</span>` +
      (rwSegs.length ? `<span>本片 ${rwSegs.length} 处改词（点击直达）：</span>` + rwSegs.map(x => `<button class="rw-jump-pill" data-slot="${esc(x.slot)}">${esc(x.slot)}</button>`).join('') : '<span>本片无口播改词</span>') + `</div>`;
  }
}
$('top-rw-body').onclick = e => {
  const b = e.target.closest('.rw-jump-pill');
  if (!b) return;
  const target = changed.find(x => x.slot === b.dataset.slot);
  if (target) jump(target, false);
};

// Timeline axis & legend & chips
function drawAxis() {
  $('marks').innerHTML = ''; $('mutes').innerHTML = ''; $('stamps').innerHTML = '';
  const pct = t => (t / dur * 100) + '%';
  const bar = (el, a, b, color, title) => {
    const d = document.createElement('div'); d.className = 'mark';
    d.style.left = pct(a); d.style.width = `max(2px, ${((b - a) / dur * 100)}%)`;
    d.style.background = color; if (title) d.title = title; el.appendChild(d);
  };
  D.rows.forEach(r => { if (r.baseKind === 'source' && r.kind !== 'issue') return; bar($('marks'), r.src[0], r.src[1], COLOR(r.kind), `${r.slot} ${D.kindLabel[r.kind]} ${fmt(r.src[0])}–${fmt(r.src[1])}`); });
  D.fixes.forEach(f => bar($('marks'), f[0], f[1], COLOR('fix'), '原片局部修补'));
  D.rows.forEach(r => (r.mutes || []).forEach(m => bar($('mutes'), m[0], m[1], COLOR('mute'), `${r.slot} 改词：` + r.rewrites.map(x => x.old + ' → ' + x.new).join('；'))));
  const brand = D.brand || {};
  const prodWm = brand.productWm || 'NUTRISECRET';
  const compWm = brand.competitorWm || 'RESILIA';
  (D.stamped || []).forEach(s => bar($('stamps'), s[0], s[1], COLOR('stamp'), `原片漂浮水印 ${compWm} → 白色 ${prodWm}`));
  const used = [...new Set(D.rows.map(r => r.kind))].concat(D.fixes.length ? ['fix'] : []);
  $('legend').innerHTML = [...new Set(used)].filter(k => k !== 'source').map(k => `<span><i style="background:${COLOR(k)}"></i>${D.kindLabel[k]}</span>`).join('') +
    `<span><i style="background:${COLOR('mute')}"></i>改词（旧词消音、模型重配）</span><span><i style="background:${COLOR('stamp')}"></i>水印换成 ${esc(prodWm)}</span>`;
  $('chips').innerHTML = changed.map((r, i) => {
    const hasFb = getFb(D.id, r.slot) ? ' has-fb' : '';
    return `<button class="chip${hasFb}" data-i="${i}"><i style="background:${COLOR(r.kind)}"></i>${r.slot} ${fmtShort(r.src[0])}</button>`;
  }).join('');
}
$('chips').onclick = e => { const b = e.target.closest('.chip'); if (b) jump(changed[+b.dataset.i]); };

function drawDelta() {
  const pts = V.sync, W = 1000, H = 22, mx = Math.max(0.5, ...pts.map(p => Math.abs(p[1] - p[0])));
  const y = d => H / 2 - d / mx * (H / 2 - 2);
  const path = pts.map((p, i) => `${i ? 'L' : 'M'}${(p[0] / dur * W).toFixed(1)},${y(p[1] - p[0]).toFixed(1)}`).join('');
  $('delta').innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><line x1="0" x2="${W}" y1="${H/2}" y2="${H/2}" stroke="#3a4640" stroke-dasharray="4 4"/>` +
    `<path d="${path}" fill="none" stroke="${COLOR('splice')}" stroke-width="1.6" vector-effect="non-scaling-stroke"/>` +
    `<text x="4" y="8" fill="#7a8a81" font-size="8">±${mx.toFixed(2)}s</text></svg>`;
}

function table() {
  const cls = d => d > 0.0005 ? 'pos' : d < -0.0005 ? 'neg' : 'zero';
  $('rows').innerHTML = D.rows.map((r, i) => {
    const o = [map(V.sync, r.src[0]), map(V.sync, r.src[1])], d = (o[1] - o[0]) - (r.src[1] - r.src[0]), after = o[1] - r.src[1];
    return `<tr class="row" data-i="${i}"><td><b>${r.slot}</b></td><td><span class="tag" style="background:${COLOR(r.kind)}">${D.kindLabel[r.kind]}</span></td>` +
      `<td class="num">${fmt(r.src[0])}<br>${fmt(r.src[1])}</td><td class="num">${fmt(o[0])}<br>${fmt(o[1])}</td>` +
      `<td class="num ${cls(d)}">${sgn(d)}</td><td class="num ${cls(after)}">${sgn(after)}</td><td>${esc(r.what)}</td>` +
      `<td class="rw">${r.rewrites.map(x => `<s>${esc(x.old)}</s> → ${esc(x.new)}`).join('<br>')}</td>` +
      `<td>${esc(r.job)}<br><span style="color:var(--muted)">${esc(r.model)}${r.cost ? ' · $' + r.cost.toFixed(2) : ''}${r.credits ? ' · ' + r.credits + ' 积分' : ''}</span></td>` +
      `<td>${r.issue ? '<span style="color:#f2b9ac">' + esc(r.issue) + '</span><br>' : ''}${esc(r.note)}</td></tr>`;
  }).join('');
}
$('rows').onclick = e => { const tr = e.target.closest('tr.row'); if (tr) jump(D.rows[+tr.dataset.i]); };

// Right sidebar: replaced segments + feedback textareas
function updateCopyButton() {
  const n = totalFbCount();
  const btn = $('copy-fb');
  btn.textContent = `📋 一键复制全部修改意见（${n}）`;
  btn.classList.toggle('has-items', n > 0);
  const curN = videoFbCount(D.id);
  $('right-sub').textContent = curN ? `本片已写 ${curN} 条` : `共 ${changed.length} 段`;
  if (BOARDS.length > 1) {
    $('left-sub').textContent = n ? `${n} 条意见` : '点击即切换';
  }
}

function renderSegCards() {
  $('right-title').textContent = `替换段审片 (${changed.length})`;
  const list = onlyFbFilter ? changed.filter(r => getFb(D.id, r.slot)) : changed;
  if (!list.length) {
    $('seg-list').innerHTML = `<div style="padding:20px 10px;text-align:center;color:var(--muted);font-size:12px">${onlyFbFilter ? '本片暂无已填写的修改意见' : '本片无替换段'}</div>`;
    updateCopyButton();
    return;
  }
  $('seg-list').innerHTML = list.map(r => {
    const fb = (feedback[D.id] || {})[r.slot] || '';
    const hasFb = fb.trim().length > 0;
    const durS = (r.src[1] - r.src[0]).toFixed(1);
    const rwHtml = r.rewrites && r.rewrites.length
      ? `<div class="seg-rw-mini">${r.rewrites.map(x => `<s>${esc(x.old)}</s> → <b>${esc(x.new)}</b>`).join('<br>')}</div>` : '';
    const whatHtml = r.what ? `<div class="seg-what" title="${esc(r.what)}">${esc(r.what)}</div>` : '';
    return `<div class="seg-card${hasFb ? ' has-fb' : ''}" data-slot="${esc(r.slot)}">
      <div class="seg-head" data-jump="${esc(r.slot)}">
        <div class="seg-head-l">
          <span class="seg-id">${esc(r.slot)}</span>
          <span class="tag" style="background:${COLOR(r.kind)}">${D.kindLabel[r.kind]}</span>
          <span class="seg-time">${fmtShort(r.src[0])} · ${durS}s</span>
        </div>
        <button class="seg-play" data-play-slot="${esc(r.slot)}" title="跳到此段并播放">▶ 播</button>
      </div>
      ${rwHtml}
      ${whatHtml}
      <textarea class="seg-input" data-fb-slot="${esc(r.slot)}" rows="2" placeholder="对 ${esc(r.slot)} 有意见？直接写（如：音色不对 / 袋装漏换…）">${esc(fb)}</textarea>
      <div class="seg-foot">
        <span>原 ${fmtShort(r.src[0])}–${fmtShort(r.src[1])}</span>
        <span class="seg-saved">${hasFb ? '● 已记录意见' : ''}</span>
      </div>
    </div>`;
  }).join('');
  updateCopyButton();
}

$('seg-list').addEventListener('click', e => {
  const playBtn = e.target.closest('[data-play-slot]');
  if (playBtn) {
    e.stopPropagation();
    const r = changed.find(x => x.slot === playBtn.dataset.playSlot);
    if (r) jump(r, true);
    return;
  }
  const head = e.target.closest('[data-jump]');
  if (head) {
    const r = changed.find(x => x.slot === head.dataset.jump);
    if (r) jump(r, false);
  }
});

$('seg-list').addEventListener('input', e => {
  const ta = e.target.closest('textarea[data-fb-slot]');
  if (!ta) return;
  const slot = ta.dataset.fbSlot;
  setFb(D.id, slot, ta.value);
  const hasFb = ta.value.trim().length > 0;
  const card = ta.closest('.seg-card');
  if (card) {
    card.classList.toggle('has-fb', hasFb);
    const saved = card.querySelector('.seg-saved');
    if (saved) saved.textContent = hasFb ? '● 已记录意见' : '';
  }
  // sync chip border & left sidebar badge
  const ci = changed.findIndex(x => x.slot === slot);
  if (ci >= 0) {
    const chip = $('chips').querySelector(`.chip[data-i="${ci}"]`);
    if (chip) chip.classList.toggle('has-fb', hasFb);
  }
  renderVideoList();
  updateCopyButton();
});

$('filter-fb').onclick = () => {
  onlyFbFilter = !onlyFbFilter;
  $('filter-fb').classList.toggle('active', onlyFbFilter);
  renderSegCards();
  highlightActiveCard(lastActiveSlot, false);
};

$('clear-fb').onclick = () => {
  if (!videoFbCount(D.id)) return;
  if (!confirm(`确定清空 ${D.id} 的全部已写意见？`)) return;
  delete feedback[D.id];
  persistFeedback();
  renderVideoList();
  drawAxis();
  renderSegCards();
  showToast(`已清空 ${D.id} 的意见`);
};

function formatAllFeedback() {
  const lines = [];
  for (const b of BOARDS) {
    const mapFb = feedback[b.id] || {};
    const ordered = b.rows.filter(r => mapFb[r.slot] && mapFb[r.slot].trim()).map(r => `${r.slot}：${mapFb[r.slot].trim()}`);
    if (ordered.length) lines.push(`${b.id}（${ordered.join('；')}）`);
  }
  return lines.join('\n');
}

$('copy-fb').onclick = async () => {
  const txt = formatAllFeedback();
  if (!txt) { showToast('还没有填写任何修改意见'); return; }
  try {
    await navigator.clipboard.writeText(txt);
    const vCnt = txt.split('\n').length;
    showToast(`已复制 ${vCnt} 条视频共 ${totalFbCount()} 条修改意见，可直接粘贴发送！`);
  } catch {
    prompt('请复制以下全部修改意见：', txt);
  }
};

function highlightActiveCard(slot, shouldScroll) {
  const cards = $('seg-list').querySelectorAll('.seg-card');
  let targetCard = null;
  cards.forEach(c => {
    const on = Boolean(slot) && c.dataset.slot === slot;
    c.classList.toggle('active', on);
    if (on) targetCard = c;
  });
  if (targetCard && shouldScroll && $('auto-follow').checked) {
    // Do not yank scroll away while user is typing in another textarea
    const ae = document.activeElement;
    if (ae && ae.classList && ae.classList.contains('seg-input') && ae.closest('.seg-card') !== targetCard) return;
    const container = $('seg-list');
    const cRect = container.getBoundingClientRect();
    const tRect = targetCard.getBoundingClientRect();
    const offset = (tRect.top - cRect.top) - (cRect.height / 2) + (tRect.height / 2);
    container.scrollTo({ top: Math.max(0, container.scrollTop + offset), behavior: 'smooth' });
  }
}

function ui() {
  const t = cur(), o = out.currentTime, r = rowAt(t);
  const isChanged = r && (r.baseKind !== 'source' || r.kind === 'issue');
  const activeSlot = isChanged ? r.slot : null;
  $('seek').max = dur; $('seek').value = t;
  $('ph').style.left = `calc(6px + (100% - 12px) * ${dur > 0 ? t / dur : 0})`;
  $('t-src').textContent = fmt(t) + ' / ' + fmt(dur);
  $('t-out').textContent = fmt(o) + ' / ' + fmt(outDur());
  $('clock').innerHTML = `原片 ${fmt(src.currentTime)} ↔ 成片 ${fmt(o)} <em>${sgn(o - src.currentTime)}</em>`;
  $('b-out').textContent = isChanged ? `${r.slot} · ${D.kindLabel[r.kind]}` : '原片画面';
  $('b-src').textContent = r ? `原片 · ${r.slot}` : '原片';
  let activeChip = null;
  $('chips').querySelectorAll('.chip').forEach(c => {
    const on = changed[+c.dataset.i] === r;
    c.classList.toggle('active', on);
    if (on) activeChip = c;
  });
  if (activeSlot !== lastActiveSlot) {
    lastActiveSlot = activeSlot;
    renderTopRewrite(r);
    highlightActiveCard(activeSlot, true);
    if (activeChip) activeChip.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
  }
}

function audio(which) {
  const t = cur();
  audioSide = which;
  src.muted = which !== 'src'; out.muted = which !== 'out';
  document.querySelectorAll('#audio button').forEach(b => b.setAttribute('aria-pressed', b.dataset.a === which));
  if (playing) {
    if (which === 'src') src.currentTime = t; else out.currentTime = map(V.sync, t);
    lastPlaybackSpan = null; syncFollower(true); startVideo(leadVideo());
  }
}
$('audio').onclick = e => { const b = e.target.closest('button'); if (b) audio(b.dataset.a); };

function play(on) {
  if (on && leadVideo().ended) seekTo(0);
  playing = on; $('play').textContent = on ? '❚❚ 暂停' : '▶ 播放';
  applyPlaybackRate();
  if (on) { lastPlaybackSpan = null; startVideo(leadVideo()); syncFollower(true); }
  else { src.pause(); out.pause(); }
}
$('play').onclick = () => play(!playing);
document.querySelectorAll('[data-play]').forEach(v => v.onclick = () => play(!playing));
$('seek').oninput = () => seekTo(+$('seek').value);
$('rate').onchange = applyPlaybackRate;
function step(dir) {
  const t = cur();
  const list = changed.map(r => r.src[0]);
  const n = dir > 0 ? list.find(x => x > t + 0.05) : [...list].reverse().find(x => x < t - 0.3);
  if (n !== undefined) seekTo(n + 0.02);
}
$('prev').onclick = () => step(-1);
$('next').onclick = () => step(1);

document.addEventListener('keydown', e => {
  const tag = e.target.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT' || (tag === 'INPUT' && e.target.type !== 'range')) return;
  if (e.code === 'Space') { e.preventDefault(); play(!playing); }
  else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
    e.preventDefault();
    const d = e.key === 'ArrowRight' ? 1 : -1;
    if (e.shiftKey) { play(false); seekTo(cur() + d / D.fps); } else step(d);
  }
});

// Load/switch active video board in-place (single-page, zero navigation)
function loadBoard(idx) {
  play(false);
  activeBoardIdx = idx;
  D = BOARDS[idx];
  V = D.versions[0];
  dur = D.originalDuration;
  changed = D.rows.filter(r => r.baseKind !== 'source' || r.kind === 'issue');
  lastPlaybackSpan = null;
  lastActiveSlot = '__force__';

  $('title').textContent = '换品对比 · ' + D.title;
  document.title = `换品对比 · ${D.title}`;
  $('ver').innerHTML = D.versions.map((v, i) => `<option value="${i}">${esc(v.label)}</option>`).join('');
  $('ver').onchange = () => {
    const t = cur(), resume = playing; play(false);
    V = D.versions[+$('ver').value];
    out.addEventListener('loadedmetadata', () => { seekTo(t); if (resume) play(true); }, {once: true});
    out.src = V.src; stats(); drawDelta(); table();
  };

  src.src = D.source;
  out.src = V.src;
  src.load(); out.load();

  if (D.notices && D.notices.length) {
    $('notice').hidden = false;
    $('notice').innerHTML = '<b>仍有瑕疵</b><ul>' + D.notices.map(n => `<li>${esc(n)}</li>`).join('') + '</ul>';
  } else {
    $('notice').hidden = true;
    $('notice').innerHTML = '';
  }

  renderVideoList();
  stats();
  drawAxis();
  drawDelta();
  table();
  renderSegCards();
  renderTopRewrite(null);
  audio(audioSide);

  // Auto-jump to first changed segment when metadata loads so user starts right at the first swap if desired? Keep at 00:00, update UI cleanly
  src.addEventListener('loadedmetadata', () => { seekTo(0); }, {once: true});
  ui();
}

setInterval(() => {
  if (!playing) return;
  applyPlaybackRate();
  if (leadVideo().ended) play(false); else syncFollower();
  ui();
}, 100);
src.addEventListener('seeked', ui);
src.addEventListener('loadedmetadata', ui);

loadBoard(0);
</script>
</body>
</html>
'''


def _make_range_handler(roots, index_html=None, feedback_file: Path | None = None):
    import http.server
    from urllib.parse import unquote

    class RangeHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, code, obj):
            data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            raw = unquote(self.path.split('?', 1)[0])
            if raw == '/api/feedback' and feedback_file is not None:
                n = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(min(n, 2_000_000))
                try:
                    data = json.loads(body.decode('utf-8') or '{}')
                    if not isinstance(data, dict):
                        raise ValueError('not dict')
                except Exception:
                    self._send_json(400, {'ok': False, 'error': 'invalid json'})
                    return
                feedback_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = feedback_file.with_suffix('.tmp')
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                oscompat.replace(tmp, feedback_file)
                self._send_json(200, {'ok': True, 'saved': str(feedback_file)})
                return
            self.send_error(404, 'Not found')

        def _resolve(self):
            raw = unquote(self.path.split('?', 1)[0])
            if raw == '/api/feedback':
                return ('API_FEEDBACK', None)
            if raw in ('', '/', '/index.html') and index_html is not None:
                return None
            for prefix, base in roots.items():
                if prefix != '/' and raw == prefix.rstrip('/'):
                    return ('REDIRECT', prefix + 'index.html')
                if raw.startswith(prefix):
                    rel = raw[len(prefix):] or 'index.html'
                    cand = (Path(base) / rel).resolve()
                    try:
                        cand.relative_to(Path(base).resolve())
                    except ValueError:
                        return ('FORBIDDEN', None)
                    return cand
            return ('NOT_FOUND', None)

        def do_HEAD(self):
            self._serve(head_only=True)

        def do_GET(self):
            self._serve(head_only=False)

        def _serve(self, head_only=False):
            target = self._resolve()
            if isinstance(target, tuple) and target[0] == 'API_FEEDBACK':
                if feedback_file is not None and feedback_file.is_file():
                    try:
                        self._send_json(200, json.loads(feedback_file.read_text(encoding='utf-8')))
                        return
                    except Exception:
                        pass
                self._send_json(200, {})
                return
            if target is None:
                data = index_html.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                if not head_only:
                    self.wfile.write(data)
                return
            if isinstance(target, tuple):
                kind, val = target
                if kind == 'REDIRECT':
                    self.send_response(302)
                    self.send_header('Location', val)
                    self.end_headers()
                elif kind == 'FORBIDDEN':
                    self.send_error(403, 'Forbidden')
                else:
                    self.send_error(404, 'Not found')
                return
            if target.is_dir():
                target = target / 'index.html'
            if not target.is_file():
                self.send_error(404, 'Not found')
                return
            size = target.stat().st_size
            ctype = oscompat.mime_type(target)
            ctype = ctype or 'application/octet-stream'
            if ctype == 'text/html':
                ctype = 'text/html; charset=utf-8'
            rng = self.headers.get('Range')
            start, end = 0, size - 1
            status = 200
            if rng:
                m = re.match(r'bytes=(\d*)-(\d*)', rng)
                if m:
                    s, e = m.groups()
                    if s:
                        start = int(s)
                    if e:
                        end = min(int(e), size - 1)
                    if start >= size:
                        self.send_error(416, 'Range Not Satisfiable')
                        return
                    status = 206
            length = max(0, end - start + 1)
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(length))
            if status == 206:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.end_headers()
            if head_only:
                return
            with target.open('rb') as f:
                f.seek(start)
                rem = length
                while rem > 0:
                    chunk = f.read(min(65536, rem))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except BrokenPipeError:
                        break
                    rem -= len(chunk)

    return RangeHandler


def serve_boards(board_dirs, port=8765, host='127.0.0.1', feedback_file: Path | None = None):
    """Serve one or more comparison board directories as a unified single-page app with Range support."""
    import socketserver

    class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        allow_reuse_address = True
        daemon_threads = True

    roots = {}
    boards_payload = []
    for idx, (label, bdir) in enumerate(board_dirs, 1):
        bpath = Path(bdir).resolve()
        prefix = f'/b{idx}/'
        roots[prefix] = bpath
        bdata = _load_board_data(bpath)
        boards_payload.append(_prefix_media(bdata, prefix))

    if feedback_file is None and board_dirs:
        first_base = Path(board_dirs[0][1]).resolve()
        feedback_file = (first_base.parent.parent / 'board_feedback.json') if len(board_dirs) > 1 else (first_base / 'board_feedback.json')

    title = boards_payload[0]['title'] if len(boards_payload) == 1 else f'批量审片 ({len(boards_payload)} 条)'
    payload = {'batchTitle': title, 'apiEnabled': True, 'boards': boards_payload}
    index_html = render_page(payload, title)
    handler = _make_range_handler(roots, index_html=index_html, feedback_file=feedback_file)
    with ThreadedTCPServer((host, int(port)), handler) as httpd:
        print(f'Serving single-page comparison board ({len(boards_payload)} video(s)) at http://{host}:{port}/', flush=True)
        print(f'  Feedback file: {feedback_file}', flush=True)
        for prefix, base in roots.items():
            print(f'  media mount {prefix} -> {base}', flush=True)
        httpd.serve_forever()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--run'); ap.add_argument('--out'); ap.add_argument('--title')
    ap.add_argument('--notes', help='{G##: {"issue": "...", "note": "...", "fix": true}}; default RUN/plan/board_notes.json')
    ap.add_argument('--latest-label', default='最新成片')
    ap.add_argument('--previous'); ap.add_argument('--previous-timeline'); ap.add_argument('--previous-label', default='上一版')
    ap.add_argument('--serve', action='store_true', help='start a Range-capable local HTTP server after building (or serve --runs)')
    ap.add_argument('--port', type=int, default=8765, help='HTTP port for --serve (default 8765)')
    ap.add_argument('--runs', nargs='+', help='with --serve: serve comparison boards from multiple RUN directories in one single-page UI')
    a = ap.parse_args()
    if a.previous and not a.previous_timeline: ap.error('--previous needs --previous-timeline')
    if a.runs:
        board_dirs = []
        for r in a.runs:
            rp = Path(r).resolve()
            st = read(rp / 'state.json') if (rp / 'state.json').is_file() else {}
            bdir = (Path(st['output_dir']) / '对比看板') if st.get('output_dir') else (rp / 'out' / '对比看板')
            if not (bdir / 'board_data.json').is_file():
                sub = argparse.Namespace(run=str(rp), out=None, title=None, notes=None, latest_label=a.latest_label,
                                         previous=None, previous_timeline=None, previous_label=a.previous_label)
                bdir = build(sub)
            board_dirs.append((rp.name, bdir))
        if a.serve:
            serve_boards(board_dirs, port=a.port)
        return
    if not a.run:
        ap.error('--run is required (or pass --runs RUN1 RUN2 ... --serve)')
    bdir = build(a)
    if a.serve:
        serve_boards([(Path(a.run).resolve().name, bdir)], port=a.port)


if __name__ == '__main__':
    main()
