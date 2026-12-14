# Owner decisions before the NileTech merge, 14 December 2026

Checked against the live database and a fresh run of the read-only access probe. Ten readers were probed. All 3,563 hidden-document reads returned 404, and the inactive account was refused. No grant was changed. Nothing here is approved until the owner records it.

## Access as configured

| Department | Docs | Classification | Who can read |
| --- | ---: | --- | --- |
| Sales | 158 | 157 internal, 1 confidential | Sales team. The confidential Q3 report is limited to `sales-team` with confidential clearance, which no account has |
| Finance | 107 | 103 confidential, 4 internal | Finance team. The 78 register-derived records also need the sales dataset grant: finance.reader is allowed and denied.reader is explicitly denied. Two Drive PDFs are granted only to the two connected Google accounts |
| Legal | 62 | confidential | Legal team, by country: 29 Egypt-only records (legal.reader, EG) and 33 UAE-only records (no legal account is in the UAE) |
| HR | 54 | 53 internal, 1 restricted | HR team. *Payroll Register 2026-06* is restricted with **no grant** |
| Executive | 24 | 21 internal, 2 confidential, 1 public | Executive team; the public profile is open to everyone |
| Engineering, Operations, Support | 11, 12, 9 | internal (1 Ops confidential) | Each team |

## Decisions needed

| # | Decision | Evidence | Recommendation |
| --- | --- | --- | --- |
| 1 | Department sign-off of the 437-document corpus (records, translations, grants, effective dates) | Per-department version lists with SHA-256 in `var/premerge/access-review/` (checksums verified) | Approve as configured, or name departments to hold |
| 2 | The 33 UAE-only legal records have no eligible test reader | Every grant is `all-staff`, `department_restricted`, `allowed_countries {AE}` | Create one test account `legal.reader.ae` (legal team, AE, confidential) for positive tests, or accept denial-only coverage |
| 3 | *NileTech Quarterly Sales Report, Q3 2026* | A made-up test file with no reconciling basis; no account can read it ([details](niletech-q3-discrepancy.md)) | Keep the file, mark it as test material or withdraw it from search, and leave access as it is |
| 4 | *Payroll Register 2026-06* (HR, restricted) has no grant, so nobody can read it | No rows in `resource_grants` | Keep it closed (deny by default), or name the readers |
| 5 | *Travel-Policy* and *Expense-Guide* (Drive) are readable only by the two connected Google accounts | Mirrors their Drive sharing | Keep as is |

The merge itself needs only decision 1. Decisions 2 to 5 change no code and can follow the merge.

## Recorded decisions

The owner answered in the working session on 14 December 2026:

1. **Approved.** All 437 documents are approved as configured, covering all eight departments.
2. **Approved.** Create the local test account `legal.reader.ae` (legal team, UAE, confidential) for positive tests of the UAE-only legal records. No existing grant changes.
3. **Keep, label as test.** The Q3 report stays stored and searchable under its current access. Documentation and answers treat the register as the record for Q3.
4. and 5. No answer was requested. The recommendation to keep the current access stands.
