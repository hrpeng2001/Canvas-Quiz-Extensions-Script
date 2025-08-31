#!/usr/bin/env python3
"""
Batch-apply Canvas Classic Quiz extensions (extra time/attempts/unlock/extend_from_*).

Usage examples:
  export CANVAS_BASE_URL="https://yourinstitution.instructure.com"
  export CANVAS_TOKEN="YOUR_LONG_TOKEN"
  python canvas_quiz_extensions.py --course 12345 --quiz 67890 --csv students.csv --id-type login_id --dry-run
  python canvas_quiz_extensions.py --course 12345 --quiz 67890 --csv students.csv --id-type user_id

CSV format (headers detected automatically if --id-type omitted):
  One of: user_id | login_id | sis_user_id
  And any of: extra_time, extra_attempts, manually_unlocked, extend_from_now, extend_from_end_at
  Values left blank are ignored. extend_from_now and extend_from_end_at are mutually exclusive.
  
This script is written (or summarized for online resources) by ChatGPT. The author(s) assume no responsibility for errors or unexpected 
outcomes. Please use with cautious.
"""
import argparse
import csv
import json
import os
import sys
import time
from typing import Dict, List, Tuple
from urllib.parse import urlencode, urljoin

import requests

DEFAULT_CHUNK_SIZE = 50  # how many students per POST
SLEEP_ON_403_SECONDS = 5

def eprint(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)

def get_env_or_fail(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        eprint(f"ERROR: env var {name} is not set.")
        sys.exit(2)
    return v

def parse_args():
    p = argparse.ArgumentParser(description="Batch set Canvas Classic Quiz extensions")
    p.add_argument("--base-url", default=os.environ.get("CANVAS_BASE_URL"),
                   help="Canvas base URL like https://foo.instructure.com (env CANVAS_BASE_URL)")
    p.add_argument("--token", default=os.environ.get("CANVAS_TOKEN"),
                   help="Canvas access token (env CANVAS_TOKEN)")
    p.add_argument("--course", required=True, type=str, help="course_id")
    p.add_argument("--quiz", required=True, type=str, help="quiz_id (Classic Quiz)")
    p.add_argument("--csv", required=True, help="Path to CSV with students & extensions")
    p.add_argument("--id-type", choices=["user_id","login_id","sis_user_id"],
                   help="Which identifier your CSV uses (auto-detect if omitted)")
    p.add_argument("--chunk", type=int, default=DEFAULT_CHUNK_SIZE, help="Batch size per request (default 50)")
    p.add_argument("--dry-run", action="store_true", help="Only resolve users and show payload; don't POST")
    return p.parse_args()

def auth_headers(token: str) -> Dict[str,str]:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

def paged_get(session: requests.Session, url: str, params: Dict[str,str]=None):
    r = session.get(url, params=params)
    while True:
        r.raise_for_status()
        yield r.json()
        # Parse RFC5988 Link header
        link = r.headers.get("Link","")
        next_url = None
        for part in link.split(","):
            if 'rel="next"' in part:
                next_url = part[part.find("<")+1:part.find(">")]
                break
        if not next_url:
            return
        r = session.get(next_url)

def build_user_maps(session: requests.Session, base_url: str, course_id: str) -> Tuple[Dict[str,int], Dict[str,int]]:
    """Return (login_id->user_id, sis_user_id->user_id) maps for students in the course."""
    enroll_url = urljoin(base_url, f"/api/v1/courses/{course_id}/enrollments")
    params = {
        "type[]": "StudentEnrollment",
        "per_page": 100,
        "include[]": "user"
    }
    login_map: Dict[str,int] = {}
    sis_map: Dict[str,int] = {}
    for page in paged_get(session, enroll_url, params=params):
        for enr in page:
            user = enr.get("user") or {}
            uid = user.get("id")
            if uid is None:
                continue
            login = user.get("login_id")
            sis_user_id = user.get("sis_user_id")
            if login:
                login_map[str(login).strip()] = int(uid)
            if sis_user_id:
                sis_map[str(sis_user_id).strip()] = int(uid)
    return login_map, sis_map

def autodetect_id_type(header_row: List[str]) -> str:
    lowered = [h.strip().lower() for h in header_row]
    for candidate in ["user_id","login_id","sis_user_id"]:
        if candidate in lowered:
            return candidate
    raise RuntimeError("CSV must include one of headers: user_id, login_id, sis_user_id")

def load_csv(csv_path: str) -> Tuple[str, List[Dict[str,str]]]:
    rows = []
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        id_type = autodetect_id_type(reader.fieldnames or [])
        for row in reader:
            # Normalize keys to lower
            normalized = { (k or "").strip().lower(): (v or "").strip() for k,v in row.items() }
            rows.append(normalized)
    return id_type, rows

def build_extensions(rows: List[Dict[str,str]], id_type: str, login_map: Dict[str,int], sis_map: Dict[str,int]) -> Tuple[List[Dict], List[str]]:
    payloads = []
    errors = []
    for i, row in enumerate(rows, start=2):  # account for header at row 1
        ident = row.get(id_type)
        if not ident:
            errors.append(f"Row {i}: missing {id_type}")
            continue
        user_id = None
        if id_type == "user_id":
            try:
                user_id = int(ident)
            except ValueError:
                errors.append(f"Row {i}: user_id '{ident}' is not an integer")
                continue
        elif id_type == "login_id":
            user_id = login_map.get(ident)
            if user_id is None:
                errors.append(f"Row {i}: login_id '{ident}' not found in course enrollments")
                continue
        elif id_type == "sis_user_id":
            user_id = sis_map.get(ident)
            if user_id is None:
                errors.append(f"Row {i}: sis_user_id '{ident}' not found in course enrollments")
                continue

        ext = {"user_id": user_id}
        # Optional integers
        for key in ["extra_time","extra_attempts","extend_from_now","extend_from_end_at"]:
            val = row.get(key)
            if val != "" and val is not None:
                try:
                    ext[key] = int(val)
                except ValueError:
                    errors.append(f"Row {i}: {key} '{val}' is not an integer")
        # Optional boolean
        m = row.get("manually_unlocked","").lower()
        if m in ["true","t","yes","y","1"]:
            ext["manually_unlocked"] = True
        elif m in ["false","f","no","n","0",""]:
            # omit if false/empty
            pass
        else:
            if "manually_unlocked" in row and row["manually_unlocked"] != "":
                errors.append(f"Row {i}: manually_unlocked '{row['manually_unlocked']}' not recognized (use true/false)")

        # Sanity: mutually exclusive extend_from_now vs extend_from_end_at
        if "extend_from_now" in ext and "extend_from_end_at" in ext:
            errors.append(f"Row {i}: extend_from_now and extend_from_end_at are mutually exclusive")
            continue

        # At least one extension field should be present
        if len(ext.keys()) == 1:
            errors.append(f"Row {i}: no extension fields provided for user_id {user_id}")
            continue

        payloads.append(ext)
    return payloads, errors

def post_extensions(session: requests.Session, base_url: str, course_id: str, quiz_id: str, chunk: List[Dict]) -> requests.Response:
    url = urljoin(base_url, f"/api/v1/courses/{course_id}/quizzes/{quiz_id}/extensions")
    body = {"quiz_extensions": chunk}
    return session.post(url, data=json.dumps(body))

def main():
    args = parse_args()
    base_url = args.base_url or get_env_or_fail("CANVAS_BASE_URL")
    token = args.token or get_env_or_fail("CANVAS_TOKEN")

    # Basic normalization
    if base_url.endswith("/"):
        base_url = base_url[:-1]

    session = requests.Session()
    session.headers.update(auth_headers(token))

    eprint("Fetching enrollments to resolve user IDs...")
    login_map, sis_map = build_user_maps(session, base_url, args.course)
    eprint(f"Resolved {len(login_map)} login_id(s), {len(sis_map)} sis_user_id(s).")

    id_type, rows = load_csv(args.csv)
    # Allow CLI override
    if args.id_type:
        id_type = args.id_type

    payloads, errs = build_extensions(rows, id_type, login_map, sis_map)
    if errs:
        eprint("Found issues in CSV:")
        for msg in errs:
            eprint("  -", msg)
    if not payloads:
        eprint("No valid rows to process; exiting.")
        sys.exit(1)

    eprint(f"Prepared {len(payloads)} quiz_extensions to send. Chunk size = {args.chunk}.")
    if args.dry_run:
        print(json.dumps({"quiz_extensions": payloads[:min(5,len(payloads))]}, indent=2))
        eprint("Dry-run complete (showing up to 5 rows of payload).")
        sys.exit(0)

    successes = 0
    failures = 0
    results = []  # collect summary rows

    for i in range(0, len(payloads), args.chunk):
        chunk = payloads[i:i+args.chunk]

        # Simple retry loop on 403 rate limit
        attempt = 0
        while True:
            attempt += 1
            resp = post_extensions(session, base_url, args.course, args.quiz, chunk)
            if resp.status_code == 403 and "Rate Limit" in resp.text:
                wait = SLEEP_ON_403_SECONDS * attempt
                eprint(f"[{i+1}-{i+len(chunk)}] 403 Rate Limit; sleeping {wait}s then retrying...")
                time.sleep(wait)
                continue
            if resp.status_code >= 500:
                wait = SLEEP_ON_403_SECONDS * attempt
                eprint(f"[{i+1}-{i+len(chunk)}] {resp.status_code} server error; sleeping {wait}s then retrying...")
                time.sleep(wait)
                continue
            break
        
        eprint(f"[DEBUG] Raw response text: {resp.text[:500]}")
        if not resp.ok:
            failures += len(chunk)
            eprint(f"[{i+1}-{i+len(chunk)}] Request failed: {resp.status_code} {resp.text}")
            for ext in chunk:
                results.append({
                    "user_id": ext.get("user_id"),
                    "ok": False,
                    "error": f"{resp.status_code}",
                    "response": resp.text[:200]
                })
            continue

        data = resp.json()
        returned = data.get("quiz_extensions") or []
        # Index returned by user_id for convenience
        returned_by_uid = {str(qe.get("user_id")): qe for qe in returned}
        for ext in chunk:
            uid = str(ext.get("user_id"))
            qe = returned_by_uid.get(uid)
            if qe:
                successes += 1
                results.append({
                    "user_id": uid,
                    "ok": True,
                    "extra_time": qe.get("extra_time"),
                    "extra_attempts": qe.get("extra_attempts"),
                    "manually_unlocked": qe.get("manually_unlocked"),
                })
            else:
                failures += 1
                results.append({
                    "user_id": uid,
                    "ok": False,
                    "error": "not in response list"
                })

        remain = resp.headers.get("X-Rate-Limit-Remaining")
        cost = resp.headers.get("X-Request-Cost")
        if remain is not None:
            eprint(f"[{i+1}-{i+len(chunk)}] Done. X-Rate-Limit-Remaining={remain}, X-Request-Cost={cost}")

    # Write summary CSV
    out_path = f"extensions_result_quiz_{args.quiz}.csv"
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=sorted({k for r in results for k in r.keys()}))
        writer.writeheader()
        writer.writerows(results)

    print(f"Done. Successes={successes}, Failures={failures}")
    print(f"Summary written to {out_path}")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        eprint("Interrupted.")
        sys.exit(130)
