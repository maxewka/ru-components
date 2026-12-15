"""Offline tests. Public identifiers, synthetic response bodies and no company data."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import intake
import lcsc_resolver as lc

class LCSC(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
    def read(self,s,choices=None):
        p=self.home/'board.csv'
        p.write_text(s,'utf-8-sig')
        with patch.object(lc,'_read',side_effect=AssertionError('unexpected network')):
            return intake.read_bom(p,choices)
    def test_aliases(self):
        for field in ('LCSC','LCSC#','LCSC Part #','LCSC Part Number','C_number','JLCPCB Part #','JLCPCB Part Number','LCSC Part No.'):
            a=self.read(f'{field};Qty\nc14663;2\n')
            r=a['rows'][0]
            self.assertEqual((r['recognition']['mode'],r['recognition']['lcsc']),('lcsc','C14663'))
            self.assertEqual(a['blocked'],[2])
            self.assertTrue(r['mpn'].startswith('BOM-'))
    def test_group_identity(self):
        s='Refs,Value,Footprint,Tolerance,LCSC Part #,DNP\nR1,10k,R_0603,1%,C25804,\nR2,10k,R_0603,1%,C99999,\nR3,10k,R_0603,1%,25804,\nR4,10k,R_0603,1%,C25804,DNP'
        a=self.read(s)
        self.assertEqual(a['positions'],2)
        r=a['rows'][0]
        self.assertEqual(r['per_board'],2)
        self.assertEqual(r['recognition']['requirements'],{'tolerance':'1%'})
        self.assertEqual(r['recognition']['query'],'0603 10кОм')
        b=self.read(s,{r['mpn']:'0603WAF1002T5E'})
        self.assertEqual(b['blocked'],[3])
        self.assertEqual(b['rows'][0]['mpn'],'0603WAF1002T5E')
        self.assertEqual(b['rows'][0]['recognition']['lcsc'],'C25804')
        with self.assertRaises(ValueError):self.read(s,{r['mpn']:'C25804'})
    def test_priority_conflicts(self):
        a=self.read('MPN,Refs,Value,LCSC,JLCPCB\nCC0603KRX7R9BB104,C1,100n,C14663,C14663\n,VD1,1N4148,C12345,\n,R1,1k,C45678,C55555')
        self.assertEqual(a['blocked'],[4])
        self.assertEqual(a['rows'][0]['mpn'],'CC0603KRX7R9BB104')
        self.assertEqual(a['rows'][0]['recognition']['lcsc'],'C14663')
        self.assertEqual(a['rows'][1]['mpn'],'1N4148')
        self.assertFalse(a['rows'][2]['recognition']['lcsc'])
    def test_standalone(self):
        a=self.read('Refs,Value,Qty\nC1,C14663,1\nC2,C2,1')
        self.assertEqual(a['rows'][0]['recognition']['lcsc'],'C14663')
        self.assertEqual(a['rows'][1]['recognition']['mode'],'review')
        self.assertEqual(self.read('MPN,Qty\nC25804,1')['blocked'],[2])
        self.assertEqual(self.read('Refs,Value\nC6,C_14663')['rows'][0]['recognition']['mode'],'lcsc')
    def test_exact_and_cache(self):
        body={'code':200,'result':dict(productCode='C14663',productModel='CC0603KRX7R9BB104',brandNameEn='YAGEO',encapStandard='0603')}
        with patch.object(lc,'_read',return_value=body) as request:
            row=lc.resolve('c14663',self.home)
            self.assertEqual((row['mpn'],row['brand'],row['package']),('CC0603KRX7R9BB104','YAGEO','0603'))
            self.assertEqual(row,lc.resolve('C14663',self.home))
            request.assert_called_once_with('LCSC','C14663')
    def test_fallback(self):
        body={'code':200,'result':dict(productCode='C12',productModel='UNRELATED1')}
        fallback={'components':[dict(lcsc=1234,mfr='NEIGHBOR1'),dict(lcsc=123,mfr='CORRECT2')]}
        with patch.object(lc,'_read',side_effect=[body,fallback]):
            row=lc.resolve('C123',self.home)
            self.assertEqual((row['mpn'],row['source']),('CORRECT2','JLCSearch'))
        with patch.object(lc,'_read',side_effect=[TimeoutError(),fallback]):
            with self.assertRaises(ValueError):lc.resolve('C456',self.home)
        with patch.object(lc,'_read',side_effect=AssertionError):
            with self.assertRaises(ValueError):lc.resolve('C123&other=1',self.home)
if __name__=='__main__':unittest.main()
