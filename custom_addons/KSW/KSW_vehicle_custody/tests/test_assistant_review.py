from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .test_vehicle_custody import TestVehicleCustody


@tagged('post_install', '-at_install')
class TestCustodyAssistantReview(TestVehicleCustody):
    """A Manager Assistant prepares the supervisor's step on a handover form
    (names the new user); the supervisor confirms with Send to the Workshop
    (ksw.assistant.review.mixin, Dec 2026). The steps that act at once stay
    the supervisor's."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.assistant = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_asst', 'login': 'vc_asst', 'email': 'vc_asst@vc.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_base_security.group_manager_assistant').id])]})
        cls.env['hr.employee'].create({'name': 'vc_asst', 'user_id': cls.assistant.id,
                                       'parent_id': cls.user_a.employee_id.id})

    def _draft(self):
        """A form waiting for the supervisor to name the new user."""
        form = self.env['ksw.vehicle.custody.request']._ksw_issue(self.truck, 'driver_change')
        self.assertEqual(form.state, 'draft')
        return form

    def _pending(self, form, user):
        form.invalidate_recordset()
        return form.with_user(user).x_is_pending_my_action

    def test_01_assistant_prepares_but_does_not_act_at_once(self):
        form = self._draft()
        as_asst = form.with_user(self.assistant)
        self.assertTrue(as_asst.x_can_prepare)
        self.assertFalse(as_asst.x_can_supervisor)
        self.assertTrue(self._pending(form, self.assistant))

    def test_02_submit_waits_for_the_supervisor(self):
        form = self._draft()
        form.with_user(self.assistant).write({'new_employee_id': self.khalid.id})
        form.with_user(self.assistant).action_submit()
        self.assertEqual(form.state, 'draft')
        self.assertEqual(form.x_review_supervisor_id, self.user_a)
        self.assertTrue(self._pending(form, self.user_a))
        self.assertFalse(self._pending(form, self.assistant))
        with self.assertRaises(UserError):
            form.with_user(self.assistant).write({'new_employee_id': self.ahmed.id})

    def test_03_supervisor_sends_it_to_the_workshop(self):
        form = self._draft()
        form.with_user(self.assistant).write({'new_employee_id': self.khalid.id})
        form.with_user(self.assistant).action_submit()
        form.with_user(self.user_a).action_submit()
        self.assertEqual(form.state, 'workshop')
        self.assertFalse(form.x_review_supervisor_id)

    def test_04_send_back(self):
        form = self._draft()
        form.with_user(self.assistant).write({'new_employee_id': self.khalid.id})
        form.with_user(self.assistant).action_submit()
        form.with_user(self.user_a)._ksw_review_send_back('Not Khalid')
        self.assertTrue(self._pending(form, self.assistant))
        self.assertFalse(form.x_review_supervisor_id)
        self.assertTrue(form.with_user(self.assistant).x_can_prepare)

    def test_05_supervisor_alone_never_waits(self):
        form = self._draft()
        form.with_user(self.user_a).write({'new_employee_id': self.khalid.id})
        form.with_user(self.user_a).action_submit()
        self.assertEqual(form.state, 'workshop')

    def test_06_other_departments_hidden(self):
        other = self.env['ksw.vehicle.custody.request'].sudo().search(
            [('department_id', '=', self.dept_b.id)], limit=1)
        if other:
            with self.assertRaises(AccessError):
                other.with_user(self.assistant).read(['name'])
        allowed = self.env['ksw.vehicle.custody.request'].with_user(
            self.assistant).new({}).allowed_department_ids._origin
        self.assertIn(self.dept_a, allowed)
        self.assertNotIn(self.dept_b, allowed)
