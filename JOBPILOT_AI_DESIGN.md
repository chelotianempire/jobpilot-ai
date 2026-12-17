# JOBPILOT AI

## Product Design & Technical Blueprint

**Document type:** Product Requirements Document (PRD) + Solution
Architecture\
**Version:** 1.0\
**Status:** Initial design specification\
**Product direction:** Email-first autonomous job application platform
with online-form automation and manual handoff

------------------------------------------------------------------------

## 1. Executive Summary

JobPilot AI is a job discovery and application automation platform. A
user uploads their CV and supporting credentials once, configures job
preferences, connects an email account, and activates a background
agent.

The platform continuously discovers relevant vacancies, evaluates them
against the user's verified career profile, prepares tailored
applications, and applies through one of three routes:

1.  **Email application:** Compose and send a personalized application
    with appropriate attachments.
2.  **Online application form:** Complete and submit supported
    application forms using browser automation.
3.  **Manual handoff:** When automation cannot safely or reliably
    complete an application, save the exact continuation URL, explain
    what remains, and notify the user.

After submission, JobPilot records the application and monitors
connected email for acknowledgements, interview invitations,
assessments, rejections, and other employer responses.

### Product promise

**Upload your credentials once. Let JobPilot find opportunities, prepare
applications, submit what it can, and keep every application
organized.**

### Product principles

-   Email-first, but not email-only.
-   Automate repetitive work; hand off uncertainty.
-   Never invent qualifications, experience, credentials, or answers.
-   Never claim an application was submitted without evidence.
-   Preserve an auditable record of every action.
-   Respect job-board terms, website policies, privacy, and anti-abuse
    controls.
-   Keep the user in control of sensitive, consequential, or ambiguous
    actions.

------------------------------------------------------------------------

## 2. Goals, Non-Goals, and Success Measures

### 2.1 Goals

-   Create a reusable, structured professional profile from uploaded
    documents and user input.
-   Discover fresh vacancies from multiple permitted sources.
-   Match vacancies against skills, experience, qualifications,
    location, salary, and eligibility.
-   Generate tailored application emails, CV variants, and cover
    letters.
-   Send applications through an authorized email account.
-   Complete supported online forms.
-   Hand off unsupported or blocked applications with a direct link and
    clear instructions.
-   Track application status and supporting evidence.
-   Monitor employer responses in a connected inbox.
-   Provide useful activity reports and reminders.

### 2.2 Non-goals for the initial MVP

-   Guaranteeing interviews or employment.
-   Bypassing CAPTCHA, MFA, access controls, or anti-bot systems.
-   Applying to every vacancy regardless of relevance.
-   Creating false work history, qualifications, references, or
    eligibility claims.
-   Automatically completing assessments, tests, or video interviews on
    the user's behalf.
-   Sending messages to guessed or unverified recruitment addresses.
-   Supporting every job board or applicant tracking system from day
    one.

### 2.3 Product success metrics

  -----------------------------------------------------------------------
  Metric                              Definition
  ----------------------------------- -----------------------------------
  Relevant-job rate                   Discovered jobs accepted as
                                      relevant ÷ jobs reviewed

  Application completion rate         Successfully submitted applications
                                      ÷ applications started

  Email send success                  Applications accepted by email
                                      provider ÷ email attempts

  Form completion rate                Supported forms submitted ÷
                                      supported forms started

  Handoff completion rate             Manual handoffs completed by user ÷
                                      handoffs created

  Duplicate prevention rate           Duplicate attempts blocked ÷
                                      duplicate attempts detected

  Response detection accuracy         Correctly classified employer
                                      messages ÷ messages reviewed

  Interview conversion                Applications resulting in
                                      interviews ÷ submitted applications
  -----------------------------------------------------------------------

All dashboard metrics must be calculated from persisted records. Do not
display invented or illustrative numbers as live data.

------------------------------------------------------------------------

## 3. Users and Core Use Cases

### Primary user

A job seeker who wants to reduce the time spent searching, tailoring
documents, emailing employers, filling forms, and tracking responses.

### Core use cases

1.  Upload a CV, certificates, transcripts, testimonials, recommendation
    letters, employment letters, and portfolio material.
2.  Review and correct information extracted from documents.
3.  Configure job titles, industries, locations, remote preferences,
    salary expectations, and exclusions.
4.  Connect Gmail or another supported email provider using OAuth.
5.  Activate or pause the job-search agent.
6.  Review discovered vacancies and match explanations.
7.  Allow strong matches to be automatically applied to, subject to
    configured rules.
8.  Review or complete manual handoffs.
9.  See every application, the documents sent, the recipient, the source
    URL, and submission evidence.
10. Receive alerts when employers respond.
11. Prepare follow-up messages and interview reminders.

------------------------------------------------------------------------

## 4. Functional Modules

### 4.1 Account, Authentication, and Settings

Responsibilities: - User registration and sign-in. - Session management
and account recovery. - User preferences and timezone. - Connected
account management. - Consent and automation permissions. - Data export
and account deletion controls.

Requirements: - Use secure authentication and short-lived sessions. -
Store provider OAuth tokens encrypted at rest. - Support disconnecting
an integration and revoking stored credentials. - Keep user data
logically isolated by tenant/user ID.

### 4.2 Career Vault

The Career Vault stores original documents and derived versions.

#### Supported categories

-   Curriculum vitae / résumé.
-   Academic certificates.
-   Academic transcripts.
-   Professional certificates and licences.
-   Testimonials.
-   Recommendation letters.
-   Employment and experience letters.
-   Portfolio and work samples.
-   Personal statements.
-   Other supporting documents.

#### Document workflow

1.  Upload file.
2.  Validate file type, size, and safety.
3.  Store original in private object storage.
4.  Extract text from native documents.
5.  Apply OCR to scanned documents when needed.
6.  Classify document category.
7.  Extract structured facts.
8.  Show extracted facts for user verification.
9.  Save confirmed facts to the career profile.
10. Make the document available for application selection.

#### Document metadata

-   `id`
-   `user_id`
-   `original_filename`
-   `mime_type`
-   `file_size`
-   `storage_key`
-   `document_category`
-   `issuer_or_institution`
-   `issue_date`
-   `expiry_date`
-   `verification_status`
-   `extraction_status`
-   `created_at`
-   `updated_at`

Keep originals immutable. Replacements create new document versions.
AI-generated CVs and cover letters must be stored as generated artifacts
and must never overwrite source credentials.

### 4.3 Career Profile

Maintain structured, reusable information:

  Section          Example fields
  ---------------- ---------------------------------------------------
  Identity         Full name, email, phone
  Location         Country, city, relocation preference
  Education        Institution, qualification, course, dates
  Employment       Employer, role, industry, dates, responsibilities
  Skills           Skill, proficiency, evidence source
  Certifications   Name, issuer, date, expiry
  Achievements     Achievement, description, evidence
  Preferences      Job titles, industries, work arrangement
  Compensation     Minimum salary, currency, expected salary
  Availability     Notice period, working hours
  Eligibility      Work authorization and location constraints
  References       Name, relationship, contact, permission status

Every fact should have a provenance label: - Extracted from a
document. - Entered by the user. - Confirmed by the user. - Derived by
AI and awaiting confirmation.

AI must not treat an unconfirmed inference as a verified fact.

### 4.4 Job Discovery

Sources may include: - Official job-board APIs and feeds. - Public
company career pages. - Recruitment agency websites. - Remote-job
platforms. - Employer newsletters and job alerts. - Supported ATS public
vacancy pages.

Use permitted access methods. Respect robots policies, terms of service,
rate limits, and source-specific restrictions. Prefer APIs, feeds, and
public pages over brittle scraping.

#### Job record fields

-   Job title.
-   Employer name.
-   Description.
-   Requirements.
-   Location.
-   Work arrangement.
-   Salary and currency, if disclosed.
-   Publication date.
-   Closing date.
-   Application method.
-   Application email, if explicitly listed.
-   Application URL.
-   Source name and source URL.
-   Date discovered.
-   Last verified date.
-   Vacancy status.

#### Discovery rules

-   Normalize job titles, employer names, and URLs.
-   Detect duplicate vacancies across sources.
-   Re-check whether a vacancy remains open before applying.
-   Prioritize recently published jobs.
-   Preserve source provenance.
-   Flag suspicious listings for review.
-   Do not infer that a role is remote or open to a country unless the
    listing supports it.

### 4.5 AI Matching Engine

The matching engine compares vacancy requirements with the career
profile and preferences.

Suggested initial score:

  Criterion                          Weight
  ------------------------------ ----------
  Skills alignment                      25%
  Relevant experience                   20%
  Education and qualifications          15%
  Responsibilities alignment            15%
  Location and eligibility              10%
  Salary and work preferences           10%
  Other requirements                     5%
  **Total**                        **100%**

Suggested configurable bands: - 85--100: Strong match. - 70--84: Good
match. - 55--69: Review. - Below 55: Normally exclude.

Hard constraints must override the numerical score. Examples include
mandatory work authorization, required location, essential licence, or a
qualification explicitly stated as mandatory.

Each match must include: - Overall score. - Evidence supporting the
match. - Missing or uncertain requirements. - Hard-constraint checks. -
Recommendation: eligible, review, or exclude. - Model and rules version
used.

Do not use protected or sensitive personal attributes to rank
candidates.

### 4.6 Application Content Generator

Generate: - Application email subject. - Personalized email body. -
Cover letter. - Vacancy-specific CV variant. - Answers to ordinary
factual screening questions.

Rules: - Use only confirmed career facts. - Do not invent skills, years
of experience, qualifications, achievements, salary history, or work
authorization. - Preserve the user's original CV. - Keep a copy of every
generated artifact. - Record which source facts informed each generated
claim. - Flag questions that require user judgment or missing
information.

### 4.7 Application Router

The router identifies the application channel and dispatches work to the
appropriate agent.

#### Channel A: Email

1.  Read the vacancy's application instructions.
2.  Extract the recruitment email explicitly supplied by the employer.
3.  Verify the recipient against the original source.
4.  Check for an existing application to the same vacancy.
5.  Select the most relevant CV and requested documents.
6.  Generate subject and message.
7.  Apply configured approval rules.
8.  Send through the connected email provider.
9.  Persist provider message ID, timestamp, recipient, attachments, and
    result.
10. Track bounce or delivery events when available.

Never guess a recruitment address and send an application to it without
verification.

#### Channel B: Online form

Use Playwright for supported browser workflows.

1.  Open the original application URL.
2.  Confirm the page and employer match the vacancy.
3.  Identify form fields.
4.  Map fields to confirmed profile facts.
5.  Fill ordinary factual fields.
6.  Upload requested documents.
7.  Validate required fields.
8.  Pause for approval where configured.
9.  Submit only when the workflow is supported and safe.
10. Capture confirmation text, reference number, screenshot or page
    evidence where appropriate.
11. Save the result to the application record.

Do not bypass CAPTCHA, MFA, access controls, or anti-bot protections. Do
not automatically answer legal declarations, demographic questions,
assessments, or sensitive questions unless the user has explicitly
supplied and approved the relevant answer and the workflow permits
automation.

#### Channel C: Manual handoff

Create a handoff when: - CAPTCHA or MFA is required. - The portal blocks
automation. - The form is unsupported or ambiguous. - A required answer
is missing. - The employer requests a test, video, or personal
response. - A legal declaration or sensitive question requires user
action. - The page is broken or inaccessible.

Handoff record: - Vacancy and employer. - Exact continuation URL. -
Reason automation stopped. - Fields already completed, if safely
retained. - Remaining actions. - Selected documents. - Deadline. -
Created timestamp. - Handoff status.

The dashboard must provide a clear **Continue application** link. Do not
mark the application as submitted until submission is confirmed.

### 4.8 Application Tracker

Suggested statuses: - Discovered. - Matched. - Prepared. - Awaiting
approval. - Sending. - Submitted. - Acknowledged. - Manual action
required. - Follow-up due. - Interview. - Assessment requested. -
Rejected. - Offer received. - Accepted. - Declined. - Withdrawn. -
Failed / expired.

Maintain a full event history. Status changes must be auditable and
should not erase prior events.

### 4.9 Inbox Intelligence

Connect email through OAuth with least-privilege scopes.

Responsibilities: - Monitor relevant messages. - Identify recruiter and
employer responses. - Match replies to applications using message
thread, sender, employer, vacancy, and subject evidence. - Classify
acknowledgements, interview invitations, assessments, rejections,
document requests, and other correspondence. - Extract dates and
deadlines. - Notify the user. - Link every detected response to its
source email.

Avoid relying on subject line alone. Ambiguous matches should be queued
for user review.

Do not send automatic replies that make commitments, disclose sensitive
information, or answer substantive recruiter questions without
authorization.

### 4.10 Follow-up and Notifications

-   Configurable follow-up intervals.
-   Business-day-aware reminders.
-   Draft follow-up messages.
-   User approval before sending follow-ups by default.
-   Notifications for interviews, assessments, deadlines, and manual
    handoffs.
-   Daily or weekly activity summaries.
-   Integration-health warnings.

### 4.11 Analytics

Track: - Jobs discovered. - Jobs passing eligibility checks. - Strong
matches. - Applications prepared. - Emails sent. - Forms submitted. -
Manual handoffs. - Employer responses. - Interviews. - Offers. -
Rejections. - Conversion by source, role category, and application
method.

Show denominators and date ranges for rates. Avoid presenting
correlation as proof that a particular CV or source caused success.

------------------------------------------------------------------------

## 5. User Experience and Main Screens

### 5.1 Navigation

1.  Overview
2.  Career Vault
3.  My Profile
4.  Job Discovery
5.  Applications
6.  Manual Handoffs
7.  Inbox & Responses
8.  Analytics
9.  Integrations
10. Settings

### 5.2 Overview dashboard

Display: - Agent state: On, Paused, Needs attention. - Last successful
scan. - Jobs discovered today / this week. - Strong matches. -
Applications sent. - Manual handoffs awaiting action. - Employer
responses. - Upcoming interviews and deadlines. - Recent activity.

Primary actions: - Start / pause agent. - Upload documents. - Review
strong matches. - Continue pending applications. - Review employer
responses.

### 5.3 Career Vault screen

Features: - Drag-and-drop upload. - Category filters. - File preview. -
Extracted information review. - Verification indicator. - Expiry
reminders. - Version history. - Delete and replace controls.

### 5.4 Job Discovery screen

Each job card should show: - Role and employer. - Location and work
arrangement. - Salary, if known. - Published date. - Match score and
explanation. - Application method. - Original vacancy link. -
Eligibility warnings. - Current processing status.

### 5.5 Applications screen

Provide table and kanban views. Filters: - Status. - Employer. - Role
category. - Application date. - Application method. - Source. - Match
score.

Application detail page should show: - Vacancy snapshot. - Original
source. - Recipient or portal URL. - Documents sent. - Generated email /
cover letter. - Submission confirmation. - Message thread. - Status
timeline. - Follow-up history.

### 5.6 Manual Handoffs screen

Show: - Employer and role. - Exact continuation link. - Why automation
stopped. - What is already completed. - What the user must do. -
Required documents. - Closing date. - Mark as completed / no longer
pursuing.

### 5.7 Inbox screen

Display classified employer messages grouped by application, with: -
Sender. - Employer. - Vacancy. - Message category. - Received date. -
Extracted deadline or interview date. - Original message link. -
Suggested next action.

------------------------------------------------------------------------

## 6. System Architecture

### 6.1 High-level components

``` mermaid
flowchart TB
    U[User / Web Dashboard] --> API[FastAPI Backend]
    API --> AUTH[Authentication & Authorization]
    API --> DB[(PostgreSQL)]
    API --> FS[(Private Object Storage)]
    API --> Q[Redis Queue]

    Q --> ORCH[Task Orchestrator]
    ORCH --> DISC[Discovery Workers]
    ORCH --> MATCH[Matching Worker]
    ORCH --> DOC[Document Processing Worker]
    ORCH --> GEN[Application Generation Worker]
    ORCH --> EMAIL[Email Application Worker]
    ORCH --> BROWSER[Browser Automation Worker]
    ORCH --> INBOX[Inbox Monitoring Worker]
    ORCH --> TRACK[Tracking & Notification Worker]

    DISC --> SOURCES[Permitted Job Sources]
    MATCH --> LLM[AI Model Provider]
    DOC --> OCR[Parser / OCR]
    GEN --> LLM
    EMAIL --> PROVIDER[Email Provider API]
    BROWSER --> PORTALS[Supported Employer Portals]
    INBOX --> PROVIDER

    DISC --> DB
    MATCH --> DB
    DOC --> FS
    GEN --> FS
    EMAIL --> DB
    BROWSER --> DB
    INBOX --> DB
    TRACK --> DB
    API --> DB
```

### 6.2 Recommended stack

  -----------------------------------------------------------------------
  Layer                   Technology              Role
  ----------------------- ----------------------- -----------------------
  Frontend                Next.js + React         Web dashboard

  UI                      Tailwind CSS +          Design system
                          shadcn/ui               

  Backend                 Python + FastAPI        API and business logic

  Database                PostgreSQL              Persistent records

  ORM / migrations        SQLAlchemy + Alembic    Data model management

  Queue                   Redis                   Task broker and
                                                  coordination

  Workers                 Celery                  Background execution

  Browser automation      Playwright              Supported form
                                                  automation

  AI                      OpenAI API or           Extraction, matching,
                          compatible provider     generation

  Email                   Gmail API; later        Sending and monitoring
                          Microsoft Graph         

  File storage            S3-compatible private   Original and generated
                          storage                 files

  Document parsing        python-docx, PyMuPDF,   Text extraction
                          OCR                     

  Deployment              Docker Compose          Reproducible services
                          initially               
  -----------------------------------------------------------------------

### 6.3 Background processing

The platform must continue running when the user closes the browser.

Use: - Scheduled discovery jobs. - Queue-based task execution. - Retry
policies with exponential backoff for transient failures. - Per-source
rate limits. - Idempotency keys for application submissions. - Worker
health checks. - Persistent task and audit logs. - Dead-letter queue for
repeatedly failing tasks.

For uncertain submission outcomes, reconcile with the email provider or
employer portal before retrying. Never blindly resend.

------------------------------------------------------------------------

## 7. Database Design

Use UUID primary keys, UTC timestamps, foreign keys, and tenant/user
scoping.

### 7.1 Core tables

  -----------------------------------------------------------------------
  Table                               Purpose
  ----------------------------------- -----------------------------------
  users                               Account and authentication identity

  user_settings                       Timezone, notification and
                                      automation preferences

  career_profiles                     Structured professional profile

  career_facts                        Individual verified or unverified
                                      facts and provenance

  documents                           Original and generated document
                                      metadata

  document_versions                   Version history

  document_extractions                OCR and parsing results

  job_preferences                     Search, salary, location and role
                                      filters

  job_sources                         Configured discovery sources

  jobs                                Normalized vacancy records

  job_matches                         Match scores, evidence and
                                      eligibility checks

  generated_artifacts                 Tailored CVs, cover letters and
                                      email drafts

  integrations                        Connected email and other provider
                                      accounts

  applications                        One record per vacancy application

  application_documents               Documents associated with an
                                      application

  application_events                  Append-only application history

  application_attempts                Email or form submission attempts

  manual_handoffs                     User-completion tasks

  email_messages                      Provider message metadata and
                                      classification

  follow_up_tasks                     Reminders and follow-up drafts

  notifications                       User-facing alerts

  automation_runs                     Background execution records

  audit_logs                          Security and consequential action
                                      history
  -----------------------------------------------------------------------

### 7.2 Important data relationships

``` mermaid
erDiagram
    USERS ||--|| CAREER_PROFILES : owns
    USERS ||--o{ DOCUMENTS : uploads
    USERS ||--o{ JOB_PREFERENCES : configures
    USERS ||--o{ JOBS : discovers
    USERS ||--o{ INTEGRATIONS : connects
    CAREER_PROFILES ||--o{ CAREER_FACTS : contains
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : has
    JOBS ||--o{ JOB_MATCHES : receives
    JOBS ||--o{ APPLICATIONS : generates
    APPLICATIONS ||--o{ APPLICATION_DOCUMENTS : uses
    APPLICATIONS ||--o{ APPLICATION_EVENTS : records
    APPLICATIONS ||--o{ APPLICATION_ATTEMPTS : has
    APPLICATIONS ||--o{ MANUAL_HANDOFFS : may_need
    APPLICATIONS ||--o{ EMAIL_MESSAGES : receives
    APPLICATIONS ||--o{ FOLLOW_UP_TASKS : schedules
```

### 7.3 Data integrity rules

-   Unique normalized vacancy key per user or shared job index, as
    appropriate.
-   Prevent duplicate active applications for the same vacancy and user.
-   Preserve immutable original document versions.
-   Store application events as an append-only history.
-   Store submission evidence and provider IDs.
-   Use foreign keys and cascade policies deliberately.
-   Encrypt sensitive fields and provider tokens.
-   Avoid storing full email bodies when metadata or limited excerpts
    are sufficient; follow the user's retention settings.

------------------------------------------------------------------------

## 8. API Design

Initial REST API outline:

  --------------------------------------------------------------------------------------------
  Method                  Endpoint                                     Purpose
  ----------------------- -------------------------------------------- -----------------------
  POST                    `/api/v1/documents`                          Upload document

  GET                     `/api/v1/documents`                          List career documents

  GET                     `/api/v1/profile`                            Retrieve career profile

  PATCH                   `/api/v1/profile`                            Update profile

  POST                    `/api/v1/profile/extractions/{id}/confirm`   Confirm extracted facts

  GET                     `/api/v1/jobs`                               Search discovered jobs

  GET                     `/api/v1/jobs/{id}`                          View vacancy

  POST                    `/api/v1/jobs/{id}/match`                    Evaluate match

  POST                    `/api/v1/agent/start`                        Activate background
                                                                       agent

  POST                    `/api/v1/agent/pause`                        Pause background agent

  GET                     `/api/v1/applications`                       List applications

  GET                     `/api/v1/applications/{id}`                  Application details

  POST                    `/api/v1/applications/{id}/approve`          Approve prepared
                                                                       application

  POST                    `/api/v1/applications/{id}/submit`           Execute authorized
                                                                       submission

  GET                     `/api/v1/handoffs`                           List manual handoffs

  POST                    `/api/v1/handoffs/{id}/complete`             Mark handoff complete

  GET                     `/api/v1/messages`                           List detected employer
                                                                       messages

  POST                    `/api/v1/integrations/gmail/connect`         Start Gmail OAuth

  DELETE                  `/api/v1/integrations/{id}`                  Disconnect integration

  GET                     `/api/v1/analytics/summary`                  Retrieve dashboard
                                                                       metrics
  --------------------------------------------------------------------------------------------

All endpoints require authorization, validation, rate limiting where
appropriate, and audit logging for consequential actions.

------------------------------------------------------------------------

## 9. Agent Responsibilities

Use specialized workers coordinated by a central orchestrator. Agents
should have narrow permissions and structured inputs/outputs.

  -----------------------------------------------------------------------
  Agent                   Responsibility          Must not do
  ----------------------- ----------------------- -----------------------
  Discovery Agent         Find and normalize      Submit applications
                          vacancies               

  Verification Agent      Check source, freshness Invent employer details
                          and legitimacy signals  

  Matching Agent          Score vacancy against   Override hard
                          profile                 eligibility constraints

  Document Agent          Extract and classify    Alter original files
                          uploaded documents      

  Profile Agent           Maintain confirmed      Promote guesses to
                          career facts            verified facts

  Generation Agent        Create tailored         Invent qualifications
                          application materials   

  Email Agent             Send                    Guess recipient
                          approved/authorized     addresses
                          applications            

  Browser Agent           Complete supported      Bypass CAPTCHA or MFA
                          forms                   

  Handoff Agent           Prepare continuation    Mark unsubmitted
                          tasks                   applications as
                                                  submitted

  Inbox Agent             Classify employer       Send unauthorized
                          replies                 substantive replies

  Tracking Agent          Maintain statuses and   Delete audit history
                          events                  

  Notification Agent      Deliver alerts and      Expose private data to
                          reports                 other users
  -----------------------------------------------------------------------

Every agent action should include: - Task ID. - User ID. - Input
references. - Output schema. - Tool permissions. - Status. - Error
information. - Execution timestamps. - Audit event.

------------------------------------------------------------------------

## 10. Automation Policy and Approval Modes

Provide three user-selectable modes.

### Mode A: Approval-first

The agent discovers and prepares applications. The user approves each
application before sending or submitting.

### Mode B: Hybrid

The agent automatically applies to strong, eligible matches using
verified information and authorized workflows. It asks for approval when
confidence is lower or a consequential answer is required.

### Mode C: Automatic within strict rules

The agent submits applications that meet the user's configured criteria
and approved automation policy. It still stops for: - Missing or
contradictory facts. - Sensitive questions. - Legal declarations. -
Assessments and tests. - CAPTCHA or MFA. - Unverified recipients. -
Unsupported portals. - Unclear or changed application terms.

Default recommendation: **Hybrid mode**.

Users must be able to pause the agent immediately, inspect pending
actions, revoke email access, and review an audit trail.

------------------------------------------------------------------------

## 11. Security, Privacy, and Compliance

The platform stores CVs, contact details, certificates, employment
records, and email content. Security is a core requirement.

### Security controls

-   HTTPS for all network traffic.
-   Encryption at rest for files, database backups, and secrets.
-   OAuth for connected email accounts; never ask users to provide their
    email password.
-   Least-privilege OAuth scopes.
-   Secure token storage and rotation.
-   Role-based authorization.
-   Per-user/tenant data isolation.
-   Malware scanning and file validation on upload.
-   Private object storage with expiring signed URLs.
-   Audit logs for document access and application submission.
-   Configurable retention and deletion.
-   Backup and recovery procedures.
-   Dependency and container vulnerability scanning.

### Privacy controls

-   Clear consent before connecting email.
-   Explain what inbox data is accessed and why.
-   Allow users to disconnect integrations.
-   Allow export and deletion of profile and documents.
-   Limit stored email content to what the product needs.
-   Never share documents with an employer without an
    application-specific purpose.
-   Do not use uploaded credentials to train models without separate,
    explicit consent.

### Operational safeguards

-   Respect source terms and rate limits.
-   Do not circumvent CAPTCHA, MFA, paywalls, or access restrictions.
-   Do not fabricate or misrepresent applicant information.
-   Avoid spam-like high-volume applications.
-   Use verified application channels.
-   Preserve evidence of submission.
-   Notify users when a source or integration stops working.

For a commercial launch, obtain jurisdiction-specific legal and privacy
review, including applicable Kenyan data protection obligations and the
rules of markets in which the service operates.

------------------------------------------------------------------------

## 12. MVP Scope and Development Roadmap

Build in stages. The first milestone should produce a useful job
discovery and application workflow before attempting broad browser
automation.

### Phase 1 --- Foundation

Deliver: - Authentication. - Career Vault. - Document upload and
extraction. - Editable career profile. - Job preferences. - Basic
dashboard. - PostgreSQL schema and audit foundation.

Acceptance criteria: - User can upload and categorize multiple
documents. - Extracted facts can be reviewed and corrected. - Original
files remain unchanged. - Profile facts retain provenance.

### Phase 2 --- Job discovery and matching

Deliver: - Initial permitted job sources. - Vacancy normalization. -
Duplicate detection. - Freshness checks. - Matching engine. - Job
discovery interface.

Acceptance criteria: - Every job retains source URL and discovery
timestamp. - Duplicate jobs are detected. - Match explanations identify
supporting and missing requirements. - Hard eligibility rules are
enforced.

### Phase 3 --- Email applications

Deliver: - Gmail OAuth. - Application email generator. - CV and
credential selection. - Approval workflow. - Email submission. -
Application tracker.

Acceptance criteria: - Recipient must be supported by the vacancy or
verified employer source. - User can inspect generated email and
attachments. - Successful send is recorded with provider message ID. -
Failed sends are visible and retry-safe. - Duplicate applications are
blocked.

### Phase 4 --- Online forms and handoffs

Deliver: - Playwright worker. - Supported form field mapping. - Document
upload. - Submission evidence. - Manual handoff queue. - Continuation
links and notifications.

Acceptance criteria: - Supported test forms can be completed reliably. -
Unsupported forms create a handoff. - CAPTCHA and MFA are handed to the
user. - A form is not marked submitted without confirmation.

### Phase 5 --- Inbox intelligence

Deliver: - Inbox monitoring. - Message-to-application matching. - Reply
classification. - Interview and assessment extraction. - Follow-up
reminders. - Daily activity reports.

Acceptance criteria: - Employer replies can be linked to applications. -
Ambiguous matches are flagged for review. - Important dates generate
notifications. - No unauthorized substantive replies are sent.

### Phase 6 --- Reliability and multi-user readiness

Deliver: - Worker monitoring. - Retry and dead-letter handling. - Source
health monitoring. - Data export and deletion. - Security review. -
Multi-tenant isolation. - Billing and usage controls if commercialized.

------------------------------------------------------------------------

## 13. Suggested Repository Structure

``` text
jobpilot-ai/
├── apps/
│   └── web/                       # Next.js dashboard
│       ├── app/
│       ├── components/
│       ├── features/
│       │   ├── dashboard/
│       │   ├── career-vault/
│       │   ├── profile/
│       │   ├── discovery/
│       │   ├── applications/
│       │   ├── handoffs/
│       │   ├── inbox/
│       │   └── analytics/
│       └── lib/
├── services/
│   └── api/                       # FastAPI backend
│       ├── routes/
│       ├── schemas/
│       ├── models/
│       ├── services/
│       ├── auth/
│       └── main.py
├── workers/
│   ├── discovery/
│   ├── matching/
│   ├── documents/
│   ├── generation/
│   ├── email/
│   ├── browser/
│   ├── inbox/
│   └── notifications/
├── shared/
│   ├── prompts/
│   ├── schemas/
│   ├── policies/
│   └── utils/
├── migrations/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── browser/
│   └── security/
├── infrastructure/
│   ├── docker/
│   └── deployment/
├── docs/
│   ├── DESIGN.md
│   ├── API.md
│   └── OPERATIONS.md
├── docker-compose.yml
├── .env.example
└── README.md
```

------------------------------------------------------------------------

## 14. Testing Strategy

### Unit tests

-   Document categorization and extraction validation.
-   Match score calculation.
-   Duplicate detection.
-   Recipient validation.
-   Application state transitions.
-   Email classification.
-   Permission enforcement.

### Integration tests

-   File storage and database consistency.
-   Gmail OAuth and send workflow.
-   Inbox synchronization.
-   Queue retries and worker recovery.
-   Notification delivery.

### Browser tests

-   Supported form field mapping.
-   CV upload.
-   Validation errors.
-   Confirmation detection.
-   CAPTCHA/MFA handoff.
-   Session expiration.
-   Portal layout changes.

### End-to-end tests

Use controlled test vacancies and test inboxes. Never send test
applications to real employers.

### Reliability tests

-   Worker crashes.
-   Duplicate task delivery.
-   Email provider timeout.
-   Browser timeout.
-   Database interruption.
-   OAuth revocation.
-   Ambiguous submission outcome.

------------------------------------------------------------------------

## 15. Deployment and Operations

Initial deployment can use Docker Compose on a VPS.

Services: - Web frontend. - API backend. - PostgreSQL. - Redis. - Celery
worker(s). - Scheduler. - Browser automation worker. - Reverse proxy. -
Private file storage provider.

Production requirements: - Separate development, staging, and production
environments. - Managed secrets; do not commit `.env` files. - Automated
database backups. - File backup and restore tests. - Centralized
structured logs. - Error monitoring. - Worker health checks. - Usage and
cost monitoring. - Controlled model and prompt versioning.

Browser workers should run in isolated containers with restricted
network access and no unnecessary access to internal infrastructure.

------------------------------------------------------------------------

## 16. Key Risks and Mitigations

  -----------------------------------------------------------------------
  Risk                                Mitigation
  ----------------------------------- -----------------------------------
  Job source changes its website      Source adapters, monitoring,
                                      graceful disablement

  Duplicate vacancy                   URL and normalized employer/title
                                      matching

  Incorrect AI-generated claim        Verified facts, provenance, user
                                      review

  Wrong recipient                     Use employer-published application
                                      address

  Email bounce                        Track provider events and mark
                                      delivery failure

  Form submission uncertainty         Reconcile before retrying

  CAPTCHA/MFA                         Manual handoff

  Portal blocks automation            Stop and provide continuation link

  Sensitive information exposure      Encryption, least privilege, access
                                      logs

  Spam-like behavior                  Match thresholds, source rules,
                                      rate limits

  AI cost escalation                  Model routing, caching, quotas and
                                      usage limits

  Inbox misclassification             Confidence thresholds and review
                                      queue
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 17. Recommended MVP Build Order

To avoid building too much at once, implement this exact sequence:

1.  Authentication and user settings.
2.  Career Vault and document extraction.
3.  Editable verified career profile.
4.  Job preferences and source configuration.
5.  Job discovery and duplicate detection.
6.  AI matching and explanations.
7.  Gmail connection.
8.  Personalized email generation.
9.  Application approval and sending.
10. Application tracker.
11. Inbox response monitoring.
12. Manual handoff workflow.
13. Supported online form automation.
14. Analytics and operational hardening.

**Why this order:** Email applications are the fastest route to a useful
first product. Online form automation is more variable and should be
introduced after the career profile, matching, tracking, and application
infrastructure are reliable.

------------------------------------------------------------------------

## 18. Definition of Done

The first production-capable MVP is ready when a user can:

-   Create an account.
-   Upload a CV and supporting credentials.
-   Review and correct extracted career information.
-   Set job search preferences.
-   Connect an email account securely.
-   Discover new vacancies from configured sources.
-   See why a vacancy matches or does not match.
-   Generate a tailored application email.
-   Select and attach appropriate documents.
-   Approve and send an application.
-   See the application and its evidence in the tracker.
-   Receive and classify employer responses.
-   Get a manual continuation link when an online application cannot be
    completed.
-   Pause automation and revoke integrations.
-   Export or delete their data.

Online form automation can follow as the next release if it is not
sufficiently reliable for the initial MVP.

------------------------------------------------------------------------

## 19. Final Product Definition

JobPilot AI is not simply a job board, CV builder, email sender, or
browser bot.

It is a persistent career-automation platform with a verified
professional identity, multi-source vacancy discovery, AI-assisted
matching, email-first application submission, supported browser
automation, human handoff, application tracking, and inbox intelligence.

Its defining workflow is:

**Upload credentials → Configure preferences → Activate agent → Discover
jobs → Match opportunities → Apply by email or form → Hand off
exceptions → Track applications → Monitor responses.**

The system should optimize for relevant, truthful, traceable
applications---not raw application volume.
