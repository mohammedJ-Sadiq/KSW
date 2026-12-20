import logging
from collections import defaultdict

from odoo import api, models

from .res_partner import REP_FLAGS

_logger = logging.getLogger(__name__)

# Till accounts (BAS 1201...) are never a customer with a rep.
TILL_PREFIX = '1201'


class KswBasCustomer(models.Model):
    _inherit = 'ksw.bas.customer'

    def _recompute_effective_reps(self):
        # Every path that can change who BAS says the rep is comes through
        # here: the customer sync, "Match / Create Contacts", and a change
        # to the rep code mapping. Put BAS's answer on the contacts first, so
        # the effective reps (which read the contacts first) agree with it.
        self._apply_reps_to_partners()
        return super()._recompute_effective_reps()

    @api.model
    def _no_rep_partners(self):
        """Contacts that never carry a rep: the branches' cash customers
        (KSW_water_delivery, when installed) and the till accounts."""
        Partner = self.env['res.partner'].sudo()
        no_rep = Partner.search([('ref', '=like', TILL_PREFIX + '%')])
        Warehouse = self.env.get('stock.warehouse')
        if Warehouse is not None and 'x_cash_partner_id' in Warehouse._fields:
            no_rep |= Warehouse.sudo().with_context(active_test=False).search(
                [('x_cash_partner_id', '!=', False)]).x_cash_partner_id
        return no_rep

    def _apply_reps_to_partners(self, adopt=False):
        """Salesperson / Collection Rep on each customer contact = BAS's
        SELLER / SELLER2 through the rep code mapping, unless set by hand.

        Only the mapping decides (no name guessing: a wrong guess pays the
        wrong person). A code that is unmapped, No Commission or "nobody"
        gives an empty field. The Salesperson must be a user, so a rep with
        no login leaves it empty (his Collection Rep still applies).
        Like the BAS payment terms, every contact carrying the account in
        its Reference gets it, not only the one the sync linked.

        ``adopt`` (install): a value already on a contact that BAS does not
        give was put there by a person, so it is kept and stops following.
        """
        customers = (self or self.search([])).sudo()
        Partner = self.env['res.partner'].sudo()
        Employee = self.env['hr.employee'].sudo()
        Rep = self.env['ksw.bas.sales.rep']
        by_code = Rep._employee_by_code()
        house = Rep._house_codes()

        def employee(code):
            if not code or code in house:
                return Employee
            return by_code.get(code, Employee)

        contacts = defaultdict(lambda: Partner)
        for partner in Partner.search([('ref', 'in', customers.mapped('bas_code'))]):
            contacts[partner.ref] |= partner
        no_rep = self._no_rep_partners()

        changed = 0
        kept = []
        for rec in customers:
            sales_emp = employee(rec.seller_code)
            coll_emp = employee(rec.collector_code)
            user = sales_emp.user_id
            if user and (not user.active or user.share):
                user = user.browse()
            want = {'user_id': user.id or False, 'x_collection_rep_id': coll_emp.id or False}
            for partner in (rec.partner_id | contacts.get(rec.bas_code, Partner)) - no_rep:
                vals = {}
                for field, value in want.items():
                    flag = REP_FLAGS[field]
                    current = partner[field].id or False
                    if not partner[flag]:
                        continue  # set by hand: theirs
                    if adopt and current and current != value:
                        vals[flag] = False
                        kept.append((partner.ref, partner.display_name, field, partner[field].display_name))
                    elif current != value:
                        vals[field] = value
                if vals:
                    partner.with_context(ksw_bas_reps=True).write(vals)
                    changed += 1
        # Cash customers and tills never have a rep, whoever set it.
        for partner in no_rep.filtered(lambda p: p.user_id or p.x_collection_rep_id):
            partner.with_context(ksw_bas_reps=True).write({'user_id': False, 'x_collection_rep_id': False})
            changed += 1
        if kept:
            _logger.info('KSW BAS: kept %d hand-set rep(s) that differ from BAS: %s', len(kept), kept)
        if changed:
            _logger.info('KSW BAS: salesperson/collector refreshed on %d contact(s)', changed)
        return changed
