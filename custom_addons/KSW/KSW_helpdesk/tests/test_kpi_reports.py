"""IT desk KPIs and the report prompt (Dec 2026)."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

AGENT = 'KSW_helpdesk.group_helpdesk_agent'


@tagged('post_install', '-at_install')
class TestItKpis(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        mk = lambda login, groups='base.group_user': new_test_user(  # noqa: E731
            env, login=login, groups=groups, email='%s@example.com' % login, password=login + '_pass_2026')
        cls.agent = mk('kpi_agent', 'base.group_user,' + AGENT)
        cls.agent2 = mk('kpi_agent2', 'base.group_user,' + AGENT)
        cls.u_req = mk('kpi_req')
        cls.dept = env['hr.department'].sudo().create({'name': 'Kpi Dept'})
        cls.emp = env['hr.employee'].sudo().create({'name': 'Kpi Requester', 'user_id': cls.u_req.id,
                                                    'department_id': cls.dept.id,
                                                    'work_email': 'kpi_req@example.com'})
        for u in (cls.agent, cls.agent2):
            env['hr.employee'].sudo().create({'name': u.name, 'user_id': u.id})
        cls.cat = env['helpdesk.ticket.category'].sudo().create({'name': 'Kpi Printer', 'ticket_type': 'incident'})
        env['helpdesk.sla.target'].sudo().search([]).write({'calendar_id': False})
        cls.Ticket = env['helpdesk.ticket']

    def _t(self, **vals):
        return self.Ticket.with_user(self.u_req).create(dict({
            'name': 'Kpi broke', 'description': '<p>x</p>', 'category_id': self.cat.id,
            'employee_id': self.emp.id}, **vals))

    def _age(self, ticket, hours):
        """Received ``hours`` ago (raw SQL after a flush, pitfall 407)."""
        self.env.flush_all()
        self.env.cr.execute("UPDATE helpdesk_ticket SET create_date = %s, x_sla_start = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(hours=hours),) * 2 + (ticket.id,))
        ticket.invalidate_recordset()

    def test_a_clean_ticket_is_solved_first_time(self):
        t = self._t()
        self.assertEqual(t.x_requester_department_id, self.dept)
        t.with_user(self.agent).action_take()
        self.assertEqual(t.x_reassign_count, 0, 'taking an unassigned ticket is not a reassignment')
        t.with_user(self.agent)._do_resolve('<p>Done</p>')
        self.assertTrue(t.x_kpi_solved)
        self.assertEqual((t.x_first_time_pct, t.x_on_time_pct), (100.0, 100.0))

    def test_reassign_reopen_and_hand_over_are_counted(self):
        t = self._t()
        t.with_user(self.agent).action_take()
        t.with_user(self.agent)._assign_to(self.agent2)
        self.assertEqual(t.x_reassign_count, 1)
        vendor = self.env['res.partner'].sudo().create({'name': 'Kpi Vendor'})
        self.assertEqual(t.with_user(self.agent2).action_open_hand_over()['res_model'],
                         'helpdesk.ticket.handover.wizard')
        t.with_user(self.agent2)._do_hand_over('vendor', 'Fix', vendor=vendor)
        self.assertEqual(t.x_handover_count, 1)
        t.with_user(self.agent2).action_take_back()
        t.with_user(self.agent2)._do_resolve('<p>Done</p>')
        t.with_user(self.u_req).message_post(body='Still broken', message_type='comment')
        self.assertEqual((t.state, t.x_reopen_count), ('progress', 1))
        t.with_user(self.agent2)._do_resolve('<p>Done now</p>')
        self.assertEqual(t.x_first_time_pct, 0.0)
        with self.assertRaises(UserError):
            t.with_user(self.u_req).write({'x_reopen_count': 0})

    def test_working_hours_leave_out_the_wait(self):
        t = self._t()
        self._age(t, 10)
        t.with_user(self.agent).action_take()
        t.with_user(self.agent)._do_ask('Which printer?')
        self.assertAlmostEqual(t.x_response_work_hours, 10.0, delta=0.1)
        self.env.flush_all()
        self.env.cr.execute("UPDATE helpdesk_ticket SET x_paused_since = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(hours=3), t.id))
        t.invalidate_recordset()
        t.with_user(self.u_req).message_post(body='Second floor', message_type='comment')
        t.with_user(self.agent)._do_resolve('<p>Done</p>')
        self.assertAlmostEqual(t.x_resolution_work_hours, 7.0, delta=0.1)

    def test_resolving_from_a_vendor_hold_is_judged_after_the_pause(self):
        """The last pause moves the due time: the ticket is not late for it."""
        t = self._t(impact='many', urgency='high')  # urgent: 4 h to resolve
        t.with_user(self.agent).action_take()
        vendor = self.env['res.partner'].sudo().create({'name': 'Kpi Vendor 2'})
        t.with_user(self.agent)._do_hand_over('vendor', 'Fix', vendor=vendor)
        self._age(t, 5)
        self.env.cr.execute("UPDATE helpdesk_ticket SET x_paused_since = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(hours=4.5), t.id))
        t.invalidate_recordset()
        t.with_user(self.agent)._do_resolve('<p>Vendor fixed it</p>')
        self.assertFalse(t.x_resolution_breached)
        self.assertEqual(t.x_on_time_pct, 100.0)

    def test_a_rate_averages_only_over_the_tickets_it_applies_to(self):
        on_time, late, still_open = self._t(), self._t(), self._t()
        for t in (on_time, late):
            t.with_user(self.agent).action_take()
            t.with_user(self.agent)._do_resolve('<p>Done</p>')
        late.sudo()._step_write({'x_resolution_breached': True})
        ids = (on_time | late | still_open).ids
        (rate,), = self.Ticket._read_group([('id', 'in', ids)], [], ['x_on_time_pct:avg'])
        self.assertEqual(round(rate), 50, 'the open ticket is neither on time nor late')
        (count, plain), = self.Ticket._read_group([('id', 'in', ids)], [], ['__count', 'x_reopen_count:sum'])
        self.assertEqual((count, plain), (3, 0))

    def test_report_prompt_turns_answers_into_the_list(self):
        solved, other = self._t(), self._t()
        solved.with_user(self.agent).action_take()
        solved.with_user(self.agent)._do_resolve('<p>Done</p>')
        wizard = self.env['helpdesk.ticket.report.wizard'].with_user(self.agent).create({
            'date_basis': 'solved', 'scope': 'solved', 'category_ids': [(6, 0, self.cat.ids)],
            'group_by': 'agent', 'group_by_2': 'month', 'layout': 'expanded'})
        action = wizard.action_show()
        self.assertEqual(action['context']['group_by'], ['user_id', 'close_date:month'])
        found = self.Ticket.with_user(self.agent).search(action['domain'])
        self.assertIn(solved, found)
        self.assertNotIn(other, found)
        self.assertIn('expanded', self.env['ir.ui.view'].browse(action['views'][0][0]).name)
        flat = wizard.copy({'layout': 'flat'}).action_show()
        self.assertEqual(flat['context']['group_by'], [])

    def test_overview_has_the_kpis_and_a_scorecard(self):
        t = self._t()
        t.with_user(self.agent).action_take()
        t.with_user(self.agent)._do_resolve('<p>Done</p>')
        data = self.env['helpdesk.dashboard'].with_user(self.agent).get_dashboard_data('month')
        self.assertIn(t, self.Ticket.search(data['first_time']['domain']))
        row = next(r for r in data['agents'] if r['name'] == self.agent.name)
        self.assertEqual((row['closed'], row['on_time'], row['first_time']), (1, 100, 100))
        for key in ('leaving', 'check_due', 'replace_due', 'repair_late'):
            self.assertIn(key, data['register'])


@tagged('post_install', '-at_install')
class TestAssetReport(TransactionCase):

    def test_asset_report_lists_what_was_asked(self):
        agent = new_test_user(self.env, login='ar_agent', groups='base.group_user,' + AGENT,
                              password='ar_agent_pass_2026')
        cat = self.env['it.asset.category'].sudo().create({'name': 'Ar Phones'})
        other_cat = self.env['it.asset.category'].sudo().create({'name': 'Ar Screens'})
        phone = self.env['it.asset'].sudo().create({'name': 'Ar Phone', 'category_id': cat.id})
        screen = self.env['it.asset'].sudo().create({'name': 'Ar Screen', 'category_id': other_cat.id})
        self.env['it.asset.maintenance'].sudo().create({'asset_id': phone.id, 'issue': 'Cracked', 'cost': 120})
        Wizard = self.env['it.asset.report.wizard'].with_user(agent)
        action = Wizard.create({'report': 'register', 'category_ids': [(6, 0, cat.ids)]}).action_show()
        self.assertEqual(self.env[action['res_model']].search(action['domain']), phone)
        self.assertEqual(action['context']['group_by'], ['category_id'])
        repairs = Wizard.create({'report': 'repairs', 'group_by': 'asset'}).action_show()
        self.assertEqual(repairs['res_model'], 'it.asset.maintenance')
        self.assertIn(phone.maintenance_ids, self.env['it.asset.maintenance'].search(repairs['domain']))
        self.assertNotIn(screen, self.env['it.asset'].search(action['domain']))
