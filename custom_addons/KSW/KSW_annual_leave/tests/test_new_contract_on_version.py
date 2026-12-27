from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestNewContractOnVersion(TransactionCase):
    """A new contract starting on an existing version leaves the old one alone."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Contract Split',
            'job_id': cls.env['hr.job'].create({'name': 'Split Job'}).id,
            'date_version': date(2026, 4, 1),
            'contract_date_start': date(2026, 4, 1),
            'wage': 8000,
        })
        cls.old = cls.employee.version_ids

    def _dates(self, version):
        version.invalidate_recordset()
        return (version.date_version, version.contract_date_start,
                version.contract_date_end)

    def _later_version(self, day=date(2026, 7, 1)):
        return self.employee.create_version({'date_version': day})

    def test_new_contract_button_on_a_day_with_a_version(self):
        self.old.write({'contract_date_end': date(2026, 7, 1)})
        new = self._later_version()
        self.old.write({'contract_date_end': date(2026, 6, 30)})
        self.assertEqual(self.employee.create_contract('2026-07-01'), new)
        new.write({'wage': 6000})
        self.assertEqual(self._dates(self.old), (
            date(2026, 4, 1), date(2026, 4, 1), date(2026, 6, 30)))
        self.assertEqual(self._dates(new), (
            date(2026, 7, 1), date(2026, 7, 1), False))
        self.assertEqual((self.old.wage, new.wage), (8000, 6000))

    def test_typed_start_closes_an_open_contract(self):
        new = self._later_version()
        new.write({'contract_date_start': '2026-07-01', 'wage': 9000})
        self.assertEqual(self._dates(self.old), (
            date(2026, 4, 1), date(2026, 4, 1), date(2026, 6, 30)))
        self.assertEqual(self._dates(new), (
            date(2026, 7, 1), date(2026, 7, 1), False))
        self.assertEqual((self.old.wage, new.wage), (8000, 9000))
        card = self.env['ksw.annual.leave'].search(
            [('employee_id', '=', self.employee.id)])
        if card:
            self.assertEqual(card.joining_date, date(2026, 4, 1))

    def test_later_versions_and_end_date_follow_the_new_contract(self):
        self.old.write({'contract_date_end': date(2026, 12, 31)})
        new = self._later_version()
        last = self._later_version(date(2026, 9, 1))
        new.write({'contract_date_start': date(2026, 7, 1)})
        self.assertEqual(self._dates(self.old)[1:], (
            date(2026, 4, 1), date(2026, 6, 30)))
        for version in (new, last):
            self.assertEqual(self._dates(version)[1:], (
                date(2026, 7, 1), date(2026, 12, 31)))
        self.assertEqual(last.date_version, date(2026, 9, 1))

    def test_correcting_the_start_still_moves_the_whole_contract(self):
        new = self._later_version()
        self.old.write({'contract_date_start': date(2026, 3, 15)})
        self.assertEqual(self._dates(self.old), (
            date(2026, 3, 15), date(2026, 3, 15), False))
        self.assertEqual(self._dates(new), (
            date(2026, 7, 1), date(2026, 3, 15), False))

    def test_correcting_the_start_from_a_later_version_keeps_its_day(self):
        new = self._later_version()
        new.write({'contract_date_start': date(2026, 3, 15)})
        self.assertEqual(self._dates(new), (
            date(2026, 7, 1), date(2026, 3, 15), False))
        self.assertEqual(self.old.contract_date_start, date(2026, 3, 15))
