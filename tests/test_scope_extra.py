"""Isolated local and stub-model checks. No external APIs or real approvals."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI

import core
from task3 import scope


class ScopeWorkflow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = patch.multiple(core, DATA=Path(temp.name), LIVE=False)
        config.start()
        self.addCleanup(config.stop)
        core.init()
        lookup = patch.object(
            scope,
            "lookup",
            return_value={
                "sources": [{"title": "Settings", "url": "https://example.org/docs"}],
                "answer": "Available in settings.",
            },
        )
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)
        self.model_patch = patch.object(
            core, "ask", side_effect=AssertionError("Unexpected live call")
        )
        self.model = self.model_patch.start()
        self.addCleanup(self.model_patch.stop)
        api = FastAPI()
        api.include_router(scope.router)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def create(self, text, **values):
        r = await self.client.post(
            "/scope", json={"project": "Coastal shops", "transcript": text, **values}
        )
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    async def baseline(self):
        d = await self.create(
            "Client: Add mobile layout. Include member reviews. Add a search bar."
        )
        r = await self.client.post(f"/scope/{d['id']}/approve")
        self.assertEqual(r.status_code, 200)
        return r.json()

    async def test_change_remove_keep_and_add(self):
        base = await self.baseline()
        changes = "Client: Keep mobile as is, remove reviews and add a chatbot. Change search to a ZIP radius."
        d = await self.create(changes, baseline=base["id"], rate=90)
        items = {i["key"]: i for i in d["items"]}
        self.assertEqual(items["mobile"]["change"], "Unchanged")
        self.assertEqual(items["search"]["change"], "Changed")
        self.assertEqual(items["assistant"]["change"], "Added")
        self.assertTrue(items["assistant"]["extra"])
        self.assertEqual(d["removals"][0]["key"], "reviews")
        self.assertIn(d["removals"][0]["quote"], changes)
        self.assertEqual(d["cost_delta"], 90 * d["hours"] - base["price"])
        self.assertEqual(scope.fetch(base["id"]), base)
        self.assertEqual(
            (await self.client.get(f"/scope/{d['id']}/export")).status_code, 403
        )
        self.assertIn("separate approval required", d["proposal"])
        self.assertIn("hourly rate changes", d["proposal"])

    async def test_repeated_approval_does_not_touch_prior_version(self):
        base = await self.baseline()
        d = await self.create(
            "Leave the mobile layout unchanged. Do not remove reviews.",
            baseline=base["id"],
        )
        self.assertEqual(d["removed"], [])
        self.assertEqual(d["delta"], 0)
        self.assertFalse(any(i["extra"] for i in d["items"]))
        self.assertEqual(
            (await self.client.post(f"/scope/{base['id']}/approve")).json(), base
        )
        self.assertFalse(scope.fetch(d["id"])["approved"])

    async def test_long_transcript_and_private_notes(self):
        text = (
            "Consultant: Add a chatbot.\n"
            + "Client: Thanks for the update. " * 2500
            + "Please add a custom external integration. A budget of USD 700 is our cap. Meeting note 29583."
        )
        d = await self.create(text)
        items = {i["key"]: i for i in d["items"]}
        self.assertNotIn("assistant", items)
        self.assertIn("integration", items)
        self.assertIn(items["integration"]["quote"], text)
        self.assertEqual(items["budget"]["hours"], 0)
        self.assertTrue(d["open_questions"])
        self.assertNotIn("Meeting note 29583", d["proposal"])

    async def test_total_includes_verification_exactly_once(self):
        d = await self.create(
            "Add Stripe payments and member reviews. Improve performance.", rate=83
        )
        self.assertGreater(d["price"], 0)
        tasks = [t for i in d["items"] for t in i["tasks"]]
        self.assertEqual(sum(t["price"] for t in tasks), d["price"])
        self.assertEqual(sum(t["hours"] for t in tasks), d["hours"])
        self.assertTrue(all(t["hours"] > 0 for t in tasks))
        self.assertEqual(self.lookup.await_count, len(d["items"]))
        self.assertIn("baseline, target", d["proposal"])

    async def test_bad_input_cannot_generate_or_reuse_approval(self):
        base = await self.baseline()
        for override in [
            {"rate": 0},
            {"rate": True},
            {"baseline": 0},
            {"project": "   "},
            {"transcript": " " * 50},
        ]:
            raw = dict(project=base["project"], transcript="New billing flow")
            raw.update(override)
            r = await self.client.post("/scope", json=raw)
            self.assertEqual(r.status_code, 422)
        r = await self.client.post(
            "/scope",
            json=dict(
                project="Other", transcript="New billing flow", baseline=base["id"]
            ),
        )
        self.assertEqual(r.status_code, 409)
        self.assertEqual(len(scope.history()), 1)

    async def test_missing_quote_rejected_before_storage(self):
        core.LIVE = True
        self.model.side_effect = [
            scope.Analysis(
                needs=[
                    scope.Need(
                        key="search", title="Store search", quote="Launch next Tuesday."
                    )
                ]
            )
        ]
        r = await self.client.post(
            "/scope",
            json={"project": "Coastal shops", "transcript": "Can we add a search bar?"},
        )
        self.assertEqual(r.status_code, 502)
        self.assertEqual(scope.history(), [])
        self.lookup.assert_not_awaited()

    async def test_uncited_model_configuration_requires_clarification(self):
        core.LIVE = True
        text = "Can we turn on CRM sync?"
        self.model.side_effect = [
            scope.Analysis(needs=[scope.Need(key="crm", title="Sync CRM", quote=text)]),
            scope.Estimate(
                approach="Configuration", hours=6, acceptance="Check sync.", question=""
            ),
        ]
        self.lookup.return_value = {"answer": "Unknown.", "sources": []}
        d = await self.create(text)
        self.assertEqual(d["items"][0]["approach"], "Clarify")
        self.assertEqual(d["price"], 0)
        self.assertTrue(d["open_questions"])
        self.assertEqual(d["items"][0]["tasks"], [])

    async def test_overlap_deduplicates_across_chunks(self):
        core.LIVE = True
        text = "A" * 7300 + " Add a dashboard. " + "B" * 600
        output = scope.Analysis(
            needs=[scope.Need(key="dash", title="Dashboard", quote="Add a dashboard.")]
        )
        self.model.side_effect = [output, output]
        needs = await scope.analyst(text, {})
        self.assertEqual(self.model.await_count, 2)
        self.assertEqual(len(needs), 1)
        self.assertEqual(
            self.model.await_args_list[1].args[2]["known"]["dash"], "Dashboard"
        )

    async def test_long_passage_reference_is_exact_and_checked(self):
        core.LIVE = True
        line = "Client: Please add a customer dashboard."
        text = "Version 99 " + "A" * 500 + "\n" + line
        self.model.side_effect = [
            scope.Analysis(needs=[scope.Need(key="dash", title="Dashboard", quote=n)])
            for n in ("2", "99")
        ]
        self.assertEqual((await scope.analyst(text, {}))[0].quote, line)
        with self.assertRaises(scope.HTTPException) as error:
            await scope.analyst(text, {})
        self.assertEqual(error.exception.status_code, 502)
