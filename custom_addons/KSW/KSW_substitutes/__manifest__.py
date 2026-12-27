{
    'name': 'KSW - Substitutes for Approvers',
    'version': '19.0.1.1.1',
    'author': 'Mohammed Sadiq',
    'category': 'Human Resources',
    'summary': 'An approver who is the only one for a step names a substitute before going on leave',
    'description': """
Before an approver goes on leave the request asks one question: is somebody
else already able to do each of their approval steps?

* Yes (the accountants, the HR approvers): nothing is asked, the others carry on.
* No (a unit's General Manager, a team's manager, the payroll administrator):
  the request asks for a substitute before the manager can approve it.

The substitute gets exactly those duties on the first day of the leave, and
loses exactly what was given on the day the return is confirmed. Rights the
substitute already had are never touched.

Which duties count is a list, Approval Duties, not code.
    """,
    'license': 'LGPL-3',
    'depends': [
        'KSW_form_guide',
        'KSW_base_security', 'KSW_backend_theme', 'KSW_annual_leave', 'KSW_unpaid_leave', 'KSW_eos_leave',
        'KSW_leave_approval', 'KSW_leave_extension', 'KSW_payroll', 'KSW_deduction', 'KSW_commissions',
        'KSW_attendance_sheet', 'KSW_documents', 'KSW_employee_transfer', 'KSW_fleet_allocation',
        'KSW_vehicle_custody', 'KSW_workshop', 'KSW_hr_helpdesk', 'KSW_helpdesk',
        'KSW_water_delivery',
    ],
    'data': [
        'security/ir.model.access.csv',
        'security/rules.xml',
        'data/approval_duties.xml',
        'data/cron.xml',
        'views/approval_duty_views.xml',
        'views/substitution_views.xml',
        'views/hr_leave_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'installable': True,
    'application': False,
}
