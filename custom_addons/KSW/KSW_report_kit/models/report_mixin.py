"""What a KSW report shares on the server.

A report is two transient models: the selection screen (a wizard) and the rows
of one run (lines whose ``wizard_id`` points back to it). The page that shows
them (``js_class="ksw_report_list"``) asks three things of them:

* ``wizard.ksw_selection()``: the selection in words, as chips;
* ``Line.ksw_summary(domain)``: the figures of the rows currently shown;
* ``line.ksw_peek()``: one row opened beside the list.

The two mixins below hold what every report writes the same way: dates and
names as text, a fact of the opened row, a step of its document flow, a link
that is only a link for whoever may open the document.
"""
from datetime import datetime, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.tools import format_date, formatLang

#: The usual periods, for a wizard's ``period`` field. "Other Dates" leaves
#: the two dates to the user.
PERIODS = [
    ('today', 'Today'),
    ('this_month', 'This Month'),
    ('last_month', 'Last Month'),
    ('this_year', 'This Year'),
    ('custom', 'Other Dates'),
]


class KswReportWizardMixin(models.AbstractModel):
    _name = 'ksw.report.wizard.mixin'
    _description = 'Report Selection Screen'

    def _report_tz(self):
        """The zone the reader's days are cut in: the browser's, else the
        user's own, else the company's home.

        One answer for what "today" is and for where a day starts and ends.
        The Stock Movement dialog took the first from one rule (UTC when the
        user has no zone) and the second from another (Riyadh): between
        midnight and 03:00 a movement just made was after "today" and so in
        no period at all.
        """
        return pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'Asia/Riyadh')

    def _report_today(self):
        return datetime.now(self._report_tz()).date()

    def _report_period_dates(self, period):
        """(from, to) of one of ``PERIODS``; None for dates of the user's own."""
        today = self._report_today()
        first = today.replace(day=1)
        if period == 'today':
            return today, today
        if period == 'this_month':
            return first, today
        if period == 'last_month':
            end = first - timedelta(days=1)
            return end.replace(day=1), end
        if period == 'this_year':
            return today.replace(month=1, day=1), today
        return None

    def _report_day(self, day):
        """1 Jun 2026, in the user's language. Always with the year."""
        return format_date(self.env, day, date_format='d MMM y') if day else ''

    def _report_names(self, everything, *recordsets):
        """A few names, or how many more: "Nabiya, Manifa and 3 more"."""
        names = [name for records in recordsets for name in records.sudo().mapped('display_name')]
        if not names:
            return everything
        if len(names) <= 2:
            return ', '.join(names)
        return _('%(names)s and %(count)s more', names=', '.join(names[:2]), count=len(names) - 2)

    def _report_period_chip(self, date_from, date_to):
        return {'label': _('Period'), 'value': _('%(from)s to %(to)s', **{
            'from': self._report_day(date_from), 'to': self._report_day(date_to)})}

    def _report_open(self, action):
        """Hand the list of this run to the page. Asked from the report itself
        (Change Selection), the page swaps the report it shows for the new
        one instead of stacking a second on top."""
        self.ensure_one()
        action['context'] = dict(
            action.get('context') or {},
            create=False, edit=False, delete=False, ksw_rk_wizard_id=self.id)
        if self.env.context.get('ksw_rk_replace'):
            return {'type': 'ir.actions.act_window_close', 'infos': {'ksw_rk_action': action}}
        return action


class KswReportLineMixin(models.AbstractModel):
    _name = 'ksw.report.line.mixin'
    _description = 'Report Row'

    # ------------------------------------------------------------------
    # Values as text
    # ------------------------------------------------------------------
    def _day(self, value):
        """1 Jun 2026, in the user's language. Always with the year."""
        if not value:
            return ''
        if hasattr(value, 'date'):
            value = fields.Datetime.context_timestamp(self, value).date()
        return format_date(self.env, value, date_format='d MMM y')

    def _number(self, value, digits=2):
        return formatLang(self.env, value or 0.0, digits=digits)

    def _isolated(self, text):
        """A figure inside a sentence, kept in one piece: in a right-to-left
        line "-3.50" is otherwise drawn "3.50-" (the page's figureOf)."""
        return '\u2066%s\u2069' % text if text else ''

    def _selection_label(self, record, fname):
        value = record[fname]
        return dict(record._fields[fname]._description_selection(self.env)).get(value, '') if value else ''

    # ------------------------------------------------------------------
    # The document behind a row
    # ------------------------------------------------------------------
    def _open_action(self, record, form_ref=False):
        """The page of `record`, or False when this user may not read it: a
        number stays plain text for whoever cannot open what it names."""
        if not record or not self.env[record._name].browse(record.id).has_access('read'):
            return False
        view = self.env.ref(form_ref, raise_if_not_found=False) if form_ref else False
        return {
            'type': 'ir.actions.act_window',
            'name': record.display_name,
            'res_model': record._name,
            'res_id': record.id,
            'views': [(view.id if view else False, 'form')],
            'target': 'current',
            'context': {'form_view_ref': form_ref} if view else {},
        }

    def _flow_doc(self, record, kind, date=False, status='', current=False, form_ref=False):
        """One step of the document flow. The row already shows these numbers,
        so they are read as superuser; a step is a link only when the user may
        open the document itself."""
        record = record.sudo()
        return {
            'key': '%s,%s' % (record._name, record.id),
            'kind': kind,
            'name': record.display_name,
            'date': self._day(date),
            # A confirmed sales order's status reads "Sales Order": said once.
            'status': status if status != kind else '',
            'current': current,
            'action': self._open_action(record, form_ref),
        }

    # ------------------------------------------------------------------
    # The row opened beside the list
    # ------------------------------------------------------------------
    def _fact(self, label, value, field=False, record=False):
        """A label and its value in the side panel. With `field` the panel
        offers "only this one": the report narrowed to that item, customer,
        driver... (`record` for a relation, the text itself otherwise)."""
        fact = {'label': label, 'value': value or ''}
        if field and record:
            fact['filter'] = {'field': field, 'value': record.id,
                              'label': record.sudo().display_name}
        elif field and value and record is False:
            fact['filter'] = {'field': field, 'value': value, 'label': value}
        return fact

    def _peek_sections(self):
        """The facts of the row, in titled blocks:
        ``[{'title': ..., 'facts': [self._fact(...), ...]}, ...]``."""
        return []

    def _peek_filled(self):
        """The blocks that have something to say: an empty fact is left out,
        and so is a block left with none."""
        sections = []
        for section in self._peek_sections():
            facts = [fact for fact in section['facts'] if fact['value']]
            if facts:
                sections.append(dict(section, facts=facts))
        return sections

    # ------------------------------------------------------------------
    # What a page answers with (a page overrides both)
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        """The figures above the list, for the rows `domain` selects. A model
        that carries more than one page (delivery notes and stock transfers
        are both ``stock.picking``) tells its pages apart and calls `super()`
        for the rows that are not its own; with nobody answering, no figures."""
        return {'figures': [], 'shortcuts': []}

    def ksw_peek(self):
        """The row opened beside the list. Without a page's own answer: what
        the record is called, and the way to its page."""
        self.ensure_one()
        return {
            'id': self.id, 'kind': self.env['ir.model']._get(self._name).name, 'chip': False,
            'title': self.display_name or '', 'date': '',
            'open': self._open_action(self), 'actions': [], 'flow': [],
            'sections': self._peek_filled(), 'lists': [], 'siblings': [],
        }

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def _figure(self, key, label, values=None, note='', title='', search=False,
                tone='', optional=False):
        """One figure of the band.

        :param values: the lines of the figure, ``[{'text': '5,280', 'unit':
            'm³'}, ...]``; none reads "None".
        :param note: a few quiet words beside the figure ("in 12 documents").
        :param search: the name of a filter of the search view: the figure is
            then a button that narrows the list to it.
        :param tone: 'warn' or 'bad', for a figure that wants attention while
            it is not empty.
        :param optional: leave the figure out while it is empty (and its
            filter is off).
        """
        return {
            'key': key, 'label': label, 'values': values or [], 'note': note,
            'title': title, 'filter': search, 'tone': tone, 'optional': optional,
        }

    @api.model
    def _quantity_figure(self, key, label, quantities, search=False, optional=True):
        """A figure of quantities kept per unit: cubic metres and pieces are
        not added up. The largest is the figure; the rest are named in its
        tooltip. `quantities` is ``[(unit name, quantity), ...]``."""
        ranked = sorted(((unit, qty) for unit, qty in quantities if qty), key=lambda q: -q[1])
        texts = [{'text': self._number(qty), 'unit': unit or ''} for unit, qty in ranked]
        others = ', '.join('%s %s' % (value['text'], value['unit']) for value in texts[1:])
        return self._figure(
            key, label, values=texts[:1],
            note=_('and %s more units', len(texts) - 1) if len(texts) > 1 else '',
            title=others, search=search, optional=optional)
