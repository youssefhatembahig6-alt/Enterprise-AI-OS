# Enterprise AI OS API inventory

Source commit 6243641. The published OpenAPI matches the FastAPI schema in the unit test. The live Swagger UI also listed 70 operations. Matching counts alone do not establish a matching deployment. Response codes below are documented values.

## Evidence by group

| Group | Strongest evidence in this review |
|---|---|
| health | Direct 200 |
| identity | UI sign-in, identity, logout. Renewal untested |
| reports | UI chat, figures, evidence, PDF, cancel. Replay untested |
| documents | UI list and citation. No writes or downloads |
| actions | Read-only UI inspection. No delivery or mutations |
| chat history | UI list, search and reopen. No deletion |
| model | UI model status |
| voice | Contract only |
| admin | Contract only |
| local-folders | Contract only |

UI evidence describes visible workflows. Only the two health requests were executed independently through Swagger. A row in this inventory is not a passing test.

## All 70 operations across 60 paths

| Group | Method | Route | Operation | Documented HTTP responses |
|---|---|---|---|---|
| actions | DELETE | `/api/v1/actions/briefings/{schedule_id}` | Delete Briefing | 204, 401, 404, 409, 422 |
| actions | GET | `/api/v1/actions/briefings` | List Briefings | 200, 401, 404, 409, 422 |
| actions | GET | `/api/v1/actions/email-drafts/{action_id}/attachment` | Open Attachment | 200, 401, 404, 409, 422 |
| actions | GET | `/api/v1/actions/email-drafts/{action_id}` | Get Draft | 200, 401, 404, 409, 422 |
| actions | GET | `/api/v1/actions/email-drafts` | List Drafts | 200, 401, 404, 409, 422 |
| actions | GET | `/api/v1/actions/recipients` | Recipients | 200, 401, 404, 409, 422 |
| actions | PATCH | `/api/v1/actions/briefings/{schedule_id}` | Update Briefing | 200, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/briefings/{schedule_id}/activate` | Activate Briefing | 200, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/briefings/{schedule_id}/deactivate` | Deactivate Briefing | 200, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/briefings/{schedule_id}/run` | Run Briefing Now | 202, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/briefings` | Create Briefing | 201, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/email-drafts/{action_id}/approve` | Approve Draft | 200, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/email-drafts/{action_id}/cancel` | Cancel Draft | 200, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/email-drafts/{action_id}/send` | Send Draft | 202, 401, 404, 409, 422 |
| actions | POST | `/api/v1/actions/email-drafts` | Create Draft | 201, 401, 404, 409, 422 |
| actions | PUT | `/api/v1/actions/email-drafts/{action_id}` | Edit Draft | 200, 401, 404, 409, 422 |
| admin | GET | `/api/v1/admin/audit` | Audit | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/admin/documents` | List Documents | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/admin/groups` | List Groups | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/admin/roles` | List Roles | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/admin/sources/{source_id}/runs/{run_id}` | Get Sync Run | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/admin/sources/{source_id}` | Get Source | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/admin/sources` | List Sources | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/admin/users` | List Users | 200, 401, 403, 404, 422 |
| admin | GET | `/api/v1/tenant/settings` | Tenant Settings | 200, 401, 403, 404, 422 |
| admin | PATCH | `/api/v1/admin/sources/{source_id}` | Update Source | 200, 401, 403, 404, 422 |
| admin | PATCH | `/api/v1/admin/users/{user_id}` | Update User | 200, 401, 403, 404, 422 |
| admin | POST | `/api/v1/admin/sources/{source_id}/sync` | Sync Source | 202, 401, 403, 404, 422 |
| admin | POST | `/api/v1/admin/sources` | Create Source | 201, 401, 403, 404, 422 |
| admin | PUT | `/api/v1/admin/groups/{group_key}/links` | Set Group Links | 200, 401, 403, 404, 422 |
| admin | PUT | `/api/v1/admin/roles/{role_key}` | Upsert Role | 200, 401, 403, 404, 422 |
| admin | PUT | `/api/v1/admin/tenant/settings` | Update Tenant Settings | 200, 401, 403, 404, 422 |
| admin | PUT | `/api/v1/admin/users/{user_id}/external-accounts` | Set External Accounts | 200, 401, 403, 404, 422 |
| admin | PUT | `/api/v1/admin/users/{user_id}/groups` | Set User Groups | 200, 401, 403, 404, 422 |
| admin | PUT | `/api/v1/admin/users/{user_id}/roles` | Set User Roles | 200, 401, 403, 404, 422 |
| chat history | DELETE | `/api/v1/conversations/{conversation_id}` | Delete Conversation | 204, 401, 404, 422 |
| chat history | GET | `/api/v1/conversations/{conversation_id}` | Get Conversation | 200, 401, 404, 422 |
| chat history | GET | `/api/v1/conversations` | List Conversations | 200, 401, 404 |
| chat history | POST | `/api/v1/conversations/search` | Search Conversations | 200, 401, 404, 422 |
| documents | DELETE | `/api/v1/documents/{document_id}` | Delete Document | 204, 401, 403, 404, 409, 422 |
| documents | GET | `/api/v1/documents/{document_id}/jobs/{job_id}` | Ingestion Job | 200, 401, 403, 404, 409, 422 |
| documents | GET | `/api/v1/documents/{document_id}` | Get Document | 200, 401, 403, 404, 409, 422 |
| documents | GET | `/api/v1/documents` | List Documents | 200, 401, 403, 404, 409, 422 |
| documents | GET | `/api/v1/runs/{run_id}/citations/{citation_id}/file` | Open Citation File | 200, 401, 403, 404, 409, 422, 503 |
| documents | GET | `/api/v1/runs/{run_id}/citations/{citation_id}` | Open Citation | 200, 401, 403, 404, 409, 422 |
| documents | POST | `/api/v1/documents/{document_id}/reindex` | Reindex | 202, 401, 403, 404, 409, 422 |
| documents | POST | `/api/v1/documents/{document_id}/versions` | New Version | 202, 401, 403, 404, 409, 422 |
| documents | POST | `/api/v1/documents` | Upload | 202, 401, 403, 404, 409, 422 |
| documents | PUT | `/api/v1/documents/{document_id}/permissions` | Set Permissions | 204, 401, 403, 404, 409, 422 |
| health | GET | `/health` | Liveness | 200 |
| health | GET | `/ready` | Readiness | 200, 503 |
| identity | GET | `/api/v1/me` | Me | 200, 401 |
| identity | POST | `/api/v1/auth/login` | Login | 200, 401, 422, 429, 503 |
| identity | POST | `/api/v1/auth/logout` | Logout | 204, 401 |
| identity | POST | `/api/v1/auth/renew` | Renew | 200, 401 |
| local-folders | DELETE | `/api/v1/local-folders/{source_id}` | Delete | 204, 401, 403, 404, 422 |
| local-folders | GET | `/api/v1/local-folders/{source_id}/items` | Items | 200, 401, 403, 404, 422 |
| local-folders | GET | `/api/v1/local-folders` | List Folders | 200, 401, 403, 404, 422 |
| local-folders | POST | `/api/v1/local-folders/{source_id}/events` | Events | 200, 401, 403, 404, 422 |
| local-folders | POST | `/api/v1/local-folders` | Register | 201, 401, 403, 404, 422 |
| local-folders | PUT | `/api/v1/local-folders/{source_id}/sharing` | Set Sharing | 200, 401, 403, 404, 422 |
| model | GET | `/api/v1/model/status` | Model Status | 200, 422 |
| reports | GET | `/api/v1/evidence/{evidence_id}` | Get Evidence | 200, 401, 404, 422 |
| reports | GET | `/api/v1/runs/{run_id}/events` | Run Events | 200, 401, 404, 422, 503 |
| reports | GET | `/api/v1/runs/{run_id}/figure` | Get Run Figure | 200, 401, 404, 422 |
| reports | GET | `/api/v1/runs/{run_id}/report.pdf` | Get Run Pdf | 200, 401, 404, 422 |
| reports | GET | `/api/v1/runs/{run_id}` | Get Run | 200, 401, 404, 422 |
| reports | POST | `/api/v1/chat` | Chat | 200, 401, 404, 422, 503 |
| reports | POST | `/api/v1/runs/{run_id}/cancel` | Cancel Run | 202, 401, 404, 422 |
| voice | POST | `/api/v1/transcriptions` | Transcribe | 200, 422 |
