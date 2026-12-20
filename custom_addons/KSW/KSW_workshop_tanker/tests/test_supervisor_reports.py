import base64
import io

import openpyxl

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSupervisorReports(TransactionCase):
    """Workshop reports for requesters (Dec 2026): a supervisor reads his
    trucks' whole history, a Manager Assistant his supervisors', a Requester
    Assistant only the requests he raised; none of them sees a cost."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        Employee = cls.env['hr.employee']

        def _user(login, groups):
            return Users.create({
                'name': login, 'login': login, 'email': f'{login}@wsr.test',
                'group_ids': [(6, 0, [cls.env.ref(g).id for g in ('base.group_user',) + groups])]})

        cls.sup_user = _user('wsr_supervisor', ('KSW_workshop.group_workshop_requester',))
        cls.supervisor = Employee.create({'name': 'WSR Supervisor', 'user_id': cls.sup_user.id})
        cls.other_user = _user('wsr_other', ('KSW_workshop.group_workshop_requester',))
        cls.other_sup = Employee.create({'name': 'WSR Other', 'user_id': cls.other_user.id})
        cls.asst_user = _user('wsr_assistant', ('KSW_workshop.group_workshop_requester_assistant',))
        Employee.create({'name': 'WSR Assistant', 'user_id': cls.asst_user.id,
                         'parent_id': cls.supervisor.id})
        cls.ma_user = _user('wsr_manager_asst', ('KSW_base_security.group_manager_assistant',))
        Employee.create({'name': 'WSR Manager Assistant', 'user_id': cls.ma_user.id,
                         'parent_id': cls.supervisor.id})
        cls.reviewer = _user('wsr_reviewer', ('KSW_workshop.group_workshop_reviewer',))

        cls.driver = Employee.create({'name': 'WSR Driver', 'parent_id': cls.supervisor.id})
        cls.outsider = Employee.create({'name': 'WSR Outsider'})
        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.group_truck = Vehicle.create({'name': 'IS9301', 'vehicle_type': 'isuzu'})
        cls.team_truck = Vehicle.create({'name': 'IS9302', 'vehicle_type': 'isuzu',
                                         'driver_id': cls.driver.id})
        cls.other_truck = Vehicle.create({'name': 'IS9303', 'vehicle_type': 'isuzu'})
        Group = cls.env['ksw.water.tanker.group']
        Group.create({'name': 'WSR Group', 'vehicle_ids': [(6, 0, cls.group_truck.ids)],
                      'supervisor_ids': [(6, 0, cls.supervisor.ids)]})
        Group.create({'name': 'WSR Other Group', 'vehicle_ids': [(6, 0, cls.other_truck.ids)],
                      'supervisor_ids': [(6, 0, cls.other_sup.ids)]})

        Request = cls.env['ksw.workshop.request'].sudo()

        def _history(vehicle, raised_by):
            # Raised by someone else (the workshop, a former supervisor): only
            # the vehicle ties it to the supervisor.
            return Request.create({'vehicle_type': 'isuzu', 'vehicle_id': vehicle.id,
                                   'employee_id': raised_by.id, 'driver_id': cls.driver.id,
                                   'description': 'Oil change'})
        cls.on_group_truck = _history(cls.group_truck, cls.outsider)
        cls.on_team_truck = _history(cls.team_truck, cls.outsider)
        cls.on_other_truck = _history(cls.other_truck, cls.outsider)
        cls.asst_raised = Request.create({
            'vehicle_type': 'isuzu', 'vehicle_id': cls.group_truck.id,
            'employee_id': cls.asst_user.employee_id.id, 'driver_id': cls.driver.id,
            'description': 'Brakes'})
        cls.part = cls.env['ksw.workshop.part'].sudo().create({'name': 'WSR-FLT', 'description': 'Oil filter'})
        cls.env['ksw.workshop.part.line'].sudo().create({
            'request_id': cls.on_group_truck.id, 'part_id': cls.part.id,
            'quantity': 2, 'unit_cost': 35.0})
        (cls.on_group_truck | cls.on_team_truck | cls.on_other_truck | cls.asst_raised).write(
            {'state': 'completed'})

    def _seen(self, user, model='ksw.workshop.request'):
        return self.env[model].with_user(user).search([])

    # ------------------------------------------------------------- read scope
    def test_supervisor_reads_his_trucks_history_raised_by_others(self):
        seen = self._seen(self.sup_user)
        self.assertIn(self.on_group_truck, seen)
        self.assertIn(self.on_team_truck, seen)
        self.assertIn(self.asst_raised, seen)
        self.assertNotIn(self.on_other_truck, seen)
        self.assertIn(self.on_group_truck.part_line_ids, self._seen(self.sup_user, 'ksw.workshop.part.line'))

    def test_custody_change_applies_without_a_restart(self):
        self.assertIn(self.on_team_truck, self._seen(self.sup_user))
        self.team_truck.driver_id = self.outsider
        self.env.flush_all()
        self.assertNotIn(self.on_team_truck, self._seen(self.sup_user))

    def test_archived_truck_in_his_group_is_not_his(self):
        """The rule's subquery runs with active_test=False; a retired head
        still listed in his tanker group must not bring its history along."""
        retired = self.env['ksw.fleet.vehicle'].create({'name': 'IS9309', 'vehicle_type': 'isuzu'})
        self.env['ksw.water.tanker.group'].search([('name', '=', 'WSR Group')]).vehicle_ids = [(4, retired.id)]
        old = self.env['ksw.workshop.request'].sudo().create({
            'vehicle_type': 'isuzu', 'vehicle_id': retired.id, 'employee_id': self.outsider.id,
            'driver_id': self.driver.id, 'description': 'Old job'})
        self.assertIn(old, self._seen(self.sup_user))
        retired.active = False
        self.env.flush_all()
        self.assertNotIn(old, self._seen(self.sup_user))

    def test_supervisor_cannot_change_his_trucks_history(self):
        request = self.on_group_truck.with_user(self.sup_user)
        refused = False
        try:
            request.write({'description': 'Changed'})
        except (AccessError, UserError):
            refused = True
        self.assertTrue(refused)

    def test_requester_assistant_reads_only_what_he_raised(self):
        seen = self._seen(self.asst_user)
        self.assertEqual(seen & (self.on_group_truck | self.on_team_truck | self.on_other_truck
                                 | self.asst_raised), self.asst_raised)

    def test_manager_assistant_reads_his_supervisors_trucks(self):
        seen = self._seen(self.ma_user)
        self.assertIn(self.on_group_truck, seen)
        self.assertIn(self.on_team_truck, seen)
        self.assertNotIn(self.on_other_truck, seen)

    def test_my_requests_stay_mine(self):
        """My Requests has its own domain: the wider read does not fill it."""
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_workshop.action_ksw_workshop_request_my')
        domain = action['domain'].replace('uid', str(self.sup_user.id))
        mine = self.env['ksw.workshop.request'].with_user(self.sup_user).search(eval(domain))
        self.assertNotIn(self.on_group_truck, mine)

    # ----------------------------------------------------------------- reports
    def _wizard(self, user, report_type='date'):
        return self.env['ksw.workshop.report.wizard'].with_user(user).create(
            {'report_type': report_type, 'period_mode': 'all'})

    def test_report_menu_reaches_requesters(self):
        menu = self.env.ref('KSW_workshop.menu_ksw_workshop_report_wizard_vehicle')
        analysis = self.env.ref('KSW_workshop.menu_ksw_workshop_report_analysis')
        for user in (self.sup_user, self.asst_user, self.ma_user):
            visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            self.assertIn(menu.id, visible, user.login)
            self.assertNotIn(analysis.id, visible, user.login)

    def test_supervisor_list_states_scope_and_has_no_cost_views(self):
        action = self._wizard(self.sup_user).action_show()
        self.assertEqual([mode for _id, mode in action['views']], ['list', 'form'])
        self.assertIn('Your vehicles', action['name'])
        listed = self.env['ksw.workshop.request'].with_user(self.sup_user).search(action['domain'])
        self.assertIn(self.on_group_truck, listed)
        self.assertNotIn(self.on_other_truck, listed)

    def test_reviewer_keeps_pivot_and_cost(self):
        action = self._wizard(self.reviewer).action_show()
        self.assertIn('pivot', [mode for _id, mode in action['views']])
        self.assertNotIn('·  ·', action['name'])

    def test_vehicle_picker_offers_the_readers_vehicles(self):
        self.assertEqual(self._wizard(self.sup_user).allowed_vehicle_ids & (
            self.group_truck | self.team_truck | self.other_truck), self.group_truck | self.team_truck)
        self.assertEqual(self._wizard(self.asst_user).allowed_vehicle_ids & (
            self.group_truck | self.team_truck | self.other_truck), self.group_truck)
        self.assertTrue(self._wizard(self.reviewer).reads_whole_workshop)

    def test_spare_part_report_shows_no_value_to_a_supervisor(self):
        wizard = self._wizard(self.sup_user, 'spare_part')
        wizard.group_by = 'vehicle'
        data = wizard._spare_part_data()
        self.assertFalse(data['show_value'])
        labels = [label for label, _v in data['kpis']]
        self.assertNotIn('Value Issued', labels)
        for table in data['tables']:
            self.assertNotIn('Value', table['header'])
            self.assertNotIn('Avg. Unit Cost', table['header'])
            self.assertTrue(all(len(row) == len(table['header']) for row in table['rows']))
        self.assertTrue(self._wizard(self.reviewer, 'spare_part')._spare_part_data()['show_value'])

    def test_printed_report_has_no_cost_for_a_supervisor(self):
        wizard = self._wizard(self.sup_user)
        data = wizard._request_report_data()
        self.assertFalse(data['show_cost'])
        self.assertIn(('Covers', 'Your vehicles and your requests'), wizard._filter_lines())

    # ------------------------------------------------------------------ Excel
    def _sheet(self, action, user):
        self.assertEqual(action['type'], 'ir.actions.act_url')
        att_id = int(action['url'].split('/web/content/')[1].split('?')[0])
        att = self.env['ir.attachment'].with_user(user).browse(att_id)
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(att.datas)))
        rows = [[c for c in row] for row in book.active.iter_rows(values_only=True)]
        head = next(i for i, row in enumerate(rows) if row and row[0] in ('Date', 'Issue Date'))
        return att, rows[head], [r for r in rows[head + 1:] if any(r)]

    def test_supervisor_excel_is_his_scope_without_cost(self):
        wizard = self._wizard(self.sup_user)
        wizard.state_scope = 'all'
        att, head, rows = self._sheet(wizard.action_export_xlsx(), self.sup_user)
        refs = {r[1] for r in rows}
        self.assertIn(self.on_group_truck.name, refs)
        self.assertNotIn(self.on_other_truck.name, refs)
        self.assertNotIn('Cost', head)
        # Nobody else opens his file.
        with self.assertRaises(AccessError):
            att.with_user(self.other_user).datas

    def test_spare_part_excel_has_no_value_for_a_supervisor(self):
        _att, head, rows = self._sheet(self._wizard(self.sup_user, 'spare_part').action_export_xlsx(), self.sup_user)
        self.assertEqual(len(rows), 1)
        self.assertNotIn('Value', head)
        self.assertNotIn('Unit Cost', head)

    def test_reviewer_excel_has_cost(self):
        _att, head, _rows = self._sheet(self._wizard(self.reviewer).action_export_xlsx(), self.reviewer)
        self.assertIn('Cost', head)

    def test_list_export_drops_rows_out_of_scope(self):
        """Ids sent from the list are searched again as the user."""
        action = self.env.ref('KSW_workshop.action_server_ksw_workshop_request_export_xlsx')
        ids = (self.on_group_truck | self.on_other_truck | self.asst_raised).ids
        result = action.with_user(self.asst_user).with_context(
            active_model='ksw.workshop.request', active_ids=ids, active_id=ids[0]).run()
        _att, head, rows = self._sheet(result, self.asst_user)
        self.assertEqual([r[1] for r in rows], [self.asst_raised.name])

    def test_plain_employee_cannot_export(self):
        plain = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'wsr_plain', 'login': 'wsr_plain', 'email': 'wsr_plain@wsr.test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(UserError):
            self.env['ksw.workshop.report.wizard'].with_user(plain).action_export_records(
                self.env['ksw.workshop.request'].with_user(plain).browse(self.on_group_truck.ids))
