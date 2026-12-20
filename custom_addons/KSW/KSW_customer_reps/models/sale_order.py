from odoo import models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _compute_user_id(self):
        # Core falls back to the user creating the order when the customer has
        # no salesperson: for a BAS or cash customer that is the desk clerk.
        super()._compute_user_id()
        for order in self:
            if (order.partner_id and not order._origin.user_id
                    and order.partner_id._ksw_rep_from_partner_only()):
                order.user_id = order.partner_id._ksw_partner_salesperson()
