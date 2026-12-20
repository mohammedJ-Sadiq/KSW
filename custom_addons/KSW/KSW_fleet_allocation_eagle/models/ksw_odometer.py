"""Dashboard odometer readings checked against the tracker.

A reading a person types stays the truth. Next to it we keep what the
tracker expected (last recorded reading + km the tracker counted since), so a
typo, a reading from the wrong truck or a swapped dashboard stands out, and
the reading becomes the vehicle's new anchor.
"""
from odoo import api, fields, models

TOLERANCE_KM = 500         # tracker km and wheel km drift apart a little
TOLERANCE_SHARE = 0.05     # ...and by a share of the distance between readings


def odometer_off(reading, expected, anchor):
    if not (reading and expected):
        return False
    tolerance = max(TOLERANCE_KM, TOLERANCE_SHARE * max(expected - (anchor or 0), 0))
    return abs(reading - expected) > tolerance


class KswWorkshopRequest(models.Model):
    _inherit = 'ksw.workshop.request'

    x_tracker_odometer = fields.Float('Tracker Odometer', readonly=True, copy=False,
                                      help="The tracker's own counter when the reading was recorded.")
    x_expected_odometer = fields.Integer(
        'Expected from Tracker', readonly=True, copy=False,
        help='The last recorded dashboard reading plus the km the tracker counted since.')
    x_odometer_off_tracker = fields.Boolean(
        'Odometer Differs from Tracker', readonly=True, copy=False, index=True,
        help='The reading is far from what the tracker expected: check it against the dashboard.')

    def _ksw_expected_odometer(self):
        """What the tracker expects for this request. Once stamped, the request
        keeps its own expectation (moved on by the km driven since), so
        correcting a typo is not judged against the typo it just anchored."""
        self.ensure_one()
        vehicle = self.vehicle_id.sudo()
        tracker = vehicle.x_eagle_asset_id.odometer_km
        if self.x_expected_odometer and self.x_tracker_odometer and tracker >= self.x_tracker_odometer:
            return round(self.x_expected_odometer + tracker - self.x_tracker_odometer)
        return vehicle._eagle_expected_odometer() if vehicle else 0

    @api.onchange('vehicle_id', 'odometer_reading', 'x_odometer_restarted')
    def _onchange_tracker_odometer(self):
        for req in self:
            vehicle = req.vehicle_id
            expected = req._ksw_expected_odometer()
            req.x_expected_odometer = expected
            req.x_odometer_off_tracker = not req.x_odometer_restarted and odometer_off(
                req.odometer_reading, expected, vehicle.x_odometer_anchor)

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        requests.filtered('odometer_reading')._ksw_stamp_tracker_odometer()
        return requests

    def write(self, vals):
        res = super().write(vals)
        if vals.get('odometer_reading') and not self.env.context.get('ksw_odometer_stamp'):
            self._ksw_stamp_tracker_odometer()
        return res

    def _ksw_stamp_tracker_odometer(self):
        for req in self.sudo():
            vehicle = req.vehicle_id
            tracker = vehicle.x_eagle_asset_id.odometer_km
            if not (vehicle and tracker and req.odometer_reading):
                continue
            expected = req._ksw_expected_odometer()
            req.with_context(ksw_odometer_stamp=True).write({
                'x_tracker_odometer': tracker,
                'x_expected_odometer': expected,
                'x_odometer_off_tracker': not req.x_odometer_restarted and odometer_off(
                    req.odometer_reading, expected, vehicle.x_odometer_anchor),
            })
            vehicle._eagle_anchor_odometer(req.odometer_reading)


class KswFleetMove(models.Model):
    _inherit = 'ksw.fleet.move'

    def write(self, vals):
        res = super().write(vals)
        if vals.get('received_odometer'):
            for move in self:
                move.vehicle_id._eagle_anchor_odometer(move.received_odometer)
        return res


class KswFleetReceiveWizardLine(models.TransientModel):
    _inherit = 'ksw.fleet.receive.wizard.line'

    expected_odometer = fields.Integer('Expected from Tracker', compute='_compute_expected_odometer')

    @api.depends('move_id')
    def _compute_expected_odometer(self):
        for line in self:
            vehicle = line.move_id.vehicle_id.sudo()
            line.expected_odometer = vehicle._eagle_expected_odometer() if vehicle else 0
