"""HR Desk: each rule of the design review (16 Dec 2026), run as the real roles."""
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

TEAM = 'KSW_hr_helpdesk.group_hr_desk_team'
MANAGER = 'KSW_hr_helpdesk.group_hr_desk_manager'


class HrDeskCase(TransactionCase):
    """The HR Desk fixture, shared by the test classes of this module."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        mk = lambda login, groups='base.group_user': new_test_user(  # noqa: E731
            env, login=login, groups=groups, email='%s@example.com' % login, password=login + '_pass_2026')
        cls.u_emp = mk('hrd_emp')
        cls.u_colleague = mk('hrd_colleague')
        cls.u_sup = mk('hrd_sup')
        cls.u_assistant = mk('hrd_assistant', 'base.group_user,KSW_base_security.group_manager_assistant')
        cls.u_team1 = mk('hrd_team1', 'base.group_user,' + TEAM)
        cls.u_team2 = mk('hrd_team2', 'base.group_user,' + TEAM)
        cls.u_coord = mk('hrd_coord', 'base.group_user,' + TEAM)
        cls.u_manager = mk('hrd_manager', 'base.group_user,' + MANAGER)
        cls.u_assistant.sudo().x_assisted_manager_ids = [(6, 0, cls.u_sup.ids)]
        Emp = env['hr.employee'].sudo()
        cls.e_sup = Emp.create({'name': 'Hrd Supervisor', 'user_id': cls.u_sup.id})
        cls.e_emp = Emp.create({'name': 'Hrd Employee', 'user_id': cls.u_emp.id, 'parent_id': cls.e_sup.id,
                                'work_email': 'hrd_emp@example.com'})
        cls.e_driver = Emp.create({'name': 'Hrd Driver', 'parent_id': cls.e_sup.id, 'mobile_phone': '0500000001'})
        cls.e_colleague = Emp.create({'name': 'Hrd Colleague', 'user_id': cls.u_colleague.id})
        for u in (cls.u_team1, cls.u_team2, cls.u_coord, cls.u_manager, cls.u_assistant):
            Emp.create({'name': u.name, 'user_id': u.id})
        cls.desk = env['ksw.hr.desk']._get_desk()
        cls.desk.sudo().coordinator_ids = [(6, 0, cls.u_coord.ids)]
        Cat = env['ksw.hr.desk.category'].sudo()
        cls.cat_plain = Cat.create({'name': 'Hrd Question', 'group': 'questions', 'target_days': 2})
        cls.cat_routed = Cat.create({'name': 'Hrd Bank Change', 'group': 'personal',
                                     'default_user_id': cls.u_team1.id})
        cls.cat_conf = Cat.create({'name': 'Hrd Complaint', 'group': 'complaints', 'confidential': True})
        cls.cat_letter = Cat.create({'name': 'Hrd Salary Certificate', 'group': 'letters', 'letter_type': 'salary',
                                     'details_required': False, 'default_user_id': cls.u_team1.id})
        cls.Ticket = env['ksw.hr.ticket']

    def _raise(self, user, category, employee=None, **vals):
        vals = dict({'category_id': category.id, 'employee_id': (employee or self.e_emp).id,
                     'description': 'Please help'}, **vals)
        return self.Ticket.with_user(user).create(vals)

    def _assign(self, ticket, by, to, reason=None):
        wizard = self.env['ksw.hr.ticket.assign.wizard'].with_user(by).create(
            {'ticket_id': ticket.id, 'user_id': to.id, 'reason': reason})
        wizard.action_assign()

    def _pending(self, user):
        return self.Ticket.with_user(user).search([('x_is_pending_my_action', '=', True)])


@tagged('post_install', '-at_install')
class TestHrDesk(HrDeskCase):

    # ------------------------------------------------------------------ who may raise
    def test_employee_raises_for_self_not_for_a_colleague(self):
        ticket = self._raise(self.u_emp, self.cat_plain)
        self.assertEqual(ticket.channel, 'self')
        self.assertTrue(ticket.name.startswith('HRD/'))
        with self.assertRaises(UserError):
            self._raise(self.u_emp, self.cat_plain, self.e_colleague)

    def test_supervisor_and_assistant_raise_for_the_team(self):
        by_sup = self._raise(self.u_sup, self.cat_plain, self.e_driver)
        self.assertEqual(by_sup.channel, 'team')
        by_assistant = self._raise(self.u_assistant, self.cat_plain, self.e_driver)
        self.assertEqual(by_assistant.raised_by_id, self.u_assistant)
        with self.assertRaises(UserError):
            self._raise(self.u_assistant, self.cat_plain, self.e_colleague)

    def test_details_required_except_for_letters(self):
        with self.assertRaises(ValidationError):
            self._raise(self.u_emp, self.cat_plain, description='')
        letter = self._raise(self.u_emp, self.cat_letter, description=False)
        self.assertTrue(letter.addressed_to)

    # ------------------------------------------------------------------ routing
    def test_category_routes_to_its_default_handler(self):
        ticket = self._raise(self.u_emp, self.cat_routed)
        self.assertEqual((ticket.state, ticket.user_id), ('progress', self.u_team1))
        self.assertIn(ticket, self._pending(self.u_team1))

    def test_no_default_handler_waits_for_the_coordinators(self):
        ticket = self._raise(self.u_emp, self.cat_plain)
        self.assertEqual(ticket.state, 'new')
        self.assertFalse(ticket.user_id)
        told = ticket.message_ids.mapped('partner_ids')
        self.assertIn(self.u_coord.partner_id, told)
        self.assertIn(self.u_manager.partner_id, told)
        self.assertIn(ticket, self._pending(self.u_coord))
        self.assertNotIn(ticket, self._pending(self.u_team2))

    def test_default_handler_never_gets_a_request_about_themselves(self):
        own = self.e_emp.search([('user_id', '=', self.u_team1.id)])
        ticket = self._raise(self.u_team1, self.cat_routed, own)
        self.assertEqual(ticket.state, 'new')

    # ------------------------------------------------------------------ visibility
    def test_hr_requests_are_private_to_the_employee(self):
        ticket = self._raise(self.u_emp, self.cat_plain)
        self.assertTrue(self.Ticket.with_user(self.u_emp).search([('id', '=', ticket.id)]))
        self.assertFalse(self.Ticket.with_user(self.u_sup).search([('id', '=', ticket.id)]),
                         'a line manager never sees an HR request the employee raised')
        self.assertFalse(self.Ticket.with_user(self.u_colleague).search([('id', '=', ticket.id)]))
        self.assertTrue(self.Ticket.with_user(self.u_team2).search([('id', '=', ticket.id)]))

    def test_confidential_is_manager_and_handler_only(self):
        ticket = self._raise(self.u_emp, self.cat_conf)
        for user in (self.u_team1, self.u_coord, self.u_sup):
            self.assertFalse(self.Ticket.with_user(user).search([('id', '=', ticket.id)]), user.login)
        self.assertTrue(self.Ticket.with_user(self.u_manager).search([('id', '=', ticket.id)]))
        self.assertIn(ticket, self._pending(self.u_manager))
        self.assertNotIn(ticket, self._pending(self.u_coord))
        told = ticket.message_ids.mapped('partner_ids')
        self.assertNotIn(self.u_coord.partner_id, told, 'coordinators are not told about a confidential request')
        self._assign(ticket, self.u_manager, self.u_team1)
        self.assertTrue(self.Ticket.with_user(self.u_team1).search([('id', '=', ticket.id)]))
        self.assertFalse(self.Ticket.with_user(self.u_team2).search([('id', '=', ticket.id)]))

    # ------------------------------------------------------------------ assignment
    def test_only_coordinators_assign(self):
        ticket = self._raise(self.u_emp, self.cat_plain)
        with self.assertRaises(UserError):
            ticket.with_user(self.u_team2).action_open_assign()
        with self.assertRaises(UserError):
            self._assign(ticket, self.u_team2, self.u_team2)
        self._assign(ticket, self.u_coord, self.u_team2)
        self.assertEqual((ticket.state, ticket.user_id), ('progress', self.u_team2))
        self.assertIn(ticket, self._pending(self.u_team2))
        self.assertNotIn(ticket, self._pending(self.u_coord))

    def test_reassign_needs_a_reason_and_tells_the_previous_handler(self):
        ticket = self._raise(self.u_emp, self.cat_routed)
        with self.assertRaises(UserError):
            self._assign(ticket, self.u_coord, self.u_team2)
        before = ticket.message_ids.ids
        self._assign(ticket, self.u_coord, self.u_team2, reason='Team 1 is on leave')
        new = ticket.message_ids.filtered(lambda m: m.id not in before)
        self.assertIn(self.u_team1.partner_id, new.mapped('partner_ids'))
        self.assertIn(self.u_team2.partner_id, new.mapped('partner_ids'))

    def test_taking_an_unassigned_request(self):
        ticket = self._raise(self.u_emp, self.cat_plain)
        ticket.with_user(self.u_team2).action_take()
        self.assertEqual(ticket.user_id, self.u_team2)
        conf = self._raise(self.u_emp, self.cat_conf)
        with self.assertRaises(UserError):
            conf.with_user(self.u_manager).with_user(self.u_team2).sudo(False).action_take()

    def test_nobody_handles_or_assigns_a_request_about_themselves(self):
        own_coord = self.e_emp.search([('user_id', '=', self.u_coord.id)])
        ticket = self._raise(self.u_coord, self.cat_plain, own_coord)
        self.assertFalse(ticket.with_user(self.u_coord).x_can_assign)
        self.assertFalse(ticket.with_user(self.u_coord).x_can_take)
        self.assertNotIn(ticket, self._pending(self.u_coord))
        with self.assertRaises(UserError):
            self._assign(ticket, self.u_manager, self.u_coord)

    # ------------------------------------------------------------------ the steps
    def test_workflow_fields_move_only_through_the_buttons(self):
        ticket = self._raise(self.u_emp, self.cat_routed)
        with self.assertRaises(UserError):
            ticket.with_user(self.u_emp).write({'state': 'resolved'})
        with self.assertRaises(UserError):
            ticket.with_user(self.u_team1).write({'user_id': self.u_team2.id})
        with self.assertRaises(UserError):
            ticket.with_user(self.u_emp).write({'response': '<p>done</p>'})
        with self.assertRaises(UserError):
            ticket.with_user(self.u_emp).write({'employee_id': self.e_colleague.id})
        with self.assertRaises(UserError):
            ticket.with_user(self.u_team2).write({'priority': 'urgent'})
        with self.assertRaises(UserError):
            self.Ticket.with_user(self.u_emp).create({
                'category_id': self.cat_plain.id, 'employee_id': self.e_emp.id,
                'description': 'x', 'state': 'resolved'})
        ticket.with_user(self.u_team1).write({'response': '<p>draft</p>'})
        ticket.with_user(self.u_coord).write({'priority': 'urgent'})

    def test_resolve_needs_a_response_and_mails_the_employee(self):
        ticket = self._raise(self.u_emp, self.cat_routed)
        with self.assertRaises(UserError):
            ticket.with_user(self.u_team1)._do_resolve('<p></p>')
        with self.assertRaises(UserError):
            ticket.with_user(self.u_team2)._do_resolve('<p>Changed</p>')
        ticket.with_user(self.u_team1)._do_resolve('<p>Your new IBAN is in the system.</p>')
        self.assertEqual((ticket.state, ticket.resolved_by_id), ('resolved', self.u_team1))
        mails = self.env['mail.mail'].search([('model', '=', ticket._name), ('res_id', '=', ticket.id)])
        to_employee = mails.filtered(lambda m: 'hrd_emp@example.com' in (m.email_to or '')
                                     or self.u_emp.partner_id in m.recipient_ids)
        self.assertEqual(len(to_employee), 2, 'the employee gets two emails here: received and resolved: %s'
                         % to_employee.mapped('subject'))
        self.assertFalse(self._pending(self.u_team1).filtered(lambda t: t == ticket))
        with self.assertRaises(UserError):
            ticket.with_user(self.u_team2).write({'satisfaction': 'great'})
        ticket.with_user(self.u_emp).write({'satisfaction': 'great'})

    def test_salary_certificate_is_issued_on_resolve(self):
        self.e_emp.sudo().current_version_id.write({'wage': 5000.0, 'hra': 1250.0,
                                                     'contract_date_start': date(2022, 3, 1)})
        ticket = self._raise(self.u_emp, self.cat_letter, addressed_to='Al Rajhi Bank')
        data = ticket.with_user(self.u_team1)._ksw_certificate_data()
        self.assertEqual(data['total'], 6250.0)
        self.assertEqual(data['joined_txt'], '01/03/2022')
        wizard = self.env['ksw.hr.ticket.resolve.wizard'].with_user(self.u_team1).create({'ticket_id': ticket.id})
        self.assertIn('Al Rajhi Bank', wizard.preview_html)
        wizard.action_resolve()
        self.assertTrue(ticket.letter_attachment_id)
        mail = self.env['mail.mail'].search([('model', '=', ticket._name), ('res_id', '=', ticket.id)],
                                            order='id desc', limit=1)
        self.assertIn(ticket.letter_attachment_id.name, mail.attachment_ids.mapped('name'))

    def test_question_waits_for_the_employee_and_the_reply_sends_it_back(self):
        ticket = self._raise(self.u_emp, self.cat_routed)
        ticket.with_user(self.u_team1)._do_ask('Attach the IBAN certificate, please.')
        self.assertEqual(ticket.state, 'waiting')
        self.assertIn(ticket, self._pending(self.u_emp))
        self.assertNotIn(ticket, self._pending(self.u_team1))
        ticket.with_user(self.u_emp).message_post(body='Attached.', message_type='comment',
                                                  subtype_xmlid='mail.mt_comment')
        self.assertEqual(ticket.state, 'progress')
        self.assertIn(ticket, self._pending(self.u_team1))

    def test_employee_without_login(self):
        by_sup = self._raise(self.u_sup, self.cat_routed, self.e_driver)
        self.assertEqual(by_sup.x_reply_user_id, self.u_sup, 'the manager who raised it answers HR')
        walk_in = self._raise(self.u_team2, self.cat_routed, self.e_driver, channel='walk_in')
        self.assertEqual(walk_in.channel, 'walk_in')
        self.assertFalse(walk_in.x_reply_user_id)
        walk_in.with_user(self.u_team1)._do_ask('Which bank?')
        self.assertIn(walk_in, self._pending(self.u_team1), 'HR calls: the wait stays with the handler')
        self.assertIn('0500000001', walk_in.with_user(self.u_team1).x_next_text)
        walk_in.with_user(self.u_team1).action_answer_received()
        self.assertEqual(walk_in.state, 'progress')

    def test_withdraw_by_the_employee(self):
        ticket = self._raise(self.u_emp, self.cat_routed)
        with self.assertRaises(UserError):
            ticket.with_user(self.u_colleague).sudo(False)._do_withdraw('no')
        self.env['ksw.hr.ticket.withdraw.wizard'].with_user(self.u_emp).create(
            {'ticket_id': ticket.id, 'reason': 'Solved it myself'}).action_withdraw()
        self.assertEqual(ticket.state, 'withdrawn')
        self.assertFalse(self._pending(self.u_team1).filtered(lambda t: t == ticket))

    def test_reopen(self):
        ticket = self._raise(self.u_emp, self.cat_routed)
        ticket.with_user(self.u_team1)._do_resolve('<p>Done</p>')
        with self.assertRaises(UserError):
            ticket.with_user(self.u_emp).action_reopen()
        ticket.with_user(self.u_coord).action_reopen()
        self.assertEqual(ticket.state, 'progress')
        self.assertFalse(ticket.resolved_date)

    # ------------------------------------------------------------------ overdue
    def test_overdue_is_reported_once(self):
        ticket = self._raise(self.u_emp, self.cat_plain)
        ticket.with_user(self.u_coord).write({'deadline': fields.Date.today() - timedelta(days=2)})
        self.assertTrue(ticket.is_overdue)
        before = self.desk.message_ids.ids
        self.Ticket._cron_report_overdue()
        digest = self.desk.message_ids.filtered(lambda m: m.id not in before)
        self.assertEqual(len(digest), 1)
        self.assertIn(self.u_coord.partner_id, digest.partner_ids)
        self.assertTrue(ticket.escalated_date)
        self.Ticket._cron_report_overdue()
        self.assertEqual(len(self.desk.message_ids.filtered(lambda m: m.id not in before)), 1)
        ticket.with_user(self.u_coord).write({'deadline': fields.Date.today() - timedelta(days=1)})
        self.assertFalse(ticket.escalated_date, 'a new due date reports it again if missed')

    # ------------------------------------------------------------------ catalogue and settings
    def test_existing_processes_open_their_own_request(self):
        time_off = self.env.ref('KSW_hr_helpdesk.cat_time_off')
        action = time_off.with_user(self.u_emp).action_start()
        self.assertEqual(action.get('res_model'), 'hr.leave')
        with self.assertRaises(UserError):
            self._raise(self.u_emp, time_off)
        action = self.cat_plain.with_user(self.u_emp).action_start()
        self.assertEqual(action['context']['default_category_id'], self.cat_plain.id)

    def test_desk_settings_belong_to_the_hr_desk_manager(self):
        with self.assertRaises(UserError):
            self.desk.with_user(self.u_coord).write({'coordinator_ids': [(4, self.u_team2.id)]})
        with self.assertRaises(ValidationError):
            self.desk.with_user(self.u_manager).write({'coordinator_ids': [(4, self.u_emp.id)]})
        self.desk.with_user(self.u_manager).write({'coordinator_ids': [(4, self.u_team2.id)]})
        ticket = self._raise(self.u_emp, self.cat_plain)
        self.assertIn(ticket, self._pending(self.u_team2))

    def test_confidential_email_names_no_category(self):
        ticket = self._raise(self.u_emp, self.cat_conf)
        mail = self.env['mail.mail'].search([('model', '=', ticket._name), ('res_id', '=', ticket.id)], limit=1)
        self.assertTrue(mail)
        self.assertNotIn('Hrd Complaint', mail.body_html)
        plain = self._raise(self.u_emp, self.cat_plain)
        mail = self.env['mail.mail'].search([('model', '=', plain._name), ('res_id', '=', plain.id)], limit=1)
        self.assertIn('Hrd Question', mail.body_html)

    def test_home_shows_the_desk(self):
        source = self.env.ref('KSW_backend_theme.inbox_hr_desk_tickets')
        self.assertEqual(source.model_name, 'ksw.hr.ticket')

    def test_overview_is_for_the_desk(self):
        self._raise(self.u_emp, self.cat_plain)
        with self.assertRaises(AccessError):
            self.env['ksw.hr.desk.dashboard'].with_user(self.u_emp).get_hr_desk_data()
        data = self.env['ksw.hr.desk.dashboard'].with_user(self.u_coord).get_hr_desk_data()
        self.assertGreaterEqual(data['to_assign']['count'], 1)
