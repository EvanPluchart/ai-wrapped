"""python3 -m unittest test_wrapped : fusion multi-machines, reconstitution, estimation, imports de chats."""
import json, tempfile, unittest, zipfile
from pathlib import Path

import wrapped as w


def machine(host, rows, prompts, gen='2026-12-01T00:00:00+00:00'):
    return {'kind': 'machine', 'host': host, 'year': 2026, 'generated': gen, 'rows': rows,
            'prompts': prompts, 'hours': {'10': sum(prompts.values())}, 'sessions': 1}


class T(unittest.TestCase):
    def test_merge_estimate_and_dedupe(self):
        a = machine('pc1', [['2026-01-05', 'Claude Code', 'claude-opus-4-6', 10, 0, 80, 10, 1, 'm']],
                    {'2026-01-05': 2, '2026-06-01': 3})
        old = machine('pc2', [['2026-02-01', 'Codex', 'gpt-5.5', 999, 0, 0, 0, 1, 'm']], {}, '2026-01-01T00:00:00+00:00')
        new = machine('pc2', [['2026-02-01', 'Codex', 'gpt-5.5', 50, 0, 0, 50, 1, 'm']], {})
        s = w.compute(w.load_all_dicts([a, old, new]), today='2026-12-04')
        # 100 tokens mesurés pour 2 prompts -> 50/prompt ; 3 prompts le 1er juin sans logs -> 150 estimés
        self.assertEqual(s['quality']['e'], 150)
        self.assertEqual(s['total'], 100 + 100 + 150)  # pc2 : seule la collecte la plus récente compte
        self.assertEqual(s['hosts']['pc2'], 100)
        self.assertNotIn(w.ESTIMATED_MODEL, s['models'])
        self.assertGreater(s['cost'], 0)

    def test_chatgpt_export_zip(self):
        conv = [{'default_model_slug': 'gpt-5', 'mapping': {
            '1': {'message': {'author': {'role': 'user'}, 'create_time': 1767780000, 'content': {'parts': ['x' * 40]}}},
            '2': {'message': {'author': {'role': 'assistant'}, 'create_time': 1767780010,
                              'content': {'parts': ['y' * 400]}, 'metadata': {'model_slug': 'gpt-5.5'}}},
            '3': {'message': {'author': {'role': 'system'}, 'create_time': 1767780000, 'content': {'parts': ['z']}}}}}]
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / 'export.zip'
            with zipfile.ZipFile(z, 'w') as f:
                f.writestr('conversations.json', json.dumps(conv))
            names = [(n, w.sniff(n, data).__name__) for n, data in w.load_export(str(z))]
        self.assertEqual(names, [('conversations.json', 'chatgpt')])
        seen = []
        w.chatgpt(conv, lambda *a: seen.append(a))
        self.assertEqual([(m, u, n) for _, m, _, u, n in seen], [('gpt-5', True, 40), ('gpt-5.5', False, 400)])

    def test_recollect_never_loses_purged_days(self):
        first = [['2026-11-02', 'Claude Code', 'm', 1, 0, 9, 1, 1, 'm']]
        later = [['2026-12-03', 'Claude Code', 'm', 1, 0, 1, 1, 1, 'm'], ['2026-11-02', 'Claude Code', 'm', 0, 0, 3, 0, 1, 'r']]
        self.assertEqual(sorted(map(tuple, w.keep_best(first, later))),
                         [('2026-11-02', 'Claude Code', 'm', 1, 0, 9, 1, 1, 'm'), ('2026-12-03', 'Claude Code', 'm', 1, 0, 1, 1, 1, 'm')])

    def test_omp_sessions(self):
        u = lambda i, o, cr, cw: {'input': i, 'output': o, 'cacheRead': cr, 'cacheWrite': cw}
        main = [{'type': 'session', 'timestamp': '2026-03-02T09:00:00Z'},
                {'type': 'message', 'id': 'a', 'timestamp': '2026-03-02T09:00:01Z', 'message': {'role': 'user', 'content': 'x'}},
                {'type': 'message', 'id': 'b', 'timestamp': '2026-03-02T09:00:05Z',
                 'message': {'role': 'assistant', 'model': 'claude-opus-5-5', 'usage': u(1, 2, 3, 4)}},
                {'type': 'model_usage', 'id': 'c', 'timestamp': '2026-03-02T09:00:06Z', 'model': 'claude-haiku-5-5', 'usage': u(10, 1, 0, 0)}]
        sub = [{'type': 'message', 'id': 'b', 'timestamp': '2026-03-02T09:01:00Z',
                'message': {'role': 'assistant', 'model': 'claude-sonnet-5-5', 'usage': u(5, 5, 0, 0)}},
               {'type': 'message', 'id': 'u', 'timestamp': '2026-03-02T09:01:00Z', 'message': {'role': 'user', 'content': 'y'}}]
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / '.omp' / 'agent' / 'sessions' / '-proj'
            (proj / 's1').mkdir(parents=True)
            (proj / 's1.jsonl').write_text('\n'.join(map(json.dumps, main)))
            (proj / 's1' / 'Task.jsonl').write_text('\n'.join(map(json.dumps, sub)))
            home, w.up.HOME = w.up.HOME, Path(d)
            try:
                agg = w.RowAgg(2026)
                self.assertEqual(w.up.pi_agents(agg), 2)
                prompts, _, sessions = w.pi_activity(2026)
            finally:
                w.up.HOME = home
        self.assertEqual({k: v[:4] for k, v in agg.rows.items()}, {
            ('2026-03-02', 'omp', 'claude-opus-5-5'): [1, 4, 3, 2],
            ('2026-03-02', 'omp', 'claude-haiku-5-5'): [10, 0, 0, 1],
            ('2026-03-02', 'Sous-agents omp', 'claude-sonnet-5-5'): [5, 0, 0, 5]})
        self.assertEqual((dict(prompts), sessions), ({'2026-03-02': 1}, 1))  # prompts des sous-agents ignorés

    def test_pretty(self):
        self.assertEqual(w.pretty('claude-opus-4-5-20251101'), 'Claude Opus 4.5')
        self.assertEqual(w.pretty('gpt-5.6-terra'), 'GPT-5.6 Terra')

    def test_price_lookup(self):
        self.assertEqual(w.price_of('claude-opus-4-5-20251101'), w.PRICES['claude-opus-4-5'])
        self.assertEqual(w.price_of('claude-opus-4-7[1m]'), w.PRICES['claude-opus-4-7'])


if __name__ == '__main__':
    unittest.main()
