"""Shared project format, supplier lookup and purchasing exports for desktop and CLI."""
from pathlib import Path
from datetime import datetime
import csv,io,zipfile,json,re,time,tempfile
import vendor_files,lookup,excel_report,production,recognition,standards,lcsc_resolver
def encode(o):
    return json.dumps(o,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
def write_atomic(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
    Path(f.name).replace(path)
def defaults(d):
    rates=d.get('rates',[[None,None] for m in d['minima']])
    return dict(boards=d['boards'],extra=d.get('extra'),deadline=None,stock={},approved=[],split=False,use_library=True,
        tape=dict(enabled=False,default=0,percent=0,overrides={}),
        vendors=[dict(enabled=True,minimum=m,days=d['transit'],cdek=r[0],dellin=r[1]) for m,r in zip(d['minima'],rates)])
def project(d):
    return encode({'version':1,'data':d})
def catalog(rows,audit):
    d=excel_report.prepare(rows,audit,allow_empty=True)
    for r,original in zip(d['rows'],audit['rows']):
        r['brand']=original.get('brand','')
        if original.get('recognition'):r['recognition']=original['recognition']
    d['descriptions']={}
    for result in rows:
        descriptions=d['descriptions']
        for q in [result]+[a['quote'] for a in result.get('analog_quotes',[])]:
            for card in q.get('promelec',{}).get('cards',[]):
                if card.get('description') and card.get('part','').upper()==q['mpn'].upper():
                    descriptions[q['mpn']]=card['description'][:500]
                    break
        for alt in result.get('analog_quotes',[]):
            if alt.get('description'):descriptions.setdefault(alt['mpn'],alt['description'][:500])
    for item,original in zip(d['rows'],audit['rows']):item['alternatives']=original.get('alternatives',[])
    d['errors']=[]
    for v in excel_report.NAMES:
        missing=('Нет подтверждённых складских предложений','Нет подтверждённой цены за штуку')
        n=sum(any(c.get('error') and c['error'] not in missing for c in [r.get(v,{}),*r.get(v,{}).get('cards',[])]) for r in rows)
        if n:d['errors'].append('%s • часть карточек не удалось проверить по %d позициям'%(excel_report.NAMES[v],n))
    if not d['prices']:d['errors'].append('Нет доступных цен. Сверьте артикулы и соединение с поставщиками.')
    return validate(d)
def validate(d):
    if not isinstance(d.get('revision',''),str) or len(d.get('revision',''))>80:raise ValueError('Укажите ревизию до 80 символов')
    if not isinstance(d.get('source_date'),str):raise ValueError('Укажите дату цен')
    datetime.strptime(d['source_date'],'%Y-%m-%d')
    if d['vendors']!=list(excel_report.NAMES.values()) or len(d['minima'])!=4 or not 1<=len(d['rows'])<=2000 or len(d['prices'])>150000:
        raise ValueError('Не поддерживается структура или размер проекта')
    seen=set()
    for r in d['rows']:
        if not isinstance(r['mpn'],str) or not r['mpn'] or r['mpn'].upper() in seen:raise ValueError('Повтор или пропуск артикула')
        seen.add(r['mpn'].upper())
    for i,a in enumerate(d['alts']):
        if a[5]<0 or d['rows'][a[5]]['mpn']!=a[0]:raise ValueError('Неверная связь замены с BOM')
        if a[4] and not re.fullmatch(r'https://(?:www\.)?(electronshik|platan|promelec|icdarom|elitan)\.ru/[^\s]*',a[4],re.I):
            raise ValueError('Неизвестный адрес карточки аналога')
    for p in d['prices']:
        if any(type(p[k])!=int or p[k]<1 or p[k]>10**12 for k in (4,5,6,7)) or not p[5]<=p[6]<=p[4] or type(p[8]) not in (int,float) or not 0<p[8]<=1e9:
            raise ValueError('Проверьте цену, остаток и кратность')
        if len(p)!=15 or p[14]<0 or d['rows'][p[14]]['mpn']!=p[0] or p[12]<0 or d['vendors'][p[12]]!=p[2]:raise ValueError('Неверная связь цены с BOM')
        if p[13]:
            if p[13]<7 or d['alts'][p[13]-7][:2]!=p[:2]:raise ValueError('Не определена замена')
        elif p[0].upper()!=p[1].upper():raise ValueError('Замена без согласования')
        if p[11] and not re.fullmatch(r'https://(?:www\.)?(electronshik|platan|promelec|icdarom)\.ru/[^\s]*',p[11],re.I):
            raise ValueError('Неизвестный адрес карточки товара')
    production._settings(d,defaults(d))
    return d
def snapshot(blob):
    obj=json.loads(blob)
    if obj['version']!=1: raise ValueError('Неизвестная версия проекта')
    return validate(obj['data'])
def cell(x):
    if isinstance(x,float):return str(x).replace('.',',')
    if not isinstance(x,str):return x
    return "'"+x if x.lstrip().startswith(('=','+','-','@')) or x.startswith(('\t','\r','\n')) else x
def drafts(name,d,s,result):
    profile=standards.buyer(s.get('buyer',standards.BUYER))
    delivery='Доставка ('+profile['city']+'), раб. дн.'
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        def table(file,rows):
            b=io.StringIO(newline='')
            csv.writer(b,delimiter=';').writerows([[cell(x) for x in row] for row in rows])
            z.writestr(file,b.getvalue().encode('utf-8-sig'))
        lines=result['lines']
        main=[['Артикул BOM','Позиции','Требуется с запасом','Со склада','Докупить','Поставщик','К заказу','Производитель','Заказать, шт','Цена, руб.','Сумма, руб.',delivery,'Проверка','Источник','Спецификация']]
        gaps=[['Артикул','Позиции','Нужно докупить','Проверить','Исходная запись']]
        for x,r in zip(lines,d['rows']):
            main.append([x['mpn'],r.get('refs'),x['gross'],x['used'],x['need'],x['vendor'],x['part'],x['brand'],x['buy'],x['unit'],x['cost'] if x['covered'] else None,x['days'],x['reason'],x['url'],r.get('spec')])
            if not x['covered']:gaps.append([x['mpn'],r.get('refs'),x['need'],x['reason'],r.get('spec')])
        table('01-Сводка.csv',main)
        table('05-Запас.csv',[['Артикул','Монтаж','Запас, шт.','Процент, шт.','Всего запас','Нужно со всеми запасами','Со склада','Докупить']]+
          [[x['mpn'],x['base'],x['reserve_fixed'],x['reserve_pct'],x['reserve'],x['gross'],x['used'],x['need']] for x in lines])
        table('02-Дефицит.csv',gaps)
        table('03-Счета.csv',[['Поставщик','Позиций','Детали, руб.','Минимум, руб.','Перевозчик','Доставка, руб.','К оплате, руб.']]+
            [[v[k] for k in ('vendor','count','parts','minimum','carrier','shipping','total')] for v in result['vendor_totals']])
        lots=[(x['mpn'],lot) for x in lines if x['buy'] and x['covered'] for lot in x.get('lots',[x])]
        table('04-Партии.csv',[['Артикул BOM','Поставщик','К заказу','Производитель','Количество','Цена, руб.','Сумма, руб.',delivery,'Источник']]+
              [[mpn,l['vendor'],l['part'],l['brand'],l['buy'],l['unit'],l['cost'],l['days'],l['url']] for mpn,l in lots])
        for v in d['vendors']:
            items=[[x['part'],x['brand'],x['buy'],x['unit'],x['cost'],x['url']] for _,x in lots if x['vendor']==v]
            if items:table('Черновики/'+v+'.csv',[['Артикул','Производитель','Количество','Цена, руб.','Сумма, руб.','Ссылка']]+items)
        for item in vendor_files.files(result):
            folder='Ручной перенос/' if item['manual'] else 'Для загрузки/'
            z.writestr(folder+item['filename'],vendor_files.payload(item))
            if item['paste']:z.writestr('Для вставки/'+item['filename'][:-5]+'.txt',item['paste'].encode('utf-8-sig'))
        note=[name,'Весь архив предназначен для внутреннего использования. Передавайте только XLSX нужного магазина. В файлах для сайтов могут быть позиции, требующие проверки.','Снимок цен от '+d['source_date'],'Тираж '+str(s['boards']),'Закрыто с учётом склада %d из %d'%(result['covered'],result['count']),
              'Детали %.2f ₽'%result['parts'],'С доставкой %.2f ₽'%result['total'] if result['total'] is not None else 'Доставка не рассчитана',
              'Черновики заказов. До оплаты проверьте цены, остатки, сроки и условия счёта. Незаполненные суммы не равны нулю.',*result['warnings']]
        note.insert(1,standards.KINDS[profile['kind']]+' · '+profile['city']+' · '+{'auto':'Сравнение тарифов','cdek':'СДЭК','dellin':'Деловые линии'}[profile['carrier']])
        z.writestr('Прочитайте.txt','\r\n'.join(note).encode('utf-8-sig'))
        z.writestr('Расчёт.json',encode(dict(project=name,date=d['source_date'],settings=s,result=result)))
    return buf.getvalue()
def resolve_codes(audit,folder,update=lambda *args:None):
    pending=[r for r in audit['rows'] if r.get('recognition',{}).get('mode')=='lcsc' and len(r.get('issues',[]))==1]
    choices={}
    for i,r in enumerate(pending):
        x=r['recognition']
        update('LCSC',dict(done=i,total=len(pending)))
        try:
            item=lcsc_resolver.resolve(x['lcsc'],folder)
            x['resolved']=item
            package=recognition.package(item.get('package','').split(' ')[0])
            if package and x.get('case') and package!=x['case']:
                x['lookup_error']='Корпус LCSC не совпадает с BOM. Проверьте вручную.'
            elif x.get('brand') and item.get('brand') and lookup.brand_key(x['brand'])!=lookup.brand_key(item['brand']):
                x['lookup_error']='Сверьте производителя в BOM и LCSC.'
            else:choices[r['mpn']]=x['suggested']=item['mpn']
        except ValueError as exc:x['lookup_error']=str(exc)
    return choices
def prices(rows,names,folder,opts,update=lambda *args:None):
    refresh=bool(opts.get('refresh'))
    start=time.monotonic()
    stats=lookup.quick_scan(rows,names,folder,refresh,lambda p:update('Цены',p))
    if opts.get('extended'):
        update('Расширенный поиск аналогов')
        extra=lookup.discover(rows,names,1,2,
            lambda i,n,m:update('Подбор аналогов',dict(done=i,total=n,current=m)),
            lambda pending,vendors:lookup.quick_scan(pending,vendors,folder,refresh,lambda p:update('Цены аналогов',p)))
        if extra:
            for k in ('done','total','cached','errors'):stats[k]+=extra[k]
    elif any(r.get('alternatives') for r in rows):
        extra=lookup.quick_alternatives(rows,names,folder,refresh,lambda p:update('Заданные аналоги',p))
        for k in ('done','total','cached','errors'):stats[k]+=extra[k]
    stats['elapsed']=round(time.monotonic()-start,2)
    stats['extended']=bool(opts.get('extended'))
    update('Подготовка расчёта',stats)
    return stats
