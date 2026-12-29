"""Custody history: the document number opens the workshop request or handover
form behind the line. The browser tests need the project venv."""
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

USER_GROUP = 'KSW_fleet_allocation.group_fleet_allocation_user'


class CustodyLinkCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.department = cls.env['hr.department'].create({'name': 'CL Dept', 'x_fleet_holder': True})
        cls.other_department = cls.env['hr.department'].create({'name': 'CL Other', 'x_fleet_holder': True})
        cls.driver = cls.env['hr.employee'].create({'name': 'CL Driver', 'department_id': cls.department.id})
        cls.vehicle, cls.other_vehicle = cls.env['ksw.fleet.vehicle'].sudo().create([
            {'name': name, 'vehicle_type': 'isuzu', 'client_id': cls.env.company.partner_id.id,
             'x_department_id': cls.department.id} for name in ('CL-IS1', 'CL-IS2')])
        cls.supervisor = new_test_user(cls.env, login='ksw_link_supervisor', password='ksw_link_supervisorPw1!',
                                       groups='base.group_user,' + USER_GROUP)
        cls.supervisor.sudo().write({'x_fleet_department_ids': [(6, 0, cls.department.ids)]})
        cls.supervisor.ksw_tour_done = True
        cls.boss = cls.env['hr.employee'].create({
            'name': 'CL Supervisor', 'department_id': cls.department.id, 'user_id': cls.supervisor.id})
        cls.request = cls.env['ksw.workshop.request'].sudo().create({
            'employee_id': cls.boss.id, 'vehicle_id': cls.vehicle.id, 'client_id': cls.vehicle.client_id.id,
            'vehicle_type': 'isuzu', 'driver_id': cls.driver.id, 'description': 'Link test'})

    @classmethod
    def _line(cls, source, vehicle=None):
        return cls.env['ksw.fleet.vehicle.custody'].sudo().create({
            'vehicle_id': (vehicle or cls.vehicle).id, 'employee_id': cls.driver.id, 'source': source})


@tagged('post_install', '-at_install')
class TestCustodyDocumentLink(CustodyLinkCommon):

    def test_workshop_request_and_handover_form(self):
        form = self.env['ksw.vehicle.custody.request'].sudo().search([], limit=1)
        line = self._line(self.request.name)
        self.assertEqual(line.x_document_ref, self.request)
        if form:
            self.assertEqual(self._line(form.name, form.vehicle_id).x_document_ref, form)

    def test_the_supervisor_gets_the_link(self):
        line = self._line(self.request.name)
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(line.with_user(self.supervisor).x_document_ref.id, self.request.id)
        self.request.with_user(self.supervisor).check_access('read')

    def test_no_document_no_link(self):
        for source in ('Starting custodian', 'Driver list 05/12/2026', False):
            self.assertFalse(self._line(source).x_document_ref, source)

    def test_a_number_of_another_vehicle_is_not_linked(self):
        self.assertFalse(self._line(self.request.name, self.other_vehicle).x_document_ref)

    def test_who_may_not_open_it_keeps_the_text(self):
        """The driver reads his own custody, not the workshop's request."""
        user = new_test_user(self.env, login='ksw_link_driver', groups='base.group_user')
        self.driver.user_id = user
        line = self._line(self.request.name)
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertFalse(self.request.with_user(user).has_access('read'))
        seen = line.with_user(user)
        self.assertEqual(seen.source, self.request.name)
        self.assertFalse(seen.x_document_ref)


@tagged('post_install', '-at_install')
class TestCustodyDocumentLinkUI(CustodyLinkCommon, HttpCase):

    def _press(self, url, scope):
        self._line('Starting custodian')
        self._line(self.request.name)
        self.browser_js(url, """
            (async () => {
                const until = async (find, what) => {
                    for (let i = 0; i < 80; i++) {
                        const el = find();
                        if (el) return el;
                        await new Promise((r) => setTimeout(r, 250));
                    }
                    throw new Error('not found: ' + what);
                };
                const cell = (text) => [...document.querySelectorAll('%s td[name="source"]')]
                    .find((td) => td.textContent.trim() === text);
                const plain = await until(() => cell('Starting custodian'), 'plain line');
                if (plain.querySelector('a')) throw new Error('a line with no document is a link');
                (await until(() => cell('%s')?.querySelector('a.o_form_uri'), 'link')).click();
                await until(() => location.pathname.endsWith('/ksw.workshop.request/%d')
                    && document.querySelector('.o_form_view'), 'the workshop request');
                console.log('test successful');
            })().catch((e) => console.error(e.message));
        """ % (scope, self.request.name, self.request.id),
            ready="!!document.querySelector('.o_action_manager .o_view_controller')",
            login='ksw_link_supervisor', timeout=90)

    def test_from_the_vehicle_page(self):
        self._press('/odoo/ksw.fleet.vehicle/%d' % self.vehicle.id, 'div[name="x_custody_ids"]')

    def test_from_who_answers_for_what(self):
        action = self.env.ref('KSW_vehicle_custody.action_ksw_fleet_vehicle_custody')
        self._press('/odoo/action-%d' % action.id, '.o_list_view')


@tagged('post_install', '-at_install')
class TestCustodyDocumentLinkPhone(TestCustodyDocumentLinkUI):
    allow_inherited_tests_method = True
    browser_size = '375x667'
    touch_enabled = True
