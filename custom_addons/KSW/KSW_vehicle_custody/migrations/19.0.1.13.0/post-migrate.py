import logging

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)

LINE_TYPES = {
    'checklist_clutch': 'percent', 'checklist_front_tires': 'percent', 'checklist_rear_right_tires': 'percent',
    'checklist_rear_left_tires': 'percent', 'checklist_front_brake': 'percent', 'checklist_rear_brake': 'percent',
    'checklist_water_tank': 'tank', 'checklist_water_motor': 'accounting', 'checklist_batteries': 'accounting',
    'checklist_vehicle_plate': 'text',
}


def migrate(cr, version):
    """Vehicle handover form and vehicle inspection form split (19.0.1.13.0).

    1. Checklist items get their line type (the data file is noupdate).
    2. New forms are numbered VHF/…; old HR12/… numbers stay.
    3. Inspection lines kept on the old form are copied onto inspection forms
       wherever the workshop had inspected (history and baselines).
    4. Open forms move onto the new route: a form the workshop had finished
       is handed over (an Isuzu goes to Accounting's values, any other is done);
       done forms whose custody waited for the workshop request get it now.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    Form = env['ksw.vehicle.custody.request']
    Inspection = env['ksw.vehicle.inspection']

    for xmlid, line_type in LINE_TYPES.items():
        item = env.ref('KSW_vehicle_custody.' + xmlid, raise_if_not_found=False)
        if item:
            item.line_type = line_type

    seq = env.ref('KSW_vehicle_custody.seq_ksw_vehicle_custody_request', raise_if_not_found=False)
    if seq:
        seq.write({'prefix': 'VHF/%(year)s/', 'name': 'Vehicle Handover Form'})

    cr.execute("""SELECT id, x_legacy_state, COALESCE(workshop_done, false), inspection_datetime,
                         COALESCE(workshop_done_by_id, 0)
                    FROM ksw_vehicle_custody_request""")
    legacy = {row[0]: row[1:] for row in cr.fetchall()}

    copied = 0
    for form in Form.search([]):
        legacy_state, workshop_done, inspected_on, inspected_by = legacy.get(form.id, (form.state, False, None, 0))
        if not workshop_done or form.inspection_id:
            continue
        cr.execute("""SELECT sequence, item_id, name, previous_depreciation, depreciation, value, remark
                        FROM ksw_vehicle_custody_inspection WHERE request_id = %s ORDER BY sequence, id""", [form.id])
        rows = cr.fetchall()
        if form.vehicle_type != 'isuzu' and not any(r[4] or r[5] for r in rows):
            continue  # nothing was found on a non-Isuzu: no inspection form
        items = env['ksw.vehicle.custody.checklist'].browse([r[1] for r in rows if r[1]]).exists()
        types = {i.id: i.line_type for i in items}
        lines = []
        for seq_no, item_id, name, previous, depreciation, value, remark in rows:
            line_type = types.get(item_id, 'text')
            vals = {'sequence': seq_no, 'item_id': item_id if item_id in types else False, 'name': name,
                    'line_type': line_type, 'value': value or 0.0, 'remark': remark}
            if line_type == 'percent':
                vals.update(previous_percent=previous or 0.0, percent=depreciation or 0.0)
            elif depreciation:
                vals['text_value'] = '%g %%' % depreciation
            lines.append((0, 0, vals))
        open_isuzu = form.state == 'workshop' and form.vehicle_type == 'isuzu'
        inspection = Inspection.create({
            'handover_id': form.id, 'kind': 'checklist' if form.vehicle_type == 'isuzu' else 'misuse',
            'inspection_datetime': inspected_on or form.write_date,
            'inspected_by_id': inspected_by or False,
            'state': 'accounting' if open_isuzu else 'done',
            'line_ids': lines,
        })
        form.with_context(tracking_disable=True).write({'inspection_id': inspection.id})
        copied += 1
    _logger.info('Vehicle inspection forms created from old handover forms: %s', copied)

    moved, custody = [], []
    for form in Form.search([('state', 'in', ('workshop', 'done'))]):
        legacy_state, workshop_done = legacy.get(form.id, (form.state, False, None, 0))[:2]
        if form.state == 'workshop' and workshop_done:
            form.write({'handover_datetime': form.handover_datetime or form.write_date,
                        'workshop_official_name': form.workshop_official_name})
            if form.inspection_id and form.inspection_id.state == 'accounting':
                form._advance('inspection')
                form.inspection_id._sync_activities()
            else:
                form._finish()
            moved.append(form.name)
            continue
        if form.state == 'done':
            vals = {}
            if not form.done_date:
                vals['done_date'] = form.write_date
            if legacy_state == 'done':  # approved, the signed copy never filed: a current handover
                vals['gov_update_required'] = True
            if vals:
                form.write(vals)
            vehicle = form.vehicle_id
            # Custody of a form with a workshop request waited for that request
            # to complete; the form decides it now.
            later = Form.search_count([('vehicle_id', '=', vehicle.id), ('id', '>', form.id),
                                       ('state', '!=', 'cancelled')])
            if legacy_state == 'done' and not later:
                expected = form.new_employee_id if form.kind != 'hand_in' else env['hr.employee']
                if vehicle.x_custodian_id != expected:
                    form._apply_custody()
                    custody.append('%s → %s' % (vehicle.name, expected.name or '-'))
                elif form.kind == 'receive' and form.move_id.state == 'in_transfer':
                    form.move_id._ksw_fleet_complete({})
                    custody.append('%s arrival' % vehicle.name)
    _logger.info('Handover forms moved to the new route: %s', ', '.join(moved) or '-')
    _logger.info('Custody applied from done forms: %s', ', '.join(custody) or '-')

    for driver_change in Form.search([('state', '=', 'workshop'), ('kind', '=', 'driver_change'),
                                      ('workshop_request_id', '=', False)]):
        driver_change._ensure_checkup()
    open_forms = Form.search(['|', ('state', 'in', ('draft', 'workshop', 'inspection')),
                              '&', ('state', '=', 'done'), ('gov_update_required', '=', True)])
    open_forms._sync_activities()
    Form.search([('inspection_id.state', 'in', ('workshop', 'accounting'))]).inspection_id._sync_activities()

    # Home ▸ Waiting for you: the theme's sources file is noupdate, so an
    # existing database gets the inspection source here (same xml id).
    if 'ksw.home.inbox.source' in env:
        handover = env.ref('KSW_backend_theme.inbox_vehicle_handover_forms', raise_if_not_found=False)
        if handover:
            handover.name = 'Vehicle handover forms awaiting me'
        if not env.ref('KSW_backend_theme.inbox_vehicle_inspection_forms', raise_if_not_found=False):
            source = env['ksw.home.inbox.source'].create({
                'name': 'Vehicle inspection forms awaiting me', 'sequence': 72,
                'model_name': 'ksw.vehicle.inspection', 'icon': 'fa-search',
                'domain': "[('x_is_pending_my_action', '=', True)]"})
            env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': 'inbox_vehicle_inspection_forms',
                                         'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})
    _logger.info('Handover forms to-dos re-synced: %s', len(open_forms))
    cr.execute("ALTER TABLE ksw_vehicle_custody_request DROP COLUMN IF EXISTS x_legacy_state")
