"""Build a project, compare scenarios and export drafts without a running server."""
from pathlib import Path
import argparse,sys,json
import procurement as app,intake,excel_report,lookup,production,approvals,standards
def run():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',type=Path,help='BOM XLSX/CSV or saved .komplekt')
    ap.add_argument('--quotes',type=Path,help='Existing tiered JSONL for offline generation')
    ap.add_argument('--online',action='store_true',help='Send part numbers to the four price suppliers')
    ap.add_argument('--audit',action='store_true')
    ap.add_argument('--choices',type=Path,help='Reviewed KiCad row keys to exact MPN, JSON object')
    ap.add_argument('--company',help='Use a named local library of standard parts')
    ap.add_argument('--no-standards',action='store_true')
    ap.add_argument('--resolve-lcsc',action='store_true',help='Resolve exact LCSC codes during audit')
    ap.add_argument('--extended',action='store_true',help='Also discover new analogs')
    ap.add_argument('--refresh',action='store_true',help='Bypass price cache')
    ap.add_argument('--tape-fixed',type=int)
    ap.add_argument('--tape-percent',type=float)
    ap.add_argument('--find-params',action='store_true',help='Look up parametric candidates during --audit')
    ap.add_argument('--out',type=Path,help='New .komplekt file')
    ap.add_argument('--settings',type=Path,help='JSON settings or exported Расчёт.json')
    ap.add_argument('--boards',type=int)
    ap.add_argument('--deadline',type=int)
    ap.add_argument('--extra',type=int)
    ap.add_argument('--split',action=argparse.BooleanOptionalAction,default=None)
    ap.add_argument('--use-library',action=argparse.BooleanOptionalAction,default=None)
    ap.add_argument('--home',type=Path,help='Folder with local approvals.sqlite3')
    ap.add_argument('--revision',help='Product and board revision')
    group=ap.add_mutually_exclusive_group()
    group.add_argument('--list-approvals',action='store_true')
    group.add_argument('--remember',nargs=2,metavar=('ORIGINAL','CANDIDATE'))
    group.add_argument('--revoke',type=int)
    ap.add_argument('--maker',action='append',default=[])
    ap.add_argument('--note',default='')
    ap.add_argument('--drafts',type=Path,help='New drafts ZIP')
    args=ap.parse_args()
    registry=approvals.Registry(args.home)
    if args.revision and len(args.revision)>80:ap.error('Укажите ревизию до 80 символов')
    if (args.list_approvals or args.remember or args.revoke is not None) and args.source.suffix.lower()!='.komplekt':
        ap.error('Для управления допусками откройте .komplekt')
    sys.stdout.reconfigure(encoding='utf8')
    for p,ext in ((args.out,'.komplekt'),(args.drafts,'.zip')):
        if p and (p.exists() or p.suffix.lower()!=ext):ap.error('Укажите новое имя файла '+ext)
    if args.source.suffix.lower()=='.komplekt':
        if args.online or args.quotes or args.audit:ap.error('Для поиска и аудита нужен исходный BOM')
        d=app.snapshot(args.source.read_bytes())
    else:
        choices=json.loads(args.choices.read_text('utf-8-sig')) if args.choices else {}
        if not isinstance(choices,dict) or not all(isinstance(v,str) for v in choices.values()):
            ap.error('Нужен JSON со строковыми ключами и артикулами')
        audit=intake.read_bom(args.source)
        folder=args.home or approvals.home()
        selected={}
        if not args.no_standards and not args.quotes:
            selected=standards.Standards(folder).suggest(audit,args.company)
        if args.resolve_lcsc or args.online:
            selected.update(app.resolve_codes(audit,folder))
        selected.update(choices)
        if args.audit:
            audit['suggested_choices']=selected
            if choices:
                audit=intake.read_bom(args.source,choices)
                audit['suggested_choices']=selected
        elif selected:
            audit=intake.read_bom(args.source,selected)
        if args.find_params:
            if not args.audit:ap.error('--find-params применяется с --audit')
            import recognition,time
            for row in audit['rows']:
                info=row.get('recognition',{})
                if info.get('query') and not info['part'] and len(row['issues'])==1:
                    info['candidates']=recognition.candidates(info)
                    time.sleep(2.1)
        if args.audit:
            print(json.dumps(audit,ensure_ascii=False))
            return
        if bool(args.online)==bool(args.quotes):ap.error('Выберите --online или --quotes')
        if args.quotes:
            rows=[json.loads(line) for line in args.quotes.read_text('utf-8-sig').splitlines() if line.strip()]
            mapping={x['mpn'].upper():x for x in rows}
            if len(mapping)!=len(rows) or set(mapping)!={r['mpn'] for r in audit['rows']}:
                raise ValueError('Артикулы снимка и спецификации не совпадают')
            for r in audit['rows']:
                old=mapping[r['mpn']]
                if lookup.brand_key(old.get('brand',''))!=lookup.brand_key(r['brand']):
                    raise ValueError('Изменилось требование к производителю '+r['mpn'])
        else:
            rows=intake.make_results(audit)
            if args.use_library is not False:registry.seed(audit,rows,args.revision or '')
            vendors=list(excel_report.NAMES)
            stats=app.prices(rows,vendors,folder,dict(extended=args.extended,refresh=args.refresh))
        d=app.catalog(rows,audit)
        if args.online:d['search']=stats
    if args.revision is not None:d['revision']=args.revision.strip()
    if args.remember:
        registry.remember(d,args.source.stem,*[x.upper() for x in args.remember],
                          [x.strip().upper() for x in args.maker],args.note)
    if args.revoke is not None:registry.revoke(args.revoke)
    if args.list_approvals or args.remember or args.revoke is not None:
        print(json.dumps(registry.view(d),ensure_ascii=False))
        return
    settings=app.defaults(d)
    if args.settings:
        user=json.loads(args.settings.read_text('utf-8-sig'))
        settings.update(user.get('settings',user))
    for k in ('boards','deadline','extra','split','use_library'):
        if getattr(args,k) is not None:settings[k]=getattr(args,k)
    if args.tape_fixed is not None or args.tape_percent is not None:
        settings['tape']['enabled']=True
        if args.tape_fixed is not None:settings['tape']['default']=args.tape_fixed
        if args.tape_percent is not None:settings['tape']['percent']=args.tape_percent
    result=registry.calculate(d,settings)
    if args.out:
        with args.out.open('xb') as f:f.write(app.project(d))
    if args.drafts:
        payload=app.drafts(args.source.stem,d,settings,result)
        with args.drafts.open('xb') as f:f.write(payload)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
if __name__=='__main__':
    try:run()
    except (ValueError,OSError) as exc:sys.exit(str(exc))

