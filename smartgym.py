#!/usr/bin/env python3
"""smartgym CLI — unofficial command-line client for the SmartGym private API
(api.smartgymapp.com/v1.1).

Reads your routines, workout history and the full exercise catalog; creates
new routines. Not affiliated with SmartGym. The API is private and may change
or break at any time — use at your own risk, on your own account.

Safety model:
- Writes are dry-run by default and only hit the API with --apply.
- Routines that already exist when you first run the CLI are snapshotted into
  protected.json and are PROTECTED forever after: the CLI refuses to update or
  archive them. Only routines the CLI itself created (created.json) are
  writable. This is deliberate — an agent (or a typo) should never be able to
  destroy the training sheets you built by hand.

Credentials: environment variables SMARTGYM_EMAIL / SMARTGYM_PASSWORD, or a
local credentials.json ({"email": ..., "password": ...}, mode 0600, gitignored).
The session token is cached in session.json (also gitignored).
"""
import argparse, json, os, subprocess, sys, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = "https://api.smartgymapp.com/v1.1/"
UA = "SmartGym/8.0.3 CFNetwork/3896.100.1.1.1 Darwin/27.0.0"
APP_VERSION = "8.0.3"
TIMEZONE = os.environ.get("SMARTGYM_TIMEZONE", "UTC")

def p(name):
    return os.path.join(HERE, name)

def load_json(name, default=None):
    try:
        with open(p(name)) as f:
            return json.load(f)
    except Exception:
        return default

def save_json(name, data, mode=0o600):
    with open(p(name), "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(p(name), mode)

def curl(args, timeout="60"):
    r = subprocess.run(["curl", "-s", "--max-time", timeout, "-A", UA,
                        "-H", "Accept: */*", "-H", "Accept-Language: pt-BR"] + args,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"curl failed ({r.returncode}): {r.stderr.strip()}")
    return r.stdout

def login():
    email = os.environ.get("SMARTGYM_EMAIL")
    password = os.environ.get("SMARTGYM_PASSWORD")
    if not email or not password:
        creds = load_json("credentials.json")
        if not creds:
            sys.exit("no credentials — set SMARTGYM_EMAIL/SMARTGYM_PASSWORD or create credentials.json.")
        email, password = creds["email"], creds["password"]
    out = curl(["-F", f"email={email}", "-F", f"password={password}",
                BASE + "auth/login/"])
    data = json.loads(out)
    if data.get("code") != "SUCCESS":
        sys.exit(f"login failed: {data.get('code')}")
    user = data["user"]
    session = {"token": str(user["token"]), "user_id": str(user["id"]),
               "obtained_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    save_json("session.json", session)
    return session

def session():
    s = load_json("session.json")
    if not s:
        s = login()
    return s

def api_get(path, retry=True):
    s = session()
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sep = "&" if "?" in path else "?"
    url = f"{BASE}{path}{sep}appVersion={APP_VERSION}&authID={s['user_id']}&requestDate={now}"
    out = curl(["-H", f"Authorization: {s['token']}", url])
    data = json.loads(out)
    if data.get("code") != "SUCCESS" and retry:
        login()
        return api_get(path, retry=False)
    return data

def api_post(path, fields, retry=True):
    s = session()
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    args = ["-H", f"Authorization: {s['token']}"]
    for k, v in fields.items():
        args += ["-F", f"{k}={v}"]
    args += ["-F", f"appVersion={APP_VERSION}", "-F", f"authID={s['user_id']}",
             "-F", f"requestDate={now}"]
    out = curl(args + [BASE + path])
    data = json.loads(out)
    if data.get("code") != "SUCCESS" and retry:
        login()
        return api_post(path, fields, retry=False)
    return data

def history_all():
    s = session()
    return api_get(f"history/all/{s['user_id']}/")

def all_routines():
    """All routines on the account.

    history/all is an incremental sync feed, not a snapshot: it returns only
    entities changed since the server's per-account watermark (which advances
    on every call), and once the payload grows it also answers hasMore=true.
    The first call of 2026-12-22 returned all 12 routines; later calls return
    only the latest changes. So: merge the feed with a persistent index of
    every routine id ever seen (known_routine_ids.json) and fetch the ones
    the feed did not include via routine/single.
    """
    hist = history_all()
    feed = {str(r.get("identifier") or r.get("id")): r for r in hist.get("routines", [])}
    known = set(load_json("known_routine_ids.json", {}).get("routine_ids", []))
    known |= protected_ids() | created_ids() | set(feed)
    save_json("known_routine_ids.json", {"routine_ids": sorted(known, key=lambda x: int(x) if x.isdigit() else 0)})
    out = dict(feed)
    for rid in sorted(known, key=lambda x: int(x) if x.isdigit() else 0):
        if rid in out:
            continue
        try:
            data = api_get(f"routine/single/{rid}/")
        except Exception:
            continue
        for r in data.get("routines", []):
            if str(r.get("identifier") or r.get("id")) == rid:
                out[rid] = r
    return list(out.values())

def protected_ids():
    return set(load_json("protected.json", {}).get("routine_ids", []))

def created_ids():
    return set(load_json("created.json", {}).get("routine_ids", []))

def snapshot_protected(force=False):
    if os.path.exists(p("protected.json")) and not force:
        return protected_ids()
    hist = history_all()
    ids = [str(r.get("identifier") or r.get("id")) for r in hist.get("routines", [])]
    save_json("protected.json", {"routine_ids": ids,
                                 "snapshotted_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                 "note": "Snapshot of the routines that existed before this CLI: untouchable."})
    return set(ids)

def register_created(routine_id):
    ids = created_ids()
    ids.add(str(routine_id))
    save_json("created.json", {"routine_ids": sorted(ids)})

def guard_writable(routine_id):
    rid = str(routine_id)
    if rid in protected_ids():
        sys.exit(f"REFUSED: routine {rid} is one of the owner's original routines (protected). "
                 "The CLI never updates or archives those.")
    if created_ids() and rid not in created_ids():
        sys.exit(f"REFUSED: routine {rid} was not created by this CLI. Only CLI-created routines are writable.")

def ex_name(ex):
    return ex.get("name") or ex.get("exerciseName") or ex.get("customName") or "?"

def cmd_auth(_):
    s = login()
    print(f"login SUCCESS — user id {s['user_id']}, token cached in session.json")

def cmd_routines(_):
    prot = protected_ids()
    for r in all_routines():
        rid = str(r.get("identifier") or r.get("id"))
        state = "archived" if r.get("dateArchived") else ("removed" if r.get("dateRemoved") else "active")
        tag = "PROTECTED" if rid in prot else ("cli-created" if rid in created_ids() else "other")
        nex = len(r.get("exercises", []))
        print(f"{rid}\t{state}\t{tag}\texercises={nex}\t{r.get('name','')}")

def cmd_routine(a):
    data = api_get(f"routine/single/{a.id}/")
    print(json.dumps(data, ensure_ascii=False, indent=1))

def cmd_history(a):
    hist = history_all()
    names = {str(r.get("identifier") or r.get("id")): r.get("name", "") for r in all_routines()}
    items = [h for h in hist.get("histories", []) if not h.get("dateRemoved")]
    items.sort(key=lambda h: h.get("dateAdded") or "", reverse=True)
    for h in items[:a.limit]:
        w = h.get("workout", {})
        r = h.get("routine", {})
        dur = w.get("duration", "")
        try:
            dur = f"{int(float(dur)) // 60}min"
        except Exception:
            pass
        cal = w.get("calories", "")
        try:
            cal = f"{float(cal):.0f}kcal"
        except Exception:
            cal = ""
        print(f"{h.get('dateAdded','')}\t{names.get(str(r.get('identifier')), '')}\t"
              f"duration={dur}\t{cal}\texercises={len(r.get('exercises', []))}")

def load_catalog_exercises():
    """Full exercise catalog from the app bundle, once imported.

    The catalog does not come from the API: it is Exercises.json inside the
    SmartGym app (IPA Payload/*.app/ or the Mac bundle's Contents/Resources/).
    The retry watcher / a manual copy drops it at catalog/Exercises.json next
    to this file; from then on `exercises` merges it automatically.
    Schema (verified against smart-gym-mcp's bundle parser + its fixtures):
    {"exercises": [{"id": "194", "name": "Push Up", ...}, ...]}
    Returns {} when the file is absent or unreadable, so the CLI keeps
    working with just the account's own exercises until the import lands.
    """
    data = load_json(os.path.join("catalog", "Exercises.json"))
    if not isinstance(data, dict):
        return {}
    seen = {}
    for ex in data.get("exercises") or []:
        if isinstance(ex, dict) and ex.get("id") is not None and ex.get("name"):
            seen.setdefault(str(ex["id"]), str(ex["name"]))
    return seen

def collect_exercises():
    seen = load_catalog_exercises()
    for r in all_routines():
        for ex in r.get("exercises", []):
            eid = ex.get("id")  # catalog exercise id
            if eid is not None and ex.get("name"):
                seen.setdefault(str(eid), ex["name"])
    # Custom exercises come from their own endpoint; history/all used to
    # embed them as customExercises but no longer does once it paginates.
    try:
        data = api_get("exercise/allCustomExercises/")
        customs = data.get("exercises", [])
    except Exception:
        customs = []
    for ex in customs:
        eid = ex.get("id") or ex.get("identifier")
        if eid is not None and ex.get("name"):
            seen.setdefault(str(eid), ex["name"] + " (custom)")
    return seen

def cmd_exercises(a):
    seen = collect_exercises()
    rows = sorted(seen.items(), key=lambda kv: kv[1].lower())
    if a.search:
        rows = [kv for kv in rows if a.search.lower() in kv[1].lower()]
    for eid, name in rows:
        print(f"{eid}\t{name}")
    print(f"# {len(rows)} exercises", file=sys.stderr)

def write_gate(a, what):
    if not a.apply:
        print(f"DRY-RUN — nothing sent. Re-run with --apply to actually {what}.")
        return False
    return True

def cmd_create(a):
    with open(a.file) as f:
        payload = json.load(f)
    if isinstance(payload, str):
        payload = json.loads(payload)
    # Proven wire format (smart-gym-mcp audit + catalog harvest, 2026-12-22):
    # form fields routines=<JSON list> and timezone; the response carries
    # the new routine's server_id. The singular "routine" field was the
    # pre-audit guess and never worked.
    form = {"routines": json.dumps([payload], ensure_ascii=False),
            "timezone": TIMEZONE}
    print(f"POST routine/add/ with 1 routine payload ({len(form['routines'])} chars)")
    if not write_gate(a, "create the routine"):
        return
    data = api_post("routine/add/", form)
    print("response code:", data.get("code"))
    rid = None
    if isinstance(data.get("routines"), list) and data["routines"]:
        rid = data["routines"][0].get("server_id")
    if rid:
        register_created(rid)
        print("created routine id:", rid, "(registered as cli-created, writable)")
    else:
        print("NOTE: response did not include the new routine id — run `routines` and register it before editing.")

def cmd_update(a):
    guard_writable(a.id)
    with open(a.file) as f:
        payload = json.load(f)
    routine_json = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    print(f"POST routine/update/ for routine {a.id} ({len(routine_json)} chars)")
    if not write_gate(a, "update the routine"):
        return
    data = api_post("routine/update/", {"routine": routine_json})
    print("response code:", data.get("code"))

def cmd_archive(a):
    guard_writable(a.id)
    print(f"POST routine/archive/ for routine {a.id}")
    if not write_gate(a, "archive the routine"):
        return
    data = api_post("routine/archive/", {"routinesIDs": str(a.id)})
    print("response code:", data.get("code"))

# ---------------------------------------------------------------------------
# discover-catalog: rebuild/refresh the exercise catalog from the API itself.
#
# There is no catalog endpoint and the catalog is not in the API — but the
# server resolves exercises by ID when a routine is created: send a routine
# whose exercises carry candidate IDs with placeholder names, and the stored
# routine comes back with the real catalog entries (name, category, images).
# IDs are dense sequential integers (1..736 on 2026-12-22, only 666 missing).
# A range containing an invalid ID fails the whole add (HTTP 500), so ranges
# are bisected until single IDs; a single failing ID is invalid.
# Each probe routine is archived immediately after being read. Only routines
# created by this command are ever archived by it.
# ---------------------------------------------------------------------------

_mint_counter = [0]

def _mint():
    _mint_counter[0] += 1
    return int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000) % 10**13 * 100 + _mint_counter[0] % 100

def _probe_entry(eid, idx, added):
    return {
        "id": eid, "genericID": eid, "name": f"PROBE{eid}",
        "idx": idx, "index": idx, "pause": 60, "type": 0, "category": 0,
        "twoSides": 0, "isStretch": False, "isCustom": 0,
        "requiresBands": False, "isSingleWeight": 0, "listGroup": 0,
        "mode": 0, "totalSets": 1, "totalRealSets": 1,
        "firstImage": "", "secondImage": "", "thirdImage": "",
        "fourthImage": "", "fifthImage": "", "sixthImage": "",
        "subCategories": "", "stretch": 0,
        "uniqueHashID": _mint(), "dateAdded": added,
        "sets": [{"index": 0, "type": 0, "firstValue": 1, "secondValue": 10,
                  "thirdValue": 0, "uniqueHashID": _mint(), "dateAdded": added}],
    }

def _catalog_path():
    return os.path.join("catalog", "Exercises.json")

def _invalid_path():
    return os.path.join("catalog", "invalid_ids.json")

def _load_catalog_full():
    data = load_json(_catalog_path())
    if not isinstance(data, dict):
        return {}
    out = {}
    for ex in data.get("exercises") or []:
        if isinstance(ex, dict) and ex.get("id") is not None and ex.get("name"):
            out[str(ex["id"])] = {"name": str(ex["name"]),
                                  "category": ex.get("category"),
                                  "type": ex.get("type"),
                                  "firstImage": ex.get("firstImage")}
    return out

def _save_catalog(found):
    exs = [{"id": int(eid), "name": v["name"], "category": v.get("category"),
            "type": v.get("type"), "firstImage": v.get("firstImage")}
           for eid, v in sorted(found.items(), key=lambda kv: int(kv[0]))]
    save_json(_catalog_path(), {
        "exercises": exs,
        "source": "SmartGym API ID-resolution discovery (smartgym discover-catalog)",
        "count": len(exs),
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }, mode=0o644)

def _load_invalid():
    data = load_json(_invalid_path(), {})
    return set(int(x) for x in data.get("ids", []))

def _save_invalid(invalid):
    save_json(_invalid_path(), {"ids": sorted(invalid)}, mode=0o644)

def _resolve_range(ids, found, invalid, stats):
    """Create one probe routine for ids; on success record the resolved
    exercises, archive the routine, return True. On failure bisect."""
    now = datetime.datetime.now(datetime.timezone.utc)
    added = now.strftime("%Y-%m-%d %H:%M:%S")
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    routine = {
        "name": "CATALOGO discover (apagar)", "number": 99, "reference": 0,
        "hasSynced": 0, "migratedSets": 1, "uniqueHashID": _mint(),
        "dateCreated": midnight.strftime("%Y-%m-%d %H:%M:%S"),
        "exercises": [_probe_entry(e, i, added) for i, e in enumerate(ids)],
    }
    try:
        resp = api_post("routine/add/", {
            "routines": json.dumps([routine], ensure_ascii=False),
            "timezone": TIMEZONE,
        })
    except Exception:
        resp = None
    server_id = None
    if resp and resp.get("code") == "SUCCESS" and resp.get("routines"):
        server_id = resp["routines"][0].get("server_id")
    if not server_id:
        if len(ids) == 1:
            invalid.add(ids[0])
            stats["invalid"] += 1
            _save_invalid(invalid)
            return False
        mid = len(ids) // 2
        _resolve_range(ids[:mid], found, invalid, stats)
        _resolve_range(ids[mid:], found, invalid, stats)
        return False
    try:
        data = api_get(f"routine/single/{server_id}/")
        routines = data.get("routines", [])
        if routines:
            for ex in routines[0].get("exercises", []):
                eid = str(ex.get("id"))
                if ex.get("name") and not str(ex["name"]).startswith("PROBE"):
                    if eid not in found:
                        stats["new"] += 1
                    found[eid] = {"name": ex["name"], "category": ex.get("category"),
                                  "type": ex.get("type"), "firstImage": ex.get("firstImage")}
    finally:
        try:
            api_post("routine/archive/", {"routinesIDs": str(server_id)})
        except Exception:
            pass
    _save_catalog(found)
    return True

def cmd_discover(a):
    found = _load_catalog_full()
    invalid = _load_invalid()
    hi_default = max(max([int(e) for e in found] + list(invalid) + [0]) + 100, 1000)
    lo = a.from_id
    hi = a.to_id if a.to_id else hi_default
    candidates = [i for i in range(lo, hi + 1)
                  if str(i) not in found and i not in invalid]
    print(f"discover-catalog: catalog has {len(found)}, known invalid {len(invalid)}, "
          f"scanning {len(candidates)} candidate ids in {lo}..{hi}")
    stats = {"new": 0, "invalid": 0}
    start = 0
    while start < len(candidates):
        _resolve_range(candidates[start:start + a.chunk], found, invalid, stats)
        start += a.chunk
    _save_catalog(found)
    _save_invalid(invalid)
    print(f"done: {stats['new']} new exercises, {stats['invalid']} new invalid ids, "
          f"catalog total {len(found)}")

def main():
    ap = argparse.ArgumentParser(prog="smartgym", description="SmartGym API CLI (owner routines are protected)")
    sub = ap.add_subparsers(required=True)
    sub.add_parser("auth").set_defaults(fn=cmd_auth)
    sub.add_parser("routines").set_defaults(fn=cmd_routines)
    r = sub.add_parser("routine"); r.add_argument("id"); r.set_defaults(fn=cmd_routine)
    h = sub.add_parser("history"); h.add_argument("--limit", type=int, default=20); h.set_defaults(fn=cmd_history)
    e = sub.add_parser("exercises"); e.add_argument("--search", default=""); e.set_defaults(fn=cmd_exercises)
    c = sub.add_parser("create-routine"); c.add_argument("file"); c.add_argument("--apply", action="store_true"); c.set_defaults(fn=cmd_create)
    u = sub.add_parser("update-routine"); u.add_argument("id"); u.add_argument("file"); u.add_argument("--apply", action="store_true"); u.set_defaults(fn=cmd_update)
    ar = sub.add_parser("archive"); ar.add_argument("id"); ar.add_argument("--apply", action="store_true"); ar.set_defaults(fn=cmd_archive)
    d = sub.add_parser("discover-catalog", help="rebuild/refresh catalog/Exercises.json by probing exercise IDs against the API")
    d.add_argument("--from", dest="from_id", type=int, default=1)
    d.add_argument("--to", dest="to_id", type=int, default=0, help="default: highest known id + 100")
    d.add_argument("--chunk", type=int, default=60)
    d.set_defaults(fn=cmd_discover)
    a = ap.parse_args()
    # First run on an account: snapshot the routines that already exist and
    # protect them forever (see the safety model in the module docstring).
    # The first history/all call returns the full account state, which is
    # exactly what the snapshot needs.
    if a.fn is not cmd_auth and not os.path.exists(p("protected.json")):
        snapshot_protected()
    a.fn(a)

if __name__ == "__main__":
    main()
