"""The payroll posting configuration, built from BAS's practice.

Read off BAS's salary vouchers (Sep 2026: 26009158 / 26009187 / 26009232)
and the accountant's review of the October entries. Built once — on install,
or by migration 19.0.1.6.0 from the fields it replaces — and after that it is
the accountant's, in Accounting ▸ Configuration ▸ Payroll Posting.

Each wage account in use becomes a posting group: one row for the wage and
everything else, plus a row per allowance only where the allowance's own
account belongs to the same branch (3201… main office). That is exactly what
the code did before the tables existed, so the entries do not move.
"""
import logging

_logger = logging.getLogger(__name__)

# Allowance rules (BAS: each to its own account at the main office).
RULE_ACCOUNTS = {
    'HRA': '3201010002',             # بدل سكن العاملين
    'Travel': '3201010003',          # بدل انتقال العاملين
    'Mobile': '3201010004',          # بدل اتصال (جوال)
    'Other': '3201010011',           # بدلات اخرى
}
# One account for everyone: commissions paid inside a payslip clear the
# accrual the commission month booked (2107010001), not a second expense.
# A collection rep's fixed allowance is a commission expense at every branch.
FIXED_RULE_ACCOUNTS = {'KSW_COMMISSIONS': '2107010001', 'COLLECTION_COMM': '3203020006'}
CATEGORY_NAMES = {
    'HRA': ('Housing', 'بدل السكن'),
    'Travel': ('Transport', 'بدل الانتقال'),
    'Mobile': ('Mobile', 'بدل الجوال'),
    'Other': ('Other Allowances', 'بدلات أخرى'),
}
DEPARTMENT_ACCOUNTS = {
    'Compound': '3204010001',
    "Tariq's Branch": '3201010007',
    "Disouky's Branch": '3201010007',
    'HR-IST': '3201010010',
    'ALHAYAT-IST': '3205010005',
    'Non-K': '3201010010',
    'Equipment Rental Department': '3206010001',
    # the same departments after the Nov 2026 restructure
    # (KSW_base_security/scripts/restructure_departments.py)
    'Affiliated - Non-KSW': '3201010010',
    # and after the Dec 2026 one, agreed with the GM
    'Jubail Compound': '3204010001',
    'Tariq': '3201010007',
    'Disouky': '3201010007',
    'Equipment Rental & Transportation': '3206010001',
    'Affiliated Entities': '3201010010',
    'Nokhba Generations Private Schools (NGP)': '3201010010',
}
HAYAT_DEPARTMENTS = ('ALHAYAT', 'Al-Hayat Branch', 'Al-Hayat')
HAYAT_BANK_PREFIX = 'Hayat'
HAYAT_EMPLOYEE_ACCOUNTS = {'50070': '3205010005', '50047': '3205010026'}
PERSONAL_ACCOUNT_RULES = ('GOSI', 'VACATION_GOSI')

ACCOUNTS = {
    'main': '3201010001', 'separate': '3201010010', 'payable': '2107010004',
    'hayat_wage': '3205010019', 'hayat_payable': '2107010008',
    'hayat_current': '1208010010', 'kawther_current': '2101030003',
}
GROUP_NAMES = {
    '3201010001': ('Main Office', 'الإدارة الرئيسية'),
    '3201010010': ('Separate Salaries (M)', 'رواتب مستقلة (M)'),
    '3201010007': ('Isuzu Drivers', 'سائقو الإيسوزو'),
    '3204010001': ('Jubail Camp', 'كامب الجبيل'),
    '3206010001': ('Transport', 'النقليات'),
    '3205010005': ('Al-Hayat Admin', 'إداريو الحياة'),
    '3205010019': ('Al-Hayat Factory', 'عمال مصنع الحياة'),
    '3205010026': ('Al-Hayat Ice', 'عمال ثلج الحياة'),
}


def post_init_hook(env):
    Account = env['account.account'].sudo()
    for company in env['res.company'].search([]):
        if not Account.search_count([('company_ids', 'in', company.id), ('code', '=', '3201010001')]):
            continue      # not on BAS's chart: nothing to seed
        env['ksw.payroll.ledger']._journal('SAL', company)
        env['ksw.payroll.ledger']._journal('COMM', company)
        build_posting_config(env, company, defaults_as_legacy(env, company))
        build_settlement_config(env, company)
        build_settlement_payables(env, company)
        build_settlement_cash_boxes(env, company)


def defaults_as_legacy(env, company):
    """The built-in mapping, in the shape the migration reads the old fields."""
    env = env(context=dict(env.context, active_test=False, lang='en_US'))
    Account = env['account.account'].sudo()

    def acc(code):
        return Account.search([('company_ids', 'in', company.id), ('code', '=', code)], limit=1).id
    Rule, Dept, Emp = env['hr.salary.rule'].sudo(), env['hr.department'].sudo(), env['hr.employee'].sudo()
    legacy = {'rule_accounts': {}, 'fixed_rules': {}, 'dept_accounts': {}, 'dept_hayat': set(),
              'bank_hayat': set(), 'emp_accounts': {}, 'emp_separate': set(), 'emp_allowance': {},
              'rule_personal': set(Rule.search([('code', 'in', PERSONAL_ACCOUNT_RULES)]).ids), 'params': {}}
    for code, account in RULE_ACCOUNTS.items():
        for rule in Rule.search([('code', '=', code)]):
            if acc(account):
                legacy['rule_accounts'][rule.id] = acc(account)
    for code, account in FIXED_RULE_ACCOUNTS.items():
        for rule in Rule.search([('code', '=', code)]):
            if acc(account):
                legacy['fixed_rules'][rule.id] = acc(account)
    for name, account in DEPARTMENT_ACCOUNTS.items():
        for dept in Dept.search([('name', '=', name)]):
            if acc(account):
                legacy['dept_accounts'][dept.id] = acc(account)
    legacy['dept_hayat'] = set(Dept.search([('name', 'in', HAYAT_DEPARTMENTS)]).ids)
    # Filtered here, not searched: res.partner.bank searches acc_number on its
    # sanitised form, which for Hayat WPS is the IBAN, not the label.
    legacy['bank_hayat'] = set(env['res.partner.bank'].sudo().search(
        [('partner_id', '=', company.partner_id.id)]).filtered(
        lambda b: (b.acc_number or '').lower().startswith(HAYAT_BANK_PREFIX.lower())).ids)
    for number, account in HAYAT_EMPLOYEE_ACCOUNTS.items():
        emp = Emp.search([('x_employee_no', '=', number)])
        if len(emp) == 1 and acc(account):
            legacy['emp_accounts'][emp.id] = acc(account)
    return legacy


def build_posting_config(env, company, legacy):
    """Entities, categories, posting groups and their map, from ``legacy``.

    Skipped when the company already has payroll entities: it is then the
    accountant's, and this never writes over it."""
    env = env(context=dict(env.context, active_test=False, lang='en_US'))
    Entity = env['ksw.payroll.entity'].sudo()
    if Entity.search_count([('company_id', '=', company.id)]):
        _logger.info('KSW_payroll_ledger: posting configuration already there for %s', company.name)
        return
    Account = env['account.account'].sudo()
    Group = env['ksw.payroll.posting.group'].sudo()
    Category = env['ksw.payroll.posting.category'].sudo()
    Rule = env['hr.salary.rule'].sudo()
    arabic = bool(env['res.lang']._lang_get('ar_001'))
    params = legacy.get('params') or {}

    def acc(key):
        code = params.get(key) or ACCOUNTS[key]
        return Account.search([('company_ids', 'in', company.id), ('code', '=', code)], limit=1)

    def translate(record, ar):
        if arabic and ar:
            record.update_field_translations('name', {'ar_001': ar})

    # Categories: one per allowance rule; the rule's own account becomes a row.
    allowances = []          # (category, account)
    for rule_id, account_id in legacy['rule_accounts'].items():
        rule = Rule.browse(rule_id).exists()
        account = Account.browse(account_id).exists()
        if not rule or not account:
            continue
        category = Category.search([('code', '=', rule.code)], limit=1)
        if not category:
            en, ar = CATEGORY_NAMES.get(rule.code, (rule.name, None))
            category = Category.create({'name': en, 'code': rule.code, 'sequence': len(allowances) + 1})
            translate(category, ar)
        rule.write({'x_posting_category_id': category.id, 'x_ledger_account_id': False})
        if (category, account) not in allowances:
            allowances.append((category, account))
    for rule_id, account_id in (legacy.get('fixed_rules') or {}).items():
        Rule.browse(rule_id).exists().write({'x_ledger_account_id': account_id})

    groups = {}

    def group_for(account, split):
        """The posting group for a wage account. ``split``: an allowance keeps its
        own account where that account is of the same branch (4-digit group)."""
        key = (account.id, split)
        if key not in groups:
            en, ar = GROUP_NAMES.get(account.code, (account.name, None))
            if split is False and account.code not in GROUP_NAMES and any(
                    (a.code or '')[:4] == (account.code or '')[:4] for _c, a in allowances):
                en = '%s (one account)' % en
            rows = [(0, 0, {'account_id': account.id})]
            if split:
                rows += [(0, 0, {'category_id': c.id, 'account_id': a.id}) for c, a in allowances
                         if (a.code or '')[:4] == (account.code or '')[:4]]
            group = Group.create({'name': en, 'map_ids': rows, 'sequence': len(groups) + 1})
            translate(group, ar)
            groups[key] = group
        return groups[key]

    main, separate = acc('main'), acc('separate')
    kawther = Entity.create({
        'name': 'Al-Kawther', 'company_id': company.id, 'is_default': True, 'sequence': 1,
        'payable_account_id': acc('payable').id, 'default_group_id': group_for(main, True).id})
    translate(kawther, 'الكوثر')
    m_group = group_for(separate, False)
    hayat = Entity
    if acc('hayat_payable') and acc('hayat_wage'):
        hayat = Entity.create({
            'name': 'Al-Hayat', 'company_id': company.id, 'sequence': 2,
            'payable_account_id': acc('hayat_payable').id,
            'default_group_id': group_for(acc('hayat_wage'), False).id})
        translate(hayat, 'الحياة')
        IC = env['ksw.payroll.intercompany'].sudo()
        IC.create({'payer_id': kawther.id, 'staff_entity_id': hayat.id, 'posting_group_id': m_group.id,
                   'note': "Al-Hayat's staff paid from Al-Kawther's accounts: «رواتب السعوديين M»."})
        IC.create({'payer_id': hayat.id, 'staff_entity_id': kawther.id,
                   'payer_account_id': acc('kawther_current').id, 'staff_account_id': acc('hayat_current').id,
                   'note': 'Al-Kawther staff paid by Al-Hayat: Al-Kawther owes Al-Hayat the net.'})
        env['hr.department'].sudo().browse(list(legacy['dept_hayat'])).exists().write(
            {'x_ledger_entity_id': hayat.id})
        env['res.partner.bank'].sudo().browse(list(legacy['bank_hayat'])).exists().write(
            {'x_ledger_entity_id': hayat.id})

    for dept_id, account_id in legacy['dept_accounts'].items():
        dept = env['hr.department'].sudo().browse(dept_id).exists()
        account = Account.browse(account_id).exists()
        if dept and account:
            entity = _dept_entity(dept, kawther)
            dept.x_posting_group_id = group_for(account, entity == kawther and account != separate)
    Emp = env['hr.employee'].sudo()
    for emp_id, account_id in legacy['emp_accounts'].items():
        emp = Emp.browse(emp_id).exists()
        account = Account.browse(account_id).exists()
        if emp and account:
            entity = _dept_entity(emp.department_id, kawther)
            emp.x_posting_group_id = group_for(account, entity == kawther and account != separate)
    for emp in Emp.browse(list(legacy['emp_separate'])).exists():
        if emp.id not in legacy['emp_accounts'] and _dept_entity(emp.department_id, kawther) == kawther:
            emp.x_posting_group_id = m_group
    for emp_id, account_id in legacy['emp_allowance'].items():
        emp = Emp.browse(emp_id).exists()
        if emp and Account.browse(account_id).exists():
            emp.x_posting_exception_ids = [(0, 0, {
                'category_id': c.id, 'account_id': account_id,
                'note': 'Allowances apart from his wage (migrated)'}) for c, _a in allowances]
    Rule.browse(list(legacy['rule_personal'])).exists().write({'x_ledger_deduction': 'own_account'})
    _logger.info('KSW_payroll_ledger: posting configuration built for %s: %s groups, %s categories',
                 company.name, len(groups), len(allowances))


def _dept_entity(dept, default):
    while dept:
        if dept.x_ledger_entity_id:
            return dept.x_ledger_entity_id
        dept = dept.parent_id
    return default


# Leave settlements, as BAS's «تصفيات» vouchers book them (2026, e.g. 26011024):
# vacation pay and air tickets to their own expense per branch, EOS to the
# provision; excess leave to the penalty fund; fines and visa fees the company
# paid for him back to his own account. Keyed on the posting group's wage
# account prefix; a branch BAS has no own account for takes the head office's.
SETTLEMENT_CATEGORIES = {
    'VACATION': (('Vacation Pay', 'حقوق الإجازات'), ['VACATION_BAL']),
    'TICKET': (('Air Tickets', 'تذاكر السفر'), ['FLIGHT_TICKET']),
    'EOS': (('End of Service', 'مكافأة نهاية الخدمة'), ['EOS_AMOUNT']),
}
SETTLEMENT_ACCOUNTS = [
    # (wage account prefix, {category: account}), first match wins
    ('3204', {'VACATION': '3204010014', 'TICKET': '3204010015', 'EOS': '2108010001'}),
    ('3205', {'VACATION': '3205010002', 'TICKET': '3205010017', 'EOS': '3205010018'}),
    ('3206', {'VACATION': '3206010008', 'TICKET': '3206010008', 'EOS': '2108010001'}),
    ('3201010007', {'VACATION': '3202020001', 'TICKET': '3202020002', 'EOS': '2108010004'}),
    ('', {'VACATION': '3202020001', 'TICKET': '3202020002', 'EOS': '2108010001'}),
]
SETTLEMENT_FIXED = {'FIN_CONSIDERATION': '2104010004'}          # صندوق الجزاءات
SETTLEMENT_OWN_ACCOUNT = ('PENALTY', 'VISA_COST_RECOVERY')
# Paying accounts → the bank BAS pays them from (Kawther 578608010033217,
# Hayat H1 580608010022844); Arab Bank's cheques leave its overdraft account.
PAYING_BANK_ACCOUNTS = {'kawther': '1202010005', 'hayat': '1202010006'}
JOURNAL_LEDGER_ACCOUNTS = {'1202010007': '2103010001'}


def build_settlement_config(env, company):
    """Fill what is empty, never overwrite: the accountant's from then on."""
    env = env(context=dict(env.context, active_test=False, lang='en_US'))
    Account = env['account.account'].sudo()
    Category = env['ksw.payroll.posting.category'].sudo()
    Rule = env['hr.salary.rule'].sudo()
    arabic = bool(env['res.lang']._lang_get('ar_001'))

    def acc(code):
        return Account.search([('company_ids', 'in', company.id), ('code', '=', code)], limit=1)

    categories = {}
    for code, ((en, ar), rule_codes) in SETTLEMENT_CATEGORIES.items():
        category = Category.search([('code', '=', code)], limit=1)
        if not category:
            category = Category.create({'name': en, 'code': code, 'sequence': 50})
            if arabic:
                category.update_field_translations('name', {'ar_001': ar})
        categories[code] = category
        for rule in Rule.search([('code', 'in', rule_codes)]):
            if not rule.x_posting_category_id and not rule.x_ledger_account_id:
                rule.x_posting_category_id = category
    for group in env['ksw.payroll.posting.group'].sudo().search([]):
        wage = group.map_ids.filtered(lambda r: not r.category_id)[:1].account_id
        if not wage:
            continue
        accounts = next(a for prefix, a in SETTLEMENT_ACCOUNTS if (wage.code or '').startswith(prefix))
        for code, category in categories.items():
            account = acc(accounts[code])
            if account and not group.map_ids.filtered(lambda r: r.category_id == category):
                group.write({'map_ids': [(0, 0, {'category_id': category.id, 'account_id': account.id})]})
    for code, account_code in SETTLEMENT_FIXED.items():
        account = acc(account_code)
        for rule in Rule.search([('code', '=', code)]):
            if account and not rule.x_ledger_account_id:
                rule.x_ledger_account_id = account
    for rule in Rule.search([('code', 'in', SETTLEMENT_OWN_ACCOUNT), ('x_ledger_deduction', 'in', [False, 'spread'])]):
        rule.x_ledger_deduction = 'own_account'

    Journal = env['account.journal'].sudo()

    def journal_for(code):
        account = acc(code)
        return account and Journal.search([('company_id', '=', company.id), ('type', '=', 'bank'),
                                           ('default_account_id', '=', account.id)], limit=1)
    hayat = env['ksw.payroll.entity'].sudo().search(
        [('company_id', '=', company.id), ('is_default', '=', False)]).filtered(
        lambda e: 'hayat' in (e.with_context(lang='en_US').name or '').lower())
    for bank in env['res.partner.bank'].sudo().search([('partner_id', '=', company.partner_id.id)]):
        if bank.x_ledger_journal_id:
            continue
        label = (bank.acc_number or '').lower()
        is_hayat = (hayat and bank.x_ledger_entity_id in hayat) or label.startswith(HAYAT_BANK_PREFIX.lower())
        if not is_hayat and 'kawther' not in label:
            continue
        journal = journal_for(PAYING_BANK_ACCOUNTS['hayat' if is_hayat else 'kawther'])
        if journal:
            bank.x_ledger_journal_id = journal
    for journal_code, ledger_code in JOURNAL_LEDGER_ACCOUNTS.items():
        journal, ledger = journal_for(journal_code), acc(ledger_code)
        if journal and ledger and not journal.x_ledger_account_id:
            journal.x_ledger_account_id = ledger
    _logger.info('KSW_payroll_ledger: settlement posting configuration checked for %s', company.name)


# Settlements payable (Nov 30 2026): a settlement's net no longer goes to the
# month's salaries payable. Keyed by the entity's salaries payable; next free
# codes after BAS's last 210701 account (2107010009 is BAS's traffic-violations
# provision).
SETTLEMENT_PAYABLES = {
    '2107010004': ('2107010010', 'تصفيات مستحقة للعاملين'),
    '2107010008': ('2107010011', 'تصفيات مستحقة للعاملين (مصنع الحياة H1)'),
}


def build_settlement_payables(env, company):
    """Open each entity's settlements account and name it on the entity.

    Fills what is empty, never overwrites. A code already used by another
    account is left alone and logged: the entity keeps its salaries payable
    until the accountant chooses one."""
    env = env(context=dict(env.context, active_test=False, lang='en_US'))
    Account = env['account.account'].sudo().with_company(company)
    for entity in env['ksw.payroll.entity'].sudo().search(
            [('company_id', '=', company.id), ('settlement_account_id', '=', False)]):
        target = SETTLEMENT_PAYABLES.get(entity.payable_account_id.code or '')
        if not target:
            continue
        code, name = target
        account = Account.search([('code', '=', code), ('company_ids', 'in', company.id)], limit=1)
        if account and 'تصفيات' not in (account.with_context(lang='ar_001').name or account.name or ''):
            _logger.warning('KSW_payroll_ledger: %s is already %s, not a settlements account; '
                            '%s keeps its salaries payable for settlements',
                            code, account.name, entity.name)
            continue
        if not account:
            account = Account.create({
                'code': code, 'name': name, 'account_type': 'liability_current',
                'reconcile': False, 'company_ids': [(6, 0, company.ids)]})
        entity.settlement_account_id = account


# The tills a settlement may be paid from in cash (Dec 2026): the main till
# and Ahmed Al-Eid's treasury custody, never a branch till (1201020…).
SETTLEMENT_CASH_BOXES = ('1201010001', '1201010002')


def build_settlement_cash_boxes(env, company):
    """Mark the settlement tills, opening their journals if BAS's import has
    not. Done once: when a box already pays settlements, the list is the
    accountant's and is left alone."""
    Journal = env['account.journal'].sudo().with_context(active_test=False)
    if Journal.search_count([('company_id', '=', company.id), ('x_pays_settlements', '=', True)]):
        return
    Account = env['account.account'].sudo()
    for code in SETTLEMENT_CASH_BOXES:
        till = Account.search([('company_ids', 'in', company.id), ('code', '=', code)], limit=1)
        if not till:
            continue
        journal = Journal.search([('company_id', '=', company.id), ('type', '=', 'cash'),
                                  ('default_account_id', '=', till.id)], limit=1)
        if not journal:
            # As KSW_bas_gl_import._cash_journal names it: C + the last four
            # digits, T when that is taken (1201020001 Nabiya is C0001).
            journal_code = 'C' + code[-4:]
            if Journal.search_count([('company_id', '=', company.id), ('code', '=', journal_code)]):
                journal_code = 'T' + code[-4:]
            journal = Journal.create({
                'name': till.with_context(lang='ar_001').name or journal_code,
                'code': journal_code, 'type': 'cash', 'company_id': company.id,
                'default_account_id': till.id,
            })
            (journal.inbound_payment_method_line_ids
             | journal.outbound_payment_method_line_ids).payment_account_id = till.id
        journal.x_pays_settlements = True
    _logger.info('KSW_payroll_ledger: settlement cash boxes checked for %s', company.name)
