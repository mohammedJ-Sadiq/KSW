import logging
import threading

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class KswDeduction(models.Model):
    """Accounting's step on a loan, as on a leave clearance (user, Dec 2026):
    Accounting checks whether the employee owes the company anything the
    system does not hold. The answer is in BAS: his «مديونية» account
    (1207…), his BAS loan account (1205…, on the employee as "Loan Acc No. in
    BAS") and, the other way round, the «أمانات» deposit held for him (2110…).
    Read live when the loan reaches Accounting and on Refresh, and kept on the
    loan as the figures Accounting approved on (a snapshot, not a compute)."""
    _inherit = 'ksw.deduction'

    x_bas_debt_balance = fields.Float(string='«مديونية» in BAS', readonly=True, copy=False, digits=(16, 2))
    x_bas_debt_account = fields.Char(string='«مديونية» Account', readonly=True, copy=False)
    x_bas_loan_balance = fields.Float(string='BAS Loan Account Balance', readonly=True, copy=False, digits=(16, 2))
    x_bas_loan_account = fields.Char(string='BAS Loan Account', readonly=True, copy=False)
    x_bas_amanat_balance = fields.Float(string='«أمانات» in BAS', readonly=True, copy=False, digits=(16, 2))
    x_bas_read_on = fields.Datetime(string='Read From BAS On', readonly=True, copy=False)
    x_bas_read_error = fields.Char(string='BAS Read Problem', readonly=True, copy=False)

    def write(self, vals):
        res = super().write(vals)
        # Tests never reach BAS (a 15 s login timeout per loan).
        if vals.get('approval_state') == 'pending_acc' and not getattr(threading.current_thread(), 'testing', False):
            self._ksw_read_bas_accounts()
        return res

    def _ksw_bas_balance(self, code):
        """Debit-positive balance of one BAS account: the year's opening plus this year's vouchers."""
        Employee = self.env['hr.employee']
        if Employee._ksw_ledger_source() == 'odoo':
            account = self.env['account.account'].sudo().search([('code', '=', code)], limit=1)
            lines = self.env['account.move.line'].sudo().search(
                [('account_id', '=', account.id), ('parent_state', '=', 'posted')]) if account else []
            return round(sum(lines.mapped('balance')) if lines else 0.0, 2)
        conn = self.env['ksw.bas.personal.line']._bas_connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT ISNULL(DOLDACC, 0) FROM cod10 WHERE DCODE1 = %s", (code,))
            row = cur.fetchone()
            opening = (row[0] or 0.0) if row else 0.0
            cur.execute("""SELECT ISNULL(SUM(CASE WHEN FCODE = %s THEN AMOUNT ELSE 0 END), 0)
                                - ISNULL(SUM(CASE WHEN TCODE = %s THEN AMOUNT ELSE 0 END), 0)
                             FROM VOU10 WHERE AMOUNT <> 0 AND (FCODE = %s OR TCODE = %s)""", (code,) * 4)
            moves = cur.fetchone()[0] or 0.0
            return round(opening + moves, 2)
        finally:
            conn.close()

    def _ksw_read_bas_accounts(self):
        """Read his BAS accounts now and keep the figures on the loan."""
        for rec in self.sudo().filtered('employee_id'):
            employee = rec.employee_id
            problem = False
            try:
                employee.action_refresh_personal_accounts()   # «مديونية» and «أمانات», linking them if needed
            except UserError as error:
                problem = str(error)
            employee.invalidate_recordset(['x_debt_balance', 'x_amanat_balance'])
            loan_code = (employee.x_loan_acc_no or '').strip()
            loan_balance = 0.0
            if loan_code:
                try:
                    loan_balance = rec._ksw_bas_balance(loan_code)
                except Exception as error:  # BAS unreachable: say so, keep going
                    problem = problem or _('BAS could not be read: %s', error)
            debt, _amanat = employee._ksw_personal_accounts()
            rec.write({
                'x_bas_debt_balance': employee.x_debt_balance,
                'x_bas_debt_account': debt.code if debt else False,
                'x_bas_amanat_balance': employee.x_amanat_balance,
                'x_bas_loan_account': loan_code or False,
                'x_bas_loan_balance': loan_balance,
                'x_bas_read_on': fields.Datetime.now(),
                'x_bas_read_error': problem,
            })
            if problem:
                _logger.warning('BAS accounts not fully read for %s: %s', rec.display_name, problem)

    def _ksw_prepare_step_review(self, step):
        # Accounting reviews today's BAS figures: re-read when older than an hour.
        res = super()._ksw_prepare_step_review(step)
        stale = not self.x_bas_read_on or (fields.Datetime.now() - self.x_bas_read_on).total_seconds() > 3600
        if step == 'pending_acc' and stale and not getattr(threading.current_thread(), 'testing', False):
            self._ksw_read_bas_accounts()
        return res

    def action_refresh_bas_accounts(self):
        if not self.env.su and not any(self.env.user.has_group(g) for g in (
                'KSW_deduction.group_loan_acc', 'KSW_deduction.group_deduction_officer')):
            raise UserError(_('Only Accounting reads an employee\'s BAS accounts here.'))
        self._ksw_read_bas_accounts()
        return True

    def action_record_bas_debt(self):
        """A debt BAS holds and Odoo does not: open it as a deduction to fill in."""
        self.ensure_one()
        return {
            'name': _('Deduction for %s', self.employee_id.name),
            'type': 'ir.actions.act_window',
            'res_model': 'ksw.deduction',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_employee_id': self.employee_id.id,
                'default_amount': self.x_bas_debt_balance,
                'default_installments': 1,
                'default_reason': _('Balance of the «مديونية» account %(acc)s in BAS on %(date)s',
                                    acc=self.x_bas_debt_account or '', date=fields.Date.today()),
            },
        }

    def _ksw_acc_checks(self):
        checks = super()._ksw_acc_checks()
        bas = []
        if not self.x_bas_read_on:
            bas.append({'label': self.env._('BAS accounts'), 'status': 'warn',
                        'detail': self.env._('Not read yet: press Refresh from BAS')})
        else:
            if self.x_bas_read_error:
                bas.append({'label': self.env._('BAS accounts'), 'status': 'warn', 'detail': self.x_bas_read_error})
            if not self.x_bas_debt_account:
                bas.append({'label': self.env._('Debt account in BAS'), 'status': 'warn',
                            'detail': self.env._('No مديونية account found for Emp. No %s: check BAS', self.x_emp_employee_no or '—')})
            elif self.x_bas_debt_balance > 1:
                bas.append({'label': self.env._('Debt account in BAS'), 'status': 'warn',
                            'detail': self.env._('%(acc)s: he owes %(amount)s, not in Odoo\'s deductions',
                                         acc=self.x_bas_debt_account, amount=self._ksw_money(self.x_bas_debt_balance))})
            else:
                bas.append({'label': self.env._('Debt account in BAS'), 'status': 'ok',
                            'detail': self.env._('%s: nothing owed', self.x_bas_debt_account)})
            if self.x_bas_loan_account:
                # The BAS loan account should hold exactly his loans running in Odoo.
                odoo_loans = sum(self.sudo().search([
                    ('employee_id', '=', self.employee_id.id), ('is_loan', '=', True),
                    ('state', '=', 'active')]).mapped('total_pending'))
                gap = self.x_bas_loan_balance - odoo_loans
                if abs(gap) <= 1:
                    gap_text = ''
                elif gap > 0:
                    gap_text = self.env._(' · %s in BAS is not in the system', self._ksw_money(gap))
                else:
                    gap_text = self.env._(' · Odoo holds %s that BAS does not show', self._ksw_money(-gap))
                bas.append({'label': self.env._('BAS loan account'), 'status': 'ok' if abs(gap) <= 1 else 'warn',
                            'detail': self.env._('%(acc)s: BAS %(bas)s, Odoo %(odoo)s%(gap)s',
                                         acc=self.x_bas_loan_account, bas=self._ksw_money(self.x_bas_loan_balance),
                                         odoo=self._ksw_money(odoo_loans), gap=gap_text)})
            else:
                bas.append({'label': self.env._('BAS loan account'), 'status': 'info',
                            'detail': self.env._('None recorded on the employee')})
            if self.x_bas_amanat_balance > 1:
                bas.append({'label': self.env._('Deposit held for him in BAS'), 'status': 'info',
                            'detail': self._ksw_money(self.x_bas_amanat_balance)})
            bas.append({'label': self.env._('Read from BAS'), 'status': 'info',
                        'detail': fields.Datetime.context_timestamp(self, self.x_bas_read_on).strftime('%Y-%m-%d %H:%M')})
        return bas + checks
