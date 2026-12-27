{
    'name': 'KSW HR Desk',
    'version': '19.0.1.2.2',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources',
    'summary': 'Employees ask HR: certificates, questions, data changes, government services, '
               'complaints. The HR manager decides who handles each request',
    'description': """
HR tickets, run the way SAP, Oracle HR Help Desk, Workday Help and ServiceNow
HRSD run HR cases (design review, 16 Dec 2026):

* HR requests live apart from IT, with their own security
* Each category routes to its default handler; the HR Desk Manager and the
  Coordinators they name assign and reassign the rest
* Confidential categories (complaints, misconduct, medical) are seen only by
  the HR Desk Manager and the handler; a line manager never sees an
  employee's HR requests unless they raised them
* HR logs walk-ins, calls and WhatsApp messages for employees without a login;
  supervisors and Manager Assistants raise requests for their team
* Time off, loans and payslip corrections open their own request instead of a
  ticket
* Salary and employment certificates issued from the employee record on the
  KSW print kit
* The employee gets three emails at most: received, a question from HR,
  resolved. Overdue requests reach the coordinators once, in a daily list
* Home "Waiting for you", Waiting for Me worklists, an Overview page
""",
    'depends': [
        'KSW_form_guide',
        'KSW_service_desk', 'KSW_base_security', 'KSW_backend_theme',
        'KSW_erp_dashboard', 'KSW_payroll', 'KSW_facilities', 'KSW_fleet_allocation',
    ],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/hr_desk_data.xml',
        'data/hr_desk_category_data.xml',
        'data/hr_request_category_data.xml',
        'data/mail_template_data.xml',
        'data/ir_cron_data.xml',
        'report/hr_certificate_reports.xml',
        'wizard/hr_ticket_wizard_views.xml',
        'views/hr_desk_category_views.xml',
        'views/hr_desk_views.xml',
        'views/hr_ticket_views.xml',
        'views/hr_desk_dashboard_views.xml',
        'views/hr_report_views.xml',
        'views/menu.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_hr_helpdesk/static/src/dashboard/**/*',
        ],
    },
    'post_init_hook': '_post_init_hook',
    'installable': True,
    'application': True,
    'license': 'LGPL-3',
}
