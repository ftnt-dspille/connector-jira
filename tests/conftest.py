"""Shared test fixtures for the Jira connector test suite.

The connector imports from FortiSOAR's runtime packages
(``connectors.core.connector``, ``connectors.cyops_utilities.builtins``,
``integrations.crudhub``) which are not installable outside the FortiSOAR
appliance. This conftest installs lightweight stubs into ``sys.modules``
*before* any test imports the connector, so the connector modules can be
imported and unit-tested in isolation.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
import types
from pathlib import Path

import pytest


def _install_framework_stubs() -> None:
    if 'connectors' in sys.modules:
        return

    connectors_pkg = types.ModuleType('connectors')
    connectors_pkg.__path__ = []
    core_pkg = types.ModuleType('connectors.core')
    core_pkg.__path__ = []
    cyops_pkg = types.ModuleType('connectors.cyops_utilities')
    cyops_pkg.__path__ = []
    integrations_pkg = types.ModuleType('integrations')
    integrations_pkg.__path__ = []

    core_connector = types.ModuleType('connectors.core.connector')

    class ConnectorError(Exception):
        """Stub matching FortiSOAR's ConnectorError."""

    class Connector:
        """Stub base class -- connectors only override execute() / check_health()."""

        def execute(self, config, operation, params, **kwargs):  # pragma: no cover
            raise NotImplementedError

        def check_health(self, config):  # pragma: no cover
            return True

    def get_logger(name):
        return logging.getLogger(name)

    core_connector.ConnectorError = ConnectorError
    core_connector.Connector = Connector
    core_connector.get_logger = get_logger

    builtins_mod = types.ModuleType('connectors.cyops_utilities.builtins')
    builtins_mod.download_file_from_cyops = lambda *a, **k: {'@id': 'stub', 'filename': 'stub'}
    builtins_mod.create_file_from_string = lambda *a, **k: {'@id': 'stub'}

    crudhub_mod = types.ModuleType('integrations.crudhub')
    crudhub_mod.make_request = lambda *a, **k: {}

    sys.modules['connectors'] = connectors_pkg
    sys.modules['connectors.core'] = core_pkg
    sys.modules['connectors.core.connector'] = core_connector
    sys.modules['connectors.cyops_utilities'] = cyops_pkg
    sys.modules['connectors.cyops_utilities.builtins'] = builtins_mod
    sys.modules['integrations'] = integrations_pkg
    sys.modules['integrations.crudhub'] = crudhub_mod


_install_framework_stubs()


CONNECTOR_DIR = Path(__file__).resolve().parent.parent


def _load_connector_operations(connector_name: str):
    """Import the connector's operations.py as a top-level module.

    The package directory has to be named for the connector (``jira``) because
    FortiSOAR keys a bundle's top-level directory to the name in info.json, so
    it is loaded by path rather than by import.
    """
    conn_dir = CONNECTOR_DIR / connector_name
    if not conn_dir.is_dir():
        raise RuntimeError("Connector dir not found: {}".format(conn_dir))

    pkg_alias = 'fsr_test_pkg_{}'.format(connector_name.replace('-', '_'))

    # Re-register fresh each call so per-test side effects on module globals
    # don't leak between tests.
    for mod_name in list(sys.modules):
        if mod_name == pkg_alias or mod_name.startswith(pkg_alias + '.'):
            del sys.modules[mod_name]

    pkg = types.ModuleType(pkg_alias)
    pkg.__path__ = [str(conn_dir)]
    sys.modules[pkg_alias] = pkg

    ops_path = conn_dir / 'operations.py'
    spec = importlib.util.spec_from_file_location(pkg_alias + '.operations', ops_path)
    ops_mod = importlib.util.module_from_spec(spec)
    sys.modules[pkg_alias + '.operations'] = ops_mod
    spec.loader.exec_module(ops_mod)
    return ops_mod


@pytest.fixture
def load_connector():
    """Returns a callable: ``ops = load_connector('jira')``."""
    return _load_connector_operations
