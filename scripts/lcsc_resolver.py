"""Resolve one public LCSC identifier to a manufacturer model. No BOM upload."""
import json
import recognition
import re
import sqlite3
import threading
import time
from contextlib import closing
from http.client import HTTPException
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError

TTL=30*24*60*60
_CODE=re.compile(r'C[1-9][0-9]{0,9}')
_MODEL=recognition.MODEL
_start={}
_lock=threading.Lock()
_sources={'LCSC':'https://wmsc.lcsc.com/ftps/wm/product/detail?productCode={}',
          'JLCSearch':'https://jlcsearch.tscircuit.com/api/search?q={}&limit=5&full=true'}
_blocked={}

def normalize(text,*,numeric=False):
    if not isinstance(text,str):return ''
    text=re.sub(r'^(?:LCSC|JLCPCB)\s*[:#-]?\s*','',text.strip().upper())
    text=re.sub(r'^[CС][ _-]*(?=\d)','C',text)
    if numeric and text.isascii() and text.isdecimal():text='C'+text
    return text if _CODE.fullmatch(text) else ''

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def _read(source,code):
    with _lock:
        if time.monotonic()<_blocked.get(source,0):raise ValueError('Источник временно недоступен')
        time.sleep(max(0,_start.get(source,0)+.5-time.monotonic()))
        _start[source]=time.monotonic()
    request=Request(_sources[source].format(code),headers={'User-Agent':'Komplekt/1.3','Accept':'application/json'})
    try:
        with build_opener(_NoRedirect()).open(request,timeout=4) as response:
            data=response.read(2_000_001)
            if len(data)>2_000_000:raise ValueError('Слишком большой ответ каталога')
            return json.loads(data)
    except HTTPError as exc:
        if exc.code in (403,429):
            with _lock:_blocked[source]=time.monotonic()+600
        raise

def _record(code,model,brand,package,source):
    if isinstance(model,str):model=recognition.model_text(model).upper()
    if not isinstance(model,str) or not model.isascii() or not model[:1].isalnum() or not _MODEL.fullmatch(model) or normalize(model):
        raise ValueError('Неподдерживаемый артикул поставщика')
    if source not in _sources:raise ValueError('Неизвестный источник')
    def clean(x):
        return ' '.join(x.split())[:150] if isinstance(x,str) else ''
    return dict(code=code,mpn=model.strip().upper(),brand=clean(brand),package=clean(package),
                url='https://www.lcsc.com/product-detail/'+code+'.html',source=source)

def _extract(doc,source,code):
    if not isinstance(doc,dict):return None
    if source=='LCSC':
        row=doc.get('result')
        if str(doc.get('code'))=='200' and isinstance(row,dict) and normalize(row.get('productCode'))==code:
            return _record(code,row.get('productModel'),row.get('brandNameEn'),row.get('encapStandard'),source)
    elif isinstance(doc.get('components'),list):
        rows=[r for r in doc['components'] if isinstance(r,dict) and normalize(str(r.get('lcsc')),numeric=True)==code]
        if len(rows)==1:return _record(code,rows[0].get('mfr'),'',rows[0].get('package'),source)
    return None

def _cache(folder,code,item=None):
    if folder is None:return
    try:
        path=Path(folder)
        path.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(path/'lcsc.sqlite3',timeout=.5)) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS models(code TEXT PRIMARY KEY,mpn TEXT,brand TEXT,package TEXT,source TEXT,stamp REAL)')
            if item:
                db.execute('INSERT OR REPLACE INTO models VALUES(?,?,?,?,?,?)',
                           (code,item['mpn'],item['brand'],item['package'],item['source'],time.time()))
            else:
                row=db.execute('SELECT mpn,brand,package,source FROM models WHERE code=? AND stamp BETWEEN ? AND ?',
                               (code,time.time()-TTL,time.time())).fetchone()
                if row:return _record(code,*row)
    except (OSError,sqlite3.Error,ValueError):pass

def resolve(code,folder=None):
    code=normalize(code)
    if not code:raise ValueError('Укажите код LCSC вида C14663')
    cached=_cache(folder,code)
    if cached:return cached
    for source in _sources:
        try:
            item=_extract(_read(source,code),source,code)
        except (OSError,ValueError,HTTPException,RecursionError):
            continue
        if item:
            _cache(folder,code,item)
            return item
    raise ValueError('Не удалось подтвердить точную модель для '+code+'. Укажите MPN вручную или повторите позже.')
