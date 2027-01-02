"""One BAS account code per contact: the Reference (Oct 2026)."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOneBasCode(TransactionCase):

    def test_both_names_are_the_reference(self):
        partner = self.env['res.partner'].create({'name': 'One Code', 'x_bas_code': '120399001'})
        self.assertEqual(partner.ref, '120399001')
        self.assertEqual(partner.x_client_account_number, '120399001')
        partner.x_client_account_number = '120399002'
        self.assertEqual(partner.x_bas_code, '120399002')

    def test_either_name_finds_the_contact(self):
        partner = self.env['res.partner'].create({'name': 'Found', 'ref': '120399003'})
        Partner = self.env['res.partner']
        self.assertEqual(Partner.search([('x_bas_code', '=', '120399003')]), partner)
        self.assertEqual(Partner.search([('x_client_account_number', '=', '120399003')]), partner)

    def test_a_duplicated_contact_does_not_take_the_code(self):
        partner = self.env['res.partner'].create({'name': 'Original', 'ref': '120399004'})
        self.assertFalse(partner.copy().ref)

    def test_an_item_kept_under_the_code_is_linked_not_made_again(self):
        """The import knew an item by its BAS link only: one kept under the
        same Internal Reference without the link got a twin (13037)."""
        Product = self.env['product.product']
        kept = Product.create({'name': 'Kept Already', 'default_code': 'KSWT-90001'})
        row = {'code': 'KSWT-90001', 'IDSCR': 'من باس', 'IDSCR2': 'From BAS', 'IUNIT': '', 'ISPRICE': 5.0}
        new = {'code': 'KSWT-90002', 'IDSCR': 'صنف جديد', 'IDSCR2': '', 'IUNIT': '', 'ISPRICE': 0.0}
        result = self.env['ksw.bas.gl.import']._import_product_rows([row, new])
        self.assertEqual((result['adopted'], result['created']), (1, 1))
        self.assertEqual(Product.search([('default_code', '=', 'KSWT-90001')]), kept)
        self.assertEqual(kept.x_bas_code, 'KSWT-90001')
        # Its name and price stay as they were kept.
        self.assertEqual(kept.name, 'Kept Already')
        self.assertEqual(Product.search([('default_code', '=', 'KSWT-90002')]).x_bas_code, 'KSWT-90002')
        # A second run changes nothing.
        again = self.env['ksw.bas.gl.import']._import_product_rows([row, new])
        self.assertEqual((again['adopted'], again['created']), (0, 0))
