from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class KswWaterSite(models.Model):
    _name = 'ksw.water.site'
    _description = 'Water Filling Site'
    _order = 'name'

    name = fields.Char(required=True, translate=True)
    bas_branch = fields.Char('BAS Branch', required=True,
                             help='The branch code of the delivery notes issued here. Trucks whose notes carry '
                                  'this code are followed from this site.')
    latitude = fields.Float(digits=(10, 7), required=True)
    longitude = fields.Float(digits=(10, 7), required=True)
    radius_m = fields.Integer('Radius (m)', default=350, required=True,
                              help='A truck this close to the point is at the filling site.')
    active = fields.Boolean(default=True)

    @api.constrains('latitude', 'longitude', 'radius_m')
    def _check_position(self):
        for site in self:
            if not (15 < site.latitude < 33 and 34 < site.longitude < 57):
                raise ValidationError(_('%s: the position is outside Saudi Arabia. Check latitude and longitude.',
                                        site.name))
            if not 50 <= site.radius_m <= 3000:
                raise ValidationError(_('%s: the radius is between 50 and 3,000 metres.', site.name))
