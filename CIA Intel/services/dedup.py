"""
CIA Intel — Cosine similarity dedup using sentence-transformers.

Compares article headlines to detect near-duplicates and cluster related articles.
Uses all-MiniLM-L6-v2 (small, fast, free).
"""
import gc
import threading
import time

import numpy as np
from typing import Optional

_model = None
_model_name = "all-MiniLM-L6-v2"
_model_last_used: float = 0.0
_MODEL_UNLOAD_SECONDS = 300  # 5 minutes
_unload_timer: threading.Timer | None = None


def _schedule_model_unload():
    """Schedule model unload 5 minutes after last use."""
    global _unload_timer
    if _unload_timer is not None:
        _unload_timer.cancel()
    _unload_timer = threading.Timer(_MODEL_UNLOAD_SECONDS, _try_unload_model)
    _unload_timer.daemon = True
    _unload_timer.start()


def _try_unload_model():
    """Unload the model if it hasn't been used recently."""
    global _model, _unload_timer
    if _model is None:
        return
    if (time.time() - _model_last_used) >= _MODEL_UNLOAD_SECONDS:
        _model = None
        gc.collect()
    _unload_timer = None


def _get_model():
    global _model, _model_last_used
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(_model_name)
    _model_last_used = time.time()
    _schedule_model_unload()
    return _model


def embed_texts(texts: list[str]) -> np.ndarray:
    """Embed a list of texts, returns (N, dim) numpy array."""
    model = _get_model()
    return model.encode(texts, normalize_embeddings=True, show_progress_bar=False)


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity between two normalized vectors."""
    return float(np.dot(a, b))


def cosine_similarity_matrix(embeddings: np.ndarray) -> np.ndarray:
    """NxN cosine similarity matrix for normalized embeddings."""
    return embeddings @ embeddings.T


def find_duplicates(
    headlines: list[str],
    ids: list[str],
    threshold: float = 0.9,
) -> list[tuple[str, str, float]]:
    """
    Find duplicate pairs among articles.

    Args:
        headlines: list of headline strings
        ids: corresponding article IDs
        threshold: cosine similarity threshold (above = duplicate)

    Returns:
        list of (id_a, id_b, similarity) tuples for duplicates
    """
    if len(headlines) < 2:
        return []

    embeddings = embed_texts(headlines)
    sim_matrix = cosine_similarity_matrix(embeddings)

    duplicates = []
    n = len(headlines)
    for i in range(n):
        for j in range(i + 1, n):
            sim = float(sim_matrix[i, j])
            if sim >= threshold:
                duplicates.append((ids[i], ids[j], sim))

    return duplicates


def find_clusters(
    headlines: list[str],
    ids: list[str],
    threshold: float = 0.7,
) -> list[list[str]]:
    """
    Cluster articles by headline similarity using greedy single-linkage.

    Args:
        headlines: list of headline strings
        ids: corresponding article IDs
        threshold: similarity threshold for clustering

    Returns:
        list of clusters (each cluster is a list of article IDs)
    """
    if len(headlines) < 2:
        return [[i] for i in ids]

    embeddings = embed_texts(headlines)
    sim_matrix = cosine_similarity_matrix(embeddings)

    n = len(headlines)
    assigned = [False] * n
    clusters = []

    for i in range(n):
        if assigned[i]:
            continue
        cluster = [ids[i]]
        assigned[i] = True
        for j in range(i + 1, n):
            if assigned[j]:
                continue
            if float(sim_matrix[i, j]) >= threshold:
                cluster.append(ids[j])
                assigned[j] = True
        clusters.append(cluster)

    return clusters
