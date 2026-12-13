"""Validate bundled synthetic inbox fixtures. These checks cannot prove authorship."""

import unittest
from collections import Counter
from typing import get_args

from task2.inbox import Category, Mail, SAMPLES, classify, fingerprint


class EmailDatasetTests(unittest.TestCase):
    def test_unique_messages_and_coverage(self):
        self.assertEqual(len(SAMPLES), 50)
        self.assertEqual(len({x["id"] for x in SAMPLES}), 50)
        self.assertEqual(
            len({fingerprint(Mail.model_validate(x)) for x in SAMPLES}), 50
        )
        self.assertEqual(
            Counter(x["split"] for x in SAMPLES), {"dev": 30, "held_out": 20}
        )
        self.assertEqual(
            {x["expectedCategory"] for x in SAMPLES}, set(get_args(Category))
        )

    def test_fixture_routing(self):
        for sample in SAMPLES:
            with self.subTest(email=sample["id"]):
                text = (sample["subject"] + "\n" + sample["body"]).strip()
                self.assertEqual(classify(text), sample["expectedCategory"])


class EmailWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_examples_start_as_real_reviewable_drafts(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import httpx
        import core
        from main import app
        from task1.sync import seed

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(core, DATA=Path(folder), LIVE=False),
            patch.dict("os.environ", BRAIN_URL=""),
        ):
            core.init()
            seed()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://local"
            ) as client:
                mails = (await client.get("/inbox/samples")).json()
                self.assertEqual(len(mails), 50)
                for mail, fixture in zip(mails, SAMPLES):
                    with self.subTest(email=fixture["id"]):
                        response = await client.post(
                            "/inbox/draft", json={**mail, "auto_local": True}
                        )
                        self.assertEqual(response.status_code, 200)
                        draft = response.json()
                        self.assertTrue(draft["reply"].strip())
                        self.assertTrue(draft["review"])
                        self.assertFalse(draft["delivered"])
                        self.assertEqual(draft["category"], fixture["expectedCategory"])
                        if draft["category"] != "how_to":
                            self.assertTrue(draft["risk_review"])
