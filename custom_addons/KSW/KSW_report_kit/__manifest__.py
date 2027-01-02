{
    'name': 'KSW - Report Kit',
    'version': '19.0.1.5.0',
    'author': 'Mohammed Sadiq',
    'category': 'Hidden',
    'summary': 'A report as an interactive list that fits the page: the selection and '
               'its figures above, two-line columns, the opened row beside the list',
    'description': """
What every KSW report screen shares, so a report is written once and reads the
same everywhere.

A report is a selection screen (which period, which stocks, how to group) and
then Odoo's own list of the rows of that run, with three things added:

* a band above the list: the selection in words (with Change Selection in
  place) and the figures of the rows currently shown, the questions among
  them one click away as filters;
* cells that carry two lines, what the reader looks for over what explains
  it, so the columns fit a laptop screen with no sideways scroll;
* a click on a row opens it beside the list: the documents it came from and
  led to, each a link for whoever may open it, and every fact the columns
  leave out. The list stays where it was.

A report uses it with ``js_class="ksw_report_list"`` on its list, the
``ksw_rk_*`` widgets on its columns, and two mixins: ``ksw.report.wizard.mixin``
on the selection screen and ``ksw.report.line.mixin`` on the rows.

A report that is a page of its own (a balance aged into columns, a target
against what came in) wears the same screen: the ``o_ksw_rp`` page styles, the
band's figures and ``ReportPanel`` for the row opened beside the table.
    """,
    'license': 'LGPL-3',
    'depends': ['web'],
    'assets': {
        'web._assets_primary_variables': [
            'KSW_report_kit/static/src/scss/variables.scss',
        ],
        'web.assets_backend': [
            'KSW_report_kit/static/src/kit/*',
        ],
    },
    'installable': True,
    'application': False,
}
