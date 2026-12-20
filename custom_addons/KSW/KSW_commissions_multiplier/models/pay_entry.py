from odoo import fields, models


class KswPayEntryCarried(models.Model):
    """Which paid month a «Driver Trips Remainder» row corrects.

    A paid month is never touched, so what a driver is owed for it is the paid
    amount plus every difference already carried from it. Without the link a
    second change for the same days (or a withdrawn approval) compared the
    re-weighed amount against the paid one only, and paid the difference
    again, or left a withdrawn one with the driver.
    """
    _inherit = 'ksw.pay.entry'

    x_carried_from_id = fields.Many2one(
        'ksw.pay.entry', string='Difference For', readonly=True, index=True,
        ondelete='set null', copy=False,
        help='The paid month this row carries a «الرد المضاعف» difference for.')
    x_multiplier_request_id = fields.Many2one(
        'ksw.client.multiplier.request', string='Multiplier Change', readonly=True,
        index=True, ondelete='set null', copy=False)
