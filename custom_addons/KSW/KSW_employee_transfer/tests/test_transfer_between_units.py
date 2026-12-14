"""Employees moving between business units (Dec 2026): one unit requests, the
other releases or chooses the request; the side that did not decide accepts
before HR carries the move out. Each unit may switch that acceptance off."""
from odoo import fields
from odoo.addons.KSW_base_security.tests.common import ksw_make_default_gm
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestTransferBetweenUnits(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, group):
            user = Users.create({'name': login, 'login': login, 'group_ids': [(6, 0, [cls.env.ref(group).id])]})
            cls.env['hr.employee'].create({'name': login, 'user_id': user.id})
            return user

        cls.manager = _user('tbu_manager', 'KSW_employee_transfer.group_transfer_requester')
        cls.boss_b = _user('tbu_boss_b', 'KSW_employee_transfer.group_transfer_requester')
        cls.hr = _user('tbu_hr', 'KSW_employee_transfer.group_transfer_hr')
        cls.gm = _user('tbu_gm', 'base.group_user')
        cls.gm_b = _user('tbu_gm_b', 'base.group_user')
        ksw_make_default_gm(cls.env, cls.gm)
        cls.unit_b = cls.env['ksw.business.unit'].create({'name': 'TBU Compound',
                                                          'gm_id': cls.gm_b.employee_id.id})
        Department = cls.env['hr.department']
        cls.dept_a = Department.create({'name': 'TBU Supply', 'manager_id': cls.manager.employee_id.id})
        cls.dept_b = Department.create({'name': 'TBU Compound Ops', 'manager_id': cls.boss_b.employee_id.id,
                                        'x_business_unit_id': cls.unit_b.id})
        cls.job = cls.env['hr.job'].create({'name': 'TBU Driver'})
        cls.employee = cls.env['hr.employee'].create({
            'name': 'TBU Worker', 'department_id': cls.dept_a.id, 'job_id': cls.job.id,
            'parent_id': cls.manager.employee_id.id})
        cls.Request = cls.env['ksw.employee.request']

    def _release(self):
        request = self.Request.with_user(self.manager).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'Too many',
            'release_line_ids': [(0, 0, {'employee_id': self.employee.id})]})
        request.action_submit()
        return request

    def _ask(self):
        request = self.Request.with_user(self.boss_b).create({
            'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'Short of drivers',
            'addition_line_ids': [(0, 0, {'job_id': self.job.id, 'quantity': 1})]})
        request.action_submit()
        return request

    def _decide(self, user, release, ask):
        self.env['ksw.employee.release.decision.wizard'].with_user(user).create({
            'release_line_ids': [(6, 0, release.release_line_ids.ids)], 'decision': 'transfer',
            'addition_line_id': ask.addition_line_ids.id, 'effective_date': fields.Date.today()}).action_confirm()
        return release.release_line_ids.sudo().transfer_id

    def test_giving_gm_chooses_the_request_receiving_gm_accepts(self):
        release, ask = self._release(), self._ask()
        mine = [('x_is_pending_my_action', '=', True)]
        Request = self.env['ksw.employee.request']
        self.assertIn(ask, Request.with_user(self.gm_b).search(mine), 'each unit decides its own request')
        self.assertNotIn(ask, Request.with_user(self.gm).search(mine))
        transfer = self._decide(self.gm, release, ask)
        self.assertEqual(transfer.state, 'unit_gm')
        self.assertEqual(transfer.x_waiting_department_id, self.dept_b)
        Transfer = self.env['ksw.employee.transfer']
        self.assertIn(transfer, Transfer.with_user(self.gm_b).search(mine))
        self.assertNotIn(transfer, Transfer.with_user(self.hr).search(mine), 'not HR\'s yet')
        with self.assertRaises(UserError):
            transfer.with_user(self.gm).action_unit_gm_accept()
        transfer.with_user(self.gm_b).action_unit_gm_accept()
        self.assertEqual(transfer.state, 'hr')
        self.assertIn(transfer, Transfer.with_user(self.hr).search(mine))

    def test_receiving_gm_picks_a_released_employee_giving_gm_accepts(self):
        release, ask = self._release(), self._ask()
        transfer = self._decide(self.gm_b, release, ask)
        self.assertEqual(transfer.state, 'unit_gm')
        self.assertEqual(transfer.x_waiting_department_id, self.dept_a)
        transfer.with_user(self.gm).action_unit_gm_accept()
        self.assertEqual(transfer.state, 'hr')

    def test_other_unit_gm_cannot_keep_or_end_someone_else(self):
        release = self._release()
        with self.assertRaises(UserError):
            self.env['ksw.employee.release.decision.wizard'].with_user(self.gm_b).create({
                'release_line_ids': [(6, 0, release.release_line_ids.ids)], 'decision': 'keep',
                'note': 'no'}).action_confirm()

    def test_unit_may_switch_the_acceptance_off(self):
        self.unit_b.step_ids.filtered(lambda s: s.process == 'employee' and s.step == 'unit_gm').is_active = False
        release, ask = self._release(), self._ask()
        transfer = self._decide(self.gm, release, ask)
        self.assertEqual(transfer.state, 'hr')
