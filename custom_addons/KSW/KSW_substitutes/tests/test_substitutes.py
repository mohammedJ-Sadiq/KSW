"""An only approver goes on leave: the request asks who stands in, the duties
move on the first day and come back, exactly, when the return is confirmed."""
from datetime import timedelta

from odoo.addons.KSW_base_security.tests.common import ksw_make_default_gm
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSubstitutes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, mail_notrack=True))
        cls.today = cls.env['ksw.substitution']._ksw_today()
        cls.g_hr = cls.env.ref('KSW_annual_leave.group_annual_leave_hr')
        cls.g_loan = cls.env.ref('KSW_deduction.group_loan_hr')
        cls.g_team = cls.env.ref('KSW_annual_leave.group_leave_supervisor')
        # Only this test's people hold the duties it looks at.
        cls.g_loan.sudo().write({'user_ids': [(5,)]})
        cls.boss, cls.e_boss = cls._person('Boss')
        cls.gm, cls.e_gm = cls._person('Gm')
        cls.hr, cls.e_hr = cls._person('Hr One', cls.g_hr)
        cls.hr2, cls.e_hr2 = cls._person('Hr Two', cls.g_hr)
        cls.chief, cls.e_chief = cls._person('Chief', cls.g_loan | cls.g_team, parent=cls.e_boss)
        cls.deputy, cls.e_deputy = cls._person('Deputy', parent=cls.e_chief)
        cls.member, cls.e_member = cls._person('Member', parent=cls.e_chief)
        cls.other, cls.e_other = cls._person('Other', parent=cls.e_boss)
        ksw_make_default_gm(cls.env, cls.gm)
        cls.env.company.x_default_gm_id = cls.e_gm
        cls.env.company.x_default_accountant_ids = cls.e_boss | cls.e_hr
        cls.dept = cls.env['hr.department'].create({'name': 'Sub Dept', 'manager_id': cls.e_chief.id})
        (cls.e_chief | cls.e_member | cls.e_deputy).write({'department_id': cls.dept.id})
        cls.leave_type = cls.env['hr.leave.type'].create({
            'name': 'Sub Annual', 'requires_allocation': False, 'leave_validation_type': 'annual_multi',
            'is_annual_leave': True})

    @classmethod
    def _person(cls, name, groups=None, parent=None):
        gids = [cls.env.ref('base.group_user').id] + (groups.ids if groups else [])
        user = cls.env['res.users'].create({
            'name': name, 'login': 'sub_%s' % name.lower().replace(' ', ''), 'email': '%s@sub.test' % name[:3],
            'group_ids': [(6, 0, gids)]})
        emp = cls.env['hr.employee'].create({'name': name, 'user_id': user.id,
                                             'parent_id': parent.id if parent else False,
                                             'leave_manager_id': parent.user_id.id if parent else False})
        return user, emp

    def _leave(self, employee, start=0, days=10):
        return self.env['hr.leave'].sudo().create({
            'employee_id': employee.id, 'holiday_status_id': self.leave_type.id,
            'request_date_from': self.today + timedelta(days=start),
            'request_date_to': self.today + timedelta(days=start + days - 1)}).with_env(self.env)

    def _approve(self, leave):
        leave.with_user(leave._ksw_dm_user()).action_dm_approve()
        leave.with_user(self.hr).sudo().action_hr_approve()
        leave.with_user(self.gm).sudo().action_gm_initial_approve()
        leave.with_user(self.boss).sudo().action_acc_approve()
        leave.with_user(self.gm).sudo().action_gm_final_approve()

    def _return(self, leave):
        leave.with_user(self.boss).sudo().write({'x_return_date': self.today})
        leave.with_user(self.boss).sudo().action_confirm_return_manager()

    # ------------------------------------------------------------------
    def test_one_of_many_is_not_asked(self):
        """HR One has a colleague with the same right: nobody needs to stand in."""
        self.e_hr.write({'parent_id': self.e_boss.id, 'leave_manager_id': self.boss.id})
        self.env.company.x_default_accountant_ids = self.e_boss | self.e_hr
        leave = self._leave(self.e_hr)
        self.assertFalse(leave.x_needs_substitute, leave.x_sole_duties_html)

    def test_second_holder_away_makes_it_a_sole_duty(self):
        """The colleague is on approved leave in the same days."""
        self.g_hr.sudo().write({'user_ids': [(6, 0, (self.hr | self.hr2).ids)]})
        first = self._leave(self.e_hr2, days=5)
        first.sudo().write({'state': 'validate', 'x_annual_approval_state': 'approved'})
        rows = self.env['ksw.approval.duty']._ksw_scan(self.e_hr, self.today, self.today + timedelta(days=3))
        self.assertIn(self.env.ref('KSW_substitutes.duty_leave_hr'), [r['duty'] for r in rows])
        later = self.env['ksw.approval.duty']._ksw_scan(
            self.e_hr, self.today + timedelta(days=20), self.today + timedelta(days=23))
        self.assertNotIn(self.env.ref('KSW_substitutes.duty_leave_hr'), [r['duty'] for r in later])

    def test_short_leave_is_not_asked(self):
        self.assertFalse(self._leave(self.e_chief, days=2).x_needs_substitute)

    def test_only_approver_must_name_one(self):
        leave = self._leave(self.e_chief)
        self.assertTrue(leave.x_needs_substitute)
        self.assertIn('2 employees', leave.x_sole_duties_html)
        self.assertTrue(leave.x_substitute_required)
        # The refusal says where the answer goes (KSW_form_guide).
        with self.assertRaises(UserError) as refused:
            leave.with_user(self.boss).action_dm_approve()
        place = refused.exception.context['ksw_field']
        self.assertEqual((place['model'], place['id'], place['field']), ('hr.leave', leave.id, 'x_substitute_user_id'))
        self.assertTrue(place['can_open'])
        self.env.company.x_substitute_level = 'warn'
        leave.invalidate_recordset(['x_substitute_required'])
        self.assertFalse(leave.x_substitute_required)
        leave.with_user(self.boss).action_dm_approve()
        self.assertEqual(leave.x_annual_approval_state, 'pending_hr')

    def test_who_may_name_him(self):
        leave = self._leave(self.e_chief)
        self.assertTrue(leave._ksw_can_name_substitute(self.chief, False))
        self.assertTrue(leave._ksw_can_name_substitute(self.boss, False))
        self.assertFalse(leave._ksw_can_name_substitute(self.other, False))
        leave.with_user(self.boss).write({'x_substitute_user_id': self.deputy.id})
        leave.with_user(self.boss).action_dm_approve()
        self.assertFalse(leave._ksw_can_name_substitute(self.chief, False))

    def test_the_whole_story(self):
        """Taken over on the first day, given back on the return, and nothing
        the substitute already had is lost."""
        leave = self._leave(self.e_chief)
        leave.with_user(self.boss).write({'x_substitute_user_id': self.deputy.id})
        before = set(self.deputy.group_ids.ids)
        self._approve(leave)
        sub = leave.sudo().x_substitution_ids
        self.assertEqual(sub.state, 'active')
        self.assertTrue(self.deputy.has_group('KSW_deduction.group_loan_hr'))
        self.assertTrue(self.deputy.has_group('KSW_annual_leave.group_leave_supervisor'))
        self.assertEqual(self.e_member.parent_id, self.e_deputy)
        self.assertEqual(self.e_member.leave_manager_id, self.deputy)
        self.assertEqual(self.dept.manager_id, self.e_deputy)
        # Not his own manager: he answers to the absent manager's manager.
        self.assertEqual(self.e_deputy.parent_id, self.e_boss)
        # He can really act: his colleague's request waits for him.
        request = self._leave(self.e_member, start=30, days=5)
        self.assertTrue(request.with_user(self.deputy).x_is_pending_my_action)
        request.with_user(self.deputy).action_dm_approve()
        self.assertEqual(request.x_annual_approval_state, 'pending_hr')
        # The return gives everything back.
        self._return(leave)
        self.assertEqual(sub.state, 'ended')
        self.assertFalse(sub.grant_ids)
        self.assertEqual(set(self.deputy.group_ids.ids), before)
        self.assertEqual(self.e_member.parent_id, self.e_chief)
        self.assertEqual(self.e_member.leave_manager_id, self.chief)
        self.assertEqual(self.e_deputy.parent_id, self.e_chief)
        self.assertEqual(self.dept.manager_id, self.e_chief)

    def test_page_button_only_for_who_may_open_it(self):
        """Seen on the Dec 2026 demo: the GM got an access error."""
        leave = self._leave(self.e_chief)
        leave.with_user(self.boss).write({'x_substitute_user_id': self.deputy.id})
        self._approve(leave)
        for user, count in ((self.deputy, 1), (self.hr, 1), (self.chief, 1), (self.gm, 0), (self.boss, 0)):
            self.assertEqual(leave.sudo().with_env(leave.env(user=user, su=False)).x_substitution_count, count, user.name)

    def test_a_future_leave_waits_for_its_day(self):
        leave = self._leave(self.e_chief, start=20)
        leave.with_user(self.boss).write({'x_substitute_user_id': self.deputy.id})
        self._approve(leave)
        sub = leave.sudo().x_substitution_ids
        self.assertEqual(sub.state, 'planned')
        self.assertEqual(self.e_member.parent_id, self.e_chief)
        self.patch(type(self.env['ksw.substitution']), '_ksw_today', lambda s: self.today + timedelta(days=20))
        self.env['ksw.substitution']._cron_sync()
        self.assertEqual(sub.state, 'active')
        self.assertEqual(self.e_member.parent_id, self.e_deputy)

    def test_a_cancelled_leave_gives_it_back(self):
        leave = self._leave(self.e_chief)
        leave.with_user(self.boss).write({'x_substitute_user_id': self.deputy.id})
        self._approve(leave)
        self.assertEqual(self.e_member.parent_id, self.e_deputy)
        leave.sudo().action_refuse()
        self.assertEqual(leave.sudo().x_substitution_ids.state, 'cancelled')
        self.assertEqual(self.e_member.parent_id, self.e_chief)
        self.assertFalse(self.deputy.has_group('KSW_deduction.group_loan_hr'))

    def test_a_general_manager(self):
        """The substitute signs for the GM; the department keeps its GM, and
        the rights that go with it are not left behind."""
        self.e_gm.write({'parent_id': self.e_boss.id, 'leave_manager_id': self.boss.id})
        sub = self.env['ksw.substitution'].create({
            'employee_id': self.e_gm.id, 'date_from': self.today, 'date_to': self.today + timedelta(days=5)})
        self.assertEqual(sub.state, 'to_name')
        sub.with_user(self.hr).write({'one_substitute_id': self.other.id})
        self.assertEqual(sub.line_ids.substitute_id, self.other)
        self.assertEqual(sub.state, 'to_confirm')
        sub.with_user(self.boss).action_confirm()
        self.assertEqual(sub.state, 'active')
        signers = self.e_member._ksw_gm_signer_users()
        self.assertIn(self.gm, signers)
        self.assertIn(self.other, signers)
        self.assertTrue(self.other.has_group('KSW_annual_leave.group_annual_leave_gm'))
        self.assertIn(self.gm.id, self.other._ksw_signs_for_ids())
        sub.with_user(self.hr).action_end_now()
        self.assertNotIn(self.other, self.e_member._ksw_gm_signer_users())
        self.assertFalse(self.other.has_group('KSW_annual_leave.group_annual_leave_gm'))
        self.assertEqual(self.other._ksw_signs_for_ids(), [self.other.id])

    def test_hr_names_and_the_manager_confirms(self):
        """Without a name on the request it waits for HR, then for the absent
        person's manager; nobody confirms the name he gave, or himself."""
        self.env.company.x_substitute_level = 'warn'
        leave = self._leave(self.e_chief)
        self._approve(leave)
        sub = leave.sudo().x_substitution_ids
        self.assertEqual(sub.state, 'to_name')
        Sub = self.env['ksw.substitution']
        pending = [('x_is_pending_my_action', '=', True)]
        self.assertIn(sub, Sub.with_user(self.hr).search(pending))
        self.assertNotIn(sub, Sub.with_user(self.boss).search(pending))
        with self.assertRaises(UserError):
            sub.line_ids.with_user(self.other).write({'substitute_id': self.other.id})
        sub.line_ids.with_user(self.hr).write({'substitute_id': self.deputy.id})
        self.assertEqual(sub.state, 'to_confirm')
        self.assertEqual(sub.confirmer_ids, self.boss)
        self.assertIn(sub, Sub.with_user(self.boss).search(pending))
        self.assertNotIn(sub, Sub.with_user(self.hr).search(pending))
        with self.assertRaises(UserError):
            sub.with_user(self.hr).action_confirm()
        self.assertEqual(self.e_member.parent_id, self.e_chief)
        sub.with_user(self.boss).action_confirm()
        self.assertEqual(self.e_member.parent_id, self.e_deputy)
        self.assertNotIn(sub, Sub.with_user(self.boss).search(pending))

    def test_status_is_not_typed(self):
        leave = self._leave(self.e_chief)
        leave.with_user(self.boss).write({'x_substitute_user_id': self.deputy.id})
        self._approve(leave)
        sub = leave.sudo().x_substitution_ids
        with self.assertRaises(UserError):
            sub.with_user(self.hr).write({'state': 'planned'})
        with self.assertRaises(UserError):
            sub.with_user(self.hr).with_context(ksw_substitution=True).line_ids.write({'targets': []})
        with self.assertRaises(UserError):
            leave.with_user(self.hr).write({'x_substitute_user_id': self.other.id})

    def test_two_absences_one_substitute(self):
        """The first one back does not take the right the second still needs."""
        self.g_loan.sudo().write({'user_ids': [(4, self.other.id)]})
        dates = {'date_from': self.today, 'date_to': self.today + timedelta(days=5)}
        duty = self.env.ref('KSW_substitutes.duty_loan_hr')
        subs = self.env['ksw.substitution']
        for emp in (self.e_chief, self.e_other):
            subs |= subs.create(dict(dates, employee_id=emp.id, line_ids=[(0, 0, {
                'duty_id': duty.id, 'description': 'Loans', 'substitute_id': self.deputy.id,
                'targets': [{'kind': 'group', 'group': self.g_loan.id}]})], confirmed_by_id=self.env.uid))
        subs._ksw_sync()
        self.assertEqual(set(subs.mapped('state')), {'active'})
        subs[0]._ksw_close('ended', 'back')
        self.assertTrue(self.deputy.has_group('KSW_deduction.group_loan_hr'))
        subs[1]._ksw_close('ended', 'back')
        self.assertFalse(self.deputy.has_group('KSW_deduction.group_loan_hr'))

    def test_a_right_he_already_had_stays(self):
        self.g_loan.sudo().write({'user_ids': [(4, self.deputy.id)]})
        sub = self.env['ksw.substitution'].create({
            'employee_id': self.e_chief.id, 'date_from': self.today, 'date_to': self.today + timedelta(days=5),
            'confirmed_by_id': self.env.uid, 'line_ids': [(0, 0, {
                'duty_id': self.env.ref('KSW_substitutes.duty_loan_hr').id, 'description': 'Loans',
                'substitute_id': self.deputy.id, 'targets': [{'kind': 'group', 'group': self.g_loan.id}]})]})
        sub._ksw_sync()
        sub._ksw_close('ended', 'back')
        self.assertTrue(self.deputy.has_group('KSW_deduction.group_loan_hr'))

    def test_substitute_goes_away_too(self):
        leave = self._leave(self.e_chief)
        leave.with_user(self.boss).write({'x_substitute_user_id': self.deputy.id})
        self._approve(leave)
        sub = leave.sudo().x_substitution_ids
        # What he only borrows is not his to pass on.
        rows = self.env['ksw.approval.duty']._ksw_scan(self.e_deputy, self.today, self.today)
        self.assertFalse(rows)
        away = self._leave(self.e_deputy, days=4)
        away.sudo().write({'state': 'validate', 'x_annual_approval_state': 'approved'})
        self.env['ksw.substitution']._cron_sync()
        self.assertEqual(sub.state, 'to_name')
        self.assertEqual(self.e_member.parent_id, self.e_chief)
        self.assertFalse(self.deputy.has_group('KSW_deduction.group_loan_hr'))

    def test_cannot_stand_in(self):
        leave = self._leave(self.e_chief)
        with self.assertRaises(UserError):
            leave.with_user(self.boss).write({'x_substitute_user_id': self.chief.id})
        with self.assertRaises(UserError):
            leave.sudo().write({'x_substitute_user_id': self.env.ref('base.user_admin').id})

    def test_his_own_level_survives_a_saved_user_form(self):
        """The form keeps one level per app: saving it while he holds the
        lent one drops his own, which comes back at the end."""
        reviewer = self.env.ref('KSW_payroll.group_hr_payroll_reviewer')
        manager = self.env.ref('om_hr_payroll.group_hr_payroll_manager')
        self.deputy.write({'group_ids': [(4, reviewer.id)]})
        sub = self.env['ksw.substitution'].create({
            'employee_id': self.e_chief.id, 'date_from': self.today, 'date_to': self.today + timedelta(days=5),
            'confirmed_by_id': self.env.uid, 'line_ids': [(0, 0, {
                'duty_id': self.env.ref('KSW_substitutes.duty_payroll').id, 'description': 'Payroll',
                'substitute_id': self.deputy.id, 'targets': [{'kind': 'group', 'group': manager.id}]})]})
        sub._ksw_sync()
        self.assertTrue(self.deputy.has_group('om_hr_payroll.group_hr_payroll_manager'))
        self.deputy.write({'group_ids': [(3, reviewer.id)]})
        sub._ksw_close('ended', 'back')
        self.assertFalse(self.deputy.has_group('om_hr_payroll.group_hr_payroll_manager'))
        self.assertIn(reviewer, self.deputy.group_ids)

    def test_commissions_and_multipliers_follow_the_signer(self):
        """A month that carries the GM by name waits for whoever signs for him."""
        self.dept.x_gm_id = self.e_gm
        run = self.env['ksw.pay.run'].sudo().create({'period': '2031-01-01', 'gm_id': self.gm.id})
        self.assertFalse(run.with_user(self.other).sudo(False)._is_month_closer())
        self.dept.x_gm_acting_ids = self.e_other
        self.env.registry.clear_cache()
        self.assertTrue(run.with_user(self.other).sudo(False)._is_month_closer())
        self.assertTrue(run.with_user(self.gm).sudo(False)._is_month_closer())
        self.assertFalse(run.with_user(self.boss).sudo(False)._is_month_closer())

