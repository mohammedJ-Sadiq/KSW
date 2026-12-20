"""Seed each employee's cost centres from BAS, then tag the booked entries.

Run in an Odoo shell (prints a report; rolls back unless KSW_COMMIT=1):

    odoo shell -c <conf> -d <db> --no-http < seed_employee_cost_centres.py

BAS tags every salary / commission expense line with three names
(vou10, FTYPE 018): COST_CENTER the vehicle, COST_CENTER3 the site or
department (-> hr.employee.x_work_cost_centre_id), COST_CENTER2 the man
himself (-> hr.employee.x_analytic_account_id, Employee Cost Centre plan).
The most recent month wins. A field Odoo already holds is never overwritten:
after this, Odoo is the master.

BAS's man is matched to an Odoo employee by, in order, and only when unique:
  1. his x_bas_driver_cost_center (when the name ends in a number, it must be
     his x_employee_no: some hold another man's name);
  2. the number the name ends in = x_employee_no;
  3. every word of the name in the BAS name of his loan account (Saudis are
     tagged «كاظم الاحمر», the account is «سلف كاظم علي كاظم الاحمر»).
Anyone left over is listed, never guessed.
"""
import os
import re
from collections import Counter, defaultdict

COMMIT = os.environ.get('KSW_COMMIT') == '1'
SINCE = os.environ.get('KSW_SINCE', '2026-06-01')
Imp = env['ksw.bas.gl.import']
Analytic = env['account.analytic.account'].sudo().with_context(active_test=False)
Employee = env['hr.employee'].sudo().with_context(active_test=False)
company = env.company


def norm(s):
    return re.sub(r'\s+', ' ', (s or '').replace('\xa0', ' ')).strip().lower()


ARABIC_FOLD = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ى': 'ي', 'ة': 'ه', 'ؤ': 'و', 'ئ': 'ي'})


def words(s):
    s = re.sub(r'[\d/\\\-_.()]+', ' ', norm(s).translate(ARABIC_FOLD))
    s = re.sub(r'\bعبد ', 'عبد', re.sub(r'\bال ', 'ال', s))   # «ال زاهر», «عبد الله»
    out = set()
    for w in s.split():
        if w in ('سلف', 'h', 'h1'):
            continue
        if w.startswith('ال') and len(w) > 4:
            w = w[2:]
        out.add(w)
    return out


def number(s):
    m = re.search(r'(\d{2,6})\s*$', norm(s))
    return m.group(1) if m else None


conn = Imp._bas_connect()
cur = conn.cursor(as_dict=True)
cur.execute("SELECT RTRIM(CODE) code, NAME FROM WREF10 ORDER BY CODE")
by_name, code_name = {}, {}
for r in cur.fetchall():
    code_name[r['code']] = (r['NAME'] or '').strip() or r['code']
    by_name.setdefault(norm(r['NAME']), r['code'])
cur.execute("""
    SELECT FDATE, RTRIM(FCODE) fcode, RTRIM(ISNULL(COST_CENTER,'')) cc1, RTRIM(ISNULL(COST_CENTER2,'')) cc2,
           RTRIM(ISNULL(COST_CENTER3,'')) cc3, RTRIM(ISNULL(REF,'')) ref
    FROM vou10
    WHERE FTYPE = '018' AND FDATE >= %s AND FCODE LIKE '32%%'
      AND NUMBER1 IN (SELECT NUMBER1 FROM vou10 WHERE FTYPE = '018' AND FDATE >= %s
                      AND FCODE LIKE '32%%' GROUP BY NUMBER1 HAVING COUNT(*) >= 20)
    ORDER BY FDATE""", (SINCE, SINCE))
latest, by_ref = {}, {}
all_rows = cur.fetchall()
for r in all_rows:
    if r['cc2']:
        latest[norm(r['cc2'])] = r
    elif r['ref'] and (r['cc3'] or r['cc1']):
        by_ref[norm(r['ref'])] = r      # no employee tag (Saudis, the camp): named in the ref
employees = Employee.search([('company_id', 'in', [company.id, False])])
loan_codes = [e.x_loan_acc_no.strip() for e in employees if (e.x_loan_acc_no or '').strip()]
loan_name = {}
for i in range(0, len(loan_codes), 500):
    chunk = loan_codes[i:i + 500]
    cur.execute("SELECT RTRIM(DCODE1) c, DNAME n FROM cod10 WHERE DCODE1 IN %s", (tuple(chunk),))
    loan_name.update({r['c']: r['n'] for r in cur.fetchall()})
conn.close()

by_cc = defaultdict(list)
by_no = defaultdict(list)
for e in employees:
    if e.x_bas_driver_cost_center:
        by_cc[norm(e.x_bas_driver_cost_center)].append(e)
    if (e.x_employee_no or '').strip():
        by_no[str(e.x_employee_no).strip()].append(e)
loan_words = {e.id: words(loan_name.get((e.x_loan_acc_no or '').strip())) for e in employees}

RANK = {'driver cost centre': 0, 'employee no.': 1, 'loan account name': 1}
matched, layer_of, how, unmatched, conflicts = {}, {}, Counter(), [], []
for key, r in latest.items():
    no = number(r['cc2'])
    found, layer = None, None
    cands = [e for e in by_cc.get(key, []) if not no or not e.x_employee_no
             or str(e.x_employee_no).strip() == no]
    if len(cands) == 1:
        found, layer = cands[0], 'driver cost centre'
    elif no and len(by_no.get(no, [])) == 1:
        found, layer = by_no[no][0], 'employee no.'
    elif not no:
        w = words(r['cc2'])
        cands = [e for e in employees if len(w) >= 2 and w <= loan_words[e.id]]
        if len(cands) == 1:
            found, layer = cands[0], 'loan account name'
    if not found:
        unmatched.append(r['cc2'])
        continue
    if found.id in matched:
        # Two BAS names for one man: the surer match wins, then the newer month.
        old = matched[found.id]
        if (RANK[layer], -r['FDATE'].timestamp()) > (RANK[layer_of[found.id]], -old['FDATE'].timestamp()):
            conflicts.append((found.name, 'kept', old['cc2'], 'skipped', r['cc2']))
            continue
        conflicts.append((found.name, 'kept', r['cc2'], 'skipped', old['cc2']))
        how[layer_of[found.id]] -= 1
    matched[found.id] = r
    layer_of[found.id] = layer
    how[layer] += 1

MONTHS = {'يناير', 'فبراير', 'مارس', 'ابريل', 'مايو', 'يونيو', 'يوليو', 'اغسطس',
          'سبتمبر', 'اكتوبر', 'نوفمبر', 'ديسمبر'}
ref_matched = 0
for key, r in sorted(by_ref.items(), key=lambda kv: kv[1]['FDATE']):
    w = words(r['ref']) - MONTHS - {'محول', 'بالبنك', 'يالبنك', 'راتب', 'رواتب', 'اضافي', 'بدل'}
    if len(w) < 2:
        continue
    cands = [e for e in employees if w <= loan_words[e.id]]
    if len(cands) != 1 or (cands[0].id in matched and layer_of[cands[0].id] != 'reference'):
        continue
    matched[cands[0].id] = r
    if layer_of.get(cands[0].id) != 'reference':
        ref_matched += 1
    layer_of[cands[0].id] = 'reference'
how['salary reference (no employee tag)'] = ref_matched

emp_root = Imp._employee_root_plan()
cc_roots = Imp._cost_centre_root_plans()
cc_acc = {a.x_bas_code: a for a in Analytic.search(
    [('x_bas_code', '!=', False), ('root_plan_id', 'in', cc_roots.ids)])}
emp_acc = {a.x_bas_code: a for a in Analytic.search(
    [('x_bas_code', '!=', False), ('root_plan_id', '=', emp_root.id)])}


def employee_account(code):
    if code not in emp_acc:
        emp_acc[code] = Analytic.create({
            'name': code_name[code], 'code': code, 'x_bas_code': code,
            'plan_id': emp_root.id, 'company_id': company.id})
    return emp_acc[code]


set_work = set_own = kept = 0
no_account = Counter()
for emp_id, r in matched.items():
    e = Employee.browse(emp_id)
    vals = {}
    code1 = by_name.get(norm(r['cc1']))
    code3 = code1 if code1 in cc_acc and cc_acc[code1].root_plan_id.x_bas_code == Imp._COST_CENTRE_ROOT \
        else by_name.get(norm(r['cc3']))
    if not e.x_work_cost_centre_id:
        if code3 in cc_acc:
            vals['x_work_cost_centre_id'] = cc_acc[code3].id
            set_work += 1
        elif r['cc3']:
            no_account[r['cc3']] += 1
    else:
        kept += 1
    code2 = by_name.get(norm(r['cc2']))
    if not e.x_analytic_account_id and r['cc2']:
        if code2:
            vals['x_analytic_account_id'] = employee_account(code2).id
            set_own += 1
        else:
            no_account[r['cc2']] += 1
    if vals:
        e.write(vals)


def work_code(r):
    code1 = by_name.get(norm(r['cc1']))
    if code1 in cc_acc and cc_acc[code1].root_plan_id.x_bas_code == Imp._COST_CENTRE_ROOT:
        return code1
    return by_name.get(norm(r['cc3']))


def unanimous(rows):
    """The one work cost centre of these BAS lines, else their one COST_CENTER3, else None."""
    if len(rows) < 5:
        return None
    for pick in (work_code, lambda r: by_name.get(norm(r["cc3"]))):
        codes = {pick(r) for r in rows}
        if len(codes) == 1 and None not in codes:
            return codes.pop()
    return None


# A posting group whose wage account BAS always charges to one cost centre
# gets it as its default (Saudis M, Transport, the camps' Investments).
rows_by_code = defaultdict(list)
for r in all_rows:
    rows_by_code[r['fcode']].append(r)
Posting = env['ksw.payroll.posting']
group_defaults = []
for group in env['ksw.payroll.posting.group'].sudo().search([]):
    row = group.map_ids.filtered(lambda m: not m.category_id)[:1]
    code = unanimous(rows_by_code.get(row.account_id.code, [])) if row else None
    if code in cc_acc and not group.cost_centre_id:
        group.cost_centre_id = cc_acc[code]
        group_defaults.append((group.name, row.account_id.code, cc_acc[code].name))

# A Saudi BAS does not tag by name, on an account whose untagged lines all go
# to one cost centre (Main Office 3201010001: «مركز تكلفة الموظفين السعوديين»).
saudi = env.ref('base.sa')
saudis_set = []
for e in employees.filtered(lambda e: e.id not in matched and not e.x_work_cost_centre_id
                            and e.country_id == saudi):
    staff = Posting._staff_entity(e, company)
    group = Posting._posting_group(e, staff, staff) if staff else None
    if not group or group.cost_centre_id:
        continue
    wage = Posting._account(e, group, False)
    code = unanimous([r for r in rows_by_code.get(wage.code, []) if not r['cc2']])
    if code in cc_acc:
        e.x_work_cost_centre_id = cc_acc[code]
        saudis_set.append(e.name)
print('posting group defaults set:', group_defaults)
print('Saudis given their account\'s cost centre: %d' % len(saudis_set))

print('BAS men since %s: %d tagged + %d named in a ref, matched %d %s, unmatched tags %d' % (
    SINCE, len(latest), len(by_ref), len(matched), dict(how), len(unmatched)))
print('set work cost centre %d, own cost centre %d, already set (kept) %d' % (set_work, set_own, kept))
print('names with no cost centre in Odoo:', dict(no_account))
print('older duplicates skipped:', conflicts[:20])
print('unmatched BAS names:', unmatched)

moves = env['account.move'].sudo().search([
    ('state', '=', 'posted'), ('journal_id.code', 'in', ('SAL', 'COMM')),
    ('company_id', '=', company.id)])
before = len(moves.line_ids.filtered('analytic_distribution'))
changed = env['ksw.payroll.ledger']._restamp_cost_centres(moves)
env.flush_all()
expense = moves.line_ids.filtered(lambda l: (l.account_id.account_type or '').startswith('expense'))
tagged = expense.filtered('analytic_distribution')
print('entries %d; lines re-tagged %d; tagged lines before %d after %d' % (
    len(moves), changed, before, len(moves.line_ids.filtered('analytic_distribution'))))
print('expense debit tagged %.2f of %.2f' % (sum(tagged.mapped('debit')), sum(expense.mapped('debit'))))
missing = defaultdict(float)
for line in expense - tagged:
    missing[line.x_employee_id.name or '(no employee)'] += line.debit
print('untagged expense by employee (top 40):')
for name, amount in sorted(missing.items(), key=lambda kv: -kv[1])[:40]:
    print('   %10.2f  %s' % (amount, name))
print('untagged employees: %d, %.2f' % (len(missing), sum(missing.values())))

if COMMIT:
    env.cr.commit()
    print('COMMITTED')
else:
    env.cr.rollback()
    print('rolled back (KSW_COMMIT=1 to keep)')
