"""Helpdesk queue on Home, one closing route, due time (rewritten for the IT uplift: fixed workflow)."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

PENDING = [('x_is_pending_my_action', '=', True)]


@tagged('post_install', '-at_install')
class TestTicketQueue(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, *groups):
            user = Users.create({'name': login, 'login': login, 'email': login + '@hd.test',
                                 'group_ids': [(6, 0, [cls.env.ref(g).id for g in ('base.group_user',) + groups])]})
            cls.env['hr.employee'].create({'name': login, 'user_id': user.id})
            return user
        cls.agent = _user('hd_agent', 'KSW_helpdesk.group_helpdesk_agent')
        cls.agent2 = _user('hd_agent2', 'KSW_helpdesk.group_helpdesk_agent')
        cls.requester = _user('hd_req', 'KSW_helpdesk.group_helpdesk_user')

    def _ticket(self, **vals):
        category = self.env['helpdesk.ticket.category'].search([('ticket_type', '=', 'incident')], limit=1)
        return self.env['helpdesk.ticket'].with_user(self.requester).create(dict({
            'name': 'Printer jams', 'category_id': category.id,
            'description': '<p>Double-sided jams</p>', 'employee_id': self.requester.employee_id.id}, **vals))

    def test_new_ticket_waits_on_every_agent_then_on_its_assignee(self):
        Ticket = self.env['helpdesk.ticket']
        ticket = self._ticket()
        self.assertIn(ticket, Ticket.with_user(self.agent).search(PENDING), 'unassigned: every agent')
        self.assertIn(ticket, Ticket.with_user(self.agent2).search(PENDING))
        self.assertNotIn(ticket, Ticket.with_user(self.requester).search(PENDING))
        ticket.with_user(self.agent).action_assign_to_me()
        self.assertIn(ticket, Ticket.with_user(self.agent).search(PENDING))
        self.assertNotIn(ticket, Ticket.with_user(self.agent2).search(PENDING), 'taken by another agent')

    def test_on_hold_for_the_requester_waits_on_the_requester_until_he_replies(self):
        Ticket = self.env['helpdesk.ticket']
        ticket = self._ticket()
        ticket.with_user(self.agent).action_take()
        ticket.with_user(self.agent)._do_ask('Which floor is the printer on?')
        self.assertEqual((ticket.state, ticket.x_hold_reason), ('hold', 'requester'))
        self.assertIn(ticket, Ticket.with_user(self.requester).search(PENDING))
        self.assertNotIn(ticket, Ticket.with_user(self.agent).search(PENDING))
        ticket.with_user(self.requester).message_post(body='It is the 3rd floor printer', message_type='comment')
        self.assertEqual(ticket.state, 'progress', 'the reply sends it back to IT')
        self.assertFalse(ticket.x_hold_reason)
        self.assertNotIn(ticket, Ticket.with_user(self.requester).search(PENDING))
        self.assertIn(ticket, Ticket.with_user(self.agent).search(PENDING))

    def test_every_route_into_closed_needs_resolution_notes(self):
        ticket = self._ticket()
        ticket.with_user(self.agent).action_take()
        with self.assertRaises(UserError):
            ticket.with_user(self.agent).write({'state': 'resolved'})  # no route but the Resolve dialog
        with self.assertRaises(UserError):
            ticket.with_user(self.agent)._do_resolve('<p></p>')
        ticket.with_user(self.agent)._do_resolve('<p>Cleared the feed roller</p>')
        self.assertEqual(ticket.state, 'resolved')
        self.assertTrue(ticket.close_date)
        self.assertNotIn(ticket, self.env['helpdesk.ticket'].with_user(self.agent).search(PENDING))

    def test_due_time_comes_from_priority_unless_a_deadline_is_typed(self):
        high = self._ticket(impact='many', urgency='high')
        low = self._ticket(impact='single', urgency='low')
        self.assertEqual((high.priority, low.priority), ('3', '0'))
        self.assertTrue(high.x_due_date < low.x_due_date)
        day = fields.Date.today() + timedelta(days=30)
        low.with_user(self.agent).write({'deadline': day})
        self.assertEqual(low.x_due_date.date(), day)
        old = self._ticket(impact='many', urgency='high')
        old.flush_recordset()
        self.env.cr.execute("UPDATE helpdesk_ticket SET x_due_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=1), old.id))
        old.invalidate_recordset()
        self.assertTrue(old.is_overdue)
        self.assertIn(old, self.env['helpdesk.ticket'].search([('is_overdue', '=', True)]))
