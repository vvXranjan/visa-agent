"""The MCP server, tested through a real MCP client: in memory, over stdio, and over HTTP at /mcp."""
import json
import sys
from datetime import date, timedelta

import pytest

from mcp.client import Client
from visa_agent import samples
from visa_agent.mcp_server import mcp

pytestmark = pytest.mark.anyio
SOON = date.today() + timedelta(days=75)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    async with Client(mcp, raise_exceptions=False) as c:
        yield c


async def call(client, name, args):
    r = await client.call_tool(name, args)
    assert not r.is_error, r.content[0].text if r.content else r
    return r.structured_content


async def test_tools_are_listed_read_only_with_schemas(client):
    tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {"list_destinations", "check_visa", "get_checklist", "plan_dates", "explain_rule",
                          "verify_passport_strip", "analyze_bank_statement"}
    for t in tools.values():
        assert t.annotations.read_only_hint is True and t.description and t.output_schema
    trip = tools["check_visa"].input_schema["$defs"]["TripIn"]
    assert {"stops", "depart", "return_date"} <= set(trip["required"])


async def test_check_visa_schengen_main_destination_with_sources(client):
    out = await call(client, "check_visa", {"trip": {
        "stops": [{"country": "France", "nights": 2}, {"country": "IT", "nights": 5}],
        "depart": SOON.isoformat(), "return_date": (SOON + timedelta(days=7)).isoformat(), "employment": "salaried"}})
    v = out["visas"][0]
    assert v["destination"] == "SCHENGEN" and v["apply_to"] == "IT"
    assert {"amount": 90.0, "currency": "EUR"}.items() <= v["fees"][0].items()
    assert v["sources"][0]["official"] is True and v["rule_status"] == "draft" and out["draft_rules_used"]
    assert v["apply_by"] and v["documents"] and "Only the consulate decides" in out["disclaimer"]


async def test_unconfirmed_fee_is_null_not_guessed(client):
    out = await call(client, "check_visa", {"trip": {"stops": [{"country": "Vietnam", "nights": 6}],
                                                     "depart": SOON.isoformat(), "return_date": (SOON + timedelta(days=6)).isoformat()}})
    assert all(f["amount"] is None for f in out["visas"][0]["fees"])


async def test_unsupported_country_goes_to_expert(client):
    out = await call(client, "check_visa", {"trip": {"stops": [{"country": "Thailand", "nights": 6}],
                                                     "depart": SOON.isoformat(), "return_date": (SOON + timedelta(days=6)).isoformat()}})
    assert out["verdict"] == "needs_expert" and out["unsupported"] == ["TH"]


async def test_bad_input_is_a_clear_tool_error(client):
    r = await client.call_tool("check_visa", {"trip": {"stops": [{"country": "Narnia", "nights": 3}],
                                                       "depart": SOON.isoformat(), "return_date": SOON.isoformat()}})
    assert r.is_error and "Unknown country" in r.content[0].text
    r = await client.call_tool("check_visa", {"trip": {"stops": [{"country": "FR", "nights": 3}],
                                                       "depart": SOON.isoformat(), "return_date": (SOON - timedelta(days=2)).isoformat()}})
    assert r.is_error and "before depart" in r.content[0].text


async def test_checklist_depends_on_job(client):
    salaried = (await call(client, "get_checklist", {"country": "FR", "employment": "salaried"}))["result"][0]["documents"]
    student = (await call(client, "get_checklist", {"country": "FR", "employment": "student"}))["result"][0]["documents"]
    assert any("salary" in d.lower() for d in salaried) and not any("salary" in d.lower() for d in student)


async def test_plan_dates_warns_about_us_waits(client):
    out = (await call(client, "plan_dates", {"country": "United States", "depart": SOON.isoformat(), "nights": 10}))["result"][0]
    assert "no_slot_before_departure" in {w["code"] for w in out["warnings"]}


async def test_explain_rule_maps_a_schengen_country(client):
    out = await call(client, "explain_rule", {"country": "Italy"})
    assert out["destination"] == "SCHENGEN" and out["options"] and out["sources"]
    assert out["passport_valid_months_after_return"] == 3


async def test_verify_passport_strip(client):
    l1, l2 = samples.mrz_lines("SHARMA", "RAHUL KUMAR", "Z1234567", date(1992, 3, 15), date(2031, 1, 10))
    ok = await call(client, "verify_passport_strip", {"line1": l1, "line2": l2})
    assert ok["valid"] and ok["passport_number"] == "Z1234567" and ok["expired"] is False and not ok["repaired"]
    fixed = await call(client, "verify_passport_strip", {"line1": l1, "line2": l2.replace("IND", "1ND")})
    assert fixed["valid"] and fixed["repaired"]
    bad = await call(client, "verify_passport_strip", {"line1": l1, "line2": l2[:3] + "9" + l2[4:]})
    assert bad["valid"] is False and "check digits" in bad["problem"]
    junk = await call(client, "verify_passport_strip", {"line1": "hello", "line2": "world"})
    assert junk["valid"] is False and junk["problem"]


async def test_analyze_bank_statement_finds_parked_funds(client):
    text = "\n".join(samples.statement_lines(end=date.today() - timedelta(days=2), parked=500000))
    out = await call(client, "analyze_bank_statement", {"statement_text": text, "employment": "salaried"})
    assert out["read"] and out["salary_credits"] == 3 and out["large_recent_credits"]
    assert "parked_funds" in {f["code"] for f in out["findings"]}


async def test_list_destinations(client):
    out = (await call(client, "list_destinations", {}))["result"]
    assert {d["code"] for d in out} >= {"SCHENGEN", "GB", "AE", "US", "JP", "VN", "NP", "BT"}
    assert all(d["official_sources"] >= 1 for d in out)


async def test_resources_and_prompt(client):
    uris = {str(r.uri) for r in (await client.list_resources()).resources}
    assert {"visa://rules", "visa://principles"} <= uris
    index = json.loads((await client.read_resource("visa://rules")).contents[0].text)
    gb = next(r for r in index if r["destination"] == "GB")
    text = (await client.read_resource(gb["uri"])).contents[0].text
    assert "id: in-gb" in text and "sources:" in text
    from mcp.shared.exceptions import MCPError
    with pytest.raises(MCPError):
        await client.read_resource("visa://rules/../../etc/passwd")
    with pytest.raises(MCPError):
        await client.read_resource("visa://rules/in-nowhere")
    p = await client.get_prompt("plan_visa", {"trip": "Paris 5 nights in May"})
    assert "check_visa" in p.messages[0].content.text


async def test_stdio_transport_works():
    from mcp.client.stdio import StdioServerParameters
    params = StdioServerParameters(command=sys.executable, args=["-m", "visa_agent.mcp_server"])
    async with Client(params) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        assert "check_visa" in names
        r = await c.call_tool("explain_rule", {"country": "GB"})
        assert r.structured_content["destination"] == "GB"


def test_http_endpoint_on_the_web_app():
    from fastapi.testclient import TestClient
    from visa_agent.api import app
    h = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
    with TestClient(app, base_url="http://localhost:8000") as c:
        r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
        assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "visa-agent"
        r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "explain_rule", "arguments": {"country": "Japan"}}})
        assert r.json()["result"]["structuredContent"]["destination"] == "JP"
        # A different Host (DNS rebinding) is refused when running locally.
        bad = TestClient(app, base_url="http://evil.example")
        assert bad.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"}).status_code == 421
