{
    'name': 'KSW Attendance Overview',
    'version': '19.0.1.0.0',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources/Attendances',
    'summary': 'Attendance overview: today, the exceptions of the month, the sheets still to send to '
               'payroll, the deduction, and the devices',
    'description': """
The Attendances app's overview page, answering what a supervisor, HR and the GM
ask of attendance the way SAP's Team Absences / time evaluation messages and
Oracle Time and Labor's exception dashboards do: who punched today, which days
need a look this month (absences, missing punches, late and early), which
departments and people they come from, which sheets are still to be sent to
payroll and by whom, what the month deducts, and whether the devices are
downloading. Every figure opens the records behind it.

A bridge: it reuses the KSW ERP Dashboard's chart and styles, and installs by
itself when the attendance modules and the dashboard are present.
""",
    'depends': ['KSW_attendance_sheet', 'KSW_attendance_leave', 'KSW_erp_dashboard', 'KSW_base_security'],
    'data': [
        'views/attendance_dashboard_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_attendance_dashboard/static/src/**/*',
        ],
    },
    'installable': True,
    'auto_install': True,
    'license': 'LGPL-3',
}
