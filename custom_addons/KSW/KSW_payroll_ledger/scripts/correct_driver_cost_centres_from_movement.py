import base64, io, os, re, openpyxl
from collections import Counter, defaultdict
from markupsafe import Markup
COMMIT = os.environ.get('KSW_COMMIT') == '1'
TABUK_WH, TABUK_CC = 'مستودع تبوك 2', 'مركز تكلفة تريلات تبوك'
J = env['ksw.bas.journal']
def norm(s): return re.sub(r'\s+', ' ', (s or '').replace('\xa0', ' ')).strip().lower()
def fold(s): return norm(s).translate(str.maketrans('أإآ', 'ااا'))
def number(s):
    m = re.search(r'(\d{2,6})\s*$', norm(s)); return m.group(1) if m else None
MONTHS = {fold(n): i for i, n in enumerate(['يناير', 'فبراير', 'مارس', 'ابريل', 'مايو', 'يونيو', 'يوليو',
                                            'اغسطس', 'سبتمبر', 'اكتوبر', 'نوفمبر', 'ديسمبر'], 1)}
conn = env['ksw.bas.connector']._bas_connect(); cur = conn.cursor(as_dict=True)
cur.execute("SELECT RTRIM(CODE) code, RTRIM(MCOST) parent, NAME FROM WREF10")
wref = cur.fetchall(); by_name = {norm(w['NAME']): w for w in wref}; by_code = {w['code']: w for w in wref}
cache = {}
def movement(year, month):
    if (year, month) not in cache:
        start = '%04d-%02d-01' % (year, month)
        end = '%04d-%02d-01' % (year + (month == 12), month % 12 + 1)
        cur.execute("""SELECT RTRIM(v.COST_CENTER) truck, RTRIM(v.COST_CENTER2) driver, RTRIM(v.COST_CENTER3) wh, COUNT(*) n
            FROM vou10 v JOIN STR10 s ON s.FTYPE=v.FTYPE AND s.FTYPE2=v.FTYPE2 AND s.CODE2=v.CODE2 AND s.NUMBER1=v.NUMBER1
            WHERE v.FTYPE='600' AND s.ICODE='11032' AND v.FDATE >= %s AND v.FDATE < %s AND ISNULL(v.COST_CENTER2,'') <> ''
            GROUP BY RTRIM(v.COST_CENTER), RTRIM(v.COST_CENTER2), RTRIM(v.COST_CENTER3)""", (start, end))
        d = defaultdict(lambda: {'label': '', 'trucks': Counter(), 'wh': Counter()})
        for r in cur.fetchall():
            e = d[norm(r['driver'])]; e['label'] = r['driver'].replace('\xa0', ' ').strip()
            e['trucks'][r['truck']] += r['n']; e['wh'][r['wh']] += r['n']
        nums = defaultdict(list)
        for k in d:
            if number(k): nums[number(k)].append(k)
        cache[(year, month)] = (d, nums)
    return cache[(year, month)]
total = 0
for st in env['ksw.pay.settlement'].sudo().search([('state', '=', 'done'), ('attachment_id', '!=', False)], order='id'):
    book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(st.attachment_id.datas))); ws = book.active
    if ws.cell(2, 10).value != 'cost_Center2':
        continue
    periods = {(r.period.year, r.period.month) for r in st.item_ids.run_id if r.period}
    stat = Counter(); changes = []
    for row in range(3, ws.max_row + 1):
        code, debit, ref = str(ws.cell(row, 3).value or ''), ws.cell(row, 5).value, ws.cell(row, 7).value or ''
        if not code.startswith('32') or not isinstance(debit, (int, float)):
            continue
        m = re.search(r'شهر\s+(\S+)\s*$', norm(ref))
        month = MONTHS.get(fold(m.group(1))) if m else None
        year = next((y for y, mo in periods if mo == month), st.date.year) if month else None
        if not month:
            stat['no month in ref'] += 1; continue
        d, nums = movement(year, month)
        who = ws.cell(row, 10).value or ''
        key = norm(who)
        if key not in d:
            cands = nums.get(number(who) or '-', [])
            key = cands[0] if len(cands) == 1 else None
        if not key:
            stat['not a trailer driver that month'] += 1; continue
        e = d[key]
        truck, wh = e['trucks'].most_common(1)[0][0], e['wh'].most_common(1)[0][0]
        veh = by_name.get(norm(truck))
        group = by_code[veh['parent']]['NAME'].strip() if veh and veh['parent'] in by_code else None
        site = TABUK_CC if wh == TABUK_WH else group
        new = (truck, e['label'], site or (ws.cell(row, 11).value or '').strip())
        old = tuple((ws.cell(row, c).value or '').strip() for c in (9, 10, 11))
        if new == old:
            stat['already right'] += 1; continue
        stat['corrected'] += 1
        if len(changes) < 4: changes.append((ref.strip()[:40], old, new))
        for c, v in zip((9, 10, 11), new):
            ws.cell(row, c, J._pad(v))
    print(st.name, st.journal_number, dict(stat))
    for ch in changes: print('    ', ch)
    if COMMIT and stat['corrected']:
        buf = io.BytesIO(); book.save(buf); st.attachment_id.write({'raw': buf.getvalue()})
        st.message_post(body=Markup('<strong>Driver cost centres corrected from BAS item movement</strong><br/>'
            '«الحركة التجارية للأصناف» (item 11032) of the line\'s month: truck = the one that carried most of his loads, '
            'driver = BAS label, site = the truck\'s group («مركز تكلفة تريلات تبوك» from مستودع تبوك 2). %(n)s lines.') % {
            'n': stat['corrected']}, subtype_xmlid='mail.mt_note')
        total += 1
conn.close()
print('files updated', total)
if COMMIT: env.cr.commit(); print('COMMITTED')
else: env.cr.rollback(); print('rolled back')
