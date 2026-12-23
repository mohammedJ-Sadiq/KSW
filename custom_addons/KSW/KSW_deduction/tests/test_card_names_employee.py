from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCardNamesEmployee(TransactionCase):
    """The loan / deduction card is titled by its employee. Odoo 19 draws an
    avatar widget on a card without the name unless the view asks for it, so
    the accountant's list of loans showed a coloured initial and no name."""

    def test_card_shows_the_employee_name(self):
        arch = etree.fromstring(
            self.env.ref('KSW_deduction.ksw_deduction_view_kanban').arch)
        fields = arch.xpath(
            "//templates//field[@name='employee_id']"
            "[starts-with(@widget, 'many2one_avatar')]")
        self.assertTrue(fields)
        for field in fields:
            self.assertIn('display_avatar_name', field.get('options') or '')
