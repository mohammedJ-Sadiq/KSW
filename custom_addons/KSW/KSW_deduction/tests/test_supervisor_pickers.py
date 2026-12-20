"""Tests: the deduction pickers are read off the access-right system — every
role is offered the types and employees its own save (or read) accepts.

KSWCO, Dec 2026: a supervisor opened Deductions ▸ New and was offered every
deduction type and all 468 employees; the save then refused anything but a
loan for one of his direct reports. Same class of gap for every other role
whose rule was narrower than "everything".
"""
from odoo.tests.common import TransactionCase


class TestRuleDrivenPickers(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def _mkuser(login, *groups):
            return cls.env['res.users'].create({
                'name': login, 'login': login,
                'email': f'{login}@suppick.test',
                'group_ids': [(6, 0, [cls.env.ref('base.group_user').id]
                               + [cls.env.ref(g).id for g in groups])],
            })

        cls.user_sup = _mkuser(
            'suppick_sup', 'KSW_deduction.group_deduction_supervisor')
        cls.user_ade = _mkuser(
            'suppick_ade', 'KSW_deduction.group_acc_data_entry')
        cls.user_off = _mkuser(
            'suppick_off', 'KSW_deduction.group_deduction_officer')
        cls.user_lhr = _mkuser('suppick_lhr', 'KSW_deduction.group_loan_hr')
        Emp = cls.env['hr.employee']
        cls.emp_sup = Emp.create({'name': 'SupPick Sup',
                                  'user_id': cls.user_sup.id})
        cls.emp_report = Emp.create({'name': 'SupPick Report',
                                     'parent_id': cls.emp_sup.id})
        cls.emp_outsider = Emp.create({'name': 'SupPick Outsider'})
        Type = cls.env['ksw.deduction.type'].sudo()
        cls.loan_types = Type.search([('managed_by', '=', 'accounting')])
        cls.non_loan_types = Type.search(
            [('managed_by', '=', 'acc_data_entry')])

    def _new(self, user, **vals):
        Ded = self.env['ksw.deduction'].with_user(user)
        defaults = Ded.default_get(['type_id'])
        defaults.update(vals)
        return Ded.new(defaults)

    def _offered(self, user, domain):
        """What the picker lists: the domain evaluated as the user."""
        ids = (self.emp_sup | self.emp_report | self.emp_outsider).ids
        return self.env['hr.employee'].with_user(user).search(
            [('id', 'in', ids)] + list(domain))

    def test_supervisor_loans_only_preselected(self):
        rec = self._new(self.user_sup)
        self.assertEqual(rec.x_allowed_type_ids._origin, self.loan_types)
        if len(self.loan_types) == 1:
            self.assertEqual(rec.type_id._origin, self.loan_types)

    def test_supervisor_employees_self_and_reports(self):
        rec = self._new(self.user_sup)
        offered = self._offered(self.user_sup, rec.x_employee_domain)
        self.assertEqual(set(offered.ids),
                         {self.emp_sup.id, self.emp_report.id})

    def test_acc_data_entry_non_loans_any_employee(self):
        rec = self._new(self.user_ade)
        self.assertEqual(rec.x_allowed_type_ids._origin, self.non_loan_types)
        if len(self.non_loan_types) > 1:
            self.assertFalse(rec.type_id)
        offered = self._offered(self.user_ade, rec.x_employee_domain)
        self.assertIn(self.emp_outsider, offered)

    def test_officer_offered_loans_not_accounting_types(self):
        """Officer's write rule excludes acc_data_entry types; the picker
        used to offer them anyway."""
        rec = self._new(self.user_off)
        self.assertEqual(rec.x_allowed_type_ids._origin, self.loan_types)

    def test_loan_approver_offered_nothing_to_create(self):
        rec = self._new(self.user_lhr)
        self.assertFalse(rec.x_allowed_type_ids)

    def test_statement_employee_follows_read_rules(self):
        Wiz = self.env['ksw.deduction.statement.wizard']
        dom = Wiz.with_user(self.user_sup).new({}).employee_domain
        offered = self._offered(self.user_sup, dom)
        self.assertNotIn(self.emp_outsider, offered)
        self.assertIn(self.emp_report, offered)
        dom = Wiz.with_user(self.user_ade).new({}).employee_domain
        self.assertIn(self.emp_outsider, self._offered(self.user_ade, dom))
