# Copyright 2020-2026 The StackStorm Authors.
# Copyright 2019 Extreme Networks, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from st2common.util.monkey_patch import monkey_patch

monkey_patch()

import os
import sys

from oslo_config import cfg

from st2common import log as logging
from st2common.service_setup import setup as common_setup
from st2common.service_setup import teardown as common_teardown
from st2common.service_setup import deregister_service
from st2common.util import concurrency
from st2auth import config

config.register_opts(ignore_errors=True)

from st2auth import app
from st2auth.validation import validate_auth_backend_is_correctly_configured


__all__ = ["main"]


LOG = logging.getLogger(__name__)
AUTH = "auth"


def _setup():
    capabilities = {
        "name": "auth",
        "listen_host": cfg.CONF.auth.host,
        "listen_port": cfg.CONF.auth.port,
        "listen_ssl": cfg.CONF.auth.use_ssl,
        "type": "active",
    }
    common_setup(
        service=AUTH,
        config=config,
        setup_db=True,
        register_mq_exchanges=False,
        register_signal_handlers=True,
        register_internal_trigger_types=False,
        run_migrations=False,
        service_registry=True,
        capabilities=capabilities,
    )

    # Additional pre-run time checks
    validate_auth_backend_is_correctly_configured()


def _run_server():
    host = cfg.CONF.auth.host
    port = cfg.CONF.auth.port
    use_ssl = cfg.CONF.auth.use_ssl

    cert_file_path = os.path.realpath(cfg.CONF.auth.cert)
    key_file_path = os.path.realpath(cfg.CONF.auth.key)

    socket = concurrency.listen(host, port)

    if use_ssl:
        scheme = "https"
        if not os.path.isfile(cert_file_path):
            raise ValueError(f'Certificate file "{cert_file_path}" does not exist')

        if not os.path.isfile(key_file_path):
            raise ValueError(f'Private key file "{key_file_path}" does not exist')

        # TLS is handled by the WSGI server itself (see concurrency.wsgi_server)
        ssl_kwargs = {"certfile": cert_file_path, "keyfile": key_file_path}
    else:
        scheme = "http"
        ssl_kwargs = {}

    LOG.info('ST2 Auth API running in "%s" auth mode', cfg.CONF.auth.mode)
    LOG.info(
        "(PID=%s) ST2 Auth API is serving on %s://%s:%s.",
        os.getpid(),
        scheme,
        host,
        port,
    )

    concurrency.wsgi_server(
        socket, app.setup_app(), log=LOG, log_output=False, **ssl_kwargs
    )
    return 0


def _teardown():
    common_teardown()


def main():
    try:
        _setup()
        return _run_server()
    except SystemExit as exit_code:
        deregister_service(AUTH)
        sys.exit(exit_code)
    except Exception:
        LOG.exception("(PID=%s) ST2 Auth API quit due to exception.", os.getpid())
        return 1
    finally:
        _teardown()
