"""What the review of the days paid in advance finds becomes a deduction.

The review itself is KSW_payroll's (``ksw.advance.review``); it settles once
for everybody and calls the hook below for each employee with a difference.
"""
from odoo import _, fields, models


class KswAdvanceReviewLine(models.Model):
    _inherit = 'ksw.advance.review.line'

    x_deduction_id = fields.Many2one('ksw.deduction', string='Deduction', readonly=True, copy=False,
                                     ondelete='set null',
                                     groups='om_hr_payroll.group_hr_payroll_user,'
                                            'KSW_annual_leave.group_annual_leave_hr')

    def _create_deduction(self):
        """One deduction, one installment, due on the next payslip.

        Submitted at once: the supervisor confirmed the days and HR settled
        them, so nobody is left to approve it. What the next payslip cannot
        cover rolls forward like any deduction, and a vacation or end of
        service collects it in full."""
        self.ensure_one()
        ded_type = self.env.ref('KSW_deduction.type_advance_days', raise_if_not_found=False)
        if not ded_type or self.amount <= 0:
            return super()._create_deduction()
        review = self.review_id
        deduction = self.env['ksw.deduction'].sudo().create({
            'employee_id': self.employee_id.id,
            'type_id': ded_type.id,
            'amount': self.amount,
            'installments': 1,
            'start_month': fields.Date.add(review.date_to, days=1).replace(day=1),
            'reason': _('Days paid in advance and not worked: %(what)s', what=self.summary),
            'description': _('Salaries were paid before the month ended, with the days from %(first)s to %(last)s '
                             'counted as worked (payslip %(slip)s). The real attendance of those days is settled '
                             'here.', first=review.date_from, last=review.date_to,
                             slip=self.slip_id.number or self.slip_id.name),
        })
        deduction.action_submit()
        self.x_deduction_id = deduction
        return deduction.name

    def _ksw_is_charged(self):
        deduction = self.sudo().x_deduction_id
        return bool(deduction) and deduction.state != 'cancelled'


class KswDeduction(models.Model):
    _inherit = 'ksw.deduction'

    x_advance_line_ids = fields.One2many(
        'ksw.advance.review.line', 'x_deduction_id', string='Days Paid in Advance', readonly=True,
        groups='om_hr_payroll.group_hr_payroll_user,KSW_annual_leave.group_annual_leave_hr')
