"""Send Early… — some employees, some days, one sub-batch, one button.

Send Early… on a batch opens the department's Submit to GM dialog on its
default. The supervisor picks the days, the reason and the employees and
presses Send to GM: one sub-batch takes their rows in every component,
Driver Trips is imported for the picked drivers and those days only, and
it goes to the General Manager.

The batch's own import afterwards fills only the days no sub-batch covered,
one row per uncovered stretch; the free allowance and the tier bands are
cut to the days a row covers. Anything that still pays an employee twice
for the same thing is flagged, never blocked.
"""
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError

from .test_sub_batch import SubBatchCommon


class SendEarlyCommon(SubBatchCommon):

    def setUp(self):
        super().setUp()
        self.trips = self.env.ref('KSW_commissions.pay_component_driver_trips')
        self.env['ksw.site']._trip_settings().sudo() \
            .required_trips_full_month = 62
        self.driver_1 = self._driver('Trip Driver One', 'DRIVER ONE')
        self.driver_2 = self._driver('Trip Driver Two', 'DRIVER TWO')
        self.driver_3 = self._driver('Trip Driver Three', 'DRIVER THREE')
        self.trips_batch = self._batch(
            self.sup_a, self.dept_a, component=self.trips)
        # Mutable, so built here and not in setUpClass.
        self.bas_calls = []
        self.bas_empty = False

    def _driver(self, name, cost_centre):
        emp = self._employee(name, self.dept_a, 5000.0)
        emp.sudo().x_bas_driver_cost_center = cost_centre
        return emp

    def _patched(self):
        """BAS stub: 30 loads per driver per 16 days, scaled to the days
        asked — so the windows are really exercised."""
        test = self

        def fake(batch, date_from, date_to):
            test.bas_calls.append((date_from, date_to))
            if test.bas_empty:
                return {}
            loads = round(30 * (date_to - date_from).days / 16.0)
            return {
                key: {'loads': loads, 'mult': float(loads), 'missing': 0,
                      'new_basis': loads, 'equip': 'T1', 'raw_cc': key}
                for key in ('driver one', 'driver two', 'driver three')
            }
        return patch.object(
            type(self.env['ksw.pay.batch']), '_bas_fetch_orood',
            autospec=True, side_effect=fake)

    def _dialog(self, batch, date_from=None, date_to=None):
        """Press Send Early… the way the button does: it opens the
        department's Submit to GM dialog on its default."""
        action = batch.with_user(self.sup_a).action_send_early()
        self.assertEqual(action['res_model'], 'ksw.pay.submit.wizard')
        wizard = self.env['ksw.pay.submit.wizard'].with_user(
            self.sup_a).browse(action['res_id'])
        wizard.note = 'Annual leave'
        self.assertEqual(wizard.mode, 'early')
        if date_from:
            wizard.date_from = date_from
        if date_to:
            wizard.date_to = date_to
        return wizard

    def _send(self, batch, employees, date_from=None, date_to=None,
              check=True):
        """Send Early… and, unless ``check`` is False, Accounting's check
        straight after — so the sub-batch is the GM's, as these tests
        assumed before Accounting had a step (Nov 2026)."""
        wizard = self._dialog(batch, date_from, date_to)
        wizard.employee_ids = [(6, 0, employees.ids)]
        with self._patched():
            action = wizard.action_confirm()
        sub = self.env['ksw.pay.sub.batch'].browse(
            action['params']['next']['res_id'])
        if check:
            self._acc_check(sub)
        return sub

    def _import_batch(self, batch=None):
        with self._patched():
            return (batch or self.trips_batch).with_user(
                self.sup_a).action_import()

    def _rows(self, employee, batch=None):
        return (batch or self.trips_batch).sudo().entry_ids.filtered(
            lambda e: e.employee_id == employee)


class TestSendEarly(SendEarlyCommon):

    def test_01_dialog_defaults_to_the_whole_of_a_future_month(self):
        wizard = self._dialog(self.ot)
        self.assertEqual(wizard.date_from, date(2029, 3, 1))
        self.assertEqual(wizard.date_to, date(2029, 3, 31))

    def test_02_one_button_sends_only_rows_inside_the_days(self):
        late = self._entry(self.ot, self.emp_a, user=self.sup_a,
                           date='2029-03-20')
        sub = self._send(self.ot, self.emp_a, '2029-03-01', '2029-03-12')
        self.assertEqual(sub.state, 'submitted')
        # Every component's rows in the days; a monthly allowance has no
        # day and always comes with its employee.
        self.assertEqual(sub.entry_ids, self.ot_a | self.meal_a)
        self.assertFalse(late.x_sub_batch_id)
        self.assertEqual(self.ot.state, 'draft')

    def test_03_the_picker_offers_the_components_people(self):
        """Opened from a component batch, the picker lists who has entries
        in that component — not the whole department (SUB00007, KSWCO Oct
        2026). Whoever is picked still goes with every component."""
        wizard = self._dialog(self.meals_batch)
        self.assertIn(self.emp_a, wizard.allowed_employee_ids)
        self.assertNotIn(self.emp_a2, wizard.allowed_employee_ids)
        self.assertNotIn(self.driver_1, wizard.allowed_employee_ids)
        # The Driver Trips batch offers whom it can import.
        self.assertIn(self.driver_1,
                      self._dialog(self.trips_batch).allowed_employee_ids)
        # Days with nothing typed in them leave nobody from Overtime.
        wizard = self._dialog(self.ot)
        self.assertIn(self.emp_a2, wizard.allowed_employee_ids)
        self._entry(self.ot, self.emp_a2, user=self.sup_a, date='2029-03-20')
        wizard.write({'date_from': '2029-03-02', 'date_to': '2029-03-05'})
        self.assertNotIn(self.emp_a2, wizard.allowed_employee_ids)

    def test_04_one_employee_in_two_components_is_one_sub_batch(self):
        """KSWCO, Hafiz: three components made three sub-batches."""
        sub = self._send(self.ot, self.emp_a)
        self.assertFalse(sub.batch_id)
        self.assertEqual(sub.entry_ids, self.ot_a | self.meal_a)
        self.assertEqual(self.submission.sub_batch_ids, sub)

    def test_05_days_outside_the_month_leave_nothing_behind(self):
        before = self.env['ksw.pay.sub.batch'].sudo().search_count([])
        with self.assertRaises(ValidationError):
            self._send(self.ot, self.emp_a, '2029-03-10', '2029-04-02')
        self.assertEqual(
            self.env['ksw.pay.sub.batch'].sudo().search_count([]), before)

    def test_06_again_in_the_same_month_after_approval(self):
        first = self._send(self.ot, self.emp_a, '2029-03-01', '2029-03-03')
        self._acc_check(first)
        first.with_user(self.gm).action_approve()
        self._entry(self.ot, self.emp_a, user=self.sup_a, date='2029-03-06')
        second = self._send(self.ot, self.emp_a, '2029-03-04', '2029-03-07')
        self.assertEqual(second.state, 'submitted')
        self.assertEqual(first.state, 'approved')

    def test_07_no_sub_batch_without_a_department_month(self):
        with self.assertRaises(UserError):
            self.env['ksw.pay.sub.batch'].with_user(self.sup_a).create({
                'employee_ids': [(6, 0, self.emp_a.ids)],
            })

    def test_08_another_departments_supervisor_cannot_send(self):
        with self.assertRaises(UserError):
            self.ot.with_user(self.sup_b).action_send_early()


class TestOverlapWarning(SendEarlyCommon):

    def test_10_same_allowance_early_and_again_in_the_batch(self):
        sub = self._send(self.meals_batch, self.emp_a)
        again = self._entry(self.meals_batch, self.emp_a, user=self.sup_a)
        self.assertIn(sub.name, again.x_overlap_note)
        self.assertIn('the component itself', self.meal_a.x_overlap_note)
        self.assertEqual(self.meals_batch.x_overlap_count, 2)
        self.assertEqual(sub.x_overlap_count, 1)

    def test_11_overtime_on_other_days_is_not_a_double(self):
        sub = self._send(self.ot, self.emp_a, '2029-03-01', '2029-03-03')
        other_day = self._entry(self.ot, self.emp_a, user=self.sup_a,
                                date='2029-03-20')
        self.assertFalse(other_day.x_overlap_note)
        same_day = self._entry(self.ot, self.emp_a, user=self.sup_a,
                               date='2029-03-01')
        self.assertIn(sub.name, same_day.x_overlap_note)

    def test_12_a_warning_never_blocks(self):
        sub = self._send(self.meals_batch, self.emp_a)
        self._acc_check(sub)
        sub.with_user(self.gm).action_approve()
        self._entry(self.meals_batch, self.emp_a, user=self.sup_a)
        second = self._send(self.meals_batch, self.emp_a)
        self.assertEqual(second.state, 'submitted')
        self.assertTrue(second.x_overlap_count)


class TestSendEarlyTrips(SendEarlyCommon):

    def test_20_picked_drivers_imported_for_the_days_and_sent(self):
        sub = self._send(self.trips_batch, self.driver_1 | self.driver_2,
                         '2029-03-16', '2029-03-31')
        self.assertEqual(sub.state, 'submitted')
        rows = self.trips_batch.sudo().entry_ids
        self.assertEqual(rows.employee_id, self.driver_1 | self.driver_2)
        self.assertEqual(self.bas_calls,
                         [(date(2029, 3, 16), date(2029, 4, 1))])
        for row in rows:
            self.assertEqual((row.x_window_from, row.x_window_to),
                             (date(2029, 3, 16), date(2029, 3, 31)))
            self.assertEqual(row.x_sub_batch_id, sub)
            self.assertEqual(row.state, 'submitted')
        self.assertEqual(sub.sudo().employee_ids,
                         self.driver_1 | self.driver_2)

    def test_21_allowance_and_bands_are_cut_to_the_days(self):
        self._send(self.trips_batch, self.driver_1,
                   '2029-03-16', '2029-03-31')
        row = self._rows(self.driver_1)
        # 16 of 31 days, nothing recorded: 62 × 16/31 = 32 required.
        self.assertEqual(row.threshold_qty, 32.0)
        self.assertAlmostEqual(row._band_scale(), 16 / 31.0)
        _rate, cut = self.trips._resolve_tiered(
            row.quantity, threshold=row.threshold_qty,
            band_scale=row._band_scale())
        self.assertAlmostEqual(row.amount, cut, places=2)

    def test_22_batch_import_fills_only_the_uncovered_days(self):
        self._send(self.trips_batch, self.driver_1,
                   '2029-03-16', '2029-03-31')
        self.bas_calls.clear()
        self._import_batch()
        mine = self._rows(self.driver_1)
        self.assertEqual(len(mine), 2)
        rest = mine.filtered(lambda e: not e.x_sub_batch_id)
        self.assertEqual((rest.x_window_from, rest.x_window_to),
                         (date(2029, 3, 1), date(2029, 3, 15)))
        self.assertFalse(mine.filtered('x_overlap_note'))
        whole = self._rows(self.driver_2)
        self.assertEqual((whole.x_window_from, whole.x_window_to),
                         (date(2029, 3, 1), date(2029, 3, 31)))
        self.assertIn((date(2029, 3, 1), date(2029, 3, 16)), self.bas_calls)

    def test_23_an_earlier_whole_month_row_is_trimmed_not_doubled(self):
        """KSWCO PB000157 (Nov 2026): the whole-month row stayed beside
        SUB00010's, the same loads with a full month's allowance (22.80
        next to 572.00). The sub-batch import removes it now; the batch's
        next import rebuilds only the days nobody has handed over."""
        self._import_batch()
        whole = self._rows(self.driver_1)
        sub = self._send(self.trips_batch, self.driver_1,
                         '2029-03-16', '2029-03-31')
        self.assertFalse(whole.exists())
        self.assertEqual(self._rows(self.driver_1).x_sub_batch_id, sub)
        self._import_batch()
        mine = self._rows(self.driver_1)
        self.assertEqual(len(mine), 2)
        rest = mine.filtered(lambda e: not e.x_sub_batch_id)
        self.assertEqual(rest.x_window_to, date(2029, 3, 15))
        self.assertFalse(mine.filtered('x_overlap_note'))

    def test_23b_a_batch_row_inside_the_days_is_refreshed_not_doubled(self):
        self._import_batch()
        imported = self._rows(self.driver_1)
        self.assertEqual(len(imported), 1)
        sub = self._send(self.trips_batch, self.driver_1)
        mine = self._rows(self.driver_1)
        self.assertEqual(mine, imported)
        self.assertEqual(mine.x_sub_batch_id, sub)
        self.assertEqual(mine.state, 'submitted')

    def test_24_everything_covered_means_nothing_to_import(self):
        self._send(self.trips_batch, self.driver_1)
        self._import_batch()
        self.assertEqual(len(self._rows(self.driver_1)), 1)
        self.assertIn('covered_by_sub_batch',
                      self.trips_batch.skip_line_ids.mapped('line_type'))

    def test_25_a_driver_outside_his_reach_is_refused(self):
        outsider = self._employee('Other Dept Driver', self.dept_b, 4000.0)
        outsider.sudo().x_bas_driver_cost_center = 'DRIVER ONE'
        wizard = self._dialog(self.trips_batch)
        self.assertNotIn(outsider, wizard.allowed_employee_ids)
        wizard.sudo().employee_ids = [(6, 0, outsider.ids)]
        with self.assertRaises(UserError), self._patched():
            wizard.action_confirm()

    def test_26_a_driver_with_nothing_typed_is_offered(self):
        wizard = self._dialog(self.trips_batch)
        self.assertIn(self.driver_1, wizard.allowed_employee_ids)
        self.assertFalse(self.driver_1 in self.ot.sudo().entry_ids.employee_id)

    def test_27_nothing_in_bas_sends_nothing_and_leaves_nothing(self):
        self.bas_empty = True
        before = self.env['ksw.pay.sub.batch'].sudo().search_count([])
        with self.assertRaises(UserError):
            self._send(self.trips_batch, self.driver_1)
        self.assertEqual(
            self.env['ksw.pay.sub.batch'].sudo().search_count([]), before)
        self.assertFalse(self.trips_batch.entry_ids)

    def test_28_a_returned_trips_sub_batch_imports_again(self):
        sub = self._send(self.trips_batch, self.driver_1,
                         '2029-03-16', '2029-03-31')
        self._review(sub, 'review', self.driver_1, reason='BAS was wrong')
        self.assertEqual(sub.state, 'returned')
        self.assertTrue(sub.with_user(self.sup_a).x_can_reimport)
        with self._patched():
            sub.with_user(self.sup_a).action_reimport()
        self.assertEqual(len(self._rows(self.driver_1)), 1)
        sub.with_user(self.sup_a).action_submit()
        self._acc_check(sub)
        self.assertEqual(sub.state, 'submitted')


class TestSubmitToGmTrips(SendEarlyCommon):
    """The department's Submit to GM sends a driver early across every
    component: his trips imported for the days, his typed rows with them."""

    def _early(self, employees, date_from='2029-03-01', date_to='2029-03-15'):
        wizard = self._wizard()
        wizard.write({'employee_ids': [(6, 0, employees.ids)],
                      'note': 'Annual leave', 'date_from': date_from,
                      'date_to': date_to})
        with self._patched():
            wizard.action_confirm()
        return self.submission.sub_batch_ids

    def test_40_trips_and_typed_rows_go_together(self):
        ot_row = self._entry(self.ot, self.driver_1, user=self.sup_a)
        subs = self._early(self.driver_1)
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs.entry_ids.batch_id, self.ot | self.trips_batch)
        trips = self._rows(self.driver_1)
        self.assertEqual((trips.x_window_from, trips.x_window_to),
                         (date(2029, 3, 1), date(2029, 3, 15)))
        self.assertEqual(trips.state, 'submitted')
        self.assertEqual(ot_row.state, 'submitted')
        self.assertEqual(self.trips_batch.state, 'draft')
        self.assertEqual(self.submission.state, 'draft')

    def test_41_nothing_in_bas_still_sends_his_typed_rows(self):
        self.bas_empty = True
        ot_row = self._entry(self.ot, self.driver_1, user=self.sup_a)
        subs = self._early(self.driver_1)
        self.assertEqual(subs.entry_ids, ot_row)
        self.assertEqual(ot_row.state, 'submitted')
        self.assertFalse(self.trips_batch.sudo().entry_ids)

    def test_42_trips_imported_later_join_the_open_sub_batch(self):
        """KSWCO SUB00016: the driver went into a sub-batch with his typed
        rows before the Trips batch had any; its import afterwards made one
        whole-month row that never fitted the sub-batch's days, and Send
        Early hid him as already sent. The import cuts his sub-batch's
        days into their own row, which joins it."""
        self.bas_empty = True
        ot_row = self._entry(self.ot, self.driver_1, user=self.sup_a)
        wizard = self._wizard()
        wizard.write({'employee_ids': [(6, 0, self.driver_1.ids)],
                      'note': 'Sponsorship transfer',
                      'date_from': '2029-03-01', 'date_to': '2029-03-15'})
        with self._patched():
            wizard.action_add()
        sub = self.submission.sub_batch_ids
        self.assertEqual(sub.state, 'draft')
        self.assertEqual(sub.entry_ids, ot_row)
        # Send Early on Trips names the way out instead of an empty picker.
        hint = self._dialog(self.trips_batch, '2029-03-01',
                            '2029-03-15').batch_hint
        self.assertIn('press Import', hint)
        self.assertIn(self.driver_1.name, hint)
        self.bas_empty = False
        self._import_batch()
        rows = self._rows(self.driver_1).sorted('x_window_from')
        self.assertEqual(
            [(r.x_window_from, r.x_window_to) for r in rows],
            [(date(2029, 3, 1), date(2029, 3, 15)),
             (date(2029, 3, 16), date(2029, 3, 31))])
        self.assertEqual(rows[0].x_sub_batch_id, sub)
        self.assertFalse(rows[1].x_sub_batch_id)
        # A driver in no sub-batch keeps one row for the month.
        self.assertEqual(len(self._rows(self.driver_2)), 1)
        # Importing again refreshes the same two rows.
        self._import_batch()
        self.assertEqual(self._rows(self.driver_1), rows)


class TestEditSubBatchDays(SendEarlyCommon):
    """Its creator, or a system administrator, corrects the days of a
    sub-batch still being prepared; the trips follow the new days."""

    def _prepared(self):
        wizard = self._wizard()
        wizard.write({'employee_ids': [(6, 0, self.driver_1.ids)],
                      'note': 'Sponsorship transfer',
                      'date_from': '2029-03-01', 'date_to': '2029-03-24'})
        with self._patched():
            wizard.action_add()
        sub = self.submission.sub_batch_ids
        self.assertEqual(sub.state, 'draft')
        return sub

    def test_50_creator_shortens_the_days_and_trips_follow(self):
        sub = self._prepared()
        self.assertTrue(sub.with_user(self.sup_a).x_can_edit_dates)
        with self._patched():
            sub.with_user(self.sup_a).date_to = '2029-03-19'
        trips = self._rows(self.driver_1).filtered('x_sub_batch_id')
        self.assertEqual(len(trips), 1)
        self.assertEqual((trips.x_window_from, trips.x_window_to),
                         (date(2029, 3, 1), date(2029, 3, 19)))
        # Nothing left behind on the old days.
        self.assertFalse(self._rows(self.driver_1) - trips)

    def test_51_a_system_administrator_may_too(self):
        sub = self._prepared()
        admin = self._user('sub_sysadmin', 'base.group_system')
        admin.sudo().group_ids = [(4, self.env.ref(
            'KSW_commissions.group_commission_officer').id)]
        self.assertTrue(sub.with_user(admin).x_can_edit_dates)
        with self._patched():
            sub.with_user(admin).date_to = '2029-03-19'
        self.assertEqual(sub.date_to, date(2029, 3, 19))

    def test_52_nobody_else_and_not_once_sent(self):
        sub = self._prepared()
        self.assertFalse(sub.with_user(self.gm).x_can_edit_dates)
        with self.assertRaises(UserError):
            sub.with_user(self.gm).date_to = '2029-03-19'
        with self._patched():
            sub.with_user(self.sup_a).action_submit()
        self.assertFalse(sub.with_user(self.sup_a).x_can_edit_dates)
        with self.assertRaises(UserError):
            sub.with_user(self.sup_a).date_to = '2029-03-19'


class TestSentBeforeTheTrips(SendEarlyCommon):
    """KSWCO SUB00021 (19 Dec 2026): a driver sent early with his allowance,
    then his Driver Trips imported and Send Early pressed again. The dialog
    told him to press Import (which cannot reach a handed-over sub-batch),
    and the refusal gave no reason."""

    def test_60_hint_and_refusal_name_the_sub_batch(self):
        # The Trips batch did not exist yet when he was sent (PB000221 was
        # made a minute after SUB00021).
        self.trips_batch.sudo().unlink()
        self._entry(self.ot, self.driver_1, user=self.sup_a, date='2029-03-02')
        sub = self._send(self.ot, self.driver_1, '2029-03-01', '2029-03-16',
                         check=False)
        self.assertEqual(sub.state, 'checking')
        self.trips_batch = self._batch(self.sup_a, self.dept_a, component=self.trips)
        self._import_batch()
        wizard = self._dialog(self.trips_batch, '2029-03-01', '2029-03-16')
        self.assertNotIn(self.driver_1, wizard.allowed_employee_ids)
        self.assertIn(sub.name, wizard.batch_hint)
        self.assertIn('returns it to you', wizard.batch_hint)
        self.assertNotIn('their days go into it', wizard.batch_hint)
        wizard.employee_ids = [(6, 0, self.driver_1.ids)]
        with self._patched(), self.assertRaises(UserError) as err:
            wizard.action_confirm()
        self.assertIn(sub.name, str(err.exception))
        self.assertIn('ask them to return it', str(err.exception))
