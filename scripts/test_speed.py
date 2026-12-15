"""Offline checks for bounded searches, timestamp fidelity and cache safety."""
from pathlib import Path
import tempfile,unittest,json
from unittest.mock import patch,Mock
from datetime import datetime,timedelta
from urllib.error import HTTPError

import lookup as l

def row(mpn='LM358D',qty=10):
    return {'mpn':mpn,'requested':qty,'checked':'2022-01-01T10:00:00+03:00','alternatives':[]}

def found(mpn,qty,pages):
    return dict(cards=[dict(part=mpn,brand='EXAMPLE',url='https://www.platan.ru/item',breaks=[
        dict(stock=30,low=1,high=30,step=1,unit='12.50',term='2 дн.')])])

class QuickScanTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder=Path(td.name)

    def test_speeds_preserve_time_and_source(self):
        events=[]
        a,b=row(),row()
        fn=Mock(side_effect=found)
        with patch.dict(l.SOURCES,{'platan':fn,'promelec':fn}):
            r=l.quick_scan([a,dict(issues=['skip'])],['platan','promelec'],self.folder,False,events.append)
            self.assertEqual((r['done'],r['total'],r['errors'],r['cached']),(2,2,0,0))
            self.assertEqual([x['done'] for x in events],[0,1,2])
            self.assertEqual(l.quick_scan([b],['platan','promelec'],self.folder)['cached'],2)
            self.assertEqual(a,b)
            self.assertEqual(fn.call_count,2)
            self.assertEqual(l.quick_scan([row(qty=15)],['platan'],self.folder)['cached'],0)
            self.assertEqual(l.quick_scan([row()],['platan'],self.folder,True)['cached'],0)
            self.assertEqual(fn.call_count,4)

    def test_expired_and_corrupt_entries_refresh(self):
        with patch.dict(l.SOURCES,{'platan':found}):
            l.quick_scan([row()],['platan'],self.folder)
            path=next(self.folder.rglob('*.json'))
            saved=json.loads(path.read_text('utf-8'))
            for delta in (-l.CACHE_TTL-10,60):
                saved['checked']=(datetime.now().astimezone()+timedelta(seconds=delta)).isoformat()
                path.write_text(json.dumps(saved),'utf-8')
                self.assertEqual(l.quick_scan([row()],['platan'],self.folder)['cached'],0)
            path.write_text('{','utf-8')
            self.assertEqual(l.quick_scan([row()],['platan'],self.folder)['cached'],0)

    def test_no_timeout_cache_or_stale_fallback(self):
        fn=Mock(side_effect=[TimeoutError('timeout'),found('LM358D',10,1),TimeoutError('timeout')])
        with patch.dict(l.SOURCES,{'platan':fn}):
            self.assertEqual(l.quick_scan([row()],['platan'],self.folder)['errors'],1)
            self.assertEqual(l.quick_scan([row()],['platan'],self.folder)['cached'],0)
            a=row()
            self.assertEqual(l.quick_scan([a],['platan'],self.folder,True)['errors'],1)
            self.assertNotIn('cards',a['platan'])

    def test_no_partial_error_cache(self):
        fn=Mock(return_value={'cards':[{'error':'timeout'}]})
        with patch.dict(l.SOURCES,{'platan':fn}):
            for _ in range(2):
                result=l.quick_scan([row()],['platan'],self.folder)
                self.assertEqual((result['cached'],result['errors']),(0,1))
            self.assertEqual(fn.call_count,2)

    def test_throttle_stops_site_across_calls(self):
        fn=Mock(side_effect=HTTPError('https://www.platan.ru',429,'Too many requests',{},None))
        with patch.dict(l.SOURCES,{'platan':fn}):
            result=l.quick_scan([row(),row('B2')],['platan'],self.folder)
            self.assertEqual(result['errors'],2)
            self.assertEqual(l.quick_scan([row()],['platan'],self.folder,True)['errors'],1)
            self.assertEqual(fn.call_count,1)

    def test_explicit_alternatives_only(self):
        a,b=row(),row('LM358DR')
        a['alternatives']=b['alternatives']=['LM358DT']
        a['promelec']={'cards':[dict(description='Чип-резистор 0603 1кОм ±1% 0.1Вт',
            crossrefs=[dict(mpn='IGNORE1',description='Пример',url='',kind='Каталог')])]}
        fn=Mock(side_effect=found)
        with patch.dict(l.SOURCES,{'platan':fn}):
            s=l.quick_alternatives([a,b],['platan'],self.folder)
            self.assertEqual(s['total'],1)
            fn.assert_called_once_with('LM358DT',10,1)
            self.assertEqual(a['analog_quotes'][0]['quote'],b['analog_quotes'][0]['quote'])

if __name__=='__main__':unittest.main()
