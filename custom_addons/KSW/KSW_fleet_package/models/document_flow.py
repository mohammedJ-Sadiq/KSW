"""Related documents: one event, one thread (Dec 2026).

Moving one driver with his vehicle produced eight records across four apps on
KSWCO (ER/0003, ER/0004, ET/0001, VA/0005, HR12/0017, WS19945, HR12/0016,
WS19946), each linking to its neighbour at most. SAP calls the answer
Document Flow: every document shows the whole chain it belongs to. Here each
of the six documents lists, read-only and as links, every document reachable
from it through the links the processes already store. This bridge is the one
module that sees all four apps.
"""
from markupsafe import Markup, escape

from odoo import api, fields, models

FLOW_MODELS = ('ksw.fleet.request', 'ksw.vehicle.custody.request', 'ksw.vehicle.inspection',
               'ksw.workshop.request', 'ksw.employee.request', 'ksw.employee.transfer')
MAX_DOCUMENTS = 25
MAX_DEPTH = 4


class KswDocumentFlow(models.AbstractModel):
    _name = 'ksw.document.flow'
    _description = 'Related Documents'

    @api.model
    def _neighbours(self, record):
        """The documents one link away from `record` (sudo, archived included)."""
        env = record.env
        out = []
        model = record._name
        if model == 'ksw.fleet.request':
            lines = record.release_line_ids
            out += [lines.x_custody_request_id, lines.x_employee_transfer_id,
                    record.move_ids.workshop_request_id,
                    env['ksw.vehicle.custody.request'].search([('fleet_request_id', '=', record.id)]),
                    env['ksw.employee.release.vehicle'].search([('fleet_request_id', '=', record.id)]).request_id]
        elif model == 'ksw.vehicle.custody.request':
            out += [record.fleet_request_id, record.workshop_request_id, record.inspection_id,
                    env['ksw.fleet.release.line'].search([('x_custody_request_id', '=', record.id)]).request_id,
                    env['ksw.employee.release.vehicle'].search([('custody_request_id', '=', record.id)]).request_id]
        elif model == 'ksw.vehicle.inspection':
            out += [record.workshop_request_id, record.handover_id]
        elif model == 'ksw.workshop.request':
            out += [record.x_inspection_id, record.x_repair_request_id,
                    env['ksw.vehicle.custody.request'].search([('workshop_request_id', '=', record.id)]),
                    env['ksw.fleet.move'].search([('workshop_request_id', '=', record.id)]).request_id,
                    env['ksw.workshop.request'].search([('x_repair_request_id', '=', record.id)]),
                    env['ksw.employee.release.vehicle'].search([('receipt_id', '=', record.id)]).request_id]
        elif model == 'ksw.employee.request':
            vehicles = env['ksw.employee.release.vehicle'].search([('request_id', '=', record.id)])
            out += [vehicles.custody_request_id, vehicles.receipt_id, vehicles.fleet_request_id,
                    env['ksw.employee.transfer'].search([('release_line_id.request_id', '=', record.id)]),
                    env['ksw.employee.transfer'].search([('addition_line_id.request_id', '=', record.id)])]
        elif model == 'ksw.employee.transfer':
            out += [record.release_line_id.request_id, record.addition_line_id.request_id,
                    env['ksw.fleet.release.line'].search([('x_employee_transfer_id', '=', record.id)]).request_id]
        return [r for r in out if r]

    @api.model
    def _chain(self, record):
        """Every document reachable from `record`, breadth first, itself excluded."""
        start = record.sudo().with_context(active_test=False)
        seen = {(start._name, start.id)}
        order, frontier = [], [start]
        for _depth in range(MAX_DEPTH):
            following = []
            for rec in frontier:
                for group in self._neighbours(rec):
                    for doc in group:
                        key = (doc._name, doc.id)
                        if key in seen or doc._name not in FLOW_MODELS:
                            continue
                        seen.add(key)
                        order.append(doc)
                        following.append(doc)
                        if len(order) >= MAX_DOCUMENTS:
                            return order
            if not following:
                break
            frontier = following
        return order

    @api.model
    def _status(self, doc):
        if doc._name == 'ksw.workshop.request' and 'x_list_status' in doc._fields and doc.x_list_status:
            return dict(doc._fields['x_list_status']._description_selection(self.env)).get(doc.x_list_status, '')
        if 'state' in doc._fields and doc.state:
            return dict(doc._fields['state']._description_selection(self.env)).get(doc.state, doc.state)
        return ''

    @api.model
    def _subject(self, doc):
        parts = []
        for name in ('vehicle_id', 'employee_id', 'department_id'):
            if name in doc._fields and doc[name]:
                parts.append(doc[name].display_name)
        return ' · '.join(parts[:2])

    @api.model
    def _render(self, record):
        docs = self._chain(record)
        if not docs:
            return False
        rows = Markup('').join(
            Markup('<tr><td><a href="/odoo/%(model)s/%(id)s">%(name)s</a></td><td>%(kind)s</td>'
                   '<td>%(subject)s</td><td>%(status)s</td><td>%(date)s</td></tr>') % {
                'model': doc._name, 'id': doc.id, 'name': doc.display_name,
                'kind': self.env['ir.model']._get(doc._name).name, 'subject': self._subject(doc),
                'status': self._status(doc),
                'date': fields.Date.to_string(doc.create_date.date()) if doc.create_date else ''}
            for doc in sorted(docs, key=lambda d: d.create_date or fields.Datetime.now()))
        head = Markup('<tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th><th>%s</th></tr>') % (
            self.env._('Document'), self.env._('What'), self.env._('About'), self.env._('Status'),
            self.env._('Raised On'))
        return Markup('<table class="table table-sm o_ksw_flow mb-0"><thead>%s</thead><tbody>%s</tbody></table>') % (
            head, rows)


class _FlowField(models.AbstractModel):
    _name = 'ksw.document.flow.mixin'
    _description = 'Related Documents (field)'

    x_flow_html = fields.Html(compute='_compute_flow_html', string='Related Documents', sanitize=False)
    x_flow_count = fields.Integer(compute='_compute_flow_html', string='Related Documents Count')

    def _compute_flow_html(self):
        Flow = self.env['ksw.document.flow']
        for rec in self:
            if not isinstance(rec.id, int):
                rec.x_flow_html, rec.x_flow_count = False, 0
                continue
            html = Flow._render(rec)
            rec.x_flow_html = html
            rec.x_flow_count = html.count('<tr>') - 1 if html else 0


class KswFleetRequestFlow(models.Model):
    _name = 'ksw.fleet.request'
    _inherit = ['ksw.fleet.request', 'ksw.document.flow.mixin']


class KswVehicleCustodyRequestFlow(models.Model):
    _name = 'ksw.vehicle.custody.request'
    _inherit = ['ksw.vehicle.custody.request', 'ksw.document.flow.mixin']


class KswVehicleInspectionFlow(models.Model):
    _name = 'ksw.vehicle.inspection'
    _inherit = ['ksw.vehicle.inspection', 'ksw.document.flow.mixin']


class KswWorkshopRequestFlow(models.Model):
    _name = 'ksw.workshop.request'
    _inherit = ['ksw.workshop.request', 'ksw.document.flow.mixin']


class KswEmployeeRequestFlow(models.Model):
    _name = 'ksw.employee.request'
    _inherit = ['ksw.employee.request', 'ksw.document.flow.mixin']


class KswEmployeeTransferFlow(models.Model):
    _name = 'ksw.employee.transfer'
    _inherit = ['ksw.employee.transfer', 'ksw.document.flow.mixin']
