"""Employees' personal accounts, mirrored from BAS (Stage 1).

«مديونية» (1207…): the employee's running account in BAS: advances, fees,
funds, commissions collected, closings. «أمانات» (2110…): a driver's
deposits, moved by every Isuzu check (wear credited when he takes a vehicle,
debited when he hands it over) and closed at his leave clearance.

The mirror keeps one row per VOU10 line on such an account (VOU10's own key),
plus each account's opening balance (COD10.DOLDACC: bas9ss holds the current
year only). A re-read is authoritative for what it reads: a line BAS no
longer has is deleted here.
"""
import logging
import re
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

PARAM_SOURCE = 'ksw_employee_ledger.source'      # 'bas' (Stage 1) or 'odoo' (Stage 2)
FAMILIES = {
    # family: (account code prefix, name prefix in BAS, Odoo field on hr.employee)
    'debt': ('1207010', 'مديونية', 'x_debt_account_id'),
    'amanat': ('2110010', 'امانات', 'x_amanat_account_id'),
}


def _core(name, prefix):
    name = (name or '').replace(prefix, '').replace('/', ' ')
    return ' '.join(re.sub(r'\d+', ' ', name).split())


class KswBasPersonalLine(models.Model):
    _name = 'ksw.bas.personal.line'
    _description = 'Employee Personal Account Line (from BAS)'
    _inherit = ['ksw.bas.connector']
    _order = 'date desc, id desc'

    @api.depends('employee_id', 'number', 'date')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.employee_id.name,
                rec.number,
                rec.date and str(rec.date),
            ])) or str(rec.id)

    bas_key = fields.Char('BAS Key', readonly=True, index=True)
    account_code = fields.Char('Account Code', readonly=True, index=True)
    account_id = fields.Many2one('account.account', string='Account', readonly=True, index=True)
    family = fields.Selection([('debt', 'مديونية'), ('amanat', 'أمانات')], readonly=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True, index=True)
    date = fields.Date(readonly=True, index=True)
    number = fields.Char('Voucher No.', readonly=True)
    ftype = fields.Char('Voucher Type', readonly=True)
    debit = fields.Float(readonly=True, digits=(16, 2))
    credit = fields.Float(readonly=True, digits=(16, 2))
    label = fields.Char(string='Description', readonly=True)
    source_doc = fields.Char(string='Source', readonly=True, help='VOU10.VOUREF')
    is_opening = fields.Boolean(string='Opening Balance', readonly=True)

    @staticmethod
    def _key(r):
        return '%s_%s_%s_%s_%s_%s' % (r['FTYPE'], r['FTYPE2'], (r['CODE2'] or '').strip(), int(r['NUMBER1'] or 0),
                                      int(r['SERIAL'] or 0), 'D' if (r['FCODE'] or '').strip() else 'C')

    @api.model
    def _ksw_read(self, codes=None):
        """Opening balances and this year's lines from BAS, for `codes` (all
        the personal accounts when None)."""
        conn = self._bas_connect()
        try:
            cur = conn.cursor(as_dict=True)
            like = "(DCODE1 LIKE '1207010%%' OR DCODE1 LIKE '2110010%%')"
            if codes:
                marks = ','.join(['%s'] * len(codes))
                cur.execute(f"SELECT DCODE1, ISNULL(DOLDACC, 0) OPENING FROM cod10 WHERE DCODE1 IN ({marks})", tuple(codes))
                openings = cur.fetchall()
                cur.execute(f"""SELECT FTYPE, FTYPE2, CODE2, NUMBER1, SERIAL, FDATE, FCODE, TCODE, AMOUNT, REF, VOUREF
                                  FROM VOU10 WHERE AMOUNT <> 0 AND (FCODE IN ({marks}) OR TCODE IN ({marks}))""",
                            tuple(codes) * 2)
            else:
                cur.execute(f"SELECT DCODE1, ISNULL(DOLDACC, 0) OPENING FROM cod10 WHERE {like} AND LEN(DCODE1) = 10")
                openings = cur.fetchall()
                cur.execute("""SELECT FTYPE, FTYPE2, CODE2, NUMBER1, SERIAL, FDATE, FCODE, TCODE, AMOUNT, REF, VOUREF
                                 FROM VOU10 WHERE AMOUNT <> 0 AND (FCODE LIKE '1207010%%' OR TCODE LIKE '1207010%%'
                                       OR FCODE LIKE '2110010%%' OR TCODE LIKE '2110010%%')""")
            return openings, cur.fetchall()
        finally:
            conn.close()

    @api.model
    def _ksw_sync(self, codes=None):
        """Mirror BAS for these accounts (all when None). Returns the number of lines."""
        openings, rows = self._ksw_read(codes)
        Account = self.env['account.account'].sudo().with_context(active_test=False)
        accounts = {a.code: a for a in Account.search(['|', ('code', '=like', '1207010%'), ('code', '=like', '2110010%')])}
        owners = self.env['hr.employee']._ksw_personal_account_owners()
        year = datetime.now().year
        wanted = {}
        for o in openings:
            code = (o['DCODE1'] or '').strip()
            amount = round(o['OPENING'] or 0.0, 2)
            if not amount:
                continue
            # COD10.DOLDACC is signed as BAS shows it: positive = debit.
            wanted['OPEN_%s_%s' % (year, code)] = {
                'account_code': code, 'date': fields.Date.to_date('%s-01-01' % year), 'is_opening': True,
                'debit': amount if amount > 0 else 0.0, 'credit': -amount if amount < 0 else 0.0,
                'label': _('Opening balance %s', year), 'number': False, 'ftype': False, 'source_doc': False}
        for r in rows:
            debit_code, credit_code = (r['FCODE'] or '').strip(), (r['TCODE'] or '').strip()
            code = debit_code or credit_code
            if not code.startswith(('1207010', '2110010')):
                continue
            amount = round(r['AMOUNT'] or 0.0, 2)
            wanted[self._key(r)] = {
                'account_code': code, 'date': r['FDATE'].date() if r['FDATE'] else False, 'is_opening': False,
                'debit': amount if debit_code else 0.0, 'credit': amount if not debit_code else 0.0,
                'label': (r['REF'] or '').strip()[:250], 'source_doc': (r['VOUREF'] or '').strip()[:120],
                'number': str(int(r['NUMBER1'] or 0)), 'ftype': r['FTYPE']}
        for vals in wanted.values():
            account = accounts.get(vals['account_code'])
            vals['account_id'] = account.id if account else False
            vals['family'] = 'debt' if vals['account_code'].startswith('1207') else 'amanat'
            vals['employee_id'] = owners.get(vals['account_code'], False)
        domain = [('account_code', 'in', list(codes))] if codes else []
        existing = {line.bas_key: line for line in self.sudo().search(domain)}
        to_create = []
        for key, vals in wanted.items():
            line = existing.pop(key, None)
            if line:
                changed = {k: v for k, v in vals.items()
                           if (line[k].id if hasattr(line[k], 'id') else line[k]) != v}
                if changed:
                    line.write(changed)
            else:
                to_create.append(dict(vals, bas_key=key))
        self.sudo().create(to_create)
        stale = self.env['ksw.bas.personal.line'].sudo().browse([line.id for line in existing.values()])
        stale.unlink()   # gone from BAS: an edited or deleted voucher
        return len(wanted)

    @api.model
    def _cron_sync(self):
        if self.env['hr.employee']._ksw_ledger_source() != 'bas':
            return
        count = self._ksw_sync()
        self.env['ir.config_parameter'].sudo().set_param('ksw_employee_ledger.last_sync', fields.Datetime.now())
        _logger.info('Personal accounts from BAS: %s lines mirrored', count)


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    x_amanat_account_id = fields.Many2one(
        'account.account', string='Deposits Account (أمانات)', copy=False, groups='hr.group_hr_user',
        domain=[('code', '=like', '2110010%')],
        help="His own «امانات» account (2110…): the wear of the vehicles he answers for, credited when he "
             "receives one and debited when he hands it over; closed at his leave clearance.")
    x_debt_balance = fields.Float(string='«مديونية» Balance', compute='_compute_personal_balances',
                                  compute_sudo=True, groups='hr.group_hr_user',
                                  help='Positive: he owes the company. Negative: the company owes him.')
    x_amanat_balance = fields.Float(string='«أمانات» Balance', compute='_compute_personal_balances',
                                    compute_sudo=True, groups='hr.group_hr_user',
                                    help='Positive: the company holds this for him. Negative: he owes it.')
    x_personal_synced = fields.Datetime(string='Read From BAS', readonly=True, copy=False, groups='hr.group_hr_user')
    # A link found from BAS's naming is a proposal: the number at the end of
    # a BAS account name is not always the Odoo employee number (KSWCO:
    # «مديونية المرسي حجي اسماعيل 1508» while no. 1508 is someone else).
    # Accounting confirms it; an account Odoo created for him is confirmed.
    x_personal_accounts_confirmed = fields.Boolean(string='Account Links Confirmed', copy=False,
                                                   groups='hr.group_hr_user')

    @api.model
    def _ksw_ledger_source(self):
        return self.env['ir.config_parameter'].sudo().get_param(PARAM_SOURCE) or 'bas'

    def _ksw_personal_accounts(self):
        """His «مديونية» and «أمانات» accounts (either may be empty)."""
        self.ensure_one()
        return self._ksw_debt_account(), self.sudo().x_amanat_account_id

    @api.model
    def _ksw_personal_account_owners(self):
        """{account code: employee id} for every linked personal account."""
        owners = {}
        for employee in self.sudo().with_context(active_test=False).search(
                ['|', ('x_debt_account_id', '!=', False), ('x_amanat_account_id', '!=', False)]):
            for account in (employee.x_debt_account_id | employee.x_amanat_account_id):
                owners[account.code] = employee.id
        return owners

    def _compute_personal_balances(self):
        Line = self.env['ksw.bas.personal.line'].sudo()
        for employee in self:
            debt, amanat = employee._ksw_personal_accounts() if employee.id else (False, False)
            employee.x_debt_balance = employee._ksw_balance(Line, debt, debit_positive=True)
            employee.x_amanat_balance = employee._ksw_balance(Line, amanat, debit_positive=False)

    def _ksw_balance(self, Line, account, debit_positive):
        if not account:
            return 0.0
        if self._ksw_ledger_source() == 'odoo':
            lines = self.env['account.move.line'].sudo().search(
                [('account_id', '=', account.id), ('parent_state', '=', 'posted')])
            balance = sum(lines.mapped('balance'))
        else:
            lines = Line.search([('account_code', '=', account.code)])
            balance = sum(lines.mapped('debit')) - sum(lines.mapped('credit'))
        return round(balance if debit_positive else -balance, 2)

    def action_confirm_personal_accounts(self):
        """Accounting: these are his accounts."""
        if not (self.env.user.has_group('account.group_account_manager') or self.env.user.has_group('base.group_system')
                or self.env.user.has_group('KSW_annual_leave.group_annual_leave_acc')):
            raise UserError(_('Only Accounting confirms which accounts are an employee\'s.'))
        self.sudo().filtered(lambda e: e.x_debt_account_id or e.x_amanat_account_id).write(
            {'x_personal_accounts_confirmed': True})
        return True

    def write(self, vals):
        # Changing a linked account by hand is itself the confirmation.
        if ('x_debt_account_id' in vals or 'x_amanat_account_id' in vals) and 'x_personal_accounts_confirmed' not in vals \
                and not self.env.context.get('ksw_link_proposal'):
            vals = dict(vals, x_personal_accounts_confirmed=True)
        return super().write(vals)

    def action_refresh_personal_accounts(self):
        """Read this employee's accounts from BAS now."""
        for employee in self.sudo():
            employee._ksw_link_personal_accounts_one()
            codes = [a.code for a in employee._ksw_personal_accounts() if a]
            if codes and employee._ksw_ledger_source() == 'bas':
                try:
                    self.env['ksw.bas.personal.line']._ksw_sync(codes)
                except Exception as error:  # BAS unreachable: say so, keep the last read
                    raise UserError(_('BAS could not be read: %s', error)) from error
            employee.x_personal_synced = fields.Datetime.now()
        return True

    # ------------------------------------------------------------------ accounts
    @api.model
    def _ksw_link_personal_accounts(self):
        Employee = self.sudo().with_context(active_test=False)
        linked = 0
        for employee in Employee.search([('x_employee_no', '!=', False)]):
            linked += employee._ksw_link_personal_accounts_one()
        return linked

    def _ksw_link_personal_accounts_one(self):
        """His أمانات account where BAS's naming says which one it is: his
        number at the end, or the same name as his «مديونية» account."""
        self.ensure_one()
        employee = self.sudo()
        if not employee.x_debt_account_id and employee.x_employee_no:
            # Store the «مديونية» BAS's naming points to: the mirror tags his
            # lines by the linked accounts.
            found = employee._ksw_debt_account()
            if found:
                employee.with_context(ksw_link_proposal=True).write(
                    {'x_debt_account_id': found.id, 'x_personal_accounts_confirmed': False})
        if employee.x_amanat_account_id or not employee.x_employee_no:
            return 0
        Account = self.env['account.account'].sudo().with_context(active_test=False)
        number = employee.x_employee_no.strip().lstrip('0')
        candidates = Account.search([('code', '=like', '2110010%'), ('name', 'ilike', 'امانات')])
        taken = set(self.sudo().with_context(active_test=False).search(
            [('x_amanat_account_id', '!=', False)]).x_amanat_account_id.ids)
        debt = employee._ksw_debt_account()
        debt_core = _core(debt.name, 'مديونية') if debt else None
        for account in candidates.filtered(lambda a: a.id not in taken):
            match = re.search(r'(\d+)\s*$', account.name or '')
            if (match and match.group(1).lstrip('0') == number) or (
                    not match and debt_core and _core(account.name, 'امانات') == debt_core):
                employee.with_context(ksw_link_proposal=True).write(
                    {'x_amanat_account_id': account.id, 'x_personal_accounts_confirmed': False})
                return 1
        return 0

    def _ksw_ensure_account(self, family):
        """His account of this family, created when he has none: the next
        code of the series, named as BAS names them. Accounting is asked to
        open the same code in BAS while BAS still runs."""
        self.ensure_one()
        prefix, name_prefix, field = FAMILIES[family]
        employee = self.sudo()
        account = employee._ksw_debt_account() if family == 'debt' else employee.x_amanat_account_id
        if account:
            return account
        Account = self.env['account.account'].sudo().with_context(active_test=False)
        siblings = Account.search([('code', '=like', prefix + '%')], order='code desc', limit=1)
        code = str(int(siblings.code) + 1) if siblings else prefix + '001'
        number = (employee.x_employee_no or '').strip()
        account = Account.create({
            'code': code, 'name': ('%s %s %s' % (name_prefix, employee.name, number)).strip(),
            'account_type': siblings.account_type if siblings else ('asset_receivable' if family == 'debt'
                                                                     else 'liability_current'),
            'reconcile': siblings.reconcile if siblings else False,
        })
        employee.with_context(ksw_link_proposal=True)[field] = account
        if not (employee.x_debt_account_id | employee.x_amanat_account_id) - account:
            employee.x_personal_accounts_confirmed = True   # his only account, created by Odoo
        employee.message_post(body=_('Account %(c)s %(n)s created for him. While BAS still runs, open the same '
                                     'code in BAS.', c=account.code, n=account.name), subtype_xmlid='mail.mt_note')
        group = self.env.ref('KSW_vehicle_custody.group_custody_accounting', raise_if_not_found=False) \
            or self.env.ref('account.group_account_manager')
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        for user in group.all_user_ids.filtered(lambda u: u.active and not u.share) - technical:
            employee.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                       summary=_('Open %(c)s in BAS', c=account.code), note=account.name)
        return account


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    def compute_sheet(self):
        # One payslip computed by hand (its button): read the employee's
        # personal accounts from BAS first. A batch of hundreds does not.
        if len(self) == 1 and self.employee_id and self.env['hr.employee']._ksw_ledger_source() == 'bas':
            try:
                self.employee_id.action_refresh_personal_accounts()
            except UserError as error:
                _logger.warning('Personal accounts not refreshed for %s: %s', self.employee_id.name, error)
        return super().compute_sheet()
