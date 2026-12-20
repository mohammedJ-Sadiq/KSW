from odoo import fields, models

REPORT_NAME = 'KSW_accounting_ux.report_aged_balance'


class IrActionsReport(models.Model):
    """PDF of the Aged Partner Balance page: same call, same numbers.

    Hooked here rather than as a ``report.<report_name>`` model because that
    model name would carry the module's capitals, which Odoo 19 rejects.
    """

    _inherit = 'ir.actions.report'

    def _get_rendering_context(self, report, docids, data):
        if report.report_name != REPORT_NAME:
            return super()._get_rendering_context(report, docids, data)
        options = (data or {}).get('options') or {}
        Report = self.env['ksw.aged.balance']
        result = Report.get_report(options)
        digits = result['currency']['digits']
        values = dict(data or {})
        values.update({
            'doc_ids': [],
            'doc_model': 'ksw.aged.balance',
            'docs': [result],
            'title': Report._title(result['options']['mode']),
            'subtitle': Report._subtitle(result),
            'extra': Report._export_columns(result, options.get('columns') or {}),
            'fmt': lambda value: '' if not value or abs(value) < 0.005 else f'{value:,.{digits}f}',
            'd': lambda value: fields.Date.to_date(value).strftime('%d/%m/%Y') if value else '',
            'p1': lambda value: f'{value or 0:.1f}%',
            'pct': lambda part, whole: f'{(part / whole * 100 if whole > 0 else 0):.1f}%',
        })
        return super()._get_rendering_context(report, docids, values) | values
