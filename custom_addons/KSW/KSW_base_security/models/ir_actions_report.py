import base64

from reportlab.graphics import renderSVG
from reportlab.graphics.barcode import createBarcodeDrawing

from odoo import api, models

# Our printed forms: every report shipped by a KSW_* module, plus the payslips,
# which om_hr_payroll declares and KSW_payroll only overrides (the same rule as
# static/src/js/report_open_inline.js). Core documents (invoices carry the
# ZATCA QR) are left alone.
KSW_EXTRA_REPORTS = {
    'om_hr_payroll.report_payslip',
    'om_hr_payroll.report_payslip_details',
}


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    def _get_rendering_context(self, report, docids, data):
        """Hand KSW reports the record QR, read by the verification strip
        that `report/report_record_qr.xml` adds to web.external_layout."""
        data = super()._get_rendering_context(report, docids, data)
        name = report.report_name or ''
        if name.startswith('KSW_') or name in KSW_EXTRA_REPORTS:
            data['ksw_record_qr'] = self._ksw_record_qr
        return data

    @api.model
    def _ksw_record_url(self, record):
        return '%s/mail/view?model=%s&res_id=%s' % (record.get_base_url(), record._name, record.id)

    @api.model
    def _ksw_record_qr(self, record):
        """QR of the link that opens `record` (access-checked on open), as an
        SVG data URI; False when there is no lasting record to point at: a
        wizard's printout (statements, period reports) is a summary, and its
        transient record is gone within the hour.

        SVG, not barcode(): its PNG needs reportlab's renderPM backend, which
        odoo19env (odoo-dev) lacks; SVG is pure Python and prints sharper."""
        if not isinstance(record, models.BaseModel) or len(record) != 1 or not record.id \
                or record._transient or record._abstract:
            return False
        drawing = createBarcodeDrawing(
            'QR', value=self._ksw_record_url(record), width=160, height=160, barBorder=0)
        svg = renderSVG.drawToString(drawing).encode()
        return 'data:image/svg+xml;base64,%s' % base64.b64encode(svg).decode()
