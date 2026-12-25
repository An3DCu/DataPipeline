"""The fixed lists behind the cleaning rules."""

OTHER_CATEGORY = "other-general-jobs"

# The categories of every source but Adzuna. Any other name counts as OTHER_CATEGORY.
CATEGORY_TABLE = {
    "Development": "it-jobs",
    "IT": "it-jobs",
    "System Administration": "it-jobs",
    "Sales": "sales-jobs",
    "Consulting": "consultancy-jobs",
    "Customer Success": "customer-services-jobs",
    "Customer Services": "customer-services-jobs",
    "Finance": "accounting-finance-jobs",
    "Accounting": "accounting-finance-jobs",
    "Design": "creative-design-jobs",
    "Creative": "creative-design-jobs",
    "Marketing": "pr-advertising-marketing-jobs",
    "Administration": "admin-jobs",
    "Human Resources": "hr-jobs",
    "HR": "hr-jobs",
    "Legal": "legal-jobs",
    "Healthcare": "healthcare-nursing-jobs",
    "Logistics": "logistics-warehouse-jobs",
    "Education": "teaching-jobs",
    "Management": OTHER_CATEGORY,
}

# Pay inside its currency's range counts as yearly. Both bounds belong to the range.
YEARLY_PAY = {
    "EUR": (10_000, 500_000),
    "GBP": (10_000, 500_000),
    "USD": (10_000, 500_000),
    "PLN": (20_000, 1_000_000),
}

# These names keep their capitals when a title in all capitals becomes sentence case.
_SHORT_NAMES = """
OSS RN ASA AES BTS AMRH CIRA ICU RSA ADH ADM ASPP CNA LPN PCU RSD SAD ABA ASL CAP CMPP RBT RNLD
ID CQC CDD FT HGV CDI SPL CACES IVA PL ADR PLE
CNC IT CN ISO PLC RMN TIG CAD CATIA COBOL CVC IBM MIG RAG UNIX
HR GDO ADV HSE SAV CFO EU AGD APL BI CISO CTO CUP GMS HSEQ MOA PMO PRM QHSE RFI RH
AWS BIM CRM CSS ERP HTML PHP SAP SEO SQL
"""
SHORT_NAMES = frozenset(_SHORT_NAMES.split())
# Province codes follow town names in Italian titles.
_ITALIAN_NAMES = "MI MB VA CE BG BO CR MN PD TS UD VB"
ITALIAN_NAMES = frozenset(_ITALIAN_NAMES.split())

# A title that holds one of these offers remote work. The last letters of some words vary.
REMOTE_WORDS = (
    r"remote",
    r"work(?:ing)? from home",
    r"wfh",
    r"home[ -]?office",
    r"mobiles arbeiten",
    r"t[ée]l[ée]travail",
    r"thuiswerk\w*",
    r"vanuit huis",
    r"zdaln\w+",
    r"smart[ -]?working",
    r"da remoto",
)
# One of these right before a remote word blocks it.
NOT_REMOTE = ("no", "not", "non", "ohne", "kein", "keine", "semi")
