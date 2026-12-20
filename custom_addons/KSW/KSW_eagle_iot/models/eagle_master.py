"""Eagle-IoT master data mirrored into Odoo.

These records are a read-only copy: Eagle is the system of record and the
sync overwrites them. Nobody edits them in Odoo (no write ACL at all), so a
change made here could never silently disagree with the platform.
"""
import json

from odoo import api, fields, models


class KswEagleMixin(models.AbstractModel):
    _name = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT mirrored record'

    eagle_id = fields.Integer('Eagle ID', required=True, index=True, readonly=True)
    active = fields.Boolean(default=True, help='Unticked when the record disappears from Eagle.')
    last_sync = fields.Datetime('Last Synced', readonly=True)


class KswEagleSite(models.Model):
    _name = 'ksw.eagle.site'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Site'
    _order = 'name'

    name = fields.Char(required=True)
    country_name = fields.Char('Country')
    contact_phone = fields.Char('Phone')
    email = fields.Char()
    enabled = fields.Boolean()
    color = fields.Char()
    asset_ids = fields.One2many('ksw.eagle.asset', 'site_id', 'Assets')
    asset_count = fields.Integer(compute='_compute_asset_count')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle site is already synced.')

    @api.depends('asset_ids')
    def _compute_asset_count(self):
        for rec in self:
            rec.asset_count = len(rec.asset_ids)


class KswEagleCategory(models.Model):
    _name = 'ksw.eagle.category'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Asset Category'
    _order = 'name'

    name = fields.Char(required=True)
    site_name = fields.Char('Site')
    email = fields.Char('Alert E-mail')
    enabled = fields.Boolean()
    max_assets = fields.Integer()
    mileage_alert_km = fields.Float('Mileage Alert (km)')
    continuous_driving_minutes = fields.Integer('Continuous Driving Limit (min)')
    utilization = fields.Text('Working Hours', help='Utilisation window per weekday, as defined on Eagle.')
    asset_ids = fields.One2many('ksw.eagle.asset', 'category_id', 'Assets')
    asset_count = fields.Integer(compute='_compute_asset_count')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle category is already synced.')

    @api.depends('asset_ids')
    def _compute_asset_count(self):
        for rec in self:
            rec.asset_count = len(rec.asset_ids)


class KswEagleDriver(models.Model):
    _name = 'ksw.eagle.driver'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Driver / Employee'
    _order = 'name'

    name = fields.Char(required=True)
    driver_code = fields.Char('Driver Code', index=True, help='The driver code Eagle uses (API key mode).')
    is_driver = fields.Boolean('Driver')
    phone = fields.Char()
    email = fields.Char()
    rfid = fields.Char('RFID / iButton')
    id_number = fields.Char('ID Number')
    site_name = fields.Char('Site')
    category_name = fields.Char('Category')
    hire_date = fields.Date()
    register_with_wasl = fields.Boolean('Registered with WASL')
    image_url = fields.Char('Photo URL')
    asset_ids = fields.One2many('ksw.eagle.asset', 'driver_id', 'Assigned Assets')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle employee is already synced.')


class KswEagleDevice(models.Model):
    _name = 'ksw.eagle.device'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT GPS Device'
    _order = 'name'
    _rec_name = 'name'

    name = fields.Char('Reference', required=True)
    imei = fields.Char('IMEI', index=True)
    device_type = fields.Char('Model')
    msisdn = fields.Char('SIM Number')
    iccid = fields.Char('ICCID')
    asset_id = fields.Many2one('ksw.eagle.asset', 'Installed On', readonly=True,
                               help='Matched by IMEI at every sync.')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle device is already synced.')


class KswEagleTrailer(models.Model):
    _name = 'ksw.eagle.trailer'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Trailer'
    _order = 'name'

    name = fields.Char('Reference', required=True)
    trailer_type = fields.Char('Type')
    beacon = fields.Char()
    category_name = fields.Char('Category')
    site_name = fields.Char('Site')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle trailer is already synced.')


class KswEagleFuelType(models.Model):
    _name = 'ksw.eagle.fuel.type'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Fuel Type'
    _order = 'name'

    name = fields.Char(required=True)
    description = fields.Char()
    fuel_price = fields.Float('Price per Litre', digits=(16, 2))

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle fuel type is already synced.')


class KswEagleGeofence(models.Model):
    _name = 'ksw.eagle.geofence'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Geofence'
    _order = 'name'

    name = fields.Char('Title', required=True)
    shape_type = fields.Selection([
        ('circle', 'Circle'), ('polygon', 'Polygon'),
        ('rectangle', 'Rectangle'), ('polyline', 'Route (polyline)'),
    ])
    shape_json = fields.Text('Shape', help='Normalised shape used by the live map.')
    color = fields.Char()
    speed_limit = fields.Integer('Speed Limit (km/h)')
    geofence_type = fields.Char('Type')
    severity = fields.Char()
    enabled = fields.Boolean('Enabled on Eagle')
    created_by = fields.Char()
    tag_names = fields.Char('Tags')
    remote_create_date = fields.Datetime('Created on Eagle')
    asset_ids = fields.Many2many('ksw.eagle.asset', string='Assets')
    asset_count = fields.Integer('Assets Count')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle geofence is already synced.')

    @api.model
    def _normalise_shape(self, shape_type, shape):
        """One shape format for the map, whatever form Eagle stored.

        Circle ``{center, radius}``; rectangle ``{coords: {north, south, east,
        west}}``; polygon a list of ``{lat, lng}``; polyline
        ``{coords: {"0": {lat, lng}, ...}}`` (an object keyed by index).
        """
        def pt(p):
            return [float(p['lat']), float(p['lng'])]
        try:
            if shape_type == 'circle':
                return {'type': 'circle', 'center': pt(shape['center']), 'radius': float(shape.get('radius') or 0)}
            if shape_type == 'rectangle':
                c = shape['coords']
                return {'type': 'rectangle', 'bounds': [[c['south'], c['west']], [c['north'], c['east']]]}
            points = shape
            if isinstance(points, dict):
                points = points.get('coords', points)
            if isinstance(points, dict):
                points = [points[k] for k in sorted(points, key=lambda k: int(k) if str(k).isdigit() else 0)]
            return {'type': 'polyline' if shape_type == 'polyline' else 'polygon',
                    'points': [pt(p) for p in points or []]}
        except (KeyError, TypeError, ValueError):
            return None

    def _map_shape(self):
        self.ensure_one()
        try:
            return json.loads(self.shape_json) if self.shape_json else None
        except ValueError:
            return None
