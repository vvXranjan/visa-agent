"""Load test: many customers at once, each doing a full journey.

    python scripts/load_test.py --base http://127.0.0.1:8000 --users 60

Each virtual customer answers every question, consents, uploads three documents
and polls for updates, from its own IP (x-real-ip), like real phones would.
Prints error count and latency percentiles per endpoint.
"""
import argparse
import asyncio
import time
import uuid
from collections import defaultdict

import httpx

ANSWERS = ["NEW", "France 5, Switzerland 3", "10 Feb 2027 to 18 Feb 2027", "1", "1", "34",
           "10 Mar 2019 and 9 Mar 2029", "0", "no", "START", "AGREE"]
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


async def customer(client, n, stats, errors):
    uid = f"web-load-{uuid.uuid4().hex[:12]}"
    headers = {"x-real-ip": f"10.0.{n // 250}.{n % 250}"}

    async def call(name, coro):
        t = time.perf_counter()
        try:
            r = await coro
            stats[name].append(time.perf_counter() - t)
            if r.status_code >= 400:
                errors[f"{name} {r.status_code}"] += 1
            return r
        except Exception as e:
            errors[f"{name} {type(e).__name__}"] += 1

    await call("GET /", client.get("/", headers=headers))
    await call("GET /destinations", client.get("/destinations", headers=headers))
    for text in ANSWERS:
        await call("POST /chat", client.post("/chat", json={"user_id": uid, "text": text}, headers=headers))
    for doc in ["bank_statement", "itr", "insurance"]:
        await call("POST /upload", client.post("/upload", data={"user_id": uid, "doc_id": doc},
                                               files={"file": (f"{doc}.pdf", PDF, "application/pdf")}, headers=headers))
    for _ in range(5):
        await call("GET /updates", client.get("/updates", params={"user_id": uid}, headers=headers))


async def main(base, users):
    stats, errors = defaultdict(list), defaultdict(int)
    limits = httpx.Limits(max_connections=users, max_keepalive_connections=users)
    async with httpx.AsyncClient(base_url=base, timeout=30, limits=limits) as client:
        t = time.perf_counter()
        await asyncio.gather(*(customer(client, i, stats, errors) for i in range(users)))
        wall = time.perf_counter() - t
    total = sum(len(v) for v in stats.values())
    print(f"{users} customers, {total} requests in {wall:.1f}s ({total / wall:.0f} req/s)")
    for name, xs in sorted(stats.items()):
        xs = sorted(xs)

        def pct(q, xs=xs):
            return xs[min(len(xs) - 1, int(q * len(xs)))] * 1000
        print(f"  {name:18} n={len(xs):5}  p50={pct(.5):6.0f} ms  p95={pct(.95):6.0f} ms  max={xs[-1] * 1000:6.0f} ms")
    print("errors:", dict(errors) or "none")
    return 1 if errors else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=60)
    a = ap.parse_args()
    raise SystemExit(asyncio.run(main(a.base, a.users)))
