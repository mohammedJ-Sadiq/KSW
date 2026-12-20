# -*- coding: utf-8 -*-
"""Restructure hr.department to the tree agreed with the GM (15 Dec 2026).

The department tree answers one question, who reports to whom. Location is
hr.work.location, money stays on posting groups / ledger entities, the legal
entity stays ONE company, and who decides the GM steps is the business unit.

    Al-Kawther Group (Hussain)
    |-- Accounting                          (Finance + Accounting; Salwa's one employee)
    |-- Human Resources / Security, HR-IST, ALHAYAT-IST
    |-- Kawther Sweet Water (Mohammed Amin; Shamim in the GM's office)
    |   |-- Sales & Collection
    |   |-- Customer Service / Heavy Vehicles
    |   |                    / Light Vehicles / Tariq, Disouky, VO
    |   |-- Operations & Maintenance, Workshop, IT & Development
    |   `-- Tabuk, Al-Hayat              (regions with their own head)
    |-- Equipment Rental & Transportation
    |-- Jubail Compound
    |-- Nokhba Generations Private Schools (NGP)
    `-- Affiliated Entities

Naming rules (KSW-Brain, Companies vs Departments vs Analytic): a department
is named by its work in its staff's words; no person, code or abbreviation
except the Light Vehicles teams and HR-IST / ALHAYAT-IST; delivery sites and
towns are work locations, never departments; "Branch" never names one.

Every money and authority value inherited through parent_id (accounting
approvers, posting group, ledger entity, home workshop, and the GM where a
department names one) is pinned on the department before it moves, wherever
the new parent would answer differently. The report at the end diffs every
employee's effective values before and after; anything other than the
department name changing is listed.

Departments and employees are matched by id AND name (ids are shared between
KSWCO and its dev copy). An employee whose id does not match is looked up by
exact name, and the report says so; anything still not found is skipped and
reported, never guessed.

    # dry run: prints the report, rolls back
    .venv/bin/python odoo-bin shell -c KSW_dev.conf --http-port=18070 \
        < custom_addons/KSW/KSW_base_security/scripts/restructure_departments.py

    # apply
    KSW_APPLY=1 .venv/bin/python odoo-bin shell -c KSW_dev.conf --http-port=18070 \
        < custom_addons/KSW/KSW_base_security/scripts/restructure_departments.py

Re-running is safe: departments are found by name (current or earlier)
before being created, and every write sets a target value. It also runs
from a database that already has the November 2026 tree (dev).
"""
import os

APPLY = os.environ.get('KSW_APPLY') == '1'

# Existing departments: id -> (names it may carry today, new en, new ar, parent key)
# parent key is a NEW department key below, an existing id, or None.
EXISTING = {
    292: (('Accounting',), 'Accounting', 'المحاسبة', 'root'),
    278: (('HR', 'Human Resources'), 'Human Resources', 'الموارد البشرية', 'root'),
    293: (('Housing', 'Security'), 'Security', 'الأمن والحراسة', 278),
    # IST = Saudi employees with special treatment; names kept as they are (user, 2026-12-15)
    294: (('HR-IST', 'Saudi Staff (Remote) - Kawther'), 'HR-IST', 'HR-IST', 278),
    291: (('ALHAYAT-IST', 'Saudi Staff (Remote) - Al-Hayat'), 'ALHAYAT-IST', 'ALHAYAT-IST', 278),
    3: (('Sales',), 'Sales & Collection', 'المبيعات والتحصيل', 'ksw'),
    283: (('Supply Chain', 'Supply Chain - Dammam', 'Distribution - Dammam'),
          'Heavy Vehicles', 'المركبات الثقيلة', 'cs'),
    296: (("Tariq's Branch",), 'Tariq', 'طارق', 'light'),
    297: (("Disouky's Branch",), 'Disouky', 'الدسوقي', 'light'),
    298: (('VO',), 'VO', 'VO', 'light'),
    280: (('Maintenance',), 'Operations & Maintenance', 'التشغيل والصيانة', 'ksw'),
    279: (('Workshop',), 'Workshop', 'الورشة', 'ksw'),
    284: (('Tabuk', 'Supply Chain - Tabuk', 'Distribution - Tabuk'), 'Tabuk', 'تبوك', 'ksw'),
    287: (('ALHAYAT', 'Al-Hayat Branch'), 'Al-Hayat', 'الحياة', 'ksw'),
    290: (('Equipment Rental Department',), 'Equipment Rental & Transportation', 'تأجير المعدات والنقليات', 'root'),
    285: (('Compound',), 'Jubail Compound', 'كامب الجبيل', 'root'),
    288: (('Non-K', 'Affiliated - Non-KSW'), 'Affiliated Entities', 'جهات تابعة', 'root'),
}
# New departments: key -> (en, ar, parent key, earlier names it may carry)
NEW = [
    ('root', 'Al-Kawther Group', 'مجموعة الكوثر', None, ()),
    ('ksw', 'Kawther Sweet Water', 'الكوثر للمياه', 'root', ()),
    ('it', 'IT & Development', 'تقنية المعلومات والتطوير', 'ksw', ()),
    ('cs', 'Customer Service', 'خدمة العملاء', 'ksw', ('Distribution',)),
    ('light', 'Light Vehicles', 'المركبات الخفيفة', 'cs', ('Route Sales',)),
    ('schools', 'Nokhba Generations Private Schools (NGP)', 'مدارس نخبة الأجيال الأهلية', 'root',
     ('Jubail Schools',)),
]
# Every department's head: department key or id -> (employee id, name fragment)
MANAGERS = {
    'root': (9753, 'HUSSAIN ABD RAB'),
    292: (9752, 'MAJDI'),
    278: (9859, 'KADEM'), 293: (9859, 'KADEM'), 294: (9859, 'KADEM'), 291: (9859, 'KADEM'),
    'ksw': (9943, 'MOHAMMED AMIN'),
    3: (9942, 'MORTDOH'),
    'cs': (9943, 'MOHAMMED AMIN'),       # the GM heads Customer Service (GM, 2026-12-15)
    283: (10067, 'MISHAL'),
    'light': (9943, 'MOHAMMED AMIN'),    # and Light Vehicles
    296: (9935, 'Tariq Abu Al-Hassan'),
    297: (9931, 'DESOUKY'),
    298: (9860, 'MUJTABA'),
    280: (9940, 'ALAA MOHAMMAD'),
    279: (9939, 'ISSAM ALI'),
    'it': (9938, 'JAFAR SADIQ'),
    284: (9944, 'Azouni'),
    287: (9777, 'Jehad M. Shakhs'),
    290: (9812, 'Taha Hussein'),
    285: (10245, 'AHMED NAZMI'),
    'schools': (9859, 'KADEM'),          # all four already report to him
    288: (9859, 'KADEM'),
}
# Folded into another department: its people move, then it is archived.
# source (id, or name for a department only the Nov 2026 run created) -> (names it may carry, target)
MERGE = [
    (277, ('Finance', 'Finance & Accounting'), 292),
    (289, ('Salwa',), 292),                  # its one employee works for Majdi; Salwa is his work location
    (295, ('HR-Management',), 278),
    ('Executive Office', ('Executive Office',), 'root'),
    ('Office Services', ('Office Services',), 'ksw'),
    ('External Management', ('External Management',), 288),
    ('Group Shared Services', ('Group Shared Services',), None),
    ('Bulk Distribution', ('Bulk Distribution',), None),
]
# Empty already, or emptied by the moves; archived, never deleted.
ARCHIVE = {1: 'Administration', 2: 'Management', 4: 'Research & Development',
           281: 'Nabia', 282: 'non-Main Office', 286: 'IST',
           299: 'Testing', 2079: 'Unassigned (migrated)'}

# Employee moves: id -> (name fragment, department key or id)
MOVES = {
    9753: ('HUSSAIN ABD RAB', 'root'),
    9943: ('MOHAMMED AMIN', 'ksw'),
    9930: ('SHAMIM', 'ksw'),
    9938: ('JAFAR SADIQ', 'it'),
    9945: ('ALBASTI', 'it'),
    9937: ('al mahmoud', 293),
    9942: ('MORTDOH', 3),
    9935: ('Tariq Abu Al-Hassan', 296),
    9931: ('DESOUKY', 297),
    9752: ('MAJDI', 292),
    11038: ('Ali H. Shakhs', 285),
    10773: ('JABEDUL ISLAM', 296),
    10774: ('HAMADA KHALAF', 296),
    11046: ('TAMER MOHAMED', 296),
    10776: ('EMAD ALY', 283),
    # Non-K split (user, 2026-11-13): the schools are NGP, the rest stay Affiliated
    9905: ('ALIKOYA', 'schools'), 9908: ('MAHMOUD AHMED ADAM', 'schools'),
    9912: ('MOHAMED AHMED MOHAMED NADA', 'schools'), 9907: ('RIASAT', 'schools'),
    9906: ('JEHAD MOHAMMED', 288), 9924: ('صادق', 288),
    9903: ('BARKAT', 288), 9904: ('KHOKON', 288),
    9900: ('AZHAR', 288), 9902: ('SHAHID', 288),
}
TESTING = 299
# (Nov 2026 set Kadem as Ali H. Shakhs's manager; dropped Dec 2026: he is the Compound unit's GM.)
# Jehad M. Shakhs heads Al-Hayat, under Kawther Sweet Water: Mohammed Amin manages him
AMIN, AMIN_MANAGED = 9943, {9777: 'Jehad M. Shakhs'}
# Not people: archived with the Testing department
JUNK_EMPLOYEES = {10771: 'Payslip for june 2026', 11064: 'Nabia',
                  None: ('MGR Employee', 'SUB Employee', 'OTHER Employee')}
ADMIN_EMPLOYEE = 1   # employee 'Admin': the admin login's record, not a person: no department
HAYAT_WORKSHOP_CODE = 'HYT'
# Business units carry the same names as their departments
UNIT_NAMES = {'KSW': ('Kawther Sweet Water', 'الكوثر للمياه'),
              'Compound': ('Jubail Compound', 'كامب الجبيل'),
              'Equipment Rental': ('Equipment Rental & Transportation', 'تأجير المعدات والنقليات')}

# Locations: name -> (ar, department keys/ids whose members work there, employee ids)
LOCATIONS = {
    'Nabiya': ('النابية', [], []),        # site of Kawther Sweet Water; who works there is not recorded
    'Jubail': ('الجبيل', [285, 'schools'], []),
    'Al-Hassa': ('الأحساء', [287], []),
    'Tabuk': ('تبوك', [284], []),
    'Salwa': ('سلوى', [], [(9929, 'KANDIL')]),
}
# Set by the Nov 2026 run, wrongly: Heavy Vehicles serve many sites, none of them Dammam
CLEAR_LOCATIONS = {'Dammam': [283]}

PINNED = ('x_gm_id', 'x_accountant_ids', 'x_posting_group_id', 'x_ledger_entity_id', 'x_workshop_id')
report = []


def say(msg):
    report.append(msg)
    print(msg)


def chain_value(dept, field):
    """What dept effectively gets for field by walking parent_id, like the
    code that reads it does (empty = falls to the company default)."""
    while dept:
        if dept[field]:
            return dept[field]
        dept = dept.parent_id
    return dept.browse()


def snapshot(env):
    Dept = env['hr.department']
    have = [f for f in PINNED if f in Dept._fields]
    Posting = env['ksw.payroll.posting'] if 'ksw.payroll.posting' in env else None
    Workshop = env['ksw.workshop'] if 'ksw.workshop' in env and 'x_workshop_id' in Dept._fields else None
    out = {}
    for emp in env['hr.employee'].search([]):
        d = emp.department_id
        row = {
            'department': d.complete_name or '',
            'manager': emp.parent_id.name or '',
            'time off approver': emp.leave_manager_id.login or '',
            'GM': d.x_effective_gm_id.name or '',
            'business unit': d.x_effective_business_unit_id.name or '' if 'x_effective_business_unit_id' in Dept._fields else '',
            'accountants': ', '.join(sorted(d.x_effective_accountant_ids.mapped('name'))),
        }
        if Posting is not None:
            company = emp.company_id
            staff = Posting._staff_entity(emp, company)
            row['ledger entity'] = staff.display_name or ''
            row['posting group'] = Posting._posting_group(emp, staff, Posting._default_entity(company)).display_name or ''
        if Workshop is not None:
            row['home workshop'] = Workshop._for_department(d).display_name if d else ''
        out[emp.id] = row
    return out, have


def run(env):
    env = env(context=dict(env.context, lang='en_US', tracking_disable=True), su=True)
    Dept, Emp = env['hr.department'], env['hr.employee']
    before, pinned_fields = snapshot(env)
    skipped = []
    new_ids = {}

    def dept_of(key):
        return Dept.browse(new_ids[key] if isinstance(key, str) else key)

    def emp_of(eid, frag):
        """The employee by id if the name agrees, else the one active employee
        whose name contains frag (ids differ between some databases)."""
        e = Emp.browse(eid).exists()
        if e and frag.lower() in e.name.lower():
            return e
        found = Emp.search([('name', 'ilike', frag)])
        if len(found) == 1:
            say('matched by name: %s (id %s here, %s expected)' % (found.name, found.id, eid))
            return found
        skipped.append('employee %s: expected %r, found %r' % (eid, frag, e.name if e else None))
        return Emp

    # Al-Hayat's own workshop, set first so the pin below protects it
    if 'x_workshop_id' in Dept._fields and 'ksw.workshop' in env:
        hayat_ws = env['ksw.workshop'].search([('code', '=', HAYAT_WORKSHOP_CODE)], limit=1)
        hayat = Dept.browse(287).exists()
        if hayat_ws and hayat and hayat.x_workshop_id != hayat_ws:
            hayat.x_workshop_id = hayat_ws
            # intended change: make it the baseline so the diff shows only surprises
            for emp in Emp.search([('department_id', 'child_of', hayat.id)]):
                before[emp.id]['home workshop'] = hayat_ws.display_name
            say('Al-Hayat home workshop -> %s' % hayat_ws.display_name)

    # 1. existing departments are what we think they are
    ok = {}
    for did, (names, en, _ar, _parent) in EXISTING.items():
        d = Dept.browse(did).exists()
        ok[did] = bool(d) and d.name in (*names, en)
        if not ok[did]:
            skipped.append('department %s: expected %r, found %r' % (did, names[0], d.name if d else None))
    merges = []
    for src, names, target in MERGE:
        d = (Dept.browse(src).exists() if isinstance(src, int)
             else Dept.search([('name', '=', src)], limit=1))
        if d and d.name in names:
            merges.append((d, target))

    # 2. effective values per department, before anything moves
    old_effective = {d.id: {f: chain_value(d, f) for f in pinned_fields} for d in Dept.search([])}

    # 3. new departments (found by name first: re-runnable)
    for key, en, ar, parent, earlier in NEW:
        d = Dept.search([('name', 'in', [en, *earlier]), ('id', 'not in', list(EXISTING))], limit=1)
        vals = {'name': en, 'parent_id': dept_of(parent).id if parent else False}
        if d:
            d.write(vals)
        else:
            d = Dept.create(vals)
            say('created %s' % en)
        d.with_context(lang='ar_001').name = ar
        new_ids[key] = d.id

    # 4. re-parent / rename existing departments
    for did, (_names, en, ar, parent) in EXISTING.items():
        if not ok[did]:
            continue
        d = Dept.browse(did)
        d.write({'name': en, 'parent_id': dept_of(parent).id if parent else False})
        d.with_context(lang='ar_001').name = ar

    # 5. heads
    for key, (eid, frag) in MANAGERS.items():
        if isinstance(key, int) and not ok.get(key, True):
            continue
        e = emp_of(eid, frag)
        if e:
            dept_of(key).manager_id = e

    # 6. pin anything the new parent would answer differently
    env.flush_all()
    for d in Dept.search([('id', 'in', list(old_effective))]):
        for f in pinned_fields:
            was, now = old_effective[d.id][f], chain_value(d, f)
            if was != now:
                d[f] = was
                say('pinned %s on %s: %s' % (f, d.name, ', '.join(was.mapped('display_name')) or '(company default)'))

    # 7. employee moves. A moved employee keeps the posting group he had (on
    # his own record): which account books a salary is accounting's call, not
    # a side effect of a new department. People who had no department yet
    # take the new one's group.
    Posting = env['ksw.payroll.posting'] if 'ksw.payroll.posting' in env else None

    def posting_of(e):
        staff = Posting._staff_entity(e, e.company_id)
        return Posting._posting_group(e, staff, Posting._default_entity(e.company_id))

    def move(people, target):
        keep = {e: posting_of(e) for e in people if e.department_id} if Posting is not None else {}
        people.write({'department_id': dept_of(target).id})
        for e, group in keep.items():
            if posting_of(e) != group:
                e.x_posting_group_id = group
                say('kept posting group %s on %s' % (group.display_name, e.name))

    for eid, (frag, target) in MOVES.items():
        e = emp_of(eid, frag)
        if e:
            move(e, target)
    for d, target in merges:
        people = Emp.with_context(active_test=False).search([('department_id', '=', d.id)])
        if people and target is None:
            skipped.append('%s has %d employees and no target: left as is' % (d.name, len(people)))
            continue
        if people:
            move(people, target)
            say('moved %d from %s to %s' % (len(people), d.name, dept_of(target).name))
    amin_rec = Emp.browse(AMIN)
    for eid, name in AMIN_MANAGED.items():
        e = emp_of(eid, name)
        if e:
            e.write({'parent_id': amin_rec.id, 'leave_manager_id': amin_rec.user_id.id})

    # 8. test employees out of the live roster
    junk = Emp.search([('department_id', '=', TESTING)])
    for eid, name in JUNK_EMPLOYEES.items():
        if eid is None:
            junk |= Emp.search([('name', 'in', list(name))])
        else:
            e = Emp.browse(eid).exists()
            if e and e.name == name:
                junk |= e
    admin = Emp.browse(ADMIN_EMPLOYEE).exists()
    if admin.name == 'Admin' and admin.department_id:
        admin.department_id = False
        say('Admin login record: no department')
    junk = junk.filtered(lambda e: e.id != ADMIN_EMPLOYEE)
    for e in junk:
        if env['hr.payslip'].search_count([('employee_id', '=', e.id)]) or env['hr.attendance'].search_count([('employee_id', '=', e.id)]) \
                or env['hr.leave'].search_count([('employee_id', '=', e.id)]):
            skipped.append('test employee %s has payroll/attendance/leave history: left active' % e.name)
            junk -= e
    if junk:
        junk.write({'active': False})
        say('archived %d test employees: %s' % (len(junk), ', '.join(sorted(junk.mapped('name')))))

    # 9. work locations
    company = env.ref('base.main_company')
    for name, (ar, depts, people) in LOCATIONS.items():
        loc = env['hr.work.location'].search([('name', '=', name)], limit=1) or env['hr.work.location'].create(
            {'name': name, 'location_type': 'office', 'address_id': company.partner_id.id, 'company_id': company.id})
        ids = [dept_of(k).id for k in depts]
        emps = Emp.search([('department_id', 'child_of', ids)]) if ids else Emp
        for eid, frag in people:
            emps |= emp_of(eid, frag)
        emps.write({'work_location_id': loc.id})
        say('work location %s: %d employees' % (name, len(emps)))
    for name, depts in CLEAR_LOCATIONS.items():
        loc = env['hr.work.location'].search([('name', '=', name)], limit=1)
        if not loc:
            continue
        emps = Emp.search([('department_id', 'child_of', [dept_of(k).id for k in depts]),
                           ('work_location_id', '=', loc.id)])
        emps.write({'work_location_id': False})
        if not Emp.with_context(active_test=False).search_count([('work_location_id', '=', loc.id)]):
            loc.active = False
        say('work location %s cleared from %d employees' % (name, len(emps)))

    # 10. business units carry the department names
    if 'ksw.business.unit' in env:
        for old, (en, ar) in UNIT_NAMES.items():
            unit = env['ksw.business.unit'].search([('name', 'in', (old, en))], limit=1)
            if unit:
                unit.name = en
                unit.with_context(lang='ar_001').name = ar

    # 11. archive the emptied ones, children before parents
    to_archive = Dept.browse(list(ARCHIVE)).exists().filtered(lambda d: d.name == ARCHIVE[d.id])
    to_archive |= Dept.union(*(d for d, _t in merges))
    for d in to_archive.sorted(lambda r: -len(r.parent_path or '')):
        if not d.active:
            continue
        left = Emp.search_count([('department_id', '=', d.id)])
        kids = Dept.search_count([('parent_id', '=', d.id)])
        if left or kids:
            skipped.append('not archived %s: %d employees, %d children' % (d.name, left, kids))
            continue
        d.active = False
        say('archived department %s' % d.name)

    # 12. report
    env.flush_all()
    env.invalidate_all()
    after, _ = snapshot(env)
    changes = {}
    for eid, row in after.items():
        old = before.get(eid)
        if not old:
            continue
        diff = {k: (old.get(k), v) for k, v in row.items()
                if k not in ('department', 'business unit') and old.get(k) != v}
        if diff:
            changes[eid] = diff
    say('\n=== %d employees: only the department name changed for %d; %d other changes ==='
        % (len(after), len(after) - len(changes), len(changes)))
    for eid, diff in sorted(changes.items(), key=lambda x: after[x[0]]['department']):
        say('  %s [%s]' % (Emp.browse(eid).name, after[eid]['department']))
        for k, (a, b) in diff.items():
            say('      %-17s %s  ->  %s' % (k, a or '-', b or '-'))
    say('\n=== tree ===')
    for d in Dept.search([]).sorted('complete_name'):
        say('  %-70s %3d  mgr: %-28s GM: %s' % (
            d.complete_name, Emp.search_count([('department_id', '=', d.id)]),
            (d.manager_id.name or '')[:28], d.x_effective_gm_id.name or ''))
    if skipped:
        say('\n=== skipped ===')
        for s in skipped:
            say('  ' + s)


run(env)
if APPLY:
    env.cr.commit()
    print('\nCOMMITTED.')
else:
    env.cr.rollback()
    print('\nDry run: rolled back. KSW_APPLY=1 to write.')
