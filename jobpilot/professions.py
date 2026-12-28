"""Profession templates (v1.1.30): preconfigured extensive target-role lists
a new user can optionally pick in the setup wizard or My Profile instead of
starting from a blank 'Target job titles' field. Applying a template only
FILLS the form fields (titles, and core skills when the skills field is
empty) — the user reviews, edits, adds or removes titles freely and saves
through the normal profile flow. Nothing is ever auto-saved or hunted
against a template the user did not apply.

Also used by the built-in CV parser: when a CV demonstrably held a role from
one template, that template's titles are suggested for review.
"""
import re

def _t(*titles):
    seen, out = set(), []
    for t in titles:
        k = t.casefold()
        if k not in seen:
            seen.add(k); out.append(t)
    return out

PROFESSION_TEMPLATES = [
    {
        "id": "accounting-finance",
        "label": "Accounting & Finance",
        "description": "Accountants, treasury, payments, credit/loans, banking operations, audit and tax roles.",
        "industries": ["Banking & Finance"],
        "skills": ["Accounting", "Accounts Payable", "Accounts Receivable", "Reconciliations",
                   "Bank Reconciliations", "Financial Reporting", "Excel", "QuickBooks", "SAP",
                   "Statutory Compliance", "PAYE", "VAT", "Cash Management", "Credit Analysis"],
        "target_titles": _t(
            "Accountant", "Assistant Accountant", "Accounts Assistant", "Junior Accountant",
            "Senior Accountant", "General Accountant", "Financial Accountant", "Management Accountant",
            "Cost Accountant", "Project Accountant", "Corporate Accountant", "Staff Accountant",
            "Treasury Accountant", "Treasury Analyst", "Treasury Officer", "Cash Management Officer",
            "Accounts Payable", "Accounts Payable Officer", "Accounts Payable Assistant",
            "Accounts Payable Analyst", "Accounts Receivable", "Accounts Receivable Officer",
            "Accounts Receivable Assistant", "Payments Officer", "Payments Analyst",
            "Payments Assistant", "Payment Processing Officer", "Reconciliation Officer",
            "Reconciliation Accountant", "Reconciliation Analyst", "Bank Reconciliation Officer",
            "Finance Officer", "Finance Assistant", "Finance Analyst", "Financial Analyst",
            "Finance Associate", "Finance Administrator", "Finance Executive", "Finance Specialist",
            "Finance Coordinator", "Finance Clerk", "Accounting Clerk", "Accounts Clerk",
            "Accounting Officer", "Accounting Assistant", "Accounting Analyst", "Bookkeeper",
            "Junior Bookkeeper", "Cashier", "Chief Cashier", "Credit Officer", "Credit Analyst",
            "Credit Control", "Credit Control Officer", "Loans Officer", "Loan Officer",
            "Loan Processing Officer", "Debt Collection Officer", "Collections Officer",
            "Credit Risk Analyst", "Banking Officer", "Bank Teller", "Branch Operations Officer",
            "Banking Operations Officer", "Internal Auditor", "Audit Assistant", "Auditor",
            "Tax Accountant", "Tax Assistant", "Payroll Accountant", "Payroll Officer",
            "General Ledger Accountant", "Revenue Accountant", "Expense Accountant",
            "Fixed Asset Accountant", "Billing Accountant", "Billing Officer",
            "Financial Reporting Analyst", "Management Reporting Analyst", "Budget Analyst",
            "Cost Analyst", "Investment Analyst", "Finance Manager Assistant",
            "Financial Controller Assistant", "Assistant Financial Controller",
            "Accounts Officer", "Finance Operations Associate", "Financial Operations Officer",
        ),
    },
    {
        "id": "healthcare-nursing",
        "label": "Nursing & Healthcare",
        "description": "Nurses, clinical officers, pharmacy, lab and hospital support roles.",
        "industries": ["Healthcare"],
        "skills": ["Patient Care", "Nursing", "Clinical Documentation", "Vital Signs",
                   "Wound Care", "IV Therapy", "Triage", "Emergency Care", "Infection Control",
                   "Medical Records", "Phlebotomy", "Microsoft Excel"],
        "target_titles": _t(
            "Staff Nurse", "Registered Nurse", "Enrolled Nurse", "Senior Nurse", "Nurse",
            "Community Health Nurse", "Public Health Nurse", "Occupational Health Nurse",
            "Midwife", "Registered Midwife", "Clinical Officer", "Medical Officer",
            "Nursing Officer", "Charge Nurse", "Ward Nurse", "Theatre Nurse", "ICU Nurse",
            "Critical Care Nurse", "Pediatric Nurse", "Paediatric Nurse", "ER Nurse",
            "Emergency Nurse", "Home Care Nurse", "School Nurse", "Nurse Practitioner",
            "Healthcare Assistant", "Clinical Assistant", "Medical Assistant",
            "Pharmacy Technologist", "Pharmaceutical Technologist", "Pharmacist",
            "Laboratory Technologist", "Medical Laboratory Technologist", "Lab Technician",
            "Radiographer", "Sonographer", "Physiotherapist", "Occupational Therapist",
            "Nutritionist", "Dietician", "Dental Assistant", "Dental Nurse",
            "Medical Records Officer", "Health Records Officer", "Hospital Administrator",
            "Hospital Operations Officer", "Patient Care Assistant", "Caregiver",
            "Community Health Worker", "Public Health Officer", "Health Promotion Officer",
            "HIV Counselor", "Counsellor", "Medical Social Worker",
        ),
    },
    {
        "id": "teaching-education",
        "label": "Teaching & Education",
        "description": "Teachers, lecturers, tutors and academic support roles.",
        "industries": ["Education"],
        "skills": ["Teaching", "Lesson Planning", "Classroom Management", "Curriculum Development",
                   "Student Assessment", "Tutoring", "Communication", "Microsoft Office"],
        "target_titles": _t(
            "Teacher", "Primary School Teacher", "Secondary School Teacher", "High School Teacher",
            "Junior School Teacher", "Senior School Teacher", "Graduate Teacher", "Diploma Teacher",
            "Lesson Teacher", "Subject Teacher", "Mathematics Teacher", "English Teacher",
            "Science Teacher", "CRE Teacher", "Social Studies Teacher", "Computer Teacher",
            "Music Teacher", "Physical Education Teacher", "Special Needs Teacher",
            "Special Education Teacher", "Early Childhood Teacher", "Pre-Primary Teacher",
            "Kindergarten Teacher", "Montessori Teacher", "Tutor", "Private Tutor",
            "Lecturer", "Assistant Lecturer", "Tutorial Assistant", "Teaching Assistant",
            "Teacher Assistant", "Academic Assistant", "Education Officer",
            "Curriculum Developer", "Instructional Designer", "School Administrator",
            "Deputy Principal", "Head Teacher", "Education Programme Officer",
            "Training Officer", "Trainer", "Facilitator", "E-Learning Developer",
        ),
    },
    {
        "id": "it-software",
        "label": "IT, Software & Data",
        "description": "Developers, IT support, data, networks and QA roles.",
        "industries": ["Information Technology"],
        "skills": ["Python", "JavaScript", "SQL", "IT Support", "Technical Support",
                   "Network Administration", "Data Analysis", "Excel", "Git", "Linux",
                   "Cloud Computing", "Software Testing"],
        "target_titles": _t(
            "Software Developer", "Software Engineer", "Junior Developer", "Web Developer",
            "Frontend Developer", "Front-End Developer", "Backend Developer", "Back-End Developer",
            "Full Stack Developer", "Full-Stack Developer", "Mobile Developer", "Android Developer",
            "iOS Developer", "Python Developer", "Java Developer", "PHP Developer",
            "Application Developer", "Systems Developer", "Programmer", "Junior Programmer",
            "Data Analyst", "Junior Data Analyst", "Data Scientist", "Business Intelligence Analyst",
            "BI Analyst", "Power BI Developer", "Database Administrator", "SQL Developer",
            "IT Support Officer", "IT Support Technician", "Help Desk Officer", "Helpdesk Technician",
            "Technical Support Officer", "ICT Officer", "ICT Assistant", "ICT Technician",
            "Systems Administrator", "Network Administrator", "Network Engineer",
            "Systems Analyst", "IT Analyst", "DevOps Engineer", "Cloud Engineer",
            "Cybersecurity Analyst", "Security Analyst", "QA Engineer", "Software Tester",
            "Quality Assurance Engineer", "UI Developer", "UX Designer", "Product Designer",
            "Technical Writer", "IT Operations Officer",
        ),
    },
    {
        "id": "sales-marketing",
        "label": "Sales & Marketing",
        "description": "Sales representatives, account managers, marketers and business development.",
        "industries": ["Sales & Marketing"],
        "skills": ["Sales", "Marketing", "Digital Marketing", "Social Media Marketing",
                   "Customer Acquisition", "Negotiation", "Communication", "Market Research",
                   "Business Development", "CRM"],
        "target_titles": _t(
            "Sales Executive", "Sales Representative", "Sales Officer", "Sales Associate",
            "Sales Agent", "Direct Sales Agent", "Field Sales Executive", "Sales Consultant",
            "Sales Manager Assistant", "Account Manager", "Key Account Manager",
            "Account Executive", "Business Development Officer", "Business Development Executive",
            "Business Development Associate", "Marketing Officer", "Marketing Executive",
            "Marketing Assistant", "Marketing Associate", "Digital Marketing Officer",
            "Digital Marketer", "Social Media Manager", "Social Media Officer",
            "Content Marketer", "Brand Officer", "Brand Executive", "Marketing Coordinator",
            "PR Officer", "Public Relations Officer", "Communications Officer",
            "Customer Acquisition Officer", "Growth Marketing Associate", "Trade Marketer",
            "Merchandiser", "Promoter", "Brand Promoter", "Telemarketing Officer",
            "Call Center Sales Agent", "Sales Engineer", "Inside Sales Representative",
            "Regional Sales Officer", "Territory Sales Executive", "Retail Sales Assistant",
        ),
    },
    {
        "id": "hr-admin",
        "label": "HR & Administration",
        "description": "Human resources, office administration, reception and secretarial roles.",
        "industries": ["Human Resources", "Administration"],
        "skills": ["Office Administration", "Human Resource Management", "Recruitment",
                   "Onboarding", "Records Management", "Data Entry", "Microsoft Office",
                   "Communication", "Scheduling", "Customer Service"],
        "target_titles": _t(
            "Human Resource Officer", "HR Officer", "HR Assistant", "Human Resources Assistant",
            "HR Associate", "HR Coordinator", "HR Administrator", "HR Manager Assistant",
            "People Operations Officer", "Talent Acquisition Officer", "Recruitment Officer",
            "Recruiter", "Administration Officer", "Admin Officer", "Administration Assistant",
            "Admin Assistant", "Office Administrator", "Office Assistant", "Office Manager Assistant",
            "Receptionist", "Front Desk Officer", "Front Office Officer", "Secretary",
            "Personal Assistant", "Executive Assistant", "PA", "Data Entry Clerk",
            "Records Officer", "Registry Assistant", "Clerk", "Accounts Clerk Assistant",
            "Operations Assistant", "Office Coordinator", "Facilities Assistant",
            "Customer Service Officer", "Customer Support Representative",
        ),
    },
    {
        "id": "logistics-supply-chain",
        "label": "Logistics & Supply Chain",
        "description": "Procurement, stores, warehouse, transport and clearing roles.",
        "industries": ["Logistics & Supply Chain"],
        "skills": ["Procurement", "Inventory Management", "Warehouse Management", "Logistics",
                   "Stock Control", "Vendor Management", "Excel", "Dispatch", "Freight",
                   "Supplier Payments", "Fleet Management"],
        "target_titles": _t(
            "Procurement Officer", "Procurement Assistant", "Purchasing Officer",
            "Purchasing Assistant", "Supply Chain Officer", "Supply Chain Analyst",
            "Supply Chain Coordinator", "Supply Chain Assistant", "Logistics Officer",
            "Logistics Assistant", "Logistics Analyst", "Logistics Coordinator",
            "Warehouse Officer", "Warehouse Manager Assistant", "Warehouse Assistant",
            "Warehouse Clerk", "Storekeeper", "Stores Officer", "Inventory Officer",
            "Inventory Analyst", "Stock Controller", "Stock Clerk", "Dispatch Officer",
            "Transport Officer", "Transport Assistant", "Fleet Officer", "Fleet Assistant",
            "Clearing Agent", "Clearing Officer", "Customs Officer", "Freight Forwarder",
            "Shipping Officer", "Cargo Officer", "Supplier Relationship Officer",
            "Vendor Management Officer", "Materials Officer", "Stores Clerk",
            "Supply Officer", "Distribution Officer", "Delivery Coordinator",
            "Warehouse Supervisor Assistant", "Procurement Intern",
        ),
    },
    {
        "id": "construction-engineering",
        "label": "Construction & Engineering",
        "description": "Site, civil, mechanical, electrical and trades roles — professional and technician level.",
        "industries": ["Construction & Engineering"],
        "skills": ["Construction", "Site Supervision", "Quantity Surveying", "AutoCAD",
                   "Project Management", "Cost Estimation", "Welding", "Plumbing",
                   "Electrical Installation", "Carpentry", "Health and Safety"],
        "target_titles": _t(
            "Site Engineer", "Civil Engineer", "Structural Engineer", "Construction Engineer",
            "Mechanical Engineer", "Electrical Engineer", "Project Engineer",
            "Assistant Engineer", "Junior Engineer", "Graduate Engineer", "Engineering Technician",
            "Technician", "Electrical Technician", "Mechanical Technician", "Maintenance Technician",
            "Plant Operator", "Machine Operator", "Site Supervisor", "Construction Supervisor",
            "Foreman", "Quantity Surveyor", "Assistant Quantity Surveyor", "Clerk of Works",
            "Construction Manager Assistant", "Project Manager Assistant", "Site Agent Assistant",
            "Electrician", "Plumber", "Welder", "Fabricator", "Carpenter", "Mason",
            "Painter", "Steel Fixer", "Auto Mechanic", "Motor Vehicle Mechanic",
            "Diesel Mechanic", "Fitter", "Turner", "Machinist", "Surveyor Assistant",
            "Land Surveyor", "Architectural Assistant", "Draughtsman", "CAD Technician",
            "Safety Officer", "Health and Safety Officer",
        ),
    },
    {
        "id": "customer-service",
        "label": "Customer Service & Call Centre",
        "description": "Customer care, contact centre, client service and support roles.",
        "industries": ["Customer Service"],
        "skills": ["Customer Service", "Customer Support", "Communication", "CRM",
                   "Problem Solving", "Data Entry", "Call Handling", "Microsoft Office"],
        "target_titles": _t(
            "Customer Service Officer", "Customer Service Representative", "Customer Care Officer",
            "Customer Care Representative", "Customer Support Officer", "Customer Support Agent",
            "Customer Success Associate", "Client Service Officer", "Client Relations Officer",
            "Call Center Agent", "Call Centre Agent", "Contact Center Agent",
            "Call Center Representative", "Telesales Agent", "Help Desk Agent",
            "Support Agent", "Service Desk Officer", "Customer Service Assistant",
            "Customer Service Executive", "Customer Experience Officer",
            "Client Support Specialist", "Customer Relations Officer", "Front Desk Assistant",
            "Receptionist", "Guest Relations Officer", "Complaints Officer",
            "Retention Officer", "Customer Onboarding Officer",
        ),
    },
    {
        "id": "banking-operations",
        "label": "Banking Operations & Credit",
        "description": "Tellers, credit, branch operations, trade finance and banking support (non-accountant track).",
        "industries": ["Banking & Finance"],
        "skills": ["Banking Operations", "Credit Analysis", "Customer Service", "Cash Handling",
                   "Reconciliations", "KYC", "Loan Processing", "Excel", "Risk Assessment"],
        "target_titles": _t(
            "Bank Teller", "Teller", "Branch Teller", "Customer Service Officer - Banking",
            "Banking Officer", "Banking Assistant", "Branch Operations Officer",
            "Branch Operations Assistant", "Operations Officer - Banking", "Credit Analyst",
            "Senior Credit Analyst", "Credit Officer", "Credit Administrator",
            "Credit Control Officer", "Loans Officer", "Loan Officer", "Loan Processing Officer",
            "Relationship Officer", "Relationship Manager Assistant", "Corporate Banking Assistant",
            "Trade Finance Officer", "Trade Operations Analyst", "Remittance Officer",
            "Payments Officer", "Digital Banking Officer", "Mobile Money Officer",
            "Account Opening Officer", "KYC Officer", "Compliance Officer Assistant",
            "Risk Officer Assistant", "Recoveries Officer", "Collections Officer",
            "Debt Collection Officer", "Branch Accountant", "ATM Officer", "Card Operations Officer",
            "Transaction Monitoring Analyst", "Settlement Officer", "Clearing Officer",
        ),
    },
    {
        "id": "media-creative",
        "label": "Media, Creative & Design",
        "description": "Design, content, video, photography and communications roles.",
        "industries": ["Media & Creative"],
        "skills": ["Graphic Design", "Photoshop", "Illustrator", "Video Editing",
                   "Content Writing", "Social Media", "Photography", "Adobe Premiere",
                   "Canva", "Copywriting"],
        "target_titles": _t(
            "Graphic Designer", "Junior Graphic Designer", "Visual Designer", "Creative Designer",
            "Motion Graphics Designer", "Video Editor", "Video Producer", "Videographer",
            "Photographer", "Content Creator", "Content Writer", "Copywriter",
            "Social Media Manager", "Social Media Officer", "Digital Content Officer",
            "Communications Officer", "Communications Assistant", "PR Assistant",
            "Journalist", "Reporter", "News Reporter", "Editor", "Assistant Editor",
            "Scriptwriter", "Presenter", "Radio Presenter", "Producer Assistant",
            "Animator", "Illustrator", "UI Designer", "UX Designer", "Brand Designer",
            "Marketing Designer", "Creative Writer", "Blogger", "Podcast Producer",
        ),
    },
    {
        "id": "hospitality-tourism",
        "label": "Hospitality & Tourism",
        "description": "Hotel, restaurant, travel and tour operations roles.",
        "industries": ["Hospitality & Tourism"],
        "skills": ["Customer Service", "Front Office", "Food and Beverage", "Housekeeping",
                   "Communication", "Cash Handling", "Reservations", "Tour Guiding"],
        "target_titles": _t(
            "Front Office Officer", "Front Desk Officer", "Receptionist - Hotel",
            "Guest Relations Officer", "Concierge", "Bell Attendant", "Doorman",
            "Waiter", "Waitress", "Server", "Food and Beverage Attendant", "Bartender",
            "Barista", "Chef", "Assistant Chef", "Commis Chef", "Cook", "Kitchen Assistant",
            "Housekeeping Attendant", "Housekeeper", "Room Attendant", "Laundry Attendant",
            "Hotel Manager Assistant", "Duty Manager Assistant",
            "Reservations Officer", "Bookings Officer", "Travel Consultant",
            "Travel Agent", "Tour Consultant", "Tour Guide", "Safari Guide",
            "Tour Operations Officer", "Tour Operator Assistant", "Host", "Hostess",
            "Events Assistant", "Banquet Assistant", "Steward", "Catering Assistant",
        ),
    },
    {
        "id": "agriculture-environment",
        "label": "Agriculture & Environment",
        "description": "Farm, agronomy, livestock, forestry and environment roles.",
        "industries": ["Agriculture", "Environment"],
        "skills": ["Agronomy", "Crop Management", "Livestock Management", "Farm Management",
                   "Irrigation", "Data Collection", "Community Mobilization", "Report Writing"],
        "target_titles": _t(
            "Agronomist", "Assistant Agronomist", "Agricultural Officer", "Agriculture Officer",
            "Farm Manager", "Farm Supervisor", "Farm Assistant", "Farm Worker",
            "Crop Officer", "Crop Production Officer", "Horticulturist", "Horticulture Officer",
            "Livestock Officer", "Animal Health Assistant", "Veterinary Assistant",
            "Vet Assistant", "Dairy Officer", "Poultry Officer", "Extension Officer",
            "Agricultural Extension Officer", "Forestry Officer", "Forester",
            "Environmental Officer", "Environmentalist", "EIA Assistant",
            "Irrigation Officer", "Water Officer", "Fisheries Officer",
            "Agribusiness Officer", "Value Chain Officer", "Plantation Supervisor",
            "Greenhouse Officer", "Mechanization Officer", "Community Development Officer",
        ),
    },
    {
        "id": "general-entry-level",
        "label": "General & Entry Level",
        "description": "Broad entry-level, support, driving, security and general labour roles for first jobs and career starters.",
        "industries": ["General"],
        "skills": ["Communication", "Customer Service", "Data Entry", "Microsoft Excel",
                   "Teamwork", "Time Management", "Cash Handling", "Record Keeping"],
        "target_titles": _t(
            "General Worker", "General Labourer", "Casual Worker", "Factory Worker",
            "Production Assistant", "Machine Operator Assistant", "Packer", "Packaging Assistant",
            "Shop Assistant", "Shop Attendant", "Sales Assistant", "Retail Assistant",
            "Supermarket Attendant", "Cashier", "Till Operator", "Driver", "Delivery Driver",
            "Van Driver", "Truck Driver Assistant", "Rider", "Motorcycle Rider", "Boda Rider",
            "Security Guard", "Security Officer", "Gate Keeper", "Watchman",
            "Cleaner", "Office Cleaner", "Steward", "Messenger", "Office Messenger",
            "Errand Boy", "Househelp", "Domestic Worker", "Babysitter", "Nanny",
            "Loader", "Offloader", "Store Assistant", "Stores Attendant", "Pump Attendant",
            "Petrol Station Attendant", "Car Wash Attendant", "Janitor", "Groundskeeper",
            "Gardener", "Groundsworker", "Trainee", "Intern", "Attaché", "Entry Level Assistant",
        ),
    },
]

def templates_public(custom=None):
    """JSON-safe template list for the wizard/profile pickers. `custom` is an
    optional list of user-created templates (validated dicts, stored in
    settings) appended after the built-ins, flagged custom=True."""
    out = [{"id": t["id"], "label": t["label"], "description": t["description"],
            "industries": t.get("industries", []), "skills": t.get("skills", []),
            "target_titles": list(t["target_titles"]), "custom": False} for t in PROFESSION_TEMPLATES]
    for t in (custom or []):
        try:
            out.append({**validate_custom_template(t), "custom": True})
        except Exception:
            continue  # a corrupt stored entry must never break the picker
    return out

def _slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:48] or "custom"

def validate_custom_template(raw, existing_ids=()):
    """Clean/validate a user- or AI-created custom template. Raises
    ValueError with a user-readable message on anything unusable.
    Returns {id, label, description, industries, skills, target_titles}."""
    if not isinstance(raw, dict):
        raise ValueError("template must be an object")
    label = str(raw.get("label") or "").strip()[:80]
    titles, seen = [], set()
    for t in raw.get("target_titles") or []:
        t = str(t or "").strip()[:80]
        if t and t.casefold() not in seen:
            seen.add(t.casefold()); titles.append(t)
    if len(titles) < 5:
        raise ValueError("a template needs at least 5 target titles — add more roles first")
    def _clean_list(vals, cap, each=60):
        out, seen2 = [], set()
        for v in vals or []:
            v = str(v or "").strip()[:each]
            if v and v.casefold() not in seen2:
                seen2.add(v.casefold()); out.append(v)
            if len(out) >= cap: break
        return out
    base_id = str(raw.get("id") or "").strip()[:60] or ("custom-" + _slug(label or "my cv"))
    if not base_id.startswith("custom-"):
        base_id = "custom-" + base_id
    tid, n = base_id, 2
    existing = {str(x).casefold() for x in existing_ids}
    while tid.casefold() in existing:
        tid = f"{base_id}-{n}"; n += 1
    return {
        "id": tid,
        "label": label or "My custom template",
        "description": str(raw.get("description") or "")[:220],
        "industries": _clean_list(raw.get("industries"), 5, 60),
        "skills": _clean_list(raw.get("skills"), 40, 60),
        "target_titles": titles[:120],
    }

def get_template(template_id):
    for t in PROFESSION_TEMPLATES:
        if t["id"] == template_id:
            return t
    return None

def match_template(text):
    """Best-matching template for free CV text: the template with the most
    of its OWN titles appearing (word-boundary) in the text. Returns the
    template dict or None (needs at least one exact title hit). Used only
    to SUGGEST target titles for the user's review — never auto-saved."""
    if not text:
        return None
    low = " " + re.sub(r"\s+", " ", text.lower()) + " "
    best, best_hits = None, 0
    for t in PROFESSION_TEMPLATES:
        hits = 0
        for title in t["target_titles"]:
            phrase = " " + re.sub(r"\s+", " ", title.lower()) + " "
            if phrase in low or _word_hit(title.lower(), low):
                hits += 1
        if hits > best_hits:
            best, best_hits = t, hits
    return best if best_hits >= 1 else None

def _word_hit(phrase, low_text):
    pat = r"(?<![a-z0-9])" + re.escape(phrase) + r"(?:s|es)?(?![a-z0-9])"
    return re.search(pat, low_text) is not None
