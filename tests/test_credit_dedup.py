"""Duplicate cataloging of one byline memo counts as one confirmation party.

Incident: the same 署名备忘 was filed into two volumes by two catalogers, so
search reported two confirming parties and the already-signed evidence receipt
went stale. These tests pin the repaired contract:

* repeated filings of the same memo (new document/volume or retried draft)
  are one confirmation party;
* distinct source memos stay distinguishable even when they print the same
  byline text (the system counts them as two parties);
* an issued receipt survives a duplicate-only publication and returns the same
  receipt fingerprint, while a real correction still invalidates it;
* rechecking 120 receipts with two identical memo volumes stays under 2s.
"""
import time

from tests.test_cycle import EvidenceCase


class CreditConfirmationDedupTests(EvidenceCase):
    def issue_handoff(self):
        """Open the documented counter file and issue sample handoff receipt."""
        self.open_file()
        self.call("prepare-evidence-copy", self.sample["handoff"] | {"turn": 1})
        return self.call("issue-evidence-copy", self.sample["handoff"])

    def file_duplicate_memo(self, document="bulletin-2-second-volume"):
        """File the bulletin-2 memo record again under a new catalog document.

        ``EvidenceCase.amend`` stages a new edition (inheriting the active
        contents) and publishes it, so the duplicate reaches the live search.
        """
        return self.amend(document, {}, source_index=1)

    def test_duplicate_filing_counts_one_party_and_keeps_original_citation(self):
        self.seed()
        before = self.find()
        self.assertEqual(before["decision"]["credit_confirmations"], 1)

        self.file_duplicate_memo()
        after = self.find()

        self.assertEqual(after["decision"]["state"], "placement_reusable")
        self.assertEqual(after["decision"]["credit_confirmations"], 1)
        ledger = after["confirmations"]
        self.assertEqual(len(ledger), 1)
        party = ledger[0]
        self.assertEqual(party["document"], "bulletin-2")
        self.assertEqual([filing["document"] for filing in party["filings"]],
                         ["bulletin-2", "bulletin-2-second-volume"])
        # Both catalog records are the same memo artifact (one content digest).
        self.assertEqual(len({filing["revision"] for filing in party["filings"]}), 1)
        # The canonical dossier keeps citing the original filing.
        self.assertEqual([citation["document"] for citation in after["citations"]],
                         ["bulletin-1", "bulletin-2"])
        # The transport proof still tracks the moved edition pointer...
        self.assertNotEqual(before["proof"], after["proof"])
        # ...while the receipt-grade dossier seal is unchanged.
        self.assertEqual(before["seal"], after["seal"])

    def test_retry_filing_adds_no_confirmation(self):
        self.seed()
        self.file_duplicate_memo()
        edit = {
            "shelf": "reading-room",
            "edition": "bulletin-2-second-volume",
            "expected_generation": 1,
            "rows": [{**self.sample["initial"]["rows"][1],
                      "document": "bulletin-2-second-volume"}],
        }
        replay = self.call("stage-photo-rights-edition", edit)
        self.assertTrue(replay["replayed"])
        again = self.find()
        self.assertEqual(again["decision"]["credit_confirmations"], 1)
        self.assertEqual(again["confirmations"][0]["filing_count"], 2)

    def test_distinct_source_memos_remain_separate_parties(self):
        self.seed()
        self.amend("independent-memo", {
            "heading": "摄影人独立署名通知",
            "quotation": "摄影人另出署名通知：N48-12 的印刷署名仍写作《河埠报》旧照库 / 郑禾。",
        }, source_index=1)
        answer = self.find()
        # Same byline string as the original memo, but a different source
        # artifact: the system counts two independent confirming parties.
        self.assertEqual(answer["decision"]["state"], "placement_reusable")
        self.assertEqual(answer["decision"]["credit_confirmations"], 2)
        self.assertEqual({citation["document"] for citation in answer["citations"]},
                         {"bulletin-1", "bulletin-2", "independent-memo"})
        self.assertEqual({party["document"] for party in answer["confirmations"]},
                         {"bulletin-2", "independent-memo"})
        self.assertEqual(answer["confirmation_policy"]["identity"], "memo-record")
        self.assertEqual(answer["confirmation_policy"]["independent_same_byline"],
                         "separate_parties")

    def test_conflicting_byline_still_requires_counter_review(self):
        self.seed()
        self.amend("conflict-memo", {"credit": "档案室试署名"}, source_index=1)
        answer = self.find()
        self.assertEqual(answer["decision"]["state"], "credit_review_required")
        self.assertIn("conflict-memo",
                      {citation["document"] for citation in answer["citations"]})

    def test_issued_receipt_survives_duplicate_filing(self):
        self.seed()
        issued = self.issue_handoff()
        self.assertEqual(issued["status"], "issued")

        self.file_duplicate_memo()
        reread = self.call("read-current-evidence", self.sample["file"] | {"turn": 1})
        self.assertFalse(reread["seal_changed"])

        rechecked = self.call("issue-evidence-copy", self.sample["handoff"])
        self.assertEqual(rechecked["status"], "issued")
        # The signed receipt fingerprint is stable: no invalidation/recompute.
        self.assertEqual(rechecked["receipt"], issued["receipt"])

    def test_preparing_receipt_from_old_turn_after_duplicate_still_works(self):
        self.seed()
        self.open_file()
        self.file_duplicate_memo()
        prepared = self.call("prepare-evidence-copy", self.sample["handoff"] | {"turn": 1})
        self.assertEqual(prepared["status"], "pending")
        issued = self.call("issue-evidence-copy", self.sample["handoff"])
        self.assertEqual(issued["status"], "issued")

    def test_real_correction_still_invalidates_receipt(self):
        self.seed()
        issued = self.issue_handoff()
        self.assertEqual(issued["status"], "issued")

        revision = self.sample["revised"]
        self.call("stage-photo-rights-edition", revision)
        self.publish(revision)
        self.expect_error("issue-evidence-copy", self.sample["handoff"], 410, "copy_stale")

    def test_120_receipt_rechecks_under_two_seconds_with_duplicate_memos(self):
        self.seed()
        # Same negative consecutively filed into two identical memo volumes
        # (a third alias keeps the same single party).
        self.file_duplicate_memo("memo-volume-a")
        self.amend("memo-volume-b", {}, source_index=1)
        self.assertEqual(self.find()["decision"]["credit_confirmations"], 1)

        receipts = []
        for index in range(120):
            file_id = f"receipt-file-{index:03d}"
            copy_id = f"receipt-copy-{index:03d}"
            self.call("open-photo-placement-file", self.sample["request"] | {"file": file_id})
            self.call("prepare-evidence-copy",
                      {"file": file_id, "actor": "lead-reader", "copy": copy_id, "turn": 1})
            issued = self.call("issue-evidence-copy",
                               {"file": file_id, "actor": "lead-reader", "copy": copy_id})
            self.assertEqual(issued["status"], "issued")
            receipts.append((file_id, copy_id))

        started = time.perf_counter()
        for file_id, copy_id in receipts:
            rechecked = self.call("issue-evidence-copy",
                                  {"file": file_id, "actor": "lead-reader", "copy": copy_id})
            self.assertEqual(rechecked["status"], "issued")
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 2.0, f"120 receipt rechecks took {elapsed:.3f}s")
