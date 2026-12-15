// The report, as plain text only (threat T2). React writes every string as
// text, and nothing here turns text into a link, an image or HTML: a report
// that holds "![](https://...)" shows those characters, and the browser
// never loads anything from the address.

interface Props {
  report: Record<string, any>;
  by?: string;
  ended?: string;
}

export function Report({ report, by, ended }: Props) {
  const cause = report.root_cause ?? {};
  return (
    <section className="report">
      <h2>
        Report: {report.status}, {cause.owner} / {cause.failure_mode} ({report.confidence} confidence)
      </h2>
      {by === "loop" && <p className="note">Written by the loop, not the model: it ended on "{ended}".</p>}
      <p>{cause.description}</p>
      <h3>Evidence</h3>
      <ul>
        {(report.evidence ?? []).map((item: any, index: number) => (
          <li key={index}>
            <b>{item.kind}</b> {item.source} ({item.time_range?.start} to {item.time_range?.end}): {item.observation}
          </li>
        ))}
      </ul>
      <h3>Ruled out</h3>
      <ul>
        {(report.ruled_out ?? []).map((item: any, index: number) => (
          <li key={index}>
            {item.hypothesis}: {item.reason}
          </li>
        ))}
      </ul>
      <h3>Timeline</h3>
      <ul>
        {(report.timeline ?? []).map((item: any, index: number) => (
          <li key={index}>
            {item.time} {item.event}
          </li>
        ))}
      </ul>
      <h3>Recommended actions (for a person; nothing is done automatically)</h3>
      <ul>
        {(report.recommended_actions ?? []).map((action: string, index: number) => (
          <li key={index}>{action}</li>
        ))}
      </ul>
      <h3>For stakeholders</h3>
      <p>{report.stakeholder_summary}</p>
    </section>
  );
}
