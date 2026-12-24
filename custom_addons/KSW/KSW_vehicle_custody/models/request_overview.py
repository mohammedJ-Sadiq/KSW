from odoo import _, api, fields, models, tools
from odoo.tools.sql import table_exists
from odoo.fields import Domain

# Every open item of the vehicle and driver flows, one row each (user,
# 2026-12-06: "hard to know what to do and what is left"). Rows come from
# their own models; scope and "waiting for me" are read from those models,
# so the list never shows what the user could not open there.
SOURCES = [
    # (code, model, table, open condition, vehicle column, employee column, department column, since column)
    (1, 'ksw.fleet.request', 'ksw_fleet_request', "state IN ('draft', 'submitted')",
     'NULL', 'NULL', 'department_id', 'write_date'),
    (2, 'ksw.vehicle.custody.request', 'ksw_vehicle_custody_request',
     "(state IN ('draft', 'workshop') OR (state = 'done' AND gov_update_required "
     "AND NOT (COALESCE(logisti_done, false) AND COALESCE(tamm_done, false))))",
     'vehicle_id', 'COALESCE(new_employee_id, previous_employee_id)', 'department_id', 'COALESCE(x_step_since, write_date)'),
    (3, 'ksw.vehicle.inspection', 'ksw_vehicle_inspection', "state IN ('workshop', 'accounting')",
     'vehicle_id', 'NULL', 'department_id', 'COALESCE(x_step_since, write_date)'),
    (4, 'ksw.employee.request', 'ksw_employee_request', "state IN ('draft', 'submitted')",
     'NULL', 'NULL', 'department_id', 'write_date'),
    (5, 'ksw.employee.transfer', 'ksw_employee_transfer', "state IN ('hr', 'approved')",
     'NULL', 'employee_id', 'to_department_id', 'write_date'),
    # Vehicle receipts still on their way (once received, their handover is the row).
    (6, 'ksw.workshop.request', 'ksw_workshop_request',
     "x_receipt_reason IS NOT NULL AND state IN ('new', 'in_progress') "
     "AND x_receipt_step IN ('arrival', 'check', 'inspection')",
     'vehicle_id', 'x_outgoing_employee_id', 'x_receipt_department_id', 'COALESCE(x_receipt_since, create_date)'),
]
# Who can hold a step of these flows: the people of these roles are asked,
# each as himself, whether a record waits for him.
ACTOR_GROUPS = ('KSW_fleet_allocation.group_fleet_allocation_user', 'KSW_fleet_allocation.group_fleet_allocation_gm',
                'KSW_workshop.group_workshop_manager', 'KSW_vehicle_custody.group_custody_hr',
                'KSW_vehicle_custody.group_custody_accounting', 'KSW_documents.group_document_officer')
OFFSET = 100_000_000  # row id = source × OFFSET + record id, inside a 32-bit integer


class KswVehicleRequestOverview(models.Model):
    _name = 'ksw.vehicle.request.overview'
    _description = 'Open Vehicle and Driver Requests'
    _auto = False
    _order = 'since'

    res_model = fields.Char(string='Model', readonly=True)
    res_id = fields.Integer(readonly=True)
    source = fields.Selection([
        ('1', 'Vehicle Request'),
        ('2', 'Vehicle Handover Form'),
        ('3', 'Vehicle Inspection Form'),
        ('4', 'Employee Request'),
        ('5', 'Employee Transfer'),
        ('6', 'Vehicle Receipt'),
    ], string='Type', readonly=True)
    name = fields.Char(string='Reference', readonly=True)
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    since = fields.Datetime(string='At This Step Since', readonly=True)
    days = fields.Integer(string='Days Waiting', compute='_compute_live')
    waiting_for = fields.Char(string='Waiting For', compute='_compute_live')
    waiting_users = fields.Char(string='Who', compute='_compute_live')
    x_is_pending_my_action = fields.Boolean(string='Waiting for Me', compute='_compute_live',
                                            search='_search_is_pending_my_action')

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        parts = []
        for code, model, table, condition, vehicle, employee, department, since in SOURCES:
            if not table_exists(self.env.cr, table):
                continue
            parts.append(f"""
                SELECT {code} * {OFFSET} + id AS id, '{model}' AS res_model, id AS res_id, '{code}' AS source,
                       name, {vehicle} AS vehicle_id, {employee} AS employee_id, {department} AS department_id,
                       {since} AS since
                  FROM {table} WHERE {condition}""")
        self.env.cr.execute(f"CREATE OR REPLACE VIEW {self._table} AS ({' UNION ALL '.join(parts)})")

    def _records(self):
        """Each row's own record, as the user sees it there."""
        self.ensure_one()
        return self.env[self.res_model].browse(self.res_id)

    @api.model
    def _ksw_actors(self):
        users = self.env['res.users']
        for xmlid in ACTOR_GROUPS:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                users |= group.sudo().all_user_ids
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        return (users - technical).filtered(lambda u: u.active and not u.share)

    @api.model
    def _ksw_waiting_users(self, records):
        """{record id: the users it waits for}: everyone whose own "Waiting
        for Me" holds the record. One rule, the model's pending domain, read
        as each person: a name here is a line on that person's Home (user,
        2026-12-24: nobody could say who held VA/2026/0007)."""
        found = {rid: self.env['res.users'] for rid in records.ids}
        if not records or 'x_is_pending_my_action' not in records._fields:
            return found
        for user in self._ksw_actors():
            Model = self.env[records._name].with_user(user)
            if not Model.has_access('read'):
                continue
            for rid in Model.search([('id', 'in', records.ids), ('x_is_pending_my_action', '=', True)]).ids:
                found[rid] |= user.sudo()
        if records._name == 'ksw.vehicle.custody.request':
            # Waiting for a driver's documents: whoever holds those requests.
            for form in records.sudo().filtered('x_awaited_employee_id'):
                for users in self._ksw_waiting_users(form._ksw_awaited_requests()).values():
                    found[form.id] |= users
        return found

    @api.depends_context('uid')
    def _compute_live(self):
        now = fields.Datetime.now()
        who = {}
        for model in set(self.mapped('res_model')):
            if model in self.env:
                ids = self.filtered(lambda r: r.res_model == model).mapped('res_id')
                who[model] = self._ksw_waiting_users(self.env[model].browse(ids))
        for row in self:
            record = row._records() if row.res_model in self.env else None
            row.days = (now - row.since).days if row.since else 0
            row.x_is_pending_my_action = bool(record and record.x_is_pending_my_action)
            label, users = '', who.get(row.res_model, {}).get(row.res_id) or self.env['res.users']
            if record:
                if 'x_waiting_on' in record._fields and record.x_waiting_on:
                    label = dict(record._fields['x_waiting_on']._description_selection(self.env)).get(record.x_waiting_on)
                elif 'x_progress' in record._fields:
                    # A vehicle request the GM decided waits where its vehicles are.
                    label = dict(record._fields['x_progress']._description_selection(self.env)).get(record.x_progress)
                    if not users:
                        for line in record._ksw_standing_lines():
                            users |= line['users']
                else:
                    label = dict(record._fields['state']._description_selection(self.env)).get(record.state)
                # Employee requests and transfers (KSW_employee_transfer): the
                # step, not "Submitted" or a date that has passed.
                if 'x_waiting_gm' in record._fields and record.x_waiting_gm:
                    label = _('Waiting for the GM')
                elif 'x_waiting_hr' in record._fields and record.x_waiting_hr:
                    label = _('With HR')
                elif row.res_model == 'ksw.employee.transfer' and record.state == 'approved' \
                        and record.effective_date and record.effective_date <= fields.Date.context_today(self) \
                        and not record.sudo()._is_ready():
                    label = _('Waiting for his vehicles to be handed over')
            row.waiting_for = label
            row.waiting_users = ', '.join(users.mapped('name'))

    def _allowed_ids(self, pending_only=False):
        """Row ids the user may open: the open records each source model
        returns to him (its record rules decide)."""
        ids = []
        for code, model, *_rest in SOURCES:
            if model not in self.env:
                continue
            Model = self.env[model]
            if not Model.has_access('read'):
                continue
            domain = [('x_is_pending_my_action', '=', True)] if pending_only else []
            rows = self.sudo().search_fetch([('res_model', '=', model)], ['res_id'])
            if not rows:
                continue
            visible = Model.search(Domain.AND([domain, [('id', 'in', rows.mapped('res_id'))]]))
            ids += [code * OFFSET + rid for rid in visible.ids]
        return ids

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        ids = self._allowed_ids(pending_only=True)
        return [('id', 'in' if wanted else 'not in', ids)]

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        # A view over the source tables: their pending writes go first.
        for _code, model, *_rest in SOURCES:
            if model in self.env:
                self.env[model].flush_model()
        if not self.env.su:
            domain = Domain.AND([domain, [('id', 'in', self._allowed_ids())]])
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def action_open(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id,
                'view_mode': 'form', 'name': self.name}
