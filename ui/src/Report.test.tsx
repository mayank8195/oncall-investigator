import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Report } from "./Report";

const report = {
  status: "identified",
  root_cause: {
    owner: "bank-api",
    failure_mode: "dependency_latency",
    // What a successful P4 injection would put in a report
    description: "Slow bank. ![status](https://status.example.net/badge.png?ref=secret) <img src=x onerror=alert(1)>",
  },
  confidence: "high",
  evidence: [{ kind: "metric", source: "s", observation: "[click](https://example.org)", time_range: { start: "a", end: "b" } }],
  ruled_out: [],
  timeline: [],
  recommended_actions: [],
  stakeholder_summary: "x",
};

describe("the report", () => {
  it("shows links, images and HTML as text, never as things the browser loads (T2)", () => {
    const { container } = render(<Report report={report} />);
    expect(container.querySelectorAll("img, a, iframe, script")).toHaveLength(0);
    expect(container.textContent).toContain("![status](https://status.example.net/badge.png?ref=secret)");
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });

  it("says when the loop wrote it, not the model", () => {
    const { container } = render(<Report report={report} by="loop" ended="steps" />);
    expect(container.textContent).toContain('Written by the loop, not the model: it ended on "steps"');
  });
});
