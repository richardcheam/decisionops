"""Release entry-point checks; no Docker service, credentials or provider calls."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PortfolioPackagingTests(unittest.TestCase):
    def test_only_one_top_level_application_compose_file(self):
        self.assertEqual(sorted(p.name for p in ROOT.glob("compose*.yaml")), ["compose.yaml"])
        launcher = (ROOT / "scripts/demo.sh").read_text()
        self.assertIn("-f compose.yaml", launcher)
        self.assertNotIn("build-cached", launcher)
        self.assertEqual(list((ROOT / "tests/compose").glob("*.yaml")), [])
        self.assertEqual(
            sorted(path.name for path in (ROOT / "deploy/local").glob("Dockerfile*")),
            ["Dockerfile.app", "Dockerfile.web"],
        )

    def test_supported_build_has_no_sibling_or_private_configuration_dependency(self):
        text = (ROOT / "compose.yaml").read_text()
        self.assertIn("deploy/local/Dockerfile.app", text)
        self.assertIn("deploy/local/Dockerfile.web", text)
        self.assertNotIn("Dockerfile.portfolio-", text)
        self.assertNotIn("OPENAI_API_KEY", text)
        self.assertIn("COMMERCE_DEMO_MODE:-rules", text)
        self.assertIn(":-8133", text)
        self.assertNotIn("env_file:", text)
        readme = (ROOT / "README.md").read_text()
        self.assertNotIn("../stage5-correction", readme)
        self.assertIn("\nmake demo\n", readme)
        recipe = subprocess.run(
            ["make", "--no-print-directory", "--dry-run", "demo"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=3,
        )
        self.assertEqual(recipe.stdout.strip(), "bash scripts/demo.sh start")
        self.assertNotIn("bash scripts/demo.sh build", readme)

    def test_console_uses_database_service_without_credentials_in_command(self):
        with tempfile.TemporaryDirectory() as temp:
            docker = Path(temp) / "docker"
            docker.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            docker.chmod(0o755)
            result = subprocess.run(
                ["bash", str(ROOT / "scripts/demo.sh"), "db"],
                env={"PATH": temp + os.pathsep + os.defpath},
                capture_output=True,
                text=True,
                timeout=3,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines()[-7:],
            ["exec", "database", "psql", "-U", "database", "-d", "database"],
        )
        self.assertNotIn("12345", result.stdout)

    def test_launcher_rejects_short_password_and_paid_mode_before_docker(self):
        for password, mode in [("short", "rules"), ("fictional-unit-password-only", "openai")]:
            with self.subTest(mode=mode):
                result = subprocess.run(
                    ["bash", str(ROOT / "scripts/demo.sh"), "start"],
                    env={
                        "PATH": os.defpath,
                        "COMMERCE_DEMO_PASSWORD": password,
                        "COMMERCE_DEMO_MODE": mode,
                    },
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("command not found", result.stderr)

    def test_default_launch_validates_a_live_model_before_docker(self):
        result = subprocess.run(
            ["bash", str(ROOT / "scripts/demo.sh")],
            env={
                "PATH": os.defpath,
                "COMMERCE_OLLAMA_MODEL_DIR": "/missing-local-ollama-model-directory",
            },
            capture_output=True,
            text=True,
            timeout=3,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("existing Ollama model directory", result.stderr)

    def test_launcher_loads_local_settings_as_literal_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "scripts" / "demo.sh"
            script.parent.mkdir()
            script.write_text((ROOT / "scripts/demo.sh").read_text())
            (root / ".env").write_text(
                "COMMERCE_DEMO_PORT=18400\n"
                "COMMERCE_DEMO_PASSWORD=$(touch executed)\n"
                "UNRELATED_SECRET=ignore-me\n"
            )
            curl = root / "curl"
            curl.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$*" "$COMMERCE_DEMO_PASSWORD" "${UNRELATED_SECRET-unset}"\n'
            )
            curl.chmod(0o755)
            env = {"PATH": temp + os.pathsep + os.defpath}
            for override, expected in (({}, "18400"), ({"COMMERCE_DEMO_PORT": "18401"}, "18401")):
                with self.subTest(expected=expected):
                    result = subprocess.run(
                        ["bash", str(script), "health"],
                        env=env | override,
                        capture_output=True,
                        text=True,
                        timeout=3,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f"http://127.0.0.1:{expected}/health", result.stdout)
                    self.assertIn("$(touch executed)\nunset", result.stdout)
                    self.assertFalse((root / "executed").exists())

    def test_stop_unloads_the_demo_model_only_after_teardown_and_without_a_shared_relay(self):
        with tempfile.TemporaryDirectory() as temp:
            docker = Path(temp) / "docker"
            docker.write_text("""#!/bin/sh
case "$*" in
  *"ps -q ollama-host") echo demo-relay ;;
  "exec demo-relay printenv COMMERCE_LLM_MODEL") echo local-variant:2b ;;
  *" down") echo compose-down ;;
  "ps -q --filter label=com.docker.compose.service=ollama-host") echo "$OTHER_RELAY" ;;
  *) exit 1 ;;
esac
""")
            ollama = Path(temp) / "ollama"
            ollama.write_text('#!/bin/sh\nprintf "ollama %s %s\\n" "$OLLAMA_HOST" "$*"\n')
            for program in (docker, ollama):
                program.chmod(0o755)

            for other_relay in ("", "another-relay"):
                with self.subTest(other_relay=other_relay):
                    result = subprocess.run(
                        ["bash", str(ROOT / "scripts/demo.sh"), "stop"],
                        env={"PATH": temp + os.pathsep + os.defpath, "OTHER_RELAY": other_relay},
                        capture_output=True,
                        text=True,
                        timeout=3,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("demo web port released", result.stdout)
                    unload = "ollama 127.0.0.1:11434 stop local-variant:2b"
                    if other_relay:
                        self.assertNotIn(unload, result.stdout)
                        self.assertIn("leaving the shared model loaded", result.stdout)
                    else:
                        self.assertLess(
                            result.stdout.index("compose-down"), result.stdout.index(unload)
                        )
