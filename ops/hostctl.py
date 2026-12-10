"""SSH transport for the configured Windows deployment host."""
import argparse
import base64
import getpass
import os
import sys
from pathlib import PureWindowsPath

from paramiko import SSHClient


def connection():
    host = os.environ["DZIP_SSH_HOST"]
    user = os.environ["DZIP_SSH_USER"]
    port = int(os.environ.get("DZIP_SSH_PORT", "22"))
    client = SSHClient()
    # Reject unknown keys. The operator provisions the verified host key before staging.
    client.load_system_host_keys()
    if path := os.environ.get("DZIP_SSH_KNOWN_HOSTS"):
        client.load_host_keys(path)
    password = None
    if os.environ.get("DZIP_SSH_PASSWORD_PROMPT") == "1":
        password = getpass.getpass("SSH password: ")
    try:
        client.connect(host, port=port, username=user, password=password,
                       key_filename=os.environ.get("DZIP_SSH_KEY_FILE"),
                       timeout=10, auth_timeout=10, banner_timeout=10)
    except Exception:
        client.close()
        raise
    return client


def powershell(client, script, timeout=120):
    prelude = "$ErrorActionPreference='Stop'\n[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)\n"
    encoded = base64.b64encode((prelude + script).encode("utf-16le")).decode("ascii")
    command = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + encoded
    stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
    stdin.close()
    result = stdout.read()
    stderr.read()
    code = stdout.channel.recv_exit_status()
    if code:
        raise RuntimeError(f"Remote PowerShell exited with code {code}")
    return result.decode("utf-8-sig").strip()


def deployment_root(client):
    value = powershell(client, "Write-Output $env:DZIP_DEPLOY_ROOT")
    path = PureWindowsPath(value)
    if not path.is_absolute() or path.parent == path or ".." in path.parts:
        raise ValueError("Set DZIP_DEPLOY_ROOT to an absolute deployment folder on the server")
    return path.as_posix()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["ps"])
    parser.parse_args()
    with connection() as client:
        print(powershell(client, sys.stdin.read(), timeout=3600))
