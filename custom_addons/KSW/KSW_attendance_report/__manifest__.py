{
    'name': 'KSW Attendance Report',
    'version': '19.0.1.3.0',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources/Attendances',
    'summary': 'Monthly attendance, day by day: planned hours, in and out, deduction, against the payslip '
               '(on screen, PDF, Excel)',
    'depends': [
        'KSW_form_guide',
        'hr_attendance',
        'hr_biometric_attendance',
        'KSW_attendance_leave',
        'KSW_attendance_sheet',
        'KSW_base_security',   # the print kit
        'KSW_payroll',         # the deduction and the payslip it is compared with
        'KSW_report_kit',      # the screen: figures above the list, two-line columns, the opened day
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_attendance_report/static/src/report/*',
        ],
    },
    'data': [
        'security/ir.model.access.csv',
        'security/attendance_report_rules.xml',
        'report/attendance_report_template.xml',
        'views/attendance_report_line_views.xml',
        'views/attendance_report_wizard_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}

