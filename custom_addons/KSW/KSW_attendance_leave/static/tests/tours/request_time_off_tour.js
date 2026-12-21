import { registry } from "@web/core/registry";

// Request Time Off on a late day opens the Time Off dashboard's own New Time
// Off dialog, filled in (KSW_attendance_leave TestRequestTimeOffTour).
registry.category("web_tour.tours").add("ksw_request_time_off_from_day", {
    steps: () => [
        {
            trigger: ".o_form_view button[name='action_request_time_off']",
            run: "click",
        },
        {
            trigger: ".o_calendar_view",
        },
        {
            trigger: ".modal .o_field_widget[name='holiday_status_id'] input:value(RTO Excuse)",
        },
        {
            trigger: ".modal .o_field_widget[name='x_attendance_ids'] .o_tag",
        },
        {
            trigger: ".modal .o_field_widget[name='x_attendance_line_ids'] .o_data_row",
        },
    ],
});
