"""Tests for build_playlist's intensity-arc check (run: python3 -m unittest discover scripts)."""
import unittest

import build_playlist

POLICY = {"arc_metric": "arousal", "arc_tolerance": 1.0, "arc_min_correlation": 0.3}
SEGMENTS = {"Build": {"arc": "rising"}}
STRINGS = [["Classical/Modern", 0.4], ["Electronic/Ambient", 0.3]]
FIELD = [["Non-Music/Field Recording", 0.5], ["Electronic/Ambient", 0.2]]


def track(i, arousal, styles=STRINGS):
    return {"artist": f"A{i}", "title": f"T{i}", "start_seconds": i * 240,
            "audio": {"arousal": arousal, "styles": styles}}


def build(*tracks):
    return [{"name": "Build", "tracks": list(tracks)}]


# The feedback's Build: a leaves-underfoot opener scoring 4.6, then strings
# climbing unevenly from 3.7 to 4.6.
CLIMB = [3.7, 4.4, 3.8, 4.5, 3.9, 4.0, 4.6]


class ArcIssuesTest(unittest.TestCase):
    def issues(self, phases, **policy):
        return build_playlist._arc_issues(phases, SEGMENTS, {**POLICY, **policy})

    def feedback_build(self, opener_styles=FIELD):
        return build(track(0, 4.6, opener_styles), *(track(i + 1, a) for i, a in enumerate(CLIMB)))

    def test_field_recording_opener_trips_trend_without_exclusion(self):
        issues = self.issues(self.feedback_build())
        self.assertTrue(any("barely follows it" in i for i in issues), issues)

    def test_exclusion_skips_field_recording(self):
        issues = self.issues(self.feedback_build(), arc_exclude_styles=["Field Recording"])
        self.assertFalse(any("barely follows it" in i for i in issues), issues)
        self.assertEqual(len(issues), 1)
        self.assertIn("arc check skips field recording track(s): A0 - 'T0'", issues[0])

    def test_exclusion_matches_second_style(self):
        second = [["Electronic/Ambient", 0.5], ["Non-Music/Field Recording", 0.3]]
        issues = self.issues(self.feedback_build(second), arc_exclude_styles=["field recording"])
        self.assertFalse(any("barely follows it" in i for i in issues), issues)

    def test_exclusion_ignores_third_style(self):
        third = [*STRINGS, ["Non-Music/Field Recording", 0.1]]
        issues = self.issues(self.feedback_build(third), arc_exclude_styles=["Field Recording"])
        self.assertTrue(any("barely follows it" in i for i in issues), issues)

    def test_exclusion_also_covers_step_check(self):
        phases = build(track(0, 3.0), track(1, 6.0, FIELD), track(2, 3.5))
        self.assertTrue(any("goes 6.0 -> 3.5" in i for i in self.issues(phases)))
        excluded = self.issues(phases, arc_exclude_styles=["Field Recording"])
        self.assertFalse(any("arc should be" in i for i in excluded), excluded)

    def test_too_few_left_skips_phase(self):
        phases = build(track(0, 5.0, FIELD), track(1, 3.0))
        issues = self.issues(phases, arc_exclude_styles=["Field Recording"])
        self.assertEqual([i for i in issues if "arc should be" in i], [])

    def test_empty_config_is_old_behaviour(self):
        phases = build(track(0, 5.0), track(1, 3.0))
        self.assertEqual(self.issues(phases), self.issues(phases, arc_exclude_styles=[]))
        self.assertEqual(len(self.issues(phases)), 1)


if __name__ == "__main__":
    unittest.main()
