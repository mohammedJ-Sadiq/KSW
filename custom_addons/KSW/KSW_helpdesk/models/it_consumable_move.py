from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.addons.KSW_form_guide import at_field


class ItConsumableMove(models.Model):
    _name = 'it.consumable.move'
    _description = 'IT Consumable Stock Move'
    _order = 'date desc, id desc'

    @api.depends('consumable_id', 'move_type', 'date')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.consumable_id.display_name,
                dict(rec._fields['move_type']._description_selection(rec.env)).get(rec.move_type),
                rec.date and str(rec.date.date()),
            ])) or str(rec.id)

    consumable_id = fields.Many2one('it.consumable', required=True, ondelete='cascade', index=True)
    category_id = fields.Many2one(related='consumable_id.category_id', store=True, readonly=True)
    move_type = fields.Selection([
        ('in', 'Receive'),
        ('out', 'Issue'),
        ('adjustment', 'Stock Count Adjustment'),
    ], required=True, default='out')
    quantity = fields.Integer(required=True, default=1)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    # Only meaningful for 'out' moves - who took the stock.
    employee_id = fields.Many2one('hr.employee', string='Issued To')
    # Optional link to the asset (e.g. printer) the item was used on/for.
    asset_id = fields.Many2one('it.asset', string='Used For')
    supplier_id = fields.Many2one('res.partner', string='Received From')
    done_by = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)
    note = fields.Char()
    company_id = fields.Many2one(related='consumable_id.company_id', store=True, readonly=True)

    @api.constrains('quantity')
    def _check_quantity_positive(self):
        for move in self:
            if move.quantity <= 0:
                raise at_field(
                    ValidationError(_('The quantity of a stock move must be greater than zero.')),
                    move, 'quantity')
