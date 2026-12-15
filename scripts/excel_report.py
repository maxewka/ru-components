"""Build the interactive calculator from tiered catalogue quotes. No network access."""
from pathlib import Path
import json,sys,tempfile,os,subprocess,shutil,re
import lookup as l
NAMES={'electronshik':'Электронщик','platan':'Платан','promelec':'Промэлектроника','icdarom':'ICdarom'}
def prepare(results,audit=None,transit=5,allow_empty=False):
    rows=[]
    source={r['mpn'].upper():r for r in results}
    if audit:
        raw=audit['rows']
    else:
        raw=[dict(mpn=r['mpn'],per_board=r['requested'],reserve=0,issues=r.get('issues',[]),refs='') for r in results]
    reviews={r['mpn']:r for r in l.compare_alternatives(results,None,l.MIN_ORDER)}
    alternatives=[]
    prices=[]
    duplicates=set()
    for x in raw:
        if x['mpn'].upper() in duplicates:
            raise ValueError('Сначала объедините одинаковые артикулы в калькуляторе')
        duplicates.add(x['mpn'].upper())
    for i,x in enumerate(raw):
        m=x['mpn'].upper()
        r=source.get(m,{})
        row=dict(mpn=m,per=x.get('per_board'),reserve=x.get('reserve'),refs=x.get('refs',''),
                 issues=', '.join(x.get('issues',[])),spec=x.get('spec',''),ranges=[])
        if x.get('issues'):
            r={}
        pool=[(r,0)]
        review=reviews.get(m,{})
        for a,b in zip(r.get('analog_quotes',[]),review.get('candidates',[])):
            if b['technical']!='screened' or a['mpn'].upper() in duplicates or r.get('brand'):continue
            if not any(any(c.get('breaks') for c in a['quote'].get(v,{}).get('cards',[])) for v in NAMES):continue
            alternatives.append([m,a['mpn'],'Нет',a['origin'],a.get('url',''),i])
            pool.append((a['quote'],len(alternatives)+6))
        for j,v in enumerate(NAMES):
            begin=len(prices)+6
            seen=set()
            for q,gate in pool:
                for c in q.get(v,{}).get('cards',[]):
                    if not l.eligible(c,q):continue
                    for t in c.get('breaks',[]):
                        if not 0<t['low']<=t['high']<=t['stock'] or t['step']<=0 or float(t['unit'])<=0:continue
                        if (t['low']+t['step']-1)//t['step']*t['step']>t['high']:continue
                        term=t.get('term') or ''
                        days=l.lead_days(v,term)
                        if v=='icdarom':
                            found=re.match(r'(?:\d+\s*[-–]\s*)?(\d+)\s*р/',term)
                            if found:days=int(found[1])
                        record=[m,q['mpn'],NAMES[v],c['brand'],int(t['stock']),int(t['low']),int(t['high']),
                                int(t['step']),float(t['unit']),term,days,c['url'],j,gate,i]
                        if tuple(record) in seen:continue
                        seen.add(tuple(record))
                        prices.append(record)
            row['ranges'].append([begin,len(prices)+5])
        rows.append(row)
    if not prices and not allow_empty:
        raise ValueError('Не найдены ценовые ступени. Используйте свежий поиск вместо снимка без breaks.')
    return dict(rows=rows,prices=prices,alts=alternatives,boards=audit['boards'] if audit else 1,
                transit=transit,source_date=min(r['checked'][:10] for r in results if r.get('checked','')[:4].isdigit()),
                vendors=list(NAMES.values()),minima=[l.MIN_ORDER[v] for v in NAMES])
def export(results,audit,target,transit=5,minimum=None,rates=None,extra=None):
    target=Path(target).resolve()
    if target.exists() or target.suffix.lower()!='.xlsx':
        raise ValueError('Укажите новое имя файла .xlsx')
    root=Path(__file__).parent.resolve()
    runtime=Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node'
    node=runtime/'bin/node.exe'
    with tempfile.TemporaryDirectory() as td:
        w=Path(td)
        data=prepare(results,audit,transit)
        data['extra']=extra
        data['minima']=[(minimum or l.MIN_ORDER)[v] for v in NAMES]
        data['rates']=[[min((c/100 for c,name in (rates or {}).get(v,[]) if name==carrier),default=None)
                        for carrier in (l.CARRIERS['cdek'],l.CARRIERS['dellin'])] for v in NAMES]
        (w/'data.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
        subprocess.run([str(node) if node.exists() else 'node','--max-old-space-size=6200',str(root/'calculator.mjs'),str(w),str(runtime if runtime.exists() else root)],check=True,stdout=sys.stderr)
        from excel_finish import finalize
        finalize(w,target)
if __name__=='__main__':
    data=[json.loads(i) for i in Path(sys.argv[1]).read_text(encoding='utf-8-sig').splitlines() if i.strip()]
    audit=l.read_calculator(Path(sys.argv[2])) if sys.argv[2]!='-' else None
    export(data,audit,sys.argv[3])
