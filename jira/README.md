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

## Update FortiSOAR Record requires custom schema

Update FortiSOAR Record runs the reverse direction: a Jira webhook reaches
FortiSOAR, and the operation writes the issue's status and priority back onto
the incident the ticket was raised from. It is the only operation that is not
self-contained -- it depends on schema the connector does not create, and on a
`request` environment only a webhook-triggered playbook provides.

Before it can do anything, the target FortiSOAR deployment needs all four of:

| Prerequisite | Used for |
| --- | --- |
| `incidents.sourceId` holding the Jira issue key | finding the incident to update |
| `incidents.jiraStatus` (picklist field) | the value written back |
| `incidents.jiraPriority` (picklist field) | the value written back |
| Picklists `JiraStatus` and `jiraPriority` | resolving Jira's names to those fields |

The bundled `Update FortiSOAR Record` playbook's *Set Mapping* step builds
`jira_mapping_status` and `jira_mapping_priority` by resolving names against
those two picklists, so it is the playbook, not the connector, that supplies
the mapping. The operation reads both from its `env`, which means it cannot be
driven from a connector-execute call -- it only runs from that playbook.

None of this is created by installing the connector, and none of it is created
by the `Jira Bi-Directional Integration` solution pack either: that pack's only
schema is a single `jiraTicketID` string on **alerts**, and its playbooks sync
through that field without calling this operation. The two fields and two
picklists are deployment-specific and have to exist already.

Where they do not, the lookup itself still succeeds and the write is what
fails; the operation raises rather than reporting a success that changed
nothing.
