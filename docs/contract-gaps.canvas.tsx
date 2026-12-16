import { Callout, useCanvasState, useHostTheme } from "cursor/canvas";

const gaps = [
  {
    topic: "Pairing and credentials",
    observed: "S256 device pairing, browser approval and revocation, and credential rotation are in source.",
    pending: "Rotation omits scopes, which the generated schema requires. Verify the corrected shape and lost-response handling with disposable devices.",
  },
  {
    topic: "Friends, Crews and worlds",
    observed: "Signed-in browser queries and database permissions govern discovery.",
    pending: "The agent credential has no discovery scope. Desktop can hand off to the web until a scoped contract is agreed.",
  },
  {
    topic: "Command initiation",
    observed: "Owners and admins can enqueue individual operations in the web UI. The host claims and reports them.",
    pending: "v2.2 defines no device-authorized desktop action that can submit work.",
  },
  {
    topic: "One-click start",
    observed: "Prepare, Apply settings and Start are separate operations. Start checks the same saved revision and host.",
    pending: "Agree on a workflow that pins the revision and epoch and halts on edits, expiry, failure or an uncertain result.",
  },
  {
    topic: "Joining and peer authorization",
    observed: "Web world membership and hosting consent are already modeled.",
    pending: "Agree on time-limited peer authorization and a scoped encrypted game path. Verify actual in-game entry on two PCs.",
  },
  {
    topic: "P2P signaling and endpoints",
    observed: "The heartbeat can deliver handover roles and a source fingerprint.",
    pending: "Transport, endpoint discovery, peer identity binding and NAT behavior remain open.",
  },
  {
    topic: "Periodic replicas",
    observed: "The source and accepted handover target can report matching snapshot fingerprints.",
    pending: "Agree on coherent periodic snapshots, verified replica freshness and retention.",
  },
  {
    topic: "Offline-host continuation",
    observed: "Planned handover requires agent-reported stop evidence and a matching replica.",
    pending: "Keep takeover disabled while the former host may still be running. Test partition safety before enabling recovery.",
  },
  {
    topic: "Readiness and player counts",
    observed: "Live status is prelaunch with no public metrics. Agent process and mod reports have separate meanings.",
    pending: "Agree on fresh, authorized game-query readiness and player-count observations.",
  },
  {
    topic: "Release and downloads",
    observed: "The public releases page has no installer or download.",
    pending: "Agree on a signed Windows build, version and compatibility metadata, artifact integrity and the public download link.",
  },
] as const;

export default function ContractGaps() {
  const theme = useHostTheme();
  const [selected, setSelected] = useCanvasState<string>("selected-area", gaps[0].topic);
  const gap = gaps.find((item) => item.topic === selected) ?? gaps[0];

  return (
    <main style={{ maxWidth: 1020, margin: "0 auto", padding: 24, color: theme.text.primary }}>
      <header style={{ marginBottom: 20 }}>
        <h1 style={{ fontSize: 24, margin: "0 0 8px" }}>Sharever Connect v2.2 baseline</h1>
        <p style={{ margin: 0, color: theme.text.secondary }}>
          Production observations and source comparison · 3 December 2026
        </p>
      </header>
      <Callout title="Production API moved to sharever.app" tone="info">
        The Lovable alias redirects. The current production origin answers with contract 2.
        Live checks covered error envelopes. Authenticated success shapes still need verification.
      </Callout>
      <section aria-label="Contract gap explorer" style={{ marginTop: 24, display: "flex", flexWrap: "wrap", gap: 20 }}>
        <nav aria-label="Integration areas" style={{ flex: "1 1 270px", display: "grid", gap: 2 }}>
          {gaps.map((item) => (
            <button
              key={item.topic}
              type="button"
              onClick={() => setSelected(item.topic)}
              aria-pressed={gap.topic === item.topic}
              style={{
                background: gap.topic === item.topic ? theme.fill.secondary : "transparent",
                border: 0,
                borderRadius: 5,
                color: gap.topic === item.topic ? theme.text.primary : theme.text.secondary,
                font: "inherit",
                padding: "8px 10px",
                textAlign: "left",
                cursor: "pointer",
              }}
            >
              {item.topic}
            </button>
          ))}
        </nav>
        <article
          aria-live="polite"
          style={{ flex: "2 1 350px", padding: 16, alignSelf: "start", border: `1px solid ${theme.stroke.secondary}`, borderRadius: 8 }}
        >
          <h2 style={{ fontSize: 18, margin: "0 0 12px" }}>{gap.topic}</h2>
          <p style={{ color: theme.text.secondary, margin: "0 0 16px", lineHeight: 1.5 }}>{gap.observed}</p>
          <p style={{ margin: 0, lineHeight: 1.5 }}>{gap.pending}</p>
        </article>
      </section>
      <footer style={{ borderTop: `1px solid ${theme.stroke.secondary}`, marginTop: 24, paddingTop: 16, color: theme.text.secondary }}>
        <strong style={{ color: theme.text.primary }}>Branch agreement</strong>
        <p style={{ margin: "6px 0 0", lineHeight: 1.5 }}>
          The web wire allowlist stays public only. Desktop hosting stays disabled until matched server
          and retail client builds pass physical testing. Preaquatica remains a separate candidate.
        </p>
      </footer>
    </main>
  );
}
