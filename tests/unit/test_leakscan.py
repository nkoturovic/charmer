import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCANNER = Path(__file__).resolve().parents[2] / "tools/leakscan.py"


class LeakScan(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.repo / "notes"
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args],
                                       cwd=self.repo, text=True).strip()

    def scan(self, *args, status=1, **env):
        result = subprocess.run([sys.executable, SCANNER, *args], cwd=self.repo, env=os.environ | env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, status, result.stderr)
        if status != 2:
            self.assertEqual(result.stderr, "")
        return result.stdout.splitlines()

    def test_tree_and_range_report_only_labels_and_locations(self):
        key = "sk-" + "A" * 24
        home = "/home/" + "developer"
        self.file.write_text(f"/Users/runner\nfixture {key}\n")
        self.git("add", "notes")
        self.git("commit", "-qm", "initial")
        self.assertEqual(self.scan("--tree", status=0), [])
        self.file.write_text(f"/Users/runner\nfixture {key}\n++ token={key}\n{home}\n")
        self.git("commit", "-qam", "change", "-m", "private-42")
        self.git("commit", "--allow-empty", "-qm", "next")
        sha = self.git("rev-parse", "HEAD~1")[:8]
        rules = self.repo / "rules"
        rules.write_text("# ignored\n\norigin\tname\tchange\nidentifier-site\tdeveloper\n"
                         "origin-site\tchange\nid\tprivate-\\d+\n")
        expected = ["notes:3: sk-key", "notes:4: home-path"]
        self.assertEqual(self.scan("--tree"), expected)
        self.assertEqual(self.scan("--range", "HEAD~2..HEAD", CHARMER_PRIVATE_IDENTIFIERS=str(rules)),
                         expected + [f"commit {sha}:3: id"])
        self.assertEqual(self.scan("--range", "HEAD~1..HEAD", status=0), [])

    def test_credential_shapes(self):
        body = "A" * 40
        cases = {
            "pem-private-key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
            "jwt": f"eyJ{body}.eyJ{body}.{body}",
            "github-token": "ghp_" + body,
            "slack-token": "xoxb-" + body,
            "slack-webhook": "hooks.slack.com/services/T1/B1/" + body,
            "aws-access-key-id": "AKIA" + body[:16],
            "aws-secret-access-key": "AWS_SECRET_ACCESS_KEY=" + body,
            "google-api-key": "AIza" + body[:35],
            "vendor-key": "gsk_" + body,
            "bearer-value": "Bearer " + body,
            "credential-url": f"https://u:{body}@host",
            "secret-assignment": f'"api_key": "{body[:20]}"',
        }
        self.file.write_text("\n".join(cases.values()))
        self.git("add", "notes")
        self.assertEqual(self.scan("--tree"), [f"notes:{i}: {label}" for i, label in enumerate(cases, 1)])

    def test_missing_revision(self):
        self.assertEqual(self.scan("--range", "absent..HEAD", status=2), [])
