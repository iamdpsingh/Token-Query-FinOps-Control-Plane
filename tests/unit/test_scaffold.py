from __future__ import annotations

import finops
from finops import adapters, api, domain, ports, services, telemetry


def test_package_exposes_version_and_hexagonal_layers() -> None:
    assert finops.__version__ == "0.1.0"
    for module in (domain, ports, services, adapters, api, telemetry):
        assert module.__doc__ is not None
