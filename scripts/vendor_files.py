"""Local vendor handoff. Keep internal quote data out of supplier workbooks."""
import base64, io, zipfile, re
from xml.sax.saxutils import escape

PROFILES = {
    'Электронщик': ('electronshik','https://www.electronshik.ru/spec/upload','Загрузите XLSX и нажмите «Искать». Проверьте точное обозначение и упаковку в предложениях.'),
    'Промэлектроника': ('promelec','https://office.promelec.ru/info/','Войдите в PROM2PROM и выберите импорт BOM из Excel. Сверьте соответствие полей в кабинете.'),
    'Платан': ('platan','https://www.platan.ru/cgi-bin/bom.pl','Скопируйте список в поле поиска и нажмите «Предварительный просмотр». До 20 строк, без заголовков.'),
    'ICdarom': ('icdarom','https://www.icdarom.ru/','Для ручного переноса. Публичный шаблон загрузки не подтверждён.'),
    'Элитан': ('elitan','https://www.elitan.ru/pravilanew/projects_help.html','В «Моих проектах» вставьте список с количеством. Сайт может добавить аналоги. Нужен вход.'),
    'Симметрон': ('symmetron','https://www.symmetron.ru/bom/','Выберите MPN и укажите A для кода, B для количества. Если форма не вернула результат, проверьте каталог.'),
}
HEAD = ('Наименование','Количество','Производитель')
def workbook(rows, vendor=''):
    ns='http://schemas.openxmlformats.org/'
    main=ns+'spreadsheetml/2006/main'
    rel=ns+'officeDocument/2006/relationships'
    def links(kind,target):
        return f'<Relationships xmlns="{ns}package/2006/relationships"><Relationship Id="rId1" Type="{rel}/{kind}" Target="{target}"/></Relationships>'
    def cell(col,v):
        if type(v) is int and vendor!='Электронщик':return f'<c r="{col}"><v>{v}</v></c>'
        # Store literal text including numeric-looking MPNs and formula prefixes.
        v=re.sub(r'_([xX][0-9A-Fa-f]{4}_)',r'_x005F_\1',str(v))
        v=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]',' ',v)
        return f'<c r="{col}" t="inlineStr"><is><t xml:space="preserve">{escape(v)}</t></is></c>'
    pair=vendor in ('Платан','Элитан','Симметрон')
    data=[r[:2] for r in rows] if pair else [HEAD,*rows]
    end=('B' if pair else 'C')+str(len(data))
    body=''.join(f'<row r="{i}">'+''.join(cell(c+str(i),v) for c,v in zip('ABC',row))+'</row>' for i,row in enumerate(data,1))
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',f'<Types xmlns="{ns}package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        z.writestr('_rels/.rels',links('officeDocument','xl/workbook.xml'))
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets><sheet name="BOM" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',links('worksheet','worksheets/sheet1.xml'))
        z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{main}"><dimension ref="A1:{end}"/><cols><col min="1" max="1" width="38" customWidth="1"/><col min="2" max="2" width="18" customWidth="1"/><col min="3" max="3" width="33" customWidth="1"/></cols><sheetData>{body}</sheetData></worksheet>')
    return b.getvalue()

def es_brand(brand):
    # Codes from data-pnid are already vendor-specific. Only translate verified aliases.
    return {'yageo':'YAG','yag':'YAG','stmicroelectronics':'ST','st microelectronics':'ST','texas instruments':'TI'}.get(brand.strip().casefold(),brand.strip())

def es_anchor(row):
    part,qty,brand=row
    return (re.fullmatch(r'[A-Za-z0-9_]{4,100}',part)
            and not part.isdigit() and not re.fullmatch('[A-Z]{2,8}',part)
            and re.fullmatch('[A-Z]{2,8}',brand))

def es_chunks(rows):
    # The website infers all columns from the first data row. Reserve one
    # suitable row per workbook before filling the remaining 998 slots.
    rows=[[a,b,es_brand(c)] for a,b,c in rows]
    anchors=[r for r in rows if es_anchor(r)][:((len(rows)+998)//999)]
    chosen={id(r) for r in anchors}
    rest=iter(r for r in rows if id(r) not in chosen)
    from itertools import islice
    for i in range((len(rows)+998)//999):
        lead=anchors[i:i+1]
        chunk=lead+list(islice(rest,999-len(lead)))
        yield chunk,bool(lead)

def files(result):
    groups={}
    for line in result['lines']:
        if not line['covered'] or not line['buy']:continue
        for lot in line.get('lots') or [line]:
            if lot['buy']<=0:continue
            entries=groups.setdefault(lot['vendor'],{})
            brand=lot.get('brand') or ''
            key=lot['part'],es_brand(brand) if lot['vendor']=='Электронщик' else brand
            entries[key]=entries.get(key,0)+lot['buy']
    for vendor,entries in groups.items():
        slug,url,hint=PROFILES[vendor]
        rows=[[part,qty,brand] for (part,brand),qty in entries.items()]
        is_es=slug=='electronshik'
        size={'platan':20,'symmetron':500}.get(slug,len(rows))
        chunks=es_chunks(rows) if is_es else ((rows[i:i+size],True) for i in range(0,len(rows),size))
        for idx,(chunk,auto) in enumerate(chunks,1):
            suffix=f'-{idx:02d}' if len(rows)>(999 if is_es else size) else ''
            note=hint
            if not auto:
                note='Автовыбор полей не гарантирован. Проверьте A — Наименование, B — Количество, C — Производитель.'
            if slug in ('platan','elitan') and not paste_text(chunk):
                note='Нельзя вставить список автоматически. Проверьте разделители и начало артикула в XLSX.'
            yield dict(vendor=vendor,url=url,hint=note,filename=slug+suffix+'.xlsx',rows=chunk,
                       units=sum(row[1] for row in chunk),manual=slug=='icdarom',slug=slug,paste=paste_text(rows=chunk) if slug in ('platan','elitan') else '')

def paste_text(rows):
    if any(re.search(r'[\r\n\t;]',r[0]) or r[0].lstrip().startswith(('=','+','-','@')) for r in rows):
        return ''
    return '\r\n'.join(f'{a}\t{n}' for a,n,_ in rows)

def payload(f):
    b=workbook(f['rows'],f['vendor'])
    if f['slug']=='symmetron' and len(b)>1000000:
        raise ValueError('Файл Симметрона превышает 1 МБ. Уменьшите число строк.')
    return b

def preview(result):
    return dict(files=[dict(f,content=base64.b64encode(payload(f)).decode('ascii')) for f in files(result)],
                missing=result['count']-result['covered'],review=sum(x['status']=='yellow' for x in result['lines'] if x['buy']))



def full_bom(data,result,vendor='Электронщик'):
    """Separate catalogue check. Never include these files in the purchasing ZIP."""
    codes={}
    for price in data['prices']:
        if price[2]==vendor and not price[13] and price[3]:
            codes.setdefault(price[0].upper(),set()).add(es_brand(price[3]) if vendor=='Электронщик' else price[3])
    lines=[]
    for original,line in zip(data['rows'],result['lines'],strict=True):
        assert original['mpn']==line['mpn']
        brands=codes.get(line['mpn'].upper(),set())
        brand=original.get('brand') or (next(iter(brands)) if len(brands)==1 else '')
        lines.append(dict(vendor=vendor,covered=True,part=line['mpn'],brand=brand,
                          buy=line['gross'],status='yellow' if original.get('issues') else 'green'))
    pack=preview(dict(lines=lines,count=len(lines),covered=len(lines)))
    for f in pack['files']:
        f['filename']='check-'+f['filename']
        f['hint']='Только для проверки каталога. '+f['hint']
    return pack

def all_boms(data,result):
    packs=[full_bom(data,result,v) for v in PROFILES]
    return dict(files=[f for p in packs for f in p['files']],review=packs[0]['review'],missing=0)

def archive(pack):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
        notes=['Только для проверки. Передавайте сайту один его файл. Не загружайте весь архив.']
        for f in pack['files']:
            prefix=f['slug']+'/'+f['filename']
            z.writestr(prefix,base64.b64decode(f['content']))
            if f['paste']:z.writestr(prefix[:-5]+'.txt',f['paste'].encode('utf-8-sig'))
            notes.append(f['filename']+' — '+f['hint']+' '+f['url'])
        z.writestr('Инструкция.txt','\r\n'.join(notes).encode('utf-8-sig'))
    return out.getvalue()
