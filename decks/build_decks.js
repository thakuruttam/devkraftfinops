// Builds two Devkraft enterprise CIO pitch decks with pptxgenjs.
// Run: node build_decks.js
const fs = require("fs");
const path = require("path");
const PptxGenJS = require("pptxgenjs");

const ROOT = path.resolve(__dirname, "..");
const LOGO_PATH = "/Users/karan/Downloads/devkraft_header.png";
const LOGO_B64 = "image/png;base64," + fs.readFileSync(LOGO_PATH).toString("base64");

// ---------- brand ----------
const NAVY    = "051c2c";
const NAVY2   = "0c2f4a";
const CYAN    = "00a9e0";
const GOLD    = "f0b323";
const PAPER   = "f6f4ee";
const PAPER2  = "ffffff";
const INK     = "1a1a1a";
const MUTED   = "6b6b6b";
const HAIRLINE= "d8d8d8";
const OK      = "1f6e43";
const WARN    = "b07300";
const DANGER  = "b3261e";

const SERIF = "Georgia";
const SANS  = "Calibri";
const MONO  = "Consolas";

// 16:9 = 10 x 5.625 inches
const SW = 10, SH = 5.625;

// ---------- shared slide chrome ----------

function applyContentChrome(slide, exhibit, title, sub) {
  slide.background = { color: PAPER };

  // small Devkraft mark, top-left
  slide.addImage({
    data: LOGO_B64,
    x: 0.4, y: 0.28, w: 0.9, h: 0.26,
  });

  // page slug, top-right (subtle)
  slide.addText("Devkraft · Confidential", {
    x: SW - 3.2, y: 0.32, w: 2.8, h: 0.22,
    fontFace: SANS, fontSize: 9, color: MUTED, align: "right",
  });

  // EXHIBIT N tag (cyan, all-caps)
  if (exhibit) {
    slide.addText(exhibit, {
      x: 0.5, y: 0.85, w: 6, h: 0.26,
      fontFace: SANS, fontSize: 10, bold: true, charSpacing: 4,
      color: CYAN, margin: 0,
    });
  }

  // serif title
  slide.addText(title, {
    x: 0.5, y: 1.15, w: 9, h: 0.7,
    fontFace: SERIF, fontSize: 26, bold: true,
    color: NAVY, margin: 0, valign: "top",
  });

  // optional sub-lede
  if (sub) {
    slide.addText(sub, {
      x: 0.5, y: 1.92, w: 9, h: 0.4,
      fontFace: SANS, fontSize: 11.5, color: INK, margin: 0,
    });
  }
}

function addFooter(slide, source) {
  slide.addText(source || "Devkraft Technologies", {
    x: 0.5, y: 5.32, w: 9, h: 0.22,
    fontFace: SANS, fontSize: 8.5, italic: true, color: MUTED, margin: 0,
  });
}

// Card: white rectangle with thick cyan left edge + soft shadow
function addCard(slide, x, y, w, h, opts = {}) {
  // shadow base
  slide.addShape("rect", {
    x, y, w, h,
    fill: { color: PAPER2 },
    line: { color: HAIRLINE, width: 0.5 },
  });
  // left accent
  slide.addShape("rect", {
    x: x, y: y, w: 0.05, h: h,
    fill: { color: opts.accent || CYAN },
    line: { type: "none" },
  });
}

// Numbered circle marker
function addNumberMark(slide, x, y, n, opts = {}) {
  const D = opts.d || 0.42;
  slide.addShape("ellipse", {
    x: x, y: y, w: D, h: D,
    fill: { color: opts.fill || NAVY },
    line: { type: "none" },
  });
  slide.addText(String(n), {
    x: x, y: y, w: D, h: D,
    fontFace: SERIF, fontSize: 16, bold: true,
    color: opts.color || GOLD,
    align: "center", valign: "middle", margin: 0,
  });
}

// Small KPI tile (used on case-study slides)
function addKpiTile(slide, x, y, w, h, label, value, sub) {
  slide.addShape("rect", {
    x, y, w, h, fill: { color: NAVY }, line: { type: "none" },
  });
  slide.addText(label, {
    x: x + 0.2, y: y + 0.18, w: w - 0.4, h: 0.3,
    fontFace: SANS, fontSize: 9.5, charSpacing: 3, bold: true,
    color: CYAN, margin: 0,
  });
  slide.addText(value, {
    x: x + 0.2, y: y + 0.5, w: w - 0.4, h: 0.85,
    fontFace: SERIF, fontSize: 30, bold: true, color: GOLD, margin: 0, valign: "top",
  });
  if (sub) {
    slide.addText(sub, {
      x: x + 0.2, y: y + h - 0.4, w: w - 0.4, h: 0.3,
      fontFace: SANS, fontSize: 9.5, color: "ffffff", margin: 0, italic: true,
    });
  }
}

// Cover slide: navy bg, large logo + serif title + subtitle + footer rule
function buildCover(pres, title, subtitle, kicker, footer) {
  const s = pres.addSlide();
  s.background = { color: NAVY };

  // gold thin top rule
  s.addShape("rect", { x: 0, y: 0, w: SW, h: 0.06, fill: { color: GOLD }, line: { type: "none" } });

  // Logo (centered horizontally near top)
  s.addImage({ data: LOGO_B64, x: 0.6, y: 0.55, w: 1.5, h: 0.43 });

  // kicker
  s.addText(kicker, {
    x: 0.6, y: 1.55, w: 9, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 5, bold: true,
    color: CYAN, margin: 0,
  });

  // big serif title
  s.addText(title, {
    x: 0.6, y: 1.95, w: 8.8, h: 1.6,
    fontFace: SERIF, fontSize: 38, bold: true,
    color: PAPER, margin: 0, valign: "top",
  });

  // subtitle
  s.addText(subtitle, {
    x: 0.6, y: 3.7, w: 8.8, h: 0.95,
    fontFace: SANS, fontSize: 14.5,
    color: "d3e6ff", margin: 0,
  });

  // gold rule
  s.addShape("rect", { x: 0.6, y: 4.85, w: 1.0, h: 0.04, fill: { color: GOLD }, line: { type: "none" } });

  // footer
  s.addText(footer, {
    x: 0.6, y: 4.95, w: 8.8, h: 0.4,
    fontFace: SANS, fontSize: 10.5, italic: true,
    color: MUTED, margin: 0,
  });

  return s;
}

// Closing slide: dark, mirrors cover, has numbered next steps
function buildClosing(pres, title, steps, contact) {
  const s = pres.addSlide();
  s.background = { color: NAVY };
  s.addShape("rect", { x: 0, y: 0, w: SW, h: 0.06, fill: { color: GOLD }, line: { type: "none" } });

  s.addImage({ data: LOGO_B64, x: 0.6, y: 0.4, w: 1.2, h: 0.34 });

  s.addText("THE NEXT CONVERSATION", {
    x: 0.6, y: 1.05, w: 9, h: 0.3,
    fontFace: SANS, fontSize: 11, charSpacing: 5, bold: true, color: CYAN, margin: 0,
  });
  s.addText(title, {
    x: 0.6, y: 1.4, w: 8.8, h: 0.85,
    fontFace: SERIF, fontSize: 32, bold: true, color: PAPER, margin: 0,
  });

  // 3 numbered steps
  const stepW = 2.9, stepH = 1.95, gap = 0.15;
  const startX = 0.6;
  const y = 2.55;
  steps.forEach((step, i) => {
    const x = startX + i * (stepW + gap);
    s.addShape("rect", {
      x, y, w: stepW, h: stepH,
      fill: { color: NAVY2 }, line: { color: CYAN, width: 0.75 },
    });
    addNumberMark(s, x + 0.25, y + 0.25, i + 1, { fill: GOLD, color: NAVY });
    s.addText(step.title, {
      x: x + 0.85, y: y + 0.25, w: stepW - 1.0, h: 0.45,
      fontFace: SERIF, fontSize: 14, bold: true, color: PAPER, margin: 0, valign: "top",
    });
    s.addText(step.body, {
      x: x + 0.25, y: y + 0.85, w: stepW - 0.5, h: stepH - 1.0,
      fontFace: SANS, fontSize: 10.5, color: "d3e6ff", margin: 0, valign: "top",
    });
  });

  // bottom contact bar
  s.addText(contact || "Devkraft Technologies · partnerships@devkraft.tech", {
    x: 0.6, y: 4.95, w: 8.8, h: 0.4,
    fontFace: SANS, fontSize: 10.5, italic: true, color: MUTED, margin: 0,
  });

  return s;
}

// =====================================================================
// DECK 1 — CLOUD ECONOMICS
// =====================================================================
function buildCloudDeck() {
  const pres = new PptxGenJS();
  pres.layout = "LAYOUT_16x9";
  pres.author = "Devkraft Technologies";
  pres.company = "Devkraft Technologies";
  pres.title = "Devkraft Cloud Economics — CIO Pitch";

  // ---- Slide 1: Cover ----
  buildCover(
    pres,
    "Cloud economics that pay\nfor themselves.",
    "Multi-cloud cost intelligence, AI-grounded right-sizing, and a 30-day path to material savings.",
    "DEVKRAFT · CLOUD ECONOMICS PRACTICE",
    "Confidential — for client engagement use only",
  );

  // ---- Slide 2: The Problem ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 1 · THE PROBLEM",
      "Cloud spend is the second-largest IT line item — and the least understood.",
      "Three structural failures keep CIOs from acting on cloud cost.");

    const items = [
      {
        n: 1, head: "Bills are opaque",
        body: "200+ services, 50+ regions, ten teams. Most CIOs cannot name the top-5 cost drivers without help.",
      },
      {
        n: 2, head: "Engineering optimises quality, not unit economics",
        body: "Right-sizing slips to the bottom of every sprint. There is no clear owner of the cost surface.",
      },
      {
        n: 3, head: "Tooling is fragmented",
        body: "AWS Cost Explorer ≠ Azure Cost Management ≠ GCP Billing. No unified picture across the estate.",
      },
    ];
    let y = 2.45;
    items.forEach((it) => {
      addNumberMark(s, 0.55, y, it.n);
      s.addText(it.head, {
        x: 1.1, y: y - 0.04, w: 5.7, h: 0.4,
        fontFace: SERIF, fontSize: 16, bold: true, color: NAVY, margin: 0,
      });
      s.addText(it.body, {
        x: 1.1, y: y + 0.36, w: 5.7, h: 0.55,
        fontFace: SANS, fontSize: 11, color: INK, margin: 0,
      });
      y += 0.95;
    });

    // stat callout (right-side gold)
    s.addShape("rect", {
      x: 7.05, y: 2.45, w: 2.5, h: 2.4,
      fill: { color: NAVY }, line: { type: "none" },
    });
    s.addText("INDUSTRY DATA", {
      x: 7.2, y: 2.6, w: 2.3, h: 0.3,
      fontFace: SANS, fontSize: 9.5, charSpacing: 4, bold: true, color: CYAN, margin: 0,
    });
    s.addText("30–35%", {
      x: 7.2, y: 2.95, w: 2.3, h: 0.95,
      fontFace: SERIF, fontSize: 46, bold: true, color: GOLD, margin: 0,
    });
    s.addText("of cloud spend is waste.", {
      x: 7.2, y: 3.95, w: 2.3, h: 0.4,
      fontFace: SANS, fontSize: 12, color: PAPER, margin: 0,
    });
    s.addText("Flexera State of the Cloud, 2024.", {
      x: 7.2, y: 4.45, w: 2.3, h: 0.3,
      fontFace: SANS, fontSize: 9, italic: true, color: "9bbacd", margin: 0,
    });

    addFooter(s, "Source: Flexera State of the Cloud Report 2024.");
  }

  // ---- Slide 3: Approach ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 2 · APPROACH",
      "A three-layer cloud economics stack.",
      "Diagnose the bill, optimise the architecture, monitor the truth in production.");

    const cols = [
      {
        n: 1, label: "DIAGNOSE",
        head: "Multi-cloud invoice ingestion",
        body: "AWS · Azure · GCP. Auto-detect column shape. Normalise services. Surface concentration, on-demand exposure, and hidden charges in minutes.",
      },
      {
        n: 2, label: "OPTIMIZE",
        head: "Knowledge-base recommendations",
        body: "11+ rules per cloud — Savings Plans, Reserved Capacity, Graviton, gp3, NAT VPC endpoints, lifecycle, Spot, idle resources. Each rec carries confidence × effort × $/mo.",
      },
      {
        n: 3, label: "MONITOR",
        head: "Utilization-grounded right-sizing",
        body: "CloudWatch / Azure Monitor / GCP Monitoring. CPU avg/p95/max per resource. AI deep-dive produces a 30/60/90-day plan grounded in actual usage.",
      },
    ];
    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.55;
    cols.forEach((c, i) => {
      const x = x0 + i * (cw + gap);
      addCard(s, x, y0, cw, 2.55);
      addNumberMark(s, x + 0.2, y0 + 0.2, c.n);
      s.addText(c.label, {
        x: x + 0.75, y: y0 + 0.22, w: cw - 0.95, h: 0.3,
        fontFace: SANS, fontSize: 10, charSpacing: 4, bold: true, color: CYAN, margin: 0,
      });
      s.addText(c.head, {
        x: x + 0.2, y: y0 + 0.75, w: cw - 0.4, h: 0.55,
        fontFace: SERIF, fontSize: 15, bold: true, color: NAVY, margin: 0,
      });
      s.addText(c.body, {
        x: x + 0.2, y: y0 + 1.4, w: cw - 0.4, h: 1.1,
        fontFace: SANS, fontSize: 10.5, color: INK, margin: 0, valign: "top",
      });
    });

    addFooter(s, "Source: Devkraft Cloud Economics Platform v0.2.");
  }

  // ---- Slide 4: Multi-cloud ingestion ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 3 · COVERAGE",
      "Three clouds, one workspace.",
      "Cloud is auto-detected from CSV column shape. No manual configuration.");

    const rows = [
      ["AWS", "ff9900", "Cost & Usage Report (CUR) CSV  ·  PDF Statement  ·  Cost Explorer export", "lineItem/UnblendedCost · ProductCode · UsageStartDate"],
      ["AZURE", "0078d4", "Cost Management export CSV  ·  EA / MCA usage detail", "MeterCategory · CostInBillingCurrency · SubscriptionId"],
      ["GCP", "4285f4", "Cloud Billing report CSV  ·  BigQuery export", "Service description · SKU description · Project ID"],
    ];

    const x0 = 0.5, y0 = 2.4, rh = 0.78, rgap = 0.10, w = 9.0;
    rows.forEach((r, i) => {
      const y = y0 + i * (rh + rgap);
      // base row
      s.addShape("rect", {
        x: x0, y, w, h: rh,
        fill: { color: PAPER2 }, line: { color: HAIRLINE, width: 0.5 },
      });
      // colored cloud chip
      s.addShape("rect", {
        x: x0, y, w: 1.05, h: rh, fill: { color: r[1] }, line: { type: "none" },
      });
      s.addText(r[0], {
        x: x0, y, w: 1.05, h: rh,
        fontFace: SANS, fontSize: 14, bold: true, color: PAPER, charSpacing: 3,
        align: "center", valign: "middle", margin: 0,
      });
      s.addText(r[2], {
        x: x0 + 1.2, y: y + 0.12, w: w - 1.4, h: 0.32,
        fontFace: SANS, fontSize: 11.5, color: INK, margin: 0,
      });
      s.addText("Detected via " + r[3], {
        x: x0 + 1.2, y: y + 0.46, w: w - 1.4, h: 0.32,
        fontFace: MONO, fontSize: 9, color: MUTED, margin: 0,
      });
    });

    s.addText("All parsing and storage is local — SQLite. No data leaves your environment.", {
      x: 0.5, y: 4.92, w: 9, h: 0.3,
      fontFace: SANS, fontSize: 11, italic: true, color: NAVY, bold: true, margin: 0,
    });

    addFooter(s, "Source: Devkraft Cloud Economics — supported import formats, May 2026.");
  }

  // ---- Slide 5: Right-sizing rules ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 4 · RIGHT-SIZING LOGIC",
      "Right-size on evidence, not opinion.",
      "Rules ingest CloudWatch / AWS Compute Optimizer data; verdict per resource in seconds.");

    const matrix = [
      { tag: "SEVERELY IDLE", color: DANGER, rule: "CPU avg < 10% AND p95 < 30%", action: "Halve the size", saving: "≈ 50% saving" },
      { tag: "UNDER-UTILISED", color: WARN, rule: "CPU avg < 25% AND p95 < 60%", action: "One size down", saving: "≈ 25% saving" },
      { tag: "RIGHT-SIZED", color: OK, rule: "25 – 70% utilisation", action: "Keep current size", saving: "Invest savings elsewhere" },
      { tag: "HOT", color: CYAN, rule: "CPU avg > 70% OR p95 > 92%", action: "Upsize / scale-out", saving: "Reliability move (cost ↑)" },
    ];

    const cw = 2.20, gap = 0.18, x0 = 0.5, y0 = 2.5, ch = 2.55;
    matrix.forEach((m, i) => {
      const x = x0 + i * (cw + gap);
      // top color band
      s.addShape("rect", {
        x, y: y0, w: cw, h: 0.32,
        fill: { color: m.color }, line: { type: "none" },
      });
      s.addText(m.tag, {
        x, y: y0, w: cw, h: 0.32,
        fontFace: SANS, fontSize: 10, charSpacing: 3, bold: true,
        color: PAPER, align: "center", valign: "middle", margin: 0,
      });
      // body
      s.addShape("rect", {
        x, y: y0 + 0.32, w: cw, h: ch - 0.32,
        fill: { color: PAPER2 }, line: { color: HAIRLINE, width: 0.5 },
      });
      s.addText("RULE", {
        x: x + 0.15, y: y0 + 0.45, w: cw - 0.3, h: 0.22,
        fontFace: SANS, fontSize: 8.5, charSpacing: 3, bold: true, color: MUTED, margin: 0,
      });
      s.addText(m.rule, {
        x: x + 0.15, y: y0 + 0.65, w: cw - 0.3, h: 0.55,
        fontFace: MONO, fontSize: 10, color: NAVY, bold: true, margin: 0,
      });
      s.addText("ACTION", {
        x: x + 0.15, y: y0 + 1.25, w: cw - 0.3, h: 0.22,
        fontFace: SANS, fontSize: 8.5, charSpacing: 3, bold: true, color: MUTED, margin: 0,
      });
      s.addText(m.action, {
        x: x + 0.15, y: y0 + 1.45, w: cw - 0.3, h: 0.4,
        fontFace: SERIF, fontSize: 13, bold: true, color: NAVY, margin: 0,
      });
      s.addText(m.saving, {
        x: x + 0.15, y: y0 + 1.95, w: cw - 0.3, h: 0.5,
        fontFace: SANS, fontSize: 10.5, italic: true, color: m.color, margin: 0,
      });
    });

    s.addText("Verdict per resource in seconds. Specific instance-family recommendation per row.", {
      x: 0.5, y: 5.08, w: 9, h: 0.22,
      fontFace: SANS, fontSize: 10, italic: true, color: MUTED, margin: 0,
    });

    addFooter(s, "Source: Devkraft Cloud Economics — utilization analyzer rules.");
  }

  // ---- Slide 6: AI Deep Dive ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 5 · AI DEEP-DIVE",
      "Claude reads the bill so engineering doesn't have to.",
      "Per-invoice analysis combining bill data, prior periods, and CloudWatch utilization.");

    // Left column: structure of the AI output
    const items = [
      { label: "Executive summary", body: "3–4 sentences for the CIO. Quantified, not qualitative." },
      { label: "Trend observations", body: "Month-over-month trajectory + anomaly callouts." },
      { label: "Right-sizing actions", body: "Current → target with $/mo, confidence, effort." },
      { label: "30 / 60 / 90-day plan", body: "Sequenced execution by effort tier." },
      { label: "Questions for engineering", body: "What we still need to confirm before acting." },
    ];

    let y = 2.45;
    items.forEach((it, i) => {
      addNumberMark(s, 0.55, y, i + 1, { d: 0.32, fill: NAVY, color: GOLD });
      s.addText(it.label, {
        x: 1.0, y: y - 0.03, w: 5.0, h: 0.3,
        fontFace: SERIF, fontSize: 13, bold: true, color: NAVY, margin: 0,
      });
      s.addText(it.body, {
        x: 1.0, y: y + 0.27, w: 5.0, h: 0.26,
        fontFace: SANS, fontSize: 10, color: INK, margin: 0,
      });
      y += 0.50;
    });

    // Right column: KPI-style callout for cost / time
    const rx = 6.4, ry = 2.5, rw = 3.1, rh = 2.55;
    s.addShape("rect", {
      x: rx, y: ry, w: rw, h: rh, fill: { color: NAVY }, line: { type: "none" },
    });
    s.addText("PER-ANALYSIS COST", {
      x: rx + 0.2, y: ry + 0.2, w: rw - 0.4, h: 0.3,
      fontFace: SANS, fontSize: 10, charSpacing: 4, bold: true, color: CYAN, margin: 0,
    });
    s.addText("≈ $0.01", {
      x: rx + 0.2, y: ry + 0.55, w: rw - 0.4, h: 0.85,
      fontFace: SERIF, fontSize: 38, bold: true, color: GOLD, margin: 0,
    });
    s.addText("Powered by Claude Sonnet 4.6 with prompt caching (system-prompt cached every call).", {
      x: rx + 0.2, y: ry + 1.45, w: rw - 0.4, h: 0.7,
      fontFace: SANS, fontSize: 11, color: PAPER, margin: 0,
    });
    s.addText("Falls back to deterministic rule-based analysis when API key is not present — no degraded user experience.", {
      x: rx + 0.2, y: ry + 2.0, w: rw - 0.4, h: 0.5,
      fontFace: SANS, fontSize: 9, italic: true, color: "9bbacd", margin: 0,
    });

    addFooter(s, "Source: Devkraft AI deep-dive · ai_analysis.py.");
  }

  // ---- Slide 7: Knowledge Base ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 6 · KNOWLEDGE BASE",
      "An opinionated catalog of cost alternatives.",
      "32+ levers per cloud, each ranked by confidence × effort × monthly USD.");

    const groups = [
      {
        cloud: "AWS", color: "ff9900",
        items: ["Compute Savings Plans", "Graviton (m7g/c7g/r7g)", "Spot for batch", "gp2 → gp3", "S3 Intelligent-Tiering", "NAT → VPC endpoints", "CloudWatch retention", "ARM Lambda", "DDB on-demand", "EKS Karpenter + Spot", "OpenSearch UltraWarm"],
      },
      {
        cloud: "AZURE", color: "0078d4",
        items: ["Compute Savings Plan", "AMD v5 series (Dasv5)", "Azure Hybrid Benefit", "Spot VMs", "Reserved Capacity", "Lifecycle Cool / Archive", "Standard SSD swap", "Cosmos autoscale", "AKS Spot pools", "Log Analytics retention"],
      },
      {
        cloud: "GCP", color: "4285f4",
        items: ["1y / 3y CUDs", "T2D (AMD) / T2A (Arm)", "Spot VMs", "Coldline / Archive", "GKE Autopilot", "Premium → Standard tier", "BigQuery slot reservations", "Vertical Pod Autoscaler", "Cloud SQL Serverless"],
      },
    ];

    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.45, ch = 2.65;
    groups.forEach((g, i) => {
      const x = x0 + i * (cw + gap);
      // header band
      s.addShape("rect", {
        x, y: y0, w: cw, h: 0.4, fill: { color: g.color }, line: { type: "none" },
      });
      s.addText(g.cloud, {
        x, y: y0, w: cw, h: 0.4,
        fontFace: SANS, fontSize: 12, bold: true, charSpacing: 4,
        color: PAPER, align: "center", valign: "middle", margin: 0,
      });
      // body
      s.addShape("rect", {
        x, y: y0 + 0.4, w: cw, h: ch - 0.4,
        fill: { color: PAPER2 }, line: { color: HAIRLINE, width: 0.5 },
      });
      const bullets = g.items.map((t, idx) => ({
        text: t,
        options: { bullet: { code: "25A0" }, breakLine: idx < g.items.length - 1 },
      }));
      s.addText(bullets, {
        x: x + 0.18, y: y0 + 0.55, w: cw - 0.36, h: ch - 0.6,
        fontFace: SANS, fontSize: 10, color: INK, margin: 0,
        paraSpaceAfter: 2,
      });
    });

    s.addText("Each item ranked by confidence × effort × $/mo. Engineering picks; we don't dictate.", {
      x: 0.5, y: 5.08, w: 9, h: 0.22,
      fontFace: SANS, fontSize: 10, italic: true, color: MUTED, margin: 0,
    });

    addFooter(s, "Source: Devkraft alternatives KB — analyzer.py, analyzer_azure.py, analyzer_gcp.py.");
  }

  // ---- Slide 8: Case Study ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 7 · CASE",
      "What 'a good month' looks like.",
      "Anonymised AWS bill processed through the full Devkraft pipeline.");

    addKpiTile(s, 0.5, 2.5, 2.95, 1.25, "BILL TOTAL", "$17,518", "monthly run-rate");
    addKpiTile(s, 3.55, 2.5, 2.95, 1.25, "IDENTIFIED SAVINGS", "$9,015", "≈ 51% of run-rate");
    addKpiTile(s, 6.6, 2.5, 2.95, 1.25, "FINDINGS", "8", "ranked by ROI");

    // Top 4 actionable items table
    const recs = [
      ["Compute Savings Plan (1-yr, no upfront)", "Amazon EC2", "$3,865/mo", "high · low"],
      ["Migrate gp2 → gp3 (online)", "Amazon EBS", "$81/mo", "high · low"],
      ["NAT data → VPC endpoints (S3/DDB)", "Amazon VPC", "$222/mo", "high · low"],
      ["m5.* fleet → m7g.* (Graviton)", "Amazon EC2", "$320/mo", "high · medium"],
    ];

    const tableData = [
      [
        { text: "ACTION", options: { bold: true, fill: { color: NAVY }, color: PAPER, fontSize: 9.5 } },
        { text: "SERVICE", options: { bold: true, fill: { color: NAVY }, color: PAPER, fontSize: 9.5 } },
        { text: "SAVINGS", options: { bold: true, fill: { color: NAVY }, color: PAPER, fontSize: 9.5, align: "right" } },
        { text: "CONF · EFFORT", options: { bold: true, fill: { color: NAVY }, color: PAPER, fontSize: 9.5 } },
      ],
      ...recs.map((r) => [
        { text: r[0], options: { fontSize: 11, color: INK, bold: true } },
        { text: r[1], options: { fontSize: 10.5, color: MUTED } },
        { text: r[2], options: { fontSize: 11, color: OK, bold: true, fontFace: MONO, align: "right" } },
        { text: r[3], options: { fontSize: 10.5, color: NAVY } },
      ]),
    ];

    s.addTable(tableData, {
      x: 0.5, y: 3.85, w: 9, colW: [4.0, 2.0, 1.7, 1.3],
      rowH: 0.27, fontFace: SANS,
      border: { type: "solid", pt: 0.5, color: HAIRLINE },
    });

    addFooter(s, "Source: anonymised iKroya AWS bill, Nov 2025.");
  }

  // ---- Slide 9: 30/60/90 ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 8 · EXECUTION",
      "The 30 / 60 / 90-day cost program.",
      "A staged path so engineering ships savings without disrupting the roadmap.");

    const phases = [
      {
        label: "DAY 0 – 30",
        title: "Foundation",
        body: "Ingest 6 months of bills. Instrument CloudWatch on top services. Generate the baseline report. Bank quick wins: gp3 conversion, S3 lifecycle, untagged-spend cleanup.",
      },
      {
        label: "DAY 31 – 60",
        title: "Coverage",
        body: "Size and purchase Compute Savings Plan / Reserved Capacity at 70-80% baseline. Roll out NAT → VPC endpoints. Cap CloudWatch / Log Analytics retention. Apply tagging policy via SCP.",
      },
      {
        label: "DAY 61 – 90",
        title: "Right-sizing",
        body: "Family migrations (Graviton, AMD v5, T2D). Spot adoption for batch + non-prod. Capacity reviews with engineering. Establish FinOps cadence: monthly review, quarterly architecture council.",
      },
    ];
    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.45, ch = 2.4;
    phases.forEach((p, i) => {
      const x = x0 + i * (cw + gap);
      addCard(s, x, y0, cw, ch);
      s.addText(p.label, {
        x: x + 0.2, y: y0 + 0.18, w: cw - 0.4, h: 0.28,
        fontFace: SANS, fontSize: 10, charSpacing: 4, bold: true, color: CYAN, margin: 0,
      });
      s.addText(p.title, {
        x: x + 0.2, y: y0 + 0.5, w: cw - 0.4, h: 0.5,
        fontFace: SERIF, fontSize: 18, bold: true, color: NAVY, margin: 0,
      });
      s.addText(p.body, {
        x: x + 0.2, y: y0 + 1.05, w: cw - 0.4, h: ch - 1.15,
        fontFace: SANS, fontSize: 10.5, color: INK, margin: 0, valign: "top",
      });
    });

    // Bottom outcome bar (navy + gold text)
    s.addShape("rect", {
      x: 0.5, y: 4.92, w: 9.0, h: 0.32, fill: { color: NAVY }, line: { type: "none" },
    });
    s.addText("Typical realised savings: 18–28% of run-rate by Day 90.", {
      x: 0.5, y: 4.92, w: 9, h: 0.32,
      fontFace: SERIF, fontSize: 12, bold: true, italic: true, color: GOLD,
      align: "center", valign: "middle", margin: 0,
    });

    addFooter(s, "Source: Devkraft engagements 2024-2025; aggregated savings by program day-90.");
  }

  // ---- Slide 10: Security ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 9 · SECURITY",
      "Built for regulated enterprises.",
      "Self-hosted, read-only, audit-trailed. Optional fully air-gapped operation.");

    const bullets = [
      { head: "Self-hosted", body: "App + SQLite (or Postgres) run inside your VPC. No data egress, no third-party SaaS dependency." },
      { head: "Read-only ingestion", body: "Tool never has write access to cloud accounts. Feeds on exported bills + CloudWatch CSVs only." },
      { head: "API key isolation", body: "Per-engagement project keys. Rotatable, revokable, scope-able. Logged on every request." },
      { head: "Audit trail", body: "Every analysis cached with model, tokens, cost, latency. Every gateway call logged with custom properties." },
      { head: "Air-gapped mode", body: "AI deep-dive falls back to deterministic rule-based analysis when no external API key is configured." },
    ];

    let y = 2.45;
    bullets.forEach((b, i) => {
      addNumberMark(s, 0.55, y, i + 1, { d: 0.36, fill: NAVY, color: GOLD });
      s.addText(b.head, {
        x: 1.05, y: y - 0.04, w: 8.4, h: 0.28,
        fontFace: SERIF, fontSize: 13.5, bold: true, color: NAVY, margin: 0,
      });
      s.addText(b.body, {
        x: 1.05, y: y + 0.26, w: 8.4, h: 0.34,
        fontFace: SANS, fontSize: 11, color: INK, margin: 0,
      });
      y += 0.55;
    });

    addFooter(s, "Source: Devkraft security posture — May 2026.");
  }

  // ---- Slide 11: Engagement model ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 10 · ENGAGEMENT",
      "How we engage.",
      "Three commercial shapes, scaled to your maturity.");

    const tiers = [
      {
        label: "PILOT",
        weeks: "4 weeks",
        body: "Fixed price. Ingest one cloud, one account. Deliver baseline report + first wave of recommendations. Hand-over to your team.",
        accent: CYAN,
      },
      {
        label: "PROGRAM",
        weeks: "12 weeks",
        body: "All clouds, all accounts. Embedded FinOps engineer paired with your platform team. Implementation pairing on every recommendation.",
        accent: GOLD,
      },
      {
        label: "PLATFORM",
        weeks: "Ongoing",
        body: "Monthly cost reviews. Executive deck for the CFO. Quarterly architecture council. New-cloud-region readiness checks.",
        accent: NAVY,
      },
    ];

    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.45, ch = 2.55;
    tiers.forEach((t, i) => {
      const x = x0 + i * (cw + gap);
      addCard(s, x, y0, cw, ch, { accent: t.accent });
      s.addText(t.label, {
        x: x + 0.2, y: y0 + 0.2, w: cw - 0.4, h: 0.3,
        fontFace: SANS, fontSize: 11, charSpacing: 5, bold: true, color: t.accent, margin: 0,
      });
      s.addText(t.weeks, {
        x: x + 0.2, y: y0 + 0.55, w: cw - 0.4, h: 0.55,
        fontFace: SERIF, fontSize: 22, bold: true, color: NAVY, margin: 0,
      });
      s.addText(t.body, {
        x: x + 0.2, y: y0 + 1.15, w: cw - 0.4, h: ch - 1.25,
        fontFace: SANS, fontSize: 11, color: INK, margin: 0, valign: "top",
      });
    });

    addFooter(s, "Source: Devkraft engagement framework, FY2026.");
  }

  // ---- Slide 12: Closing ----
  buildClosing(pres,
    "Three steps to a Day-90 savings number.",
    [
      {
        title: "Discovery",
        body: "90-minute walk-through of your top-3 services and last 3 invoices. We ship a directional report in 5 business days.",
      },
      {
        title: "Pilot scope",
        body: "Confirm cloud + account + savings target. Sign a fixed-price 4-week SOW.",
      },
      {
        title: "Kick-off",
        body: "Pilot starts within 10 business days. First wave of recommendations in week 3. Baseline report in week 4.",
      },
    ],
    "Devkraft Technologies · cloud@devkraft.tech · Confidential.",
  );

  return pres;
}

// =====================================================================
// DECK 2 — AI OPERATIONS
// =====================================================================
function buildAIDeck() {
  const pres = new PptxGenJS();
  pres.layout = "LAYOUT_16x9";
  pres.author = "Devkraft Technologies";
  pres.company = "Devkraft Technologies";
  pres.title = "Devkraft AI Operations — CIO Pitch";

  // ---- Slide 1: Cover ----
  buildCover(
    pres,
    "Govern your AI spend before\nit owns your P&L.",
    "An LLM gateway, observability dashboard, and token-economics workbench — built for the CIO who funded an AI strategy and now needs to understand what it costs.",
    "DEVKRAFT · AI OPERATIONS PRACTICE",
    "Confidential — for client engagement use only",
  );

  // ---- Slide 2: Problem ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 1 · THE PROBLEM",
      "AI spend is the fastest-growing line item — and the least controlled.",
      "Four structural failures in how enterprises run LLMs today.");

    const items = [
      { n: 1, head: "Per-team API keys mean per-team blind spots", body: "Finance sees one provider invoice. Nobody sees the unit economics by feature, customer, or experiment." },
      { n: 2, head: "No fallback story when a provider rate-limits", body: "10am Monday, OpenAI 429s for 12 minutes. Your assistant goes dark. There is no automatic failover." },
      { n: 3, head: "Engineers default to last quarter's model", body: "New models ship monthly. Most code paths are pinned to whatever was current six months ago." },
      { n: 4, head: "Compliance asks \"which prompts left the building?\"", body: "And nobody can answer. With which customer data? On which model? Stored where?" },
    ];

    let y = 2.42;
    items.forEach((it) => {
      addNumberMark(s, 0.55, y, it.n);
      s.addText(it.head, {
        x: 1.1, y: y - 0.02, w: 5.7, h: 0.32,
        fontFace: SERIF, fontSize: 14, bold: true, color: NAVY, margin: 0,
      });
      s.addText(it.body, {
        x: 1.1, y: y + 0.32, w: 5.7, h: 0.38,
        fontFace: SANS, fontSize: 10.5, color: INK, margin: 0,
      });
      y += 0.7;
    });

    // stat callout
    s.addShape("rect", {
      x: 7.05, y: 2.42, w: 2.5, h: 2.65,
      fill: { color: NAVY }, line: { type: "none" },
    });
    s.addText("FORRESTER 2025", {
      x: 7.2, y: 2.6, w: 2.3, h: 0.3,
      fontFace: SANS, fontSize: 9.5, charSpacing: 4, bold: true, color: CYAN, margin: 0,
    });
    s.addText("4+", {
      x: 7.2, y: 2.95, w: 2.3, h: 1.05,
      fontFace: SERIF, fontSize: 60, bold: true, color: GOLD, margin: 0,
    });
    s.addText("LLM providers per\nenterprise by 2026.", {
      x: 7.2, y: 4.05, w: 2.3, h: 0.65,
      fontFace: SANS, fontSize: 11.5, color: PAPER, margin: 0,
    });
    s.addText("Median enterprise. Source: Forrester 2025.", {
      x: 7.2, y: 4.7, w: 2.3, h: 0.3,
      fontFace: SANS, fontSize: 9, italic: true, color: "9bbacd", margin: 0,
    });

    addFooter(s, "Source: Forrester Wave: LLM Observability, 2025.");
  }

  // ---- Slide 3: Approach ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 2 · APPROACH",
      "A three-layer AI operations stack.",
      "Per-prompt observability + multi-provider routing in one drop-in proxy.");

    const cols = [
      {
        n: 1, label: "GATEWAY",
        head: "Drop-in LLM proxy",
        body: "OpenAI / Anthropic / embeddings-compatible. Single auth header. Fallback chain across providers. Exponential retry. Body-hash cache.",
      },
      {
        n: 2, label: "OBSERVABILITY",
        head: "Per-request log",
        body: "Tokens, cost, latency, errors. Custom properties (feature/env/customer/experiment) become first-class fields. 24h / 7d / 30d windows.",
      },
      {
        n: 3, label: "ECONOMICS",
        head: "Token TCO workbench",
        body: "27 models across 8 providers. Cache + batch math. Tier-based alternative ranking. Price the feature before you ship it.",
      },
    ];
    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.5, ch = 2.55;
    cols.forEach((c, i) => {
      const x = x0 + i * (cw + gap);
      addCard(s, x, y0, cw, ch);
      addNumberMark(s, x + 0.2, y0 + 0.2, c.n);
      s.addText(c.label, {
        x: x + 0.78, y: y0 + 0.22, w: cw - 0.95, h: 0.3,
        fontFace: SANS, fontSize: 10, charSpacing: 4, bold: true, color: CYAN, margin: 0,
      });
      s.addText(c.head, {
        x: x + 0.2, y: y0 + 0.75, w: cw - 0.4, h: 0.55,
        fontFace: SERIF, fontSize: 15, bold: true, color: NAVY, margin: 0,
      });
      s.addText(c.body, {
        x: x + 0.2, y: y0 + 1.4, w: cw - 0.4, h: 1.1,
        fontFace: SANS, fontSize: 10.5, color: INK, margin: 0, valign: "top",
      });
    });

    addFooter(s, "Source: Devkraft Gateway architecture, May 2026.");
  }

  // ---- Slide 4: Gateway diagram ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 3 · ARCHITECTURE",
      "Observability + routing, in one drop-in proxy.",
      "Below: the path of one request through the gateway.");

    // Three-column vertical stack: client → gateway → upstream
    const colW = 2.7;
    const gap = 0.4;
    const x1 = 0.5, x2 = x1 + colW + gap, x3 = x2 + colW + gap;
    const y0 = 2.5, h = 2.6;

    // Box 1 — App SDK
    s.addShape("rect", { x: x1, y: y0, w: colW, h, fill: { color: NAVY }, line: { type: "none" } });
    s.addText("APP / SDK", {
      x: x1, y: y0 + 0.18, w: colW, h: 0.3,
      fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, align: "center", margin: 0,
    });
    s.addText("POST /v1/chat/completions", {
      x: x1 + 0.15, y: y0 + 0.65, w: colW - 0.3, h: 0.3,
      fontFace: MONO, fontSize: 10, color: PAPER, margin: 0,
    });
    s.addText([
      { text: "X-Gateway-Key: ", options: { bold: true, color: GOLD } },
      { text: "Bearer hcp_…", options: { color: PAPER, breakLine: true } },
      { text: "X-Gateway-Property-", options: { bold: true, color: GOLD } },
      { text: "Feature: search", options: { color: PAPER, breakLine: true } },
      { text: "X-Gateway-User-Id: ", options: { bold: true, color: GOLD } },
      { text: "u_42", options: { color: PAPER } },
    ], {
      x: x1 + 0.15, y: y0 + 1.05, w: colW - 0.3, h: 1.4,
      fontFace: MONO, fontSize: 9, margin: 0,
    });

    // Box 2 — Gateway
    s.addShape("rect", { x: x2, y: y0, w: colW, h, fill: { color: PAPER2 }, line: { color: CYAN, width: 1.5 } });
    s.addShape("rect", { x: x2, y: y0, w: colW, h: 0.4, fill: { color: CYAN }, line: { type: "none" } });
    s.addText("DEVKRAFT GATEWAY", {
      x: x2, y: y0, w: colW, h: 0.4,
      fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true,
      color: NAVY, align: "center", valign: "middle", margin: 0,
    });
    const stages = [
      "Cache lookup (sha256 of body)",
      "Target #1 → OpenAI gpt-4o",
      "  retry on 429 / 5xx (exp backoff)",
      "Target #2 → Anthropic Sonnet 4.6",
      "Target #3 → Echo (test mode)",
    ];
    let py = y0 + 0.55;
    stages.forEach((line) => {
      s.addText(line, {
        x: x2 + 0.15, y: py, w: colW - 0.3, h: 0.32,
        fontFace: MONO, fontSize: 9.5,
        color: line.startsWith(" ") ? MUTED : NAVY,
        margin: 0,
      });
      py += 0.36;
    });
    s.addText("Body-hash cache · 3 retries · 5 fallbacks", {
      x: x2 + 0.15, y: y0 + h - 0.34, w: colW - 0.3, h: 0.3,
      fontFace: SANS, fontSize: 8.5, italic: true, color: MUTED, margin: 0,
    });

    // Box 3 — Upstream + Log
    s.addShape("rect", { x: x3, y: y0, w: colW, h: h * 0.55 - 0.05, fill: { color: NAVY2 }, line: { type: "none" } });
    s.addText("UPSTREAM PROVIDER", {
      x: x3, y: y0 + 0.18, w: colW, h: 0.3,
      fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, align: "center", margin: 0,
    });
    s.addText("api.openai.com\napi.anthropic.com\ngenerativelanguage.googleapis.com", {
      x: x3 + 0.15, y: y0 + 0.55, w: colW - 0.3, h: 0.85,
      fontFace: MONO, fontSize: 9.5, color: PAPER, margin: 0,
    });

    s.addShape("rect", {
      x: x3, y: y0 + h * 0.55 + 0.05, w: colW, h: h * 0.45 - 0.05,
      fill: { color: GOLD }, line: { type: "none" },
    });
    s.addText("LOG ROW", {
      x: x3, y: y0 + h * 0.55 + 0.18, w: colW, h: 0.3,
      fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: NAVY, align: "center", margin: 0,
    });
    s.addText("tokens · cost · latency\nattempts · cache_hit · fallback_used\nuser_id · session_id · properties", {
      x: x3 + 0.15, y: y0 + h * 0.55 + 0.5, w: colW - 0.3, h: 0.85,
      fontFace: MONO, fontSize: 9, color: NAVY, bold: true, margin: 0,
    });

    // Arrows
    const arrowY = y0 + h / 2 - 0.07;
    s.addShape("rightTriangle", { x: x1 + colW - 0.05, y: arrowY, w: 0.4, h: 0.14, fill: { color: CYAN }, line: { type: "none" } });
    s.addShape("rightTriangle", { x: x2 + colW - 0.05, y: arrowY, w: 0.4, h: 0.14, fill: { color: CYAN }, line: { type: "none" } });

    addFooter(s, "Source: Devkraft proxy module — proxy.py.");
  }

  // ---- Slide 5: Compatibility ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 4 · COMPATIBILITY",
      "Zero SDK lock-in.",
      "One-line change to base_url, one extra header. Works with the OpenAI, Anthropic, or any compatible SDK.");

    // BEFORE block
    const before = `# BEFORE\nclient = OpenAI(\n    api_key="sk-..."\n)`;

    s.addText("BEFORE", {
      x: 0.5, y: 2.5, w: 4.4, h: 0.3,
      fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: MUTED, margin: 0,
    });
    s.addShape("rect", {
      x: 0.5, y: 2.85, w: 4.4, h: 1.85, fill: { color: NAVY }, line: { type: "none" },
    });
    s.addText(before, {
      x: 0.7, y: 3.0, w: 4.0, h: 1.55,
      fontFace: MONO, fontSize: 12, color: PAPER, margin: 0, valign: "top",
    });

    // AFTER block
    s.addText("AFTER", {
      x: 5.1, y: 2.5, w: 4.4, h: 0.3,
      fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, margin: 0,
    });
    s.addShape("rect", {
      x: 5.1, y: 2.85, w: 4.4, h: 1.85, fill: { color: NAVY }, line: { type: "none" },
    });
    s.addText([
      { text: "# AFTER\n", options: { color: MUTED, breakLine: false } },
      { text: "client = OpenAI(\n", options: { color: PAPER } },
      { text: "    base_url=", options: { color: PAPER } },
      { text: '"https://gw/v1"', options: { color: GOLD, breakLine: true } },
      { text: '    api_key="sk-...",\n', options: { color: PAPER } },
      { text: "    default_headers={\n", options: { color: PAPER } },
      { text: '        "X-Gateway-Key": ', options: { color: PAPER } },
      { text: '"Bearer hcp_xxx",\n', options: { color: GOLD } },
      { text: '        "X-Gateway-Property-Feature": "search",\n', options: { color: PAPER } },
      { text: "    },\n)", options: { color: PAPER } },
    ], {
      x: 5.3, y: 3.0, w: 4.0, h: 1.55,
      fontFace: MONO, fontSize: 10, margin: 0, valign: "top",
    });

    s.addText("One-line change to base_url, one extra header. SDK code stays identical.", {
      x: 0.5, y: 4.85, w: 9, h: 0.3,
      fontFace: SANS, fontSize: 11.5, italic: true, color: NAVY, bold: true, margin: 0,
    });

    addFooter(s, "Source: Devkraft Gateway client setup guide.");
  }

  // ---- Slide 6: Token Economics ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 5 · TOKEN ECONOMICS",
      "Price the model before you ship the feature.",
      "Scenario: 8K input × 1.5K output × 500K req/mo · 60% cache hits · batch on.");

    addKpiTile(s, 0.5, 2.5, 2.95, 1.4, "NAIVE COST", "$23,250", "no caching, no batch");
    addKpiTile(s, 3.55, 2.5, 2.95, 1.4, "WITH CACHE + BATCH", "$8,430", "−64% vs naive");
    addKpiTile(s, 6.6, 2.5, 2.95, 1.4, "CHEAPEST AT TIER −1", "$1,050", "Command R · −95%");

    // Provider chip strip
    const chips = ["Anthropic", "OpenAI", "Google", "Meta", "Mistral", "DeepSeek", "xAI", "Cohere"];
    const total = 9.0;
    const chipW = (total - (chips.length - 1) * 0.15) / chips.length;
    const cy = 4.15;
    chips.forEach((c, i) => {
      const cx = 0.5 + i * (chipW + 0.15);
      s.addShape("rect", {
        x: cx, y: cy, w: chipW, h: 0.4,
        fill: { color: PAPER2 }, line: { color: NAVY, width: 0.5 },
      });
      s.addText(c, {
        x: cx, y: cy, w: chipW, h: 0.4,
        fontFace: SANS, fontSize: 10, bold: true, color: NAVY,
        align: "center", valign: "middle", margin: 0,
      });
    });

    s.addText("Catalog: 27 models across 8 providers. Frontier · flagship · efficient · lite · embedding tiers.", {
      x: 0.5, y: 4.7, w: 9, h: 0.3,
      fontFace: SANS, fontSize: 11, color: NAVY, bold: true, italic: true, margin: 0, align: "center",
    });
    s.addText("Prices captured early 2026; refreshable via single source file.", {
      x: 0.5, y: 4.97, w: 9, h: 0.25,
      fontFace: SANS, fontSize: 9.5, color: MUTED, align: "center", margin: 0,
    });

    addFooter(s, "Source: Devkraft AI pricing catalog — ai_pricing.py.");
  }

  // ---- Slide 7: Observability ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 6 · OBSERVABILITY",
      "Every prompt, every token, every dollar.",
      "What the dashboard surfaces — at the project, feature, user and session level.");

    const sections = [
      {
        head: "KPIs",
        items: ["Requests", "Tokens (in / out)", "Cost USD", "Cache hit rate", "p50 / p95 / p99 latency", "Error rate"],
      },
      {
        head: "Slice by",
        items: ["Model", "Provider", "User ID", "Session ID", "Custom property", "Status code"],
      },
      {
        head: "Drill down",
        items: ["Per-request log row", "Full request body", "Full response body", "Truncated to 64 KB", "Attempts + retry trace", "Fallback path used"],
      },
    ];
    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.45, ch = 2.6;
    sections.forEach((sec, i) => {
      const x = x0 + i * (cw + gap);
      addCard(s, x, y0, cw, ch);
      s.addText(sec.head.toUpperCase(), {
        x: x + 0.2, y: y0 + 0.18, w: cw - 0.4, h: 0.32,
        fontFace: SANS, fontSize: 11, charSpacing: 4, bold: true, color: CYAN, margin: 0,
      });
      const bullets = sec.items.map((t, idx) => ({
        text: t,
        options: { bullet: { code: "25A0" }, breakLine: idx < sec.items.length - 1 },
      }));
      s.addText(bullets, {
        x: x + 0.2, y: y0 + 0.6, w: cw - 0.4, h: ch - 0.7,
        fontFace: SANS, fontSize: 11, color: INK, margin: 0,
        paraSpaceAfter: 4,
      });
    });

    s.addText("Per project: cache TTL · retry policy · daily budget guardrails · target chain.", {
      x: 0.5, y: 5.08, w: 9, h: 0.22,
      fontFace: SANS, fontSize: 10, italic: true, color: MUTED, margin: 0,
    });

    addFooter(s, "Source: Devkraft Gateway dashboard — /proxy.");
  }

  // ---- Slide 8: Reliability ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 7 · RELIABILITY",
      "Stop building try / except / OpenAI in every microservice.",
      "Resiliency primitives the gateway delivers, so your app code stays simple.");

    const items = [
      { head: "Fallback chain", body: "Primary plus up to 4 fallbacks per operation. Tried in priority order." },
      { head: "Exponential retry", body: "On 408 / 425 / 429 / 5xx and network failure. Backoff configurable per project." },
      { head: "Cross-provider failover", body: "Within the same operation type — chat → chat, messages → messages." },
      { head: "Body-hash cache", body: "sha256 of request body, configurable TTL. Cuts cost AND mitigates rate limiting." },
      { head: "Echo provider", body: "Synthetic responses for CI / demos without burning real credits." },
    ];

    let y = 2.4;
    items.forEach((it, i) => {
      addNumberMark(s, 0.55, y, i + 1, { d: 0.36, fill: NAVY, color: GOLD });
      s.addText(it.head, {
        x: 1.05, y: y - 0.04, w: 8.4, h: 0.3,
        fontFace: SERIF, fontSize: 13.5, bold: true, color: NAVY, margin: 0,
      });
      s.addText(it.body, {
        x: 1.05, y: y + 0.27, w: 8.4, h: 0.3,
        fontFace: SANS, fontSize: 11, color: INK, margin: 0,
      });
      y += 0.55;
    });

    addFooter(s, "Source: Devkraft proxy module — RETRYABLE_STATUS, target chain.");
  }

  // ---- Slide 9: Governance ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 8 · GOVERNANCE",
      "An audit trail your security team will sign off on.",
      "Self-hosted, OpenAPI-documented, fully revokable.");

    const items = [
      { head: "Per-project API keys", body: "Rotatable, revokable, scoped. Logged on every gateway call." },
      { head: "Custom properties as standard fields", body: "feature / env / customer / experiment become first-class log columns." },
      { head: "Daily budget guardrails", body: "Advisory in MVP — hard caps on the roadmap with feature-toggle." },
      { head: "Self-hosted SQLite or Postgres", body: "No third-party data path. Optional VPC-only deployment." },
      { head: "OpenAPI documented", body: "Auto-generated /docs (Swagger) and /redoc — auditable surface area." },
    ];

    let y = 2.4;
    items.forEach((it, i) => {
      addNumberMark(s, 0.55, y, i + 1, { d: 0.36, fill: NAVY, color: GOLD });
      s.addText(it.head, {
        x: 1.05, y: y - 0.04, w: 8.4, h: 0.3,
        fontFace: SERIF, fontSize: 13.5, bold: true, color: NAVY, margin: 0,
      });
      s.addText(it.body, {
        x: 1.05, y: y + 0.27, w: 8.4, h: 0.3,
        fontFace: SANS, fontSize: 11, color: INK, margin: 0,
      });
      y += 0.55;
    });

    addFooter(s, "Source: Devkraft Gateway governance posture.");
  }

  // ---- Slide 10: Outcomes ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 9 · OUTCOMES",
      "What changes for the business.",
      "The three impacts the CIO can credibly forecast.");

    const tiles = [
      { kicker: "COST", num: "20–40%", body: "reduction on like-for-like model spend via caching, batch, and tier-down moves." },
      { kicker: "RELIABILITY", num: "p99 ≈ best", body: "of any provider. Outages stop being incidents — they become fail-overs." },
      { kicker: "VELOCITY", num: "0 LOC", body: "to swap models. Engineers ship a feature on Sonnet, switch to Haiku Friday." },
    ];

    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.5, ch = 2.45;
    tiles.forEach((t, i) => {
      const x = x0 + i * (cw + gap);
      s.addShape("rect", {
        x, y: y0, w: cw, h: ch, fill: { color: NAVY }, line: { type: "none" },
      });
      s.addText(t.kicker, {
        x: x + 0.2, y: y0 + 0.2, w: cw - 0.4, h: 0.3,
        fontFace: SANS, fontSize: 11, charSpacing: 5, bold: true, color: CYAN, margin: 0,
      });
      s.addText(t.num, {
        x: x + 0.2, y: y0 + 0.6, w: cw - 0.4, h: 1.05,
        fontFace: SERIF, fontSize: 38, bold: true, color: GOLD, margin: 0,
      });
      s.addText(t.body, {
        x: x + 0.2, y: y0 + 1.6, w: cw - 0.4, h: ch - 1.7,
        fontFace: SANS, fontSize: 11, color: PAPER, margin: 0, valign: "top",
      });
    });

    addFooter(s, "Source: Devkraft engagements 2024-2025; observed outcomes.");
  }

  // ---- Slide 11: Engagement ----
  {
    const s = pres.addSlide();
    applyContentChrome(s, "EXHIBIT 10 · ENGAGEMENT",
      "How we engage.",
      "Three commercial shapes, scaled to AI maturity.");

    const tiers = [
      {
        label: "PILOT",
        weeks: "3 weeks",
        body: "Route one workload through the gateway. Show baseline → optimised cost in real numbers. Hand-over to your team.",
        accent: CYAN,
      },
      {
        label: "PROGRAM",
        weeks: "8 weeks",
        body: "Roll out across all AI workloads. Set up dashboards by team. Define governance policies for prompts and providers.",
        accent: GOLD,
      },
      {
        label: "PLATFORM",
        weeks: "Ongoing",
        body: "Monthly cost / reliability review. Quarterly model-strategy refresh. New-model evaluations on a fixed cadence.",
        accent: NAVY,
      },
    ];

    const cw = 2.95, gap = 0.18, x0 = 0.5, y0 = 2.45, ch = 2.55;
    tiers.forEach((t, i) => {
      const x = x0 + i * (cw + gap);
      addCard(s, x, y0, cw, ch, { accent: t.accent });
      s.addText(t.label, {
        x: x + 0.2, y: y0 + 0.2, w: cw - 0.4, h: 0.3,
        fontFace: SANS, fontSize: 11, charSpacing: 5, bold: true, color: t.accent, margin: 0,
      });
      s.addText(t.weeks, {
        x: x + 0.2, y: y0 + 0.55, w: cw - 0.4, h: 0.55,
        fontFace: SERIF, fontSize: 22, bold: true, color: NAVY, margin: 0,
      });
      s.addText(t.body, {
        x: x + 0.2, y: y0 + 1.15, w: cw - 0.4, h: ch - 1.25,
        fontFace: SANS, fontSize: 11, color: INK, margin: 0, valign: "top",
      });
    });

    addFooter(s, "Source: Devkraft AI Operations engagement framework, FY2026.");
  }

  // ---- Slide 12: Closing ----
  buildClosing(pres,
    "Three steps to a baseline you can defend to the CFO.",
    [
      {
        title: "Workload audit",
        body: "Tell us your top-3 AI workloads and current monthly spend. We deliver a 1-page model-economics audit in 5 business days.",
      },
      {
        title: "Pilot scope",
        body: "Pick one workload to route through the gateway. Define baseline metrics. Sign a fixed-price 3-week SOW.",
      },
      {
        title: "Kick-off",
        body: "Pilot starts in week 3 — baseline → improved metrics in 3 weeks. Full read-out + roadmap by week 6.",
      },
    ],
    "Devkraft Technologies · ai@devkraft.tech · Confidential.",
  );

  return pres;
}

// =====================================================================
// MAIN
// =====================================================================
async function main() {
  const cloudPres = buildCloudDeck();
  await cloudPres.writeFile({
    fileName: path.join(__dirname, "Devkraft_Cloud_Economics_CIO_Pitch.pptx"),
  });
  console.log("✓ Cloud Economics deck built");

  const aiPres = buildAIDeck();
  await aiPres.writeFile({
    fileName: path.join(__dirname, "Devkraft_AI_Operations_CIO_Pitch.pptx"),
  });
  console.log("✓ AI Operations deck built");
}

main().catch((e) => { console.error(e); process.exit(1); });
