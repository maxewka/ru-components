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

    def test_explicit_mpn_spacing(self):
        a=self.load('MPN;Qty;Reference;DNP\nZX\u00a02,5/ 3-7,50;1;J1;\nAB012   TS;1;R1;\nX42;0;;DNP','utf-16')
        self.assertEqual([x['mpn'] for x in a['rows']],['ZX 2,5/ 3-7,50','AB012 TS'])
        self.assertEqual(a['skipped'],[4])
        self.assertEqual(a['blocked'],[])

    def test_annotation_requires_choice(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'input.csv'
            p.write_text('MPN;Value;Refs\nXY03 (check drawing);XY03;J1\nXY03 XY04;XY03;J2\nXY03 NOTE;Other;J3\nU77;Other;U1','utf8')
            a=read_bom(p)
            self.assertEqual(a['blocked'],[2,3,4])
            annotated=a['rows'][0]
            self.assertEqual(annotated['recognition']['source_mpn'],'XY03 (check drawing)')
            self.assertEqual(annotated['recognition']['proposal'],'XY03')
            self.assertNotIn('proposal',a['rows'][1]['recognition'])
            self.assertFalse(any('drawing' in r['mpn'].lower() for r in make_results(a)))
            b=read_bom(p,{annotated['mpn']:'XY03'})
            self.assertEqual(b['blocked'],[3,4])
            self.assertEqual(b['rows'][0]['mpn'],'XY03')

    def test_assembly_summary(self):
        a=self.load('LCSC;MPN;Главная плата;Плата A;На один стенд, шт.;MOQ, шт.;К закупке на один стенд, шт.;С запасом, шт.;Разъёмы кабелей;Описание LCSC\n'
                    'C12345;XY52;C1-C2;C1;3;100;100;104;;MLCC\nC12346;XY53;;;2;1;2;3;Кабель;Plug')
        self.assertEqual(a['totals']['requested'],5)
        self.assertEqual(a['quantity_header'],'На один стенд, шт.')
        self.assertEqual(a['rows'][0]['refs'],'ГЛАВНАЯ:C1, ГЛАВНАЯ:C2, A:C1')
        self.assertEqual(a['rows'][0]['recognition']['family'],'C')
        self.assertEqual(a['rows'][1]['recognition']['source_description'],'Plug · Кабель')
        self.assertEqual(a['blocked'],[])
        with self.assertRaises(ValueError):self.load('MPN;MOQ, шт.;К закупке на один стенд, шт.\nXY21;200;250')

    def test_explicit_consumption_precedes_generic_qty(self):
        a=self.load('MPN;Qty;На одно изделие, шт.\nAB1;500;4')
        self.assertEqual(a['totals']['requested'],4)
        for header in ['MPN;Qty;Quantity','MPN;На одно изделие;На плату']:
            with self.assertRaises(ValueError):self.load(header+'\nAB1;500;4')

    def test_review_bound_to_placements(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'input.csv'
            data='MPN;LCSC;Refs;Value;Footprint\nZ03;C12345;J1;OUT;Lib:Box1\nZ03;C12345;J2;IN;Lib:Box2'
            p.write_text(data,'utf8')
            a=read_bom(p)
            self.assertEqual(a['blocked'],[2,3])
            self.assertEqual(a['rows'][0]['recognition']['footprints'][1],dict(name='Lib:Box2',refs='J2'))
            choice={a['rows'][0]['review_key']:'Z03'}
            self.assertEqual(read_bom(p,choice)['blocked'],[])
            p.write_text(data.replace('Box2','Box3'),'utf8')
            self.assertEqual(read_bom(p,choice)['blocked'],[2,3])
            p.write_text(data.replace('C12345;J2','C12346;J2'),'utf8')
            self.assertNotIn('review_key',read_bom(p,choice)['rows'][0])

    def test_parameter_conflicts(self):
        def pair(a,b,f='C',code='C12345'):
            return self.load(f'MPN;LCSC;Refs;Value\nZ03;{code};{f}1;{a}\nZ03;{code};{f}2;{b}')['blocked']
        self.assertFalse(pair('47 нФ / 16 В','47n X7R'))
        self.assertFalse(pair('4k7','4,7 кОм','R'))
        self.assertFalse(pair('UP','DOWN','SW'))
        self.assertTrue(pair('47n X7R','47n X5R'))
        self.assertTrue(pair('47n 16 V','47n 25V'))
        self.assertTrue(pair('2k2 1%','2k2 5%','R'))
        self.assertTrue(pair('47n','4n7'))
        self.assertTrue(pair('47n','47n X7R',code=''))
        self.assertTrue(pair('47uH DCR 15','47uH DCR 25','L'))
        self.assertTrue(pair('5 V','12 V','J'))

    def test_xlsx_with_numeric_consumption_and_spaced_model(self):
        import zipfile
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'input.xlsx'
            with zipfile.ZipFile(p,'w') as z:
                z.writestr('xl/workbook.xml','<workbook xmlns:r="r"><sheets><sheet name="Test" r:id="r1"/></sheets></workbook>')
                z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="r1" Target="/xl/worksheets/sheet.xml" Type="r/worksheet"/></Relationships>')
                z.writestr('xl/sharedStrings.xml','<sst><si><t>MPN</t></si><si><r><t>ZX </t></r><r><t>2,5/ 3-7,50</t></r></si></sst>')
                z.writestr('xl/worksheets/sheet.xml',
                    '<worksheet><sheetData><row r="3"><c r="A3" t="s"><v>0</v></c><c r="B3" t="inlineStr"><is><t>Qty per assembly</t></is></c>'
                    '<c r="C3" t="inlineStr"><is><t>MOQ</t></is></c></row><row r="4"><c r="A4" t="s"><v>1</v></c>'
                    '<c r="B4"><v>4</v></c><c r="C4"><v>100</v></c></row></sheetData></worksheet>')
            a=read_bom(p)
            self.assertEqual(a['rows'][0]['mpn'],'ZX 2,5/ 3-7,50')
            self.assertEqual(a['totals']['requested'],4)
            self.assertFalse(a['blocked'])


    def test_xml_reader(self):
        fragment=ET.fromstring('<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>Qty</t></is></c></row><row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2"><f>1+1</f><v>2</v></c></row></sheetData></worksheet>')
        rows=_sheet(fragment,['MPN','LM358D'])
        self.assertIsInstance(rows[2]['B'],_Formula)
        self.assertEqual(_table([('BOM',rows)])[3],dict(mpn='A',per='B'))
        with self.assertRaises(ValueError):
            _table([('BOM',rows),('BOM 2',rows)])


if __name__=='__main__':
    unittest.main()
