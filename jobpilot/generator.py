"""Application content generator. Uses ONLY confirmed profile facts —
if a field is blank it is omitted, never invented."""

def _lines(*parts):
    return [p.strip() for p in parts if p and str(p).strip()]

def generate(profile, job, attachments=()):
    name = (profile.get("full_name") or "").strip()
    title = job.get("title") or "the position"
    company = job.get("company") or "your company"
    skills = [s.strip() for s in (profile.get("skills") or "").split(",") if s.strip()][:6]
    def sent(s):
        s = str(s).strip()
        return s if s.endswith((".", "!", "?")) else s + "."
    background = []
    if profile.get("summary"): background.append(sent(profile["summary"].strip()[:600]))
    if skills: background.append("Relevant skills include " + ", ".join(skills) + ".")
    if profile.get("experience"): background.append(sent("Experience: " + profile["experience"].strip()[:500]))
    if profile.get("education"): background.append(sent("Education: " + profile["education"].strip()[:300]))
    if profile.get("certifications"): background.append(sent("Certifications: " + profile["certifications"].strip()[:250]))
    if profile.get("languages"): background.append(sent("Languages: " + profile["languages"].strip()[:150]))
    bg = " ".join(background) or "Please refer to my attached CV for details of my background."
    contact_line = " · ".join(_lines(profile.get("email",""), profile.get("phone","")))
    contact = " ".join(_lines(profile.get("email",""), profile.get("phone",""), profile.get("location","")))
    # No sign-off block in the email body: the sender's own email signature
    # (in their mail app/account) follows the message — duplicating it here
    # would show the name/contact twice. Cover letters keep theirs below.
    attach_note = ""
    if attachments:
        attach_note = "\nAttached: " + ", ".join(attachments) + "\n"

    subject = f"Application for {title} - {name}" if name else f"Application for {title}"

    body = f"""Dear Hiring Team at {company},

I am writing to apply for the {title} position{_addr(job)}.

{bg}

I would welcome the opportunity to discuss how my background fits this role. I am available for an interview at your convenience.{_avail(profile)}
{attach_note}
Thank you for your consideration.
""".strip() + "\n"

    cover = f"""{name}
{contact}

Dear Hiring Team at {company},

Application for: {title}{_addr(job)}

I am pleased to submit my application for the {title} role at {company}. {bg}

I would be glad to provide certificates, transcripts or references on request, and I can attend an interview at a time that suits you.

Kind regards,
{name or 'Applicant'}
{contact}
"""
    return {"subject": subject, "body": body, "cover_letter": cover}

def _addr(job):
    loc = job.get("location") or ""
    return f" ({loc})" if loc and loc.lower() != "remote" else ""

def _avail(profile):
    a = (profile.get("availability") or "").strip()
    return f" Availability: {a}." if a else ""

def fchr(name):
    return f"{name}\n" if name else ""
