from typing import Dict, Optional

from .instructions import FIT_FORMAT_INSTRUCTIONS

CONTEXT_HEADER = "--- HEALTHLETE IQ PROFILE DATA ---"
CONTEXT_FOOTER = "--- END OF PROFILE DATA ---"

WEAK_RETRIEVAL_NOTE = (
    "Note: the retrieved data does not closely match this question. Judge "
    "carefully whether the data still supports an answer, whether a public "
    "lookup is needed, or whether the question is out of scope."
)


def fit_format_reminder(fit_label: Optional[str]) -> str:
    """Last-line reminder in the user message; models follow it more reliably
    than a rule at the end of long system instructions."""
    if not fit_label:
        return ""
    return (f"Format: if this is a fit, risk, safety, compliance, recommendation, "
            f"campaign-use or summary question, answer in the FIXED FORMAT FOR FIT "
            f"QUESTIONS: after any decision line, the answer itself starts with "
            f"the line \"Fit: {fit_label}\". "
            f"Otherwise answer briefly as usual.")


def build_profile_user_message(profile_name: str, context: str,
                               question: str, weak_retrieval: bool,
                               fit_label: Optional[str] = None) -> str:
    """Assembles the stage-1 user message: athlete, data, retrieval note, question."""
    parts = [
        f"Selected athlete: {profile_name or 'Unknown'}",
        "",
        CONTEXT_HEADER,
        context,
        CONTEXT_FOOTER,
    ]
    if weak_retrieval:
        parts.append(WEAK_RETRIEVAL_NOTE)
    parts += ["", f"User question:\n{question}",
              "", "Answer using the profile answer rules. Begin with the decision line."]
    reminder = fit_format_reminder(fit_label)
    if reminder:
        parts.append(reminder)
    return "\n".join(parts)


def build_web_user_message(profile_name: str, top_chunks_text: str,
                           partial_answer: str, gap_description: str,
                           question: str, fit_label: Optional[str] = None) -> str:
    """Assembles the web-search-stage user message."""
    parts = [f"Selected athlete: {profile_name or 'Unknown'}", ""]
    if top_chunks_text:
        parts += ["Verified HealthLete IQ profile data (ground truth, never contradict it):",
                   CONTEXT_HEADER, top_chunks_text, CONTEXT_FOOTER, ""]
    if partial_answer:
        parts += ["Draft analysis already produced from that data (absorb what is useful,",
                   "do not repeat it verbatim or contradict it):", partial_answer, ""]
    if gap_description:
        parts += [f"What needs to be looked up publicly: {gap_description}", ""]
    parts += ["User question:", question, "",
              "Search for current public information that bears on this question, then "
              "write one complete analyst answer combining the verified profile data with "
              "what you find. No URLs or links in the answer."]
    reminder = fit_format_reminder(fit_label)
    if reminder:
        parts.append(reminder)
    return "\n".join(parts)


def _one_line(value) -> str:
    """Keeps a client-supplied value on one short line."""
    return " ".join(str(value).split())[:120]


def build_fit_instructions(fit_assessment: Optional[Dict]) -> str:
    """Fixed-format block for fit questions; empty when no fit label was sent."""
    if not fit_assessment or not fit_assessment.get("label"):
        return ""
    label = _one_line(fit_assessment["label"])
    lines = [f"- Fit label: {label}"]
    if fit_assessment.get("match_score") is not None:
        lines.append(f"- Match Score: {round(float(fit_assessment['match_score']))}")
    if fit_assessment.get("reputation_risk"):
        lines.append(f"- Reputation risk: {_one_line(fit_assessment['reputation_risk'])}")
    if fit_assessment.get("pharma_compliance"):
        lines.append(f"- Pharma compliance: {_one_line(fit_assessment['pharma_compliance'])}")
    reasons = [_one_line(r) for r in fit_assessment.get("reasons") or [] if str(r).strip()]
    if reasons:
        lines.append(f"- Based on: {'; '.join(reasons[:6])}")
    return FIT_FORMAT_INSTRUCTIONS.format(assessment="\n".join(lines), label=label)
