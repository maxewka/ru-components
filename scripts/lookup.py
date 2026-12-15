"""Read-only, on-demand component lookup. Prices in RUB."""
import csv, argparse, concurrent.futures, json, os, re, ssl, sys, time, threading
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit, parse_qs
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, Request
from http.cookiejar import CookieJar
from urllib.request import HTTPCookieProcessor

if 'LOCALAPPDATA' in os.environ and not getattr(sys,'frozen',False):
    sys.path.insert(0, str(Path(os.environ['LOCALAPPDATA'])/'Codex/ru-components/lib'))
from bs4 import BeautifulSoup
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) RuComponents/1.0 Safari/537.36'
PL='https://www.platan.ru'
IC='https://www.icdarom.ru'
PR='https://www.promelec.ru'
SY='https://www.symmetron.ru'
EL = 'https://www.elitan.ru'
ES = 'https://www.electronshik.ru'
_quick = threading.local()
QUICK_TIMEOUT = 6.0
QUICK_BUDGET = 14.0
CACHE_TTL = 900

def check(url, host):
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc != urlsplit(host).netloc:
        raise ValueError('Unexpected supplier URL')
    return url

class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check(newurl, req.full_url)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def client(host):
    ctx = getattr(_quick,'context',None)
    if ctx is None:
        ctx = ssl.create_default_context(cafile=str(Path(__file__).with_name('root.pem'))) if host == EL else ssl.create_default_context()
        if hasattr(_quick,'deadline'):
            _quick.context=ctx
    op = build_opener(Redirect(), HTTPSHandler(context=ctx), HTTPCookieProcessor(CookieJar()))
    def read(url, ref=None, form=None):
        headers = {'User-Agent':UA, 'Accept-Language':'ru-RU,ru;q=0.9'}
        if ref:
            headers.update({'Referer':ref,'X-Requested-With':'XMLHttpRequest'})
        payload=urlencode(form).encode() if form else None
        req = Request(check(url,host), payload, headers)
        timeout=18
        if hasattr(_quick,'deadline'):
            timeout=min(QUICK_TIMEOUT, _quick.deadline-time.monotonic())
            if timeout<=0:raise TimeoutError('Истекло время проверки карточек')
        with op.open(req,timeout=timeout) as res:
            data = res.read(24000001)
            if len(data)>24000000:
                raise ValueError('Response too large, narrow the part number')
            return data.decode('cp1251' if host==PL else 'utf-8-sig'), res.url
    def retry(*args):
        if hasattr(_quick,'deadline'):
            if getattr(_quick,'denied',False):
                raise ValueError('Источник приостановлен после отказа в доступе')
            try:
                return read(*args)
            except Exception as exc:
                if getattr(exc,'code',None) in (403,429):
                    _quick.denied=True
                raise
        try:
            return read(*args)
        except TimeoutError:
            time.sleep(2)
            return read(*args)
    return retry

def elitan(mpn, qty, pages):
    url = EL+'/price/index.php?'+urlencode(dict(find=mpn))
    query = dict(t=int(time.time()),find=mpn.upper(),delay='',mfg='all',seenform='y')
    raw,_ = client(EL)(EL+'/price/index_json.php?'+urlencode(query),url)
    doc = json.loads(raw)
    if not isinstance(doc,dict) or not isinstance(doc.get('items'),dict):
        raise ValueError('Не распознан ответ Элитана')
    items = doc['items']['data']
    if items is None and doc['items'].get('count_cur_value')==0:
        items=[]
    rows = []
    for item in items:
        name = item['partname_orig']
        if name.split('@')[0].casefold()!=mpn.casefold():
            continue
        terms = [v for v in item.get('stock') or [] if str(v.get('term_delay')).isdigit()]
        early = min(terms,key=lambda v:int(v['term_delay']),default={})
        price = item.get('min_price')
        rows.append(dict(part=name,brand=item.get('namemfg'),package=item.get('housing'),
            aggregate_qty=item.get('count_stock'),from_rub=price if price and Decimal(str(price))>0 else None,
            earliest_dispatch=early.get('term_delay_string','').strip() or None,
            url=EL+'/price/index.php?'+urlencode(dict(find=name))))
    return dict(search=url,scanned=len(items),reported=doc.get('count_search'),summary=rows,
                note='Независимые показатели. Цена и срок на запрошенную партию не подтверждены.')

def offers(soup,qty,breaks=None):
    result=[]
    for row in soup.select('tr.dms_offer, tr.center_offer'):
        match=re.fullmatch(r'(dms|center)-offer-(\d+)',row.get('id',''))
        if not match:
            raise ValueError('Изменилась нумерация предложений')
        kind,idx=match.groups()
        data=json.loads(soup.find(id=kind+'-json').get_text())[int(idx)]
        stock=int(row.select_one('[data-qty]')['data-qty'])
        step,low,high=int(data['step']),int(data['min']),int(data['max'])
        if step<1 or stock<0 or high>stock or low<1:
            raise ValueError('Проверьте ограничения склада')
        if breaks is not None:
            term=' '.join(row.select_one('.offer-header-dt').stripped_strings)
            for price in data['prices']:
                left=max(low,int(price['min_qty']))
                right=min(high,int(price['max_qty']))
                if left<=right and Decimal(str(price['price']))>0:
                    breaks.append(dict(low=left,high=right,step=step,stock=stock,unit=str(price['price']),term=term))
        n=((max(low,qty)+step-1)//step)*step
        if n>high:
            continue
        tier=next((p for p in data['prices'] if int(p['min_qty'])<=n<=int(p['max_qty'])),None)
        if not tier:
            raise ValueError('Нет цены для рассчитанного количества')
        unit=Decimal(str(tier['price']))
        if unit<=0:
            continue
        prices=[x.get_text(strip=True).replace(',','.').replace(' ','').replace(chr(160),'') for x in row.select('.offer-header-price .currency')]
        if prices and not any(re.fullmatch(r'[0-9.]+',x) and Decimal(x)==unit for x in prices):
            raise ValueError('Цена не совпала с таблицей склада')
        for higher in data['prices']:
            start=int(higher['min_qty'])
            candidate=Decimal(str(higher['price']))
            if n<start<=high and start%step==0 and 0<candidate*start<unit*n:
                if not prices or any(re.fullmatch(r'[0-9.]+',x) and Decimal(x)==candidate for x in prices):
                    result.append(dict(stock=stock,minimum=low,step=step,order_qty=start,
                        unit_rub=str(candidate),total_rub=str(candidate*start),
                        dispatch=' '.join(row.select_one('.offer-header-dt').stripped_strings)))
        result.append(dict(stock=stock,minimum=low,step=step,order_qty=n,
            unit_rub=str(unit),total_rub=str(unit*n),
            dispatch=' '.join(row.select_one('.offer-header-dt').stripped_strings)))
    return sorted(result,key=lambda r:Decimal(r['total_rub']))

def html(raw):
    return BeautifulSoup(raw,'html.parser')

def electronshik(mpn,qty,pages):
    read=client(ES)
    search=ES+'/search?'+urlencode(dict(query=mpn))
    url=search
    cards={}
    scanned=0
    for page in range(1,pages+1):
        raw,current=read(url)
        soup=html(raw)
        url=None
        if soup.select_one('.item-container'):
            cards[current]=soup
            scanned+=1
            break
        cells=soup.select('tr.product-row td[data-name]')
        if not cells and not re.search('ничего не найдено|не найдено|не нашли|Найдено: 0',' '.join(soup.stripped_strings),re.I):
            raise ValueError('Не распознана страница поиска Электронщика')
        scanned+=len(cells)
        for cell in cells:
            if cell['data-name'].strip().casefold()==mpn.casefold():
                link=urljoin(ES,cell.select_one('a.part-name')['href'])
                if urlsplit(link).path.startswith('/item/'):
                    cards[link]=None
        if any(parse_qs(urlsplit(a['href']).query).get('page')==[str(page+1)] for a in soup.select('a[href*="page="]')):
            url=search+'&page='+str(page+1)
        if not url:
            break
        time.sleep(.5)
    results=[]
    for link,card in cards.items():
        rec=dict(url=link)
        if getattr(_quick,'denied',False):break
        if time.monotonic()>=getattr(_quick,'deadline',float('inf')):
            results.append(dict(url=link,error='Истекло время проверки карточек'))
            break
        try:
            if card is None:
                time.sleep(.4)
                card=html(read(link)[0])
            table=card.select_one('#item_offers')
            container=card.select_one('.item-container')
            if not container:
                raise ValueError('Не распознана карточка товара')
            name=container['data-name']
            if name.strip().casefold()!=mpn.casefold():
                continue
            note_es_picture(mpn,card)
            rec.update(part=name,brand=container.get('data-pnid','').removeprefix(name).strip(' ()'))
            if table is None:
                if 'Не поставляется' in container.stripped_strings:
                    rec['status']='Не поставляется'
                    results.append(rec)
                    continue
                raise ValueError('В карточке нет таблицы складов')
            form={k:table['data-'+k] for k in ('item_id_search','query_string','search_brend','weight','deleted')}
            rec.update(part=name,brand=form['search_brend'])
            if table.get('data-curr_code') not in ('RUR','RUB'):
                raise ValueError('Не подтверждена валюта')
            form.update(storage='center',sort='price',sort_price_qty_value=0,changed='true')
            detail=html(read(ES+'/items_storage/getOffers_v2',link,form)[0])
            if not detail.select_one('tr.dms_offer, tr.center_offer'):
                raise ValueError('Нет подтверждённых складских предложений')
            rec['offers']=offers(detail,qty,rec.setdefault('breaks',[]))
        except Exception as exc:
            rec['error']=str(exc)
        results.append(rec)
    return dict(search=search,scanned=scanned,more_pages=bool(url),cards=results)

def clean(t):
    return ' '.join(t.get_text(' ',strip=True).split()) if t else ''

def number(s):
    m=re.search(r'[0-9][0-9 ]*(?:[.,][0-9]+)?',s)
    if not m:
        raise ValueError('Не распознано число: '+s[:50])
    return Decimal(m[0].replace(' ','').replace(',','.'))

def calc(tiers,qty,stock,minimum,step,dispatch,record=None):
    if not tiers or step<1 or minimum<1:
        return []
    low=max(minimum,min(tiers))
    if record is not None:
        levels=sorted(tiers)
        for i,k in enumerate(levels):
            ceiling=min(stock,levels[i+1]-1 if i+1<len(levels) else stock)
            if max(low,k)<=ceiling and tiers[k]>0:
                record.setdefault('breaks',[]).append(dict(low=max(low,k),high=ceiling,stock=stock,step=step,unit=str(tiers[k]),term=dispatch))
    n=((max(qty,low)+step-1)//step)*step
    choices=[]
    # A larger price break may reduce the entire line total.
    for count in sorted({n}|{v for v in tiers if v>n and v%step==0}):
        if count>stock:
            break
        unit=tiers[max(x for x in tiers if x<=count)]
        if unit<=0:
            continue
        choices.append(dict(stock=stock,minimum=low,step=step,order_qty=count,
            unit_rub=str(unit),total_rub=str(unit*count),dispatch=dispatch))
    if not choices:
        return []
    best=min(choices,key=lambda x:Decimal(x['total_rub']))
    return choices[:1]+([best] if best!=choices[0] else [])

def result(url,entries,cards,raw):
    if not entries and not re.search(r'не смогли найти такое сочетание|найдено: 0 товар|нет результатов|0 товаров|поиск не дал|не найдено товаров|ничего не найдено',clean(raw),re.I):
        raise ValueError('Не распознана выдача '+url)
    return dict(search=url,scanned=len(entries),cards=cards,scope='Первая страница')

def platan(mpn,qty,pages):
    url=PL+'/cgi-bin/qwery_i.pl?'+urlencode(dict(code=mpn),encoding='cp1251')
    b=html(client(PL)(url)[0])
    rows=b.select('td.w-35 a.link')
    cards=[]
    for a in rows:
        title=' '.join(a.get_text(strip=True).split())
        if product_heading(title,mpn) is None:
            continue
        name=title[:len(mpn)]
        row=a.find_parent('tr')
        cells=row.find_all('td',recursive=False)
        rec=dict(part=name,brand=clean(cells[0].select_one('small.text-muted')),url=urljoin(PL,a['href']))
        cards.append(rec)
        try:
            available=clean(cells[2])
            rec['availability']=available
            if available.lower()=='под заказ':
                rec['status']='Под заказ, количество не указано'
                continue
            stock=int(number(available))
            reserve=re.search(r'в резерве\s*([\d ]+)',available)
            if reserve:
                stock-=int(number(reserve[1]))
            tiers={int(number(t.find_next_sibling('td').text)):number(clean(t)) for t in cells[3].select('td.font-weight-bold') if '/шт' in clean(t)}
            low=int(row.select_one('input[name=minzakaz]')['value'])
            if not tiers or 'шт' not in available or not row.select_one('input[name=count]'):
                raise ValueError('Нет подтверждённой цены за штуку')
            rec['offers']=calc(tiers,qty,stock,low,1,available,rec)
            rec['note']='Кратность не указана, проверить при выставлении счёта'
        except (ValueError,TypeError,KeyError,AttributeError,IndexError) as e:
            rec['error']=str(e)
    return result(url,rows,cards,b)

def icdarom(mpn,qty,pages):
    url=IC+'/find/?'+urlencode(dict(search=mpn))
    b=html(client(IC)(url)[0])
    rows=b.select('.product-card .product__title a')
    cards=[]
    for a in rows:
        if clean(a).casefold()!=mpn.casefold():
            continue
        row=a.find_parent(class_='product-card')
        lines=[x.strip() for x in row.select_one('.product__desc').stripped_strings]
        def field(label):
            return next((x.partition(':')[2].strip() for x in lines if x.startswith(label)),None)
        rec=dict(part=clean(a),brand=field('Производитель'),package=field('Тип корпуса'),
                 url=urljoin(IC,a['href']),vat='Счёт без НДС')
        cards.append(rec)
        try:
            stock=int(number(clean(row.select_one('.product-span-selection'))))
            step=int(row.select_one('input[data-multiple]')['data-multiple'])
            tiers={int(number(clean(x.select_one('.product-count-from')))):number(clean(x)) for x in row.select('.price-for-product-list') if '₽' in clean(x)}
            rec['offers']=calc(tiers,qty,stock,min(tiers),step,field('Комплектация'),rec)
        except (ValueError,TypeError,KeyError) as e:
            rec['error']=str(e)
    return result(url,rows,cards,b)

_pictures={}
_picture_lock=threading.Lock()
def note_es_picture(mpn,card):
    row=card.select_one('.item-container')
    img=card.select_one('meta[property="og:image"]')
    if not row or row.get('data-name','').strip().upper()!=mpn.upper() or not img:return ''
    src=img.get('content','')
    if src.startswith('https://data.electronshik.ru/ne_images/'):
        with _picture_lock:
            if len(_pictures)>=2500:_pictures.pop(next(iter(_pictures)))
            _pictures['ES:'+mpn.upper()]=src
        return src
    return ''
def note_picture(mpn,link):
    row=link.find_parent(class_='table-list__item')
    img=row.select_one('img.product-img') if row else None
    src=(img.get('data-src') or img.get('src')) if img else ''
    if src and src.startswith('/fs/'):
        with _picture_lock:
            if len(_pictures)>=2500:_pictures.pop(next(iter(_pictures)))
            _pictures[mpn.upper()]=PR+src

def promelec(mpn,qty,pages):
    read=client(PR)
    url=PR+'/search/?'+urlencode(dict(query=mpn))
    raw,current=read(url)
    b=html(raw)
    links=b.select('.table-list__item a.product-preview__title')
    for link in links:
        if clean(link).casefold()==mpn.casefold():note_picture(mpn,link)
    targets={urljoin(PR,a['href']):None for a in links if clean(a).casefold()==mpn.casefold()}
    if '/product/' in urlsplit(current).path and product_heading(clean(b.select_one('h1')),mpn) is not None:
        targets[current]=b
        links=[current]
    cards=[]
    for link,doc in targets.items():
        if getattr(_quick,'denied',False):break
        if time.monotonic()>=getattr(_quick,'deadline',float('inf')):
            cards.append(dict(url=link,error='Истекло время проверки карточек'))
            break
        rec=dict(part=mpn,url=link,offers=[])
        cards.append(rec)
        try:
            if doc is None:
                time.sleep(.4)
                doc=html(read(link)[0])
            crossrefs(doc,rec,mpn)
            for t in doc.select('.param-row'):
                cells=t.select('.param-cell')
                if len(cells)>=2 and clean(cells[0]).rstrip(':') in ('Производитель','Корпус'):
                    rec['brand' if 'Производитель' in clean(cells[0]) else 'package']=clean(cells[1])
            text=clean(doc)
            for key,pattern in [('brand',r'Производитель: (.+?) (?:Производитель входит|Примечание:|Описание|Тип упаковки|В упаковке|Корпус:|Документация)'),('package',r'Корпус: (\S+)')]:
                m=re.search(pattern,text)
                if m and len(m[1])<70:
                    rec[key]=m[1]
            for group in doc.select('.js-product-price-avail .js-accordion-wrap'):
                if not clean(group).startswith('Оптовый склад'):
                    continue
                for row in group.select('li.table-popup-list__item'):
                    tiers={int(v['data-min-qty']):number(clean(row.select_one('[data-index-price="'+v['data-index']+'"]'))) for v in row.select('[data-min-qty]')}
                    if not tiers:
                        continue
                    stock=int(number(clean(row.select_one('.col-table_4 .table-list__counter'))))
                    minimum=int(number(clean(row.select_one('.col-table_6 .table-list__counter'))))
                    term=clean(row.select_one('.col-table_3 .table-list__counter'))
                    rec['offers']+=calc(tiers,qty,stock,minimum,1,term,rec)
            rec['note']='Только оптовый склад, кратность требует проверки'
        except Exception as e:
            rec['error']=str(e)
    return result(url,links,cards,b)

def symmetron(mpn,qty,pages):
    url=SY+'/search/?'+urlencode(dict(q=mpn))
    b=html(client(SY)(url)[0])
    rows=b.select('tr.products-table-preview')
    items=[]
    for row in rows:
        a=row.select_one('td.code a')
        if not a or clean(a).casefold()!=mpn.casefold():
            continue
        items.append(dict(part=clean(a),brand=clean(row.select_one('td.manufacturer')).removeprefix('Производитель '),
            availability=clean(row.select_one('td.availability')).removeprefix('Наличие '),
            price_display=clean(row.select_one('td.price')),url=urljoin(SY,a['href'])))
    r=result(url,rows,[],b)
    r['summary']=items
    return r

SOURCES={fn.__name__:fn for fn in (elitan,electronshik,platan,promelec,icdarom,symmetron)}
MIN_ORDER={'platan':1000,'promelec':500,'icdarom':3000,'electronshik':None}
CARRIERS={'cdek':'СДЭК','dellin':'Деловые линии'}

def brand_key(x):
    k=re.sub(r'[^a-zа-я0-9]','',(x or '').casefold())
    return {'stmicroelectronics':'st','stm':'st','texasinstruments':'ti','onsemiconductor':'ons','onsemi':'ons'}.get(k,k)

def money(kopecks):
    return format(Decimal(int(kopecks))/100,'.2f')

def cents(x):
    value=Decimal(str(x))
    if not value.is_finite() or value<0:
        raise ValueError('Некорректная сумма')
    return int((value*100).to_integral_value(rounding='ROUND_HALF_UP'))

def tie_break(line):
    term=str(line.get('dispatch') or '').lower()
    d=re.match(r'(\d+)\s*дн',term)
    days=0 if 'немедленно' in term or term=='в наличии' else int(d[1]) if d else 100000
    return (line['order_qty'],days)

def eligible(card,record):
    brand=brand_key(card.get('brand'))
    return (not card.get('error') and brand not in ('','none','noname','unknown','неизвестный','na')
            and record['mpn'].casefold()==card['part'].casefold()
            and (not record.get('brand') or brand_key(record['brand'])==brand))

def plan(results,rates,minimum,max_extra=None,choices=None,max_swaps=None):
    from itertools import combinations
    from scipy.optimize import milp,LinearConstraint,Bounds
    from scipy.sparse import coo_matrix
    import numpy as np
    options=[]
    missing=[]
    for i,r in enumerate(results):
        before=len(options)
        record=r
        for r in [record,*(choices or {}).get(record['mpn'],[])]:
            for vendor in minimum:
                for card in r.get(vendor,{}).get('cards',[]):
                    if not eligible(card,r):
                        continue
                    for offer in card.get('offers',[]):
                        if max_extra is not None and (offer['order_qty']-r['requested'])*100>r['requested']*max_extra:
                            continue
                        if offer['stock']>=offer['order_qty']>=r['requested'] and cents(offer['total_rub'])>0:
                            options.append((i,vendor,cents(offer['total_rub']),dict(replaces=record["mpn"] if r is not record else None,mpn=r['mpn'],requested=r['requested'],
                                brand=card.get('brand'),url=card['url'],package=card.get('package'),
                                extra_qty=offer['order_qty']-r['requested'],note=card.get('note'),**offer)))
        r=record
        if before==len(options):
            missing.append(r['mpn'])
    out=dict(city='Санкт-Петербург',buyer='Юридическое лицо',currency='RUB',minimum_rub=minimum,
        unpriced=missing,plans=[],max_extra_pct=max_extra,assumptions='Один склад на строку, одна отправка на поставщика. Счета с НДС, ICdarom без НДС. Срок и корпус проверить отдельно.')
    if missing:
        out['status']='Нет полного расчёта. Отсутствуют цены на часть позиций.'
        return out
    # Equal invoice totals at the same vendor: prefer less overbuy and earlier dispatch.
    unique={}
    for option in sorted(options,key=lambda o:tie_break(o[3])):
        unique.setdefault((*option[:3],option[3]['mpn']),option)
    options=list(unique.values())
    sellers=sorted({x[1] for x in options})
    for count in range(1,min(len(sellers),len(results))+1):
        for subset in combinations(sellers,count):
            pool=[x for x in options if x[1] in subset]
            n=len(results)
            if len({x[0] for x in pool})<n:
                continue
            # One offer per BOM row. Each selected seller must reach its invoice minimum.
            ri=[];ci=[];values=[]
            for j,(i,v,c,_) in enumerate(pool):
                ri.extend([i,n+subset.index(v)])
                ci.extend([j,j])
                values.extend([1,c])
            lower=[1]*n+[max(1,cents(minimum[v] or 0)) for v in subset]
            upper=[1]*n+[np.inf]*count
            # A shared replacement must not consume the same stock twice.
            groups={}
            swap_cols=[]
            for j,(i,v,c,line) in enumerate(pool):
                if line['replaces']:
                    groups.setdefault(line['mpn'].upper(),[]).append(j)
                    swap_cols.append(j)
            def limit(cols,bound):
                ri.extend([len(lower)]*len(cols))
                ci.extend(cols)
                values.extend([1]*len(cols))
                lower.append(0)
                upper.append(bound)
            for cols in groups.values():
                if len({pool[j][0] for j in cols})>1:
                    limit(cols,1)
            if max_swaps is not None and swap_cols:
                limit(swap_cols,max_swaps)
            A=coo_matrix((values,(ri,ci)),shape=(len(lower),len(pool))).tocsc()
            constraints=LinearConstraint(A,lower,upper)
            # One kopeck outweighs any number of substitutions. Break ties in favour of originals.
            cost=[x[2]*(n+1)+int(bool(x[3]['replaces'])) for x in pool]
            sol=milp(cost,integrality=1,bounds=Bounds(0,1),constraints=constraints,
                     options={'mip_rel_gap':0.0,'time_limit':10})
            if sol.status==2:
                continue
            if not sol.success:
                raise RuntimeError(sol.message)
            chosen=[x for x,take in zip(pool,sol.x) if take>.5]
            if len(chosen)!=n or len({o[0] for o in chosen})!=n:
                raise RuntimeError('Нарушена полнота решения')
            for v in subset:
                if sum(x[2] for x in chosen if x[1]==v)<max(1,cents(minimum[v] or 0)):
                    raise RuntimeError('Не выполнен минимум счёта')
            total=sum(x[2] for x in chosen)
            orders={}
            delivery=0
            unknown=[]
            for v in subset:
                lines=[x for x in chosen if x[1]==v]
                cost,carrier=min(rates.get(v,[(None,None)]))
                if cost is None:
                    unknown.append(v)
                else:
                    delivery+=cost
                orders[v]=dict(items_rub=money(sum(x[2] for x in lines)),carrier=carrier,
                    shipping_rub=money(cost) if cost is not None else None,
                    vat='Без НДС' if v=='icdarom' else 'С НДС',lines=[x[3] for x in lines])
            out['plans'].append(dict(orders=orders,swaps=sum(bool(x[3]['replaces']) for x in chosen),parts_rub=money(total),unknown_shipping=unknown,
                total_rub=money(total+delivery) if not unknown else None,
                check_minimum=[v for v in subset if minimum[v] is None]))
    plans=out['plans']
    plans.sort(key=lambda t:(t['total_rub'] is None,Decimal(t['total_rub'] or t['parts_rub']),len(t['orders'])))
    if not plans:
        out['status']='Нет полной корзины с учётом минимумов заказа'
        return out
    singles=[t for t in plans if len(t['orders'])==1]
    if singles:
        base=min(singles,key=lambda t:Decimal(t['parts_rub']))
        out['reference_supplier']=next(iter(base['orders']))
        for t in plans:
            t['shipping_difference_limit_rub']=money(cents(base['parts_rub'])-cents(t['parts_rub']))
    for t in plans:
        t['extra_units']=sum(line['extra_qty'] for order in t['orders'].values() for line in order['lines'])
    for candidate in plans:
        candidate['large_overbuy']=[line['mpn'] for order in candidate['orders'].values()
            for line in order['lines'] if line['extra_qty']>=line['requested']]
    out['status']='Сравнение с доставкой неполное' if any(t['unknown_shipping'] for t in plans) else 'По указанным тарифам'
    if plans[0]['total_rub'] is not None:
        out['best_quoted_rub']=plans[0]['total_rub']
    return out

def read_calculator(path):
    """Read the purchasing calculator offline. Never evaluate arbitrary workbook formulas."""
    import openpyxl
    book=openpyxl.load_workbook(path,read_only=True,keep_links=False)
    try:
        tables=[]
        for sheet in book:
            header=next(sheet.iter_rows(min_row=5,max_row=5,max_col=20,values_only=True),())
            if header and all(str(header[i]).strip()==name for i,name in
                    [(2,'Позиция'),(4,'Количество'),(7,'Наименование'),(18,'Наименование'),(19,'Количество')]):
                tables.append(sheet)
        if len(tables)!=1:
            raise ValueError('Ожидается один лист калькулятора с заголовками в строке 5 и закупкой в S:T')
        sheet=tables[0]
        def integer(x,where,low=1):
            if type(x) not in (int,float) or int(x)!=x or x<low:
                raise ValueError(f'{where} — требуется целое число от {low}')
            return int(x)
        batch=integer(sheet['Q4'].value,'Q4')
        through=sheet['M2'].value
        def ident(x):
            if type(x) in (float,int):
                if int(x)!=x or not 0<x<10**15:
                    raise ValueError('Ненадёжный числовой артикул')
                return str(int(x))
            return str(x or '').strip()
        rows=[]
        for i,r in enumerate(sheet.iter_rows(min_row=6,max_col=20,values_only=True),6):
            if all(r[j] is None for j in (2,4,7,18)) and (r[19] is None or str(r[19]).startswith('=')):
                continue
            item=dict(row=i,refs=ident(r[2]),spec=ident(r[7]),mpn=ident(r[18]),
                      alternatives=[ident(z) for z in r[8:11] if z],issues=[],notes=[])
            rows.append(item)
            issues=item['issues']
            for col,reference in [('P',f'E{i}'),('Q','Q4'),('F',f'E{i}*Q4'),('T',f'P{i}*Q{i}+O{i}')]:
                val=r[ord(col)-65]
                if not str(val).startswith('=') or re.sub(r'[$\s]','',str(val)[1:].upper()) not in (
                        reference, f'(P{i}*Q{i})+O{i}' if col=='T' else reference):
                    issues.append(f'Проверить выражение {col}{i}')
            try:
                per=integer(r[4],f'E{i}')
                extra=integer(through if str(r[14]).replace('$','')=='=M2' else r[14],f'O{i}',0)
                item.update(per_board=per,base=per*batch,reserve=extra,requested=per*batch+extra)
                refs=[s.strip() for s in item['refs'].split(',') if s.strip()]
                if len(refs)!=per or len(set(refs))!=per:
                    issues.append('Проверить количество позиционных обозначений')
            except ValueError as exc:
                issues.append(str(exc))
            spec=item['spec'].upper()
            name=item['mpn'].upper()
            if not re.fullmatch(r'(?=.*[0-9])[\w./+,\[\]()#@-]{2,100}',name) or '://' in name or name.startswith(('=','@')):
                issues.append('Проверить артикул перед отправкой')
            if name!=spec:
                if name.isdecimal() and spec.startswith(name+' '):
                    item['notes'].append('Числовой артикул, сверить производителя по суффиксу в H')
                else:
                    issues.append('Разные артикулы в H и S')
        if not rows:
            raise ValueError('Нет строк для закупки')
        seen={}
        for item in rows:
            for ref in {x.strip() for x in item['refs'].split(',') if x.strip()}:
                if ref in seen:
                    for current in (seen[ref],item):
                        current['issues'].append('Повтор обозначения '+ref)
                seen[ref]=item
        return dict(sheet=sheet.title,boards=batch,positions=len(rows),rows=rows,
            totals={k:sum(r[k] for r in rows) if all(k in r for r in rows) else None
                    for k in ('per_board','base','reserve','requested')},
            blocked=[r['row'] for r in rows if r['issues']])
    finally:
        book.close()

def assess(results,rates,minimum,max_extra):
    priced=[]
    missing=[]
    blocked=[]
    for r in results:
        if r.get('issues'):
            blocked.append({k:r.get(k) for k in ('row','spec','mpn','issues')})
            continue
        cards=[c for v in minimum for c in r.get(v,{}).get('cards',[]) if not c.get('error')]
        matching=[c for c in cards if eligible(c,r)]
        available=[o for c in matching for o in c.get('offers',[]) if o['stock']>=o['order_qty']>=r['requested'] and cents(o['total_rub'])>0]
        if any(max_extra is None or 100*(o['order_qty']-r['requested'])<=max_extra*r['requested'] for o in available):
            priced.append(r)
            continue
        reason=('Лишние штуки сверх лимита' if available else 'Нет предложения на партию' if matching else
                'Другой или неизвестный изготовитель' if cards else 'Только справочные данные' if any(r.get(v,{}).get('summary') for v in SOURCES)
                else 'Нет подтверждённого совпадения')
        missing.append(dict(mpn=r['mpn'],reason=reason,requested=r['requested'],
            sources_with_errors=[v for v in SOURCES if r.get(v,{}).get('error') or any(c.get('error') for c in r.get(v,{}).get('cards',[]))]))
    report=dict(count=len(results),priced=len(priced),blocked=blocked,unpriced=[x['mpn'] for x in missing],
                gaps=missing,plans=[],status='Нет расчёта всей спецификации')
    if not priced:
        return report
    basket=plan(priced,rates,minimum,max_extra)
    if missing or blocked:
        report['partial']=basket
    else:
        report.update(basket)
    return report

def scan(results,names,pages):
    # One sequential queue per vendor so a slow card cannot stall the other sites.
    def worker(name):
        stopped=False
        for r in results:
            if r.get('issues'):
                continue
            if stopped:
                r[name]=dict(error='Источник приостановлен после отказа в доступе')
                continue
            start=time.monotonic()
            try:
                d=SOURCES[name](r['mpn'],r['requested'],pages)
            except Exception as exc:
                d=dict(error=str(exc))
            stopped=any(re.search(r'HTTP Error (403|429)',str(x.get('error',''))) for x in [d,*d.get('cards',[])])
            d['checked']=datetime.now().astimezone().isoformat(timespec='seconds')
            r[name]=d
            if r is not results[-1]:
                time.sleep(max(.1,2.1-(time.monotonic()-start)))
    with concurrent.futures.ThreadPoolExecutor(len(names)) as pool:
        list(pool.map(worker,names))


def _denial(d):
    return any(re.search('HTTP Error (403|429)|Источник приостановлен',str(v.get('error','')))
               for v in [d,*d.get('cards',[])])

def _incomplete(d):
    missing=('Нет подтверждённых складских предложений','Нет подтверждённой цены за штуку')
    return any(v.get('error') and v['error'] not in missing for v in [d,*d.get('cards',[])])

def quick_scan(results,names,folder,refresh=False,progress=None):
    """Bounded first-page catalogue lookup. Each vendor keeps one polite queue.

    Only definitive responses enter the 15-minute cache. Cache hits preserve
    the original check time. Refresh never backfills with stale stock on error.
    """
    import hashlib,tempfile
    start=time.monotonic()
    names=list(dict.fromkeys(names))
    active=[r for r in results if not r.get('issues')]
    cache=Path(folder)/'quote-cache-v1'
    lock=threading.Lock()
    stats=dict(done=0,total=len(active)*len(names),source='',cached=0,errors=0,elapsed=0.0)
    if progress:progress(stats.copy())
    def save(path,obj):
        temp=None
        try:
            path.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as file:
                temp=Path(file.name)
                json.dump(obj,file,ensure_ascii=False,allow_nan=False)
            temp.replace(path)
        except (ValueError,OSError,TypeError):
            if temp is not None:
                try:temp.unlink(missing_ok=True)
                except OSError:pass
    def load(path):
        try:
            data=json.loads(path.read_text(encoding='utf-8'))
            date=datetime.fromisoformat(data['checked'])
            if date.tzinfo and 0<=time.time()-date.timestamp()<CACHE_TTL and not _incomplete(data):
                return data
        except (ValueError,TypeError,KeyError,AttributeError,OSError,OverflowError):
            pass
    def worker(name):
        if name not in SOURCES:raise ValueError('Неизвестный поставщик')
        pause=cache/(name+'.pause')
        try:stopped=float(pause.read_text(encoding='utf-8'))>time.time()
        except (OSError,ValueError):stopped=False
        next_request=0
        for r in active:
            key=json.dumps([name,r['mpn'].upper(),r['requested']],ensure_ascii=False).encode()
            path=cache/(hashlib.sha256(key).hexdigest()+'.json')
            d=None if refresh else load(path)
            cached=d is not None
            if stopped and not cached:
                d=dict(error='Источник приостановлен после отказа в доступе')
            elif not cached:
                remaining=next_request-time.monotonic()
                if remaining>0:time.sleep(remaining)
                next_request=time.monotonic()+2.1
                _quick.deadline=time.monotonic()+QUICK_BUDGET
                try:
                    d=SOURCES[name](r['mpn'],r['requested'],1)
                except Exception as exc:
                    d=dict(error=str(exc) or type(exc).__name__)
                stopped=_denial(d) or getattr(_quick,'denied',False)
                if stopped:save(pause,time.time()+900)
                d['checked']=datetime.now().astimezone().isoformat(timespec='seconds')
                if not stopped and not _incomplete(d):save(path,d)
            r[name]=d
            with lock:
                stats['done']+=1
                stats['cached']+=int(cached)
                stats['errors']+=int(_incomplete(d))
                stats['source']=name
                stats['elapsed']=round(time.monotonic()-start,3)
                if progress:progress(stats.copy())
    if active and names:
        with concurrent.futures.ThreadPoolExecutor(len(names)) as pool:
            list(pool.map(worker,names))
    for r in active:
        dates=[r[v]['checked'] for v in names if r[v].get('checked')]
        if dates:r['checked']=min(dates,key=lambda x:datetime.fromisoformat(x).timestamp())
    return stats

def quick_alternatives(results,names,folder,refresh=False,progress=None):
    """Fetch only explicit BOM and approved alternatives, no broad discovery."""
    pending={}
    vendors=[v for v in names if v in MIN_ORDER and not any(_denial(r.get(v,{})) for r in results)]
    for r in results:
        if r.get('issues'):continue
        desc,candidates=analog_candidates(r,0)
        r['original_description']=desc
        r['analog_status']='Только явно заданные кандидаты'
        r['analog_quotes']=candidates
        for alt in candidates:
            key=alt['mpn'],r['requested']
            alt['quote']=pending.setdefault(key,dict(mpn=key[0],requested=key[1],
                checked=datetime.now().astimezone().isoformat(timespec='seconds')))
    stats=quick_scan(list(pending.values()),vendors,folder,refresh,progress)
    for r in results:
        for alt in r.get('analog_quotes',[]):
            if not r.get('checked') or r['checked']>alt['quote']['checked']:
                r['checked']=alt['quote']['checked']
    return stats


def product_heading(title,mpn):
    """Match the entire model before the comma introducing the description."""
    if not mpn or title[:len(mpn)].casefold()!=mpn.casefold():return None
    tail=title[len(mpn):].lstrip()
    if not tail:return ''
    if tail.startswith(',') and (len(tail)==1 or not tail[1].isdigit()):
        return tail[1:].strip()
    return None

def crossrefs(doc,rec,mpn):
    description=product_heading(clean(doc.select_one('h1')),mpn)
    if description is None:return
    rec['description']=description
    rec['crossrefs']=[]
    for a in doc.select('#blockanalogs a.product-preview__title[title]'):
        row=a.find_parent(class_='table-list__item')
        if not row:
            continue
        rec['crossrefs'].append(dict(mpn=a['title'].strip(),description=clean(a.parent.select_one('.product-preview__code')),
            kind=clean(a.select_one('.analogg-badge')),url=urljoin(PR,a['href'])))

def specs(desc):
    """Conservative comparison in ohms, farads, henries, watts and volts."""
    # Prefix case matters: 1 MΩ and 1 mΩ differ by nine orders of magnitude.
    desc=re.sub(r'(?<=\d)\s*[MМ](?:[Оо][Мм]|[Oo][Hh][Mm][Ss]?|Ω)(?!\w)',' megaohm',desc)
    desc=re.sub(r'(?<=\d)\s*[mм](?:[Оо][Мм]|[Oo][Hh][Mm][Ss]?|Ω)(?!\w)',' milliohm',desc)
    desc=re.sub(r'(?<=\d)\s*[kкКK]Ω',' kohm',desc).replace('Ω',' ohm')
    s=desc.lower().replace(',','.').replace('µ','u').replace('μ','u')
    def find(pattern):
        m=re.search(pattern,s)
        return m[1] if m else None
    def physical(unit,scale):
        m=re.search(r'(?<![\d.])(\d+(?:\.\d+)?)\s*('+unit+r')(?![а-яa-z])',s)
        return float(Decimal(m[1])*Decimal(str(scale.get(m[2],1)))) if m else None
    case=find(r'(?<!\d)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)')
    tol=find(r'±\s*(\d+(?:\.\d+)?)\s*%')
    base=dict(case=case,tol_pct=float(tol) if tol else None)
    if 'резистор' in s and 'терморезистор' not in s and 'варистор' not in s:
        return dict(base,family='R',ohm=physical('megaohm|milliohm|ком|ом|kohms?|ohms?',{'megaohm':1e6,'milliohm':.001,'ком':1e3,'kohm':1e3,'kohms':1e3}),
            W=physical('мвт|вт|mw|w',{'мвт':.001,'mw':.001}))
    if 'конденсатор' in s:
        dielectric=find(r'\b(x7r|x5r|x7s|x6s|np0|npo|c0g|y5v|z5u)\b')
        return dict(base,family='C',F=physical('мкф|нф|пф|uf|nf|pf',{'мкф':1e-6,'нф':1e-9,'пф':1e-12,'uf':1e-6,'nf':1e-9,'pf':1e-12}),
            dielectric='C0G' if dielectric in ('np0','npo','c0g') else dielectric,
            V=physical('в|v',{}),construction='MLCC' if 'керамич' in s and 'smd' in s else None)
    if 'индуктивност' in s or 'дроссель' in s:
        return dict(base,family='L',current_A=physical('ма|ma|а|a',{'ма':.001,'ma':.001}),
            dcr_ohm=physical('milliohm|ом|ohm',{'milliohm':.001}),H=physical('мкгн|нгн|мгн|uh|nh|mh',{'мкгн':1e-6,'нгн':1e-9,'мгн':1e-3,'uh':1e-6,'nh':1e-9,'mh':1e-3}))
    return {}

def check_pair(left,right):
    x,y=specs(left),specs(right)
    different=[]
    missing=[]
    if not x or not y:
        return 'review',['Проверить характеристики и выводы по документации']
    if x['family']!=y['family']:
        return 'reject',['Разные типы компонентов']
    for k,v in x.items():
        w=y.get(k)
        if v is None or w is None:
            missing.append(k)
        elif (w<v if k in ('V','W','current_A') else w>v if k in ('tol_pct','dcr_ohm') else w!=v):
            different.append(f'{k} {v} → {w}')
    if different:
        return 'reject',different
    if missing or x['family']=='L':
        return 'review',missing+(['Габариты, площадки, Isat, Irms, DCR, экран'] if x['family']=='L' else [])
    return 'screened',['Сверить документацию и режим работы в схеме']

def analog_candidates(record,limit):
    pool={}
    def add(part,origin,description='',url=''):
        part=part.strip().upper()
        if part==record['mpn'].upper() or not re.fullmatch(r'(?=.*[0-9])[A-ZА-Я0-9][A-ZА-Я0-9_./+,\[\]()#-]{1,99}',part):
            return
        pool.setdefault(part,dict(mpn=part,origin=origin,description=description,url=url))
    for mpn in record.get('alternatives',[]):
        add(re.sub(r'\s+(KLS|LTL)$','',mpn.strip(),flags=re.I),'BOM')
    cards=record.get('promelec',{}).get('cards',[])
    desc=next((c['description'] for c in cards if c.get('description')),'')
    if limit==0:
        return desc,list(pool.values())
    choices=[]
    for c in cards:
        for alt in c.get('crossrefs',[]):
            rating=check_pair(desc,alt['description'])[0]
            choices.append(({'screened':0,'review':1,'reject':2}[rating],alt))
    for rating,alt in sorted(choices,key=lambda a:a[0]):
        if sum(i['origin']!='BOM' for i in pool.values())>=limit:
            break
        add(alt['mpn'],alt['kind'] or 'Каталог',alt['description'],alt['url'])
    # Generate a search key only. Manufacturer codes are not proof of equivalence.
    a=specs(desc)
    if a.get('family')=='R' and a['case'] in ('0402','0603','0805','1206') and a['ohm'] and a['tol_pct'] in (1,5):
        val=Decimal(str(a['ohm']))
        symbol,div=('M',1000000) if val>=1000000 else ('K',1000) if val>=1000 else ('R',1)
        n=format((val/div).normalize(),'f')
        code=n.replace('.',symbol) if '.' in n else n+symbol
        add('RC'+a['case']+('F' if a['tol_pct']==1 else 'J')+'R-07'+code+'L','По номиналу')
    # A family lookup is only a lead. Pinout and thresholds must be checked for the exact vendor.
    logic=re.fullmatch(r'SN(74LVC1G(?:00|02|04|08|14|32|86|125|126))DBV[RT]',record['mpn'].upper())
    if logic:
        for ending in ('GV','GV,125'):
            add(logic[1]+ending,'Проверить корпус и распиновку логики')
    return desc,list(pool.values())

def basket_checks(results,report,rates,minimum,cap):
    # Re-optimise each substitution independently. Never insert one into the approved BOM.
    plans=report.get('partial',report).get('plans',[])
    if not plans:
        return
    by_part={r['mpn']:r for r in results if not r.get('issues')}
    included={line['mpn'] for order in plans[0]['orders'].values() for line in order['lines']}
    priced=[r for r in by_part.values() if r['mpn'] in included]
    for row in report['alternatives']:
        key=row['mpn']
        if key not in included:
            continue
        quotes={a['mpn']:a['quote'] for a in by_part[key].get('analog_quotes',[])}
        for item in row['candidates']:
            part=item['mpn']
            if item['technical']!='screened' or Decimal(item.get('saving_before_shipping_rub','0'))<=0:
                continue
            if part in by_part:
                item['basket_note']='Кандидат уже есть в BOM. Объединить потребность и запросить цену заново.'
                continue
            def solve_single(field):
                before=min(plans,key=lambda p:(cents(p[field]),len(p['orders']),p['extra_units']))
                makers={line['mpn']:line['brand'] for order in before['orders'].values() for line in order['lines']}
                changed=[quotes[part] if r['mpn']==key else dict(r,brand=makers[r['mpn']]) for r in priced]
                return before,plan(changed,rates,minimum,cap)['plans']
            field='total_rub' if all(p['total_rub'] is not None for p in plans) else 'parts_rub'
            before,after=solve_single(field)
            if field=='total_rub' and any(p['total_rub'] is None for p in after):
                field='parts_rub'
                before,after=solve_single(field)
            complete=field=='total_rub'
            if not after:
                item['basket_note']='Нет корзины с учётом минимальных счетов'
                continue
            new=min(after,key=lambda p:Decimal(p[field]))
            def selected(p,m):
                return next(dict(supplier=v,**line) for v,o in p['orders'].items() for line in o['lines'] if line['mpn']==m)
            item['basket']=dict(scope=len(included),with_shipping=complete,
                delta_rub=money(cents(before[field])-cents(new[field])),
                before_rub=before[field],after_rub=new[field],
                before_vendors=list(before['orders']),after_vendors=list(new['orders']),
                before=selected(before,key),after=selected(new,part),
                check_minimum=sorted(set(before['check_minimum']+new['check_minimum'])))

def parametric(desc,limit):
    facts=specs(desc)
    family=facts.get('family')
    def decimal(x):
        return format(Decimal(str(x)).normalize(),'f')
    if family=='L' and facts.get('H'):
        h=Decimal(str(facts['H']))
        key=decimal(h*10**9)+'нГн' if h<Decimal('1e-6') else decimal(h*10**6)+'мкГн'
        amps=re.search(r'(\d+(?:[.,]\d+)?)\s*[АA](?![A-Za-zА-Яа-я])',desc)
        if amps:
            key+=' '+amps[1].replace(',','.')+'А'
        elif facts.get('case'):
            key+=' '+facts['case']
    elif family=='R' and facts.get('case') and facts.get('ohm'):
        ohms=Decimal(str(facts['ohm']))
        key=facts['case']+' '+(decimal(ohms/1000)+'кОм' if ohms>=1000 else decimal(ohms)+'Ом')
    elif family=='C' and facts.get('case') and facts.get('F') and facts.get('dielectric'):
        key=facts['case']+' '+decimal(Decimal(str(facts['F']))*10**6)+'мкФ '+facts['dielectric']
    else:
        return []
    doc=html(client(PR)(PR+'/search/?'+urlencode(dict(query=key)))[0])
    rows=[]
    for a in doc.select('.table-list__item a.product-preview__title'):
        text=clean(a.parent.select_one('.product-preview__code'))
        if specs(text).get('family')==family and check_pair(desc,text)[0]!='reject':
            rows.append(dict(mpn=a.get('title') or clean(a),kind='По параметрам',description=text,url=urljoin(PR,a['href'])))
    return rows[:limit+1]

def discover(results,names,pages,limit,notify=None,quote=None):
    pending={}
    blocked={v for v in names if any(re.search('HTTP Error (403|429)|Источник приостановлен',str(d.get('error','')))
             for r in results for d in [r.get(v,{}),*r.get(v,{}).get('cards',[])])}
    vendors=[v for v in names if v in MIN_ORDER and v not in blocked]
    for pos,r in enumerate(results):
        if notify:notify(pos,len(results),r["mpn"])
        if r.get('issues'):
            continue
        if not vendors:
            r['analog_status']='Запрошен только справочный источник'
            continue
        desc,candidates=analog_candidates(r,limit)
        if 'promelec' in vendors and (specs(desc).get('family')=='L' or not candidates):
            try:
                more=parametric(desc,limit)
                if more:
                    r['promelec']['cards'][0].setdefault('crossrefs',[]).extend(more)
                    desc,candidates=analog_candidates(r,limit)
            except Exception as exc:
                r['analog_error']=str(exc)
                if re.search('HTTP Error (403|429)',str(exc)):
                    vendors.remove('promelec')
        r['analog_status']='Поиск выполнен' if candidates else 'Нет кандидатов в доступных источниках'
        r['original_description']=desc
        r['analog_quotes']=candidates
        for alt in candidates:
            key=(alt['mpn'],r['requested'])
            alt['quote']=pending.setdefault(key,dict(mpn=key[0],requested=key[1],checked=datetime.now().astimezone().isoformat(timespec='seconds')))
    if pending and vendors:
        if quote:return quote(list(pending.values()),vendors)
        scan(list(pending.values()),vendors,pages)

def cheapest(record,cap):
    choices=[]
    for v in MIN_ORDER:
        for card in record.get(v,{}).get('cards',[]):
            if not eligible(card,record):
                continue
            for offer in card.get('offers',[]):
                n=offer['order_qty']
                if not record['requested']<=n<=offer['stock'] or cents(offer['total_rub'])<=0:
                    continue
                if cap is not None and 100*(n-record['requested'])>cap*record['requested']:
                    continue
                choices.append(dict(supplier=v,brand=card['brand'],url=card['url'],**offer))
    return min(choices,key=lambda x:(cents(x['total_rub']),tie_break(x)),default=None)

def compare_alternatives(results,cap,minimum):
    review=[]
    for r in results:
        if r.get('issues'):
            continue
        original=cheapest(r,cap)
        row=dict(mpn=r['mpn'],requested=r['requested'],original=original,
                 status=r.get('analog_status','Снимок без поиска аналогов'),candidates=[])
        if r.get('analog_error'):
            row['error']=r['analog_error']
        review.append(row)
        for alt in r.get('analog_quotes',[]):
            q=alt['quote']
            best=cheapest(q,cap)
            desc=next((c['description'] for c in q.get('promelec',{}).get('cards',[]) if c.get('description')),alt['description'])
            state,notes=check_pair(r['original_description'],desc)
            if alt['description'] and check_pair(r['original_description'],alt['description'])[0]=='reject':
                state,notes=check_pair(r['original_description'],alt['description'])
            if state=='screened' and alt['origin']=='Функциональный аналог':
                state,notes='review',['Поставщик указывает только функциональное сходство']
            if state=='screened' and r.get('brand'):
                state,notes='review',['Проверить разрешение на смену артикула и производителя']
            if not specs(r['original_description']) and re.match(r'^(?:SN)?74|^(?:LM|TL|TPS|BD|RY|IMP)[0-9]',r['mpn']):
                notes=['Проверить изготовителя, корпус, распиновку, функцию, питание, пороги, ток, быстродействие и запуск']
            if state=='screened' and alt['origin']=='По номиналу' and not desc:
                state,notes='review',['Проверить номинал и исполнение']
            item=dict(mpn=alt['mpn'],origin=alt['origin'],source=alt['url'],technical=state,checks=notes,
                original_specs=specs(r['original_description']),candidate_specs=specs(desc),candidate=best,
                errors={v:q[v]['error'] for v in MIN_ORDER if v in q and q[v].get('error')})
            if best:
                item['minimum_order_rub']=minimum[best['supplier']]
                item['standalone_minimum_met']=None if item['minimum_order_rub'] is None else cents(best['total_rub'])>=cents(item['minimum_order_rub'])
            if best and original and state!='reject':
                item['saving_before_shipping_rub']=money(cents(original['total_rub'])-cents(best['total_rub']))
                item['dispatch_comparison']=[original.get('dispatch'),best.get('dispatch')]
                item['unit_cheaper']=Decimal(best['unit_rub'])<Decimal(original['unit_rub'])
            row['candidates'].append(item)
        row['candidates'].sort(key=lambda a:Decimal(a.get('saving_before_shipping_rub','-Infinity')),reverse=True)
    return review


def lead_days(vendor,term):
    """Only explicit dispatch promises. Stock, picking time and inbound dates are different."""
    if vendor!='electronshik':
        return None
    t=' '.join(str(term or '').lower().split())
    m=re.fullmatch(r'(\d+)(?:\s*[-–]\s*(\d+))?\s*дн\.?(?: немедленно)?',t)
    return int(m[2] or m[1]) if m else None

def dispatch_scope(results,days):
    from copy import deepcopy
    if days is None:
        return results,{}
    rows=deepcopy(results)
    excluded={}
    def restrict(r):
        for v in MIN_ORDER:
            for card in r.get(v,{}).get('cards',[]):
                keep=[]
                for offer in card.get('offers',[]):
                    d=lead_days(v,offer.get('dispatch'))
                    if d is not None and d<=days:
                        keep.append(offer)
                    else:
                        reason='unknown' if d is None else 'late'
                        stats=excluded.setdefault(v,dict(unknown=0,late=0))
                        stats[reason]+=1
                card['offers']=keep
    seen=set()
    for r in rows:
        restrict(r)
        for alt in r.get('analog_quotes',[]):
            if id(alt['quote']) not in seen:
                restrict(alt['quote'])
                seen.add(id(alt['quote']))
    return rows,excluded

def joint_scenario(results,report,rates,minimum,cap,max_swaps):
    base=report.get('partial',report).get('plans',[])
    if not base:
        return dict(status='Нет сопоставимой исходной корзины')
    scope={line['mpn'] for order in base[0]['orders'].values() for line in order['lines']}
    priced=[r for r in results if not r.get('issues') and r['mpn'] in scope]
    all_parts={r['mpn'].upper() for r in results}
    alternatives={row['mpn']:{a['mpn'] for a in row['candidates']
                    if a['technical']=='screened' and a['candidate']} for row in report['alternatives']}
    choices={}
    for r in priced:
        key=r['mpn']
        for a in r.get('analog_quotes',[]):
            q=a['quote']
            if (not r.get('brand') and a['mpn'] in alternatives[key] and q['mpn']==a['mpn']
                    and q['mpn'].upper() not in all_parts and q['requested']==r['requested']):
                choices.setdefault(key,[]).append(q)
    if not choices or max_swaps==0:
        return dict(status='Нет доступных замен в заданных пределах',scope=len(scope),changes=[],delta_rub='0.00')
    # Compare one immutable baseline. Manufacturer changes are not free substitutions.
    def rank(p):
        return (cents(p[field]),p.get('swaps',0),len(p['orders']),p['extra_units'])
    def solve(field_name):
        baseline=min(base,key=lambda p:(cents(p[field_name]),len(p['orders']),p['extra_units']))
        makers={line['mpn']:line['brand'] for order in baseline['orders'].values() for line in order['lines']}
        locked=[dict(r,brand=makers[r['mpn']]) for r in priced]
        return baseline,plan(locked,rates,minimum,cap,choices,max_swaps)['plans']
    field='total_rub' if all(p['total_rub'] is not None for p in base) else 'parts_rub'
    old,new=solve(field)
    if field=='total_rub' and any(p['total_rub'] is None for p in new):
        field='parts_rub'
        old,new=solve(field)
    if not new:
        raise RuntimeError('Потеряна допустимая исходная корзина')
    with_shipping=field=='total_rub'
    best=min(new,key=rank)
    def index(p):
        return {x.get('replaces') or x['mpn']:dict(supplier=v,**x) for v,d in p['orders'].items() for x in d['lines']}
    a,b=index(old),index(best)
    if set(a)!=scope or set(b)!=scope or cents(best[field])>cents(old[field]):
        raise RuntimeError('Несопоставимые варианты закупки')
    changes=[]
    for key in sorted(scope):
        if b[key]['mpn']==key and brand_key(b[key]['brand'])!=brand_key(a[key]['brand']):
            raise RuntimeError('Смена производителя вне проверяемых замен')
        if a[key]==b[key]:
            continue
        changes.append(dict(original=key,before=a[key],after=b[key],substitution=b[key]['mpn']!=key,
                        parts_delta_rub=money(cents(a[key]['total_rub'])-cents(b[key]['total_rub']))))
    def summary(p):
        lines=[(v,x) for v,o in p['orders'].items() for x in o['lines']]
        days=[lead_days(v,x.get('dispatch')) for v,x in lines]
        return dict(items_rub=p['parts_rub'],total_rub=p['total_rub'],extra_units=p['extra_units'],
                    orders={v:{k:item for k,item in o.items() if k!='lines'} for v,o in p['orders'].items()},
                    check_minimum=p['check_minimum'],unknown_shipping=p['unknown_shipping'],
                    unknown_dispatch=days.count(None),longest_known_dispatch_days=max((d for d in days if d is not None),default=None))
    if len({x['mpn'].upper() for x in b.values()})!=len(scope):
        raise RuntimeError('Одна позиция использована дважды')
    if sum(cents(x['total_rub']) for x in b.values())!=cents(best['parts_rub']):
        raise RuntimeError('Ошибка в сумме совместной корзины')
    return dict(status='Сценарий для инженерной проверки. Исходная BOM сохранена',scope=len(scope),
                partial=len(scope)!=len(results),max_swaps=max_swaps,swaps=best.get('swaps',0),
                with_shipping=with_shipping,delta_rub=money(cents(old[field])-cents(best[field])),
                before=summary(old),after=summary(best),changes=changes)

def evaluate(results,rates,minimum,cap,days=None,swaps=None):
    filtered,excluded=dispatch_scope(results,days)
    report=assess(filtered,rates,minimum,cap)
    if days is not None:
        report['dispatch_limit_days']=days
        report['excluded_offers']=excluded
        report['dispatch_note']='Только явный срок отгрузки. Срок комплектации, наличие, дата прихода и доставка не учитываются.'
        for gap in report['gaps']:
            r=next(t for t in results if t['mpn']==gap['mpn'])
            if cheapest(r,cap):
                gap['reason']='Срок отгрузки не подтверждён или превышает ограничение'
    report['alternatives']=compare_alternatives(filtered,cap,minimum)
    basket_checks(filtered,report,rates,minimum,cap)
    # A newly covered line changes the scope and has no comparable original price.
    report['coverage_candidates']=[]
    originals={r['mpn'].upper() for r in results}
    for row in report['alternatives']:
        if row['mpn'] not in report['unpriced']:
            continue
        leads=[dict(mpn=a['mpn'],offer=a['candidate'],minimum_order_rub=a['minimum_order_rub'])
               for a in row['candidates'] if a['technical']=='screened' and a['candidate']
               and a['mpn'].upper() not in originals]
        if leads:
            report['coverage_candidates'].append(dict(original=row['mpn'],requested=row['requested'],
                options=sorted(leads,key=lambda x:cents(x['offer']['total_rub']))))
    report['joint']=joint_scenario(filtered,report,rates,minimum,cap,swaps)
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mpn',nargs='*')
    parser.add_argument('--qty',type=int,default=1)
    parser.add_argument('--pages',type=int,default=1)
    parser.add_argument('--supplier',choices=['all','both',*SOURCES],default='all')
    parser.add_argument('--bom',type=Path,help='XLSX calculator or CSV UTF-8: mpn,qty,brand (optional)')
    parser.add_argument('--max-extra-pct',type=int,help='Maximum overbuy per line, 0 for exact quantity')
    parser.add_argument('--plan',action='store_true')
    parser.add_argument('--shipping',action='append',default=[],metavar='supplier:cdek|dellin:RUB')
    parser.add_argument('--minimum',action='append',default=[],metavar='supplier:RUB')
    parser.add_argument('--quotes',type=Path,help='Save JSONL for repricing')
    parser.add_argument('--reprice',type=Path,help='Use saved JSONL offline')
    parser.add_argument('--audit',action='store_true',help='Check the Excel calculator offline')
    parser.add_argument('--excel',type=Path,help='Create a new interactive .xlsx calculator')
    parser.add_argument('--transit-days',type=int,default=5,help='Editable transit estimate in working days')
    parser.add_argument('--analog-limit',type=int,default=2,help='Catalog suggestions per part, plus BOM alternatives')
    parser.add_argument('--max-dispatch-days',type=int,help='Require explicit dispatch within N working days')
    parser.add_argument('--max-swaps',type=int,help='Maximum substitutions in the joint proposal')
    args=parser.parse_args()
    if args.excel and (args.audit or args.excel.exists() or args.excel.suffix.lower()!='.xlsx' or not 0<=args.transit_days<=365):
        parser.error('Для --excel укажите новое имя .xlsx, без --audit, срок перевозки 0–365 дней')
    if any(n is not None and n<0 for n in (args.max_dispatch_days,args.max_swaps)):
        parser.error('Срок и число замен не могут быть отрицательными')
    if args.analog_limit<1:
        parser.error('Укажите положительный лимит поиска')
    if args.audit and (not args.bom or args.bom.suffix.lower()!='.xlsx' or args.reprice):
        parser.error('--audit требует --bom с калькулятором XLSX')
    sys.stdout.reconfigure(encoding='utf-8')
    if args.max_extra_pct is not None and args.max_extra_pct<0:
        parser.error('Допустимый излишек должен быть неотрицательным')
    minimum=MIN_ORDER.copy()
    rates={}
    try:
        for entry in args.shipping:
            v,carrier,cost=entry.split(':')
            if v not in minimum or carrier not in CARRIERS:
                parser.error('Проверьте поставщика и перевозчика')
            rates.setdefault(v,[]).append((cents(cost),CARRIERS[carrier]))
        for entry in args.minimum:
            v,value=entry.split(':')
            if v not in minimum:
                parser.error('Неизвестный поставщик')
            minimum[v]=float(money(cents(value)))
    except (ValueError,ArithmeticError):
        parser.error('Проверьте суммы и формат параметров')
    def workbook(results,audit):
        from excel_report import export
        export(results,audit,args.excel,args.transit_days,minimum,rates,args.max_extra_pct)
    if args.reprice:
        if (args.bom and (not args.excel or args.bom.suffix.lower()!='.xlsx')) or args.mpn or args.quotes:
            parser.error('Для пересчёта укажите только ранее сохранённые предложения и тарифы')
        results=[json.loads(line) for line in args.reprice.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        if not results:
            parser.error('Пустой файл предложений')
        if args.excel:
            workbook(results,read_calculator(args.bom) if args.bom else None)
        report=evaluate(results,rates,minimum,args.max_extra_pct,args.max_dispatch_days,args.max_swaps)
        report['offline_checked']=sorted({r['checked'] for r in results})
        report['offline']=True
        print(json.dumps(report,ensure_ascii=False))
        return
    manual={}
    lines=[(m,args.qty,'') for m in args.mpn]
    audit=None
    if args.bom and args.bom.suffix.lower()=='.xlsx':
        if args.mpn:
            parser.error('Для XLSX не добавляйте отдельные артикулы')
        try:
            audit=read_calculator(args.bom)
        except ValueError as exc:
            parser.error(str(exc))
        if args.audit:
            print(json.dumps(audit,ensure_ascii=False))
            return
        lines=[(r['mpn'],r['requested'],'') for r in audit['rows'] if not r['issues']]
    elif args.bom:
        with args.bom.open(encoding='utf-8-sig',newline='') as f:
            sample=f.readline()
            f.seek(0)
            for row in csv.DictReader(f,delimiter=';' if ';' in sample else ','):
                manual.setdefault(row['mpn'].strip().upper(),[]).extend(x.strip() for x in (row.get('alternatives') or '').split('|') if x.strip())
                lines.append((row['mpn'],int(row['qty']),row.get('brand') or ''))
    if args.quotes and args.quotes.exists():
        parser.error('Файл предложений уже существует, выберите другое имя')
    merged={}
    for m,q,brand in lines:
        m=m.strip().upper()
        if not 2<=len(m)<=100 or q<1 or args.pages<1:
            parser.error('Проверьте артикул и количество')
        if m in merged and brand_key(brand)!=brand_key(merged[m][1]):
            parser.error('Разные требования к производителю для '+m)
        merged[m]=(q+merged.get(m,(0,''))[0],brand.strip())
    if not merged and not audit:
        parser.error('Укажите артикулы либо файл --bom')
    planning=args.max_dispatch_days is not None or args.max_swaps is not None or args.plan or args.bom or rates or args.minimum or args.max_extra_pct is not None
    stamp=datetime.now().astimezone().isoformat(timespec='seconds')
    results=[dict(mpn=m,requested=q,brand=brand,checked=stamp) for m,(q,brand) in merged.items()]
    if audit:
        for record in results:
            record['source_rows']=[r['row'] for r in audit['rows'] if not r['issues'] and r['mpn'].upper()==record['mpn']]
        results.extend(dict(r,checked=stamp) for r in audit['rows'] if r['issues'])
    names=[v for v in SOURCES if args.supplier in ('all',v) or (args.supplier=='both' and v in ('elitan','electronshik'))]
    for r in results:
        if not r.get('issues'):
            r['alternatives']=manual.get(r['mpn'],[]) if not audit else [m for x in audit['rows'] if x['row'] in r['source_rows'] for m in x['alternatives']]
    scan(results,names,args.pages)
    discover(results,names,args.pages,args.analog_limit)
    if not planning:
        for r in results:
            public={k:v for k,v in r.items() if k!='analog_quotes'}
            public['analog_review']=compare_alternatives([r],args.max_extra_pct,minimum)
            print(json.dumps(public,ensure_ascii=False),flush=True)
    if args.quotes:
        with args.quotes.open('x',encoding='utf-8') as file:
            for r in results:
                print(json.dumps(r,ensure_ascii=False),file=file)
    if args.excel:
        workbook(results,audit)
    if planning:
        report=evaluate(results,rates,minimum,args.max_extra_pct,args.max_dispatch_days,args.max_swaps)
        if audit:
            report['audit']=audit
        report['checks']=[dict(mpn=r['mpn'],checked=r['checked'],errors={k:r[k]['error'] for k in SOURCES if 'error' in r.get(k,{})},
            card_errors=[c['error'] for k in SOURCES for c in r.get(k,{}).get('cards',[]) if 'error' in c]) for r in results]
        print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':
    main()
