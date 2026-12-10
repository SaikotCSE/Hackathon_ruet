"""Replay a night file (Night_Watch_Night_0.json format) against a running service.

Usage: python tests/replay.py BASE_URL NIGHT.json [NIGHT2.json ...]

"seq" deliveries are sent one by one; each "ooo" block is sent concurrently in
the wave's order with a small stagger, like the grader. Every response is
compared with the expected status and body (explanation is ignored).
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def diff(expected_status: int, expected: dict, status: int, got: dict) -> list[str]:
    out = []
    if status != expected_status:
        out.append(f"status {status} != {expected_status}")
    if "error" in expected:
        if got.get("error") != expected["error"]:
            out.append(f"error {got.get('error')} != {expected['error']}")
        return out
    for k in GRADED:
        if k in expected and got.get(k) != expected[k]:
            out.append(f"{k}: {got.get(k)!r} != {expected[k]!r}")
    for k, v in (expected.get("facts") or {}).items():
        gv = (got.get("facts") or {}).get(k, "<absent>")
        if gv != v or type(gv) is not type(v):
            out.append(f"facts[{k}]: {gv!r} != {v!r}")
    return out


async def send(client: httpx.AsyncClient, base: str, event: dict, delay: float = 0.0):
    if delay:
        await asyncio.sleep(delay)
    t0 = time.monotonic()
    r = await client.post(base + "/decide", content=json.dumps(event, ensure_ascii=False).encode())
    try:
        body = r.json()
    except Exception:
        body = {"_raw": r.text}
    return r.status_code, body, time.monotonic() - t0


async def replay(base: str, path: str) -> int:
    night = json.load(open(path, encoding="utf-8"))
    sid = f"{night.get('night', 'N')}-{uuid.uuid4().hex[:8]}"
    ooo_orders = [w["order"] for w in night.get("waves", []) if w.get("kind") == "ooo"]
    deliveries = night["deliveries"]
    for d in deliveries:
        d["event"]["session_id"] = sid
    fails = 0
    async with httpx.AsyncClient(timeout=15) as client:
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block = d.get("block", 0)
                group = []
                while i < len(deliveries) and deliveries[i].get("wave") == "ooo" \
                        and deliveries[i].get("block", 0) == block:
                    group.append(deliveries[i])
                    i += 1
                order = ooo_orders[block] if block < len(ooo_orders) else [g["event"]["seq"] for g in group]
                by_seq = {g["event"]["seq"]: g for g in group}
                ordered = [by_seq[s] for s in order if s in by_seq]
                results = await asyncio.gather(*[send(client, base, g["event"], 0.03 * j)
                                                 for j, g in enumerate(ordered)])
                pairs = list(zip(ordered, results))
            else:
                pairs = [(d, await send(client, base, d["event"]))]
                i += 1
            for exp, (status, body, dt) in pairs:
                problems = diff(exp["status"], exp["body"], status, body)
                seq = exp["event"]["seq"]
                tag = "OK  " if not problems else "FAIL"
                print(f"{tag} seq={seq:<3} {exp['event']['type']:<16} {status} {dt*1000:7.0f} ms "
                      f"{'; '.join(problems)}")
                fails += bool(problems)
    print(f"{path}: {len(deliveries) - fails}/{len(deliveries)} deliveries match")
    return fails


async def main() -> int:
    base = sys.argv[1].rstrip("/")
    total = 0
    for path in sys.argv[2:]:
        total += await replay(base, path)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
