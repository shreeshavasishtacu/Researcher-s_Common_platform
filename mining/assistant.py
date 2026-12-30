import os
import re

import requests

from mining.search import connect, get_model, search

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/generate")


def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", " ".join((text or "").split()))
    return [p for p in parts if len(p) > 25]


def windows(sentences, size=2):
    if len(sentences) <= size:
        return [" ".join(sentences)] if sentences else []
    return [" ".join(sentences[i:i + size]) for i in range(len(sentences) - size + 1)]


def retrieve(conn, question, n_papers=6, top_passages=5, method="hybrid"):
    ids = search(conn, question, k=n_papers, method=method, dedup=True)
    if not ids:
        return []
    cur = conn.cursor()
    cur.execute("SELECT id, title, year, abstract FROM papers WHERE id = ANY(%s)", (ids,))
    info = {r[0]: r for r in cur.fetchall()}
    texts, owner = [], []
    for pid in ids:
        if pid not in info:
            continue
        for w in windows(split_sentences(info[pid][3])):
            texts.append(w)
            owner.append(pid)
    if not texts:
        return []
    model = get_model()
    qv = model.encode(question, normalize_embeddings=True)
    emb = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    sims = emb @ qv
    best = {}
    for i, pid in enumerate(owner):
        if pid not in best or sims[i] > sims[best[pid]]:
            best[pid] = i
    order = sorted(best.values(), key=lambda i: -sims[i])[:top_passages]
    out = []
    for n, i in enumerate(order, 1):
        _, title, year, _ = info[owner[i]]
        out.append({"n": n, "paper_id": owner[i], "title": title, "year": year,
                    "text": texts[i], "score": float(sims[i])})
    return out


def extractive_answer(passages, k=3):
    if not passages:
        return "No relevant passages were found in the library."
    bullets = [f"- {p['text']} [{p['n']}]" for p in passages[:k]]
    return "The most relevant passages from the retrieved papers say:\n" + "\n".join(bullets)


def llm_answer(question, passages, model, timeout=240):
    context = "\n\n".join(f"[{p['n']}] {p['title']} ({p['year']}): {p['text']}"
                          for p in passages)
    prompt = ("Answer the question using ONLY the numbered passages below. "
              "Cite the passages you use as [1], [2]. If the passages do not "
              "contain the answer, say so.\n\n"
              f"{context}\n\nQuestion: {question}\nAnswer:")
    r = requests.post(OLLAMA_URL, json={
        "model": model, "prompt": prompt, "stream": False,
        "options": {"temperature": 0.2}}, timeout=timeout)
    r.raise_for_status()
    return r.json()["response"].strip()


def check_citations(answer, n):
    cited = [int(c) for c in re.findall(r"\[(\d+)\]", answer)]
    bad = sum(1 for c in cited if not 1 <= c <= n)
    cleaned = re.sub(r"\[(\d+)\]",
                     lambda m: m.group(0) if 1 <= int(m.group(1)) <= n else "",
                     answer)
    return cleaned, len(cited), bad


def ask(question):
    conn = connect()
    try:
        passages = retrieve(conn, question)
    finally:
        conn.close()
    model = os.environ.get("OLLAMA_MODEL", "").strip()
    out = {"passages": passages, "mode": "extractive", "note": ""}
    if model and passages:
        try:
            raw = llm_answer(question, passages, model)
            answer, cited, bad = check_citations(raw, len(passages))
            out.update(answer=answer, mode=f"language model ({model})",
                       note=(f"{cited} citations, {bad} invalid removed" if cited
                             else "the model cited no passages"))
            return out
        except Exception as exc:
            out["note"] = (f"Language model unavailable ({type(exc).__name__}), "
                           "showing the extractive answer.")
    out["answer"] = extractive_answer(passages)
    return out