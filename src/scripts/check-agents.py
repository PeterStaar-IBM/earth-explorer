"""Tries the runner of the jobs with a real model server: many agents on few threads, fewer agents while they run,
Stop, and Resume (plan of the analysis jobs, §9.3). Run it by hand; it is not part of the tests.

    PYTHONPATH=src/backend src/backend/.venv/bin/python src/scripts/check-agents.py --model "<server>/<model>"

The server is one of your models.yaml. It gets only made-up sentences, at most --calls of them, which may cost money.
The jobs run in a data home of their own, in a temporary folder. The address and the key are never shown or saved.
"""

import argparse
import asyncio
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from earth_explorer import models
from earth_explorer.jobs import ItemFailed, Jobs, Kind, add_item
from earth_explorer.speed import Speed
from earth_explorer.store.database import Catalogue

ITEMS, AGENTS, FEWER, THREADS = 150, 50, 10, 4


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    options.add_argument("--model", required=True, help="As /model names it: <server>/<model>")
    options.add_argument("--calls", type=int, default=300, help="The most requests to send (300)")
    chosen = options.parse_args()
    found = models.resolve(models.parse_document(models.read_document()[1])[0], chosen.model)
    if not found:
        print("There is no such model in your models.yaml.")
        return 1
    server, model = found
    endpoint = models.endpoint_of(server, model)
    lock = threading.Lock()
    seen = {"calls": 0, "active": 0, "most": 0, "wrong": 0, "threads": 0, "seconds": 0.0, "refused": 0}

    def sentence(ordinal: int) -> tuple[str, str]:
        value = str(5 + ordinal * 7 % 83)
        return (f"Sample S-{ordinal} of the Example Formation has a porosity of {value} percent and was taken at "
                f"{1000 + ordinal} m. What is its porosity in percent? Answer with only the number."), value

    async def ask(jobs: Jobs, item) -> None:
        text, value = await jobs.local(sentence, item.ordinal)
        async with jobs.slots.job(endpoint):
            with lock:
                if seen["calls"] >= chosen.calls:
                    raise ItemFailed("The most requests were sent.", "limit")
                seen["calls"] += 1
                seen["active"] += 1
                seen["most"] = max(seen["most"], seen["active"])
                seen["threads"] = max(seen["threads"], sum(each.name.startswith("job-") for each in threading.enumerate()))
            started = time.monotonic()
            try:
                response = await jobs.client.post(
                    f"{server.url}/chat/completions", headers=server.headers, timeout=120,
                    json={"model": model, "messages": [{"role": "user", "content": text}], "max_tokens": 2000})
            finally:
                with lock:
                    seen["active"] -= 1
                    seen["seconds"] += time.monotonic() - started
        if not response.is_success:
            seen["refused"] += 1
            raise ItemFailed(f"The server answered {response.status_code}.", "server", retry=response.status_code == 429)
        answer = models.split_thinking(response.json()["choices"][0]["message"].get("content") or "")[1]
        if value not in re.findall(r"\d+", answer):
            seen["wrong"] += 1

    def plan(jobs: Jobs, job_no: int) -> None:
        jobs.catalogue.write(lambda db: [add_item(db, job_no, ordinal) for ordinal in range(1, ITEMS + 1)])

    def until(condition, seconds: float = 180) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                raise TimeoutError("This step took too long.")
            time.sleep(0.005)

    with tempfile.TemporaryDirectory() as folder:
        os.environ["EARTH_EXPLORER_HOME"] = folder
        speed = [Speed(THREADS, AGENTS)]
        catalogue = Catalogue(Path(folder) / "catalogue.sqlite")
        kind = Kind("check", "Check", ("question", "questions"), plan, None, lane="'model'", run_async=ask,
                    endpoint=lambda db, job_no, ordinal: endpoint, deadline=180)
        jobs = Jobs(catalogue, [kind], lambda: speed[0])
        jobs.start_runner()
        done = lambda: jobs.read(number)["counts"].get("done", 0)  # noqa: E731
        try:
            number = jobs.create("check", "Check")
            jobs.wait(number)
            began = time.monotonic()
            jobs.start(number, 1)
            until(lambda: seen["active"] >= min(AGENTS, jobs.slots.limit(endpoint)))
            print(f"{seen['active']} requests at the same time after {time.monotonic() - began:.2f} s")
            speed[0] = Speed(THREADS, FEWER)
            until(lambda: jobs.speed.agents == FEWER and seen["active"] <= FEWER)
            most = 0
            before = done()
            while time.monotonic() - began < 60 and done() < min(ITEMS, before + 15):
                most = max(most, seen["active"])
                time.sleep(0.005)
            print(f"Lowered to {FEWER} agents: at most {most} at the same time, {done()} of {ITEMS} done")
            asked = time.monotonic()
            jobs.stop(number)
            until(lambda: not jobs.running)
            kept = done()
            print(f"Stop: all requests ended after {time.monotonic() - asked:.2f} s, {kept} answers kept")
            sent = seen["calls"]
            time.sleep(1)
            print(f"Nothing sent while stopped: {seen['calls'] == sent}")
            speed[0] = Speed(THREADS, AGENTS)
            jobs.resume(number)
            state = jobs.wait(number, seconds=300)
            counts = jobs.read(number)["counts"]
            print(f"Resume: {state}, {counts}, {seen['calls'] - sent} requests for the {ITEMS - kept} that were left")
            print(f"In all {time.monotonic() - began:.1f} s, {seen['calls']} requests of {seen['seconds'] / seen['calls']:.1f} s, "
                  f"{seen['refused']} refused, {seen['wrong']} wrong answers, at most {seen['most']} at the same time "
                  f"and {seen['threads']} threads of jobs")
            return 0 if state == "done" and not seen["wrong"] else 1
        finally:
            jobs.close()
            catalogue.close()


if __name__ == "__main__":
    sys.exit(main())
