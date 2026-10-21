export type ReviewCase = { id: string; input: string; reference?: string };
export type ReviewOp = { op: "keep" | "drop" | "edit"; id: string; input?: string; reference?: string };

export function applyReview(cases: ReviewCase[], operations: ReviewOp[]): ReviewCase[] {
  let next = cases.slice();
  for (const op of operations) {
    if (op.op === "keep") continue;
    if (!next.some((item) => item.id === op.id)) throw new Error(`unknown case ${op.id}`);
    if (op.op === "drop") {
      next = next.filter((item) => item.id !== op.id);
    } else {
      next = next.map((item) =>
        item.id === op.id ? { ...item, input: op.input ?? item.input, reference: op.reference ?? item.reference } : item,
      );
    }
  }
  if (next.length === 0) throw new Error("refusing to drop every case");
  return next;
}
