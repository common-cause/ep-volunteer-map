"""
sweep_worklist.py — gather the inputs for the training-map sweep into one file.

The sweep (docs/SPEC.md "Phase 2"; runbook .claude/skills/training-map-sweep)
is a judgment pass: an agent groups roles and writes public copy. This script
does everything that ISN'T judgment, so the agent works from one reviewed,
public-safe document:

  - the EP Training Map's PUBLIC payload (already allowlisted by
    ep-training-map; no Zoom links, no host emails)
  - column K "Recruitment Link - General" of the coalition plan's
    In-Depth Landscape tab (state recruitment front doors). Columns A and K
    ONLY; the tab also holds state leads and partners, which are never read.
  - the sweep's own current rows in the volunteer-map Sheet (source = sweep),
    plus the KEYS of staff-owned rows, so the agent can reuse keys and keep
    approved copy stable

and precomputes the mechanical part of the link rule: a state's front door is
its column K link, else protectthevote.net if it runs PTV trainings. Only
states with neither need the agent to pick a link.

Usage:
    python scripts/sweep_worklist.py            # -> tmp/sweep/worklist.json
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sync_opportunities import (  # noqa: E402
    NO_PROGRAM_TAB, STATES, as_text, build_no_program, is_http_url, normalize_row, parse_state)

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT = REPO_ROOT / "tmp" / "sweep" / "worklist.json"

TRAINING_PAYLOAD_URL = "https://common-cause.github.io/ep-training-map-public/trainings.json"
COALITION_TAB = "In-Depth Landscape"
PTV_SIGNUP = "https://protectthevote.net/"
PTV_HOST = "app.protectthevote.net"

# Front doors Rob set by hand. They outrank column K, and sweep_apply enforces
# them through front_door like any other link. Remove an entry when the state
# gives a better landing place.
FRONT_DOOR_OVERRIDES = {
    # K34 is an Airtable form, not a landing place. PTV until NY says otherwise
    # (Rob, 2026-09-29).
    "NY": PTV_SIGNUP,
}


def host(url: str) -> str:
    m = re.match(r"^https?://([^/?#:]+)", url or "", re.I)
    return m.group(1).lower() if m else ""


def normalize_link(value) -> str | None:
    """A column K cell as a usable URL. Bare 'protectthevote.net' gets https://."""
    text = as_text(value)
    if not text:
        return None
    if not re.match(r"^[a-z][a-z0-9+.\-]*:", text, re.I):
        text = "https://" + text
    if re.match(r"^https?://[^/?#]+$", text, re.I):
        text += "/"   # 'https://protectthevote.net' and '.../' are one front door
    return text if is_http_url(text) else None


HUB_HOSTS = ("linktr.ee",)


def is_hub(url: str | None) -> bool:
    return bool(url) and host(url) in HUB_HOSTS


def fetch_hub_links(url: str) -> list[dict]:
    """The link list a state published on a Linktree front door.

    Read from the page's embedded __NEXT_DATA__ JSON, which carries the exact
    URLs, rather than scraped from rendered text. Only http(s) links are kept;
    headers (e.g. a hotline banner) have no URL and drop out here. The agent
    decides which of what's left are volunteer roles.
    """
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ep-volunteer-map sweep)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise SystemExit(f"ERROR: {url} has no __NEXT_DATA__; the Linktree page format changed. Stop.")
    props = json.loads(m.group(1))["props"]["pageProps"]
    out = []
    for link in props.get("links") or []:
        u = as_text(link.get("url"))
        if is_http_url(u):
            out.append({"title": as_text(link.get("title")), "url": u})
    return out


URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)


def parse_k_cell(value) -> tuple[str | None, list[dict] | None]:
    """A column K cell as (single link, inline hub links).

    Most cells hold one URL. Some list one link per role instead, as
    'Label: URL' lines (TX, 2026-09-29). Two or more URLs make an inline hub,
    handled exactly like a Linktree: one item per role link. A lone URL with
    a label around it is just that URL.
    """
    text = as_text(value).replace("\xa0", " ")
    single = normalize_link(text.strip())
    if single:
        return single, None
    links = []
    for line in text.splitlines():
        for m in URL_RE.finditer(line):
            url = m.group(0).rstrip(".,;)")
            label = re.sub(r"(?i)[\s:\-–]*(link)?[\s:\-–]*$", "", line[:m.start()]).strip()
            if is_http_url(url):
                links.append({"title": label, "url": url})
    if len(links) >= 2:
        return None, links
    return (links[0]["url"], None) if links else (None, None)


def fetch_training_payload() -> dict:
    with urllib.request.urlopen(TRAINING_PAYLOAD_URL, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def read_sheets(sheet_id: str, tab: str, coalition_id: str
                ) -> tuple[list[dict], dict[str, str], dict[str, list[dict]], list[str]]:
    from ccef_connections import SheetsConnector

    with SheetsConnector() as conn:
        book = conn.get_spreadsheet(sheet_id)
        rows = book.worksheet(tab).get_all_records()
        # A missing tab raises here: without it the sweep can't tell which
        # states must stay blank, so it stops rather than guess.
        no_program = build_no_program(book.worksheet(NO_PROGRAM_TAB).get_all_records())
        ws = conn.get_spreadsheet(coalition_id).worksheet(COALITION_TAB)
        # Two columns, fetched separately so no other column is ever requested.
        col_a = ws.col_values(1)
        col_k = ws.col_values(11)
    header_k = (col_k[0] if col_k else "").strip().lower()
    if not header_k.startswith("recruitment link - general"):
        raise SystemExit(f"ERROR: coalition sheet column K header is {col_k[:1]!r}, "
                         "not 'Recruitment Link - General'. The sheet changed shape; stop.")
    k_links, k_hubs = {}, {}
    for i, name in enumerate(col_a[1:], start=1):
        code = parse_state(as_text(name))
        link, inline = parse_k_cell(col_k[i] if i < len(col_k) else "")
        if code and link:
            k_links[code] = link
        elif code and inline:
            k_hubs[code] = inline
    return rows, k_links, k_hubs, no_program


def build_worklist(payload: dict, sheet_rows: list[dict], k_links: dict[str, str],
                   hubs: dict[str, list[dict]] | None = None,
                   no_program: list[str] = ()) -> dict:
    hubs = hubs or {}
    trainings = payload.get("states") or {}
    sweep_rows, staff_keys, staff_states = [], [], set()
    for i, raw in enumerate(sheet_rows):
        r = normalize_row(raw)
        src, key = as_text(r.get("source")).lower(), as_text(r.get("key"))
        if src == "sweep":
            sweep_rows.append({"row": i + 2, "key": key, "state": as_text(r.get("state")),
                               "title": as_text(r.get("title")),
                               "description": as_text(r.get("description")),
                               "link": as_text(r.get("link")),
                               "enabled": as_text(r.get("enabled"))})
        elif any(as_text(r.get(c)) for c in ("state", "title", "link")):
            if key:
                staff_keys.append(key)   # taken over from the sweep; never recreate
            code = parse_state(as_text(r.get("state")))
            if code:
                staff_states.add(code)

    states = {}
    for code, name in STATES.items():
        items = trainings.get(code) or []
        ptv = any(host(t.get("url", "")) == PTV_HOST for t in items)
        front_door = (FRONT_DOOR_OVERRIDES.get(code) or k_links.get(code)
                      or (PTV_SIGNUP if ptv else None))
        roles = defaultdict(list)
        for t in items:
            roles[as_text(t.get("role")) or "(no role given)"].append({
                "name": t.get("name"),
                "source": "ptv" if host(t.get("url", "")) == PTV_HOST else host(t.get("url", "")),
                "url": t.get("url"),
                "modality": t.get("modality"),
                "on_demand": bool(t.get("on_demand")),
                "next_date": min((s.get("date") for s in t.get("sessions") or [] if s.get("date")), default=None),
                "n_sessions": len(t.get("sessions") or []),
            })
        states[code] = {
            "name": name,
            "ptv_state": ptv,
            "k_link": k_links.get(code),
            "front_door": front_door,
            "front_door_override": code in FRONT_DOOR_OVERRIDES,
            "agent_picks_link": bool(items) and front_door is None and not hubs.get(code),
            # A Linktree front door: the state listed its roles itself. Items
            # come from these links, each linking to its own URL (Rob,
            # 2026-09-25, for FL).
            "hub_links": hubs.get(code),
            # Listed on the Sheet's "No program here" tab: the map draws it
            # blank, and the sweep writes nothing for it (Rob, 2026-09-25).
            "no_program": code in no_program,
            "has_staff_rows": code in staff_states,
            "roles": dict(roles),
        }

    return {
        "_meta": {
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "training_payload_generated_at": (payload.get("_meta") or {}).get("generated_at"),
            "training_counts": (payload.get("_meta") or {}).get("counts"),
            "ptv_signup": PTV_SIGNUP,
            "n_k_links": len(k_links),
        },
        "states": states,
        "current_sweep_rows": sweep_rows,
        "staff_owned_keys": staff_keys,
    }


def main() -> int:
    try:
        from dotenv import load_dotenv
        load_dotenv(REPO_ROOT / ".env")
    except ImportError:
        pass
    sheet_id = os.environ.get("GOOGLE_SHEET_ID")
    coalition_id = os.environ.get("COALITION_PLAN_SHEET_ID")
    tab = os.environ.get("GOOGLE_SHEET_TAB", "Opportunities")
    if not sheet_id or not coalition_id:
        print("ERROR: GOOGLE_SHEET_ID and COALITION_PLAN_SHEET_ID must be set", file=sys.stderr)
        return 2

    payload = fetch_training_payload()
    rows, k_links, k_hubs, no_program = read_sheets(sheet_id, tab, coalition_id)
    hubs = {code: fetch_hub_links(url) for code, url in k_links.items()
            if is_hub(url) and code not in no_program and code not in FRONT_DOOR_OVERRIDES}
    hubs.update({code: links for code, links in k_hubs.items()
                 if code not in no_program and code not in FRONT_DOOR_OVERRIDES})
    wl = build_worklist(payload, rows, k_links, hubs, no_program)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(wl, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    s = wl["states"]
    with_roles = [c for c, v in s.items() if v["roles"]]
    print(f"Wrote {OUT.relative_to(REPO_ROOT)}")
    print(f"  training payload generated_at {wl['_meta']['training_payload_generated_at']}")
    print(f"  states with trainings: {len(with_roles)}  (PTV {sum(s[c]['ptv_state'] for c in with_roles)})")
    print(f"  column K links: {len(k_links)}  ({', '.join(sorted(k_links))})")
    for code, links in sorted(hubs.items()):
        where = "listed in its column K cell" if code in k_hubs else "on its Linktree"
        print(f"  hub {code}: {len(links)} links {where}")
    print(f"  no program here (sweep writes nothing): {', '.join(no_program) or 'none'}")
    print(f"  agent picks link:{', '.join(c for c in with_roles if s[c]['agent_picks_link']) or 'none'}")
    print(f"  current sweep rows: {len(wl['current_sweep_rows'])}; staff-owned keys: {len(wl['staff_owned_keys'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
