"""The transfer lists as worklists: the row's words, the figures above the
list (each the count of its filter), and the row opened beside the list."""
import ast
from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.tests import tagged

from .test_stock_issue import TestStockIssue


@tagged('post_install', '-at_install')
class TestTransferPages(TestStockIssue):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Picking = cls.env['stock.picking']
        cls.vendor = cls.env['res.partner'].create({'name': 'TP Tyre Vendor', 'supplier_rank': 1})
        cls.receipt_type = cls.wh.in_type_id
        cls.suppliers = cls.env.ref('stock.stock_location_suppliers')
        group = cls.env.ref('stock.group_stock_user')
        cls.keeper = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'TP Store Keeper', 'login': 'tp_store_keeper',
            'group_ids': [(6, 0, [group.id, cls.env.ref('base.group_user').id])],
        })
        # Every test counts inside this warehouse only.
        cls.page = [('picking_type_id.warehouse_id', '=', cls.wh.id)]

    def _receipt(self, qty=5.0, origin='P00900', done=False):
        picking = self.Picking.create({
            'picking_type_id': self.receipt_type.id, 'partner_id': self.vendor.id,
            'origin': origin,
            'location_id': self.suppliers.id, 'location_dest_id': self.wh.lot_stock_id.id,
            'move_ids': [(0, 0, {
                'product_id': self.product.id, 'product_uom_qty': qty,
                'location_id': self.suppliers.id, 'location_dest_id': self.wh.lot_stock_id.id,
            })],
        })
        picking.action_confirm()
        if done:
            picking.move_ids.quantity = qty
            picking.move_ids.picked = True
            picking.button_validate()
        return picking

    def _figures(self, domain=None):
        summary = self.Picking.with_user(self.keeper).ksw_summary(domain or self.page)
        return {figure['key']: figure for figure in summary['figures']}

    def _count(self, figure):
        return int(figure['values'][0]['text'].replace(',', '')) if figure['values'] else 0

    # ------------------------------------------------------------------
    # The row
    # ------------------------------------------------------------------
    def test_a_stock_issue_says_what_it_is_for_and_who_pays(self):
        issue = self._issue(account=self.driver_acc)
        issue.origin = 'T172'
        row = issue.with_user(self.keeper)
        self.assertEqual(row.x_tr_warehouse, self.wh.lot_stock_id.display_name)
        self.assertEqual(row.x_tr_other_end, 'Stock Issue')
        self.assertEqual(row.x_tr_party, 'T172')
        self.assertEqual(row.x_tr_party_note, self.driver_acc.display_name)
        self.assertEqual(row.x_tr_items, self.product.display_name)
        self.assertIn('3.00', row.x_tr_items_note)
        # What it is for is not a document it came from.
        self.assertFalse(row.x_tr_document)
        # On the Stock Issues page the operation is the page: not repeated.
        issue.invalidate_recordset()
        self.assertFalse(row.with_context(ksw_page='stock_issues').x_tr_other_end)

    def test_a_stock_issue_with_no_purpose_leads_with_its_account(self):
        issue = self._issue(account=self.driver_acc)
        self.assertEqual(issue.x_tr_party, self.driver_acc.display_name)
        self.assertFalse(issue.x_tr_party_note)

    def test_a_receipt_names_its_vendor_and_its_order(self):
        receipt = self._receipt(done=True).with_user(self.keeper)
        self.assertEqual(receipt.x_tr_warehouse, self.wh.lot_stock_id.display_name)
        self.assertEqual(receipt.x_tr_party, 'TP Tyre Vendor')
        self.assertEqual(receipt.x_tr_document, 'P00900')
        self.assertTrue(receipt.x_tr_when)
        self.assertFalse(receipt.x_tr_state_note)

    def test_an_internal_transfer_names_both_ends(self):
        other = self.env['stock.warehouse'].create({'name': 'TP second warehouse', 'code': 'TP2'})
        picking = self.Picking.create({
            'picking_type_id': self.wh.int_type_id.id,
            'location_id': self.wh.lot_stock_id.id, 'location_dest_id': other.lot_stock_id.id,
            'move_ids': [(0, 0, {
                'product_id': self.product.id, 'product_uom_qty': 2.0,
                'location_id': self.wh.lot_stock_id.id, 'location_dest_id': other.lot_stock_id.id,
            })],
        })
        self.assertEqual(picking.x_tr_warehouse, self.wh.lot_stock_id.display_name)
        self.assertIn(other.lot_stock_id.display_name, picking.x_tr_other_end)

    def test_two_items_are_counted_not_cut(self):
        second = self.env['product.product'].create({
            'name': 'KSW test tube', 'default_code': '33998', 'is_storable': True,
            'categ_id': self.categ.id, 'standard_price': 20.0})
        issue = self._issue()
        issue.write({'move_ids': [(0, 0, {
            'product_id': second.id, 'product_uom_qty': 1.0,
            'location_id': self.wh.lot_stock_id.id, 'location_dest_id': self.consumption.id,
        })]})
        self.assertIn('+1', issue.x_tr_items)
        self.assertEqual(issue.x_tr_items_note, '2 items')

    def test_a_late_transfer_says_by_how_much(self):
        receipt = self._receipt()
        self.assertIn('scheduled', receipt.x_tr_state_note)
        receipt.scheduled_date = fields.Datetime.now() - timedelta(days=3)
        receipt.invalidate_recordset()
        self.assertEqual(receipt.x_tr_state_note, 'late by 3 days')

    # ------------------------------------------------------------------
    # The figures
    # ------------------------------------------------------------------
    def test_each_figure_is_the_count_of_its_filter(self):
        late = self._receipt()
        late.scheduled_date = fields.Datetime.now() - timedelta(days=2)
        self._receipt()                                   # waiting, on time
        self._receipt(done=True)
        draft = self.Picking.create({
            'picking_type_id': self.receipt_type.id,
            'location_id': self.suppliers.id, 'location_dest_id': self.wh.lot_stock_id.id})
        self.assertEqual(draft.state, 'draft')
        figures = self._figures()
        self.assertEqual(self._count(figures['transfers']), 4)
        self.assertEqual(self._count(figures['open']), 3)
        self.assertEqual(self._count(figures['late']), 1)
        self.assertEqual(self._count(figures['done']), 1)
        # The figure is a button: its filter is in the search view, and the
        # ones written without a date count what the figure counts.
        view = self.Picking.with_user(self.keeper).get_view(
            self.env.ref('stock.view_picking_internal_search').id, 'search')
        arch = etree.fromstring(view['arch'])
        for figure in figures.values():
            if not figure['filter']:
                continue
            node = arch.xpath("//filter[@name='%s']" % figure['filter'])
            self.assertTrue(node, 'no filter %s for the figure' % figure['filter'])
            domain = node[0].get('domain')
            if 'context_today' in domain:
                continue
            found = self.Picking.with_user(self.keeper).search_count(
                self.page + ast.literal_eval(domain))
            self.assertEqual(self._count(figure), found, figure['key'])

    def test_a_value_only_where_the_transfers_go_one_way(self):
        self._receipt(done=True)
        receipts = self._figures(self.page + [('picking_type_code', '=', 'incoming')])
        self.assertEqual(receipts['value']['label'], 'Received, at Cost')
        self.assertTrue(receipts['value']['values'])
        issue = self._issue()
        issue.button_validate()
        mixed = self._figures()
        # Received and issued are not added up into one amount.
        self.assertFalse(mixed['value']['values'])

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def test_an_opened_issue_shows_its_items_and_its_purpose(self):
        issue = self._issue(account=self.driver_acc)
        issue.origin = 'T172'
        peek = issue.with_user(self.keeper).ksw_peek()
        self.assertEqual(peek['title'], issue.name)
        self.assertEqual(peek['open']['res_id'], issue.id)
        facts = {fact['label']: fact['value'] for section in peek['sections']
                 for fact in section['facts']}
        self.assertEqual(facts['Issued For'], 'T172')
        self.assertEqual(facts['Charged To'], self.driver_acc.display_name)
        self.assertNotIn('Source Document', facts)
        self.assertIn('What Is Left', facts)
        lines = peek['lists'][0]['lines']
        self.assertEqual([line['name'] for line in lines], [self.product.display_name])
        # Nothing is decided from the list: the quantities are on its page.
        self.assertEqual(peek['actions'], [])

    def test_a_split_receipt_shows_both_parts(self):
        receipt = self._receipt(qty=5.0)
        receipt.move_ids.quantity = 2.0
        receipt.move_ids.picked = True
        receipt.with_context(skip_backorder=True, picking_ids_not_to_backorder=[])._action_done()
        rest = receipt.backorder_ids
        self.assertTrue(rest, 'the receipt did not split')
        flow = rest.with_user(self.keeper).ksw_peek()['flow']
        self.assertEqual([step['name'] for step in flow], [receipt.name, rest.name])
        self.assertEqual([step['current'] for step in flow], [False, True])
        self.assertEqual(rest.x_tr_state_note, 'the rest of %s' % receipt.name)
