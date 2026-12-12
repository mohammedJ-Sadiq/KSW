{
    'name': 'KSW Deductions Overview',
    'version': '19.0.1.0.0',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources/Payroll',
    'summary': 'Deductions overview: what is owed, due, collected and overdue, the loan '
               'approvals pipeline and who is near the Labour Law limits',
    'description': """
The Deductions app's overview page, built the way SAP's company-loan reporting
and Oracle Fusion's payroll infolets answer the same questions: how much is
owed and by whom, what the next payroll collects, what last month actually
collected, what is overdue, where loan requests are waiting and for how long,
and which employees are near the Labour Law (Art. 92) limits. Every figure
opens the records behind it.

A bridge: it reuses the KSW ERP Dashboard's chart and styles, and installs by
itself when both modules are present.
""",
    'depends': ['KSW_deduction', 'KSW_erp_dashboard'],
    'data': [
        'views/deduction_dashboard_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_deduction_dashboard/static/src/**/*',
        ],
    },
    'installable': True,
    'auto_install': True,
    'license': 'LGPL-3',
}
