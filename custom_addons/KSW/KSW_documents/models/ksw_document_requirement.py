from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.fields import Domain

from .ksw_document import OFFICER_GROUP, VERIFIED_DAYS

# Worst first: the list, Home and the owner forms all sort by this.
STATUS_RANK = {'overdue': 0, 'missing': 1, 'info': 2, 'unknown': 3, 'due_soon': 4, 'valid': 5}
OPEN_STATUSES = ('overdue', 'missing', 'info', 'unknown', 'due_soon')


class KswDocumentRequirement(models.Model):
    """One document an employee or a vehicle must hold, and where it stands
    (Dec 2026 revision). The register's working list, like Fleetio's renewal
    reminders or Oracle's document expiry report: a missing paper is a row
    like an expired one, so it is counted, filtered and renewed in place.

    Rows are kept by ``_ksw_sync`` from the types' "Required For" rules: on
    every confirmed document, and nightly (statuses move with the date)."""
    _name = 'ksw.document.requirement'
    _description = 'Document to Renew'
    _order = 'status_rank, expiry_date, id'
    _rec_name = 'name'

    name = fields.Char(compute='_compute_name', store=True)
    owner_type = fields.Selection([('employee', 'Employee'), ('vehicle', 'Vehicle')], required=True,
                                  readonly=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True, index=True,
                                  ondelete='cascade')
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', readonly=True, index=True,
                                 ondelete='cascade')
    owner_name = fields.Char(string='Employee / Vehicle', compute='_compute_name', store=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True, index=True)
    type_id = fields.Many2one('ksw.document.type', string='Document', readonly=True, index=True,
                              ondelete='cascade')
    note = fields.Char(readonly=True, help='What must be known before the documents can be asked for.')
    document_id = fields.Many2one('ksw.document', string='Current Document', readonly=True,
                                  ondelete='set null')
    expiry_date = fields.Date(string='Expires', readonly=True)
    status = fields.Selection([
        ('overdue', 'Overdue'),
        ('missing', 'Missing'),
        ('info', 'Information Needed'),
        ('unknown', 'Expiry Not Entered'),
        ('due_soon', 'Due Soon'),
        ('valid', 'Valid'),
    ], required=True, readonly=True, index=True)
    status_rank = fields.Integer(readonly=True, index=True)
    days_left = fields.Integer(compute='_compute_days_left',
                               help='Days until the expiry date; negative once it has passed.')
    status_text = fields.Char(string='Status', compute='_compute_days_left')
    request_id = fields.Many2one('ksw.document.request', string='Open Request', readonly=True,
                                 ondelete='set null')
    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action', string='Waiting for Me')

    @api.model
    def _ksw_owner_specs(self):
        """(owner_type, field, model) of every kind of owner the register
        follows. A module adding an owner (KSW_facilities) extends it."""
        return [('employee', 'employee_id', 'hr.employee'), ('vehicle', 'vehicle_id', 'ksw.fleet.vehicle')]

    def _owner_field(self):
        self.ensure_one()
        return next(field for kind, field, model in self._ksw_owner_specs() if kind == self.owner_type)

    def _owner(self):
        self.ensure_one()
        return self[self._owner_field()]

    @api.depends('type_id', 'note', 'employee_id', 'vehicle_id')
    def _compute_name(self):
        for req in self:
            owner = req._owner() if req.owner_type else req.employee_id
            req.owner_name = owner.sudo().display_name or ''
            req.name = ' – '.join(p for p in (req.type_id.name or req.note, req.owner_name) if p)

    @api.depends('expiry_date', 'status')
    def _compute_days_left(self):
        today = fields.Date.context_today(self)
        labels = dict(self._fields['status']._description_selection(self.env))
        for req in self:
            req.days_left = (req.expiry_date - today).days if req.expiry_date else 0
            if req.status == 'overdue' and req.expiry_date:
                req.status_text = _('Overdue %s days', -req.days_left)
            elif req.status == 'due_soon' and req.expiry_date:
                req.status_text = _('Due in %s days', req.days_left)
            else:
                req.status_text = labels.get(req.status, '')

    # ------------------------------------------------------------------
    # Home ▸ Waiting for you: the documents officer renews; nobody else.
    @api.model
    def _pending_domain(self):
        if not (self.env.su or self.env.user.has_group(OFFICER_GROUP)):
            return Domain.FALSE
        # One home: a paper someone asked HR for waits on the request.
        return Domain('status', 'in', OPEN_STATUSES) & Domain('request_id', '=', False)

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(self._pending_domain()).ids) if self.ids else set()
        for req in self:
            req.x_is_pending_my_action = req.id in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain

    # ------------------------------------------------------------------
    @api.model
    def _status_of(self, doc):
        """Where the requirement stands, given its current document."""
        if not doc:
            return 'missing'
        if not doc.type_id.has_expiry:
            return 'valid'
        today = fields.Date.context_today(self)
        if not doc.expiry_date:
            fresh = doc.verified_date and (today - doc.verified_date).days <= VERIFIED_DAYS
            return 'valid' if fresh else 'unknown'
        days = (doc.expiry_date - today).days
        if days < 0:
            return 'overdue'
        return 'due_soon' if days <= (doc.type_id.alert_days or 0) else 'valid'

    @api.model
    def _ksw_sync(self, employees=None, vehicles=None, **owners):
        """Bring the rows of these owners (all of them when none is given) in
        line with what they must hold and what the register has. Owners are
        passed by field name: employee_id / vehicle_id, or the shortcuts
        ``employees`` / ``vehicles``."""
        if employees is not None:
            owners['employee_id'] = employees
        if vehicles is not None:
            owners['vehicle_id'] = vehicles
        specs = self._ksw_owner_specs()
        full = not owners
        Requirement = self.sudo()
        requests = {}
        for request in self.env['ksw.document.request'].sudo().search([('state', '=', 'requested')]):
            requests[(request._owner_field(), request._owner().id, request.type_id.id)] = request.id
        blank = {field: False for kind, field, model in specs}
        wanted, scope = {}, []
        for kind, field, model in specs:
            Owner = self.env[model].sudo()
            if full:
                given = Owner._ksw_requirement_candidates()
            elif field in owners:
                given = (owners[field] or Owner).sudo().exists()
            else:
                continue
            scope.append(Domain(field, 'in', given.ids))
            # An archived owner (left, out of the fleet, closed) asks for nothing.
            active = given.filtered('active') if 'active' in Owner._fields else given
            if not active:
                continue
            required = active._ksw_required_types()
            docs = self.env['ksw.document'].sudo().search([(field, 'in', active.ids), ('state', '=', 'confirmed')])
            current = {(d[field].id, d.type_id.id): d for d in docs}
            for owner in active:
                base = dict(blank, owner_type=kind, department_id=owner._ksw_renewal_department().id)
                base[field] = owner.id
                for note in owner._ksw_document_preconditions():
                    wanted[(field, owner.id, False, note)] = dict(base, type_id=False, note=note, status='info',
                                                                  document_id=False, expiry_date=False,
                                                                  request_id=False)
                for doc_type in required.get(owner.id, []):
                    doc = current.get((owner.id, doc_type.id))
                    wanted[(field, owner.id, doc_type.id, False)] = dict(
                        base, type_id=doc_type.id, note=False, status=self._status_of(doc),
                        document_id=doc.id if doc else False, expiry_date=doc.expiry_date if doc else False,
                        request_id=requests.get((field, owner.id, doc_type.id), False))
        if not full and not scope:
            return True
        existing = Requirement.search(Domain.TRUE if full else Domain.OR(scope))
        stale = Requirement.browse()
        for req in existing:
            if req.owner_type not in [kind for kind, f, m in specs]:
                stale |= req
                continue
            field = req._owner_field()
            key = (field, req[field].id, req.type_id.id or False, req.note or False)
            vals = wanted.pop(key, None)
            if vals is None:
                stale |= req
                continue
            vals = dict(vals, status_rank=STATUS_RANK[vals['status']])
            changed = {k: v for k, v in vals.items() if (req[k].id if isinstance(req[k], models.BaseModel)
                                                        else req[k]) != v}
            if changed:
                req.write(changed)
        stale.unlink()
        if wanted:
            Requirement.create([dict(v, status_rank=STATUS_RANK[v['status']]) for v in wanted.values()])
        return True

    @api.model
    def _cron_refresh(self):
        """Nightly: statuses move with the date, and owners change (a new
        custodian, a nationality entered, a vehicle out of the fleet)."""
        self._ksw_sync()

    @api.model
    def _cron_weekly_digest(self):
        """Sunday morning: one email per Documents officer with what is wrong
        (SAP / Workday send a digest, never one alert per document)."""
        open_rows = self.sudo().search([('status', 'in', OPEN_STATUSES)])
        if not open_rows:
            return False
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        officers = self.env.ref(OFFICER_GROUP).sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share and u.email) - technical
        if not officers:
            return False
        labels = dict(self._fields['status']._description_selection(self.env))
        counts = Markup('').join(
            Markup('<li>%(label)s: <b>%(n)s</b></li>') % {'label': labels[st], 'n': n}
            for st in OPEN_STATUSES if (n := len(open_rows.filtered(lambda r, st=st: r.status == st))))
        worst = Markup('').join(
            Markup('<tr><td>%(owner)s</td><td>%(doc)s</td><td>%(exp)s</td><td>%(st)s</td></tr>') % {
                'owner': r.owner_name, 'doc': r.type_id.name or r.note, 'exp': r.expiry_date or '',
                'st': r.status_text}
            for r in open_rows.filtered(lambda r: r.status in ('overdue', 'missing'))[:20])
        url = '%s/odoo/action-KSW_documents.action_ksw_document_requirement' % (
            self.env['ir.config_parameter'].sudo().get_param('web.base.url'))
        body = Markup(
            '<p>Documents to renew this week:</p><ul>%(counts)s</ul>'
            '<table border="1" cellpadding="4" cellspacing="0">'
            '<tr><th>Employee / Vehicle</th><th>Document</th><th>Expires</th><th>Status</th></tr>%(worst)s</table>'
            '<p><a href="%(url)s">Open the Renewals list</a></p>') % {
                'counts': counts, 'worst': worst, 'url': url}
        self.env['mail.mail'].sudo().create({
            'subject': _('Documents to renew: %s', len(open_rows)),
            'body_html': body,
            'recipient_ids': [(6, 0, officers.partner_id.ids)],
            'auto_delete': True,
        })
        return True

    # ------------------------------------------------------------------
    def action_record(self):
        """Renew the current document, or record the missing one."""
        self.ensure_one()
        return self.env['ksw.document.renew.wizard']._open_for_requirement(self)

    # Not @api.model: a button always sends its record ids (brain pitfall 57).
    def action_add_document(self):
        """A document no Renewals row asks for yet (a new driver's licence)."""
        return self.env['ksw.document.renew.wizard']._open_new()

    def action_open_owner(self):
        self.ensure_one()
        owner = self._owner()
        return {'type': 'ir.actions.act_window', 'res_model': owner._name, 'res_id': owner.id,
                'view_mode': 'form', 'target': 'current'}

    def action_open_document(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.document', 'res_id': self.document_id.id,
                'view_mode': 'form', 'target': 'current'}

    def action_open_request(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.document.request',
                'res_id': self.request_id.id, 'view_mode': 'form', 'target': 'current'}
