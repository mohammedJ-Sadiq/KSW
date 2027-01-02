from odoo import _, fields, models


class KswStockMovementLine(models.TransientModel):
    _inherit = 'ksw.stock.movement.line'

    # Names, not relations: the rows are a snapshot, and a stock user has no
    # read on hr.employee (a relation to it would fail on his screen).
    x_dispatcher = fields.Char(
        string='Dispatcher', readonly=True,
        help='Who dispatched or sold it at the desk (water delivery notes made '
             'from a dispatch). Empty when the driver issued it himself.')
    # The delivery's cost centres, invoiced or not: an invoice is what puts a
    # sale into the analytic reports, so this is where a delivery made but
    # not billed yet is seen by cost centre.
    x_cc_branch_id = fields.Many2one('account.analytic.account', string='Branch Cost Centre',
                                     readonly=True)
    x_cc_vehicle_id = fields.Many2one('account.analytic.account', string='Vehicle Cost Centre',
                                      readonly=True)
    x_cc_employee_id = fields.Many2one('account.analytic.account', string='Employee Cost Centre',
                                       readonly=True)
    x_driver = fields.Char(
        string='Driver', readonly=True,
        help='Our driver who delivered it. Empty when the customer collected it '
             'with his own tanker.')
    x_tanker = fields.Char(string='Tanker', readonly=True)
    x_branch = fields.Char(string='Branch', readonly=True)

    def _picking_form_ref(self):
        if self.picking_id.sudo().x_is_water_delivery:
            return 'KSW_water_delivery.view_water_delivery_note_form'
        return super()._picking_form_ref()

    def _flow_docs(self):
        """A water note comes from a dispatch, and its invoice is the one the
        note itself names (a monthly invoice bills many notes)."""
        docs = super()._flow_docs()
        note = self.picking_id.sudo()
        if not note.x_is_water_delivery:
            return docs
        dispatch = note.x_dispatch_id
        if dispatch:
            current = next((i for i, doc in enumerate(docs) if doc['current']), len(docs))
            docs.insert(current, self._flow_doc(
                dispatch, _('Dispatch'), date=dispatch.create_date,
                status=self._selection_label(dispatch, 'state'),
                form_ref='KSW_water_delivery.view_water_dispatch_form'))
        invoice = note.x_invoice_id
        if invoice and not any(doc['key'] == 'account.move,%s' % invoice.id for doc in docs):
            docs.append(self._invoice_doc(invoice))
        return docs

    def _peek_sections(self):
        sections = super()._peek_sections()
        trip = [
            self._fact(_('Driver'), self.x_driver, 'x_driver'),
            self._fact(_('Tanker'), self.x_tanker),
            self._fact(_('Dispatcher'), self.x_dispatcher, 'x_dispatcher'),
            self._fact(_('Branch'), self.x_branch),
        ]
        centres = [
            self._fact(_('Branch'), self.x_cc_branch_id.sudo().display_name,
                       'x_cc_branch_id', self.x_cc_branch_id),
            self._fact(_('Vehicle'), self.x_cc_vehicle_id.sudo().display_name,
                       'x_cc_vehicle_id', self.x_cc_vehicle_id),
            self._fact(_('Employee'), self.x_cc_employee_id.sudo().display_name,
                       'x_cc_employee_id', self.x_cc_employee_id),
        ]
        # The trip is what a water note is about: right after the movement.
        sections.insert(1, {'title': _('Trip'), 'facts': trip})
        sections.append({'title': _('Cost Centres'), 'facts': centres})
        return sections


class KswStockMovementWizard(models.TransientModel):
    _inherit = 'ksw.stock.movement.wizard'

    def _line_vals(self):
        vals_list = super()._line_vals()
        picking_ids = {v['picking_id'] for v in vals_list if v.get('picking_id')}
        if not picking_ids:
            return vals_list
        info = {}
        for picking in self.env['stock.picking'].sudo().browse(list(picking_ids)):
            if picking.x_is_water_delivery:
                vehicle, branch, employee = picking._water_cost_centres()
                info[picking.id] = {
                    'x_dispatcher': picking.x_dispatch_id.dispatcher_id.name or False,
                    'x_driver': picking.x_driver_id.name or False,
                    'x_tanker': picking.x_vehicle_id.display_name or False,
                    'x_branch': picking.x_branch_name or False,
                    'x_cc_branch_id': branch.id or False,
                    'x_cc_vehicle_id': vehicle.id or False,
                    'x_cc_employee_id': employee.id or False,
                }
        for vals in vals_list:
            vals.update(info.get(vals.get('picking_id'), {}))
        return vals_list
