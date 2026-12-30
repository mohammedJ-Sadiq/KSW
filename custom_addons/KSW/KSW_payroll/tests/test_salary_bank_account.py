"""Only the Payroll Administrator changes the account a salary is paid into;
once Settings names a confirmer, nobody does it alone (audit H2, Dec 2026)."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestSalaryBankAccount(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.payroll = new_test_user(cls.env, 'bank_payroll', password='Bank-Test-2026',
                                    groups='base.group_user,hr.group_hr_manager,om_hr_payroll.group_hr_payroll_manager')
        cls.hr = new_test_user(cls.env, 'bank_hr', password='Bank-Test-2026', groups='base.group_user,hr.group_hr_manager')
        cls.officer = new_test_user(cls.env, 'bank_officer', password='Bank-Test-2026',
                                    groups='base.group_user,om_hr_payroll.group_hr_payroll_user')
        cls.checker = new_test_user(cls.env, 'bank_checker', password='Bank-Test-2026', groups='base.group_user')
        cls.emp = cls.env['hr.employee'].create({'name': 'Paid Person'})
        # Most KSW accounts belong to a separate contact, not the work contact.
        cls.holder = cls.env['res.partner'].create({'name': 'Paid Person (bank)'})
        cls.bank = cls.env['res.partner.bank'].create({'acc_number': 'SA0001', 'partner_id': cls.holder.id})
        cls.emp.bank_account_ids = [(6, 0, cls.bank.ids)]
        cls.vendor_bank = cls.env['res.partner.bank'].create({
            'acc_number': 'SA0099', 'partner_id': cls.env['res.partner'].create({'name': 'Vendor'}).id})
        cls.env.company.x_salary_bank_confirmer_ids = False

    def test_hr_tiers_cannot_redirect_a_salary(self):
        for user in (self.hr, self.officer):
            with self.assertRaises(UserError):
                self.bank.with_user(user).write({'acc_number': 'SA0666'})
            with self.assertRaises(UserError):
                self.emp.with_user(user).write({'bank_account_ids': [(4, self.vendor_bank.id)]})
            with self.assertRaises(UserError):
                self.emp.with_user(user).write({'bank_account_ids': [(3, self.bank.id)]})
        self.assertEqual(self.emp.bank_account_ids, self.bank)
        self.assertEqual(self.bank.acc_number, 'SA0001')

    def test_saving_the_form_unchanged_is_no_change(self):
        self.emp.with_user(self.hr).write({'bank_account_ids': [(4, self.bank.id)], 'name': 'Paid Person 2'})
        self.bank.with_user(self.hr).write({'acc_number': 'SA0001'})
        self.assertEqual(self.emp.name, 'Paid Person 2')

    def test_other_accounts_are_not_concerned(self):
        self.vendor_bank.with_user(self.hr).write({'acc_number': 'SA0100'})
        self.assertEqual(self.vendor_bank.acc_number, 'SA0100')

    def test_new_employee_with_an_account(self):
        vals = {'name': 'Newcomer', 'bank_account_ids': [(4, self.vendor_bank.id)]}
        with self.assertRaises(UserError):
            self.env['hr.employee'].with_user(self.hr).create(dict(vals))
        emp = self.env['hr.employee'].with_user(self.payroll).create(dict(vals))
        self.assertEqual(emp.bank_account_ids, self.vendor_bank)

    def test_administrator_changes_it_directly_by_default(self):
        self.assertTrue(self.emp.with_user(self.payroll).x_can_edit_salary_bank)
        self.assertFalse(self.emp.with_user(self.hr).x_can_edit_salary_bank)
        self.bank.with_user(self.payroll).write({'acc_number': 'SA0002'})
        self.assertEqual(self.bank.acc_number, 'SA0002')

    def test_my_profile_is_not_a_way_round(self):
        user = new_test_user(self.env, 'bank_self', password='Bank-Test-2026', groups='base.group_user')
        self.emp.user_id = user
        with self.assertRaises(AccessError):
            user.with_user(user).write({'employee_bank_account_ids': [(3, self.bank.id)]})
        self.assertEqual(self.emp.bank_account_ids, self.bank)

    def test_with_a_confirmer_the_old_account_stays_until_confirmed(self):
        self.env.company.x_salary_bank_confirmer_ids = self.checker | self.payroll
        with self.assertRaises(UserError):
            self.bank.with_user(self.payroll).write({'acc_number': 'SA0002'})
        Request = self.env['ksw.salary.bank.request']
        with self.assertRaises(UserError):
            Request.with_user(self.hr).create({'employee_id': self.emp.id, 'acc_number': 'SA0002'})
        req = Request.with_user(self.payroll).create({'employee_id': self.emp.id, 'acc_number': 'SA 0002'})
        self.assertEqual(self.emp.bank_account_ids, self.bank)
        self.assertEqual(req.old_acc_number, 'SA0001')
        waiting = [('x_is_pending_my_action', '=', True)]
        # Named as a confirmer too, but it is his own request.
        self.assertFalse(Request.with_user(self.payroll).search(waiting))
        self.assertEqual(Request.with_user(self.checker).search(waiting), req)
        with self.assertRaises(UserError):
            req.with_user(self.payroll).action_confirm()
        with self.assertRaises(UserError):
            req.with_user(self.payroll).write({'state': 'done'})
        with self.assertRaises(UserError):
            req.with_user(self.checker).write({'acc_number': 'SA0666'})
        req.with_user(self.checker).action_confirm()
        self.assertEqual(self.emp.bank_account_ids.sanitized_acc_number, 'SA0002')
        self.assertFalse(Request.with_user(self.checker).search(waiting))
        with self.assertRaises(UserError):
            req.with_user(self.payroll).write({'acc_number': 'SA0003'})

    def test_confirm_refuses_a_number_changed_under_the_confirmer(self):
        """The requester corrects a waiting request; a confirmer whose page
        still shows the first number must not confirm the second unseen."""
        self.env.company.x_salary_bank_confirmer_ids = self.checker
        req = self.env['ksw.salary.bank.request'].with_user(self.payroll).create({
            'employee_id': self.emp.id, 'acc_number': 'SA0002'})
        arch = self.env['ksw.salary.bank.request'].get_view(view_type='form')['arch']
        self.assertIn('ksw_seen_acc_number', arch, 'the Confirm button sends what the page shows')
        opened_on = req.with_user(self.checker).with_context(ksw_seen_acc_number=req.acc_number)
        req.with_user(self.payroll).write({'acc_number': 'SA0777'})
        with self.assertRaises(UserError):
            opened_on.action_confirm()
        self.assertEqual(req.state, 'waiting')
        self.assertEqual(self.emp.bank_account_ids, self.bank, 'nothing moved')
        req.with_user(self.checker).with_context(ksw_seen_acc_number='SA0777 ').action_confirm()
        self.assertEqual(self.emp.bank_account_ids.sanitized_acc_number, 'SA0777')

    def test_refusal_keeps_the_account_and_says_why(self):
        self.env.company.x_salary_bank_confirmer_ids = self.checker
        req = self.env['ksw.salary.bank.request'].with_user(self.payroll).create({
            'employee_id': self.emp.id, 'acc_number': 'SA0002'})
        with self.assertRaises(UserError):
            req.with_user(self.checker).action_refuse()
        req.with_user(self.checker).write({'refuse_reason': 'Not his letter'})
        req.with_user(self.checker).action_refuse()
        self.assertEqual(req.state, 'refused')
        self.assertEqual(self.emp.bank_account_ids, self.bank)

    def test_salary_formulas_belong_to_the_administrator(self):
        rule = self.env['hr.salary.rule'].search([], limit=1)
        with self.assertRaises(AccessError):
            rule.with_user(self.officer).write({'name': 'Mine'})
        rule.with_user(self.payroll).write({'name': rule.name})
        self.assertTrue(self.env['hr.salary.rule'].with_user(self.officer).search_count([]))

    def test_the_system_key_cannot_be_sent(self):
        """A paid payslip stays sealed whatever the caller's context says."""
        slip = self.env['hr.payslip'].sudo().search([('state', '=', 'done')], limit=1)
        if not slip:
            self.skipTest('no paid payslip in this database')
        for user in (self.officer, self.payroll):
            for value in (True, 1, 'PAYSLIP_SYSTEM'):
                with self.assertRaises(UserError):
                    slip.with_user(user).with_context(ksw_payslip_system=value).write({'name': 'x', 'state': 'draft'})
