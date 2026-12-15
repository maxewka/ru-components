"""Company preferences for exact parameter matches. Stored separately from approvals."""
import re,sqlite3,json
from contextlib import contextmanager,closing
from pathlib import Path
from datetime import datetime
from decimal import Decimal
import recognition
from approvals import home

def clean(s):
    return ' '.join(s.strip().split())
def normalize(s):
    return re.sub(r'\s+','',s.replace(',','.').replace('±','').replace('µ','u').replace('μ','u'))
def signature(x):
    if not isinstance(x,dict) or x.get('lcsc') or x.get('part') or x.get('mode')!='params':return
    family=x['family']
    package=x.get('case','')
    if not package or not x.get('query') or family not in ('R','C','L','D','Q','LED'):return
    value=x['value'].strip()
    if family in ('R','C','L'):
        val=recognition.number(family,value)
        if val is None or val<0:return
        # Identify the first complete spelling of the nominal, retaining all other specs.
        m=re.match(r'(?i)^(?:R\d+|\d+(?:[.,]\d+)?\s*(?:(?:мк|[mkprnuµμмкнп])\d*)?(?:ohms?|ом|Ω|гн|[фfhr])?)(?=$|[\s/;±])',value)
        if not m or recognition.number(family,m[0].strip())!=val:return
        nominal=format(val.normalize(),'f')
        tail=value[m.end():]
        fp=x['footprint'].split(':')[-1].upper()
        # Do not silently merge polarized/custom footprints with generic SMD parts.
        if not re.fullmatch(family+'_'+package+r'(?:_\d+METRIC)?(?:_PADS?\d+(?:\.\d+)?X\d+(?:\.\d+)?MM_HANDSOLDER)?',fp) and fp!=package:
            package=fp
    else:
        nominal=clean(value).upper()
        tail=''
        package=x['footprint'].split(':')[-1].upper()
    requirements=x.get('requirements',{})
    known=[]
    def add(k,v):
        v=normalize(v)
        if k in ('voltage','dielectric'):v=v.upper().replace('В','V')
        known.append(k+'='+v)
    for k,v in sorted(requirements.items()):add(k,v)
    if not requirements and x.get('attrs'):add('attrs',x['attrs'])
    for item in re.split(r'[\s/;]+',tail.strip()):
        if not item:continue
        typ='other'
        for k,pat in [('voltage',r'\d+(?:[.,]\d+)?[VВ]'),('tolerance',r'±?\d+(?:[.,]\d+)?%'),('dielectric',r'(?:X[567][RS]|C0G|NP0|Y5V)'),('power',r'\d+(?:[.,]\d+)?(?:m?W|Вт)'),('current',r'\d+(?:[.,]\d+)?m?[AА]')]:
            if re.fullmatch(pat,item,re.I):typ=k;break
        add(typ,item)
    return json.dumps([family,nominal,package,sorted(known),clean(x.get('brand','')).upper()],ensure_ascii=False)

def valid_code(code):
    return (isinstance(code,str) and recognition.MODEL.fullmatch(code) and not code.startswith(('+','-','@'))
            and not re.fullmatch(r'C\d{4,}|BOM-[A-F0-9]{12}',code,re.I))
def company_name(s):
    if not isinstance(s,str) or not 1<=len(clean(s))<=70:raise ValueError('Укажите название компании до 70 символов')
    return clean(s)
BUYER=dict(kind='company',city='Санкт-Петербург',carrier='auto',days=5)
KINDS={'company':'Юрлицо','person':'Физлицо','ip':'ИП'}
def buyer(raw):
    if not isinstance(raw,dict) or raw.get('kind') not in KINDS or raw.get('carrier') not in ('auto','cdek','dellin'):
        raise ValueError('Выберите тип покупателя и перевозчика.')
    city=raw.get('city')
    if not isinstance(city,str) or not 1<=len(clean(city))<=80 or not any(c.isalpha() for c in city):
        raise ValueError('Укажите город доставки.')
    if type(raw.get('days'))!=int or not 0<=raw['days']<=3650:raise ValueError('Перевозка — от 0 до 3650 рабочих дней.')
    return dict(kind=raw['kind'],city=clean(city),carrier=raw['carrier'],days=raw['days'])

class Standards:
    def __init__(self,folder=None):
        self.path=Path(folder or home())/'standards.sqlite3'
    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path,timeout=5)) as db:
            db.row_factory=sqlite3.Row
            with db:
                db.executescript("""
                CREATE TABLE IF NOT EXISTS companies(name TEXT PRIMARY KEY, selected INTEGER);
                CREATE TABLE IF NOT EXISTS buyers(company TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS typical(id INTEGER PRIMARY KEY, company TEXT NOT NULL, spec TEXT NOT NULL,
                   details TEXT NOT NULL, mpn TEXT NOT NULL, stamp TEXT NOT NULL, UNIQUE(company,spec));
                INSERT INTO companies(name,selected) SELECT 'Основная',1 WHERE NOT EXISTS(SELECT 1 FROM companies);
                """)
                yield db
    def view(self,company=None):
        with self.connect() as db:
            profiles=[r[0] for r in db.execute('SELECT name FROM companies ORDER BY selected DESC,name')]
            profile=company or profiles[0]
            if profile not in profiles:raise ValueError('Нет такого профиля компании')
            rules=[dict(id=r['id'],mpn=r['mpn'],stamp=r['stamp'],params=json.loads(r['details'])) for r in
                   db.execute('SELECT * FROM typical WHERE company=? ORDER BY id DESC',(profile,))]
            row=db.execute('SELECT body FROM buyers WHERE company=?',(profile,)).fetchone()
            return dict(company=profile,profiles=profiles,rules=rules,version=1,buyer=buyer(json.loads(row[0])) if row else BUYER.copy())
    def save_buyer(self,company,raw):
        b=buyer(raw)
        with self.connect() as db:
            self.check(db,company)
            db.execute('INSERT OR REPLACE INTO buyers VALUES(?,?)',(company,json.dumps(b)))
        return b
    def switch(self,company):
        name=company_name(company)
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO companies VALUES(?,0)',(name,))
            db.execute('UPDATE companies SET selected=(name=?)',(name,))
        return self.view(name)
    def check(self,db,company):
        if not db.execute('SELECT 1 FROM companies WHERE name=? AND selected=1',(company,)).fetchone():
            raise ValueError('Активная компания изменилась. Откройте импорт заново.')
    def insert(self,db,company,x,mpn):
        key=signature(x)
        if not key or not valid_code(mpn):raise ValueError('Нужны однозначные параметры и артикул изготовителя')
        fields=('value','footprint','family','category','case','display','attrs','requirements','brand','mode','query')
        details={k:x[k] for k in fields if k in x}
        db.execute("""INSERT INTO typical(company,spec,details,mpn,stamp) VALUES(?,?,?,?,?)
                    ON CONFLICT(company,spec) DO UPDATE SET details=excluded.details,mpn=excluded.mpn,stamp=excluded.stamp""",
                   (company,key,json.dumps(details,ensure_ascii=False),mpn.upper(),datetime.now().astimezone().isoformat(timespec='seconds')))
    def save(self,company,x,mpn):
        with self.connect() as db:
            self.check(db,company)
            self.insert(db,company,x,mpn.strip().upper())
        return self.view(company)
    def remove(self,company,index):
        with self.connect() as db:
            self.check(db,company)
            if db.execute('DELETE FROM typical WHERE company=? AND id=?',(company,index)).rowcount!=1:
                raise ValueError('Правило уже удалено')
        return self.view(company)
    def restore(self,company,obj):
        rules=obj.get('rules')
        if obj.get('version')!=1 or not isinstance(rules,list) or not 1<=len(rules)<=5000:raise ValueError('Проверьте файл библиотеки')
        with self.connect() as db:
            self.check(db,company)
            for item in rules:
                x=item['params']
                if len(json.dumps(x))>8192:raise ValueError('Слишком длинное описание')
                if db.execute('SELECT 1 FROM typical WHERE company=? AND spec=?',(company,signature(x))).fetchone():
                    raise ValueError('Такое правило уже существует. Импортируйте в новый профиль.')
                self.insert(db,company,x,item['mpn'])
        return self.view(company)
    def suggest(self,audit,company=None):
        view=self.view(company)
        codes={signature(e['params']):e['mpn'] for e in view['rules']}
        found={}
        for r in audit['rows']:
            x=r.get('recognition',{})
            key=signature(x) if len(r.get('issues',[]))==1 else None
            if key:
                x['can_save']=True
                if key in codes:
                    x['standard']=found[r['mpn']]=codes[key]
        audit['company']=view['company']
        return found

