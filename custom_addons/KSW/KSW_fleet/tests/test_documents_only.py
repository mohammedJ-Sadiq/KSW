from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDocumentsOnly(TransactionCase):
    """A vehicle held for another entity («عبوات», 2026-12-06) is left out of
    every vehicle search the way an archived one is."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.ours = Vehicle.create({'name': 'DO-T1', 'vehicle_type': 'trailer'})
        cls.theirs = Vehicle.create({'name': 'DO-T2', 'vehicle_type': 'trailer', 'x_documents_only': True})

    def test_left_out_of_searches_and_pickers(self):
        Vehicle = self.env['ksw.fleet.vehicle']
        found = Vehicle.search([('name', 'like', 'DO-T')])
        self.assertIn(self.ours, found)
        self.assertNotIn(self.theirs, found)
        self.assertNotIn(self.theirs.id, [r[0] for r in Vehicle.name_search('DO-T')])
        self.assertEqual(Vehicle.search_count([('id', '=', self.theirs.id)]), 0)

    def test_found_when_asked_for(self):
        Vehicle = self.env['ksw.fleet.vehicle']
        self.assertIn(self.theirs, Vehicle.with_context(ksw_with_documents_only=True).search([('name', 'like', 'DO-T')]))
        self.assertEqual(Vehicle.search([('x_documents_only', '=', True), ('name', 'like', 'DO-T')]), self.theirs)
        # Wherever archived records are wanted too (many2one paths, imports).
        self.assertIn(self.theirs, Vehicle.with_context(active_test=False).search([('name', 'like', 'DO-T')]))
        # A record that points at it still reads it.
        self.assertEqual(self.theirs.name, 'DO-T2')

    def test_only_admin_marks_and_never_in_custody(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'do_hr', 'login': 'do_hr', 'group_ids': [(6, 0, [self.env.ref('hr.group_hr_manager').id])]})
        with self.assertRaises(UserError):
            self.ours.with_user(user).write({'x_documents_only': True})
        driver = self.env['hr.employee'].create({'name': 'DO Driver'})
        self.ours._ksw_set_custodian(driver)
        admin = self.env.ref('base.user_admin')
        with self.assertRaises(UserError):
            self.ours.with_user(admin).write({'x_documents_only': True})
