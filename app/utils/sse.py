"""Server-sent events response used by every streaming endpoint."""

import json
from typing import Any, AsyncIterator, Dict

from fastapi.responses import StreamingResponse


async def _encode(events: AsyncIterator[Dict[str, Any]]) -> AsyncIterator[str]:
    async for event in events:
        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def sse_response(events: AsyncIterator[Dict[str, Any]]) -> StreamingResponse:
    return StreamingResponse(
        _encode(events),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
