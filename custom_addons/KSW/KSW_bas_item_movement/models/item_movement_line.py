"""One item line of a BAS delivery note, as «الحركة التجارية للأصناف» lists it.

A snapshot taken by the selection screen (``ksw.bas.item.movement.wizard``)
for one run, never a mirror: BAS is read live every time Show is pressed, so
the list is exactly what BAS holds at that moment, and the rows go away with
the run. Nothing else in Odoo reads them.

The two multipliers are kept apart on purpose:

* **«الرد المضاعف»** = ``cod10.FACTORE`` — the customer's multiplier *as it is
  now* in the BAS customer master. Live: changing a customer's ratio changes
  this column for every past line of that customer.
* **«رد الفاتورة»** = ``vou10.PHRDIS`` — the multiplier recorded on the
  invoice when it was issued. This is what driver commissions are paid on
  from 6 Sep 2026 (see KSW_commissions ``ksw_pay_import_bas``).

Where they differ, the customer's ratio was changed after the invoice.
"""
from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import formatLang


class KswBasItemMovementLine(models.TransientModel):
    _name = 'ksw.bas.item.movement.line'
    _inherit = ['ksw.report.line.mixin']
    _description = 'BAS Item Movement Line'
    _order = 'date desc, document, id'
    # A report can stay open on someone's screen for a working day.
    _transient_max_hours = 12.0

    wizard_id = fields.Many2one(
        'ksw.bas.item.movement.wizard', required=True, ondelete='cascade', index=True)

    date = fields.Date(string='Date', readonly=True)
    document = fields.Char(string='Document', readonly=True,
                           help='BAS branch / document number (CODE2 / NUMBER1).')
    bas_key = fields.Char(string='BAS Key', readonly=True,
                          help='FTYPE/FTYPE2/CODE2/NUMBER1 of the delivery note.')
    # The delivery Odoo holds for this BAS note (imported by KSW_bas_gl_import),
    # kept as an id and only when whoever ran the report may open deliveries:
    # accounting reads this report, and not every accountant reads Inventory.
    delivery_id = fields.Integer(string='Odoo Delivery ID', readonly=True)
    branch_id = fields.Many2one('ksw.bas.branch', string='Branch', readonly=True)
    warehouse = fields.Char(string='Warehouse', readonly=True,
                            help='BAS COST_CENTER3 of the delivery note.')

    customer_code = fields.Char(string='Customer Account', readonly=True)
    customer_name = fields.Char(string='Customer', readonly=True)

    item_code = fields.Char(string='Item Code', readonly=True)
    item_name = fields.Char(string='Item', readonly=True)
    quantity = fields.Float(string='Quantity', readonly=True, aggregator='sum')
    unit = fields.Char(string='Unit', readonly=True)
    price = fields.Float(string='Unit Price', readonly=True, aggregator=False)
    amount = fields.Float(string='Amount', readonly=True, aggregator='sum')
    tax_amount = fields.Float(string='VAT', readonly=True, aggregator='sum')
    total = fields.Float(string='Total incl. VAT', readonly=True, aggregator='sum')

    vehicle_account_id = fields.Many2one(
        'account.analytic.account', string='Vehicle Cost Centre', readonly=True,
        help='BAS COST_CENTER (the vehicle or department), as an Odoo analytic account.')
    vehicle_cost_centre = fields.Char(
        string='Vehicle Cost Centre (BAS)', readonly=True,
        help='The name exactly as BAS holds it, kept even when no analytic account matches.')
    driver_account_id = fields.Many2one(
        'account.analytic.account', string='Driver Cost Centre', readonly=True,
        help='BAS COST_CENTER2 («مركز تكلفة الموظف»), as an Odoo analytic account.')
    driver_cost_centre = fields.Char(
        string='Driver Cost Centre (BAS)', readonly=True,
        help='The name exactly as BAS holds it, kept even when no analytic account matches.')

    customer_factor = fields.Float(
        string='Customer Multiplier', readonly=True, aggregator='sum', digits=(16, 2),
        help='«الرد المضاعف»: the customer\'s distance multiplier as it stands now '
             'in the BAS customer master (cod10.FACTORE).')
    invoice_factor = fields.Float(
        string='Invoice Multiplier', readonly=True, aggregator='sum', digits=(16, 2),
        help='«رد الفاتورة»: the multiplier recorded on the invoice when it was '
             'issued (vou10.PHRDIS).')
    factor_difference = fields.Float(
        string='Difference', readonly=True, aggregator='sum', digits=(16, 2),
        help='Invoice multiplier minus customer multiplier.')
    factors_differ = fields.Boolean(string='Multipliers Differ', readonly=True)
    invoice_factor_missing = fields.Boolean(
        string='No Invoice Multiplier', readonly=True,
        help='The invoice carries no «رد الفاتورة».')

    # ------------------------------------------------------------------
    # The documents behind a line
    # ------------------------------------------------------------------
    def _delivery(self):
        return self.env['stock.picking'].browse(self.delivery_id).exists()

    def action_open_delivery(self):
        """The delivery Odoo imported from this BAS note, on its own page."""
        self.ensure_one()
        return self._open_action(self._delivery())

    def _bas_invoice(self):
        """The same document in Odoo's read-only copy of BAS (KSW_ext_sync)."""
        key = (self.bas_key or '').replace('/', '_')
        return self.env['ksw.bas.invoice'].sudo().search([('bas_key', '=', key)], limit=1) if key else (
            self.env['ksw.bas.invoice'])

    def _flow_docs(self):
        """Where this BAS note is found in Odoo: BAS's own record of it, and
        the delivery imported from it. A link for whoever may open each."""
        self.ensure_one()
        docs = [{
            'key': 'row,%s' % self.id, 'kind': _('Delivery Note in BAS'), 'name': self.document or '',
            'date': self._day(self.date), 'status': '', 'current': True, 'action': False,
        }]
        invoice = self._bas_invoice()
        if invoice:
            docs.append(self._flow_doc(
                invoice, _('BAS Record in Odoo'), date=invoice.invoice_date,
                status=invoice.status or ''))
        delivery = self._delivery().sudo()
        if delivery:
            docs.append(self._flow_doc(
                delivery, _('Delivery in Odoo'), date=delivery.date_done or delivery.scheduled_date,
                status=self._selection_label(delivery, 'state')))
        return docs

    # ------------------------------------------------------------------
    # The line opened beside the list
    # ------------------------------------------------------------------
    def _quantity_text(self):
        return '%s %s' % (self._number(self.quantity), self.unit or '')

    def _cost_centre_facts(self, label, account, name, field):
        """The analytic account when BAS's name matched one (and then BAS's
        own spelling only where it differs), else the name as BAS holds it."""
        account = account.sudo()
        if not account:
            return [self._fact(label, name, '%s_cost_centre' % field)]
        facts = [self._fact(label, account.display_name, '%s_account_id' % field, account)]
        if name and name != account.name:
            facts.append(self._fact(_('In BAS as'), name))
        return facts

    def _peek_sections(self):
        self.ensure_one()
        money = lambda amount: formatLang(  # noqa: E731
            self.env, amount, currency_obj=self.env.company.currency_id)
        document = [
            self._fact(_('Customer'), self.customer_name, 'customer_name'),
            self._fact(_('Customer Account'), self.customer_code),
            self._fact(_('Branch'), self.branch_id.sudo().display_name, 'branch_id', self.branch_id),
            self._fact(_('Warehouse'), self.warehouse, 'warehouse'),
        ]
        item = [
            self._fact(_('Item'), self.item_name, 'item_name'),
            self._fact(_('Item Code'), self.item_code),
            self._fact(_('Quantity'), self._quantity_text()),
            self._fact(_('Unit Price'), self.price and self._number(self.price)),
            self._fact(_('Amount'), money(self.amount)),
            self._fact(_('VAT'), money(self.tax_amount)),
            self._fact(_('Total incl. VAT'), money(self.total)),
        ]
        centres = (
            self._cost_centre_facts(_('Driver'), self.driver_account_id, self.driver_cost_centre, 'driver')
            + self._cost_centre_facts(_('Vehicle'), self.vehicle_account_id, self.vehicle_cost_centre,
                                      'vehicle'))
        sections = [
            {'title': _('Document'), 'facts': document},
            {'title': _('Item'), 'facts': item},
            {'title': _('Cost Centres'), 'facts': centres},
        ]
        if self.customer_factor or self.invoice_factor:
            sections.append({'title': _('Multipliers'), 'facts': [
                self._fact(_('On the Invoice'), self._number(self.invoice_factor)
                           if self.invoice_factor else _('None')),
                self._fact(_('Customer Now'), self._number(self.customer_factor)),
                self._fact(_('Difference'), self.factors_differ and '%+.2f' % self.factor_difference),
            ]})
        return sections

    def _peek_chip(self):
        """What is wrong with the line, when something is."""
        if self.invoice_factor_missing:
            return {'text': _('No invoice multiplier'), 'tone': 'bad'}
        if self.factors_differ:
            return {'text': _('Multipliers differ'), 'tone': 'warn'}
        return False

    def ksw_peek(self):
        """Everything the side panel shows for one line."""
        self.ensure_one()
        siblings = self.search([
            ('wizard_id', '=', self.wizard_id.id), ('bas_key', '=', self.bas_key),
            ('id', '!=', self.id)], limit=30) if self.bas_key else self.browse()
        return {
            'id': self.id,
            'title': self.document or self.item_name,
            'kind': _('Delivery Note in BAS'),
            'chip': self._peek_chip(),
            'date': self._day(self.date),
            'open': self.action_open_delivery() if self.delivery_id else False,
            'flow': self._flow_docs(),
            'sections': self._peek_filled(),
            'siblings': [{
                'id': row.id, 'item': row.item_name, 'quantity': row._quantity_text(), 'kind': '',
            } for row in siblings],
        }

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def _lines_figure(self, domain, search, label, condition, tone='warn', optional=False):
        """A figure that is a question: how many of the lines shown are
        ``condition``. A click on it turns the search filter ``search`` on."""
        found = self.search_count(Domain(domain) & Domain(condition))
        return self._figure(
            search, label, [{'text': self._number(found, digits=0)}] if found else [],
            note=_('lines') if found else '', search=search, tone=tone, optional=optional)

    @api.model
    def ksw_summary(self, domain):
        """The figures of the lines the list currently shows. The two that
        are a question (where the multipliers differ, where the invoice has
        none) narrow the list to it."""
        domain = Domain(domain or [])
        integer = lambda value: self._number(value, digits=0)  # noqa: E731
        [(count, documents, amount, customer, invoice)] = self._read_group(domain, [], [
            '__count', 'bas_key:count_distinct', 'amount:sum', 'customer_factor:sum',
            'invoice_factor:sum'])
        units = self._read_group(domain, ['unit'], ['quantity:sum'])
        figures = [
            self._figure('count', _('Lines'), [{'text': integer(count)}],
                         note=_('in %s documents', integer(documents))),
            self._quantity_figure('quantity', _('Quantity'), units, optional=False),
            self._figure('amount', _('Amount (excl. VAT)'), [{'text': formatLang(
                self.env, amount or 0.0, currency_obj=self.env.company.currency_id)}]),
        ]
        if customer or invoice:
            figures += [
                self._figure('invoice_factor', _('Invoice Multiplier'),
                             [{'text': self._number(invoice)}]),
                self._figure('customer_factor', _('Customer Multiplier'),
                             [{'text': self._number(customer)}]),
            ]
            figures += [
                self._lines_figure(
                    domain, 'differ', _('Multipliers Differ'),
                    Domain('factors_differ', '=', True), tone='warn'),
                self._lines_figure(
                    domain, 'missing', _('No Invoice Multiplier'),
                    Domain('invoice_factor_missing', '=', True), tone='bad'),
            ]
        # The conditions are Domain(...) and not a list of tuples: the term
        # exporter reads a bare "(" after a _() call as a second _() call and
        # would export 'driver_account_id' as a term to translate.
        figures += [
            self._lines_figure(
                domain, 'no_driver_account', _('Driver Not an Analytic Account'),
                Domain('driver_account_id', '=', False) & Domain('driver_cost_centre', '!=', False),
                optional=True),
            self._lines_figure(
                domain, 'no_vehicle_account', _('Vehicle Not an Analytic Account'),
                Domain('vehicle_account_id', '=', False) & Domain('vehicle_cost_centre', '!=', False),
                optional=True),
        ]
        return {'figures': figures, 'shortcuts': []}
