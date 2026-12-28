import unittest
from unittest.mock import patch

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



class TelegramDeliveryTests(unittest.TestCase):
    @patch("techflow.telegram_bot.call")
    def test_photo_timeout_does_not_send_duplicate_text(self, mocked_call):
        import requests
        from techflow.telegram_bot import publish

        article = {
            "category": "robotics_industry",
            "headline": "خبر آزمایشی رباتیک",
            "summary": "خلاصه خبر آزمایشی.",
            "body": "متن کامل خبر. " * 120,
            "why_it_matters": "اهمیت خبر آزمایشی.",
            "source_name": "منبع آزمایشی",
            "source_url": "https://example.com/story",
        }
        mocked_call.side_effect = requests.Timeout("response timed out")
        with self.assertRaises(requests.Timeout):
            publish("token", "@channel", article, "https://example.com/image.jpg")
        self.assertEqual(mocked_call.call_count, 1)
        self.assertEqual(mocked_call.call_args.args[1], "sendPhoto")

    @unittest.mock.patch("techflow.telegram_bot.call")
    def test_photo_api_rejection_falls_back_to_full_text(self, mocked_call):
        from techflow.telegram_bot import publish

        article = {
            "category": "robotics_industry",
            "headline": "خبر آزمایشی رباتیک",
            "summary": "خلاصه خبر آزمایشی.",
            "body": "متن کامل خبر. " * 120,
            "why_it_matters": "اهمیت خبر آزمایشی.",
            "source_name": "منبع آزمایشی",
            "source_url": "https://example.com/story",
        }
        mocked_call.side_effect = [
            RuntimeError("Telegram API sendPhoto failed (HTTP 400): wrong file identifier"),
            {"message_id": 42},
        ]
        result = publish("token", "@channel", article, "bad-image-reference")
        self.assertEqual(result["message_id"], 42)
        self.assertEqual(mocked_call.call_count, 2)
        self.assertEqual(mocked_call.call_args.args[1], "sendMessage")
        sent_text = mocked_call.call_args.args[2]["text"]
        self.assertLessEqual(len(sent_text), 900)
        self.assertIn("متن کامل خبر.", sent_text)
        self.assertTrue(sent_text.endswith("<b>@aimiraschanneltest</b>"))
        self.assertNotIn("چرا مهم", sent_text)
        self.assertNotIn("example.com", sent_text)

    @unittest.mock.patch("techflow.telegram_bot.call")
    def test_photo_success_is_exactly_one_post(self, mocked_call):
        from techflow.telegram_bot import publish
        mocked_call.return_value = {"message_id": 42}
        article = {"headline": "تیتر", "summary": "خلاصه.", "body": "جمله اول. جمله دوم.", "source_url": "https://example.com"}
        publish("token", "@aimiraschanneltest", article, "https://example.com/image.jpg")
        self.assertEqual(mocked_call.call_count, 1)
        self.assertEqual(mocked_call.call_args.args[1], "sendPhoto")
        caption = mocked_call.call_args.args[2]["caption"]
        self.assertIn("جمله دوم.", caption)
        self.assertTrue(caption.endswith("<b>@aimiraschanneltest</b>"))


if __name__ == "__main__":
    unittest.main()
