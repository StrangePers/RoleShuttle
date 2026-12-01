"""Exercise bounded Git reads used by full and per-file review."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from roleshuttle import review


class ReviewBatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.git("init", "-q")
        self.git("config", "user.email", "review@example.invalid")
        self.git("config", "user.name", "Review Test")
        for name, text in {"a.txt": b"before\n", "b.txt": b"old without newline",
                           "private.txt": b"outside allowed paths\n"}.items():
            (self.root / name).write_bytes(text)
        self.git("add", "--all")
        self.git("commit", "-qm", "base")
        self.contract = {"base_revision": self.git("rev-parse", "HEAD").decode().strip(),
                         "task_id": "a" * 32, "mode": "write", "allowed_paths": ["a.txt", "b.txt", "new.txt"]}
        (self.root / "a.txt").write_bytes(b"after\r\n")
        (self.root / "b.txt").unlink()
        (self.root / "new.txt").write_bytes(b"added\n")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args])

    def test_batch_reads_preserve_full_and_per_file_results(self):
        with patch.object(review, "_git", wraps=review._git) as call:
            full = review.snapshot(self.root, self.contract)
        ops = [c.args[2:] for c in call.call_args_list if c.args[1] == "cat-file"]
        self.assertEqual(ops, [("--batch-check",), ("--batch",)])
        with patch.object(review, "_batch_base_blobs", return_value={}):
            serial = review.snapshot(self.root, self.contract)
            one_serial = review.snapshot(self.root, self.contract, display_path="a.txt")
        one = review.snapshot(self.root, self.contract, display_path="a.txt")
        self.assertTrue(full["reviewable"])
        self.assertEqual(full, serial)
        self.assertEqual(one, one_serial)
        self.assertEqual(full["fingerprint"], one["fingerprint"])
        (self.root / "a.txt").write_bytes(b"new version\r\n")
        self.assertNotEqual(full["fingerprint"], review.snapshot(self.root, self.contract)["fingerprint"])

    def test_out_of_scope_base_blob_is_not_sent_to_git_batch(self):
        forbidden_oid = self.git("rev-parse", "HEAD:private.txt").strip()
        (self.root / "private.txt").write_bytes(b"modified\n")
        with patch.object(review, "_git", wraps=review._git) as call:
            result = review.snapshot(self.root, self.contract, display_path="a.txt")
        queries = [c.kwargs["input_data"] for c in call.call_args_list
                   if c.args[1:2] == ("cat-file",) and "input_data" in c.kwargs]
        self.assertEqual(len(queries), 2)
        self.assertFalse(any(forbidden_oid in query for query in queries))
        self.assertFalse(result["reviewable"])
        self.assertIn("private.txt: outside allowed_paths", result["violations"])
        self.assertNotIn("outside allowed paths", result["diff"])

    def test_batch_above_one_blob_budget_falls_back_before_reading_contents(self):
        oids = ["a" * 40, "b" * 40]
        size = review.MAX_FILE_BYTES // 2 + 1
        headers = "".join(f"{oid} blob {size}\n" for oid in oids).encode("ascii")
        with patch.object(review, "_git", return_value=headers) as call:
            self.assertEqual(review._batch_base_blobs(self.root, oids), {})
        call.assert_called_once()
        self.assertEqual(call.call_args.args[1:], ("cat-file", "--batch-check"))

    def test_bad_batch_metadata_falls_back_to_original_per_blob_checks(self):
        real = review._git

        def git(root, *args, **kwargs):
            if args == ("cat-file", "--batch-check"):
                return b"malformed header\n"
            return real(root, *args, **kwargs)

        with patch.object(review, "_git", side_effect=git) as call:
            result = review.snapshot(self.root, self.contract)
        self.assertTrue(result["reviewable"])
        self.assertEqual(sum(c.args[1:3] == ("cat-file", "blob") for c in call.call_args_list), 2)
