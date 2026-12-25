"""Run from SoundBench with .venv/bin/python -m unittest discover -s tests -p test_prompts.py."""

from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase, skipUnless
from unittest.mock import patch

from app import prompts
from app.config import model_info


class OfflineTranslationTests(TestCase):
    def setUp(self):
        prompts._translate_zh.cache_clear()

    def test_english_is_never_sent_to_the_model(self):
        text = "A blade whoosh, 0.3 seconds. No voice!\n  "
        with patch.object(prompts, "_load", side_effect=AssertionError):
            self.assertEqual(prompts.translate(text), text)

    def test_foley_tags_preserve_constraints(self):
        zh = "一声清脆的金属碰撞声，近距离，无人声，无音乐，无混响，dry foley"
        en = prompts.translate(zh)
        self.assertEqual(
            en,
            "a single crisp metallic clash, close up, no human voices, no music, no reverb, dry foley",
        )
        self.assertIn(
            "no background music or human voices", prompts.translate("挥刀破风，无背景音乐和人声")
        )

    def test_mixed_prompt_with_timing(self):
        en = prompts.translate("金属撞击，duration 0.5 s, 44.1 kHz，低沉的龙吟")
        self.assertEqual(en, "metal impact, duration 0.5 s, 44.1 kHz, deep dragon roar")

    def test_invalid_or_excessive(self):
        for prompt in (None, " ", "雾" * 1025, "雨，" * 80):
            with self.assertRaises(ValueError):
                prompts.translate(prompt)

    @skipUnless(model_info()["translation"], "requires optional local OPUS-MT weights")
    def test_real_model_offline_and_concurrent(self):
        tasks = ["一扇古老的木门在风中缓慢打开，发出吱呀声。", "一只黑猫跳上坚硬的木地板。"] * 4
        with patch("socket.socket.connect", side_effect=AssertionError("offline only")):
            with ThreadPoolExecutor(4) as pool:
                out = list(pool.map(prompts.translate, tasks))
        self.assertIn("door", out[0].lower())
        self.assertIn("creak", out[0].lower())
        self.assertIn("cat", out[1].lower())
        self.assertEqual(out, out[:2] * 4)

    def test_lost_negative_marker_is_not_silently_accepted(self):
        with self.assertRaises(ValueError):
            prompts._restore("music", "无音乐", ["no music"])

    def test_missing_model_leaves_the_glossary_available(self):
        with patch.object(prompts, "_load", side_effect=OSError):
            self.assertEqual(
                prompts.translate("挥刀破风，短促，无音乐"), "blade whoosh, short, no music"
            )
            with self.assertRaises(ValueError):
                prompts.translate("雨滴轻轻打在木窗上")
