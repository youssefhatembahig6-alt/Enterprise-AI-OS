"""What a document says about a sales target beside the line that states it.

"The net sales target for Q1 2025 is USD 1,000,000" is the target of the whole company for the
whole quarter only when nothing around it says otherwise: an amount per month, a section about
one region, a heading, a sentence that takes it back. ``doubt`` reads the line, the document's
title and headings, the sentences beside the line and every other sentence about the same
target. When one of them makes it something else, or may, it says which, and nothing is compared.
Nothing is multiplied, divided or guessed here.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from app.consultant import authority, dates
from app.consultant.amounts import MONEY, parse_money
from app.consultant.words import ARABIC, arabic, cue, leftover, plain
from app.reporting.contracts import Period

# Another length of time; a part of the company; not (or no longer) approved; not net sales; a
# sentence about it that these rules cannot place; the document could not be read whole.
Why = Literal["rate", "part", "status", "measure", "unclear", "unread", "range"]
Named = Literal["none", "this", "last", "other"]


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# -- the words of a target of the whole company ---------------------------------------------------

_PLAIN = _words(
    """
    the an of for to in on at by is are was were be been has have had our we us its it this that
    these those as and with from will shall also itself net sales sale revenue revenues turnover
    target targets goal goals quota quotas amount amounts figure figures value total totals overall
    company companies business firm group organisation organization whole entire full corporate
    wide board approved official final confirmed agreed adopted set sets executive management
    committee directors usd eur egp gbp sar aed kwd qar dollars euros million thousand billion bn
    fiscal financial calendar annual yearly quarterly monthly daily weekly half year quarter month
    period dated equal equals equivalent vat
    من في علي الي عن هو هي هذا هذه ان قدره قدرها بقيمه يبلغ تبلغ صافي مبيعات ايرادات مستهدف
    مستهدفات هدف اهداف مبلغ اجمالي شركه مجموعه كامل كلها كله باكملها معتمد معتمده رسمي نهائي مجلس
    اداره اعتمد اعتمدت حدد حددت دولار دولارا يورو جنيه
    ريال درهم مليون الف سنوي سنويه شهري شهريه يومي اسبوعي
    ربع نصف سنه عام شهر يوم فتره ماليه مالي خلال تم وقد كما
    """
)
# A title or a heading may hold these too. Any other word in one ("Gulf", "Wholesale") may limit
# what is under it.
_HEADING = _PLAIN | _words(
    """
    fy plan plans planning strategy strategic budget budgets commercial operations operational
    performance results result report reports review reviews summary overview introduction
    background purpose objective objectives aim aims key highlights kpi kpis metrics numbers data
    resolution resolutions decision decisions minutes meeting memo memorandum circular notice
    letter statement announcement outlook growth policy policies guideline guidelines management
    leadership department departmental team finance office chief ceo cfo revised updated new
    current version rev annex appendix section chapter part page table document file copy note
    notes general main internal confidential status date details approval level
    first second third fourth january february march april may june july august september october
    november december jan feb mar apr jun jul aug sep sept oct nov dec
    خطه خطط تقرير تقارير مذكره قرار قرارات محضر اجتماع ميزانيه موازنه استراتيجيه تجاريه تجاري
    ملخص مقدمه اداء نتائج مؤشرات سياسه سياسات عامه وثيقه مستند قسم ملحق جدول تفاصيل اعمال نمو
    no number رقم محدثه محدث معدله جديده اول ثاني
    ثالث رابع يناير فبراير مارس ابريل مايو يونيو يوليو اغسطس
    سبتمبر اكتوبر نوفمبر ديسمبر
    """
)
_PEOPLE = _words(
    "director manager head officer president chair chairman chairwoman ceo cfo coo mr ms "
    "mrs dr monday tuesday wednesday thursday friday saturday sunday"
)

# What is commonly said of a target without changing it: who approved it, how it compares, how
# hard it is and what is done to reach it. A sentence about the target that says anything else is
# not understood, and then the target is not compared.
_FAMILIAR = _HEADING | _PEOPLE | _words(
    """
    approve approves approving agree agrees adopt endorsed signed sign signs announced announce
    published communicated presented shared share shares issued fixed decided unanimously formally
    officially jointly progress against regularly closely often every each week weeks days months
    quarters years higher lower more less than last previous prior same compared compares above
    below increase up down highest ever far nearly almost about roughly around over ambitious
    realistic achievable challenging demanding high modest reasonable firm clear important single
    one difficult hard tough reach reaching reached possible confident believe expect expects
    expected meet meets meeting met hit hitting achieve achieving achieved exceed exceeding beat
    deliver delivering success successful steady strong work working effort efforts needs need
    requires require takes take everyone everybody people job responsibility responsible
    accountable owner owners owned own owns together commitment committed supports support based
    rests rest demand experience bonus bonuses depend depends reward rewards incentives goes go
    towards toward contribute contributes contribution remains remain stays stay unchanged valid
    force effect effective until start starts begin begins run runs end ends apply applies cover
    covers include includes including relate relates refer refers count counts we they he she you
    your their them i who which what where when how because so since also again still just even
    very both here there chart details detail explained explain explains see shown show shows
    during within through between then now do does can could must may would should make makes
    made get us but or colleagues teams managers manager staff employees unanimous sold
    earned following stated states state described describes given below
    وافق وافقت موافقه اقر اقرت وضع وضعت وضعه جميع كل كافه يشمل تشمل يغطي تغطي ينطبق تنطبق يسري
    تسري ساري نسعي نعمل تحقيق تحقيقه نحقق حققنا الوصول وصول بلوغ يتطلب تتطلب يحتاج تحتاج جهد جهود
    عمل فريق فرق مسوول مسووليه طموح واقعي اعلي اكبر اكثر اقل ماضي سابق مقارنه مقابل بنسبه يعتمد
    علي عليه به له فيه منه ايضا بعد قبل منذ حتي بين مدير مديرون موظفين موظفون جميعنا نحن لدينا
    اسبوع ايام اشهر شهور سنوات التقدم تقدم نحو هدفنا واضح مهم ثابت كما هي ما زال لا يزال ساريا
    """
) - {"علي"}  # fmt: skip

_PARTS = (
    r"regions?|countries|branches|stores|markets?|territories|channels|segments|divisions|"
    r"subsidiaries|(?:business )?units|departments|teams|products?(?: lines)?|services|brands|"
    r"categories|customers?|clients|accounts|offices|sites|sales|sectors|areas|locations"
)
_ONE_PART = (
    r"region|country|branch|store|market|territory|channel|segment|division|subsidiary|unit|"
    r"department|team|product|service|brand|category|customer|client|account|office|site|sector"
)
_AR_PARTS = ("مناطق", "فروع", "دول", "اسواق", "منتجات", "عملاء", "قنوات", "قطاعات", "وحدات",
             "اقسام", "خدمات", "ادارات", "مبيعات")  # fmt: skip
# "All regions", "company-wide": the whole of it, which is what the sales are.
_WHOLE = re.compile(
    r"\b(?:company|group|business|firm|organi[sz]ation|enterprise)[- ]?wide\b"
    r"|\b(?:the )?(?:whole|entire|total|overall)(?: of the)? "
    r"(?:company|group|business|firm|organi[sz]ation|enterprise)\b"
    r"|\b(?:company|group|business|firm) as a whole\b|\bwithout exceptions?\b"
    rf"|\b(?<=covers )every (?:sales )?(?:{_ONE_PART})(?:(?:, and |, | and )(?:every "
    rf")?(?:{_ONE_PART}))*\b"
    rf"|\b(?:all|every one)(?: of)?(?: the| our| its)?(?: sales| company)? (?:{_PARTS})"
    rf"(?:(?:, and |, | and )(?:all )?(?:our |its )?(?:{_PARTS}))*\b"
    rf"|(?<!\w)(?:و|ل|ب|علي )?(?:جميع|كل|كافه)\s+(?:ال)?(?:{'|'.join(_AR_PARTS)})"
    rf"(?:\s+وال(?:{'|'.join(_AR_PARTS)}))*(?!\w)"
)

# -- how often ------------------------------------------------------------------------------------

_UNIT_DAYS = {"day": (1, 1), "week": (7, 7), "month": (28, 31), "quarter": (89, 92),
              "half": (181, 184), "year": (365, 366)}  # fmt: skip
_UNIT = {
    "daily": "day", "diem": "day", "weekly": "week", "monthly": "month", "quarterly": "quarter",
    "annual": "year", "annually": "year", "yearly": "year", "annum": "year", "a": "year",
    "m": "month", "biannual": "half", "biannually": "half", "semiannual": "half",
    "يوم": "day", "يومي": "day", "اسبوع": "week", "اسبوعي": "week", "شهر": "month",
    "شهري": "month", "ربع": "quarter", "فصلي": "quarter", "نصف": "half", "سنه": "year",
    "عام": "year", "سنوي": "year",
}  # fmt: skip
_TIME = r"calendar |fiscal |financial |working |business |trading |single |full |whole "
_PER = re.compile(
    rf"(?:\b(?:per|each|every|an?)\s+|/\s*)(?:{_TIME})?(?P<u>day|week|month|quarter|half|year|"
    rf"annum|"
    r"diem)(?:ly)?\b(?!\s+(?:ago|earlier|before|later|after|on year))"
    r"|\bp\. ?(?P<p>[am])\.?(?!\w)"
    r"|\b(?P<w>daily|weekly|monthly|quarterly|annual(?:ly)?|yearly|bi-?annual(?:ly)?|"
    r"semi-?annual)\b"
    r"|(?<!\w)(?:كل|لكل|عن كل|في ال|بال|في كل)\s?(?P<a>يوم|اسبوع|شهر|ربع|سنه|عام)(?!\w)"
    r"|(?<!\w)[وفبلك]{0,2}(?:ال)?(?P<r>ربع|نصف)\s+(?:ال)?سنوي(?:\u0627|\u0647)?(?!\w)"
    r"|(?<!\w)[وفبلك]{0,2}(?:ال)?(?P<b>يومي|اسبوعي|شهري|فصلي|سنوي)(?:\u0627|\u0647)?(?!\w)"
)
_FOR_THE = re.compile(
    rf"\bfor the (?:{_TIME})?(?P<u>day|week|month|quarter|half|year)\b(?!\s+(?:of|to|ending))"
)
_AVERAGE = cue(r"averages?|averaged|mean|run[- ]?rate|pro[- ]?rata|prorated|instal?ments?",
               "متوسط", "بمتوسط", "معدل", "بمعدل", "المعدل")  # fmt: skip
_PER_OTHER = re.compile(r"\b(?:per|each|every)\b|(?<!\w)لكل(?!\w)")
_AS_PER = re.compile(r"\b(?:as )?per (?:the|our|its|this)\b|\b(?:each|every)(?:one| other)\b")
_THOUSANDS = re.compile(
    r"\b(?:in|usd|eur|egp|gbp|sar|aed|kwd|qar) ?\(?(?:'?000s?\b|thousands?\b|millions?\b)|'000"
    r"|(?<!\w)(?:بالاف|بالالاف|بالالف|بالملايين|بالمليون)(?!\w)"
)
# Looked at monthly, not earned monthly.
_REVIEW = cue(
    r"review\w*|report\w*|track\w*|monitor\w*|check\w*|discuss\w*|publish\w*|present\w*|assess\w*|"
    r"evaluat\w*|examin\w*|meets?|meetings?|minutes|memo|pack",
    "مراجعه", "[يت]راجع(?:\u0647\u0627?)?", "تقرير", "تقارير", "متابعه",
    "[يت]تابع(?:\u0647\u0627?)?", "[يت]ناقش(?:\u0647\u0627?)?", "اجتماع",
)  # fmt: skip

# -- whether it stands ----------------------------------------------------------------------------

_TARGET_WORD = r"targets?|goals?|quotas?"
_AR_TARGET = ("مستهدف", "مستهدفات", "هدف", "اهداف")
_TARGET = cue(_TARGET_WORD, *_AR_TARGET)
_STILL = re.compile(
    r"\b(?:has|have|had|was|were|is|are) (?:not|never) (?:been |since been )?(?:withdrawn|revoked|"
    r"cancell?ed|suspended|superseded|replaced|revised|changed|amended|raised|reduced|lowered|"
    r"adjusted)\b|\b(?:remains?|still|stays?) (?:in force|valid|approved|unchanged)\b"
    r"|\bproposed by [^.;]*\bapproved\b|(?<!\w)لم (?:يتغير|يعدل|يسحب|يلغ|تتغير)(?!\w)"
)
_BE = r"(?:is|are|was|were|be|been|being|has|have|later|since|subsequently|then|now|but|and)"
_MOVED = (
    r"(?:revised|raised|increased|reduced|lowered|cut|changed|amended|adjusted|corrected|updated|"
    r"replaced|superseded|moved|postponed|deferred|halved|doubled|trimmed|scaled)"
)
_REVISED = re.compile(
    rf"\b{_BE} (?:\w+ly |later |since |then )?{_MOVED}\b|^(?:later |since |then )?{_MOVED}\b"
    rf"|\b(?:revised|updated|amended|corrected|new|latest) (?:[\w-]+ ){{0,4}}(?:{_TARGET_WORD}|"
    rf"figure|amount)\b"
    rf"|\b{_MOVED} (?:the|this|that|it|our)\b"
    rf"|\b(?:revise|raise|increase|reduce|lower|cut|change|amend|adjust|correct|update|replace) "
    rf"(?:it|this|that|the (?:{_TARGET_WORD}|figure|amount))\b|\b(?:instead|another figure|a new "
    rf"figure)\b"
    r"|(?<!\w)[وف]?(?:تم |جري |قد )?(?:تعديل|تعديله|تعديلها|عدل|عدلت|رفع|رفعه|رفعت|خفض|خفضه|تخفيض|"
    r"تخفيضه|استبدل|استبدال|استبداله|تغيير|تغييره)(?!\w)"
)
_WITHDRAWN = re.compile(
    r"\b(?:withdr[ae]w\w*|revok\w+|rescind\w*|cancel\w*|suspend\w*|on hold|void\w*|annul\w*|"
    r"no longer|expired|lapsed|retired|obsolete|outdated|out of date|abandon\w*|dropped|scrapped|"
    r"shelved|refus\w*|turned (?:it |this )?down|ignore\w*|disregard\w*|reject\w*|declined|"
    r"invalid|by mistake|in error|an error|incorrect|wrong)\b"
    r"|(?<!\w)[وفب]?(?:ال)?(?:سحب|سحبه|سحبها|سحبت|مسحوب|الغاء|الغاؤه|الغائه|الغاؤها|الغي|الغيت|"
    r"ملغي|ملغاه|تعليق|تعليقه|علق|معلق|موقوف|ايقاف|ايقافه|لاغ|لاغي|لم يعد|لم تعد|مرفوض|رفض)(?!\w)"
)
_NOT_FINAL = re.compile(
    r"\b(?:provisional\w*|drafts?|drafted|propos\w+|pending|tentative\w*|preliminary|indicative|"
    r"illustrative|(?:still |being )+(?:review\w*|discuss\w*|negotiat\w*|consider\w*)|"
    r"aspirational|hypothetical|examples?|unapproved|unconfirmed|awaiting|awaits|"
    r"subject to|under (?:review|discussion|consideration|negotiation|revision)|"
    r"to be (?:approved|confirmed|finali[sz]ed|agreed|decided|reviewed)|may (?:still )?change|"
    r"(?:not|never) (?:yet |been |yet been |been yet )?(?:approved|final\w*|confirmed|agreed|"
    r"binding|in force|official|adopted|valid|signed|endorsed)|"
    r"if|unless|until(?! \d| [a-z]+ \d)|provided|assuming|conditional|contingent|"
    r"(?:it|target|figure|amount) (?:\w+ )?depends?)\b"
    r"|(?<!\w)[وفب]?(?:ال)?(?:مسوده|مقترح|مقترحه|اقتراح|مبدئي|مبدئيه|مؤقت|مؤقته|اولي|اوليه|"
    r"غير (?:معتمد|معتمده|نهائي|نهائيه|موكد|مؤكد)|قيد (?:ال)?(?:مراجعه|دراسه|اعتماد|موافقه)|"
    r"لم (?:يعتمد|تعتمد|يتم اعتماد\w*)|في انتظار|بانتظار|مشروط|بشرط|اذا)(?!\w)"
)

# -- of what --------------------------------------------------------------------------------------

_BEFORE_TAX = re.compile(
    r"\b(?:excluding|exclusive of|excludes?|before|net of|without)(?: any| all)?"
    r"(?: vat| tax(?:es)?| sales tax| value[- ]added tax)\b"
    r"|(?<!\w)(?:قبل|بدون|غير شامل\w*|باستثناء|لا يشمل)\s+(?:ال)?ضريبه?(?!\w)"
)
_TAXED = re.compile(
    r"\bgross\b|\b(?:vat|tax(?:es)?|duties)\b|(?<!\w)[وفبلك]{0,2}(?:ال)?(?:ضريبه|ضرائب)(?!\w)"
)
# "8% more than last year", "an increase of 8%": beside the amount, not what it measures.
_COMPARED = re.compile(
    r"\b(?:(?:an? )?(?:increase|rise|growth|decrease|up|down)(?: of| by)? )?\d[\d.,]*\s?"
    r"(?:%|per ?cent\b)(?!\s+of\b)"
)
_MEASURE = re.compile(
    r"\b(?:orders?|bookings?|booked|units? sold|volumes?|profits?|profitab\w+|margins?|ebitda|"
    r"cash|collections?|collected|invoiced|returns|discounts|pipeline|growth|"
    r"increase (?:in|of|over)|additional|incremental|on top of|per cent|percent)\b|%"
    r"|(?<!\w)[وفبلك]{0,2}(?:ال)?(?:ارباح|ربح|هامش|طلبات|طلبيات|تحصيل|تحصيلات|مرتجعات|نمو|"
    r"زياده)(?!\w)"
)
_ONLY = re.compile(
    r"\b(?:only|solely|exclusively|exclud\w+|except\w*|other than|apart from|aside from|"
    r"(?:does|do|did|is|are) not (?:\w+ )?(?:includ\w+|cover\w*|apply|counted|part)|"
    r"not (?:including|covered|part)|limited|restricted|confined|part of|portion|share of|"
    r"outside|partial(?:ly)?|separate(?:ly)?)\b"
    r"|(?<!\w)(?:فقط|لا غير|[يت]قتصر|مقتصر|مقصور|باستثناء|ما ?عدا|عدا|سوي|خارج|جزء من|"
    r"لا (?:[يت]شمل|[يت]غطي|[يت]نطبق|[يت]سري))(?!\w)"
)
_AR_PLACES = (
    "منطقه", "مناطق", "فرع", "فروع", "سوق", "اسواق", "دوله", "دول", "مدينه", "قناه",
    "قطاع", "منتج", "منتجات", "عملاء", "تجزئه", "جمله", "تصدير", "محلي", "محليه", "اقليم",
)  # fmt: skip
_PLACE = re.compile(
    r"\b(?:regions?|regional|country|countries|branch(?:es)?|stores?|shops?|outlets?|markets?|"
    r"territor\w+|districts?|cit(?:y|ies)|areas?|zones?|channels?|online|e-?commerce|wholesale|"
    r"retail\w*|distributors?|resellers?|dealers?|partners?|segments?|divisions?|divisional|"
    r"subsidiar\w+|affiliates?|units?|products?|brands?|lines?|ranges?|categor\w+|hardware|"
    r"software|services?|customers?|clients?|accounts?|exports?|domestic|foreign|overseas|"
    r"local|existing|government|public sector|private|enterprise|north\w*|south\w*|east\w*|"
    r"west\w*|central)\b"
    rf"|{arabic(*_AR_PLACES)}"
)
_COVERS = re.compile(
    r"\b(?:appl(?:y|ies|ied)|cover(?:s|ed)?|relat(?:e|es|ed)|concern(?:s|ed)|refer(?:s|red)?|"
    r"belong(?:s|ed)?|pertains?|spans?|includ(?:e|es|ed)|compris\w+|represents?|"
    r"counts?|measures?|reflects?|means|"
    r"(?:is|are|was|were|set|meant|intended|valid)(?: only| just| meant| set| intended)? (?:for|"
    r"about))\b"
    r"(?P<of>[^;]*)"
    r"|(?<!\w)[وف]?(?:[يت]نطبق|[يت]سري|[يت]شمل|[يت]غطي|[يت]خص|[يت]تعلق|[يت]رتبط|خاص|خاصه|"
    r"مخصص|مخصصه|[يت]عود)(?!\w)(?P<ar>[^؛]*)"
)
# Who approved, keeps or hears of it is not what it covers.
_WHO = re.compile(
    r"\b(?:by|with|(?:report\w*|present\w*|shared|sent|communicated|submitted) to)\s+"
    r"(?:(?:the|our|all|its|each|every)\s+)*"
    r"(?:(?:sales|finance|commercial|executive|senior|management|whole|entire|company)\s+)*"
    r"(?:teams?|managers?|directors?|department|committee|board|office|management|executives?|"
    r"leadership|staff|employees|ceo|cfo|coo|shareholders|customers|branches)\b"
)
_NAMED_BY = re.compile(
    r"\b(?:by|with|signed|signatory)\s+(?:(?:Mr|Ms|Mrs|Dr|"
    r"Eng)\.?\s+)?[A-Z][\w'-]+(?:\s+[A-Z][\w'-]+){1,3}"
)
_TITLED = re.compile(
    r"\b(?:CEO|CFO|COO|[Cc]hair\w*|[Dd]irector|[Pp]resident|[Mm]anager|[Hh]ead of \w+),?\s+"
    r"[A-Z][\w'-]+(?:\s+[A-Z][\w'-]+){1,3}"
)
_CAPITAL = re.compile(r"\b[A-Z][\w&'-]*[^\W\d_]\b")

# -- which sentences are about it -----------------------------------------------------------------

_POINTS = re.compile(
    r"\b(?:it|its|these|those|(?:above|below)(?! \d)|following|what follows|"
    r"this(?! (?:year|month|week|time|way|office|team|customer|project)\b)|"
    r"that (?:is|was|figure|amount|target|number|value)|"
    r"(?:the|all)(?: same| full| stated)? (?:figures?|amounts?|numbers?|values?|sum|plan|"
    r"document|section|table))\b"
)
_PAPER = re.compile(
    r"\b(?:this|the present) (?:document|plan|memo|report|paper|file|schedule|note|annex|appendix|"
    r"letter|budget|resolution)\b"
    r"|\b(?:all|the|these) (?:figures|amounts|values|numbers|targets|sums|totals)\b"
    r"|^(?:figures|amounts|values|numbers|targets|sums|totals) (?:are|were|in|do|have|only|shown|"
    r"given|stated|quoted|appl\w+|cover|relate|refer|concern|include|exclude|represent|reflect|"
    r"pertain|belong|assume|for\b.*\bonly)\b"
    r"|^(?:ال)(?:ارقام|مبالغ|مستهدفات|قيم)(?!\w)"
    r"|(?<!\w)(?:هذه (?:ال)?(?:وثيقه|خطه|مذكره|ميزانيه)|هذا (?:ال)?(?:مستند|تقرير|قرار|ملف)|"
    r"(?:جميع|كل|كافه) (?:ال)?(?:ارقام|مبالغ|مستهدفات|قيم))(?!\w)"
)
_SECTION = re.compile(r"\b(?:this|the following) (?:section|table|page|chapter|part|list)\b"
                      r"|(?<!\w)هذا (?:ال)?(?:قسم|جدول|فصل|جزء)(?!\w)")  # fmt: skip
# "The target now stands at USD 5 million"; ¤ is an amount.
_IS_NOW = re.compile(
    rf"\b(?:{_TARGET_WORD})\b[^.;¤]{{0,60}}?\b(?:is|was|became|becomes?|stands? at|set (?:at|to)|"
    r"to be|equals?|to|of)\s+(?:now |about |only |around )?¤(?! (?:more|less|higher|lower|above|"
    r"below))"
    rf"|(?<!\w)(?:ال)(?:{'|'.join(_AR_TARGET)})\s+(?:الان |حاليا )?(?:هو|اصبح|صار|يبلغ|الي)\s+¤"
)
# "The first two months" of the period are not the period.
_SOME_OF = re.compile(
    r"\b(?:first|last|second|third|opening|closing|remaining|final|one|two|three|\d+) "
    r"(?:(?:one|two|three|four|five|six|\d+) )?(?:days?|weeks?|months?)\b"
)
_NOTE = re.compile(
    r"^(?:\(\d{1,2}\)|\[\d{1,2}\]|\d{1,2}\)|[\u2020\u2021\u00a7]+)\s*"
    r"|^(?:please )?(?:notes?|nb|n\.b\.|remarks?|comments?|important|caveat|scope note|"
    r"ملاحظه|ملاحظات|تنبيه|هام)\s*[:.\-\u2013]\s*"
)
_VERB = re.compile(
    r"\b(?:is|are|was|were|has|have|had|will|would|may|might|must|should|can|could|does|do|did|"
    r"appl\w+|covers?|relates?|concerns?|includes?|excludes?|remains?|stands?|refers?|belongs?|"
    r"spans?|represents?|runs?|expires?|comes?|which|because|but|and)\b"
)
_LABEL = re.compile(r"^(?P<k>[^:|=]{2,40}?)\s*[:|=]\s*(?P<v>.+)$")
_SCOPE_LABEL = re.compile(
    r"(?:sales )?(?:regions?|scope|countr(?:y|ies)|branch(?:es)?|markets?|territory|channels?|"
    r"segments?|"
    r"divisions?|business unit|entity|subsidiary|products?|product line|category|customers?|"
    r"applies to|applicable to|applicability|coverage|covers|area|city|location|site)"
    r"|(?:ال)?(?:منطقه|نطاق|فرع|دوله|سوق|منتج|قناه|قطاع|مدينه|وحده الاعمال)"
)
_KIND_LABEL = re.compile(
    r"(?:frequency|basis|units?|unit of measure|amounts?|figures?|currency|measure|metric|"
    r"target (?:type|basis|frequency)|status|target status)"
    r"|(?:ال)?(?:تكرار|اساس|وحده|عمله|مقياس|حاله|مبالغ)"
)


_COURTESY = re.compile(r"^(?:dear|thank|thanks|regards|best|kind|sincerely|yours|hello|hi)\b")
# How a remark without a subject begins, or what it ends with.
_BARE = re.compile(
    r"^\W*(?:for|in|at|on|per|only|not|no|now|since|later|subsequently|then|excluding|including|"
    r"except|without|net|gross|before|after|subject|pending|awaiting|valid|effective|monthly|daily|"
    r"weekly|quarterly|yearly|annually|\w+ed|withdrawn|cut|put)\b|\bonly\W*$"
)
# "The target takes effect on 1 March", said the way a document's own dates are.
_STARTS = re.compile(
    r"\b(?:takes?|took|com(?:es?|ing)|came|enters?|entered)(?: into)? (?:effect|force)"
    r"(?: on| from| as of)?|\b(?:starts?|begins?|appl(?:y|ies)|runs?|counts?|valid)(?: only)? "
    r"(?:on|from|as of)\b"
)


@dataclass(frozen=True)
class Said:
    """One sentence of a document."""

    raw: str
    low: str
    line: int
    block: int
    closed: bool  # it ends like a sentence; a heading does not

    @property
    def fragment(self) -> bool:
        """ "Europe only.", "Withdrawn in April.": it has no subject and verb of its own."""

        words = self.low.split()
        return not (_VERB.search(self.low) or _COURTESY.match(self.low)) and (
            len(words) <= 3 or (len(words) <= 7 and _BARE.search(self.low) is not None)
        )


_MARKUP = re.compile(r"^[\s#>*•·\u2013—-]+|[*_`]+")


def _sentences(text: str) -> list[Said]:
    out: list[Said] = []
    row = 0
    for block, part in enumerate(re.split(r"\n\s*\n", text)):
        for line in part.split("\n"):
            row += 1
            for said in re.split(r"(?<=[.;؛!?؟])\s+", line):
                raw = _MARKUP.sub("", said).strip()
                if raw:
                    closed = raw[-1] in ".;؛!?؟),،" or raw[0] == "("
                    out.append(Said(raw, plain(raw), row, block, closed))
    return out


_AR_NEXT = re.compile(r"\s(?:هو|هي|من|علي|الي|في|ما|تم|كان|لا|لم)(?!\w)")
# What stands before the words that say which target it is.
_BEGINS = _words(
    "the a an this that these those our its their all any no each every and or to is was by with "
    "for against meeting on of are were than"
)
_REVISING = re.compile(r"\b(?:following|above|below|revised|updated|amended|corrected|new|latest|"
                       r"same|said|given|stated|only|withdrawn|cancelled|draft|"
                       r"proposed)\b")  # fmt: skip
_SUBJECT = re.compile(
    rf"^(?:the|this|that|our|all)(?: [\w'-]+){{0,5}}? (?:{_TARGET_WORD})\b"
    rf"|^(?:هذا |ان )?(?:ال)?(?:{'|'.join(_AR_TARGET)})(?!\w)"
)
_NEAR = 12  # how far back "it" is looked up, in sentences
_FORWARD = re.compile(
    r"\b(?:following|below|what follows)\b|(?<!\w)(?:ال)?(?:تالي|ادناه|ما يلي)(?!\w)"
)
_AR_THIS = ("هذا", "هذه", "ذلك", "تلك", "هو", "هي")
# "This is the goal of the Dubai office": what it says of a target, it says of this one.
_IT_IS = re.compile(
    r"^(?:this|that|it|the (?:figure|amount|number|value|sum)) (?:is|was|has|will|would|should|"
    r"must|"
    rf"may|can|does|makes?|equals?|means) [^,;:]*\b(?:{_TARGET_WORD})\b"
)
_HEAD_BLOCKS = 3  # where a document says what it is about


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", " ", plain(text)).strip()


def _length(period: Period) -> str:
    days = (period.end - period.start).days + 1
    if days > 31 and period.start.day != 1:
        return ""
    return next((u for u, (low, high) in _UNIT_DAYS.items() if low <= days <= high), "")


def without_rates(text: str) -> str:
    """The line without "per month", "annual" and "for the quarter", which name no date."""

    return _PER.sub(" ", _FOR_THE.sub(" ", plain(text)))


class Reader:
    """Reads the documents around the targets of one period."""

    def __init__(
        self, wanted: Period, data: tuple[date, date], today: date, own: Sequence[str]
    ) -> None:
        self.wanted = wanted
        self.data = data
        self.today = today
        self.unit = _length(wanted)
        self.own = frozenset(w for name in own for w in plain(name).split())

    # -- one sentence

    def rate(self, low: str) -> Why | None:
        """ "Per month" for a quarter, "in thousands", "per branch"."""

        if _THOUSANDS.search(low) or _AVERAGE.search(low):
            return "rate"
        rest = _WHOLE.sub(" ", low)
        for m in _PER.finditer(low):
            word = next(g for g in m.groups() if g)
            if _UNIT.get(word.replace("-", ""), word) != self.unit:
                return "rate"
            rest = rest.replace(m[0], " ")
        return "part" if _PER_OTHER.search(_AS_PER.sub(" ", rest)) else None

    def standing(self, said: str) -> Why | None:
        """Taken back, changed, or not (yet) approved for the whole period."""

        low = _STILL.sub(" ", plain(said))
        if _WITHDRAWN.search(low) or _REVISED.search(low) or _NOT_FINAL.search(low):
            return "status"
        told = authority.dates_of(_STARTS.sub("effective from", low))
        late = told.approved is not None and told.approved > self.today
        late |= told.effective is not None and told.effective > self.wanted.start
        over = told.expires is not None and told.expires < self.wanted.end
        return "status" if late or over else None

    def _part(self, said: Said) -> bool:
        """It names a part of the company, or leaves one out."""

        raw = _TITLED.sub(" ", _NAMED_BY.sub(" ", said.raw))
        low = _WHO.sub(" ", _WHOLE.sub(" ", _BEFORE_TAX.sub(" ", plain(raw))))
        if _ONLY.search(low) or _PLACE.search(low) or self._names(said, raw):
            return True
        for m in _COVERS.finditer(low):
            of = m["of"] or m["ar"] or ""
            if _SOME_OF.search(of):
                return True
            stretch = dates.resolve(of, *self.data)
            if stretch and stretch.periods and not any(
                p.start <= self.wanted.start and self.wanted.end <= p.end for p in stretch.periods
            ):  # fmt: skip
                return True
            if leftover(MONEY.sub(" ", dates.without(of)), _PLAIN | self.own):
                return True
        return False

    def _names(self, said: Said, raw: str) -> bool:
        """A name in capitals: a place, a product, a customer. The first word of a full
        sentence is written with one anyway."""

        words = _CAPITAL.finditer(MONEY.sub(" ", raw))
        known = _HEADING | _PEOPLE | self.own
        return any(
            plain(w[0]).removesuffix("'s") not in known
            for w in words
            if said.fragment or w.start() > 0
        )

    def _unclear(self, said: Said) -> bool:
        """It says something of the target that is none of the usual remarks."""

        low = plain(_TITLED.sub(" ", _NAMED_BY.sub(" ", MONEY.sub(" ", said.raw))))
        for pattern in (_STILL, _BEFORE_TAX, _WHOLE, _WHO, _REVIEW, _COMPARED):
            low = pattern.sub(" ", low)
        return bool(leftover(dates.without(low), _FAMILIAR | self.own))

    def of(
        self, said: Said, amount: object, loose: bool = False, strict: bool = False
    ) -> Why | None:
        """What one sentence about the target makes of it. ``loose``: it only stands beside
        the target, so that it counts when it names a part of the company. ``strict``: it
        speaks of this target, so that it counts unless it is understood."""

        money = [parse_money(m)[0] for m in MONEY.finditer(said.raw)]
        if loose:
            raw = _TITLED.sub(" ", _NAMED_BY.sub(" ", said.raw))
            if re.search(r"\b(?:million|thousand|amounts?|figures?)\b", said.low):
                return self.rate(said.low) or ("part" if self._names(said, raw) else None)
            return "part" if self._names(said, raw) else None
        if why := self.standing(said.raw):
            return why
        low = _BEFORE_TAX.sub(" ", said.low)
        if _TAXED.search(low):
            return "measure"
        if money and amount not in money:
            return None  # "Of this, USD 400,000 comes from the Gulf": said of another amount
        if not (_REVIEW.search(low) and not re.search(r"\bper\b", low)) and (why := self.rate(low)):
            return why
        if _MEASURE.search(_COMPARED.sub(" ", low)) and (
            _COVERS.search(low) or re.search(r"\b(?:is|are|was)\b", low)
        ):
            return "measure"
        if self._part(said):
            return "part"
        return "unclear" if strict and self._unclear(said) else None

    # -- which target a sentence speaks of

    def _overlaps(self, text: str) -> bool:
        """Whether the dates in ``text`` can be those of the target; no date can."""

        found = dates.resolve(text, *self.data)
        if found is None or not found.periods or found.latest:
            return True
        return any(p.start <= self.wanted.end and self.wanted.start <= p.end for p in found.periods)

    def names(self, said: Said) -> Named:
        """Whether a sentence has the word target, and which one it means: this one by its
        period, whichever was spoken of last ("it", "this target"), or another one ("the Gulf
        target", "the Q2 target")."""

        if _IT_IS.match(said.low):
            return "last"
        seen: Named = "none"
        for m in _TARGET.finditer(said.low):
            before, after = said.low[: m.start()].split()[-9:], said.low[m.end() :]
            word = m[0]
            if ARABIC.search(word):
                pointed = bool(before) and before[-1].removeprefix("و") in _AR_THIS
                if not pointed and re.match(r"[وفبك]{0,2}(?:ال|لل)", word):
                    return "last"
                cut = _AR_NEXT.split(after)[0]
                told = " ".join(cut.split()[:5])
            else:
                start = next((n for n in range(len(before), 0, -1) if before[n - 1] in _BEGINS), 0)
                pointed = start > 0 and before[start - 1] in ("this", "these", "that", "those")
                verb = _VERB.search(after)
                post = (
                    after[: verb.start()] if verb else re.split(r"\b(?:in|on|at|by|to)\b", after)[0]
                )
                # "The target takes effect": only "for ..." or "of ..." says which target it is.
                post = post if re.match(r"(?:'s)?\s+(?:for|of|in|at|to|set|agreed)\b", post) else ""
                told = f"{' '.join(before[start:])} {re.split(r'[,;:.]', post)[0]}".replace(
                    "-", " "
                )
            other = leftover(_REVISING.sub(" ", _WHOLE.sub(" ", dates.without(told))),
                             _PLAIN | self.own)  # fmt: skip
            if pointed:
                return "last"
            if not other and self._overlaps(told):
                dated = dates.without(told) != told or before[-1:] == ["all"]
                return "this" if dated else "last"
            seen = "other"
        return seen

    # -- the whole document

    def heading(self, text: str) -> Why | None:
        """What a title or a heading makes of the lines under it."""

        text = re.sub(
            r"^\[[^\]]*\]\s*|\.(?:pdf|docx?|md|txt|xlsx?|csv)$", "", text.strip(), flags=re.I
        )
        low = plain(re.sub(r"[_/\u2013—-]+", " ", text))
        if _WITHDRAWN.search(low) or _NOT_FINAL.search(low):
            return "status"
        if _TAXED.search(_BEFORE_TAX.sub(" ", low)):
            return "measure"
        # An annual plan may hold the target of a quarter; "monthly targets" are amounts per month.
        often = re.sub(r"\b(?:annual|yearly)\b|(?<!\w)(?:ال)?سنوي\u0647?(?!\w)", " ", low)
        if not _REVIEW.search(low) and (why := self.rate(often)):
            return why
        rest = _WHOLE.sub(" ", dates.without(low))
        return "part" if leftover(rest, _HEADING | self.own) else None

    def _label(self, said: Said) -> Why | None:
        found = _LABEL.match(said.low)
        if found is None:
            return None
        if _SCOPE_LABEL.fullmatch(found["k"].strip()):
            value = re.sub(r"^\W*(?:all|global|n/?a|none|الكل|الجميع)\W*$", " ", found["v"])
            return "part" if leftover(_WHOLE.sub(" ", value), _PLAIN | self.own) else None
        if _KIND_LABEL.fullmatch(found["k"].strip()):
            value = found["v"]
            taxed = _TAXED.search(_BEFORE_TAX.sub(" ", value))
            return self.standing(value) or ("measure" if taxed else None) or self.rate(value)
        return None

    def _labels(self, all_: list[Said], at: int, start: int) -> Why | None:
        """The nearest "Region: Gulf" of each kind above the line, or one right under it."""

        seen: set[str] = set()
        above = [s for n, s in enumerate(all_[:at]) if n >= start or s.block <= _HEAD_BLOCKS]
        below = [s for s in all_[at + 1 : at + 4] if s.block == all_[at].block]
        for said in (*reversed(above), *below):
            found = _LABEL.match(said.low)
            if found is None or found["k"] in seen:
                continue
            seen.add(found["k"])
            if why := self._label(said):
                return why
        return None

    def around(self, text: str, line: str, amount: object, headings: Sequence[str]) -> Why | None:
        """What the rest of the document makes of the target that ``line`` states."""

        all_ = _sentences(text)
        key = _key(line)
        places = [n for n, s in enumerate(all_) if key and key in _key(s.raw)]
        if not places:
            return "unread"
        last = _key(headings[-1]) if headings else ""
        for at in places:
            start = next(
                (n for n in range(at - 1, -1, -1) if last and _key(all_[n].raw) == last), 0
            )
            if why := self._labels(all_, at, start) or self._over(all_, at):
                return why
            for n, said in enumerate(all_):
                if n != at and (why := self._beside(all_, n, said, at, start, amount)):
                    return why
        return None

    def _over(self, all_: list[Said], at: int) -> Why | None:
        """The nearest line above that reads like a heading, in a document whose headings were
        not told apart from its text."""

        for said in reversed(all_[:at]):
            if (
                said.block != all_[at].block and not said.closed and len(said.low.split()) <= 8
                and not _VERB.search(said.low) and not _LABEL.match(said.low)
            ):  # fmt: skip
                return self.heading(said.raw)
        return None

    def _beside(
        self, all_: list[Said], n: int, said: Said, at: int, start: int, amount: object
    ) -> Why | None:
        here = all_[at]
        if noted := _NOTE.match(said.low):
            raw = said.raw[noted.end() :]
            said = replace(said, raw=raw, low=plain(raw))
        elif _LABEL.match(said.low) and _TARGET.search(said.low) is None:
            return None  # read above
        next_to = abs(n - at) == 1
        same = said.line == here.line
        remark = noted or _PAPER.search(said.low) or n == len(all_) - 1 > at
        if (
            next_to and not said.closed and said.block != here.block
            and not remark and not _VERB.search(said.low)
        ):  # fmt: skip
            # A heading: it is over the lines that follow it, not over those before it.
            return self.heading(said.raw) if n < at else None
        which = self.names(said)
        if which == "other" or (which != "this" and self._of_another(all_, n, here)):
            return None
        which = "this" if which == "last" else which
        money = [parse_money(m)[0] for m in MONEY.finditer(said.raw)]
        pointing = bool(_POINTS.search(said.low))
        if which == "this" and money and not pointing:
            # Another statement of a target: of this one when it changes it.
            other = amount not in money and self.rate(said.low) is None and self._states(said)
            return "status" if other or _REVISED.search(said.low) else None
        # Beside the target, or with it as the subject, a sentence is about it.
        near = next_to or same or _SUBJECT.search(said.low) is not None
        if which == "this":
            return self.of(said, amount, strict=near and not _PAPER.search(said.low))
        if money and not pointing:
            return None
        if _PAPER.search(said.low) or (_SECTION.search(said.low) and start <= n < at):
            return self.of(said, amount)
        if not next_to:
            return self.of(said, amount, loose=True) if same else None
        if pointing or said.fragment:
            return self.of(said, amount, strict=not ARABIC.search(said.low))
        if ARABIC.search(said.low) or (same and _ONLY.search(said.low)):
            return self.of(said, amount)
        return self.of(said, amount, loose=True) if same else None

    def _of_another(self, all_: list[Said], n: int, here: Said) -> bool:
        """Whether "it" and "this target" in sentence ``n`` mean another target, stated last
        before it in a paragraph of its own. In one paragraph with both it is not certain."""

        said = all_[n]
        if said.block == here.block or _FORWARD.search(said.low) or _PAPER.search(said.low):
            return False
        for m in range(n - 1, max(-1, n - 1 - _NEAR), -1):
            if all_[m] is here:
                return False
            if (which := self.names(all_[m])) in ("this", "other"):
                return which == "other"
        return False

    def _states(self, said: Said) -> bool:
        """It gives an amount for this target: "the target is now ...", or a line of its own for
        the same period."""

        rest = MONEY.sub(" ", said.raw)
        if _IS_NOW.search(plain(MONEY.sub(" ¤ ", said.raw))):
            return self._overlaps(rest)
        found = dates.resolve(rest, *self.data)
        return found is not None and any(
            (p.start, p.end) == (self.wanted.start, self.wanted.end) for p in found.periods
        )

    def line(self, line: str) -> Why | None:
        """What the line itself says beside its amount and its period."""

        low = plain(MONEY.sub(" ", line))
        # "For the quarter" is the period again, or another one.
        told = [m["u"] for m in _FOR_THE.finditer(low)]
        if any(u != self.unit for u in told):
            return "rate"
        if why := self.rate(low):
            return why
        if _TAXED.search(_BEFORE_TAX.sub(" ", low)) or _MEASURE.search(low):
            return "measure"
        rest = _WHOLE.sub(" ", _BEFORE_TAX.sub(" ", dates.without(low)))
        return "part" if leftover(rest, _PLAIN | self.own) else None

    def elsewhere(self, text: str) -> Why | None:
        """Another document that takes this target back or gives a new one."""

        for said in _sentences(text):
            if self.names(said) not in ("this", "last") or re.search(
                r"\b(?:this|these)\b", said.low
            ):
                continue
            low = _STILL.sub(" ", said.low)
            if _WITHDRAWN.search(low) or _REVISED.search(low):
                return "status"
        return None


def doubt(
    line: str,
    amount: object,
    reader: Reader,
    *,
    title: str = "",
    headings: Sequence[str] = (),
    text: str | None,
    others: Mapping[str, str] | None = None,
) -> tuple[Why, str | None] | None:
    """Why the target in ``line`` cannot be set beside the company's net sales of the period,
    and the other document that says so if it is not its own; None when nothing speaks against
    it. ``text``: the whole document, None when it could not be read; ``others``: the other
    documents that were found, by their id."""

    if why := reader.line(line):
        return why, None
    if text is None:
        return "unread", None
    for head in (title, *headings):
        if head and (why := reader.heading(head)):
            return why, None
    if why := reader.around(text, line, amount, headings):
        return why, None
    return next(
        ((why, name) for name, t in (others or {}).items() if (why := reader.elsewhere(t))), None
    )


__all__ = ["Reader", "Why", "doubt", "without_rates"]
