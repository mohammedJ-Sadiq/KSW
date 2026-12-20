from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _compute_invoice_default_sale_person(self):
        # Same as sale.order: no falling back to the user keying the invoice.
        super()._compute_invoice_default_sale_person()
        for move in self:
            partner = move.partner_id
            if (move.is_sale_document(include_receipts=True) and partner
                    and move.invoice_user_id == self.env.user
                    and self.env.user != partner._ksw_partner_salesperson()
                    and partner._ksw_rep_from_partner_only()):
                move.invoice_user_id = partner._ksw_partner_salesperson()
