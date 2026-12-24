from markupsafe import Markup

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Who holds each open handover, told where he reads it (user, 2026-12-24)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Form = env['ksw.vehicle.custody.request']
    Request = env['ksw.document.request']
    # A supervisor who already asked HR for his driver's documents did his
    # step: the form waits on HR (KSWCO VHF/2026/0030 since 10 Dec), and HR,
    # never told of the request, is told now.
    for form in Form.search([('state', '=', 'draft'), ('new_employee_id', '=', False)]):
        asked = Request.search([('origin', '=', form.name), ('state', '=', 'requested'), ('employee_id', '!=', False)])
        employee = asked.employee_id
        if len(employee) != 1 or not form._ksw_unlisted().get(employee.id, (0, 0, False))[2]:
            continue
        form.x_awaited_employee_id = employee
        form.message_post(body=Markup(
            '<b>Waiting for HR</b> to register the documents of %s (%s), asked by %s. He is named and the form goes '
            'to the workshop by itself once they are registered.') % (
            employee.name, ', '.join(asked.mapped('name')), ', '.join(asked.requested_by_id.mapped('name'))),
            subtype_xmlid='mail.mt_note')
        form._sync_activities()
    Request.search([('state', '=', 'requested')])._ksw_tell_officers()
    # The handovers already waiting at the workshop, on its own requests.
    env['ksw.workshop.request']._ksw_tell_handover(Form.search([('state', '=', 'workshop')]))
