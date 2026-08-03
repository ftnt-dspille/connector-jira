#### The following enhancements have been made to the Jira connector in version 2.1.0:

- Added support for **Jira Server / Data Center (on-premise)** alongside the existing **Jira Cloud** support. A single `Authentication Type` configuration picklist now drives both the credential type and the underlying Jira REST API surface:
    - `Cloud (Email + API Token)` -- `/rest/api/3/` with Atlassian Document Format (existing behavior).
    - `Server / Data Center (Personal Access Token)` -- `/rest/api/2/`, sent as `Authorization: Bearer <PAT>`. Requires Jira Server 8.14+.
    - `Server / Data Center (Username + Password)` -- `/rest/api/2/` with HTTP Basic auth.
- All endpoint paths now resolve through the selected REST version. Cloud-only payload constructs (Atlassian Document Format for `description` and comments) are sent only on Cloud; Server / Data Center receives plain-text bodies.
- The `Search Users` action now uses the correct endpoint per deployment: `/rest/api/3/users/search` on Cloud, `/rest/api/2/user/search` on Server / DC.
- The `Parse JQL` action now raises a clear error on Server / DC, where the `/jql/parse` endpoint does not exist (Cloud-only).
- Removed an HMAC-style edge case in the request signer that previously included query strings when computing per-request signatures.
- Fixed `Update Ticket` failing with `400 INVALID_INPUT` and an empty `errors` object. The request-body pruner only descended into dictionaries, never lists, so the `update.comment` block -- which is always built, and is a list -- was sent intact with a null body whenever no comment was supplied. Where `status` was also set, the transition had already been applied by the time the field edit failed, so the call closed the ticket and reported failure at the same time.
- The request-body pruner no longer discards `False` and `0`. Both were dropped as falsy alongside genuinely empty values, which silently lost any boolean or numeric field passed through `Other Fields`.
- Fixed `Set Ticket Status` rejecting valid statuses. It matched the transition's own name (e.g. "Mark as Done") while `Update Ticket` matched the destination status name (e.g. "Done"), so on any workflow where the two differ `Set Ticket Status` reported "The Status given is invalid" for a status `Update Ticket` could reach. Both now resolve the destination status first and fall back to the transition name, so existing playbooks written against the old behavior keep working.
- Fixed `Update FortiSOAR Record` never matching an incident. It queried `?sourceid=` where FortiSOAR requires `?sourceId=`; the field names are case-sensitive in a query string and FortiSOAR answers `400` to an unknown one, so the lookup always failed and the error body was then indexed for `hydra:member`. A Jira key matching no incident is now reported as such instead of raising `IndexError`, and a failed incident write is raised rather than returned as though it were the updated record.
- The invalid-status error now names the requested status and lists the transitions actually available from the issue's current status. Which transitions exist depends on where the issue stands, so the previous message could not distinguish a status that does not exist from one that is merely unreachable right now.

#### Breaking changes

- Existing Cloud configurations are migrated automatically: `Authentication Type` defaults to `Cloud (Email + API Token)`, preserving the prior behavior with the existing `Username` and `API Token` values.

#### Following enhancements have been made to the Jira connector in version 2.0.0:

- Updated the connector to support the JIRA API v3.
- Added `From Date` parameter in List Tickets operation.
- Removed `Start At` parameter from List Tickets operation.
