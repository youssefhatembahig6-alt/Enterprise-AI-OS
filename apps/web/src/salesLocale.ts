/** English is the service contract. Localize display text only, never filters or prompts. */
const arabic: Record<string, string> = {
  "No comparison period in the covered data": "لا توجد فترة مقارنة ضمن نطاق البيانات",
  "The comparison period has no value to compare with": "لا تتوفر قيمة أساس للمقارنة",
  "Customers are not recorded on every order of both periods": "بيانات العملاء غير مكتملة في إحدى الفترتين أو كلتيهما",
  "The highest product net sales divided by the net sales of the same orders.": "أعلى صافي مبيعات لمنتج مقسوماً على صافي مبيعات الطلبات نفسها.",
  "The highest daily net sales divided by the net sales of the period.": "أعلى صافي مبيعات يومي مقسوماً على صافي مبيعات الفترة.",
  "Net sales: the sum of order subtotals before tax. Each order is counted once.": "صافي المبيعات هو مجموع مبالغ الطلبات قبل الضريبة. يُحسب كل طلب مرة واحدة.",
  "Orders included: status Fulfilled, by order date.": "تُحتسب الطلبات المنفذة حسب تاريخ الطلب.",
  "Average order value: net sales divided by the number of orders, rounded to cents.": "متوسط قيمة الطلب هو صافي المبيعات مقسوماً على عدد الطلبات ومقرباً لأقرب جزء من مئة.",
  "Active customers: different customers on those orders. Orders from uploaded files without customer names are never counted as a customer.": "العملاء النشطون هم العملاء المميزون في هذه الطلبات. لا تُحتسب الطلبات المرفوعة دون أسماء عند عدّ العملاء.",
  "Product net sales: order line totals before tax, shown only when every order's lines add up to its subtotal.": "صافي مبيعات المنتجات هو مجموع بنود الطلبات قبل الضريبة. يظهر فقط عند تطابق مجموع البنود مع مبلغ كل طلب.",
  "Fulfilled orders by order date, net of tax (order subtotal)": "طلبات منفذة حسب تاريخ الطلب، قبل الضريبة",
  "Order lines add up to net sales": "مجموع بنود الطلبات يطابق صافي المبيعات",
  "The source of this dashboard view": "مصدر بيانات هذه اللوحة",
  "Reports and documents you can open": "التقارير والمستندات التي يمكنك فتحها",
  "Dashboard questions use the sales data": "تستخدم أسئلة اللوحة بيانات المبيعات",
  "Synced for the whole workspace": "متزامن لمساحة العمل بالكامل",
  "Folders on this computer, in the desktop app": "مجلدات هذا الجهاز في تطبيق سطح المكتب",
  "Sends only a query you approve": "تُرسل فقط عبارة البحث التي توافق عليها",
  "No comparison": "لا توجد مقارنة",
  "Sales overview": "نظرة عامة على المبيعات",
  "Dashboard": "لوحة المعلومات",
  "Sales overview exported": "تم تصدير المبيعات",
  "Updated": "آخر تحديث",
  "Data to": "البيانات حتى",
  "All regions": "كل المناطق",
  "Limited by your access": "حسب صلاحياتك",
  "Loading…": "جارٍ التحميل…",
  "Not loaded": "لم تُحمّل البيانات",
  "Filters": "عوامل التصفية",
  "Read the figures again": "تحديث الأرقام",
  "Export this view as CSV": "تصدير هذا العرض بصيغة CSV",
  "Sales reports are turned off": "تقارير المبيعات معطلة",
  "You do not have access to sales figures": "ليس لديك صلاحية الاطلاع على أرقام المبيعات",
  "The sales reports pack is not enabled for your organization.": "حزمة تقارير المبيعات غير مفعلة لمؤسستك.",
  "Ask an administrator if you need them. The rest of the assistant works as before.": "اطلب الصلاحية من المسؤول عند الحاجة. بقية وظائف المساعد متاحة كالمعتاد.",
  "Use the default period": "استخدام الفترة الافتراضية",
  "Try again": "إعادة المحاولة",
  "Data insight": "قراءة في البيانات",
  "Company sales data": "بيانات مبيعات الشركة",
  "All products": "كل المنتجات",
  "All sales days": "كل أيام المبيعات",
  "Loading the sales overview": "جارٍ تحميل المبيعات",
  "Ask about this data…": "اسأل عن هذه البيانات…",
  "Ask about this data": "اسأل عن هذه البيانات",
  "Ask": "اسأل",
  "Questions need the model, which is not connected. The figures above do not use it.": "تتطلب الأسئلة اتصالاً بالنموذج وهو غير متصل حالياً. لا تعتمد الأرقام أعلاه عليه.",
  "Region": "المنطقة",
  "Currency": "العملة",
  "Choose dates": "اختيار التواريخ",
  "Dates": "التواريخ",
  "Complete months": "الأشهر المكتملة",
  "Custom range": "فترة مخصصة",
  "From": "من",
  "To": "إلى",
  "Apply": "تطبيق",
  "Choose both dates.": "اختر تاريخ البداية والنهاية.",
  "The first day must be before the last day.": "يجب أن يسبق تاريخ البداية تاريخ النهاية.",
  "Choose at most 366 days.": "اختر فترة لا تتجاوز 366 يوماً.",
  "Net sales": "صافي المبيعات",
  "Fulfilled orders": "الطلبات المنفذة",
  "Avg. order value": "متوسط قيمة الطلب",
  "Active customers": "العملاء النشطون",
  "Known customers": "العملاء المعروفون",
  "Tax": "الضريبة",
  "These orders do not name their customers": "لم تُسجّل أسماء العملاء في هذه الطلبات",
  "Not defined without orders": "لا يمكن حسابه دون طلبات",
  "Daily net sales": "صافي المبيعات اليومي",
  "Net sales in 7-day steps": "صافي المبيعات كل سبعة أيام",
  "Sales by region": "المبيعات حسب المنطقة",
  "Net sales by week": "صافي المبيعات حسب الأسبوع",
  "Net sales by month": "صافي المبيعات حسب الشهر",
  "Region not recorded": "المنطقة غير مسجلة",
  "Europe": "أوروبا",
  "Gulf": "الخليج",
  "North Africa": "شمال أفريقيا",
  "EMEA": "أوروبا والشرق الأوسط وأفريقيا",
  "Top products": "المنتجات الأعلى مبيعاً",
  "Top sales days": "أعلى أيام المبيعات",
  "Show all regions": "عرض كل المناطق",
  "View all": "عرض الكل",
  "No fulfilled sales to list in this view.": "لا توجد مبيعات منفذة في هذا العرض.",
  "There is not enough comparable data in this view for a finding.": "لا توجد بيانات كافية للمقارنة في هذا العرض.",
  "Evidence": "الأدلة",
  "Investigate with AI": "تحليل بالذكاء الاصطناعي",
  "Close": "إغلاق",
  "No rows": "لا توجد صفوف",
  "Previous": "السابق",
  "Next": "التالي",
  "Evidence for this view": "أدلة هذا العرض",
  "Reading the evidence again…": "جارٍ تحديث الأدلة…",
  "Figures": "الأرقام",
  "Figure": "المؤشر",
  "This period": "الفترة الحالية",
  "Comparison": "المقارنة",
  "Scope and source": "النطاق والمصدر",
  "Checks": "التحقق",
  "Definitions": "التعريفات",
  "Queries": "الاستعلامات",
  "Source": "المصدر",
  "Measured": "أساس القياس",
  "Period": "الفترة",
  "Compared with": "مقارنة مع",
  "Data covers": "نطاق البيانات",
  "Uploaded files in this period": "الملفات المرفوعة في الفترة",
  "Read at": "وقت القراءة",
  "No data": "لا توجد بيانات",
  "Legend": "مفتاح الرسم",
  "Chart": "رسم بياني",
  "Table": "جدول",
  "Week": "الأسبوع",
  "Date": "التاريخ",
  "Product": "المنتج",
  "Units": "الوحدات",
  "Average": "المتوسط",
  "Change": "التغير",
  "vs": "مقابل",
  "Connectors": "الموصلات",
  "Connectors for this chat": "موصلات هذه المحادثة",
  "Search connectors": "البحث في الموصلات",
  "Sources for this chat": "مصادر هذه المحادثة",
  "No connectors are available.": "لا توجد موصلات متاحة.",
  "Checking connections…": "جارٍ التحقق من الاتصالات…",
  "Some connections could not be checked.": "تعذّر التحقق من بعض الاتصالات.",
  "Manage connectors": "إدارة الموصلات",
  "Company data": "بيانات الشركة",
  "Company documents": "مستندات الشركة",
  "Policies": "السياسات",
  "Verified sales reports": "تقارير المبيعات الموثقة",
  "Web search": "البحث على الويب",
  "Local folders": "المجلدات المحلية",
  "Connect": "اتصال",
  "Reconnect": "إعادة الاتصال",
  "Connected": "متصل",
  "Not connected": "غير متصل",
  "Not linked": "غير مرتبط",
  "Waiting for approval": "بانتظار الموافقة",
  "Choose a site": "اختر موقعاً",
  "Off": "معطل",
  "Set up": "إعداد",
  "Manage": "إدارة",
  "In Consultant": "في المستشار",
  "Workspace": "مساحة العمل",
  "Desktop app": "تطبيق سطح المكتب",
  "Not used here": "غير مستخدم هنا",
  "One source at a time.": "مصدر واحد في كل مرة.",
  "One source at a time. Turn on Consultant to combine sources.": "مصدر واحد في كل مرة. فعّل المستشار للجمع بين المصادر.",
  "Questions about a dashboard view use the sales data only. Remove the view in Ask to use another source.": "تستخدم أسئلة اللوحة بيانات المبيعات فقط. أزل العرض في المحادثة لاستخدام مصدر آخر.",
  "Choose at least one source for the Consultant. Nothing is used in its place.": "اختر مصدراً واحداً على الأقل للمستشار. لن يُستخدم أي مصدر بديل.",
  "Web search query": "عبارة البحث على الويب",
  "Public query (no company, customer or people names, no amounts or links)": "بحث عام دون أسماء شركات أو عملاء أو أشخاص أو مبالغ أو روابط",
  "Without an approved query, nothing is searched.": "لن يُجرى أي بحث دون موافقتك على العبارة.",
  "Approved for the next question only (one search, expires in 10 minutes).": "الموافقة للسؤال التالي فقط (بحث واحد خلال ١٠ دقائق).",
  "Withdraw": "سحب الموافقة",
  "Checking…": "جارٍ التحقق…",
  "Approve this query": "الموافقة على البحث",
};

const months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"];
for (const [i, month] of months.entries()) {
  const name = new Intl.DateTimeFormat("en", {month: "long", timeZone: "UTC"}).format(Date.UTC(2026, i));
  arabic[name] = arabic[name.slice(0, 3)] = month;
}

export function salesArabic(text: string): string {
  if (Object.hasOwn(arabic, text)) return arabic[text] ?? text;
  return text
    .replace(/^The change of every region between the two periods, ranked; the largest (increase|decrease) is shown\. This compares sizes and does not explain the cause\.$/, "رُتّبت المناطق حسب التغير بين الفترتين. توضح المقارنة حجم التغير دون تحديد أسبابه.")
    .replace(/^Currency: (.+) only\. Amounts in other currencies are not converted or added\.$/, "العملة $1 فقط. لا تُحوّل المبالغ بعملات أخرى ولا تُضاف.")
    .replace(/^Company sales dataset · /, "بيانات مبيعات الشركة · ")
    .replace(/^Days add up to net sales/, "مجموع الأيام يطابق صافي المبيعات")
    .replace(/^Regions add up to net sales/, "مجموع المناطق يطابق صافي المبيعات")
    .replace(/ \(comparison\)$/, " (المقارنة)")
    .replace(/^(.+) in (.+) orders against (.+) in (.+) orders$/, "$1 في $2 طلب مقابل $3 في $4 طلب")
    .replace(/^(.+) of (.+) orders have no lines; (.+) differ from their order's net amount$/, "$1 من $2 طلب بلا بنود، و$3 لا تتطابق مع المبلغ الصافي للطلب")
    .replace(/^No fulfilled orders were recorded in (.+)\. This period is covered by the data, so net sales are zero, not missing\.$/, "لم تُسجّل طلبات منفذة في $1. تغطي البيانات هذه الفترة وصافي المبيعات صفر.")
    .replace(/^(.+) is not covered by the data you can access\. That does not mean there were no sales\.$/, "البيانات المتاحة لا تغطي $1. هذا لا يعني عدم وجود مبيعات.")
    .replace(/^Some orders of (.+) do not record a region, so (.+) cannot be compared\.$/, "بعض الطلبات في $1 دون منطقة، لذا لا يمكن إجراء مقارنة لمنطقة $2.")
    .replace(/^(.+) orders of (.+) do not record a region, so they cannot be limited to (.+)\. Show all regions to see this period\.$/, "بيانات المنطقة غير مكتملة في $2. اختر كل المناطق لعرض هذه الفترة.")
    .replace(/^The order lines of (.+) are incomplete$/, "بنود الطلبات في $1 غير مكتملة")
    .replace(/^The product lines of (.+) do not add up to the order amounts\.$/, "لا يتطابق مجموع بنود المنتجات في $1 مع مبالغ الطلبات.")
    .replace(/^Named on (.+) of (.+) orders$/, "سُجلت الأسماء في $1 من أصل $2 طلب")
    .replace(/^The orders of (.+) were recorded without product lines\.$/, "سُجلت طلبات $1 دون تفاصيل المنتجات.")
    .replace(/^(.+) of (.+) orders in (.+) have no product lines, so product totals would be incomplete\.$/, "تفتقد $1 من أصل $2 طلب في $3 تفاصيل المنتجات، لذا ستكون الإجماليات غير مكتملة.")
    .replace(/^(.+) orders do not record a region. They are included in the totals\.$/, "لم تُسجّل المنطقة في $1 طلب. تشمل الإجماليات هذه الطلبات.")
    .replace(/^Everything else on this page shows (.+) only. The other regions stay here for comparison\.$/, "تعرض بقية الصفحة بيانات $1 فقط. تظهر المناطق الأخرى هنا للمقارنة.")
    .replace(/^(.+) had the largest (increase|decrease)$/, (_, region, direction) =>
      `سجّلت ${salesArabic(region)} أكبر ${direction === "increase" ? "ارتفاع" : "انخفاض"}`)
    .replace(/^(.+) net sales (rose|fell) by (.+) against (.+)\. Net sales across all regions (?:rose|fell) by (.+)\.$/,
      (_, region, direction, amount, period, total) =>
        `${direction === "rose" ? "ارتفع" : "انخفض"} صافي مبيعات ${salesArabic(region)} بمقدار ${amount} مقارنةً بـ ${period}، وبمقدار ${total} في جميع المناطق.`)
    .replace(/^(.+) was the top product$/, "المنتج الأعلى مبيعاً هو $1")
    .replace(/^(.+) was the highest sales day$/, "أعلى مبيعات يومية في $1")
    .replace(/^(.+) made up (.+)% of net sales(.*?) in (.+): (.+) of (.+), from (.+) orders?\.$/, "بلغت حصته $2٪ من صافي المبيعات في $4 بواقع $5 من $6 عبر $7 طلب.")
    .replace(/^(.+) made up (.+)% of net sales(.*?) in (.+): (.+) of (.+)\.$/, "$1 يمثّل $2٪ من صافي المبيعات$3 في $4 بواقع $5 من $6.")
    .replace(/\b[A-Z][a-z]+\b/g, word => months.includes(arabic[word] ?? "") ? (arabic[word] ?? word) : word);
}
