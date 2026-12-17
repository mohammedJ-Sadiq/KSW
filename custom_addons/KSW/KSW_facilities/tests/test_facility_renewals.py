from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFacilityRenewals(TransactionCase):
    """A facility's licences are Renewals rows like a vehicle's papers
    (KSW_documents 19.0.2.0.0)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'FAC Officer', 'login': 'fac_officer',
            'group_ids': [(6, 0, [cls.env.ref('KSW_documents.group_document_officer').id])]})
        reg = cls.env['ksw.company.registration'].create({
            'company_id': cls.env.company.id, 'name': 'FAC Branch', 'unified_number': '7999000555', 'kind': 'branch'})
        cls.well = cls.env['ksw.facility'].create({'name': 'FAC Well 7', 'kind': 'well', 'registration_id': reg.id})
        cls.permit = cls.env.ref('KSW_facilities.type_mewa_well_permit')
        cls.Req = cls.env['ksw.document.requirement']

    def test_a_well_needs_its_permit(self):
        row = self.Req.search([('facility_id', '=', self.well.id), ('type_id', '=', self.permit.id)])
        self.assertEqual((row.owner_type, row.status), ('facility', 'missing'))
        action = row.with_user(self.officer).action_record()
        wizard = self.env[action['res_model']].with_user(self.officer).with_context(action['context']).create(
            {'number': 'MEWA-1', 'expiry_date': fields.Date.today() + timedelta(days=400)})
        wizard.action_renew()
        self.assertEqual((row.status, row.document_id.facility_id), ('valid', self.well))

    def test_a_closed_facility_drops_off(self):
        self.well.active = False
        self.assertFalse(self.Req.search([('facility_id', '=', self.well.id)]))
