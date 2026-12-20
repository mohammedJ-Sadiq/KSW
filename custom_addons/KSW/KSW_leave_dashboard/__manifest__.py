{
    'name': 'KSW Time Off Overview',
    'version': '19.0.1.0.0',
    'author': 'Mohammed Albadr',
    'category': 'Human Resources/Time Off',
    'summary': 'Time off overview: who is away, who comes back, what waits for approval and for how long, '
               'returns to confirm, and requests approved after they started',
    'description': """
The Time Off app's overview page, answering what HR, the managers and the GM
ask of time off the way SAP's Team Calendar and Oracle's absence analytics do:
who is away today and by department, who returns this week, which requests
wait at which step and for how long, which returns are still not confirmed,
and how many requests were approved only after they had started. Every figure
opens the records behind it.

A bridge: it reuses the KSW ERP Dashboard's chart and styles, and installs by
itself when the time off modules and the dashboard are present.
""",
    'depends': ['KSW_annual_leave', 'KSW_leave_approval', 'KSW_erp_dashboard'],
    'data': [
        'views/leave_dashboard_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_leave_dashboard/static/src/**/*',
        ],
    },
    'installable': True,
    'auto_install': True,
    'license': 'LGPL-3',
}
