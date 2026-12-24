"""A tedder is in nobody's custody: its driver is the custodian of the trailer
it is coupled to, filled in and locked (user, 2026-12-24). When the coupling
names nobody the requester picks, and the picker must open for someone who may
not read his drivers' contracts (KSWCO 2026-12-24: five branch accounts got
"no read access to Employee Contract (hr.version)")."""
import re

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, HttpCase, TransactionCase, tagged


def _setup(cls):
    Users = cls.env['res.users'].with_context(no_reset_password=True)
    Employee = cls.env['hr.employee']

    def _user(login, group):
        vals = {'name': login, 'login': login, 'password': login, 'email': f'{login}@tdr.test',
                'group_ids': [(6, 0, [cls.env.ref(group).id,
                                      cls.env.ref('KSW_base_security.group_hr_employee_supervisor').id])]}
        if 'ksw_tour_done' in Users._fields:
            vals['ksw_tour_done'] = True
        return Users.create(vals)

    cls.sup_user = _user('tdr_requester', 'KSW_workshop.group_workshop_requester')
    cls.supervisor = Employee.create({'name': 'TDR Supervisor', 'user_id': cls.sup_user.id})
    job = cls.env['hr.job'].create({'name': 'TDR Trailer Driver'})
    cls.driver, cls.other_driver = Employee.create([
        {'name': name, 'parent_id': cls.supervisor.id, 'job_id': job.id, 'work_phone': '0500000009'}
        for name in ('TDR Driver', 'TDR Other Driver')])
    # The branch account: raises for the supervisor, reads his drivers'
    # names, but not their contracts.
    cls.asst_user = _user('tdr_assistant', 'KSW_workshop.group_workshop_requester_assistant')
    cls.assistant = Employee.create({'name': 'TDR Assistant', 'user_id': cls.asst_user.id,
                                     'parent_id': cls.supervisor.id})
    Vehicle = cls.env['ksw.fleet.vehicle']
    cls.head, cls.other_head = Vehicle.create([
        {'name': name, 'vehicle_type': 'trailer', 'driver_id': cls.supervisor.id}
        for name in ('TDR-T1', 'TDR-T2')])
    cls.tedder = Vehicle.create({'name': 'TDR-K1', 'vehicle_type': 'tank'})
    cls.tedder._ksw_couple(cls.head)


@tagged('post_install', '-at_install')
class TestTedderDriver(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls)

    def _hold(self, head, employee):
        head.sudo().with_context(ksw_custody_unchecked=True)._ksw_set_custodian(employee)

    def _raise(self, driver, user=None):
        return self.env['ksw.workshop.request'].with_user(user or self.asst_user).create({
            'vehicle_type': 'tank', 'vehicle_id': self.tedder.id,
            'driver_id': driver.id, 'description': 'Welding'})

    def test_the_trailers_driver_is_the_tedders_whatever_is_sent(self):
        self._hold(self.head, self.driver)
        request = self._raise(self.other_driver)
        self.assertEqual(request.driver_id, self.driver)
        self.assertTrue(request.x_driver_from_custody)
        self.assertIn('TDR-T1', request.x_driver_coupling_note)
        with self.assertRaisesRegex(UserError, 'coupled to TDR-T1'):
            request.with_user(self.asst_user).write({'driver_id': self.other_driver.id})

    def test_form_fills_the_driver_on_picking_the_tedder(self):
        self._hold(self.head, self.driver)
        form = Form(self.env['ksw.workshop.request'].with_user(self.asst_user))
        form.vehicle_type = 'tank'
        form.vehicle_id = self.tedder
        form.description = 'Welding'
        self.assertEqual(form.driver_id, self.driver)
        self.assertEqual(form.save().driver_id, self.driver)

    def test_recoupling_changes_the_driver_of_the_next_request_only(self):
        self._hold(self.head, self.driver)
        self._hold(self.other_head, self.other_driver)
        first = self._raise(self.driver)
        self.tedder._ksw_couple(self.other_head)
        self.assertEqual(self._raise(self.driver).driver_id, self.other_driver)
        self.assertEqual(first.driver_id, self.driver)

    def test_a_trailer_without_a_driver_keeps_the_picker(self):
        request = self._raise(self.other_driver)
        self.assertEqual(request.driver_id, self.other_driver)
        self.assertFalse(request.x_driver_from_custody)
        self.assertFalse(request.x_driver_coupling_note)

    def test_an_uncoupled_tedder_names_nobody(self):
        self._hold(self.head, self.driver)
        Request = self.env['ksw.workshop.request']
        self.assertEqual(Request._custody_driver(self.tedder), self.driver)
        self.tedder.action_uncouple()
        self.assertFalse(Request._custody_driver(self.tedder))

    def test_a_trailers_own_driver_is_unchanged(self):
        self._hold(self.head, self.driver)
        request = self.env['ksw.workshop.request'].with_user(self.sup_user).create({
            'vehicle_type': 'trailer', 'vehicle_id': self.head.id,
            'driver_id': self.other_driver.id, 'description': 'Oil change'})
        self.assertEqual(request.driver_id, self.driver)
        self.assertFalse(request.x_driver_coupling_note)

    def _open_picker(self, view_type, with_refs=True):
        """What the client does: the view, then a page of its fields."""
        context = {'ksw_workshop_driver_picker': True}
        if with_refs:
            context[f'{view_type}_view_ref'] = f'KSW_workshop.view_hr_employee_driver_picker_{view_type}'
        Employee = self.env['hr.employee'].with_user(self.asst_user).with_context(**context)
        arch = Employee.get_views([(False, view_type)])['views'][view_type]['arch']
        names = set(re.findall(r'<field name="(\w+)"', arch))
        self.env.flush_all()
        self.env.invalidate_all()
        return names, Employee.web_search_read([], {name: {} for name in names}, limit=80)['records']

    def test_the_picker_opens_without_reading_contracts(self):
        versions = self.env['hr.version'].with_user(self.asst_user)
        self.assertFalse(versions.search_count([('employee_id', '=', self.driver.id)]),
                         'fixture: the assistant may not read the contract')
        for view_type in ('kanban', 'list'):
            with self.subTest(view_type=view_type):
                names, records = self._open_picker(view_type)
                self.assertTrue({self.driver.id, self.other_driver.id} <= {r['id'] for r in records})
                fields = self.env['hr.employee']._fields
                self.assertFalse([n for n in names if fields[n].inherited])

    def test_the_standard_list_is_what_refused(self):
        with self.assertRaises(AccessError):
            self._open_picker('list', with_refs=False)

    def test_the_request_form_uses_the_picker_views(self):
        arch = self.env['ksw.workshop.request'].get_view(view_type='form')['arch']
        self.assertIn('KSW_workshop.view_hr_employee_driver_picker_kanban', arch)
        self.assertIn('KSW_workshop.view_hr_employee_driver_picker_list', arch)


@tagged('post_install', '-at_install')
class TestTedderDriverPhone(HttpCase):
    """The branch supervisor's phone: tapping Driver opens the full-screen
    list, which is the call that was refused. Needs the project .venv."""

    browser_size = '390x844'
    touch_enabled = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _setup(cls)

    def test_driver_is_picked_on_a_phone(self):
        request = self.env['ksw.workshop.request'].with_user(self.asst_user).create({
            'vehicle_type': 'tank', 'vehicle_id': self.tedder.id,
            'driver_id': self.driver.id, 'description': 'Welding'})
        self.browser_js(f'/odoo/ksw.workshop.request/{request.id}', """
            (async () => {
                const wait = async (fn, what, n = 200) => {
                    for (let i = 0; i < n; i++) {
                        const v = fn();
                        if (v) return v;
                        await new Promise(r => setTimeout(r, 100));
                    }
                    const err = document.querySelector('.o_error_dialog, .modal');
                    throw new Error('timeout: ' + what + (err ? ' | ' + err.innerText.slice(0, 200) : ''));
                };
                const input = await wait(() => document.querySelector('.o_field_widget[name=driver_id] input'), 'driver');
                input.click();
                const card = await wait(() => [...document.querySelectorAll('.modal .o_kanban_record')]
                    .find(c => c.innerText.includes('TDR Other Driver')), 'driver card');
                card.click();
                await wait(() => !document.querySelector('.modal'), 'dialog closed');
                await wait(() => document.querySelector('.o_field_widget[name=driver_id] input')
                    .value.includes('TDR Other Driver'), 'picked');
                (await wait(() => document.querySelector('.o_form_button_save'), 'save')).click();
                await wait(() => document.querySelector('.o_form_saved, .o_form_status_indicator_buttons.invisible'), 'saved');
                console.log('test successful');
            })().catch(e => console.error(e.message));
        """, ready='odoo.isReady', login='tdr_assistant', timeout=90)
        request.invalidate_recordset()
        self.assertEqual(request.driver_id, self.other_driver)
