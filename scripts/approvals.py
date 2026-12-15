"""Local engineering decisions. Never trust a decision imported inside a quote."""
import hashlib,json,sqlite3,os,re
from contextlib import closing,contextmanager
from datetime import datetime
from pathlib import Path

def home():
    return Path(os.environ.get('LOCALAPPDATA',Path.cwd()))/'Komplekt'/'projects'
def identity(rows,revision=''):
    # No prices, package quantities, project file names, board counts or fixed reserve.
    def key(r):
        refs=sorted(t.upper() for t in re.split(r'[,;\s]+',r.get('refs','')) if t)
        return [r['mpn'].upper(),r.get('per',r.get('per_board')),refs,
                (r.get('spec') or r['mpn']).strip().upper(),(r.get('brand') or '').strip().upper(),
                bool(r.get('issues'))]
    value=json.dumps([revision.strip(),sorted(key(r) for r in rows)],ensure_ascii=False)
    return hashlib.sha256(value.encode()).hexdigest()
def signature(data):
    return identity(data['rows'],data.get('revision',''))
def stamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')
def pairs(d):
    by_pair={}
    for p in d['prices']:
        if p[13] and str(p[3]).strip():
            by_pair.setdefault((p[0],p[1]),set()).add(p[3].strip().upper())
    return by_pair

class Registry:
    def __init__(self,folder=None):
        self.path=Path(folder or home())/'approvals.sqlite3'
    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path,timeout=5)) as db:
            db.row_factory=sqlite3.Row
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS approvals(
                   id INTEGER PRIMARY KEY, scope TEXT NOT NULL, label TEXT NOT NULL,
                   original TEXT NOT NULL, candidate TEXT NOT NULL, brands TEXT NOT NULL,
                   note TEXT NOT NULL, created TEXT NOT NULL, revoked TEXT)""")
                db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS active_pair ON approvals
                   (scope,original,candidate) WHERE revoked IS NULL""")
                yield db
    def history(self,scope=None):
        if not self.path.exists():return []
        with self.connect() as db:
            rows=db.execute('SELECT * FROM approvals '+('WHERE scope=? ' if scope else '')+'ORDER BY id DESC',
                             (scope,) if scope else ()).fetchall()
        return [dict(dict(r),brands=json.loads(r['brands'])) for r in rows]
    def seed(self,audit,rows,revision=''):
        scope=identity(audit['rows'],revision)
        by_mpn={r['mpn']:r for r in rows}
        for decision in self.history(scope):
            r=by_mpn.get(decision['original'])
            part=decision['candidate']
            if r and not decision['revoked'] and not r.get('issues') and part not in r['alternatives']:
                r['alternatives'].append(part)
    def remember(self,d,label,original,candidate,brands,note=''):
        choices=pairs(d).get((original,candidate),set())
        if not isinstance(brands,list) or not brands or not set(brands)<=choices:
            raise ValueError('Выберите проверенного изготовителя из карточек предложения')
        if not isinstance(note,str) or len(note)>400:raise ValueError('Примечание до 400 символов')
        if sum(1 for a in d['alts'] if a[1]==candidate)!=1 or any(r['mpn']==candidate or
                (r['mpn']==original and r.get('issues')) for r in d['rows']):
            raise ValueError('Сначала устраните неоднозначность артикула или конфликт BOM')
        with self.connect() as db:
            try:
                cur=db.execute("""INSERT INTO approvals(scope,label,original,candidate,brands,note,created)
                    VALUES(?,?,?,?,?,?,?)""",(signature(d),label,original,candidate,
                    json.dumps(sorted(set(brands)),ensure_ascii=False),note.strip(),stamp()))
            except sqlite3.IntegrityError as e:
                raise ValueError('Такой допуск уже действует. Чтобы изменить его, отзовите прежний.') from e
            return cur.lastrowid
    def revoke(self,number):
        if type(number)!=int:raise ValueError('Выберите запись из базы')
        with self.connect() as db:
            if db.execute('UPDATE approvals SET revoked=? WHERE id=? AND revoked IS NULL',(stamp(),number)).rowcount!=1:
                raise ValueError('Допуск уже отозван или не найден')
    def view(self,d):
        scope=signature(d)
        available=pairs(d)
        entries=self.history()
        for e in entries:
            pair=e['original'],e['candidate']
            e['current']=scope==e['scope']
            e['enabled']=bool(e['current'] and not e['revoked'] and available.get(pair,set()).intersection(e['brands'])
                              and sum(a[1]==pair[1] for a in d['alts'])==1)
        return dict(scope=scope,history=entries,brands=[sorted(available.get((a[0],a[1]),())) for a in d['alts']])
    def calculate(self,d,s):
        import production
        if not isinstance(s,dict) or not isinstance(s.get('approved',[]),list):raise ValueError('Проверьте настройки')
        records=self.view(d)['history']
        active={(e['original'],e['candidate']):e for e in records if e['enabled']}
        # Do not let old project settings silently restore a withdrawn permit.
        managed={e['candidate'] for e in records if e['current']}
        approved=[a for a in s.get('approved',[]) if a not in managed]
        prices=[p for p in d['prices'] if not p[13] or p[1] not in managed or
                p[3].strip().upper() in active.get((p[0],p[1]),{}).get('brands',[])]
        use=s.get('use_library',True)
        if type(use)!=bool:raise ValueError('Проверьте режим базы аналогов')
        if use:approved.extend(e['candidate'] for e in active.values())
        model=dict(d,prices=prices)
        settings=dict(s,approved=approved)
        r=production.solve(model,settings)
        if s.get('split'):
            base=production.solve(model,dict(settings,split=False))
            same=[x['covered'] for x in base['lines']]==[x['covered'] for x in r['lines']]
            fees=r['shipping'] is not None and base['shipping'] is not None
            k='total' if fees else 'parts'
            difference=round(base[k]-r[k],2) if same else None
            delta=len(r['vendor_totals'])-len(base['vendor_totals'])
            r['comparison']=dict(covered=base['covered'],parts=base['parts'],total=base['total'],
                                 same_lines=same,saving=difference,with_shipping=fees,extra_shipments=delta)
            if not fees and same and delta>0 and difference is not None:
                r['warnings'].insert(0,f'Дополнительных отправок — {delta}. При росте общей доставки на {difference:.2f} ₽ экономия исчезнет.')
        r['approvals']=[{k:e[k] for k in ('id','original','candidate','brands','created')} for e in active.values()] if use else []
        r['warnings'].extend(d.get('errors',[]))
        return r

