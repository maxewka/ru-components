"""Offline production purchasing. No network or edits to the source catalogue.

Optional split sourcing uses one price band per supplier and exactly one
MPN/manufacturer pair per BOM line. All sums use integer kopecks.
"""
import os
import sys
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

if not getattr(sys, 'frozen', False) and 'LOCALAPPDATA' in os.environ:
    lib = Path(os.environ['LOCALAPPDATA'])/'Codex/ru-components/lib'
    if lib.is_dir() and str(lib) not in sys.path:
        sys.path.insert(0, str(lib))


def _integer(value, label, low=0, high=10**9):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label} — целое число от {low} до {high}')
    return value


def _money(value, label):
    if value is None:
        return None
    if type(value) not in (int, float) or not 0 <= value <= 10**9:
        raise ValueError(f'{label} — сумма от 0 до 1 000 000 000 ₽')
    raw = Decimal(str(value))*100
    if raw != raw.to_integral_value():
        raise ValueError(f'{label} — введите не более двух знаков после запятой')
    return int(raw)


def _tape(data, raw):
    """Validate the one-time setup allowance plus loss percentage per BOM line."""
    if not isinstance(raw, dict) or type(raw.get('enabled', False)) is not bool:
        raise ValueError('Проверьте настройки технологического запаса')
    fixed = _integer(raw.get('default', 0), 'Запас на ленту', high=10**6)
    pct = raw.get('percent', 0)
    if type(pct) not in (int, float) or not 0 <= pct <= 100:
        raise ValueError('Процент технологического запаса должен быть от 0 до 100')
    # Exact decimal arithmetic, including rates such as 0.1% and 1.15%.
    numerator, denominator = Decimal(str(pct)).as_integer_ratio()
    custom = raw.get('overrides', {})
    if not isinstance(custom, dict):
        raise ValueError('Для индивидуального запаса укажите артикулы и количество')
    mpns = {r['mpn'].upper() for r in data['rows']}
    overrides = {}
    for key, value in custom.items():
        if not isinstance(key, str) or key.upper() not in mpns or key.upper() in overrides:
            raise ValueError(f'В настройках запаса неизвестный или повторный артикул {key}')
        overrides[key.upper()] = _integer(value, 'Запас '+key, high=10**6)
    return raw.get('enabled', False), fixed, numerator, denominator*100, overrides


def _settings(data, settings):
    if not isinstance(settings, dict):
        raise ValueError('Ожидается объект с параметрами расчёта')
    boards = _integer(settings.get('boards', data.get('boards', 1)), 'Тираж', 1, 10**6)
    deadline = settings.get('deadline')
    extra = settings.get('extra', data.get('extra'))
    if deadline is not None:
        _integer(deadline, 'Срок', high=10**6)
    if extra is not None:
        _integer(extra, 'Допустимый излишек', high=10**6)
    stock, approved = settings.get('stock', {}), settings.get('approved', [])
    if not isinstance(stock, dict) or not isinstance(approved, list):
        raise ValueError('Проверьте складские остатки и список разрешённых замен')
    mpns = {r['mpn'].upper() for r in data['rows']}
    if len(mpns) != len(data['rows']):
        raise ValueError('Сначала объедините одинаковые артикулы в BOM')
    available = {}
    for key, value in stock.items():
        if not isinstance(key, str) or key.upper() not in mpns or key.upper() in available:
            raise ValueError(f'В остатках неизвестный или повторный артикул {key}')
        available[key.upper()] = _integer(value, 'Остаток '+key)
    allowed = set()
    for part in approved:
        if not isinstance(part, str):
            raise ValueError('Укажите артикулы разрешённых замен')
        targets = {a[0].upper() for a in data.get('alts', []) if a[1].upper() == part.upper()}
        if len(targets) != 1 or part.upper() in mpns:
            raise ValueError(f'Замена {part} отсутствует или относится к нескольким позициям')
        allowed.add((targets.pop(), part.upper()))
    names = data['vendors']
    raw = settings.get('vendors', [{} for _ in names])
    if not isinstance(raw, list) or len(raw) != len(names):
        raise ValueError('Нужны настройки для каждого поставщика')
    shops = []
    selected=settings.get('buyer',{}).get('carrier','auto')
    if selected not in ('auto','cdek','dellin'):raise ValueError('Неизвестный перевозчик')
    for j, (name, value) in enumerate(zip(names, raw)):
        if not isinstance(value, dict) or type(value.get('enabled', True)) is not bool:
            raise ValueError(f'Проверьте настройки поставщика {name}')
        rates = data['rates'][j] if 'rates' in data else (None, None)
        fees = [(_money(value.get(key, rates[k]), name+' / '+carrier), carrier)
                for k, (key, carrier) in enumerate([('cdek', 'СДЭК'), ('dellin', 'Деловые линии')]) if selected in ('auto',key)]
        fee, carrier = min((pair for pair in fees if pair[0] is not None), default=(None, ''))
        minimum = _money(value.get('minimum', data['minima'][j]), 'Минимальный счёт '+name)
        days = _integer(value.get('days', data.get('transit', 5)), 'Перевозка '+name, high=3650)
        shops.append(dict(name=name, enabled=value.get('enabled', True), minimum=minimum,
                          days=days, fee=fee, carrier=carrier))
    return boards, deadline, extra, available, allowed, shops


def _optimize(options, shops, with_fees, groups=()):
    """Solve lexicographically. Coverage always takes precedence over cost."""
    if not options and not groups:
        return [], True
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import coo_matrix
    m = len(options)
    bounds = [1]*(m+len(shops))
    coverage = [1]*m+[0]*len(shops)
    cost = [o['cents'] for o in options]+[(s['fee'] or 0) if with_fees else 0 for s in shops]
    tie = [int(o['alt'])*(len(shops)+1)+int(o['days'] is None)/(m+1)
           for o in options]+[1]*len(shops)
    def variable(limit=1, covered=0, cents=0, preference=0):
        bounds.append(limit)
        coverage.append(covered)
        cost.append(cents)
        tie.append(preference)
        return len(bounds)-1
    by_row, by_shop = defaultdict(list), defaultdict(list)
    for i, opt in enumerate(options):
        by_row[opt['row']].append(i)
        by_shop[opt['shop']].append(i)
    rows, cols, coeff, lo, hi = [], [], [], [], []

    def constraint(pairs, low, high):
        for col, value in pairs:
            rows.append(len(lo))
            cols.append(col)
            coeff.append(value)
        lo.append(low)
        hi.append(high)

    partial, expenses = [], defaultdict(list)
    for group in groups:
        need, cap, offers = group
        item = offers[0]
        row = item['row']
        select = variable(covered=1, preference=int(item['alt'])*(len(shops)+1))
        by_row[row].append(select)
        indicators, quantities = defaultdict(list), []
        for o in offers:
            j, step = o['shop'], o['step']
            lower, upper = o['lower'], o['upper']
            # Use integers of the exact catalogue step. A binary flag gates
            # both the minimum pack size and the warehouse-specific upper end.
            flag = variable()
            indicators[j].append((flag, 1))
            by_shop[j].append(flag)
            if lower == upper:
                qty = (flag, lower*step)
                expense = (flag, _amount(o['unit'], lower*step))
            else:
                packs = variable(upper)
                constraint([(packs, 1), (flag, -lower)], 0, np.inf)
                constraint([(packs, 1), (flag, -upper)], -np.inf, 0)
                qty = (packs, step)
                num, den = (Decimal(str(o['unit']))*100*step).as_integer_ratio()
                if den == 1:
                    expense = (packs, num)
                else:
                    # cost = floor(packs*num/den + 1/2), per supplier invoice line.
                    cents = variable(_amount(o['unit'], upper*step))
                    constraint([(packs,num),(cents,-den)], -(den//2), den-1-den//2)
                    expense = (cents, 1)
            cost[expense[0]] = expense[1]
            expenses[j].append(expense)
            quantities.append((j, qty))
            partial.append((o, qty, expense))
        for j, flags in indicators.items():
            constraint(flags+[(select,-1)], 0 if len(indicators)==2 else -np.inf, 0)
            # Never add a supplier if the rest already covers the full demand.
            if len(indicators)>2:
                constraint([q for k,q in quantities if k != j]+[(f,cap-need+1) for f,_ in flags], -np.inf, cap)
        amounts = [q for _,q in quantities]
        constraint(amounts+[(select,-need)], 0, np.inf)
        constraint(amounts+[(select,-cap)], -np.inf, 0)

    for indices in by_row.values():
        constraint([(i, 1) for i in indices], 0, 1)
    for j, shop in enumerate(shops):
        indices = by_shop[j]
        # A shop is active iff it has at least one selected line.
        n = len(by_row)
        constraint([(i, 1) for i in indices]+[(m+j, -max(n, 1))], -np.inf, 0)
        constraint([(i, 1) for i in indices]+[(m+j, -1)], 0, np.inf)
        minimum = shop['minimum']
        if minimum:
            # Capping each positive coefficient is exact for this lower bound.
            constraint([(i, min(minimum, options[i]['cents'])) for i in indices if i<m]+expenses[j]
                       + [(m+j, -minimum)], 0, np.inf)
    size = len(bounds)
    mat = coo_matrix((coeff, (rows, cols)), shape=(len(lo), size)).tocsc()
    rules = [LinearConstraint(mat, lo, hi)]
    coverage = np.asarray(coverage, dtype=float)
    cost = np.asarray(cost, dtype=float)

    def run(objective, limit=20):
        result = milp(objective, integrality=np.ones(size), bounds=Bounds(0, bounds),
                      constraints=rules, options={'mip_rel_gap': 0, 'time_limit': limit})
        if result.x is None:
            raise ValueError('Оптимизатор не нашёл проверяемого решения. Уточните ограничения.')
        x = np.rint(result.x).astype(int)
        if np.max(abs(result.x-x)) > 1e-5 or np.any(x<0) or np.any(x>bounds) or any(
                np.any(rule.A@x < rule.lb) or np.any(rule.A@x > rule.ub) for rule in rules):
            raise ValueError('Проверка итоговой корзины не пройдена. Проверьте суммы и минимумы.')
        return x, result.success

    first, ok1 = run(-coverage)
    count = int(coverage@first)
    rules.append(LinearConstraint(coverage, count, count))
    if groups:
        # At most one extra lot per other supplier per covered line.
        # Scale the integer objective so saving one kopeck always outranks
        # reducing the number of parcels, even when many lines can be split.
        penalty = np.zeros(size)
        for flags in by_shop.values():
            penalty[flags] = 1
        objective = cost*(len(shops)*count+1)+penalty
        try:
            second, ok2 = run(objective, 5)
        except ValueError:
            second, ok2 = first, False
    else:
        second, ok2 = run(cost)
    # Keep a deterministic preference for originals and fewer shipments on ties.
    final = second
    if ok1 and ok2 and count and not groups:
        cents = int(cost@second)
        rules.append(LinearConstraint(cost, cents, cents))
        try:
            final, _ = run(tie)
        except ValueError:
            pass  # The first two objectives were certified before this tie-break.
    selected = [options[i] for i in range(m) if final[i]]
    for o, (q,factor), (c,rate) in partial:
        if final[q]:
            amount = int(final[q])*factor
            cents = _amount(o['unit'], amount)
            if cents != int(final[c])*rate:
                raise ValueError('Не совпадает округление суммы партии')
            selected.append(dict(o, buy=amount, cents=cents))
    if groups and not (ok1 and ok2):
        # A time-limited incumbent must not silently replace a better
        # single-supplier plan, especially if only coverage was solved.
        baseline, _ = _optimize(options, shops, with_fees)
        def rank(plan):
            used = {o['shop'] for o in plan}
            delivery = sum(shops[j]['fee'] for j in used) if with_fees else 0
            return (-len({o['row'] for o in plan}), sum(o['cents'] for o in plan)+delivery, len(plan))
        if rank(baseline) <= rank(selected):
            selected = baseline
    return selected, bool(ok1 and ok2)


def _amount(unit, qty):
    return int((Decimal(str(unit))*qty*100).to_integral_value(rounding=ROUND_HALF_UP))


def _groups(bands, lines, extra, stages):
    """Keep only combinations with enough capacity across distinct vendors."""
    groups = []
    for (i, _, _), offers in bands.items():
        need = lines[i]['need']
        capacity = defaultdict(int)
        for o in offers:
            j = o['shop']
            capacity[j] = max(capacity[j], o['upper']*o['step'])
        total = sum(capacity.values())
        if total < need:
            continue
        cap = min(total, need + need*extra//100) if extra is not None else total
        feasible = []
        for o in offers:
            step = o['step']
            lower = max(o['lower'], (need-total+capacity[o['shop']]+step-1)//step)
            if lower <= o['upper']:
                feasible.append(dict(o, lower=lower))
        if len({o['shop'] for o in feasible}) >= 2:
            groups.append((need, cap, feasible))
            stages[i] = 6
    return groups


def solve(data, settings=None):
    """Return a JSON-serializable plan for excel_report.prepare data."""
    boards, deadline, extra, stock, allowed, shops = _settings(data, {} if settings is None else settings)
    split = (settings or {}).get('split', False)
    if type(split) is not bool:
        raise ValueError('Укажите, разрешено ли разделять закупку')
    enabled, fixed, num, den, overrides = _tape(data, (settings or {}).get('tape', {}))
    active = [s for s in shops if s['enabled']]
    with_fees = all(s['fee'] is not None for s in active)
    lines, warnings = [], []
    if (settings or {}).get('buyer',{}).get('kind')=='person':
        warnings.append('Для физлица уточните возможность розничной продажи и цену. В расчёте использованы цены каталогов.')
    for row in data['rows']:
        part = row['mpn']
        issue = row.get('issues')
        if not issue:
            _integer(row['per'], 'Расход '+part, 1)
            _integer(row.get('reserve', 0), 'Запас '+part)
        base = (row.get('per') or 0)*boards
        # Apply once before stock, substitute selection and supplier splitting.
        # Blocked rows retain their BOM figures for reconciliation.
        reserve_fixed, reserve_pct = row.get('reserve') or 0, 0
        if enabled and not issue:
            reserve_fixed = overrides.get(part.upper(), fixed)
            reserve_pct = (base*num+den-1)//den
        reserve = reserve_fixed+reserve_pct
        gross = base+reserve
        on_hand = stock.get(part.upper(), 0)
        # ceil(base * num / den) + base fits iff base * (den + num) <= free * den.
        free=max(0,on_hand-reserve_fixed)
        possible=None if issue else free*den//(row['per']*(den+(num if enabled else 0)))
        used = 0 if issue else min(gross, on_hand)
        line = dict(mpn=part, capacity=possible, base=base, reserve=reserve, reserve_fixed=reserve_fixed,
                    reserve_pct=reserve_pct, gross=gross, stock=on_hand, used=used, need=gross-used, lots=[],
                    buy=0, vendor='', part='', unit=None, cost=0, days=None, url='', brand='',
                    extra=0, carrier='', covered=False, status='red', reason='Нет подходящей партии')
        if issue:
            line.update(status='yellow', reason='Сверить BOM — '+str(issue))
        elif used == gross:
            line.update(status='stock', covered=True, reason='Полностью со склада')
        lines.append(line)
    candidates, stages = {}, defaultdict(int)
    bands = defaultdict(list)
    for price in data['prices']:
        (mpn, part, vendor, brand, available, low, high, step, unit, term,
         prep, url, j, gate, i) = price
        line, shop = lines[i], shops[j]
        if line['mpn'] != mpn or vendor != shop['name']:
            raise ValueError('Предложения не соответствуют BOM или списку поставщиков')
        if line['status'] != 'red':
            continue
        alt = part.upper() != mpn.upper()
        if (alt or gate) and (mpn.upper(), part.upper()) not in allowed:
            continue
        stages[i] = max(stages[i], 1)
        if not shop['enabled']:
            continue
        stages[i] = max(stages[i], 2)
        need = line['need']
        days = None if prep is None else _integer(prep, 'Подготовка '+part)+shop['days']
        in_time = deadline is None or (days is not None and days <= deadline)
        if split and in_time and brand and brand.strip().upper() not in ('','NONE','UNKNOWN','N/A','NONAME','НЕИЗВЕСТНЫЙ'):
            lower = max(1, (low+step-1)//step)
            upper = min(high, available, need-1)//step
            if lower <= upper:
                num, den = (Decimal(str(unit))*100*step).as_integer_ratio()
                if num <= 0:
                    raise ValueError('Проверьте цену партии '+part)
                lower = max(lower,(den+2*num-1)//(2*num))
                if lower <= upper:
                    bands[i,part.upper(),brand.strip().upper()].append(
                        dict(row=i, shop=j, alt=alt, part=part, brand=brand, unit=unit,
                             url=url, days=days, term=term, step=step, lower=lower, upper=upper))
        buy = ((max(low, need)+step-1)//step)*step
        if buy > min(high, available):
            continue
        stages[i] = max(stages[i], 3)
        if extra is not None and 100*(buy-need) > extra*need:
            continue
        stages[i] = max(stages[i], 4)
        if not in_time:
            continue
        stages[i] = 5
        cents = _amount(unit, buy)
        if cents <= 0:
            raise ValueError('Проверьте цену партии '+part)
        opt = dict(row=i, shop=j, cents=cents, alt=alt, part=part, buy=buy, unit=unit,
                   brand=brand, url=url, days=days, term=term)
        # For a fixed row/shop, costs above the invoice minimum never improve
        # feasibility relative to the cheapest option already meeting it.
        key = (i, j, min(cents, shop['minimum'] or 0))
        score = (cents, alt, buy, days is None, days or 0, part)
        if key not in candidates or score < candidates[key][0]:
            candidates[key] = (score, opt)
    groups = _groups(bands, lines, extra, stages)
    chosen, optimal = _optimize([v[1] for v in candidates.values()], shops, with_fees, groups)
    labels = ['Нет предложений по разрешённым артикулам', 'Поставщик отключён',
              'Недостаточно товара с учётом кратности', 'Превышен лимит излишка',
              'Срок неизвестен или превышен', 'Ограничение минимального счёта',
              'Проверьте кратность, лимит излишка и минимальные счета']
    for i, line in enumerate(lines):
        if line['status'] == 'red':
            line['reason'] = labels[stages[i]]
    totals, counts = defaultdict(int), defaultdict(int)
    for o in chosen:
        i, j = o['row'], o['shop']
        line, shop = lines[i], shops[j]
        lot = {k:o[k] for k in ('part','buy','unit','brand','url','days','term')}
        lot.update(vendor=shop['name'],carrier=shop['carrier'],cost=o['cents']/100)
        line['lots'].append(lot)
        totals[j] += o['cents']
        counts[j] += 1
    split_count = 0
    for line in lines:
        lots = line['lots']
        if not lots:
            continue
        review = []
        line.update(lots[0])
        vendors = [o['vendor'] for o in lots]
        if len(lots)>1:
            split_count += 1
            review.append('Разделено между поставщиками — '+str(len(lots)))
            line.update(buy=sum(o['buy'] for o in lots), unit=None, url='', term='',
                        vendor=' + '.join(vendors), carrier=' + '.join(o['carrier'] for o in lots if o['carrier']),
                        cost=sum(_amount(o['unit'],o['buy']) for o in lots)/100,
                        days=None if any(o['days'] is None for o in lots) else max(o['days'] for o in lots))
        if line['part'].upper() != line['mpn'].upper():
            review.append('Разрешённая замена')
        if line['buy'] > line['need']:
            review.append('Излишек '+str(line['buy']-line['need'])+' шт.')
        if line['days'] is None:
            review.append('Срок неизвестен')
        if any(v in ('Платан', 'Промэлектроника') for v in vendors):
            review.append('Сверить кратность')
        if 'ICdarom' in vendors:
            review.append('Срок по оценке комплектации')
        line.update(extra=line['buy']-line['need'], covered=True, status='yellow' if review else 'green',
                    reason=', '.join(review) or 'Исходный артикул и точное количество')
    breakdown = []
    for j in sorted(totals):
        shop = shops[j]
        minimum, fee = shop['minimum'], shop['fee']
        if minimum is None:
            warnings.append('Уточните минимальный счёт у поставщика '+shop['name'])
        breakdown.append(dict(vendor=shop['name'], count=counts[j], carrier=shop['carrier'],
                              minimum=None if minimum is None else minimum/100,
                              parts=totals[j]/100, shipping=None if fee is None else fee/100,
                              total=None if fee is None else (totals[j]+fee)/100))
    covered = sum(line['covered'] for line in lines)
    if covered < len(lines):
        warnings.append(f'Неполный расчёт. Не закрыто {len(lines)-covered} из {len(lines)} позиций.')
    excess = sorted((l for l in lines if l['buy'] and l['extra'] >= l['need']),
                    key=lambda l: -l['extra'])
    if excess:
        detail = ', '.join(f"{l['mpn']} — {l['buy']} вместо {l['need']}" for l in excess[:3])
        warnings.append(f'Заказ как минимум вдвое больше потребности по {len(excess)} поз. '
                        + detail + '. Проверьте лимит излишка.')
    if not with_fees and chosen:
        warnings.append('Сравнение без доставки. Заполните тарифы всех включённых поставщиков.')
    if not optimal:
        warnings.append('Лимит времени. Оптимальность корзины не подтверждена.')
    parts = sum(totals.values())
    shipping = sum(shops[j]['fee'] for j in totals) if with_fees or not chosen else None
    capacity=None if any(l['capacity'] is None for l in lines) else min((l['capacity'] for l in lines),default=0)
    return dict(lines=lines, capacity=capacity, split_count=split_count, parts=parts/100, shipping=None if shipping is None else shipping/100,
                total=None if shipping is None else (parts+shipping)/100, covered=covered,
                count=len(lines), optimal=optimal, warnings=warnings, vendor_totals=breakdown)
