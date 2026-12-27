"""Reschedule, Record Payment and the Statement after the Dec 2026 dialog review.

Reschedule may not raise a loan above 10% of the salary without the
employee's signed consent (the rule the request already follows); a payment
outside payroll records how it was received and keeps the receipt; the
printed statement carries each deduction and what is still to be deducted.
"""
import base64

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import DeductionCommon


@tagged('post_install', '-at_install')
class TestWizardUplift(DeductionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee.current_version_id.write({'wage': 5000.0})
        cls.gross = cls.env['ksw.deduction']._ksw_gross_of(cls.employee)
        cls.user_full = new_test_user(cls.env, 'wizard_uplift_full', groups='base.group_user,KSW_deduction.group_installment_edit,'
                                                                 'KSW_deduction.group_acc_data_entry')

    def _attachment(self, name, user=None):
        # Uploaded by whoever records it, as in the dialog.
        Att = self.env['ir.attachment'].with_user(user) if user else self.env['ir.attachment']
        return Att.create({'name': name, 'datas': base64.b64encode(b'stub')})

    def _loan(self):
        loan = self._make_deduction(self.type_loan, amount=self.gross * 0.4, installments=8)   # 5% a month
        self._activate(loan)
        return loan

    def _reschedule(self, loan, months, **vals):
        return self.env['ksw.deduction.reschedule.wizard'].create(dict({
            'deduction_id': loan.id, 'sibling_ids': [(6, 0, [])], 'start_month': self.this_month,
            'installments': months, 'reason': 'Asked by the employee'}, **vals))

    # ── Reschedule ────────────────────────────────────────────────────
    def test_lengthening_needs_no_consent(self):
        loan = self._loan()
        wiz = self._reschedule(loan, 10)
        self.assertFalse(wiz.needs_consent)
        self.assertEqual(wiz.art92_status, 'within')
        wiz.action_confirm()
        self.assertEqual(len(loan.line_ids.filtered(lambda l: l.state == 'pending')), 10)

    def test_raising_above_ten_percent_needs_consent(self):
        loan = self._loan()
        wiz = self._reschedule(loan, 2)            # 20% a month
        self.assertTrue(wiz.needs_consent)
        with self.assertRaises(UserError):
            wiz.action_confirm()
        consent = self._attachment('consent.pdf')
        self._reschedule(loan, 2, consent_ids=[(6, 0, consent.ids)]).action_confirm()
        self.assertIn(consent, loan.x_consent_attachment_ids)
        self.assertEqual((consent.res_model, consent.res_id), ('ksw.deduction', loan.id))

    def test_plan_reads_as_now_and_new(self):
        loan = self._loan()
        wiz = self._reschedule(loan, 10)
        self.assertAlmostEqual(wiz.current_monthly, self.gross * 0.05, places=2)
        self.assertIn('10', wiz.effect_text)
        self.assertIn(loan.name, wiz.allocation_html)

    # ── Record Payment ────────────────────────────────────────────────
    def _penalty(self):
        pen = self._make_deduction(self.type_gov_pen, amount=900.0, installments=3)
        pen.action_submit()
        return pen

    def _pay(self, ded, **vals):
        return self.env['ksw.loan.payment.wizard'].with_user(self.user_full).create(dict({
            'deduction_id': ded.id, 'payment_amount': 300.0, 'note': 'Receipt 4471'}, **vals))

    def test_payment_says_how_it_was_received(self):
        with self.assertRaises(UserError):
            self._pay(self._penalty()).action_confirm()

    def test_payment_keeps_method_and_receipt(self):
        pen = self._penalty()
        receipt = self._attachment('receipt.jpg', self.user_full)
        self._pay(pen, payment_method='cash', receipt_ids=[(6, 0, receipt.ids)]).action_confirm()
        paid = pen.line_ids.filtered(lambda l: l.state == 'paid')
        self.assertEqual(paid.x_payment_method, 'cash')
        self.assertTrue(paid.settlement_label.startswith('Cash · Receipt 4471 · '))
        self.assertEqual((receipt.res_model, receipt.res_id), ('ksw.deduction', pen.id))

    def test_payment_preview_lists_each_installment(self):
        pen = self._penalty()
        html = str(self._pay(pen, payment_method='bank').preview_html)
        for line in pen.line_ids:
            self.assertIn(line.display_name, html)
        self.assertIn('Settled', html)

    # ── Statement print ───────────────────────────────────────────────
    def test_print_carries_deductions_and_what_is_still_due(self):
        pen = self._penalty()
        wiz = self.env['ksw.deduction.statement.wizard'].create({'employee_id': self.employee.id})
        data = wiz.get_report_data()
        self.assertIn(pen.name, [c['ref'] for c in data['contracts']])
        self.assertEqual(len([d for d in data['still_due'] if pen.name in d['refs']]), 3)
