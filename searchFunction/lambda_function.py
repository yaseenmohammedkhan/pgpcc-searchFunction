# lambda_function.py — searchFunction (Python 3.9+)
# Handler: lambda_function.lambda_handler

import json
import os
import base64
import urllib.parse
import boto3
import requests
from requests_aws4auth import AWS4Auth

# ---------- OpenSearch setup ----------
REGION = os.environ["REGION"]
SERVICE = "es"
HOST = os.environ["HOST"].rstrip("/")
INDEX = os.environ.get("INDEX_NAME", "pgpcc-docs")   # defaults to pgpcc-docs
SEARCH_URL = f"{HOST}/{INDEX}/_search"

_session = boto3.Session()
_creds = _session.get_credentials()
awsauth = AWS4Auth(
    _creds.access_key, _creds.secret_key, REGION, SERVICE, session_token=_creds.token
)

def _response(status: int, payload: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "isBase64Encoded": False,
        "body": json.dumps(payload),
    }

def _parse_search_term(event: dict) -> str:
    raw_body = event.get("body", "")

    if event.get("isBase64Encoded", False):
        raw_body = base64.b64decode(raw_body).decode("utf-8")
    elif isinstance(raw_body, (bytes, bytearray)):
        raw_body = raw_body.decode("utf-8")

    headers = event.get("headers", {}) or {}
    ctype = headers.get("content-type") or headers.get("Content-Type") or ""

    if "application/json" in ctype:
        try:
            obj = json.loads(raw_body or "{}")
            return (obj.get("searchTerm") or "").strip()
        except Exception:
            return ""
    else:
        form = urllib.parse.parse_qs(raw_body or "")
        return (form.get("searchTerm", [""])[0]).strip()

def _build_query(term: str) -> dict:
    base = {
        "size": 25,
        "_source": ["file_name"],
        "highlight": {
            "fields": {
                "content": {
                    "fragment_size": 180,
                    "number_of_fragments": 1
                }
            }
        }
    }

    if not term or term == "*":
        base["query"] = {"match_all": {}}
        return base

    base["query"] = {
        "multi_match": {
            "query": term,
            "fields": ["content^3", "file_name"],
            "operator": "and"
        }
    }
    return base

def _search_opensearch(query: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    r = requests.get(
        SEARCH_URL, auth=awsauth, headers=headers, data=json.dumps(query), timeout=15
    )
    r.raise_for_status()
    return r.json()

def _shape_results(os_json: dict) -> list:
    hits = (os_json.get("hits", {}) or {}).get("hits", []) or []
    results = []
    for h in hits:
        src = h.get("_source") or {}
        hl = h.get("highlight") or {}
        snippet = ""
        if isinstance(hl.get("content"), list) and hl["content"]:
            snippet = hl["content"][0]
        results.append({
            "id": h.get("_id"),
            "file_name": src.get("file_name"),
            "snippet": snippet
        })
    return results

def lambda_handler(event, context):
    try:
        print("Event snippet:", json.dumps(event)[:1500])
        term = _parse_search_term(event)
        print("Parsed searchTerm:", term)
        query = _build_query(term)
        print("Query:", json.dumps(query))
        os_json = _search_opensearch(query)
        print("OpenSearch response snippet:", json.dumps(os_json)[:1500])
        shaped = _shape_results(os_json)
        return _response(200, {"results": shaped})

    except requests.HTTPError as http_err:
        print("OpenSearch HTTP error:", str(http_err))
        try:
            details = http_err.response.json()
        except Exception:
            details = {"message": http_err.response.text}
        return _response(502, {"status": False, "error": "OpenSearchError", "details": details})

    except Exception as e:
        print("Unhandled exception:", str(e))
        return _response(500, {"status": False, "message": str(e)})
