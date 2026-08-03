"""Tests for the Jira connector -- focused on the v2.1.0 multi-deployment / multi-auth changes."""

import json
from base64 import b64encode

import pytest


@pytest.fixture
def ops(load_connector):
    return load_connector('jira')


def _cloud_config(**overrides):
    base = {
        'server_url': 'https://acme.atlassian.net',
        'auth_type': 'Cloud (Email + API Token)',
        'username': 'alice@example.com',
        'token': 'cloud-tok',
        'verify_ssl': False,
    }
    base.update(overrides)
    return base


def _server_pat_config(**overrides):
    base = {
        'server_url': 'https://jira.acme.local',
        'auth_type': 'Server / Data Center (Personal Access Token)',
        'pat': 'pat-xyz',
        'verify_ssl': False,
    }
    base.update(overrides)
    return base


def _server_basic_config(**overrides):
    base = {
        'server_url': 'https://jira.acme.local',
        'auth_type': 'Server / Data Center (Username + Password)',
        'username': 'sysadmin',
        'password': 'pw', #pragma: allowlist secret
        'verify_ssl': False,
    }
    base.update(overrides)
    return base


def test_helpers_classify_deployment(ops):
    assert ops._is_cloud(_cloud_config()) is True
    assert ops._is_cloud(_server_pat_config()) is False
    assert ops._api_version(_cloud_config()) == '3'
    assert ops._api_version(_server_pat_config()) == '2'
    assert ops._api_version(_server_basic_config()) == '2'
    assert ops._issue_endpoint(_cloud_config()) == '/rest/api/3/issue/'
    assert ops._issue_endpoint(_server_pat_config()) == '/rest/api/2/issue/'
    assert ops._search_jql_endpoint(_cloud_config()) == '/rest/api/3/search/jql'
    assert ops._search_jql_endpoint(_server_pat_config()) == '/rest/api/2/search'


def test_description_body_cloud_returns_adf(ops):
    body = ops._description_body('hello', _cloud_config())
    assert body['type'] == 'doc'
    assert body['content'][0]['content'][0]['text'] == 'hello'


def test_description_body_server_returns_plain_string(ops):
    assert ops._description_body('hello', _server_pat_config()) == 'hello'
    assert ops._description_body('hi', _server_basic_config()) == 'hi'


def test_description_body_empty_passthrough(ops):
    assert ops._description_body('', _cloud_config()) == ''
    assert ops._description_body(None, _server_pat_config()) is None


def test_make_api_call_cloud_uses_basic_auth(ops, requests_mock):
    requests_mock.get('https://acme.atlassian.net/rest/api/3/myself', json={'self': 'x'}, status_code=200)
    resp = ops.make_api_call(_cloud_config(), 'GET', endpoint='/rest/api/3/myself')
    assert resp.ok
    sent = requests_mock.last_request.headers
    expected = 'Basic ' + b64encode(b'alice@example.com:cloud-tok').decode()
    assert sent['Authorization'] == expected


def test_make_api_call_server_pat_uses_bearer(ops, requests_mock):
    requests_mock.get('https://jira.acme.local/rest/api/2/myself', json={}, status_code=200)
    ops.make_api_call(_server_pat_config(), 'GET', endpoint='/rest/api/2/myself')
    sent = requests_mock.last_request.headers
    assert sent['Authorization'] == 'Bearer pat-xyz'


def test_make_api_call_server_basic_uses_basic(ops, requests_mock):
    requests_mock.get('https://jira.acme.local/rest/api/2/myself', json={}, status_code=200)
    ops.make_api_call(_server_basic_config(), 'GET', endpoint='/rest/api/2/myself')
    sent = requests_mock.last_request.headers
    expected = 'Basic ' + b64encode(b'sysadmin:pw').decode()
    assert sent['Authorization'] == expected


def test_make_api_call_unauthorized_raises_clean_error(ops, requests_mock):
    requests_mock.get('https://acme.atlassian.net/rest/api/3/myself', status_code=401, text='nope')
    with pytest.raises(Exception) as exc:
        ops.make_api_call(_cloud_config(), 'GET', endpoint='/rest/api/3/myself')
    assert 'Unauthorized' in str(exc.value)


def test_create_ticket_cloud_sends_adf_description(ops, requests_mock):
    requests_mock.post('https://acme.atlassian.net/rest/api/3/issue/',
                       json={'key': 'PROJ-1', 'id': '10001', 'self': 'x'}, status_code=201)
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                      json={'fields': {'status': {'name': 'To Do'}}}, status_code=200)
    result = ops.create_ticket(_cloud_config(), {
        'project_key': 'PROJ', 'ticket_summary': 's', 'ticket_description': 'd',
        'issue_type': 'Task', 'priority': 'Medium',
    })
    assert result['key'] == 'PROJ-1'
    body = json.loads(requests_mock.request_history[0].body)
    assert body['fields']['description']['type'] == 'doc'


def test_create_ticket_server_sends_plain_description(ops, requests_mock):
    requests_mock.post('https://jira.acme.local/rest/api/2/issue/',
                       json={'key': 'PROJ-2', 'id': '20002', 'self': 'x'}, status_code=201)
    requests_mock.get('https://jira.acme.local/rest/api/2/issue/PROJ-2',
                      json={'fields': {'status': {'name': 'Open'}}}, status_code=200)
    result = ops.create_ticket(_server_pat_config(), {
        'project_key': 'PROJ', 'ticket_summary': 's', 'ticket_description': 'plain text',
        'issue_type': 'Bug', 'priority': 'Low',
    })
    assert result['key'] == 'PROJ-2'
    body = json.loads(requests_mock.request_history[0].body)
    assert body['fields']['description'] == 'plain text'


def test_users_search_uses_correct_endpoint_per_deployment(ops, requests_mock, monkeypatch):
    # Cloud variant: /rest/api/3/users/search
    requests_mock.get('https://acme.atlassian.net/rest/api/3/users/search', json=[], status_code=200)
    ops.search_users(_cloud_config(), {})
    assert requests_mock.last_request.path == '/rest/api/3/users/search'

    # Server variant: /rest/api/2/user/search
    requests_mock.get('https://jira.acme.local/rest/api/2/user/search', json=[], status_code=200)
    ops.search_users(_server_pat_config(), {'username': 'q'})
    assert requests_mock.last_request.path == '/rest/api/2/user/search'


def test_jql_parse_blocked_on_server(ops):
    with pytest.raises(Exception) as exc:
        ops.validate_jql_query(_server_pat_config(), {'queries': ['x']})
    assert 'Cloud' in str(exc.value)


# ---------------------------------------------------------------------------
# check_payload -- pruning inside lists
#
# The dict-only version could not reach into a list, so update_ticket's
# unconditional {"update": {"comment": [{"add": {"body": ...}}]}} was sent
# whole even with no comment -- an instruction to add a null comment, which
# Jira Cloud rejects with 400 INVALID_INPUT and an EMPTY errors object.
# ---------------------------------------------------------------------------

def test_no_adf_envelope_is_built_without_text(ops):
    # The invariant that keeps an empty envelope from ever reaching Jira. It is
    # enforced here rather than in check_payload: an envelope around no text is
    # still a populated dict, so pruning cannot recognise it -- only the code
    # that builds ADF knows the difference.
    assert not ops._description_body(None, _cloud_config())
    assert not ops._description_body('', _cloud_config())


def test_check_payload_keeps_populated_adf(ops):
    adf = {
        'content': [{'content': [{'text': 'real', 'type': 'text'}], 'type': 'paragraph'}],
        'type': 'doc',
        'version': 1,
    }
    pruned = ops.check_payload({'fields': {'description': adf}})
    assert pruned['fields']['description']['content'][0]['content'][0]['text'] == 'real'


def test_check_payload_drops_empty_comment_add_list(ops):
    # update_ticket always builds this list; only the body is conditional.
    body = {'update': {'comment': [{'add': {'body': None}}]}, 'fields': {'summary': 's'}}
    pruned = ops.check_payload(body)
    assert 'update' not in pruned


def test_check_payload_preserves_false_and_zero(ops):
    # Distinct from "absent". The falsy-drop this replaced silently discarded
    # both, which is wrong for any boolean or numeric custom field.
    pruned = ops.check_payload({'fields': {'flagged': False, 'count': 0, 'gone': None}})
    assert pruned['fields'] == {'flagged': False, 'count': 0}


# ---------------------------------------------------------------------------
# Transition resolution -- destination status vs transition name
# ---------------------------------------------------------------------------

TRANSITIONS = {'transitions': [
    {'id': '31', 'name': 'Mark as Done', 'to': {'name': 'Done'}},
    {'id': '11', 'name': 'Start', 'to': {'name': 'In Progress'}},
]}


def test_set_status_resolves_by_destination_status_name(ops, requests_mock):
    # "Done" is the DESTINATION, not the transition's own name. Matching only
    # the transition name -- the previous behaviour -- rejected this as invalid
    # while update_ticket applied the very same transition successfully.
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/transitions',
                      json=TRANSITIONS, status_code=200)
    requests_mock.post('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/transitions',
                       status_code=204, text='')
    result = ops.set_status(_cloud_config(), {'issue_key': 'PROJ-1', 'status': 'Done'})
    assert result['status'] == 'Success'
    assert json.loads(requests_mock.last_request.body)['transition']['id'] == '31'


def test_set_status_still_accepts_transition_name(ops, requests_mock):
    # The old lookup remains as a fallback so existing playbooks keep working.
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/transitions',
                      json=TRANSITIONS, status_code=200)
    requests_mock.post('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/transitions',
                       status_code=204, text='')
    ops.set_status(_cloud_config(), {'issue_key': 'PROJ-1', 'status': 'Mark as Done'})
    assert json.loads(requests_mock.last_request.body)['transition']['id'] == '31'


def test_unreachable_status_error_names_what_was_available(ops, requests_mock):
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/transitions',
                      json=TRANSITIONS, status_code=200)
    with pytest.raises(Exception) as exc:
        ops.set_status(_cloud_config(), {'issue_key': 'PROJ-1', 'status': 'Closed'})
    message = str(exc.value)
    assert 'Closed' in message
    # Which transitions exist depends on where the issue currently stands, so
    # the message has to say what was on offer or it cannot be acted on.
    assert 'Done' in message and 'In Progress' in message


def test_update_ticket_without_description_sends_a_clean_body(ops, requests_mock):
    # The regression that closed a ticket and reported failure at the same time.
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/transitions',
                      json=TRANSITIONS, status_code=200)
    requests_mock.post('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/transitions',
                       status_code=204, text='')
    requests_mock.put('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                      status_code=204, text='')
    result = ops.update_ticket(_cloud_config(), {
        'issue_key': 'PROJ-1', 'project_key': 'PROJ', 'summary': 's',
        'comment': 'c', 'priority': 'Medium', 'status': 'Done',
    })
    assert result['status'] == 'Success'
    body = json.loads(requests_mock.request_history[-1].body)
    assert 'description' not in body['fields']
    assert body['update']['comment'][0]['add']['body']['type'] == 'doc'


# ===========================================================================
# Coverage for the operations that previously had none.
#
# Each asserts the two things a connector operation can silently get wrong and
# a live smoke test would not catch: the endpoint it builds (which differs
# between Cloud v3 and Server / DC v2) and the shape of the body it sends.
# ===========================================================================

def test_get_ticket_details_uses_versioned_endpoint(ops, requests_mock):
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                      json={'key': 'PROJ-1'}, status_code=200)
    assert ops.get_ticket_details(_cloud_config(), {'issue_key': 'PROJ-1'})['key'] == 'PROJ-1'

    requests_mock.get('https://jira.acme.local/rest/api/2/issue/PROJ-1',
                      json={'key': 'PROJ-1'}, status_code=200)
    ops.get_ticket_details(_server_pat_config(), {'issue_key': 'PROJ-1'})
    # requests_mock lower-cases .path; the version segment is what matters here.
    assert requests_mock.last_request.path == '/rest/api/2/issue/proj-1'


def test_list_projects_uses_versioned_endpoint(ops, requests_mock):
    requests_mock.get('https://jira.acme.local/rest/api/2/project/search',
                      json={'values': [{'key': 'PROJ'}]}, status_code=200)
    assert ops.list_projects(_server_pat_config(), None)['values'][0]['key'] == 'PROJ'


def test_get_user_details_requests_group_expansion(ops, requests_mock):
    requests_mock.get('https://acme.atlassian.net/rest/api/3/user', json={}, status_code=200)
    ops.get_user_details(_cloud_config(), {'accountId': 'abc'})
    assert requests_mock.last_request.qs['accountid'] == ['abc']
    assert requests_mock.last_request.qs['expand'] == ['groups,applicationroles']


def test_add_comment_sends_adf_on_cloud_and_plain_on_server(ops, requests_mock):
    requests_mock.post('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/comment',
                       json={'id': '1'}, status_code=201)
    ops.add_comment(_cloud_config(), {'issue_key': 'PROJ-1', 'comment': 'hello'})
    assert json.loads(requests_mock.last_request.body)['body']['type'] == 'doc'

    requests_mock.post('https://jira.acme.local/rest/api/2/issue/PROJ-1/comment',
                       json={'id': '1'}, status_code=201)
    ops.add_comment(_server_pat_config(), {'issue_key': 'PROJ-1', 'comment': 'hello'})
    assert json.loads(requests_mock.last_request.body)['body'] == 'hello'


def test_get_comments_maps_order_and_drops_blanks(ops, requests_mock):
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/comment',
                      json={'comments': []}, status_code=200)
    ops.get_comments(_cloud_config(), {'issue_key': 'PROJ-1', 'orderBy': 'Descending',
                                       'startAt': None, 'maxResults': 10})
    qs = requests_mock.last_request.qs
    assert qs['orderby'] == ['-created']
    assert 'startat' not in qs


def test_add_remote_link_wraps_url_in_object(ops, requests_mock):
    requests_mock.post('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/remotelink',
                       json={'id': 1}, status_code=201)
    ops.add_remote_link(_cloud_config(), {'issue_key': 'PROJ-1',
                                          'url': 'https://example.com', 'title': 't'})
    body = json.loads(requests_mock.last_request.body)
    assert body['object'] == {'url': 'https://example.com', 'title': 't'}


def test_assign_issue_accepts_any_success_status(ops, requests_mock):
    # Jira answers 204; the operation must not insist on that exact code.
    requests_mock.put('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/assignee',
                      status_code=200, text='')
    result = ops.assign_issue(_cloud_config(), {'issue_key': 'PROJ-1', 'accountId': 'abc'})
    assert 'assigned' in result['message']


def test_list_tickets_quotes_reserved_project_keys(ops, requests_mock):
    # "ORDER" is a JQL reserved word; unquoted it makes the query unparseable.
    requests_mock.post('https://acme.atlassian.net/rest/api/3/search/jql',
                       json={'issues': []}, status_code=200)
    ops.list_tickets(_cloud_config(), {'jql_query': 'project = ORDER', 'maxResults': 10})
    assert json.loads(requests_mock.last_request.body)['jql'] == 'project = "ORDER"'


def test_list_tickets_rejects_a_query_with_no_project(ops):
    with pytest.raises(Exception) as exc:
        ops.list_tickets(_cloud_config(), {'jql_query': 'status = Done'})
    assert 'Project ID is not defined' in str(exc.value)


def test_list_tickets_uses_v2_search_on_server(ops, requests_mock):
    requests_mock.post('https://jira.acme.local/rest/api/2/search',
                       json={'issues': []}, status_code=200)
    ops.list_tickets(_server_pat_config(), {'jql_query': 'project = PROJ'})
    assert requests_mock.last_request.path == '/rest/api/2/search'


def test_delete_ticket_refuses_a_parent_unless_asked(ops, requests_mock):
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                      json={'fields': {'subtasks': [{'id': '1'}]}}, status_code=200)
    with pytest.raises(Exception) as exc:
        ops.delete_ticket(_cloud_config(), {'issue_key': 'PROJ-1', 'delete_subtask': False})
    assert 'subtask' in str(exc.value).lower()


def test_delete_ticket_tells_jira_to_delete_subtasks(ops, requests_mock):
    # The permission check and the request have to agree: Jira refuses to
    # delete a parent unless deleteSubtasks=true is on the request itself.
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                      json={'fields': {'subtasks': [{'id': '1'}]}}, status_code=200)
    requests_mock.delete('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                         status_code=204, text='')
    result = ops.delete_ticket(_cloud_config(), {'issue_key': 'PROJ-1', 'delete_subtask': True})
    assert result['status'] == 'Success'
    assert requests_mock.last_request.qs['deletesubtasks'] == ['true']


def test_delete_ticket_without_the_flag_still_deletes_a_childless_issue(ops, requests_mock):
    # The old elif chain fell through here and returned None having deleted
    # nothing -- a silent no-op reported as success by anything checking for
    # an absent exception.
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                      json={'fields': {'subtasks': []}}, status_code=200)
    requests_mock.delete('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                         status_code=204, text='')
    assert ops.delete_ticket(_cloud_config(), {'issue_key': 'PROJ-1'})['status'] == 'Success'


def test_submit_file_posts_multipart_with_the_xsrf_override(ops, requests_mock, monkeypatch, tmp_path):
    target = tmp_path / 'eicar.txt'
    target.write_text('data')
    monkeypatch.setattr(ops, '_get_file_data', lambda t, i: ('eicar.txt', str(target)))
    requests_mock.post('https://acme.atlassian.net/rest/api/3/issue/PROJ-1/attachments',
                       json=[{'id': '1'}], status_code=200)
    result = ops.submit_file(_cloud_config(), {'issue_key': 'PROJ-1',
                                               'path': 'Attachment ID', 'value': 'x'})
    assert result[0]['id'] == '1'
    # Jira rejects attachment uploads without it.
    assert requests_mock.last_request.headers['X-Atlassian-Token'] == 'no-check'


def test_get_basic_auth_token_raises_instead_of_returning_its_error(ops, requests_mock):
    # The defect: the failure message was returned as the value, and the caller
    # concatenated it straight into an Authorization header.
    requests_mock.post('https://soar.example.com/auth/authenticate',
                       status_code=401, json={})
    with pytest.raises(Exception) as exc:
        ops.get_basic_auth_token('https://soar.example.com', 'u', 'p')
    assert 'Could not authenticate' in str(exc.value)


def test_get_basic_auth_token_rejects_a_tokenless_success(ops, requests_mock):
    requests_mock.post('https://soar.example.com/auth/authenticate',
                       status_code=200, json={})
    with pytest.raises(Exception) as exc:
        ops.get_basic_auth_token('https://soar.example.com', 'u', 'p')
    assert 'no token' in str(exc.value)


def test_get_basic_auth_token_returns_the_token(ops, requests_mock):
    requests_mock.post('https://soar.example.com/auth/authenticate',
                       status_code=200, json={'token': 'jwt-here'})
    assert ops.get_basic_auth_token('https://soar.example.com', 'u', 'p') == 'jwt-here'


def test_connector_errors_are_not_rewrapped(ops, requests_mock):
    # A 401 must arrive as the message make_api_call raised, not nested inside
    # two more ConnectorErrors that bury it in stringified repr noise.
    requests_mock.get('https://acme.atlassian.net/rest/api/3/issue/PROJ-1',
                      status_code=401, text='nope')
    with pytest.raises(Exception) as exc:
        ops.get_ticket_details(_cloud_config(), {'issue_key': 'PROJ-1'})
    assert str(exc.value) == 'Unauthorized: Invalid credentials'


def _update_fortisoar_env(status_name='Done', status_id='10001', priority='High'):
    return {
        'request': {'baseUri': 'https://soar.example.com',
                    'data': {'issue': {'fields': {
                        'priority': {'name': priority},
                        'status': {'name': status_name, 'id': status_id},
                        'summary': 'a summary'}}}},
        'jira_mapping_status': {status_id: '/api/3/picklists/status-done'},
        'jira_mapping_priority': {priority: '/api/3/picklists/priority-high'},
    }


def test_update_fortisoar_writes_back_the_mapped_status(ops, requests_mock):
    env = _update_fortisoar_env()
    requests_mock.post('https://soar.example.com/auth/authenticate',
                       json={'token': 'jwt'}, status_code=200)
    requests_mock.get('https://soar.example.com/api/3/incidents',
                      json={'hydra:member': [{'@id': '/api/3/incidents/1', 'name': 'old name',
                                              'jiraPriority': None, 'jiraStatus': None}]},
                      status_code=200)
    requests_mock.put('https://soar.example.com/api/3/incidents/1', json={'@id': '/api/3/incidents/1'},
                      status_code=200)
    result = ops.update_fortisoar(_cloud_config(), {'jira_key': 'PROJ-1', 'cyops_username': 'u',
                                                    'cyops_password': 'p'},
                                  env=env)
    assert result['@id'] == '/api/3/incidents/1'
    sent = json.loads(requests_mock.request_history[-1].body)
    assert sent == {'jiraStatus': '/api/3/picklists/status-done',
                    'jiraPriority': '/api/3/picklists/priority-high'}
    assert requests_mock.request_history[-1].headers['Authorization'] == 'Bearer jwt'


def test_update_fortisoar_fails_loudly_on_bad_soar_credentials(ops, requests_mock):
    # Previously the 401 body became the bearer token and the run continued.
    requests_mock.post('https://soar.example.com/auth/authenticate', status_code=401, json={})
    with pytest.raises(Exception) as exc:
        ops.update_fortisoar(_cloud_config(), {'jira_key': 'PROJ-1', 'cyops_username': 'u',
                                               'cyops_password': 'bad'},
                             env=_update_fortisoar_env())
    assert 'Could not authenticate' in str(exc.value)


def test_update_fortisoar_queries_sourceId_with_the_capital_I(ops, requests_mock):
    # FortiSOAR field names are case-sensitive in a query string and it answers
    # 400 to an unknown one. The lower-cased `sourceid` this shipped with could
    # never match, and the error body was then indexed for 'hydra:member'.
    requests_mock.post('https://soar.example.com/auth/authenticate',
                       json={'token': 'jwt'}, status_code=200)
    requests_mock.get('https://soar.example.com/api/3/incidents',
                      json={'hydra:member': [{'@id': '/api/3/incidents/1', 'name': 'n',
                                              'jiraPriority': None, 'jiraStatus': None}]},
                      status_code=200)
    requests_mock.put('https://soar.example.com/api/3/incidents/1', json={}, status_code=200)
    ops.update_fortisoar(_cloud_config(), {'jira_key': 'PROJ-1', 'cyops_username': 'u',
                                           'cyops_password': 'p'},
                         env=_update_fortisoar_env())
    lookup = [r for r in requests_mock.request_history if r.method == 'GET'][0]
    assert 'sourceId=PROJ-1' in lookup.url


def test_update_fortisoar_reports_an_unmatched_jira_key(ops, requests_mock):
    requests_mock.post('https://soar.example.com/auth/authenticate',
                       json={'token': 'jwt'}, status_code=200)
    requests_mock.get('https://soar.example.com/api/3/incidents',
                      json={'hydra:member': []}, status_code=200)
    with pytest.raises(Exception) as exc:
        ops.update_fortisoar(_cloud_config(), {'jira_key': 'NOSUCH-1', 'cyops_username': 'u',
                                               'cyops_password': 'p'},
                             env=_update_fortisoar_env())
    assert 'No FortiSOAR incident has sourceId NOSUCH-1' in str(exc.value)


def test_update_fortisoar_raises_when_the_incident_write_fails(ops, requests_mock):
    # Unchecked, the error body was returned as though it were the updated
    # record. jiraStatus/jiraPriority ship with the bi-directional solution
    # pack, so this is what a missing prerequisite looks like.
    requests_mock.post('https://soar.example.com/auth/authenticate',
                       json={'token': 'jwt'}, status_code=200)
    requests_mock.get('https://soar.example.com/api/3/incidents',
                      json={'hydra:member': [{'@id': '/api/3/incidents/1', 'name': 'n',
                                              'jiraPriority': None, 'jiraStatus': None}]},
                      status_code=200)
    requests_mock.put('https://soar.example.com/api/3/incidents/1',
                      text='{"message":"nope"}', status_code=400)
    with pytest.raises(Exception) as exc:
        ops.update_fortisoar(_cloud_config(), {'jira_key': 'PROJ-1', 'cyops_username': 'u',
                                               'cyops_password': 'p'},
                             env=_update_fortisoar_env())
    assert 'solution pack' in str(exc.value)
