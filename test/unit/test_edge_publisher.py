"""Ambiguous run history must never authenticate a different publisher."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import edge_publisher as edge  # noqa: E402
import quincy_inventory as quincy  # noqa: E402


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.start = "2026-12-01T00:00:00Z"
        self.end = "2026-12-01T00:00:02Z"
        step = dict(name=edge.PUBLISH_STEP, started_at=self.start,
                    completed_at=self.end, status="completed",
                    conclusion="success")
        self.job = dict(step, name="publish_receipt", run_id=1, run_attempt=1,
                        head_sha="a" * 40, steps=[step])

    def test_skipped_retry_cannot_hide_original_publication(self):
        retry = dict(self.job, run_attempt=2, conclusion="skipped")
        jobs = [self.job, retry]
        self.assertEqual(edge.publication_job(jobs, self.end), self.job)
        retry["conclusion"] = "success"
        self.assertIsNone(edge.publication_job(jobs, self.end))

    def test_copied_retry_must_describe_the_same_execution(self):
        retry = dict(self.job, run_attempt=2,
                     created_at="2026-12-02T00:00:00Z")

        def api(path, paginate):
            return [{"jobs": [retry, self.job]}]

        self.assertEqual(edge.publisher_jobs(api, "1", "a" * 40), [self.job])
        retry["steps"] = []
        with self.assertRaisesRegex(ValueError, "unmatched copied"):
            edge.publisher_jobs(api, "1", "a" * 40)

    def test_quincy_partial_retry_cannot_skip_a_failed_dependency(self):
        downstream = dict(run_attempt=3, started_at=self.end)
        select = quincy.dependency
        self.assertIs(select([self.job], self.job["name"], downstream),
                      self.job)
        failed = dict(self.job, run_attempt=2, conclusion="failure")
        with self.assertRaisesRegex(ValueError, "untrusted"):
            select([self.job, failed], self.job["name"], downstream)

    def test_duplicate_quincy_log_steps_are_ambiguous(self):
        block = "##[group]Run upload\n##[endgroup]\nresult\n"
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            quincy.run_step(block * 2, "upload")
