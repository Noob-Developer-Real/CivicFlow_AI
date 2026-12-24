"""
memory/cognee_client.py
=========================
Talks to Cognee Cloud's REST API directly - no need to `pip install
cognee` (that's the heavy self-hosted package, 500MB-2GB, and not
needed for the Cloud track). Just `requests`, which you already have.

.env:
    COGNEE_API_KEY=your_key_here
    COGNEE_BASE_URL=https://api.cognee.ai   # or your tenant URL from
                                              # the Cognee Cloud dashboard,
                                              # e.g. https://tenant-xxx.aws.cognee.ai

All endpoints use the /api/v1 prefix. Auth is via the X-Api-Key header
(NOT Bearer token - that's only for self-hosted instances with auth
enabled).
"""

import os
import requests

COGNEE_API_KEY = os.environ.get("COGNEE_API_KEY")
COGNEE_BASE_URL = os.environ.get("COGNEE_BASE_URL", "https://api.aws.cognee.ai").rstrip("/")

HEADERS = {
    "Content-Type": "application/json",
    "X-Api-Key": COGNEE_API_KEY,
}

DATASET_COMPLAINTS = "civic_complaints"  # single dataset for the MVP -
# keep everything in one dataset so cross-location/cross-department
# pattern detection actually works.


def add_memory(narrative_text: str, dataset_name: str = DATASET_COMPLAINTS) -> dict:
    """
    Step 1+2 combined: add the narrative, then trigger cognify so
    Cognee extracts entities/relationships into the graph.
    """
    add_resp = requests.post(
        f"{COGNEE_BASE_URL}/api/v1/add",
        headers=HEADERS,
        json={"datasetName": dataset_name, "textData": [narrative_text]},
        timeout=30,
    )
    add_resp.raise_for_status()

    cognify_resp = requests.post(
        f"{COGNEE_BASE_URL}/api/v1/cognify",
        headers=HEADERS,
        json={"datasets": [dataset_name]},
        timeout=60,
    )
    cognify_resp.raise_for_status()
    return cognify_resp.json()


def ask_cognee(question: str, dataset_name: str = DATASET_COMPLAINTS) -> str:
    """
    Graph-traversal reasoning query - NOT flat vector search.
    Use for the /ask/ endpoint and for recurrence checks.
    """
    resp = requests.post(
        f"{COGNEE_BASE_URL}/api/v1/search",
        headers=HEADERS,
        json={
            "searchType": "GRAPH_COMPLETION",
            "datasets": [dataset_name],
            "query": question,
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()

    # Response shape can vary slightly by version - handle the common cases
    if isinstance(data, list) and data:
        return data[0] if isinstance(data[0], str) else str(data[0])
    if isinstance(data, dict):
        return data.get("result") or data.get("answer") or str(data)
    return str(data)


def delete_dataset_data(dataset_name: str = DATASET_COMPLAINTS) -> dict:
    """
    Use for confirmed spam/duplicate cleanup. Prefer NOT calling this for
    normal status changes (add a new narrative instead - e.g. "this was
    later resolved" - so the history stays in the graph).
    """
    resp = requests.delete(
        f"{COGNEE_BASE_URL}/api/v1/datasets/{dataset_name}/data",
        headers=HEADERS,
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def health_check() -> bool:
    """Quick sanity check - run this once before your demo."""
    try:
        resp = requests.get(f"{COGNEE_BASE_URL}/health", headers=HEADERS, timeout=10)
        print(resp)
        return resp.status_code == 200
    except requests.RequestException:
        return False