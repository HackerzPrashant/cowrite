/**
 * Text CRDT (Replicated Growable Array).
 *
 * Every character has a unique id [counter, site] and remembers the character it was typed after.
 * Copies that have seen the same operations, in ANY order and with ANY duplicates, hold the same text.
 * Deleted characters stay as tombstones, so late operations can still find their anchor.
 */
export type Id = readonly [counter: number, site: string];
export type InsertOp = { t: "ins"; id: Id; after: Id | null; ch: string };
export type DeleteOp = { t: "del"; id: Id };
export type Op = InsertOp | DeleteOp;

const key = (id: Id) => `${id[0]}@${id[1]}`;
const newer = (a: Id, b: Id) => a[0] > b[0] || (a[0] === b[0] && a[1] > b[1]);

type Node = { id: Id; ch: string; dead: boolean; next: Node | null };

export class TextCRDT {
  private head: Node = { id: [0, ""], ch: "", dead: true, next: null };
  private nodes = new Map<string, Node>();
  private waiting = new Map<string, Op[]>();
  private clock = 0;

  constructor(readonly site: string) {}

  /** Apply an operation from anywhere. Safe to call twice with the same operation. */
  apply(op: Op): void {
    const ready: Op[] = [op];
    while (ready.length) {
      const o = ready.pop()!;
      const needs = o.t === "ins" ? o.after : o.id;
      if (needs && !this.nodes.has(key(needs))) {
        const list = this.waiting.get(key(needs)) ?? [];
        list.push(o);
        this.waiting.set(key(needs), list);
        continue;
      }
      if (o.t === "del") {
        this.nodes.get(key(o.id))!.dead = true;
        continue;
      }
      const k = key(o.id);
      if (this.nodes.has(k)) continue;
      this.clock = Math.max(this.clock, o.id[0]);
      let left = o.after ? this.nodes.get(key(o.after))! : this.head;
      // Concurrent inserts at one place: the newer id goes first, on every copy.
      while (left.next && newer(left.next.id, o.id)) left = left.next;
      const node: Node = { id: o.id, ch: o.ch, dead: false, next: left.next };
      left.next = node;
      this.nodes.set(k, node);
      const unblocked = this.waiting.get(k);
      if (unblocked) {
        this.waiting.delete(k);
        ready.push(...unblocked);
      }
    }
  }

  /** Replace `remove` characters at `index` with `text`. Returns the operations to send. */
  edit(index: number, remove: number, text: string): Op[] {
    const ops: Op[] = [];
    let left: Node | null = null;
    let seen = 0;
    let node = this.head.next;
    while (node && seen < index) {
      if (!node.dead) {
        seen++;
        left = node;
      }
      node = node.next;
    }
    for (let left_ = remove; node && left_ > 0; node = node.next) {
      if (node.dead) continue;
      ops.push({ t: "del", id: node.id });
      left_--;
    }
    let after: Id | null = left ? left.id : null;
    let c = this.clock;
    for (const ch of text) {
      const id: Id = [++c, this.site];
      ops.push({ t: "ins", id, after, ch });
      after = id;
    }
    ops.forEach((o) => this.apply(o));
    return ops;
  }

  text(): string {
    let s = "";
    for (let n = this.head.next; n; n = n.next) if (!n.dead) s += n.ch;
    return s;
  }

  /** The id of the character left of `index`, so a cursor can follow its text while others type. */
  anchorAt(index: number): Id | null {
    let seen = 0;
    let last: Id | null = null;
    for (let n = this.head.next; n && seen < index; n = n.next)
      if (!n.dead) {
        seen++;
        last = n.id;
      }
    return last;
  }

  indexOf(anchor: Id | null): number {
    if (!anchor) return 0;
    let seen = 0;
    for (let n = this.head.next; n; n = n.next) {
      if (!n.dead) seen++;
      if (n.id[0] === anchor[0] && n.id[1] === anchor[1]) return seen;
    }
    return seen;
  }

  get pending(): number {
    let n = 0;
    this.waiting.forEach((l) => (n += l.length));
    return n;
  }
}

/** Smallest single edit that turns `a` into `b` (what one keystroke or paste does). */
export function diff(a: string, b: string): { index: number; remove: number; text: string } {
  const A = [...a];
  const B = [...b];
  let s = 0;
  while (s < A.length && s < B.length && A[s] === B[s]) s++;
  let e = 0;
  while (e < A.length - s && e < B.length - s && A[A.length - 1 - e] === B[B.length - 1 - e]) e++;
  return { index: s, remove: A.length - s - e, text: B.slice(s, B.length - e).join("") };
}
