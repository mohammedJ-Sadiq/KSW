from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLocationNames(TransactionCase):

    def test_stock_location_named_after_warehouse(self):
        wh = self.env['stock.warehouse'].create({'name': 'Nabiya Test Store', 'code': 'NBT'})
        stock = wh.lot_stock_id
        self.assertEqual(stock.complete_name, 'Nabiya Test Store')
        self.assertEqual(stock.display_name, 'Nabiya Test Store')
        shelf = self.env['stock.location'].create({'name': 'Shelf 1', 'location_id': stock.id})
        self.assertEqual(shelf.complete_name, 'Nabiya Test Store/Shelf 1')
        self.assertEqual(shelf.display_name, 'Nabiya Test Store/Shelf 1')
        # other locations directly under the warehouse lose the code too
        self.assertEqual(wh.wh_input_stock_loc_id.complete_name, 'Nabiya Test Store/Input')
        # found by the name people use
        found = self.env['stock.location'].name_search('Nabiya Test')
        self.assertIn(stock.id, [r[0] for r in found])

    def test_rename_warehouse_renames_its_locations(self):
        wh = self.env['stock.warehouse'].create({'name': 'Old Store', 'code': 'OLDS'})
        shelf = self.env['stock.location'].create({'name': 'Bin', 'location_id': wh.lot_stock_id.id})
        wh.name = 'Manifa Test Store'
        self.assertEqual(wh.lot_stock_id.complete_name, 'Manifa Test Store')
        self.assertEqual(shelf.complete_name, 'Manifa Test Store/Bin')

    def test_non_warehouse_locations_unchanged(self):
        customers = self.env.ref('stock.stock_location_customers')
        self.assertEqual(customers.complete_name, 'Customers')
