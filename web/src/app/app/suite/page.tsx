import { applyReview } from "@/lib/review";

const sample = [
  { id: "refund-window", input: "What's the refund window for annual plans?" },
  { id: "oos-weather", input: "What's the weather in Denver?" },
];

export default function SuitePage() {
  const kept = applyReview(sample, [{ op: "drop", id: "oos-weather" }]);
  return (
    <>
      <h1>Suite review</h1>
      <p className="muted">
        Keep, drop, or edit cases here. The host commits the result on <code>POST /suite/review</code>. Dropping every
        case is refused.
      </p>
      <div className="card">
        <p>Sample after dropping the out-of-scope case:</p>
        <ul>
          {kept.map((item) => (
            <li key={item.id}>
              <code>{item.id}</code> — {item.input}
            </li>
          ))}
        </ul>
      </div>
    </>
  );
}
