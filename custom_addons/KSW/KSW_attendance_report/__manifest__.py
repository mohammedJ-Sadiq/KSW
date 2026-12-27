{
    'name': 'KSW Attendance Report',
    'version': '19.0.1.2.1',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources/Attendances',
    'summary': 'Monthly attendance, day by day: planned hours, in and out, deduction, against the payslip (PDF, Excel)',
    'depends': [
        'KSW_form_guide',
        'hr_attendance',
        'hr_biometric_attendance',
        'KSW_attendance_leave',
        'KSW_attendance_sheet',
        'KSW_base_security',   # the print kit
        'KSW_payroll',         # the deduction and the payslip it is compared with
    ],
    'data': [
        'security/ir.model.access.csv',
        'report/attendance_report_template.xml',
        'views/attendance_report_wizard_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}

