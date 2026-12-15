"""Technician reporting reads the labor lines (Dec 2026).

By Technician grouped on technician_label, which knew only the unused
technician_id and the old sheet's name: every repair since the labor lines
showed as "None" (KSWCO: 748 requests in 2026, 0 shown).
"""
from odoo.tests import TransactionCase, tagged

from odoo.addons.KSW_workshop.models.ksw_workshop_request_legacy import (
    LEGACY_NOTE, split_legacy_technician_name,
)
from odoo.addons.KSW_workshop.tests.test_workshop_report_wizard import WorkshopReportCase


@tagged('post_install', '-at_install')
class TestTechnicianReporting(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.requester = cls.env['hr.employee'].create({'name': 'TR Requester'})
        cls.vehicle = cls.env['ksw.fleet.vehicle'].create({'name': 'TR-001', 'vehicle_type': 'isuzu'})
        cls.Technician = cls.env['ksw.workshop.technician'].with_context(active_test=False)
        cls.external = cls.env.ref('KSW_workshop.technician_external_service_location')
        probe = cls._make()
        cls.workshop = probe.workshop_id
        # The real JALAL / JAHIDUL on a copy of production would make the
        # name match ambiguous; these fixtures are the only current ones.
        cls.Technician.search([('active', '=', True), ('is_external', '=', False),
                               '|', ('name', '=ilike', 'JALAL %'),
                               ('name', '=ilike', 'JAHIDUL %')]).write({'active': False})
        cls.jalal = cls.Technician.create({'name': 'JALAL TR ULLAH', 'workshop_id': cls.workshop.id})
        cls.jahidul = cls.Technician.create({'name': 'JAHIDUL TR', 'workshop_id': cls.workshop.id})

    @classmethod
    def _make(cls, legacy_name=None):
        request = cls.env['ksw.workshop.request'].create({
            'vehicle_type': 'isuzu', 'vehicle_id': cls.vehicle.id,
            'employee_id': cls.requester.id, 'driver_id': cls.requester.id,
            'description': 'TR repair'})
        if legacy_name:
            cls.env.cr.execute(
                "UPDATE ksw_workshop_request SET x_legacy_technician_name = %s WHERE id = %s",
                (legacy_name, request.id))
            request.invalidate_recordset()
        return request

    def _labor(self, request, *technicians):
        self.env['ksw.workshop.labor.line'].create([
            {'request_id': request.id, 'description': 'job', 'technician_id': t.id}
            for t in technicians])

    def _count_by_technician(self, requests):
        # A many2many group-by joins the relation table without flushing the
        # field first (_read_group_groupby adds no to_flush). In the UI every
        # request ends in a flush; inside one test transaction it must be done.
        self.env.flush_all()
        groups = self.env['ksw.workshop.request']._read_group(
            [('id', 'in', requests.ids)], ['technician_ids'], ['__count'])
        return {technician: count for technician, count in groups}

    # ------------------------------------------------------------------
    # Today's repairs: the labor lines
    # ------------------------------------------------------------------
    def test_labor_line_technician_is_the_reporting_axis(self):
        request = self._make()
        self._labor(request, self.jalal)
        self.assertEqual(request.technician_ids, self.jalal)
        self.assertEqual(request.technician_label, 'JALAL TR ULLAH')

    def test_two_technicians_count_once_each(self):
        both = self._make()
        self._labor(both, self.jalal, self.jahidul, self.jalal)
        alone = self._make()
        self._labor(alone, self.jalal)
        counts = self._count_by_technician(both | alone)
        self.assertEqual(counts[self.jalal], 2)
        self.assertEqual(counts[self.jahidul], 1)

    def test_labor_lines_win_over_the_old_sheet(self):
        request = self._make(legacy_name='سلطان')
        self.env['ksw.workshop.request']._ksw_link_legacy_technicians()
        self._labor(request, self.jahidul)
        self.assertEqual(request.technician_ids, self.jahidul)

    def test_by_technician_screen_shows_only_technicians(self):
        action = self.env.ref('KSW_workshop.action_ksw_workshop_report_by_technician')
        self.assertEqual(action.context, "{'search_default_groupby_technician': 1}")
        pivot = action.view_ids.filtered(lambda v: v.view_mode == 'pivot').view_id
        arch = self.env['ksw.workshop.request'].get_views([(pivot.id, 'pivot')])['views']['pivot']['arch']
        self.assertIn('technician_ids', arch)
        self.assertNotIn('type="col"', arch, "no month columns: one total per technician")

    # ------------------------------------------------------------------
    # The old sheet's names
    # ------------------------------------------------------------------
    def test_split_names(self):
        self.assertEqual(split_legacy_technician_name('جلال و  جاهدول'), ['جلال', 'جاهدول'])
        self.assertEqual(split_legacy_technician_name('زوبير'), ['زوبير'])
        self.assertEqual(split_legacy_technician_name('عاصف وبيرساد وقول ولي'),
                         ['عاصف', 'بيرساد', 'قول ولي'])
        self.assertEqual(split_legacy_technician_name('يلال'), ['بلال'])

    def test_old_sheet_names_become_technicians(self):
        pair = self._make(legacy_name='جلال وسلطان')
        current = self._make(legacy_name='جاهدول')
        outside = self._make(legacy_name='ورشه خارجيه')
        duplicate = self._make(legacy_name='الطلب مكرر')
        self.env['ksw.workshop.request']._ksw_link_legacy_technicians()

        sultan = pair.technician_ids - self.jalal
        self.assertIn(self.jalal, pair.technician_ids)
        self.assertEqual(sultan.name, 'سلطان')
        self.assertFalse(sultan.active, "a name that is nobody current stays out of the pickers")
        self.assertEqual(sultan.note, LEGACY_NOTE)
        self.assertEqual(current.technician_ids, self.jahidul)
        self.assertEqual(outside.technician_ids, self.external)
        self.assertFalse(duplicate.technician_ids)
        # The sheet's own words are kept.
        self.assertEqual(pair.x_legacy_technician_name, 'جلال وسلطان')
        # Archived people still count in the report.
        self.assertEqual(self._count_by_technician(pair | current)[sultan], 1)

    def test_linking_twice_creates_nobody_new(self):
        first = self._make(legacy_name='سلطان')
        Request = self.env['ksw.workshop.request']
        Request._ksw_link_legacy_technicians()
        before = self.Technician.search_count([])
        second = self._make(legacy_name='سلطان')
        Request._ksw_link_legacy_technicians()
        self.assertEqual(self.Technician.search_count([]), before)
        self.assertEqual(first.technician_ids, second.technician_ids)


@tagged('post_install', '-at_install')
class TestTechnicianReportWizard(WorkshopReportCase):

    def test_grouped_by_technician_counts_each(self):
        workshop = self.r_both.workshop_id
        Technician = self.env['ksw.workshop.technician']
        one = Technician.create({'name': 'RW Tech One', 'workshop_id': workshop.id})
        two = Technician.create({'name': 'RW Tech Two', 'workshop_id': workshop.id})
        Line = self.env['ksw.workshop.labor.line']
        Line.create([
            {'request_id': self.r_both.id, 'description': 'oil', 'technician_id': one.id},
            {'request_id': self.r_both.id, 'description': 'brakes', 'technician_id': two.id},
            {'request_id': self.r_other.id, 'description': 'brakes', 'technician_id': two.id},
        ])
        data = self._wizard(report_type='date', group_by='technician').get_report_data()
        by_technician = {row[0]: row[1] for row in data['tables'][0]['rows']}
        self.assertEqual(by_technician['RW Tech One'], 1)
        self.assertEqual(by_technician['RW Tech Two'], 2)
        self.assertEqual(data['multi_count_note'], 'technician')
