"""Technological reserve tests. No network or private input."""
import copy
import unittest

from production import solve
from test_production import fixture, add


class ReserveTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture(2, 2)
        self.data['rows'][0].update(per=3, reserve=25)
        self.data['rows'][1].update(per=1, reserve=7)
        self.tape = {'enabled': True, 'default': 13, 'percent': 1.5, 'overrides': {'p1': 0}}

    def test_disabled_preserves_bom(self):
        original = solve(self.data, {'boards': 10})
        off = solve(self.data, {'boards': 10, 'tape': dict(self.tape, enabled=False)})
        self.assertEqual(original, off)
        self.assertEqual([(x['base'], x['reserve'], x['gross']) for x in off['lines']],
                         [(30, 25, 55), (10, 7, 17)])

    def test_fixed_replaces_existing_and_stock_is_next(self):
        before = copy.deepcopy(self.data)
        p = solve(self.data, {'boards': 50, 'tape': self.tape, 'stock': {'P0': 151, 'P1': 100}})
        a, b = p['lines']
        self.assertEqual((a['base'], a['reserve_fixed'], a['reserve_pct'], a['reserve']),
                         (150, 13, 3, 16))
        self.assertEqual((a['gross'], a['used'], a['need']), (166, 151, 15))
        self.assertEqual((b['reserve_fixed'], b['reserve_pct'], b['used'], b['need']), (0, 1, 51, 0))
        self.assertEqual(b['status'], 'stock')
        self.assertEqual(self.data, before)

    def test_exact_decimal_and_round_up(self):
        for boards, percent, units in [(1000, 0.1, 1), (1001, 0.1, 2), (10000, 1.15, 115),
                                       (1, 0.01, 1), (50, 0, 0), (50, 100, 50)]:
            p = solve(self.data, {'boards': boards, 'tape': dict(self.tape, percent=percent)})
            self.assertEqual(p['lines'][1]['reserve_pct'], units)

    def test_conflict_retains_original(self):
        self.data['rows'][0]['issues'] = 'Конфликт'
        p = solve(self.data, {'boards': 10, 'tape': self.tape, 'stock': {'P0': 80}})
        a = p['lines'][0]
        self.assertEqual((a['reserve'], a['gross'], a['used'], a['covered']), (25, 55, 0, False))

    def test_split_not_multiplied(self):
        d = fixture(1, 2)
        add(d, 0, 0, 1, high=7)
        add(d, 0, 1, 2, high=6)
        settings = {'boards': 10, 'split': True, 'extra': 0,
                    'tape': {'enabled': True, 'default': 2, 'percent': 10}}
        p = solve(d, settings)
        a = p['lines'][0]
        self.assertEqual((p['split_count'], a['need'], a['buy'], a['extra'], a['cost']), (1, 13, 13, 0, 19))

    def test_allowed_substitute_uses_bom_key(self):
        d = fixture(1, 1)
        add(d, 0, 0, 1, part='ALT1')
        p = solve(d, {'boards': 10, 'approved': ['ALT1'],
                      'tape': {'enabled': True, 'default': 5, 'overrides': {'P0': 3}}})
        a = p['lines'][0]
        self.assertEqual((a['part'], a['buy'], a['reserve']), ('ALT1', 13, 3))

    def test_bad_settings(self):
        for invalid in [None, [], {'enabled': 1}, {'default': -1}, {'default': 2.5},
                        {'percent': -1}, {'percent': 100.01}, {'percent': float('nan')},
                        {'percent': True}, {'percent': '0.5'}, {'overrides': []},
                        {'overrides': {'not_in_bom': 1}}, {'overrides': {'P0': 1, 'p0': 2}},
                        {'overrides': {'P0': False}}, {'overrides': {'P1': -1}}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                solve(self.data, {'tape': invalid})


if __name__ == '__main__':
    unittest.main()
