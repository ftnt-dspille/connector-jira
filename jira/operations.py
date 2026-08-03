"""
Copyright start
MIT License
Copyright (c) 2025 Fortinet Inc
Copyright end
"""

import json
import re
from base64 import b64encode
from os.path import join

import requests
from connectors.core.connector import ConnectorError, get_logger
from connectors.cyops_utilities.builtins import download_file_from_cyops
from integrations.crudhub import make_request

logger = get_logger('jira')

CLOUD_AUTH = 'Cloud (Email + API Token)'
SERVER_PAT_AUTH = 'Server / Data Center (Personal Access Token)'
SERVER_BASIC_AUTH = 'Server / Data Center (Username + Password)'


def _auth_type(config):
    return (config.get('auth_type') or CLOUD_AUTH).strip()


def _is_cloud(config):
    return _auth_type(config) == CLOUD_AUTH


def _api_version(config):
    # Cloud -> v3, Server / Data Center -> v2
    return '3' if _is_cloud(config) else '2'


def _issue_endpoint(config):
    return '/rest/api/{0}/issue/'.format(_api_version(config))


def _search_jql_endpoint(config):
    # v3 has /search/jql, v2 uses /search
    return '/rest/api/3/search/jql' if _is_cloud(config) else '/rest/api/2/search'


def _description_body(text, config):
    """Cloud requires Atlassian Document Format; Server / DC takes a plain string."""
    if not text:
        return text
    if _is_cloud(config):
        return {
            "type": "doc",
            "version": 1,
            "content": [{
                "type": "paragraph",
                "content": [{"type": "text", "text": text}],
            }],
        }
    return text


def _comment_add_body(text, config):
    """Body shape for issue.update -> update.comment[].add.body."""
    if not text:
        return text
    return _description_body(text, config) if _is_cloud(config) else text


def _resolve_transition_id(config, issue_key, status):
    """The id of the transition that puts `issue_key` into `status`.

    Jira gives a transition two different names: its own (the button an agent
    clicks, e.g. "Mark as Done") and that of the status it leads to (e.g.
    "Done"). They are frequently different, and only the destination is visible
    on the issue afterwards -- so the destination is what a caller naming a
    status means, and it is matched first.

    This resolver exists because `set_status` and `update_ticket` previously
    disagreed about which of the two to match: `update_ticket` used the
    destination and `set_status` used the transition's own name. Live-verified
    on a Jira Cloud workflow where the two differ, that made `set_status`
    reject "Done" as invalid at the same moment `update_ticket` was applying
    it successfully -- so the operation named for the job was the one that
    could not do it.

    The transition's own name is still accepted as a fallback, because the
    previous behaviour is what any existing playbook was written against.
    """
    endpoint = "{0}{1}{2}".format(_issue_endpoint(config), issue_key,
                                  '/transitions?expand=transitions.fields')
    response = make_api_call(config, method='GET', endpoint=endpoint)
    available = json.loads(response.content.decode('UTF-8')).get('transitions') or []

    for transition in available:
        if (transition.get('to') or {}).get('name') == status:
            return transition['id']
    for transition in available:
        if transition.get('name') == status:
            return transition['id']

    # Naming what WAS on offer, because the set of transitions depends on the
    # issue's current status: a status that is unreachable from where the issue
    # stands right now is indistinguishable, from the old message, from one
    # that does not exist in the workflow at all.
    offered = ', '.join(sorted({
        "{0} (-> {1})".format(t.get('name'), (t.get('to') or {}).get('name'))
        for t in available
    })) or 'none'
    raise ConnectorError(
        "The Status given is invalid: no transition from the current status of "
        "{0} leads to '{1}'. Available from here: {2}".format(issue_key, status, offered))


# Kept for backward compatibility -- defaults to Cloud (v3) if a caller imports it directly.
ENDPOINT = '/rest/api/3/issue/'
SEARCH_JQL_ENDPOINT = '/rest/api/3/search/jql'

reserved_words = ["abort", "access", "add", "after", "alias", "all", "alter", "and", "any", "as", "asc", "audit", "avg",
                  "before", "begin", "between", "boolean", "break", "by", "byte", "catch", "cf", "char", "character",
                  "check", "checkpoint", "collate", "collation", "column", "commit", "connect", "continue", "count",
                  "create", "current", "date", "decimal", "declare", "decrement", "default", "defaults", "define",
                  "delete", "delimiter", "desc", "difference", "distinct", "divide", "do", "double", "drop", "else",
                  "empty", "encoding", "end", "equals", "escape", "exclusive", "exec", "execute", "exists", "explain",
                  "false", "fetch", "file", "field", "first", "float", "for", "from", "function", "go", "goto", "grant",
                  "greater", "group", "having", "identified", "if", "immediate", "in", "increment", "index", "initial",
                  "inner", "inout", "input", "insert", "int", "integer", "intersect", "intersection", "into", "is",
                  "isempty", "isnull", "join", "last", "left", "less", "like", "limit", "lock", "long", "max", "min",
                  "minus", "mode", "modify", "modulo", "more", "multiply", "next", "noaudit", "not", "notin", "nowait",
                  "null", "number", "object", "of", "on", "option", "or", "order", "outer", "output", "power",
                  "previous", "prior", "privileges", "public", "raise", "raw", "remainder", "rename", "resource",
                  "return", "returns", "revoke", "right", "row", "rowid", "rownum", "rows", "select", "session", "set",
                  "share", "size", "sqrt", "start", "strict", "string", "subtract", "sum", "synonym", "table", "then",
                  "to", "trans", "transaction", "trigger", "true", "uid", "union", "unique", "update", "user",
                  "validate", "values", "view", "when", "whenever", "where", "while", "with"]


def get_config(config):
    try:
        if config is not None:
            jira_server_url = config.get('server_url')
            jira_username = config.get('username')
            jira_token = config.get('token')
            verify_ssl = config.get('verify_ssl')
            authentication = config.get('authentication')
            return jira_server_url, jira_username, authentication, jira_token, verify_ssl
    except Exception as Err:
        logger.warn('Error occured while extracting conf :[{0}] '.format(Err))
        raise ConnectorError(Err)


def make_api_call(config, method, endpoint=None, json=None, headers=None, files=None, params=None, data=None):
    server = config.get('server_url') or ''
    verify_ssl = config.get('verify_ssl')
    auth_type = _auth_type(config)
    if server.startswith('https://'):
        server = server.strip('/')
    else:
        if not server.startswith('http://'):
            server = 'https://{0}'.format(server)
    if not headers:
        headers = {'content-type': 'application/json', 'accept': 'application/json'}
    url = '{0}{1}'.format(server, endpoint) if endpoint else server

    auth = None
    if auth_type == CLOUD_AUTH:
        username = config.get('username') or ''
        token = config.get('token') or ''
        encoded = b64encode('{0}:{1}'.format(username, token).encode('utf-8')).decode('utf-8')
        headers['Authorization'] = 'Basic {0}'.format(encoded)
        auth = (username, token)
    elif auth_type == SERVER_BASIC_AUTH:
        username = config.get('username') or ''
        password = config.get('password') or ''
        encoded = b64encode('{0}:{1}'.format(username, password).encode('utf-8')).decode('utf-8')
        headers['Authorization'] = 'Basic {0}'.format(encoded)
        auth = (username, password)
    elif auth_type == SERVER_PAT_AUTH:
        pat = config.get('pat') or ''
        headers['Authorization'] = 'Bearer {0}'.format(pat)
    else:
        raise ConnectorError('Unsupported Authentication Type: {0}'.format(auth_type))

    logger.info('Request URL {}'.format(url))
    try:
        response = requests.request(method=method, url=url, auth=auth, headers=headers, files=files,
                                    data=json, params=params, verify=verify_ssl)
        if response.ok:
            return response
        elif response.status_code == 401:
            logger.info('Unauthorized: Invalid credentials')
            raise ConnectorError('Unauthorized: Invalid credentials')
        else:
            logger.info(
                'Fail To request API {0} response is : {1} with reason: {2}'.format(str(url), str(response.content),
                                                                                    str(response.reason)))
            raise ConnectorError(
                'Fail To request API {0} response is :{1} with reason: {2}'.format(str(url), str(response.content),
                                                                                   str(response.reason)))
    except requests.exceptions.SSLError as e:
        logger.exception('{}'.format(e))
        raise ConnectorError('{}'.format('SSL certificate validation failed'))
    except requests.exceptions.ConnectionError as e:
        logger.exception('{}'.format(e))
        raise ConnectorError(
            '{} : {}'.format('The request timed out while trying to connect to the remote server', url))
    except Exception as e:
        logger.exception('{}'.format(e))
        raise ConnectorError('{}'.format(e))


def check_health(config):
    try:
        projects = list_projects(config, None)
        logger.debug('Health Check: {}'.format(projects))
        if len(projects['values']) > 0:
            return True
        else:
            logger.exception(
                'Error occurred while connecting to server, check credentials and make sure you have at least one JIRA project')
            raise ConnectorError(
                'Error occurred while connecting to server, check credentials and make sure you have at least one JIRA project')
    except Exception as Err:
        logger.exception('Error occurred while connecting to server: {0}'.format(str(Err)))
        raise ConnectorError('Error occurred while connecting to server: {0}'.format(Err))


def check_payload(payload):
    """Strip empty branches out of a request body.

    Lists are pruned as well as dicts. The dict-only version of this function
    could not reach inside one, so a branch whose content lived in a list was
    kept verbatim however empty it was. ``update_ticket`` builds exactly that
    shape unconditionally::

        {"update": {"comment": [{"add": {"body": comment}}]}}

    With no comment supplied that reached Jira as an instruction to add a null
    comment, which Cloud rejects with ``400 INVALID_INPUT`` and an EMPTY
    ``errors`` object -- no field is named, so the caller cannot tell which
    parameter was at fault, or even that the fault was a parameter.

    Note what this function deliberately does NOT do: it prunes empty
    containers, not semantically invalid ones. An Atlassian Document Format
    envelope wrapped around no text is still a populated dict (it carries
    ``type`` and ``version``) and survives pruning, correctly -- keeping ADF
    valid is the job of the code that builds it, and ``_description_body``
    does that by returning nothing at all when there is no text. Stock 2.0.0
    built the envelope unconditionally instead, which is why omitting the
    optional ``description`` there produced this same empty-errors 400.

    Falsy-but-present values are kept. The previous ``elif value`` test
    discarded ``False`` and ``0`` along with the empties, which is wrong for
    any boolean or numeric custom field passed through ``other_fields``.
    """
    if isinstance(payload, dict):
        pruned = {}
        for key, value in payload.items():
            if isinstance(value, (dict, list)):
                nested = check_payload(value)
                if nested:
                    pruned[key] = nested
            elif value is not None and value != '':
                pruned[key] = value
        return pruned
    if isinstance(payload, list):
        pruned = []
        for value in payload:
            if isinstance(value, (dict, list)):
                nested = check_payload(value)
                if nested:
                    pruned.append(nested)
            elif value is not None and value != '':
                pruned.append(value)
        return pruned
    return payload


def create_ticket(config, params, **kwargs):
    try:
        project_key = params.get('project_key')
        ticket_summary = params.get('ticket_summary')
        ticket_description = params.get('ticket_description')
        issue_type = params.get('issue_type')
        priority = params.get('priority')
        other_fields = params.get('other_fields')
        body = {
            "fields": {
                "project": {
                    "key": project_key
                },
                "summary": ticket_summary,
                "description": _description_body(ticket_description, config),
                "issuetype": {
                    "name": issue_type
                },
                "priority": {
                    "name": priority
                }
            }
        }
        if other_fields:
            body['fields'].update(other_fields)
        if params.get('parent'):
            parent_body = {
                "parent": {"key": params.get('parent')}
            }
            body['fields'].update(parent_body)
        payload1 = check_payload(body)
        response = make_api_call(config, method='POST', endpoint=_issue_endpoint(config), json=json.dumps(payload1))
        contents = json.loads(response.content.decode('UTF-8'))
        key_id = contents['key']
        param = {'issue_key': key_id}
        result = get_ticket_details(config, param)
        if result:
            issue_status = result['fields']['status']['name']
            contents.update({"status": issue_status})
        return contents
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def get_ticket_details(config, params, **kwargs):
    try:
        issue_key = params.get('issue_key')
        endpoint = "{0}{1}".format(_issue_endpoint(config), issue_key)
        response = make_api_call(config, method='GET', endpoint=endpoint)
        logger.info('Returning ticket status response : [{0}]'.format(response))
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def update_ticket(config, params, **kwargs):
    try:
        issue_key = params.get('issue_key')
        project_key = params.get('project_key')
        summary = params.get('summary')
        description = params.get('description')
        comment = params.get('comment')
        if comment:
            comment = _comment_add_body(comment, config)
        priority = params.get('priority')
        status = params.get('status')
        other_fields = params.get('other_fields')
        # Resolved BEFORE the transition is applied, so an unreachable status
        # fails without having changed anything. The transition itself is still
        # applied ahead of the field edit below -- that ordering is Jira's, not
        # ours -- which is why the field edit must not be able to fail on a
        # body this connector built. See check_payload.
        if status:
            body = {
                "transition": {
                    "id": _resolve_transition_id(config, issue_key, status)
                }
            }
            endpoint = "{0}{1}{2}".format(_issue_endpoint(config), issue_key,
                                          '/transitions?expand=transitions.fields')
            make_api_call(config, method='POST', endpoint=endpoint, json=json.dumps(body))
        body = {
            "update": {
                "comment": [
                    {
                        "add": {
                            "body": comment
                        }
                    }
                ]
            },
            "fields": {
                "project": {
                    "key": project_key
                },
                "summary": summary,
                "description": _description_body(description, config),
                "priority": {"name": priority}
            }
        }
        if other_fields:
            body['fields'].update(other_fields)
        endpoint = "{0}{1}".format(_issue_endpoint(config), issue_key)
        payload1 = check_payload(body)
        response = make_api_call(config, method='PUT', endpoint=endpoint, json=json.dumps(payload1))
        logger.info('Returning update ticket response : [{0}]'.format(response))
        return {"status": "Success", "message": "Ticket updated successfully"}
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def _get_file_data(iri_type, iri):
    try:
        file_name = None
        if iri_type == 'Attachment ID':
            if not iri.startswith('/api/3/attachments/'):
                iri = '/api/3/attachments/{0}'.format(iri)
            attachment_data = make_request(iri, 'GET')
            file_iri = attachment_data['file']['@id']
            file_name = attachment_data['file']['filename']
        else:
            file_iri = iri
        file_download_response = download_file_from_cyops(file_iri)
        if not file_name:
            file_name = file_download_response['filename']
        file_path = join('/tmp', file_download_response['cyops_file_path'])
        logger.info('file id = {0}, file_name = {1}'.format(file_iri, file_name))
        return file_name, file_path
    except Exception as err:
        logger.exception(str(err))
        raise ConnectorError('could not find attachment with id {}'.format(str(iri)))


def submit_file(config, params, **kwargs):
    issue_key = params.get('issue_key')
    endpoint = "{0}{1}{2}".format(_issue_endpoint(config), issue_key, '/attachments')
    iri_type = params.get('path')
    iri = params.get('value')
    file_name, file_path = _get_file_data(iri_type, iri)
    with open(file_path, 'rb') as attachment:
        file_data = attachment.read()
    files = {'file': (file_name, file_data)}
    headers = {'X-Atlassian-Token': 'no-check'}
    response = make_api_call(config, method='POST', endpoint=endpoint, files=files, headers=headers)
    return response.json()


def add_remote_link(config, params, **kwargs):
    try:
        issue_key = params.get('issue_key')
        endpoint = "{0}{1}{2}".format(_issue_endpoint(config), issue_key, '/remotelink')
        payload = {
            "object": {
                "url": params.get('url'),
                "title": params.get('title')
            }
        }
        payload1 = check_payload(payload)
        response = make_api_call(config, method='POST', endpoint=endpoint, json=json.dumps(payload1))
        logger.info('Returning link ticket response : [{0}]'.format(response))
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def add_comment(config, params, **kwargs):
    try:
        issue_key = params.get('issue_key')
        comment = params.get('comment')
        body = {"body": _description_body(comment, config)}
        endpoint = "{0}{1}{2}".format(_issue_endpoint(config), issue_key, '/comment')
        response = make_api_call(config, method='POST', endpoint=endpoint, json=json.dumps(body))
        logger.info('Returning comment ticket response : [{0}]'.format(response))
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def get_comments(config, params, **kwargs):
    try:
        issue_key = params.get('issue_key')
        orderBy = params.get('orderBy')
        if orderBy:
            if orderBy == 'Ascending':
                orderBy = 'created'
            else:
                orderBy = '-created'
        payload = {
            "startAt": params.get('startAt'),
            "maxResults": params.get('maxResults'),
            "orderBy": orderBy
        }
        endpoint = "{0}{1}{2}".format(_issue_endpoint(config), issue_key, '/comment')
        payload = {k: v for k, v in payload.items() if v is not None and v != ''}
        response = make_api_call(config, method='GET', endpoint=endpoint, params=payload)
        logger.info('Returning comment ticket response : [{0}]'.format(response))
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def delete_ticket(config, params, **kwargs):
    try:
        issue_key = params.get('issue_key')
        delete_subtask = bool(params.get('delete_subtask'))
        endpoint = "{0}{1}".format(_issue_endpoint(config), issue_key)

        response_issue_info = make_api_call(config, method='GET', endpoint=endpoint)
        subtask = (response_issue_info.json().get('fields') or {}).get('subtasks') or []
        if subtask and not delete_subtask:
            raise ConnectorError(
                "Issue {0} has {1} subtask(s) and cannot be deleted. Set 'Delete Subtasks' "
                "to delete them along with it.".format(issue_key, len(subtask)))

        # Jira needs telling as well as asking: without deleteSubtasks=true it
        # refuses to delete a parent, so the permission check above passed and
        # the delete itself then failed. The two have to agree.
        make_api_call(config, method='DELETE', endpoint=endpoint,
                      params={'deleteSubtasks': 'true' if delete_subtask else 'false'})
        return {"status": "Success", "message": "Ticket deleted successfully"}
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def list_projects(config, params, **kwargs):
    try:
        endpoint = '/rest/api/{0}/project/search'.format(_api_version(config))
        response = make_api_call(config, method='GET', endpoint=endpoint)
        logger.info('Returning Project lists response : [{0}]'.format(response))
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def list_tickets(config, params, **kwargs):
    try:
        jql_query = params.get('jql_query')
        maxResults = params.get('maxResults')
        nextPageToken = params.get('nextPageToken')
        fields = params.get('fields')
        if not fields:
            fields = []
        else:
            if not isinstance(fields, list):
                fields = fields.split(",")
        endpoint = _search_jql_endpoint(config)
        project_key = re.search(r"project\s?=\s?(\w+)", jql_query)
        if project_key is None:
            raise ConnectorError(
                'Project ID is not defined properly in the JQL query, make sure to use the syntax: project = YOUR_PROJECT_ID')
        project_key = project_key.group(1)

        if project_key.lower() in reserved_words:
            jql_query = jql_query.replace(project_key, '"' + project_key + '"')
        start_datetime = params.get('start_time')
        if start_datetime:
            start_date = start_datetime.split("T")
            start_time = start_date[1].split(".")
            start_datetime = start_date[0] + " " + start_time[0][:-3]
            jql_query = jql_query + " and created >= '{0}' or updated >= '{1}'".format(start_datetime, start_datetime)
        logger.info('Running JQL query:{}'.format(jql_query))
        body = {
            "jql": jql_query,
            "maxResults": maxResults,
            "nextPageToken": nextPageToken,
            "fields": fields
        }
        payload = {k: v for k, v in body.items() if v is not None and v != ''}
        response = make_api_call(config, method='POST', endpoint=endpoint, json=json.dumps(payload))
        logger.info('Returning Ticket lists response : [{0}]'.format(response))
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def validate_jql_query(config, params, **kwargs):
    try:
        # /jql/parse only exists on Cloud (v3); Server / DC has no equivalent.
        if not _is_cloud(config):
            raise ConnectorError(
                "'JQL parse' is supported only on Jira Cloud (REST v3). "
                "Your configured deployment is Server / Data Center.")
        endpoint = '/rest/api/3/jql/parse'
        jql_query = params.get('jql_query')
        payload = {
            "queries": [jql_query]
        }
        response = make_api_call(config, method='POST', endpoint=endpoint, json=json.dumps(payload))
        logger.info('Returning JQL Query Validation response : [{0}]'.format(response))
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def search_users(config, params, **kwargs):
    try:
        # Cloud: /users/search returns all users; Server / DC: /user/search requires a query param.
        endpoint = '/rest/api/3/users/search' if _is_cloud(config) else '/rest/api/2/user/search'
        url_params = {
            'startAt': params.get('startAt', 0),
            'maxResults': params.get('maxResults', 50)
        }
        response = make_api_call(config, method='GET', endpoint=endpoint, params=url_params)
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def get_user_details(config, params, **kwargs):
    try:
        endpoint = '/rest/api/{0}/user'.format(_api_version(config))
        url_params = {
            'accountId': params.get('accountId'),
            'expand': 'groups,applicationRoles'
        }
        response = make_api_call(config, method='GET', endpoint=endpoint, params=url_params)
        return response.json()
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def assign_issue(config, params, **kwargs):
    try:
        accountId = params.get('accountId', None)
        issue_key = params.get('issue_key')
        endpoint = '/rest/api/{0}/issue/{1}/assignee'.format(_api_version(config), issue_key)
        payload = {
            'accountId': accountId
        }
        make_api_call(config, method='PUT', endpoint=endpoint, json=json.dumps(payload))
        logger.info('Assigning Issue : [{0}] to user [{1}]'.format(issue_key, accountId))
        # Jira answers 204 on success. Testing for 204 specifically -- rather
        # than for success -- would turn any other 2xx into a spurious error,
        # and make_api_call has already raised on everything that is not 2xx.
        return {'message': 'Issue : [{0}] assigned to user [{1}]'.format(issue_key, accountId)}
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def set_status(config, params, **kwargs):
    try:
        issue_key = params.get('issue_key')
        status = params.get('status')
        body = {
            "transition": {
                "id": _resolve_transition_id(config, issue_key, status)
            }
        }
        payload1 = check_payload(body)
        endpoint = "{0}{1}{2}".format(_issue_endpoint(config), issue_key, '/transitions?expand=transitions.fields')
        response = make_api_call(config, method='POST', endpoint=endpoint, json=json.dumps(payload1))
        logger.info('Returning update ticket response : [{0}]'.format(response))
        return {"status": "Success", "message": "Ticket status updated successfully"}
    except ConnectorError:
        raise
    except Exception as Err:
        raise ConnectorError(Err)


def get_basic_auth_token(iri, username, password, verify_ssl=True):
    """A FortiSOAR auth token, or an exception. Never a string describing a failure.

    The previous version returned its own error message as the return value on
    any non-200, and the single caller concatenates that return value straight
    into an Authorization header. A failed login therefore produced
    ``Authorization: Bearer <url> Error in post request 401`` and the request
    carried on -- so the visible symptom was whatever FortiSOAR said about a
    malformed token, never the credentials that were actually wrong.
    """
    data = {"credentials": {"loginid": username, "password": password, "token": ""}}
    auth_url = iri + "/auth/authenticate"
    response = requests.post(auth_url, json=data, verify=verify_ssl)
    if not response.ok:
        raise ConnectorError(
            'Could not authenticate to FortiSOAR at {0}: HTTP {1}'.format(auth_url, response.status_code))
    token = response.json().get('token')
    if not token:
        raise ConnectorError(
            'FortiSOAR accepted the credentials at {0} but returned no token'.format(auth_url))
    return token


def update_fortisoar(config, params, **kwargs):
    env = kwargs["env"]
    data = env["request"]["data"]
    jira_mapping_status = env["jira_mapping_status"]
    jira_mapping_priority = env["jira_mapping_priority"]
    cyops_url = env['request']['baseUri']
    jira_key = params.get('jira_key')
    cyops_username = params.get('cyops_username')
    cyops_password = params.get('cyops_password')

    jira_priority = data['issue']['fields']['priority']['name']
    jira_status = data['issue']['fields']['status']['name']
    jira_summary = data['issue']['fields']['summary']

    # Authentication
    verify_ssl = config.get('verify_ssl', True)
    token = get_basic_auth_token(cyops_url, cyops_username, cyops_password, verify_ssl=verify_ssl)
    request_headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token
    }
    # `sourceId`, not `sourceid`. FortiSOAR's field names are case-sensitive in
    # a query string and it answers 400 to an unknown one, so the lower-cased
    # spelling this shipped with could never match an incident -- the response
    # was an error body, and the very next line indexed `hydra:member` on it.
    # Live-verified: ?sourceid=X -> 400, ?sourceId=X -> 200.
    url = cyops_url + '/api/3/incidents?sourceId={}'.format(jira_key)
    result = requests.get(url, headers=request_headers, verify=verify_ssl)
    if not result.ok:
        raise ConnectorError(
            'Could not look up the FortiSOAR incident for {0}: HTTP {1}'.format(jira_key, result.status_code))
    matches = json.loads(result.content.decode('UTF-8')).get('hydra:member') or []
    if not matches:
        # An unmatched key is an ordinary outcome -- the Jira issue was not
        # raised from FortiSOAR -- and has to say so rather than IndexError.
        raise ConnectorError(
            'No FortiSOAR incident has sourceId {0}, so there is nothing to update'.format(jira_key))
    incident = matches[0]
    incident_id = incident['@id']
    incident_priority_list = incident.get('jiraPriority')
    incident_priority = ""
    if incident_priority_list:
        incident_priority = incident_priority_list['@id']
    incident_status = ""
    incident_status_list = incident.get('jiraStatus')
    if incident_status_list:
        incident_status = incident_status_list['@id']
    incident_name = incident.get('name')
    inc_url = cyops_url + incident_id
    update_result = {}
    # Update Incident
    try:
        jira_status_id = data['issue']['fields']['status']['id']
        if str(jira_status_id) in jira_mapping_status.keys():
            id = jira_mapping_status[jira_status_id]
        else:
            id = jira_mapping_status[jira_status]
        if jira_mapping_priority[
            jira_priority] != incident_priority or id != incident_status or jira_summary != incident_name:
            payload = {"jiraStatus": id, "jiraPriority": jira_mapping_priority[jira_priority]}
            update_result = requests.put(inc_url, data=json.dumps(payload), headers=request_headers, verify=verify_ssl)
            # Checked, because the unchecked version returned the error body as
            # though it were the updated record -- and `jiraStatus` /
            # `jiraPriority` only exist on an incident once the Jira
            # bi-directional solution pack has been imported, so a failure here
            # is what a missing prerequisite looks like.
            if not update_result.ok:
                raise ConnectorError(
                    'Could not update FortiSOAR incident {0}: HTTP {1}. The jiraStatus and '
                    'jiraPriority fields come with the Jira bi-directional solution pack -- '
                    'without it the incident has nothing to write to. Response: {2}'.format(
                        incident_id, update_result.status_code,
                        update_result.content.decode('UTF-8')[:200]))
            return json.loads(update_result.content.decode('UTF-8'))
        return update_result
    except ConnectorError:
        raise
    except Exception as e:
        raise ConnectorError(e)


operations = {
    'create_ticket': create_ticket,
    'get_ticket_details': get_ticket_details,
    'list_projects': list_projects,
    'list_tickets': list_tickets,
    'validate_jql_query': validate_jql_query,
    'search_users': search_users,
    'get_user_details': get_user_details,
    'assign_issue': assign_issue,
    'submit_file': submit_file,
    'add_remote_link': add_remote_link,
    'add_comment': add_comment,
    'get_comments': get_comments,
    'set_status': set_status,
    'update_ticket': update_ticket,
    'update_fortisoar': update_fortisoar,
    'delete_ticket': delete_ticket
}
