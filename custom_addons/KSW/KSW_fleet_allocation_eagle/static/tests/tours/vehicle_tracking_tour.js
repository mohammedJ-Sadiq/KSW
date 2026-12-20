import { registry } from "@web/core/registry";

// Vehicles list: the map panel, a status chip narrowing the list, the map
// across the page.
registry.category("web_tour.tours").add("ksw_vehicle_map_panel", {
    steps: () => [
        { trigger: ".o_ksw_vmap_panel .o_ksw_vmap_map.leaflet-container" },
        { trigger: ".o_ksw_vmap_panel button:contains(Moving)", run: "click" },
        { trigger: ".o_searchview .o_facet_value:contains(Moving)" },
        { trigger: ".o_ksw_vmap_panel button[title='Map across the page']", run: "click" },
        { trigger: ".o_ksw_vmap_layout.o_ksw_vmap_wide" },
    ],
});

// Vehicle form: the live line, the day's figures and timeline, a trip, a
// timeline segment, then the previous day.
registry.category("web_tour.tours").add("ksw_vehicle_tracking_day", {
    steps: () => [
        { trigger: ".o_ksw_live_line:contains(Moving)" },
        { trigger: ".o_ksw_vday .o_ksw_vday_facts .o_ksw_fact:contains(42.0 km)" },
        { trigger: ".o_ksw_vday .o_ksw_timeline .o_ksw_timeline_seg.is_clickable" },
        { trigger: ".o_ksw_vday .o_ksw_vday_trip:contains(Road A)", run: "click" },
        { trigger: ".o_ksw_vday .o_ksw_vday_trip.is_selected" },
        { trigger: ".o_ksw_vday button:contains(Whole day)", run: "click" },
        { trigger: ".o_ksw_vday .o_ksw_timeline_seg.is_clickable", run: "click" },
        { trigger: ".o_ksw_vday .o_ksw_timeline_seg.is_selected" },
        { trigger: ".o_ksw_vday button[title='Previous day']", run: "click" },
        { trigger: ".o_ksw_vday .o_ksw_vday_facts .o_ksw_fact:contains(42.0 km)" },
    ],
});
