import { describe, expect, it } from "vitest";
import { add, empty, type Event } from "./events";

const events: Event[] = [
  { seq: 1, time: "t", kind: "investigation.started", data: { trigger: "Alert HighLatency", model: "claude-haiku-5-5" } },
  { seq: 2, time: "t", kind: "agent.thinking", data: { text: "Check the bank." } },
  { seq: 3, time: "t", kind: "usage", data: { total_cost_usd: 0.001 } },
  { seq: 4, time: "t", kind: "tool.called", data: { id: "a", name: "list_changes", arguments: {} } },
  { seq: 5, time: "t", kind: "tool.called", data: { id: "b", name: "search_logs", arguments: { service: "payments" } } },
  { seq: 6, time: "t", kind: "tool.result", data: { id: "b", summary: "payments logs", text: "<data>...</data>", error: false } },
  { seq: 7, time: "t", kind: "tool.result", data: { id: "a", summary: "Changes", text: "<data>none</data>", error: true } },
  { seq: 8, time: "t", kind: "usage", data: { total_cost_usd: 0.0047 } },
  { seq: 9, time: "t", kind: "report.ready", data: { report: { status: "inconclusive" }, by: "loop", ended: "steps" } },
];

describe("the view of an investigation", () => {
  const view = events.reduce(add, empty);

  it("shows each result under the call that asked for it, whatever order they come in", () => {
    const tools = view.items.filter((item) => item.type === "tool");
    expect(tools.map((item) => item.type === "tool" && [item.name, item.result?.error])).toEqual([
      ["list_changes", true],
      ["search_logs", false],
    ]);
  });

  it("counts steps and keeps the latest total cost", () => {
    expect(view.steps).toBe(2);
    expect(view.costUsd).toBe(0.0047);
  });

  it("knows when the loop wrote the report itself", () => {
    expect([view.report?.status, view.reportBy, view.ended]).toEqual(["inconclusive", "loop", "steps"]);
  });
});
