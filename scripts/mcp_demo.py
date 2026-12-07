"""Talk to the Visa Agent MCP server like an AI assistant would.

    python scripts/mcp_demo.py                          # starts the server over stdio
    python scripts/mcp_demo.py http://127.0.0.1:8000/mcp  # or a running web app / Vercel URL
"""
import asyncio
import sys
from datetime import date, timedelta

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters


async def main(target):
    server = target or StdioServerParameters(command=sys.executable, args=["-m", "visa_agent.mcp_server"])
    async with Client(server) as c:
        tools = (await c.list_tools()).tools
        print("Tools:", ", ".join(t.name for t in tools))
        d = date.today() + timedelta(days=70)
        trip = {"stops": [{"country": "France", "nights": 3}, {"country": "Italy", "nights": 5}],
                "depart": d.isoformat(), "return_date": (d + timedelta(days=8)).isoformat(),
                "purpose": "tourism", "employment": "salaried", "age": 31}
        plan = (await c.call_tool("check_visa", {"trip": trip})).structured_content
        print(f"\nParis 3 + Rome 5, leaving {d:%d %b %Y}: {plan['verdict']} - {plan['verdict_meaning']}")
        for v in plan["visas"]:
            fees = ", ".join(f"{f['label']}: {f['amount']:g} {f['currency']}" if f["amount"] is not None
                             else f"{f['label']}: not confirmed" for f in v["fees"])
            print(f"  {v['visa']} - apply to {v['apply_to']} via {v['channel'].split(';')[0]}")
            print(f"  Fees: {fees}")
            print(f"  Apply between {v['apply_from']} and {v['apply_by']}; decision by {v['decision_expected_by']}")
            print(f"  {len(v['documents'])} documents; rule {v['rule_version']} ({v['rule_status']})")
            print(f"  Source: {v['sources'][0]['title']} ({'official' if v['sources'][0]['official'] else 'secondary'})")
        for w in plan["warnings"]:
            print(f"  [{w['severity']}] {w['message']}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None))
