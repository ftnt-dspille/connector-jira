# Jira Connector

The full connector documentation is the README that ships inside the connector package:

**→ [`jira/README.md`](jira/README.md)**

Creates, updates, transitions and closes Jira issues from FortiSOAR playbooks,
against both Jira Cloud and Jira Server / Data Center.

## Development

```bash
pip install -r requirements-dev.txt
pytest          # 40 unit tests, all 16 operations covered
ruff check
mypy jira
```

Tests stub FortiSOAR's appliance-only runtime packages (see `tests/conftest.py`)
and mock the Jira API, so the suite runs anywhere with no appliance and no
Jira instance.

## Releasing

Push a `v*.*.*` tag. CI builds `connector-jira-<version>.tgz` from the `jira/`
directory and attaches it to a GitHub release, using `jira/release_notes.md` as
the release body.
