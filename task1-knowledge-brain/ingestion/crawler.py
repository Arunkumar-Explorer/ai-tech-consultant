import asyncio
import hashlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urljoin
import httpx
from bs4 import BeautifulSoup
from app.config import DEFAULT_SITEMAP_URL
from ingestion.db import get_conn
from multimodal.vision import describe_screenshot
from retrieval.hybrid_store import delete_article_vectors, upsert_article_vectors

HEADERS = {"User-Agent": "AITechConsultant-KnowledgeBot/1.0 (polite-indexer)"}


async def fetch_with_retry(client: httpx.AsyncClient, url: str, retries: int = 3) -> str:
    for attempt in range(retries):
        try:
            resp = await client.get(url, headers=HEADERS, timeout=20.0, follow_redirects=True)
            if resp.status_code == 404:
                return ""
            resp.raise_for_status()
            return resp.text
        except Exception:
            if attempt == retries - 1:
                raise
            await asyncio.sleep(1.5 * (2 ** attempt))
    return ""


def parse_sitemap(xml_text: str) -> list[dict[str, str]]:
    root = ET.fromstring(xml_text)
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for url_node in root.findall(".//sm:url", ns):
        loc = url_node.findtext("sm:loc", default="", namespaces=ns).strip()
        lastmod = url_node.findtext("sm:lastmod", default="", namespaces=ns).strip()
        if "/support/solutions/articles/" in loc and loc not in seen:
            seen.add(loc)
            items.append({"url": loc, "lastmod": lastmod})
    return items


def parse_article_html(url: str, html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title_el = soup.find("h1") or soup.find("title")
    title = title_el.get_text(" ", strip=True) if title_el else url.split("/")[-1]

    breadcrumbs = [a.get_text(" ", strip=True) for a in soup.select(".breadcrumb a, .breadcrumbs a")]
    category = breadcrumbs[1] if len(breadcrumbs) > 1 else ""
    folder = breadcrumbs[2] if len(breadcrumbs) > 2 else ""

    main = (
        soup.select_one(".article-body, .solution-article, article, #article-body, .content-body")
        or soup.body
        or soup
    )
    for bad in main.select("nav, footer, header, script, style, .related-articles, .sidebar"):
        bad.decompose()

    blocks: list[str] = []
    images: list[dict[str, str]] = []
    current_heading = title

    for el in main.find_all(["h1", "h2", "h3", "h4", "p", "li", "tr", "img"]):
        if el.name in {"h1", "h2", "h3", "h4"}:
            txt = el.get_text(" ", strip=True)
            if txt:
                current_heading = txt
                blocks.append(f"\n## {txt}")
        elif el.name == "img":
            src = el.get("src") or el.get("data-src") or ""
            if src and not src.startswith("data:"):
                full_img = urljoin(url, src)
                images.append({"image_url": full_img, "context_heading": current_heading})
        else:
            txt = el.get_text(" ", strip=True)
            if txt and len(txt) > 3:
                blocks.append(txt)

    body_text = "\n".join(blocks).strip()
    content_hash = hashlib.sha256(body_text.encode("utf-8")).hexdigest()
    return {
        "url": url,
        "title": title,
        "category": category,
        "folder": folder,
        "body_text": body_text,
        "content_hash": content_hash,
        "images": images[:6],  # Cap screenshots per article for speed & cost safety
    }


async def run_ingestion(
    sitemap_url: str = DEFAULT_SITEMAP_URL,
    workspace_id: str = "brilliant-directories",
    limit: int | None = None,
    enable_vision: bool = True,
) -> dict:
    started_at = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO ingestion_runs (workspace_id, sitemap_url, status, started_at) VALUES (?, ?, 'running', ?)",
            (workspace_id, sitemap_url, started_at),
        )
        run_id = cur.lastrowid

    added = updated = removed = failed = 0
    semaphore = asyncio.Semaphore(2)  # Polite max 2 concurrent requests

    async with httpx.AsyncClient() as client:
        xml_text = await fetch_with_retry(client, sitemap_url)
        entries = parse_sitemap(xml_text)
        live_urls = {e["url"] for e in entries}

        with get_conn() as conn:
            existing_rows = conn.execute(
                "SELECT url, content_hash, lastmod, status FROM articles WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchall()
        existing = {r["url"]: dict(r) for r in existing_rows}

        # Deactivate removed articles so they immediately stop appearing in answers
        if limit is None:
            for old_url, meta in existing.items():
                if old_url not in live_urls and meta["status"] == "active":
                    with get_conn() as conn:
                        conn.execute("UPDATE articles SET status = 'removed' WHERE url = ?", (old_url,))
                    delete_article_vectors(old_url)
                    removed += 1

        target_entries = entries[:limit] if limit else entries

        async def process_entry(entry: dict[str, str]) -> None:
            nonlocal added, updated, failed
            url = entry["url"]
            async with semaphore:
                await asyncio.sleep(0.8)  # Polite delay between requests
                try:
                    html = await fetch_with_retry(client, url)
                    if not html:
                        return
                    parsed = parse_article_html(url, html)
                    prev = existing.get(url)
                    if prev and prev["content_hash"] == parsed["content_hash"] and prev["status"] == "active":
                        return  # Unchanged -> idempotent skip

                    img_records: list[dict] = []
                    if enable_vision:
                        for img in parsed["images"]:
                            caption, is_unc = await describe_screenshot(
                                client, img["image_url"], parsed["title"], img["context_heading"]
                            )
                            if caption:
                                img_records.append(
                                    {
                                        "image_url": img["image_url"],
                                        "context_heading": img["context_heading"],
                                        "caption": caption,
                                        "is_uncertain": int(is_unc),
                                    }
                                )

                    now = datetime.now(timezone.utc).isoformat()
                    with get_conn() as conn:
                        conn.execute(
                            '''
                            INSERT OR REPLACE INTO articles
                            (url, workspace_id, title, category, folder, body_text, content_hash, lastmod, status, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
                            ''',
                            (
                                url,
                                workspace_id,
                                parsed["title"],
                                parsed["category"],
                                parsed["folder"],
                                parsed["body_text"],
                                parsed["content_hash"],
                                entry["lastmod"],
                                now,
                            ),
                        )
                        conn.execute("DELETE FROM article_images WHERE article_url = ?", (url,))
                        for rec in img_records:
                            conn.execute(
                                '''
                                INSERT OR IGNORE INTO article_images
                                (article_url, image_url, context_heading, caption, is_uncertain)
                                VALUES (?, ?, ?, ?, ?)
                                ''',
                                (url, rec["image_url"], rec["context_heading"], rec["caption"], rec["is_unc"]),
                            )

                    upsert_article_vectors(workspace_id, parsed, img_records)
                    if prev:
                        updated += 1
                    else:
                        added += 1
                except Exception:
                    failed += 1

        await asyncio.gather(*(process_entry(e) for e in target_entries))

    finished_at = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute(
            '''
            UPDATE ingestion_runs
            SET added_count=?, updated_count=?, removed_count=?, failed_count=?, status='completed', finished_at=?
            WHERE id=?
            ''',
            (added, updated, removed, failed, finished_at, run_id),
        )
    return {
        "run_id": run_id,
        "workspace_id": workspace_id,
        "added": added,
        "updated": updated,
        "removed": removed,
        "failed": failed,
    }
