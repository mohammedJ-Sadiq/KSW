from odoo import api, fields, models


class ItAssetCategory(models.Model):
    _name = 'it.asset.category'
    _description = 'IT Asset Category'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    color = fields.Integer(string='Color')
    icon = fields.Char(help="Font Awesome icon class, e.g. fa-laptop")
    is_printer = fields.Boolean(
        string='Printer Category',
        help="Assets in this category are printers: their form shows the "
             "matching ink/toner cartridge type, fetched from the "
             "Consumables register.",
    )
    x_useful_life_years = fields.Integer(
        string='Useful Life (Years)',
        help='How long an asset of this category is expected to serve; it is then due for replacement. '
             '0: not tracked.')
    active = fields.Boolean(default=True)
    asset_count = fields.Integer(compute='_compute_asset_count')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)

    _name_company_uniq = models.Constraint(
        'unique(name, company_id)',
        'A category with this name already exists.',
    )

    def _compute_asset_count(self):
        counts = self.env['it.asset']._read_group(
            [('category_id', 'in', self.ids)], ['category_id'], ['__count'],
        )
        count_map = {category.id: count for category, count in counts}
        for category in self:
            category.asset_count = count_map.get(category.id, 0)

    _KSW_USEFUL_LIFE = {'category_laptop': 4, 'category_desktop': 5, 'category_monitor': 5,
                        'category_mobile': 3, 'category_printer': 5, 'category_network': 5}

    @api.model
    def _ksw_seed_useful_life(self):
        """Usual refresh cycles for the starting categories; a value IT set is kept."""
        for xmlid, years in self._KSW_USEFUL_LIFE.items():
            category = self.env.ref('KSW_helpdesk.' + xmlid, raise_if_not_found=False)
            if category and not category.x_useful_life_years:
                category.x_useful_life_years = years
        return True

    def action_view_assets(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.name,
            'res_model': 'it.asset',
            'view_mode': 'kanban,list,form',
            'domain': [('category_id', '=', self.id)],
            'context': {'default_category_id': self.id},
        }
