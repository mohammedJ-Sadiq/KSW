"""HR Desk KPIs and the report prompt (Dec 2026)."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_hr_desk import HrDeskCase


@tagged('post_install', '-at_install')
class TestHrKpis(HrDeskCase):

    def _solve(self, ticket, by):
        ticket.with_user(by)._do_resolve('<p>Done</p>')

    def test_first_time_and_on_time(self):
        t = self._raise(self.u_emp, self.cat_routed)
        self.assertEqual(t.user_id, self.u_team1)
        self._solve(t, self.u_team1)
        self.assertEqual((t.x_kpi_solved, t.x_first_time_pct, t.x_on_time_pct), (True, 100.0, 100.0))
        late = self._raise(self.u_emp, self.cat_routed)
        late.sudo()._step_write({'deadline': fields.Date.today() - timedelta(days=1)})
        self._solve(late, self.u_team1)
        self.assertEqual(late.x_on_time_pct, 0.0)
        (rate,), = self.Ticket._read_group([('id', 'in', (t | late).ids)], [], ['x_on_time_pct:avg'])
        self.assertEqual(round(rate), 50)

    def test_reassign_hand_over_and_reopen_are_counted(self):
        t = self._raise(self.u_emp, self.cat_plain)
        self._assign(t, self.u_coord, self.u_team1)
        self.assertEqual(t.x_reassign_count, 0)
        self._assign(t, self.u_coord, self.u_team2, reason='Holiday')
        self.assertEqual(t.x_reassign_count, 1)
        self.assertEqual(t.with_user(self.u_team2).action_open_hand_over()['res_model'],
                         'ksw.hr.ticket.handover.wizard')
        t.with_user(self.u_team2)._do_hand_over('colleague', 'Check it', user=self.u_colleague)
        self.assertEqual(t.x_handover_count, 1)
        t.with_user(self.u_colleague)._do_work_done('Checked')
        self._solve(t, self.u_team2)
        t.with_user(self.u_team2).action_reopen()
        self.assertEqual(t.x_reopen_count, 1)
        self._solve(t, self.u_team2)
        self.assertEqual(t.x_first_time_pct, 0.0)
        with self.assertRaises(UserError):
            t.with_user(self.u_emp).write({'x_handover_count': 0})

    def test_report_prompt(self):
        t = self._raise(self.u_emp, self.cat_routed)
        self._solve(t, self.u_team1)
        other = self._raise(self.u_emp, self.cat_plain)
        wizard = self.env['ksw.hr.ticket.report.wizard'].with_user(self.u_team1).create({
            'scope': 'solved', 'category_ids': [(6, 0, self.cat_routed.ids)], 'group_by': 'handler'})
        action = wizard.action_show()
        found = self.Ticket.with_user(self.u_team1).search(action['domain'])
        self.assertIn(t, found)
        self.assertNotIn(other, found)
        self.assertEqual(action['context']['group_by'], ['user_id'])

    def test_overview_kpis(self):
        t = self._raise(self.u_emp, self.cat_routed)
        self._solve(t, self.u_team1)
        data = self.env['ksw.hr.desk.dashboard'].with_user(self.u_team1).get_hr_desk_data()
        self.assertIn(t, self.Ticket.search(data['kpi']['domain']))
        self.assertIsNotNone(data['kpi']['on_time_pct'])
        row = next(r for r in data['handlers_kpi'] if r['name'] == self.u_team1.name)
        self.assertGreaterEqual(row['count'], 1)
        self.assertTrue(any(r['name'] == self.cat_routed.display_name for r in data['categories_kpi']))


@tagged('post_install', '-at_install')
class TestHrFormButtons(HrDeskCase):
    """A new request has a Submit button; the Assign dialog names who it goes to (Dec 2026)."""

    def test_new_request_has_submit_and_it_confirms(self):
        arch = self.env['ksw.hr.ticket'].get_view(view_type='form')['arch']
        self.assertIn('name="action_submit"', arch)
        t = self._raise(self.u_emp, self.cat_plain)
        action = t.with_user(self.u_emp).action_submit()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertIn(t.name, action['params']['message'])

    def test_assign_dialog_lists_the_team_to_choose_from(self):
        arch = self.env['ksw.hr.ticket.assign.wizard'].get_view(view_type='form')['arch']
        self.assertIn('name="user_id" widget="radio"', arch)
        self.assertEqual(self.env['ksw.hr.ticket.assign.wizard']._fields['user_id'].string, 'Assign To')
        t = self._raise(self.u_emp, self.cat_plain)
        wizard = self.env['ksw.hr.ticket.assign.wizard'].with_user(self.u_manager).new({'ticket_id': t.id})
        self.assertIn(self.u_team1, wizard.allowed_user_ids._origin)
        self.assertIn(self.u_manager, wizard.allowed_user_ids._origin, 'the HR Desk Manager is on the team too')
