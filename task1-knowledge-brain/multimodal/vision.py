import base64
import hashlib
import json
from datetime import datetime, timezone
import anthropic
import httpx
from app.config import ANTHROPIC_API_KEY, CLAUDE_FAST_MODEL
from ingestion.db import get_conn

_client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)


async def describe_screenshot(
    client: httpx.AsyncClient,
    image_url: str,
    article_title: str,
    context_heading: str,
) -> tuple[str, bool]:
    '''Download screenshot and extract UI controls/settings via Claude Vision.'''
    cache_key = hashlib.sha256(f"vision::{CLAUDE_FAST_MODEL}::{image_url}".encode()).hexdigest()
    with get_conn() as conn:
        row = conn.execute("SELECT response_text FROM llm_cache WHERE cache_key = ?", (cache_key,)).fetchone()
        if row:
            data = json.loads(row["response_text"])
            return data["caption"], bool(data["is_uncertain"])

    try:
        resp = await client.get(image_url, timeout=15.0, follow_redirects=True)
        if resp.status_code != 200 or len(resp.content) < 4096:
            return "", False  # Skip tiny icons/badges (<4KB)

        content_type = resp.headers.get("content-type", "image/png").split(";")[0].strip()
        if content_type not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
            return "", False

        b64_data = base64.standard_b64encode(resp.content).decode("utf-8")
        prompt = (
            f"Article: '{article_title}' | Section: '{context_heading}'.\n"
            "Describe what this software screenshot shows in 2-3 concise sentences: "
            "list exact menu paths, button labels, toggle states, or setting names visible. "
            "If the image is purely decorative or too blurry to read labels, start with 'UNCERTAIN:'."
        )

        msg = await _client.messages.create(
            model=CLAUDE_FAST_MODEL,
            max_tokens=800,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": content_type, "data": b64_data},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        )
        caption = "\n".join(b.text for b in msg.content if getattr(b, "type", None) == "text").strip()
        is_uncertain = caption.upper().startswith("UNCERTAIN:")
        now = datetime.now(timezone.utc).isoformat()
        with get_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache VALUES (?, ?, ?, ?, ?, ?)",
                (
                    cache_key,
                    CLAUDE_FAST_MODEL,
                    json.dumps({"caption": caption, "is_uncertain": is_uncertain}),
                    msg.usage.input_tokens,
                    msg.usage.output_tokens,
                    now,
                ),
            )
        return caption, is_uncertain
    except Exception:
        return "", False
