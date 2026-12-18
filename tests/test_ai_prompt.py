#!/usr/bin/env python3
"""AI prompt / channel policy tests."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "lingos_web"))
from ai_prompt import LINGOS_SYSTEM_PROMPT, channel_prefix, classify_thinking, normalize_channel


class AiPromptTest(unittest.TestCase):
    def test_channel_normalization(self):
        self.assertEqual(normalize_channel("voice", "device"), "voice")
        self.assertEqual(normalize_channel("", "mic"), "voice")
        self.assertEqual(normalize_channel("text", "tui"), "text")
        self.assertEqual(normalize_channel("", "device"), "text")

    def test_thinking_classifier(self):
        self.assertEqual(classify_thinking("开灯"), "off")
        self.assertEqual(classify_thinking("为什么客厅灯不亮，帮我排查一下"), "high")
        self.assertEqual(classify_thinking("请分析所有设备的网络状态并给出方案"), "high")

    def test_voice_prompt_rules(self):
        self.assertIn("1-3 句", LINGOS_SYSTEM_PROMPT)
        self.assertIn("Markdown", LINGOS_SYSTEM_PROMPT)
        self.assertEqual(channel_prefix("voice"), "[LINGOS通道: voice]\n")
        self.assertEqual(channel_prefix("text"), "[LINGOS通道: text]\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
