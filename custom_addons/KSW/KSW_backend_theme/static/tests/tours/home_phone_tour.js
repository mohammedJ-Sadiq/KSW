import { registry } from "@web/core/registry";

// Phone Home: three waiting rows then "Show all", the apps on the first screen,
// and the app holding the waiting items carries their count.
registry.category("web_tour.tours").add("ksw_home_phone", {
    steps: () => [
        {
            trigger: ".ksw_home_rows .ksw_home_row:nth-child(3)",
            run() {
                const rows = document.querySelectorAll(".ksw_home_rows .ksw_home_row");
                if (rows.length !== 3) {
                    throw new Error(`expected 3 waiting rows on a phone, got ${rows.length}`);
                }
                const apps = document.querySelector(".ksw_home_apps").getBoundingClientRect();
                if (apps.top > window.innerHeight - 80) {
                    throw new Error(`apps start at ${Math.round(apps.top)}px, below the first screen`);
                }
                if (document.documentElement.scrollWidth > window.innerWidth) {
                    throw new Error("Home scrolls sideways on a phone");
                }
            },
        },
        {
            trigger: ".ksw_home_app_badge:contains(5)",
        },
        {
            trigger: ".ksw_home_more:contains(Show all)",
            run: "click",
        },
        {
            trigger: ".ksw_home_rows .ksw_home_row:nth-child(5)",
        },
    ],
});
