<div align="center">

# 🏋️ smartgym-cli

### Your SmartGym account, in the terminal — and in the hands of your AI agent.

**An unofficial CLI for SmartGym's private API, built so AI agents can create
real workouts:** the full exercise catalog, your routines and history, and new
training sheets published straight to your account.

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Exercises](https://img.shields.io/badge/catalog-735%20exercises-orange.svg)](#-the-catalog-problem--and-the-trick-that-solves-it)
[![Unofficial](https://img.shields.io/badge/status-unofficial-lightgrey.svg)](#️-disclaimer)

</div>

---

SmartGym is a great workout tracker with one problem: it is a walled garden.
No public API, no CLI, no MCP server — so your AI assistant can't see your
training, and can't build workouts for you. This tool opens the garden gate:
it speaks to the same private API the iOS app uses
(`api.smartgymapp.com/v1.1`), reverse engineered from the app's traffic and
stored data formats.

## ✨ Features

- 📚 **The complete exercise catalog** — all 735 exercises with their real
  catalog IDs, so an agent only ever prescribes exercises that actually exist
  in the app (see the trick below).
- 📋 **Your routines, readable** — every training sheet with its exercises,
  sets, reps and loads, in the app's own stored format.
- 📈 **Workout history** — completed sessions with duration, calories and
  exercises.
- ✍️ **New workouts, published** — create a routine from a JSON file and it
  appears in your SmartGym account, ready to train.
- 🛡️ **Paranoid about writes** — dry-run by default; the routines you built by
  hand are snapshotted as *protected* on first run and the CLI refuses to
  touch them, forever.
- 🤖 **Agent-friendly** — plain JSON in, plain text out, zero dependencies
  beyond Python 3 and `curl`. Built to be driven by an AI personal trainer.

## 🔓 The catalog problem — and the trick that solves it

The exercise catalog is **not served by the API**. It ships inside the app
bundle (`Exercises.json`), and no endpoint returns it — 35+ endpoint
variations were probed; none exist.

But exercise IDs are dense sequential integers, and **the server resolves
exercises by ID when a routine is created**: create a routine whose exercises
carry candidate IDs with placeholder names, and the stored routine comes back
with the *real* catalog entries — name, category, image codes. So the catalog
rebuilds itself from the API:

```console
$ smartgym discover-catalog
discover-catalog: catalog has 0, known invalid 0, scanning 1000 candidate ids in 1..1000
done: 735 new exercises, 265 new invalid ids, catalog total 735
```

How it works:

1. Probe IDs in chunks of 60 via throwaway routines.
2. A range containing an invalid ID fails the whole create (HTTP 500), so
   ranges are bisected down to single IDs; a single failing ID is recorded in
   `catalog/invalid_ids.json` and never probed again.
3. Every probe routine is read back, harvested and **archived immediately**.
4. Re-running is cheap and incremental — run it every few months to pick up
   new exercises SmartGym adds.

Current known state: **IDs 1–736 are valid (735 exercises — only 666 is
missing 👹)**; everything above is invalid.

## 🚀 Quick start

Requirements: Python 3.10+, `curl`, a SmartGym account.

```console
$ git clone https://github.com/narlei/smartgym-cli.git
$ cd smartgym-cli
$ export SMARTGYM_EMAIL="you@example.com"
$ export SMARTGYM_PASSWORD="your-password"
$ export SMARTGYM_TIMEZONE="America/Sao_Paulo"   # optional, default UTC
$ ./smartgym auth
login SUCCESS — user id 12345, token cached in session.json
$ ./smartgym discover-catalog     # one-time: builds your catalog
$ ./smartgym exercises --search bench
211	Bench Press
210	Bench Press Machine
213	Bench Press with Dumbbell
206	Incline Bench Press with Dumbbell
```

Prefer a file over environment variables? Drop a `credentials.json` next to
the script (it's gitignored — keep it `0600`):

```json
{"email": "you@example.com", "password": "your-password"}
```

## 🧰 Commands

| Command | What it does |
|---|---|
| `smartgym auth` | Force a fresh login |
| `smartgym routines` | All routines: id, state, protected/cli-created tag, exercise count, name |
| `smartgym routine <id>` | Full JSON of one routine — the stored format, and the best template for new ones |
| `smartgym history [--limit N]` | Completed workouts, newest first |
| `smartgym exercises [--search TEXT]` | The exercise catalog (id + English name), merged with your custom exercises |
| `smartgym create-routine <file.json> [--apply]` | Create a routine from a JSON payload |
| `smartgym update-routine <id> <file.json> [--apply]` | Replace a CLI-created routine |
| `smartgym archive <id> [--apply]` | Archive a CLI-created routine |
| `smartgym discover-catalog [--from N] [--to M] [--chunk 60]` | Rebuild/refresh `catalog/Exercises.json` |

### Creating a routine

`create-routine` takes the stored routine format. Learn it from your own
data — `smartgym routine <id>` — and adapt: a routine object with `name`,
`number`, a unique `uniqueHashID`, `dateCreated` and `exercises[]`, where
each exercise carries the catalog `id`, `name`, `category`, image codes and
`sets[]`. Only use exercise IDs that `smartgym exercises` lists.

```console
$ ./smartgym create-routine leg-day.json          # dry-run: shows the payload
$ ./smartgym create-routine leg-day.json --apply  # publishes to your account
```

## 🛡️ Safety model

This CLI exists to be driven by an AI agent, so it assumes the agent (or a
typo) will eventually ask for something destructive — and refuses:

- **Dry-run by default.** Writes only hit the API with `--apply`.
- **Your routines are untouchable.** On first run the CLI snapshots the
  routines that already exist into `protected.json` and from then on *refuses*
  to update or archive them. Only routines the CLI itself created (tracked in
  `created.json`) are writable.
- **`discover-catalog` is the one exception** — it writes by design, and it
  only ever archives the probe routines it just created.

## 🔬 API notes (for the curious)

- **Login:** `POST auth/login/` (multipart `email`/`password`) → `user.token`, `user.id`.
- **Create:** `POST routine/add/` with form fields `routines=<JSON list>` and
  `timezone=<tz>`; the response returns the new routine's `server_id`.
- **Archive:** `POST routine/archive/` with form field `routinesIDs=<id>`.
- **Custom exercises:** `GET exercise/allCustomExercises/`.
- **`GET history/all/<user_id>/` is an incremental sync feed, not a
  snapshot** — it returns only entities changed since a server-side watermark
  that advances on every call (the first call returns everything). The CLI
  merges the feed with a persistent routine-id index
  (`known_routine_ids.json`) and `routine/single/<id>` fetches. Don't treat a
  raw feed response as the full account state; everyone does, once.

## ⚠️ Disclaimer

Unofficial community tool — **not affiliated with, endorsed by, or supported
by SmartGym**. The API is private and can change or break at any time. Use it
on your own account, at your own risk.

## 📄 License

MIT — see [LICENSE](LICENSE).
