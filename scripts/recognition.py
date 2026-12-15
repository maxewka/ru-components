"""Classify KiCad values locally. A parametric hit never grants purchase permission."""
import re,hashlib
from decimal import Decimal
from urllib.parse import urljoin

NAMES={'R':'Резистор','C':'Конденсатор','L':'Дроссель','D':'Диод','Q':'Транзистор','U':'Микросхема','J':'Разъём','RV':'Потенциометр','LED':'Светодиод','FB':'Ферритовая бусина','SW':'Кнопка или переключатель','F':'Предохранитель'}
PREFIX={'VD':'D','VT':'Q','DA':'U','DD':'U','HL':'LED','XP':'J','XS':'J'}
CHECK={'R':'Сверьте допуск, мощность и рабочее напряжение','C':'Сверьте тип, напряжение, диэлектрик и допуск',
       'L':'Сверьте ток насыщения, нагрев, DCR и габариты','D':'Сверьте тип, полярность, напряжение и ток',
       'Q':'Сверьте тип, распиновку, напряжение и ток'}
CODE=re.compile(r'(?=.*[0-9])[\w./+,\[\]()#@-]{2,100}')
# Keep Value detection conservative. Explicit manufacturer codes can also
# contain a series prefix, a spaced pitch designation, or a packaging suffix.
MODEL=re.compile(r'(?=.{2,100}\Z)(?=.*[0-9])(?:[\w./+,\[\]()#@-]+|'
                 r'[A-Za-z][A-Za-z_-]{1,14} [0-9][0-9.,]*(?:/ ?|-)[0-9][\w.,/+()-]*|'
                 r'(?=[^ ]*\d)[A-Za-z][\w./+,\[\]()#-]+ (?i:TS|TR|T/R|REEL|CT|DKR|TAPE|TRAY|BK|TUBE))')

def model_text(value):
    return re.sub(r'[ \t\u00a0\u2007\u202f]+',' ',value.strip())

def family(refs,fp):
    refs=[ref.rsplit(':',1)[-1] for ref in refs]
    marks={re.match(r'[A-Z]+',x.upper())[0] for x in refs if re.match(r'[A-Z]+',x.upper())}
    kinds={PREFIX.get(x,x) for x in marks}
    footprint=fp.split(':')[-1].upper()
    k=re.match(r'(R|C|CP|L|D|LED|Q|FB)_',footprint)
    detected=('C' if k[1]=='CP' else k[1]) if k else ''
    return (next(iter(kinds)) if len(kinds)==1 else detected),len(kinds)>1
def package(fp):
    name=fp.split(':')[-1].upper()
    m=re.search(r'(?:^|_)(01005|0201|0402|0603|0805|1206|1210|1806|1812|2010|2512|2220)(?:_|$)',name)
    if m:return m[1]
    m=re.search(r'(?:^|_)((?:SOT|SOD|SOIC|DIP|TO|TSSOP|SSOP|QFN|LQFP|DFN)[-_]?\d+(?:-\d+)?[A-Z]?|DO-214A[A-Z]|SM[ABC])(?=_|$)',name)
    return m[1].replace('_','-') if m else ''

def number(kind,value,*,with_tail=False):
    raw=value.replace(',','.').replace('µ','u').replace('μ','u')
    raw=re.sub(r'(?i)ом|ohms?|Ω','R',raw)
    if kind=='R':raw=re.sub(r'^[rR](?=\d)','0R',raw)
    for a,b in [('мк','u'),('Мк','u'),('Гн','H'),('гн','H'),('Ф','F'),('п','p'),('н','n'),('к','k'),('К','K'),('М','M'),('м','m')]:raw=raw.replace(a,b)
    unit={'R':'R','C':'F','L':'H'}[kind]
    # RKM decimal markers and ordinary SI notation.
    prefixes={'R':'RrKkMmG','C':'pPnuµm','L':'pPnuµm'}[kind]
    m=re.fullmatch(r'(\d+(?:\.\d+)?|\.\d+)\s*(['+prefixes+r']?)(\d*)\s*(['+unit+unit.lower()+r']?)(?=$|[\s/;±])(.*)',raw.strip())
    if not m or (m[3] and (not m[2] or '.' in m[1])):return None
    if kind!='R' and not (m[2] or m[4]):return None
    if m[2]=='R' and m[4]:return None
    if m[5].strip() and re.match(r'^[a-zA-Zа-яА-Я]',m[5].strip()) and not re.match(r'(?i)^(?:X[567][RS]|C0G|NP0|Y5V|Z5U|NPO|SMD|MLCC|DCR|THT|ISAT|IRMS)\b',m[5].strip()):return None
    if kind=='R' and not (m[2] or m[4]) and re.match(r'^\s*\d*[VВWАA]',m[5]):return None
    scale={'':0,'r':0,'R':0,'K':3,'k':3,'G':9,'M':6,'m':-3,'p':-12,'P':-12,'n':-9,'u':-6}
    nominal=Decimal(m[1]+('.'+m[3] if m[3] else ''))*(Decimal(10)**scale[m[2]])
    return (nominal,m[5]) if with_tail else nominal

def label(kind,x):
    for power,suffix in {'R':[(6,'МОм'),(3,'кОм'),(0,'Ом'),(-3,'мОм')],
                         'C':[(-6,'мкФ'),(-9,'нФ'),(-12,'пФ')],
                         'L':[(-3,'мГн'),(-6,'мкГн'),(-9,'нГн'),(-12,'пГн')]}[kind]:
        v=x/(Decimal(10)**power)
        if v>=1 or not x and suffix=='Ом':break
    return format(v.normalize(),'f')+suffix

def recognize(vals,refs):
    fp=vals.get('footprint','').strip()
    value=vals.get('value','').strip()
    explicit=vals.get('mpn','').strip()
    kind,mixed=family(refs,fp)
    case=package(fp)
    attrs=' '.join(vals.get(k,'') for k in ('tolerance','voltage','power','dielectric','current')).strip()
    result=dict(value=value,footprint=fp,case=case,family=kind,category=NAMES.get(kind,'Компонент'),
                attrs=attrs,query='',mode='review',part='',reason='Укажите точный артикул')
    if explicit and explicit not in ('~','-','?'):
        result.update(part=explicit.upper(),mode='mpn',reason='Поле MPN')
        return result
    if mixed:
        result.update(reason='Разные типы обозначений в группе')
        return result
    if kind in ('R','C','L'):
        x=number(kind,value)
        if x is not None:
            result.update(mode='params',nominal=str(x),reason=CHECK[kind])
            text=label(kind,x)
            result['display']=text
            if case and case.isdigit():
                result['query']=(case+' '+text if kind!='L' else text+' '+case)
                if kind=='C':
                    dielectric=re.search(r'\b(X[567][RS]|C0G|NP0|Y5V)\b',(value+' '+attrs).upper())
                    if dielectric:result['query']+=' '+dielectric[1]
            else:result['reason']='Нужен артикул или стандартный SMD-типоразмер. '+CHECK[kind]
            return result
    generic=value.upper().replace('_',' ').strip()
    if kind in ('Q','D') and re.fullmatch(r'[12]N\d{3,6}[A-Z0-9-]*',generic):
        result.update(mode='value',part=generic,reason='Артикул из Value • сверьте исполнение')
        return result
    if kind in ('Q','D','LED'):
        type_map={'Q':{'NPN':'NPN','PNP':'PNP','NMOS':'N-канал','PMOS':'P-канал','MOSFET':'MOSFET'},
                  'D':{'SCHOTTKY':'Шоттки','ШОТТКИ':'Шоттки','ZENER':'стабилитрон','TVS':'TVS','DIODE':'','D':''},
                  'LED':{'LED':'','GREEN':'зелёный','RED':'красный','BLUE':'синий'}}[kind]
        tag=next((v for k,v in type_map.items() if k in generic.split()),None)
        if tag is not None or not re.search(r'\d',value):
            result.update(mode='params',reason=CHECK.get(kind,'Сверьте цвет, полярность и ток'))
            if case and tag is not None:result['query']=' '.join(filter(None,[NAMES[kind],tag,case]))
            return result
    # Guard against reference labels, KiCad generic symbols, packages and ratings.
    if (CODE.fullmatch(value) and re.search('[a-zA-Zа-яА-Я]',value) and len(value)>=3
        and not re.match(r'(?i)^(?:CONN_|TESTPOINT|MOUNTINGHOLE|PINHEADER|JUMPER|SW_|BUS_|USB_|Q_|LED_|I2C$|SPI$|GPIO|SOT[-_]|SOIC[-_]|DIP[-_]|SOD[-_]|SMD[-_])',value)
        and not re.fullmatch(r'(?i)(?:[RCL]?\d+(?:[.,]\d+)?(?:[munpKMG]?[VAFHWΩ]|[umknpR]\d*|[kmg]?Hz|[vV]\d+)|[RCL]\d{1,4}|\d+[xX]\d+|[kKmMuUnNpP]\d+)',value)
        and value.upper() not in refs and not value.startswith(('-', '+','@'))
        and not (kind=='RV' and number('R',value)!=None) and not re.match(r'(?i)^computemodule',value)):
        result.update(mode='value',part=value.upper(),reason='Артикул из Value • сверьте исполнение')
    return result

def token(info):
    text='|'.join(str(info.get(k,'')) for k in ('family','value','footprint','attrs','brand'))
    return 'BOM-'+hashlib.sha256(text.encode()).hexdigest()[:12].upper()

def candidates(info):
    import lookup as l
    q=info.get('query')
    if not q:return []
    doc=l.html(l.client(l.PR)(l.PR+'/search/?'+l.urlencode(dict(query=q)))[0])
    rows={}
    family=info['family']
    for a in doc.select('.table-list__item a.product-preview__title'):
        desc=l.clean(a.parent.select_one('.product-preview__code'))
        mpn=(a.get('title') or l.clean(a)).strip().upper()
        if not MODEL.fullmatch(mpn) or mpn.startswith(('-','+','@')):continue
        if family in ('R','C','L'):
            facts=l.specs(desc)
            unit={'R':'ohm','C':'F','L':'H'}[family]
            if facts.get('family')!=family or facts.get('case')!=info['case'] or facts.get(unit) is None or Decimal(str(facts[unit]))!=Decimal(info['nominal']):continue
            if family=='C' and len(q.split())>2 and q.split()[-1].lower() not in desc.lower():continue
            constraints=info['value']+' '+info['attrs']
            rejected=False
            for name,pattern in (('V',r'(\d+(?:[.,]\d+)?)\s*[VВ]\b'),('tol_pct',r'(\d+(?:[.,]\d+)?)\s*%'),('W',r'(\d+(?:[.,]\d+)?)\s*(?:W|Вт)\b'),('current_A',r'(\d+(?:[.,]\d+)?)\s*[AА]\b')):
                match=re.search(pattern,constraints,re.I)
                if match and name in facts:
                    requirement=float(match[1].replace(',','.'))
                    x=facts[name]
                    if x is None or (x>requirement if name=='tol_pct' else x<requirement):rejected=True
            if rejected:continue
        else:
            if family=='Q' and not re.search('транзистор|mosfet',desc,re.I):continue
            if family=='D' and not re.search('диод|стабилитрон|tvs',desc,re.I):continue
            if family=='LED' and 'светодиод' not in desc.lower():continue
            if any(w in q and w not in desc.upper() for w in ['NPN','PNP']):continue
        url=urljoin(l.PR,a.get('href',''))
        if not url.startswith(l.PR+'/product/'):continue
        l.note_picture(mpn,a)
        rows[mpn]=dict(mpn=mpn,description=desc,url=url)
        if len(rows)>=6:break
    return list(rows.values())

