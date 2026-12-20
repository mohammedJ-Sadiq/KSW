import os

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestInspectionChecklistUI(HttpCase):
    """The inspection's results recording, driven in real Chrome: one row per
    item, the tank answered with its buttons, the progress follows, and the
    answer is saved. Needs websocket-client (project .venv), else skipped.
    KSW_SCREENSHOT=1 ends the run with a forced error to keep a screenshot."""

    def test_record_results(self):
        vehicle = self.env['ksw.fleet.vehicle'].create({'name': 'QA-CHK-UI', 'vehicle_type': 'isuzu'})
        inspection = self.env['ksw.vehicle.inspection'].create({'vehicle_id': vehicle.id, 'kind': 'checklist',
                                                                'inspection_datetime': '2026-12-07 08:00:00'})
        items = self.env['ksw.vehicle.custody.checklist'].search([])
        inspection.write({'line_ids': [(0, 0, {
            'sequence': i.sequence, 'item_id': i.id, 'name': i.name, 'line_type': i.line_type,
            'is_optional': i.is_optional, 'previous_percent': 20 if i.line_type == 'percent' else 0,
            'percent': 30 if i.sequence == 1 else (20 if i.line_type == 'percent' else 0)}) for i in items]})
        shot = "document.querySelector('.o_ksw_checklist_section:nth-of-type(3)').scrollIntoView(); await new Promise((r) => setTimeout(r, 500)); console.error('screenshot requested'); await new Promise((r) => setTimeout(r, 3000));" if os.environ.get('KSW_SCREENSHOT') else ''
        self.browser_js('/odoo?debug=1', """
            (async () => {
                const until = async (test, what, ms = 30000) => {
                    const end = Date.now() + ms;
                    while (Date.now() < end) {
                        const hit = test();
                        if (hit) { return hit; }
                        await new Promise((r) => setTimeout(r, 200));
                    }
                    throw new Error('timed out waiting for ' + what);
                };
                const root = await until(() => odoo.__WOWL_DEBUG__ && odoo.__WOWL_DEBUG__.root, 'web client');
                root.env.services.action.doAction({type: 'ir.actions.act_window', res_model: 'ksw.vehicle.inspection',
                    res_id: %(id)s, views: [[false, 'form']]});
                await until(() => document.querySelectorAll('.o_ksw_checklist_row').length >= 8, 'checklist rows');
                const head = () => document.querySelector('.o_ksw_checklist_head').textContent.replace(/\\s+/g, ' ');
                if (!head().includes('0 of 1')) { throw new Error('progress before: ' + head()); }
                const sound = [...document.querySelectorAll('.o_ksw_checklist button')].find((b) => b.textContent.includes('Sound'));
                sound.click();
                await until(() => head().includes('1 of 1'), 'progress after the tank');
                if (!document.querySelector('.o_ksw_checklist .badge.text-bg-danger')) { throw new Error('no +10 change'); }
                await root.env.services.action.currentController.getLocalState;
                document.querySelector('.o_form_button_save').click();
                await new Promise((r) => setTimeout(r, 1500));
                %(shot)s
                console.log('test successful');
            })();
        """ % {'id': inspection.id, 'shot': shot}, login='admin', timeout=120)
        inspection.invalidate_recordset()
        self.assertEqual(inspection.line_ids.filtered(lambda l: l.line_type == 'tank').tank_state, 'sound')
