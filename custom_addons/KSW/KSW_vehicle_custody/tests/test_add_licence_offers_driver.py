from datetime import date, timedelta

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAddLicenceOffersDriver(TransactionCase):
    """A new hire with no licence on file is not offered as a trailer's new
    driver; HR adds his heavy licence from the employee, and he is
    (KSWCO, Dec 2026: IZZELDIN for Taha's Equipment Rental)."""

    def test_heavy_licence_added_by_hr_puts_him_in_the_picker(self):
        department = self.env['hr.department'].create({'name': 'ALO Rental', 'x_fleet_holder': True})
        trailer = self.env['ksw.fleet.vehicle'].create({'name': 'ALO-T1', 'vehicle_type': 'trailer',
                                                        'x_department_id': department.id})
        hire = self.env['hr.employee'].create({'name': 'ALO New Hire', 'ssnid': '2999000401',
                                               'department_id': department.id})
        officer = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ALO Officer', 'login': 'alo_officer', 'group_ids': [(6, 0, [
                self.env.ref('KSW_documents.group_document_officer').id, self.env.ref('hr.group_hr_user').id])]})
        Form = self.env['ksw.vehicle.custody.request']
        self.assertNotIn(hire, Form._ksw_driver_candidates(trailer, department))

        def add(licence_class, days):
            action = hire.with_user(officer).action_add_document()
            self.env[action['res_model']].with_user(officer).with_context(action['context']).create({
                'type_id': self.env.ref('KSW_documents.type_driving_licence').id, 'number': '2999000401',
                'license_class': licence_class, 'expiry_date': date.today() + timedelta(days=days),
            }).action_renew()

        add('نقل خفيف', 400)  # a light licence does not drive a trailer
        self.assertNotIn(hire, Form._ksw_driver_candidates(trailer, department))
        add('نقل ثقيل', 800)  # upgraded: a new card
        self.assertIn(hire, Form._ksw_driver_candidates(trailer, department))
