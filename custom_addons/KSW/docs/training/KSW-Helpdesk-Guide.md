# KSW Helpdesk — New Feature Guide

A new **Helpdesk** app is now available in the system. It lets any employee
raise an IT support ticket — for a broken laptop, a software install, a
password reset, anything IT-related — and lets the IT Team track it through
to resolution.

This guide explains what it does and how to use it. *(Arabic version below —
دليل باللغة العربية أدناه.)*

---

## 1. Who uses it

There are only **two roles** — simple by design:

| Role | Can do |
|---|---|
| **Everyone** (all employees) | Submit a ticket for themselves, or for a direct report if they are a manager. Track and comment on their own tickets. |
| **IT Team** | See and manage every ticket (assign, change status, close), configure categories/stages, and manage the IT asset register. |

You don't need to request access — every employee already has the "submit a
ticket" ability. Nothing changes for you unless you open a ticket or the IT
Team assigns you one.

---

## 2. How to submit a ticket

1. Open **Helpdesk → My Tickets** from the main app menu.
2. Click **New**.
3. Choose the **type**:
   - **Incident** — something is broken or not working (e.g. "My laptop won't turn on").
   - **Service Request** — a planned ask (e.g. "I need Excel installed" or "Reset my password").
4. Fill in:
   - **Short Description** — one line, e.g. "Printer on 3rd floor not printing."
   - **Detailed Description** — what happened, when, any error message.
   - **Category** — pick from the list (see table below); the list changes based on the type you chose in step 3.
   - **Priority** — Low / Medium / High / Urgent.
   - **Related Asset** *(optional)* — if the ticket is about a specific laptop, phone, or other device already assigned to you, you can link it here.
5. Click **Save**. You'll get a ticket reference number (e.g. `INC00042` for an Incident, `REQ00017` for a Service Request).

**If you're a manager:** the "Reported By" field lets you also submit a
ticket on behalf of one of your direct reports — useful when a team member
asks you to raise something for them.

### Ticket categories

| Incident | Service Request |
|---|---|
| Hardware | New Hardware Request |
| Software | New Software Installation |
| Network & Internet | Access / Permission Request |
| Access & Permissions | Password Reset |
| Email | Information / How-To |
| Printer | Other |
| Other | |

---

## 3. Tracking your ticket

- Your ticket moves through stages: **New → In Progress → On Hold → Closed.**
- You'll see who it's assigned to once the IT Team picks it up, and you'll
  get a notification when the assignment happens.
- You can add comments any time under the ticket's chatter (message log) —
  useful for answering a follow-up question from IT or adding more detail.
- When your ticket is closed, you'll be asked to rate the resolution:
  **Great / Okay / Not Good.** This helps the IT Team see what's working.
- An overdue badge appears automatically if a ticket passes its deadline
  without being closed, so nothing falls through the cracks.

---

## 4. IT Team — what's new for you

- **Kanban board** grouped by stage, with priority stars and a
  blocked/ready flag per ticket, so you can triage at a glance.
- **Reporting** (pivot/graph) and a **calendar** of ticket deadlines.
- Assigning a ticket to yourself or a teammate automatically notifies them.
- Only IT Team members can be assigned a ticket (the "Assigned To" field
  only lists IT Team users).

### IT Asset Register (IT Team only)

A second part of this module — **not visible to other employees** — is a
full IT asset register:

- Track every asset (laptop, phone, monitor, etc.) with brand, model,
  serial number, purchase date, and warranty info.
- **Assign / Return workflow** — a full history of who had which asset and
  when, via dedicated wizards.
- **Maintenance tracking** — send an asset for repair and record its
  return.
- **Automatic warranty reminder** — you get an activity reminder 30 days
  before an asset's warranty expires, so nothing expires unnoticed.
- If an employee's ticket is about a device they're currently assigned,
  they can optionally link it via "Related Asset" — but they can never
  browse the asset register itself; that stays IT-Team-only.

---

## 5. Where to find it

**Main Menu → Helpdesk**

| Menu | Who sees it |
|---|---|
| My Tickets | Everyone |
| All Tickets, Ticket History, Reporting | IT Team |
| Assets, Assignments, Maintenance | IT Team |
| Configuration (Stages, Categories, Asset Categories) | IT Team |

---

## 6. Quick FAQ

**Q: Can I see other people's tickets?**
No — only your own, and your direct reports' if you're a manager.

**Q: Can I edit a ticket after I submit it?**
Yes, until it's closed. Use the chatter to add more information at any
point.

**Q: What if my request is urgent?**
Set the **Priority** to Urgent when creating it — the IT Team's board
surfaces high-priority tickets first.

**Q: Who do I ask if I'm not sure which category to pick?**
Pick the closest match, or use **Other** — the IT Team can re-categorise it
after triage.

---
---

<div dir="rtl" markdown="1">

# نظام الدعم الفني KSW (Helpdesk) — دليل الميزة الجديدة

تمّت إضافة تطبيق جديد باسم **الدعم الفني (Helpdesk)** إلى النظام. يتيح لأي
موظف فتح تذكرة دعم فني — لجهاز حاسوب معطّل، أو تثبيت برنامج، أو إعادة تعيين
كلمة مرور، أو أي أمر يخص تقنية المعلومات — ويتيح لفريق تقنية المعلومات
متابعتها حتى الحل.

يشرح هذا الدليل ما يقدّمه التطبيق وكيفية استخدامه.

---

## ١. من يستخدمه

هناك **دوران فقط** — بتصميم مبسّط:

| الدور | يستطيع |
|---|---|
| **جميع الموظفين** | فتح تذكرة لنفسه، أو لأحد مرؤوسيه المباشرين إن كان مديرًا. متابعة تذاكره والتعليق عليها. |
| **فريق تقنية المعلومات (IT Team)** | رؤية وإدارة جميع التذاكر (إسناد، تغيير الحالة، الإغلاق)، وضبط الفئات والمراحل، وإدارة سجلّ أصول تقنية المعلومات. |

لا حاجة لطلب صلاحية — كل موظف لديه بالفعل إمكانية «فتح تذكرة». لن يتغيّر شيء
بالنسبة لك ما لم تفتح تذكرة أو يُسنِد إليك فريق تقنية المعلومات إحداها.

---

## ٢. كيفية فتح تذكرة

١. افتح **الدعم الفني ← تذاكري** من القائمة الرئيسية للتطبيقات.
٢. اضغط **جديد**.
٣. اختر **النوع**:
   - **عطل (Incident)** — شيء معطّل أو لا يعمل كما هو متوقع (مثال: "جهازي
     المحمول لا يعمل").
   - **طلب خدمة (Service Request)** — طلب مخطَّط له (مثال: "أحتاج تثبيت
     برنامج Excel" أو "إعادة تعيين كلمة المرور").
٤. عبّئ الحقول التالية:
   - **الوصف المختصر** — سطر واحد، مثال: "الطابعة في الطابق الثالث لا
     تطبع."
   - **الوصف التفصيلي** — ماذا حدث، متى، وأي رسالة خطأ ظهرت.
   - **الفئة** — اختر من القائمة (انظر الجدول أدناه)؛ تتغيّر القائمة حسب
     النوع الذي اخترته في الخطوة ٣.
   - **الأولوية** — منخفضة / متوسطة / عالية / عاجلة.
   - **الأصل المرتبط** *(اختياري)* — إن كانت التذكرة عن جهاز معيّن (حاسوب،
     هاتف...) مُسنَد إليك بالفعل، يمكنك ربطه هنا.
٥. اضغط **حفظ**. ستحصل على رقم مرجعي للتذكرة (مثال: `INC00042` للأعطال،
   `REQ00017` لطلبات الخدمة).

**إن كنت مديرًا:** يتيح لك حقل «مُقدَّم من» فتح تذكرة نيابة عن أحد
مرؤوسيك المباشرين — مفيد عندما يطلب منك أحد أعضاء فريقك رفع طلب له.

### فئات التذاكر

| عطل (Incident) | طلب خدمة (Service Request) |
|---|---|
| أجهزة (Hardware) | طلب جهاز جديد |
| برامج (Software) | تثبيت برنامج جديد |
| الشبكة والإنترنت | طلب صلاحية / وصول |
| الصلاحيات والوصول | إعادة تعيين كلمة المرور |
| البريد الإلكتروني | معلومات / كيفية الاستخدام |
| الطابعة | أخرى |
| أخرى | |

---

## ٣. متابعة تذكرتك

- تمرّ تذكرتك بعدّة مراحل: **جديدة ← قيد المعالجة ← معلّقة ← مغلقة.**
- ستظهر لك جهة الإسناد بمجرد استلام فريق تقنية المعلومات لها، وسيصلك إشعار
  عند الإسناد.
- يمكنك إضافة تعليقات في أي وقت ضمن سجلّ الرسائل (chatter) الخاص بالتذكرة —
  مفيد للرد على استفسار من الفريق أو إضافة تفاصيل أخرى.
- عند إغلاق تذكرتك، سيُطلب منك تقييم الحل: **ممتاز / مقبول / غير جيد**. هذا
  يساعد فريق تقنية المعلومات على معرفة ما ينجح فعلًا.
- تظهر شارة «متأخرة» تلقائيًا إذا تجاوزت التذكرة موعدها النهائي دون إغلاق،
  حتى لا يُنسى أي طلب.

---

## ٤. فريق تقنية المعلومات — ما الجديد لكم

- **لوحة كانبان (Kanban)** مُجمَّعة حسب المرحلة، مع نجوم الأولوية وعلامة
  «معلّقة/جاهزة» لكل تذكرة، لتقييم سريع للأولويات.
- **تقارير** (Pivot/Graph) و**تقويم** لمواعيد التذاكر النهائية.
- إسناد تذكرة لنفسك أو لأحد الزملاء يُرسل إشعارًا تلقائيًا له.
- لا يمكن إسناد تذكرة إلا لأعضاء فريق تقنية المعلومات (حقل «مُسندة إلى» يعرض
  فقط مستخدمي الفريق).

### سجلّ أصول تقنية المعلومات (لفريق تقنية المعلومات فقط)

الجزء الثاني من هذا التطبيق — **غير مرئي لبقية الموظفين** — هو سجلّ كامل
لأصول تقنية المعلومات:

- تتبّع كل أصل (حاسوب، هاتف، شاشة...) مع الماركة والموديل والرقم التسلسلي
  وتاريخ الشراء وبيانات الضمان.
- **آلية الإسناد / الإرجاع** — سجلّ كامل يوضّح من امتلك أي أصل ومتى، عبر
  معالجات (wizards) مخصّصة.
- **تتبّع الصيانة** — إرسال الأصل للصيانة وتسجيل عودته.
- **تذكير تلقائي بانتهاء الضمان** — يصلك تذكير قبل ٣٠ يومًا من انتهاء ضمان
  الأصل، حتى لا ينتهي دون ملاحظة.
- إن كانت تذكرة الموظف تخصّ جهازًا مُسندًا إليه حاليًا، يمكنه ربطها اختياريًا
  عبر «الأصل المرتبط» — لكنه لا يستطيع أبدًا تصفّح سجلّ الأصول نفسه؛ يبقى
  ذلك حصرًا لفريق تقنية المعلومات.

---

## ٥. أين تجده

**القائمة الرئيسية ← الدعم الفني (Helpdesk)**

| القائمة | من يراها |
|---|---|
| تذاكري | الجميع |
| كل التذاكر، سجلّ التذاكر، التقارير | فريق تقنية المعلومات |
| الأصول، الإسنادات، الصيانة | فريق تقنية المعلومات |
| الإعدادات (المراحل، الفئات، فئات الأصول) | فريق تقنية المعلومات |

---

## ٦. أسئلة شائعة

**س: هل يمكنني رؤية تذاكر الآخرين؟**
لا — فقط تذاكرك أنت، وتذاكر مرؤوسيك المباشرين إن كنت مديرًا.

**س: هل يمكنني تعديل التذكرة بعد إرسالها؟**
نعم، طالما لم تُغلق بعد. استخدم سجلّ الرسائل لإضافة معلومات في أي وقت.

**س: ماذا لو كان طلبي عاجلًا؟**
اختر الأولوية **عاجلة** عند إنشاء التذكرة — تُظهر لوحة فريق تقنية المعلومات
التذاكر عالية الأولوية أولًا.

**س: لمن أسأل إن لم أكن متأكدًا من الفئة المناسبة؟**
اختر الأقرب، أو استخدم **أخرى** — يمكن لفريق تقنية المعلومات إعادة تصنيفها
بعد المراجعة.

</div>
