"""A disposable HTTPS loopback Workspace app for agent-connect.cjs; Google is simulated.

From the repo root:
  uv run --locked python tests/browser/agent-connect-fixture.py OUT.json [--port 8771]
It writes {"base", "mode", "cert"} to OUT.json and serves until stopped. The synthetic
Google sign-in returns at once as person@company.example; no real account is used.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

import uvicorn

from agent_artifacts import accounts, web
from agent_artifacts.config import Config, WorkspaceConfig
from agent_artifacts.google_oidc import GoogleIdentity
from agent_artifacts.store import Store


class SimulatedGoogle:
    def __init__(self, config, public_url, raw_url):
        self.public_url = public_url
        self.callbacks = {url + "/auth/callback" for url in (public_url, raw_url) if url}

    def authorization_url(self, *, state, **kwargs):
        return f"{self.public_url}/auth/callback?" + urlencode({"state": state, "code": "fixture-subject"})

    def exchange(self, *, code, **kwargs):
        return GoogleIdentity(code, "person@company.example", "Person")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("--port", type=int, default=8771)
    args = parser.parse_args()
    base = f"https://127.0.0.1:{args.port}"
    with TemporaryDirectory() as d:
        data, cert, key = Path(d) / "data", Path(d) / "cert.pem", Path(d) / "key.pem"
        data.mkdir()
        # A throwaway self-signed certificate for 127.0.0.1; fixed arguments only.
        self_signed = "req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=127.0.0.1".split()
        self_signed += [
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ]
        subprocess.run(["openssl", *self_signed], check=True, capture_output=True)  # noqa: S603, S607
        web.GoogleOIDC = SimulatedGoogle
        # The store is thrown away: let one account hold the agents of many runs.
        accounts.MAX_AGENTS = 10_000
        store = Store(data, max_total_bytes=10_000_000)
        config = Config(
            data,
            base,
            workspace=WorkspaceConfig("client", "secret", "company.example"),
            accounts=True,
            extension_url=os.environ.get("AA_EXTENSION_URL", ""),
        )
        app = web.create_app(config, store)
        Path(args.out).write_text(json.dumps({"base": base, "mode": "google", "cert": cert.read_text()}))
        print(f"serving {base}", file=sys.stderr, flush=True)
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=args.port,
            ssl_certfile=str(cert),
            ssl_keyfile=str(key),
            access_log=False,
            log_level="warning",
        )


if __name__ == "__main__":
    main()
