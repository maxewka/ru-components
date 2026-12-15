"""Read-only import of a single BOM. No macros, external links or formula evaluation."""
import csv
import hashlib
import io
import re
import zipfile
import recognition
import lcsc_resolver
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

LIMIT = 8 * 1024 * 1024
FIELDS = {
    'lcsc':('lcsc','lcsc #','lcsc code','lcsc id','lcsc number','lcsc part number','lcsc part #','lcsc pn',
            'lcsc part no','lcsc component','lcsc component number','lcsc product code','lcsc stock code',
            'jlcpcb','jlcpcb #','jlcpcb part #','jlcpcb part number','jlcpcb part no','jlcpcb pn','jlcpcb code',
            'jlcpcb component','jlcpcb component number','jlcpcb id','jlc part number','jlc part #',
            'c_number','c code','lcsc c number','код lcsc','номер lcsc','артикул lcsc','код jlcpcb',
            'lcsc distributor number','lcsc part code','jlcpcb part code','jlcpcb stock code','lcsc sku'),
    'value':('value','номинал','значение','номинал/тип','наименование'),
    'footprint':('footprint','посадочное место','посад. место','корпус','package','посадочное место компонента'),
    'tolerance':('tolerance','допуск','tol'),
    'voltage':('voltage','напряжение','rated voltage'),
    'power':('power','мощность'),
    'dielectric':('dielectric','диэлектрик'),
    'current':('current','ток'),
    'exclude':('exclude from bom','исключить из bom','исключить из спецификации'),
    'mpn': ('mpn','part number','manufacturer part number','manufacturer part no','manufacturer pn','артикул','артикул производителя','код производителя','номер детали','номер производителя'),
    'per': ('qty','quantity','qty per board','per board','qty per device','per_board','количество','кол-во','количество на плату','кол-во на плату','на плату','на устройство','количество на устройство','количество шт','кол-во шт'),
    'refs': ('reference','references','ref','refs','designator','designators','refdes','reference designator','позиция','позиции','обозначение','поз обозначение','позиционное обозначение','позиционные обозначения'),
    'brand': ('brand','производитель','изготовитель','manufacturer','mfr','бренд'),
    'reserve': ('reserve','spares','spare','extra','запас','резерв','запас шт','резерв шт'),
    'dnp': ('dnp','dni','do not populate','do not install','не устанавливать','не монтировать'),
    'alts': ('alternatives','аналоги','замены'),
}
def _key(x):
    return re.sub(r'[\W_]+','',x.casefold())
FIELDS['mpn']+=('mfr part number','mfr part no','mfr pn','part no','manufacturer part','manufacturers part number','код заказа')
FIELDS['refs']+=('references','reference(s)','обозначения','поз. обозначения','поз. обозн.','поз. обозн','обозначение компонента')
FIELDS['per']+=('кол.','количество шт.','шт.','на один стенд','на стенд','на 1 стенд','на одно изделие','на изделие','на 1 изделие','на один стенд, шт.','на стенд, шт.','на 1 стенд, шт.',
                'на одно изделие, шт.','на изделие, шт.','на одно устройство, шт.','на одну плату, шт.',
                'на 1 изделие, шт.','на 1 плату, шт.','на устройство, шт.','на плату, шт.','количество на плату, шт.','количество на изделие','qty per assembly','per assembly','qty per pcb','qty per unit')
FIELDS['description']=('описание lcsc','lcsc description')
FIELDS['accessories']=('разъёмы кабелей','разъемы кабелей','кабельные разъёмы','cable connectors')
HEADERS = {_key(s):k for k,values in FIELDS.items() for s in values}
def _header(names):
    return (('mpn' in names or 'lcsc' in names) and ('per' in names or 'refs' in names)) or ('value' in names and 'refs' in names)
CALC = {'C':'Позиция','E':'Количество','H':'Наименование','S':'Наименование','T':'Количество'}
MPN = recognition.MODEL


def _xml(z, name):
    buf = z.read(name)
    if b'\x00' in buf or re.search(br'<!DOCTYPE|<!ENTITY',buf,re.I):
        raise ValueError('Недопустимый XML в XLSX')
    return ET.fromstring(buf)


def _string(node):
    return ''.join(t.text or '' for t in node.findall('{*}t') + node.findall('{*}r/{*}t')).strip()


class _Formula(str):
    pass


class _Number(str):
    pass


def _sheet(node, strings):
    formulas = {}
    rows = {}
    for row in node.findall('{*}sheetData/{*}row'):
        i = int(row.get('r','0'))
        if not 1 <= i <= 1048576 or i in rows or len(rows) >= 10000:
            raise ValueError('Некорректная нумерация или слишком много строк XLSX')
        values = rows[i] = {}
        for cell in row.findall('{*}c'):
            m = re.fullmatch(r'([A-Z]{1,3})([1-9]\d*)',cell.get('r',''))
            if not m or int(m[2]) != i or m[1] in values:
                raise ValueError(f'Некорректный адрес ячейки в строке {i}')
            col = m[1]
            f = cell.find('{*}f')
            value = (cell.findtext('{*}v') or '').strip()
            typ = cell.get('t','n')
            if f is not None:
                # Translate only vertical shared references in the legacy calculator.
                expr = (f.text or '').upper()
                if f.get('t') == 'shared':
                    key = (col,f.get('si'))
                    if expr:
                        formulas[key] = (i,expr)
                    else:
                        start, template = formulas.get(key,(i,''))
                        expr = re.sub(r'([A-Z]+)(\d+)',lambda a:a[1]+str(int(a[2])+i-start),template)
                value = _Formula('='+expr)
            elif typ == 's':
                if not value.isdecimal() or int(value)>=len(strings):
                    raise ValueError(f'Неверный индекс текста {col}{i}')
                value = strings[int(value)]
            elif typ == 'inlineStr':
                inline = cell.find('{*}is')
                value = _string(inline) if inline is not None else ''
            elif typ == 'n' and value:
                value = _Number(re.sub(r'\.0+$','',value))
            elif typ not in ('n','b','str'):
                value = _Formula('=ERROR')
            if value:
                values[col] = value
    return rows


def _xlsx(path):
    with zipfile.ZipFile(path) as z:
        info = z.infolist()
        if (len(info)>600 or len(set(z.namelist()))!=len(info)
                or sum(x.file_size for x in info)>32*1024*1024
                or any(x.file_size>16*1024*1024 or x.flag_bits&1 for x in info)):
            raise ValueError('Слишком большой, зашифрованный или неоднозначный архив XLSX')
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [_string(si) for si in _xml(z,'xl/sharedStrings.xml').findall('{*}si')]
        rels = {r.get('Id'):r.get('Target','') for r in _xml(z,'xl/_rels/workbook.xml.rels')
                if r.get('TargetMode','Internal')=='Internal' and r.get('Type','').endswith('/worksheet')}
        for sh in _xml(z,'xl/workbook.xml').findall('{*}sheets/{*}sheet'):
            if sh.get('state','visible')!='visible':
                continue
            rid = next((v for k,v in sh.attrib.items() if k.endswith('}id')),None)
            target = rels.get(rid,'')
            if not target:
                continue
            filename = target[1:] if target.startswith('/') else 'xl/'+target
            if not re.fullmatch(r'xl/worksheets/[^/\\]+\.xml',filename):
                raise ValueError('Неизвестный путь листа XLSX')
            yield sh.get('name','Лист'), _sheet(_xml(z,filename),strings)


def _csv(path):
    raw = path.read_bytes()
    try:
        text = raw.decode('utf-16') if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1251')
    if '\x00' in text:
        raise ValueError('Сохраните CSV в UTF-8')
    for sep in (';',',','\t'):
        rows = {}
        for i, cells in enumerate(csv.reader(io.StringIO(text,newline=''),delimiter=sep,strict=False),1):
            if i>10000 or len(cells)>1024:
                raise ValueError('Слишком большая таблица CSV')
            rows[i] = {j:s.strip() for j,s in enumerate(cells) if s.strip()}
            if i<=30 and _header({HEADERS.get(_key(v)) for v in rows[i].values()}):
                checked = {}
                for n, line in enumerate(csv.reader(io.StringIO(text,newline=''),delimiter=sep,strict=True),1):
                    if n>10000 or len(line)>1024:
                        raise ValueError('Слишком большая таблица CSV')
                    if n>i and len(line)>len(cells) and any(x.strip() for x in line[len(cells):]):
                        raise ValueError(f'Строка {n} содержит лишние столбцы. Проверьте разделители CSV')
                    checked[n] = {j:s.strip() for j,s in enumerate(line) if s.strip()}
                yield 'CSV',checked
                return
            if i>=30:
                break


def _integer(value,where,low=1):
    if not re.fullmatch(r'[0-9]{1,7}(?:[.,]0+)?',value):
        raise ValueError(f'{where} — укажите целое число от {low} до 1000000')
    v = int(re.split(r'[.,]',value)[0])
    if not low<=v<=1000000:
        raise ValueError(f'{where} — значение вне диапазона {low}–1000000')
    return v


def _text(x,n):
    if isinstance(x,_Formula) or x.startswith(('=','+','-','@')) or len(x)>8192 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',x):
        raise ValueError(f'Строка {n} содержит формулу или недопустимое поле. Вставьте значения')
    return x


def _refs(text,n):
    refs=[]
    for token in re.split(r'[\s,;]+',text.upper()):
        if not token:
            continue
        m=re.fullmatch(r'([A-ZА-Я]+)(\d{1,7})(?:[-–…]|\.\.)(?:\1)?(\d{1,7})',token)
        if m:
            start,end=int(m[2]),int(m[3])
            if not 0<=end-start<=2000:
                raise ValueError(f'Строка {n} — проверьте диапазон обозначений')
            refs.extend(m[1]+str(i) for i in range(start,end+1))
        else:
            refs.append(token)
        if len(refs)>5000:
            raise ValueError(f'Строка {n} — слишком много обозначений')
    return refs


def _table(sheets):
    found=None
    for name,rows in sheets:
        if all(rows.get(5,{}).get(k)==v for k,v in CALC.items()):
            header,cols=5,None
        else:
            for i,values in rows.items():
                if i>30:
                    continue
                names=[(HEADERS.get(_key(v)),k) for k,v in values.items() if _key(v) in HEADERS]
                # A per-unit column is more specific than an unqualified quantity.
                amounts=[c for k,c in names if k=='per']
                if len(amounts)>1:
                    specific=[c for c in amounts if re.search(r'(?i)\b(?:per|на)\b',values[c].replace('_',' '))]
                    if len(specific)==1:
                        names=[(k,c) for k,c in names if k!='per' or c==specific[0]]
                cols=dict(names)
                if _header(cols):
                    # Preserve both LCSC and JLCPCB fields for conflict checks.
                    if 'lcsc' in cols:
                        cols.update({f'lcsc_{j}':c for j,(k,c) in enumerate(names) if k=='lcsc' and c!=cols['lcsc']})
                    if len(cols)!=len(names):
                        raise ValueError(f'Лист {name} содержит повторяющиеся поля BOM')
                    # Assembly summaries use separate reference columns for sub-boards.
                    # Never interpret inventory, order quantities or MOQ as consumption.
                    if 'refs' not in cols and 'per' in cols:
                        for col,title in values.items():
                            if col in cols.values():continue
                            title=' '.join(title.split())
                            if re.fullmatch(r'(?i)(?:плата|board|pcb) [\w.-]+|[\w.-]+ (?:плата|board|pcb)',title):
                                key='board:'+re.sub(r'(?i)^(плата|board|pcb) | (плата|board|pcb)$','',title).upper()
                                if not key[6:7].isalnum():continue
                                if key in cols:raise ValueError(f'Лист {name} содержит повторяющиеся обозначения плат')
                                cols[key]=col
                    header=i
                    break
            else:
                continue
        if found is not None:
            raise ValueError('В книге несколько ведомостей. Оставьте один видимый лист с BOM')
        found=(name,rows,header,cols)
    if not found:
        raise ValueError('Нужны Refs и Value для KiCad либо MPN или LCSC и Qty для закупочной ведомости. Проверьте заголовок и разделитель.')
    return found


FOOTPRINT_ISSUE='Один артикул указан с разными посадочными местами'

def _requirements(info):
    """Compare only understood ratings. Unparsed constraints must match verbatim."""
    kind=info['family']
    parsed=recognition.number(kind,info['value'],with_tail=True) if kind in ('R','C','L') else None
    if parsed is None:return None
    val,tail=parsed
    text=(tail+' '+info['attrs']).replace(',','.').upper().replace('ВТ','W').replace('В','V')
    fields={'nominal':val}
    for key,pattern in (('voltage',r'(\d+(?:\.\d+)?)\s*V\b'),('tol',r'(\d+(?:\.\d+)?)\s*%'),
                        ('power',r'(\d+(?:\.\d+)?)\s*W\b'),('dielectric',r'\b(X[567][RS]|C0G|NP0|Y5V)\b')):
        m=re.search(pattern,text)
        if m:
            fields[key]=m[1]
            text=text[:m.start()]+' '+text[m.end():]
    fields['other']=' '.join(text.strip(' /;±').split())
    return fields

def _same_code(group):
    return bool(group[0].get('lcsc')) and all(x.get('lcsc')==group[0]['lcsc'] for x in group)

def _equivalent_values(infos):
    if len({(x['value'],x['attrs']) for x in infos})==1:return True
    if len({x['family'] for x in infos})!=1:return False
    if not all(x['mode']=='mpn' and x['part'] for x in infos):return False
    same_code=_same_code(infos)
    if infos[0]['family'] in ('J','SW') and same_code:
        # Simple functional labels can differ. Keep conflicting ratings visible.
        ratings={x['value'] for x in infos if not re.fullmatch(r'[\w .-]*',x['value']) or re.search(r'\d',x['value'])}
        return len(ratings)<=1 and len({x['attrs'] for x in infos})==1
    facts={}
    for info in infos:
        item=_requirements(info)
        if not item or (facts and not same_code and facts!=item):return False
        if any(k in facts and facts[k]!=v for k,v in item.items()):return False
        facts.update(item)
    return True

def _read(path,choices=None):
    if path.suffix.lower() not in ('.csv','.xlsx') or not 0<path.stat().st_size<=LIMIT:
        raise ValueError('Нужен непустой CSV или XLSX размером до 8 МБ')
    name, rows, header, cols = _table(_csv(path) if path.suffix.lower()=='.csv' else _xlsx(path))
    legacy = cols is None
    boards = _integer(rows.get(4,{}).get('Q',''),'Q4') if legacy else 1
    grouped, seen, skipped = {}, {}, []
    variants={}
    footprints={}
    ref_fields={k[6:]:rows[header][v] for k,v in (cols or {}).items() if k.startswith('board:')}
    quantity_header=rows[header][cols['per']] if cols and 'per' in cols else ''
    ref_count=0
    for n,r in sorted(rows.items()):
        if n<=header or not r:
            continue
        issues, notes = [], []
        if legacy:
            if not any(k in r for k in ('C','E','H','S')) and ('T' not in r or isinstance(r['T'],_Formula)):
                continue
            fields = {'mpn':'S','refs':'C','per':'E','reserve':'O','spec':'H'}
            vals = {k:r.get(c,'') for k,c in fields.items()}
            if isinstance(vals['reserve'],_Formula) and vals['reserve'].replace('$','')=='=M2':
                vals['reserve']=rows.get(2,{}).get('M','')
            for c,expr in [('P',f'E{n}'),('Q','Q4'),('F',f'E{n}*Q4'),('T',f'P{n}*Q{n}+O{n}')]:
                v=r.get(c,'')
                expected=[expr]+([f'(P{n}*Q{n})+O{n}'] if c=='T' else [])
                if not isinstance(v,_Formula) or re.sub(r'[$\s]','',v[1:]) not in expected:
                    issues.append(f'Проверить выражение {c}{n}')
            alts=[r[c] for c in 'IJK' if c in r]
        else:
            vals = {k:r.get(c,'') for k,c in cols.items()}
            if not any(vals.values()):continue
            if vals.get('mpn') in ('~','-','?'):vals['mpn']=''
            if vals.get('footprint')=='~':vals['footprint']=''
            exclude=vals.get('exclude','').casefold()
            if exclude in ('1','да','yes','true','x','excluded','exclude from bom','exclude_from_bom','исключить'):
                skipped.append(n)
                continue
            if exclude not in ('0','нет','no','false',''):raise ValueError(f'Строка {n} — проверьте исключение из BOM')
            dnp = vals.get('dnp','').casefold()
            if dnp in ('1','да','yes','true','истина','x','dnp','dni','не устанавливать','не монтировать'):
                skipped.append(n)
                continue
            if dnp not in ('0','нет','no','false','ложь',''):
                raise ValueError(f'Строка {n} — неизвестное значение DNP')
            alts=vals.get('alts','').split('|')
        for v in vals.values():
            _text(v,n)
        refs=_refs(vals.get('refs',''),n)
        for label in ref_fields:
            refs.extend(label+':'+ref for ref in _refs(vals.get('board:'+label,''),n))
        if len(refs)>5000:raise ValueError(f'Строка {n} — слишком много обозначений')
        info=None
        part = vals.get('mpn','')
        if not legacy and part and not isinstance(part,_Number):
            part=vals['mpn']=recognition.model_text(part)
        dedicated=[v for k,v in vals.items() if k.startswith('lcsc') and v not in ('','~','-','?')]
        codes={lcsc_resolver.normalize(v,numeric=True) for v in dedicated}
        if '' in codes:
            issues.append('Некорректный код LCSC. Проверьте обозначение C и цифры')
            codes.discard('')
        for field in ('value','mpn'):
            code=lcsc_resolver.normalize(vals.get(field,''))
            if code and len(code)>=5 and not legacy:
                if field=='value' and code in refs:continue
                codes.add(code)
                if field=='mpn':
                    vals['mpn']=part=''
        conflict=len(codes)>1
        if conflict:issues.append('Несовпадающие коды LCSC и JLCPCB')
        uncertain=not legacy and part and not isinstance(part,_Number) and not MPN.fullmatch(part)
        if not legacy and ('value' in vals or dedicated or codes or uncertain
                or (part and any(k in vals for k in ('footprint','description','accessories')))):
            info=recognition.recognize(vals,refs)
            info['requirements']={k:vals[k] for k in ('tolerance','voltage','power','current','dielectric') if vals.get(k)}
            info['brand']=vals.get('brand','')
            if dedicated or codes:
                info['lcsc']=next(iter(codes)) if len(codes)==1 else ''
                if not part and (not info['part'] or lcsc_resolver.normalize(info['part']) in codes):
                    info.update(mode='lcsc' if info['lcsc'] else 'review',part='',
                                reason='Требуется MPN для '+info['lcsc'] if info['lcsc'] else 'Уточните код LCSC или артикул')
            if uncertain:
                # A descriptive cell is not a model. Retain the source for manual review.
                info.update(source_mpn=part,mode='review',part='',query='',
                            reason='Уточните артикул из поля MPN. Комментарии не отправляются поставщикам.')
                base=re.fullmatch(r'(.+?)\s+\([^()]+\)',part)
                if base and MPN.fullmatch(base[1]) and base[1].casefold()==info['value'].casefold():
                    info['proposal']=base[1].upper()
                part=''
            part=part or info['part']
            if info['mode']=='value' and part in (choices or {}):
                part=choices[part].strip().upper()
                if part:
                    if not MPN.fullmatch(part) or part.startswith(('+','-','@')):raise ValueError(f'Строка {n} — проверьте артикул')
                    info.update(mode='selected',part=part,reason='Уточнённая модель')
                else:info.update(mode='review',part='',reason='Артикул из Value снят при проверке')
            if not part:
                key=recognition.token(info)
                if info.get('source_mpn'):
                    key='BOM-'+hashlib.sha256((key+'|'+info['source_mpn']).encode()).hexdigest()[:12].upper()
                if dedicated or codes or info['requirements']:
                    suffix=','.join(sorted(codes)) if codes and not conflict and not issues else '|'.join(sorted(codes)+dedicated)
                    suffix+='|'+repr(sorted(info['requirements'].items()))
                    key='BOM-'+hashlib.sha256((key+'|'+suffix).encode()).hexdigest()[:12].upper()
                if key in (choices or {}):
                    part=choices[key].strip().upper()
                    if not MPN.fullmatch(part) or part.startswith(('+','-','@')):raise ValueError(f'Строка {n} — проверьте выбранный MPN')
                    info.update(mode='selected',part=part,reason='Выбран при импорте')
                else:
                    part=key
                    issues.append(info['reason'])
            if not refs and 'per' not in vals:raise ValueError(f'Строка {n} — нет количества и позиций')
            if info['part'] and re.fullmatch(r'C[1-9][0-9]{3,9}',str(part).upper()):
                raise ValueError(f'Строка {n} — нужен артикул производителя вместо кода LCSC')
        if isinstance(part,_Number) and not re.fullmatch(r'[1-9][0-9]{0,14}',part):
            raise ValueError(f'Строка {n} — сохраните числовой MPN текстом')
        mpn=part.upper()
        if not MPN.fullmatch(mpn) and not (info and not info['part']):
            raise ValueError(f'Строка {n} — проверьте MPN, нужен один артикул производителя с цифрой')
        per=_integer(vals.get('per') or (str(len(refs)) if refs else ''),f'Строка {n}, количество')
        reserve=_integer(vals.get('reserve') or ('' if legacy else '0'),f'Строка {n}, запас',0)
        brand=vals.get('brand','')
        spec=vals.get('spec',mpn)
        if spec.upper()!=mpn:
            if mpn.isdecimal() and spec.upper().startswith(mpn+' '):
                notes.append('Числовой артикул, сверить производителя по суффиксу в H')
            else:
                issues.append('Разные артикулы в H и S')
        ref_count+=len(refs)
        if ref_count>100000:
            raise ValueError('Слишком много позиционных обозначений')
        if (refs or legacy) and len(refs)!=per:
            issues.append('Проверить количество позиционных обозначений')
        rec=grouped.setdefault(mpn,dict(row=n,source_rows=[],refs='',spec=spec,mpn=mpn,brand=brand,
            alternatives=[],issues=[],notes=[],per_board=0,reserve=0))
        if info:
            # Retain the original LCSC on each line for the cross-line consistency check.
            old=rec.setdefault('recognition',info.copy())
            if old.get('lcsc') and info.get('lcsc') and old['lcsc']!=info['lcsc']:
                issues.append('Один артикул указан с разными кодами LCSC')
            if info.get('lcsc') and not old.get('lcsc'):old['lcsc']=info['lcsc']
            if old['footprint']!=info['footprint']:
                issues.append(FOOTPRINT_ISSUE)
            variants.setdefault(mpn,[]).append(info)
            footprints.setdefault(mpn,{}).setdefault(info['footprint'],[]).append(', '.join(refs) or f'Строка {n}')
            source=' · '.join(v for v in (vals.get('description'),vals.get('accessories')) if v)
            if source:
                info['source_description']=source[:500]
                old.setdefault('source_description',info['source_description'])
            rec['spec']=' | '.join(filter(None,[mpn if info['part'] else '',info['value'],info['footprint'],info['attrs'],
                                               old.get('lcsc') if old.get('lcsc')!=info['value'] else '',info.get('source_description'),info.get('source_mpn')])) or mpn
        if brand and rec['brand']:
            from lookup import brand_key
            if brand_key(brand)!=brand_key(rec['brand']):
                issues.append('Разные производители одного артикула')
        if brand:
            rec['brand']=brand
        rec['source_rows'].append(n)
        rec['per_board']+=per
        rec['reserve']+=reserve
        rec['refs']=', '.join(filter(None,[rec['refs'],', '.join(refs)]))
        if len(rec['refs'])>32000 or rec['per_board']>1000000 or rec['reserve']>1000000:
            raise ValueError(f'Слишком большая объединённая строка {mpn}')
        for ref in refs:
            if ref in seen:
                reason='Повтор обозначения '+ref
                issues.append(reason)
                seen[ref]['issues'].append(reason)
            seen[ref]=rec
        for alt in alts:
            candidate=_text(alt.strip(),n).upper()
            if candidate and candidate!=mpn:
                if MPN.fullmatch(candidate):
                    if candidate not in rec['alternatives']:
                        rec['alternatives'].append(candidate)
                else:
                    notes.append('Пропущена замена с неоднозначным артикулом')
        if len(rec['alternatives'])>10:
            raise ValueError(f'Слишком много аналогов в строке {n}')
        rec['issues'].extend(issues)
        rec['notes'].extend(notes)
    items=list(grouped.values())
    if not items:
        raise ValueError('Нет строк для закупки после исключения DNP')
    for item in items:
        group=variants.get(item['mpn'],[])
        if len(group)>1:
            if not _equivalent_values(group):
                item['issues'].append('Один артикул указан с разными значениями или параметрами')
            spellings=list(dict.fromkeys(' '.join(filter(None,[x['value'],x['attrs']])) for x in group))
            if len(spellings)>1:
                item['recognition']['values']=spellings
                item['notes'].append('Разные записи Value по одному артикулу')
            places=footprints[item['mpn']]
            if len(places)>1:
                item['recognition']['footprints']=[dict(refs=', '.join(refs),name=name) for name,refs in places.items()]
            if len(spellings)>1 or len(places)>1:
                labels=[' / '.join(spellings),' / '.join(places),group[0].get('lcsc'),group[0].get('source_description'),group[0].get('source_mpn')]
                item['spec']=' | '.join(filter(None,labels)) or item['mpn']
            if (set(item['issues'])=={FOOTPRINT_ISSUE} and _same_code(group) and all(places)
                    and all(x['mode']=='mpn' for x in group)):
                # A review applies to these exact placements only. Recompute on import.
                details=(item['mpn'],item['brand'],group[0]['lcsc'],places,spellings)
                key='CHECK:'+hashlib.sha256(repr(details).encode()).hexdigest()
                item['review_key']=key
                if (choices or {}).get(key)==item['mpn']:
                    item['issues'].clear()
                    item['notes'].append('Посадочные места проверены при импорте')
        item['base']=item['per_board']*boards
        item['requested']=item['base']+item['reserve']
        item['issues']=list(dict.fromkeys(item['issues']))
    return dict(sheet=name,boards=boards,positions=len(items),rows=items,skipped=skipped,quantity_header=quantity_header,reference_headers=ref_fields,
        totals={k:sum(r[k] for r in items) for k in ('per_board','base','reserve','requested')},
        blocked=[i for r in items if r['issues'] for i in r['source_rows']])


def read_bom(path,choices=None):
    try:
        return _read(Path(path),choices)
    except (zipfile.BadZipFile,ET.ParseError,KeyError,OverflowError,UnicodeError,csv.Error,NotImplementedError) as exc:
        raise ValueError('Повреждённая или неподдерживаемая ведомость. Сохраните заново в CSV UTF-8 или XLSX') from exc


def make_results(audit):
    stamp=datetime.now().astimezone().isoformat(timespec='seconds')
    return [dict(mpn=r['mpn'].upper(),requested=r['requested'],brand=r.get('brand',''),
                 source_rows=r.get('source_rows',[r['row']]),issues=list(r['issues']),
                 alternatives=list(r['alternatives']),checked=stamp) for r in audit['rows']]
