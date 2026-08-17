// Devkraft FinOps Autopilot — CIO pitch deck (Amnic-style positioning).
// Run: NODE_PATH=$(npm root -g) node build_autopilot_deck.js
const fs = require("fs");
const path = require("path");
const PptxGenJS = require("pptxgenjs");

const LOGO = "image/png;base64," + fs.readFileSync("/Users/karan/Downloads/devkraft_header.png").toString("base64");

// brand
const NAVY = "051c2c", NAVY2 = "0c2f4a";
const CYAN = "00a9e0", GOLD = "f0b323";
const PAPER = "f6f4ee", WHITE = "ffffff";
const INK = "1a1a1a", MUTED = "6b6b6b", HAIRLINE = "d8d8d8";
const OK = "1f6e43", DANGER = "b3261e";
const SERIF = "Georgia", SANS = "Calibri", MONO = "Consolas";

const SW = 10, SH = 5.625;

function chrome(slide, exhibit, title, sub) {
  slide.background = { color: PAPER };
  slide.addImage({ data: LOGO, x: 0.4, y: 0.28, w: 0.9, h: 0.26 });
  slide.addText("Devkraft · FinOps Autopilot", {
    x: SW - 3.5, y: 0.32, w: 3.0, h: 0.22,
    fontFace: SANS, fontSize: 9, color: MUTED, align: "right",
  });
  if (exhibit) {
    slide.addText(exhibit, {
      x: 0.5, y: 0.85, w: 7, h: 0.26,
      fontFace: SANS, fontSize: 10, bold: true, charSpacing: 4,
      color: CYAN, margin: 0,
    });
  }
  slide.addText(title, {
    x: 0.5, y: 1.15, w: 9, h: 0.7,
    fontFace: SERIF, fontSize: 26, bold: true,
    color: NAVY, margin: 0, valign: "top",
  });
  if (sub) {
    slide.addText(sub, {
      x: 0.5, y: 1.92, w: 9, h: 0.4,
      fontFace: SANS, fontSize: 11.5, color: INK, margin: 0,
    });
  }
}
function footer(slide, src) {
  slide.addText(src || "Devkraft Technologies", {
    x: 0.5, y: 5.32, w: 9, h: 0.22,
    fontFace: SANS, fontSize: 8.5, italic: true, color: MUTED, margin: 0,
  });
}
function numMark(slide, x, y, n, opts = {}) {
  const D = opts.d || 0.42;
  slide.addShape("ellipse", { x, y, w: D, h: D, fill: { color: opts.fill || NAVY }, line: { type: "none" } });
  slide.addText(String(n), {
    x, y, w: D, h: D,
    fontFace: SERIF, fontSize: 16, bold: true,
    color: opts.color || GOLD, align: "center", valign: "middle", margin: 0,
  });
}
function card(slide, x, y, w, h, accent) {
  slide.addShape("rect", { x, y, w, h, fill: { color: WHITE }, line: { color: HAIRLINE, width: 0.5 } });
  slide.addShape("rect", { x, y, w: 0.05, h, fill: { color: accent || CYAN }, line: { type: "none" } });
}
function kpiTile(slide, x, y, w, h, label, value, sub) {
  slide.addShape("rect", { x, y, w, h, fill: { color: NAVY }, line: { type: "none" } });
  slide.addText(label, {
    x: x + 0.2, y: y + 0.18, w: w - 0.4, h: 0.3,
    fontFace: SANS, fontSize: 9.5, charSpacing: 3, bold: true, color: CYAN, margin: 0,
  });
  slide.addText(value, {
    x: x + 0.2, y: y + 0.5, w: w - 0.4, h: 0.85,
    fontFace: SERIF, fontSize: 30, bold: true, color: GOLD, margin: 0, valign: "top",
  });
  if (sub) {
    slide.addText(sub, {
      x: x + 0.2, y: y + h - 0.4, w: w - 0.4, h: 0.3,
      fontFace: SANS, fontSize: 9.5, color: WHITE, margin: 0, italic: true,
    });
  }
}
function agentBadge(slide, x, y, letter, accent) {
  const D = 0.55;
  slide.addShape("roundRect", {
    x, y, w: D, h: D, fill: { color: NAVY }, line: { type: "none" }, rectRadius: 0.08,
  });
  slide.addText(letter, {
    x, y, w: D, h: D,
    fontFace: SERIF, fontSize: 22, bold: true, color: accent || GOLD,
    align: "center", valign: "middle", margin: 0,
  });
}

// ----- build -----
const pres = new PptxGenJS();
pres.layout = "LAYOUT_16x9";
pres.author = "Devkraft Technologies";
pres.title = "Devkraft FinOps Autopilot — CIO Pitch";

// === Slide 1: Cover ===
{
  const s = pres.addSlide();
  s.background = { color: NAVY };
  s.addShape("rect", { x: 0, y: 0, w: SW, h: 0.06, fill: { color: GOLD }, line: { type: "none" } });
  s.addImage({ data: LOGO, x: 0.6, y: 0.55, w: 1.5, h: 0.43 });
  s.addText("DEVKRAFT · FINOPS AUTOPILOT", {
    x: 0.6, y: 1.5, w: 9, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 5, bold: true, color: CYAN, margin: 0,
  });
  s.addText("FinOps Autopilot\nfor cloud and AI spend.", {
    x: 0.6, y: 1.85, w: 8.8, h: 1.95,
    fontFace: SERIF, fontSize: 42, bold: true, color: PAPER, margin: 0, valign: "top",
  });
  s.addText("AI agents that simplify cloud cost management across Finance, Engineering, SRE, and the CFO — plus the only autopilot that also governs your AI token spend.", {
    x: 0.6, y: 4.0, w: 8.8, h: 0.85,
    fontFace: SANS, fontSize: 13.5, color: "d3e6ff", margin: 0,
  });
  s.addShape("rect", { x: 0.6, y: 4.92, w: 1.0, h: 0.04, fill: { color: GOLD }, line: { type: "none" } });
  s.addText("Confidential · For client engagement use only", {
    x: 0.6, y: 5.02, w: 8.8, h: 0.4,
    fontFace: SANS, fontSize: 10.5, italic: true, color: MUTED, margin: 0,
  });
}

// === Slide 2: The problem ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 1 · THE PROBLEM",
    "Cloud + AI spend are now the two fastest-growing IT lines — and the least joined-up.",
    "Three structural failures keep the bill out of the team's hands.");

  const items = [
    { n: 1, h: "Tooling fragments by surface, not by team", b: "Cloud cost tools see bills. AI observability tools see tokens. The CFO sees neither. The team that owns the budget can't see what they're spending." },
    { n: 2, h: "Insights die in dashboards", b: "Engineers don't read CFO dashboards. The CFO doesn't read engineering dashboards. Everyone is awake to the cost surface — nobody is fluent in their own data." },
    { n: 3, h: "Recommendations without rationale", b: "Right-sizing tools spit out instance types. They rarely cite the utilization, the variance, the trend, or the engineer who owns the resource. Reading them is full-time work." },
  ];
  let y = 2.45;
  items.forEach((it) => {
    numMark(s, 0.55, y, it.n);
    s.addText(it.h, {
      x: 1.1, y: y - 0.04, w: 5.7, h: 0.4,
      fontFace: SERIF, fontSize: 16, bold: true, color: NAVY, margin: 0,
    });
    s.addText(it.b, {
      x: 1.1, y: y + 0.36, w: 5.7, h: 0.55,
      fontFace: SANS, fontSize: 11, color: INK, margin: 0,
    });
    y += 0.95;
  });

  // stat callout
  s.addShape("rect", { x: 7.05, y: 2.45, w: 2.5, h: 2.4, fill: { color: NAVY }, line: { type: "none" } });
  s.addText("FLEXERA · FORRESTER", {
    x: 7.2, y: 2.6, w: 2.3, h: 0.3,
    fontFace: SANS, fontSize: 9.5, charSpacing: 4, bold: true, color: CYAN, margin: 0,
  });
  s.addText("30%+", {
    x: 7.2, y: 2.95, w: 2.3, h: 1.0,
    fontFace: SERIF, fontSize: 50, bold: true, color: GOLD, margin: 0,
  });
  s.addText("of cloud spend is waste,\nand AI spend is growing\n5× faster than cloud.", {
    x: 7.2, y: 4.0, w: 2.3, h: 0.85,
    fontFace: SANS, fontSize: 10.5, color: PAPER, margin: 0,
  });
  footer(s, "Source: Flexera 2024; Forrester LLM Observability 2025.");
}

// === Slide 3: The autopilot concept ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 2 · THE AUTOPILOT",
    "Five AI agents do the work — your team makes the calls.",
    "Specialised agents continuously diagnose, explain, govern, and report — grounded in real bills, real metrics, real prompts.");

  const agents = [
    { L: "X", n: "X-RAY", t: "30-second health check.\nTop drivers, top fix." },
    { L: "I", n: "INSIGHTS", t: "Persona-tuned narrative.\nCFO, CTO, FinOps, SRE." },
    { L: "G", n: "GOVERN.", t: "Anomalies, budget guardrails,\ntag hygiene." },
    { L: "R", n: "REPORT.", t: "CFO deck, sprint tickets,\n30/60/90 plan." },
    { L: "G+", n: "GATEWAY", t: "AI spend control.\nThe Devkraft-only agent.", accent: true },
  ];
  const cw = 1.78, gap = 0.08, x0 = 0.5, y0 = 2.5, ch = 2.55;
  agents.forEach((a, i) => {
    const x = x0 + i * (cw + gap);
    s.addShape("rect", { x, y: y0, w: cw, h: ch, fill: { color: WHITE }, line: { color: a.accent ? GOLD : HAIRLINE, width: a.accent ? 1.5 : 0.5 } });
    s.addShape("rect", { x, y: y0, w: cw, h: 0.08, fill: { color: a.accent ? GOLD : CYAN }, line: { type: "none" } });
    agentBadge(s, x + 0.18, y0 + 0.25, a.L, a.accent ? GOLD : GOLD);
    s.addText(a.n, {
      x: x + 0.18, y: y0 + 0.95, w: cw - 0.36, h: 0.3,
      fontFace: SANS, fontSize: 12, charSpacing: 3, bold: true, color: NAVY, margin: 0,
    });
    s.addText(a.t, {
      x: x + 0.18, y: y0 + 1.3, w: cw - 0.36, h: ch - 1.4,
      fontFace: SANS, fontSize: 10, color: INK, margin: 0, valign: "top",
    });
  });
  s.addText("Together: a continuous, role-aware control loop over cloud + AI spend.", {
    x: 0.5, y: 5.10, w: 9, h: 0.20,
    fontFace: SANS, fontSize: 10, italic: true, color: MUTED, margin: 0, align: "center",
  });
  footer(s, "Source: Devkraft Autopilot architecture, May 2026.");
}

// === Slide 4: X-Ray + Insights ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 3 · AGENTS 1 & 2",
    "X-Ray and Insights — verdict in 30 seconds, narrative your CFO will read.",
    "");

  // X-Ray card
  card(s, 0.5, 2.5, 4.4, 2.7);
  agentBadge(s, 0.7, 2.7, "X");
  s.addText("X-RAY AGENT", {
    x: 1.4, y: 2.78, w: 3.4, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, margin: 0,
  });
  s.addText("30-second cost health check.", {
    x: 1.4, y: 3.05, w: 3.4, h: 0.4,
    fontFace: SERIF, fontSize: 16, bold: true, color: NAVY, margin: 0,
  });
  s.addText([
    { text: "→ Auto-detect cloud from CSV columns\n", options: { color: INK } },
    { text: "→ Top services, drivers, anomalies\n", options: { color: INK } },
    { text: "→ Single highest-ROI next action\n", options: { color: INK } },
    { text: "→ Cites specific resources + $ amounts", options: { color: INK } },
  ], {
    x: 0.7, y: 3.7, w: 4.1, h: 1.4,
    fontFace: SANS, fontSize: 11, valign: "top", margin: 0,
    paraSpaceAfter: 4,
  });

  // Insights card
  card(s, 5.1, 2.5, 4.4, 2.7);
  agentBadge(s, 5.3, 2.7, "I");
  s.addText("INSIGHTS AGENT", {
    x: 6.0, y: 2.78, w: 3.4, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, margin: 0,
  });
  s.addText("Exec-ready narrative, persona-tuned.", {
    x: 6.0, y: 3.05, w: 3.4, h: 0.4,
    fontFace: SERIF, fontSize: 16, bold: true, color: NAVY, margin: 0,
  });
  s.addText([
    { text: "→ Three sentences for the CFO\n", options: { color: INK } },
    { text: "→ Five paragraphs for the platform lead\n", options: { color: INK } },
    { text: "→ MoM trajectory + anomaly callouts\n", options: { color: INK } },
    { text: "→ Powered by Claude Sonnet 4.6 · ~$0.01/run", options: { color: INK } },
  ], {
    x: 5.3, y: 3.7, w: 4.1, h: 1.4,
    fontFace: SANS, fontSize: 11, valign: "top", margin: 0,
    paraSpaceAfter: 4,
  });

  footer(s, "Source: Devkraft ai_analysis.py — Claude with prompt caching.");
}

// === Slide 5: Governance + Reporting ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 4 · AGENTS 3 & 4",
    "Governance and Reporting — guardrails that catch waste at 02:00, decks that write themselves.",
    "");

  // Governance card
  card(s, 0.5, 2.5, 4.4, 2.7);
  agentBadge(s, 0.7, 2.7, "G");
  s.addText("GOVERNANCE AGENT", {
    x: 1.4, y: 2.78, w: 3.4, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, margin: 0,
  });
  s.addText("Always-on guardrail.", {
    x: 1.4, y: 3.05, w: 3.4, h: 0.4,
    fontFace: SERIF, fontSize: 16, bold: true, color: NAVY, margin: 0,
  });
  s.addText([
    { text: "→ Cost spike detection by service + region\n", options: { color: INK } },
    { text: "→ Untagged-spend &amp; missing-owner alerts\n", options: { color: INK } },
    { text: "→ Daily budget caps (advisory or hard)\n", options: { color: INK } },
    { text: "→ Auto-route alerts to resource owner", options: { color: INK } },
  ], {
    x: 0.7, y: 3.7, w: 4.1, h: 1.4,
    fontFace: SANS, fontSize: 11, valign: "top", margin: 0, paraSpaceAfter: 4,
  });

  // Reporting card
  card(s, 5.1, 2.5, 4.4, 2.7);
  agentBadge(s, 5.3, 2.7, "R");
  s.addText("REPORTING AGENT", {
    x: 6.0, y: 2.78, w: 3.4, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, margin: 0,
  });
  s.addText("CFO-ready decks, in seconds.", {
    x: 6.0, y: 3.05, w: 3.4, h: 0.4,
    fontFace: SERIF, fontSize: 16, bold: true, color: NAVY, margin: 0,
  });
  s.addText([
    { text: "→ 30 / 60 / 90-day plan with $/mo savings\n", options: { color: INK } },
    { text: "→ Sprint-ready Jira / Linear tickets\n", options: { color: INK } },
    { text: "→ Chargeback view + variance commentary\n", options: { color: INK } },
    { text: "→ Board-deck export with one click", options: { color: INK } },
  ], {
    x: 5.3, y: 3.7, w: 4.1, h: 1.4,
    fontFace: SANS, fontSize: 11, valign: "top", margin: 0, paraSpaceAfter: 4,
  });

  footer(s, "Source: Devkraft Reporting Agent + Governance ruleset.");
}

// === Slide 6: Gateway agent — the differentiator ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 5 · AGENT 5 · DEVKRAFT EXCLUSIVE",
    "The Gateway Agent — the only FinOps autopilot that also governs your AI spend.",
    "Drop-in OpenAI / Anthropic / embeddings proxy + observability for every prompt.");

  // big banner card
  s.addShape("rect", { x: 0.5, y: 2.45, w: 9.0, h: 2.7, fill: { color: NAVY }, line: { type: "none" } });
  s.addShape("rect", { x: 0.5, y: 2.45, w: 9.0, h: 0.08, fill: { color: GOLD }, line: { type: "none" } });
  agentBadge(s, 0.8, 2.7, "G+", GOLD);
  s.addText("GATEWAY AGENT", {
    x: 1.5, y: 2.78, w: 4.5, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: GOLD, margin: 0,
  });
  s.addText("Per-prompt observability + multi-provider routing.", {
    x: 1.5, y: 3.05, w: 6.5, h: 0.4,
    fontFace: SERIF, fontSize: 16, bold: true, color: PAPER, margin: 0,
  });

  const leftCol = [
    "Per-request log: tokens, cost, latency, errors",
    "Custom properties: feature, env, customer, experiment",
    "27 models · 8 providers in shared TCO catalog",
  ];
  const rightCol = [
    "Fallback chain across providers + retry",
    "Body-hash response cache (sha256, TTL)",
    "Per-project keys, rotatable + revokable",
  ];
  let ly = 3.6;
  leftCol.forEach((t) => {
    s.addText("→ " + t, {
      x: 1.5, y: ly, w: 3.8, h: 0.3,
      fontFace: SANS, fontSize: 10.5, color: PAPER, margin: 0,
    });
    ly += 0.32;
  });
  let ry = 3.6;
  rightCol.forEach((t) => {
    s.addText("→ " + t, {
      x: 5.5, y: ry, w: 3.8, h: 0.3,
      fontFace: SANS, fontSize: 10.5, color: PAPER, margin: 0,
    });
    ry += 0.32;
  });

  footer(s, "Source: Devkraft proxy.py — gateway architecture.");
}

// === Slide 7: Platform suite ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 6 · PLATFORM SUITE",
    "Six tightly-integrated modules. The data layer the agents stand on.",
    "Bring your own data; keep it local (SQLite or Postgres in your VPC).");

  const mods = [
    { n: "01", h: "Cost Attribution", t: "Granular dissection by account, project, service, team, env, customer, tag." },
    { n: "02", h: "Cost Views", t: "Pre-built dashboards. Slice by region, service, instance type. Export CSV." },
    { n: "03", h: "Cost Control", t: "Budget, forecast, anomaly. 32+ optimisation levers per cloud, ranked by ROI." },
    { n: "04", h: "Utilization", t: "CloudWatch / Azure Monitor / GCP Monitoring. Per-resource verdict in seconds." },
    { n: "05", h: "AI Operations", t: "LLM gateway + per-request token + cost + latency log. Fallback + cache built-in." },
    { n: "06", h: "Context Graph", t: "Services → resources → owners → bills → metrics → AI calls — all linked." },
  ];
  const cw = 2.95, gap = 0.18, ch = 1.20;
  for (let row = 0; row < 2; row++) {
    for (let col = 0; col < 3; col++) {
      const i = row * 3 + col;
      const m = mods[i];
      const x = 0.5 + col * (cw + gap);
      const y = 2.5 + row * (ch + 0.18);
      card(s, x, y, cw, ch);
      s.addText(m.n, {
        x: x + 0.2, y: y + 0.15, w: cw - 0.4, h: 0.22,
        fontFace: SANS, fontSize: 10, charSpacing: 4, bold: true, color: CYAN, margin: 0,
      });
      s.addText(m.h, {
        x: x + 0.2, y: y + 0.36, w: cw - 0.4, h: 0.3,
        fontFace: SERIF, fontSize: 14, bold: true, color: NAVY, margin: 0,
      });
      s.addText(m.t, {
        x: x + 0.2, y: y + 0.68, w: cw - 0.4, h: ch - 0.78,
        fontFace: SANS, fontSize: 9.5, color: INK, margin: 0, valign: "top",
      });
    }
  }
  footer(s, "Source: Devkraft platform suite, May 2026.");
}

// === Slide 8: Personas ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 7 · ROLE-AWARE VIEWS",
    "Everyone gets the view they need — without asking finance for an export.",
    "Same data, re-cut for the question they actually have.");

  const personas = [
    { n: "CFO", q: "What's my run-rate, and where is the variance?", k: ["Variance commentary auto-drafted", "Forecast vs actual by BU", "One-click board export"] },
    { n: "CTO", q: "Which architectures are about to become expensive?", k: ["Concentration risk flagged at 50%+", "SP / RI coverage gap sizing", "Anti-pattern alerts"] },
    { n: "FinOps", q: "What's the chargeback by team, who's over budget?", k: ["Tag hygiene score per account", "Showback / chargeback by team", "Auto-route to owner in Slack"] },
    { n: "SRE", q: "Give me the right-sizing list I can ship this sprint.", k: ["Per-resource verdict (CloudWatch)", "Family-specific recommendation", "Export to Jira / Linear"] },
  ];
  const cw = 2.20, gap = 0.18, x0 = 0.5, y0 = 2.5, ch = 2.7;
  personas.forEach((p, i) => {
    const x = x0 + i * (cw + gap);
    s.addShape("rect", { x, y: y0, w: cw, h: 0.4, fill: { color: NAVY }, line: { type: "none" } });
    s.addText(p.n, {
      x, y: y0, w: cw, h: 0.4,
      fontFace: SANS, fontSize: 13, bold: true, charSpacing: 3,
      color: GOLD, align: "center", valign: "middle", margin: 0,
    });
    s.addShape("rect", { x, y: y0 + 0.4, w: cw, h: ch - 0.4, fill: { color: WHITE }, line: { color: HAIRLINE, width: 0.5 } });
    s.addText('"' + p.q + '"', {
      x: x + 0.18, y: y0 + 0.55, w: cw - 0.36, h: 0.85,
      fontFace: SERIF, fontSize: 11.5, italic: true, color: NAVY, margin: 0,
    });
    let by = y0 + 1.5;
    p.k.forEach((b) => {
      s.addText("→ " + b, {
        x: x + 0.18, y: by, w: cw - 0.36, h: 0.4,
        fontFace: SANS, fontSize: 10, color: INK, margin: 0,
      });
      by += 0.4;
    });
  });
  footer(s, "Source: Devkraft persona dashboards.");
}

// === Slide 9: Cloud + AI unified ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 8 · DEVKRAFT VS THE FIELD",
    "The only autopilot that governs both cloud AND AI spend.",
    "Every other FinOps tool stops at the cloud bill — your AI line item is invisible to them.");

  // comparison table
  const rows = [
    ["Multi-cloud invoice ingest (AWS · Azure · GCP)", true, true],
    ["Right-sizing recommendations", true, true],
    ["AI agents with natural-language insights", true, true],
    ["LLM gateway / per-request token observability", false, true],
    ["Token TCO calculator (caching + batch math)", false, true],
    ["27-model catalog across 8 providers", false, true],
    ["Self-hosted, air-gapped option", false, true],
  ];
  const tableData = [
    [
      { text: "CAPABILITY", options: { bold: true, fill: { color: NAVY }, color: PAPER, fontSize: 9.5 } },
      { text: "TYPICAL FINOPS TOOL", options: { bold: true, fill: { color: NAVY }, color: PAPER, fontSize: 9.5, align: "center" } },
      { text: "DEVKRAFT AUTOPILOT", options: { bold: true, fill: { color: GOLD }, color: NAVY, fontSize: 9.5, align: "center" } },
    ],
    ...rows.map(([cap, a, b]) => [
      { text: cap, options: { fontSize: 11, color: INK, bold: true } },
      { text: a ? "Yes" : "—", options: { fontSize: 11, color: a ? OK : MUTED, align: "center", bold: a } },
      { text: b ? "Yes" : "—", options: { fontSize: 11, color: b ? OK : MUTED, align: "center", bold: b } },
    ]),
  ];
  s.addTable(tableData, {
    x: 0.5, y: 2.5, w: 9, colW: [5.4, 1.8, 1.8],
    rowH: 0.32, fontFace: SANS,
    border: { type: "solid", pt: 0.5, color: HAIRLINE },
  });
  footer(s, "Source: Devkraft positioning, May 2026.");
}

// === Slide 10: Case study ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 9 · CASE",
    "What 'a good month' looks like.",
    "Anonymised AWS invoice processed through the full autopilot in under 90 seconds.");

  kpiTile(s, 0.5, 2.5, 2.20, 1.25, "BILL TOTAL", "$17.5K", "monthly run-rate");
  kpiTile(s, 2.80, 2.5, 2.20, 1.25, "IDENTIFIED SAVINGS", "$9K", "≈ 51% of run-rate");
  kpiTile(s, 5.10, 2.5, 2.20, 1.25, "FINDINGS", "8", "ranked by ROI");
  kpiTile(s, 7.40, 2.5, 2.10, 1.25, "TIME TO VERDICT", "30s", "X-Ray output");

  // narrative below
  s.addShape("rect", { x: 0.5, y: 3.95, w: 9, h: 1.15, fill: { color: WHITE }, line: { color: HAIRLINE, width: 0.5 } });
  s.addShape("rect", { x: 0.5, y: 3.95, w: 0.05, h: 1.15, fill: { color: CYAN }, line: { type: "none" } });
  s.addText("INSIGHTS AGENT — EXEC NARRATIVE", {
    x: 0.7, y: 4.05, w: 8.6, h: 0.3,
    fontFace: SANS, fontSize: 10, charSpacing: 4, bold: true, color: CYAN, margin: 0,
  });
  s.addText(
    "“Bill is $17.5K (Nov). Amazon RDS at 46% drives concentration risk; Compute Savings Plan coverage is < 30%. " +
    "Highest-ROI: 1-yr no-upfront Compute SP saves $3,865/mo. Three additional actions stack to $9K/mo total.”",
    {
      x: 0.7, y: 4.32, w: 8.6, h: 0.75,
      fontFace: SERIF, fontSize: 12.5, italic: true, color: NAVY, margin: 0,
    }
  );
  footer(s, "Source: anonymised iKroya AWS bill, Nov 2025 — real numbers.");
}

// === Slide 11: Outcomes ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 10 · OUTCOMES",
    "What changes for the business.",
    "Five effects the CIO can forecast credibly.");

  const tiles = [
    { k: "30s", l: "Time to first insight" },
    { k: "18–28%", l: "Cloud savings by Day 90" },
    { k: "2–3 hrs", l: "Reclaimed per FinOps day" },
    { k: "20–40%", l: "AI spend reduction" },
    { k: "0 LOC", l: "To swap LLM provider" },
  ];
  const cw = 1.78, gap = 0.10, x0 = 0.5, y0 = 2.5, ch = 2.0;
  tiles.forEach((t, i) => {
    const x = x0 + i * (cw + gap);
    s.addShape("rect", { x, y: y0, w: cw, h: ch, fill: { color: NAVY }, line: { type: "none" } });
    s.addText(t.k, {
      x: x + 0.1, y: y0 + 0.35, w: cw - 0.2, h: 0.85,
      fontFace: SERIF, fontSize: 28, bold: true, color: GOLD, align: "center", margin: 0,
    });
    s.addText(t.l, {
      x: x + 0.1, y: y0 + 1.3, w: cw - 0.2, h: 0.55,
      fontFace: SANS, fontSize: 10, color: PAPER, align: "center", margin: 0,
    });
  });

  // bottom bar
  s.addShape("rect", { x: 0.5, y: 4.7, w: 9.0, h: 0.45, fill: { color: PAPER }, line: { color: CYAN, width: 1 } });
  s.addText("Cloud + AI spend governed by the same control loop. Same team. Same data. One report.", {
    x: 0.5, y: 4.7, w: 9, h: 0.45,
    fontFace: SERIF, fontSize: 13, bold: true, italic: true, color: NAVY,
    align: "center", valign: "middle", margin: 0,
  });
  footer(s, "Source: Devkraft engagements 2024-2026.");
}

// === Slide 12: Engagement / pricing ===
{
  const s = pres.addSlide();
  chrome(s, "EXHIBIT 11 · ENGAGEMENT",
    "Three commercial shapes. Pay only after we ship the baseline.",
    "");

  const tiers = [
    { label: "PILOT", weeks: "4 weeks", price: "Fixed price · paid on delivery",
      bullets: ["One cloud · one account", "All five agents", "Read-only access", "Baseline + first wave of recs", "Hand-over in week 4"], accent: CYAN },
    { label: "PROGRAM", weeks: "12 weeks", price: "Embedded FinOps engineer",
      bullets: ["All clouds · all accounts", "Implementation pairing", "Gateway rollout for AI spend", "Slack / Jira routing", "Weekly executive read-out"], accent: GOLD, featured: true },
    { label: "PLATFORM", weeks: "Ongoing", price: "Annual subscription",
      bullets: ["Self-hosted or managed", "Monthly cost review", "Quarterly architecture council", "New-cloud / new-model readiness", "Custom report templates"], accent: NAVY },
  ];
  const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.45, ch = 2.7;
  tiers.forEach((t, i) => {
    const x = x0 + i * (cw + gap);
    card(s, x, y0, cw, ch, t.accent);
    if (t.featured) {
      s.addShape("rect", { x, y: y0 - 0.18, w: cw, h: 0.22, fill: { color: GOLD }, line: { type: "none" } });
      s.addText("MOST POPULAR", {
        x, y: y0 - 0.18, w: cw, h: 0.22,
        fontFace: SANS, fontSize: 8.5, bold: true, charSpacing: 4, color: NAVY,
        align: "center", valign: "middle", margin: 0,
      });
    }
    s.addText(t.label, {
      x: x + 0.2, y: y0 + 0.2, w: cw - 0.4, h: 0.3,
      fontFace: SANS, fontSize: 10.5, charSpacing: 5, bold: true, color: t.accent, margin: 0,
    });
    s.addText(t.weeks, {
      x: x + 0.2, y: y0 + 0.55, w: cw - 0.4, h: 0.5,
      fontFace: SERIF, fontSize: 22, bold: true, color: NAVY, margin: 0,
    });
    s.addText(t.price, {
      x: x + 0.2, y: y0 + 1.05, w: cw - 0.4, h: 0.25,
      fontFace: SANS, fontSize: 9.5, italic: true, color: MUTED, margin: 0,
    });
    const bullets = t.bullets.map((b, idx) => ({
      text: b, options: { bullet: { code: "25A0" }, breakLine: idx < t.bullets.length - 1 },
    }));
    s.addText(bullets, {
      x: x + 0.2, y: y0 + 1.4, w: cw - 0.4, h: ch - 1.5,
      fontFace: SANS, fontSize: 10, color: INK, margin: 0, paraSpaceAfter: 3,
    });
  });
  footer(s, "Source: Devkraft engagement framework, FY2026.");
}

// === Slide 13: Closing ===
{
  const s = pres.addSlide();
  s.background = { color: NAVY };
  s.addShape("rect", { x: 0, y: 0, w: SW, h: 0.06, fill: { color: GOLD }, line: { type: "none" } });
  s.addImage({ data: LOGO, x: 0.6, y: 0.4, w: 1.2, h: 0.34 });
  s.addText("GET STARTED", {
    x: 0.6, y: 1.05, w: 9, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 5, bold: true, color: CYAN, margin: 0,
  });
  s.addText("30-day free trial — read-only, no commitment.", {
    x: 0.6, y: 1.4, w: 8.8, h: 0.85,
    fontFace: SERIF, fontSize: 28, bold: true, color: PAPER, margin: 0,
  });

  const steps = [
    { t: "Discovery", b: "Tell us your top-3 services + last 3 invoices. We ship a directional X-Ray report in 5 business days." },
    { t: "Pilot scope", b: "Confirm cloud + account. Sign a fixed-price 4-week SOW. Kick-off in 10 business days." },
    { t: "Day 90", b: "All five agents live. 18–28% realised cloud savings. AI spend governed by the gateway." },
  ];
  const stepW = 2.9, gap = 0.15, startX = 0.6, y = 2.55, stepH = 2.0;
  steps.forEach((step, i) => {
    const x = startX + i * (stepW + gap);
    s.addShape("rect", { x, y, w: stepW, h: stepH, fill: { color: NAVY2 }, line: { color: CYAN, width: 0.75 } });
    numMark(s, x + 0.25, y + 0.25, i + 1, { fill: GOLD, color: NAVY });
    s.addText(step.t, {
      x: x + 0.85, y: y + 0.25, w: stepW - 1.0, h: 0.45,
      fontFace: SERIF, fontSize: 14, bold: true, color: PAPER, margin: 0,
    });
    s.addText(step.b, {
      x: x + 0.25, y: y + 0.85, w: stepW - 0.5, h: stepH - 1.0,
      fontFace: SANS, fontSize: 10.5, color: "d3e6ff", margin: 0, valign: "top",
    });
  });
  s.addText("Devkraft Technologies · partnerships@devkraft.tech · devkraft.tech/finops", {
    x: 0.6, y: 4.95, w: 8.8, h: 0.4,
    fontFace: SANS, fontSize: 11, italic: true, color: GOLD, margin: 0,
  });
}

// ----- save -----
pres.writeFile({ fileName: path.join(__dirname, "Devkraft_FinOps_Autopilot_CIO_Pitch.pptx") })
    .then(() => console.log("✓ Autopilot deck built"))
    .catch((e) => { console.error(e); process.exit(1); });
