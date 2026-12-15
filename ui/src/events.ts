// The events an investigation streams (PROJECT.md Appendix D), and how the
// page turns them into what it shows.

export type Kind =
  | "investigation.started"
  | "agent.thinking"
  | "agent.message"
  | "tool.called"
  | "tool.result"
  | "usage"
  | "report.ready"
  | "investigation.failed";

export const KINDS: Kind[] = [
  "investigation.started",
  "agent.thinking",
  "agent.message",
  "tool.called",
  "tool.result",
  "usage",
  "report.ready",
  "investigation.failed",
];

export interface Event {
  seq: number;
  time: string;
  kind: Kind;
  data: Record<string, any>;
}

// One line of the page. A tool call and its result are one item, so each
// result shows under the call that asked for it
export type Item =
  | { type: "started"; seq: number; trigger: string; model: string }
  | { type: "thinking" | "message"; seq: number; text: string }
  | {
      type: "tool";
      seq: number;
      id: string;
      name: string;
      args: Record<string, unknown>;
      result?: { summary: string; text: string; error: boolean; seconds?: number };
    }
  | { type: "failed"; seq: number; reason: string };

export interface View {
  items: Item[];
  steps: number;
  costUsd: number;
  report?: Record<string, any>;
  reportBy?: string;
  ended?: string;
}

export const empty: View = { items: [], steps: 0, costUsd: 0 };

// Adds one event to the view. Events arrive in order, at most once each
// (their sequence numbers), so a replayed list gives the same view as a live one
export function add(view: View, event: Event): View {
  const { data, seq } = event;
  switch (event.kind) {
    case "investigation.started":
      return { ...view, items: [...view.items, { type: "started", seq, trigger: data.trigger, model: data.model }] };
    case "agent.thinking":
      return { ...view, items: [...view.items, { type: "thinking", seq, text: data.text }] };
    case "agent.message":
      return { ...view, items: [...view.items, { type: "message", seq, text: data.text }] };
    case "tool.called":
      return {
        ...view,
        items: [...view.items, { type: "tool", seq, id: data.id, name: data.name, args: data.arguments }],
      };
    case "tool.result":
      return {
        ...view,
        items: view.items.map((item) =>
          item.type === "tool" && item.id === data.id
            ? { ...item, result: { summary: data.summary ?? "", text: data.text, error: data.error, seconds: data.seconds } }
            : item,
        ),
      };
    case "usage":
      return { ...view, steps: view.steps + 1, costUsd: data.total_cost_usd ?? view.costUsd };
    case "report.ready":
      return { ...view, report: data.report, reportBy: data.by, ended: data.ended };
    case "investigation.failed":
      return { ...view, items: [...view.items, { type: "failed", seq, reason: data.reason }] };
  }
}
