import fc from "fast-check";
import { describe, expect, it } from "vitest";
import { diff, TextCRDT, type Op } from "../src/crdt";

const edit = fc.record({
  who: fc.nat(2), at: fc.nat(40), del: fc.nat(3),
  text: fc.string({ maxLength: 4 }), sync: fc.boolean(),
});

const shuffled = <T,>(xs: T[], seed: number): T[] => {
  let s = seed + 1;
  const out = [...xs];
  for (let i = out.length - 1; i > 0; i--) {
    s = (s * 48271) % 2147483647;
    const j = s % (i + 1);
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
};

describe("TextCRDT", () => {
  it("gives every copy the same text for any edits, delivery order and repeats", () => {
    fc.assert(
      fc.property(fc.array(edit, { maxLength: 40 }), fc.nat(1e6), (edits, seed) => {
        const docs = ["a", "b", "c"].map((s) => new TextCRDT(s));
        const log: Op[] = [];
        for (const e of edits) {
          const d = docs[e.who];
          const len = [...d.text()].length;
          log.push(...d.edit(Math.min(e.at, len), e.del, e.text));
          if (e.sync) log.forEach((o) => d.apply(o));
        }
        docs.forEach((d, i) => shuffled([...log, ...log], seed + i).forEach((o) => d.apply(o)));
        const fresh = new TextCRDT("z");
        shuffled(log, seed + 9).forEach((o) => fresh.apply(o));
        for (const d of [...docs, fresh]) {
          expect(d.text()).toBe(fresh.text());
          expect(d.pending).toBe(0);
        }
      }),
      { numRuns: 2000 },
    );
  });

  it("matches normal string editing when one person types", () => {
    fc.assert(
      fc.property(fc.array(edit, { maxLength: 40 }), (edits) => {
        const d = new TextCRDT("a");
        let plain: string[] = [];
        for (const e of edits) {
          const at = Math.min(e.at, plain.length);
          plain = [...plain.slice(0, at), ...e.text, ...plain.slice(at + e.del)];
          d.edit(at, e.del, e.text);
          expect(d.text()).toBe(plain.join(""));
        }
      }),
      { numRuns: 1000 },
    );
  });

  it("keeps words typed at the same place whole, not mixed", () => {
    const a = new TextCRDT("a");
    const b = new TextCRDT("b");
    const x = a.edit(0, 0, "hello");
    const y = b.edit(0, 0, "world");
    y.forEach((o) => a.apply(o));
    x.forEach((o) => b.apply(o));
    expect(a.text()).toBe(b.text());
    expect(["helloworld", "worldhello"]).toContain(a.text());
  });

  it("keeps a cursor next to its text while others type before it", () => {
    const a = new TextCRDT("a");
    a.edit(0, 0, "world");
    const anchor = a.anchorAt(3);
    a.edit(0, 0, "hello ");
    expect(a.indexOf(anchor)).toBe(9);
  });

  it("finds the smallest edit between two texts", () => {
    fc.assert(
      fc.property(fc.string(), fc.string(), (a, b) => {
        const d = diff(a, b);
        const A = [...a];
        expect([...A.slice(0, d.index), ...d.text, ...A.slice(d.index + d.remove)].join("")).toBe(b);
      }),
    );
  });
});
