"""An IT asset (KSW register; IT uplift Dec 2026).

Checked against ServiceNow Hardware Asset Management, Freshservice and
Snipe-IT. Each was added because a pro register does it and KSW needed it:

* Repair while in someone's custody: the asset goes to repair and comes back
  to the same holder (ServiceNow "In maintenance" keeps "assigned to").
* End of life records why and how: disposal method (scrapped, sold, donated,
  returned to the vendor) or lost / stolen, and who held it.
* Useful life per category: the date each asset is due for replacement.
* Custody check once a year (Snipe-IT audits and acceptance; the Saudi
  custody acknowledgement): the holder confirms they still have it, or IT
  checks it in the store. Due 12 months after the last check, assignment or
  registration, so nothing falls due the day this ships.
* Leaving holders (Freshservice "reclaim assets"): an asset whose holder is
  archived or has an end-of-service request open waits for IT on Home.
"""
from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from odoo.addons.KSW_service_desk.models.service_ticket_mixin import wanted_from

WARRANTY_WARNING_DAYS = 30
CHECK_EVERY_DAYS = 365
AGENT = 'KSW_helpdesk.group_helpdesk_agent'
END_METHODS = [('scrapped', 'Scrapped'), ('sold', 'Sold'), ('donated', 'Donated'),
               ('returned_vendor', 'Returned to the Vendor'), ('other', 'Other'),
               ('lost', 'Lost'), ('stolen', 'Stolen')]


class ItAsset(models.Model):
    _name = 'it.asset'
    _description = 'IT Asset'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc, id desc'
    _rec_names_search = ['name', 'asset_tag', 'serial_number']

    # ------------------------------------------------------------------
    # Identification
    # ------------------------------------------------------------------
    asset_tag = fields.Char(
        string='Asset Tag', required=True, copy=False, readonly=True,
        default='New', tracking=True,
    )
    name = fields.Char(
        string='Asset Name', required=True, tracking=True,
        help="Short description, e.g. 'Dell Latitude 5420 Laptop'.",
    )
    category_id = fields.Many2one(
        'it.asset.category', string='Category', required=True, tracking=True,
    )
    brand = fields.Char()
    model_name = fields.Char(string='Model')
    serial_number = fields.Char(string='Serial / IMEI', tracking=True)
    image_1920 = fields.Image(max_width=1920, max_height=1920)
    image_128 = fields.Image(
        string='Photo (128)', related='image_1920', max_width=128, max_height=128, store=True,
    )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    state = fields.Selection([
        ('available', 'Available'),
        ('assigned', 'Assigned'),
        ('maintenance', 'In Repair'),
        ('retired', 'Retired'),
        ('lost', 'Lost / Stolen'),
    ], string='Status', default='available', required=True, tracking=True)
    active = fields.Boolean(default=True)
    employee_id = fields.Many2one(
        'hr.employee', string='Assigned To', tracking=True, readonly=True, copy=False,
    )
    department_id = fields.Many2one(
        related='employee_id.department_id', store=True, readonly=True,
    )

    # ------------------------------------------------------------------
    # Procurement / warranty
    # ------------------------------------------------------------------
    location = fields.Char(help="Physical location, e.g. 'HQ - 3rd Floor Store'.")
    supplier_id = fields.Many2one('res.partner', string='Vendor')
    purchase_date = fields.Date()
    currency_id = fields.Many2one(related='company_id.currency_id')
    purchase_value = fields.Monetary(currency_field='currency_id')
    warranty_expiry_date = fields.Date(tracking=True)
    warranty_status = fields.Selection([
        ('none', 'No Warranty'),
        ('valid', 'Valid'),
        ('expiring', 'Expiring Soon'),
        ('expired', 'Expired'),
    ], compute='_compute_warranty_status', search='_search_warranty_status')
    notes = fields.Text()
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    color = fields.Integer(related='category_id.color', store=True, readonly=True)

    # ------------------------------------------------------------------
    # Repair, end of life, replacement
    # ------------------------------------------------------------------
    x_state_before_repair = fields.Selection([('available', 'Available'), ('assigned', 'Assigned')], string='Before Repair',
                                             readonly=True, copy=False)
    x_end_date = fields.Date(string='Ended On', readonly=True, copy=False, tracking=True)
    x_end_method = fields.Selection(END_METHODS, string='How It Ended', readonly=True, copy=False, tracking=True)
    x_end_reason = fields.Text(string='Why', readonly=True, copy=False)
    x_lost_employee_id = fields.Many2one('hr.employee', string='Held By When Lost', readonly=True, copy=False)
    x_replace_on = fields.Date(string='Due for Replacement', compute='_compute_replace_on', store=True,
                               help="Purchase date plus the category's useful life.")
    x_age_years = fields.Float(string='Age (Years)', compute='_compute_replace_on', digits=(4, 1))

    # ------------------------------------------------------------------
    # Custody check and leaving holders
    # ------------------------------------------------------------------
    x_last_verified = fields.Date(string='Last Checked', readonly=True, copy=False, tracking=True)
    x_verified_by_id = fields.Many2one('res.users', string='Checked By', readonly=True, copy=False)
    x_verified_how = fields.Selection([('holder', 'Confirmed by the holder'), ('it', 'Seen by IT')],
                                      string='How', readonly=True, copy=False)
    x_next_verification = fields.Date(string='Next Check', compute='_compute_next_verification', store=True,
                                      help='12 months after the last check, the current assignment or the '
                                           'registration, whichever is latest.')
    x_holder_leaving = fields.Boolean(string='Holder Leaving', compute='_compute_holder_leaving',
                                      search='_search_holder_leaving',
                                      help='The holder is archived, or has an end-of-service request open.')
    x_waiting_reason = fields.Char(string='Waiting For', compute='_compute_waiting_reason')
    x_is_pending_my_action = fields.Boolean(string='Waiting for Me', compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action')
    x_is_mine = fields.Boolean(compute='_compute_is_mine')

    # ------------------------------------------------------------------
    # Related records
    # ------------------------------------------------------------------
    assignment_ids = fields.One2many('it.asset.assignment', 'asset_id', string='Assignment History')
    assignment_count = fields.Integer(compute='_compute_assignment_count')
    maintenance_ids = fields.One2many('it.asset.maintenance', 'asset_id', string='Maintenance History')
    maintenance_count = fields.Integer(compute='_compute_maintenance_count')

    # ------------------------------------------------------------------
    # Printer consumables
    # ------------------------------------------------------------------
    is_printer = fields.Boolean(related='category_id.is_printer', store=True, readonly=True)
    cartridge_ids = fields.Many2many(
        'it.consumable', string='Ink / Cartridge',
        compute='_compute_cartridge_ids',
        help="Consumables from the Consumables register whose 'Compatible "
             "With' matches this printer's model.",
    )
    cartridge_type = fields.Char(
        string='Ink / Cartridge Type', compute='_compute_cartridge_ids',
        help="Cartridge category (Ink / Toner) fetched from the matching "
             "consumable(s), based on this printer's model.",
    )

    _asset_tag_uniq = models.Constraint(
        'unique(asset_tag)',
        'This asset tag already exists.',
    )

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------
    def _compute_display_name(self):
        for asset in self:
            asset.display_name = f'[{asset.asset_tag}] {asset.name}'

    def _compute_assignment_count(self):
        counts = self.env['it.asset.assignment']._read_group(
            [('asset_id', 'in', self.ids)], ['asset_id'], ['__count'],
        )
        count_map = {asset.id: count for asset, count in counts}
        for asset in self:
            asset.assignment_count = count_map.get(asset.id, 0)

    def _compute_maintenance_count(self):
        counts = self.env['it.asset.maintenance']._read_group(
            [('asset_id', 'in', self.ids)], ['asset_id'], ['__count'],
        )
        count_map = {asset.id: count for asset, count in counts}
        for asset in self:
            asset.maintenance_count = count_map.get(asset.id, 0)

    @api.depends('is_printer', 'model_name')
    def _compute_cartridge_ids(self):
        for asset in self:
            consumables = self.env['it.consumable']
            if asset.is_printer and asset.model_name:
                # sudo(): a regular employee viewing their own printer in
                # "My Assets" has no ACL on it.consumable at all (IT Team
                # only - see security.xml). This is a harmless lookup, not
                # a data leak, so read it as sudo (see gotcha #5 pattern).
                consumables = self.env['it.consumable'].sudo().search([
                    ('active', '=', True),
                    ('category_id.is_ink_toner', '=', True),
                    ('compatible_with', 'ilike', asset.model_name),
                ])
            # sudo() again on the assignment itself: setting a many2many
            # field's cache still makes the ORM validate/relate the target
            # records through *this* record's own (non-sudo) env, which
            # would re-raise the same AccessError even though the search
            # above already ran as sudo.
            asset.sudo().cartridge_ids = consumables
            if not asset.is_printer:
                asset.cartridge_type = False
            elif consumables:
                asset.cartridge_type = ', '.join(sorted(set(consumables.mapped('category_id.name'))))
            else:
                asset.cartridge_type = _('No matching consumable registered')

    @api.depends('warranty_expiry_date')
    def _compute_warranty_status(self):
        today = fields.Date.context_today(self)
        warn_before = today + relativedelta(days=WARRANTY_WARNING_DAYS)
        for asset in self:
            if not asset.warranty_expiry_date:
                asset.warranty_status = 'none'
            elif asset.warranty_expiry_date < today:
                asset.warranty_status = 'expired'
            elif asset.warranty_expiry_date <= warn_before:
                asset.warranty_status = 'expiring'
            else:
                asset.warranty_status = 'valid'

    def _search_warranty_status(self, operator, value):
        # Odoo 19 hands '=' / '!=' over as 'in' / 'not in' with an OrderedSet,
        # which is not a set (gotcha #24; this fix was lost once, Sep 2026).
        if operator in ('in', 'not in'):
            wanted, negate = list(value), operator == 'not in'
        elif operator in ('=', '!='):
            wanted, negate = [value], operator == '!='
        else:
            return NotImplemented
        today = fields.Date.context_today(self)
        warn_before = today + relativedelta(days=WARRANTY_WARNING_DAYS)
        parts = {
            'none': Domain('warranty_expiry_date', '=', False),
            'expired': Domain('warranty_expiry_date', '<', today),
            'expiring': Domain('warranty_expiry_date', '>=', today) & Domain('warranty_expiry_date', '<=', warn_before),
            'valid': Domain('warranty_expiry_date', '>', warn_before),
        }
        domain = Domain.OR([parts[w] for w in wanted if w in parts]) if any(w in parts for w in wanted) \
            else Domain.FALSE
        return ~domain if negate else domain

    @api.depends('purchase_date', 'category_id.x_useful_life_years')
    def _compute_replace_on(self):
        today = fields.Date.context_today(self)
        for asset in self:
            years = asset.category_id.x_useful_life_years
            asset.x_replace_on = asset.purchase_date + relativedelta(years=years) \
                if asset.purchase_date and years else False
            asset.x_age_years = (today - asset.purchase_date).days / 365.25 if asset.purchase_date else 0.0

    @api.depends('x_last_verified', 'create_date', 'state', 'assignment_ids.date_assigned', 'assignment_ids.state')
    def _compute_next_verification(self):
        for asset in self:
            if asset.state in ('retired', 'lost'):
                asset.x_next_verification = False
                continue
            active = asset.assignment_ids.filtered(lambda a: a.state == 'active')
            starts = [d for d in [asset.x_last_verified, asset.create_date and asset.create_date.date()]
                      + active.mapped('date_assigned') if d]
            asset.x_next_verification = max(starts) + relativedelta(days=CHECK_EVERY_DAYS) if starts else False

    @api.model
    def _leaving_employee_ids(self):
        """Holders who are archived, or have an end-of-service request open
        (KSW_eos_leave, read only when installed)."""
        Emp = self.env['hr.employee'].sudo().with_context(active_test=False)
        holders = self.sudo().search([('employee_id', '!=', False)]).employee_id.with_context(active_test=False)
        leaving = set(holders.filtered(lambda e: not e.active).ids)
        Leave = self.env['hr.leave'] if 'hr.leave' in self.env else None
        if Leave is not None and 'x_is_eos_leave' in Leave._fields and holders:
            eos = Leave.sudo().search([('x_is_eos_leave', '=', True), ('employee_id', 'in', holders.ids),
                                       ('state', 'not in', ('refuse', 'cancel'))])
            leaving |= set(eos.employee_id.ids)
        return Emp.browse(sorted(leaving)).ids

    def _compute_holder_leaving(self):
        leaving = set(self._leaving_employee_ids())
        for asset in self:
            asset.x_holder_leaving = asset.employee_id.id in leaving

    def _search_holder_leaving(self, operator, value):
        wanted = wanted_from(operator, value)
        if wanted is None:
            return NotImplemented
        domain = Domain('employee_id', 'in', self._leaving_employee_ids())
        return domain if wanted else ~domain

    def _my_employee_ids(self):
        return self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)]).ids

    @api.depends_context('uid')
    def _compute_is_mine(self):
        mine = set(self._my_employee_ids())
        for asset in self:
            asset.x_is_mine = asset.employee_id.id in mine

    def _pending_domain(self):
        today = fields.Date.context_today(self)
        domain = Domain('employee_id', 'in', self._my_employee_ids()) & \
            Domain('state', 'in', ('assigned', 'maintenance')) & Domain('x_next_verification', '<=', today)
        if self.env.user.has_group(AGENT):
            domain |= Domain('x_holder_leaving', '=', True) & Domain('state', 'in', ('assigned', 'maintenance'))
            domain |= Domain('state', '=', 'available') & Domain('x_next_verification', '<=', today)
            domain |= Domain('state', '=', 'maintenance') & Domain('maintenance_ids', 'any', [
                ('state', '=', 'in_progress'), ('expected_date', '<', today)])
        return domain

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(Domain('id', 'in', self.ids) & self._pending_domain()).ids) if self.ids else set()
        for asset in self:
            asset.x_is_pending_my_action = asset.id in mine

    def _search_is_pending_my_action(self, operator, value):
        wanted = wanted_from(operator, value)
        if wanted is None:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain

    @api.depends_context('uid')
    def _compute_waiting_reason(self):
        today = fields.Date.context_today(self)
        leaving = set(self._leaving_employee_ids())
        mine = set(self._my_employee_ids())
        for asset in self:
            reason = False
            if asset.employee_id.id in leaving and asset.state in ('assigned', 'maintenance'):
                reason = _('Collect it: the holder is leaving')
            elif asset.state == 'maintenance' and asset.maintenance_ids.filtered(
                    lambda m: m.state == 'in_progress' and m.expected_date and m.expected_date < today):
                reason = _('Chase the repair: past its expected date')
            elif asset.x_next_verification and asset.x_next_verification <= today:
                if asset.employee_id.id in mine:
                    reason = _('Confirm you still have it')
                elif asset.state == 'available':
                    reason = _('Check it in the store')
                elif asset.employee_id:
                    reason = _('%s to confirm custody', asset.employee_id.sudo().name)
            asset.x_waiting_reason = reason

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('asset_tag', 'New') == 'New':
                vals['asset_tag'] = self.env['ir.sequence'].next_by_code('it.asset') or 'New'
        return super().create(vals_list)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_open_assign_wizard(self):
        self.ensure_one()
        if self.state != 'available':
            raise UserError(_('Only an available asset can be assigned. Return or repair it first.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Assign Asset'),
            'res_model': 'it.asset.assignment',
            'view_mode': 'form',
            'views': [(self.env.ref('KSW_helpdesk.it_asset_assignment_view_form_dialog').id, 'form')],
            'target': 'new',
            'context': {'default_asset_id': self.id},
        }

    def action_open_return_wizard(self):
        self.ensure_one()
        if self.state != 'assigned':
            raise UserError(_('This asset is not currently assigned.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Return Asset'),
            'res_model': 'it.asset.return.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_asset_id': self.id},
        }

    def _check_agent(self):
        if not self.env.su and not self.env.user.has_group(AGENT):
            raise UserError(_('Only the IT Team does this.'))

    def action_send_maintenance(self):
        """Open the repair record: what is wrong, who repairs it, when back.
        An asset in someone's custody keeps its holder while in repair."""
        self.ensure_one()
        self._check_agent()
        if self.state not in ('available', 'assigned'):
            raise UserError(_('Only an available or assigned asset can go to repair.'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Send to Repair'), 'res_model': 'it.asset.maintenance',
            'views': [(self.env.ref('KSW_helpdesk.it_asset_maintenance_view_form_dialog').id, 'form')],
            'target': 'new', 'context': {'default_asset_id': self.id},
        }

    def _start_repair(self):
        for asset in self:
            if asset.state not in ('available', 'assigned'):
                raise UserError(_('%s is not available or assigned: it cannot go to repair.', asset.display_name))
            asset.write({'x_state_before_repair': asset.state, 'state': 'maintenance'})

    def action_return_from_maintenance(self):
        self._check_agent()
        for asset in self:
            if asset.state != 'maintenance':
                raise UserError(_('This asset is not in maintenance.'))
            asset.maintenance_ids.filtered(lambda m: m.state == 'in_progress').write({
                'state': 'done', 'date_end': fields.Date.context_today(self)})
            asset._end_repair()

    def _end_repair(self):
        for asset in self.filtered(lambda a: a.state == 'maintenance'):
            back = 'assigned' if asset.employee_id else 'available'
            asset.write({'state': back, 'x_state_before_repair': False})

    def action_open_end(self):
        self.ensure_one()
        self._check_agent()
        mode = self.env.context.get('ksw_end_mode', 'retire')
        return {
            'type': 'ir.actions.act_window', 'res_model': 'it.asset.end.wizard', 'view_mode': 'form',
            'target': 'new', 'name': _('Mark as Lost / Stolen') if mode == 'lost' else _('Retire Asset'),
            'context': {'default_asset_id': self.id, 'default_mode': mode},
        }

    def _do_lost(self, method, reason, date=None):
        """Lost or stolen: the holder's assignment closes, and who held it is kept."""
        self._check_agent()
        date = date or fields.Date.context_today(self)
        for asset in self:
            if asset.state not in ('available', 'assigned', 'maintenance'):
                raise UserError(_('%s is already out of service.', asset.display_name))
            holder = asset.employee_id
            asset.assignment_ids.filtered(lambda a: a.state == 'active').write({
                'state': 'returned', 'date_returned': date,
                'notes': _('Reported %(how)s: %(why)s', how=dict(END_METHODS)[method].lower(), why=reason)})
            asset.maintenance_ids.filtered(lambda m: m.state == 'in_progress').write({'state': 'done', 'date_end': date})
            asset.write({'state': 'lost', 'employee_id': False, 'x_lost_employee_id': holder.id,
                         'x_end_date': date, 'x_end_method': method, 'x_end_reason': reason,
                         'x_state_before_repair': False})

    def _do_retire(self, method, reason, date=None):
        self._check_agent()
        for asset in self:
            if asset.state not in ('available', 'lost'):
                raise UserError(_('Return or repair this asset before retiring it.'))
            vals = {'state': 'retired', 'active': False, 'x_end_reason': reason,
                    'x_end_date': date or fields.Date.context_today(self)}
            if asset.state != 'lost':
                vals['x_end_method'] = method
            asset.write(vals)

    # Kept for scripts and old buttons: same rules, with a default reason.
    def action_mark_lost(self):
        self._do_lost('lost', _('Recorded as lost.'))

    def action_retire(self):
        self._do_retire('other', _('Retired.'))

    def action_confirm_custody(self):
        """The holder confirms they still have it; an IT agent records seeing it."""
        today = fields.Date.context_today(self)
        mine = set(self._my_employee_ids())
        is_agent = self.env.user.has_group(AGENT)
        for asset in self:
            if asset.employee_id.id in mine:
                how = 'holder'
            elif is_agent or self.env.su:
                how = 'it'
            else:
                raise UserError(_('Only its holder or the IT Team confirms %s.', asset.display_name))
            asset.sudo().write({'x_last_verified': today, 'x_verified_by_id': self.env.uid, 'x_verified_how': how})
            asset.sudo().message_post(
                body=_('Custody confirmed by %s.', self.env.user.name) if how == 'holder'
                else _('Seen by IT (%s).', self.env.user.name), subtype_xmlid='mail.mt_note')
        return True

    def action_report_problem(self):
        """From My Assets: a new IT ticket about this asset."""
        self.ensure_one()
        category = self.env.ref('KSW_helpdesk.ticket_category_printer' if self.is_printer
                                else 'KSW_helpdesk.ticket_category_hardware', raise_if_not_found=False)
        holder = self.sudo().employee_id
        return {
            'type': 'ir.actions.act_window', 'res_model': 'helpdesk.ticket', 'name': _('New IT Ticket'),
            'views': [(False, 'form')], 'target': 'current',
            'context': {'default_asset_id': self.id, 'default_employee_id': holder.id,
                        'default_category_id': category.id if category else False,
                        'default_ticket_type': 'incident'},
        }

    def action_reactivate(self):
        self._check_agent()
        self.write({'state': 'available', 'active': True, 'x_end_date': False, 'x_end_method': False,
                    'x_end_reason': False, 'x_lost_employee_id': False})

    def action_view_assignments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Assignment History'),
            'res_model': 'it.asset.assignment',
            'view_mode': 'list,form',
            'domain': [('asset_id', '=', self.id)],
            'context': {'default_asset_id': self.id},
        }

    def action_view_maintenance(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Maintenance History'),
            'res_model': 'it.asset.maintenance',
            'view_mode': 'list,form',
            'domain': [('asset_id', '=', self.id)],
            'context': {'default_asset_id': self.id},
        }

    # ------------------------------------------------------------------
    # Cron
    # ------------------------------------------------------------------
    def _cron_warranty_expiry_reminder(self):
        target_date = fields.Date.context_today(self) + relativedelta(days=WARRANTY_WARNING_DAYS)
        assets = self.search([('warranty_expiry_date', '=', target_date), ('active', '=', True)])
        it_group = self.env.ref(AGENT, raise_if_not_found=False)
        # res.groups has no `users` in Odoo 19 (this fix was lost once, Sep 2026).
        users = self.env['res.users'].sudo().search([
            ('all_group_ids', 'in', it_group.id), ('share', '=', False), ('id', '!=', SUPERUSER_ID),
        ]) if it_group else self.env['res.users']
        for asset in assets:
            for user in users:
                asset.activity_schedule(
                    'mail.mail_activity_data_todo',
                    summary=_('Warranty expiring in %d days', WARRANTY_WARNING_DAYS),
                    note=_(
                        'Warranty for %(asset)s (%(tag)s) expires on %(date)s.',
                        asset=asset.name, tag=asset.asset_tag, date=asset.warranty_expiry_date,
                    ),
                    user_id=user.id,
                )
