"""Bridge the local Python handlers to a private, in-tab SQLite database."""

import json
import re

from fastapi import HTTPException
from pydantic import ValidationError

import core
from task1 import api as brain
from task1.sync import seed
from task2 import inbox
from task3 import scope

core.LIVE = False
core.init()
seed()


async def route(path, body):
    if path == "/overview":
        return dict(**brain.status(), live=False, spend=0, version=core.VERSION)
    if path == "/brain/query":
        return await brain.query(brain.Question(**body))
    if path == "/brain/tickets":
        return brain.tickets()
    match = re.fullmatch(r"/brain/tickets/(\d+)/(resolve|withdraw)", path)
    if match:
        key = int(match[1])
        if match[2] == "withdraw":
            return brain.withdraw(key)
        return brain.resolve(key, brain.Resolution(**body))
    if path == "/inbox/draft":
        return await inbox.draft(inbox.DraftRequest(**body))
    if path == "/inbox/manual":
        return inbox.manual(inbox.Manual(**body))
    match = re.fullmatch(r"/inbox/(\d+)/review", path)
    if match:
        return inbox.review(int(match[1]), inbox.Feedback(**body))
    if path == "/inbox/activity":
        return inbox.activity()
    if path == "/inbox/samples":
        return inbox.samples()
    if path == "/scope/samples":
        return scope.samples()
    if path == "/scope":
        if body is None:
            return scope.history()
        return await scope.generate(scope.Meeting(**body))
    match = re.fullmatch(r"/scope/(\d+)(/approve|/export)?", path)
    if match:
        key = int(match[1])
        if match[2] == "/approve":
            return scope.approve(key)
        if match[2] == "/export":
            return scope.export(key).body.decode()
        return scope.get(key)
    raise HTTPException(404, "Unavailable in browser mode.")


async def dispatch(request):
    path, payload = json.loads(request)
    try:
        return json.dumps({"value": await route(path, payload)})
    except HTTPException as exc:
        return json.dumps({"error": exc.detail})
    except ValidationError as exc:
        return json.dumps({"error": exc.errors()[0]["msg"]})
