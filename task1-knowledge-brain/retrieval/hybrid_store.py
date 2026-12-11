import hashlib
import re
import chromadb
from chromadb.utils import embedding_functions
from rank_bm25 import BM25Okapi
from app.config import CHROMA_DIR
from ingestion.db import get_conn

_embed_fn = embedding_functions.SentenceTransformerEmbeddingFunction(model_name="all-MiniLM-L6-v2")
_chroma = chromadb.PersistentClient(path=str(CHROMA_DIR))
_collection = _chroma.get_or_create_collection(name="kb_chunks", embedding_function=_embed_fn)


def chunk_article(parsed: dict, img_records: list[dict], max_chars: int = 1200) -> list[dict]:
    '''Heading-aware chunking that keeps screenshot descriptions linked to parent sections.'''
    sections = re.split(r"\n(?=## )", parsed["body_text"])
    chunks: list[dict] = []
    for idx, sec in enumerate(sections):
        sec = sec.strip()
        if not sec:
            continue
        heading = sec.splitlines()[0].lstrip("# ").strip() if sec.startswith("## ") else parsed["title"]
        matching_imgs = [im for im in img_records if im["context_heading"] == heading]
        img_notes = "\n".join(
            f"[Screenshot ({im['image_url']}): {im['caption']}]" for im in matching_imgs if im["caption"]
        )
        full_text = f"Title: {parsed['title']}\nSection: {heading}\n{sec}"
        if img_notes:
            full_text += f"\n{img_notes}"

        for sub_idx in range(0, len(full_text), max_chars):
            piece = full_text[sub_idx : sub_idx + max_chars + 150]
            chunk_id = hashlib.sha256(f"{parsed['url']}::{idx}::{sub_idx}".encode()).hexdigest()[:24]
            chunks.append(
                {
                    "id": chunk_id,
                    "text": piece,
                    "url": parsed["url"],
                    "title": parsed["title"],
                    "heading": heading,
                    "image_url": matching_imgs[0]["image_url"] if matching_imgs else "",
                }
            )
    return chunks


def delete_article_vectors(url: str) -> None:
    try:
        _collection.delete(where={"url": url})
    except Exception:
        pass


def upsert_article_vectors(workspace_id: str, parsed: dict, img_records: list[dict]) -> None:
    delete_article_vectors(parsed["url"])
    chunks = chunk_article(parsed, img_records)
    if not chunks:
        return
    _collection.upsert(
        ids=[c["id"] for c in chunks],
        documents=[c["text"] for c in chunks],
        metadatas=[
            {
                "workspace_id": workspace_id,
                "url": c["url"],
                "title": c["title"],
                "heading": c["heading"],
                "image_url": c["image_url"],
            }
            for c in chunks
        ],
    )


def upsert_expert_answer(workspace_id: str, escalation_id: int, question: str, answer: str) -> None:
    doc_id = f"expert_{workspace_id}_{escalation_id}"
    _collection.upsert(
        ids=[doc_id],
        documents=[f"Verified Expert Q&A\nQuestion: {question}\nAnswer: {answer}"],
        metadatas=[
            {
                "workspace_id": workspace_id,
                "url": f"escalation://{escalation_id}",
                "title": f"Verified Expert Answer #{escalation_id}",
                "heading": "Human Expert Resolution",
                "image_url": "",
            }
        ],
    )


def hybrid_search(workspace_id: str, query: str, top_k: int = 4) -> list[dict]:
    '''Combine semantic ChromaDB search with BM25 keyword scoring.'''
    if _collection.count() == 0:
        return []

    res = _collection.query(
        query_texts=[query],
        n_results=min(12, _collection.count()),
        where={"workspace_id": workspace_id},
    )
    docs = res.get("documents", [[]])[0]
    metas = res.get("metadatas", [[]])[0]
    dists = res.get("distances", [[]])[0]
    if not docs:
        return []

    tokenized_corpus = [d.lower().split() for d in docs]
    bm25 = BM25Okapi(tokenized_corpus)
    bm25_scores = bm25.get_scores(query.lower().split())
    max_bm25 = max(bm25_scores) if len(bm25_scores) and max(bm25_scores) > 0 else 1.0

    # Verify active status in SQLite so removed articles are never returned
    with get_conn() as conn:
        removed_urls = {
            r["url"] for r in conn.execute("SELECT url FROM articles WHERE status != 'active'").fetchall()
        }

    ranked: list[dict] = []
    for doc, meta, dist, b_score in zip(docs, metas, dists, bm25_scores):
        if meta.get("url") in removed_urls:
            continue
        sem_sim = max(0.0, 1.0 - float(dist) / 2.0)
        kw_sim = float(b_score) / max_bm25
        score = round(0.7 * sem_sim + 0.3 * kw_sim, 4)
        ranked.append(
            {
                "text": doc,
                "url": meta.get("url", ""),
                "title": meta.get("title", ""),
                "heading": meta.get("heading", ""),
                "image_url": meta.get("image_url", ""),
                "relevance": score,
            }
        )

    ranked.sort(key=lambda x: x["relevance"], reverse=True)
    return ranked[:top_k]
