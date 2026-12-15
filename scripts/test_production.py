"""Offline tests, including a small exhaustive reference independent of SciPy."""
import itertools
import json
import random
import unittest

from production import solve


def fixture(n=2, shops=2):
    return dict(rows=[dict(mpn=f'P{i}', per=1, reserve=0, issues='') for i in range(n)],
                vendors=[f'S{j}' for j in range(shops)], minima=[0]*shops,
                prices=[], boards=1, transit=5, alts=[])


def add(d, i, j, price, part=None, prep=0, low=1, high=100, step=1):
    mpn = d['rows'][i]['mpn']
    if part and part != mpn:
        d['alts'].append([mpn, part, 'Нет', 'test', '', i])
    d['prices'].append([mpn, part or mpn, d['vendors'][j], 'Test', high, low, high, step,
                        price, '', prep, '', j, len(d['alts'])+6 if part else 0, i])


class ProductionTests(unittest.TestCase):
    def test_move_a_line_to_satisfy_minimum(self):
        d = fixture()
        d['minima'] = [0, 100]
        add(d, 0, 0, 20)
        add(d, 0, 1, 40)
        add(d, 1, 1, 60)
        add(d, 1, 0, 160)
        plan = solve(d)
        self.assertEqual((plan['covered'], plan['parts']), (2, 100))
        self.assertEqual([x['vendor'] for x in plan['lines']], ['S1', 'S1'])
        self.assertIsNone(plan['total'])
        self.assertIsNone(plan['shipping'])

    def test_retain_higher_cost_tier_for_minimum(self):
        d = fixture(1, 1)
        d['minima'] = [20]
        add(d, 0, 0, 15, high=1)
        add(d, 0, 0, 11, low=2)
        p = solve(d)
        self.assertEqual(p['parts'], 22)
        self.assertEqual(p['lines'][0]['buy'], 2)
        self.assertTrue(any('вдвое' in w for w in p['warnings']))
        self.assertEqual(solve(d, {'extra': 99})['covered'], 0)

    def test_shipping_can_consolidate_and_zero_is_a_tariff(self):
        d = fixture()
        add(d, 0, 0, 4)
        add(d, 1, 1, 6)
        add(d, 1, 0, 7)
        plan = solve(d, {'vendors': [{'cdek': 10, 'dellin': 3}, {'cdek': 4}]})
        self.assertEqual((plan['parts'], plan['shipping'], plan['total']), (11, 3, 14))
        self.assertEqual(plan['vendor_totals'][0]['carrier'], 'Деловые линии')
        self.assertEqual(solve(d, {'vendors': [{'cdek': 0}, {'enabled': False}]})['total'], 11)
        self.assertEqual(solve(d, {'vendors': [{'cdek': 10}, {}]})['parts'], 10)

    def test_stock_reserve_and_conflict(self):
        d = fixture(3)
        d['rows'][0].update(per=3, reserve=2)
        d['rows'][2].update(issues='Несовпадение')
        for i in range(3):
            add(d, i, 0, 2, step=5)
        p = solve(d, {'boards': 10, 'stock': {'P0': 6, 'P1': 40, 'P2': 40}})
        a, b, c = p['lines']
        self.assertEqual((a['gross'], a['need'], a['buy'], a['cost']), (32, 26, 30, 60))
        self.assertEqual((b['used'], b['status'], b['buy']), (10, 'stock', 0))
        self.assertEqual((c['used'], c['status'], c['buy']), (0, 'yellow', 0))
        self.assertEqual(p['covered'], 2)
        self.assertFalse(c['covered'])
        json.dumps(p, allow_nan=False)

    def test_approval_and_deadline(self):
        d = fixture(1)
        add(d, 0, 0, 6, prep=None)
        add(d, 0, 1, 1, 'R', prep=2)
        self.assertEqual(solve(d)['parts'], 6)
        self.assertEqual(solve(d, {'deadline': 7})['covered'], 0)
        self.assertEqual(solve(d, {'deadline': 6, 'approved': ['R']})['covered'], 0)
        p = solve(d, {'deadline': 7, 'approved': ['R']})
        self.assertEqual((p['parts'], p['lines'][0]['days']), (1, 7))
        self.assertEqual(p['lines'][0]['status'], 'yellow')
        d['alts'].append(['P1', 'R', 'Нет', '', '', 1])
        with self.assertRaises(ValueError):
            solve(d, {'approved': ['R']})

    def test_tiers_and_half_kopeck(self):
        d = fixture(1)
        add(d, 0, 0, 3, high=9)
        add(d, 0, 0, 2.0005, low=10, step=2)
        p = solve(d, {'boards': 9})
        self.assertEqual(p['parts'], 20.01)
        self.assertEqual(p['lines'][0]['buy'], 10)
        self.assertEqual(solve(d, {'boards': 9, 'extra': 11})['parts'], 27)
        self.assertEqual(solve(d, {'boards': 101})['covered'], 0)

    def test_validation(self):
        d = fixture()
        for settings in [{'boards': False}, {'boards': 1.5}, {'boards': 0}, {'extra': -1},
                         {'stock': {'P1': -1}}, {'stock': {'P3': 1}}, {'deadline': False},
                         {'approved': ['UNLISTED']}, {'vendors': [{'days': -3}, {}]},
                         {'vendors': [{'cdek': float('nan')}, {}]}, {'vendors': []},
                         {'vendors': [{'minimum': 0.001}, {}]}]:
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                solve(d, settings)

    def test_exhaustive_reference(self):
        rng = random.Random(437)
        for trial in range(30):
            d = fixture(4, 3)
            d['minima'] = [rng.randrange(12) for _ in range(3)]
            fees = [rng.randrange(5) for _ in range(3)]
            choices = []
            for i in range(4):
                row = [(None, 0)]
                for j in range(3):
                    if rng.random() < 0.65:
                        price = rng.randint(1, 8)
                        add(d, i, j, price)
                        row.append((j, price))
                choices.append(row)
            answer = (0, 0)
            for combo in itertools.product(*choices):
                totals = [sum(p for s, p in combo if s == j) for j in range(3)]
                if any(0 < v < d['minima'][j] for j, v in enumerate(totals)):
                    continue
                score = (-sum(s is not None for s, _ in combo),
                         sum(v+fees[j] for j, v in enumerate(totals) if v))
                answer = min(answer, score)
            p = solve(d, {'vendors': [{'cdek': fee} for fee in fees]})
            self.assertTrue(p['optimal'])
            self.assertEqual((-p['covered'], p['total']), answer, trial)


if __name__ == '__main__':
    unittest.main()
