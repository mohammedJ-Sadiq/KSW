# -*- coding: utf-8 -*-
"""Days outside the pay period are prorated, never deducted as absences.

Dec 2026: an employee leaving on vacation read his payslip (full Basic, then
"Attendance Deduction" for 12 "Absent Days") as a penalty (KSWCO SLIP/16314).
Days a payslip does not pay at the monthly rate now go on one OFF_PERIOD
worked-day line, and BASIC / Travel / Mobile / COLLECTION_COMM / Other pay
``amount x x_period_fraction``, BASIC absorbing the rounding.

The money must not move: every test that builds a prorated payslip checks
it against what the old layout paid, ``base - round(base / days * off)``.

Unit tests drive the payslip directly (leaves inserted by SQL, as the other
payroll tests do). ``TestProratedPayPeriodFlow`` runs the real thing: the
annual leave approval chain, the definitive vacation payslip auto-confirmed
at GM final, the return confirmation, the January batch wizard, Mark as
Done, the BAS journal entry and the printed payslip.
"""
from datetime import date, datetime, time as dt_time, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import TransactionCase

PRORATED = ('BASIC', 'Travel', 'Mobile', 'COLLECTION_COMM', 'Other')
# Base divisible by 4 and not by 31, so base x off / days is never an exact
# half in a 31, 30 or 28-day month: the old and new rounding agree exactly.
WAGE, TRAVEL, MOBILE, COLL, OTHER, HRA = 4137.0, 333.0, 150.0, 275.0, 409.0, 1000.0
BASE = WAGE + TRAVEL + MOBILE + COLL + OTHER   # 5304


def _old_layout_paid(base, days_in_month, off_days):
    """What the full-month-less-deduction layout paid for these days."""
    return base - round(base / days_in_month * off_days)


class _ProratedCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        group = cls.env['resource.calendar.group'].create({
            'name': 'Prorated Period Group'})
        for day in '0123456':
            cls.env['resource.calendar.group.line'].create({
                'name': 'Work %s' % day, 'calendar_group_id': group.id,
                'dayofweek': day, 'day_period': 'full_day',
                'hour_from': 8.0, 'hour_to': 16.5,
            })
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Prorated Period Calendar', 'tz': 'Asia/Riyadh',
            'calendar_group_ids': [(4, group.id)],
        })
        cls.struct = cls.env.ref('om_hr_payroll.structure_base')
        cls.annual = cls.env['hr.leave.type'].create({
            'name': 'Annual Leave Prorated Test',
            'requires_allocation': False,
            'leave_validation_type': 'annual_multi',
            'is_annual_leave': True,
        })

    @classmethod
    def _employee(cls, name, start=date(2025, 1, 1), end=False, **amounts):
        emp = cls.env['hr.employee'].create({
            'name': name, 'resource_calendar_id': cls.calendar.id,
        })
        vals = {
            'date_version': start, 'contract_date_start': start,
            'contract_date_end': end,
            'resource_calendar_id': cls.calendar.id,
            'wage': WAGE, 'travel_allowance': TRAVEL,
            'mobile_allowance': MOBILE,
            'collection_commission_allowance': COLL,
            'other_allowance': OTHER, 'hra': HRA,
            'meal_allowance': 0.0, 'medical_allowance': 0.0,
            'struct_id': cls.struct.id,
        }
        vals.update(amounts)
        emp.current_version_id.write(vals)
        emp._compute_current_version_id()
        return emp

    def _attend(self, emp, d_from, d_to, skip=()):
        day = d_from
        while day <= d_to:
            if day not in skip:
                self.env['hr.attendance'].create({
                    'employee_id': emp.id,
                    'check_in': datetime.combine(day, dt_time(5, 0)),
                    'check_out': datetime.combine(day, dt_time(13, 30)),
                })
            day += timedelta(days=1)

    def _leave_sql(self, emp, d_from, d_to, leave_type=None, state='confirm',
                   chain='pending_dm', ret_state='not_applicable',
                   ret_date=None, eos=False):
        leave_type = leave_type or self.annual
        days = (d_to - d_from).days + 1
        eos_col = ('x_is_eos_leave' in self.env['hr.leave']._fields)
        self.env.cr.execute("""
            INSERT INTO hr_leave
                (employee_id, holiday_status_id, state,
                 request_date_from, request_date_to, date_from, date_to,
                 number_of_days, number_of_hours, x_return_state,
                 x_return_date, x_annual_approval_state,
                 create_uid, write_uid, create_date, write_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, NOW(), NOW())
            RETURNING id
        """, (emp.id, leave_type.id, state, d_from, d_to,
              datetime.combine(d_from, dt_time(5, 0)),
              datetime.combine(d_to, dt_time(13, 30)),
              days, days * 8.5, ret_state, ret_date, chain,
              self.env.uid, self.env.uid))
        leave_id = self.env.cr.fetchone()[0]
        if eos and eos_col:
            self.env.cr.execute(
                'UPDATE hr_leave SET x_is_eos_leave = TRUE WHERE id = %s',
                (leave_id,))
        self.env.invalidate_all()
        return self.env['hr.leave'].browse(leave_id)

    def _slip(self, emp, d_from, d_to, leave=None):
        vals = {
            'employee_id': emp.id, 'name': 'Prorated Test',
            'date_from': d_from, 'date_to': d_to,
            'struct_id': self.struct.id,
            'version_id': emp.current_version_id.id,
        }
        if leave:
            vals['x_leave_id'] = leave.id
        return self.env['hr.payslip'].sudo().create(vals)

    @staticmethod
    def _total(slip, code):
        return sum(slip.line_ids.filtered(
            lambda l: l.code == code).mapped('total'))

    @staticmethod
    def _wd(slip, code):
        return slip.worked_days_line_ids.filtered(lambda w: w.code == code)

    def _assert_prorated(self, slip, days_in_month, off_days, msg=''):
        """Each allowance on its own share, BASIC absorbing the rounding,
        the whole equal to the old layout to the riyal."""
        share = (days_in_month - off_days) / days_in_month
        for code, monthly in (('Travel', TRAVEL), ('Mobile', MOBILE),
                              ('COLLECTION_COMM', COLL), ('Other', OTHER)):
            self.assertEqual(self._total(slip, code), round(monthly * share),
                             '%s %s' % (msg, code))
        self.assertGreaterEqual(self._total(slip, 'BASIC'), 0, msg)
        self.assertEqual(
            sum(self._total(slip, c) for c in PRORATED),
            _old_layout_paid(BASE, days_in_month, off_days), msg)


class TestProratedPayPeriodUnit(_ProratedCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.emp = cls._employee('Prorated Unit Employee')

    # ------------------------------------------------------------------
    # The money does not move
    # ------------------------------------------------------------------

    def test_every_departure_day_pays_what_the_old_layout_paid(self):
        """31-, 30- and 28-day months, a departure on every day."""
        for month_start, days in ((date(2026, 7, 1), 31),
                                  (date(2026, 6, 1), 30),
                                  (date(2027, 2, 1), 28)):
            month_end = month_start + timedelta(days=days - 1)
            # Present every day: only the vacation is off the period.
            self._attend(self.emp, month_start, month_end)
            for first_off in range(1, days + 1):
                leave_from = month_start + timedelta(days=first_off - 1)
                with self.subTest(month=month_start, leave_from=leave_from):
                    leave = self._leave_sql(
                        self.emp, leave_from, leave_from + timedelta(days=13))
                    slip = self._slip(self.emp, month_start, month_end, leave)
                    slip.compute_sheet()
                    off = days - first_off + 1
                    self.assertEqual(self._wd(slip, 'OFF_PERIOD').number_of_days,
                                     off)
                    self.assertFalse(self._wd(slip, 'ATT_ABS'))
                    self.assertFalse(self._total(slip, 'ATTDED'))
                    self._assert_prorated(slip, days, off)
                    slip.unlink()
                    leave.sudo().unlink()

    def test_full_month_is_unchanged(self):
        self._attend(self.emp, date(2026, 7, 1), date(2026, 7, 31))
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31))
        slip.compute_sheet()
        self.assertEqual(slip.x_period_fraction, 1.0)
        self.assertFalse(self._wd(slip, 'OFF_PERIOD'))
        self.assertEqual(self._total(slip, 'BASIC'), WAGE)
        self.assertEqual(self._total(slip, 'Other'), OTHER)
        basic = slip.line_ids.filtered(lambda l: l.code == 'BASIC')
        self.assertEqual(basic.name, basic.salary_rule_id.name)

    def test_a_draft_built_before_the_change_keeps_its_figures(self):
        """Old worked days (outside-contract days as ATT_ABS, no OFF_PERIOD)
        are not regenerated on a monthly slip: full Basic, the same ATTDED,
        never both a prorated Basic and a deduction."""
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31))
        version = self.emp.current_version_id
        slip.sudo().worked_days_line_ids = [
            (0, 0, {'name': 'Attended Days', 'code': 'WORK100',
                    'number_of_days': 20, 'number_of_hours': 160,
                    'sequence': 1, 'version_id': version.id}),
            (0, 0, {'name': 'Absent Days (incl. 11 outside contract)',
                    'code': 'ATT_ABS', 'number_of_days': 11,
                    'number_of_hours': 88, 'amount': 1882, 'sequence': 2,
                    'version_id': version.id}),
            (0, 0, {'name': 'Attendance Deduction', 'code': 'ATT_DED',
                    'number_of_days': 11, 'number_of_hours': 0,
                    'amount': 1882, 'sequence': 15,
                    'version_id': version.id}),
        ]
        slip.compute_sheet()
        self.assertEqual(slip.x_period_fraction, 1.0)
        self.assertEqual(self._total(slip, 'BASIC'), WAGE)
        self.assertEqual(self._total(slip, 'ATTDED'), -1882)

    # ------------------------------------------------------------------
    # What the payslip says
    # ------------------------------------------------------------------

    def test_lines_say_what_was_earned_in_every_language(self):
        self._attend(self.emp, date(2026, 7, 1), date(2026, 7, 19))
        leave = self._leave_sql(self.emp, date(2026, 7, 20), date(2026, 8, 2))
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        basic = slip.line_ids.filtered(lambda l: l.code == 'BASIC')
        self.assertIn('4,137 for 19 of 31 days',
                      basic.with_context(lang='en_US').name)
        off = self._wd(slip, 'OFF_PERIOD')
        self.assertIn('12 days on vacation', off.name)
        langs = dict(self.env['res.lang'].get_installed())
        if 'ar_001' in langs:
            ar_name = basic.with_context(lang='ar_001').name
            self.assertIn('19', ar_name)
            self.assertNotEqual(ar_name, basic.with_context(lang='en_US').name)
            self.assertIn('4,137', ar_name)

    def test_recompute_is_idempotent(self):
        leave = self._leave_sql(self.emp, date(2026, 7, 20), date(2026, 8, 2))
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        first = {(l.code, l.name, l.total) for l in slip.line_ids}
        slip.compute_sheet()
        second = {(l.code, l.name, l.total) for l in slip.line_ids}
        self.assertEqual(first, second)
        self.assertEqual(len(self._wd(slip, 'OFF_PERIOD')), 1)

    def test_off_period_reason_follows_the_leave(self):
        Type = self.env['hr.leave.type']
        cases = [(self.annual, False, 'on vacation, paid on the vacation balance')]
        if 'is_unpaid_leave' in Type._fields:
            cases.append((Type.create({
                'name': 'Unpaid Prorated Test', 'requires_allocation': False,
                'is_unpaid_leave': True}), False, 'on unpaid leave'))
        if 'is_eos_leave' in Type._fields:
            cases.append((Type.create({
                'name': 'EOS Prorated Test', 'requires_allocation': False,
                'is_eos_leave': True}), True, 'after the last working day'))
        for i, (leave_type, eos, reason) in enumerate(cases):
            with self.subTest(reason=reason):
                emp = self._employee('Reason Employee %s' % i)
                leave = self._leave_sql(emp, date(2026, 7, 20),
                                        date(2026, 7, 31), leave_type, eos=eos)
                slip = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31),
                                  leave)
                slip.compute_sheet()
                # An end of service is dated on the last day worked: paid.
                self.assertIn('%d days %s' % (11 if eos else 12, reason),
                              self._wd(slip, 'OFF_PERIOD').name)

    # ------------------------------------------------------------------
    # Real absences stay deductions
    # ------------------------------------------------------------------

    def test_absence_before_departure_is_still_deducted(self):
        """July 5 has no punch: one absent day, deducted at the daily rate,
        listed alone in the printed breakdown. The vacation is not."""
        emp = self._employee('Absent Before Leave')
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 5),
                     skip=(date(2026, 7, 5),))
        leave = self._leave_sql(emp, date(2026, 7, 6), date(2026, 7, 31))
        slip = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        self.assertEqual(self._wd(slip, 'ATT_ABS').number_of_days, 1)
        self.assertEqual(self._wd(slip, 'OFF_PERIOD').number_of_days, 26)
        self.assertEqual(self._total(slip, 'ATTDED'), -round(BASE / 31))
        self._assert_prorated(slip, 31, 26)
        rows = slip.get_deduction_breakdown()
        self.assertEqual([r['date'] for r in rows], ['2026-07-05'])
        self.assertAlmostEqual(sum(r['deduction'] for r in rows),
                               self._wd(slip, 'ATT_DED').amount, delta=1)

    # ------------------------------------------------------------------
    # The other months with days outside the period
    # ------------------------------------------------------------------

    def test_return_month_prorates_the_days_before_the_return(self):
        emp = self._employee('Return Month Employee')
        self._leave_sql(emp, date(2026, 6, 15), date(2026, 7, 9),
                        state='validate', chain='approved',
                        ret_state='hr_confirmed', ret_date=date(2026, 7, 10))
        self._attend(emp, date(2026, 7, 10), date(2026, 7, 31))
        slip = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31))
        slip.compute_sheet()
        off = self._wd(slip, 'OFF_PERIOD')
        self.assertEqual(off.number_of_days, 9)
        self.assertIn('before the return from vacation', off.name)
        self.assertFalse(self._wd(slip, 'ATT_ABS'))
        self._assert_prorated(slip, 31, 9)
        self.assertEqual(slip.get_deduction_breakdown(), [])

    def test_joining_and_leaving_in_the_same_month(self):
        """Joined 10 Jul, left on vacation 20 Jul: one line, both reasons,
        paid 10 of 31 days."""
        emp = self._employee('Join And Leave', start=date(2026, 7, 10))
        self._attend(emp, date(2026, 7, 10), date(2026, 7, 19))
        leave = self._leave_sql(emp, date(2026, 7, 20), date(2026, 8, 2))
        slip = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        off = self._wd(slip, 'OFF_PERIOD')
        self.assertEqual(len(off), 1)
        self.assertEqual(off.number_of_days, 21)
        self.assertIn('9 days outside the contract', off.name)
        self.assertIn('12 days on vacation', off.name)
        self._assert_prorated(slip, 31, 21)
        self.assertEqual(slip.get_deduction_breakdown(), [])

    def test_departure_days_still_charge_days_outside_the_contract(self):
        """DEPARTURE_DAYS pays the days before departure in a later month;
        days there before the contract began are not paid."""
        emp = self._employee('Departure Window', start=date(2026, 7, 10))
        self._attend(emp, date(2026, 7, 10), date(2026, 7, 15))
        leave = self._leave_sql(emp, date(2026, 7, 16), date(2026, 7, 31))
        slip = self._slip(emp, date(2026, 6, 1), date(2026, 6, 30), leave)
        daily = BASE / 31
        deducted = self.env['hr.leave']._departure_days_deduction(
            leave, emp, slip, date(2026, 7, 1), date(2026, 7, 15), daily)
        self.assertEqual(deducted, round(daily * 9))

    # ------------------------------------------------------------------
    # Unpaid leave owns its days like annual leave (Dec 2026)
    # ------------------------------------------------------------------

    def _unpaid_type(self):
        return self.env['hr.leave.type'].create({
            'name': 'Unpaid Prorated Owner', 'requires_allocation': False,
            'is_unpaid_leave': True})

    def test_unpaid_leave_and_return_in_the_same_month(self):
        """Away 10-17 Jul unpaid, back 18 Jul: the settlement pays 1-9, the
        July payslip 18-31; no day is on both."""
        emp = self._employee('Unpaid Same Month')
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 9))
        leave = self._leave_sql(emp, date(2026, 7, 10), date(2026, 7, 17),
                                self._unpaid_type(), state='validate',
                                chain='approved', ret_state='hr_confirmed',
                                ret_date=date(2026, 7, 18))
        settlement = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31),
                                leave)
        settlement.compute_sheet()
        self.assertIn('22 days on unpaid leave',
                      self._wd(settlement, 'OFF_PERIOD').name)
        self.assertFalse(self._total(settlement, 'VACATION_BAL'))
        self._assert_prorated(settlement, 31, 22, 'unpaid settlement')

        self._attend(emp, date(2026, 7, 18), date(2026, 7, 31))
        july = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31))
        july.compute_sheet()
        off = self._wd(july, 'OFF_PERIOD')
        self.assertEqual(off.number_of_days, 17)
        self.assertIn('before the return from unpaid leave', off.name)
        self.assertFalse(self._wd(july, 'ATT_ABS'))
        self._assert_prorated(july, 31, 17, 'unpaid return month')

    def test_unpaid_leave_without_a_settlement_keeps_the_month_whole(self):
        """Unpaid leave 5-21 Aug, back 22 Aug, and no settlement (before Sep
        2026 unpaid leave had none, KSWCO SLIP/13329): the August payslip
        still pays 1-4 Aug from attendance and deducts the leave days."""
        emp = self._employee('Unpaid No Settlement')
        self._attend(emp, date(2026, 8, 1), date(2026, 8, 4))
        self._leave_sql(emp, date(2026, 8, 5), date(2026, 8, 21),
                        self._unpaid_type(), state='validate', chain='approved',
                        ret_state='hr_confirmed', ret_date=date(2026, 8, 22))
        self._attend(emp, date(2026, 8, 22), date(2026, 8, 31))
        aug = self._slip(emp, date(2026, 8, 1), date(2026, 8, 31))
        aug.compute_sheet()
        self.assertFalse(self._wd(aug, 'OFF_PERIOD'))
        self.assertEqual(self._wd(aug, 'WORK100').number_of_days, 14)
        self.assertEqual(self._total(aug, 'BASIC'), WAGE)

    def test_month_entirely_before_the_return_pays_nothing(self):
        """Away 20 Jun - 10 Aug, back 11 Aug: a July payslip has an empty
        window. It used to skip the off days and pay the whole month."""
        for leave_type, label in ((self.annual, 'vacation'),
                                  (self._unpaid_type(), 'unpaid leave')):
            with self.subTest(label=label):
                emp = self._employee('Whole Month Away %s' % label)
                self._leave_sql(emp, date(2026, 6, 20), date(2026, 8, 10),
                                leave_type, state='validate', chain='approved',
                                ret_state='hr_confirmed',
                                ret_date=date(2026, 8, 11))
                july = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31))
                july.compute_sheet()
                off = self._wd(july, 'OFF_PERIOD')
                self.assertEqual(off.number_of_days, 31)
                self.assertIn('before the return from %s' % label, off.name)
                self.assertTrue(self._wd(july, 'WORK100'))
                self._assert_prorated(july, 31, 31, label)
                self.assertEqual(self._total(july, 'BASIC'), 0)

    # ------------------------------------------------------------------
    # Roles, files, entries and prints
    # ------------------------------------------------------------------

    def test_payroll_officer_can_compute_a_prorated_payslip(self):
        """The Officer generates and computes monthly payslips; the labels
        are written through the value lock's system context. (Vacation
        payslips are built by the system at GM final, not by the Officer.)"""
        officer = self.env['res.users'].create({
            'name': 'Prorated Officer', 'login': 'prorated_officer',
            # HR Manager reads contract dates (every payslip needs them);
            # the payroll tier is still Officer, the one the lock narrows.
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('hr.group_hr_manager').id,
                self.env.ref('om_hr_payroll.group_hr_payroll_user').id])],
        })
        self.assertFalse(officer.has_group(
            'om_hr_payroll.group_hr_payroll_manager'))
        emp = self._employee('Officer Joiner', start=date(2026, 7, 10))
        self._attend(emp, date(2026, 7, 10), date(2026, 7, 31))
        slip = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31))
        slip.with_user(officer).compute_sheet()
        self.assertIn('22 of 31 days', slip.line_ids.filtered(
            lambda l: l.code == 'BASIC').name)
        self._assert_prorated(slip, 31, 9)

    def test_revision_of_an_old_layout_vacation_payslip_pays_nothing(self):
        """A vacation month paid before the change (full Basic, vacation
        days taken back through ATTDED) and revised after it: the revision
        rebuilds it in the new layout, and the difference is exactly 0."""
        self._attend(self.emp, date(2026, 7, 1), date(2026, 7, 19))
        leave = self._leave_sql(self.emp, date(2026, 7, 20), date(2026, 8, 2))
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        net = self._total(slip, 'NET')
        paid = sum(self._total(slip, c) for c in PRORATED)
        # Rewrite it as the old layout paid it: same NET.
        old_ded = round(BASE / 31 * 12)
        system = {'ksw_payslip_system': True}
        full = {'BASIC': WAGE, 'Travel': TRAVEL, 'Mobile': MOBILE,
                'COLLECTION_COMM': COLL, 'Other': OTHER}
        for line in slip.line_ids.filtered(lambda l: l.code in full):
            line.sudo().with_context(**system).write({
                'amount': full[line.code], 'name': line.salary_rule_id.name})
        attded = self.env['hr.salary.rule'].search(
            [('code', '=', 'ATTDED')], limit=1)
        self.env['hr.payslip.line'].sudo().with_context(**system).create({
            'slip_id': slip.id, 'salary_rule_id': attded.id,
            'category_id': attded.category_id.id, 'name': attded.name,
            'code': 'ATTDED', 'sequence': 150, 'employee_id': self.emp.id,
            'version_id': slip.version_id.id, 'amount': -old_ded,
            'quantity': 1.0, 'rate': 100.0})
        self.assertEqual(sum(self._total(slip, c) for c in full) - old_ded,
                         paid)
        slip.sudo().with_context(**system).write({'state': 'done'})

        action = slip.sudo().action_issue_revision()
        revision = self.env['hr.payslip'].browse(action['res_id'])
        revision.sudo().compute_sheet()
        self.assertEqual(revision.x_prior_net_paid, net)
        self.assertEqual(self._wd(revision, 'OFF_PERIOD').number_of_days, 12)
        self.assertEqual(self._total(revision, 'NET'), 0.0)

    def test_bank_file_figures_add_up(self):
        """WPS / Kawthar files: basic + housing + other - deductions = net."""
        leave = self._leave_sql(self.emp, date(2026, 7, 20), date(2026, 8, 2))
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        basic = self._total(slip, 'BASIC')
        hra = self._total(slip, 'HRA')
        gross = self._total(slip, 'GROSS')
        other = gross - basic - hra
        ded = -sum(l.total for l in slip.line_ids if l.category_id.code == 'DED')
        self.assertGreaterEqual(other, 0)
        self.assertEqual(basic + hra + other - ded, self._total(slip, 'NET'))

    def test_bas_journal_entry_balances(self):
        net_rule = self.env['hr.salary.rule'].search(
            [('x_bas_posting', '=', 'payable')], limit=1)
        if not net_rule:
            self.skipTest('No net-payable rule configured.')
        net_rule.sudo().x_bas_account_code = net_rule.x_bas_account_code or 'T-NET'
        leave = self._leave_sql(self.emp, date(2026, 7, 20), date(2026, 8, 2))
        run = self.env['hr.payslip.run'].sudo().create({
            'name': 'Prorated Journal', 'date_start': date(2026, 7, 1),
            'date_end': date(2026, 7, 31)})
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.payslip_run_id = run
        slip.compute_sheet()
        rows = run._bas_journal_rows()   # raises if the entry != NET
        self.assertTrue(rows)

    def test_printed_payslip(self):
        self._attend(self.emp, date(2026, 7, 1), date(2026, 7, 19))
        leave = self._leave_sql(self.emp, date(2026, 7, 20), date(2026, 8, 2))
        slip = self._slip(self.emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        html, _fmt = self.env['ir.actions.report'].sudo()._render_qweb_html(
            'om_hr_payroll.report_payslip', slip.ids)
        html = html.decode() if isinstance(html, bytes) else html
        self.assertIn('Not in This Pay Period', html)
        self.assertIn('4,137 for 19 of 31 days', html)
        self.assertNotIn('MISDAYS', html)
        self.assertNotIn('Absent Days', html)


class TestProratedPayPeriodFlow(_ProratedCommon):
    """The whole road: chain, settlement, return, January batch, done."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def user(login, *groups):
            u = cls.env['res.users'].create({
                'name': login, 'login': login, 'email': '%s@pp.test' % login,
                'group_ids': [(6, 0, [cls.env.ref('base.group_user').id]
                              + [cls.env.ref(g).id for g in groups])],
            })
            cls.env['hr.employee'].create({'name': login, 'user_id': u.id})
            return u

        cls.user_dm = user('pp_dm')
        cls.user_hr = user('pp_hr', 'KSW_annual_leave.group_annual_leave_hr')
        cls.user_gm = user('pp_gm', 'KSW_annual_leave.group_annual_leave_gm')
        cls.user_acc = user('pp_acc', 'KSW_annual_leave.group_annual_leave_acc')
        cls.user_pm = user('pp_pm', 'hr.group_hr_manager',
                           'om_hr_payroll.group_hr_payroll_manager')
        acc_emp = cls.env['hr.employee'].sudo().search(
            [('user_id', '=', cls.user_acc.id)], limit=1)
        cls.env.company.sudo().x_default_accountant_ids = [(4, acc_emp.id)]

        cls.emp = cls._employee('Prorated Flow Employee')
        cls.emp.leave_manager_id = cls.user_dm

    def _today(self, day):
        return patch.object(fields.Date, 'context_today',
                            lambda *a, **k: day)

    def test_vacation_return_and_next_month(self):
        # December: 1-19 worked, away from 20 Dec, settled on 5 Jan.
        self._attend(self.emp, date(2026, 12, 1), date(2026, 12, 19))
        leave = self._leave_sql(self.emp, date(2026, 12, 20), date(2027, 1, 2))
        steps = [('action_dm_approve', self.user_dm),
                 ('action_hr_approve', self.user_hr),
                 ('action_gm_initial_approve', self.user_gm),
                 ('action_acc_approve', self.user_acc)]
        for method, who in steps:
            getattr(leave.with_user(who).sudo(), method)()
        with self._today(date(2027, 1, 5)):
            leave.with_user(self.user_gm).sudo().action_gm_final_approve()

        vac = leave.x_vacation_payslip_id
        self.assertTrue(vac)
        self.assertEqual((vac.date_from, vac.state), (date(2026, 12, 1), 'done'))
        self.assertEqual(self._wd(vac, 'OFF_PERIOD').number_of_days, 12)
        self.assertFalse(self._wd(vac, 'ATT_ABS'))
        self.assertFalse(self._total(vac, 'ATTDED'))
        self._assert_prorated(vac, 31, 12, 'vacation payslip')
        self.assertTrue(self._total(vac, 'VACATION_BAL'))

        # Back on 3 Jan; January batch generated by the wizard.
        leave.sudo().write({'x_return_date': date(2027, 1, 3)})
        with self._today(date(2027, 1, 5)):
            leave.with_user(self.user_dm).sudo().action_confirm_return_manager()
        self.assertEqual(leave.x_return_state, 'hr_confirmed')
        self._attend(self.emp, date(2027, 1, 3), date(2027, 1, 31))

        run = self.env['hr.payslip.run'].with_user(self.user_pm).create({
            'name': 'January 2027', 'date_start': date(2027, 1, 1),
            'date_end': date(2027, 1, 31)})
        wizard = self.env['hr.payslip.employees'].with_user(
            self.user_pm).create({'employee_ids': [(6, 0, self.emp.ids)]})
        wizard.with_context(active_id=run.id).compute_sheet()
        jan = run.slip_ids.filtered(lambda s: s.employee_id == self.emp)
        self.assertEqual(len(jan), 1)
        off = self._wd(jan, 'OFF_PERIOD')
        self.assertEqual(off.number_of_days, 2)
        self.assertIn('before the return from vacation', off.name)
        self.assertFalse(self._wd(jan, 'ATT_ABS'))
        self._assert_prorated(jan, 31, 2, 'return month')

        run.with_user(self.user_pm).done_payslip_run()
        self.assertEqual(jan.state, 'done')
        self.assertEqual(self._total(jan, 'BASIC') + sum(
            self._total(jan, c) for c in PRORATED[1:]),
            _old_layout_paid(BASE, 31, 2))

    def test_leave_and_return_in_the_same_month(self):
        """Away 8-14 Jul, back late on 18 Jul, then misses 20 and 21 Jul.
        The settlement pays 1-7 Jul; the July payslip pays from the return
        (1-17 Jul off its period) and still deducts the two real absences."""
        emp = self._employee('Same Month Return')
        emp.leave_manager_id = self.user_dm
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 7))
        leave = self._leave_sql(emp, date(2026, 7, 8), date(2026, 7, 14))
        for method, who in (('action_dm_approve', self.user_dm),
                            ('action_hr_approve', self.user_hr),
                            ('action_gm_initial_approve', self.user_gm),
                            ('action_acc_approve', self.user_acc)):
            getattr(leave.with_user(who).sudo(), method)()
        with self._today(date(2026, 8, 5)):
            leave.with_user(self.user_gm).sudo().action_gm_final_approve()
        vac = leave.x_vacation_payslip_id
        self.assertEqual(vac.date_from, date(2026, 7, 1))
        self.assertEqual(self._wd(vac, 'OFF_PERIOD').number_of_days, 24)
        self.assertFalse(self._wd(vac, 'ATT_ABS'))
        self._assert_prorated(vac, 31, 24, 'settlement')

        leave.sudo().write({'x_return_date': date(2026, 7, 18)})
        with self._today(date(2026, 8, 5)):
            leave.with_user(self.user_dm).sudo().action_confirm_return_manager()
        self._attend(emp, date(2026, 7, 18), date(2026, 7, 31),
                     skip=(date(2026, 7, 20), date(2026, 7, 21)))
        july = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31))
        july.compute_sheet()
        off = self._wd(july, 'OFF_PERIOD')
        self.assertEqual(off.number_of_days, 17)
        self.assertIn('before the return from vacation', off.name)
        self.assertEqual(self._wd(july, 'ATT_ABS').number_of_days, 2)
        self.assertAlmostEqual(self._total(july, 'ATTDED'),
                               -round(BASE / 31 * 2), delta=1)
        self._assert_prorated(july, 31, 17, 'return month')
        rows = july.get_deduction_breakdown()
        self.assertEqual(sorted(r['date'] for r in rows),
                         ['2026-07-20', '2026-07-21'])

    # ------------------------------------------------------------------
    # Ported from the retired overlap / cross-month classes (Dec 2026)
    # ------------------------------------------------------------------

    def _chain(self, leave, today, penalty=0.0, ticket=0.0):
        """The five steps; HR's penalty and Accounting's ticket at their own
        step; GM final on ``today`` (the builder picks the month from it)."""
        leave.with_user(self.user_dm).sudo().action_dm_approve()
        if penalty:
            leave.sudo().write({'x_penalty_amount': penalty})
        leave.with_user(self.user_hr).sudo().action_hr_approve()
        leave.with_user(self.user_gm).sudo().action_gm_initial_approve()
        if ticket:
            leave.sudo().write({'x_flight_ticket_amount': ticket})
        leave.with_user(self.user_acc).sudo().action_acc_approve()
        with self._today(today):
            leave.with_user(self.user_gm).sudo().action_gm_final_approve()
        return leave.x_vacation_payslip_id

    def test_ticket_and_penalty_stay_on_the_settlement(self):
        emp = self._employee('Ticket And Penalty')
        emp.leave_manager_id = self.user_dm
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 9))
        leave = self._leave_sql(emp, date(2026, 7, 10), date(2026, 7, 20))
        vac = self._chain(leave, date(2026, 8, 5), penalty=500.0, ticket=2000.0)
        self.assertEqual(self._total(vac, 'FLIGHT_TICKET'), 2000.0)
        self.assertEqual(self._total(vac, 'PENALTY'), -500.0)
        self._assert_prorated(vac, 31, 22, 'settlement with ticket')

        leave.sudo().write({'x_return_date': date(2026, 7, 21)})
        with self._today(date(2026, 8, 5)):
            leave.with_user(self.user_dm).sudo().action_confirm_return_manager()
        self._attend(emp, date(2026, 7, 21), date(2026, 7, 31))
        july = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31))
        july.compute_sheet()
        self.assertFalse(self._total(july, 'FLIGHT_TICKET'))
        self.assertFalse(self._total(july, 'PENALTY'))
        self._assert_prorated(july, 31, 20, 'month after the ticket')

    def test_early_return_shortens_the_days_off(self):
        """Planned 8-25 Aug, back on 15 Aug: August pays from the 15th."""
        emp = self._employee('Early Return')
        emp.leave_manager_id = self.user_dm
        self._attend(emp, date(2026, 8, 1), date(2026, 8, 7))
        leave = self._leave_sql(emp, date(2026, 8, 8), date(2026, 8, 25))
        self._chain(leave, date(2026, 9, 5))
        leave.sudo().write({'x_return_date': date(2026, 8, 15)})
        with self._today(date(2026, 9, 5)):
            leave.with_user(self.user_dm).sudo().action_confirm_return_manager()
        self._attend(emp, date(2026, 8, 15), date(2026, 8, 31))
        aug = self._slip(emp, date(2026, 8, 1), date(2026, 8, 31))
        aug.compute_sheet()
        self.assertEqual(self._wd(aug, 'OFF_PERIOD').number_of_days, 14)
        self.assertFalse(self._wd(aug, 'ATT_ABS'))
        self._assert_prorated(aug, 31, 14, 'early return')

    def test_settlement_lands_in_the_approval_month_when_the_last_is_paid(self):
        """November already paid: approved on 5 Dec for a 20 Dec departure,
        the settlement is December's and prorates December."""
        emp = self._employee('Previous Month Paid')
        emp.leave_manager_id = self.user_dm
        nov = self._slip(emp, date(2026, 11, 1), date(2026, 11, 30))
        nov.sudo().with_context(ksw_payslip_system=True).write({'state': 'done'})
        self._attend(emp, date(2026, 12, 1), date(2026, 12, 4))
        leave = self._leave_sql(emp, date(2026, 12, 20), date(2027, 1, 2))
        vac = self._chain(leave, date(2026, 12, 5))
        self.assertEqual(vac.date_from, date(2026, 12, 1))
        self.assertEqual(self._wd(vac, 'OFF_PERIOD').number_of_days, 12)
        self._assert_prorated(vac, 31, 12, 'approval month')
