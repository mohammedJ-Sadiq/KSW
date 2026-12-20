from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Report types Eagle produces (``report_name`` in /v2/reports/history).
REPORT_LABELS = {
    'activity_report': 'Activity',
    'communication_report': 'Communication',
    'noncommunication_report': 'Non-Communication',
    'ignition_report': 'Ignition',
    'idle_report': 'Idle',
    'journey_report': 'Journey',
    'journey_summary_report': 'Journey Summary',
    'mileage_report': 'Mileage',
    'status_report': 'Status',
    'stopped_report': 'Stopped',
    'temperature_report': 'Temperature',
}


def report_label(code):
    if not code:
        return ''
    return REPORT_LABELS.get(code) or code.replace('/report', '').replace('_report', '') \
        .replace('/', ' ').replace('_', ' ').strip().title()


class KswEagleReport(models.Model):
    _name = 'ksw.eagle.report'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Generated Report'
    _order = 'requested_on desc, eagle_id desc'

    name = fields.Char(compute='_compute_name', store=True)
    report_type = fields.Char('Report Code', required=True, index=True)
    report_label = fields.Char('Report', compute='_compute_name', store=True)
    date_from = fields.Datetime('From')
    date_to = fields.Datetime('To')
    requested_on = fields.Datetime('Generated On')
    ready = fields.Boolean('Ready', help='Eagle has finished building the file.')
    download_url = fields.Char('File URL')
    summary_url = fields.Char('Summary URL')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle report is already synced.')

    @api.depends('report_type', 'date_from', 'date_to')
    def _compute_name(self):
        for rec in self:
            rec.report_label = report_label(rec.report_type)
            period = ''
            if rec.date_from:
                period = ' %s' % fields.Date.to_string(rec.date_from)
                if rec.date_to and rec.date_to.date() != rec.date_from.date():
                    period += ' → %s' % fields.Date.to_string(rec.date_to)
            rec.name = '%s%s' % (rec.report_label, period)

    def _open(self, url):
        self.ensure_one()
        if not url:
            raise UserError(_('Eagle has not produced this file yet.'))
        return {'type': 'ir.actions.act_url', 'url': url, 'target': 'new'}

    def action_download(self):
        return self._open(self.download_url)

    def action_download_summary(self):
        return self._open(self.summary_url)


class KswEagleReportSchedule(models.Model):
    _name = 'ksw.eagle.report.schedule'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Scheduled Report'
    _order = 'name'

    name = fields.Char(required=True)
    description = fields.Char()
    report_type = fields.Char('Report Code')
    report_label = fields.Char('Report', compute='_compute_report_label', store=True)
    condition = fields.Char('Applies To', help='asset, smartsense...')
    periodical = fields.Char('Period', help='yesterday, last30days...')
    download_format = fields.Char('Format')
    schedule_type = fields.Char('Frequency')
    run_time = fields.Char('Time')
    emails = fields.Char('Sent To')
    enabled = fields.Boolean('Enabled on Eagle')
    asset_count = fields.Integer('Assets')
    next_run = fields.Datetime('Next Run')
    date_start = fields.Datetime('Starts')
    date_end = fields.Datetime('Ends')

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle schedule is already synced.')

    @api.depends('report_type')
    def _compute_report_label(self):
        for rec in self:
            rec.report_label = report_label(rec.report_type)
