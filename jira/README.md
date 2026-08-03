# Jira connector for FortiSOAR

Creates, updates, transitions and closes Jira issues from FortiSOAR playbooks,
against **Jira Cloud** and **Jira Server / Data Center**.

## Operations

| Operation | Action | Required parameters |
| --- | --- | --- |
| Create Ticket | `create_ticket` | `project_key`, `ticket_summary`, `ticket_description`, `issue_type` |
| Get Ticket Details | `get_ticket_details` | `issue_key` |
| Update Ticket | `update_ticket` | `issue_key`, `project_key`, `summary`, `comment`, `priority` |
| Set Ticket Status | `set_status` | `issue_key`, `status` |
| Delete Ticket | `delete_ticket` | `issue_key`, `delete_subtask` |
| List Projects | `list_projects` | -- |
| List Tickets | `list_tickets` | `jql_query` |
| Validate JQL query | `validate_jql_query` | `jql_query` |
| Add Comment | `add_comment` | `issue_key`, `comment` |
| Get Comments | `get_comments` | `issue_key` |
| Add Attachment | `submit_file` | `issue_key`, `path` |
| Add Remote Link | `add_remote_link` | `issue_key`, `url`, `title` |
| Search Users | `search_users` | -- |
| Get User Details | `get_user_details` | `accountId` |
| Assign Issue to User | `assign_issue` | `accountId`, `issue_key` |
| Update FortiSOAR Record | `update_fortisoar` | `jira_key`, `cyops_username`, `cyops_password` |

## Configuration

`Authentication Type` selects both the credential type and the REST API surface
the connector talks to:

| Authentication Type | REST surface | Credential |
| --- | --- | --- |
| `Cloud (Email + API Token)` | `/rest/api/3/`, Atlassian Document Format bodies | account email + API token |
| `Server / Data Center (Personal Access Token)` | `/rest/api/2/`, plain-text bodies | PAT as `Authorization: Bearer` (Jira Server 8.14+) |
| `Server / Data Center (Username + Password)` | `/rest/api/2/`, plain-text bodies | HTTP Basic |

Existing Cloud configurations from 2.0.0 are migrated automatically:
`Authentication Type` defaults to `Cloud (Email + API Token)`, preserving prior
behavior with the stored username and token.

The health check calls List Projects, so a credential that authenticates but
cannot see any project is reported at configuration time rather than at
playbook runtime.

## API notes

Facts established against a live Jira Cloud site, where the API's behavior is
not what the documentation implies:

- **A transition has two names, and they are frequently different.** Its own
  name is what an agent clicks ("Mark as Done", "Reopen issue"); its
  destination is what the issue reads afterwards ("Done", "Reopened"). Set
  Ticket Status and Update Ticket both resolve the destination first and fall
  back to the transition's own name, so either can be supplied.

- **Which statuses are reachable depends on where the issue currently stands.**
  A rejected status is therefore not necessarily one that does not exist in the
  workflow. The error names the transitions available from the issue's present
  status for exactly that reason.

- **`Done` is the default Jira software workflow's closing transition.** A
  project with a customized workflow needs whatever its own is -- commonly
  `Closed` or `Resolved`.

- **Update Ticket re-sends `summary`, `comment`, `priority` and `description`
  on every call**, even when only the status is changing. The first three are
  required by the API; `description` is not documented as required but is --
  omitting it fails the field edit with `400 INVALID_INPUT` and an empty
  `errors` object.

- **When Update Ticket both transitions and edits fields, Jira applies the
  transition first.** A field edit that fails afterwards leaves the transition
  applied, so a failed call does not imply an unchanged issue.

- **Delete Ticket needs `delete_subtask` on the request, not just as a check.**
  Jira refuses to delete an issue that has subtasks unless the request itself
  carries `deleteSubtasks=true`.

- **List Tickets requires `project = KEY` in the JQL.** Where the project key
  is also a JQL reserved word (`ORDER`, `ACCESS`, ...), the connector quotes it
  so the query stays parseable.

- **`Validate JQL query` is Cloud-only.** The `/jql/parse` endpoint does not
  exist on Server / Data Center, and the operation says so rather than
  returning an obscure 404.
