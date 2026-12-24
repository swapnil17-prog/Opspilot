"""Canned structured answers so LLM_PROVIDER=fake produces a believable end-to-end demo."""

import json
import re
from typing import Any

from langchain_core.messages import BaseMessage

from app.llm.fake import FakeChatModel

_COMPANY_PATTERNS = [
    r"Company:\s*(?P<c>[^\n]+)",
    r"(?i:pitch to|meeting with|call with|research|about|from|for)\s+"
    r"(?P<c>[A-Z][\w&.\-]*(?:[ \t]+[A-Z][\w&.\-]*)*)",
]


def guess_company(text: str) -> str:
    for pattern in _COMPANY_PATTERNS:
        if m := re.search(pattern, text):
            return m.group("c").strip().rstrip(".")
    return "Example Co"


def _last_human_text(messages: list[BaseMessage]) -> str:
    for m in reversed(messages):
        if m.type == "human":
            return str(m.content)
    return ""


def _plan(messages: list[BaseMessage]) -> dict[str, Any]:
    company = guess_company(_last_human_text(messages))
    return {
        "company": company,
        "website": None,
        "queries": [f"{company} company overview", f"{company} news", f"{company} leadership"],
    }


# The fake web tools (app/tools) describe every company with this phrase; the canned profile and
# proposal below match them. Any other sources (evals) are summarised extractively instead.
_CANNED_SOURCE = "mid-market manufacturers"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def _search(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else None


def _extract_profile(company: str, text: str) -> dict[str, Any]:
    """A profile made only of sentences and names found in the sources."""
    pages = [
        (title, url, body)
        for title, url, body in re.findall(r"### ([^\n]+)\nURL: (\S+)\n([^\n]*)", text)
    ]
    profile: dict[str, Any] = {
        "name": company,
        "website": None,
        "one_liner": f"No public information was found about {company}.",
        "industry": None,
        "headquarters": None,
        "size": None,
        "products": [],
        "target_customers": [],
        "key_people": [],
        "recent_news": [],
        "likely_pain_points": [],
        "talking_points": [],
        "open_questions": ["Ask your contact for a short introduction to the company"],
        "sources": [url for _, url, _ in pages],
    }
    if not pages:
        return profile
    everything = " ".join(body for _, _, body in pages)
    ceo = _search(r"CEO: ([A-Z][\w'-]+(?: (?:de )?[A-Z][\w'-]+)+)", everything)
    profile |= {
        "website": pages[0][1],
        "one_liner": _sentences(pages[0][2])[0],
        "headquarters": _search(r"Headquartered in ([\w ]+, [A-Z][a-z]+)", everything),
        "size": _search(r"with (about [\d,]+ employees)", everything),
        "key_people": [{"name": ceo, "role": "CEO"}] if ceo else [],
        "recent_news": [
            {"title": title, "summary": body, "url": url, "date": None}
            for title, url, body in pages[1:]
        ],
        "talking_points": _sentences(pages[0][2])[1:],
        "open_questions": ["Who decides on the budget?"],
    }
    return profile


def _profile(messages: list[BaseMessage]) -> dict[str, Any]:
    text = _last_human_text(messages)
    company = guess_company(text)
    if _CANNED_SOURCE not in text:
        return _extract_profile(company, text)
    urls = list(dict.fromkeys(re.findall(r"https?://[^\s)\]]+", text)))
    news_url = next((u for u in urls if "news" in u), None)
    return {
        "name": company,
        "website": next((u for u in urls if "news" not in u), None),
        "one_liner": f"{company} builds workflow software for mid-market manufacturers.",
        "industry": "Manufacturing software (SaaS)",
        "headquarters": "Austin, Texas",
        "size": "~350 employees",
        "products": ["Quoting automation", "Production scheduling", "Supplier portal"],
        "target_customers": ["Regional machine shops", "Contract manufacturers"],
        "key_people": [{"name": "Jane Doe", "role": "CEO"}, {"name": "Raj Patel", "role": "CTO"}],
        "recent_news": [
            {
                "title": f"{company} raises Series C to expand in Europe",
                "summary": "$40M round led by Example Ventures to fund European expansion.",
                "url": news_url,
                "date": None,
            }
        ],
        "likely_pain_points": [
            "Scaling sales and support into new European markets",
            "Integrating acquired customers' legacy ERP data",
        ],
        "talking_points": [
            "Fresh Series C funding means budget for growth tooling",
            "European expansion needs localized onboarding",
        ],
        "open_questions": ["Who owns the European go-to-market budget?"],
        "sources": urls,
    }


def _task_plan(messages: list[BaseMessage]) -> dict[str, Any]:
    text = _last_human_text(messages)
    has_docs = "Attached documents: none" not in text
    steps = [{"title": "Research the company and recent news", "worker": "researcher"}]
    if has_docs:
        steps.append(
            {"title": "Pull requirements and pricing from your files", "worker": "doc_analyst"}
        )
    writes = re.search(r"pitch|proposal|prepare|brief", text, re.I)
    if writes and "Gmail connected: yes" in text:
        steps.append({"title": "Check your inbox for open threads", "worker": "inbox_analyst"})
    if writes:
        steps += [
            {"title": "Draft the proposal", "worker": "writer"},
            {"title": "Review against the rubric", "worker": "critic"},
        ]
    task = text.split("Attached documents:")[0]
    if writes and re.search(r"e-?mail|send|follow[- ]?up|reach out", task, re.I):
        steps.append({"title": "Draft the follow-up email for your approval", "worker": "emailer"})
    return {"company": guess_company(text), "steps": steps}


_ADDR = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"


def _inbox_findings(messages: list[BaseMessage]) -> dict[str, Any]:
    text = _last_human_text(messages)
    company = guess_company(text)
    contacts = {}
    for name, addr in re.findall(rf"From: ([^<\n]+?) <({_ADDR})>", text):
        contacts.setdefault(addr.lower(), name.strip())
    people = [
        {"name": n, "email": e, "role": "Operations lead" if "priya" in e else None}
        for e, n in contacts.items()
    ]
    first = people[0]["name"] if people else None
    if "SAP" not in text:  # not the canned inbox: pull requests out of the messages
        asks = []
        for sender, subject, body in re.findall(
            r"From: ([^<\n]+?) <[^\n]+\n(?:To: [^\n]*\n)?(?:Date: [^\n]*\n)?()([^\n]+)", text
        ):
            asks += [
                {"task": s, "owner": sender, "due": None, "thread_subject": subject or None}
                for s in _sentences(body)
                if re.search(r"\b(please|could you|can you|need)\b", s, re.I)
            ]
        return {
            "summary": f"{len(asks)} open request(s) from {company}.",
            "action_items": asks,
            "contacts": people,
        }
    return {
        "summary": f"{company} is evaluating a pilot. They are waiting on a pilot scope, "
        "SAP integration details, pricing for three plants and a security questionnaire.",
        "action_items": [
            {
                "task": "Send a pilot scope with success metrics",
                "owner": first,
                "due": "Friday",
                "thread_subject": f"Re: Pilot scope for {company}",
            },
            {
                "task": "Confirm SAP integration",
                "owner": first,
                "due": "Friday",
                "thread_subject": f"Re: Pilot scope for {company}",
            },
            {
                "task": "Quote pricing for three plants",
                "owner": first,
                "due": "Friday",
                "thread_subject": f"Re: Pilot scope for {company}",
            },
            {
                "task": "Complete the security questionnaire and share SSO (SAML) details",
                "owner": people[1]["name"] if len(people) > 1 else None,
                "due": None,
                "thread_subject": f"{company} security questionnaire",
            },
        ]
        if people
        else [],
        "contacts": people,
    }


def _email_draft(messages: list[BaseMessage]) -> dict[str, Any]:
    text = _last_human_text(messages)
    company = guess_company(text)
    contacts = re.findall(rf"- ([^<\n]+?) <({_ADDR})>", text)
    first = contacts[0][0].split()[0] if contacts else "there"
    return {
        "to": [contacts[0][1]] if contacts else [],
        "subject": f"Next steps on the {company} pilot",
        "body": (
            f"Hi {first},\n\n"
            "Thanks again for your time. As promised, I've put together a proposal covering the "
            "pilot scope and success metrics, our SAP integration, and pricing for three plants. "
            "We're also completing your security questionnaire this week.\n\n"
            "Could we book 30 minutes on Thursday to walk through it with your operations lead?\n\n"
            "Best regards,\n\n"
        ),
    }


def _doc_questions(messages: list[BaseMessage]) -> dict[str, Any]:
    return {
        "questions": [
            "What are the customer's key requirements?",
            "What budget, pricing or commercial terms are mentioned?",
            "What deadlines or timeline are given?",
        ]
    }


def _doc_answers(messages: list[BaseMessage]) -> dict[str, Any]:
    """Answer each question with the best-matching sentence of its top excerpt, citing it."""
    text = _last_human_text(messages)
    answers = []
    for block in re.split(r"\n\n(?=Q\d+: )", text):
        m = re.match(r"Q\d+: (?P<q>[^\n]+)", block)
        if not m:
            continue
        hit = re.search(r"\[(?P<label>C\d+)\] \([^)]*\) (?P<body>[^\n]+)", block)
        if hit:
            # The sentence sharing most words with the question (the first one on a tie).
            asked = set(re.findall(r"[a-z]{4,}", m.group("q").lower()))
            sentence = max(
                _sentences(hit.group("body")),
                key=lambda s: len(asked & set(re.findall(r"[a-z]{4,}", s.lower()))),
            )
            answers.append(
                {"question": m.group("q"), "answer": sentence, "citations": [hit.group("label")]}
            )
        else:
            answers.append(
                {"question": m.group("q"), "answer": "Not found in the documents.", "citations": []}
            )
    return {"answers": answers}


def _extractive_proposal(company: str, text: str, revising: bool) -> str:
    """A plain proposal that only repeats the evidence it was given."""
    evidence = text.split("## Your previous draft")[0]

    def section(heading: str) -> str:
        m = re.search(
            rf"## {re.escape(heading)}[^\n]*\n(.*?)(?=\n## (?:Findings from the "
            rf"customer|From the seller|What we already)|\Z)",
            evidence,
            re.S,
        )
        lines = (m.group(1) if m else "").splitlines()
        kept = [ln for ln in lines if ln.strip() and not re.match(r"\s*(#|_|\()", ln)]
        return "\n".join(kept) or "Nothing found."

    parts = [
        f"# Proposal for {company}",
        f"## Your situation\n{section('Company research')}",
        f"## Your requirements\n{section('Findings from the customer')}",
        f"## Open requests\n{section('From the seller')}",
        f"## What we already know\n{section('What we already know')}",
    ]
    if revising:
        parts.append(
            "## Next steps\n1. Answer the open requests above this week\n"
            "2. Agree the pilot scope on a 30-minute call\n3. Send the final proposal"
        )
    return "\n\n".join(parts) + "\n"


def _judge(messages: list[BaseMessage]) -> dict[str, Any]:
    """Offline stand-in for the judge: counts how many reference points the output covers by
    word overlap. It exercises the pipeline; it says nothing about writing quality."""
    text = _last_human_text(messages)
    points = re.findall(r"^- (.+)$", text.split("## Source material")[0], re.M)
    points = [p for p in points if p != "(none given)"]
    output = text.split("<output>")[-1].lower()

    def covered(point: str) -> bool:
        words = set(re.findall(r"[a-z0-9]{4,}", point.lower()))
        return bool(words) and sum(w in output for w in words) / len(words) >= 0.5

    hits = sum(covered(p) for p in points)
    share = hits / len(points) if points else 1.0
    coverage = 1 + round(4 * share)
    reason = f"Offline word-overlap judge: {hits} of {len(points)} reference points found."
    scores = {
        "task_completion": 3 + round(share),
        "groundedness": 4,
        "coverage": coverage,
        "usefulness": 4 if "next steps" in output else 3,
    }
    return {
        "scores": [{"criterion": k, "reason": reason, "score": v} for k, v in scores.items()],
        "summary": reason,
    }


def _write(messages: list[BaseMessage]) -> str:
    text = _last_human_text(messages)
    company = guess_company(text)
    revising = "Reviewer feedback" in text
    if _CANNED_SOURCE not in text and "Company research" in text:
        return _extractive_proposal(company, text, revising)
    body = f"""# Proposal for {company}

## Executive summary
We help {company} scale quoting and scheduling as it expands into Europe, cutting quote turnaround
from days to hours.

## Your situation
{company} recently raised a Series C and is growing its European customer base.

## Proposed solution
A phased rollout of our workflow automation platform, integrated with your existing ERP.

## Timeline
Pilot in 6 weeks, full rollout within one quarter.
"""
    if revising:
        body += """
## Next steps
1. 30-minute discovery call with the operations lead (this week)
2. Share pilot scope and success metrics (within 5 business days)
3. Sign pilot agreement (target: end of month)
"""
    return body


def _critique(messages: list[BaseMessage]) -> dict[str, Any]:
    text = _last_human_text(messages)
    good = "## Next steps" in text
    level = 5 if good else 3
    return {
        "scores": {
            "relevance": 4,
            "evidence": 4 if good else 3,
            "specificity": level,
            "structure": 4,
            "tone": 4,
        },
        "strengths": ["Clear executive summary", "Grounded in recent funding news"],
        "revisions": [] if good else ["Add a concrete Next steps section with owners and dates"],
    }


def _section_json(text: str, heading: str) -> Any:
    m = re.search(rf"### {re.escape(heading)}[^\n]*\n(.+)", text)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def _memory_facts(messages: list[BaseMessage]) -> dict[str, Any]:
    """Durable facts from the run's evidence (profile, inbox), like a careful model would."""
    text = _last_human_text(messages)
    company = guess_company(text)
    facts: list[dict[str, str]] = []
    if profile := _section_json(text, "Company profile"):
        if profile.get("one_liner"):
            facts.append({"fact": profile["one_liner"], "category": "profile"})
        if profile.get("headquarters"):
            facts.append(
                {
                    "fact": f"{company} is headquartered in {profile['headquarters']}"
                    + (f" and has {profile['size']}." if profile.get("size") else "."),
                    "category": "profile",
                }
            )
        for person in profile.get("key_people", [])[:3]:
            facts.append(
                {"fact": f"{person['name']} is {company}'s {person['role']}.", "category": "people"}
            )
        for item in profile.get("recent_news", [])[:1]:
            facts.append({"fact": f"{company}: {item['title']}.", "category": "news"})
    if inbox := _section_json(text, "Seller's inbox"):
        for c in inbox.get("contacts", [])[:2]:
            role = f" ({c['role']})" if c.get("role") else ""
            facts.append(
                {
                    "fact": f"{c['name']}{role} at {company} is a contact: {c['email']}.",
                    "category": "relationship",
                }
            )
    known = text.split("## Evidence from this run")[0]
    return {"facts": [f for f in facts if f["fact"] not in known]}


def demo_fake_model(model_name: str = "fake-demo") -> FakeChatModel:
    return FakeChatModel(
        model_name=model_name,
        structured={
            "ResearchPlan": _plan,
            "CompanyProfile": _profile,
            "TaskPlan": _task_plan,
            "DocQuestions": _doc_questions,
            "DocAnswers": _doc_answers,
            "Critique": _critique,
            "InboxFindings": _inbox_findings,
            "EmailDraft": _email_draft,
            "ExtractedFacts": _memory_facts,
            "JudgeVerdict": _judge,
        },
        respond=_write,
    )
