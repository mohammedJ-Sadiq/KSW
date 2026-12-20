from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .test_fleet_allocation import TestFleetAllocation


@tagged('post_install', '-at_install')
class TestFleetAssistantReview(TestFleetAllocation):
    """A Manager Assistant prepares the vehicle requests of the manager he
    assists; the manager confirms with his own Submit before the GM sees it
    (ksw.assistant.review.mixin, Dec 2026). Arrivals stay the manager's."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.assistant = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'fa_asst', 'login': 'fa_asst', 'email': 'fa_asst@fa.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_base_security.group_manager_assistant').id])]})
        cls.env['hr.employee'].create({
            'name': 'fa_asst', 'user_id': cls.assistant.id,
            'parent_id': cls.user_a.employee_id.id})

    def _prepared(self):
        request = self.env['ksw.fleet.request'].with_user(self.assistant).create({
            'request_type': 'addition', 'department_id': self.dept_a.id, 'reason': 'New contract',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'isuzu', 'quantity': 1, 'need': 'vehicle'})]})
        request.action_submit()
        return request

    def _pending(self, request, user):
        request.invalidate_recordset()
        return request.with_user(user).x_is_pending_my_action

    def test_01_assistant_reaches_only_his_managers_departments(self):
        self.assertTrue(self.assistant.has_group('KSW_fleet_allocation.group_fleet_allocation_user'))
        allowed = self.env['ksw.fleet.request'].with_user(self.assistant).new({}).allowed_department_ids._origin
        self.assertIn(self.dept_a, allowed)
        self.assertNotIn(self.dept_b, allowed)
        with self.assertRaises(UserError):
            self.env['ksw.fleet.request'].with_user(self.assistant).create({
                'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'x',
                'addition_line_ids': [(0, 0, {'vehicle_type': 'isuzu', 'quantity': 1})]})
        # Only scope for requests: he confirms no arrival for his manager.
        self.assertEqual(self.assistant._ksw_fleet_department_ids(), [])

    def test_02_submit_waits_for_the_supervisor_not_the_gm(self):
        request = self._prepared()
        self.assertEqual(request.state, 'draft')
        self.assertEqual(request.x_review_supervisor_id, self.user_a)
        self.assertTrue(self._pending(request, self.user_a))
        self.assertFalse(self._pending(request, self.gm))

    def test_03_supervisor_confirms_then_the_gm_decides(self):
        request = self._prepared()
        request.with_user(self.user_a).action_submit()
        self.assertEqual(request.state, 'submitted')
        self.assertFalse(self._pending(request, self.user_a))
        self.assertTrue(self._pending(request, self.gm))

    def test_04_lines_frozen_while_waiting(self):
        request = self._prepared()
        with self.assertRaises(UserError):
            request.addition_line_ids.with_user(self.assistant).write({'quantity': 3})

    def test_05_send_back_and_resubmit(self):
        request = self._prepared()
        request.with_user(self.user_a)._ksw_review_send_back('Two, not one')
        self.assertTrue(self._pending(request, self.assistant))
        request.addition_line_ids.with_user(self.assistant).write({'quantity': 2})
        request.with_user(self.assistant).action_submit()
        self.assertEqual(request.x_review_supervisor_id, self.user_a)
        self.assertFalse(self._pending(request, self.assistant))

    def test_06_a_named_user_still_submits_straight_to_the_gm(self):
        request = self._addition(self.user_a, self.dept_a, 'isuzu', 1)
        self.assertEqual(request.state, 'submitted')
        self.assertFalse(request.x_review_supervisor_id)

    def test_07_other_departments_requests_stay_hidden(self):
        theirs = self._addition(self.user_b, self.dept_b, 'trailer', 1)
        with self.assertRaises(AccessError):
            theirs.with_user(self.assistant).read(['reason'])
