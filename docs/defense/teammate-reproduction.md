# Teammate reproduction of the clean-checkout setup (M8 exit criterion)

**Status: OPEN.** The M8 roadmap exit criterion says *"another team member reproduces setup and results"*. This item stays open until a teammate, on **their own machine**, follows this page and returns the filled-in record below. The owner's runs (including the 29 November validation of the merged commit) do not count for it.

Everything here uses the **labelled fake model** (`MODEL_MODE=fake`), synthetic NileTech fixtures, and Mailpit on loopback. No GPU, model endpoint, paid API key, Google Drive or GitHub token is needed, and no email leaves the machine. These are setup and plumbing results, never model results.

## What to test

| Item | Value |
| --- | --- |
| Repository | `https://github.com/youssefhatembahig6-alt/Enterprise-AI-OS.git` |
| Commit | `5d7db3781f4f255cf0d36046cc52e9eca1bc6db5` (`main` after PR #23), unless the owner names a later one |
| Guide | [setup-clean-checkout.md](setup-clean-checkout.md), **Path A** |
| Expected time | about 10 minutes with a good network for the first build; much longer on a slow one (see the guide's timings) |

## Before you start

- Docker Engine with Compose v2, Python **3.11+**, git. Node is not needed.
- About 3 GB free RAM and 2 GB disk; ports 13000, 18000 and 18025 free.
- `docker compose ls` must **not** list `eaios-m7acc` (Path A always uses that project name). If it does, stop and tell the owner.
- Debian/Ubuntu without an active `docker` group login: prefix each command with `sg docker -c "…"`.

## Commands (copy them in this order and keep the terminal output)

```bash
git clone https://github.com/youssefhatembahig6-alt/Enterprise-AI-OS.git
cd Enterprise-AI-OS
git checkout --detach 5d7db3781f4f255cf0d36046cc52e9eca1bc6db5
git rev-parse HEAD && git status --porcelain     # the full commit, then nothing
python3 scripts/m7_acceptance.py init-env
python3 scripts/m7_acceptance.py check-project  # must say project eaios-m7acc
python3 scripts/m7_acceptance.py up
python3 scripts/m7_acceptance.py seed
python3 scripts/m7_acceptance.py seed-legal     # ends: all 3 legal fixtures ready and searchable
python3 scripts/smoke_stack.py --api http://localhost:18000 --web http://localhost:13000 --origin http://localhost:13000 --credentials var/m7-acceptance/dev-credentials.json
python3 scripts/m2_demo_capture.py --api http://localhost:18000 --credentials var/m7-acceptance/dev-credentials.json
python3 scripts/m6_demo.py --api http://localhost:18000 --mailpit http://localhost:18025 --credentials var/m7-acceptance/dev-credentials.json
```

Expected results (owner's reference run of the same commands on a disposable stack, 29 November 2026, fake model):

| Step | Expected |
| --- | --- |
| `smoke_stack.py` | `smoke: all checks passed` (13 PASS lines) |
| `m2_demo_capture.py` | `order_count: 291`, `net_sales: USD 80,934,385.00`, `verification: figures_verified_narrative_dev_checked` |
| `m6_demo.py` | ends `delivered: exactly one Mailpit message … to ['finance.reader@niletech.example']` |
| Browser | http://localhost:13000 shows the sign-in page; after sign-in the chat header reads **Real model offline** (expected: the normal UI is real-model only and this stack runs the fake double) |

Never paste passwords, `.env` contents or tokens into the record or a chat. The credentials file is `var/m7-acceptance/dev-credentials.json` (mode 0600).

Tear down afterwards: `python3 scripts/m7_acceptance.py destroy`.

## Record to return (copy, fill in, send to the owner)

```text
Name:
Date and time (UTC):
Commit (git rev-parse HEAD):
git status --porcelain empty before init-env? (yes/no):
OS and version:
CPU / RAM:
Docker Engine version (docker version --format '{{.Server.Version}}'):
Docker Compose version (docker compose version --short):
Python version (python3 --version):
Network for the first build (home/campus/mobile; rough speed if known):

Command results (exit code and last line of each):
  init-env:
  check-project:
  up:              (time taken:)
  seed:
  seed-legal:
  smoke_stack.py:
  m2_demo_capture.py:
  m6_demo.py:
Browser: sign-in page at :13000 shown? Header after sign-in:

Deviations (any command you changed, extra steps, errors and how you recovered):

Evidence files kept (paths on your machine):
  var/m7-acceptance/m2-demo-<stamp>.json
  var/m7-acceptance/m6-demo-<stamp>.json
  terminal log:
```

## Closing this item

The owner adds the returned record to this page (redacting nothing but personal details the teammate asks to keep out), sets **Status** to done with the commit and date, and ticks the matching line in [rehearsal.md](rehearsal.md#rehearsal-checklist). A run that needed a deviation still counts if the deviation is recorded; a deviation that points at a product bug gets its own issue.
