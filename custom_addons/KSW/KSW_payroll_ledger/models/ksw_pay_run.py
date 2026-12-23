"""The paid commission month in Odoo's ledger.

Mark Paid is the commitment (the bank transfer has left), so that is when
the month is booked, in journal COMM, dated the month end like its BAS
voucher. The lines are the voucher's own (``_bas_journal_rows``): the pay
components already name BAS's accounts (3201010004/5/6, 3203020007 ->
accrual 2107010001), so Odoo books exactly what the accountant keys in.
The exported file and its voucher number are left alone.
"""
from markupsafe import Markup

from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round


class KswPayRun(models.Model):
    _inherit = 'ksw.pay.run'

    x_ledger_move_id = fields.Many2one(
        'account.move', string='Ledger Entry', readonly=True, copy=False,
        help="The month in Odoo's ledger (journal Commissions). Not the BAS export.")
    x_ledger_error = fields.Text(string='Ledger Posting Problem', readonly=True, copy=False)

    def _bas_expense_split(self, component, amount, employee_id=False):
        """Commissions a department recorded go to the commission account of
        its posting group, when it has one. The department on the entry, never
        the employee's current one: what he earned before he moved stays where
        he earned it."""
        default = super()._bas_expense_split(component, amount, employee_id)
        if not self or not employee_id:
            return default
        Posting = self.env['ksw.payroll.posting']
        rows = Posting._commission_rows(self.period)
        if not rows:
            return default
        weight = {}
        for entry in self.env['ksw.pay.entry'].sudo().search([
                ('batch_id.run_id', '=', self.id), ('employee_id', '=', employee_id),
                ('component_id', '=', component.id), ('state', '=', 'approved')]):
            account = Posting._commission_account(entry.department_id, rows)
            weight[account] = weight.get(account, 0.0) + (entry.amount or 0.0)
        if not any(weight) or not sum(weight.values()):
            return default
        # One account in practice (a month belongs to one GM). Two departments
        # of different groups share it in proportion, in whole riyals.
        split, left, total = [], amount, sum(weight.values())
        for index, (account, part) in enumerate(weight.items(), 1):
            share = left if index == len(weight) else float_round(
                amount * part / total, precision_digits=0, rounding_method='HALF-UP')
            left -= share
            if account:
                split.append((account.code, account.with_context(lang='ar_001').name, share))
            else:
                split.append((default[0][0], default[0][1], share))
        return split

    def write(self, vals):
        before = {r.id: r.state for r in self} if 'state' in vals else {}
        res = super().write(vals)
        for run in self.filtered(lambda r: before and before[r.id] != 'paid' and r.state == 'paid'):
            run._ksw_ledger_post()
        return res

    def action_ksw_ledger_post(self):
        if not self.env.su and not (self.env.user.has_group('KSW_commissions.group_commission_accountant')
                                    or self.env.user.has_group('account.group_account_manager')):
            raise UserError(_('Only the Commission Accountant may post the month.'))
        for run in self.filtered(lambda r: r.state == 'paid' and not r.x_ledger_move_id):
            run._ksw_ledger_post(raise_errors=True)
        return True

    def _ksw_ledger_post(self, raise_errors=False):
        self.ensure_one()
        Ledger = self.env['ksw.payroll.ledger'].with_context(ksw_ledger_analytic_cache={})
        date = self._bas_journal_date()
        if self.x_ledger_move_id or not Ledger._applies(date):
            return False
        try:
            with self.env.cr.savepoint():
                company = self.env.company
                lines = []
                Line = self.env['account.move.line']
                whose = Line._ksw_employee_by_label(self.line_ids.employee_id)
                for row in self._bas_journal_rows():
                    lines.append((Ledger._account(row['code'], company),
                                  (row['debit'] or 0.0) - (row['credit'] or 0.0),
                                  row['ref'], Ledger._analytic_by_name(row['cost_center']),
                                  Line._ksw_employee_vals(whose(row['ref']))))
                move = Ledger._move(Ledger._journal('COMM', company), date, self.name, lines)
                self.sudo().write({'x_ledger_move_id': move.id or False, 'x_ledger_error': False})
        except UserError as e:
            if raise_errors:
                raise
            self.sudo().write({'x_ledger_error': str(e)})
            Ledger._note(self, Markup('<b>%(t)s</b><br/>%(m)s') % {
                't': _('Not posted to the ledger'), 'm': str(e)})
            return False
        return True
