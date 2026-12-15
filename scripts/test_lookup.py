"""Offline regression tests. Run with py -3 -B scripts/test_lookup.py."""
import unittest
from copy import deepcopy
from itertools import product
from random import Random

import lookup as l

R='Чип-резистор 0603 1кОм ±1% 0.1Вт'
A='electronshik'
B='platan'

def card(m,price,brand='Maker',days='2 дн.',qty=1):
    return dict(part=m,brand=brand,url='https://example.invalid/'+m,offers=[
        dict(stock=100,order_qty=qty,total_rub=str(price),unit_rub=str(price/qty),dispatch=days)])

def row(m,price,alt=None,cost=0,v=A):
    r=dict(mpn=m,requested=1,original_description=R,analog_quotes=[])
    r[A]=dict(cards=[card(m,price)])
    if alt:
        r['analog_quotes'].append(dict(mpn=alt,origin='BOM',description=R,url='',
            quote={'mpn':alt,'requested':1,v:dict(cards=[card(alt,cost)])}))
    return r

class TestPurchasing(unittest.TestCase):
    def test_platan_decimal_comma(self):
        from unittest.mock import patch
        code='AX 2,5/ 3-7,50'
        page=f'<table><tr><td class="w-35"><a class="link" href="/p">{code}, terminal</a></td><td></td><td>Под заказ</td></tr></table>'
        with patch.object(l,'client',return_value=lambda url:(page,)):
            self.assertEqual(l.platan(code,1,1)['cards'][0]['part'],code)
            self.assertEqual(l.platan('AX 2',1,1)['cards'],[])

    def test_exact_model_before_description(self):
        code='AX 2,5/ 3-7,50'
        self.assertEqual(l.product_heading(code+', terminal',code),'terminal')
        self.assertEqual(l.product_heading(code,code),'')
        self.assertIsNone(l.product_heading(code,'AX 2'))
        self.assertIsNone(l.product_heading(code+'B',code))

    def test_minimum_and_shipping(self):
        rows=[row('A1',80,'A2',40,B),row('B1',90,'B2',60,B)]
        def scenario(fee):
            return l.evaluate(rows,{A:[(0,'СДЭК')],B:[(fee,'СДЭК')]},{A:0,B:100},None)['joint']
        self.assertEqual(scenario(2000)['delta_rub'],'50.00')
        self.assertEqual(scenario(8000)['swaps'],0)
        self.assertEqual(l.evaluate(rows,{}, {A:0,B:100},None,swaps=1)['joint']['swaps'],0)
        self.assertFalse(l.evaluate(rows,{}, {A:0,B:100},None)['joint']['with_shipping'])

    def test_same_candidate_and_cap(self):
        rows=[row('A1',100,'X1',1),row('B1',50,'X1',1)]
        j=l.evaluate(rows,{}, {A:0},None)['joint']
        self.assertEqual((j['swaps'],j['delta_rub']),(1,'99.00'))
        rows[1]=row('B1',50,'X2',1)
        self.assertEqual(l.evaluate(rows,{}, {A:0},None,swaps=1)['joint']['delta_rub'],'99.00')
        self.assertEqual(l.evaluate(rows,{}, {A:0},None,swaps=0)['joint']['delta_rub'],'0.00')

    def test_review_and_reject(self):
        for desc in ('','Резистор 0603 2кОм ±1% 0.1Вт','Резистор 0603 1кОм ±1% 0.05Вт'):
            r=row('A1',100,'X1',1)
            r['analog_quotes'][0]['description']=desc
            self.assertFalse(l.evaluate([r],{}, {A:0},None)['joint']['changes'])
        self.assertEqual(l.check_pair('Индуктивность 47uH','Индуктивность 22мкГн')[0],'reject')
        self.assertEqual(l.check_pair('LM358','LM358A')[0],'review')

    def test_unpriced_is_not_savings(self):
        r=row('A1',10,'X1',1)
        r[A]['cards']=[card('A1',10,qty=2)]
        report=l.evaluate([r],{}, {A:0},0)
        self.assertNotIn('delta_rub',report['joint'])
        self.assertEqual(report['coverage_candidates'][0]['options'][0]['mpn'],'X1')
        self.assertFalse(report['plans'])

    def test_prefixes(self):
        for text in ('1 МОм','1MOhm','1 MΩ'):
            self.assertEqual(l.specs('Резистор '+text)['ohm'],1000000)
        for text in ('1 мОм','1mOhm','1 mΩ'):
            self.assertEqual(l.specs('Резистор '+text)['ohm'],.001)
        self.assertEqual(l.specs('Дроссель 47uH 90mOhm')['dcr_ohm'],.09)
        self.assertEqual(l.specs('Резистор 1.2 kΩ')['ohm'],1200)

    def test_deadline_and_input_integrity(self):
        r=row('A1',10,'X1',1)
        r['analog_quotes'][0]['quote'][A]['cards'][0]['offers'][0]['dispatch']='6 дн.'
        old=deepcopy(r)
        self.assertEqual(l.evaluate([r],{}, {A:0},None,days=5)['joint']['delta_rub'],'0.00')
        self.assertEqual(l.evaluate([r],{}, {A:0},None,days=6)['joint']['delta_rub'],'9.00')
        self.assertEqual(r,old)
        self.assertIsNone(l.lead_days(B,'125 шт. 28 декабря'))
        self.assertIsNone(l.lead_days('icdarom','1-2 р/дня'))
        self.assertEqual(l.lead_days(A,'0 дн. Немедленно'),0)
        self.assertEqual(l.lead_days(A,'3–5 дн.'),5)

    def test_brand_lock(self):
        r=row('A1',100,'X1',20,B)
        second=row('B1',60)
        second[B]=dict(cards=[card('B1',61,'Other')])
        report=l.evaluate([r,second],{}, {A:0,B:80},None)
        self.assertEqual(report['joint']['swaps'],0)
        self.assertNotIn('basket',report['alternatives'][0]['candidates'][0])

    def test_exact_quantity_and_no_hidden_switch(self):
        r=row('A1',100,'X1',1)
        r['analog_quotes'][0]['quote'][A]['cards']=[card('X1',1,qty=2)]
        self.assertEqual(l.evaluate([r],{}, {A:0},0)['joint']['delta_rub'],'0.00')
        r['brand']='Maker'
        self.assertEqual(l.evaluate([r],{}, {A:0},None)['joint']['delta_rub'],'0.00')

    def test_exhaustive_reference(self):
        rng=Random(1703)
        for _ in range(24):
            rows=[];variants={};prices=[]
            for i in range(4):
                p=[rng.randint(1,99) for _ in range(4)]
                prices.append(p)
                r=row('A'+str(i),p[0])
                r[B]=dict(cards=[card(r['mpn'],p[1])])
                q=row('X'+str(i),p[2])
                q[B]=dict(cards=[card(q['mpn'],p[3])])
                variants[r['mpn']]=[q];rows.append(r)
            limit=rng.randint(0,4)
            plans=l.plan(rows,{A:[(1100,'a')],B:[(2500,'b')]},{A:0,B:65},None,variants,limit)['plans']
            costs=[]
            for pick in product(range(4),repeat=4):
                if sum(i>=2 for i in pick)>limit:
                    continue
                totals=[sum(p[i] for p,i in zip(prices,pick) if i%2==v) for v in range(2)]
                if 0<totals[1]<65:
                    continue
                costs.append(sum(totals)+11*bool(totals[0])+25*bool(totals[1]))
            self.assertEqual(l.cents(plans[0]['total_rub']),min(costs)*100)

if __name__=='__main__':
    unittest.main()
