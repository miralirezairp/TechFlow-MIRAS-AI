import unittest

from techflow.news_engine import candidate_matches


class RelevanceFilterTests(unittest.TestCase):
    def test_robotics_headline_matches(self):
        self.assertTrue(candidate_matches({
            "title": "Robots build solar farms as labor shortage grows",
            "summary": "Industrial robotics are moving into construction."
        }, "robotics_industry"))

    def test_software_launch_is_not_a_space_story(self):
        self.assertFalse(candidate_matches({
            "title": "Linux 7.4 launches with HDMI 2.1 support",
            "summary": "A new software release for desktop computers."
        }, "aerospace"))

    def test_space_mission_matches(self):
        self.assertTrue(candidate_matches({
            "title": "NASA publishes final images from Mars Odyssey",
            "summary": "The spacecraft completed its mission in Mars orbit."
        }, "aerospace"))

    def test_industrial_ai_matches(self):
        self.assertTrue(candidate_matches({
            "title": "AI predictive maintenance enters the factory",
            "summary": "Manufacturing plants use digital twins."
        }, "industrial_ai"))

    def test_unrelated_gadget_does_not_match_robotics(self):
        self.assertFalse(candidate_matches({
            "title": "A new smartphone camera is announced",
            "summary": "The device has a faster processor."
        }, "robotics_industry"))


if __name__ == "__main__":
    unittest.main()
