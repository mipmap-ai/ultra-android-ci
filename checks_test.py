"""Runs the shell steps of ultra-checks.yml that decide what is tested and what may be skipped."""

import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

WORKFLOW = (Path(__file__).parent / ".github/workflows/ultra-checks.yml").read_text()
JOBS = dict(
    re.findall(r"^  (\w+):\n((?:    .*\n|\n|  #.*\n)+)", WORKFLOW.split("\njobs:\n")[1] + "\n", re.M)
)


def script(job, step):
    """The `run: |` block of a named step."""
    body = JOBS[job].split(f"- name: {step}\n")[1]
    return textwrap.dedent(re.search(r"^        run: \|\n((?:          .*\n|\n)+)", body, re.M)[1])


def run(text, **env):
    return subprocess.run(
        ["bash", "-e", "-c", text], env={**os.environ, **env}, capture_output=True, text=True, timeout=30
    )


def split(test, packages):
    with tempfile.NamedTemporaryFile("r") as output:
        result = run(
            script("changes", "Pick the split-out package jobs"),
            TEST=test, TEST_PACKAGES=packages, GITHUB_OUTPUT=output.name,
        )
        assert result.returncode == 0, result.stderr
        return dict(line.split("=") for line in output.read().splitlines())


def general_filters(packages):
    """What the Test job passes to `vp`, or None when it doesn't call it."""
    result = run('vp() { echo "vp $*"; }\n' + script("test", "Test"), TEST_PACKAGES=packages)
    assert result.returncode == 0, result.stderr
    calls = [line for line in result.stdout.splitlines() if line.startswith("vp ")]
    return re.findall(r"--filter (\S+)", calls[0]) if calls else None


class PackageSplitTests(unittest.TestCase):
    def test_a_split_job_runs_exactly_when_its_package_is_tested(self):
        for test, packages, mobile, client_runtime in (
            ("true", "", "true", "true"),
            ("false", "", "false", "false"),
            ("true", "@t3tools/mobile", "true", "false"),
            ("true", "@t3tools/shared @t3tools/client-runtime @t3tools/mobile", "true", "true"),
            ("true", "@t3tools/mobile-nitro @t3tools/client-runtime-x", "false", "false"),
        ):
            with self.subTest(test=test, packages=packages):
                self.assertEqual(
                    split(test, packages),
                    {"test_mobile": mobile, "test_client_runtime": client_runtime},
                )

    def test_the_general_job_leaves_out_only_the_split_packages(self):
        excluded = ["!t3", "!@t3tools/monorepo", "!@t3tools/web", "!@t3tools/mobile", "!@t3tools/client-runtime"]
        self.assertEqual(general_filters(""), excluded)
        self.assertEqual(
            general_filters("@t3tools/mobile @t3tools/mobile-nitro @t3tools/shared"),
            ["@t3tools/mobile-nitro", "@t3tools/shared"],
        )
        # No filters at all would run every package.
        self.assertIsNone(general_filters("@t3tools/client-runtime @t3tools/mobile"))


class GateTests(unittest.TestCase):
    gates = ("test", "test_mobile", "test_client_runtime", "test_web", "test_server", "rust")

    def passes(self, results=None, outputs=None):
        needs = {job: {"result": "success", "outputs": {}} for job in JOBS if job != "result"}
        needs["changes"]["outputs"] = {**dict.fromkeys(self.gates, "true"), **(outputs or {})}
        for job, result in (results or {}).items():
            needs[job]["result"] = result
        return run(script("result", "Require every job to pass"), RESULTS=json.dumps(needs)).returncode == 0

    def test_the_gate_waits_for_every_job(self):
        needs = re.search(r"needs: \[(.*)\]", JOBS["result"])[1].split(", ")
        self.assertEqual(sorted(needs), sorted(JOBS.keys() - {"result"}))
        for job, body in JOBS.items():
            with self.subTest(job=job):
                self.assertIn("\n    timeout-minutes: ", body)

    def test_a_job_that_did_not_succeed_fails_the_gate(self):
        self.assertTrue(self.passes())
        for job in JOBS.keys() - {"result"}:
            for result in ("failure", "cancelled"):
                with self.subTest(job=job, result=result):
                    self.assertFalse(self.passes({job: result}, {job: "false"}))

    def test_a_skip_passes_only_when_that_job_was_not_needed(self):
        for job in self.gates:
            others = {gate: "false" for gate in self.gates if gate != job}
            with self.subTest(job=job):
                self.assertTrue(self.passes({job: "skipped"}, {job: "false"}))
                self.assertFalse(self.passes({job: "skipped"}, others))
                self.assertFalse(self.passes({job: "skipped"}, {job: ""}))
        for job in ("changes", "lint"):
            with self.subTest(job=job):
                self.assertFalse(self.passes({job: "skipped"}))


if __name__ == "__main__":
    unittest.main()
