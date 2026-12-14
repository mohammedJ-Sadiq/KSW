from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .test_employee_transfer import TestEmployeeTransfer


@tagged('post_install', '-at_install')
class TestAssistantReview(TestEmployeeTransfer):
    """A Manager Assistant prepares Release / Request Employees for the
    manager he assists; the manager confirms it with his own Submit before it
    reaches the GM (ksw.assistant.review.mixin, Dec 2026)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.assistant = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'et_asst', 'login': 'et_asst',
            'group_ids': [(6, 0, [cls.env.ref('KSW_base_security.group_manager_assistant').id])]})
        # The automatic link: he reports to the manager he assists.
        cls.env['hr.employee'].create({'name': 'et_asst', 'user_id': cls.assistant.id,
                                       'department_id': cls.dept_a.id,
                                       'parent_id': cls.manager.employee_id.id})

    def _prepared(self):
        request = self.Request.with_user(self.assistant).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'Too many',
            'release_line_ids': [(0, 0, {'employee_id': self.employee.id})]})
        request.action_submit()
        return request

    def _pending(self, request, user):
        request.invalidate_recordset()
        return request.with_user(user).x_is_pending_my_action

    def test_01_assistant_gets_the_requester_screens_and_his_managers_department(self):
        self.assertTrue(self.assistant.has_group('KSW_employee_transfer.group_transfer_requester'))
        allowed = self.Request.with_user(self.assistant).new({}).allowed_department_ids._origin
        self.assertIn(self.dept_a, allowed)
        self.assertNotIn(self.dept_b, allowed)

    def test_02_submit_waits_for_the_supervisor(self):
        request = self._prepared()
        self.assertEqual(request.state, 'draft')
        self.assertEqual(request.x_review_supervisor_id, self.manager)
        self.assertEqual(request.x_prepared_by_id, self.assistant)
        self.assertTrue(self._pending(request, self.manager))
        self.assertFalse(self._pending(request, self.assistant))
        self.assertFalse(self._pending(request, self.gm))
        self.assertTrue(request.message_ids.filtered(lambda m: self.manager.partner_id in m.partner_ids))

    def test_03_supervisor_submit_confirms_and_reaches_the_gm(self):
        request = self._prepared()
        request.with_user(self.manager).action_submit()
        self.assertEqual(request.state, 'submitted')
        self.assertFalse(request.x_review_supervisor_id)
        self.assertFalse(self._pending(request, self.manager))
        self.assertTrue(self._pending(request, self.gm))

    def test_04_frozen_for_the_assistant_while_it_waits(self):
        request = self._prepared()
        with self.assertRaises(UserError):
            request.with_user(self.assistant).write({'reason': 'changed'})
        with self.assertRaises(UserError):
            request.with_user(self.assistant).action_submit()

    def test_05_send_back_lands_on_the_assistant(self):
        request = self._prepared()
        with self.assertRaises(UserError):
            request.with_user(self.assistant)._ksw_review_send_back('mine')
        with self.assertRaises(UserError):
            request.with_user(self.manager)._ksw_review_send_back('  ')
        request.with_user(self.manager)._ksw_review_send_back('Wrong employee')
        self.assertFalse(request.x_review_supervisor_id)
        self.assertEqual(request.x_sent_back_reason, 'Wrong employee')
        self.assertTrue(self._pending(request, self.assistant))
        self.assertFalse(self._pending(request, self.manager))
        # Fixed and resubmitted: back with the supervisor.
        request.with_user(self.assistant).write({'reason': 'Fixed'})
        request.with_user(self.assistant).action_submit()
        self.assertEqual(request.x_review_supervisor_id, self.manager)
        self.assertFalse(request.x_sent_back_reason)
        self.assertFalse(self._pending(request, self.assistant))

    def test_06_send_back_through_the_dialog(self):
        request = self._prepared()
        action = request.with_user(self.manager).action_ksw_open_send_back()
        dialog = self.env[action['res_model']].with_user(self.manager).browse(action['res_id'])
        dialog.reason = 'Not now'
        dialog.action_confirm()
        self.assertEqual(request.x_sent_back_reason, 'Not now')

    def test_07_the_manager_raising_it_himself_never_waits(self):
        request = self._release()
        self.assertEqual(request.state, 'submitted')
        self.assertFalse(request.x_review_supervisor_id)

    def test_08_no_reach_outside_his_managers_departments(self):
        with self.assertRaises(UserError):
            self.Request.with_user(self.assistant).create({
                'request_type': 'release', 'department_id': self.dept_b.id, 'reason': 'x',
                'release_line_ids': [(0, 0, {'employee_id': self.outsider.id})]})
        theirs = self._ask()
        with self.assertRaises(AccessError):
            theirs.with_user(self.assistant).read(['reason'])

    def test_09_review_fields_cannot_be_written_directly(self):
        request = self._prepared()
        with self.assertRaises(UserError):
            request.with_user(self.manager).write({'x_review_supervisor_id': False})
