"""Business units inside one CR (Dec 2026): each unit's GM, whoever signs for
him, and the Group Head above them. Compound: Ali H. Shakhs is the GM, Ahmed
Nazmi runs the operation and signs for him; Hussain Al-Shakhs heads the group
and Mohammed Amin signs for him."""
from datetime import date, timedelta

from odoo.addons.KSW_base_security.tests.common import ksw_make_default_gm
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase
from odoo.addons.KSW_annual_leave.models.hr_leave import LEAVE_STEP


@tagged('post_install', '-at_install')
class TestBusinessUnits(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'x_substitute_level' in cls.env['res.company']._fields:
            # These tests are about who signs, not who stands in (KSW_substitutes).
            cls.env['res.company'].search([]).write({'x_substitute_level': 'off'})
        base = 'base.group_user'

        def person(login, name, groups=''):
            user = new_test_user(cls.env, login, groups=','.join(filter(None, [base, groups])))
            return cls.env['hr.employee'].create({'name': name, 'user_id': user.id}), user

        cls.ma, cls.ma_user = person('bu_ma', 'BU Mohammed Amin')
        cls.head = cls.env['hr.employee'].create({'name': 'BU Hussain'})          # no login
        cls.ali, cls.ali_user = person('bu_ali', 'BU Ali')
        cls.nazmi, cls.nazmi_user = person('bu_nazmi', 'BU Nazmi')
        cls.hr, cls.hr_user = person('bu_hr', 'BU HR', 'KSW_annual_leave.group_annual_leave_hr')
        cls.acc, cls.acc_user = person('bu_acc', 'BU Acc', 'KSW_annual_leave.group_annual_leave_acc')
        company = cls.env.company
        company.write({'x_default_gm_id': cls.ma.id, 'x_group_head_id': cls.head.id,
                       'x_group_head_acting_ids': [(6, 0, cls.ma.ids)],
                       'x_default_accountant_ids': [(6, 0, cls.acc.ids)]})
        ksw_make_default_gm(cls.env, cls.ma_user)   # the default unit's GM (business units)
        cls.compound = cls.env['hr.department'].create({
            'name': 'BU Compound', 'x_gm_id': cls.ali.id, 'x_gm_acting_ids': [(6, 0, cls.nazmi.ids)]})
        cls.ksw_dept = cls.env['hr.department'].create({'name': 'BU Supply Chain'})
        cls.nazmi.write({'department_id': cls.compound.id, 'parent_id': cls.ali.id,
                         'leave_manager_id': cls.ali_user.id})
        cls.ali.write({'department_id': cls.compound.id})
        cls.ma.write({'department_id': cls.ksw_dept.id})
        cls.worker, cls.worker_user = person('bu_worker', 'BU Worker')
        cls.worker.write({'department_id': cls.compound.id, 'parent_id': cls.nazmi.id,
                          'leave_manager_id': cls.nazmi_user.id})
        cls.leave_type = cls.env['hr.leave.type'].create({
            'name': 'BU Annual', 'requires_allocation': False,
            'leave_validation_type': 'annual_multi', 'is_annual_leave': True})

    # ------------------------------------------------------------------
    def test_who_signs_the_gm_step(self):
        signers, gm = self.worker._ksw_gm_step()
        self.assertEqual(gm, self.ali)
        self.assertEqual(signers, self.ali | self.nazmi, 'the GM and whoever signs for him')
        # A signer's own request: the others decide.
        self.assertEqual(self.nazmi._ksw_gm_step()[0], self.ali)
        # The GM's own request: the Group Head, Mohammed Amin signing for him.
        signers, gm = self.ali._ksw_gm_step()
        self.assertEqual(gm, self.head)
        self.assertEqual(signers.user_id, self.ma_user)
        # Mohammed Amin's own: only Hussain, who has no login: on paper.
        self.assertTrue(self.ma._ksw_gm_step_on_paper())
        self.assertFalse(self.worker._ksw_gm_step_on_paper())

    def test_manager_step_moves_to_the_gm(self):
        """Nazmi manages the worker and signs the GM step for Ali, so the
        manager step is Ali's: one request never carries Nazmi twice."""
        self.assertEqual(self.worker._ksw_manager_step_user(self.nazmi_user), self.ali_user)
        # Ali's own manager step is untouched.
        self.assertEqual(self.nazmi._ksw_manager_step_user(self.ali_user), self.ali_user)

    def _leave(self, employee, offset=0):
        start = date(2030, 2, 1) + timedelta(days=offset * 20)
        return self.env['hr.leave'].sudo().create({
            'employee_id': employee.id, 'holiday_status_id': self.leave_type.id,
            'request_date_from': start, 'request_date_to': start + timedelta(days=4)})

    def test_compound_vacation_runs_through_its_unit(self):
        leave = self._leave(self.worker)
        Leave = self.env['hr.leave']
        mine = lambda user: Leave.with_user(user).search([('x_is_pending_my_action', '=', True)])
        self.assertIn(leave, mine(self.ali_user), 'the manager step is Ali\'s')
        self.assertNotIn(leave, mine(self.nazmi_user))
        with self.assertRaises(UserError):
            leave.with_user(self.nazmi_user).action_dm_approve()
        leave.with_user(self.ali_user).action_dm_approve()
        leave.with_user(self.hr_user).action_hr_approve()
        self.assertEqual(leave.x_annual_approval_state, 'pending_gm_initial')
        # Ali signed the manager step, so the GM step is Nazmi's, for Ali.
        self.assertIn(leave, mine(self.nazmi_user))
        self.assertNotIn(leave, mine(self.ali_user))
        self.assertNotIn(leave, mine(self.ma_user), 'not the other unit\'s GM')
        with self.assertRaises(UserError):   # AccessError is a UserError
            leave.with_user(self.ma_user).action_gm_initial_approve()
        leave.with_user(self.nazmi_user).action_gm_initial_approve()
        self.assertEqual(leave.x_annual_approval_state, 'pending_acc')
        self.assertTrue(leave.message_ids.filtered(lambda m: 'for BU Ali' in (m.body or '')))

    def test_gm_own_vacation_goes_to_the_group_head(self):
        leave = self._leave(self.ali, offset=1)
        leave.sudo().with_context(ksw_leave_step=LEAVE_STEP).write({'x_annual_approval_state': 'pending_gm_initial'})
        Leave = self.env['hr.leave']
        self.assertIn(leave, Leave.with_user(self.ma_user).search([('x_is_pending_my_action', '=', True)]))
        self.assertNotIn(leave, Leave.with_user(self.nazmi_user).search([('x_is_pending_my_action', '=', True)]),
                         'Nazmi signs for Ali, never on Ali\'s own request')
        leave.with_user(self.ma_user).action_gm_initial_approve()
        self.assertEqual(leave.x_annual_approval_state, 'pending_acc')

    def test_top_signer_own_vacation_is_recorded_on_paper(self):
        leave = self._leave(self.ma, offset=2)
        leave.sudo().with_context(ksw_leave_step=LEAVE_STEP).write({'x_annual_approval_state': 'pending_gm_initial'})
        self.assertIn(leave, self.env['hr.leave'].with_user(self.hr_user).search(
            [('x_is_pending_my_action', '=', True)]), 'HR records Hussain\'s paper approval')
        with self.assertRaises(UserError):   # the signed paper is attached first
            leave.with_user(self.hr_user).action_gm_initial_approve()
        att = self.env['ir.attachment'].create({'name': 'signed.pdf', 'raw': b'x',
                                               'res_model': 'hr.leave', 'res_id': leave.id})
        leave.sudo().write({'x_attachment_ids': [(4, att.id)]})
        leave.with_user(self.hr_user).action_gm_initial_approve()
        self.assertTrue(leave.message_ids.filtered(lambda m: 'signed on paper' in (m.body or '')))
