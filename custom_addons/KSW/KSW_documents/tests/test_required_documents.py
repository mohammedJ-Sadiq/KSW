from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestRequiredDocuments(TransactionCase):
    """The page HR's manager sets the rules on (user, 2026-12-23): who must
    hold a document, and apart from it, what a missing one does at a vehicle
    handover."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, group):
            return Users.create({'name': login, 'login': login, 'email': '%s@doc.test' % login,
                                 'group_ids': [(6, 0, [cls.env.ref(group).id])]})

        cls.manager = _user('rd_manager', 'KSW_documents.group_document_manager')
        cls.officer = _user('rd_officer', 'KSW_documents.group_document_officer')
        cls.admin = _user('rd_admin', 'base.group_system')
        cls.tank = cls.env.ref('KSW_documents.type_water_tank_licence')
        cls.tank.write({'required_for': 'water_tankers', 'handover_rule': 'block'})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({'name': 'RD-1', 'vehicle_type': 'isuzu',
                                                         'client_id': cls.env.company.partner_id.id})
        cls.truck.sudo().state = 'confirmed'

    def _row(self):
        return self.env['ksw.document.requirement'].search(
            [('vehicle_id', '=', self.truck.id), ('type_id', '=', self.tank.id)])

    def _codes(self, rule):
        return {t.code for t, _status in self.truck._ksw_handover_gaps(rule)[self.truck.id]}

    def test_the_two_questions_are_separate(self):
        self.assertIn('water_tank_licence', self._codes('block'))
        self.tank.with_user(self.manager).handover_rule = 'warn'
        self.assertNotIn('water_tank_licence', self._codes('block'))
        self.assertIn('water_tank_licence', self._codes('warn'))
        self.tank.with_user(self.manager).handover_rule = 'none'
        self.assertNotIn('water_tank_licence', self._codes('block') | self._codes('warn'))
        # Whatever a handover does, HR still follows the paper itself.
        self.assertEqual(self._row().status, 'missing')

    def test_nobody_must_hold_it_so_nothing_is_checked(self):
        self.assertTrue(self._row())
        self.tank.with_user(self.manager).required_for = 'none'
        self.assertFalse(self._row(), 'Renewals follow at once, not at night')
        self.assertFalse(self._codes('block') & {'water_tank_licence'})
        self.assertEqual(self.env['ksw.document.type']._ksw_handover_rule_of('water_tank_licence'), 'none')
        self.tank.with_user(self.manager).required_for = 'water_tankers'
        self.assertEqual(self._row().status, 'missing')

    def test_the_manager_and_administrators_decide_officers_read(self):
        self.assertEqual(self.tank.with_user(self.officer).handover_rule, 'block')
        with self.assertRaises(AccessError):
            self.tank.with_user(self.officer).handover_rule = 'none'
        with self.assertRaises(AccessError):
            self.env['ksw.document.type'].with_user(self.officer).create({'name': 'X', 'applies_to': 'vehicle'})
        self.tank.with_user(self.admin).handover_rule = 'warn'
        self.tank.with_user(self.manager).handover_rule = 'block'
        self.assertTrue(self.manager.has_group('KSW_documents.group_document_officer'), 'one line, cumulative levels')

    def test_every_change_is_on_record(self):
        self.env.flush_all()
        self.cr.precommit.run()
        before = self.tank.message_ids
        self.tank.with_user(self.manager).handover_rule = 'none'
        self.env.flush_all()
        self.cr.precommit.run()
        tracked = (self.tank.message_ids - before).sudo().tracking_value_ids
        self.assertEqual(tracked.field_id.mapped('name'), ['handover_rule'])
        self.assertEqual((self.tank.message_ids - before).author_id, self.manager.partner_id)

    def test_the_page_says_what_a_block_would_stop(self):
        count = self.tank.not_valid_count
        self.assertGreaterEqual(count, 1)
        action = self.tank.with_user(self.manager).action_open_not_valid()
        rows = self.env['ksw.document.requirement'].with_user(self.manager).search(action['domain'])
        self.assertEqual(len(rows), count)
        self.assertIn(self._row(), rows)
        self.tank.handover_rule = 'warn'
        with Form(self.tank.with_user(self.manager)) as form:
            form.handover_rule = 'block'
        warning = self.tank.new({'handover_rule': 'block'}, origin=self.tank)
        self.tank.handover_rule = 'none'
        self.assertIn(str(count), warning._onchange_handover_rule()['warning']['message'])

    def test_only_owners_that_can_hold_it(self):
        with self.assertRaises(ValidationError):
            self.tank.required_for = 'non_saudi'
        self.assertIn('water_tankers', self.tank.required_for_options)
        self.assertNotIn('non_saudi', self.tank.required_for_options)

    def test_hr_adds_a_document_without_a_code(self):
        with Form(self.env['ksw.document.type'].with_user(self.manager)) as form:
            form.name = 'Camp Gate Permit'
            form.applies_to = 'vehicle'
            form.required_for = 'own_fleet'
            form.handover_rule = 'warn'
        permit = form.record
        self.assertTrue(permit.code)
        self.assertIn(permit.code, self._codes('warn'))
        self.assertTrue(self.env['ksw.document.requirement'].search(
            [('vehicle_id', '=', self.truck.id), ('type_id', '=', permit.id)]))

    def test_an_upgrade_never_undoes_a_choice(self):
        """Every type is noupdate, and no <function> rewrites one (it runs on
        every upgrade: until Dec 2026 it reset four types)."""
        data = self.env['ir.model.data'].search([('model', '=', 'ksw.document.type')])
        self.assertTrue(data)
        self.assertFalse(data.filtered(lambda d: not d.noupdate).mapped('name'))
        from lxml import etree
        from odoo.tools import file_open
        with file_open('KSW_documents/data/document_types.xml', 'rb') as source:
            tree = etree.parse(source)
        self.assertFalse(tree.xpath("//function[@model='ksw.document.type']"))
