"""Browser-side E2E transport contracts that need a real JavaScript runtime."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
E2E_JS = ROOT / "frontend" / "js" / "e2e.js"


def _extract_function(source: str, name: str) -> str:
    start = source.index("function " + name + "(")
    opening = source.index("{", start)
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError("function body is not closed: " + name)


def test_e2e_request_uses_the_shared_api_mount():
    """Relay `/h/<host>/` deployments must not send envelopes to origin root."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the E2E browser transport test")

    request_source = _extract_function(E2E_JS.read_text(encoding="utf-8"), "request")
    harness = r"""
const vm = require("vm");
const requestSource = %s;
let captured = "";
const sandbox = {
  E2E_PATH: "/api/e2e",
  session: { deviceToken: "device-token" },
  root: {
    API: { baseUrl: "https://relay.test/h/host" },
    fetch: function (url) {
      captured = url;
      return Promise.resolve({
        status: 200,
        arrayBuffer: function () { return Promise.resolve(new Uint8Array([2]).buffer); }
      });
    }
  },
  assertConfigured: function () {},
  normalizeHeaders: function (headers) { return headers || {}; },
  hasHeader: function () { return false; },
  encodeRequest: function () { return Promise.resolve(new Uint8Array([2])); },
  decodeResponse: function () {
    return Promise.resolve({ status: 200, headers: {}, body: new Uint8Array() });
  },
  Uint8Array: Uint8Array,
  Promise: Promise,
  Error: Error
};
vm.createContext(sandbox);
vm.runInContext(requestSource, sandbox);
sandbox.request({ method: "GET", path: "/api/browse/sites" })
  .then(function () {
    const expected = "https://relay.test/h/host/api/e2e";
    if (captured !== expected) throw new Error("relay mount lost: " + captured);
    sandbox.root.API = null;
    return sandbox.request({ method: "GET", path: "/api/browse/sites" });
  })
  .then(function () {
    if (captured !== "/api/e2e") throw new Error("root fallback changed: " + captured);
  })
  .catch(function (error) {
    console.error(error && error.stack ? error.stack : error);
    process.exitCode = 1;
  });
""" % json.dumps(request_source)
    result = subprocess.run(
        [node, "-e", harness],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
