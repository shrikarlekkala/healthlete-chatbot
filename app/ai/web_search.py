"""
web_search.py - Web search fallback via OpenAI Responses API
==============================================================
"""

import logging
import asyncio
from typing import Dict, List, Optional

from app.core.config import WEB_SEARCH_MODEL, MAX_TOKENS, TEMPERATURE
from app.core.openai_client import get_async_openai_client
from app.ai import prompts

log = logging.getLogger("healthlete.web_search")


async def web_search_stream(profile_name: str, top_chunks_text: str,
                            partial_answer: str, gap: str, question: str,
                            history: List[Dict], extra_instructions: str = "",
                            fit_label: Optional[str] = None):
    """Streams web search completion tokens via OpenAI Responses API (AsyncOpenAI).
    Yields string content deltas directly. `extra_instructions` (e.g. the fixed
    fit format) are appended to the system instructions.
    """
    client = get_async_openai_client()

    instructions = prompts.CORE_ANALYST_INSTRUCTIONS + "\n" + prompts.WEB_SEARCH_INSTRUCTIONS
    if extra_instructions:
        instructions += "\n\n" + extra_instructions

    input_messages = [{"role": t["role"], "content": t["content"]} for t in history or []]
    input_messages.append({"role": "user", "content": prompts.build_web_user_message(
        profile_name, top_chunks_text, partial_answer, gap, question, fit_label)})

    last_error = None
    for tool_type in ("web_search", "web_search_preview"):
        try:
            stream = await client.responses.create(
                model=WEB_SEARCH_MODEL,
                instructions=instructions,
                input=input_messages,
                tools=[{"type": tool_type}],
                max_output_tokens=min(MAX_TOKENS, 800),
                temperature=TEMPERATURE,
                stream=True,
            )
            try:
                async for event in stream:
                    if getattr(event, "type", "") == "response.output_text.delta":
                        delta = getattr(event, "delta", "")
                        if delta:
                            yield delta
            except (GeneratorExit, asyncio.CancelledError):
                return
            return
        except (GeneratorExit, asyncio.CancelledError):
            return
        except Exception as exc:
            last_error = exc
            log.warning("Web search stream tool '%s' failed: %s", tool_type, exc)

    if last_error:
        raise last_error
