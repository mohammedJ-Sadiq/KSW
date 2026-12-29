{
    'name': 'KSW Water Trips',
    'version': '19.0.1.5.0',
    'author': 'Mohammed Albadr',
    'category': 'Operations/Fleet',
    'summary': 'Each water trip (fill, deliver, back) with its distance, times and diesel',
    'description': """
A trip, as the business counts it: the tanker fills at our filling site, drives
to a client, dispenses there and comes back. One delivery note is one trip.

* The delivery note (BAS) says which client; the Eagle-IoT GPS history says when
  the truck left, how long it stood at the client, when it was back and how far
  it drove. The two are matched in time order and by the client's location.
* On trucks whose tracker reads the diesel level, each trip carries the level
  before and after, and the litres once the tank size is known. A stop at a fuel
  station is found, shown with its place, and taken out of the trip's use.
* Diesel analysis: what each trip used loaded, at the client and empty, against
  what the same truck's trips to the same client usually use.
* Diesel events: a drop while parked, a trip far above its usual use, a sensor
  that does not move. The department's manager and his assistants are notified,
  find them on Home, and one of them answers.
* A stop at known fuel pumps where the gauge shows no refill asks for the
  receipt. Receipts give the true consumption, from full tank to full tank.
* Runs without a delivery note, and notes without a run, are listed as such.
""",
    'depends': ['KSW_form_guide', 'KSW_fleet_allocation_eagle', 'KSW_ext_sync', 'KSW_water_delivery', 'KSW_notifications'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ksw_water_site.xml',
        'data/ir_cron.xml',
        'data/notification_type.xml',
        'views/ksw_water_trip_views.xml',
        'views/ksw_fuel_event_views.xml',
        'views/ksw_water_site_views.xml',
        'views/ksw_fleet_vehicle_views.xml',
    ],
    'post_init_hook': '_ensure_home_line',
    'installable': True,
    'license': 'LGPL-3',
}
