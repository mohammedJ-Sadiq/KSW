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
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount

from .payslip_value_lock import PAYSLIP_SYSTEM, SYSTEM_CTX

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
        Nor does a postponed one: it is in no file until it is resumed.
        """
        self.ensure_one()
        return self.slip_ids.filtered(
            lambda s: s.state == 'draft' and not s.x_bank_exported_date
            and not s.x_payment_postponed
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
        payable = self._ksw_payable_now()
        held = self._ksw_postponed_slips()
        if held and not payable:
            return 'paid', _(
                '%(n)s payment(s) postponed: %(names)s. When they are to be paid, open '
                'Bank Files, take them off Postponed Payments, send the new file, then '
                'Mark As Done.', n=len(held), names=self.x_postponed_names)
        text = _(
            'The bank file is out. Once the bank has paid, press Mark As Done: '
            '%(n)s payslips to confirm.', n=len(payable))
        if held:
            text += ' ' + _('%(n)s more are postponed and stay unpaid.', n=len(held))
        return 'paid', text

    @api.depends('state', 'slip_ids.state', 'slip_ids.x_bank_exported_date',
                 'slip_ids.x_payment_postponed')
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
        deductions moved. The worked days are read again too: a plain compute
        keeps the ones it finds. Frozen payslips (already with the bank) are left
        alone: their changes go through Pending Changes, as before.
        """
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Only a draft batch can be recomputed.'))
        if not self.env.su and not self.env.user.has_group('om_hr_payroll.group_hr_payroll_user'):
            raise UserError(_('Only payroll officers can recompute a batch.'))
        slips = self.slip_ids.filtered(lambda s: s.state == 'draft' and not s.x_bank_exported_date)
        before = {s.id: s._ksw_net_amount() for s in slips}
        slips._ksw_recompute_from_attendance()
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


class HrPayslipFromAttendance(models.Model):
    """A draft payslip built before its attendance was final (KSWCO batches
    263 and 280): how it catches up."""
    _inherit = 'hr.payslip'

    def _ksw_recompute_from_attendance(self):
        """Compute these payslips on today's attendance.

        ``compute_sheet`` fills the worked days only when there are none, so
        they are dropped first, all at once: one by one costs half as much
        again on a full batch. Drafts not yet with the bank only: any other
        payslip keeps the days it was paid on."""
        slips = self.filtered(lambda s: s.state == 'draft' and not s.x_bank_exported_date)
        slips.sudo().with_context(**{SYSTEM_CTX: PAYSLIP_SYSTEM}).worked_days_line_ids.unlink()
        return slips.compute_sheet()

    def _ksw_reread_attendance(self, reason):
        """Rebuild the worked days of these draft payslips from today's
        attendance and compute them again.

        Compute Sheet keeps the worked days it finds (pitfall 249), so a
        payslip built before its attendance sheet was sent went on reading
        the whole month as absent (KSWCO batches 263 and 280).

        Returns ``(updated, failed)``: ``failed`` is ``{payslip: message}``.
        A payslip payroll cannot compute is left exactly as it was and never
        stops the caller, who is a supervisor sending a sheet or a time off
        being approved, not payroll.
        """
        updated, failed = self.browse(), {}
        for slip in self.sudo():
            before = slip._ksw_net_amount()
            try:
                with self.env.cr.savepoint():
                    slip._ksw_recompute_from_attendance()
                    self.env.flush_all()
            except UserError as error:
                self.env.invalidate_all()   # a rollback leaves the ORM cache behind
                failed[slip] = str(error)
                slip.message_post(
                    body=Markup('<strong>%s</strong><br/>%s<br/>%s') % (
                        _('Attendance changed, payslip not updated'), reason, error),
                    subtype_xmlid='mail.mt_note')
                continue
            updated |= slip
            after = slip._ksw_net_amount()
            if round(after - before, 2):
                slip.message_post(
                    body=Markup('<strong>%s</strong><br/>%s<br/>%s') % (
                        _('Updated from the attendance sheet'), reason,
                        _('Net %(before)s → %(after)s',
                          before='{:,.2f}'.format(before), after='{:,.2f}'.format(after))),
                    subtype_xmlid='mail.mt_note')
        for run in updated.payslip_run_id:
            run._refresh_bank_totals()
        return updated, failed

    def _ksw_refresh_checks(self):
        """Hook: the attendance behind these payslips moved. KSW_payroll_analyst
        checks them again, so a warning does not outlive its cause."""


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
