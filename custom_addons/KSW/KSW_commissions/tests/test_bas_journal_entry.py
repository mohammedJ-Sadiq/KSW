"""The month as a BAS journal entry.

What is pinned here is the shape of the voucher the accountant used to
type by hand (قيد 26007264, July 2026): a driver's commission debited to
the commissions expense account with his truck in the cost-centre column,
his loan installment credited to his own BAS advance account, and only
the remainder credited to the accrual — and the whole thing balanced.

The failure that matters most is not a wrong number, it is a *missing*
one: the accrual line is derived as the residue, so a component with no
account configured would still produce a file that adds up while paying
the employee a figure that came out of nowhere. Those cases are tested as
refusals.
"""
import base64
import io

import openpyxl

from odoo.exceptions import UserError

from .test_commission_priority_deduction import CommissionPriorityCommon


class BasJournalCommon(CommissionPriorityCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Meals is the fixture's fixed-amount component and carries no
        # accounts of its own in the catalog; give it the overtime ones so
        # the happy path has something to post.
        cls.meals.sudo().write({
            'x_bas_expense_code': '3201010006',
            'x_bas_expense_name': 'مصروفات اضافي العاملين',
            'x_bas_accrual_code': '2107010001',
            'x_bas_accrual_name': 'مصروفات مستحقة عمولات سائقين التريلات',
        })
        # The catalog's own voucher wording (set by migration) is not this
        # fixture's concern; tests that want one set it themselves.
        (cls.meals | cls.component).sudo().write({'x_bas_ref': False})
        cls.emp_a.sudo().x_loan_acc_no = '1205010385'
        cls.emp_b.sudo().x_loan_acc_no = '1205010386'
        # A second employee in the *same* department: the fixture's
        # supervisor may only record pay for his own (which is the point of
        # the scoping), so a two-employee entry needs him here.
        cls.emp_a2 = cls._employee('Sub Emp A2', cls.dept_a, 6000.0)
        cls.emp_a2.sudo().x_loan_acc_no = '1205010387'

    def _rows(self, run):
        return run._bas_journal_rows()

    def _voucher_name(self, component):
        """The component's name as the voucher writes it.

        The export builds in the voucher's language, not the session's
        (``ksw.bas.journal.voucher_lang``), so a test that compares against
        ``component.name`` is comparing against the wrong string the moment
        an Arabic translation exists.
        """
        lang = self.env['ksw.bas.journal'].voucher_lang()
        return component.with_context(lang=lang).name

    @staticmethod
    def _by_code(rows, code):
        return [r for r in rows if r['code'] == code]


class TestJournalRows(BasJournalCommon):

    def test_01_one_debit_and_one_credit_for_a_plain_month(self):
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        rows = self._rows(run)

        self.assertEqual(len(rows), 2)
        debit, credit = rows
        self.assertEqual(debit['code'], '3201010006')
        self.assertAlmostEqual(debit['debit'], 1200.0)
        self.assertFalse(debit['credit'])
        self.assertEqual(credit['code'], '2107010001')
        self.assertAlmostEqual(credit['credit'], 1200.0)
        self.assertIn(self.emp_a.name, debit['ref'])
        self.assertIn(self.emp_a.name, credit['ref'])

    def test_02_the_full_commission_first_then_the_deduction(self):
        """Gross (Oct 2026): the accrual is credited with everything he
        earned, and the installment is its own record against it."""
        self._make_pending_installment(self.emp_a, 500.0)
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        rows = self._rows(run)

        self.assertEqual([r['code'] for r in rows],
                         ['3201010006', '2107010001',
                          '2107010001', '1205010385'])
        self.assertAlmostEqual(rows[0]['debit'], 1200.0)
        self.assertAlmostEqual(rows[1]['credit'], 1200.0)
        self.assertAlmostEqual(rows[2]['debit'], 500.0)
        self.assertAlmostEqual(rows[3]['credit'], 500.0)

    def test_03_a_loan_that_eats_the_whole_month_still_shows_the_right(self):
        self._make_pending_installment(self.emp_a, 1200.0)
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        rows = self._rows(run)

        self.assertEqual([r['code'] for r in rows],
                         ['3201010006', '2107010001',
                          '2107010001', '1205010385'])
        self.assertAlmostEqual(rows[1]['credit'], 1200.0)
        self.assertAlmostEqual(rows[3]['credit'], 1200.0)

    def test_04_the_entry_balances(self):
        self._make_pending_installment(self.emp_a, 500.0)
        # Both on one batch: a scope+component+month has exactly one.
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(batch, self.emp_a, user=self.sup_a,
                    quantity=1.0, amount_override=1200.0)
        self._entry(batch, self.emp_a2, user=self.sup_a,
                    quantity=1.0, amount_override=800.0)
        run = self._approve(batch)

        rows = self._rows(run)

        self.assertAlmostEqual(sum(r['debit'] for r in rows),
                               sum(r['credit'] for r in rows), places=2)
        self.env['ksw.bas.journal'].check_balanced(rows)

    def test_05_a_drivers_truck_is_on_every_expense_line_of_his(self):
        # BAS (26009279, 26010253): trips, trip remainder and site allowance
        # alike carry the truck (COST_CENTER); the driver himself is
        # COST_CENTER2. The accrual credit carries neither.
        self.emp_a.sudo().x_bas_equipment_code = 'T166'
        self.emp_a.sudo().x_bas_driver_cost_center = 'AYAZ KHAN DURANI385'
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        rows = self._rows(run)
        expense = [r for r in rows if r['debit']]
        self.assertTrue(expense)
        for row in expense:
            self.assertEqual(row['cost_center'], 'T166', 'Meals is not flagged, BAS tags it anyway')
            self.assertEqual(row['cost_center2'], 'AYAZ KHAN DURANI385')
        for row in rows:
            if row['credit']:
                self.assertEqual((row['cost_center'], row['cost_center2'], row['cost_center3']),
                                 ('', '', ''))

        # Not a driver: nothing in the vehicle column.
        self.emp_a.sudo().x_bas_equipment_code = False
        self.assertEqual(self._rows(run)[0]['cost_center'], '')


class TestJournalDescriptions(BasJournalCommon):
    """What the line *says*: the pay type, «شهر», the month — nothing else."""

    def _month(self, run):
        Journal = self.env['ksw.bas.journal']
        return Journal.with_context(
            lang=Journal.voucher_lang()).month_label(run.period)

    def test_30_the_description_is_the_type_and_the_month(self):
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=300.0, reason='تصليح قفل باب سيارة ١٢٤')
        run = self._approve(batch)

        ref = self._rows(run)[0]['ref']

        self.assertNotIn('تصليح', ref, "the supervisor's note stays off")
        self.assertTrue(ref.startswith(self._voucher_name(self.meals)), ref)
        self.assertTrue(ref.endswith(self._month(run)), ref)

    def test_31_one_line_per_type_however_it_was_entered(self):
        """Three notes, three rows — one debit and one credit."""
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        for note, amount in (('قير 108', 100.0), ('سير 158', 200.0),
                             ('ماطور 131', 300.0)):
            self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                        amount_override=amount, reason=note)
        run = self._approve(batch)

        rows = self._rows(run)

        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(rows[0]['debit'], 600.0)
        self.assertAlmostEqual(rows[1]['credit'], 600.0)

    def test_32_the_components_voucher_wording_wins(self):
        """Split Fridays come out as one «بدل عمل ايام الجمعة» line."""
        self.meals.sudo().x_bas_ref = 'بدل عمل ايام الجمعة'
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        for note in ('جمعة 1', 'جمعة 8', 'جمعة 15'):
            self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                        amount_override=150.0, reason=note)
        run = self._approve(batch)

        rows = self._rows(run)

        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(rows[0]['debit'], 450.0)
        self.assertTrue(rows[0]['ref'].startswith('بدل عمل ايام الجمعة'))
        self.assertTrue(rows[0]['ref'].endswith(self._month(run)))

    def test_33_every_line_names_the_employee_as_bas_knows_him(self):
        """BAS's spelling, minus the number BAS appends — on all three."""
        self._make_pending_installment(self.emp_a, 500.0)
        self.emp_a.sudo().x_bas_driver_cost_center = 'عبدالله محمد700'
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        rows = self._rows(run)

        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertIn('عبدالله محمد', row['ref'])
            self.assertNotIn('700', row['ref'])
            self.assertNotIn(self.emp_a.name, row['ref'])
            self.assertTrue(row['ref'].endswith(self._month(run)), row)

    def test_33b_without_a_bas_name_his_odoo_name_is_used(self):
        self.emp_a.sudo().x_bas_driver_cost_center = False
        batch = self._commission_entry(self.emp_a, 500.0).batch_id
        run = self._approve(batch)

        self.assertIn(self.emp_a.name, self._rows(run)[0]['ref'])

    def test_34_the_voucher_is_arabic_whoever_exports_it(self):
        """An English session must still produce an Arabic voucher."""
        arabic = self.env['res.lang'].sudo().search(
            [('code', '=like', 'ar%'), ('active', '=', True)], limit=1)
        if not arabic:
            self.skipTest('no Arabic language installed on this database')
        self.meals.with_context(lang=arabic.code).sudo().name = 'الوجبات'
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=300.0, reason='')
        run = self._approve(batch)

        rows = run.with_context(lang='en_US')._bas_journal_rows()

        self.assertIn('الوجبات', rows[0]['ref'])


class TestWholeRiyals(BasJournalCommon):
    """The transfer and the journal carry no halalas."""

    def test_40_a_types_total_is_rounded_half_up(self):
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        for amount in (100.25, 100.25):
            self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                        amount_override=amount)
        run = self._approve(batch)

        line = run.line_ids.filtered(lambda l: l.employee_id == self.emp_a)
        self.assertEqual(line.earnings, 201.0, '200.50 rounds up')
        self.assertEqual(line.net_payable, 201.0)
        self.assertEqual(self._rows(run)[0]['debit'], 201.0)

    def test_41_register_and_journal_agree_after_rounding(self):
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=333.33)
        self._entry(batch, self.emp_a2, user=self.sup_a, quantity=1.0,
                    amount_override=666.67)
        run = self._approve(batch)

        rows = self._rows(run)  # would refuse on a mismatch

        self.assertEqual(sorted(run.line_ids.mapped('earnings')),
                         [333.0, 667.0])
        for row in rows:
            self.assertEqual(row['debit'] + row['credit'],
                             int(row['debit'] + row['credit']), row)

    def test_42_a_fractional_installment_is_settled_to_the_riyal(self):
        self._make_pending_installment(self.emp_a, 87.5)
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        line = run.line_ids.filtered(lambda l: l.employee_id == self.emp_a)
        self.assertEqual(line.loan_offset, 87.0)
        self.assertEqual(line.net_payable, 1113.0)

    def test_43_batch_department_and_register_agree(self):
        """The three totals a GM sees are one figure, not three."""
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        for emp, amount in ((self.emp_a, 100.25), (self.emp_a, 100.25),
                            (self.emp_a2, 50.4)):
            self._entry(batch, emp, user=self.sup_a, quantity=1.0,
                        amount_override=amount)
        run = self._approve(batch)

        # 200.50 → 201, 50.40 → 50
        self.assertEqual(batch.total_amount, 251.0)
        self.assertEqual(batch.submission_id.total_amount, 251.0)
        # Read as the GM: company-wide totals are not the supervisor's.
        self.assertEqual(run.with_user(self.gm).total_earnings, 251.0)


class TestJournalRefusals(BasJournalCommon):

    def test_10_component_without_an_account_is_named(self):
        self.meals.sudo().x_bas_expense_code = False
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        with self.assertRaises(UserError) as caught:
            self._rows(run)
        # Named in the voucher's language, like every other word on it.
        self.assertIn(self._voucher_name(self.meals), str(caught.exception))

    def test_11_employee_without_a_loan_account_is_named(self):
        self.emp_a.sudo().x_loan_acc_no = False
        self._make_pending_installment(self.emp_a, 500.0)
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        with self.assertRaises(UserError) as caught:
            self._rows(run)
        self.assertIn(self.emp_a.name, str(caught.exception))

    def test_12_a_register_figure_its_entries_do_not_explain(self):
        """A hand-corrected register line has no accounts to post to."""
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)
        run.line_ids.sudo().write({'earnings': 5000.0})

        with self.assertRaises(UserError) as caught:
            self._rows(run)
        self.assertIn(self.emp_a.name, str(caught.exception))


class TestJournalWorkbook(BasJournalCommon):

    def _sheet(self, run):
        data = run._bas_journal_workbook()
        return openpyxl.load_workbook(io.BytesIO(data)).active

    def test_20_the_layout_is_the_one_bas_exports(self):
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        sheet = self._sheet(run)

        # Row 1 empty, the keys on row 2 (BAS's nine, then COST_CENTER2/3), data from row 3.
        self.assertTrue(all(c.value is None for c in sheet[1]))
        self.assertEqual(
            [c.value for c in sheet[2]],
            ['number', 'fdate', 'fcode', 'fname', 'amount', 'tamount',
             'ref', 'remark', 'cost_Center', 'cost_Center2', 'cost_Center3'])
        self.assertTrue(sheet.sheet_view.rightToLeft)

        # No number given: the column is blank.
        self.assertEqual(sheet.cell(3, 1).value.strip(), '')
        # Period end, not the day it was exported.
        self.assertEqual(sheet.cell(3, 2).value.strip(), '31/03/2029')
        # Codes are numbers, text is padded, an empty cell is two spaces.
        self.assertEqual(sheet.cell(3, 3).value, 3201010006)
        self.assertEqual(sheet.cell(3, 4).value,
                         ' مصروفات اضافي العاملين ')
        self.assertEqual(sheet.cell(3, 5).value, 1200.0)
        self.assertEqual(sheet.cell(3, 6).value, '  ')
        self.assertEqual(sheet.cell(3, 8).value, '  ')

    def test_21_the_export_wizard_offers_it(self):
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        wizard = self.env['ksw.commission.bank.export.wizard'].sudo().create({
            'run_id': run.id, 'export_mode': 'journal_entry',
            'journal_number': '26007264'})
        action = wizard.action_export()

        attachment = self.env['ir.attachment'].browse(
            int(action['url'].split('/web/content/')[1].split('?')[0]))
        self.assertTrue(attachment.name.startswith('JournalEntry_'))
        sheet = openpyxl.load_workbook(
            io.BytesIO(base64.b64decode(attachment.datas))).active
        self.assertEqual(sheet.cell(2, 1).value, 'number')
        # The number he typed, on every line, as a number.
        self.assertEqual(
            {sheet.cell(r, 1).value for r in range(3, sheet.max_row + 1)},
            {26007264})

    def test_22_the_wizard_asks_for_the_journal_number(self):
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        run = self._approve(batch)

        wizard = self.env['ksw.commission.bank.export.wizard'].sudo().create({
            'run_id': run.id, 'export_mode': 'journal_entry'})
        with self.assertRaises(UserError):
            wizard.action_export()


class TestOneOrder(BasJournalCommon):
    """The bank Excel and the journal are read side by side."""

    def test_50_journal_and_excel_list_people_in_the_same_order(self):
        # A leading space and lower case: a plain sort puts " zed" first
        # and "abe" last.
        self.emp_a.sudo().name = ' zed Driver'
        self.emp_a2.sudo().name = 'abe Driver'
        emp_c = self._employee('Bob Driver', self.dept_a, 6000.0)
        emp_c.sudo().x_loan_acc_no = '1205010388'
        for emp in (self.emp_a, self.emp_a2, emp_c):
            emp.sudo().x_bas_driver_cost_center = False
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        for emp in (self.emp_a, self.emp_a2, emp_c):
            self._entry(batch, emp, user=self.sup_a, quantity=1.0,
                        amount_override=100.0)
        run = self._approve(batch)

        journal = [r['ref'] for r in self._rows(run) if r['debit']]
        wizard = self.env['ksw.commission.bank.export.wizard'].sudo().create(
            {'run_id': run.id, 'export_mode': 'journal_entry'})
        book = openpyxl.Workbook()
        wizard._make_comm_summary_excel(book, run.line_ids)
        excel = [row[0].value for row in
                 book['Commission Summary'].iter_rows(min_row=2)]

        self.assertEqual([n.strip() for n in excel],
                         ['abe Driver', 'Bob Driver', 'zed Driver'])
        for name, ref in zip(excel, journal):
            self.assertIn(name.strip(), ref)

    def test_51_department_by_department_in_the_pages_order(self):
        """By Department first, name second — as the run's page lists them."""
        self.emp_a.sudo().name = 'Zed In A'
        self.emp_b.sudo().name = 'Abe In B'
        self.emp_b.sudo().x_loan_acc_no = '1205010386'
        for emp in (self.emp_a, self.emp_b):
            emp.sudo().x_bas_driver_cost_center = False
        batch_a = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(batch_a, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=100.0)
        batch_b = self._batch(self.sup_b, self.dept_b, component=self.meals)
        self._entry(batch_b, self.emp_b, user=self.sup_b, quantity=1.0,
                    amount_override=100.0)
        batch_b.submission_id.sudo().action_submit()
        self._acc_check(batch_b.submission_id)
        run = self._approve(batch_a)

        order = [l.employee_id for l in run.line_ids._export_sorted()]
        self.assertEqual(order, [self.emp_a, self.emp_b],
                         'Sub Dept A before Sub Dept B, whatever the names')
        journal = [r['ref'] for r in self._rows(run) if r['debit']]
        self.assertIn('Zed In A', journal[0])
        self.assertIn('Abe In B', journal[1])


class TestVoucherDetail(BasJournalCommon):
    """Same description, same accounts: one line, one column."""

    def _two_types(self):
        for component in (self.component, self.meals):
            component.sudo().write({
                'x_bas_ref': 'بدل عمل اضافي',
                'x_bas_expense_code': '3201010006',
                'x_bas_expense_name': 'مصروفات اضافي العاملين',
                'x_bas_accrual_code': '2107010001',
                'x_bas_accrual_name': 'مصروفات مستحقة',
            })
        overtime = self._batch(self.sup_a, self.dept_a)
        self._entry(overtime, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=300.0)
        meals = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(meals, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=200.0)
        return self._approve(meals)

    def test_60_one_line_for_types_described_alike(self):
        run = self._two_types()

        debits = [r for r in self._rows(run) if r['debit']]

        self.assertEqual(len(debits), 1)
        self.assertEqual(debits[0]['debit'], 500.0)
        self.assertTrue(debits[0]['ref'].startswith('بدل عمل اضافي'))

    def test_61_the_excel_summary_itemises_like_the_journal(self):
        self.meals.sudo().x_bas_ref = 'وجبات'
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=200.5)
        run = self._approve(batch)

        wizard = self.env['ksw.commission.bank.export.wizard'].sudo().create(
            {'run_id': run.id, 'export_mode': 'journal_entry'})
        book = openpyxl.Workbook()
        wizard._make_comm_summary_excel(book, run.line_ids)
        sheet = book['Commission Summary']
        headers = [c.value for c in sheet[1]]
        row = [c.value for c in sheet[2]]

        self.assertIn('وجبات', headers)
        self.assertNotIn('Unitemised', headers)
        self.assertEqual(row[headers.index('وجبات')], 201.0)
        self.assertEqual(row[headers.index('Total Earnings')], 201.0)

    def test_62_one_column_for_one_description_across_accounts(self):
        """Meals and location allowance are both «بدل موقع»: one column,
        but two journal lines, because their accounts differ."""
        self.meals.sudo().x_bas_ref = 'بدل موقع'
        self.component.sudo().write({
            'x_bas_ref': 'بدل موقع',
            'x_bas_expense_code': '3201010005',
            'x_bas_expense_name': 'بدل موقع',
            'x_bas_accrual_code': '2107010001',
            'x_bas_accrual_name': 'مصروفات مستحقة',
        })
        location = self._batch(self.sup_a, self.dept_a)
        self._entry(location, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=300.0)
        meals = self._batch(self.sup_a, self.dept_a, component=self.meals)
        self._entry(meals, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=200.0)
        run = self._approve(meals)

        debits = [r for r in self._rows(run) if r['debit']]
        self.assertEqual(sorted(r['code'] for r in debits),
                         ['3201010005', '3201010006'])

        wizard = self.env['ksw.commission.bank.export.wizard'].sudo().create(
            {'run_id': run.id, 'export_mode': 'journal_entry'})
        book = openpyxl.Workbook()
        wizard._make_comm_summary_excel(book, run.line_ids)
        headers = [c.value for c in book['Commission Summary'][1]]
        row = [c.value for c in book['Commission Summary'][2]]
        self.assertEqual(headers.count('بدل موقع'), 1)
        self.assertEqual(row[headers.index('بدل موقع')], 500.0)
