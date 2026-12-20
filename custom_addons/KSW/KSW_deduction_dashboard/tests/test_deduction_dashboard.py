from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestDeductionDashboard(TransactionCase):

    def test_overview_answers_for_a_deduction_role(self):
        user = new_test_user(self.env, 'ded_dash_officer',
                             groups='base.group_user,KSW_deduction.group_deduction_officer')
        data = self.env['ksw.deduction.dashboard'].with_user(user).get_deduction_data()
        for key in ('outstanding', 'due', 'overdue', 'collected', 'chain', 'by_type', 'trend', 'new_by_type'):
            self.assertIn(key, data)
        self.assertEqual(len(data['trend']), 12)
        self.assertEqual([s['key'] for s in data['chain']],
                         ['pending_dm', 'pending_hr', 'pending_acc', 'pending_gm', 'pending_disbursement'])

    def test_overview_refused_to_other_users(self):
        user = new_test_user(self.env, 'ded_dash_plain', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.env['ksw.deduction.dashboard'].with_user(user).get_deduction_data()

    def test_overview_menu_opens_the_page(self):
        menu = self.env.ref('KSW_deduction.menu_ksw_deduction_dashboard')
        self.assertEqual(menu.action, self.env.ref('KSW_deduction_dashboard.action_ksw_deduction_overview'))
