"""Requests revision (design review 2.1): requests about vehicles, facilities and
departments, the short catalogue, approval before HR acts, Hand Over, and
licence renewals raised by the register. Run as the real roles."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

TEAM = 'KSW_hr_helpdesk.group_hr_desk_team'
MANAGER = 'KSW_hr_helpdesk.group_hr_desk_manager'


@tagged('post_install', '-at_install')
class TestRequests(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        mk = lambda login, groups='base.group_user': new_test_user(  # noqa: E731
            env, login=login, groups=groups, email='%s@example.com' % login, password=login + '_pass_2026')
        cls.u_emp = mk('rq_emp')
        cls.u_sup = mk('rq_sup')
        cls.u_gm = mk('rq_gm')
        cls.u_tech = mk('rq_tech')
        cls.u_handler = mk('rq_handler', 'base.group_user,' + TEAM)
        cls.u_manager = mk('rq_manager', 'base.group_user,' + MANAGER)
        Emp = env['hr.employee'].sudo()
        cls.e_gm = Emp.create({'name': 'Rq GM', 'user_id': cls.u_gm.id})
        cls.e_sup = Emp.create({'name': 'Rq Supervisor', 'user_id': cls.u_sup.id})
        cls.dept = env['hr.department'].sudo().create({'name': 'Rq Operations', 'manager_id': cls.e_sup.id,
                                                        'x_gm_id': cls.e_gm.id})
        cls.other_dept = env['hr.department'].sudo().create({'name': 'Rq Elsewhere'})
        cls.e_sup.write({'department_id': cls.dept.id})
        cls.e_emp = Emp.create({'name': 'Rq Employee', 'user_id': cls.u_emp.id, 'parent_id': cls.e_sup.id,
                                'department_id': cls.dept.id, 'work_email': 'rq_emp@example.com'})
        cls.e_tech = Emp.create({'name': 'Rq Technician', 'user_id': cls.u_tech.id, 'department_id': cls.dept.id})
        for u in (cls.u_handler, cls.u_manager):
            Emp.create({'name': u.name, 'user_id': u.id})
        Vehicle = env['ksw.fleet.vehicle'].sudo()
        cls.truck = Vehicle.create({'name': 'RQ-1', 'vehicle_type': 'isuzu', 'x_department_id': cls.dept.id})
        cls.other_truck = Vehicle.create({'name': 'RQ-2', 'vehicle_type': 'isuzu',
                                          'x_department_id': cls.other_dept.id})
        Facility = env['ksw.facility'].sudo()
        cls.well = Facility.create({'name': 'Rq Well 1', 'kind': 'well', 'department_id': cls.dept.id})
        cls.well_b = Facility.create({'name': 'Rq Well 2', 'kind': 'well', 'department_id': cls.other_dept.id})
        Cat = env['ksw.hr.desk.category'].sudo()
        cls.cat_gps = Cat.create({'name': 'Rq GPS', 'group': 'operations', 'about': 'vehicle',
                                  'default_user_id': cls.u_handler.id, 'details_required': False})
        cls.cat_well = Cat.create({'name': 'Rq Well Fault', 'group': 'operations', 'about': 'facility',
                                   'default_user_id': cls.u_handler.id, 'details_required': False,
                                   'f_reference': 'required'})
        cls.cat_supplies = Cat.create({'name': 'Rq Supplies', 'group': 'facilities', 'about': 'department',
                                       'default_user_id': cls.u_handler.id})
        cls.cat_install = Cat.create({'name': 'Rq Install GPS', 'group': 'operations', 'about': 'vehicle',
                                      'approval': 'unit_gm', 'default_user_id': cls.u_handler.id,
                                      'details_required': False})
        cls.cat_plain = Cat.create({'name': 'Rq Question', 'group': 'questions', 'about': 'employee',
                                    'default_user_id': cls.u_handler.id})
        cls.Ticket = env['ksw.hr.ticket']

    def _available(self, user):
        return self.env['ksw.hr.desk.category'].with_user(user).search([('x_available', '=', True)])

    def _pending(self, user):
        return self.Ticket.with_user(user).search([('x_is_pending_my_action', '=', True)])

    # ------------------------------------------------------------------ the short catalogue
    def test_cards_follow_what_you_answer_for(self):
        emp_cards = self._available(self.u_emp)
        self.assertIn(self.cat_plain, emp_cards)
        self.assertNotIn(self.cat_gps, emp_cards, 'an employee answering for no vehicle sees no vehicle card')
        self.assertNotIn(self.cat_well, emp_cards)
        self.assertNotIn(self.cat_supplies, emp_cards)
        sup_cards = self._available(self.u_sup)
        for cat in (self.cat_plain, self.cat_gps, self.cat_well, self.cat_supplies):
            self.assertIn(cat, sup_cards)
        self.assertNotIn(self.env.ref('KSW_hr_helpdesk.cat_licence_renewal'), sup_cards)

    def test_explicit_audience_narrows(self):
        self.cat_plain.sudo().audience_department_ids = [(6, 0, self.other_dept.ids)]
        self.assertNotIn(self.cat_plain, self._available(self.u_emp))
        with self.assertRaises(UserError):
            self.Ticket.with_user(self.u_emp).create({'category_id': self.cat_plain.id, 'employee_id': self.e_emp.id,
                                                      'description': 'x'})

    # ------------------------------------------------------------------ about
    def test_request_about_a_vehicle_you_answer_for(self):
        t = self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_gps.id, 'vehicle_id': self.truck.id})
        self.assertEqual(t.employee_id, self.e_sup, 'raised in the requester own name')
        self.assertEqual(t.x_about_name, 'RQ-1')
        self.assertEqual((t.state, t.user_id), ('progress', self.u_handler))
        with self.assertRaises(UserError):
            self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_gps.id,
                                                      'vehicle_id': self.other_truck.id})
        with self.assertRaises(ValidationError):
            self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_gps.id})

    def test_department_request_defaults_and_field_switches(self):
        t = self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_supplies.id, 'description': '5 chairs'})
        self.assertEqual(t.department_id, self.dept)
        with self.assertRaises(ValidationError):
            self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_well.id, 'facility_id': self.well.id})
        t2 = self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_well.id, 'facility_id': self.well.id,
                                                       'reference': 'Pump 3'})
        self.assertEqual(t2.business_unit_id, self.dept.x_effective_business_unit_id)
        with self.assertRaises(UserError):
            self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_well.id,
                                                      'facility_id': self.well_b.id, 'reference': 'x'})

    # ------------------------------------------------------------------ approval
    def test_gm_approves_before_hr_acts(self):
        t = self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_install.id,
                                                      'vehicle_id': self.truck.id})
        self.assertEqual((t.state, t.approver_id), ('approval', self.u_gm))
        self.assertFalse(t.user_id)
        self.assertIn(t, self._pending(self.u_gm))
        self.assertNotIn(t, self._pending(self.u_handler))
        with self.assertRaises(UserError):
            t.with_user(self.u_sup).action_approve()
        t.with_user(self.u_gm).action_approve()
        self.assertEqual((t.state, t.user_id), ('progress', self.u_handler))
        self.assertNotIn(t, self._pending(self.u_gm))

    def test_refused_request_is_closed_and_told(self):
        t = self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_install.id,
                                                      'vehicle_id': self.truck.id})
        self.env['ksw.hr.ticket.refuse.wizard'].with_user(self.u_gm).create(
            {'ticket_id': t.id, 'reason': 'No budget this year'}).action_refuse()
        self.assertEqual(t.state, 'refused')
        self.assertTrue(t.is_closed)
        mails = self.env['mail.mail'].search([('model', '=', t._name), ('res_id', '=', t.id)])
        self.assertTrue(any('refused' in (m.subject or '') for m in mails))

    def test_the_approvers_own_request_needs_no_one(self):
        self.e_gm.sudo().department_id = self.dept
        self.dept.sudo().manager_id = self.e_gm
        t = self.Ticket.with_user(self.u_gm).create({'category_id': self.cat_install.id,
                                                     'vehicle_id': self.truck.id})
        self.assertEqual(t.state, 'progress')
        self.assertEqual(t.approved_by_id, self.u_gm)

    # ------------------------------------------------------------------ Hand Over
    def test_hand_over_to_a_colleague(self):
        t = self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_well.id, 'facility_id': self.well.id,
                                                      'reference': 'Pump 3'})
        other = self.Ticket.with_user(self.u_emp).create({'category_id': self.cat_plain.id,
                                                          'employee_id': self.e_emp.id, 'description': 'q'})
        self.assertFalse(self.Ticket.with_user(self.u_tech).search([('id', '=', t.id)]))
        self.env['ksw.hr.ticket.handover.wizard'].with_user(self.u_handler).create({
            'ticket_id': t.id, 'mode': 'colleague', 'user_id': self.u_tech.id,
            'note': 'Check the pump starter'}).action_hand_over()
        self.assertEqual((t.state, t.executor_user_id, t.user_id), ('handed', self.u_tech, self.u_handler))
        self.assertTrue(self.Ticket.with_user(self.u_tech).search([('id', '=', t.id)]))
        self.assertFalse(self.Ticket.with_user(self.u_tech).search([('id', '=', other.id)]),
                         'the colleague sees only what was handed to them')
        self.assertIn(t, self._pending(self.u_tech))
        self.assertNotIn(t, self._pending(self.u_handler))
        with self.assertRaises(UserError):
            t.with_user(self.u_tech)._do_resolve('<p>done</p>')
        self.env['ksw.hr.ticket.work.done.wizard'].with_user(self.u_tech).create(
            {'ticket_id': t.id, 'note': 'Starter replaced'}).action_done()
        self.assertEqual(t.state, 'progress')
        self.assertIn(t, self._pending(self.u_handler))
        self.assertNotIn(t, self._pending(self.u_tech))

    def test_hand_over_to_an_external_agent(self):
        agent = self.env['res.partner'].sudo().create({'name': 'Rq Agent (معقب)'})
        t = self.Ticket.with_user(self.u_sup).create({'category_id': self.cat_gps.id, 'vehicle_id': self.truck.id})
        self.env['ksw.hr.ticket.handover.wizard'].with_user(self.u_handler).create({
            'ticket_id': t.id, 'mode': 'external', 'partner_id': agent.id, 'fee': 350.0,
            'expected_date': fields.Date.today() + timedelta(days=3), 'note': 'Register at WASL'}).action_hand_over()
        self.assertEqual((t.state, t.fulfilment), ('handed', 'external'))
        self.assertEqual(t.sudo().agent_fee, 350.0)
        with self.assertRaises(AccessError):
            t.with_user(self.u_sup).read(['agent_fee'])
        self.assertIn('In progress with HR', t.with_user(self.u_sup).x_next_text)
        self.env.flush_all()
        self.env.cr.precommit.run()  # tracking values are written at commit
        messages = t.sudo().message_ids
        self.assertNotIn('Rq Agent', ' '.join(str(b) for b in messages.mapped('body')),
                         'the agent is HR business: never named in a message')
        visible = messages.tracking_value_ids._filter_has_field_access(t.with_user(self.u_sup).env)
        self.assertNotIn('Rq Agent', ' '.join(str(v.new_value_char) for v in visible))
        self.assertEqual(t.with_user(self.u_handler).sudo(False).agent_partner_id.name, 'Rq Agent (معقب)')
        self.assertNotIn('handed', t.with_user(self.u_sup).x_track_html or '')
        self.assertNotIn('Agent', t.with_user(self.u_sup).x_waiting_on or '')
        self.assertNotIn(t, self._pending(self.u_handler), 'not on Home before the date the agent gave')
        t.sudo().agent_expected_date = fields.Date.today() - timedelta(days=1)
        self.assertIn(t, self._pending(self.u_handler))
        t.with_user(self.u_handler).action_take_back()
        self.assertEqual(t.state, 'progress')
        t.with_user(self.u_handler).write({'fee_amount': 200.0, 'fee_reference': 'SADAD 12345'})
        with self.assertRaises(UserError):
            t.with_user(self.u_handler).write({'executor_user_id': self.u_tech.id})

    # ------------------------------------------------------------------ renewals raised by the register
    def test_register_raises_and_resolves_a_renewal(self):
        permit = self.env.ref('KSW_facilities.type_mewa_well_permit').sudo()
        permit.write({'x_raise_renewal_request': True, 'alert_days': 60})
        Doc = self.env['ksw.document'].sudo()
        old = Doc.create({'type_id': permit.id, 'facility_id': self.well.id, 'number': 'P-1',
                          'expiry_date': fields.Date.today() + timedelta(days=20)})
        old.with_context(ksw_document_number_optional=True).action_confirm()
        self.Ticket._cron_raise_renewals()
        renewal = self.Ticket.sudo().search([('document_id', '=', old.id)])
        self.assertEqual(len(renewal), 1)
        self.assertEqual((renewal.facility_id, renewal.category_id),
                         (self.well, self.env.ref('KSW_hr_helpdesk.cat_licence_renewal')))
        self.assertFalse(old.activity_ids.filtered(
            lambda a: a.activity_type_id == self.env.ref('KSW_documents.mail_activity_document')),
            'one home: no register to-do while a renewal request is open')
        self.Ticket._cron_raise_renewals()
        self.assertEqual(self.Ticket.sudo().search_count([('document_id', '=', old.id)]), 1)
        new = Doc.create({'type_id': permit.id, 'facility_id': self.well.id, 'number': 'P-2',
                          'expiry_date': fields.Date.today() + timedelta(days=700)})
        new.action_confirm()
        self.assertEqual(old.state, 'replaced')
        self.assertEqual(renewal.state, 'resolved')
        with self.assertRaises(UserError):
            self.Ticket.with_user(self.u_handler).create({'category_id': renewal.category_id.id,
                                                          'facility_id': self.well.id})

    def test_the_desk_reads_licences_not_personal_papers(self):
        permit = self.env.ref('KSW_facilities.type_mewa_well_permit').sudo()
        doc = self.env['ksw.document'].sudo().create({'type_id': permit.id, 'facility_id': self.well.id,
                                                      'number': 'R-1', 'expiry_date': fields.Date.today()})
        iqama = self.env['ksw.document'].sudo().create({
            'type_id': self.env.ref('KSW_documents.type_iqama').id, 'applies_to': 'employee',
            'employee_id': self.e_emp.id, 'number': 'IQ-1'})
        Doc = self.env['ksw.document'].with_user(self.u_handler)
        self.assertTrue(Doc.search([('id', '=', doc.id)]))
        self.assertFalse(Doc.search([('id', '=', iqama.id)]))
        self.assertFalse(self.env['ksw.document'].with_user(self.u_emp).search([('id', '=', doc.id)]))

    def test_each_facility_keeps_its_own_licence(self):
        permit = self.env.ref('KSW_facilities.type_mewa_well_permit').sudo()
        Doc = self.env['ksw.document'].sudo()
        a = Doc.create({'type_id': permit.id, 'facility_id': self.well.id, 'number': 'A',
                        'expiry_date': fields.Date.today() + timedelta(days=300)})
        b = Doc.create({'type_id': permit.id, 'facility_id': self.well_b.id, 'number': 'B',
                        'expiry_date': fields.Date.today() + timedelta(days=300)})
        (a | b).action_confirm()
        self.assertEqual((a.state, b.state), ('confirmed', 'confirmed'))
        self.assertFalse(self.well.x_document_issue)
        self.well.invalidate_recordset()
        self.assertEqual(a.applies_to, 'facility')


@tagged('post_install', '-at_install')
class TestHrRequestFromTheForm(TransactionCase):
    """Raise a request through the form, as the browser does: it sends every
    field it shows, the invisible workflow ones included."""

    def test_employee_saves_a_new_request_in_the_form(self):
        from odoo.tests import Form
        user = new_test_user(self.env, login='hr_form_req', password='hr_form_req_2026', groups='base.group_user')
        self.env['hr.employee'].sudo().create({'name': 'Hr Form Requester', 'user_id': user.id})
        cat = self.env['ksw.hr.desk.category'].sudo().create({'name': 'Hr Form Card', 'group': 'questions'})
        form = Form(self.env['ksw.hr.ticket'].with_user(user).with_context(default_category_id=cat.id))
        form.description = 'How many leave days do I have?'
        request = form.save()
        self.assertEqual(request.state, 'new')
        self.assertTrue(request.name.startswith('HRD/'))
