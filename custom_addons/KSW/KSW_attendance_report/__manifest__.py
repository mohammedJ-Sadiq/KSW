{
    'name': 'KSW Attendance Report',
    'version': '19.0.1.1.0',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources/Attendances',
    'summary': 'Monthly employee attendance PDF report',
    'depends': [
        'hr_attendance',
        'hr_biometric_attendance',
        'KSW_attendance_leave',
        'KSW_attendance_sheet',
        'KSW_base_security',   # the print kit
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

