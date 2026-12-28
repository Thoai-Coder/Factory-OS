"""Exercise the real runner/doctor without mounting persistent state or secrets."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

from ai_factory.config import Config
from ai_factory.diagnostics import doctor


def main():
    cfg = Config(mode="orimise", engine="codex",
                 key_file="/run/afos/config/orimise.key",
                 codex_binary="/run/afos/codex")
    with tempfile.TemporaryDirectory(prefix="staging-readiness-") as folder:
        report = doctor(cfg, SimpleNamespace(root=Path(folder)))
    expected = {
        "live_mode": "PASS", "non_root": "PASS", "unix_socket": "PASS",
        "bubblewrap": "PASS", "sandboxed_codex": "PASS",
        "orimise_secret_permissions": "FAIL", "telegram_secret_permissions": "SKIP",
    }
    checks = {check["name"]: check for check in report["checks"]}
    passed = ({name: check["status"] for name, check in checks.items()} == expected
              and checks["orimise_secret_permissions"]["reason"] == "secret_file_unavailable"
              and not report["ready_for_bounded_live_probe"]
              and report["network_requests"] == 0)
    print(json.dumps({"doctor": report, "expected_missing_credential_gate": passed,
                      "persistent_state_mounted": False, "credentials_mounted": False,
                      "simulated": False}), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
