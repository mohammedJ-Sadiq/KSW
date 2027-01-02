from datetime import datetime
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestItemMovement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Import = cls.env['ksw.bas.gl.import']
        cls.cc_root = Import._cost_centre_root_plan()
        cls.emp_root = Import._employee_root_plan()
        Account = cls.env['account.analytic.account']
        cls.vehicle = Account.create({
            'name': 'T-TEST-197', 'code': 'ZZ901', 'x_bas_code': 'ZZ901',
            'plan_id': cls.cc_root.id})
        cls.driver_main = Account.create({
            'name': 'TEST DRIVER 1365', 'code': 'ZZ902', 'x_bas_code': 'ZZ902',
            'plan_id': cls.cc_root.id})
        cls.driver_emp = Account.create({
            'name': 'TEST DRIVER 1365', 'code': 'ZZ902', 'x_bas_code': 'ZZ902',
            'plan_id': cls.emp_root.id})

    def _row(self, **kw):
        row = {
            'FTYPE': '600', 'FTYPE2': 3, 'CODE2': '185', 'NUMBER1': 8054521.0,
            'FDATE': datetime(2026, 10, 21, 22, 14), 'ICODE': '11032',
            'IDSCR': ' مياه عذبة تريلات', 'QUAN': 32.0, 'IUNIT': 'cubic m',
            'PRICE': 13.0, 'AMOUNT': 416.0, 'TAX_AMOUNT': 62.4,
            'FCODE': '120301053', 'FNAME': 'Nesma United', 'FACTORE': 1.0,
            'PHRDIS': 1.25, 'cc1': 'T-TEST-197', 'cc2': 'TEST\xa0DRIVER  1365',
            'cc3': 'مستودع تبوك 2',
        }
        row.update(kw)
        return row

    def _show(self, rows, **wizard_vals):
        wizard = self.env['ksw.bas.item.movement.wizard'].create(wizard_vals)
        wref = {'t-test-197': 'ZZ901', 'test driver 1365': 'ZZ902'}
        with patch.object(type(wizard), '_fetch_bas', return_value=(rows, wref)):
            action = wizard.action_show()
        return wizard, action

    def test_line_carries_analytic_accounts_and_both_multipliers(self):
        wizard, action = self._show([self._row()])
        line = wizard.line_ids
        self.assertEqual(len(line), 1)
        self.assertEqual(line.vehicle_account_id, self.vehicle)
        # The driver goes to the Employee Cost Centre plan when it has him,
        # whatever spacing BAS used in the name.
        self.assertEqual(line.driver_account_id, self.driver_emp)
        self.assertEqual(line.customer_factor, 1.0)
        self.assertEqual(line.invoice_factor, 1.25)
        self.assertAlmostEqual(line.factor_difference, 0.25)
        self.assertTrue(line.factors_differ)
        self.assertFalse(line.invoice_factor_missing)
        self.assertEqual(str(line.date), '2026-10-21')
        self.assertEqual(line.document, '185/8054521')
        self.assertEqual(line.warehouse, 'مستودع تبوك 2')
        self.assertAlmostEqual(line.total, 478.4)
        self.assertEqual(action['res_model'], 'ksw.bas.item.movement.line')
        self.assertIn(('wizard_id', '=', wizard.id), action['domain'])
        self.assertEqual(action['context']['group_by'], ['driver_account_id', 'invoice_factor'])

    def test_unknown_cost_centre_kept_as_text(self):
        wizard, _action = self._show([self._row(cc1='NOT IN WREF', cc2='')])
        line = wizard.line_ids
        self.assertFalse(line.vehicle_account_id)
        self.assertEqual(line.vehicle_cost_centre, 'NOT IN WREF')
        self.assertFalse(line.driver_account_id)
        self.assertFalse(line.driver_cost_centre)

    def test_driver_falls_back_to_main_plan(self):
        self.driver_emp.unlink()
        wizard, _action = self._show([self._row()])
        self.assertEqual(wizard.line_ids.driver_account_id, self.driver_main)

    def test_missing_invoice_multiplier_flagged(self):
        wizard, _action = self._show([self._row(PHRDIS=None, FACTORE=None)])
        line = wizard.line_ids
        self.assertTrue(line.invoice_factor_missing)
        self.assertFalse(line.factors_differ)

    def test_only_differences_and_rerun_replaces_lines(self):
        rows = [self._row(), self._row(NUMBER1=1.0, PHRDIS=1.0)]
        wizard, action = self._show(rows, only_differences=True)
        self.assertEqual(len(wizard.line_ids), 2)
        shown = self.env['ksw.bas.item.movement.line'].search(action['domain'])
        self.assertEqual(len(shown), 1)
        with patch.object(type(wizard), '_fetch_bas', return_value=([self._row()], {})):
            wizard.action_show()
        self.assertEqual(len(wizard.line_ids), 1)

    def test_flat_layout_has_no_grouping(self):
        _wizard, action = self._show([self._row()], layout='flat')
        self.assertEqual(action['context']['group_by'], [])

    def test_where_filters_items_and_branches(self):
        branch = self.env['ksw.bas.branch'].create({'code': 'Z99', 'name': 'Test Branch'})
        wizard = self.env['ksw.bas.item.movement.wizard'].create({
            'item_codes': '11032, 11006', 'branch_ids': [(6, 0, branch.ids)]})
        where, params = wizard._where()
        self.assertIn('ICODE', where)
        self.assertIn('CODE2', where)
        self.assertIn('11006', params)
        self.assertIn('Z99', params)

    # ------------------------------------------------------------------
    # The list that fits the page: selection, figures, the opened line
    # ------------------------------------------------------------------
    def _summary(self, domain):
        summary = self.env['ksw.bas.item.movement.line'].ksw_summary(domain)
        return {figure['key']: figure for figure in summary['figures']}

    def test_the_report_says_what_was_asked_for(self):
        branch = self.env['ksw.bas.branch'].create({'code': 'Z98', 'name': 'Test Branch 98'})
        wizard = self.env['ksw.bas.item.movement.wizard'].create({
            'item_codes': '11032, 11006', 'branch_ids': [(6, 0, branch.ids)],
            'only_differences': True})
        picks = wizard.ksw_selection()
        self.assertEqual([p['label'] for p in picks], ['Period', 'Branches', 'Items', 'Only'])
        self.assertEqual((picks[1]['value'], picks[2]['value']), ('Test Branch 98', '11032, 11006'))
        everything = self.env['ksw.bas.item.movement.wizard'].create({'item_codes': False})
        self.assertEqual([p['value'] for p in everything.ksw_selection()[1:]], ['All', 'All'])

    def test_a_period_shortcut_sets_the_dates(self):
        wizard = self.env['ksw.bas.item.movement.wizard'].new({'period': 'last_month'})
        wizard._onchange_period()
        self.assertEqual(wizard.date_from.day, 1)
        self.assertEqual((wizard.date_to - wizard.date_from).days + 1 >= 28, True)
        self.assertLess(wizard.date_to, wizard._report_period_dates('this_month')[0])

    def test_changing_the_selection_replaces_the_report(self):
        wizard = self.env['ksw.bas.item.movement.wizard'].create({})
        with patch.object(type(wizard), '_fetch_bas', return_value=([self._row()], {})):
            opened = wizard.action_show()
            swapped = wizard.with_context(ksw_rk_replace=True).action_show()
        self.assertEqual((opened['name'], opened['context']['ksw_rk_wizard_id']),
                         ('Item Movement (BAS)', wizard.id))
        self.assertEqual(swapped['type'], 'ir.actions.act_window_close')
        self.assertEqual(swapped['infos']['ksw_rk_action']['res_model'], 'ksw.bas.item.movement.line')

    def test_the_figures_follow_what_the_list_shows(self):
        rows = [self._row(), self._row(NUMBER1=2.0, PHRDIS=1.0),
                self._row(NUMBER1=3.0, PHRDIS=None, cc2='NOT A DRIVER ACCOUNT')]
        _wizard, action = self._show(rows)
        figures = self._summary(action['domain'])
        self.assertEqual((figures['count']['values'], figures['count']['note']),
                         ([{'text': '3'}], 'in 3 documents'))
        self.assertEqual(figures['quantity']['values'], [{'text': '96.00', 'unit': 'cubic m'}])
        self.assertIn('1,248.00', figures['amount']['values'][0]['text'])
        self.assertEqual((figures['invoice_factor']['values'], figures['customer_factor']['values']),
                         ([{'text': '2.25'}], [{'text': '3.00'}]))
        # The two questions, each one click away as a filter of the list.
        self.assertEqual((figures['differ']['values'], figures['differ']['filter'],
                          figures['differ']['tone']), ([{'text': '2'}], 'differ', 'warn'))
        self.assertEqual((figures['missing']['values'], figures['missing']['filter'],
                          figures['missing']['tone']), ([{'text': '1'}], 'missing', 'bad'))
        self.assertEqual((figures['no_driver_account']['values'], figures['no_driver_account']['filter']),
                         ([{'text': '1'}], 'no_driver_account'))
        self.assertFalse(figures['no_vehicle_account']['values'])
        self.assertTrue(figures['no_vehicle_account']['optional'], 'every vehicle matched: nothing said')
        narrowed = self._summary(action['domain'] + [('factors_differ', '=', False)])
        self.assertEqual(narrowed['count']['values'], [{'text': '1'}])
        self.assertFalse(narrowed['differ']['values'])

    def test_columns_with_nothing_to_say_are_left_out(self):
        _wizard, action = self._show([self._row()])
        self.assertTrue(action['context']['ksw_bas_factors'])
        self.assertTrue(action['context']['ksw_bas_centres'])
        _wizard, action = self._show([self._row(PHRDIS=None, FACTORE=None, cc1='', cc2='')])
        self.assertFalse(action['context']['ksw_bas_factors'], 'an item with no multiplier at all')
        self.assertFalse(action['context']['ksw_bas_centres'])
        figures = self._summary(action['domain'])
        self.assertNotIn('differ', figures)
        self.assertNotIn('invoice_factor', figures)

    def test_the_opened_line(self):
        rows = [self._row(CODE2='ZT9'),
                self._row(CODE2='ZT9', ICODE='11006', IDSCR='Second Item', QUAN=1.0)]
        wizard, _action = self._show(rows)
        line = wizard.line_ids.filtered(lambda l: l.item_code == '11032')
        opened = line.ksw_peek()
        self.assertEqual((opened['title'], opened['kind'], opened['chip']),
                         ('ZT9/8054521', 'Delivery Note in BAS',
                          {'text': 'Multipliers differ', 'tone': 'warn'}))
        self.assertEqual([s['title'] for s in opened['sections']],
                         ['Document', 'Item', 'Cost Centres', 'Multipliers'])
        facts = {f['label']: f for section in opened['sections'] for f in section['facts']}
        self.assertEqual(facts['Customer']['filter'],
                         {'field': 'customer_name', 'value': 'Nesma United', 'label': 'Nesma United'})
        self.assertEqual(facts['Driver']['filter']['field'], 'driver_account_id')
        self.assertEqual(facts['Vehicle']['value'], self.vehicle.display_name)
        self.assertEqual((facts['On the Invoice']['value'], facts['Customer Now']['value'],
                          facts['Difference']['value']), ('1.25', '1.00', '+0.25'))
        self.assertEqual(facts['Quantity']['value'], '32.00 cubic m')
        self.assertEqual([(o['item'], o['quantity']) for o in opened['siblings']],
                         [('Second Item', '1.00 cubic m')], 'the other line of the same note')
        self.assertEqual([(d['kind'], d['current']) for d in opened['flow']],
                         [('Delivery Note in BAS', True)], 'nothing of it in Odoo here')
        self.assertFalse(opened['open'])

    def test_a_cost_centre_bas_has_and_odoo_does_not(self):
        wizard, _action = self._show([self._row(cc2='SOMEBODY NEW', PHRDIS=None)])
        opened = wizard.line_ids.ksw_peek()
        self.assertEqual(opened['chip'], {'text': 'No invoice multiplier', 'tone': 'bad'})
        centres = {f['label']: f for f in opened['sections'][2]['facts']}
        self.assertEqual(centres['Driver']['value'], 'SOMEBODY NEW')
        self.assertEqual(centres['Driver']['filter']['field'], 'driver_cost_centre')
        multipliers = {f['label']: f['value'] for f in opened['sections'][3]['facts']}
        self.assertEqual(multipliers['On the Invoice'], 'None')

    def _delivery_of(self, key):
        stock = self.env.ref('stock.stock_location_stock')
        customers = self.env.ref('stock.stock_location_customers')
        return self.env['stock.picking'].create({
            'picking_type_id': self.env.ref('stock.picking_type_out').id,
            'location_id': stock.id, 'location_dest_id': customers.id, 'x_bas_key': key})

    def test_the_number_opens_the_delivery_odoo_imported(self):
        delivery = self._delivery_of('600/3/ZT9/8054521')
        self._delivery_of('600/3/ZT9/80545210')     # another note: its number only starts the same
        wizard, _action = self._show([self._row(CODE2='ZT9')])
        line = wizard.line_ids
        self.assertEqual(line.delivery_id, delivery.id)
        action = line.action_open_delivery()
        self.assertEqual((action['res_model'], action['res_id'], action['target']),
                         ('stock.picking', delivery.id, 'current'))
        opened = line.ksw_peek()
        self.assertEqual(opened['open']['res_id'], delivery.id)
        self.assertEqual([d['kind'] for d in opened['flow']],
                         ['Delivery Note in BAS', 'Delivery in Odoo'])
        self.assertEqual(opened['flow'][1]['action']['res_id'], delivery.id)

    def test_a_note_imported_in_parts_opens_its_first_part(self):
        first = self._delivery_of('600/3/ZT9/8054521#1')
        self._delivery_of('600/3/ZT9/8054521#2')
        wizard, _action = self._show([self._row(CODE2='ZT9')])
        self.assertEqual(wizard.line_ids.delivery_id, first.id)

    def test_bas_own_record_of_the_note_is_one_step_away(self):
        record = self.env['ksw.bas.invoice'].sudo().create({
            'bas_key': '600_3_ZT9_8054521', 'number': '8054521', 'invoice_date': '2026-10-21'})
        wizard, _action = self._show([self._row(CODE2='ZT9')])
        flow = wizard.line_ids.ksw_peek()['flow']
        self.assertEqual([(d['kind'], d['key']) for d in flow], [
            ('Delivery Note in BAS', 'row,%s' % wizard.line_ids.id),
            ('BAS Record in Odoo', 'ksw.bas.invoice,%s' % record.id)])
        self.assertEqual(flow[1]['action']['res_id'], record.id)

    def test_the_number_is_plain_text_for_whoever_cannot_open_deliveries(self):
        self._delivery_of('600/3/ZT9/8054521')
        accountant = new_test_user(
            self.env, 'bas_item_accountant', groups='account.group_account_invoice')
        if self.env['stock.picking'].with_user(accountant).has_access('read'):
            self.skipTest('Billing reads deliveries on this database')
        wizard = self.env['ksw.bas.item.movement.wizard'].with_user(accountant).create({})
        wref = {'t-test-197': 'ZZ901', 'test driver 1365': 'ZZ902'}
        with patch.object(type(wizard), '_fetch_bas',
                          return_value=([self._row(CODE2='ZT9')], wref)):
            wizard.action_show()
        line = wizard.line_ids
        self.assertEqual(len(line), 1)
        self.assertFalse(line.delivery_id, 'accounting without Inventory: no link to offer')
        self.assertFalse(line.ksw_peek()['open'])
        self.assertEqual(line.ksw_peek()['sections'][0]['title'], 'Document')
