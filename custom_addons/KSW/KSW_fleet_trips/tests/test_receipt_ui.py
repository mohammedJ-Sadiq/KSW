from datetime import timedelta

from odoo.tests import HttpCase, new_test_user, tagged

from .test_water_trips import T0

ENTER = """
(async () => {
    const until = async (find) => {
        for (let i = 0; i < 100; i++) {
            const found = find();
            if (found) { return found; }
            await new Promise((r) => setTimeout(r, 100));
        }
        throw new Error("not found: " + find);
    };
    const save = () => document.querySelector("button[name=action_receipt]");
    (await until(save)).click();
    await until(() => document.querySelector("[name=receipt_litres] input:focus"));
    const input = document.querySelector("[name=receipt_litres] input");
    input.value = "22.63";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    document.querySelector("[name=receipt_full] input").click();
    //SHOT
    save().click();
    await until(() => !save());
    console.log("test successful");
})().catch((e) => console.error(e.message));
"""


@tagged('post_install', '-at_install')
class TestReceiptUI(HttpCase):

    def test_supervisor_enters_the_receipt_on_the_page(self):
        dept = self.env['hr.department'].create({'name': 'RUI Dept', 'x_fleet_holder': True})
        user = new_test_user(self.env, login='rui_supervisor', password='rui_supervisor',
                             groups='base.group_user,KSW_fleet_allocation.group_fleet_allocation_user')
        user.x_fleet_department_ids = dept
        truck = self.env['ksw.fleet.vehicle'].create({'name': 'RUI-1', 'vehicle_type': 'trailer', 'x_department_id': dept.id})
        event = self.env['ksw.fuel.event'].create({
            'vehicle_id': truck.id, 'department_id': dept.id, 'kind': 'station', 'start_time': T0, 'end_time': T0 + timedelta(minutes=50),
            'level_before': 99, 'level_after': 100, 'odometer_km': 932796.6, 'stop_minutes': 50, 'km_since_fill': 56.7,
            'location_name': 'ALDREES, Dhahran Jubail Expressway'})
        self.browser_js('/odoo/action-KSW_fleet_trips.ksw_fuel_event_action/%d' % event.id, ENTER, login='rui_supervisor', timeout=60)
        event.invalidate_recordset()
        self.assertEqual((event.state, event.receipt_litres, event.receipt_full, event.reviewed_by_id), ('explained', 22.63, True, user))
