{
    'name': 'KSW Vehicle Allocation: Eagle IoT Tracking',
    'version': '19.0.1.4.0',
    'author': 'Mohammed Albadr',
    'category': 'Operations/Fleet',
    'summary': 'Eagle-IoT tracking data and a live map on the Vehicle Allocation vehicles',
    'description': """
Links each vehicle of Vehicle Allocation to its Eagle-IoT tracker and shows the
tracker's data stored by KSW Eagle IoT: status, last contact, location, speed,
ignition, driver, odometer, battery, geofence.

* Vehicles list: tracking columns and a map panel. Hovering a row highlights
  the vehicle on the map; clicking a marker opens the vehicle.
* Vehicle form: a Tracking tab with the data and a map of the vehicle.
* Trackers are matched automatically by plate or VIN after every Eagle sync;
  the GM or an administrator links the others by hand.
""",
    'depends': ['KSW_fleet_allocation', 'KSW_eagle_iot'],
    'data': [
        'security/ir.model.access.csv',
        'views/ksw_fleet_vehicle_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_fleet_allocation_eagle/static/src/**/*',
        ],
        'web.assets_tests': [
            'KSW_fleet_allocation_eagle/static/tests/tours/*.js',
        ],
    },
    'auto_install': True,
    'installable': True,
    'license': 'LGPL-3',
}
