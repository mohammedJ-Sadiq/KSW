import logging
import re
from collections import defaultdict
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# How BAS names our trucks in vou10.COST_CENTER, against the fleet's own names:
# «ايسوزو338» / «ايسوزو 367» is IS338 / IS367, «T118» is T118. Anything else
# there (ice trucks, branches, private cars, "Customers car 1001") is not a
# fleet vehicle and is skipped.
_ISUZU_RE = re.compile(r'ايسوز')
_TRAILER_RE = re.compile(r'^t\s*\d+$', re.IGNORECASE)
# The fleet's own names, exactly (all 314 of KSWCO's trucks, 2026-10-13). Not
# "any trailing number": a stray "TEST-120" would make T120 ambiguous.
_FLEET_NAME_RE = {
    'isuzu': re.compile(r'^IS\s*(\d+)$', re.IGNORECASE),
    'trailer': re.compile(r'^T\s*(\d+)$', re.IGNORECASE),
}
_NEVER = re.compile(r'(?!)')
# The BAS cost-centre group holding one account per tedder (the tanker
# semi-trailer carrying the 32 m³ tank), «تيدر رقم 68». The fleet names them
# «تيدر 68», beside the trailer heads that pull them (T068). By code: the
# group's name carries a stray Latin T and its spacing has changed before.
BAS_TANKER_TRAILER_GROUP = '144'
BAS_TANKER_TRAILER_WORD = 'تيدر'
TANKER_TRAILER_CODE = 'تيدر %d'
# BAS's stand-in driver on walk-in sales, not a person.
_NOT_A_DRIVER = 'customer car'
# The window the "current" driver is judged over. A truck changes hands rarely
# but sees one-day substitutes often (65 of 201 trucks in two weeks, nearly all
# of them a single load), so the driver is the one with the most loads in the
# window, never simply the last one.
DEFAULT_DAYS = 14


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    # Read-only here: written only by action_update_drivers_from_bas. Kept apart
    # from driver_id, which is dispatch's decision in Water Delivery > Tankers
    # (and checked there against the dispatcher's team); BAS records who
    # actually drove, which is a different question with its own answer.
    x_bas_driver_id = fields.Many2one(
        'hr.employee', string='Driver (BAS)', readonly=True,
        help='Who drove this truck most in BAS over the last two weeks. '
             'Refreshed by "Update Drivers from BAS".')
    x_bas_driver_label = fields.Char(
        string='BAS Driver Cost Centre', readonly=True,
        help='The driver as BAS names him («مركز تكلفة الموظف»). When Driver '
             '(BAS) is empty this is who BAS meant and Odoo could not place: '
             'set it as that employee\'s BAS Driver Cost Center.')
    x_bas_cost_centre = fields.Char(string='BAS Vehicle Cost Centre', readonly=True)
    x_bas_driver_date = fields.Date(string='Last Seen in BAS', readonly=True)
    x_attached_driver_id = fields.Many2one(
        'hr.employee', string='Attached Driver', compute='_compute_attached_driver_id',
        help='The driver BAS puts on this truck, or the default driver when '
             'BAS has none.')

    # "May the current user pick this truck on a workshop request". No groups=
    # and a search method, for the same reason as x_in_my_tanker_groups: a rule
    # on ksw.fleet.vehicle would hide trucks from every other screen too.
    x_workshop_in_scope = fields.Boolean(
        string='My Workshop Vehicle', compute='_compute_workshop_in_scope',
        search='_search_workshop_in_scope')

    # Search only: "which trucks does this supervisor answer for", the same
    # answer his workshop picker gets, so an administrator can check it
    # without logging in as him. Never displayed (always empty).
    x_workshop_supervisor_id = fields.Many2one(
        'hr.employee', string='Supervisor', compute='_compute_workshop_supervisor_id',
        search='_search_workshop_supervisor_id')

    @api.depends('x_custodian_id', 'x_bas_driver_id', 'driver_id')
    def _compute_attached_driver_id(self):
        # Odoo's custody (handover forms) is the truth; BAS only seeded it
        # (user, 2026-12-06: a BAS change is not necessarily the real one).
        for vehicle in self:
            vehicle.x_attached_driver_id = vehicle.x_custodian_id or vehicle.x_bas_driver_id or vehicle.driver_id

    def _compute_workshop_supervisor_id(self):
        self.x_workshop_supervisor_id = False

    def _search_workshop_supervisor_id(self, operator, value):
        Employee = self.env['hr.employee'].sudo()
        if operator == 'any':
            # Odoo 19 hands a typed name over as any(display_name ilike ...).
            employees = Employee.search(value)
        elif operator == 'ilike':
            employees = Employee.search([('name', 'ilike', value)])
        elif operator == 'in':
            # Odoo 19 hands '=' over as 'in' with an OrderedSet (gotcha #24).
            employees = Employee.browse([v for v in value if v])
        else:
            return NotImplemented
        return [('id', 'in', list(self._workshop_bookable_ids(employees)))]

    # ------------------------------------------------------------------
    # Workshop scope
    # ------------------------------------------------------------------
    def _workshop_scope_vehicle_ids(self):
        """None = no narrowing; otherwise the own-fleet vehicle ids allowed.

        A supervisor answers for the trucks in his tanker groups and for the
        trucks his people drive (his whole reporting line, himself included),
        and for the tedders that go with them (_workshop_bookable_ids).
        Someone with neither gets no own-fleet truck until an administrator
        gives him some; only the main workshop keeps the full list (a branch
        workshop's manager gets his own trucks, like any supervisor).
        """
        user = self.env.user
        if self.env.su or user._ksw_workshop_whole_fleet():
            return None
        # A Requester Assistant has no scope of his own: exactly his
        # requesters', each worked out as that requester. Nobody to assist is
        # an empty scope, not "no narrowing" (create() refuses it anyway).
        if user.has_group('KSW_workshop.group_workshop_requester_assistant') \
                and not user.has_group('KSW_workshop.group_workshop_requester'):
            allowed = set()
            for manager in self.env['res.users'].browse(user._ksw_workshop_assisted_manager_ids()):
                scope = self.with_user(manager)._workshop_scope_vehicle_ids()
                if scope is None:
                    return None
                allowed |= scope
            return allowed
        # No trucks of his own is an empty list, never the whole fleet: a
        # supervisor nobody has set up yet must not see every truck.
        employee = user.sudo().employee_id
        if not employee:
            return set()
        return self._workshop_bookable_ids(employee)

    @api.model
    def _workshop_bookable_ids(self, employees):
        """What these supervisors may book into the workshop: their trucks and
        the tedders that go with them. Shared by the picker and the Supervisor
        search, so an administrator checks exactly what the supervisor gets.

        Nobody drives a tedder, so it follows the head pulling it: whoever may
        book T190 may book «تيدر 151», and coupling it to another head moves it
        (until 2026-12-23 every tedder was open to every requester, because no
        coupling was recorded: the Tabuk manager was offered all 156). Whatever
        else names a tedder does not count while a head pulls it."""
        bookable = set()
        for employee in employees.sudo():
            trucks = self.sudo().browse(self._workshop_scope_for_employees(employee)).filtered(
                lambda v: v.vehicle_type != 'tank')
            bookable |= set((trucks | trucks.x_tedder_ids).ids)
            # Only someone with trailer heads has a use for a spare tedder.
            heads = trucks.filtered(lambda v: v.vehicle_type == 'trailer')
            if heads:
                bookable |= set(self._workshop_spare_tedders(employee, heads).ids)
        return bookable

    @api.model
    def _workshop_spare_tedders(self, employee, heads):
        """The tedders on no head that this supervisor may book. Nothing here
        says whose a spare is, so they are the main workshop's supervisors'
        to share (every spare booked so far was theirs), never a branch's.
        Vehicle Allocation narrows it to the department a spare is placed in."""
        Workshop = self.env['ksw.workshop'].sudo()
        if Workshop._for_department(employee.sudo().department_id) != Workshop._main():
            return self.sudo().browse()
        return self.sudo().search([('vehicle_type', '=', 'tank'), ('x_head_id', '=', False)])

    @api.model
    def _workshop_auto_scope(self, employee):
        """The trucks a supervisor gets without any hand edit: his tanker
        groups, and what his reporting line drives (BAS driver, else the
        default driver)."""
        employee = employee.sudo()
        allowed = set(employee.x_water_tanker_group_ids.filtered('active').vehicle_ids.ids)
        team = self.env['hr.employee'].sudo().search([('id', 'child_of', employee.id)])
        allowed |= set(self.sudo().search([
            '|', ('x_custodian_id', 'in', team.ids),
            '&', ('x_custodian_id', '=', False),
            '|', ('x_bas_driver_id', 'in', team.ids),
            '&', ('x_bas_driver_id', '=', False), ('driver_id', 'in', team.ids),
        ]).ids)
        return allowed

    @api.model
    def _workshop_scope_for_employees(self, employees):
        """The own-fleet truck ids these supervisors answer for: the automatic
        list plus the trucks added by hand, minus the ones removed by hand.
        Shared by the picker, the Supervisor search, the employee form and the
        reports. Trucks only: the tedders come in _workshop_bookable_ids."""
        allowed = set()
        for employee in employees.sudo():
            scope = self._workshop_auto_scope(employee) | set(employee.x_workshop_vehicle_added_ids.ids)
            allowed |= scope - set(employee.x_workshop_vehicle_removed_ids.ids)
        return allowed

    def _workshop_report_vehicle_ids(self):
        """The trucks whose whole workshop history this user reads: a
        supervisor's own (Requester), and a Manager Assistant's supervisors'.
        Whoever raised the request, and from before he had the truck: it is
        the truck's history. A Requester Assistant gets none: he reports on
        the requests he raised himself (the own-records rule), nothing more.

        His own trucks, never "no narrowing": a main-workshop manager who is
        also a Requester reads the fleet through his manager rule, not here.
        No env.su check (the rule runs this sudo'd): env.user is the reader.
        active_test forced on: the rule's subquery runs with active_test=False,
        and the tanker group's vehicle_ids then included its archived trucks
        (KSWCO 2026-12-20: Mishal read 1,888 requests of 35 retired heads)."""
        self = self.with_context(active_test=True)
        user = self.env.user
        supervisors = self.env['hr.employee']
        if user.has_group('KSW_workshop.group_workshop_requester'):
            supervisors |= user.sudo().employee_id
        if user.has_group('KSW_base_security.group_manager_assistant'):
            supervisors |= self.env['res.users'].sudo().browse(
                user._ksw_workshop_assisted_manager_ids()).employee_id
        return super()._workshop_report_vehicle_ids() | self._workshop_scope_for_employees(supervisors)

    @api.depends_context('uid')
    def _compute_workshop_in_scope(self):
        allowed = self._workshop_scope_vehicle_ids()
        own = set(self._own_partner_ids())
        for vehicle in self:
            vehicle.x_workshop_in_scope = (
                allowed is None or vehicle.client_id.id not in own or vehicle.id in allowed)

    def _search_workshop_in_scope(self, operator, value):
        # Odoo 19 hands a boolean condition over as in/not in (gotcha #24).
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        allowed = self._workshop_scope_vehicle_ids()
        if allowed is None:
            return [] if wanted else [('id', '=', False)]
        # A client's vehicle is the client's, not a supervisor's: never narrowed.
        own = self._own_partner_ids()
        if wanted:
            return ['|', ('client_id', 'not in', own), ('id', 'in', list(allowed))]
        return [('client_id', 'in', own), ('id', 'not in', list(allowed))]

    # ------------------------------------------------------------------
    # BAS
    # ------------------------------------------------------------------
    @staticmethod
    def _bas_vehicle_key(label):
        """('isuzu' | 'trailer', number) for a BAS vehicle cost centre, else None."""
        text = ' '.join((label or '').replace('\xa0', ' ').split())
        nums = re.findall(r'\d+', text)
        if not nums:
            return None
        number = nums[-1].lstrip('0')
        if _ISUZU_RE.search(text):
            return ('isuzu', number)
        if _TRAILER_RE.match(text):
            return ('trailer', number)
        return None

    def _bas_fetch_vehicle_drivers(self, date_from):
        """Loads per (vehicle cost centre, driver cost centre) since date_from."""
        ftypes = [c.strip() for c in (self.env['ir.config_parameter'].sudo().get_param(
            'ksw_commissions.orood_ftypes', '600') or '').split(',') if c.strip()]
        if not ftypes:
            return []
        conn = self.env['ksw.bas.connector']._bas_connect()
        try:
            cur = conn.cursor(as_dict=True)
            cur.execute(
                "SELECT RTRIM(h.COST_CENTER) AS cc, RTRIM(h.COST_CENTER2) AS driver_cc, "
                "       COUNT(*) AS loads, MAX(h.FDATE) AS last_date "
                "FROM vou10 h "
                "WHERE h.FTYPE IN (" + ','.join(['%s'] * len(ftypes)) + ") "
                "  AND h.FDATE >= %s "
                "  AND ISNULL(h.COST_CENTER, '') <> '' AND ISNULL(h.COST_CENTER2, '') <> '' "
                "GROUP BY RTRIM(h.COST_CENTER), RTRIM(h.COST_CENTER2)",
                tuple(ftypes) + (fields.Date.to_string(date_from),))
            return cur.fetchall()
        finally:
            conn.close()

    def _bas_driver_index(self):
        """(normalised BAS label -> employee, employee no. -> employee).

        The label HR keeps on the employee is the key (`x_bas_driver_cost_center`
        and its alternates — the same ones the commission pull trusts). The
        label's trailing number is the employee number, and is used only for a
        man with no label of his own: where HR set a label, HR decided.
        """
        norm = self.env['ksw.pay.batch']._norm_cc
        by_label, clashes = {}, set()
        by_number = defaultdict(list)
        employees = self.env['hr.employee'].sudo().search([])
        for employee in employees:
            labels = [employee.x_bas_driver_cost_center or '']
            labels += (employee.x_bas_driver_cost_center_alt or '').split(',')
            keys = {norm(v) for v in labels if norm(v)}
            for key in keys:
                if key in by_label and by_label[key] != employee:
                    clashes.add(key)
                by_label[key] = employee
            if not keys and employee.x_employee_no:
                by_number[employee.x_employee_no.strip().lstrip('0')].append(employee)
        for key in clashes:
            del by_label[key]
        return by_label, {n: e[0] for n, e in by_number.items() if len(e) == 1}

    def _bas_match_driver(self, label, by_label, by_number):
        norm = self.env['ksw.pay.batch']._norm_cc(label)
        if norm in by_label:
            return by_label[norm]
        nums = re.findall(r'\d+', norm)
        return by_number.get(nums[-1].lstrip('0')) if nums else None

    def action_update_drivers_from_bas(self):
        """Fill in, on trucks that have none yet, the driver BAS says drove
        them most lately. BAS only seeds: a driver already set (from BAS or
        changed in Odoo) is never replaced (user, 2026-12-06)."""
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(_('Only a system administrator can update the drivers from BAS.'))
        days = int(self.env['ir.config_parameter'].sudo().get_param(
            'KSW_workshop_tanker.bas_driver_days', DEFAULT_DAYS) or DEFAULT_DAYS)
        rows = self._bas_fetch_vehicle_drivers(fields.Date.context_today(self) - timedelta(days=days))

        Vehicle = self.sudo()
        fleet = defaultdict(list)
        for vehicle in Vehicle.search([('x_is_own_vehicle', '=', True)]):
            match = _FLEET_NAME_RE.get(vehicle.vehicle_type, _NEVER).match(vehicle.name or '')
            if match:
                fleet[(vehicle.vehicle_type, match.group(1).lstrip('0'))].append(vehicle)

        # The dominant driver per truck: most loads, then the latest.
        best = {}
        for row in rows:
            key = self._bas_vehicle_key(row['cc'])
            driver = ' '.join((row['driver_cc'] or '').replace('\xa0', ' ').split())
            if not key or not driver or _NOT_A_DRIVER in driver.lower():
                continue
            rank = (row['loads'], row['last_date'])
            if key not in best or rank > best[key][0]:
                best[key] = (rank, row['cc'].replace('\xa0', ' ').strip(), driver)

        by_label, by_number = self._bas_driver_index()
        updated, unchanged = 0, 0
        not_in_fleet, unplaced = [], []
        for key, ((_loads, last_date), cc, driver_label) in sorted(best.items()):
            vehicles = fleet.get(key, [])
            if len(vehicles) != 1:
                # None: BAS has a truck the fleet does not. Two: a guess would
                # attach one truck's driver to another.
                not_in_fleet.append(cc)
                continue
            vehicle = vehicles[0]
            employee = self._bas_match_driver(driver_label, by_label, by_number)
            if not employee:
                unplaced.append(f'{vehicle.name}: {driver_label}')
            vals = {
                'x_bas_driver_id': employee.id if employee else False,
                'x_bas_driver_label': driver_label,
                'x_bas_cost_centre': cc,
                'x_bas_driver_date': last_date.date() if hasattr(last_date, 'date') else last_date,
            }
            if vehicle.x_bas_driver_id or vehicle.x_bas_driver_label:
                # Already seeded: keep Odoo's value, only note the last BAS day.
                unchanged += 1
                vals = {'x_bas_driver_date': vals['x_bas_driver_date']}
            else:
                updated += 1
            vehicle.write(vals)

        _logger.info('Drivers from BAS: %s updated, %s unchanged, %s not in fleet, %s unplaced',
                     updated, unchanged, len(not_in_fleet), len(unplaced))
        message = _('%(updated)s trucks got their first driver from BAS, %(unchanged)s already had one and were '
                    'left as they are (last %(days)s days of BAS sales).',
                    updated=updated, unchanged=unchanged, days=days)
        if unplaced:
            message += ' ' + _('%(n)s drivers BAS names are not linked to an employee '
                               '(set their BAS Driver Cost Center): %(list)s',
                               n=len(unplaced), list=', '.join(unplaced[:15]))
        if not_in_fleet:
            message += ' ' + _('%(n)s BAS trucks have no single match in the fleet: %(list)s',
                               n=len(not_in_fleet), list=', '.join(not_in_fleet[:15]))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Drivers updated from BAS'),
                'message': message,
                'type': 'warning' if unplaced or not_in_fleet else 'success',
                'sticky': bool(unplaced or not_in_fleet),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    # ------------------------------------------------------------------
    # Tanker trailers
    # ------------------------------------------------------------------
    def _bas_fetch_tanker_trailers(self):
        """(code, name) of every account in BAS's tedder cost-centre group."""
        conn = self.env['ksw.bas.connector']._bas_connect()
        try:
            cur = conn.cursor(as_dict=True)
            cur.execute("SELECT RTRIM(CODE) AS code, RTRIM(NAME) AS name FROM WREF10 WHERE MCOST = %s",
                        (BAS_TANKER_TRAILER_GROUP,))
            return cur.fetchall()
        finally:
            conn.close()

    def action_import_tanker_trailers_from_bas(self):
        """Create the tedders BAS has and the fleet does not, as «تيدر 68».

        Create-only: one already in the fleet is left as it is (Odoo is the
        master once a vehicle exists), and so is one BAS has dropped.
        """
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(_('Only a system administrator can import tedders from BAS.'))
        Vehicle = self.sudo().with_context(active_test=False)
        existing = {self._ksw_trailing_number(v.name)
                    for v in Vehicle.search([('vehicle_type', '=', 'tank')])} - {''}
        to_create, skipped = {}, []
        for row in self._bas_fetch_tanker_trailers():
            number = self._ksw_trailing_number(row['name']) \
                if BAS_TANKER_TRAILER_WORD in (row['name'] or '') else ''
            if not number:
                skipped.append(row['name'])
            elif number not in existing and number not in to_create:
                to_create[number] = row['name']
        Vehicle.create([{
            'name': TANKER_TRAILER_CODE % int(number),
            'vehicle_type': 'tank',
            'x_bas_cost_centre': bas_name,
        } for number, bas_name in sorted(to_create.items(), key=lambda kv: int(kv[0]))])
        _logger.info('Tedders from BAS: %s created, %s already in fleet, skipped %s',
                     len(to_create), len(existing), skipped)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Tedders imported from BAS'),
                'message': _('%(new)s tedders added, %(old)s were already in the fleet.',
                             new=len(to_create), old=len(existing)),
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @staticmethod
    def _ksw_trailing_number(name):
        """«تيدر رقم 68», «تيدررقم 114», «تيدر 68» -> '68'; no number -> ''."""
        nums = re.findall(r'\d+', name or '')
        return nums[-1].lstrip('0') if nums else ''
