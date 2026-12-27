from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestHealthCheck(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, 'health_owner', password='Health-Test-2026', groups='base.group_user')
        cls.other = new_test_user(cls.env, 'health_other', password='Health-Test-2026', groups='base.group_user')
        cls.check = cls.env['ksw.health.check'].create({
            'name': 'Backup', 'code': 'test_backup', 'owner_ids': [(6, 0, cls.owner.ids)],
            'last_success': fields.Datetime.now() - timedelta(hours=30)})

    def _pending(self, user):
        return self.env['ksw.health.check'].with_user(user).search([('x_is_pending_my_action', '=', True)])

    def test_late_reaches_the_owner_once_and_clears(self):
        self.assertIn(self.check, self._pending(self.owner))
        self.assertFalse(self._pending(self.other))
        before = len(self.check.message_ids)
        self.env['ksw.health.check']._cron_check()
        self.env['ksw.health.check']._cron_check()
        self.assertEqual(len(self.check.message_ids), before + 1)
        self.assertIn(self.owner.partner_id, self.check.message_ids[0].notified_partner_ids)
        # The job reports straight in the database, as the server script does.
        self.env.flush_all()
        self.env.cr.execute("UPDATE ksw_health_check SET last_success = now() AT TIME ZONE 'utc' WHERE code = 'test_backup'")
        self.env.invalidate_all()
        self.assertFalse(self._pending(self.owner))
        self.env['ksw.health.check']._cron_check()
        self.assertEqual(len(self.check.message_ids), before + 2)
        self.assertFalse(self.check.alerted_on)

    def test_a_job_that_never_reported_is_not_an_alarm(self):
        self.check.last_success = False
        self.assertEqual(self.check.state, 'waiting')
        self.assertFalse(self._pending(self.owner))
