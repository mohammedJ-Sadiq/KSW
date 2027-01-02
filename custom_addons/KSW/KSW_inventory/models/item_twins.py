"""One item under one code: the twins the BAS import left behind.

The BAS item import knew an item by its BAS link alone. An item already kept
under the same Internal Reference without that link (13037, a water item made
before the import ran) got a second item beside it: same code, no category,
price 0. Two rows for one code in every picker and list.

The import now takes the kept item's side (KSW_bas_gl_import
``_import_product_rows``); this puts right the twins already made. Only where
it cannot be wrong: the twin is the import's (it carries the BAS link, it is
the newer of the two) and nothing was ever done with it. A twin that has a
movement, an invoice or an order of its own is two histories to bring
together, which is a person's decision: it is left alone and named in the log.
"""
import logging
from collections import defaultdict

from odoo import _, api, models

_logger = logging.getLogger(__name__)

#: Where an item is used. A model another app brings is checked when that app
#: is installed.
_USES = (
    ('stock.move', 'product_id'),
    ('stock.move.line', 'product_id'),
    ('stock.quant', 'product_id'),
    ('account.move.line', 'product_id'),
    ('purchase.order.line', 'product_id'),
    ('sale.order.line', 'product_id'),
    ('ksw.bas.purchase.part', 'product_id'),
)


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def _ksw_is_unused(self):
        """Nothing was ever done with this item: no movement, stock, invoice
        line or order line names it."""
        self.ensure_one()
        for model, field in _USES:
            if model not in self.env:
                continue
            Model = self.env[model].sudo().with_context(active_test=False)
            if Model.search_count([(field, '=', self.id)], limit=1):
                return False
        return True

    @api.model
    def _ksw_merge_code_twins(self):
        """Keep one item under each Internal Reference the BAS import doubled:
        the older item takes the BAS link, the import's unused twin is
        archived. Returns the items kept. Safe to run again."""
        Product = self.sudo()
        by_code = defaultdict(Product.browse)
        for product in Product.search([('default_code', '!=', False)], order='id'):
            by_code[product.default_code.strip()] |= product
        kept_items = Product.browse()
        for code, products in by_code.items():
            if len(products) != 2:
                continue
            kept, twin = products
            if kept.x_bas_code or twin.x_bas_code != code:
                continue
            if not twin._ksw_is_unused():
                _logger.warning(
                    'Item code %s is on two items (%s, %s) and both are in use: '
                    'left for a person to bring together.', code, kept.id, twin.id)
                continue
            twin_name = twin.display_name
            twin.x_bas_code = False
            kept.x_bas_code = code
            template = twin.product_tmpl_id
            if template.with_context(active_test=False).product_variant_ids == twin:
                template.active = False
            else:
                twin.active = False
            kept.product_tmpl_id.message_post(
                body=_(
                    'BAS item code %(code)s is now linked to this item. The second item the '
                    'BAS import had made under the same code (%(twin)s) was never used and '
                    'was archived.', code=code, twin=twin_name),
                subtype_xmlid='mail.mt_note')
            kept_items |= kept
            _logger.info('Item code %s: kept item %s, archived the unused twin %s.',
                         code, kept.id, twin.id)
        return kept_items
