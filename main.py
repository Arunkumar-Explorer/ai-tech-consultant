import asyncio
import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import core
from task1.api import brain, status
from task1.sync import daily, seed
from task2.inbox import router as inbox
from task3.scope import router as scope


@asynccontextmanager
async def lifespan(app):
    core.init()
    seed()
    job = (
        asyncio.create_task(daily())
        if os.getenv("DAILY_SYNC", "yes") == "yes"
        else None
    )
    try:
        yield
    finally:
        if job:
            job.cancel()


app = FastAPI(title="Consult Desk", lifespan=lifespan)
app.mount("/brain", brain)
app.include_router(inbox)
app.include_router(scope)


@app.get("/overview")
def overview():
    return {
        **status(),
        "live": core.LIVE,
        "spend": core.spend(),
        "version": core.VERSION,
    }


app.mount("/", StaticFiles(directory=core.ROOT / "web", html=True), name="web")
if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8765")))
