"""Browser test: the Monthly Attendance list fits the page in English and in
Arabic, a closed group says what its month holds, a figure of the band narrows
the list, and a day opens beside it.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_attendance_report:TestAttendanceListUI -u KSW_attendance_report --stop-after-init
"""
import json
from datetime import date, datetime, timedelta

from odoo.tests import HttpCase, new_test_user, tagged

# Opens the list and measures it. A list that "fits" has no sideways scroll,
# no heading on two lines and no day cut short (pitfall 563).
OPEN = """
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const until = async (test) => {
        for (let i = 0; i < 60 && !test(); i++) { await wait(250); }
        return test();
    };
    const one = (selector) => document.querySelector(selector);
    const all = (selector) => [...document.querySelectorAll(selector)];
    const fits = () => {
        const list = one('.o_ksw_rk_main > .o_list_renderer');
        return list.scrollWidth <= list.clientWidth + 1;
    };
    // A heading whose own words run onto a second line (one such heading
    // makes the whole row of headings taller, so height alone names them all).
    const wraps = (th) => {
        const range = document.createRange();
        range.selectNodeContents(th.querySelector('span') || th);
        return new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size > 1;
    };
    // A total sits under its heading: the same edge of the same column, in
    // Arabic too (the heading and the total of a number column once sat at
    // the far edge from the values between them).
    const edge = (node) => {
        const range = document.createRange();
        range.selectNodeContents(node);
        return Math.max(...[...range.getClientRects()].filter((rect) => rect.width).map((rect) => rect.right));
    };
    const astray = () => all('.o_list_table tfoot td').filter((td) => td.innerText.trim()).filter((td) => {
        const box = td.getBoundingClientRect();
        const th = all('.o_list_table thead th').find(
            (head) => Math.abs(head.getBoundingClientRect().right - box.right) < 2);
        return !th || Math.abs(edge(th.querySelector('span')) - edge(td)) > 3;
    }).map((td) => td.innerText.trim());
    const measure = (label) => {
        const list = one('.o_ksw_rk_main > .o_list_renderer');
        const heads = all('.o_list_table thead th').filter((th) => th.innerText.trim());
        const found = {
            label, fits: fits(), scroll: list.scrollWidth, client: list.clientWidth,
            heads: heads.map((th) => th.innerText.trim()),
            widths: all('.o_list_table thead th').map((th) => th.offsetWidth),
            tall: heads.filter((th) => th.offsetHeight > 44 && wraps(th)).map((th) => th.innerText.trim()),
            high: Math.max(...heads.map((th) => th.offsetHeight)),
            astray: astray(),
            cutDays: all('td[name=date] .o_ksw_cell_main').filter(
                (cell) => cell.scrollWidth > cell.clientWidth + 1).length,
        };
        console.log('KSW_LIST ' + JSON.stringify(found));
        if (!found.fits) { console.error(label + ': the list scrolls sideways'); return false; }
        if (found.tall.length || found.high > 44) {
            console.error(label + ': headings on two lines: ' + found.tall.join(', ')); return false;
        }
        if (found.astray.length) {
            console.error(label + ': totals not under their headings: ' + found.astray.join(', ')); return false;
        }
        if (found.cutDays) { console.error(label + ': ' + found.cutDays + ' days are cut short'); return false; }
        return true;
    };
    // Let the client finish opening its first screen, or that screen arrives
    // late and takes the report's place.
    await until(() => window.odoo && odoo.__WOWL_DEBUG__ && one('.o_action_manager > *'));
    await wait(1000);
    await odoo.__WOWL_DEBUG__.root.env.services.action.doAction(%(action)s);
    if (!await until(() => one('.o_ksw_rk .o_group_header'))) {
        console.error('The report did not open as the grouped list'); return;
    }
    await until(() => one('.o_ksw_rk_figures'));
    await wait(500);
    if (!measure('closed groups')) { return; }
    all('.o_group_header').forEach((header) => {
        if (!header.classList.contains('o_group_open')) { header.click(); }
    });
    if (!await until(() => all('.o_data_row').length > 30)) {
        console.error('The groups did not open'); return;
    }
    await wait(500);
    if (!measure('open groups')) { return; }
"""


@tagged('post_install', '-at_install')
class TestAttendanceListUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendar = cls.env['resource.calendar'].create({'name': 'MR UI 8 to 16', 'tz': 'Asia/Riyadh'})
        cls.department = cls.env['hr.department'].create({'name': 'MR UI Trailer Drivers of the Eastern Region'})
        cls.last = date.today().replace(day=1) - timedelta(days=1)
        cls.first = cls.last.replace(day=1)
        cls.workday = next(cls.first + timedelta(days=n) for n in range(7, 14)
                           if (cls.first + timedelta(days=n)).weekday() == 0)
        cls.employees = cls.env['hr.employee']
        names = ['MR UI MUHAMMAD ABDULRAHMAN ALI AL-QAHTANI', 'محمد عبدالرحمن علي القحطاني اختبار', 'MR UI SHORT']
        for index, name in enumerate(names):
            cls.employees |= cls.env['hr.employee'].create({
                'name': name, 'resource_calendar_id': cls.calendar.id, 'tz': 'Asia/Riyadh', 'wage': 3000,
                'department_id': cls.department.id, 'x_employee_no': 'MRUI%s' % index,
                'date_version': date(2020, 1, 1), 'contract_date_start': date(2020, 1, 1)})
        cls.long_name = cls.employees[0]
        # A late day, a day with one punch, and a full night shift.
        cls._punch(cls.long_name, cls.workday, 9.2, 16).write({'x_late_minutes': 72})
        cls._punch(cls.long_name, cls.workday + timedelta(days=1), 8)
        cls._punch(cls.employees[1], cls.workday, 19, 27.5)
        cls._punch(cls.employees[2], cls.workday, 8, 16)

    @classmethod
    def _punch(cls, employee, day, start, end=None):
        """Punches in Riyadh time (UTC+3)."""
        begin = datetime.combine(day, datetime.min.time()) + timedelta(hours=start - 3)
        finish = datetime.combine(day, datetime.min.time()) + timedelta(hours=(end or start) - 3)
        return cls.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': begin, 'check_out': finish})

    def _action(self, user, **vals):
        wizard = self.env['attendance.report.wizard'].with_user(user).create(dict({
            'scope': 'employee', 'employee_ids': [(6, 0, self.employees.ids)],
            'month': str(self.first.month), 'year': self.first.year}, **vals))
        return wizard.action_show()

    def _measure_widest(self, user):
        """Grouped by status the list has every column, the employee's too:
        the widest it can be."""
        action = self._action(user, group_by='status')
        code = """
            (async () => {
                %(open)s
                if (!all('.o_list_table thead th').some((th) => th.dataset.name === 'employee_id')) {
                    console.error('The employee is not a column under a status'); return;
                }
                console.log('test successful');
            })();
        """ % {'open': OPEN % {'action': json.dumps(action)}}
        self.browser_js('/odoo', code, login=user.login, timeout=120)

    def test_the_list_fits_and_a_day_opens_beside_it(self):
        user = new_test_user(
            self.env, 'mr_ui_hr_officer', password='mr_ui_hr_officer_password',
            groups='base.group_user,hr.group_hr_user,hr_attendance.group_hr_attendance_manager')
        action = self._action(user)
        self.assertTrue(action['context']['ksw_ar_money'] and action['context']['ksw_ar_punches'])
        code = """
            (async () => {
                %(open)s
                for (const title of ['Day', 'Status', 'In / Out', 'Worked', 'Late (min)', 'Early (min)', 'Deduction']) {
                    if (!all('.o_list_table thead th').some((th) => th.innerText.trim() === title)) {
                        console.error(title + ' is not shown'); return;
                    }
                }
                // Under an employee's own heading his name is not repeated on every day.
                if (all('.o_list_table thead th').some((th) => th.dataset.name === 'employee_id')) {
                    console.error('The employee is a column under his own heading'); return;
                }
                if (!one('.o_ksw_rk_pick') || !one('.o_ksw_rk_figure_value')) {
                    console.error('The selection and its figures are not above the list'); return;
                }
                // A closed group already says what its month holds.
                const chips = all('.o_group_header .o_ksw_rk_group_chip').map((chip) => chip.textContent.trim());
                if (!chips.some((text) => text.startsWith('Absent')) || !chips.some((text) => text.startsWith('Missing punch'))) {
                    console.error('The group headings do not say what they hold: ' + chips.join(' | ')); return;
                }
                if (!one('.o_field_widget[name=status] .o_ksw_chip.is_bad')
                        || !one('.o_field_widget[name=status] .o_ksw_chip.is_warn')) {
                    console.error('A day does not carry its status in colour'); return;
                }
                if (!all('.o_field_widget[name=check_in] .o_ksw_cell_main').some((cell) => cell.textContent.includes('09:12'))) {
                    console.error('The punches are not shown'); return;
                }
                if (!all('td[name=date] .o_ksw_cell_sub').some((cell) => cell.textContent.trim() === 'Monday')) {
                    console.error('The day does not say which weekday it is'); return;
                }

                // "Missing Punch" in the band narrows the list to it.
                one('.o_ksw_rk_figure[name=f_missing]').click();
                if (!await until(() => all('.o_group_header').length === 1)) {
                    console.error('The figure did not narrow the list'); return;
                }
                one('.o_ksw_rk_figure[name=f_missing]').click();
                if (!await until(() => all('.o_group_header').length === 3)) {
                    console.error('The figure did not release the list'); return;
                }
                all('.o_group_header').forEach((header) => {
                    if (!header.classList.contains('o_group_open')) { header.click(); }
                });
                await until(() => all('.o_data_row').length > 30);

                // A day opens beside the list, and the list still fits.
                const row = all('.o_data_row').find((candidate) => candidate.textContent.includes('09:12'));
                row.querySelector('.o_data_cell[name=status]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The day did not open beside the list'); return;
                }
                if (one('.o_ksw_rk_peek_title').textContent.trim() !== %(name)s) {
                    console.error('The opened day is not this employee'); return;
                }
                if (!fits()) { console.error('The list scrolls sideways once a day is open'); return; }
                const blocks = all('.o_ksw_rk_peek .o_ksw_rk_block h6').map((title) => title.textContent.trim());
                for (const title of ['The Day', 'The Month', 'Deduction and Payslip', 'Employee', 'Other Days to Check']) {
                    if (!blocks.includes(title)) { console.error(title + ' is missing from the opened day: ' + blocks.join(' | ')); return; }
                }
                if (!one('.o_ksw_rk_peek button[name=open]')) {
                    console.error('The attendance record is not one click away'); return;
                }
                one('.o_ksw_rk_peek button[name=next]').click();
                await wait(500);
                one('.o_ksw_rk_peek button[name=close]').click();
                if (!await until(() => !one('.o_ksw_rk_peek'))) { console.error('The panel did not close'); return; }
                console.log('test successful');
            })();
        """ % {'open': OPEN % {'action': json.dumps(action)}, 'name': json.dumps(self.long_name.name)}
        self.browser_js('/odoo', code, login=user.login, timeout=120)

        self._measure_widest(user)
        # And in Arabic, the wider language: longer dates and headings.
        if self.env['res.lang'].search([('code', '=', 'ar_001')]):
            user.lang = 'ar_001'
            self._measure_widest(user)
