import asyncio
import json

import httpx
import pytest
import websockets


def ins(n, site, after=None, ch="x"):
    return {"t": "ins", "id": [n, site], "after": after, "ch": ch}


def edit(bid, *ops):
    return json.dumps({"type": "ops", "bid": bid, "ops": list(ops)})


async def join(host, token, site, since=0):
    ws = await websockets.connect(f"ws://{host}/ws/{token}?site={site}&name={site}&since={since}")
    old = []
    while (m := json.loads(await asyncio.wait_for(ws.recv(), 5)))["type"] != "synced":
        if m["type"] == "ops":
            old.append(m)
    return ws, old


async def next_ops(ws, timeout=5):
    while True:
        m = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if m["type"] == "ops":
            return m


def test_edit_reaches_someone_on_another_server(servers, doc):
    async def go():
        a, _ = await join(servers[0], doc["edit_token"], "a")
        b, _ = await join(servers[1], doc["edit_token"], "b")
        await a.send(edit("a:1", ins(1, "a", ch="h")))
        got = await next_ops(b)
        assert (got["seq"], got["site"], got["ops"][0]["ch"]) == (1, "a", "h")
        assert (await next_ops(a))["bid"] == "a:1"  # the sender gets its confirmation
        await a.close(), await b.close()

    asyncio.run(go())


def test_repeated_batch_is_stored_once(servers, doc):
    async def go():
        a, _ = await join(servers[0], doc["edit_token"], "a")
        for _ in range(3):
            await a.send(edit("a:1", ins(1, "a")))
        await a.send(edit("a:2", ins(2, "a", [1, "a"])))
        assert [(await next_ops(a))["seq"] for _ in range(2)] == [1, 2]
        await a.close()
        _, old = await join(servers[1], doc["edit_token"], "b")
        assert [m["bid"] for m in old] == ["a:1", "a:2"]

    asyncio.run(go())


def test_rejoining_sends_only_what_was_missed(servers, doc):
    async def go():
        a, _ = await join(servers[0], doc["edit_token"], "a")
        for n in range(1, 6):
            await a.send(edit(f"a:{n}", ins(n, "a")))
        for _ in range(5):
            await next_ops(a)
        _, old = await join(servers[1], doc["edit_token"], "b", since=3)
        assert [m["seq"] for m in old] == [4, 5]
        await a.close()

    asyncio.run(go())


def test_many_writers_get_numbers_without_gaps(servers, doc):
    async def writer(i):
        ws, _ = await join(servers[i % 2], doc["edit_token"], f"s{i}")
        for n in range(1, 21):
            await ws.send(edit(f"s{i}:{n}", ins(n, f"s{i}")))
        seen = [(await next_ops(ws, 20))["seq"] for _ in range(20 * 10)]
        await ws.close()
        return seen

    async def go():
        for seen in await asyncio.gather(*(writer(i) for i in range(10))):
            assert seen == list(range(1, 201))

    asyncio.run(go())


def test_view_link_cannot_edit(servers, doc):
    async def go():
        v, _ = await join(servers[0], doc["view_token"], "v")
        await v.send(edit("v:1", ins(1, "v")))
        with pytest.raises(websockets.ConnectionClosed) as e:
            while True:
                await asyncio.wait_for(v.recv(), 5)
        assert e.value.rcvd.code == 4403
        _, old = await join(servers[0], doc["edit_token"], "a")
        assert old == []

    asyncio.run(go())


def test_view_link_does_not_reveal_edit_link(servers, doc):
    got = httpx.get(f"http://{servers[0]}/api/docs/{doc['view_token']}").json()
    assert got["can_edit"] is False and got["edit_token"] is None


@pytest.mark.parametrize("bad", ["not json", '{"type":"ops","bid":"a","ops":[]}', '{"type":"ops","bid":"a","ops":[{"t":"ins","id":[0,"a"],"after":null,"ch":"x"}]}'])
def test_bad_message_closes_only_that_connection(servers, doc, bad):
    async def go():
        a, _ = await join(servers[0], doc["edit_token"], "a")
        b, _ = await join(servers[0], doc["edit_token"], "b")
        await a.send(bad)
        with pytest.raises(websockets.ConnectionClosed) as e:
            while True:
                await asyncio.wait_for(a.recv(), 5)
        assert e.value.rcvd.code == 1007
        await b.send(edit("b:1", ins(1, "b")))
        assert (await next_ops(b))["bid"] == "b:1"
        await b.close()

    asyncio.run(go())


def test_unknown_link(servers):
    assert httpx.get(f"http://{servers[0]}/api/docs/nope").status_code == 404
