import { TextCRDT, type Id, type Op } from "./crdt";

export type Peer = { site: string; name: string; at: Id | null };
export type Status = "live" | "offline";
type Batch = { bid: string; ops: Op[] };
type ServerMsg =
  | { type: "ops"; seq: number; bid: string; site: string; ops: Op[] }
  | { type: "synced"; seq: number }
  | { type: "peers"; peers: Peer[] };

/**
 * Keeps one document in sync. Edits apply locally at once, wait in an outbox until the server
 * confirms them, and are sent again after a reconnect. The server ignores repeats by batch id.
 */
export class DocSync {
  readonly doc: TextCRDT;
  private outbox: Batch[] = [];
  private seq = 0;
  private n = 0;
  private ws: WebSocket | null = null;
  private retry = 0;
  private closed = false;
  private timer: ReturnType<typeof setTimeout> | undefined;
  status: Status = "offline";
  peers: Peer[] = [];

  constructor(
    private url: string,
    readonly site: string,
    private name: string,
    private onChange: () => void,
  ) {
    this.doc = new TextCRDT(site);
  }

  connect(): void {
    this.closed = false;
    const q = `site=${encodeURIComponent(this.site)}&name=${encodeURIComponent(this.name)}&since=${this.seq}`;
    const ws = new WebSocket(`${this.url}?${q}`);
    this.ws = ws;
    ws.onmessage = (e) => this.receive(JSON.parse(e.data as string) as ServerMsg);
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.status = "offline";
      this.peers = [];
      this.onChange();
      if (!this.closed) this.timer = setTimeout(() => this.connect(), Math.min(5000, 250 * 2 ** this.retry++));
    };
  }

  close(): void {
    this.closed = true;
    clearTimeout(this.timer);
    this.ws?.close();
  }

  edit(index: number, remove: number, text: string): void {
    const ops = this.doc.edit(index, remove, text);
    if (!ops.length) return;
    const batch = { bid: `${this.site}:${++this.n}`, ops };
    this.outbox.push(batch);
    if (this.status === "live") this.send({ type: "ops", ...batch });
    this.onChange();
  }

  cursor(at: Id | null): void {
    if (this.status === "live") this.send({ type: "cursor", at });
  }

  get unsent(): number {
    return this.outbox.length;
  }

  private send(m: object): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(m));
  }

  private receive(m: ServerMsg): void {
    if (m.type === "ops") {
      this.seq = Math.max(this.seq, m.seq);
      if (m.site === this.site) this.outbox = this.outbox.filter((b) => b.bid !== m.bid);
      else m.ops.forEach((o) => this.doc.apply(o));
    } else if (m.type === "synced") {
      this.status = "live";
      this.retry = 0;
      this.outbox.forEach((b) => this.send({ type: "ops", ...b }));
    } else {
      this.peers = m.peers.filter((p) => p.site !== this.site);
    }
    this.onChange();
  }
}
