# -*- coding: utf-8 -*-
"""Common test setup for KSW_deduction tests."""
from datetime import date
from dateutil.relativedelta import relativedelta
from odoo.tests.common import TransactionCase
class DeductionCommon(TransactionCase):
    """Shared fixtures for deduction tests."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.dept_a = cls.env['hr.department'].create({'name': 'KSWDED Dept A'})
        cls.dept_b = cls.env['hr.department'].create({'name': 'KSWDED Dept B'})
        cls.manager_emp = cls.env['hr.employee'].create({
            'name': 'KSWDED Manager A',
            'department_id': cls.dept_a.id,
        })
        cls.employee = cls.env['hr.employee'].create({
            'name': 'KSWDED Employee',
            'department_id': cls.dept_a.id,
            'parent_id': cls.manager_emp.id,
        })
        cls.employee_b = cls.env['hr.employee'].create({
            'name': 'KSWDED Employee B',
            'department_id': cls.dept_b.id,
        })
        cls.type_loan = cls.env.ref('KSW_deduction.type_loan')
        cls.type_advance = cls.env.ref('KSW_deduction.type_advance')
        cls.type_gov_pen = cls.env.ref('KSW_deduction.type_gov_penalty')
        cls.type_internal_pen = cls.env.ref('KSW_deduction.type_internal_penalty')
        # The schedule mechanics below are tested on multi-installment
        # non-loan deductions. Since Oct 2026 those types start locked to one
        # installment (an administrator setting); unlock them here, as an
        # administrator would. The lock has its own tests.
        cls.env['ksw.deduction.type'].sudo().search([]).write(
            {'x_single_installment': False})
        cls.this_month = date.today().replace(day=1)
        cls.next_month = cls.this_month + relativedelta(months=1)
    def _make_deduction(self, ded_type=None, employee=None,
                        amount=1000.0, installments=4, start_month=None,
                        reason='Test'):
        return self.env['ksw.deduction'].create({
            'employee_id': (employee or self.employee).id,
            'type_id': (ded_type or self.type_advance).id,
            'amount': amount,
            'installments': installments,
            'start_month': start_month or self.this_month,
            'reason': reason,
        })
    def _walk_loan_to_pending_gm(self, ded):
        ded.action_submit()
        ded.action_dm_approve()
        ded.x_hr_no_penalties_confirmed = True
        ded.action_hr_approve()
        ded.x_acc_budget_confirmed = True
        ded.action_acc_approve()
        return ded

    def _activate(self, ded):
        """Take any deduction all the way to `active`, whatever its type.

        A non-loan activates on submit; a loan has to walk the whole
        approval chain and is only activated by the disbursement
        confirmation (GM approval alone leaves it at
        `pending_disbursement` with no installment lines yet).
        """
        if ded.is_loan:
            self._walk_loan_to_pending_gm(ded)
            ded.action_gm_approve()
            ded.action_disbursement_confirm()
        else:
            ded.action_submit()
        self.assertEqual(ded.state, 'active')
        return ded


def approve_through_review(deduction, user):
    """HR's or Accounting's approval as a person does it: open the step's
    review, tick every check that needs attention, confirm, approve."""
    action = deduction.with_user(user).action_open_step_review()
    review = deduction.env['ksw.loan.step.review'].with_user(user).browse(action['res_id'])
    review.line_ids.filtered('needs_ack').write({'acknowledged': True})
    review.attested = True
    review.action_approve()
    return review
