"""Manage persistent preferences independently of setup."""

import json
from typing import Annotated
from ... import machine, offload
from ...registry import CliOption, cli_command

Key = Annotated[str, CliOption(positional=True, choices=("build-host", "test-host"))]


@cli_command(name="list")
def show():
    """Show effective destinations for Ixdar builds and unit tests.

    Flags override IXD_BUILD_HOST and IXD_TEST_HOST, then saved preferences. Both default to local.
    """
    for key in offload.KEYS:
        print(f"{key}: {offload.destination(key)}")


def save(key, value):
    settings = machine.machine_config()
    if value is None:
        settings.pop(offload.KEYS[key], None)
    else:
        settings[offload.KEYS[key]] = offload.validate(value)
    path = machine.MACHINE_CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    show()


@cli_command(name="set")
def configure(key: Key, host: Annotated[str, CliOption(positional=True)]):
    """Choose a trusted SSH host for Ixdar verification on this machine.

    Use ixd config set build-host studio for compilation and TeaVM or ixd config set test-host studio
    for the Maven test reactor. Use --build-host local or --test-host local for one invocation.
    Provision the host with ixd setup first. Both ends need rsync and SSH with key authentication.
    The Unix host needs Python 3.9+, Maven with JDK 25, uv and the matching autofix artifact.
    One job runs per remote user at a time. Source caches live under ~/.cache/ixd/jobs.
    Logs and returned reports are under the checkout's tmp and module targets.
    Scene preferences and local benchmark timing are independent.

    :param key: build-host or test-host
    :param host: SSH alias, user@host or local
    """
    save(key, host)


@cli_command(name="unset")
def clear(key: Key):
    """Remove a saved execution preference.

    :param key: build-host or test-host
    """
    save(key, None)
