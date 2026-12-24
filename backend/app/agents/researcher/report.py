"""Render a CompanyProfile as markdown (pure function, no LLM)."""

from app.agents.researcher.schemas import CompanyProfile


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items) if items else "_None found._"


def render_markdown(profile: CompanyProfile) -> str:
    lines: list[str] = [f"# {profile.name}", "", f"> {profile.one_liner}", ""]

    facts = [
        ("Website", profile.website),
        ("Industry", profile.industry),
        ("Headquarters", profile.headquarters),
        ("Size", profile.size),
    ]
    known = [(k, v) for k, v in facts if v]
    if known:
        lines += ["| | |", "|---|---|", *[f"| **{k}** | {v} |" for k, v in known], ""]

    lines += ["## Products & services", _bullets(profile.products), ""]
    lines += ["## Target customers", _bullets(profile.target_customers), ""]

    lines += ["## Key people"]
    lines.append(
        "\n".join(f"- **{p.name}** — {p.role}" for p in profile.key_people)
        if profile.key_people
        else "_None found._"
    )
    lines.append("")

    lines += ["## Recent news"]
    if profile.recent_news:
        for n in profile.recent_news:
            title = f"[{n.title}]({n.url})" if n.url else n.title
            date = f" ({n.date})" if n.date else ""
            lines.append(f"- **{title}**{date}: {n.summary}")
    else:
        lines.append("_None found._")
    lines.append("")

    lines += ["## Likely pain points", _bullets(profile.likely_pain_points), ""]
    lines += ["## Talking points for the pitch", _bullets(profile.talking_points), ""]
    lines += ["## Questions to ask", _bullets(profile.open_questions), ""]
    lines += ["## Sources", _bullets([f"<{s}>" for s in profile.sources])]
    return "\n".join(lines).strip() + "\n"
