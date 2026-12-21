/* KSW Water Delivery — the driver's screen.
 *
 * Plain modules, no framework, no Odoo web client. The reason is offline: this
 * has to boot from the service worker's cache on a phone with the radio off, at
 * a customer site with no signal, and every kilobyte of framework is a kilobyte
 * that has to be cached correctly for that to work.
 *
 * It is the driver's ONE app (Oct 2026): there is no separate online screen.
 * Every delivery goes through the same queue — with signal it leaves the
 * phone the moment it is saved and the driver sees the note number; without
 * signal it waits on the phone and sends itself later. Same rules either way.
 *
 * The shape of the thing:
 *
 *   reference  — clients, their products and the agreed rates, pulled whenever
 *                there is a connection and kept in IndexedDB. This is what
 *                makes the screen work with no network: it is not asking the
 *                server who the clients are, it already knows.
 *   queue      — captures the driver has saved but the server has not yet
 *                acknowledged. Also IndexedDB, because it has to survive the
 *                tab closing, the worker being killed and the phone being
 *                restarted.
 *
 * Two things that are easy to get wrong and are not:
 *
 *   GPS DOES NOT NEED THE NETWORK. The satellites do not care that there is no
 *   signal. What the network provides is assistance data and cell/wifi
 *   positioning, which is why a fix takes 30-90 seconds offline instead of two
 *   seconds — so this uses watchPosition with a long window and lets accuracy
 *   converge, rather than a one-shot with a 15s timeout that would report
 *   failure for a phone that was about to succeed.
 *
 *   THE PRICE ON THIS SCREEN IS DISPLAY ONLY. The note is priced from the live
 *   register at the moment it is issued. A phone holding a three-day-old
 *   snapshot must never be able to invoice a stale rate — and when the two
 *   differ, the server says so on the capture instead of silently picking one.
 */

const APP_VERSION = new URL(import.meta.url).searchParams.get("v") || "dev";
const DB_NAME = "ksw-water";
// 2: the "pins" store, for client locations sent without a delivery note.
const DB_VERSION = 2;
const STORE_REF = "reference";
const STORE_QUEUE = "queue";
const STORE_PINS = "pins";

// Offline, a first fix comes from the satellites alone. Give it room.
const GPS_WINDOW_MS = 90000;
// The server's own limit arrives with the reference; this is only for a phone
// still holding a snapshot from before pins existed.
const PIN_MAX_ACCURACY_DEFAULT_M = 50;

// ---------------------------------------------------------------------------
// IndexedDB — small enough to not want a library
// ---------------------------------------------------------------------------
let dbPromise = null;

function openDb() {
    if (!dbPromise) {
        dbPromise = new Promise((resolve, reject) => {
            const request = indexedDB.open(DB_NAME, DB_VERSION);
            request.onupgradeneeded = () => {
                const db = request.result;
                if (!db.objectStoreNames.contains(STORE_REF)) {
                    db.createObjectStore(STORE_REF, { keyPath: "id" });
                }
                if (!db.objectStoreNames.contains(STORE_QUEUE)) {
                    db.createObjectStore(STORE_QUEUE, { keyPath: "uuid" });
                }
                if (!db.objectStoreNames.contains(STORE_PINS)) {
                    db.createObjectStore(STORE_PINS, { keyPath: "uuid" });
                }
            };
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error);
        });
    }
    return dbPromise;
}

async function idb(store, mode, run) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
        const tx = db.transaction(store, mode);
        const request = run(tx.objectStore(store));
        tx.onerror = () => reject(tx.error);
        tx.oncomplete = () => resolve(request && request.result);
    });
}

const dbPut = (store, value) => idb(store, "readwrite", (s) => s.put(value));
const dbGet = (store, key) => idb(store, "readonly", (s) => s.get(key));
const dbAll = (store) => idb(store, "readonly", (s) => s.getAll());
const dbDel = (store, key) => idb(store, "readwrite", (s) => s.delete(key));

// ---------------------------------------------------------------------------
// Language: Arabic and English in the app itself (Dec 2026)
// ---------------------------------------------------------------------------
// The app runs offline from its own cache, so its words cannot come from the
// server's translation tables at the moment they are shown: the dictionary
// lives here. English is the key; a missing Arabic entry shows the English.
// The driver switches with the button on the top bar; the first time, it
// follows his Odoo language.
const AR = {
    "Water Delivery": "توصيل المياه",
    "Loading your clients…": "جارٍ تحميل عملائك…",
    "This phone has never loaded its client list. Open the app once with a connection.":
        "لم يُحمّل هذا الجوال قائمة العملاء بعد. افتح التطبيق مرة واحدة مع اتصال بالإنترنت.",
    "My jobs": "مهامي",
    "Today": "اليوم",
    "Notes": "السندات",
    "Tanker": "الصهريج",
    "No tanker": "لا يوجد صهريج",
    "Language": "اللغة",
    "Online · everything sent": "متصل · تم إرسال كل شيء",
    "Offline · {n} waiting to send": "غير متصل · {n} بانتظار الإرسال",
    "Offline · saves on the phone": "غير متصل · يُحفظ على الجوال",
    "Sending…": "جارٍ الإرسال…",
    "{n} waiting to send": "{n} بانتظار الإرسال",
    "GPS ±{m} m": "الموقع ±{m} م",
    "Finding GPS…": "جارٍ تحديد الموقع…",
    "No GPS": "لا يوجد موقع",
    "Prepare for offline": "التجهيز للعمل دون اتصال",
    "You cannot deliver yet.": "لا يمكنك التوصيل بعد.",
    "No tanker is assigned to you. Ask your supervisor.": "لا يوجد صهريج مسند إليك. راجع مشرفك.",
    "1 trip": "نقلة واحدة",
    "2 trips": "نقلتان",
    "{n} trips": "{n} نقلات",
    "{m} m": "{m} م",
    "{n} m³": "{n} م³",
    "{km} km": "{km} كم",
    "sends with signal": "يُرسل عند توفر الإشارة",
    "Waiting for supervisor": "بانتظار المشرف",
    "Nothing delivered yet today.": "لا توجد توصيلات اليوم بعد.",
    "You are at": "أنت الآن عند",
    "{d} from the client's pin": "{d} من موقع العميل",
    "Deliver here": "التوصيل هنا",
    "Not this client? Choose another": "ليس هذا العميل؟ اختر عميلاً آخر",
    "New delivery": "توصيل جديد",
    "No client of yours within {d}.": "لا يوجد أي من عملائك ضمن {d}.",
    "Finding your location…": "جارٍ تحديد موقعك…",
    "Choose the client": "اختر العميل",
    "{d} away": "على بعد {d}",
    "Next job": "المهمة التالية",
    "Navigate": "الاتجاهات",
    "No location": "لا يوجد موقع",
    "Call": "اتصال",
    "No phone": "لا يوجد رقم",
    "Open job": "فتح المهمة",
    "No jobs right now": "لا توجد مهام حالياً",
    "The office adds your jobs here.": "يضيف المكتب مهامك هنا.",
    "Check for new jobs": "تحقق من المهام الجديدة",
    "After that": "بعدها",
    "Credit hold": "موقوف ائتمانياً",
    "Location pending": "الموقع قيد الاعتماد",
    "No location yet": "لا يوجد موقع بعد",
    "Off route": "خارج المسار",
    "Who is this for?": "لمن هذا التوصيل؟",
    "Search client name": "ابحث باسم العميل",
    "Nearest to you": "الأقرب إليك",
    "Results": "النتائج",
    "All priced clients": "كل العملاء المسعّرين",
    "My clients": "عملائي",
    "No client matches “{q}”.": "لا يوجد عميل يطابق «{q}».",
    "Show only my clients": "عرض عملائي فقط",
    "Client not listed? Show all priced clients": "العميل غير موجود؟ اعرض كل العملاء المسعّرين",
    "Walk-in sale": "بيع نقدي مباشر",
    "No site to check.": "لا يوجد موقع للتحقق منه.",
    "No location on file": "لا يوجد موقع مسجل",
    "Sent. The office approves it on the map.": "تم الإرسال. يعتمده المكتب على الخريطة.",
    "Send it from the client's site, outside the cab.": "أرسله من موقع العميل وأنت خارج المقصورة.",
    "Checking where you are…": "جارٍ التحقق من موقعك…",
    "At the site": "في الموقع",
    "{d} from the client's pin · GPS ±{a} m": "{d} من موقع العميل · الدقة ±{a} م",
    "{d} from the site": "{d} من الموقع",
    "Your supervisor will check this delivery.": "سيراجع مشرفك هذا التوصيل.",
    "Retry": "إعادة المحاولة",
    "Product": "الصنف",
    "Choose…": "اختر…",
    "Quantity": "الكمية",
    "1 trip = {c} m³": "النقلة = {c} م³",
    "Less": "أقل",
    "More": "أكثر",
    "Trips": "نقلات",
    "Dispatched: {q}. The office sees the difference.": "المطلوب: {q}. سيظهر الفرق للمكتب.",
    "Client signs": "توقيع العميل",
    "Clear": "مسح",
    "Name of the person signing": "اسم الموقّع",
    "Paid at the desk.": "مدفوع في المكتب.",
    "Do not collect money.": "لا تستلم أي مبلغ.",
    "Remark for the client (optional)": "ملاحظة للعميل (اختياري)",
    "e.g. tank 2 at the back gate": "مثال: الخزان 2 عند البوابة الخلفية",
    "Can't deliver?": "لا يمكنك التوصيل؟",
    "No tanker assigned": "لا يوجد صهريج مسند",
    "Credit hold: call the office": "موقوف ائتمانياً: اتصل بالمكتب",
    "Send the client's location first": "أرسل موقع العميل أولاً",
    "Choose the product": "اختر الصنف",
    "Set the quantity": "حدد الكمية",
    "Slide to deliver {q}": "اسحب لتوصيل {q}",
    "Sent as soon as you slide.": "يُرسل فور السحب.",
    "Saved on this phone now; sent when signal returns.": "يُحفظ على الجوال الآن ويُرسل عند عودة الإشارة.",
    "Delivered · waiting for supervisor": "تم التوصيل · بانتظار المشرف",
    "Saved · the office will finish it": "تم الحفظ · سيكمله المكتب",
    "Delivered": "تم التوصيل",
    "Note": "السند",
    "Given when it is sent": "يصدر عند الإرسال",
    "Sent": "أُرسل",
    "Not yet, waits for signal": "ليس بعد، بانتظار الإشارة",
    "Yes": "نعم",
    "Office": "المكتب",
    "Today so far": "اليوم حتى الآن",
    "Next job · {c}": "المهمة التالية · {c}",
    "Back to today": "العودة إلى اليوم",
    "Waiting to send": "بانتظار الإرسال",
    "Client location · ±{m} m": "موقع العميل · ±{m} م",
    "Could not deliver": "تعذر التوصيل",
    "saved {t}": "حُفظ {t}",
    "Send now": "أرسل الآن",
    "No signal yet": "لا توجد إشارة بعد",
    "Nothing waiting to send.": "لا يوجد شيء بانتظار الإرسال.",
    "Earlier": "سابقاً",
    "You are {d} from the site": "أنت على بعد {d} من الموقع",
    "No GPS position yet": "لم يُحدد الموقع بعد",
    "The client's pin allows up to {d}.": "المسافة المسموحة من موقع العميل {d}.",
    "You can still deliver. Your supervisor checks this note before it is invoiced.":
        "يمكنك التوصيل، وسيراجع مشرفك السند قبل الفوترة.",
    "Deliver for supervisor check": "التوصيل مع مراجعة المشرف",
    "Move closer and try again": "اقترب وحاول مرة أخرى",
    "Send this spot as the location of {c}?": "إرسال هذا المكان كموقع {c}؟",
    "Only standing at the client's site, outside the cab. The office approves it before notes count.":
        "فقط وأنت في موقع العميل خارج المقصورة. يعتمده المكتب قبل احتساب السندات.",
    "Send location": "إرسال الموقع",
    "Cancel": "إلغاء",
    "Why can't you deliver?": "لماذا لا يمكنك التوصيل؟",
    "The job goes back to the office with your reason.": "تعود المهمة إلى المكتب مع السبب.",
    "Site closed": "الموقع مغلق",
    "No access to the tank": "لا يمكن الوصول إلى الخزان",
    "Client refused the water": "رفض العميل الاستلام",
    "Tank already full": "الخزان ممتلئ",
    "Other": "أخرى",
    "Anything to add (optional)": "ملاحظة إضافية (اختياري)",
    "Send to the office": "إرسال إلى المكتب",
    "Location sent, waiting for approval": "تم إرسال الموقع، بانتظار الاعتماد",
    "The office checks it on the map.": "يتحقق منه المكتب على الخريطة.",
    "You can deliver to this client once it is approved.": "يمكنك التوصيل لهذا العميل بعد اعتماده.",
    "Check again": "تحقق مرة أخرى",
    "Check again (needs signal)": "تحقق مرة أخرى (يحتاج إشارة)",
    "Getting an accurate fix…": "جارٍ تحديد موقع دقيق…",
    "Needs ±{t} m": "المطلوب ±{t} م",
    "now ±{n} m": "الآن ±{n} م",
    "Stand outside the cab, away from the tank.": "قف خارج المقصورة بعيداً عن الخزان.",
    "No delivery can be saved until the office approves one.": "لا يمكن حفظ أي توصيل حتى يعتمد المكتب الموقع.",
    "Stand at the client's site, outside the cab, and send your position.": "قف في موقع العميل خارج المقصورة وأرسل موقعك.",
    "Send my location": "إرسال موقعي",
    // Messages
    "Note {n} issued.": "صدر السند {n}.",
    "Note {n} saved, waiting for your supervisor. {m}": "حُفظ السند {n} بانتظار المشرف. {m}",
    "Saved, but the note could not be issued. The office has it. {m}": "حُفظ، لكن تعذر إصدار السند. المكتب لديه التفاصيل. {m}",
    "{n} sent.": "أُرسل {n}.",
    "{n} waiting for a supervisor.": "{n} بانتظار المشرف.",
    "{n} could not be issued; the office has them.": "تعذر إصدار {n}، والمكتب لديه التفاصيل.",
    "{n} returned to the office.": "أُعيد {n} إلى المكتب.",
    "Your session has expired. Open the app with a connection and sign in. Nothing is lost.":
        "انتهت الجلسة. افتح التطبيق مع اتصال وسجّل الدخول، لم يضِع شيء.",
    "Could not send yet: {e}. It stays on the phone.": "تعذر الإرسال الآن: {e}. يبقى محفوظاً على الجوال.",
    "Location sent for {c}, waiting for the office to approve it.": "أُرسل موقع {c}، بانتظار اعتماد المكتب.",
    "Location needs a secure (https) connection.": "تحديد الموقع يحتاج اتصالاً آمناً (https).",
    "This page cannot read your location: it was opened over http. Open the app from its https address and try again.":
        "لا يمكن قراءة موقعك لأن الصفحة فُتحت عبر http. افتح التطبيق من عنوان https وحاول مرة أخرى.",
    "Location recorded (±{m} m)": "تم تسجيل الموقع (±{m} م)",
    "The fix is still too rough (±{m} m). Step out of the cab, away from the tank, and try again.":
        "الموقع غير دقيق بعد (±{m} م). اخرج من المقصورة بعيداً عن الخزان وحاول مرة أخرى.",
    "Location permission refused. On iPhone check Settings ▸ Privacy & Security ▸ Location Services.":
        "تم رفض إذن الموقع. على الآيفون: الإعدادات ◂ الخصوصية والأمن ◂ خدمات الموقع.",
    "No fix yet. Step out of the cab, away from the tank, and give it a minute.":
        "لم يُحدد الموقع بعد. اخرج من المقصورة بعيداً عن الخزان وانتظر دقيقة.",
    "{c} is over the credit limit. Call the office.": "{c} تجاوز حد الائتمان. اتصل بالمكتب.",
    "You need a connection to check.": "تحتاج اتصالاً للتحقق.",
    "Could not check: {e}": "تعذر التحقق: {e}",
    "Location approved. You can deliver.": "اعتُمد الموقع. يمكنك التوصيل.",
    "Not approved yet.": "لم يُعتمد بعد.",
    "Location of {c} saved. Sending to the office for approval…": "حُفظ موقع {c}. جارٍ إرساله للمكتب للاعتماد…",
    "Location of {c} saved on the phone. It goes to the office when you have signal.":
        "حُفظ موقع {c} على الجوال. يُرسل للمكتب عند توفر الإشارة.",
    "The client has to sign first.": "يجب أن يوقّع العميل أولاً.",
    "Write the name of the person who signed.": "اكتب اسم الموقّع.",
    "Sent to the office: {r}.": "أُرسل إلى المكتب: {r}.",
    "Saved on the phone: {r}. It goes to the office when you have signal.": "حُفظ على الجوال: {r}. يُرسل للمكتب عند توفر الإشارة.",
    "You need a connection to check for new jobs.": "تحتاج اتصالاً للتحقق من المهام الجديدة.",
    "{n} jobs waiting.": "{n} مهام بانتظارك.",
    "the connection is too weak": "الاتصال ضعيف جداً",
    // Readiness
    "This address cannot work offline.": "هذا العنوان لا يعمل دون اتصال.",
    "Offline storage needs a secure (https) address. Open {u} instead, then add THAT to your home screen.":
        "التخزين دون اتصال يحتاج عنواناً آمناً (https). افتح {u} ثم أضفه إلى الشاشة الرئيسية.",
    "This browser cannot work offline.": "هذا المتصفح لا يعمل دون اتصال.",
    "Use Chrome on Android or Safari on iPhone.": "استخدم Chrome على أندرويد أو Safari على الآيفون.",
    "Offline storage was refused by the browser.": "رفض المتصفح التخزين دون اتصال.",
    "This usually means the site certificate is not trusted on this phone. Install and trust the KSW Dev Root CA, then reopen the app.":
        "غالباً شهادة الموقع غير موثوقة على هذا الجوال. ثبّت شهادة KSW Dev Root CA ووثّقها ثم أعد فتح التطبيق.",
    "Still preparing for offline.": "ما زال التجهيز للعمل دون اتصال جارياً.",
    "Stay on a connection for a few more seconds, then reopen the app.": "ابقَ متصلاً بضع ثوانٍ ثم أعد فتح التطبيق.",
    "Your client list has not loaded.": "لم تُحمّل قائمة العملاء.",
    "Tap Prepare for offline while you still have a connection.": "اضغط «التجهيز للعمل دون اتصال» ما دمت متصلاً.",
    "Ready to work offline.": "جاهز للعمل دون اتصال.",
    "{n} clients stored on this phone.": "{n} عميل محفوظ على هذا الجوال.",
    "You need a connection to prepare for offline.": "تحتاج اتصالاً للتجهيز للعمل دون اتصال.",
    "Preparing…": "جارٍ التجهيز…",
    "Could not load your clients: {e}": "تعذر تحميل عملائك: {e}",
    // Location survey (Location Setter, 2.1)
    "Client locations": "مواقع العملاء",
    "Clients": "العملاء",
    "To do": "المتبقي",
    "Waiting": "بانتظار الاعتماد",
    "Done": "تم",
    "{d} of {n} clients located": "حُدد موقع {d} من {n} عميل",
    "Search all clients": "ابحث في كل العملاء",
    "Waiting for approval": "بانتظار الاعتماد",
    "Located": "الموقع معتمد",
    "Nothing here.": "لا يوجد شيء هنا.",
    "Location approved.": "اعتُمد الموقع.",
    "This client's location is approved.": "موقع هذا العميل معتمد.",
    "Go to the client's site, step out of the car and send your position.":
        "اذهب إلى موقع العميل، وانزل من السيارة، ثم أرسل موقعك.",
    "The office checks it on the map and approves it.": "يراجعه المكتب على الخريطة ويعتمده.",
};

const LANG_KEY = "ksw-water-lang";
let LANG = "en";

function t(text, vars) {
    let out = (LANG === "ar" && AR[text]) || text;
    if (vars) {
        out = out.replace(/\{(\w+)\}/g, (match, key) => (key in vars ? String(vars[key]) : match));
    }
    return out;
}

/** The saved choice wins; otherwise the driver's Odoo language. */
function pickLang() {
    let saved = null;
    try {
        saved = localStorage.getItem(LANG_KEY);
    } catch (error) {
        // Private mode or blocked storage: fall through to the user's language.
    }
    const userLang = state.reference && state.reference.user && state.reference.user.lang;
    LANG = saved || (userLang && userLang.startsWith("ar") ? "ar" : "en");
}

function setLang(lang) {
    LANG = lang;
    try {
        localStorage.setItem(LANG_KEY, lang);
    } catch (error) {
        // Not remembered, still switched for this session.
    }
    render();
}

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------
const state = {
    reference: null,
    refreshedAt: null,
    queue: [],
    // Client locations saved on the phone and not yet acknowledged.
    pins: [],
    // The client a pin is waiting on a fresh, accurate enough fix for.
    pinWaiting: null,
    recent: [],
    online: navigator.onLine,
    position: null,
    positionStatus: "idle",
    positionMessage: "",
    watchId: null,
    syncing: false,
    // today | pick | job | done | notes
    view: "today",
    form: null,
    // The dispatch the driver has open, on a branch in dispatch mode.
    dispatch: null,
    // A bottom sheet over the screen: {kind: 'range' | 'pin' | 'unable', ...}.
    // Replaces window.confirm, which an installed app shows as a bare system
    // box with the page's address for a title.
    sheet: null,
    // The delivery just made, for the Delivered screen; the send fills in
    // its note number and status.
    lastDone: null,
    banner: null,
    // Whether this phone can actually work with no signal. Checked and SHOWN,
    // never assumed: the failure mode that matters is a driver who thinks the
    // app is ready, drives to a site with no coverage and finds out there.
    ready: {
        secure: window.isSecureContext,
        swSupported: "serviceWorker" in navigator,
        swRegistered: false,
        swError: "",
        shellCached: false,
        dataCached: false,
    },
};

function offlineReady() {
    const r = state.ready;
    return r.secure && r.swRegistered && r.shellCached && r.dataCached;
}

function newForm() {
    return {
        partner: null,
        product: null,
        qty: 1,
        uom: "product",
        signedBy: "",
        signature: "",
        note: "",
        showAll: false,
        search: "",
        // Set when the driver chose "Deliver for supervisor check" on the
        // away-from-site sheet, so the slide does not ask twice.
        awayConfirmed: false,
    };
}

function uuid() {
    if (crypto.randomUUID) {
        return crypto.randomUUID();
    }
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
        const r = (Math.random() * 16) | 0;
        return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
    });
}

// ---------------------------------------------------------------------------
// Server
// ---------------------------------------------------------------------------
// One bar of signal reports "online" and then never answers. Give up after
// this long: whatever was being sent stays queued and goes later.
const CALL_TIMEOUT_MS = 30000;

async function callJson(route, params) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), CALL_TIMEOUT_MS);
    let response;
    try {
        response = await fetch(route, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ jsonrpc: "2.0", method: "call", params: params || {} }),
            signal: controller.signal,
        });
    } catch (error) {
        throw error.name === "AbortError" ? new Error("the connection is too weak") : error;
    } finally {
        clearTimeout(timer);
    }
    if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
    }
    const payload = await response.json();
    if (payload.error) {
        const data = payload.error.data || {};
        const error = new Error(data.message || payload.error.message || "Server error");
        error.name = data.name || "ServerError";
        throw error;
    }
    return payload.result;
}

async function refreshReference() {
    const reference = await callJson("/water/reference");
    await dbPut(STORE_REF, { id: "current", reference, at: new Date().toISOString() });
    state.reference = reference;
    state.refreshedAt = new Date().toISOString();
    state.ready.dataCached = Boolean(reference.clients && reference.clients.length);
}

async function loadRecent() {
    try {
        state.recent = await callJson("/water/recent", { limit: 40 });
    } catch (error) {
        // Not worth a banner: the recent list is a convenience and the queue
        // is the thing that matters.
    }
}

// ---------------------------------------------------------------------------
// The queue
// ---------------------------------------------------------------------------
async function enqueue(capture) {
    await dbPut(STORE_QUEUE, capture);
    state.queue = await dbAll(STORE_QUEUE);
}

/**
 * Send everything the server has not acknowledged.
 *
 * Every capture carries a uuid generated on the phone at the moment it was
 * saved, and the server is idempotent on it. That is the whole duplicate
 * story: a response lost on a flaky edge of coverage is indistinguishable from
 * a send that never arrived, so the phone resends — and the second attempt
 * finds the first capture instead of issuing a second note for one load.
 *
 * A capture leaves the phone only when the server says it owns it ('settled').
 * That includes a capture the server could not issue, because a record exists
 * there that a dispatcher can see and retry — keeping a copy here that nothing
 * will ever retry is how duplicates get made.
 *
 * A "Can't deliver" report (kind 'unable') travels in the same queue, so it
 * waits out a dead spot exactly like a delivery.
 */
async function flushQueue({ quiet = false, live = null } = {}) {
    if (state.syncing || !navigator.onLine) {
        return;
    }
    const pending = await dbAll(STORE_QUEUE);
    const pins = await dbAll(STORE_PINS);
    if (!pending.length && !pins.length) {
        state.queue = [];
        state.pins = [];
        return;
    }
    state.syncing = true;
    render();
    try {
        // Pins first: a note issued on the same visit is then checked against
        // the location the driver has just given.
        const pinMessage = pins.length ? await flushPins(pins) : null;
        if (!pending.length) {
            if (!quiet && pinMessage) {
                banner(pinMessage.kind, pinMessage.text);
            }
            return;
        }
        // `sent_at` is the phone's clock right now, so the server can tell a
        // capture that sat in the queue for six hours (normal, and the point)
        // from a phone whose clock is simply wrong (not normal, and worth
        // knowing before anyone reads `captured_at` as evidence).
        const sentAt = new Date().toISOString().slice(0, 19).replace("T", " ");
        const { results } = await callJson("/water/sync", {
            // `sent_live` only for the capture just saved, on the send made
            // at that moment: it was issued with signal, not from the queue.
            captures: pending.map((c) => ({
                ...c.payload, sent_at: sentAt, sent_live: c.uuid === live,
            })),
        });
        let sent = 0;
        let held = 0;
        let failed = 0;
        let returned = 0;
        for (const result of results) {
            if (result.settled) {
                await dbDel(STORE_QUEUE, result.uuid);
            }
            if (result.status === "returned") returned += 1;
            else if (result.settled) sent += 1;
            if (result.status === "held") held += 1;
            if (result.status === "failed" || result.status === "error") failed += 1;
            // The Delivered screen is showing this one: give it its number.
            if (state.lastDone && state.lastDone.uuid === result.uuid && result.settled) {
                state.lastDone.status = result.status === "issued" || result.status === "held"
                    ? result.status : "failed";
                state.lastDone.note = result.note || "";
                state.lastDone.message = result.status === "issued" ? "" : result.message || "";
            }
        }
        state.queue = await dbAll(STORE_QUEUE);
        const own = live && results.length === 1 && results[0].uuid === live ? results[0] : null;
        if (own && state.view === "done") {
            // The Delivered screen says it; a banner on top would say it twice.
        } else if (own && !pinMessage) {
            if (own.status === "issued") {
                banner("ok", t("Note {n} issued.", { n: own.note }));
            } else if (own.status === "held") {
                banner("warn", t("Note {n} saved, waiting for your supervisor. {m}", { n: own.note, m: own.message }));
            } else if (own.status !== "returned") {
                banner("warn", t("Saved, but the note could not be issued. The office has it. {m}", { m: own.message || "" }));
            }
        } else if (!quiet) {
            const parts = [];
            if (sent) parts.push(t("{n} sent.", { n: sent }));
            if (returned) parts.push(t("{n} returned to the office.", { n: returned }));
            if (held) parts.push(t("{n} waiting for a supervisor.", { n: held }));
            if (failed) parts.push(t("{n} could not be issued; the office has them.", { n: failed }));
            if (pinMessage) parts.push(pinMessage.text);
            banner(held || failed || (pinMessage && pinMessage.kind === "warn") ? "warn" : "ok", parts.join(" "));
        }
        await loadRecent();
    } catch (error) {
        if (error.name === "odoo.http.SessionExpiredException") {
            banner("warn", t("Your session has expired. Open the app with a connection and sign in. Nothing is lost."));
        } else if (!quiet) {
            banner("warn", t("Could not send yet: {e}. It stays on the phone.", { e: t(error.message) }));
        }
    } finally {
        state.syncing = false;
        render();
    }
}

/**
 * Send the client locations saved on the phone. Returns a line for the banner.
 *
 * A pin is dropped from the phone once the server has answered for it, even
 * when the answer is no: a rough fix or a client somebody else located first
 * will not change by sending it again.
 */
async function flushPins(pins) {
    const { results } = await callJson("/water/pin", {
        pins: pins.map((p) => p.payload),
    });
    const sent = [];
    const notes = [];
    for (const result of results) {
        const pin = pins.find((p) => p.uuid === result.uuid);
        if (result.status === "pending" && pin) {
            // Marked here before the pin leaves the phone, so the button does
            // not flash back while the reference is being refreshed.
            await markPending(pin.payload.partner_id);
            sent.push(result.name);
        } else if (result.message) {
            notes.push(result.message);
        }
        if (result.settled) {
            await dbDel(STORE_PINS, result.uuid);
        }
    }
    state.pins = await dbAll(STORE_PINS);
    await refreshReference().catch(() => {});
    const parts = [];
    if (sent.length) {
        parts.push(t("Location sent for {c}, waiting for the office to approve it.", { c: sent.join(", ") }));
    }
    parts.push(...notes);
    return parts.length
        ? { kind: notes.length ? "warn" : "ok", text: parts.join(" ") }
        : null;
}

// ---------------------------------------------------------------------------
// Position
// ---------------------------------------------------------------------------
/**
 * The satellites work with no signal; the network only makes the fix faster.
 * So this keeps watching rather than asking once: offline the first fix is
 * 30-90 seconds and arrives coarse before it arrives good, and a one-shot with
 * a short timeout would report "could not get your location" for a phone that
 * was thirty seconds from a perfect answer.
 *
 * Since 2.0 it keeps watching for as long as the app is on screen: "You are
 * at" names the nearest client, and a watch stopped at the last site would
 * name that one at the next. It stops when the app is hidden (battery) and
 * starts again when it comes back.
 */
function stopWatching() {
    if (state.watchId !== null && navigator.geolocation) {
        navigator.geolocation.clearWatch(state.watchId);
    }
    state.watchId = null;
}

function startWatching() {
    if (!window.isSecureContext || !navigator.geolocation) {
        state.positionStatus = "unavailable";
        state.positionMessage = t("Location needs a secure (https) connection.");
        // No fix can ever arrive here, so a "Send my location" waiting on one
        // would spin on "Getting an accurate fix" forever. Say why instead.
        if (state.pinWaiting) {
            state.pinWaiting = null;
            banner("warn", t("This page cannot read your location: it was opened over http. Open the app from its https address and try again."));
        }
        render();
        return;
    }
    stopWatching();
    if (!state.position) {
        state.positionStatus = "locating";
        state.positionMessage = t("Finding your location…");
        render();
    }

    const started = Date.now();
    state.watchId = navigator.geolocation.watchPosition(
        (position) => {
            const accuracy = position.coords.accuracy || 0;
            state.position = {
                lat: position.coords.latitude,
                lon: position.coords.longitude,
                accuracy,
                at: new Date().toISOString(),
            };
            state.positionStatus = "located";
            state.positionMessage = t("Location recorded (±{m} m)", { m: Math.round(accuracy) });
            if (state.pinWaiting && accuracy && accuracy <= pinMaxAccuracy()) {
                const client = state.pinWaiting;
                state.pinWaiting = null;
                savePin(client);
            }
            // A pin waits for a GOOD fix, but not for ever.
            if (state.pinWaiting && Date.now() - started > GPS_WINDOW_MS) {
                state.pinWaiting = null;
                banner("warn", t("The fix is still too rough (±{m} m). Step out of the cab, away from the tank, and try again.", { m: Math.round(accuracy) }));
            }
            // Not while he is typing a name or signing: a re-render would
            // take the keyboard away mid-word.
            if (!state.sheet && !isTyping()) {
                render();
            }
        },
        (error) => {
            if (state.position && error.code !== 1) {
                // A slow update while driving: the last fix still stands.
                return;
            }
            state.pinWaiting = null;
            if (error.code === 1) {
                state.positionStatus = "denied";
                state.positionMessage = t("Location permission refused. On iPhone check Settings ▸ Privacy & Security ▸ Location Services.");
            } else {
                state.positionStatus = "failed";
                state.positionMessage = t("No fix yet. Step out of the cab, away from the tank, and give it a minute.");
            }
            render();
        },
        { enableHighAccuracy: true, timeout: GPS_WINDOW_MS, maximumAge: 0 }
    );
}

function isTyping() {
    const active = document.activeElement;
    return Boolean(active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA"));
}

const EARTH_RADIUS_M = 6371000;
function distanceM(lat1, lon1, lat2, lon2) {
    const toRad = (d) => (d * Math.PI) / 180;
    const p1 = toRad(lat1);
    const p2 = toRad(lat2);
    const dp = toRad(lat2 - lat1);
    const dl = toRad(lon2 - lon1);
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * EARTH_RADIUS_M * Math.asin(Math.sqrt(a));
}

/**
 * The same radius rule the server applies, run here as well.
 *
 * Not a duplicate of the guard — the server's is still the one that decides.
 * This one exists because of WHEN it can run: the driver is standing at the
 * gate with the client's coordinates already in his pocket, so if he has the
 * wrong client selected he can fix it now. Told three hours later at the depot,
 * the same information is only good for an apology.
 *
 * Returns the distance in metres (null with no fix) when the delivery would be
 * held, or false when it is fine.
 */
function locationProblem(form) {
    const rules = state.reference && state.reference.rules;
    if (!rules || rules.location_rule !== "enforce" || !form.partner || form.partner.anywhere) {
        return false;
    }
    if (!isLocated(form.partner)) {
        return null;
    }
    if (!state.position) {
        return null;
    }
    const metres = distanceM(
        state.position.lat, state.position.lon, form.partner.lat, form.partner.lon
    );
    return metres > (rules.radius_m || 300) ? metres : false;
}

// ---------------------------------------------------------------------------
// Sending a client's location without a delivery note
// ---------------------------------------------------------------------------
function pinMaxAccuracy() {
    const rules = state.reference && state.reference.rules;
    return (rules && rules.pin_max_accuracy_m) || PIN_MAX_ACCURACY_DEFAULT_M;
}

/** Under enforce, the client's approved location is the gate: no note at
 * all without one, and then only within the radius. The server applies the
 * same rule; this one runs at the gate, where the driver can still act. */
function strictLocation() {
    const rules = state.reference && state.reference.rules;
    return Boolean(rules && rules.location_rule === "enforce");
}

// A branch cash customer stands for whoever walked in, so it has no site to
// be located at: it counts as located anywhere.
const isLocated = (client) => Boolean(client && (client.anywhere || client.lat || client.lon));

function awaitingApproval(client) {
    return Boolean(client) && !isLocated(client) && (
        client.location_pending
        || state.pins.some((p) => p.payload.partner_id === client.id)
    );
}

/** The button is for a client nobody has located and nobody has sent yet. It
 * goes the moment a pin is saved -- on the phone, before the server has even
 * heard of it -- and stays gone while the office reviews it. */
function needsPin(client) {
    return Boolean(client) && !isLocated(client) && !awaitingApproval(client);
}

// Over the credit limit (snapshot from the last sync): refused while online.
// A note issued from an older snapshot is held by the server, never lost.
const creditHold = (client) => Boolean(client && client.credit_hold);
const creditMessage = (client) => t("{c} is over the credit limit. Call the office.", { c: client.name });

function canDeliver(client) {
    return Boolean(client) && !creditHold(client) && (!strictLocation() || isLocated(client));
}

async function markPending(partnerId) {
    const reference = state.reference;
    const copies = reference ? [
        ...reference.clients.filter((c) => c.id === partnerId),
        ...(reference.dispatches || []).map((d) => d.client).filter((c) => c.id === partnerId),
    ] : [];
    if (!copies.length) {
        return;
    }
    copies.forEach((client) => { client.location_pending = true; });
    await dbPut(STORE_REF, { id: "current", reference: state.reference, at: state.refreshedAt });
}

async function checkApproval() {
    if (!navigator.onLine) {
        return banner("warn", t("You need a connection to check."));
    }
    try {
        await refreshReference();
    } catch (error) {
        return banner("warn", t("Could not check: {e}", { e: t(error.message) }));
    }
    const id = state.form.partner && state.form.partner.id;
    const fresh = state.reference.clients.find((c) => c.id === id)
        || (state.reference.dispatches || []).map((d) => d.client).find((c) => c.id === id);
    if (fresh) {
        state.form.partner = fresh;
    }
    banner(isLocated(fresh) ? "ok" : "warn", isLocated(fresh)
        ? (surveyMode() ? t("Location approved.") : t("Location approved. You can deliver."))
        : t("Not approved yet."));
}

/**
 * Always from a FRESH fix, never the one already on screen: that may have been
 * taken at the depot when the app opened, and pinning a client to the depot
 * would hold every later note at the real site for a dispatcher. The sheet
 * asks first; its Send starts the watch.
 */
function requestPin() {
    const client = state.form.partner;
    if (!needsPin(client)) {
        return;
    }
    state.sheet = { kind: "pin", client };
    render();
}

async function savePin(client) {
    const position = state.position;
    const pin = {
        uuid: uuid(),
        clientName: client.name,
        payload: {
            uuid: null,
            partner_id: client.id,
            latitude: position.lat,
            longitude: position.lon,
            accuracy: position.accuracy,
            captured_at: new Date().toISOString().slice(0, 19).replace("T", " "),
            app_version: APP_VERSION,
        },
    };
    pin.payload.uuid = pin.uuid;
    await dbPut(STORE_PINS, pin);
    state.pins = await dbAll(STORE_PINS);
    if (surveyMode()) {
        state.view = "today";
    }
    banner("ok", navigator.onLine
        ? t("Location of {c} saved. Sending to the office for approval…", { c: client.name })
        : t("Location of {c} saved on the phone. It goes to the office when you have signal.", { c: client.name }));
    flushQueue({ quiet: false });
}

// ---------------------------------------------------------------------------
// Delivering
// ---------------------------------------------------------------------------
/**
 * The one way a delivery is saved, free or dispatched: the slide calls this.
 *
 * Away from the site (or with no fix) is not a refusal: the note is saved and
 * held for the supervisor, online or not. Asked here first, on a sheet,
 * because the driver is at the gate -- if he picked the wrong client, now is
 * when it is free to fix. A client with NO approved location never gets this
 * far (the slide is off): that still needs a pin first.
 */
async function deliverNow() {
    const form = state.form;
    const reference = state.reference;
    const dispatch = state.dispatch;
    const blocked = jobBlocked();
    if (blocked) {
        return banner("warn", blocked);
    }
    if (reference.rules.signature_required && !form.signature) {
        return banner("warn", t("The client has to sign first."));
    }
    if (reference.rules.signature_required && !form.signedBy.trim()) {
        return banner("warn", t("Write the name of the person who signed."));
    }
    const problem = locationProblem(form);
    if (problem !== false && !form.awayConfirmed) {
        state.sheet = { kind: "range", metres: problem };
        return render();
    }
    // A dispatched job may be delivered short (the tank took less), never
    // over: the server checks the same and tells the dispatcher.
    const qty = dispatch ? Math.min(form.qty, dispatch.qty) : form.qty;
    const capture = {
        uuid: uuid(),
        savedAt: new Date().toISOString(),
        clientName: dispatch ? `${dispatch.name} · ${dispatch.client.name}` : form.partner.name,
        productUom: form.product.uom,
        payload: {
            uuid: null, // filled below — one uuid, in both places
            // The server takes the client and product from the dispatch
            // itself; these copies only matter if it has vanished.
            dispatch_id: dispatch ? dispatch.id : false,
            partner_id: form.partner.id,
            product_id: form.product.id,
            entered_qty: qty,
            entered_uom: dispatch ? dispatch.uom : form.uom,
            vehicle_id: (dispatch && dispatch.vehicle_id) || (reference.vehicle ? reference.vehicle.id : false),
            signature: form.signature || false,
            signed_by: form.signedBy.trim() || false,
            signature_origin: "on_site",
            note: (dispatch ? dispatch.note : form.note.trim()) || false,
            off_route: dispatch ? false : !form.partner.usual,
            gps_latitude: state.position ? state.position.lat : 0,
            gps_longitude: state.position ? state.position.lon : 0,
            gps_accuracy: state.position ? state.position.accuracy : 0,
            // The phone's own clock. The server records its own arrival time
            // separately and keeps the gap, because offline capture moves this
            // one under the driver's control.
            captured_at: new Date().toISOString().slice(0, 19).replace("T", " "),
            cached_price: form.product.price,
            app_version: APP_VERSION,
        },
    };
    capture.payload.uuid = capture.uuid;
    if (!dispatch) {
        delete capture.payload.dispatch_id;
    }

    await enqueue(capture);
    if (dispatch) {
        await dropDispatch(dispatch);
    }
    state.lastDone = {
        uuid: capture.uuid,
        client: form.partner.name,
        what: qtyText(qty, capture.payload.entered_uom, form.product.uom),
        status: "queued",
        note: "",
        message: problem !== false ? t("Your supervisor will check this delivery.") : "",
    };
    state.dispatch = null;
    state.form = newForm();
    state.view = "done";
    window.scrollTo(0, 0);
    render();
    flushQueue({ quiet: true, live: capture.uuid });
}

/** Off the list at once, and in the stored copy too, so a reopened app with
 * no signal cannot offer the same job twice. */
async function dropDispatch(dispatch) {
    const reference = state.reference;
    reference.dispatches = (reference.dispatches || []).filter((d) => d.id !== dispatch.id);
    await dbPut(STORE_REF, { id: "current", reference, at: state.refreshedAt });
}

/**
 * "Can't deliver": the job goes back to the dispatcher with the reason.
 * Queued like a delivery, so a closed site with no signal is still reported
 * the moment the truck reaches coverage.
 */
async function reportUnable(reason, note) {
    const dispatch = state.dispatch;
    if (!dispatch || !reason) {
        return;
    }
    const capture = {
        uuid: uuid(),
        savedAt: new Date().toISOString(),
        clientName: `${dispatch.name} · ${dispatch.client.name}`,
        payload: {
            kind: "unable",
            uuid: null,
            dispatch_id: dispatch.id,
            reason,
            note: (note || "").trim(),
            captured_at: new Date().toISOString().slice(0, 19).replace("T", " "),
            app_version: APP_VERSION,
        },
    };
    capture.payload.uuid = capture.uuid;
    await enqueue(capture);
    await dropDispatch(dispatch);
    const label = {
        closed: t("Site closed"), no_access: t("No access to the tank"),
        refused: t("Client refused the water"), full: t("Tank already full"),
    }[reason] || t("Other");
    state.dispatch = null;
    state.form = newForm();
    state.view = "today";
    banner("warn", navigator.onLine
        ? t("Sent to the office: {r}.", { r: label })
        : t("Saved on the phone: {r}. It goes to the office when you have signal.", { r: label }));
    flushQueue({ quiet: true });
}

// ---------------------------------------------------------------------------
// Dispatches — a branch where the dispatcher starts the delivery
// ---------------------------------------------------------------------------
/**
 * On such a branch the driver does not choose the client or the product: the
 * dispatcher did. He opens the job at the client and slides to deliver.
 * Everything after that is the ordinary queue, so the location rule, the
 * offline send and the supervisor's hold are the same.
 */
function dispatchMode() {
    const rules = state.reference && state.reference.rules;
    return Boolean(rules && rules.issue_mode === "dispatch");
}

/** Open dispatches, minus the ones already saved on this phone. */
function openDispatches() {
    const queued = new Set(state.queue.map((c) => c.payload.dispatch_id).filter(Boolean));
    return ((state.reference && state.reference.dispatches) || [])
        .filter((d) => !queued.has(d.id));
}

function openDispatch(dispatch) {
    // The client list may hold a fresher location status than the dispatch.
    const known = state.reference.clients.find((c) => c.id === dispatch.client.id);
    state.dispatch = dispatch;
    state.form = newForm();
    state.form.partner = known ? { ...known, phone: known.phone || dispatch.client.phone } : dispatch.client;
    state.form.product = dispatch.product;
    state.form.qty = dispatch.qty;
    state.form.uom = dispatch.uom;
    state.form.signedBy = dispatch.client.name;
}

async function refreshDispatches() {
    if (!navigator.onLine) {
        return banner("warn", t("You need a connection to check for new jobs."));
    }
    try {
        await refreshReference();
        banner("ok", t("{n} jobs waiting.", { n: openDispatches().length }));
    } catch (error) {
        banner("warn", t("Could not check: {e}", { e: t(error.message) }));
    }
}

// ---------------------------------------------------------------------------
// Can this phone actually work offline?
// ---------------------------------------------------------------------------
/**
 * Registering the worker is the ONE thing that makes offline possible, so its
 * failure is reported rather than swallowed.
 *
 * Two ways it fails that look identical to a driver and are completely
 * different to fix:
 *
 *  - The page is on a plain-http address. `navigator.serviceWorker` is not
 *    merely blocked, it does not exist, so there is no error to catch — the
 *    code just quietly skips. This is what an ordinary LAN address like
 *    http://192.168.1.207:8070 does.
 *  - The page is on https but the certificate is not trusted on THIS device.
 *    `isSecureContext` is true (the origin is https) and geolocation works
 *    after tapping through the warning — but the browser still refuses to
 *    register a worker on an origin with a certificate error. Clicking through
 *    the interstitial does not lift it.
 */
async function registerWorker() {
    const r = state.ready;
    r.secure = window.isSecureContext;
    r.swSupported = "serviceWorker" in navigator;
    if (!r.secure || !r.swSupported) {
        return;
    }
    try {
        await navigator.serviceWorker.register("/water/sw.js", { scope: "/water/" });
        // `.ready` never resolves if the worker fails to activate, so it is
        // raced rather than awaited: boot must not hang behind it. Not being
        // ready yet is a legitimate state the readiness panel can report --
        // silently never finishing booting is not.
        await Promise.race([
            navigator.serviceWorker.ready,
            new Promise((resolve) => setTimeout(resolve, 8000)),
        ]);
        r.swRegistered = Boolean(navigator.serviceWorker.controller)
            || Boolean(await navigator.serviceWorker.getRegistration("/water/"));
        r.swError = "";
    } catch (error) {
        r.swRegistered = false;
        r.swError = error.message || String(error);
    }
}

/**
 * Asks the caches and the database what is actually there, rather than
 * trusting that an earlier step succeeded. The shell precache adds each file
 * individually and tolerates a failure, so "the worker registered" does not by
 * itself mean "the app will start with the radio off".
 */
async function checkReadiness() {
    const r = state.ready;
    try {
        const names = await caches.keys();
        const shell = names.find((n) => n.startsWith("ksw-water-shell-"));
        if (shell) {
            const cache = await caches.open(shell);
            r.shellCached = Boolean(await cache.match("/water/"));
        } else {
            r.shellCached = false;
        }
    } catch (error) {
        r.shellCached = false;
    }
    r.dataCached = Boolean(state.reference && state.reference.clients.length);
    render();
}

function readinessMessage() {
    const r = state.ready;
    if (!r.secure) {
        // Built from the address the driver is actually on, not a hardcoded
        // hostname: the dev box publishes an mDNS name that Android Chrome
        // often cannot resolve, so whatever he typed to get here is the thing
        // that works for him. Only the scheme and the port are wrong.
        return {
            kind: "bad",
            title: t("This address cannot work offline."),
            detail: t("Offline storage needs a secure (https) address. Open {u} instead, then add THAT to your home screen.",
                { u: `https://${location.hostname}:8443/water/` }),
        };
    }
    if (!r.swSupported) {
        return {
            kind: "bad",
            title: t("This browser cannot work offline."),
            detail: t("Use Chrome on Android or Safari on iPhone."),
        };
    }
    if (!r.swRegistered) {
        return {
            kind: "bad",
            title: t("Offline storage was refused by the browser."),
            detail: t("This usually means the site certificate is not trusted on this phone. Install and trust the KSW Dev Root CA, then reopen the app.")
                + (r.swError ? ` (${r.swError})` : ""),
        };
    }
    if (!r.shellCached) {
        return {
            kind: "warn",
            title: t("Still preparing for offline."),
            detail: t("Stay on a connection for a few more seconds, then reopen the app."),
        };
    }
    if (!r.dataCached) {
        return {
            kind: "warn",
            title: t("Your client list has not loaded."),
            detail: t("Tap Prepare for offline while you still have a connection."),
        };
    }
    return {
        kind: "good",
        title: t("Ready to work offline."),
        detail: t("{n} clients stored on this phone.", { n: state.reference.clients.length }),
    };
}

async function prepareForOffline() {
    if (!navigator.onLine) {
        return banner("warn", t("You need a connection to prepare for offline."));
    }
    banner("ok", t("Preparing…"));
    await registerWorker();
    try {
        await refreshReference();
    } catch (error) {
        banner("warn", t("Could not load your clients: {e}", { e: t(error.message) }));
    }
    await checkReadiness();
    banner(offlineReady() ? "ok" : "warn", readinessMessage().title);
}

// ---------------------------------------------------------------------------
// Rendering (driver app 2.0, Dec 2026)
// ---------------------------------------------------------------------------
// One job at a time, one big action per screen, every number labelled, Arabic
// and English in the app itself. Patterns: Salesforce Field Service (today's
// jobs, a job opens on its place and contact, one guided completion),
// Onfleet (slide to complete, the driver's own map app), Track-POD (actual
// quantity and a reason when a delivery fails), and the rider apps drivers
// already use (one huge button per step, the next stop on top).
let bannerTimer = null;

function banner(kind, message) {
    state.banner = { kind, message };
    render();
    clearTimeout(bannerTimer);
    bannerTimer = setTimeout(() => {
        state.banner = null;
        render();
    }, 6000);
}

const esc = (value) =>
    String(value == null ? "" : value).replace(/[&<>"']/g, (c) =>
        ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );

const num = (value) => {
    const n = Math.round((Number(value) || 0) * 100) / 100;
    return String(n);
};

function initials(name) {
    return (name || "").trim().split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
}

/** "2 trips", "1 trip", "32 m³" */
function qtyText(qty, uom, productUom) {
    if (uom === "trip") {
        return Number(qty) === 1 ? t("1 trip") : t("{n} trips", { n: num(qty) });
    }
    return `${num(qty)} ${productUom || "m³"}`;
}

function distanceTo(client) {
    if (!state.position || !client || !(client.lat || client.lon)) {
        return null;
    }
    return distanceM(state.position.lat, state.position.lon, client.lat, client.lon);
}

function distanceText(metres) {
    if (metres === null || metres === undefined) {
        return "";
    }
    return metres < 1000 ? t("{m} m", { m: Math.round(metres) }) : t("{km} km", { km: (metres / 1000).toFixed(1) });
}

function radius() {
    const rules = state.reference && state.reference.rules;
    return (rules && rules.radius_m) || 300;
}

/** Clients with a location, nearest first, when the phone has a position. */
function nearbyClients(limit = 5) {
    if (!state.position || !state.reference) {
        return [];
    }
    return state.reference.clients
        .filter((c) => c.usual && (c.lat || c.lon))
        .map((c) => ({ client: c, metres: distanceTo(c) }))
        .sort((a, b) => a.metres - b.metres)
        .slice(0, limit);
}

/** The client the driver is standing at: the nearest one inside the radius. */
function clientHere() {
    const [nearest] = nearbyClients(1);
    return nearest && nearest.metres <= radius() ? nearest : null;
}

function visibleClients() {
    const reference = state.reference;
    if (!reference) {
        return [];
    }
    const form = state.form;
    const needle = form.search.trim().toLowerCase();
    return reference.clients
        .filter((c) => (form.showAll || c.usual) && (!needle || c.name.toLowerCase().includes(needle)))
        .slice(0, 80);
}

// The server sends UTC without a zone; the phone's own stamps carry a Z.
function asDate(value) {
    if (!value) return null;
    const text = String(value).replace(" ", "T");
    return new Date(/[zZ]$|[+-]\d\d:\d\d$/.test(text) ? text : `${text}Z`);
}
const pad = (n) => String(n).padStart(2, "0");
const dayKey = (d) => (d ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` : "");
const hhmm = (d) => (d ? `${pad(d.getHours())}:${pad(d.getMinutes())}` : "");
const today = () => dayKey(new Date());
const isToday = (value) => dayKey(asDate(value)) === today();

/** Today's deliveries: what is still on the phone, then what the server issued today. */
function todayRows() {
    const waiting = state.queue.filter((c) => c.payload.kind !== "unable").map((c) => ({
        key: c.uuid,
        client: c.clientName,
        what: qtyText(c.payload.entered_qty, c.payload.entered_uom, c.productUom),
        tail: t("sends with signal"),
        time: hhmm(asDate(c.savedAt)),
        tone: "wait",
    }));
    const sent = state.recent.filter((n) => isToday(n.date)).map((n) => ({
        key: n.name,
        client: n.client,
        what: `${qtyText(n.entered_qty || n.qty, n.entered_uom, n.uom)} · ${n.name}`,
        tail: n.held ? t("Waiting for supervisor") : "",
        time: hhmm(asDate(n.date)),
        tone: n.held ? "held" : "ok",
    }));
    return [...waiting, ...sent];
}

function todayTotals() {
    let trips = 0;
    let m3 = 0;
    const capacity = state.reference && state.reference.vehicle ? state.reference.vehicle.capacity_m3 : 0;
    for (const c of state.queue) {
        if (c.payload.kind === "unable") continue;
        if (c.payload.entered_uom === "trip") {
            trips += Number(c.payload.entered_qty) || 0;
            m3 += (Number(c.payload.entered_qty) || 0) * capacity;
        } else {
            m3 += Number(c.payload.entered_qty) || 0;
        }
    }
    for (const n of state.recent) {
        if (!isToday(n.date)) continue;
        if (n.entered_uom === "trip") trips += Number(n.entered_qty) || 0;
        m3 += Number(n.qty) || 0;
    }
    return { trips, m3 };
}

function totalsText() {
    const { trips, m3 } = todayTotals();
    const parts = [];
    if (trips) parts.push(qtyText(trips, "trip"));
    if (m3) parts.push(t("{n} m³", { n: num(m3) }));
    return parts.join(" · ");
}

function mapsUrl(client) {
    return `https://www.google.com/maps/dir/?api=1&destination=${client.lat},${client.lon}`;
}

// ---- shell ----------------------------------------------------------------

function render() {
    const root = document.getElementById("ksw-app");
    document.documentElement.lang = LANG;
    document.documentElement.dir = LANG === "ar" ? "rtl" : "ltr";
    if (!state.reference) {
        root.innerHTML = `
            <div class="ksw-boot">
                <div class="ksw-boot-icon">&#128167;</div>
                <h1>${esc(t("Water Delivery"))}</h1>
                <p>${esc(state.online
                    ? t("Loading your clients…")
                    : t("This phone has never loaded its client list. Open the app once with a connection."))}</p>
                <div class="ksw-ready ksw-ready-${esc(readinessMessage().kind)}">
                    <strong>${esc(readinessMessage().title)}</strong>
                    <div>${esc(readinessMessage().detail)}</div>
                </div>
            </div>`;
        return;
    }
    const view = state.view;
    const action = view === "job" && !surveyMode() ? renderSlide() : "";
    const body = {
        today: () => (surveyMode() ? renderSurvey() : dispatchMode() ? renderJobs() : renderToday()),
        pick: renderPick,
        job: surveyMode() ? renderSurveyClient : renderJob,
        done: renderDone,
        notes: renderNotes,
    }[view] || renderToday;
    const showTabs = view === "today" || view === "notes";
    root.innerHTML = `
        ${view === "done" ? "" : renderTop()}
        ${state.banner ? `<div class="ksw-banner ksw-${esc(state.banner.kind)}" role="status">${esc(state.banner.message)}</div>` : ""}
        <main class="ksw-main ${action ? "ksw-has-action" : ""} ${showTabs ? "" : "ksw-no-tabs"}">${body()}</main>
        ${action}
        ${showTabs ? renderTabs() : ""}
        ${renderSheet()}`;
    document.body.classList.toggle("ksw-tabs-off", !showTabs);
    wire();
}

function renderTop() {
    const reference = state.reference;
    const vehicle = reference.vehicle;
    const back = state.view === "pick" || state.view === "job";
    return `
        <header class="ksw-top">
            ${back ? `<button class="ksw-back" id="ksw-back">${LANG === "ar" ? "&#8250;" : "&#8249;"} ${esc(surveyMode() ? t("Clients") : dispatchMode() ? t("My jobs") : t("Today"))}</button>` : `
            <div class="ksw-who">
                <span class="ksw-avatar">${esc(initials(reference.driver.name))}</span>
                <div class="ksw-who-text">
                    <div class="ksw-driver" dir="auto">${esc(reference.driver.name)}</div>
                    <div class="ksw-sub">${surveyMode() ? esc(t("Client locations")) : vehicle
                        ? `${esc(t("Tanker"))} <b dir="auto">${esc(vehicle.name)}</b>`
                        : `<span class="ksw-text-warn">${esc(t("No tanker"))}</span>`}</div>
                </div>
            </div>`}
            <button class="ksw-lang" id="ksw-lang" aria-label="${esc(t("Language"))}">${LANG === "ar" ? "EN" : "ع"}</button>
        </header>
        ${back ? "" : renderStatus()}
        ${back ? "" : renderReadiness()}`;
}

/** One quiet line: signal, what is waiting to send, GPS. */
function renderStatus() {
    const waiting = state.queue.length + state.pins.length;
    let kind = "ok";
    let text = t("Online · everything sent");
    if (!state.online) {
        kind = "off";
        text = waiting ? t("Offline · {n} waiting to send", { n: waiting }) : t("Offline · saves on the phone");
    } else if (state.syncing) {
        kind = "wait";
        text = t("Sending…");
    } else if (waiting) {
        kind = "wait";
        text = t("{n} waiting to send", { n: waiting });
    }
    const gps = state.positionStatus === "located" && state.position
        ? t("GPS ±{m} m", { m: Math.round(state.position.accuracy) })
        : state.positionStatus === "locating" ? t("Finding GPS…") : t("No GPS");
    return `
        <button class="ksw-status ksw-status-${kind}" data-view="notes">
            <span class="ksw-dot"></span>
            <span class="ksw-status-text">${esc(text)}</span>
            <span class="ksw-status-gps">${esc(gps)}</span>
        </button>`;
}

/** Only when the phone is NOT ready to work offline: one card, one fix. */
function renderReadiness() {
    const message = readinessMessage();
    if (message.kind === "good") {
        return "";
    }
    return `<div class="ksw-ready ksw-ready-${esc(message.kind)}">
        <strong>${esc(message.title)}</strong>
        <div>${esc(message.detail)}</div>
        <button id="ksw-prepare" class="ksw-secondary">${esc(t("Prepare for offline"))}</button>
    </div>`;
}

/** On Notes, always: the depot is where he checks the phone will work at
 * the next site, so "ready" is said out loud there too. */
function renderReadyLine() {
    const message = readinessMessage();
    return `<div class="ksw-ready ksw-ready-${esc(message.kind)} ksw-ready-notes">
        <strong>${esc(message.title)}</strong>
        <div>${esc(message.detail)}</div>
        ${message.kind === "good" ? "" : `<button id="ksw-prepare" class="ksw-secondary">${esc(t("Prepare for offline"))}</button>`}
    </div>`;
}

function renderBlocker() {
    const reference = state.reference;
    if (reference.vehicle) {
        return "";
    }
    return `<div class="ksw-blocker"><b>${esc(t("You cannot deliver yet."))}</b>
        <span>${esc(reference.vehicle_problem || t("No tanker is assigned to you. Ask your supervisor."))}</span></div>`;
}

function renderTabs() {
    const waiting = state.queue.length + state.pins.length;
    return `
        <nav class="ksw-tabs">
            <button data-view="today" class="${state.view === "today" ? "active" : ""}">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/></svg>
                <span>${esc(surveyMode() ? t("Clients") : dispatchMode() ? t("My jobs") : t("Today"))}${dispatchMode() && openDispatches().length ? `<b class="ksw-count">${openDispatches().length}</b>` : ""}</span>
            </button>
            <button data-view="notes" class="${state.view === "notes" ? "active" : ""}">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6M8 13h8M8 17h5"/></svg>
                <span>${esc(t("Notes"))}${waiting ? `<b class="ksw-count">${waiting}</b>` : ""}</span>
            </button>
        </nav>`;
}

// ---- today ------------------------------------------------------------------

function renderTodayList() {
    const rows = todayRows();
    return `
        <div class="ksw-section-head">
            <span>${esc(t("Today"))}</span>
            <b>${esc(totalsText())}</b>
        </div>
        <ul class="ksw-group">
            ${rows.map((r) => `
                <li class="ksw-row">
                    <span class="ksw-mark ksw-mark-${r.tone}">${r.tone === "ok" ? "&#10003;" : r.tone === "held" ? "!" : "&#8673;"}</span>
                    <span class="ksw-row-text">
                        <span class="ksw-row-title" dir="auto">${esc(r.client)}</span>
                        <span class="ksw-row-sub">${esc(r.what)}${r.tail ? ` · ${esc(r.tail)}` : ""}</span>
                    </span>
                    <span class="ksw-row-time">${esc(r.time)}</span>
                </li>`).join("")}
            ${rows.length ? "" : `<li class="ksw-empty">${esc(t("Nothing delivered yet today."))}</li>`}
        </ul>`;
}

function renderToday() {
    const here = clientHere();
    const product = here && here.client.products.length === 1 ? here.client.products[0].name : "";
    const hero = here ? `
        <section class="ksw-hero">
            <span class="ksw-hero-label">${esc(t("You are at"))}</span>
            <span class="ksw-hero-title" dir="auto">${esc(here.client.name)}</span>
            <span class="ksw-hero-sub">${esc(t("{d} from the client's pin", { d: distanceText(here.metres) }))}${product ? ` · <span dir="auto">${esc(product)}</span>` : ""}</span>
            <button class="ksw-hero-btn" data-start="${here.client.id}">${esc(t("Deliver here"))}</button>
            <button class="ksw-hero-link" id="ksw-choose">${esc(t("Not this client? Choose another"))}</button>
        </section>` : `
        <section class="ksw-hero ksw-hero-plain">
            <span class="ksw-hero-title">${esc(t("New delivery"))}</span>
            <span class="ksw-hero-sub">${esc(state.positionStatus === "located"
                ? t("No client of yours within {d}.", { d: distanceText(radius()) })
                : state.positionMessage || t("Finding your location…"))}</span>
            <button class="ksw-hero-btn" id="ksw-choose">${esc(t("Choose the client"))}</button>
        </section>`;
    return `${renderBlocker()}${hero}${renderTodayList()}`;
}

function dispatchFacts(d) {
    const metres = distanceTo(d.client);
    return [qtyText(d.qty, d.uom, d.product.uom), metres !== null ? t("{d} away", { d: distanceText(metres) }) : ""]
        .filter(Boolean).join(" · ");
}

/** Navigate and Call, only the ones that work: a walk-in cash job has no
 * site, and a dead button at a gate is worse than none. */
function renderNextActs(job) {
    const client = job.client;
    const acts = [];
    if (!client.anywhere && (client.lat || client.lon)) {
        acts.push(`<a class="ksw-soft-btn" href="${esc(mapsUrl(client))}" target="_blank" rel="noopener">${esc(t("Navigate"))}</a>`);
    }
    if (client.phone) {
        acts.push(`<a class="ksw-soft-btn" href="tel:${esc(client.phone)}">${esc(t("Call"))}</a>`);
    }
    return acts.length ? `<div class="ksw-next-acts ksw-acts-${acts.length}">${acts.join("")}</div>` : "";
}

function renderJobs() {
    const jobs = openDispatches();
    const [next, ...later] = jobs;
    const nextCard = next ? `
        <section class="ksw-next">
            <div class="ksw-next-head"><span>${esc(t("Next job"))}</span><span>${esc(next.name)}</span></div>
            <span class="ksw-next-title" dir="auto">${esc(next.client.name)}</span>
            <span class="ksw-next-sub" dir="auto">${esc(dispatchFacts(next))} · ${esc(next.product.name)}</span>
            ${next.note ? `<span class="ksw-next-note" dir="auto">${esc(next.note)}</span>` : ""}
            ${renderNextActs(next)}
            <button class="ksw-hero-btn ksw-hero-btn-solid" data-dispatch="${next.id}">${esc(t("Open job"))}</button>
        </section>` : `
        <section class="ksw-hero ksw-hero-plain">
            <span class="ksw-hero-title">${esc(t("No jobs right now"))}</span>
            <span class="ksw-hero-sub">${esc(t("The office adds your jobs here."))}</span>
            <button class="ksw-hero-btn" id="ksw-refresh-dispatches" ${state.online ? "" : "disabled"}>${esc(t("Check for new jobs"))}</button>
        </section>`;
    return `
        ${renderBlocker()}
        ${nextCard}
        ${later.length ? `
            <div class="ksw-section-head"><span>${esc(t("After that"))}</span></div>
            <ul class="ksw-group">
                ${later.map((d, i) => `
                    <li><button class="ksw-row ksw-row-btn" data-dispatch="${d.id}">
                        <span class="ksw-mark ksw-mark-num">${i + 2}</span>
                        <span class="ksw-row-text">
                            <span class="ksw-row-title" dir="auto">${esc(d.client.name)}</span>
                            <span class="ksw-row-sub">${esc(dispatchFacts(d))}</span>
                        </span>
                        <span class="ksw-chevron">&#8250;</span>
                    </button></li>`).join("")}
            </ul>` : ""}
        ${next ? `<button class="ksw-link ksw-center" id="ksw-refresh-dispatches" ${state.online ? "" : "disabled"}>${esc(t("Check for new jobs"))}</button>` : ""}
        ${renderTodayList()}`;
}

// ---- choosing a client ----------------------------------------------------------

function clientRow(client, metres) {
    const warn = creditHold(client) ? t("Credit hold")
        : strictLocation() && !isLocated(client) ? (awaitingApproval(client) ? t("Location pending") : t("No location yet"))
        : !client.usual ? t("Off route") : "";
    const products = client.products.map((p) => p.name).slice(0, 2).join(", ");
    return `
        <li><button class="ksw-row ksw-row-btn" data-client="${client.id}">
            ${metres !== undefined ? `<span class="ksw-dist ${metres <= radius() ? "ksw-dist-near" : ""}">${esc(distanceText(metres))}</span>` : ""}
            <span class="ksw-row-text">
                <span class="ksw-row-title" dir="auto">${esc(client.name)}</span>
                <span class="ksw-row-sub" dir="auto">${esc(products)}${warn ? ` · <b class="ksw-text-warn">${esc(warn)}</b>` : ""}</span>
            </span>
            <span class="ksw-chevron">&#8250;</span>
        </button></li>`;
}

function renderPick() {
    const form = state.form;
    const searching = form.search.trim();
    const near = searching ? [] : nearbyClients(5);
    const nearIds = new Set(near.map((n) => n.client.id));
    const rest = visibleClients().filter((c) => searching || !nearIds.has(c.id));
    return `
        <h1 class="ksw-h1">${esc(t("Who is this for?"))}</h1>
        <div class="ksw-search-wrap">
            <span class="ksw-search-icon">&#128269;</span>
            <input id="ksw-search" class="ksw-input ksw-search" placeholder="${esc(t("Search client name"))}" dir="auto"
                   value="${esc(form.search)}" autocomplete="off" type="search"/>
        </div>
        ${near.length ? `
            <div class="ksw-section-head"><span>${esc(t("Nearest to you"))}</span></div>
            <ul class="ksw-group">${near.map((n) => clientRow(n.client, n.metres)).join("")}</ul>` : ""}
        <div class="ksw-section-head"><span>${esc(searching ? t("Results") : form.showAll ? t("All priced clients") : t("My clients"))}</span></div>
        <ul class="ksw-group">
            ${rest.map((c) => clientRow(c)).join("")}
            ${rest.length ? "" : `<li class="ksw-empty">${esc(t("No client matches “{q}”.", { q: form.search }))}</li>`}
        </ul>
        <button class="ksw-link ksw-center" id="ksw-show-all">${esc(form.showAll
            ? t("Show only my clients") : t("Client not listed? Show all priced clients"))}</button>`;
}

// ---- one job ----------------------------------------------------------------------

function siteStep() {
    const client = state.form.partner;
    if (client.anywhere) {
        return { done: true, title: t("Walk-in sale"), sub: t("No site to check.") };
    }
    if (!isLocated(client)) {
        return { done: false, warn: true, title: t("No location on file"), sub: awaitingApproval(client)
            ? t("Sent. The office approves it on the map.") : t("Send it from the client's site, outside the cab.") };
    }
    const metres = distanceTo(client);
    if (metres === null) {
        return { done: false, title: t("Checking where you are…"), sub: state.positionMessage || "" };
    }
    if (metres <= radius()) {
        return { done: true, title: t("At the site"), sub: t("{d} from the client's pin · GPS ±{a} m",
            { d: distanceText(metres), a: Math.round(state.position.accuracy) }) };
    }
    return { done: false, warn: true, title: t("{d} from the site", { d: distanceText(metres) }),
        sub: t("Your supervisor will check this delivery.") };
}

function renderJob() {
    const form = state.form;
    const client = form.partner;
    const dispatch = state.dispatch;
    const rules = state.reference.rules;
    const site = siteStep();
    const products = dispatch ? [dispatch.product] : client.products;
    const product = form.product;
    const capacity = state.reference.vehicle ? state.reference.vehicle.capacity_m3 : 0;
    const canTrips = !dispatch && capacity > 0 && product && product.uom === "m³";
    const step = (n, done) => `<span class="ksw-step-no ${done ? "ksw-step-done" : ""}">${done ? "&#10003;" : n}</span>`;
    return `
        <div class="ksw-job-head">
            ${dispatch ? `<span class="ksw-sub">${esc(dispatch.name)}</span>` : ""}
            <h1 class="ksw-h1" dir="auto">${esc(client.name)}</h1>
            ${dispatch && dispatch.note ? `<span class="ksw-job-note" dir="auto">${esc(dispatch.note)}</span>` : ""}
        </div>
        ${renderBlocker()}
        ${creditHold(client) ? `<div class="ksw-blocker"><b>${esc(creditMessage(client))}</b></div>` : ""}
        <section class="ksw-steps">
            <div class="ksw-step ${site.warn ? "ksw-step-warn" : ""}">
                ${step(1, site.done)}
                <span class="ksw-row-text"><span class="ksw-row-title">${esc(site.title)}</span><span class="ksw-row-sub">${esc(site.sub)}</span></span>
                ${!site.done && state.positionStatus !== "locating" && isLocated(client)
                    ? `<button class="ksw-link" id="ksw-locate">${esc(t("Retry"))}</button>` : ""}
            </div>
            ${renderPinBox()}
            ${products.length > 1 ? `
            <div class="ksw-step">
                ${step(2, Boolean(product))}
                <span class="ksw-row-text"><span class="ksw-row-title">${esc(t("Product"))}</span>
                    <select id="ksw-product" class="ksw-input" dir="auto">
                        <option value="">${esc(t("Choose…"))}</option>
                        ${products.map((p) => `<option value="${p.id}" ${product && product.id === p.id ? "selected" : ""}>${esc(p.name)}</option>`).join("")}
                    </select></span>
            </div>` : ""}
            ${dispatch && dispatch.cash_paid ? `
            <div class="ksw-step">
                ${step(products.length > 1 ? 3 : 2, true)}
                <span class="ksw-row-text">
                    <span class="ksw-row-title">${esc(t("Quantity"))}</span>
                    <span class="ksw-row-sub" dir="auto">${esc(product ? product.name : "")}</span>
                </span>
                <b class="ksw-qty-fixed">${esc(qtyText(form.qty, form.uom, product && product.uom))}</b>
            </div>` : `
            <div class="ksw-step">
                ${step(products.length > 1 ? 3 : 2, form.qty > 0)}
                <span class="ksw-row-text">
                    <span class="ksw-row-title">${esc(t("Quantity"))}</span>
                    <span class="ksw-row-sub" dir="auto">${esc(product ? product.name : "")}${form.uom === "trip" && capacity ? ` · ${esc(t("1 trip = {c} m³", { c: num(capacity) }))}` : ""}</span>
                </span>
                <div class="ksw-stepper">
                    <button id="ksw-qty-minus" type="button" aria-label="${esc(t("Less"))}">&#8722;</button>
                    <label class="ksw-qty-value">
                        <input id="ksw-qty" type="number" inputmode="decimal" min="0" step="any"
                               ${dispatch ? `max="${esc(dispatch.qty)}"` : ""} value="${esc(num(form.qty))}"/>
                        <span>${esc(form.uom === "trip" ? t("Trips") : (product && product.uom) || "m³")}</span>
                    </label>
                    <button id="ksw-qty-plus" type="button" aria-label="${esc(t("More"))}" ${dispatch && form.qty >= dispatch.qty ? "disabled" : ""}>&#43;</button>
                </div>
            </div>`}
            ${canTrips ? `
            <div class="ksw-segment">
                <button data-uom="trip" class="${form.uom === "trip" ? "active" : ""}">${esc(t("Trips"))}</button>
                <button data-uom="product" class="${form.uom === "product" ? "active" : ""}">m³</button>
            </div>` : ""}
            ${dispatch && form.qty < dispatch.qty ? `<p class="ksw-hint">${esc(t("Dispatched: {q}. The office sees the difference.", { q: qtyText(dispatch.qty, dispatch.uom, dispatch.product.uom) }))}</p>` : ""}
            ${rules.signature_required ? `
            <div class="ksw-step ksw-step-col">
                <div class="ksw-step-line">${step(products.length > 1 ? 4 : 3, Boolean(form.signature))}
                    <span class="ksw-row-title">${esc(t("Client signs"))}</span>
                    <button id="ksw-clear-sign" class="ksw-link">${esc(t("Clear"))}</button></div>
                <input id="ksw-signed-by" class="ksw-input" dir="auto" value="${esc(form.signedBy)}"
                       placeholder="${esc(t("Name of the person signing"))}"/>
                <canvas id="ksw-sign" class="ksw-sign"></canvas>
            </div>` : ""}
        </section>
        ${dispatch && dispatch.cash_paid ? `<div class="ksw-okbox">&#10003; <b>${esc(t("Paid at the desk."))}</b> ${esc(t("Do not collect money."))}</div>` : ""}
        ${dispatch ? "" : `
            <label class="ksw-label" for="ksw-note">${esc(t("Remark for the client (optional)"))}</label>
            <input id="ksw-note" class="ksw-input" dir="auto" value="${esc(form.note)}" placeholder="${esc(t("e.g. tank 2 at the back gate"))}"/>`}
        ${dispatch ? `<button class="ksw-link ksw-center ksw-danger-link" id="ksw-unable">${esc(t("Can't deliver?"))}</button>` : ""}`;
}

function renderPinBox() {
    const client = state.form.partner;
    if (awaitingApproval(client)) {
        return `
        <section class="ksw-pinbox ksw-pinbox-pending">
            <b>${esc(t("Location sent, waiting for approval"))}</b>
            <p>${esc(t("The office checks it on the map."))}${strictLocation() && !surveyMode()
                ? ` ${esc(t("You can deliver to this client once it is approved."))}` : ""}</p>
            <button id="ksw-pin-check" class="ksw-hero-btn ksw-hero-btn-plain" ${state.online ? "" : "disabled"}>
                ${esc(state.online ? t("Check again") : t("Check again (needs signal)"))}</button>
        </section>`;
    }
    if (!needsPin(client)) {
        return "";
    }
    const waiting = state.pinWaiting && state.pinWaiting.id === client.id;
    if (waiting) {
        const now = state.position ? Math.round(state.position.accuracy) : null;
        const target = pinMaxAccuracy();
        const pct = now ? Math.max(5, Math.min(100, Math.round((target / now) * 100))) : 5;
        return `
        <section class="ksw-pinbox">
            <b>${esc(t("Getting an accurate fix…"))}</b>
            <div class="ksw-meter"><span style="width:${pct}%"></span></div>
            <p class="ksw-hint">${esc(t("Needs ±{t} m", { t: target }))}${now ? ` · ${esc(t("now ±{n} m", { n: now }))}` : ""}.
                ${esc(t("Stand outside the cab, away from the tank."))}</p>
            <button id="ksw-pin-cancel" class="ksw-link">${esc(t("Cancel"))}</button>
        </section>`;
    }
    return `
        <section class="ksw-pinbox">
            <p>${surveyMode() ? esc(t("Go to the client's site, step out of the car and send your position."))
                : `${strictLocation() ? `${esc(t("No delivery can be saved until the office approves one."))} ` : ""}${esc(t("Stand at the client's site, outside the cab, and send your position."))}`}</p>
            <button id="ksw-pin" class="ksw-hero-btn ksw-hero-btn-solid">&#128205; ${esc(t("Send my location"))}</button>
        </section>`;
}

/** Why the slide is off, or "" when the job can be delivered. */
function jobBlocked() {
    const form = state.form;
    if (!state.reference.vehicle) return t("No tanker assigned");
    if (creditHold(form.partner)) return t("Credit hold: call the office");
    if (!canDeliver(form.partner)) return t("Send the client's location first");
    if (!form.product) return t("Choose the product");
    if (!(form.qty > 0)) return t("Set the quantity");
    return "";
}

function renderSlide() {
    const blocked = jobBlocked();
    const form = state.form;
    if (blocked) {
        return `<div class="ksw-actionbar"><div class="ksw-slide ksw-slide-off">${esc(blocked)}</div></div>`;
    }
    const label = t("Slide to deliver {q}", { q: qtyText(form.qty, form.uom, form.product && form.product.uom) });
    return `
        <div class="ksw-actionbar">
            <div class="ksw-slide" id="ksw-slide" role="button" tabindex="0" aria-label="${esc(label)}">
                <span class="ksw-slide-knob" id="ksw-slide-knob">${LANG === "ar" ? "&#8249;" : "&#8250;"}</span>
                <span class="ksw-slide-label">${esc(label)}</span>
            </div>
            <p class="ksw-hint ksw-center">${esc(state.online ? t("Sent as soon as you slide.") : t("Saved on this phone now; sent when signal returns."))}</p>
        </div>`;
}

// ---- delivered ----------------------------------------------------------------------

function renderDone() {
    const done = state.lastDone || {};
    const status = done.status || "queued";
    const title = status === "held" ? t("Delivered · waiting for supervisor")
        : status === "failed" ? t("Saved · the office will finish it")
        : t("Delivered");
    const next = dispatchMode() ? openDispatches()[0] : null;
    return `
        <section class="ksw-done">
            <span class="ksw-done-check ksw-done-${esc(status)}">${status === "failed" || status === "held" ? "!" : "&#10003;"}</span>
            <h1 class="ksw-h1">${esc(title)}</h1>
            <p class="ksw-done-sub" dir="auto">${esc(done.client || "")}</p>
            <p class="ksw-done-sub">${esc(done.what || "")}</p>
            <div class="ksw-done-card">
                <div><span>${esc(t("Note"))}</span><b>${esc(done.note || t("Given when it is sent"))}</b></div>
                <div><span>${esc(t("Sent"))}</span><b class="${status === "queued" ? "ksw-text-warn" : "ksw-text-ok"}">${esc(status === "queued"
                    ? t("Not yet, waits for signal") : t("Yes"))}</b></div>
                ${done.message ? `<div><span>${esc(t("Office"))}</span><b>${esc(done.message)}</b></div>` : ""}
                <div><span>${esc(t("Today so far"))}</span><b>${esc(totalsText())}</b></div>
            </div>
        </section>
        <div class="ksw-done-acts">
            ${next ? `<button class="ksw-hero-btn ksw-hero-btn-solid" data-dispatch="${next.id}" dir="auto">${esc(t("Next job · {c}", { c: next.client.name }))}</button>`
                : dispatchMode() ? "" : `<button class="ksw-hero-btn ksw-hero-btn-solid" id="ksw-choose">${esc(t("New delivery"))}</button>`}
            <button class="ksw-link ksw-center" data-view="today">${esc(t("Back to today"))}</button>
        </div>`;
}

// ---- notes ----------------------------------------------------------------------------

function renderNotes() {
    const queue = state.queue;
    const pins = state.pins;
    const earlier = state.recent.filter((n) => !isToday(n.date));
    return `
        <h1 class="ksw-h1">${esc(t("Notes"))}</h1>
        ${queue.length || pins.length ? `
            <div class="ksw-section-head"><span>${esc(t("Waiting to send"))}</span></div>
            <ul class="ksw-group">
                ${pins.map((p) => `<li class="ksw-row"><span class="ksw-mark ksw-mark-wait">&#8673;</span>
                    <span class="ksw-row-text"><span class="ksw-row-title" dir="auto">${esc(p.clientName)}</span>
                    <span class="ksw-row-sub">${esc(t("Client location · ±{m} m", { m: Math.round(p.payload.accuracy) }))}</span></span></li>`).join("")}
                ${queue.map((c) => `<li class="ksw-row"><span class="ksw-mark ksw-mark-wait">&#8673;</span>
                    <span class="ksw-row-text"><span class="ksw-row-title" dir="auto">${esc(c.clientName)}</span>
                    <span class="ksw-row-sub">${esc(c.payload.kind === "unable" ? t("Could not deliver") : qtyText(c.payload.entered_qty, c.payload.entered_uom, c.productUom))}
                        · ${esc(t("saved {t}", { t: hhmm(asDate(c.savedAt)) }))}</span></span></li>`).join("")}
            </ul>
            <button id="ksw-sync" class="ksw-hero-btn ksw-hero-btn-solid" ${state.online && !state.syncing ? "" : "disabled"}>
                ${esc(state.syncing ? t("Sending…") : state.online ? t("Send now") : t("No signal yet"))}</button>` : `
            <div class="ksw-okbox">&#10003; ${esc(t("Nothing waiting to send."))}</div>`}
        ${surveyMode() ? "" : renderTodayList()}
        ${earlier.length ? `
            <div class="ksw-section-head"><span>${esc(t("Earlier"))}</span></div>
            <ul class="ksw-group">
                ${earlier.map((n) => `<li class="ksw-row">
                    <span class="ksw-mark ${n.held ? "ksw-mark-held" : "ksw-mark-ok"}">${n.held ? "!" : "&#10003;"}</span>
                    <span class="ksw-row-text"><span class="ksw-row-title" dir="auto">${esc(n.client)}</span>
                    <span class="ksw-row-sub">${esc(qtyText(n.entered_qty || n.qty, n.entered_uom, n.uom))} · ${esc(n.name)}${n.total ? ` · ${esc(num(n.total))} ${esc(n.currency || "")}` : ""}</span></span>
                    <span class="ksw-row-time">${esc(dayKey(asDate(n.date)).slice(5))}</span></li>`).join("")}
            </ul>` : ""}
        ${renderReadyLine()}`;
}

// ---- location survey (Location Setter) -----------------------------------------------------
// A Location Setter (2.1, Dec 2026) delivers nothing: he goes round the sites
// and sends each client's location for a supervisor to approve. Same pin path
// as a driver's, a different screen around it.

function surveyMode() {
    return Boolean(state.reference && state.reference.role === "setter");
}

function surveyState(client) {
    return isLocated(client) ? "done" : awaitingApproval(client) ? "waiting" : "todo";
}

function renderSurvey() {
    const form = state.form;
    const filter = form.surveyFilter || "todo";
    const mine = state.reference.clients.filter((c) => c.usual);
    const counts = { todo: 0, waiting: 0, done: 0 };
    mine.forEach((c) => { counts[surveyState(c)] += 1; });
    const pct = mine.length ? Math.round((counts.done / mine.length) * 100) : 0;
    const needle = form.search.trim().toLowerCase();
    // A search reaches every priced client: the "not on my list" way out.
    const rows = (needle
        ? state.reference.clients.filter((c) => c.name.toLowerCase().includes(needle))
        : mine.filter((c) => surveyState(c) === filter)).slice(0, 150);
    const mark = { todo: ["ksw-mark-num", "&#9675;"], waiting: ["ksw-mark-wait", "&#8943;"], done: ["ksw-mark-ok", "&#10003;"] };
    const sub = { todo: t("No location yet"), waiting: t("Waiting for approval"), done: t("Located") };
    const tab = (key, label) => `<button data-survey="${key}" class="${!needle && filter === key ? "active" : ""}">${esc(label)} · ${counts[key]}</button>`;
    return `
        <section class="ksw-survey-head">
            <b>${esc(t("{d} of {n} clients located", { d: counts.done, n: mine.length }))}</b>
            <div class="ksw-meter ksw-meter-ok"><span style="width:${pct}%"></span></div>
        </section>
        <div class="ksw-segment ksw-segment-3">${tab("todo", t("To do"))}${tab("waiting", t("Waiting"))}${tab("done", t("Done"))}</div>
        <div class="ksw-search-wrap">
            <span class="ksw-search-icon">&#128269;</span>
            <input id="ksw-search" class="ksw-input ksw-search" placeholder="${esc(t("Search all clients"))}" dir="auto"
                   value="${esc(form.search)}" autocomplete="off" type="search"/>
        </div>
        <ul class="ksw-group">
            ${rows.map((c) => {
                const key = surveyState(c);
                return `<li><button class="ksw-row ksw-row-btn" data-client="${c.id}">
                    <span class="ksw-mark ${mark[key][0]}">${mark[key][1]}</span>
                    <span class="ksw-row-text">
                        <span class="ksw-row-title" dir="auto">${esc(c.name)}</span>
                        <span class="ksw-row-sub">${esc(sub[key])}</span>
                    </span>
                    <span class="ksw-chevron">&#8250;</span>
                </button></li>`;
            }).join("")}
            ${rows.length ? "" : `<li class="ksw-empty">${esc(needle ? t("No client matches “{q}”.", { q: form.search }) : t("Nothing here."))}</li>`}
        </ul>`;
}

function renderSurveyClient() {
    const client = state.form.partner;
    return `
        <div class="ksw-job-head">
            <span class="ksw-sub">${esc(t("Client locations"))}</span>
            <h1 class="ksw-h1" dir="auto">${esc(client.name)}</h1>
        </div>
        ${isLocated(client)
            ? `<div class="ksw-okbox">&#10003; ${esc(t("This client's location is approved."))}</div>`
            : renderPinBox()}
        ${renderNextActs({ client })}`;
}

function openSurveyClient(client) {
    state.form.partner = client;
    state.view = "job";
    window.scrollTo(0, 0);
    render();
}

// ---- sheets -------------------------------------------------------------------------------

function renderSheet() {
    const sheet = state.sheet;
    if (!sheet) {
        return "";
    }
    let body = "";
    if (sheet.kind === "range") {
        body = `
            <div class="ksw-sheet-head"><span class="ksw-sheet-icon">&#128205;</span>
                <div><b>${esc(sheet.metres !== null ? t("You are {d} from the site", { d: distanceText(sheet.metres) }) : t("No GPS position yet"))}</b>
                <span>${esc(t("The client's pin allows up to {d}.", { d: distanceText(radius()) }))}</span></div></div>
            <p>${esc(t("You can still deliver. Your supervisor checks this note before it is invoiced."))}</p>
            <button class="ksw-hero-btn ksw-hero-btn-warn" id="ksw-sheet-yes">${esc(t("Deliver for supervisor check"))}</button>
            <button class="ksw-hero-btn ksw-hero-btn-plain" id="ksw-sheet-no">${esc(t("Move closer and try again"))}</button>`;
    } else if (sheet.kind === "pin") {
        body = `
            <div class="ksw-sheet-head"><span class="ksw-sheet-icon">&#128205;</span>
                <div><b>${esc(t("Send this spot as the location of {c}?", { c: sheet.client.name }))}</b></div></div>
            <p>${esc(t("Only standing at the client's site, outside the cab. The office approves it before notes count."))}</p>
            <button class="ksw-hero-btn ksw-hero-btn-solid" id="ksw-sheet-yes">${esc(t("Send location"))}</button>
            <button class="ksw-hero-btn ksw-hero-btn-plain" id="ksw-sheet-no">${esc(t("Cancel"))}</button>`;
    } else if (sheet.kind === "unable") {
        const reasons = [["closed", t("Site closed")], ["no_access", t("No access to the tank")],
            ["refused", t("Client refused the water")], ["full", t("Tank already full")], ["other", t("Other")]];
        body = `
            <div class="ksw-sheet-head"><div><b>${esc(t("Why can't you deliver?"))}</b>
                <span>${esc(t("The job goes back to the office with your reason."))}</span></div></div>
            <div class="ksw-reasons">${reasons.map(([code, label]) => `
                <button class="ksw-reason ${sheet.reason === code ? "active" : ""}" data-reason="${code}">${esc(label)}</button>`).join("")}</div>
            <input id="ksw-unable-note" class="ksw-input" dir="auto" value="${esc(sheet.note || "")}" placeholder="${esc(t("Anything to add (optional)"))}"/>
            <button class="ksw-hero-btn ksw-hero-btn-warn" id="ksw-sheet-yes" ${sheet.reason ? "" : "disabled"}>${esc(t("Send to the office"))}</button>
            <button class="ksw-hero-btn ksw-hero-btn-plain" id="ksw-sheet-no">${esc(t("Cancel"))}</button>`;
    }
    return `<div class="ksw-shade" id="ksw-shade"></div><div class="ksw-sheet" role="dialog">${body}</div>`;
}

// ---------------------------------------------------------------------------
// Wiring
// ---------------------------------------------------------------------------
function on(id, event, handler) {
    const element = document.getElementById(id);
    if (element) {
        element.addEventListener(event, handler);
    }
}

function startJob(client) {
    state.dispatch = null;
    state.form = newForm();
    state.form.partner = client;
    // One product is a question with one answer: choose it rather than
    // offering it. This is the same rule the Odoo wizard follows.
    state.form.product = client.products.length === 1 ? client.products[0] : null;
    const capacity = state.reference.vehicle ? state.reference.vehicle.capacity_m3 : 0;
    state.form.uom = capacity > 0 && state.form.product && state.form.product.uom === "m³" ? "trip" : "product";
    state.form.signedBy = client.name;
    state.view = "job";
    window.scrollTo(0, 0);
    render();
}

function goTo(view) {
    state.view = view;
    state.sheet = null;
    if (view !== "job") {
        state.pinWaiting = null;
    }
    window.scrollTo(0, 0);
    render();
}

function wire() {
    document.querySelectorAll("[data-view]").forEach((button) =>
        button.addEventListener("click", () => goTo(button.dataset.view)));
    document.querySelectorAll("[data-client], [data-start]").forEach((button) =>
        button.addEventListener("click", () => {
            const id = Number(button.dataset.client || button.dataset.start);
            const client = state.reference.clients.find((c) => c.id === id);
            if (client && surveyMode()) {
                openSurveyClient(client);
            } else if (client) {
                startJob(client);
            }
        }));
    document.querySelectorAll("[data-dispatch]").forEach((button) =>
        button.addEventListener("click", () => {
            const id = Number(button.dataset.dispatch);
            const dispatch = openDispatches().find((d) => d.id === id);
            if (dispatch) {
                openDispatch(dispatch);
                state.view = "job";
                window.scrollTo(0, 0);
                render();
            }
        }));
    on("ksw-choose", "click", () => {
        state.form = newForm();
        goTo("pick");
    });
    on("ksw-back", "click", () => {
        state.dispatch = null;
        // A surveyor comes back to the list he left: same tab, same search.
        const keep = surveyMode() ? { search: state.form.search, surveyFilter: state.form.surveyFilter } : {};
        state.form = Object.assign(newForm(), keep);
        goTo("today");
    });
    document.querySelectorAll("[data-survey]").forEach((button) =>
        button.addEventListener("click", () => {
            state.form.surveyFilter = button.dataset.survey;
            state.form.search = "";
            render();
        }));
    on("ksw-lang", "click", () => setLang(LANG === "ar" ? "en" : "ar"));
    on("ksw-search", "input", (event) => {
        state.form.search = event.target.value;
        render();
        const input = document.getElementById("ksw-search");
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
    });
    on("ksw-show-all", "click", () => {
        state.form.showAll = !state.form.showAll;
        render();
    });
    on("ksw-product", "change", (event) => {
        const id = Number(event.target.value);
        state.form.product = state.form.partner.products.find((p) => p.id === id) || null;
        render();
    });
    const step = (delta) => {
        const max = state.dispatch ? state.dispatch.qty : Infinity;
        const next = Math.round(((state.form.qty || 0) + delta) * 100) / 100;
        state.form.qty = Math.min(Math.max(next, state.form.uom === "trip" || state.dispatch ? 1 : 0), max);
        render();
    };
    on("ksw-qty-minus", "click", () => step(-1));
    on("ksw-qty-plus", "click", () => step(1));
    on("ksw-qty", "change", (event) => {
        const max = state.dispatch ? state.dispatch.qty : Infinity;
        const value = Math.round((Number(event.target.value) || 0) * 100) / 100;
        state.form.qty = Math.min(Math.max(value, 0), max);
        state.form.awayConfirmed = false;
        render();
    });
    document.querySelectorAll("[data-uom]").forEach((button) =>
        button.addEventListener("click", () => {
            state.form.uom = button.dataset.uom;
            render();
        }));
    on("ksw-signed-by", "input", (event) => {
        state.form.signedBy = event.target.value;
    });
    on("ksw-note", "input", (event) => {
        state.form.note = event.target.value;
    });
    on("ksw-refresh-dispatches", "click", refreshDispatches);
    on("ksw-sync", "click", () => flushQueue());
    on("ksw-locate", "click", startWatching);
    on("ksw-pin", "click", requestPin);
    on("ksw-pin-check", "click", checkApproval);
    on("ksw-pin-cancel", "click", () => {
        state.pinWaiting = null;
        render();
    });
    on("ksw-prepare", "click", prepareForOffline);
    on("ksw-clear-sign", "click", () => {
        state.form.signature = "";
        render();
    });
    on("ksw-unable", "click", () => {
        state.sheet = { kind: "unable", reason: "", note: "" };
        render();
    });
    document.querySelectorAll("[data-reason]").forEach((button) =>
        button.addEventListener("click", () => {
            state.sheet.reason = button.dataset.reason;
            render();
        }));
    on("ksw-unable-note", "input", (event) => {
        state.sheet.note = event.target.value;
    });
    on("ksw-shade", "click", () => {
        state.sheet = null;
        render();
    });
    on("ksw-sheet-no", "click", () => {
        state.sheet = null;
        render();
    });
    on("ksw-sheet-yes", "click", () => {
        const sheet = state.sheet;
        state.sheet = null;
        if (sheet.kind === "range") {
            state.form.awayConfirmed = true;
            deliverNow();
        } else if (sheet.kind === "pin") {
            state.pinWaiting = sheet.client;
            startWatching();
            render();
        } else if (sheet.kind === "unable") {
            reportUnable(sheet.reason, sheet.note);
        }
    });
    wireSlide();
    wireSignature();
}

/** Slide to deliver: a drag, never a tap, so a bump in a moving truck cannot deliver. */
function wireSlide() {
    const track = document.getElementById("ksw-slide");
    const knob = document.getElementById("ksw-slide-knob");
    if (!track || !knob) {
        return;
    }
    const rtl = document.documentElement.dir === "rtl";
    let startX = null;
    let travel = 0;
    const max = () => track.clientWidth - knob.offsetWidth - 12;
    knob.addEventListener("pointerdown", (event) => {
        startX = event.clientX;
        knob.setPointerCapture(event.pointerId);
        knob.classList.add("ksw-dragging");
    });
    knob.addEventListener("pointermove", (event) => {
        if (startX === null) return;
        const dx = (event.clientX - startX) * (rtl ? -1 : 1);
        travel = Math.max(0, Math.min(max(), dx));
        knob.style.transform = `translateX(${rtl ? -travel : travel}px)`;
    });
    const release = () => {
        if (startX === null) return;
        startX = null;
        knob.classList.remove("ksw-dragging");
        if (travel >= max() * 0.85) {
            knob.style.transform = `translateX(${rtl ? -max() : max()}px)`;
            deliverNow();
        } else {
            knob.style.transform = "";
        }
        travel = 0;
    };
    knob.addEventListener("pointerup", release);
    knob.addEventListener("pointercancel", release);
    // Keyboard and switch access: Enter on the focused track delivers.
    track.addEventListener("keydown", (event) => {
        if (event.key === "Enter") deliverNow();
    });
}

function wireSignature() {
    const canvas = document.getElementById("ksw-sign");
    if (!canvas) {
        return;
    }
    const ratio = window.devicePixelRatio || 1;
    canvas.width = canvas.offsetWidth * ratio;
    canvas.height = 180 * ratio;
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    ctx.lineWidth = 2;
    ctx.lineCap = "round";
    ctx.strokeStyle = "#111";
    if (state.form.signature) {
        const image = new Image();
        image.onload = () => ctx.drawImage(image, 0, 0, canvas.offsetWidth, 180);
        image.src = `data:image/png;base64,${state.form.signature}`;
    }

    let drawing = false;
    const point = (event) => {
        const rect = canvas.getBoundingClientRect();
        return { x: event.clientX - rect.left, y: event.clientY - rect.top };
    };
    canvas.addEventListener("pointerdown", (event) => {
        drawing = true;
        canvas.setPointerCapture(event.pointerId);
        const p = point(event);
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
    });
    canvas.addEventListener("pointermove", (event) => {
        if (!drawing) return;
        event.preventDefault();
        const p = point(event);
        ctx.lineTo(p.x, p.y);
        ctx.stroke();
    });
    const stop = () => {
        if (!drawing) return;
        drawing = false;
        state.form.signature = canvas.toDataURL("image/png").split(",")[1];
    };
    canvas.addEventListener("pointerup", stop);
    canvas.addEventListener("pointerleave", stop);
    canvas.addEventListener("pointercancel", stop);
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------
async function boot() {
    state.form = newForm();
    const stored = await dbGet(STORE_REF, "current");
    if (stored) {
        state.reference = stored.reference;
        state.refreshedAt = stored.at;
    }
    pickLang();
    state.queue = await dbAll(STORE_QUEUE);
    state.pins = await dbAll(STORE_PINS);
    render();

    // Not awaited: the driver gets a usable screen immediately and the
    // readiness panel fills itself in. A slow or stuck worker must never be
    // the reason the app does not appear.
    registerWorker().then(checkReadiness);

    window.addEventListener("online", () => {
        state.online = true;
        render();
        // Refresh what the phone knows BEFORE flushing: a rate that changed
        // while he was out of coverage should be on the screen the next time
        // he uses it, not a surprise on the note.
        refreshReference().catch(() => {});
        flushQueue({ quiet: false });
    });
    window.addEventListener("offline", () => {
        state.online = false;
        render();
    });
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            stopWatching();
        } else {
            startWatching();
            // iOS has no Background Sync, so reopening the app IS the sync
            // trigger. Cheap enough to do unconditionally. The reference is
            // refreshed too: that is how a new dispatch reaches the driver.
            flushQueue({ quiet: true });
            if (navigator.onLine) {
                refreshReference().then(render).catch(() => {});
            }
        }
    });

    startWatching();

    // New dispatches arrive while the app is open on the dashboard.
    setInterval(() => {
        if (navigator.onLine && dispatchMode() && !document.hidden && !state.dispatch && !state.sheet && !isTyping()) {
            refreshReference().then(render).catch(() => {});
        }
    }, 60000);

    if (navigator.onLine) {
        try {
            await refreshReference();
            pickLang();
        } catch (error) {
            if (!state.reference) {
                banner("warn", t("Could not load your clients: {e}", { e: t(error.message) }));
            }
        }
        render();
        await flushQueue({ quiet: true });
        await loadRecent();
        render();
    }
}

boot();
