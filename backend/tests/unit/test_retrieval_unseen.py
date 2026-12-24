# ruff: noqa: RUF001 - Arabic text; one case a line
"""Plan PR 8, review of de29c3d: cases written after the fixes and run once before anything was
changed for them. Files and rules are made up; nothing calls a model.

First runs. Faithful translations accepted: 23 of 24, 16 of 20, 11 of 12, 10 of 12. Changed
ones refused: 24 of 24, 19 of 20, 12 of 12, 18 of 18. Tables: 19 of 20, 13 of 14, 13 of 23
(the last seven were written with a correction and are not counted).
What they showed was then corrected in general, so they are regression tests from here on, and
no measure of what other wordings would do.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from app.documents import arabic_sources
from tests.unit.table_support import csv_file, excel, planned

FAITHFUL = [
    (
        "يستحق الموظف إجازة سنوية مدتها 21 يومًا بعد إتمام سنة من الخدمة.",
        "An employee is entitled to 21 days of annual leave after completing one year of service.",
    ),
    (
        "يجب إخطار المدير المباشر قبل أسبوعين على الأقل من بدء الإجازة.",
        "The line manager must be notified at least two weeks before the leave starts.",
    ),
    (
        "لا يجوز أن تزيد ساعات العمل الإضافي على 12 ساعة في الأسبوع.",
        "Overtime must not exceed 12 hours a week.",
    ),
    (
        "تُصرف العهدة خلال ثلاثة أيام عمل من تاريخ الموافقة.",
        "The advance is paid within three working days of approval.",
    ),
    (
        "مدة فترة الاختبار ثلاثة أشهر، ويجوز تمديدها لمدة لا تتجاوز ثلاثة أشهر أخرى.",
        "The probation period is three months and may be extended by no more than another three months.",
    ),
    (
        "يُحتفظ بالسجلات المالية لمدة لا تقل عن سبع سنوات.",
        "Financial records are kept for at least seven years.",
    ),
    (
        "إذا تأخر السداد أكثر من 30 يومًا تُطبق غرامة قدرها 2%.",
        "If payment is more than 30 days late, a penalty of 2% applies.",
    ),
    ("يتم الرد على الشكاوى في غضون 48 ساعة.", "Complaints are answered within 48 hours."),
    (
        "الحد الأدنى لعدد عروض الأسعار ثلاثة عروض لأي شراء يزيد على 50,000 جنيه.",
        "At least three quotations are required for any purchase above EGP 50,000.",
    ),
    (
        "يُسمح بالعمل عن بعد يومين في الأسبوع بحد أقصى.",
        "Remote work is allowed two days a week at most.",
    ),
    ("تنتهي صلاحية كلمة المرور كل 90 يومًا.", "The password expires every 90 days."),
    (
        "لا يحق للموظف ترحيل أكثر من خمسة أيام إلى السنة التالية.",
        "An employee may not carry over more than five days to the next year.",
    ),
    ("يجب تسليم الجهاز في موعد أقصاه يوم الخميس.", "The device must be handed in by Thursday."),
    ("تبلغ مدة العقد سنة واحدة قابلة للتجديد.", "The contract term is one year, renewable."),
    ("يُصرف بدل السفر عن كل ليلة بقيمة 1,200 جنيه.", "The travel allowance is EGP 1,200 per night."),
    (
        "لا تُقبل الفواتير بعد مرور 60 يومًا على تاريخها.",
        "Invoices are not accepted after 60 days from their date.",
    ),
    ("تُجرى المراجعة مرة كل ستة أشهر.", "The review is carried out once every six months."),
    (
        "يعود الموظف إلى العمل بعد انتهاء الإجازة بيوم واحد.",
        "The employee returns to work one day after the leave ends.",
    ),
    (
        "إجازة الوضع أربعة أشهر، منها شهر قبل الولادة.",
        "Maternity leave is four months, including one month before the birth.",
    ),
    ("تتراوح مدة التوريد بين أسبوعين وستة أسابيع.", "Delivery takes between two and six weeks."),
    (
        "يلزم الحصول على موافقة المدير العام لأي مبلغ يتجاوز 100 ألف جنيه.",
        "The general manager's approval is required for any amount exceeding EGP 100,000.",
    ),
    (
        "لا يمكن إلغاء الحجز قبل أقل من 24 ساعة من الموعد.",
        "A booking cannot be cancelled less than 24 hours before the appointment.",
    ),
    ("ساعات العمل الرسمية ثماني ساعات يوميًا.", "Official working hours are eight hours a day."),
    ("يستغرق التدريب يومًا ونصف اليوم.", "The training takes a day and a half."),
    (
        "تُجدد الرخصة سنويًا قبل انتهائها بشهر.",
        "The licence is renewed annually, one month before it expires.",
    ),
    (
        "على كل قسم تقديم تقريره الشهري في موعد لا يتجاوز اليوم الخامس من الشهر التالي.",
        "Each department must submit its monthly report no later than the fifth day of the following month.",
    ),
    (
        "تُحسب الإجازة المرضية بأجر كامل لأول 30 يومًا ثم بنصف الأجر لمدة 60 يومًا.",
        "Sick leave is at full pay for the first 30 days and then at half pay for 60 days.",
    ),
    (
        "لا تُحتسب أيام العطل الرسمية ضمن الإجازة.",
        "Public holidays are not counted as part of the leave.",
    ),
    ("يجب ألا يقل عمر المتقدم عن 21 عامًا.", "The applicant must be at least 21 years old."),
    (
        "يستلم الموظف راتبه في آخر يوم من كل شهر.",
        "The employee receives the salary on the last day of each month.",
    ),
    (
        "يُغلق الطلب تلقائيًا إذا لم يُستكمل خلال أسبوع.",
        "The request is closed automatically if it is not completed within a week.",
    ),
    ("مدة الاجتماع ساعة واحدة كحد أقصى.", "The meeting lasts one hour at most."),
    (
        "تُمنح العلاوة لمن أمضى سنتين فأكثر.",
        "The raise is given to those who have completed two years or more.",
    ),
    (
        "سعر الوحدة 15.75 ريالًا والكمية 40 وحدة.",
        "The unit price is SAR 15.75 and the quantity is 40 units.",
    ),
    (
        "يتحمل المورد 60% من التكلفة وتتحمل الشركة 40%.",
        "The supplier bears 60% of the cost and the company 40%.",
    ),
    (
        "لا يجوز الدخول إلى المستودع دون تصريح.",
        "Entry to the warehouse is not allowed without a permit.",
    ),
    ("يُسمح بالتأخير حتى 15 دقيقة.", "A delay of up to 15 minutes is allowed."),
    ("يعمل مركز الدعم على مدار 24 ساعة.", "The support centre operates 24 hours a day."),
    ("تمت الموافقة على الميزانية من قبل مجلس الإدارة.", "The budget was approved by the board."),
    (
        "آخر موعد للتقديم قبل نهاية السنة المالية بثلاثة أشهر.",
        "The deadline for applying is three months before the end of the fiscal year.",
    ),
    (
        "يلتزم الفريق بالرد خلال ساعتين من استلام البلاغ.",
        "The team must respond within two hours of receiving the report.",
    ),
    (
        "يحصل الموظف على يوم راحة واحد بعد كل ستة أيام عمل.",
        "An employee gets one day off after every six working days.",
    ),
    (
        "لا يُصرف البدل إلا بعد مرور ثلاثة أشهر على التعيين.",
        "The allowance is paid only after three months from the appointment.",
    ),
    (
        "تُصرف الرواتب شهريًا في اليوم الأخير من الشهر.",
        "Salaries are paid monthly on the last day of the month.",
    ),
    (
        "يُجرى الجرد السنوي في ديسمبر ويستغرق أسبوعًا.",
        "The annual stocktake takes place in December and takes a week.",
    ),
    (
        "يحق للموظف استراحة لمدة نصف ساعة بعد كل 4 ساعات عمل.",
        "An employee is entitled to a half-hour break after every 4 hours of work.",
    ),
    ("لا تقل مدة الإشعار عن شهر واحد.", "The notice period is at least one month."),
    (
        "يجب ألا تتجاوز مصاريف الإقامة 3,500 جنيه لليلة الواحدة.",
        "Accommodation costs must not exceed EGP 3,500 per night.",
    ),
    (
        "تُعاد المبالغ خلال 10 أيام عمل كحد أقصى.",
        "Amounts are refunded within a maximum of 10 working days.",
    ),
    (
        "يُحال الموظف إلى التقاعد عند بلوغ سن الستين.",
        "An employee retires on reaching the age of sixty.",
    ),
    ("تسري بطاقة الدخول لمدة عامين.", "The access card is valid for two years."),
    (
        "يبدأ الدوام الساعة 9 صباحًا وينتهي الساعة 5 مساءً.",
        "Working hours start at 9 am and end at 5 pm.",
    ),
    ("لا يُسمح بأكثر من ثلاث محاولات.", "No more than three attempts are allowed."),
    (
        "لا يتم تعويض الأضرار الناتجة عن سوء الاستخدام.",
        "Damage caused by misuse is not compensated.",
    ),
    ("تُحفظ التسجيلات 6 أشهر ثم تُحذف.", "Recordings are kept for 6 months and then deleted."),
    (
        "تُمنح ثلاثة أيام للموظفين وخمسة أيام للمديرين.",
        "Three days are granted to employees and five days to managers.",
    ),
    ("يجب ألا يقل الرصيد عن 10 أيام.", "The balance must be at least 10 days."),
    ("لا يُعتد بالطلب إذا قُدّم بعد 14 يومًا.", "A request submitted after 14 days is not considered."),
    ("يُراجع العقد كل سنتين.", "The contract is reviewed every two years."),
    (
        "مدة الإعارة أسبوعان قابلة للتمديد أسبوعًا واحدًا.",
        "The loan period is two weeks, extendable by one week.",
    ),
    (
        "تُغلق البوابة بعد 10 دقائق من عدم النشاط.",
        "The portal closes after 10 minutes of inactivity.",
    ),
    (
        "يُدفع نصف المبلغ مقدمًا والباقي خلال 90 يومًا.",
        "Half of the amount is paid in advance and the rest within 90 days.",
    ),
    ("يحصل الموظف الجديد على 15 يوم عمل إجازة.", "A new employee gets 15 working days of leave."),
    ("تنتهي المهلة قبل يومين من الاجتماع.", "The deadline is two days before the meeting."),
    (
        "لا يُسمح بالزيارة إلا بين الساعة 9 والساعة 12.",
        "Visits are allowed only between 9 and 12 o'clock.",
    ),
    (
        "يُرفع التقرير ربع السنوي خلال 20 يومًا من نهاية الربع.",
        "The quarterly report is submitted within 20 days of the end of the quarter.",
    ),
    (
        "تبلغ الغرامة 1% عن كل أسبوع تأخير وبحد أقصى 10%.",
        "The penalty is 1% for each week of delay, up to 10%.",
    ),
]
CHANGED = [
    (
        "يستحق الموظف إجازة سنوية مدتها 21 يومًا بعد إتمام سنة من الخدمة.",
        "An employee is entitled to 21 days of annual leave after completing one month of service.",
    ),
    (
        "يجب إخطار المدير المباشر قبل أسبوعين على الأقل من بدء الإجازة.",
        "The line manager must be notified at most two weeks before the leave starts.",
    ),
    (
        "يجب إخطار المدير المباشر قبل أسبوعين على الأقل من بدء الإجازة.",
        "The line manager must be notified at least two weeks after the leave starts.",
    ),
    (
        "لا يجوز أن تزيد ساعات العمل الإضافي على 12 ساعة في الأسبوع.",
        "Overtime must not exceed 12 hours a month.",
    ),
    (
        "تُصرف العهدة خلال ثلاثة أيام عمل من تاريخ الموافقة.",
        "The advance is paid within three working weeks of approval.",
    ),
    (
        "تُصرف العهدة خلال ثلاثة أيام عمل من تاريخ الموافقة.",
        "The advance is paid within three hours of approval.",
    ),
    (
        "مدة فترة الاختبار ثلاثة أشهر، ويجوز تمديدها لمدة لا تتجاوز شهرين.",
        "The probation period is two months and may be extended by no more than three months.",
    ),
    (
        "يُحتفظ بالسجلات المالية لمدة لا تقل عن سبع سنوات.",
        "Financial records are kept for no more than seven years.",
    ),
    (
        "يُحتفظ بالسجلات المالية لمدة لا تقل عن سبع سنوات.",
        "Financial records are kept for seven years.",
    ),
    (
        "إذا تأخر السداد أكثر من 30 يومًا تُطبق غرامة قدرها 2%.",
        "If payment is less than 30 days late, a penalty of 2% applies.",
    ),
    ("يتم الرد على الشكاوى في غضون 48 ساعة.", "Complaints are answered within 48 days."),
    ("تنتهي صلاحية كلمة المرور كل 90 يومًا.", "The password expires every 90 minutes."),
    (
        "لا يحق للموظف ترحيل أكثر من خمسة أيام إلى السنة التالية.",
        "An employee may carry over more than five days to the next year.",
    ),
    (
        "لا يحق للموظف ترحيل أكثر من خمسة أيام إلى السنة التالية.",
        "An employee may not carry over more than five days to the next month.",
    ),
    ("تبلغ مدة العقد سنة واحدة قابلة للتجديد.", "The contract term is one month, renewable."),
    ("يُصرف بدل السفر عن كل ليلة بقيمة 1,200 جنيه.", "The travel allowance is EGP 1,200 per week."),
    (
        "لا تُقبل الفواتير بعد مرور 60 يومًا على تاريخها.",
        "Invoices are not accepted before 60 days from their date.",
    ),
    ("تُجرى المراجعة مرة كل ستة أشهر.", "The review is carried out once every six weeks."),
    (
        "إجازة الوضع أربعة أشهر، منها شهر قبل الولادة.",
        "Maternity leave is four months, including one month after the birth.",
    ),
    (
        "إجازة الوضع أربعة أشهر، منها أسبوع قبل الولادة.",
        "Maternity leave is four weeks, including one month before the birth.",
    ),
    ("تتراوح مدة التوريد بين أسبوعين وستة أسابيع.", "Delivery takes between two and six months."),
    ("ساعات العمل الرسمية ثماني ساعات يوميًا.", "Official working hours are eight hours a week."),
    (
        "لا يمكن إلغاء الحجز قبل أقل من 24 ساعة من الموعد.",
        "A booking cannot be cancelled more than 24 hours before the appointment.",
    ),
    ("يستغرق التدريب يومًا ونصف اليوم.", "The training takes an hour and a half."),
    (
        "تُجدد الرخصة سنويًا قبل انتهائها بشهر.",
        "The licence is renewed monthly, one year before it expires.",
    ),
    (
        "تُجدد الرخصة سنويًا قبل انتهائها بشهر.",
        "The licence is renewed annually, one week before it expires.",
    ),
    (
        "على كل قسم تقديم تقريره في موعد لا يتجاوز اليوم الخامس من الشهر التالي.",
        "Each department must submit its report no later than the tenth day of the following month.",
    ),
    (
        "تُحسب الإجازة المرضية بأجر كامل لأول 30 يومًا ثم بنصف الأجر لمدة 60 يومًا.",
        "Sick leave is at full pay for the first 60 days and then at half pay for 30 days.",
    ),
    ("يجب ألا يقل عمر المتقدم عن 21 عامًا.", "The applicant must be under 21 years old."),
    ("مدة الاجتماع ساعة واحدة كحد أقصى.", "The meeting lasts one day at most."),
    ("مدة الاجتماع ساعة واحدة كحد أقصى.", "The meeting lasts at least one hour."),
    (
        "تُمنح العلاوة لمن أمضى سنتين فأكثر.",
        "The raise is given to those who have completed less than two years.",
    ),
    (
        "سعر الوحدة 15.75 ريالًا والكمية 40 وحدة.",
        "The unit price is SAR 40 and the quantity is 15.75 units.",
    ),
    (
        "يتحمل المورد 60% من التكلفة وتتحمل الشركة 40%.",
        "The supplier bears 40% of the cost and the company 60%.",
    ),
    (
        "لا يجوز الدخول إلى المستودع دون تصريح.",
        "Entry to the warehouse is allowed without a permit.",
    ),
    ("يُسمح بالتأخير حتى 15 دقيقة.", "A delay of up to 15 hours is allowed."),
    ("يُسمح بالتأخير حتى 15 دقيقة.", "A delay of more than 15 minutes is allowed."),
    (
        "يشترط خبرة لا تقل عن خمس سنوات وعمر لا يزيد على 45 سنة.",
        "No more than five years of experience and an age of at least 45 years are required.",
    ),
    (
        "يلتزم الفريق بالرد خلال ساعتين من استلام البلاغ.",
        "The team must respond within two days of receiving the report.",
    ),
    (
        "يحصل الموظف على يوم راحة واحد بعد كل ستة أيام عمل.",
        "An employee gets one month off after every six working days.",
    ),
    (
        "آخر موعد للتقديم قبل نهاية السنة بثلاثة أشهر.",
        "The deadline for applying is three months after the end of the year.",
    ),
    (
        "تُخصم ثلاثة أيام من الراتب عن كل يوم غياب.",
        "Three hours of pay are deducted for each day of absence.",
    ),
    (
        "الدفعة الأولى بعد شهر والثانية بعد سنة.",
        "The first payment is after a year and the second after a month.",
    ),
    (
        "الاستئناف خلال عشرة أيام، والتنفيذ خلال عشرة أسابيع.",
        "Appeal within ten weeks; enforcement within ten days.",
    ),
    (
        "تُصرف الرواتب شهريًا في اليوم الأخير من الشهر.",
        "Salaries are paid weekly on the last day of the month.",
    ),
    (
        "يُجرى الجرد السنوي في ديسمبر ويستغرق أسبوعًا.",
        "The weekly stocktake takes place in December and takes a year.",
    ),
    (
        "يحق للموظف استراحة لمدة نصف ساعة بعد كل 4 ساعات عمل.",
        "An employee is entitled to a one-hour break after every 4 hours of work.",
    ),
    ("لا تقل مدة الإشعار عن شهر واحد.", "The notice period is less than one month."),
    ("لا تقل مدة الإشعار عن شهر واحد.", "The notice period is at least one day."),
    (
        "يجب ألا تتجاوز مصاريف الإقامة 3,500 جنيه لليلة الواحدة.",
        "Accommodation costs must exceed EGP 3,500 per night.",
    ),
    (
        "يجب ألا تتجاوز مصاريف الإقامة 3,500 جنيه لليلة الواحدة.",
        "Accommodation costs must not exceed EGP 3,500 per month.",
    ),
    (
        "تُعاد المبالغ خلال 10 أيام عمل كحد أقصى.",
        "Amounts are refunded after a minimum of 10 working days.",
    ),
    ("تسري بطاقة الدخول لمدة عامين.", "The access card is valid for two months."),
    ("لا يُسمح بأكثر من ثلاث محاولات.", "At least three attempts are allowed."),
    (
        "تُحفظ التسجيلات 6 أشهر ثم تُحذف بعد 3 أيام.",
        "Recordings are kept for 3 months and deleted after 6 days.",
    ),
    ("تُحفظ التسجيلات 6 أشهر ثم تُحذف.", "Recordings are kept for 6 years and then deleted."),
    (
        "تُمنح ثلاثة أيام للموظفين وخمسة أيام للمديرين.",
        "Five days are granted to employees and three days to managers.",
    ),
    (
        "تُمنح ثلاثة أيام للموظفين وخمسة أسابيع للمديرين.",
        "Three weeks are granted to employees and five days to managers.",
    ),
    ("يجب ألا يقل الرصيد عن 10 أيام.", "The balance must not exceed 10 days."),
    (
        "لا يُعتد بالطلب إذا قُدّم بعد 14 يومًا.",
        "A request submitted before 14 days is not considered.",
    ),
    ("لا يُعتد بالطلب إذا قُدّم بعد 14 يومًا.", "A request submitted after 14 days is considered."),
    ("يُراجع العقد كل سنتين.", "The contract is reviewed every two months."),
    ("يُراجع العقد كل سنتين.", "The contract is reviewed every year."),
    (
        "مدة الإعارة أسبوعان قابلة للتمديد أسبوعًا واحدًا.",
        "The loan period is two weeks, extendable by one day.",
    ),
    ("مدة الإعارة أسبوعان.", "The loan period is two days."),
    ("تُغلق البوابة بعد 10 دقائق من عدم النشاط.", "The portal closes after 10 hours of inactivity."),
    ("يحصل الموظف الجديد على 15 يوم عمل إجازة.", "A new employee gets 15 weeks of leave."),
    ("تنتهي المهلة قبل يومين من الاجتماع.", "The deadline is two days after the meeting."),
    ("تنتهي المهلة قبل يومين من الاجتماع.", "The deadline is one day before the meeting."),
    (
        "تبلغ الغرامة 1% عن كل أسبوع تأخير وبحد أقصى 10%.",
        "The penalty is 1% for each day of delay, up to 10%.",
    ),
    (
        "تبلغ الغرامة 1% عن كل أسبوع تأخير وبحد أقصى 10%.",
        "The penalty is 1% for each week of delay, at least 10%.",
    ),
    ("إجازة يوم.", "A year of leave."),
    ("خلال أشهر.", "Within weeks."),
    ("صلاحية التصريح عام واحد.", "The permit is valid for one week."),
]
# Right, and still refused: the English leaves the unit of the second number to the reader.
TOO_CAREFUL = [
    (
        "يشترط خبرة لا تقل عن خمس سنوات وعمر لا يزيد على 45 سنة.",
        "At least five years of experience and an age of no more than 45 are required.",
    ),
]


@pytest.mark.parametrize(("arabic", "english"), FAITHFUL)
def test_a_faithful_translation_is_accepted(arabic: str, english: str) -> None:
    assert arabic_sources.changed(arabic, english) is None


@pytest.mark.parametrize(("arabic", "english"), CHANGED)
def test_a_changed_rule_is_refused(arabic: str, english: str) -> None:
    assert arabic_sources.changed(arabic, english) is not None


@pytest.mark.parametrize(("arabic", "english"), TOO_CAREFUL)
def test_what_is_left_open_is_asked_for_again(arabic: str, english: str) -> None:
    assert arabic_sources.changed(arabic, english) == "units_changed"


# (name, rows, what the answer says; "" when nothing may be added up)
TABLES: list[tuple[str, Sequence[Sequence[str]], str]] = [
    (
        "roofing",
        [
            ["Site", "Trade", "Cost"],
            ["A", "Roof", "1,200.50"],
            ["A", "Walls", "799.50"],
            ["A", "Sub Total", "2,000.00"],
            ["B", "Roof", "300"],
            ["B", "Sub Total", "300"],
            ["Grand Totals", "", "2,300.00"],
        ],
        "2,300.00 (all 3 rows)",
    ),
    (
        "site-total-label",
        [
            ["Site", "Trade", "Cost"],
            ["A", "Roof", "100"],
            ["A", "Walls", "50"],
            ["Site A total", "", "150"],
            ["B", "Roof", "30"],
            ["Site B total", "", "30"],
            ["All sites total", "", "180"],
        ],
        "180 (all 3 rows)",
    ),
    (
        "credit",
        [
            ["Site", "Trade", "Cost"],
            ["A", "Roof", "(USD 40)"],
            ["A", "Walls", "USD 100"],
            ["Total", "", "USD 60"],
        ],
        "USD 60 (all 2 rows)",
    ),
    (
        "minus-credit",
        [
            ["Site", "Trade", "Cost"],
            ["A", "Roof", "(-40.25)"],
            ["A", "Walls", "100"],
            ["Total", "", "59.75"],
        ],
        "59.75 (all 2 rows)",
    ),
    (
        "two-sections,-currency-differs",
        [
            ["Site", "Trade", "Cost", "Currency"],
            ["A", "Roof", "100", "USD"],
            ["A", "Subtotal", "100", "USD"],
            ["B", "Roof", "70", "EGP"],
            ["B", "Subtotal", "70", "EGP"],
        ],
        "EGP 70",
    ),
    (
        "hidden-group",
        [
            ["Site", "Trade", "Cost"],
            ["A", "Roof", "100"],
            ["B", "Subtotal", "70"],
            ["C", "Roof", "5"],
        ],
        "",
    ),
    (
        "million-header",
        [["Trade", "Cost EGP mn"], ["Roof", "1.25"], ["Walls", "0.75"]],
        "EGP 2,000,000",
    ),
    (
        "thousands-arabic-digits",
        [["Trade", "Cost (EGP thousands)"], ["Roof", "١٬٢٥٠"], ["Walls", "٧٥٠٫٥"]],
        "EGP 2,000,500",
    ),
    (
        "euro-commas",
        [["Trade", "Cost (EUR)"], ["Roof", "1.250,75"], ["Walls", "749,25"]],
        "EUR 2,000.00",
    ),
    ("broken-group", [["Trade", "Cost"], ["Roof", "1 25"], ["Walls", "75"], ["Doors", "5"]], ""),
    (
        "total-in-type-column",
        [
            ["Trade", "Type", "Cost"],
            ["Roof", "Labour", "10"],
            ["Walls", "Labour", "5"],
            ["Roof", "Total", "15"],
        ],
        "",
    ),
    (
        "total-type-col-proper",
        [
            ["Trade", "Type", "Cost"],
            ["Roof", "Labour", "10"],
            ["Roof", "Material", "5"],
            ["Roof", "Total", "15"],
            ["Walls", "Labour", "4"],
        ],
        "19 (all 3 rows)",
    ),
    (
        "mixed-total",
        [["Trade", "Cost"], ["Roof", "USD 10"], ["Walls", "EUR 5"], ["Total", "USD 15"]],
        "USD 10",
    ),
    (
        "percent-complete-total",
        [["Trade", "Cost"], ["Total station", "900"], ["Tripod", "100"]],
        "",
    ),
    (
        "sum-row",
        [["Trade", "Cost"], ["Roof", "9"], ["Walls", "1"], ["Sum", "10"]],
        "10 (all 2 rows)",
    ),
    (
        "total-twice",
        [["Trade", "Cost"], ["Roof", "9"], ["Walls", "1"], ["Total", "10"], ["Total", "10"]],
        "10 (all 2 rows)",
    ),
    (
        "arabic-sum",
        [["البند", "Cost"], ["سقف", "9"], ["جدران", "1"], ["المجموع", "10"]],
        "10 (all 2 rows)",
    ),
    (
        "arabic-group",
        [
            ["القسم", "البند", "Cost"],
            ["المالية", "سقف", "9"],
            ["المالية", "جدران", "1"],
            ["مجموع المالية", "", "10"],
            ["التقنية", "أبواب", "5"],
        ],
        "15 (all 3 rows)",
    ),
    (
        "vat-rows",
        [["Trade", "Cost"], ["Roof", "100"], ["Subtotal", "100"], ["VAT", "14"], ["Total", "114"]],
        "114 (all 2 rows)",
    ),
    ("empty-last", [["Trade", "Cost"], ["Roof", "100"], ["Walls", "14"], ["", "114"]], ""),
    (
        "three-levels,-blank-groups",
        [
            ["Zone", "Site", "Trade", "Cost"],
            ["N", "A", "Roof", "1"],
            ["", "", "Walls", "2"],
            ["", "A total", "", "3"],
            ["", "B", "Roof", "4"],
            ["", "B total", "", "4"],
            ["N total", "", "", "7"],
            ["S", "C", "Roof", "5"],
            ["", "C total", "", "5"],
            ["S total", "", "", "5"],
            ["Total", "", "", "12"],
        ],
        "12 (all 4 rows)",
    ),
    (
        "wrong-unit-subtotal",
        [
            ["Site", "Trade", "Cost"],
            ["A", "Roof", "USD 10"],
            ["A", "Subtotal", "EUR 10"],
            ["B", "Roof", "USD 5"],
        ],
        "",
    ),
    ("average-row", [["Trade", "Cost"], ["Roof", "4"], ["Walls", "6"], ["Average cost", "5"]], ""),
    ("average-label-pure", [["Trade", "Cost"], ["Roof", "4"], ["Walls", "6"], ["Mean", "5"]], ""),
    (
        "subtotal-negative",
        [
            ["Site", "Trade", "Cost"],
            ["A", "Roof", "-4"],
            ["A", "Walls", "-6"],
            ["A", "Subtotal", "-10"],
            ["B", "Roof", "10"],
            ["Total", "", "0"],
        ],
        "0 (all 3 rows)",
    ),
    (
        "total-before-discount",
        [
            ["Trade", "Cost"],
            ["Roof", "100"],
            ["Total before discount", "100"],
            ["Discount", "-10"],
            ["Total", "90"],
        ],
        "",
    ),
    (
        "notes-total",
        [["Trade", "Notes", "Cost"], ["Roof", "total replacement", "9"], ["Walls", "", "1"]],
        "10 (all 2 rows)",
    ),
    (
        "subtotal-without-group-between",
        [
            ["Trade", "Cost"],
            ["Roof", "3"],
            ["Walls", "2"],
            ["Subtotal", "5"],
            ["Doors", "4"],
            ["Paint", "1"],
            ["Subtotal", "5"],
        ],
        "10 (all 4 rows)",
    ),
    (
        "scale-in-currency-col",
        [
            ["Trade", "Cost", "Currency"],
            ["Roof", "3", "USD thousands"],
            ["Walls", "2", "USD thousands"],
        ],
        "",
    ),
    ("lakh", [["Trade", "Cost (INR lakh)"], ["Roof", "3"], ["Walls", "2.5"]], "INR 550,000"),
    (
        "usd-and-k-cells",
        [["Trade", "Cost (USD)"], ["Roof", "3k"], ["Walls", "2"], ["Doors", "4"]],
        "",
    ),
    ("all-same-item", [["Trade", "Cost"], ["Total", "5"], ["Roof", "5"]], "5 (1 row)"),
    (
        "department-costs",
        [
            ["Department", "Item", "Cost"],
            ["HR", "Pen", "10"],
            ["HR", "Book", "5"],
            ["HR subtotal (USD)", "", "USD 15"],
            ["IT", "Router", "20"],
        ],
        "35 (all 3 rows)",
    ),
    (
        "arabic-nested",
        [
            ["المنطقة", "القسم", "البند", "Cost"],
            ["الشمال", "المالية", "أقلام", "10"],
            ["الشمال", "المالية", "كتب", "5"],
            ["الشمال", "إجمالي المالية", "", "15"],
            ["الشمال", "التقنية", "موجه", "20"],
            ["الشمال", "إجمالي التقنية", "", "20"],
            ["إجمالي الشمال", "", "", "35"],
            ["الإجمالي العام", "", "", "35"],
        ],
        "35 (all 3 rows)",
    ),
    ("open-bracket", [["Item", "Cost"], ["Part 0", "(10.00"], ["Part 1", "25"]], ""),
    ("trailing-minus", [["Item", "Cost"], ["Part 0", "10-"], ["Part 1", "25"]], ""),
    ("double-minus", [["Item", "Cost"], ["Part 0", "--10"], ["Part 1", "25"]], ""),
    ("indian-groups", [["Item", "Cost"], ["Part 0", "1,23,456"], ["Part 1", "4"]], ""),
    ("two-dots", [["Item", "Cost"], ["Part 0", "1,234.5.6"], ["Part 1", "4"]], ""),
    ("bad-arabic-group", [["Item", "Cost"], ["Part 0", "١٢٬٣٤"], ["Part 1", "4"]], ""),
    ("credit-mark", [["Item", "Cost"], ["Part 0", "10.00 CR"], ["Part 1", "4"]], ""),
    ("USusd", [["Item", "Cost"], ["Part 0", "US$ 10"], ["Part 1", "US$ 4"]], "USD 14"),
    ("LE-header", [["Item", "Cost (LE)"], ["Part 0", "10"], ["Part 1", "4"]], "EGP 14"),
    ("arabic-pound", [["Item", "Cost"], ["Part 0", "10 ج.م"], ["Part 1", "4 ج.م"]], "EGP 14"),
    ("riyal-header", [["Item", "Cost (ر.س)"], ["Part 0", "10"], ["Part 1", "4"]], "SAR 14"),
    ("usd'000", [["Item", "Cost USD'000"], ["Part 0", "10"], ["Part 1", "4"]], "USD 14,000"),
    ("usd-000s", [["Item", "Cost ($000s)"], ["Part 0", "10"], ["Part 1", "4"]], "USD 14,000"),
    ("EGP-K", [["Item", "Cost (EGP K)"], ["Part 0", "10.5"], ["Part 1", "4"]], "EGP 14,500"),
    (
        "arabic-thousands",
        [["Item", "Cost (بالألف جنيه)"], ["Part 0", "١٠"], ["Part 1", "٤"]],
        "EGP 14,000",
    ),
    (
        "many-decimals",
        [
            ["Item", "Cost"],
            ["Part 0", "0.123456789012345678901"],
            ["Part 1", "0.000000000000000000001"],
        ],
        "0.123456789012345678902",
    ),
    (
        "large",
        [["Item", "Cost"], ["Part 0", "9,999,999,999,999,999.99"], ["Part 1", "0.01"]],
        "10,000,000,000,000,000.00",
    ),
    (
        "carried-forward",
        [["Item", "Cost"], ["Pen", "10"], ["Book", "5"], ["Carried forward", "15"], ["Desk", "20"]],
        "",
    ),
    (
        "brought-forward-ar",
        [["Item", "Cost"], ["قلم", "10"], ["كتاب", "5"], ["الرصيد المرحل", "15"], ["مكتب", "20"]],
        "",
    ),
    (
        "total-in-third-label-col",
        [
            ["Div", "Dept", "Item", "Cost"],
            ["X", "HR", "Pen", "10"],
            ["X", "HR", "Book", "5"],
            ["X", "HR", "TOTAL", "15"],
            ["X", "IT", "Router", "20"],
            ["X", "IT", "TOTAL", "20"],
            ["X", "TOTAL", "", "35"],
        ],
        "35 (all 3 rows)",
    ),
    (
        "ar-subtotal-second-col",
        [
            ["القسم", "البند", "Cost"],
            ["أ", "قلم", "10"],
            ["أ", "كتاب", "5"],
            ["أ", "إجمالي فرعي", "15"],
            ["ب", "مكتب", "20"],
        ],
        "35 (all 3 rows)",
    ),
    (
        "total-usd-over-egp",
        [
            ["Item", "Cost", "Currency"],
            ["Pen", "10", "EGP"],
            ["Book", "5", "EGP"],
            ["Grand total", "15", "USD"],
        ],
        "EGP 15",
    ),
    ("item-total-quality", [["Item", "Cost"], ["Total quality training", "10"], ["Book", "5"]], ""),
    (
        "insurance-amount",
        [["البند", "Cost"], ["مبلغ التأمين", "10"], ["كتاب", "5"]],
        "15 (all 2 rows)",
    ),
    ("previous-order", [["البند", "Cost"], ["طلب سابق", "10"], ["كتاب", "5"]], "15 (all 2 rows)"),
    ("opening-balance", [["Item", "Cost"], ["Opening balance", "10"], ["Book", "5"]], ""),
    ("balance-bf", [["Item", "Cost"], ["Pen", "10"], ["Balance b/f", "10"], ["Book", "5"]], ""),
    ("ar-moved", [["البند", "Cost"], ["قلم", "10"], ["المبلغ المنقول", "10"], ["كتاب", "5"]], ""),
    (
        "new-balance-shoes",
        [["Item", "Cost"], ["New Balance shoes", "10"], ["Book", "5"]],
        "15 (all 2 rows)",
    ),
    ("le-name", [["Item", "Cost"], ["Le Bistro lunch", "10"], ["Book", "5"]], "15 (all 2 rows)"),
]


@pytest.mark.parametrize(("rows", "want"), [t[1:] for t in TABLES], ids=[t[0] for t in TABLES])
def test_a_table_is_added_up_once_or_refused(
    monkeypatch: pytest.MonkeyPatch, rows: Sequence[Sequence[str]], want: str
) -> None:
    question = "What is the total cost in the file?"
    for file in (csv_file("Report", rows), excel("Report", {"S": rows})):
        plan = planned(monkeypatch, question, file)
        assert plan is not None
        if not want:
            assert plan.refusal is not None and not plan.statements
            continue
        assert want in " ".join(s.text for s in plan.statements)
