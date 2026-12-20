from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWorkshopSites(TransactionCase):
    """Three workshops (Nabiya, Tabuk, Al-Hayat): a request goes to the home
    workshop of the requester's department; each workshop's manager and
    technicians reach only its requests; the GM reviews all of them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.nabiya = cls.env.ref('KSW_workshop.workshop_nabiya')
        cls.tabuk = cls.env.ref('KSW_workshop.workshop_tabuk')
        Dept = cls.env['hr.department']
        cls.dept_tabuk = Dept.create({'name': 'Tabuk Ops (test)', 'x_workshop_id': cls.tabuk.id})
        cls.dept_tabuk_sub = Dept.create({'name': 'Tabuk Isuzu (test)', 'parent_id': cls.dept_tabuk.id})
        cls.dept_plain = Dept.create({'name': 'No workshop (test)'})
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, groups, department=None, workshops=()):
            user = Users.create({
                'name': login, 'login': login, 'email': f'{login}@sites.test',
                'group_ids': [(6, 0, [cls.env.ref(g).id for g in groups])],
                'x_workshop_ids': [(6, 0, [w.id for w in workshops])]})
            cls.env['hr.employee'].create({
                'name': login, 'user_id': user.id,
                'department_id': department.id if department else False})
            return user

        requester = ('KSW_workshop.group_workshop_requester',)
        cls.req_tabuk = _user('site_req_tbk', requester, cls.dept_tabuk_sub)
        cls.req_nabiya = _user('site_req_nab', requester, cls.dept_plain)
        cls.mgr_tabuk = _user('site_mgr_tbk', ('KSW_workshop.group_workshop_manager',), workshops=[cls.tabuk])
        cls.mgr_nabiya = _user('site_mgr_nab', ('KSW_workshop.group_workshop_manager',))
        cls.gm = _user('site_gm', ('KSW_workshop.group_workshop_reviewer',))
        cls.tech_tabuk = _user('site_tech_tbk', ('KSW_workshop.group_workshop_technician',))
        cls.tech_tabuk_reg = cls.env['ksw.workshop.technician'].create({
            'employee_id': cls.tech_tabuk.employee_id.id, 'workshop_id': cls.tabuk.id})
        cls.tech_nabiya_reg = cls.env['ksw.workshop.technician'].create({
            'name': 'Nabiya hand (test)', 'workshop_id': cls.nabiya.id})

        def _request(user, plate):
            vehicle = cls.env['ksw.fleet.vehicle'].create({
                'name': plate, 'vehicle_type': 'isuzu', 'driver_id': user.employee_id.id})
            return cls.env['ksw.workshop.request'].with_user(user).create({
                'vehicle_type': 'isuzu', 'vehicle_id': vehicle.id,
                'driver_id': user.employee_id.id, 'description': 'Oil change'}).sudo()

        cls.r_tabuk = _request(cls.req_tabuk, 'SITE-T1')
        cls.r_nabiya = _request(cls.req_nabiya, 'SITE-N1')

    # Routing ---------------------------------------------------------------
    def test_request_follows_the_department_tree(self):
        self.assertEqual(self.r_tabuk.workshop_id, self.tabuk, 'sub-department inherits its parent')
        self.assertEqual(self.r_nabiya.workshop_id, self.nabiya, 'no home workshop: the main one')

    def test_branch_manager_request_goes_to_his_workshop(self):
        """The form never sends Requested By (readonly), so create() routed a
        manager's own request as if he had no department: the Tabuk manager's
        went to Nabiya (KSWCO WS19901-19903). Created without employee_id,
        exactly as the form does."""
        self.mgr_tabuk.employee_id.department_id = self.dept_tabuk
        vehicle = self.env['ksw.fleet.vehicle'].create({
            'name': 'SITE-T9', 'vehicle_type': 'isuzu', 'driver_id': self.mgr_tabuk.employee_id.id})
        request = self.env['ksw.workshop.request'].with_user(self.mgr_tabuk).create({
            'vehicle_type': 'isuzu', 'vehicle_id': vehicle.id,
            'driver_id': self.mgr_tabuk.employee_id.id, 'description': 'Brakes'})
        self.assertEqual(request.employee_id, self.mgr_tabuk.employee_id)
        self.assertEqual(request.workshop_id, self.tabuk)

    def test_requester_cannot_send_it_elsewhere(self):
        with self.assertRaises(UserError):
            self.r_tabuk.with_user(self.req_tabuk).write({'workshop_id': self.nabiya.id})

    def test_only_an_administrator_sends_a_request_to_another_workshop(self):
        # User, 2026-11-30: the request shows its own workshop only.
        with self.assertRaises(UserError):
            self.r_tabuk.with_user(self.mgr_tabuk).write({'workshop_id': self.nabiya.id})
        self.assertFalse(self.r_tabuk.with_user(self.mgr_tabuk).x_can_move_workshop)
        admin = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'site_admin', 'login': 'site_admin',
            'group_ids': [(6, 0, [self.env.ref('base.group_system').id])]})
        self.assertTrue(self.r_tabuk.with_user(admin).x_can_move_workshop)
        self.r_tabuk.with_user(admin).write({'workshop_id': self.nabiya.id})
        self.assertEqual(self.r_tabuk.workshop_id, self.nabiya)

    def test_manager_cannot_route_his_own_request_elsewhere(self):
        vehicle = self.env['ksw.fleet.vehicle'].create({'name': 'SITE-M1', 'vehicle_type': 'isuzu'})
        request = self.env['ksw.workshop.request'].with_user(self.mgr_nabiya).create({
            'vehicle_type': 'isuzu', 'vehicle_id': vehicle.id, 'workshop_id': self.tabuk.id,
            'driver_id': self.mgr_nabiya.employee_id.id, 'description': 'Oil change'})
        self.assertEqual(request.sudo().workshop_id, self.nabiya)

    # Delete ----------------------------------------------------------------
    def test_only_an_administrator_deletes_a_request(self):
        for user in (self.mgr_tabuk, self.req_tabuk):
            with self.assertRaises(AccessError):
                self.r_tabuk.with_user(user).unlink()
        admin = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'site_admin2', 'login': 'site_admin2',
            'group_ids': [(6, 0, [self.env.ref('base.group_system').id])]})
        self.r_tabuk.with_user(admin).unlink()
        self.assertFalse(self.r_tabuk.exists())

    # Configuration per workshop -------------------------------------------
    def test_manager_keeps_only_his_workshops_technicians(self):
        Tech = self.env['ksw.workshop.technician'].with_user(self.mgr_tabuk)
        seen = Tech.search([])
        self.assertIn(self.tech_tabuk_reg, seen)
        self.assertNotIn(self.tech_nabiya_reg, seen)
        external = self.env['ksw.workshop.technician'].search([('is_external', '=', True)])
        self.assertIn(external, seen, 'External Service Location is shared')
        new = Tech.create({'name': 'Tabuk hand (test)'})
        self.assertEqual(new.workshop_id, self.tabuk)
        with self.assertRaises(UserError):
            Tech.create({'name': 'Planted (test)', 'workshop_id': self.nabiya.id})
        with self.assertRaises(UserError):
            external.with_user(self.mgr_tabuk).write({'note': 'mine now'})
        with self.assertRaises(AccessError):
            self.tech_nabiya_reg.with_user(self.mgr_tabuk).write({'note': 'x'})

    def test_manager_keeps_only_his_workshops_clients(self):
        Partner = self.env['res.partner']
        Client = self.env['ksw.workshop.client']
        shared = Client.create({'partner_id': Partner.create({'name': 'Shared (test)', 'customer_rank': 1}).id,
                                'workshop_id': False})
        nabiya_only = Client.create({'partner_id': Partner.create({'name': 'Nab (test)', 'customer_rank': 1}).id,
                                     'workshop_id': self.nabiya.id})
        mine = Client.with_user(self.mgr_tabuk).create({
            'partner_id': Partner.create({'name': 'Tbk (test)', 'customer_rank': 1}).id})
        self.assertEqual(mine.workshop_id, self.tabuk)
        seen = Client.with_user(self.mgr_tabuk).search([])
        self.assertIn(shared, seen)
        self.assertIn(mine, seen)
        self.assertNotIn(nabiya_only, seen)
        with self.assertRaises(UserError):
            shared.with_user(self.mgr_tabuk).write({'active': False})
        mine.with_user(self.mgr_tabuk).write({'note': 'ours'})
        # The same client may be registered with another workshop too.
        Client.with_user(self.mgr_tabuk).create({'partner_id': nabiya_only.partner_id.id})

    # Scope -----------------------------------------------------------------
    def test_each_manager_sees_only_his_workshop(self):
        for manager, own, other in ((self.mgr_tabuk, self.r_tabuk, self.r_nabiya),
                                    (self.mgr_nabiya, self.r_nabiya, self.r_tabuk)):
            found = self.env['ksw.workshop.request'].with_user(manager).search(
                [('id', 'in', (own | other).ids)])
            self.assertEqual(found, own, manager.login)
            with self.assertRaises(AccessError):
                other.with_user(manager).read(['name'])

    def test_manager_cannot_triage_another_workshop(self):
        with self.assertRaises(AccessError):
            self.r_nabiya.with_user(self.mgr_tabuk).action_start()

    def test_gm_reviews_every_workshop_and_can_narrow(self):
        both = self.r_tabuk | self.r_nabiya
        Request = self.env['ksw.workshop.request']
        self.assertEqual(Request.with_user(self.gm).search([('id', 'in', both.ids)]), both)
        self.gm.x_workshop_ids = self.tabuk
        self.assertEqual(Request.with_user(self.gm).search([('id', 'in', both.ids)]), self.r_tabuk)

    def test_technician_sees_his_workshop_in_progress_only(self):
        self.r_tabuk.with_user(self.mgr_tabuk).action_start()
        self.r_nabiya.with_user(self.mgr_nabiya).action_start()
        found = self.env['ksw.workshop.request'].with_user(self.tech_tabuk).search(
            [('id', 'in', (self.r_tabuk | self.r_nabiya).ids)])
        self.assertEqual(found, self.r_tabuk)

    def test_labor_line_names_only_this_workshops_technicians(self):
        self.r_tabuk.with_user(self.mgr_tabuk).action_start()
        Line = self.env['ksw.workshop.labor.line']
        Line.create({'request_id': self.r_tabuk.id, 'description': 'Filter',
                     'technician_id': self.tech_tabuk_reg.id})
        external = self.env['ksw.workshop.technician'].search([('is_external', '=', True)], limit=1)
        if external:
            Line.create({'request_id': self.r_tabuk.id, 'description': 'Sent out',
                         'technician_id': external.id})
        with self.assertRaises(ValidationError):
            Line.create({'request_id': self.r_tabuk.id, 'description': 'Wrong shop',
                         'technician_id': self.tech_nabiya_reg.id})

    # Notifications ---------------------------------------------------------
    def test_only_the_workshops_own_manager_is_notified(self):
        message = self.r_tabuk.message_ids.filtered(lambda m: 'New workshop request' in (m.body or ''))
        self.assertIn(self.mgr_tabuk.partner_id, message.partner_ids)
        self.assertNotIn(self.mgr_nabiya.partner_id, message.partner_ids)
        message = self.r_nabiya.message_ids.filtered(lambda m: 'New workshop request' in (m.body or ''))
        self.assertIn(self.mgr_nabiya.partner_id, message.partner_ids)
        self.assertNotIn(self.mgr_tabuk.partner_id, message.partner_ids)

    # History panel -----------------------------------------------------------
    def test_history_panel_lists_only_what_the_manager_may_open(self):
        """A tedder is booked from every workshop. The Tabuk manager picking
        one with Nabiya visits got an AccessError from the onchange, because
        the panel listed Nabiya rows he may not read (KSWCO 2026-12-01)."""
        vehicle = self.r_nabiya.vehicle_id
        ours = self.env['ksw.workshop.request'].create({
            'employee_id': self.req_tabuk.employee_id.id, 'workshop_id': self.tabuk.id,
            'vehicle_type': 'isuzu', 'vehicle_id': vehicle.id,
            'driver_id': self.req_nabiya.employee_id.id, 'description': 'Tyres'})
        Request = self.env['ksw.workshop.request'].with_user(self.mgr_tabuk)
        result = Request.onchange(
            {'vehicle_id': vehicle.id, 'client_id': self.r_nabiya.client_id.id},
            ['vehicle_id'],
            {'vehicle_id': {}, 'client_id': {},
             'x_vehicle_history_count': {}, 'x_vehicle_history_hidden': {},
             'x_vehicle_history_ids': {'fields': {'name': {}, 'total_cost': {}}}},
        )
        values = result['value']
        self.assertEqual(values['x_vehicle_history_count'], 2, 'the count stays complete')
        self.assertEqual(values['x_vehicle_history_hidden'], 1, 'and says one is not listed')
        listed = [cmd[1] for cmd in values['x_vehicle_history_ids'] if cmd[0] in (1, 4)]
        self.assertEqual(listed, ours.ids)
        # The GM reviews every workshop and still sees both rows.
        draft = self.env['ksw.workshop.request'].with_user(self.gm).new({
            'vehicle_id': vehicle.id, 'client_id': self.r_nabiya.client_id.id})
        self.assertEqual(draft.x_vehicle_history_ids._origin, self.r_nabiya | ours)
        self.assertEqual(draft.x_vehicle_history_hidden, 0)
