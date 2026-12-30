"""The types of documents that classify_types.py chooses from: domain, family, type.

The domains are those of the plan for document classification, and so are the families and types without a star; the
ones with a star were added, as that plan names only some. An ID stays when a name changes. A document has the deepest
place that is sure: a type, or only a family or a domain. Raise VERSION with each change.
"""

from dataclasses import dataclass

VERSION = 1
BETWEEN = " › "

# ID, name, and what it is where the name doesn't say it. Each deeper level has two spaces more.
REGISTRY = """
research | Research, Academic & Intellectual Property
  literature | Academic Literature
    journal_article | Journal Article | research or a review in a journal, also a preprint of one
    conference_paper | Conference Proceeding / Poster | a paper, an extended abstract or a poster of a conference
    thesis | Thesis / Dissertation * | for a degree
    book | Book / Monograph * | a whole book, also a textbook or a handbook
    book_chapter | Book Chapter * | one chapter, or a paper in a special publication or memoir
    working_paper | Working Paper / Preprint * | research that no journal or conference has
  property | Intellectual Property
    patent | Patent Grant
    patent_application | Patent Application *
    assignment | IP Licensing / Assignment Agreement
  operations | Research Operations
    study_report | Clinical Trial Protocol / Study Report
    proposal | Research Proposal / Grant Application *
    dataset | Dataset Documentation * | what a dataset has and how it was made, also a model card
technical | Technical, Engineering & Product
  procedures | Operational & Safety Procedures
    sop | Standard Operating Procedure | the steps of repeated work
    safety_data_sheet | Safety Data Sheet *
  product | Product & Technical Documentation *
    manual | User Manual / Guide * | how to use, install or repair something, also software documentation
    specification | Technical Specification / Data Sheet *
    standard | Technical Standard * | of a standards body
    drawing | Engineering Drawing / Plan *
  geoscience | Geoscience & Subsurface *
    geological_report | Geological / Geophysical Report * | a survey, a field study or a map explanation that is no journal article
    well_report | Well Report / Log * | drilling, logging, testing or completion of a well
    resource_report | Resource / Reserve Report * | of minerals, oil, gas or water
    geological_map | Geological Map / Atlas Sheet *
reports | Reports, Audits & Analytics
  corporate | Financial & Corporate Reports
    annual_report | Annual Report | a whole one, also with financial statements in it
    sustainability_report | Sustainability Report *
  audit | Audit & Inspection
    audit_report | Audit Report
    inspection_report | Inspection Report *
  event | Operational & Event Reports
    valuation | Appraisal / Valuation Report | of property or assets
    technical_report | Technical / Project Report * | work or results of an organization, for no journal
    incident_report | Incident Report *
  analysis | Market & Policy Analysis *
    white_paper | White Paper / Policy Brief *
    market_report | Market / Industry Report *
    statistics | Statistical Report *
financial | Financial, Accounting & Procurement
  billing | Billing & Payables
    commercial_invoice | Commercial Invoice | asks for payment, also a utility bill
    proforma_invoice | Proforma Invoice
    receipt | Receipt
  purchasing | Purchasing
    purchase_order | Purchase Order
    quote | Quote
    request | Request for Proposal / Quotation / Information
  banking | Banking & Treasury
    loan_agreement | Loan / Credit Facility Agreement
    bank_statement | Bank Statement *
  accounting | Accounting & Tax *
    financial_statement | Financial Statement | a standalone one
    tax_filing | Tax Filing *
legal | Legal, Governance & Compliance
  contracts | Contracts & Agreements *
    nda | Non-Disclosure Agreement
    services_agreement | Master Service Agreement / Services Contract
    sale_agreement | Purchase / Sale Agreement
  policies | Policies
    internal_policy | Internal Corporate Policy / Code of Conduct | rules of an organization, not steps
    privacy_policy | Privacy Policy / Data Processing Agreement
  regulatory | Litigation & Regulatory
    legal_notice | Subpoena / Summons / Legal Notice
    compliance_certificate | Compliance Certificate
    law | Law / Regulation *
hr | Human Resources & Identity (KYC)
  recruitment | Recruitment & Onboarding
    employment_contract | Employment Contract
    cv | Résumé / CV *
  management | Employee Management
    performance_review | Performance Review / Appraisal | of an employee
  identity | Identity Verification *
    passport | Passport
    id_card | National ID Card / Driver's License
    proof_of_address | Proof of Address
logistics | Logistics, Trade & Supply Chain
  transport | Transport & Shipping *
    bill_of_lading | Bill of Lading
    delivery_note | Delivery Note
  customs | Customs & Trade *
    customs_declaration | Customs Declaration *
healthcare | Healthcare, Clinical & Insurance
  clinical | Clinical Records *
    lab_result | Lab Test Result
    clinical_note | Clinical Note / Discharge Summary *
  admin | Medical Admin & Insurance
    medical_bill | Explanation of Benefits (EOB) / Medical Bill
property | Real Estate, Construction & Facilities
  ownership | Property Transactions & Ownership
    mortgage | Mortgage / Deed of Trust
    lease | Lease Agreement
  construction | Construction
    construction_contract | Construction Contract
    building_permit | Building Permit
communications | Communications, Marketing & General Admin
  marketing | Marketing & Collateral
    brochure | Brochure / Flyer / Poster | to promote something
    presentation | Presentation / Slides *
    press | Press Release / News / Blog Article *
  correspondence | Correspondence
    letter | Formal Business Letter
    email | Email *
    notice | Notice / Announcement
  admin | Administrative Forms & Pages *
    form | Form / Application *
    minutes | Agenda / Minutes *
    web_page | Web Page * | that is none of the other types
    cover_sheet | Cover Sheet / Separator Page
    unreadable | Blank / Unreadable / Noise Page
"""


@dataclass(frozen=True)
class Place:
    """A domain, a family or a type. path: the names from the domain on, as the metadata has them."""
    id: str
    name: str
    means: str
    depth: int
    path: str
    added: bool


def places() -> dict[str, Place]:
    found: dict[str, Place] = {}
    above: list[Place] = []
    for line in REGISTRY.strip().splitlines():
        name_, name, *means = (part.strip() for part in line.split(" | "))
        depth = (len(line) - len(line.lstrip())) // 2
        added, name = name.endswith("*"), name.rstrip("* ")
        above = above[:depth]
        place = Place(".".join([*(each.id for each in above[-1:]), name_]), name, " ".join(means), depth + 1,
                      BETWEEN.join([*(each.path for each in above[-1:]), name]), added)
        found[place.id] = place
        above.append(place)
    return found


PLACES = places()


def listed() -> str:
    """All of them for a model, a line for each."""
    return "\n".join(f"{'  ' * (each.depth - 1)}{each.id}: {each.name}{f' ({each.means})' if each.means else ''}" for each in PLACES.values())
