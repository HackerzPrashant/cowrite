"""Load test: many people typing in many documents, spread over two server processes.

Measures the time from one person sending an edit to each other person receiving it, and checks
that every person received every edit exactly once and in order.

    python tests/load_test.py --people 200 --docs 20 --seconds 20
"""

import argparse
import asyncio
import json
import random
import statistics
import time

import httpx
import websockets
from conftest import free_port, start_server


async def person(host, token, site, seconds, rate, sent, got):
    async with websockets.connect(f"ws://{host}/ws/{token}?site={site}&name={site}", max_queue=None) as ws:
        seqs = got[site] = []
        lag = []

        async def read():
            async for raw in ws:
                now = time.perf_counter()
                m = json.loads(raw)
                if m["type"] == "ops":
                    seqs.append(m["seq"])
                    if m["site"] != site:
                        lag.append(now - sent[m["bid"]])

        reader = asyncio.create_task(read())
        await asyncio.sleep(1 + random.random())
        end = time.perf_counter() + seconds
        n = 0
        while time.perf_counter() < end:
            n += 1
            bid = f"{site}:{n}"
            after = [n - 1, site] if n > 1 else None
            sent[bid] = time.perf_counter()
            await ws.send(json.dumps({"type": "ops", "bid": bid, "ops": [{"t": "ins", "id": [n, site], "after": after, "ch": "x"}]}))
            await asyncio.sleep(random.expovariate(rate))
        await asyncio.sleep(4)
        reader.cancel()
        return n, lag


async def main(a):
    ports = [free_port(), free_port()]
    servers = [start_server(p) for p in ports]
    try:
        hosts = [f"127.0.0.1:{p}" for p in ports]
        docs = [httpx.post(f"http://{hosts[0]}/api/docs", json={"title": f"Load {i}"}).json()["edit_token"] for i in range(a.docs)]
        sent, got = {}, {}
        res = await asyncio.gather(*(person(hosts[(i // a.docs) % 2], docs[i % a.docs], f"p{i}", a.seconds, a.rate, sent, got) for i in range(a.people)))
    finally:
        for s in servers:
            s.terminate()
    total = [0] * a.docs
    for i, (n, _) in enumerate(res):
        total[i % a.docs] += n
    bad = sum(got[f"p{i}"] != list(range(1, total[i % a.docs] + 1)) for i in range(a.people))
    lag = sorted(x * 1000 for _, ls in res for x in ls)
    pct = lambda q: lag[int(q * (len(lag) - 1))]
    print(json.dumps({
        "people": a.people, "documents": a.docs, "seconds": a.seconds, "edits_sent": sum(total), "edits_per_second": round(sum(total) / a.seconds),
        "edits_delivered": len(lag), "people_with_missing_or_repeated_edits": bad,
        "delay_ms": {"median": round(statistics.median(lag), 1), "p95": round(pct(0.95), 1), "p99": round(pct(0.99), 1), "max": round(lag[-1], 1)},
    }, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--people", type=int, default=200)
    p.add_argument("--docs", type=int, default=20)
    p.add_argument("--seconds", type=float, default=20)
    p.add_argument("--rate", type=float, default=2, help="edits per second per person")
    asyncio.run(main(p.parse_args()))
