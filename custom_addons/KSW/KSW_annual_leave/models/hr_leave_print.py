"""The print of time off that is not a vacation (Dec 2026).

Vacations, end of service, unpaid leave and extensions print a form that is
signed and filed: balance, settlement, statement, signatures. An excuse for 25
minutes printed that same form, with "Days away 0.24", "Back at work" the next
day and five signature boxes nobody signs. Those requests get their own page:
what was missed, from when to when, how much of it was excused, and who
approved it in the system.
"""
import re
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools.misc import format_date, format_datetime

# "Business Trip (رحلة عمل)": most types carry both languages in one name.
_TWO_LANGUAGES = re.compile(r'^(.*?)\s*\(([^()]*[\u0600-\u06FF][^()]*)\)\s*$')


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def _ksw_prints_signed_form(self):
        """True for the requests whose printed form is signed and filed."""
        self.ensure_one()
        return self.x_request_kind == 'vacation'

    def _ksw_time_off_measure(self):
        """How this request is measured: ``minutes`` (late arrival or early
        leave, line by line), ``hours`` (one day, from an hour to an hour) or
        ``days``. An hour-type request over several days is an old import of
        full days."""
        self.ensure_one()
        if self._ksw_prints_signed_form():
            return 'days'
        if self.x_attendance_line_ids:
            return 'minutes'
        if self.request_unit_hours and self.request_date_from == self.request_date_to:
            return 'hours'
        return 'days'

    def _ksw_excuse_totals(self):
        """Minutes missed, excused (asked for, until approved) and left."""
        self.ensure_one()
        missed = round(sum(self.x_attendance_line_ids.mapped('duration_minutes')))
        excused = round(sum(self.x_attendance_line_ids.mapped('accepted_minutes')))
        return missed, excused, max(missed - excused, 0)

    @api.model
    def _ksw_clock(self, hour):
        """9.9167 -> 09:55; a night shift's hour past midnight wraps."""
        return '%02d:%02d' % divmod(round(hour * 60) % 1440, 60)

    @api.model
    def _ksw_minutes_text(self, minutes, h='h', m='min'):
        hours, mins = divmod(int(round(minutes)), 60)
        if not hours:
            return '%d %s' % (mins, m)
        return '%d %s %d %s' % (hours, h, mins, m) if mins else '%d %s' % (hours, h)

    def _ksw_hour_facts(self, day):
        """The key figures at the head of the form for an excuse or an hour
        request: "0.24 days, back at work tomorrow" said nothing about 1 h 55."""
        self.ensure_one()
        span = lambda n: self._ksw_minutes_text(n, self.env._('h'), self.env._('min'))
        if self._ksw_time_off_measure() == 'hours':
            facts = [(self.env._('Day'), day(self.request_date_from))]
            if self.request_hour_from != self.request_hour_to:
                facts += [(self.env._('From'), self._ksw_clock(self.request_hour_from)),
                          (self.env._('To'), self._ksw_clock(self.request_hour_to)),
                          (self.env._('Duration'), span(self.number_of_hours * 60))]
            return facts
        dates = sorted({d for d in self.x_attendance_line_ids.mapped('date') if d})
        if len(dates) > 1:
            facts = [(self.env._('First Day'), day(dates[0])), (self.env._('Last Day'), day(dates[-1])),
                     (self.env._('Days Concerned'), len(dates))]
        else:
            facts = [(self.env._('Day'), day(dates[0] if dates else self.request_date_from))]
        missed, excused, left = self._ksw_excuse_totals()
        facts.append((self.env._('Time Missed'), span(missed)))
        if self.x_stage == 'approved':
            facts += [(self.env._('Excused'), span(excused)), (self.env._('Not Excused'), span(left))]
        else:
            facts.append((self.env._('Asked to Excuse'), span(excused)))
        return facts

    def _ksw_two_step_stamps(self):
        """[(step, employee, when)] of the manager and HR approvals, from the
        approval activities each of them completed. ``x_step_since`` only
        stands in for the last one, and not where the 19.0.1.18.0 migration
        guessed it from the write date (those carry microseconds)."""
        self.ensure_one()
        rec = self.sudo()
        steps = []
        for step, who, xmlid in (
                ('manager', rec.first_approver_id, 'hr_holidays.mail_act_leave_approval'),
                ('hr', rec.second_approver_id, 'hr_holidays.mail_act_leave_second_approval')):
            if not who:
                continue
            activity = self.env.ref(xmlid, raise_if_not_found=False)
            done = rec.message_ids.filtered(
                lambda msg: activity and msg.mail_activity_type_id == activity
                and msg.author_id == who.user_id.partner_id) if who.user_id else rec.message_ids.browse()
            steps.append([step, who, max(done.mapped('date')) if done else False])
        since = rec.x_step_since
        since = since if since and not since.microsecond else False
        if steps and rec.x_stage == 'refused':
            # The last one refused it; an activity there is an earlier approval.
            steps[-1][2] = since
        elif steps and rec.x_stage == 'approved':
            steps[-1][2] = steps[-1][2] or since
        return steps

    def _ksw_time_off_print_data(self):
        """What the print of a request that is not a vacation needs, in both
        languages."""
        self.ensure_one()
        rec = self.sudo()
        en, ar = rec.with_context(lang='en_US'), rec.with_context(lang='ar_001')
        emp = rec.employee_id
        tz = emp.resource_calendar_id.tz or emp.tz or 'Asia/Riyadh'
        day = lambda r, d: format_date(r.env, d, date_format='EEEE d MMMM y') if d else ''
        moment = lambda d: format_datetime(en.env, d, tz=tz, dt_format='d MMM y HH:mm') if d else ''
        span = lambda n: {'en': self._ksw_minutes_text(n), 'ar': self._ksw_minutes_text(n, 'س', 'د')}

        type_en, type_ar = en.holiday_status_id.name or '', ar.holiday_status_id.name or ''
        both = _TWO_LANGUAGES.match(type_en)
        if both:
            type_en = both.group(1)
        in_ar = _TWO_LANGUAGES.match(type_ar)
        type_ar = in_ar.group(2) if in_ar else (type_ar if type_ar != type_en else '')

        measure = rec._ksw_time_off_measure()
        approved = rec.x_stage == 'approved'
        data = {
            'rec': rec, 'emp': emp, 'measure': measure, 'approved': approved,
            'type_en': type_en, 'type_ar': type_ar,
            'title_en': type_en or 'Time Off', 'title_ar': type_ar or 'طلب إجازة',
            'job': emp.job_id.name or emp.job_title or '',
            'manager': emp.leave_manager_id.name or emp.parent_id.name or '',
            'asked_by': rec.create_uid.name or '', 'asked_on': moment(rec.create_date),
            'stage_en': dict(en._fields['x_stage']._description_selection(en.env)).get(rec.x_stage, ''),
            'stage_ar': dict(ar._fields['x_stage']._description_selection(ar.env)).get(rec.x_stage, ''),
            'documents': (rec.attachment_ids | rec.x_attachment_ids).mapped('name'),
            'lines': [], 'dates': [],
        }

        # The days it touches: an excuse takes the days of its lines, never the
        # window the days were picked from (1 to 31 December for one morning).
        if measure == 'minutes':
            dates = {line.date for line in rec.x_attendance_line_ids if line.date}
        else:
            dates = rec._ksw_footprint()[0]
        dates = sorted(dates) or [d for d in (rec.request_date_from, rec.request_date_to) if d]
        first, last = (dates[0], dates[-1]) if dates else (False, False)
        data.update({
            'one_day': first == last, 'day_count': len(set(dates)),
            'from_en': day(en, first), 'from_ar': day(ar, first),
            'to_en': day(en, last), 'to_ar': day(ar, last),
        })

        if measure == 'minutes':
            lines = rec.x_attendance_line_ids.sorted(lambda l: (l.date or fields.Date.today(), l.issue_type != 'late'))
            kinds = set(lines.mapped('issue_type'))
            data['title_en'], data['title_ar'] = {
                ('late',): ('Late Arrival Excuse', 'عذر تأخير'),
                ('early_leave',): ('Early Leave Excuse', 'عذر خروج مبكر'),
            }.get(tuple(kinds), ('Late Arrival and Early Leave Excuse', 'عذر تأخير وخروج مبكر'))
            missed, excused, left = rec._ksw_excuse_totals()
            data.update({'missed': span(missed), 'excused': span(excused), 'left': span(left), 'left_minutes': left})
            for line in lines:
                rest = max(line.duration_minutes - line.accepted_minutes, 0)
                data['lines'].append({
                    'day_en': format_date(en.env, line.date, date_format='EEE d MMM y') if line.date else '—',
                    'day_ar': format_date(ar.env, line.date, date_format='EEEE') if line.date else '',
                    'kind_en': 'Late arrival' if line.issue_type == 'late' else 'Early leave',
                    'kind_ar': 'تأخير' if line.issue_type == 'late' else 'خروج مبكر',
                    'from': self._ksw_clock(line.hour_from), 'to': self._ksw_clock(line.hour_to),
                    'missed': self._ksw_minutes_text(line.duration_minutes),
                    'excused': self._ksw_minutes_text(line.accepted_minutes),
                    'left': self._ksw_minutes_text(rest), 'left_minutes': rest,
                })
        elif measure == 'hours':
            data['title_en'], data['title_ar'] = 'Time Off in Hours', 'استئذان بالساعات'
            start, end = rec.request_hour_from, rec.request_hour_to
            if start != end:
                data.update({'hour_from': self._ksw_clock(start), 'hour_to': self._ksw_clock(end),
                             'duration': span(rec.number_of_hours * 60)})
        else:
            data['days'] = '%g' % round(rec.number_of_days, 2)
            if first and last and len(set(dates)) < (last - first).days + 1:
                # Separate days inside the period: name each one.
                data['dates'] = [{'en': format_date(en.env, d, date_format='EEE d MMM y'),
                                  'ar': format_date(ar.env, d, date_format='EEEE')} for d in dates]
        data['decision'] = rec._ksw_print_decision(moment)
        return data

    def _ksw_print_decision(self, moment):
        """What stands where signatures would: who decided, and when."""
        self.ensure_one()
        steps = self._ksw_two_step_stamps()
        line = lambda label, who, when: {'label': label, 'who': who.name or '', 'when': moment(when)}
        if self.x_stage == 'approved':
            labels = {'manager': 'Manager · المدير', 'hr': 'HR · الموارد البشرية'}
            return {'tone': 'kd-box', 'en': 'Approved in the system. No signature is needed on this paper.',
                    'ar': 'معتمد في النظام، ولا يحتاج هذا المستند إلى توقيع.',
                    'who': [line(labels[step], who, when) for step, who, when in steps]}
        if self.x_stage == 'refused':
            return {'tone': 'kd-alert', 'en': 'Refused: nothing is excused or granted.',
                    'ar': 'مرفوض: لا يُعتمد أي وقت أو يوم.',
                    'who': [line('Refused by · رفضه', who, when) for __, who, when in steps[-1:]]}
        if self.x_stage == 'cancelled':
            return {'tone': 'kd-alert', 'en': 'Cancelled.', 'ar': 'ملغى.', 'who': []}
        return {'tone': 'kd-warn', 'en': 'Not approved yet.', 'ar': 'لم يُعتمد بعد.',
                'who': [line('Waiting for · بانتظار', user, False) for user in self._ksw_waiting_users()[:2]]}
