import { Component, markup, onWillStart, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

const VIDEO_LANG = "ksw_learning_video_lang";
const SEARCH_LOG_DELAY = 1800;

function plain(text) {
    // Arabic search ignores diacritics and the alef / ya / ta marbuta variants.
    return (text || "")
        .toLowerCase()
        .replace(/[\u064B-\u0652\u0640]/g, "")
        .replace(/[\u0623\u0625\u0622]/g, "\u0627")
        .replace(/\u0649/g, "\u064A")
        .replace(/\u0629/g, "\u0647");
}

/** One lesson: the video (in the watcher's language, on the watcher's kind of screen), then the same steps in writing. */
export class KswLessonDialog extends Component {
    static template = "KSW_learning.LessonDialog";
    static components = { Dialog };
    static props = ["lesson", "next", "onOpenNext", "close"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const media = this.props.lesson.media;
        let wanted = null;
        try {
            wanted = browser.localStorage.getItem(VIDEO_LANG);
        } catch {
            // private browsing: the first language is used
        }
        const mine = (user.lang || "").startsWith("ar") ? "ar" : "en";
        const first =
            media.find((m) => m.lang === wanted) || media.find((m) => m.lang === mine) || media[0];
        // A lesson filmed on both screens plays the one the watcher is holding.
        this.state = useState({
            lang: first ? first.lang : null,
            screen: this.env.isSmall ? "phone" : "computer",
        });
    }

    /** The written steps: the video's own when it has them, the lesson's otherwise. */
    get body() {
        const media = this.media;
        const html = (media && media.body) || this.props.lesson.body;
        return html ? markup(html) : "";
    }

    get bodyDir() {
        const media = this.media;
        return media && media.body ? media.body_dir : this.props.lesson.body_dir;
    }

    get sameLang() {
        return this.props.lesson.media.filter((m) => m.lang === this.state.lang);
    }

    get media() {
        const same = this.sameLang;
        return same.find((m) => m.screen === this.state.screen) || same[0];
    }

    /** One chip per language, however many screens it was filmed on. */
    get langs() {
        const seen = new Set();
        return this.props.lesson.media.filter((m) => !seen.has(m.lang) && seen.add(m.lang));
    }

    get screens() {
        const labels = { phone: _t("Phone screen"), computer: _t("Computer screen") };
        return this.sameLang.map((m) => ({ screen: m.screen, label: labels[m.screen] || m.screen }));
    }

    get dialogSize() {
        return this.media && this.media.screen === "computer" ? "xl" : "lg";
    }

    pickScreen(screen) {
        this.state.screen = screen;
    }

    pickLang(lang) {
        this.state.lang = lang;
        try {
            browser.localStorage.setItem(VIDEO_LANG, lang);
        } catch {
            // not remembered, nothing else lost
        }
    }

    onEnded() {
        this.orm.call("ksw.learning.lesson", "ksw_learning_finished", [this.props.lesson.id]);
    }

    openScreen() {
        this.props.close();
        this.action.doAction(this.props.lesson.action, { clearBreadcrumbs: false });
    }

    openNext() {
        this.props.close();
        this.props.onOpenNext(this.props.next);
    }
}

/**
 * The Learning Centre (Dec 2026). The pattern of SAP Companion, Oracle Guided
 * Learning and the Dynamics help pane at our size: lessons for the screen the
 * user came from first, then his role's lessons app by app, one search over
 * all of it. A search that finds nothing is recorded: it is the next lesson.
 */
export class KswLearning extends Component {
    static template = "KSW_learning.Centre";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.dialog = useService("dialog");
        const context = this.props.action?.context || {};
        this.fromApp = context.ksw_learn_app || 0;
        this.fromModel = context.ksw_learn_model || "";
        this.state = useState({
            data: null,
            query: "",
            scope: "mine",
            app: this.fromApp,
        });
        this.logTimer = null;
        onWillStart(async () => {
            this.state.data = await this.orm.call("ksw.learning.lesson", "ksw_learning_data", [], {
                model: this.fromModel || null,
                screen: this.env.isSmall ? "phone" : "computer",
            });
            const apps = this.state.data.apps.map((a) => a.id);
            if (this.state.app && !apps.includes(this.state.app)) {
                this.state.app = 0;
            }
            if (!this.state.data.lessons.some((l) => l.for_me)) {
                this.state.scope = "all";
            }
            if (context.ksw_learn_lesson) {
                this.open({ id: context.ksw_learn_lesson });
            }
        });
    }

    get lessons() {
        const query = plain(this.state.query.trim());
        return this.state.data.lessons.filter((lesson) => {
            if (query) {
                return plain(`${lesson.name} ${lesson.summary}`).includes(query);
            }
            if (this.state.app && lesson.app !== this.state.app) {
                return false;
            }
            return this.state.scope === "all" || lesson.for_me;
        });
    }

    /** On the screen the user came from: offered first, whatever the filters. */
    get here() {
        if (this.state.query.trim()) {
            return [];
        }
        return this.state.data.lessons.filter((lesson) => lesson.here);
    }

    get groups() {
        const hereIds = new Set(this.here.map((l) => l.id));
        const lessons = this.lessons.filter((l) => !hereIds.has(l.id));
        const groups = [];
        const start = lessons.filter((l) => l.kind === "start");
        if (start.length) {
            groups.push({ id: "start", name: _t("Start here"), lessons: start });
        }
        const rest = lessons.filter((l) => l.kind !== "start");
        for (const app of this.state.data.apps) {
            const mine = rest.filter((l) => l.app === app.id);
            if (mine.length) {
                groups.push({ id: app.id, name: app.name, lessons: mine });
            }
        }
        const general = rest.filter((l) => !l.app);
        if (general.length) {
            groups.push({ id: "general", name: _t("The system as a whole"), lessons: general });
        }
        return groups;
    }

    get appChips() {
        const scoped = this.state.data.lessons.filter((l) => this.state.scope === "all" || l.for_me);
        return this.state.data.apps
            .map((app) => ({ ...app, count: scoped.filter((l) => l.app === app.id).length }))
            .filter((app) => app.count);
    }

    get nothing() {
        return !this.here.length && !this.groups.length;
    }

    get hasMine() {
        return this.state.data.lessons.some((l) => l.for_me);
    }

    meta(lesson) {
        const parts = [];
        if (lesson.steps) {
            parts.push(_t("%s steps", lesson.steps));
        }
        if (lesson.duration) {
            parts.push(_t("%s sec", lesson.duration));
        }
        return parts.join(" · ");
    }

    kindIcon(lesson) {
        return { task: "fa-list-ol", rule: "fa-lightbulb-o", start: "fa-flag-o" }[lesson.kind];
    }

    setScope(scope) {
        this.state.scope = scope;
        this.state.app = 0;
    }

    setApp(app) {
        this.state.app = this.state.app === app ? 0 : app;
    }

    onSearch(ev) {
        this.state.query = ev.target.value;
        browser.clearTimeout(this.logTimer);
        const query = this.state.query.trim();
        if (query.length >= 3) {
            // Once the person stops typing: what they looked for and how much answered.
            this.logTimer = browser.setTimeout(() => {
                this.orm.silent.call("ksw.learning.lesson", "ksw_learning_searched", [
                    query,
                    this.lessons.length,
                    this.fromApp || false,
                ]);
            }, SEARCH_LOG_DELAY);
        }
    }

    clearSearch() {
        this.state.query = "";
    }

    async open(card) {
        const lesson = await this.orm.call("ksw.learning.lesson", "ksw_learning_open", [card.id]);
        const known = this.state.data.lessons.find((l) => l.id === card.id);
        if (known) {
            known.watched = true;
        }
        const order = [...this.here, ...this.groups.flatMap((g) => g.lessons)];
        const index = order.findIndex((l) => l.id === card.id);
        const next = index >= 0 ? order[index + 1] || null : null;
        this.dialog.add(KswLessonDialog, {
            lesson,
            next,
            onOpenNext: (nextCard) => this.open(nextCard),
        });
    }
}

registry.category("actions").add("ksw_learning", KswLearning);
