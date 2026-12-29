"""
chat.py - Main chat pipeline and answer formatting
==================================================
Migrated from the original chat.py. Relies on extracted logic in
retrieval.py, web_search.py, prompts.py, and embeddings.py.
"""

import logging
import re
from typing import Dict, List, Optional

import anyio

from app.core.config import CHAT_MODEL, MAX_TOKENS, TEMPERATURE, HISTORY_TURNS
from app.core.openai_client import get_async_openai_client
from app.ai import prompts
from app.ai.retrieval import retrieve_chunks_async, threshold_filter, build_context
from app.ai.web_search import web_search_stream
from app.repositories import profile
from app.utils.text import parse_decision, sanitize_answer
from app.utils.format import format_bullets

log = logging.getLogger("healthlete.chat")


# An answer is about 4,000 characters. Clients send the history back, so longer
# messages are cut instead of being paid for in the prompt.
MAX_HISTORY_MESSAGE_CHARS = 8_000


# =====================================================================
# GREETINGS & INTRODUCTIONS
# =====================================================================

GREETING_PATTERNS = [
    r"^(hi|hello|hey|heyy+|howdy|hola|namaste|bonjour|greetings|yo|sup)(\s+(there|all|team|bot|assistant|friend))?[!.? ]*$",
    r"^good\s+(morning|afternoon|evening|day)[!.? ]*$",
    r"^(how\s+are\s+you|how\s+are\s+things|how\s+is\s+it\s+going|what'?s\s+up)[!.? ]*$",
    r"^(who\s+are\s+you|what\s+can\s+you\s+do|what\s+is\s+your\s+job|introduce\s+yourself|help)[!.? ]*$",
    r"^(test|testing|hello\s+test)[!.? ]*$",
]
GREETING_REGEX = re.compile("|".join(GREETING_PATTERNS), re.IGNORECASE)


def is_greeting(query: str) -> bool:
    """Checks whether the query is a greeting or introductory pleasantry."""
    cleaned = (query or "").strip()
    return bool(GREETING_REGEX.match(cleaned))


def build_greeting_reply(profile_name: Optional[str]) -> str:
    """Generates a warm, professional greeting introducing the intelligence assistant."""
    athlete_mention = f" for **{profile_name}**" if profile_name else ""
    return (
        f"Hello! I am your HealthLete IQ Intelligence Assistant{athlete_mention}.\n\n"
        "I can help you evaluate athlete performance, audience demographics, commercial viability, "
        "brand partnerships, and marketing campaign fit.\n\n"
        "How can I assist you with this athlete today?"
    )


# =====================================================================
# HISTORY & ROUTING
# =====================================================================

def trim_history(history: Optional[List[Dict]]) -> List[Dict]:
    """Keeps the most recent N turns of user/assistant messages."""
    if not history:
        return []
    turns = max(1, HISTORY_TURNS)
    cleaned = [
        {"role": t["role"], "content": t["content"].strip()[:MAX_HISTORY_MESSAGE_CHARS]}
        for t in history
        if t.get("role") in ("user", "assistant") and (t.get("content") or "").strip()
    ]
    return cleaned[-(turns * 2):]


def extend_history(history: List[Dict], question: str, answer: str) -> List[Dict]:
    """The trimmed history plus this question and answer, for the client's next turn."""
    turns = max(1, HISTORY_TURNS)
    return [
        *history,
        {"role": "user", "content": question},
        {"role": "assistant", "content": answer},
    ][-(turns * 2):]


# =====================================================================
# STREAMING PIPELINE (SSE) - PURE DIRECT STREAMING (OPTION 1)
# =====================================================================

async def chat_completion_stream(messages: List[Dict], model: str = CHAT_MODEL,
                                 temperature: Optional[float] = None,
                                 max_tokens: Optional[int] = None):
    """Async generator yielding content tokens from a streaming OpenAI response."""
    client = get_async_openai_client()
    kwargs: Dict = {"model": model, "messages": messages, "stream": True}
    if temperature is not None:
        kwargs["temperature"] = temperature
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    response = await client.chat.completions.create(**kwargs)
    async for chunk in response:
        if chunk.choices and chunk.choices[0].delta.content:
            yield chunk.choices[0].delta.content


async def ask_stream(athlete_id: str, user_query: str,
                     chat_history: Optional[List[Dict]] = None,
                     athlete_name: Optional[str] = None,
                     fit_assessment: Optional[Dict] = None,
                     store_id: Optional[str] = None):
    """Pure direct streaming pipeline without artificial buffering.

    store_id is where the data is stored (see scope.storage_key); events only
    carry the public athlete_id.

    Event types:
      {"type": "meta",    "athlete_id": ..., "profile_name": ...}
      {"type": "content", "delta": ...}
      {"type": "done",    "path": ..., "decision": ..., "answer": ..., "chat_history": [...]}
    """
    store_id = store_id or athlete_id
    greeting = is_greeting(user_query)
    # ---- async retrieval ---------------------------------------------
    try:
        # A greeting needs only the athlete's name: no embedding call, no search.
        rows = [] if greeting else await retrieve_chunks_async(store_id, user_query)
        profile_name = athlete_name or (rows[0]["profile_name"] if rows else None)
        if not profile_name:
            profile_name = await anyio.to_thread.run_sync(profile.get_profile_name, store_id)

        kept, weak = threshold_filter(rows)
    except Exception as exc:
        log.error("ask_stream retrieval failed: %s", exc)
        yield {"type": "error", "message": "Could not read this athlete's data. Please try again."}
        return

    yield {"type": "meta", "athlete_id": athlete_id, "profile_name": profile_name}

    history = trim_history(chat_history)

    if greeting:
        greeting_reply = build_greeting_reply(profile_name)
        yield {"type": "content", "delta": greeting_reply}
        yield {
            "type": "done",
            "athlete_id": athlete_id,
            "profile_name": profile_name,
            "path": "greeting",
            "decision": "PROFILE",
            "answer": greeting_reply,
            "chat_history": extend_history(history, user_query, greeting_reply),
        }
        return

    # ---- prepare messages --------------------------------------------
    # Fit label from the athlete page: fit questions then use the fixed format.
    fit_instructions = prompts.build_fit_instructions(fit_assessment)
    fit_label = (fit_assessment or {}).get("label") if fit_instructions else None
    buffer = ""
    decision_found = False
    decision = None
    full_answer_parts: List[str] = []
    needs_web_search = False

    if weak:
        decision = "INSUFFICIENT"
        needs_web_search = True
    else:
        instructions = (prompts.CORE_ANALYST_INSTRUCTIONS + "\n"
                        + prompts.STAGE2_PROFILE_INSTRUCTIONS + "\n"
                        + prompts.OFF_TOPIC_INSTRUCTIONS)
        if fit_instructions:
            instructions += "\n\n" + fit_instructions
        user_message = prompts.build_profile_user_message(
            profile_name, build_context(kept), user_query, weak, fit_label)

        messages = (
            [{"role": "system", "content": instructions}]
            + history
            + [{"role": "user", "content": user_message}]
        )

        try:
            async for token in chat_completion_stream(
                messages=messages,
                temperature=TEMPERATURE,
                max_tokens=MAX_TOKENS,
            ):
                if not decision_found:
                    buffer += token
                    if "\n" in buffer:
                        first_line, rest = buffer.split("\n", 1)
                        decision, _ = parse_decision(first_line)
                        decision = decision or "PROFILE"
                        decision_found = True

                        if decision == "OFF_TOPIC":
                            break

                        if decision == "INSUFFICIENT" or (decision == "PROFILE" and not kept):
                            needs_web_search = True
                            break

                        if rest:
                            full_answer_parts.append(rest)
                            yield {"type": "content", "delta": rest}
                else:
                    full_answer_parts.append(token)
                    yield {"type": "content", "delta": token}

        except Exception as exc:
            log.error("ask_stream LLM streaming failed: %s", exc)
            yield {"type": "error", "message": "The AI could not answer right now. Please try again."}
            return

        if not decision_found:
            decision, body = parse_decision(buffer)
            decision = decision or "PROFILE"
            if decision == "OFF_TOPIC":
                pass
            elif decision == "INSUFFICIENT" or (decision == "PROFILE" and not kept):
                needs_web_search = True
            elif body:
                full_answer_parts.append(body)
                yield {"type": "content", "delta": body}

    # ---- route: off_topic --------------------------------------------
    path = "profile"
    if decision == "OFF_TOPIC":
        full_answer_parts = [prompts.OFF_TOPIC_REPLY]
        yield {"type": "content", "delta": prompts.OFF_TOPIC_REPLY}
        path = "off_topic"

    # ---- route: web search fallback ----------------------------------
    elif needs_web_search:
        path = "web_search"
        partial_body = ""
        if decision == "INSUFFICIENT" and buffer:
            _, partial_body = parse_decision(buffer)

        top_text = build_context(sorted(rows, key=lambda r: r["distance"])[:5])
        web_tokens_received = False

        web_buf = ""
        web_first_line_checked = False
        try:
            async for delta in web_search_stream(
                profile_name=profile_name,
                top_chunks_text=top_text,
                partial_answer=partial_body,
                gap="",
                question=user_query,
                history=history,
                extra_instructions=fit_instructions,
                fit_label=fit_label,
            ):
                web_tokens_received = True
                if not web_first_line_checked:
                    web_buf += delta
                    if "\n" in web_buf:
                        first_line, rest = web_buf.split("\n", 1)
                        if "ANSWER:OFF_TOPIC" in first_line.upper():
                            decision = "OFF_TOPIC"
                            path = "off_topic"
                            web_first_line_checked = True
                            full_answer_parts = [prompts.OFF_TOPIC_REPLY]
                            yield {"type": "content", "delta": prompts.OFF_TOPIC_REPLY}
                            break
                        elif first_line.strip().upper().startswith("ANSWER:"):
                            web_first_line_checked = True
                            if rest:
                                full_answer_parts.append(rest)
                                yield {"type": "content", "delta": rest}
                        else:
                            web_first_line_checked = True
                            full_answer_parts.append(web_buf)
                            yield {"type": "content", "delta": web_buf}
                else:
                    full_answer_parts.append(delta)
                    yield {"type": "content", "delta": delta}

            if not web_first_line_checked and web_buf:
                if "ANSWER:OFF_TOPIC" in web_buf.upper():
                    decision = "OFF_TOPIC"
                    path = "off_topic"
                    full_answer_parts = [prompts.OFF_TOPIC_REPLY]
                    yield {"type": "content", "delta": prompts.OFF_TOPIC_REPLY}
                else:
                    clean_wb = re.sub(r"^\s*ANSWER:[^\n]*\n?", "", web_buf, flags=re.IGNORECASE)
                    full_answer_parts.append(clean_wb)
                    yield {"type": "content", "delta": clean_wb}

        except Exception as exc:
            log.error("Stream web_search failed: %s", exc)

        if not web_tokens_received:
            fallback = (format_bullets(sanitize_answer(partial_body))
                        if partial_body else prompts.WEB_SEARCH_FAILED_REPLY)
            full_answer_parts.append(fallback)
            yield {"type": "content", "delta": fallback}
            if partial_body:
                path = "profile_only"

    # ---- build final answer and updated history ----------------------
    full_answer = "".join(full_answer_parts).strip()
    if not full_answer:
        full_answer = (prompts.NO_PROFILE_DATA_REPLY if not rows
                       else prompts.INSUFFICIENT_DATA_REPLY)

    yield {
        "type": "done",
        "athlete_id": athlete_id,
        "profile_name": profile_name,
        "path": path,
        "decision": decision,
        "answer": full_answer,
        "chat_history": extend_history(history, user_query, full_answer),
    }
