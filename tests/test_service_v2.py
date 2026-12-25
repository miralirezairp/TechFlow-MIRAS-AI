import unittest

from service_v2.policy import (
    SCHEDULE, advance_update_offset, callback_action, recover_status,
)


class ServiceV2PolicyTests(unittest.TestCase):
    def test_schedule_has_three_tehran_slots(self):
        self.assertEqual(
            [(slot.hour, slot.minute, category) for slot, category in SCHEDULE],
            [
                (7, 0, "robotics_industry"),
                (9, 0, "aerospace"),
                (11, 0, "industrial_ai"),
            ],
        )

    def test_interrupted_publish_becomes_uncertain(self):
        self.assertEqual(recover_status("publishing"), "publish_uncertain")
        self.assertEqual(recover_status("pending"), "pending")
        self.assertEqual(recover_status("published"), "published")

    def test_offset_advances_only_after_successful_processing(self):
        self.assertEqual(advance_update_offset(10, 15, True), 16)
        self.assertEqual(advance_update_offset(10, 15, False), 10)
        self.assertEqual(advance_update_offset(20, 15, True), 20)

    def test_callback_validation(self):
        self.assertEqual(callback_action("approve:abc123"), ("approve", "abc123"))
        self.assertEqual(callback_action("reject:abc123"), ("reject", "abc123"))
        self.assertIsNone(callback_action("delete:abc123"))
        self.assertIsNone(callback_action("approve:"))

if __name__ == "__main__":
    unittest.main()
