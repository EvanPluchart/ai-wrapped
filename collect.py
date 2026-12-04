#!/usr/bin/env python3
"""AI Wrapped : collecteur local.

Lit les logs des agents IA installés sur cette machine et écrit ai-wrapped.json :
uniquement des compteurs (tokens par modèle, par jour, par heure). Aucun prompt,
aucun code, aucun chemin de projet ne sort de la machine.

Usage : python3 collect.py [--year 2026] [--out ai-wrapped.json]
        (Windows : python collect.py)
Fonctionne sur macOS, Linux et Windows, Python 3.9+, sans dépendance.
"""
import argparse, glob, json, locale, os, re, sqlite3, subprocess, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()


def _lang():
    # langue du système : LANG / LC_* sous Unix, locale Windows (« French_France ») sinon
    for k in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
        if os.environ.get(k):
            return os.environ[k]
    try:
        return locale.getlocale()[0] or ''
    except ValueError:
        return ''


FR = _lang().lower().startswith('fr')


def t(fr, en):
    return fr if FR else en


class Agg:
    """Accumule les compteurs, avec dédoublonnage par id de réponse."""

    def __init__(self, year):
        self.year = year
        self.seen = set()
        self.models = defaultdict(lambda: [0, 0, 0, 0])  # input, cache_write, cache_read, output
        self.tools = defaultdict(lambda: {'tokens': 0, 'sessions': set()})
        self.days = Counter()
        self.hours = Counter()
        self.responses = 0

    def add(self, tool, session, model, ts, inp=0, cw=0, cr=0, out=0, key=None, count=1):
        if key:
            if key in self.seen:
                return
            self.seen.add(key)
        if ts is None or ts.year != self.year:
            return
        inp, cw, cr, out = (max(int(v or 0), 0) for v in (inp, cw, cr, out))
        total = inp + cw + cr + out
        if total == 0:
            return
        m = self.models[model or 'inconnu']
        m[0] += inp; m[1] += cw; m[2] += cr; m[3] += out
        t = self.tools[tool]
        t['tokens'] += total
        t['sessions'].add(session)
        local = ts.astimezone()  # fuseau de la machine
        self.days[local.strftime('%Y-%m-%d')] += total
        self.hours[local.hour] += count
        self.responses += count

    def dump(self):
        return {
            'version': 1,
            'year': self.year,
            'generated': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'responses': self.responses,
            'tools': {k: {'tokens': v['tokens'], 'sessions': len(v['sessions'])}
                      for k, v in self.tools.items()},
            'models': {k: dict(zip(('input', 'cache_write', 'cache_read', 'output'), v))
                       for k, v in self.models.items()},
            'days': dict(sorted(self.days.items())),
            'hours': {str(h): n for h, n in sorted(self.hours.items())},
        }


def parse_ts(v):
    if v is None:
        return None
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc)
        return datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    except (ValueError, OSError):
        return None


def open_ro(db_path):
    """Ouvre une base SQLite en lecture seule (URI valide aussi pour C:\\... et les espaces)."""
    return sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)


def read_lines(path):
    """Lit un .jsonl, ou un .jsonl.zst (zstd de Python 3.14, sinon binaire zstd)."""
    if path.endswith('.zst'):
        try:
            from compression import zstd  # Python 3.14+
            with zstd.open(path, 'rb') as f:
                return f.read().splitlines()
        except ImportError:
            pass
        try:
            import zstandard  # module pip, courant sous Windows où le binaire zstd est rare
            with open(path, 'rb') as f:
                return zstandard.ZstdDecompressor().stream_reader(f).read().splitlines()
        except ImportError:
            pass
        try:
            return subprocess.run(['zstd', '-dc', path], capture_output=True, check=True).stdout.splitlines()
        except (OSError, subprocess.CalledProcessError):
            return []
    with open(path, 'rb') as f:
        return f.read().splitlines()


# ---------- Claude Code ----------
def claude_code(agg):
    roots = [HOME / '.claude' / 'projects', HOME / '.config' / 'claude' / 'projects']
    # ajout ai-wrapped : sessions Cowork / mode agent de l'app Claude desktop (même format jsonl)
    roots.append(HOME / 'Library' / 'Application Support' / 'Claude' / 'local-agent-mode-sessions')
    if os.environ.get('CLAUDE_CONFIG_DIR'):
        roots.append(Path(os.environ['CLAUDE_CONFIG_DIR']) / 'projects')
    n = 0
    for root in roots:
        for path in glob.glob(str(root / '**' / '*.jsonl'), recursive=True):
            n += 1
            sub = '/subagents/' in path.replace('\\', '/')
            tool = 'Sous-agents Claude' if sub else 'Claude Code'
            for line in read_lines(path):
                if b'"usage"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                m = d.get('message')
                if not isinstance(m, dict) or not isinstance(m.get('usage'), dict) or m.get('model') == '<synthetic>':
                    continue
                u = m['usage']
                agg.add(tool, path if sub else d.get('sessionId'), m.get('model'), parse_ts(d.get('timestamp')),
                        u.get('input_tokens'), u.get('cache_creation_input_tokens'),
                        u.get('cache_read_input_tokens'), u.get('output_tokens'),
                        key='c:%s|%s' % (m.get('id'), d.get('requestId')))
    return n


# ---------- Codex ----------
def codex(agg):
    base = Path(os.environ.get('CODEX_HOME', HOME / '.codex'))
    files = glob.glob(str(base / 'sessions' / '**' / '*.jsonl*'), recursive=True) + \
        glob.glob(str(base / 'archived_sessions' / '*.jsonl*'))
    for path in files:
        tool, model, sid, threads, found, prev = 'Codex', None, path, {}, False, None
        lines = read_lines(path)
        for line in lines:
            head = line[:220]
            if b'token_usage_record' in head:
                try:
                    d = json.loads(line); p = d['payload']
                except (ValueError, KeyError):
                    continue
                found = True
                u = p.get('usage') or {}
                inp, cr, cw = u.get('input_tokens') or 0, u.get('cached_input_tokens') or 0, u.get('cache_write_input_tokens') or 0
                # convention OpenAI : input_tokens inclut déjà le cache
                agg.add(tool, sid, threads.get(p.get('thread_id'), model), parse_ts(d.get('timestamp')),
                        inp - cr - cw, cw, cr, u.get('output_tokens'), key='x:' + str(p.get('response_id') or id(p)))
            elif b'session_meta' in head or b'thread_settings_applied' in line or b'"turn_context"' in head:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                p = d.get('payload') or {}
                if d.get('type') == 'session_meta':
                    sid = p.get('id') or sid
                    meta = json.dumps(p.get('source')) + str(p.get('thread_source'))
                    tool = 'Codex review' if 'review' in meta else 'Sous-agents Codex' if 'subagent' in meta else 'Codex'
                elif p.get('type') == 'thread_settings_applied':
                    model = (p.get('thread_settings') or {}).get('model') or model
                    threads[p.get('thread_id')] = model
                elif d.get('type') == 'turn_context':
                    model = p.get('model') or model
        if not found:
            # anciens rollouts : seulement des token_count cumulés, on prend les deltas
            for line in lines:
                if b'"token_count"' not in line or b'total_token_usage' not in line:
                    continue
                try:
                    d = json.loads(line)
                    t = d['payload']['info']['total_token_usage']
                except (ValueError, KeyError, TypeError):
                    continue
                cur = (t.get('input_tokens') or 0, t.get('cached_input_tokens') or 0, t.get('output_tokens') or 0)
                if cur == prev:
                    continue
                pi, pc, po = prev or (0, 0, 0)
                prev = cur
                di, dc, do = cur[0] - pi, cur[1] - pc, cur[2] - po
                if min(di, dc, do) >= 0:
                    agg.add(tool, sid, model, parse_ts(d.get('timestamp')), di - dc, 0, dc, do)
    return len(files)


# ---------- Hermes ----------
def hermes(agg):
    db_path = Path(os.environ.get('HERMES_HOME', HOME / '.hermes')) / 'state.db'
    if not db_path.exists():
        return 0
    db = open_ro(db_path)
    rows = db.execute('select id, model, started_at, message_count, input_tokens, output_tokens, '
                      'cache_read_tokens, cache_write_tokens from sessions').fetchall()
    per_model = defaultdict(list)
    try:
        for sid, model, i, o, cr, cw in db.execute(
                'select session_id, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens '
                'from session_model_usage'):
            per_model[sid].append((model, i, o, cr, cw))
    except sqlite3.OperationalError:
        pass
    for sid, model, started, msgs, i, o, cr, cw in rows:
        ts = parse_ts(started)
        # détail par modèle si dispo, sinon le total de la session
        for j, (m, mi, mo, mcr, mcw) in enumerate(per_model.get(sid) or [(model, i, o, cr, cw)]):
            agg.add('Hermes', sid, m, ts, mi, mcw, mcr, mo, count=(msgs or 1) if j == 0 else 0)
    return len(rows)


# ---------- Gemini CLI ----------
def gemini(agg, folder='.gemini', tool='Gemini CLI'):
    files = glob.glob(str(HOME / folder / 'tmp' / '*' / 'chats' / '*.json'))
    for path in files:
        try:
            d = json.load(open(path, encoding='utf-8'))
        except (ValueError, OSError):
            continue
        for msg in d.get('messages', []) if isinstance(d, dict) else []:
            t = msg.get('tokens') if isinstance(msg, dict) else None
            if not isinstance(t, dict):
                continue
            cached = t.get('cached') or 0
            agg.add(tool, d.get('sessionId') or path, msg.get('model'), parse_ts(msg.get('timestamp')),
                    (t.get('input') or 0) - cached, 0, cached, (t.get('output') or 0) + (t.get('thoughts') or 0),
                    key='%s:%s|%s' % (folder, d.get('sessionId'), msg.get('id')))
    return len(files)


# ---------- Qwen Code (fork de Gemini CLI, même format) ----------
def qwen(agg):
    return gemini(agg, '.qwen', 'Qwen Code')


# ---------- Antigravity (app, IDE et CLI) ----------
# Chaque conversation est une base SQLite ; la table gen_metadata a une ligne par réponse du modèle,
# encodée en protobuf (format non documenté, hérité de Windsurf). Seuls ces champs sont lus :
#   1.19 modèle, 1.9.4.1 horodatage (secondes), 1.4 usage : 2 entrée, 3 sortie (raisonnement compris),
#   4 écriture cache, 5 lecture cache, 11 id de réponse. Aucun texte de conversation n'est décodé.
def pb(buf):
    """Champs de premier niveau d'un message protobuf : [(numéro, entier ou octets)]."""
    out, i = [], 0
    while i < len(buf):
        key, i = _varint(buf, i)
        wt = key & 7
        if wt == 0:
            v, i = _varint(buf, i)
        elif wt == 2:
            n, i = _varint(buf, i)
            v, i = buf[i:i + n], i + n
        elif wt in (1, 5):
            v, i = None, i + (8 if wt == 1 else 4)
        else:
            raise ValueError('protobuf inattendu')
        out.append((key >> 3, v))
    return out


def _varint(buf, i):
    r = s = 0
    while True:
        b = buf[i]
        i += 1
        r |= (b & 0x7f) << s
        s += 7
        if b < 0x80:
            return r, i


def _pb_get(buf, *path):
    """Suit un chemin de champs (1, 4, 2...) ; None si absent."""
    for f in path:
        if not isinstance(buf, bytes):
            return None
        buf = next((v for n, v in pb(buf) if n == f), None)
    return buf


def antigravity(agg):
    files = glob.glob(str(HOME / '.gemini' / 'antigravity*' / 'conversations' / '*.db'))
    for path in files:
        sid = Path(path).stem
        try:
            # immutable : la base peut être ouverte par Antigravity (mode WAL), on lit l'instantané sur disque
            db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
            rows = db.execute('select idx, data from gen_metadata order by idx').fetchall()
            steps = sorted(v for (m,) in db.execute('select metadata from steps where metadata is not null')
                           for v in [_pb_get(m, 1, 1)] if isinstance(v, int))
            db.close()
        except sqlite3.Error:
            continue
        for k, (idx, data) in enumerate(rows):
            try:
                gen = _pb_get(data, 1)
                usage = dict(pb(_pb_get(gen, 4) or b''))
                sec = _pb_get(gen, 9, 4, 1)
            except (ValueError, IndexError):
                continue
            # shortcut: les versions récentes ne datent plus chaque réponse ; on les répartit sur les
            # étapes datées de la conversation (quelques minutes). À revoir si un champ daté réapparaît.
            if not isinstance(sec, int) and steps:
                sec = steps[round(k * (len(steps) - 1) / max(len(rows) - 1, 1))]
            model = _pb_get(gen, 19)
            model = re.sub(r'-(a|n|low|medium|high|default)$', '', model.decode('utf-8', 'replace')) if model else None
            rid = usage.get(11)
            num = lambda f: usage.get(f) if isinstance(usage.get(f), int) else 0
            agg.add('Antigravity', sid, model, parse_ts(sec), num(2), num(4), num(5), num(3),
                    key='ag:%s' % (rid.hex() if isinstance(rid, bytes) else '%s:%s' % (sid, idx)))
    return len(files)


# ---------- OpenCode ----------
def opencode(agg):
    base = Path(os.environ.get('XDG_DATA_HOME') or HOME / '.local' / 'share') / 'opencode'
    msgs = []
    for path in glob.glob(str(base / 'storage' / 'message' / '*' / '*.json')):
        try:
            msgs.append(json.load(open(path, encoding='utf-8')))
        except (ValueError, OSError):
            pass
    db_path = base / 'opencode.db'
    if db_path.exists():  # versions récentes : messages dans SQLite
        try:
            db = open_ro(db_path)
            msgs += [json.loads(r[0]) for r in db.execute('select data from message')]
        except (sqlite3.Error, ValueError):
            pass
    for m in msgs:
        t = m.get('tokens') if isinstance(m, dict) and m.get('role') == 'assistant' else None
        if not isinstance(t, dict):
            continue
        c = t.get('cache') or {}
        agg.add('OpenCode', m.get('sessionID'), m.get('modelID'), parse_ts((m.get('time') or {}).get('created')),
                t.get('input'), c.get('write'), c.get('read'), (t.get('output') or 0) + (t.get('reasoning') or 0),
                key='o:' + str(m.get('id')))
    return len(msgs)


# ---------- Cline / Roo Code / Kilo Code (extensions VS Code) ----------
def vscode_agents(agg):
    if sys.platform == 'darwin':
        bases = [HOME / 'Library' / 'Application Support']
    elif os.name == 'nt':
        bases = [Path(os.environ.get('APPDATA', HOME))]
    else:
        bases = [Path(os.environ.get('XDG_CONFIG_HOME') or HOME / '.config')]
    exts = {'saoudrizwan.claude-dev': 'Cline', 'rooveterinaryinc.roo-cline': 'Roo Code', 'kilocode.kilo-code': 'Kilo Code'}
    n = 0
    for base in bases:
        for editor in ('Code', 'Code - Insiders', 'Cursor', 'Windsurf', 'VSCodium'):
            for ext, name in exts.items():
                for path in glob.glob(str(base / editor / 'User' / 'globalStorage' / ext / 'tasks' / '*' / 'ui_messages.json')):
                    n += 1
                    try:
                        items = json.load(open(path, encoding='utf-8'))
                    except (ValueError, OSError):
                        continue
                    for it in items:
                        if not isinstance(it, dict) or it.get('say') != 'api_req_started':
                            continue
                        try:
                            r = json.loads(it.get('text') or '{}')
                        except ValueError:
                            continue
                        agg.add(name, path, r.get('modelId') or 'inconnu', parse_ts(it.get('ts')),
                                r.get('tokensIn'), r.get('cacheWrites'), r.get('cacheReads'), r.get('tokensOut'),
                                key='v:%s|%s' % (path, it.get('ts')))
    return n


# ---------- omp (oh-my-pi) et pi : ajout ai-wrapped ----------
# Sessions jsonl. Réponses : {"type":"message","message":{"role":"assistant","model","usage":{input,output,cacheRead,cacheWrite}}}.
# Appels annexes (titres, résumés...) : {"type":"model_usage","model","usage":{...}}.
# Les sessions des sous-agents sont dans un dossier <session>/ à côté du .jsonl parent.
def pi_roots():
    roots = [(HOME / '.omp' / 'agent' / 'sessions', 'omp'), (HOME / '.pi' / 'agent' / 'sessions', 'pi')]
    if os.environ.get('PI_CODING_AGENT_DIR'):
        roots.append((Path(os.environ['PI_CODING_AGENT_DIR']) / 'sessions', 'pi'))
    for root, name in roots:
        for path in glob.glob(str(root / '**' / '*.jsonl'), recursive=True):
            yield path, name, len(Path(path).relative_to(root).parts) > 2


def pi_agents(agg):
    n = 0
    for path, name, sub in pi_roots():
        n += 1
        tool = 'Sous-agents ' + name if sub else name
        for line in read_lines(path):
            if b'"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get('message') if d.get('type') == 'message' else d if d.get('type') == 'model_usage' else None
            if not isinstance(m, dict) or not isinstance(m.get('usage'), dict):
                continue
            u = m['usage']
            agg.add(tool, path, m.get('model'), parse_ts(d.get('timestamp')),
                    u.get('input'), u.get('cacheWrite'), u.get('cacheRead'), u.get('output'),
                    key='p:%s|%s' % (path, d.get('id')))
    return n


PROVIDERS = [('Claude Code', claude_code), ('Codex', codex), ('Hermes', hermes), ('Gemini CLI', gemini), ('Antigravity', antigravity), ('Qwen Code', qwen),
             ('OpenCode', opencode), ('Cline / Roo / Kilo', vscode_agents), ('omp / pi', pi_agents)]


def main():
    ap = argparse.ArgumentParser(description='AI Wrapped : collecteur local')
    ap.add_argument('--year', type=int, default=datetime.now().year)
    ap.add_argument('--out', default='ai-wrapped.json')
    a = ap.parse_args()
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(errors='replace')  # consoles Windows sans UTF-8
    agg = Agg(a.year)
    for name, fn in PROVIDERS:
        try:
            n = fn(agg)
            print(f'  {name:20} {n:>6} ' + t('fichiers lus', 'files read') if n else f'  {name:20} ' + t('non trouvé', 'not found'), file=sys.stderr)
        except Exception as e:  # un provider cassé ne bloque pas les autres
            print(f'  {name:20} ' + t('erreur', 'error') + f' : {e}', file=sys.stderr)
    data = agg.dump()
    total = sum(t['tokens'] for t in data['tools'].values())
    with open(a.out, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    out = os.path.abspath(a.out)
    print(t(f'\n{total:,} tokens en {a.year}. Fichier écrit : {out}'.replace(',', ' '),
            f'\n{total:,} tokens in {a.year}. File written: {out}'), file=sys.stderr)
    print(t('Dépose-le sur le site pour générer ton Wrapped.', 'Drop it on the site to make your Wrapped.'), file=sys.stderr)


if __name__ == '__main__':
    main()
