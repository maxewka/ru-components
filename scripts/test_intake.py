"""Run with py -3 -B scripts/test_intake.py; no network or private BOM required."""
from pathlib import Path
import tempfile
import unittest
from intake import read_bom, make_results, _sheet, _table, _Formula, ET


class ImportTests(unittest.TestCase):
    def load(self,text,encoding='utf-8-sig',ext='csv'):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/('input.'+ext)
            p.write_bytes(text.encode(encoding))
            return read_bom(p)

    def test_grouped(self):
        a=self.load('Артикул;Кол-во;Позиции;Резерв;Производитель;DNP\nLM358D;2;U1-U2;1;TI;нет\nlm358d;1;U3;2;Texas Instruments;0\n;0;;;;да','cp1251')
        self.assertEqual(a['totals'],dict(per_board=3,base=3,reserve=3,requested=6))
        self.assertEqual(a['skipped'],[4])
        self.assertFalse(a['blocked'])
        self.assertEqual(make_results(a)[0]['source_rows'],[2,3])

    def test_duplicates(self):
        a=self.load('MPN,Qty,Refs,Brand\nLM358D,1,U1,TI\nLM358D,1,U2,ST\nLM358P,1,U1,TI')
        self.assertEqual(a['blocked'],[2,3,4])
        self.assertTrue(all(r['issues'] for r in make_results(a)))

    def test_bad_values(self):
        for row in ('LM358D,0','LM358D,2.1','LM358D,-1','LM358D,=1+1','+U1,1','@U1,1','=SUM(A1),1','LM358D,4,5','LM358D,1e2',',2'):
            with self.subTest(row=row),self.assertRaises(ValueError):
                self.load('MPN,Qty\n'+row)

    def test_alts_and_references(self):
        a=self.load('Manufacturer Part Number,Quantity,Reference,Alternatives\n00123,2,"C1,C2",C101|C102')
        self.assertEqual(a['rows'][0]['mpn'],'00123')
        self.assertEqual(a['rows'][0]['alternatives'],['C101','C102'])
        self.assertEqual(a['blocked'],[])
        self.assertEqual(self.load('MPN\tQty\tRef\nR10\t2\tR1')['blocked'],[2])

    def test_ambiguous_and_empty(self):
        for text in ['MPN,MPN,Qty\nM1,M2,2','MPN,Qty,DNP\nM1,1,да','Qty,Value\n2,LM358D','MPN,Qty,DNP\nM1,1,?']:
            with self.assertRaises(ValueError):
                self.load(text)
        with self.assertRaises(ValueError):
            self.load('invalid',ext='xlsx')

    def test_xml_reader(self):
        fragment=ET.fromstring('<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>Qty</t></is></c></row><row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2"><f>1+1</f><v>2</v></c></row></sheetData></worksheet>')
        rows=_sheet(fragment,['MPN','LM358D'])
        self.assertIsInstance(rows[2]['B'],_Formula)
        self.assertEqual(_table([('BOM',rows)])[3],dict(mpn='A',per='B'))
        with self.assertRaises(ValueError):
            _table([('BOM',rows),('BOM 2',rows)])


if __name__=='__main__':
    unittest.main()
