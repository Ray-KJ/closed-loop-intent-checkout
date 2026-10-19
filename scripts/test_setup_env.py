"""Bootstrap and password-upgrade regression tests using temporary files only."""

import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent


class SetupEnvTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "core").mkdir()
        (self.root / "llm").mkdir()
        (self.root / ".env.example").write_text(
            "CORE_DB_USER=postgres\nCORE_DB_PASSWORD=\nCORE_DB_NAME=checkout\nCORE_DB_PORT=5434\n"
        )
        (self.root / "core/.env.example").write_text(
            "DATABASE_URL=\nLLM_SERVICE_URL=http://localhost:8001\n"
        )
        (self.root / "llm/.env.example").write_text("# provider keys belong only here\n")

    def tearDown(self):
        self.temporary.cleanup()

    def run_script(self, script, **kwargs):
        return subprocess.run(
            ["sh", str(SCRIPTS / script), str(self.root)],
            capture_output=True,
            text=True,
            **kwargs,
        )

    def password(self):
        return re.search(r"^CORE_DB_PASSWORD=(.+)$", (self.root / ".env").read_text(), re.M)[1]

    def test_fresh_secret_is_private_shared_only_with_core_and_stable(self):
        result = self.run_script("setup-env.sh", check=True)
        password = self.password()
        self.assertRegex(password, r"^[a-f0-9]{64}$")
        self.assertNotIn(password, result.stdout + result.stderr)
        self.assertIn(f":{password}@127.0.0.1:5434/checkout", (self.root / "core/.env").read_text())
        self.assertNotIn(password, (self.root / "llm/.env").read_text())
        for name in (".env", "core/.env", "llm/.env"):
            self.assertEqual(stat.S_IMODE((self.root / name).stat().st_mode), 0o600)
        original = {
            name: (self.root / name).read_bytes() for name in (".env", "core/.env", "llm/.env")
        }
        self.run_script("setup-env.sh", check=True)
        self.assertEqual(original, {name: (self.root / name).read_bytes() for name in original})

    def test_legacy_password_is_never_silently_replaced(self):
        original = "CORE_DB_PASSWORD='dev'\nCUSTOM=value\n"
        (self.root / ".env").write_text(original)
        result = self.run_script("setup-env.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("make db-password", result.stderr)
        self.assertEqual((self.root / ".env").read_text(), original)

    def test_legacy_missing_password_field_needs_explicit_upgrade(self):
        original = "CORE_DB_PORT=5434\n"
        (self.root / ".env").write_text(original)
        result = self.run_script("setup-env.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("make db-password", result.stderr)
        self.assertEqual((self.root / ".env").read_text(), original)

    def test_custom_native_and_provider_settings_are_preserved(self):
        (self.root / ".env").write_text("CORE_DB_PASSWORD=custom-secret\nCORE_DB_PORT=15434\n")
        (self.root / "core/.env").write_text("DATABASE_URL=custom-url\n")
        (self.root / "llm/.env").write_text("PROVIDER_KEY=test-only\n")
        self.run_script("setup-env.sh", check=True)
        self.assertEqual(self.password(), "custom-secret")
        self.assertEqual((self.root / "core/.env").read_text(), "DATABASE_URL=custom-url\n")
        self.assertEqual((self.root / "llm/.env").read_text(), "PROVIDER_KEY=test-only\n")

    def test_env_is_data_not_shell_code(self):
        (self.root / ".env").write_text("CORE_DB_PASSWORD=good-secret\nEVIL=$(touch injected)\n")
        self.run_script("setup-env.sh", check=True)
        self.assertFalse((self.root / "injected").exists())

    def fake_compose(self, fail=False):
        script = self.root / "compose.sh"
        script.write_text(
            '#!/bin/sh\ncase "$1" in exec) cat >/dev/null; exit 1;; esac\n'
            if fail
            else '#!/bin/sh\ncase "$1" in exec) cat > "$RELAY_TEST_SQL";; esac\n'
        )
        return {
            **os.environ,
            "RELAY_COMPOSE": f"sh {script}",
            "RELAY_TEST_SQL": str(self.root / "sql"),
        }

    def test_rotation_updates_generated_native_url_and_keeps_a_private_backup(self):
        original = "CORE_DB_PASSWORD=dev\nCUSTOM=value\n"
        (self.root / ".env").write_text(original)
        (self.root / "core/.env").write_text(
            "DATABASE_URL=postgresql://postgres:dev@127.0.0.1:5434/checkout\n"
        )
        result = self.run_script("rotate-db-password.sh", env=self.fake_compose(), check=True)
        password = self.password()
        self.assertRegex(password, r"^[a-f0-9]{64}$")
        self.assertEqual((self.root / ".env.db-password.previous").read_text(), original)
        self.assertIn(password, (self.root / "core/.env").read_text())
        self.assertIn("ALTER ROLE", (self.root / "sql").read_text())
        self.assertNotIn(password, result.stdout + result.stderr)

    def test_failed_database_rotation_keeps_the_current_files(self):
        original = "CORE_DB_PASSWORD=dev\n"
        (self.root / ".env").write_text(original)
        result = self.run_script("rotate-db-password.sh", env=self.fake_compose(fail=True))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / ".env").read_text(), original)
        self.assertFalse(list(self.root.glob(".env.next.*")))

    def test_upgrade_from_old_compose_defaults_with_no_password_in_root_env(self):
        (self.root / ".env").write_text("CORE_DB_PORT=5434\n")
        (self.root / "core/.env").write_text(
            "DATABASE_URL=postgresql://postgres:dev@127.0.0.1:5434/checkout\n"
        )
        self.run_script("rotate-db-password.sh", env=self.fake_compose(), check=True)
        self.assertIn(self.password(), (self.root / "core/.env").read_text())

    def test_failed_upgrade_from_missing_password_does_not_change_config(self):
        original = "CORE_DB_PORT=5434\n"
        (self.root / ".env").write_text(original)
        result = self.run_script("rotate-db-password.sh", env=self.fake_compose(fail=True))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / ".env").read_text(), original)


if __name__ == "__main__":
    unittest.main()
