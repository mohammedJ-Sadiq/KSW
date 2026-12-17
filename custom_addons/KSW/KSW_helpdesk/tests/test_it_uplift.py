"""IT uplift (Dec 2026): each rule, run as the real roles."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

AGENT = 'KSW_helpdesk.group_helpdesk_agent'
PENDING = [('x_is_pending_my_action', '=', True)]


@tagged('post_install', '-at_install')
class TestItUplift(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        mk = lambda login, groups='base.group_user': new_test_user(  # noqa: E731
            env, login=login, groups=groups, email='%s@example.com' % login, password=login + '_pass_2026')
        cls.agent = mk('it_agent', 'base.group_user,' + AGENT)
        cls.agent2 = mk('it_agent2', 'base.group_user,' + AGENT)
        cls.u_req = mk('it_req')
        cls.u_other = mk('it_other')
        cls.u_mgr = mk('it_mgr')
        cls.u_gm = mk('it_gm')
        cls.u_colleague = mk('it_colleague')
        Emp = env['hr.employee'].sudo()
        cls.e_gm = Emp.create({'name': 'It GM', 'user_id': cls.u_gm.id})
        cls.e_mgr = Emp.create({'name': 'It Manager', 'user_id': cls.u_mgr.id})
        cls.dept = env['hr.department'].sudo().create({'name': 'It Dept', 'manager_id': cls.e_mgr.id,
                                                        'x_gm_id': cls.e_gm.id})
        cls.e_req = Emp.create({'name': 'It Requester', 'user_id': cls.u_req.id, 'parent_id': cls.e_mgr.id,
                                'department_id': cls.dept.id, 'work_email': 'it_req@example.com'})
        cls.e_other = Emp.create({'name': 'It Other', 'user_id': cls.u_other.id, 'work_email': 'it_other@example.com'})
        for u in (cls.agent, cls.agent2, cls.u_colleague):
            Emp.create({'name': u.name, 'user_id': u.id})
        cls.vendor = env['res.partner'].sudo().create({'name': 'It Printer Vendor'})
        Cat = env['helpdesk.ticket.category'].sudo()
        cls.cat_incident = Cat.create({'name': 'It Printer', 'ticket_type': 'incident'})
        cls.cat_routed = Cat.create({'name': 'It Email', 'ticket_type': 'incident', 'default_user_id': cls.agent.id})
        cls.cat_laptop = Cat.create({'name': 'It Laptop', 'ticket_type': 'request', 'approval': 'manager',
                                     'ask_impact': False})
        cls.cat_gm = Cat.create({'name': 'It Server', 'ticket_type': 'request', 'approval': 'unit_gm'})
        cls.Ticket = env['helpdesk.ticket']
        # around the clock unless a test sets working hours
        env['helpdesk.sla.target'].sudo().search([]).write({'calendar_id': False})

    def _t(self, user=None, cat=None, **vals):
        user = user or self.u_req
        emp = vals.pop('employee', None) or self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        return self.Ticket.with_user(user).create(dict({
            'name': 'It broke', 'description': '<p>Details</p>', 'category_id': (cat or self.cat_incident).id,
            'employee_id': emp.id}, **vals))

    def _pending(self, user):
        return self.Ticket.with_user(user).search(PENDING)

    # ------------------------------------------------------------------ catalogue and priority
    def test_card_decides_the_type_and_audience_narrows(self):
        t = self._t(cat=self.cat_laptop)
        self.assertEqual(t.ticket_type, 'request')
        self.assertTrue(t.ticket_ref.startswith(self.env['ir.sequence'].search(
            [('code', '=', 'helpdesk.ticket.request')]).prefix[:3]))
        self.cat_incident.audience_department_ids = [(6, 0, self.env['hr.department'].sudo().create(
            {'name': 'It Elsewhere'}).ids)]
        cards = self.env['helpdesk.ticket.category'].with_user(self.u_req).search([('x_available', '=', True)])
        self.assertNotIn(self.cat_incident, cards)
        with self.assertRaises(UserError):
            self._t()

    def test_priority_from_impact_and_urgency(self):
        t = self._t(impact='many', urgency='high')
        self.assertEqual(t.priority, '3')
        self.assertEqual(self._t(impact='single', urgency='high').priority, '1')
        p = self._t(priority='3', impact='single', urgency='low')
        self.assertEqual(p.priority, '0', 'a requester does not pick the priority')
        with self.assertRaises(UserError):
            p.with_user(self.u_req).write({'priority': '3'})
        p.with_user(self.agent).write({'priority': '2'})
        self.assertEqual(p.priority, '2')

    # ------------------------------------------------------------------ approval and routing
    def test_manager_approves_before_it_acts(self):
        t = self._t(cat=self.cat_laptop)
        self.assertEqual((t.state, t.approver_id), ('approval', self.u_mgr))
        self.assertIn(t, self._pending(self.u_mgr))
        self.assertNotIn(t, self._pending(self.agent))
        with self.assertRaises(UserError):
            t.with_user(self.u_req).action_approve()
        t.with_user(self.u_mgr).action_approve()
        self.assertEqual(t.state, 'new')
        self.assertIn(t, self._pending(self.agent))

    def test_refused_is_closed_and_told(self):
        t = self._t(cat=self.cat_gm)
        self.assertEqual(t.approver_id, self.u_gm)
        self.env['helpdesk.ticket.note.wizard'].with_user(self.u_gm).create(
            {'ticket_id': t.id, 'mode': 'refuse', 'note': 'Not this year'}).action_confirm()
        self.assertEqual(t.state, 'refused')
        mails = self.env['mail.mail'].search([('model', '=', t._name), ('res_id', '=', t.id)])
        self.assertTrue(any('refused' in (m.subject or '') for m in mails))

    def test_the_approvers_own_ticket_needs_no_one(self):
        t = self._t(user=self.u_mgr, cat=self.cat_laptop, employee=self.e_mgr)
        self.assertNotEqual(t.state, 'approval')

    def test_card_routes_to_its_default_agent(self):
        t = self._t(cat=self.cat_routed)
        self.assertEqual((t.state, t.user_id), ('progress', self.agent))
        self.assertIn(t, self._pending(self.agent))
        self.assertNotIn(t, self._pending(self.agent2))

    # ------------------------------------------------------------------ service levels
    def test_first_response_and_the_paused_clock(self):
        t = self._t(cat=self.cat_routed, impact='team', urgency='high')
        self.assertTrue(t.x_response_due < t.x_due_date)
        self.assertFalse(t.x_first_response_date)
        t.with_user(self.agent).message_post(body='Looking at it now', message_type='comment',
                                             subtype_xmlid='mail.mt_comment')
        self.assertTrue(t.x_first_response_date)
        due_before = t.x_due_date
        t.with_user(self.agent)._do_ask('Which printer?')
        self.assertEqual(t.x_sla_status, 'paused')
        self.assertTrue(t.x_paused_since)
        t.flush_recordset()
        self.env.cr.execute("UPDATE helpdesk_ticket SET x_paused_since = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(hours=3), t.id))
        t.invalidate_recordset()
        t.with_user(self.u_req).message_post(body='The second floor one', message_type='comment')
        self.assertEqual(t.state, 'progress')
        self.assertAlmostEqual(t.x_paused_hours, 3.0, delta=0.1)
        self.assertGreater(t.x_due_date, due_before, 'waiting time does not count')

    def test_clock_waits_for_approval(self):
        t = self._t(cat=self.cat_laptop)
        self.assertFalse(t.x_sla_start or t.x_response_due or t.x_due_date or t.x_sla_status)
        received = self.env['mail.mail'].search([('model', '=', t._name), ('res_id', '=', t.id),
                                                 ('subject', 'ilike', 'received')])
        self.assertTrue(received)
        self.assertIn(self.u_mgr.name, received.body_html, 'the email says who approves it')
        self.assertNotIn('due by', received.body_html)
        self.Ticket._cron_check_service_levels()
        self.assertFalse(t.x_response_breached or t.x_resolution_breached)
        t.with_user(self.u_mgr).action_approve()
        self.assertEqual(t.x_sla_start, t.approved_date)
        self.assertTrue(t.x_response_due and t.x_due_date)

    def test_due_counts_the_working_hours(self):
        from datetime import datetime
        SLA = self.env['helpdesk.sla.target'].sudo()
        cal = self.env['resource.calendar'].sudo().create({
            'name': 'It Desk Hours', 'tz': 'UTC', 'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': str(d), 'dayofweek': str(d), 'hour_from': 8, 'hour_to': 16})
                for d in (6, 0, 1, 2, 3)]})
        thursday = datetime(2026, 12, 17, 15, 0)
        self.assertEqual(SLA._ksw_plan(thursday, 2, cal), datetime(2026, 12, 20, 9, 0), 'Friday and Saturday skipped')
        self.assertEqual(SLA._ksw_hours_between(thursday, datetime(2026, 12, 20, 10, 0), cal), 3.0)
        self.env['resource.calendar.leaves'].sudo().create({
            'name': 'It Holiday', 'calendar_id': cal.id, 'resource_id': False,
            'date_from': datetime(2026, 12, 20, 0, 0), 'date_to': datetime(2026, 12, 20, 23, 59)})
        self.assertEqual(SLA._ksw_plan(thursday, 2, cal), datetime(2026, 12, 21, 9, 0), 'a public holiday skipped')
        self.assertEqual(SLA._ksw_plan(thursday, 2, SLA.env['resource.calendar']), datetime(2026, 12, 17, 17, 0))
        SLA.search([]).write({'calendar_id': cal.id})
        t = self._t(cat=self.cat_routed, impact='team', urgency='high')
        response, resolution, calendar = SLA._targets(t.ticket_type, t.priority)
        self.assertEqual(calendar, cal)
        self.assertEqual(t.x_response_due, SLA._ksw_plan(t.x_sla_start, response, cal))
        self.assertEqual(t.x_due_date, SLA._ksw_plan(t.x_sla_start, resolution, cal))

    def test_new_levels_get_the_usual_schedule(self):
        SLA = self.env['helpdesk.sla.target'].sudo()
        usual = SLA._ksw_default_calendar()
        if not usual:
            self.skipTest('no employee works a schedule with hours in this database')
        self.assertTrue(usual.attendance_ids)
        SLA._ksw_seed_calendar()
        self.assertEqual(SLA.search([]).calendar_id, usual)

    def test_breach_is_stamped_once_and_resolved_closes_after_five_days(self):
        t = self._t(cat=self.cat_routed)
        t.flush_recordset()
        self.env.cr.execute("UPDATE helpdesk_ticket SET x_due_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(hours=1), t.id))
        t.invalidate_recordset()
        before = t.message_ids.ids
        self.Ticket._cron_check_service_levels()
        self.assertTrue(t.x_resolution_breached)
        told = t.message_ids.filtered(lambda m: m.id not in before)
        self.assertIn(self.agent.partner_id, told.partner_ids)
        self.Ticket._cron_check_service_levels()
        self.assertEqual(len(t.message_ids.filtered(lambda m: m.id not in before)), len(told), 'told once')
        t.with_user(self.agent)._do_resolve('<p>Fixed</p>')
        self.assertEqual(t.x_sla_status, 'breached', 'a breach stays')
        t.flush_recordset()
        self.env.cr.execute("UPDATE helpdesk_ticket SET close_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=6), t.id))
        t.invalidate_recordset()
        self.Ticket._cron_check_service_levels()
        self.assertEqual(t.state, 'closed')

    def test_reply_on_resolved_reopens(self):
        t = self._t(cat=self.cat_routed)
        t.with_user(self.agent)._do_resolve('<p>Restarted the spooler</p>')
        mails = self.env['mail.mail'].search([('model', '=', t._name), ('res_id', '=', t.id)])
        self.assertTrue(any('resolved' in (m.subject or '') for m in mails))
        t.with_user(self.u_req).message_post(body='Still not printing', message_type='comment')
        self.assertEqual(t.state, 'progress')
        self.assertFalse(t.close_date)

    # ------------------------------------------------------------------ Hand Over
    def test_vendor_pauses_and_colleague_sees_only_their_ticket(self):
        t = self._t(cat=self.cat_routed)
        other = self._t(user=self.u_other, cat=self.cat_incident)
        self.env['helpdesk.ticket.handover.wizard'].with_user(self.agent).create({
            'ticket_id': t.id, 'mode': 'vendor', 'vendor_id': self.vendor.id, 'reference': 'V-77',
            'expected_date': fields.Date.today() + timedelta(days=2), 'note': 'Replace the fuser'}).action_hand_over()
        self.assertEqual((t.state, t.x_hold_reason, t.x_sla_status), ('hold', 'vendor', 'paused'))
        self.assertNotIn(t, self._pending(self.agent), 'not before the date the vendor gave')
        t.with_user(self.agent).action_take_back()
        self.env['helpdesk.ticket.handover.wizard'].with_user(self.agent).create({
            'ticket_id': t.id, 'mode': 'colleague', 'user_id': self.u_colleague.id,
            'note': 'Move the printer to the new office'}).action_hand_over()
        self.assertTrue(self.Ticket.with_user(self.u_colleague).search([('id', '=', t.id)]))
        self.assertFalse(self.Ticket.with_user(self.u_colleague).search([('id', '=', other.id)]))
        self.assertIn(t, self._pending(self.u_colleague))
        with self.assertRaises(UserError):
            t.with_user(self.u_colleague)._do_resolve('<p>x</p>')
        self.env['helpdesk.ticket.note.wizard'].with_user(self.u_colleague).create(
            {'ticket_id': t.id, 'mode': 'work_done', 'note': 'Moved'}).action_confirm()
        self.assertEqual(t.state, 'progress')
        self.assertIn(t, self._pending(self.agent))

    # ------------------------------------------------------------------ known issues and solutions
    def test_known_issue_me_too_and_one_resolution_for_all(self):
        parent = self._t(cat=self.cat_routed)
        self.env['helpdesk.ticket.note.wizard'].with_user(self.agent).create(
            {'ticket_id': parent.id, 'mode': 'known_issue', 'note': 'Email down for everyone'}).action_confirm()
        self.assertEqual(self.cat_routed.with_user(self.u_other).x_known_issue_text, 'Email down for everyone')
        draft = self.Ticket.with_user(self.u_other).new({'category_id': self.cat_routed.id})
        self.assertTrue(draft.x_has_known_issues)
        child = self.Ticket.with_user(self.u_other).create({
            'category_id': self.cat_routed.id, 'employee_id': self.e_other.id, 'parent_id': parent.id})
        self.assertEqual((child.state, child.x_hold_reason, child.user_id), ('hold', 'known_issue', self.agent))
        self.assertEqual(parent.x_child_count, 1)
        parent.with_user(self.agent)._do_resolve('<p>The mail server is back</p>')
        self.assertEqual(child.state, 'resolved')
        mails = self.env['mail.mail'].search([('model', '=', child._name), ('res_id', '=', child.id)])
        self.assertTrue(any('resolved' in (m.subject or '') for m in mails))
        with self.assertRaises(UserError):
            self.Ticket.with_user(self.u_other).create({
                'category_id': self.cat_routed.id, 'employee_id': self.e_other.id, 'parent_id': parent.id})

    def test_reusable_solution_shows_on_new_tickets(self):
        t = self._t(cat=self.cat_routed)
        self.env['helpdesk.ticket.resolve.wizard'].with_user(self.agent).create({
            'ticket_id': t.id, 'notes': '<p>File, Account, Repair</p>', 'solution': True,
            'solution_title': 'Outlook keeps asking for the password'}).action_resolve()
        draft = self.Ticket.with_user(self.u_other).new({'category_id': self.cat_routed.id})
        self.assertIn('Outlook keeps asking for the password', str(draft.x_solutions_html))
        with self.assertRaises(UserError):
            t.with_user(self.u_req).write({'x_is_solution': False})

    # ------------------------------------------------------------------ assets
    def test_repeated_faults_on_an_asset(self):
        cat = self.env['it.asset.category'].sudo().search([], limit=1) or \
            self.env['it.asset.category'].sudo().create({'name': 'It Laptops'})
        asset = self.env['it.asset'].sudo().create({'name': 'It Laptop 1', 'category_id': cat.id})
        for _i in range(3):
            self._t(user=self.agent, cat=self.cat_incident, asset_id=asset.id, employee=self.e_req)
        self.assertTrue(asset.x_repeat_faults)
        self.assertIn(asset, self.env['it.asset'].search([('x_repeat_faults', '=', True)]))
        self.assertEqual(asset.x_ticket_count, 3)

    # ------------------------------------------------------------------ guards
    def test_workflow_fields_move_only_through_the_buttons(self):
        t = self._t()
        for vals in ({'state': 'resolved'}, {'user_id': self.agent.id}, {'x_resolution_breached': False}):
            with self.assertRaises(UserError):
                t.with_user(self.u_req).write(vals)
        with self.assertRaises(UserError):
            t.with_user(self.agent).write({'employee_id': self.e_other.id})
        with self.assertRaises(UserError):
            t.with_user(self.u_other).sudo(False)._do_cancel('not mine')
        with self.assertRaises(ValidationError):
            self.Ticket.with_user(self.u_req).create({'name': 'x', 'category_id': self.cat_incident.id,
                                                      'employee_id': self.e_req.id})
        self.env['helpdesk.ticket.note.wizard'].with_user(self.u_req).create(
            {'ticket_id': t.id, 'mode': 'cancel', 'note': 'Solved it myself'}).action_confirm()
        self.assertEqual(t.state, 'cancelled')

    def test_manager_raises_for_the_team_not_for_others(self):
        t = self._t(user=self.u_mgr, employee=self.e_req)
        self.assertEqual(t.channel, 'team')
        with self.assertRaises(UserError):
            self._t(user=self.u_mgr, employee=self.e_other)


@tagged('post_install', '-at_install')
class TestItTicketFromTheForm(TransactionCase):
    """Raise a ticket through the form, as the browser does: it sends every
    field it shows, the invisible workflow ones included."""

    def test_requester_saves_a_new_ticket_in_the_form(self):
        from odoo.tests import Form
        user = new_test_user(self.env, login='it_form_req', password='it_form_req_2026', groups='base.group_user')
        self.env['hr.employee'].sudo().create({'name': 'It Form Requester', 'user_id': user.id})
        cat = self.env['helpdesk.ticket.category'].sudo().create({'name': 'It Form Card', 'ticket_type': 'incident'})
        form = Form(self.env['helpdesk.ticket'].with_user(user).with_context(default_category_id=cat.id))
        form.name = 'Screen flickers'
        form.description = '<p>Since this morning</p>'
        ticket = form.save()
        self.assertEqual(ticket.state, 'new')
        self.assertTrue(ticket.ticket_ref.startswith('INC'))


@tagged('post_install', '-at_install')
class TestItFormButtons(TransactionCase):
    """A new ticket has a Submit button; the Assign dialog names who it goes to (Dec 2026)."""

    def test_new_ticket_has_submit_and_assign_lists_the_team(self):
        self.assertIn('name="action_submit"', self.env['helpdesk.ticket'].get_view(view_type='form')['arch'])
        arch = self.env['helpdesk.ticket.assign.wizard'].get_view(view_type='form')['arch']
        self.assertIn('name="user_id" widget="radio"', arch)
        agent = new_test_user(self.env, login='itfb_agent', groups='base.group_user,' + AGENT,
                              password='itfb_agent_pass_2026')
        requester = new_test_user(self.env, login='itfb_req', groups='base.group_user', password='itfb_req_pass_2026')
        emp = self.env['hr.employee'].sudo().create({'name': 'Itfb Requester', 'user_id': requester.id})
        t = self.env['helpdesk.ticket'].with_user(requester).create({
            'name': 'Broken', 'description': '<p>x</p>', 'employee_id': emp.id,
            'category_id': self.env.ref('KSW_helpdesk.ticket_category_printer').id})
        action = t.with_user(requester).action_submit()
        self.assertIn(t.ticket_ref, action['params']['message'])
        wizard = self.env['helpdesk.ticket.assign.wizard'].with_user(agent).new({'ticket_id': t.id})
        self.assertIn(agent, wizard.allowed_user_ids._origin)
