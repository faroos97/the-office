import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import prs  # noqa: E402


def check(name, end="SUCCESS", at="1", **kw):
    return dict({"name": name, "status": "COMPLETED", "conclusion": end, "startedAt": at}, **kw)


class Checks(unittest.TestCase):
    def state(self, *c):
        return prs.checks(list(c))["state"]

    def test_states(self):
        self.assertEqual(self.state(), "none")
        self.assertEqual(self.state(check("a", "SKIPPED")), "none")
        self.assertEqual(self.state(check("a")), "ok")
        self.assertEqual(self.state(check("a"), check("b", "FAILURE")), "ko")
        self.assertEqual(self.state(check("a"), check("b", None, status="QUEUED")), "run")
        self.assertEqual(self.state({"context": "x", "state": "PENDING"}), "run")

    def test_only_the_latest_run_counts(self):
        self.assertEqual(self.state(check("a", "FAILURE", "1"), check("a", at="2")), "ok")
        self.assertEqual(self.state(check("a", at="2"), check("a", "FAILURE", "1")), "ok")


class Security(unittest.TestCase):
    def verified(self, names=(), reviews=()):
        raw = {"headRefOid": "now", "latestReviews": list(reviews)}
        return prs.security(raw, {"names": list(names)})["verified"]

    def test_needs_a_proof(self):
        self.assertFalse(self.verified())
        self.assertFalse(self.verified(["pytest", "secret-scan"]))
        self.assertTrue(self.verified(["CodeQL"]))

    def test_a_review_counts_only_on_this_version(self):
        def review(oid, state="APPROVED"):
            return {"state": state, "commit": {"oid": oid}, "author": {"login": "x"}}
        self.assertTrue(self.verified(reviews=[review("now")]))
        self.assertFalse(self.verified(reviews=[review("old")]))
        self.assertFalse(self.verified(reviews=[review("now", "COMMENTED")]))


class Describe(unittest.TestCase):
    def test_sections(self):
        got = prs.describe("## Summary\n- adds a page\n\n## Why\nIt was missing.\n"
                           "## Tests\n- [x] 12 tests pass\n\n🤖 Generated with x")
        self.assertEqual((got["what"], got["why"], got["tested"]),
                         ("• adds a page", "It was missing.", "• 12 tests pass"))

    def test_nothing_is_invented(self):
        self.assertEqual(prs.describe("Adds a page."), {
            "what": "Adds a page.", "why": "", "tested": "", "after": ""})


if __name__ == "__main__":
    unittest.main()
