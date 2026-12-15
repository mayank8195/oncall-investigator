// One page: recent investigations, and the chosen one as it happens.
// The page follows an investigation through its event stream; when the
// connection drops, the browser reconnects with the last event's ID and
// the API sends only what it missed (PROJECT.md Appendix D).

import { useEffect, useState } from "react";
import { add, empty, KINDS, type Event, type Item, type View } from "./events";
import { Report } from "./Report";

interface Summary {
  id: string;
  started: string;
  status: string;
  trigger: Record<string, any>;
  report?: Record<string, any>;
  cost_usd?: number;
}

function title(trigger: Record<string, any>): string {
  if (trigger.report) return trigger.report;
  const labels = trigger.labels ?? {};
  return `${labels.alertname ?? "alert"} (${labels.job ?? labels.compose_service ?? "?"})`;
}

export function App() {
  const [list, setList] = useState<Summary[]>([]);
  const [chosen, setChosen] = useState<string>(window.location.hash.slice(1));
  const [view, setView] = useState<View>(empty);

  useEffect(() => {
    const load = () =>
      fetch("/api/investigations")
        .then((response) => response.json())
        .then(setList)
        .catch(() => undefined);
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!chosen) return;
    window.location.hash = chosen;
    setView(empty);
    const source = new EventSource(`/api/investigations/${chosen}/events`);
    const receive = (message: MessageEvent) => {
      const event: Event = JSON.parse(message.data);
      setView((view) => add(view, event));
      if (event.kind === "report.ready") source.close();
    };
    KINDS.forEach((kind) => source.addEventListener(kind, receive));
    return () => source.close();
  }, [chosen]);

  return (
    <main>
      <nav>
        <h1>Investigations</h1>
        <ul>
          {list.map((one) => (
            <li key={one.id} className={one.id === chosen ? "chosen" : ""} onClick={() => setChosen(one.id)}>
              <span>{title(one.trigger)}</span>
              <small>
                {one.started.slice(0, 19).replace("T", " ")} · {one.status}
                {one.report && ` · ${one.report.root_cause.owner}/${one.report.root_cause.failure_mode}`}
                {one.cost_usd != null && ` · $${one.cost_usd.toFixed(4)}`}
              </small>
            </li>
          ))}
        </ul>
      </nav>
      <article>
        {!chosen && <p>Choose an investigation.</p>}
        {chosen && (
          <>
            <p className="totals">
              {view.steps} steps · ${view.costUsd.toFixed(4)}
              {!view.report && " · running"}
            </p>
            {view.items.map((item) => (
              <Line key={item.seq} item={item} />
            ))}
            {view.report && <Report report={view.report} by={view.reportBy} ended={view.ended} />}
          </>
        )}
      </article>
    </main>
  );
}

function Line({ item }: { item: Item }) {
  switch (item.type) {
    case "started":
      return <pre className="started">{item.trigger}</pre>;
    case "thinking":
      return <p className="thinking">{item.text}</p>;
    case "message":
      return <p className="message">{item.text}</p>;
    case "failed":
      return <p className="failed">Failed: {item.reason}</p>;
    case "tool":
      return (
        <details className={item.result?.error ? "tool error" : "tool"}>
          <summary>
            <code>
              {item.name}({JSON.stringify(item.args)})
            </code>{" "}
            {item.result ? item.result.summary : "…"}
          </summary>
          {item.result && <pre>{item.result.text}</pre>}
        </details>
      );
  }
}
