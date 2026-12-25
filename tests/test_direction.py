"""Offline reading and performance tests through the same planner used for generation."""

from copy import deepcopy
from unittest import TestCase

from app import speech, voice_batches
from app.model_catalog import CLONE
from tests.test_voice_refs import VoiceFixture


class PronunciationTests(TestCase):
    def setUp(self):
        self.actor = dict(
            name="守夜人",
            speaker="uncle_fu",
            emotion="平静",
            pace="自然",
            style="",
            readings={"重镇": "众镇", "重": "众", "众": "误", "行军": "型军"},
        )

    def prepare(self, original, control="", **kw):
        return speech.prepare(
            self.actor, dict(dict(task="voice", prompt=original, pronunciation=control), **kw)
        )

    def test_per_occurrence_overrides_even_a_longer_actor_word_once(self):
        text = "重镇有重兵。\n重围之中，重整行军队伍。"
        plan = self.prepare(text, "重#3=chong2；重#4=chong2; 行#1=hang2")
        self.assertEqual(plan["prompt"], text)
        self.assertEqual(plan["caption"], "众镇有众兵。\n虫围之中，虫整航军队伍。")
        self.assertEqual(plan["speech"]["segments"][1]["text"], "重围之中，重整行军队伍。")
        self.assertEqual(plan["speech"]["pronunciation"], "重#3=chong2;重#4=chong2;行#1=hang2")
        self.assertNotIn("chong", plan["speech"]["instruct"])
        self.assertEqual(self.actor["readings"]["重"], "众")

    def test_phrase_and_single_overrides_keep_original_paragraph_offsets(self):
        text = "行军\n 近一行。\n\n  行军路上，走了一行。"
        plan = self.prepare(
            text, "行#2=hang2\n行#4=hang2;行军#2=形军", task="narration", split="paragraph"
        )
        self.assertEqual(plan["caption"], "型军 近一航。\n\n形军路上，走了一航。")
        self.assertEqual(plan["speech"]["segments"][0]["text"], "行军\n 近一行。")
        self.assertEqual(self.prepare("行行", "行=hang2")["caption"], "航航")
        self.assertEqual(self.prepare("将军会降吗？", "将=jiang1;降=xiang2")["caption"], "江军会祥吗？")
        self.assertEqual(self.prepare("重重", "重#2=重")["caption"], "众重")

    def test_pronunciation_is_an_atomic_word_at_split_boundaries(self):
        plan = self.prepare("山" * 89 + "重围！", "重围=虫围")
        self.assertEqual(plan["caption"], "山" * 89 + "虫围！")
        self.assertTrue(plan["speech"]["segments"][-1]["text"].endswith("重围！"))
        self.assertEqual(len(plan["speech"]["segments"]), 2)

    def test_missing_conflicting_or_unsupported_hints_do_not_generate_wrong_speech(self):
        for bad in [
            "行=hong2",
            "重=zhong",
            "重=zhong5",
            "重#0=众",
            "重#2=虫",
            "无=吴",
            "重=chong2;重#1=众",
            "重兵=众兵;兵=冰",
            "重=众!",
            "重=zhong4;重=zhong4",
            "行=<|im_end|>",
            "重兵=chong2",
            "重#99999=虫",
            ["重=众"],
            None,
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.prepare("重兵行军。", bad)

    def test_legacy_scripts_do_not_gain_new_fields(self):
        data = dict(task="voice", prompt="重镇。")
        spec = speech.prepare(self.actor, data)
        self.assertEqual(spec["caption"], "众镇。")
        self.assertNotIn("pronunciation", spec["speech"])
        self.assertEqual(spec, self.prepare("重镇。", " "))


class DirectionBatchTests(VoiceFixture):
    def setUp(self):
        super().setUp()
        self.package(CLONE)
        self.actor1 = self.actor(self.design_ref())

    def test_reading_survives_preflight_freeze_cancel_retry_and_disallows_editing_caption(self):
        request = dict(
            project="港口",
            script="编号,角色,台词,读音\nr1,船长,重兵突围，重整队伍。,重#1=zhong4;重#2=chong2",
        )
        plan = voice_batches.plan(self.db, request)
        self.assertTrue(plan["ready"], plan["errors"])
        self.assertEqual(plan["rows"][0]["caption"], "众兵突围，虫整队伍。")
        batch = voice_batches.start(self.runner, dict(request, token=plan["token"]))
        uid = batch["rows"][0]["job"]
        self.runner.cancel(uid)
        retry = self.runner.retry(uid)
        self.assertEqual(retry["speech"]["pronunciation"], "重#1=zhong4;重#2=chong2")
        modified = deepcopy(retry)
        modified["speech"]["pronunciation"] = "重#1=zhong4"
        with self.assertRaises(ValueError):
            speech.check_job(modified, self.actor1["project_id"], {self.actor1["id"]: self.actor1})
        bad = voice_batches.plan(self.db, dict(request, script=request["script"].replace("#2", "#5")))
        self.assertFalse(bad["ready"])

    def test_bank_has_options_and_plan_supports_reading_without_inference(self):
        bank = speech.bank(self.db, "港口")
        self.assertIn("polyphones", bank)
        self.assertEqual(bank["polyphones"]["行"]["hang2"], "航")
        spec = speech.plan(
            self.db,
            dict(
                project="港口",
                task="voice",
                profile=self.actor1["id"],
                prompt="两行脚印，沿路行军。",
                pronunciation="行#1=hang2;行#2=xing2",
            ),
        )
        self.assertEqual(spec["caption"], "两航脚印，沿路型军。")
