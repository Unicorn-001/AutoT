"""Fixed systemd entry point. No operational dispatch in this release."""
import json
import os

from autot import deployment
from autot.application.server_preflight import preflight


def main():
    # Require the file's explicit assertion as well as this independent gate.
    # Never delegate to a CLI which could fall back to local defaults.
    if os.environ.get(deployment.REQUIRED) != '1':
        print(json.dumps(dict(error='Missing or invalid managed server requirement.',
                              execution_authorized=False)))
        return 1
    print(json.dumps(preflight(), indent=2))
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
