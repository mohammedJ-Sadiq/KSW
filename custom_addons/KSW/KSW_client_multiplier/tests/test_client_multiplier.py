from datetime import timedelta
from unittest.mock import MagicMock, patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestClientMultiplier(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['res.users'])
        cls.supervisor = new_test_user(
            cls.env, 'mr_supervisor', groups='base.group_user,KSW_water_delivery.group_water_dispatcher')
        cls.gm = new_test_user(cls.env, 'mr_gm', groups='base.group_user')
        cls.other_gm = new_test_user(cls.env, 'mr_other_gm', groups='base.group_user')
        cls.default_gm = new_test_user(cls.env, 'mr_default_gm', groups='base.group_user')
        cls.accountant = new_test_user(
            cls.env, 'mr_accountant', groups='base.group_user,account.group_account_invoice')
        Emp = cls.env['hr.employee']
        cls.gm_emp = Emp.create({'name': 'GM Water', 'user_id': cls.gm.id})
        cls.other_gm_emp = Emp.create({'name': 'GM Other', 'user_id': cls.other_gm.id})
        cls.default_gm_emp = Emp.create({'name': 'GM Default', 'user_id': cls.default_gm.id})
        cls.dept = cls.env['hr.department'].create({'name': 'Water Ops', 'x_gm_id': cls.gm_emp.id})
        cls.sup_emp = Emp.create({'name': 'Supervisor', 'user_id': cls.supervisor.id,
                                  'department_id': cls.dept.id})
        cls.env.company.x_default_gm_id = cls.default_gm_emp
        cls.customer = cls.env['ksw.bas.customer'].create({
            'bas_code': '1203ZZ001', 'name_ar': 'عميل تجريبي'})
        cls.client = cls.env['ksw.client.multiplier'].create({'customer_id': cls.customer.id})
        cls.env['ksw.client.multiplier.rate'].create({
            'client_id': cls.client.id, 'multiplier': 2.0, 'source': 'opening'})

    def _request(self, new=2.5, days=5, user=None):
        return self.env['ksw.client.multiplier.request'].with_user(user or self.supervisor).create({
            'client_id': self.client.id, 'new_multiplier': new,
            'effective_date': self.today + timedelta(days=days), 'reason': 'Site moved further'})

    def test_opening_value_is_current(self):
        self.assertEqual(self.client.current_multiplier, 2.0)
        self.assertEqual(self.env['ksw.client.multiplier']._multiplier_on(
            ['1203ZZ001', 'UNKNOWN'], '2020-01-01'), {'1203ZZ001': 2.0})

    def test_department_gm_approves_from_effective_date_only(self):
        req = self._request()
        req.with_user(self.supervisor).action_submit()
        self.assertEqual(req.state, 'pending')
        self.assertEqual(req.gm_user_id, self.gm)
        self.assertEqual(req.old_multiplier, 2.0)
        self.assertTrue(req.activity_ids.filtered(lambda a: a.user_id == self.gm))
        # Another GM, the default GM and the requester cannot decide.
        for user in (self.other_gm, self.default_gm, self.supervisor):
            with self.assertRaises(UserError):
                req.with_user(user).action_approve()
        req.with_user(self.gm).action_approve()
        self.assertEqual(req.state, 'approved')
        self.assertFalse(req.activity_ids)
        effective = req.effective_date
        resolve = self.env['ksw.client.multiplier']._multiplier_on
        self.assertEqual(resolve(['1203ZZ001'], effective - timedelta(days=1)), {'1203ZZ001': 2.0})
        self.assertEqual(resolve(['1203ZZ001'], effective), {'1203ZZ001': 2.5})
        # Still the old value today; the next change is announced.
        self.assertEqual(self.client.current_multiplier, 2.0)
        self.assertEqual(self.client.next_multiplier, 2.5)
        self.assertEqual(self.client.next_date, effective)

    def test_effective_today_becomes_current(self):
        req = self._request(new=3.0, days=0)
        req.with_user(self.supervisor).action_submit()
        req.with_user(self.gm).action_approve()
        self.assertEqual(self.client.current_multiplier, 3.0)

    def test_no_department_falls_back_to_default_gm(self):
        self.sup_emp.department_id = False
        req = self._request()
        req.with_user(self.supervisor).action_submit()
        self.assertEqual(req.gm_user_id, self.default_gm)
        req.with_user(self.default_gm).action_approve()
        self.assertEqual(req.state, 'approved')

    def test_parent_department_gm(self):
        child = self.env['hr.department'].create({'name': 'Tabuk', 'parent_id': self.dept.id})
        self.sup_emp.department_id = child
        req = self._request()
        req.with_user(self.supervisor).action_submit()
        self.assertEqual(req.gm_user_id, self.gm)

    def test_refuse_keeps_value(self):
        req = self._request()
        req.with_user(self.supervisor).action_submit()
        wizard = self.env['ksw.client.multiplier.refuse.wizard'].with_user(self.gm).create({
            'request_id': req.id, 'reason': 'No evidence'})
        wizard.action_confirm()
        self.assertEqual(req.state, 'refused')
        self.assertEqual(req.refuse_reason, 'No evidence')
        self.assertEqual(len(self.client.rate_ids), 1)

    def test_only_supervisor_requests(self):
        with self.assertRaises(UserError):
            self._request(user=self.accountant)

    def test_accounting_cannot_change_the_value(self):
        client = self.client.with_user(self.accountant)
        self.assertEqual(client.current_multiplier, 2.0)
        with self.assertRaises(AccessError):
            client.rate_ids.write({'multiplier': 9.0})
        with self.assertRaises(AccessError):
            self.env['ksw.client.multiplier.rate'].with_user(self.accountant).create({
                'client_id': self.client.id, 'multiplier': 9.0, 'date_from': self.today})

    def test_effective_date_may_reach_back_to_the_floor_only(self):
        """Nov 2026: back-dated changes are allowed, never before the floor
        (1 Oct 2026, when trips went back to «الرد المضاعف»)."""
        floor = self.env['ksw.client.multiplier.request']._backdate_floor()
        req = self._request(days=(floor - self.today).days - 1)
        with self.assertRaises(UserError):
            req.with_user(self.supervisor).action_submit()
        req = self._request(days=(floor - self.today).days)
        req.with_user(self.supervisor).action_submit()
        self.assertEqual(req.state, 'pending')

    def test_back_dated_change_applies_from_its_day_until_the_next_change(self):
        self.env['ksw.client.multiplier.rate'].create({
            'client_id': self.client.id, 'multiplier': 3.0,
            'date_from': self.today - timedelta(days=3)})
        req = self._request(new=1.25, days=-10)
        req.with_user(self.supervisor).action_submit()
        req.with_user(self.gm).action_approve()
        resolve = self.env['ksw.client.multiplier']._multiplier_on
        self.assertEqual(resolve(['1203ZZ001'], self.today - timedelta(days=11)), {'1203ZZ001': 2.0})
        self.assertEqual(resolve(['1203ZZ001'], self.today - timedelta(days=10)), {'1203ZZ001': 1.25})
        self.assertEqual(resolve(['1203ZZ001'], self.today - timedelta(days=4)), {'1203ZZ001': 1.25})
        self.assertEqual(resolve(['1203ZZ001'], self.today), {'1203ZZ001': 3.0})
        self.assertEqual(req._rate_until(), self.today - timedelta(days=4))

    def test_waiting_for_the_gm_on_home_until_decided(self):
        Request = self.env['ksw.client.multiplier.request']
        req = self._request()
        req.with_user(self.supervisor).action_submit()
        mine = [('x_is_pending_my_action', '=', True)]
        self.assertIn(req, Request.with_user(self.gm).search(mine))
        self.assertNotIn(req, Request.sudo().with_user(self.other_gm).search(mine))
        self.assertNotIn(req, Request.with_user(self.supervisor).search(mine))
        self.assertTrue(req.with_user(self.gm).x_is_pending_my_action)
        req.with_user(self.gm).action_approve()
        self.assertNotIn(req, Request.with_user(self.gm).search(mine))
        self.assertFalse(req.with_user(self.gm).x_is_pending_my_action)
        self.assertIn(req, Request.with_user(self.gm).search(
            [('x_is_pending_my_action', '!=', True)]))

    def test_one_pending_request_per_client(self):
        self._request().with_user(self.supervisor).action_submit()
        with self.assertRaises(UserError):
            self._request(new=3.0).with_user(self.supervisor).action_submit()

    def test_sent_request_is_locked(self):
        req = self._request()
        req.with_user(self.supervisor).action_submit()
        with self.assertRaises(UserError):
            req.with_user(self.supervisor).write({'new_multiplier': 6.0})

    def test_status_and_requester_move_with_the_buttons_only(self):
        """A draft is the supervisor's to edit, so its `write()` let him set
        the status and the requester too: a request that reads Approved with
        no decision behind it, or one handed to somebody else."""
        Request = self.env['ksw.client.multiplier.request'].with_user(self.supervisor)
        req = self._request()
        for vals in ({'state': 'approved'}, {'state': 'pending'}, {'requested_by_id': self.gm.id},
                     {'approved_by_id': self.gm.id}, {'old_multiplier': 9.0}, {'name': 'CMR/FORGED'}):
            with self.assertRaises(UserError, msg=str(vals)):
                req.with_user(self.supervisor).write(vals)
        req.with_user(self.supervisor).write({'new_multiplier': 2.75, 'reason': 'Site moved again'})
        self.assertEqual((req.state, req.requested_by_id), ('draft', self.supervisor))
        born = Request.create({
            'client_id': self.client.id, 'new_multiplier': 3.0, 'reason': 'Born approved',
            'effective_date': self.today + timedelta(days=9),
            'state': 'approved', 'requested_by_id': self.gm.id, 'approved_by_id': self.gm.id})
        self.assertEqual((born.state, born.requested_by_id), ('draft', self.supervisor))
        self.assertFalse(born.approved_by_id)

    def test_gm_sees_only_his_requests(self):
        req = self._request()
        req.with_user(self.supervisor).action_submit()
        Request = self.env['ksw.client.multiplier.request']
        self.assertIn(req, Request.with_user(self.gm).search([]))
        self.assertNotIn(req, Request.with_user(self.other_gm).search([]))

    def test_refresh_seeds_new_clients_only(self):
        new_customer = self.env['ksw.bas.customer'].create({'bas_code': '1203ZZ002', 'name_ar': 'جديد'})
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            {'code': '1203ZZ001', 'FACTORE': 1.25},   # BAS edited: Odoo keeps 2.0
            {'code': '1203ZZ002', 'FACTORE': 1.5},
        ]
        conn = MagicMock()
        conn.cursor.return_value = cursor
        with patch.object(type(self.env['ksw.bas.connector']), '_bas_connect', return_value=conn):
            self.env['ksw.client.multiplier']._refresh_from_bas()
        new_client = self.env['ksw.client.multiplier'].search([('customer_id', '=', new_customer.id)])
        self.assertEqual(new_client.current_multiplier, 1.5)
        self.assertEqual(self.client.current_multiplier, 2.0)
        self.assertEqual(self.client.bas_factor, 1.25)
        self.assertTrue(self.client.differs_from_bas)

    # MR/2026/0020 (Dec 2026): the GM could only approve or refuse. He may
    # now change the figures before approving, or send the request back.
    def _sent(self, **kw):
        req = self._request(**kw)
        req.with_user(self.supervisor).action_submit()
        return req

    def test_gm_changes_the_figures_then_approves(self):
        req = self._sent(new=2.5, days=5)
        day = self.today + timedelta(days=7)
        req.with_user(self.gm).write({'new_multiplier': 2.25, 'effective_date': day})
        self.assertEqual(req.old_multiplier, 2.0)
        req.with_user(self.gm).action_approve()
        resolve = self.env['ksw.client.multiplier']._multiplier_on
        self.assertEqual(resolve(['1203ZZ001'], day), {'1203ZZ001': 2.25})
        self.assertEqual(resolve(['1203ZZ001'], day - timedelta(days=1)), {'1203ZZ001': 2.0})

    def test_gm_edit_is_checked_like_a_submission(self):
        req = self._sent()
        floor = req._backdate_floor()
        with self.assertRaises(UserError):
            req.with_user(self.gm).write({'effective_date': floor - timedelta(days=1)})
        with self.assertRaises(UserError):
            req.with_user(self.gm).write({'new_multiplier': 2.0})  # no change

    def test_only_the_gm_and_only_the_figures(self):
        req = self._sent()
        with self.assertRaises(UserError):
            req.with_user(self.gm).write({'reason': 'mine now'})
        with self.assertRaises(UserError):
            req.with_user(self.supervisor).write({'new_multiplier': 6.0})
        self.assertEqual(req.new_multiplier, 2.5)

    def test_return_to_requester_and_send_again(self):
        Request = self.env['ksw.client.multiplier.request']
        mine = [('x_is_pending_my_action', '=', True)]
        req = self._sent()
        name = req.name
        action = req.with_user(self.gm).action_return_open()
        self.assertEqual(action['context']['default_mode'], 'return')
        with self.assertRaises(UserError):
            req.with_user(self.supervisor)._return('not yours')
        self.env['ksw.client.multiplier.refuse.wizard'].with_user(self.gm).create({
            'request_id': req.id, 'mode': 'return',
            'reason': 'Attach the new route distance'}).action_confirm()
        self.assertEqual(req.state, 'returned')
        self.assertEqual(req.return_reason, 'Attach the new route distance')
        self.assertTrue(req.activity_ids.filtered(lambda a: a.user_id == self.supervisor))
        self.assertFalse(req.activity_ids.filtered(lambda a: a.user_id == self.gm))
        # Home: the requester's step now, no longer the GM's.
        self.assertIn(req, Request.with_user(self.supervisor).search(mine))
        self.assertNotIn(req, Request.with_user(self.gm).search(mine))
        with self.assertRaises(UserError):
            req.with_user(self.gm).action_approve()

        req.with_user(self.supervisor).write({'new_multiplier': 2.75, 'reason': 'Route is 40 km'})
        with self.assertRaises(UserError):
            req.with_user(self.supervisor).write({'client_id': self.client.id})
        req.with_user(self.supervisor).action_submit()
        self.assertEqual((req.state, req.name), ('pending', name))
        self.assertFalse(req.return_reason)
        self.assertNotIn(req, Request.with_user(self.supervisor).search(mine))
        self.assertIn(req, Request.with_user(self.gm).search(mine))
        self.assertFalse(req.activity_ids.filtered(lambda a: a.user_id == self.supervisor))
        req.with_user(self.gm).action_approve()
        self.assertEqual(req.state, 'approved')

    def test_refuse_still_refuses(self):
        req = self._sent()
        self.env['ksw.client.multiplier.refuse.wizard'].with_user(self.gm).create({
            'request_id': req.id, 'reason': 'No'}).action_confirm()
        self.assertEqual(req.state, 'refused')

    def test_requester_cancels_a_sent_or_returned_request(self):
        req = self._sent()
        req.with_user(self.supervisor).action_cancel()
        self.assertEqual(req.state, 'cancel')
        req = self._sent()
        req.with_user(self.gm)._return('Fix it')
        req.with_user(self.supervisor).action_cancel()
        self.assertEqual(req.state, 'cancel')
        self.assertFalse(req.activity_ids)

    # MR/2026/0022 (Dec 2026): the GM refused, then wanted to approve. Review
    # Decision puts a refused request back on his desk; Approve stays the one
    # way a value enters the history.
    def _refused(self, **kw):
        req = self._sent(**kw)
        req.with_user(self.gm)._refuse('Site did not change')
        return req

    def test_gm_reviews_his_refusal_then_approves(self):
        Request = self.env['ksw.client.multiplier.request']
        mine = [('x_is_pending_my_action', '=', True)]
        req = self._refused()
        self.assertTrue(req.with_user(self.gm).can_review)
        self.assertNotIn(req, Request.with_user(self.gm).search(mine))
        action = req.with_user(self.gm).action_review_open()
        self.assertEqual(action['context']['default_mode'], 'review')
        before = set(req.message_ids.ids)
        self.env['ksw.client.multiplier.refuse.wizard'].with_user(self.gm).create({
            'request_id': req.id, 'mode': 'review',
            'reason': 'Checked the site: permits add 5 hours'}).action_confirm()
        self.assertEqual(req.state, 'pending')
        self.assertFalse(req.refuse_reason or req.approved_by_id or req.approved_on)
        self.assertIn(req, Request.with_user(self.gm).search(mine))
        self.assertTrue(req.activity_ids.filtered(lambda a: a.user_id == self.gm))
        logged = req.message_ids.filtered(lambda m: m.id not in before
                                          and 'Decision reviewed' in (m.body or ''))
        self.assertTrue(logged)
        self.assertIn('Site did not change', logged.body)
        self.assertIn('permits add 5 hours', logged.body)
        self.assertIn(self.supervisor.partner_id, logged.partner_ids)
        # Nothing entered the history until he approves.
        self.assertFalse(self.client.rate_ids.filtered(lambda r: r.request_id == req))
        req.with_user(self.gm).action_approve()
        self.assertEqual(req.state, 'approved')
        self.assertEqual(req.approved_by_id, self.gm)
        self.assertEqual(self.client.next_multiplier, 2.5)
        self.assertNotIn(req, Request.with_user(self.gm).search(mine))

    def test_only_the_gm_reviews(self):
        req = self._refused()
        self.assertFalse(req.with_user(self.supervisor).can_review)
        with self.assertRaises(UserError):
            req.with_user(self.supervisor)._reopen('mine')
        # Another GM does not even see it.
        with self.assertRaises(AccessError):
            req.with_user(self.other_gm)._reopen('mine')
        self.assertEqual(req.state, 'refused')
        pending = self._sent(new=3.0, days=9)
        self.assertFalse(pending.with_user(self.gm).can_review)
        with self.assertRaises(UserError):
            pending.with_user(self.gm)._reopen('undo')

    def test_review_is_checked_like_a_submission(self):
        req = self._refused(new=2.5, days=5)
        other = self._sent(new=2.75, days=6)
        with self.assertRaises(UserError):  # another request waits for the GM
            req.with_user(self.gm)._reopen('again')
        other.with_user(self.gm).action_approve()
        self.client.rate_ids.filtered(lambda r: r.request_id == other).write({
            'date_from': req.effective_date, 'multiplier': 2.5})
        with self.assertRaises(UserError):  # the client is already at that value
            req.with_user(self.gm)._reopen('again')
        self.assertEqual(req.state, 'refused')

    def test_super_admin_reopens_for_the_gm(self):
        admin = new_test_user(self.env, 'mr_sysadmin', groups='base.group_user,base.group_system')
        req = self._refused()
        self.assertTrue(req.with_user(admin).can_review)
        self.env['ksw.client.multiplier.refuse.wizard'].with_user(admin).create({
            'request_id': req.id, 'mode': 'review',
            'reason': 'GM asked by phone'}).action_confirm()
        self.assertEqual(req.state, 'pending')
        # It waits for the GM: the admin reopens, the GM decides.
        self.assertTrue(req.activity_ids.filtered(lambda a: a.user_id == self.gm))
        self.assertIn(req, self.env['ksw.client.multiplier.request'].with_user(self.gm).search(
            [('x_is_pending_my_action', '=', True)]))
        with self.assertRaises(UserError):
            req.with_user(admin).action_approve()
        req.with_user(self.gm).action_approve()
        self.assertEqual(req.state, 'approved')

    # MR/2026/0022 again (13 Dec 2026): approved after the review, and the GM
    # may need to take that back too. Review Decision on an approval first
    # takes its value out of the history, then waits for him as any request.
    def _approved(self, **kw):
        req = self._sent(**kw)
        req.with_user(self.gm).action_approve()
        return req

    def _review(self, req, user=None, reason='Checked the time again'):
        self.env['ksw.client.multiplier.refuse.wizard'].with_user(user or self.gm).create({
            'request_id': req.id, 'mode': 'review', 'reason': reason}).action_confirm()

    def test_gm_withdraws_his_approval_then_decides_again(self):
        Request = self.env['ksw.client.multiplier.request']
        resolve = self.env['ksw.client.multiplier']._multiplier_on
        req = self._approved(new=2.5, days=0)
        day = req.effective_date
        self.assertEqual(self.client.current_multiplier, 2.5)
        self.assertTrue(req.with_user(self.gm).can_review)
        self.assertFalse(req.with_user(self.supervisor).can_review)
        with self.assertRaises(UserError):
            req.with_user(self.supervisor)._reopen('mine')
        before = set(req.message_ids.ids) | set(self.client.message_ids.ids)
        with patch.object(type(req), '_after_withdraw', autospec=True) as hook:
            self._review(req)
        hook.assert_called_once_with(req, 2.5)
        # Out of the history: the client is back at 2.0 from that day.
        self.assertFalse(self.client.rate_ids.filtered(lambda r: r.date_from == day))
        self.assertEqual(resolve(['1203ZZ001'], day), {'1203ZZ001': 2.0})
        self.assertEqual(self.client.current_multiplier, 2.0)
        self.assertEqual(req.state, 'pending')
        self.assertEqual((req.old_multiplier, req.new_multiplier), (2.0, 2.5))
        self.assertFalse(req.approved_by_id or req.approved_on)
        self.assertIn(req, Request.with_user(self.gm).search(
            [('x_is_pending_my_action', '=', True)]))
        logged = req.message_ids.filtered(lambda m: m.id not in before
                                          and 'approval of' in (m.body or ''))
        self.assertTrue(logged)
        self.assertIn('Checked the time again', logged.body)
        self.assertIn(self.supervisor.partner_id, logged.partner_ids)
        self.assertTrue(self.client.message_ids.filtered(
            lambda m: m.id not in before and 'was withdrawn' in (m.body or '')))
        # He corrects the figure and approves: one line, his new value.
        req.with_user(self.gm).write({'new_multiplier': 2.25})
        req.with_user(self.gm).action_approve()
        self.assertEqual(self.client.rate_ids.filtered(lambda r: r.date_from == day).mapped(
            'multiplier'), [2.25])
        self.assertEqual(self.client.current_multiplier, 2.25)

    def test_withdrawn_approval_refused_stays_out(self):
        req = self._approved(new=2.5, days=0)
        self._review(req)
        req.with_user(self.gm)._refuse('Site did not change after all')
        self.assertEqual(req.state, 'refused')
        self.assertEqual(self.client.current_multiplier, 2.0)
        self.assertFalse(self.client.rate_ids.filtered(lambda r: r.request_id == req))

    def test_a_replaced_approval_hands_the_day_back_to_the_earlier_one(self):
        first = self._approved(new=2.5, days=3)
        second = self._approved(new=3.0, days=3)
        day = first.effective_date
        line = self.client.rate_ids.filtered(lambda r: r.date_from == day)
        self.assertEqual((line.multiplier, line.request_id), (3.0, second))
        # The earlier one is no longer in force: the later one is reviewed.
        self.assertFalse(first.with_user(self.gm).can_review)
        with self.assertRaises(UserError):
            first.with_user(self.gm)._reopen('undo')
        self._review(second)
        self.assertEqual((line.multiplier, line.request_id), (2.5, first))
        self.assertTrue(first.with_user(self.gm).can_review)

    def test_super_admin_withdraws_an_approval_for_the_gm(self):
        admin = new_test_user(self.env, 'mr_sysadmin2', groups='base.group_user,base.group_system')
        req = self._approved(new=2.5, days=0)
        self.assertTrue(req.with_user(admin).can_review)
        self._review(req, user=admin, reason='GM asked by phone')
        self.assertEqual(req.state, 'pending')
        self.assertEqual(self.client.current_multiplier, 2.0)
        with self.assertRaises(UserError):
            req.with_user(admin).action_approve()
