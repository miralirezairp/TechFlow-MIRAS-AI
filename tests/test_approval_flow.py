import unittest
from unittest.mock import patch

import main
import techflow.telegram_bot as telegram_bot


class ApprovalFlowTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "pending_articles": [{
                "id": "abc123",
                "article": {
                    "headline": "خبر آزمایشی",
                    "source_url": "https://example.com/story"
                },
                "status": "pending"
            }],
            "last_published_urls": [],
            "processed_callbacks": []
        }
        self.callback = {
            "id": "callback-1",
            "from": {"id": 12345},
            "data": "approve:abc123"
        }

    @patch("main.save_state", side_effect=lambda state: state)
    @patch("main.send_status")
    @patch("main.publish", return_value={"message_id": 99})
    @patch("main.answer_callback")
    def test_approval_publishes_once_and_removes_pending_item(
        self, answer, publish, status, save
    ):
        main.process_callback(self.state, self.callback, "token", "12345", "@channel")
        publish.assert_called_once()
        self.assertEqual(self.state["last_published_urls"], ["https://example.com/story"])
        self.assertEqual(self.state["pending_articles"], [])
        self.assertIn("callback-1", self.state["processed_callbacks"])

    @patch("main.save_state", side_effect=lambda state: state)
    @patch("main.send_status")
    @patch("main.publish")
    @patch("main.answer_callback")
    def test_uncertain_publish_is_not_sent_again(
        self, answer, publish, status, save
    ):
        self.state["pending_articles"][0]["status"] = "publish_uncertain"
        main.process_callback(self.state, self.callback, "token", "12345", "@channel")
        publish.assert_not_called()
        self.assertEqual(len(self.state["pending_articles"]), 1)

    @patch("techflow.telegram_bot.call", side_effect=RuntimeError(
        "Telegram API answerCallbackQuery failed: query is too old and response timeout expired"
    ))
    def test_expired_callback_ack_does_not_raise(self, api_call):
        self.assertIsNone(telegram_bot.answer_callback("token", "old-id", "ok"))


if __name__ == "__main__":
    unittest.main()
