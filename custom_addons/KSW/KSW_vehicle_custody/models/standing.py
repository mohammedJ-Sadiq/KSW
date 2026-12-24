from markupsafe import Markup

from odoo import _, api, fields, models

from .ksw_vehicle_custody_request import OPEN_STATES


class KswFleetRequestStanding(models.Model):
    """Where a vehicle request stands once the GM has decided (user,
    2026-12-24): each vehicle's open receipt, inspection or handover form,
    who it waits for by name and for how long. The request is read by people
    who never open those forms; they are told here whose turn it is."""
    _inherit = 'ksw.fleet.request'

    x_standing_html = fields.Html(string='Where It Stands', compute='_compute_standing_html', sanitize=False)

    def _ksw_standing_lines(self):
        """[{record, vehicle, step, users, since}] for what is open under
        this request: the GM's own decision, then the documents carrying it
        out. A receipt waiting for its inspection or its handover is told by
        that form."""
        self.ensure_one()
        request = self.sudo()
        if request.state != 'submitted':
            return []
        Overview = self.env['ksw.vehicle.request.overview']
        lines = []

        def add(records, vehicle, step, since):
            who = Overview._ksw_waiting_users(records)
            for record in records:
                lines.append({'record': record, 'vehicle': vehicle(record), 'step': step(record),
                              'users': who[record.id], 'since': since(record)})

        def label(record, field):
            return dict(record._fields[field]._description_selection(self.env)).get(record[field]) or ''

        if request.x_progress == 'gm':
            add(request, lambda r: '', lambda r: label(r, 'x_progress'), lambda r: r.submitted_date)
        for line in request.addition_line_ids.filtered(lambda l: l.status == 'waiting_external'):
            # Bought or rented outside: nobody's step until it arrives, then
            # the GM gives it from the pool.
            lines.append({'record': request, 'vehicle': '', 'users': self.env['res.users'], 'since': request.submitted_date,
                          'step': _('Waiting for %s outside vehicle(s) to arrive',
                                    line.external_quantity - line.external_received_quantity)})
        moves = (request.move_ids | request.release_line_ids.move_ids | request.addition_line_ids.move_ids).filtered(
            lambda m: m.state != 'cancelled')
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        forms = (moves.x_custody_request_ids | request.release_line_ids.x_custody_request_id
                 | Form.search([('fleet_request_id', '=', request.id)])).filtered(lambda f: f.state in OPEN_STATES)
        receipts = moves.workshop_request_id.filtered(
            lambda r: r.state in ('new', 'in_progress') and r.x_receipt_step in ('arrival', 'check', 'inspection'))
        inspections = receipts.filtered(lambda r: r.x_receipt_step == 'inspection').x_inspection_id.filtered(
            lambda i: i.state == 'workshop')
        receipts = receipts.filtered(lambda r: r.x_receipt_step != 'inspection')
        add(receipts, lambda r: r.vehicle_id.name, lambda r: label(r, 'x_list_status'),
            lambda r: r.x_receipt_since or r.create_date)
        add(inspections, lambda r: r.vehicle_id.name,
            lambda r: _('Vehicle Inspection: %s', label(r, 'state')), lambda r: r.x_step_since or r.create_date)
        add(forms, lambda r: r.vehicle_id.name, lambda r: label(r, 'x_waiting_on'),
            lambda r: r.x_step_since or r.create_date)
        return lines

    @api.depends_context('uid')
    def _compute_standing_html(self):
        now = fields.Datetime.now()
        head = Markup('<thead><tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th><th class="text-end">%s</th></tr></thead>') % (
            _('Vehicle'), _('Where'), _('Step'), _('Waiting For'), _('Days'))
        for request in self:
            rows = Markup('')
            for line in request._ksw_standing_lines():
                record = line['record']
                where = record.name if record._name == request._name else Markup(
                    '<a href="/odoo/%(m)s/%(i)s">%(n)s</a>') % {'m': record._name, 'i': record.id, 'n': record.name}
                rows += Markup('<tr><td>%(v)s</td><td>%(w)s</td><td>%(s)s</td><td><b>%(u)s</b></td>'
                               '<td class="text-end">%(d)s</td></tr>') % {
                    'v': line['vehicle'] or '', 'w': where, 's': line['step'],
                    'u': ', '.join(line['users'].mapped('name')) or _('Nobody yet'),
                    'd': (now - line['since']).days if line['since'] else ''}
            request.x_standing_html = Markup('<table class="table table-sm mb-0">%s<tbody>%s</tbody></table>') % (
                head, rows) if rows else False


class KswFleetMoveArrival(models.Model):
    _inherit = 'ksw.fleet.move'

    @api.model
    def _ksw_arrival_note(self):
        # Transfers to Receive is hidden here: the handover is the arrival.
        return _('Its supervisor names the driver on the vehicle handover form (Home, Waiting for you); '
                 'the workshop then hands it over.')


class KswDocumentRequestHandover(models.Model):
    """A handover waiting for a driver's documents goes on by itself when HR
    registers them, and back to its supervisor when the request is dropped."""
    _inherit = 'ksw.document.request'

    def _ksw_close_with(self, doc):
        res = super()._ksw_close_with(doc)
        self.env['ksw.vehicle.custody.request']._ksw_documents_arrived(
            self.sudo().employee_id, self.sudo().vehicle_id)
        return res

    def action_cancel(self):
        res = super().action_cancel()
        self.env['ksw.vehicle.custody.request']._ksw_documents_dropped(self.sudo().employee_id)
        return res
