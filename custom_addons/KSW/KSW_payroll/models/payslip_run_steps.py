"""The pay run as one document with steps (Dec 2026 UI review).

SAP Payroll Control Center, Oracle's payroll checklist and Workday all run a
month as one document whose phases say what is done and what is left. The
batch had every button at once and no word on which came next, so people
rehearsed the month in a copy batch (KSWCO: 2,867 draft payslips).

The step is derived from what the batch already records, never stamped:
payslips generated, checks cleared (KSW_payroll_analyst), the bank text file
sent (``x_bank_exported_date``), payslips confirmed, posted to the ledger
(KSW_payroll_ledger). Nothing here decides or blocks anything: the same
buttons do the same things; the page shows the one that comes next.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount

RUN_STEPS = [
    ('generate', 'Generate'),
    ('check', 'Check'),
    ('bank', 'Bank File'),
    ('paid', 'Confirm Paid'),
    ('post', 'Post to Ledger'),
    ('done', 'Done'),
]


class HrPayslipRunSteps(models.Model):
    _inherit = 'hr.payslip.run'

    x_run_step = fields.Selection(RUN_STEPS, string='Step', compute='_compute_run_step')
    x_run_next = fields.Char(string='Next', compute='_compute_run_step')
    x_slip_count = fields.Integer(string='Employees', compute='_compute_run_totals')
    x_sent_count = fields.Integer(string='Sent to Bank', compute='_compute_run_totals')
    x_total_gross = fields.Float(string='Gross', digits=(16, 0), compute='_compute_run_totals')
    x_total_deductions = fields.Float(string='Deductions', digits=(16, 0), compute='_compute_run_totals')
    x_total_net = fields.Float(string='Net', digits=(16, 0), compute='_compute_run_totals')

    def _ksw_live_slips(self):
        self.ensure_one()
        return self.slip_ids.filtered(lambda s: s.state != 'cancel')

    def _ksw_unsent_slips(self):
        """Draft payslips that will go in a bank text file and have not yet.

        A payslip with no paying account is in no text file
        (``bank_file_export_wizard._exported_slips``), so it never waits here.
        """
        self.ensure_one()
        return self.slip_ids.filtered(
            lambda s: s.state == 'draft' and not s.x_bank_exported_date
            and self._resolve_slip_bank_account(s))

    def _ksw_run_check_text(self):
        """What is left to check before the bank file, or '' (extended by
        KSW_payroll_analyst, which owns the checks)."""
        return ''

    def _ksw_run_state(self):
        """``(step, next line)`` for one batch."""
        self.ensure_one()
        if self.state in ('done', 'close'):
            return 'done', _('Paid and confirmed. Nothing is left to do on this batch.')
        if not self._ksw_live_slips():
            return 'generate', _('Generate the payslips for this period.')
        check = self._ksw_run_check_text()
        if check:
            return 'check', check
        unsent = self._ksw_unsent_slips()
        if unsent:
            return 'bank', _(
                'Export the bank file: %(n)s payslips (%(net)s) are not with the bank yet.',
                n=len(unsent), net=format_amount(self.env, sum(unsent.mapped('x_net_wage')),
                                                 self.env.company.currency_id))
        pending = self._ksw_pending_slips()
        return 'paid', _(
            'The bank file is out. Once the bank has paid, press Mark As Done: '
            '%(n)s payslips to confirm.', n=len(pending))

    @api.depends('state', 'slip_ids.state', 'slip_ids.x_bank_exported_date')
    def _compute_run_step(self):
        for run in self:
            if not run.id:
                run.x_run_step, run.x_run_next = 'generate', False
                continue
            run.x_run_step, run.x_run_next = run._ksw_run_state()

    @api.depends('slip_ids.state', 'slip_ids.x_bank_exported_date')
    def _compute_run_totals(self):
        Line = self.env['hr.payslip.line'].sudo()
        for run in self:
            live = run._ksw_live_slips() if run.id else self.env['hr.payslip']
            # `total` is not stored on hr.payslip.line, so it is summed here, not in SQL.
            totals = {'GROSS': 0.0, 'NET': 0.0}
            for line in Line.search([('slip_id', 'in', live.ids), ('code', 'in', ('GROSS', 'NET'))]):
                totals[line.code] += line.total
            run.x_slip_count = len(live)
            run.x_sent_count = len(live.filtered('x_bank_exported_date'))
            run.x_total_gross = totals.get('GROSS', 0.0)
            run.x_total_net = totals.get('NET', 0.0)
            run.x_total_deductions = run.x_total_gross - run.x_total_net

    def action_recompute_all(self):
        """Recompute every draft payslip of the batch in place.

        The reason people built a copy batch to "see" a month: a draft batch
        had no way to refresh its payslips once attendance, leave or
        deductions moved. Frozen payslips (already with the bank) are left
        alone: their changes go through Pending Changes, as before.
        """
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Only a draft batch can be recomputed.'))
        if not self.env.su and not self.env.user.has_group('om_hr_payroll.group_hr_payroll_user'):
            raise UserError(_('Only payroll officers can recompute a batch.'))
        slips = self.slip_ids.filtered(lambda s: s.state == 'draft' and not s.x_bank_exported_date)
        before = {s.id: s._ksw_net_amount() for s in slips}
        slips.compute_sheet()
        moved = slips.filtered(lambda s: round(s._ksw_net_amount() - before[s.id], 2))
        self._refresh_bank_totals()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Payslips recomputed'),
                'message': _('%(n)s payslips recomputed; the net moved on %(m)s.', n=len(slips), m=len(moved)),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def close_payslip_run(self):
        """"Close" ended a batch without confirming its payslips; nobody has
        used it since May 2026 (Mark As Done since). Kept for the administrator."""
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(_('A batch ends with Mark As Done. Closing it without confirming '
                              'its payslips is for the administrator only.'))
        return super().close_payslip_run()


class HrPayslipPage(models.Model):
    """The payslip opens on the pay (Dec 2026 UI review): Workday, SAP and
    Oracle all lead with Gross, Deductions and Net; setup fields go to a tab."""
    _inherit = 'hr.payslip'

    x_gross_total = fields.Float(string='Gross', digits=(16, 0), compute='_compute_pay_figures')
    x_deduction_total = fields.Float(string='Deductions', digits=(16, 0), compute='_compute_pay_figures')

    @api.depends('line_ids.total', 'line_ids.code')
    def _compute_pay_figures(self):
        for slip in self:
            lines = slip.sudo().line_ids
            gross = sum(lines.filtered(lambda l: l.code == 'GROSS').mapped('total'))
            net = sum(lines.filtered(lambda l: l.code == 'NET').mapped('total'))
            slip.x_gross_total = gross
            slip.x_deduction_total = gross - net if lines else 0.0

    def refund_sheet(self):
        """A paid payslip is corrected by a Salary Revision; the credit note
        (used once on KSWCO, ever) stays for the administrator."""
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(_('A paid payslip is corrected through a Salary Revision. '
                              'A refund (credit note) is for the administrator only.'))
        return super().refund_sheet()
