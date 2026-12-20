import { registry } from "@web/core/registry";

function check(condition, message) {
    if (!condition) {
        throw new Error(message);
    }
}

// Second phone design (Dec 2026): three tabs, "+" on Home, a waiting row opens
// its own list, a row opens the record, Me holds messages and sign out.
registry.category("web_tour.tours").add("ksw_phone_shell", {
    steps: () => [
        {
            trigger: "body.ksw_on_home .ksw_m_tabbar .ksw_m_tab:nth-child(3)",
            run() {
                const tabs = document.querySelectorAll(".ksw_m_tabbar .ksw_m_tab");
                check(tabs.length === 3, "three tabs: Home, Search, Me");
                for (const tab of tabs) {
                    check(tab.getBoundingClientRect().height >= 44, "tab shorter than 44 px");
                }
                const bar = document.querySelector(".o_main_navbar");
                check(!bar || getComputedStyle(bar).display === "none", "Home has no top bar on a phone");
            },
        },
        // Quick actions under the greeting; More opens the grouped New sheet.
        { trigger: ".ksw_m_quick .ksw_m_quick_btn:contains(Time off)" },
        { trigger: ".ksw_m_quick_more", run: "click" },
        { trigger: ".ksw_m_sheet .ksw_m_sheet_section" },
        { trigger: ".ksw_m_sheet .ksw_m_row:contains(Time off)" },
        { trigger: ".ksw_m_sheet_shade", run: "click" },
        { trigger: ".ksw_home_row:contains(Shell UI test)", run: "click" },
        { trigger: ".ksw_todo .ksw_m_title:contains(Shell UI test)" },
        { trigger: ".ksw_todo .ksw_m_swipe_face", run: "click" },
        {
            // The bar leaves while a record is open (its re-render lands a frame later).
            trigger: "body:not(:has(.ksw_m_tabbar)) .o_form_view .o_field_widget input",
            run() {
                const input = document.querySelector(".o_form_view .o_field_widget input");
                check(parseFloat(getComputedStyle(input).fontSize) >= 16, "fields must be 16 px on a phone");
                check(document.documentElement.scrollWidth <= window.innerWidth, "no sideways scroll");
            },
        },
        { trigger: ".o_back_button, .breadcrumb-item a", run: "click" },
        { trigger: "body.ksw_m_has_tabbar .ksw_todo .ksw_m_swipe_face" },
        { trigger: ".ksw_m_tabbar .ksw_m_tab:nth-child(3)", run: "click" },
        { trigger: ".ksw_me .ksw_m_row:contains(Messages)" },
        { trigger: ".ksw_me .ksw_me_signout" },
        { trigger: ".ksw_m_tabbar .ksw_m_tab:nth-child(3).is_on" },
    ],
});

registry.category("web_tour.tours").add("ksw_phone_shell_desktop", {
    steps: () => [
        {
            trigger: ".ksw_home_apps",
            run() {
                check(!document.querySelector(".ksw_m_tabbar"), "no bottom bar on a desktop");
                check(!document.querySelector(".ksw_m_quick"), "no phone quick actions on a desktop");
            },
        },
    ],
});
