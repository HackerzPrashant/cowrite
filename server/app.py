"""CoWrite server: orders edits, stores them in PostgreSQL and passes them to everyone on the document.

Edits reach other people through PostgreSQL LISTEN/NOTIFY, not process memory, so several copies
of this server can run side by side and still serve the same document.
"""

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

DSN = os.environ.get("DATABASE_URL", "postgresql://localhost:5544/cowrite")
HERE = Path(__file__).parent
WEB = HERE.parent / "web" / "dist"
MAX_MESSAGE = 1_000_000

Site = Annotated[str, Field(min_length=1, max_length=40)]
Id = tuple[Annotated[int, Field(ge=1, le=2**53)], Site]


class Insert(BaseModel):
    t: Literal["ins"]
    id: Id
    after: Id | None
    ch: Annotated[str, Field(min_length=1, max_length=2)]


class Delete(BaseModel):
    t: Literal["del"]
    id: Id


class Edit(BaseModel):
    type: Literal["ops"]
    bid: Annotated[str, Field(min_length=1, max_length=80)]
    ops: Annotated[list[Annotated[Insert | Delete, Field(discriminator="t")]], Field(min_length=1, max_length=20_000)]


class Cursor(BaseModel):
    type: Literal["cursor"]
    at: Id | None


Message = TypeAdapter(Annotated[Edit | Cursor, Field(discriminator="type")])


class NewDoc(BaseModel):
    title: Annotated[str, Field(min_length=1, max_length=120)]


class Client:
    def __init__(self, ws: WebSocket, site: str, name: str, seq: int):
        self.ws, self.site, self.name, self.seq = ws, site, name, seq
        self.at: Id | None = None
        self.queue: asyncio.Queue[tuple[int, str]] = asyncio.Queue(maxsize=5000)

    def push(self, msg: str, seq: int = 0) -> None:
        try:
            self.queue.put_nowait((seq, msg))
        except asyncio.QueueFull:  # too slow: drop the connection, it will reconnect and catch up
            asyncio.ensure_future(self.ws.close(code=1013))

    async def write(self, head: int) -> None:
        """Send queued messages. Say "synced" once everything saved before joining has been sent."""
        synced, sent = False, self.seq
        while True:
            if not synced and sent >= head:
                await self.ws.send_text(json.dumps({"type": "synced", "seq": head}))
                synced = True
            seq, msg = await self.queue.get()
            await self.ws.send_text(msg)
            sent = max(sent, seq)


class Room:
    """People on one document on this server process."""

    def __init__(self, doc_id: int):
        self.doc_id = doc_id
        self.clients: set[Client] = set()
        self.wake = asyncio.Event()
        self.task: asyncio.Task | None = None

    def tell_peers(self) -> None:
        peers = [{"site": c.site, "name": c.name, "at": c.at} for c in self.clients]
        msg = json.dumps({"type": "peers", "peers": peers})
        for c in self.clients:
            c.push(msg)


class Hub:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool
        self.rooms: dict[int, Room] = {}

    async def listen(self) -> None:
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as con:
                    await con.execute("LISTEN doc_changed")
                    for room in self.rooms.values():  # catch up on anything missed while not listening
                        room.wake.set()
                    async for n in con.notifies():
                        if room := self.rooms.get(int(n.payload)):
                            room.wake.set()
            except psycopg.OperationalError:
                await asyncio.sleep(1)

    def join(self, doc_id: int, client: Client) -> Room:
        room = self.rooms.get(doc_id)
        if room is None:
            room = self.rooms[doc_id] = Room(doc_id)
            room.task = asyncio.create_task(self.pump(room))
        room.clients.add(client)
        room.wake.set()
        room.tell_peers()
        return room

    def leave(self, room: Room, client: Client) -> None:
        room.clients.discard(client)
        room.tell_peers()
        if not room.clients:
            room.task.cancel()
            self.rooms.pop(room.doc_id, None)

    async def pump(self, room: Room) -> None:
        """Send each client the batches it has not seen, in order. One query serves the whole room."""
        while True:
            await room.wake.wait()
            room.wake.clear()
            since = min((c.seq for c in room.clients), default=0)
            async with self.pool.connection() as con:
                cur = await con.execute(
                    "SELECT seq, bid, site, ops::text FROM batches WHERE doc_id = %s AND seq > %s ORDER BY seq LIMIT 2000",
                    (room.doc_id, since),
                )
                rows = await cur.fetchall()
            for seq, bid, site, ops in rows:
                msg = f'{{"type":"ops","seq":{seq},"bid":{json.dumps(bid)},"site":{json.dumps(site)},"ops":{ops}}}'
                for c in room.clients:
                    if c.seq < seq:
                        c.seq = seq
                        c.push(msg, seq)
            if len(rows) == 2000:
                room.wake.set()


async def save(pool: AsyncConnectionPool, doc_id: int, site: str, edit: Edit) -> None:
    """Give the batch the next number in its document. A repeated batch changes nothing."""
    ops = Jsonb([o.model_dump() for o in edit.ops])
    async with pool.connection() as con, con.transaction():
        await con.execute("SELECT 1 FROM docs WHERE id = %s FOR UPDATE", (doc_id,))
        cur = await con.execute(
            "INSERT INTO batches (doc_id, seq, bid, site, ops) "
            "SELECT id, head + 1, %s, %s, %s FROM docs WHERE id = %s ON CONFLICT (doc_id, bid) DO NOTHING RETURNING seq",
            (edit.bid, site, ops, doc_id),
        )
        if row := await cur.fetchone():
            await con.execute("UPDATE docs SET head = %s WHERE id = %s", (row[0], doc_id))
            await con.execute("SELECT pg_notify('doc_changed', %s)", (str(doc_id),))


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncConnectionPool(DSN, min_size=4, max_size=16) as pool:
        async with pool.connection() as con:
            await con.execute("SELECT pg_advisory_xact_lock(1)")
            await con.execute((HERE / "schema.sql").read_text())
        app.state.hub = Hub(pool)
        listener = asyncio.create_task(app.state.hub.listen())
        yield
        listener.cancel()


app = FastAPI(title="CoWrite", lifespan=lifespan)


def get_pool(request: Request) -> AsyncConnectionPool:
    return request.app.state.hub.pool


Pool = Annotated[AsyncConnectionPool, Depends(get_pool)]


async def find(pool: AsyncConnectionPool, token: str):
    async with pool.connection() as con:
        cur = await con.execute(
            "SELECT id, title, edit_token, view_token, edit_token = %s FROM docs WHERE edit_token = %s OR view_token = %s",
            (token, token, token),
        )
        return await cur.fetchone()


@app.post("/api/docs", status_code=201)
async def create_doc(new: NewDoc, pool: Pool) -> dict:
    edit, view = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    async with pool.connection() as con:
        await con.execute("INSERT INTO docs (title, edit_token, view_token) VALUES (%s, %s, %s)", (new.title, edit, view))
    return {"title": new.title, "edit_token": edit, "view_token": view}


@app.get("/api/docs/{token}")
async def get_doc(token: str, pool: Pool) -> dict:
    row = await find(pool, token)
    if not row:
        raise HTTPException(404, "No document has this link.")
    _, title, edit, view, can_edit = row
    return {"title": title, "can_edit": can_edit, "view_token": view, "edit_token": edit if can_edit else None}


@app.websocket("/ws/{token}")
async def edit_live(ws: WebSocket, token: str, site: str, name: str = "Guest", since: int = 0):
    hub: Hub = ws.app.state.hub
    row = await find(hub.pool, token)
    await ws.accept()
    if not row or not 1 <= len(site) <= 40:
        await ws.close(code=4404)
        return
    doc_id, can_edit = row[0], row[4]
    async with hub.pool.connection() as con:
        head = (await (await con.execute("SELECT head FROM docs WHERE id = %s", (doc_id,))).fetchone())[0]
    me = Client(ws, site, name[:40] or "Guest", max(0, since))
    writer = asyncio.create_task(me.write(head))
    room = hub.join(doc_id, me)
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw) > MAX_MESSAGE:
                await ws.close(code=1009)
                break
            msg = Message.validate_json(raw)
            if isinstance(msg, Cursor):
                me.at = msg.at
                room.tell_peers()
            elif can_edit:
                await save(hub.pool, doc_id, site, msg)
            else:
                await ws.close(code=4403)
                break
    except WebSocketDisconnect:
        pass
    except ValidationError:
        await ws.close(code=1007)
    finally:
        writer.cancel()
        hub.leave(room, me)


if WEB.exists():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> FileResponse:
        return FileResponse(WEB / "index.html")
