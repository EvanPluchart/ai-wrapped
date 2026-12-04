#!/usr/bin/env python3
"""AI Wrapped privé : ton année IA complète, multi-machines.

  python3 wrapped.py collect                 # sur CHAQUE machine -> data/usage-<machine>.json
  python3 wrapped.py import <export.zip|json>  # exports claude.ai / ChatGPT / Gemini (Takeout)
  python3 wrapped.py build                   # data/*.json -> wrapped.html

Ne lit que des compteurs, des horodatages et des longueurs de texte : aucun prompt ne sort.
Python 3.9+, sans dépendance. Le moteur de lecture des agents vient de collect.py (aiwrapped, MIT).
"""
import argparse, glob, json, os, socket, statistics, sys, zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import collect as up  # noqa: E402

HERE = Path(__file__).parent
DATA = HERE / 'data'
HOME = Path.home()
CLAUDE_TOOLS = ('Claude Code', 'Sous-agents Claude')
ESTIMATED_MODEL = 'claude (estimé)'


# ---------------------------------------------------------------- collecte
class RowAgg(up.Agg):
    """L'Agg d'origine, plus un détail jour x outil x modèle (il ne garde que des totaux)."""

    def __init__(self, year):
        super().__init__(year)
        self.rows = defaultdict(lambda: [0, 0, 0, 0, 0])

    def add(self, tool, session, model, ts, inp=0, cw=0, cr=0, out=0, key=None, count=1):
        before = self.tools[tool]['tokens']
        super().add(tool, session, model, ts, inp, cw, cr, out, key, count)
        if self.tools[tool]['tokens'] == before:
            return  # doublon, hors année ou vide : refusé par l'Agg
        r = self.rows[(ts.astimezone().strftime('%Y-%m-%d'), tool, model or 'inconnu')]
        for i, v in enumerate((inp, cw, cr, out, count)):
            r[i] += max(int(v or 0), 0)


def claude_dirs():
    dirs = [HOME / '.claude', HOME / '.config' / 'claude']
    if os.environ.get('CLAUDE_CONFIG_DIR'):
        dirs.append(Path(os.environ['CLAUDE_CONFIG_DIR']))
    return [d for d in dirs if d.exists()]


def stats_cache_rows(year, measured_days):
    """Claude Code efface ses transcripts après cleanupPeriodDays (30 j par défaut), mais /stats garde
    stats-cache.json : tokens entrée+sortie par jour et par modèle, et des totaux cache par modèle.
    On répartit le cache de chaque modèle sur ses jours au prorata de entrée+sortie."""
    rows = []
    for d in claude_dirs():
        path = d / 'stats-cache.json'
        if not path.exists():
            continue
        sc = json.load(open(path, encoding='utf-8'))
        for model, u in (sc.get('modelUsage') or {}).items():
            days = [(x['date'], x['tokensByModel'][model]) for x in sc.get('dailyModelTokens', [])
                    if model in x.get('tokensByModel', {})]
            total = sum(v for _, v in days)
            for day, v in days:
                # ponytail: les jours déjà couverts par les jsonl sont ignorés pour ne jamais compter deux fois
                if not total or not day.startswith(str(year)) or day in measured_days:
                    continue
                f = v / total
                rows.append([day, 'Claude Code', model, round(u.get('inputTokens', 0) * f),
                             round(u.get('cacheCreationInputTokens', 0) * f),
                             round(u.get('cacheReadInputTokens', 0) * f), round(u.get('outputTokens', 0) * f), 0, 'r'])
    return rows


def keep_best(old, new):
    """Les transcripts disparaissent au fil des purges : une recollecte ne doit jamais perdre ce qu'une
    collecte précédente avait mesuré. Par (jour, outil, modèle), on garde la ligne la plus complète."""
    best = {}
    for r in old + new:
        k = tuple(r[:3])
        if k not in best or sum(r[3:7]) > sum(best[k][3:7]):
            best[k] = r
    return list(best.values())


def history_activity(year):
    """history.jsonl (un ligne par prompt tapé, jamais purgé) : seulement l'heure et la session."""
    prompts, hours, sessions = Counter(), Counter(), defaultdict(set)
    for d in claude_dirs():
        path = d / 'history.jsonl'
        if not path.exists():
            continue
        for line in open(path, encoding='utf-8', errors='replace'):
            try:
                h = json.loads(line)
            except ValueError:
                continue
            ts = up.parse_ts(h.get('timestamp'))
            if not ts or ts.year != year:
                continue
            local = ts.astimezone()
            day = local.strftime('%Y-%m-%d')
            prompts[day] += 1
            hours[local.hour] += 1
            sessions[day].add(h.get('sessionId'))
    return prompts, hours, len(set().union(*sessions.values()))


def pi_activity(year):
    """omp / pi : un prompt = un message utilisateur d'une session principale. On ne lit que l'heure."""
    prompts, hours, sessions = Counter(), Counter(), 0
    for path, _, sub in up.pi_roots():
        if sub:
            continue
        seen = False
        for line in up.read_lines(path):
            if b'"role":"user"' not in line.replace(b' ', b''):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = up.parse_ts(d.get('timestamp'))
            if d.get('type') != 'message' or (d.get('message') or {}).get('role') != 'user' or not ts or ts.year != year:
                continue
            local = ts.astimezone()
            prompts[local.strftime('%Y-%m-%d')] += 1
            hours[local.hour] += 1
            seen = True
        sessions += seen
    return prompts, hours, sessions


def cmd_collect(a):
    agg = RowAgg(a.year)
    for name, fn in up.PROVIDERS:
        try:
            n = fn(agg)
            print(f'  {name:20} {n:>6} fichiers' if n else f'  {name:20}      -', file=sys.stderr)
        except Exception as e:  # un agent cassé ne bloque pas les autres
            print(f'  {name:20} erreur : {e}', file=sys.stderr)
    rows = [[d, t, m, *v, 'm'] for (d, t, m), v in agg.rows.items()]
    rec = stats_cache_rows(a.year, {r[0] for r in rows if r[1] in CLAUDE_TOOLS})
    claude_prompts, hours, sessions = history_activity(a.year)
    pi_prompts, pi_hours, pi_sessions = pi_activity(a.year)
    prompts = claude_prompts + pi_prompts
    hours += pi_hours
    sessions += pi_sessions
    print(f'  {"stats-cache Claude":20} {len(rec):>6} jours×modèles reconstitués', file=sys.stderr)
    print(f'  {"history Claude":20} {sum(claude_prompts.values()):>6} prompts sur {len(claude_prompts)} jours', file=sys.stderr)
    print(f'  {"prompts omp / pi":20} {sum(pi_prompts.values()):>6} prompts sur {len(pi_prompts)} jours', file=sys.stderr)
    host = a.host or socket.gethostname().split('.')[0]
    path = DATA / f'usage-{host}.json'
    old = json.load(open(path, encoding='utf-8')) if path.exists() else None
    write(path, {
        'kind': 'machine', 'host': host, 'year': a.year, 'generated': now(),
        'rows': keep_best(old['rows'] if old and old.get('year') == a.year else [], rows + rec),
        'prompts': dict(sorted(prompts.items())), 'hours': {str(k): v for k, v in sorted(hours.items())},
        'claude_prompts': dict(sorted(claude_prompts.items())),  # seuls ceux-là servent à estimer les jours purgés
        'sessions': sessions})


# ---------------------------------------------------------------- exports de chats
def text_len(x):
    if isinstance(x, str):
        return len(x)
    if isinstance(x, list):
        return sum(text_len(i) for i in x)
    if isinstance(x, dict):
        return text_len(x.get('text') or x.get('parts') or '')
    return 0


def chatgpt(convs, add):
    for c in convs:
        default = c.get('default_model_slug') or 'chatgpt'
        for node in (c.get('mapping') or {}).values():
            m = (node or {}).get('message') or {}
            role = (m.get('author') or {}).get('role')
            if role not in ('user', 'assistant'):
                continue
            model = (m.get('metadata') or {}).get('model_slug') or default
            add('ChatGPT', model, m.get('create_time'), role == 'user', text_len((m.get('content') or {}).get('parts')))


def claude_ai(convs, add):
    for c in convs:
        for m in c.get('chat_messages') or []:
            n = text_len(m.get('content')) or text_len(m.get('text'))
            add('claude.ai', c.get('model') or 'claude.ai', m.get('created_at'), m.get('sender') == 'human', n)


def gemini_app(items, add):
    for it in items:
        if 'gemini' not in str(it.get('header', '')).lower() and 'bard' not in str(it.get('header', '')).lower():
            continue
        add('Gemini (app)', 'gemini (app)', it.get('time'), True, len(it.get('title') or ''))


def sniff(name, data):
    """Reconnaît l'export d'après sa structure, pas d'après son nom."""
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    d = data[0]
    if 'mapping' in d:
        return chatgpt
    if 'chat_messages' in d:
        return claude_ai
    if 'header' in d and 'time' in d:
        return gemini_app
    return None


def load_export(path):
    """Un .json, ou un .zip dont on lit conversations.json / MyActivity.json."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith('.json'):
                    try:
                        yield n, json.loads(z.read(n))
                    except ValueError:
                        continue
    else:
        yield path, json.load(open(path, encoding='utf-8'))


def cmd_import(a):
    for path in a.files:
        rows, prompts, hours, n = defaultdict(lambda: [0, 0, 0, 0, 0]), Counter(), Counter(), 0

        def add(source, model, ts, is_user, chars):
            nonlocal n
            t = up.parse_ts(ts)
            if not t or t.year != a.year:
                return
            local = t.astimezone()
            day = local.strftime('%Y-%m-%d')
            r = rows[(day, source, model)]
            tok = max(chars // 4, 1)  # ~4 caractères par token : estimation, les exports n'ont pas de compteur
            if is_user:
                r[0] += tok; r[4] += 1; prompts[day] += 1; hours[local.hour] += 1; n += 1
            else:
                r[3] += tok

        found = False
        for name, data in load_export(path):
            fn = sniff(name, data)
            if fn:
                fn(data, add)
                found = True
        if not found:
            sys.exit(f'{path} : format non reconnu (attendu : export claude.ai, ChatGPT ou Takeout Gemini)')
        src = next(iter({k[1] for k in rows}), 'vide')
        write(DATA / f'chats-{slug(src)}-{slug(Path(path).stem)}.json', {
            'kind': 'chats', 'host': f'{src} ({Path(path).stem})', 'year': a.year, 'generated': now(),
            'rows': [[d, s, m, *v[:4], v[4], 'e'] for (d, s, m), v in rows.items()],
            'prompts': dict(prompts), 'hours': {str(k): v for k, v in hours.items()}, 'sessions': 0})
        print(f'  {src} : {n} messages envoyés en {a.year}', file=sys.stderr)


# ---------------------------------------------------------------- calcul
PRICES = json.load(open(HERE / 'prices.json'))


def price_of(model):
    k = model.split('/')[-1].split('[')[0].lower()
    k = k[:-9] if len(k) > 9 and k[-9] == '-' and k[-8:].isdigit() else k
    if k in PRICES:
        return PRICES[k]
    best = max((p for p in PRICES if k.startswith(p)), key=len, default=None)
    best = best or min((p for p in PRICES if p.startswith(k + '-')), key=len, default=None)
    return PRICES.get(best)


def cost_of(model, inp, cw, cr, out):
    p = price_of(model)
    return (inp * p[0] + out * p[1] + cr * p[2] + cw * p[3]) / 1e6 if p else 0.0


def load_all(paths):
    return load_all_dicts(json.load(open(p, encoding='utf-8')) for p in paths)


def load_all_dicts(dicts):
    """Un fichier par machine / par export ; si une machine a été collectée deux fois, le plus récent gagne."""
    latest = {}
    for d in dicts:
        k = (d.get('kind'), d.get('host'))
        if k not in latest or d['generated'] > latest[k]['generated']:
            latest[k] = d
    return list(latest.values())


def estimate_gaps(files, today):
    """Jours où tu as tapé des prompts Claude Code mais dont les transcripts ont été purgés :
    tokens = prompts x médiane des tokens par prompt des jours connus. Marqués « estimé ».
    La médiane, pas la moyenne : les jours d'orchestration (sous-agents, peu de prompts tapés) font
    exploser la moyenne d'un facteur 10."""
    ratios, parts = [], [0, 0, 0, 0]
    for f in files:
        by_day = Counter()
        for r in f['rows']:
            if r[1] in CLAUDE_TOOLS and r[8] != 'e':
                by_day[r[0]] += sum(r[3:7])
                parts = [a + b for a, b in zip(parts, r[3:7])]
        for day, n in f.get('claude_prompts', f['prompts']).items():
            if by_day[day]:
                ratios.append(by_day[day] / n)
    if not ratios:
        return []
    per_prompt, total = statistics.median(ratios), sum(parts) or 1
    out = []
    for f in files:
        if f['kind'] != 'machine':
            continue
        known = {r[0] for r in f['rows'] if r[1] in CLAUDE_TOOLS}
        for day, n in f.get('claude_prompts', f['prompts']).items():
            if day not in known and day < today:
                est = n * per_prompt
                out.append((f['host'], [day, 'Claude Code', ESTIMATED_MODEL, *(round(est * p / total) for p in parts), 0, 'e']))
    return out


def compute(files, today=None):
    today = today or date.today().isoformat()
    rows = [(f['host'], r) for f in files for r in f['rows']] + estimate_gaps(files, today)
    year = files[0]['year']
    # coût des jours estimés : au prix moyen par token de ce qui est mesuré chez Claude
    cc = [(r[2], r[3:7]) for _, r in rows if r[1] in CLAUDE_TOOLS and r[8] != 'e']
    cc_tok = sum(sum(v) for _, v in cc)
    blended = sum(cost_of(m, *v) for m, v in cc) / cc_tok if cc_tok else 0

    s = {'year': year, 'total': 0, 'cost': 0.0, 'quality': Counter(), 'months': [[0, 0, 0] for _ in range(12)],
         'models': Counter(), 'tools': Counter(), 'hosts': Counter(), 'days': Counter(), 'cache': 0, 'output': 0,
         'model_cost': Counter(), 'est': Counter(), 'model_months': Counter()}
    q_idx = {'m': 0, 'r': 1, 'e': 2}
    for host, (day, tool, model, inp, cw, cr, out, msgs, q) in rows:
        t = inp + cw + cr + out
        c = t * blended if model == ESTIMATED_MODEL else cost_of(model, inp, cw, cr, out)
        s['total'] += t; s['cost'] += c; s['quality'][q] += t; s['cache'] += cr; s['output'] += out
        s['months'][int(day[5:7]) - 1][q_idx[q]] += t
        s['tools'][tool] += t; s['hosts'][host] += t; s['days'][day] += t
        if q == 'e':
            s['est'][day] += t
        if model != ESTIMATED_MODEL:
            s['models'][model] += t; s['model_cost'][model] += c
            s['model_months'][model, int(day[5:7]) - 1] += t
    hours, prompts, sessions = Counter(), Counter(), 0
    for f in files:
        hours.update({int(k): v for k, v in f['hours'].items()})
        prompts.update(f['prompts'])
        sessions += f['sessions']
    active = sorted(set(s['days']) | set(prompts))
    s.update(prompts=sum(prompts.values()), sessions=sessions, active=len(active), hours=hours,
             first=active[0] if active else None, streak=streak(active),
             record=max(s['days'].items(), key=lambda x: x[1]) if s['days'] else ('', 0))
    hsum = sum(hours.values()) or 1
    s['night'] = sum(hours[h] for h in range(0, 6)) / hsum
    s['peak'] = max(range(24), key=lambda h: hours[h]) if hours else None
    wk = Counter()
    for d, n in prompts.items():
        wk[date.fromisoformat(d).weekday() >= 5] += n
    s['weekend'] = wk[True] / (sum(wk.values()) or 1)
    s['sub'] = sum(v for k, v in s['tools'].items() if k.startswith('Sous-agents')) / (s['total'] or 1)
    s['persona'] = persona(s)
    return s


def streak(days):
    best = cur = 0
    prev = None
    for d in map(date.fromisoformat, days):
        cur = cur + 1 if prev and d - prev == timedelta(days=1) else 1
        best, prev = max(best, cur), d
    return best


def persona(s):
    if s['sub'] > 0.4:
        return ("Chef d'orchestre", "Plus de 40 % de tes tokens sont passés par des sous-agents. Tu ne codes plus, tu diriges.")
    if s['night'] > 0.15:
        return ('Night Shipper', 'Une bonne part de tes prompts part entre minuit et 6 h. Le merge se fait au clair de lune.')
    if s['weekend'] > 0.25:
        return ('Weekend Warrior', "Le samedi n'existe pas : un quart de tes prompts tombent le week-end.")
    if s['cache'] / (s['total'] or 1) > 0.9:
        return ('Cache Wizard', 'Plus de 90 % de tes tokens sont relus depuis le cache. Contexte long, facture courte.')
    return ('Marathonien', f"{s['streak']} jours d'affilée sans lâcher le clavier.")


# ---------------------------------------------------------------- rendu
MONTHS = 'janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.'.split()


def fmt(n):
    for unit, div in (('Md', 1e9), ('M', 1e6), ('k', 1e3)):
        if n >= div:
            return f'{n / div:.1f}'.replace('.', ',').replace(',0', '') + f' {unit}'
    return str(int(n))


def money(x):
    return f'{x:,.0f}'.replace(',', ' ') + ' $'


def pretty(model):
    """claude-opus-4-5-20251101 -> Claude Opus 4.5, gpt-5.6-terra -> GPT-5.6 Terra (comme prettyModel d'aiwrapped)."""
    out = []
    for p in model.split('/')[-1].split('[')[0].lower().split('-'):
        if p.isdigit() and len(p) == 8:
            continue  # date de version
        if p.replace('.', '').isdigit() and out and out[-1][-1].isdigit():
            out[-1] += '.' + p
        elif p in ('gpt', 'glm'):
            out.append(p.upper())
        elif p[:1].isdigit() and out and out[-1] in ('GPT', 'GLM'):
            out[-1] += '-' + p
        else:
            out.append(p[:1].upper() + p[1:])
    return ' '.join(out)


def payload(s):
    """Ce que le template affiche : des chiffres déjà calculés, aucun nom de projet ni prompt."""
    tot = s['total'] or 1
    return {
        'year': s['year'], 'total': s['total'], 'cost': round(s['cost']), 'output': s['output'],
        'novels': round(s['output'] / 120_000),  # ponytail: un roman ≈ 120 k tokens, ordre de grandeur
        'months': s['months'], 'quality': [s['quality'][q] for q in 'mre'],
        'days': {d: [t, round(s['est'][d] / t, 2) if t else 0] for d, t in sorted(s['days'].items())},
        'models': [[pretty(k), v] for k, v in s['models'].most_common(5)],
        'model_months': [[s['model_months'][k, m] for m in range(12)] for k, _ in s['models'].most_common(5)],
        'tools': s['tools'].most_common(8), 'hosts': s['hosts'].most_common(),
        'hours': [s['hours'].get(h, 0) for h in range(24)], 'peak': s['peak'],
        'prompts': s['prompts'], 'sessions': s['sessions'], 'active': s['active'], 'streak': s['streak'],
        'record': list(s['record']), 'night': s['night'], 'weekend': s['weekend'], 'cache': s['cache'] / tot,
        'persona': list(s['persona']), 'first': s['first'], 'generated': datetime.now().strftime('%d/%m/%Y à %H:%M'),
    }


def render(s):
    data = json.dumps(payload(s), ensure_ascii=False).replace('</', '<\\/')
    return (HERE / 'template.html').read_text(encoding='utf-8').replace('/*DATA*/null', data)


# ---------------------------------------------------------------- utilitaires
def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def slug(s):
    return ''.join(c if c.isalnum() else '-' for c in s.lower()).strip('-')


def write(path, data):
    path.parent.mkdir(exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    print(f'-> {path}', file=sys.stderr)


def cmd_build(a):
    paths = a.files or sorted(glob.glob(str(DATA / '*.json')))
    if not paths:
        sys.exit('Aucune donnée : lance d\'abord « python3 wrapped.py collect ».')
    s = compute(load_all(paths))
    out = Path(a.out)
    out.write_text(render(s), encoding='utf-8')
    print(f"{fmt(s['total'])} tokens, {money(s['cost'])}, {len(paths)} fichier(s) -> {out.resolve()}", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('collect', help='lit les agents de CETTE machine')
    c.add_argument('--host', help='nom de la machine (défaut : hostname)')
    i = sub.add_parser('import', help='export claude.ai, ChatGPT ou Takeout Gemini (.zip ou .json)')
    i.add_argument('files', nargs='+')
    b = sub.add_parser('build', help='génère le HTML à partir de data/*.json')
    b.add_argument('files', nargs='*')
    b.add_argument('--out', default=str(HERE / 'wrapped.html'))
    for p in (c, i, b):
        p.add_argument('--year', type=int, default=datetime.now().year)
    a = ap.parse_args()
    {'collect': cmd_collect, 'import': cmd_import, 'build': cmd_build}[a.cmd](a)


if __name__ == '__main__':
    main()
