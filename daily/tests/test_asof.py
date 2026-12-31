from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from unittest import TestCase
from unittest.mock import Mock

from audit import asof as a
from audit import asof_fixture as fixture


def t(day):
    return datetime(2010, 3, day, 9, 0, tzinfo=UTC)


FIELD = a.Field("source", "stable-A", "reported", t(1))
DIGEST = sha256(b"v1").hexdigest()
ITEM = a.Revision(FIELD, 1, t(2), t(3), t(4), DIGEST)


def forbidden(_):
    raise AssertionError("payload read before the gate")


class MetadataTests(TestCase):
    def test_require_absolute_timestamps(self):
        with self.assertRaises(ValueError):
            a.instant(datetime(2019, 11, 30))
        with self.assertRaisesRegex(ValueError, "nonexistent"):
            a.instant(datetime(2011, 3, 13, 2, 30, tzinfo=a.NY))
        before = datetime(2011, 11, 6, 1, 15, tzinfo=a.NY)
        after = before.replace(fold=1)
        self.assertEqual(a.instant(after) - a.instant(before), timedelta(hours=1))
        self.assertNotEqual(replace(FIELD, effective=before), replace(FIELD, effective=after))

    def test_index_validation(self):
        for kw in (
            {"number": 0},
            {"number": True},
            {"received": t(1)},
            {"validated": t(2)},
            {"content_sha256": "../contents"},
            {"content_sha256": "g" * 64},
        ):
            with self.assertRaises(ValueError):
                replace(ITEM, **kw)
        with self.assertRaises(ValueError):
            replace(FIELD, security_id=" ")

    def test_release_receipt_and_validation_are_distinct(self):
        for cutoff, status in ((1, "not_effective"), (2, "unseen"), (3, "unseen"), (4, "pending")):
            self.assertEqual(a.feature([ITEM], FIELD, t(cutoff), forbidden).status, status)
        self.assertEqual(
            a.feature([ITEM], FIELD, t(5), lambda sha: b"v1"), a.Observation("available", 1, b"v1")
        )

    def test_identical_delivery_is_idempotent(self):
        read = Mock(return_value=b"v1")
        duplicate = replace(ITEM, received=t(4), validated=t(6))
        self.assertEqual(a.feature([duplicate, ITEM, ITEM], FIELD, t(5), read).payload, b"v1")
        read.assert_called_once_with(DIGEST)

    def test_upper_revision_blocks_old_value_until_validated(self):
        change = a.Revision(FIELD, 2, t(5), t(6), None, sha256(b"v2").hexdigest())
        self.assertEqual(a.feature([ITEM, change], FIELD, t(6), lambda _: b"v1").payload, b"v1")
        self.assertEqual(
            a.feature([ITEM, change], FIELD, t(7), forbidden), a.Observation("pending", 2)
        )

    def test_stale_delivery_cannot_undo_a_withdrawal(self):
        withdrawal = a.Revision(FIELD, 2, t(5), t(6), t(7), None)
        late = replace(ITEM, received=t(9), validated=t(10))
        self.assertEqual(
            a.feature([ITEM, withdrawal, late], FIELD, t(11), forbidden),
            a.Observation("withdrawn", 2),
        )

    def test_inconsistent_revision_is_an_error_only_once_seen(self):
        conflict = replace(ITEM, received=t(8), validated=t(9), content_sha256="0" * 64)
        self.assertEqual(a.feature([ITEM, conflict], FIELD, t(7), lambda _: b"v1").payload, b"v1")
        with self.assertRaisesRegex(ValueError, "conflicting metadata"):
            a.feature([ITEM, conflict], FIELD, t(11), forbidden)
        with self.assertRaisesRegex(ValueError, "payload changed"):
            a.feature([ITEM], FIELD, t(5), lambda _: b"newer")

    def test_distinct_series_period_and_provider_never_join(self):
        for kw in (
            {"provider": "other"},
            {"security_id": "stable-B"},
            {"item": "another"},
            {"effective": t(2)},
        ):
            other = replace(FIELD, **kw)
            self.assertEqual(a.feature([ITEM], other, t(10), forbidden).status, "unseen")

    def test_announced_action_not_effective(self):
        future = replace(FIELD, effective=t(12))
        row = replace(ITEM, field=future)
        self.assertEqual(a.feature([row], future, t(10), forbidden).status, "not_effective")
        self.assertEqual(a.feature([row], future, t(13), lambda _: b"v1").payload, b"v1")

    def test_us_year_and_scope_before_opening_index(self):
        def trap():
            raise AssertionError("accessed the index")
            yield

        self.assertEqual(a.year(datetime.fromisoformat("2022-01-01T04:59:59Z")), 2021)
        for t0 in [
            "1999-12-30T12:00Z",
            "2022-01-01T05:00Z",
            "2025-03-01T12:00Z",
            "2026-07-14T12:00Z",
        ]:
            with self.assertRaisesRegex(ValueError, "decision outside"):
                a.feature(trap(), FIELD, datetime.fromisoformat(t0), forbidden)

    def test_fixture_reference(self):
        result = fixture.audit()
        self.assertEqual(result, fixture.json.loads(fixture.RESULT.read_bytes()))
        self.assertEqual(result["metadata_order_checks"], 168)
        self.assertEqual(result["payload_reads"], 72)
        self.assertTrue(result["feature_unchanged"])


class LabelTests(TestCase):
    def setUp(self):
        self.target = replace(FIELD, effective=t(5), item="outcome")
        self.row = replace(ITEM, field=self.target, published=t(6), received=t(7), validated=t(8))
        self.opts = {"predicted": t(1), "fit": t(10), "purge_from": t(9), "validation_year": 2012}

    def test_label_must_be_observed_before_fit(self):
        self.assertEqual(
            a.label([self.row], self.target, lambda _: b"v1", **self.opts).payload, b"v1"
        )
        row = replace(self.row, validated=t(10))
        self.assertEqual(a.label([row], self.target, forbidden, **self.opts).status, "pending")
        early = replace(self.row, published=t(3))
        with self.assertRaisesRegex(ValueError, "before realization"):
            a.label([early], self.target, forbidden, **self.opts)

    def test_embargo_boundary_and_wrong_folds(self):
        for day in (4, 5):
            out = a.label([self.row], self.target, forbidden, **{**self.opts, "purge_from": t(day)})
            self.assertEqual(out.status, "purged")
        for bad in (
            {"validation_year": 2022},
            {"validation_year": 2011},
            {"validation_year": True},
            {"predicted": t(6)},
            {"purge_from": t(15)},
            {"fit": datetime(2012, 1, 1, 0, 1, tzinfo=a.NY)},
        ):
            with self.assertRaises(ValueError):
                a.label([self.row], self.target, forbidden, **{**self.opts, **bad})


class StreamTests(TestCase):
    def test_shuffled_index_matches_a_clock_driven_stream(self):
        # Independent event replay. Compare before applying events at the same tick.
        from collections import defaultdict
        from random import Random

        rng = Random(20261230)
        step = timedelta(seconds=1)
        for _ in range(100):
            changes = defaultdict(list)
            index = []
            blobs = {}
            for number in range(1, 7):
                payload = None if rng.randrange(4) == 0 else str(number).encode()
                sha = sha256(payload).hexdigest() if payload is not None else None
                if sha is not None:
                    blobs[sha] = payload
                for _delivery in range(1 + rng.randrange(2)):
                    sent = 2 * number
                    received = sent + rng.randrange(8)
                    ready = received + rng.randrange(4)
                    changes[received].append((number, "pending", None))
                    index.append(
                        a.Revision(
                            FIELD,
                            number,
                            t(2) + sent * step,
                            t(2) + received * step,
                            t(2) + ready * step,
                            sha,
                        )
                    )
                    changes[ready].append((number, "available" if sha else "withdrawn", payload))
            rng.shuffle(index)
            expected = a.Observation("unseen")
            for clock in range(24):
                got = a.feature(index, FIELD, t(2) + clock * step, blobs.__getitem__)
                self.assertEqual(got, expected)
                for number, state, payload in changes[clock]:
                    newer = number > (expected.revision or 0)
                    confirming = number == expected.revision and expected.status == "pending"
                    if newer or confirming:
                        expected = a.Observation(state, number, payload)
