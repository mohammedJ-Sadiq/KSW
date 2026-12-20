from odoo import api, fields, models

# Field on the contact -> its "this value came from BAS" flag.
REP_FLAGS = {
    'user_id': 'x_sales_rep_from_bas',
    'x_collection_rep_id': 'x_collector_from_bas',
}


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # Default on: a contact follows BAS until somebody sets the field.
    x_sales_rep_from_bas = fields.Boolean(
        string='Salesperson from BAS', copy=False, default=True,
        help="The Salesperson follows BAS (COD10.SELLER through the BAS rep "
             "code mapping) and changes when BAS does. Setting the "
             "Salesperson by hand clears this; tick it to follow BAS again.")
    x_collector_from_bas = fields.Boolean(
        string='Collection Rep from BAS', copy=False, default=True,
        help="The Collection Rep follows BAS (COD10.SELLER2 through the BAS "
             "rep code mapping) and changes when BAS does. Setting the "
             "Collection Rep by hand clears this; tick it to follow BAS again.")

    def _ksw_rep_from_partner_only(self):
        """True for BAS customers (Reference 1203...) and the no-rep contacts
        (cash customers, tills): their documents' salesperson is the
        customer's, never whoever keys the document."""
        self.ensure_one()
        commercial = self.commercial_partner_id
        if (commercial.ref or '').startswith('1203') or (self.ref or '').startswith('1203'):
            return True
        no_rep = self.env['ksw.bas.customer']._no_rep_partners()
        return bool((self | commercial) & no_rep)

    def _ksw_partner_salesperson(self):
        self.ensure_one()
        return self.user_id or self.commercial_partner_id.user_id

    def _ksw_mark_hand_reps(self, vals):
        """A rep given by a person (not the BAS pass) is theirs."""
        if self.env.context.get('ksw_bas_reps'):
            return vals
        hand = {flag: False for field, flag in REP_FLAGS.items()
                if vals.get(field) and flag not in vals}
        return dict(vals, **hand) if hand else vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._ksw_mark_hand_reps(v) for v in vals_list])

    def write(self, vals):
        if not self.env.context.get('ksw_bas_reps'):
            # Clearing by hand is a choice too: it stops following BAS.
            hand = {flag: False for field, flag in REP_FLAGS.items()
                    if field in vals and flag not in vals}
            if hand:
                vals = dict(vals, **hand)
        res = super().write(vals)
        # Handed back to BAS: refresh now rather than at the next sync.
        if not self.env.context.get('ksw_bas_reps') and any(vals.get(f) for f in REP_FLAGS.values()):
            customers = self.env['ksw.bas.customer'].sudo().search([('partner_id', 'in', self.ids)])
            if customers:
                customers._recompute_effective_reps()
        return res
