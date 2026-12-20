from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDocumentsOnlyVehicles(TransactionCase):
    """A vehicle held for another entity is gone from every vehicle list,
    but its papers are still the company's: Documents keeps it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.theirs = cls.env['ksw.fleet.vehicle'].create(
            {'name': 'DOC-T9', 'vehicle_type': 'trailer', 'x_documents_only': True})

    def test_still_checked_for_documents(self):
        Vehicle = self.env['ksw.fleet.vehicle']
        self.assertIn(self.theirs, Vehicle._ksw_requirement_candidates())
        self.assertTrue(self.theirs.x_document_issue)   # no istimara, no insurance yet
        self.assertIn(self.theirs, Vehicle.search([('x_document_issue', '=', True)]))
        self.assertNotIn(self.theirs, Vehicle.search([]))

    def test_absher_section_marks_new_vehicles(self):
        Line = self.env['ksw.document.import.line']
        for section, held in (('عبوات', True), ('العبوات /بيع', True), ('تريلا/ عبوات', True),
                              ('التريلات', False), (False, False)):
            self.assertEqual(Line.new({'absher_department': section})._held_for_another_entity(), held, section)
