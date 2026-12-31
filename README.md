# CoWrite

A text editor where many people write in one document at the same time. Changes made offline are kept and merged when the connection comes back. The merge engine (a CRDT) is written from scratch, without a library such as Yjs.

![Two people in one document](docs/editor.png)

## Results

Load test: 200 simulated people in 20 documents, spread over two server processes, on one laptop.

| | |
|---|---|
| Edits sent in 20 seconds | 8,159 |
| Edits delivered to other people | 73,431 |
| **People with a missing or repeated edit** | **0** |
| Delay, median | 1.4 ms |
| Delay, 95th percentile | 1.8 ms |
| Delay, longest | 7.3 ms |

There is no network between the machines in this test, so real delays will be longer.

## How it works

- **Merging (`web/src/crdt.ts`).** Every character has its own id and remembers the character it was typed after. Copies that have seen the same edits hold the same text, in whatever order the edits arrived and even if some arrived twice.
- **Offline work (`web/src/sync.ts`).** Edits show at once and wait in a list until the server confirms them. After a reconnect they are sent again, and the server ignores repeats.
- **Server (`server/app.py`).** Gives each edit the next number in its document and saves it in PostgreSQL. A returning person only gets what they missed.
- **Several servers.** Servers tell each other about new edits with PostgreSQL `LISTEN/NOTIFY`, so people on different servers can share a document.
- **Two links per document.** One can edit, the other can only read. The server checks this, not the page.

## Run it

Needs Python 3.12+, Node 20+ and PostgreSQL. With Docker:

```
docker run -d --name cowrite-db -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=cowrite -p 127.0.0.1:5544:5432 postgres:17
pip install -r requirements.txt
(cd web && npm install && npm run build)

export DATABASE_URL=postgresql://postgres@127.0.0.1:5544/cowrite
uvicorn server.app:app --port 8100     # open http://127.0.0.1:8100
```

## Tests

```
(cd web && npm test)          # merge engine: 3,000+ random runs with shuffled and repeated edits
playwright install chromium
pytest                        # 10 server tests and 3 tests in real browsers
python tests/load_test.py     # the load test above
```

The browser tests include one that stops the server, lets two people keep writing, starts it again, and checks that both texts are kept on both screens.

## Limits

- Plain text only, without bold, headings or images.
- Deleted characters stay in memory as markers, and the full history is replayed when a document opens. Very long documents will open slowly.
- Anyone with the link can open the document. There are no user accounts.
- Unsent changes are kept in the open tab. If the tab is closed while offline, they are lost.
