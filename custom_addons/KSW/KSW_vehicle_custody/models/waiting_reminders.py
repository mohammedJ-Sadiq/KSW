from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models

from .ksw_vehicle_custody_request import OPEN_STATES, RECEIPT_OPEN_STEPS

REMIND_PARAM = 'KSW_vehicle_custody.escalation_days'  # default 3
GM_PARAM = 'KSW_vehicle_custody.gm_report_days'  # default 7
GM_SENT_PARAM = 'KSW_vehicle_custody.gm_report_sent_on'


class KswVehicleCustodyReminders(models.Model):
    """Steps waiting too long (user, 2026-12-26). Every GM used to get one
    email per vehicle, whatever its unit, for steps only a supervisor or the
    workshop can do: 152 in 30 days, none of Ali's 44 from his own unit.
    - after 3 days, whoever holds the step is reminded, nobody else, and
      again every 3 days;
    - the GM gets one list a day, of his own unit: what waits for his own
      decision for 3 days, and what is stuck for 7."""
    _inherit = 'ksw.vehicle.custody.request'

    @api.model
    def _ksw_days_param(self, key, default):
        try:
            return int(self.env['ir.config_parameter'].sudo().get_param(key, default)) or default
        except ValueError:
            return default

    @api.model
    def _cron_escalate(self):
        limit = self._ksw_days_param(REMIND_PARAM, 3)
        today = fields.Date.context_today(self)
        self._ksw_remind_holders(limit, today)
        self._ksw_remind_gov_update(limit, today)
        self._ksw_gm_report(limit, today)

    # ------------------------------------------------------------------
    # What is stuck, and who holds it
    # ------------------------------------------------------------------
    @api.model
    def _ksw_stuck_steps(self, days):
        """One line per vehicle step waiting `days` or more: {record, vehicle,
        department, since, days, users}. `users` are those whose "Waiting for
        Me" holds it; a vehicle still to come in is its department's to bring,
        too. HR's logisti.sa / TAMM step is not here: it goes to HR alone
        (user, 2026-12-10)."""
        now = fields.Datetime.now()
        cutoff = now - timedelta(days=days)
        Receipt = self.env['ksw.workshop.request'].sudo()
        Overview = self.env['ksw.vehicle.request.overview']
        forms = self.sudo().search([('state', 'in', OPEN_STATES), ('x_step_since', '<=', cutoff)])
        inspections = self.env['ksw.vehicle.inspection'].sudo().search(
            [('state', 'in', ('workshop', 'accounting')), ('x_step_since', '<=', cutoff)])
        # At its inspection a receipt waits on the inspection form: that line is enough.
        receipts = Receipt.search([
            ('x_receipt_reason', '!=', False), ('state', 'in', ('new', 'in_progress')),
            ('x_receipt_step', 'in', RECEIPT_OPEN_STEPS), ('x_receipt_since', '<=', cutoff)]).filtered(
            lambda r: r.x_receipt_step != 'inspection' or not r.x_inspection_id)
        steps = []
        for records, since, department in ((forms, 'x_step_since', 'department_id'),
                                           (inspections, 'x_step_since', 'department_id'),
                                           (receipts, 'x_receipt_since', 'x_receipt_department_id')):
            who = Overview._ksw_waiting_users(records)
            for record in records:
                dept = record[department] or record.vehicle_id.x_department_id
                supervisors = dept._ksw_fleet_users() if dept else self.env['res.users']
                users = who[record.id] or supervisors
                if records is receipts and record.x_receipt_step == 'arrival':
                    users |= supervisors
                steps.append({'record': record, 'vehicle': record.vehicle_id, 'department': dept,
                              'since': record[since], 'days': (now - record[since]).days, 'users': users})
        return sorted(steps, key=lambda s: s['since'])

    @api.model
    def _ksw_step_label(self, record):
        """The step, in the reader's language (the context's)."""
        name = 'state' if record._name == 'ksw.vehicle.inspection' else 'x_waiting_on'
        label = dict(record._fields[name]._description_selection(self.env)).get(record[name]) or ''
        return _('Vehicle Inspection: %s', label) if name == 'state' else label

    # ------------------------------------------------------------------
    # The holder's reminder
    # ------------------------------------------------------------------
    @api.model
    def _ksw_remind_holders(self, limit, today):
        for step in self._ksw_stuck_steps(limit):
            record = step['record']
            stamp = 'x_receipt_escalated_on' if record._name == 'ksw.workshop.request' else 'x_escalated_on'
            if record[stamp] and (today - record[stamp]).days < limit:
                continue
            at_workshop = record._name != 'ksw.workshop.request' and record.state == 'workshop'
            card = record.workshop_request_id if at_workshop else self.env['ksw.workshop.request']
            told = bool(card and card._ksw_workshop_managers())
            # A note to the people named: a comment would reach everyone who
            # follows the record, the GM whose decision opened it among them.
            record.message_post(
                body=Markup(_('<b>Waiting %(d)s days</b>: %(w)s. Please follow it up.')) % {
                    'd': step['days'], 'w': self._ksw_step_label(record)},
                partner_ids=[] if told else step['users'].partner_id.ids, subtype_xmlid='mail.mt_note')
            if told:
                # The workshop reads its own requests inside Odoo, not the forms' emails.
                if record._name == self._name:
                    card._ksw_tell_workshop(
                        _('Waiting %(d)s days to be handed over: %(v)s to %(e)s', d=step['days'],
                          v=record.vehicle_id.name, e=record.new_name or '-'),
                        _('Handover form %s: open it and press Handed Over once he has the vehicle.', record.name))
                else:
                    card._ksw_tell_workshop(
                        _('Waiting %(d)s days to be inspected: %(v)s', d=step['days'], v=record.vehicle_id.name),
                        _('Inspection form %s: record what was found and send it to Accounting.', record.name))
            record[stamp] = today

    @api.model
    def _ksw_remind_gov_update(self, limit, today):
        cutoff = fields.Datetime.now() - timedelta(days=limit)
        self.sudo().search([
            ('x_step_since', '<', cutoff), ('state', '=', 'done'), ('gov_update_required', '=', True),
            '|', ('logisti_done', '=', False), ('tamm_done', '=', False)]).filtered(
            lambda f: f._gov_update_open() and (not f.x_escalated_on or (today - f.x_escalated_on).days >= limit)
        )._escalate_gov_update(today)

    # ------------------------------------------------------------------
    # The GM's daily list
    # ------------------------------------------------------------------
    @api.model
    def _ksw_gm_of(self, department):
        """The GM of the department's unit and whoever signs for him, as on
        the vehicle request; a vehicle of no department is the default unit's."""
        users = self.env['ksw.fleet.request']._ksw_fleet_gm_users(department) if department else self.env['res.users']
        if not users:
            unit = self.env['ksw.business.unit']._ksw_default_unit()
            users = (unit.gm_id | unit.gm_acting_ids).sudo().user_id
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        return (users - technical).filtered(lambda u: u.active and not u.share)

    @api.model
    def _ksw_gm_report(self, limit, today):
        """One message per GM and day, only when it has something in it."""
        Param = self.env['ir.config_parameter'].sudo()
        if Param.get_param(GM_SENT_PARAM) == str(today):
            return
        days = self._ksw_days_param(GM_PARAM, 7)
        now = fields.Datetime.now()
        undecided = self.env['ksw.fleet.request'].sudo().search([
            ('x_progress', '=', 'gm'), ('submitted_date', '<=', now - timedelta(days=limit))], order='submitted_date')
        reports = {}
        for request in undecided:
            for user in self._ksw_gm_of(request.department_id):
                reports.setdefault(user, ([], []))[0].append(request)
        for step in self._ksw_stuck_steps(days):
            for user in self._ksw_gm_of(step['department']):
                reports.setdefault(user, ([], []))[1].append(step)
        for user, (decisions, stuck) in reports.items():
            self.with_context(lang=user.lang or 'en_US')._ksw_send_gm_report(user, decisions, stuck, days)
        Param.set_param(GM_SENT_PARAM, str(today))

    @api.model
    def _ksw_send_gm_report(self, user, decisions, stuck, days):
        now = fields.Datetime.now()

        def section(title, rows):
            return Markup('<p><b>%s</b></p><ul>%s</ul>') % (title, Markup('').join(rows)) if rows else Markup('')

        def row(record, parts):
            return Markup('<li><a href="/odoo/%(m)s/%(i)s">%(n)s</a>: %(t)s</li>') % {
                'm': record._name, 'i': record.id, 'n': record.name, 't': ' · '.join(p for p in parts if p)}

        def waiting(count):
            return self.env._('%s days', count)

        mine = [row(r, (r.department_id.name, r.line_summary, waiting((now - r.submitted_date).days)))
                for r in (r.with_context(lang=self.env.lang) for r in decisions)]
        others = [row(s['record'], (s['vehicle'].name, s['department'].with_context(lang=self.env.lang).name,
                                    self._ksw_step_label(s['record']),
                                    ', '.join(s['users'].mapped('name')) or self.env._('nobody is named for this step'),
                                    waiting(s['days']))) for s in stuck]
        if mine and others:
            subject = self.env._('Vehicles: %(d)s to decide, %(s)s stuck for %(n)s days or more',
                        d=len(mine), s=len(others), n=days)
        elif mine:
            subject = self.env._('Vehicles: %s waiting for your decision', len(mine))
        else:
            subject = self.env._('Vehicles: %(s)s stuck for %(n)s days or more', s=len(others), n=days)
        body = section(self.env._('Waiting for your decision'), mine) + section(
            self.env._('Stuck in your unit for %s days or more, with who holds each', days), others)
        # On one of its records, so the person's own choice for vehicle
        # notifications (email, Odoo, daily summary) applies.
        anchor = stuck[0]['record'] if stuck else decisions[0]
        anchor.sudo().message_notify(partner_ids=user.partner_id.ids, subject=subject, body=body)
