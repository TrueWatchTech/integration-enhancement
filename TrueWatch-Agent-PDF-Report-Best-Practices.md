# Best Practices: Generating Consistent PDF Reports with a TrueWatch Agent

## Overview

A TrueWatch Agent is well suited to collecting and interpreting observability data. It is
not suited to laying out a document by hand. When an Agent is instructed to "produce a PDF"
with no further structure, the outcome is not repeatable: one run is acceptable, while the
next emits unrendered Markdown, a substituted font, or content that exceeds the page margin
and is truncated.

This document describes the recommended method for producing stable, professional PDF
reports with an Agent. The governing principle is a separation of concerns: **the Agent
decides what the report states; a fixed program decides how it is presented.** When that
boundary is enforced, every report is produced cleanly, on-brand, and correctly formatted,
independent of the data it contains.

## Core principle: separate content from presentation

A dependable reporting pipeline has two responsibilities, kept strictly apart:

- **Content, determined by the Agent.** Collecting the data, interpreting it, and writing
  the summary, findings, and recommendations. This is where the Agent's reasoning applies.
- **Presentation, determined by a fixed generator.** Layout, fonts, tables, charts, colors,
  pagination, and branding. This is code, validated once, that behaves identically on every
  invocation.

The Agent emits structured data; the generator renders that data into the PDF. The Agent
does not draw the document itself.

## Why the Agent should not render the PDF directly

When an Agent renders the PDF on its own, the failure modes are recurrent and cannot be
prevented reliably through prompt wording alone:

- **Unrendered Markdown.** The Agent writes a Markdown document and inserts it into the PDF
  verbatim, so `#`, `**`, and table delimiters appear as literal characters.
- **Font substitution.** A font intended for Chinese, Japanese, or Korean is applied to
  Latin text, which spaces every character apart and renders the report unreadable.
- **Overflow.** Text is drawn without a wrapping frame, so long lines exceed the page and
  are truncated.
- **Inconsistency.** Two reports produced from the same instruction differ in appearance.

These outcomes are not a limitation of the model. They occur because a deterministic layout
task, which belongs in code, has been delegated to the model.

## Recommended architecture

The solution comprises three layers, each with a single responsibility.

### 1. Generator script: the presentation layer

A fixed, validated program reads a structured JSON specification and produces the PDF. It
governs the entire appearance of the report. Because the layout is code, the output is
consistent and correct on every run. The generator requires the `reportlab` library; charts
additionally require `matplotlib` and `pillow`, and degrade to a table when those libraries
are absent.

The complete source is provided in **Appendix A**. The responsibilities of its core
functions are as follows.

| Function | Responsibility |
|---|---|
| `_status_color(v)` | Maps a status value such as OK, Warning, or Down to the status colors green, amber, or red for use in the status column. |
| `_register_font(spec)` | Registers a CJK font only when the specification provides `cjk_font` and the file exists; otherwise it retains the default Latin font, which prevents a CJK font from being applied to Latin text. |
| `styles()` | Defines all paragraph styles for headings, body text, table headers, cells, and key figures in one place, with uniform size, leading, and color. |
| `section(title, S)` | Renders a section heading composed of an accent bar, a title, and a rule, and keeps the three elements together across page breaks. |
| `render_table(block, S)` | Renders a table with a dark header, alternating row shading, automatic status-column coloring, and right-aligned numeric columns; it reduces the font on wide tables so values such as IP addresses fit on one line, and it wraps and paginates automatically with a repeating header row. |
| `render_chart(block)` | Draws a horizontal bar chart with `matplotlib` and returns an image; it returns nothing when the charting libraries are unavailable, allowing the caller to fall back to a table. |
| `cover(spec, S)` | Renders the cover, comprising a title band with the title, subtitle, and metadata, together with up to four accented key-figure chips. |
| `on_page(cnv, doc)` | Draws the running header as a continuation band and the footer with the brand, timestamp, and page number on each page. |
| `build(spec_path, out_path)` | Orchestrates the run: it reads the JSON specification, optionally registers a font, creates the document template, iterates the blocks in order and dispatches each to its renderer, then builds the PDF. |
| `__main__` | Command-line entry point: `python3 generate_report.py spec.json [output.pdf]`. |

**The resulting effect.** Presentation is fixed entirely in code: colors, fonts, tables,
charts, and page furniture are determined by the script, and callers supply only JSON data.
Consequently, every report is consistent and professional; unrendered Markdown, substituted
fonts, and overflow cannot occur; changes in the data never degrade the layout; and a change
to the visual style is made in this one script, after which all reports update uniformly.

### 2. Report skill: method and guardrails

The report skill is more than an entry point that runs the script. It packages the full set
of conventions required to produce a dependable report and provides them to the Agent:

- **Working method:** gather the data, complete the JSON specification, run the generator,
  perform a visual check of the first page, and deliver.
- **Mandatory constraints:** do not write PDF, HTML, or layout code; do not emit a Markdown
  document as the report; do not render the report with any other document tool.
- **Data discipline:** populate each field only from real data, and mark a value `n/a` when
  it is unavailable rather than inventing it.
- **The JSON report specification:** the block types summary, table, chart, and bullets, and
  the fields from which a report is composed.
- **Font rule:** use the default Latin font, and configure a CJK font only when the text
  contains Chinese, Japanese, or Korean characters.
- **One-time setup:** dependency installation and script deployment, as described under
  Setup.

Once the skill is enabled, the Agent follows these conventions automatically when producing
a report; no special wording is required in the task.

**Example of the skill's core instruction**, illustrating how the method section within the
skill is written:

```
Produce reports ONLY by: (1) gather the data, (2) write a JSON spec that matches the
schema, (3) run generate_report.py, (4) render the first page and check it.
You MUST NOT write reportlab/PDF/HTML/layout code. You MUST NOT output a Markdown
document as the report. You MUST NOT use any other document tool. Fill only real
data; use "n/a" when a value is unavailable. Use the default font; set a CJK font
only when the report text actually contains Chinese/Japanese/Korean.
```

**Elements the skill instruction must contain** to ensure the rendering behaves as intended:

- An explicit workflow: **produce a JSON specification, run the generator, perform a visual
  check.**
- Explicit prohibitions: **no self-drawn PDF or layout code, no Markdown as the report, no
  substitute document tool.**
- Data discipline: **populate only real values; mark unavailable values `n/a`.**
- The run command and the generator path, together with the **visual-check** step.
- The **JSON specification schema**, covering block types and fields.
- The **font rule:** default Latin font, with `cjk_font` set only when the text contains CJK.

### 3. Task prompt: orchestration

Because the method and constraints reside in the skill, the task prompt remains concise and
states only the objective. A phrase such as "produce a PDF report" is sufficient to invoke
the report skill, which then performs the mechanics. Layout and formatting rules must not
appear in the prompt. A complete example is provided under "Writing the task prompt".

## Setup

Perform these steps once per Agent, and once per Agent host.

### Step 1 — Install the skill

Upload the report skill package to the workspace skill library, then enable it on the Agents
that are to produce reports. This follows the standard "register globally, then enable per
Agent" procedure.

### Step 2 — Install dependencies on the Agent host

The generator requires `reportlab`; charts additionally require `matplotlib` and `pillow`.
Install them once on the host that runs the Agent:

```bash
python3 -m pip install --break-system-packages reportlab matplotlib pillow
```

`reportlab` is mandatory. `matplotlib` and `pillow` are optional; when they are absent,
chart blocks render as a compact table instead. The `pdftoppm` utility used for the visual
check is normally already present on the Agent host.

### Step 3 — Deploy the generator

Place the generator script at a fixed path that the Agent can execute, for example
`/opt/truewatch/report/generate_report.py`. No further configuration is required; the
deployment is idempotent, and reinstalling has no adverse effect.

## The report workflow

Once the skill is enabled and the host is prepared, every report follows the same path:

1. The Agent collects and interprets the data.
2. The Agent assembles a JSON specification describing the report.
3. The Agent writes the specification to a file, for example `/tmp/report_spec.json`.
4. The Agent runs the generator:

   ```bash
   python3 /opt/truewatch/report/generate_report.py /tmp/report_spec.json output.pdf
   ```

5. The Agent renders the first page and verifies that text is not truncated, tables are
   aligned, and any chart has rendered.
6. The Agent delivers the PDF.

## The report specification

The generator accepts a JSON document composed of ordered *blocks*. All fields are optional
except `title`. The available block types are as follows. `summary` and `text` render a
paragraph. `table` renders columns and rows, with optional status coloring and right-aligned
numeric columns. `chart` renders a horizontal bar chart. `bullets` renders a list. Up to
four key figures are displayed as `kpis`.

```json
{
  "title":     "ICMP SLA & Latency Report",
  "subtitle":  "7-day and 30-day dial test",
  "meta":      "Workspace <workspace-id>  -  <date>",
  "generated": "<timestamp>",
  "footer":    "TrueWatch",
  "kpis": [ ["Devices","9"], ["Avg SLA 30d","88%"], ["Down","2"], ["Alerts","1"] ],
  "blocks": [
    { "type":"summary", "title":"Summary", "text":"One short paragraph." },
    { "type":"table", "title":"Availability & Latency by Device",
      "columns": ["Device","Dest IP","SLA 7d","SLA 30d","Avg ms","Status"],
      "rows":    [ ["core-fw-01","10.0.1.1","100%","100%","0.8","OK"] ],
      "status_col": 5,
      "right_cols": [2,3,4] },
    { "type":"chart", "title":"SLA 30d by device (%)",
      "labels":["core-fw-01","edge-sw-02"], "values":[100, 98] },
    { "type":"bullets", "title":"Findings", "items":["...","..."] }
  ]
}
```

## Rules that maintain reliable output

The following rules are enforced by the skill. They are listed here so that operators
understand the rationale for the pipeline's behavior.

- The Agent does not write PDF, HTML, or layout code; it produces only the JSON
  specification.
- The Agent does not emit a Markdown document as the report.
- Each field is populated only from real data; an unavailable value is marked `n/a` rather
  than invented.
- Fonts default to a standard Latin face, which is correct for English and most Latin-script
  languages. A CJK font is used only when the report text contains Chinese, Japanese, or
  Korean characters.

## Writing the task prompt

The task prompt should state the objective; the method is supplied by the skill. Layout,
fonts, tables, and file formats must not be described in the prompt.

**Example 1: a single report**

```
Analyze the workspace infrastructure and APM health for the last hour,
then produce a PDF report of the findings.
```

The phrase "analyze ... health" invokes the analytical capability that gathers data and
forms conclusions; "produce a PDF report" invokes the report skill that renders the output.

**Example 2: an analysis skill combined with the report skill**

Assume the Agent has both an analysis or RCA skill enabled for the investigation and the
report skill enabled for rendering. A single prompt then drives the two in sequence:

```
Investigate the most recent critical incident in this workspace: identify the
affected service, find a representative error trace, correlate its logs, and
determine the root cause. Then produce a PDF report of the incident containing the
impact, timeline, root cause, and recommended actions.
```

Here, "investigate ... root cause" invokes the **analysis / RCA skill**, which follows its
defined method to identify the failing service, retrieve a representative trace, correlate
the logs, and determine the root cause, producing structured conclusions; "produce a PDF
report" invokes the **report skill**, which places those conclusions into the JSON
specification and runs the generator. The prompt itself contains neither query detail nor
layout detail; the former belongs to the analysis skill and the latter to the report skill.

## Fonts and internationalization

Reports in English or another Latin-script language require no font configuration. Supply a
CJK font only when the report content includes Chinese, Japanese, or Korean text. A CJK font
must not be applied to Latin text, as doing so spaces every character apart and reduces
readability.

## Quick checklist

- [ ] The report skill is enabled on the Agent.
- [ ] `reportlab` is installed on the Agent host, together with `matplotlib` and `pillow` if
      charts are required.
- [ ] The generator script is deployed at a fixed, executable path.
- [ ] The task prompt states the objective only, without layout instructions.
- [ ] The Agent produces a JSON specification and runs the generator, and does not draw the
      PDF itself.
- [ ] A visual check of the first page is performed before delivery.

## Appendix A: Complete source of `generate_report.py`

```python
#!/usr/bin/env python3
"""
Generic report -> PDF generator (TrueWatch).

Build a polished, consistent PDF from a JSON spec made of ordered "blocks".
Reusable for SLA / availability, latency, ops-health, incident and similar
reports. The layout, fonts, tables, colors and page furniture are FIXED here;
the caller (an Agent or a script) only supplies data as JSON. This is the whole
point: the model decides WHAT the report says, this script decides HOW it looks,
the same way every time. It removes the "AI writes its own layout" failure mode
(raw Markdown, broken fonts, no wrapping).

Dependencies
    reportlab              REQUIRED
    matplotlib, pillow     OPTIONAL - only for {"type": "chart"} blocks.
                           If not installed, chart blocks are skipped gracefully.

Usage
    python3 generate_report.py spec.json [output.pdf]
"""
import json
import sys
import os

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm, mm
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_RIGHT, TA_LEFT
from reportlab.platypus import (
    BaseDocTemplate, PageTemplate, Frame, Paragraph, Spacer, Table, TableStyle,
    Image, KeepTogether, HRFlowable,
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# ---------------------------------------------------------------- palette
NAVY  = colors.HexColor("#12233F")
BLUE  = colors.HexColor("#2F6BE0")
TEAL  = colors.HexColor("#0E9AA7")
GREEN = colors.HexColor("#3FB27F")
AMBER = colors.HexColor("#E8A13A")
RED   = colors.HexColor("#D9534F")
INK   = colors.HexColor("#1C2733")
SLATE = colors.HexColor("#5B6B7C")
LINE  = colors.HexColor("#D8E0E9")
ZEBRA = colors.HexColor("#FBFCFE")
CHIPBG= colors.HexColor("#1B3056")
WHITE = colors.white

PAGE_W, PAGE_H = A4
MARGIN = 1.7 * cm
CONTENT_W = PAGE_W - 2 * MARGIN

_TITLE = "Report"
_GEN = ""
_FOOTER = "TrueWatch"
_BASE = "Helvetica"          # default text font family
_BOLD = "Helvetica-Bold"


def _status_color(v):
    v = str(v).strip().lower()
    if v in ("ok", "up", "healthy", "normal", "pass", "stable", "online"):
        return GREEN
    if v in ("warning", "warn", "degraded", "elevated", "slow"):
        return AMBER
    if v in ("down", "critical", "error", "fail", "failed", "offline", "outage"):
        return RED
    return SLATE


def _register_font(spec):
    """Optionally register a CJK TTF. Only use when the report actually has CJK."""
    global _BASE, _BOLD
    path = spec.get("cjk_font")
    if path and os.path.isfile(path):
        try:
            pdfmetrics.registerFont(TTFont("ReportCJK", path))
            _BASE = _BOLD = "ReportCJK"      # a single CJK face for both weights
        except Exception:
            pass                              # fall back silently to Helvetica


# ---------------------------------------------------------------- styles
def styles():
    ss = getSampleStyleSheet()
    S = {}
    S["h2"]    = ParagraphStyle("h2", parent=ss["Heading2"], textColor=NAVY,
                                fontName=_BOLD, fontSize=12.5, leading=15)
    S["body"]  = ParagraphStyle("body", parent=ss["BodyText"], textColor=INK,
                                fontName=_BASE, fontSize=9.5, leading=14.5, spaceAfter=4)
    S["small"] = ParagraphStyle("small", parent=S["body"], fontSize=8.5,
                                textColor=SLATE, leading=12)
    S["bullet"]= ParagraphStyle("bullet", parent=S["body"], leftIndent=10, spaceAfter=3)
    S["cell"]  = ParagraphStyle("cell", parent=S["body"], fontSize=9, leading=12.5, spaceAfter=0)
    S["cellb"] = ParagraphStyle("cellb", parent=S["cell"], fontName=_BOLD)
    S["cellr"] = ParagraphStyle("cellr", parent=S["cell"], alignment=TA_RIGHT)
    S["cellw"] = ParagraphStyle("cellw", parent=S["cell"], textColor=WHITE, fontName=_BOLD)
    S["kpi_lbl"]= ParagraphStyle("kpi_lbl", fontName=_BASE, fontSize=7.5,
                                 textColor=colors.HexColor("#9FB0C2"), leading=9)
    S["kpi_val"]= ParagraphStyle("kpi_val", fontName=_BOLD, fontSize=13,
                                 textColor=WHITE, leading=15)
    return S


def section(title, S):
    bar = Table([[""]], colWidths=[3.5 * mm], rowHeights=[5.2 * mm])
    bar.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BLUE)]))
    head = Table([[bar, Paragraph(title, S["h2"])]], colWidths=[6 * mm, CONTENT_W - 6 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return KeepTogether([Spacer(1, 4), head,
                         HRFlowable(width="100%", thickness=0.7, color=LINE,
                                    spaceBefore=2, spaceAfter=6)])


# ---------------------------------------------------------------- block renderers
def render_table(block, S):
    cols = block.get("columns") or []
    rows = block.get("rows") or []
    status_col = block.get("status_col")
    right_cols = set(block.get("right_cols") or [])
    ncol = len(cols) or (len(rows[0]) if rows else 1)

    # scale down for wide tables so values (e.g. IP addresses) fit on one line
    fs = 9 if ncol <= 5 else (8.5 if ncol == 6 else 8)
    pad = 7 if ncol <= 6 else 5
    base  = ParagraphStyle("tb",  parent=S["cell"], fontName=_BASE, fontSize=fs, leading=fs + 3)
    bold  = ParagraphStyle("tbb", parent=base, fontName=_BOLD)
    rght  = ParagraphStyle("tbr", parent=base, alignment=TA_RIGHT)
    white = ParagraphStyle("tbw", parent=base, fontName=_BOLD, textColor=WHITE)

    head = [[Paragraph(str(c), white) for c in cols]] if cols else []
    body = []
    for r in rows:
        cells = []
        for j in range(ncol):
            val = str(r[j]) if j < len(r) else ""
            if status_col is not None and j == status_col:
                st = ParagraphStyle("st", parent=bold, textColor=_status_color(val))
                cells.append(Paragraph(val, st))
            elif j in right_cols:
                cells.append(Paragraph(val, rght))
            elif j == 0:
                cells.append(Paragraph(val, bold))
            else:
                cells.append(Paragraph(val, base))
        body.append(cells)

    # first (name) column a bit wider; the rest share the remaining width
    first_share = 0.18 if ncol >= 7 else (0.24 if ncol >= 3 else 1.0 / ncol)
    if ncol >= 3:
        first = CONTENT_W * first_share
        rest = (CONTENT_W - first) / (ncol - 1)
        widths = [first] + [rest] * (ncol - 1)
    else:
        widths = [CONTENT_W / ncol] * ncol

    ts = [("GRID", (0, 0), (-1, -1), 0.5, LINE),
          ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad),
          ("TOPPADDING", (0, 0), (-1, -1), 4.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5)]
    if head:
        ts.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
    start = 1 if head else 0
    for i in range(start + 1, len(head) + len(body), 2):
        ts.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
    t = Table(head + body, colWidths=widths, repeatRows=1 if head else 0)
    t.setStyle(TableStyle(ts))
    return t


def render_chart(block):
    """Return an Image flowable, or None if matplotlib/pillow are unavailable."""
    labels = block.get("labels") or []
    values = block.get("values") or []
    if not labels or not values:
        return None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        print("[warn] matplotlib not available; skipping chart:", block.get("title", ""),
              file=sys.stderr)
        return None

    labels = [str(x) for x in labels][:12]
    values = [float(v) for v in values][:12]
    labels, values = labels[::-1], values[::-1]
    h_in = max(1.5, 0.42 * len(labels) + 0.6)
    fig, ax = plt.subplots(figsize=(7.4, h_in), dpi=200)
    ax.barh(range(len(labels)), values, color="#2F6BE0", height=0.6, zorder=3)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=8.5, color="#1C2733")
    ax.tick_params(axis="x", labelsize=8, colors="#5B6B7C")
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#C9D3DE")
    ax.grid(axis="x", color="#EAEFF5", linewidth=0.8)
    ax.set_axisbelow(True)
    vmax = max(values) if values else 1
    for i, v in enumerate(values):
        ax.text(v + vmax * 0.01, i, f"{v:g}", va="center", fontsize=8, color="#33414F")
    ax.set_xlim(0, vmax * 1.15)
    fig.tight_layout(pad=0.5)
    png = "/tmp/_report_chart_%d.png" % (abs(hash(block.get("title", ""))) % 99999)
    fig.savefig(png, transparent=True)
    plt.close(fig)
    return Image(png, width=CONTENT_W, height=CONTENT_W * h_in / 7.4)


# ---------------------------------------------------------------- cover + furniture
def cover(spec, S):
    title = Paragraph(f'<font color="#FFFFFF"><b>{spec.get("title", _TITLE)}</b></font>',
                      ParagraphStyle("t", fontName=_BOLD, fontSize=20, leading=23))
    lines = [[title]]
    sub = spec.get("subtitle")
    meta = spec.get("meta")
    if sub:
        lines += [[Spacer(1, 2)],
                  [Paragraph(f'<font color="#BFD2F2">{sub}</font>',
                             ParagraphStyle("s", fontName=_BASE, fontSize=11, leading=14))]]
    if meta:
        lines += [[Spacer(1, 1)],
                  [Paragraph(f'<font color="#8FA6C6">{meta}</font>',
                             ParagraphStyle("m", fontName=_BASE, fontSize=8.5, leading=11))]]
    band = Table(lines, colWidths=[CONTENT_W])
    band.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY),
                              ("LEFTPADDING", (0, 0), (-1, -1), 16),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 16),
                              ("TOPPADDING", (0, 0), (0, 0), 14),
                              ("BOTTOMPADDING", (0, -1), (-1, -1), 14)]))
    out = [band]

    kpis = spec.get("kpis") or []
    if kpis:
        accents = [BLUE, TEAL, AMBER, GREEN]

        def chip(lbl, val, accent):
            inner = Table([[Paragraph(str(lbl), S["kpi_lbl"])], [Paragraph(str(val), S["kpi_val"])]])
            inner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), CHIPBG),
                                       ("LINEBEFORE", (0, 0), (0, -1), 3, accent),
                                       ("LEFTPADDING", (0, 0), (-1, -1), 9),
                                       ("TOPPADDING", (0, 0), (0, 0), 7),
                                       ("BOTTOMPADDING", (0, -1), (-1, -1), 7)]))
            return inner

        n = min(4, len(kpis))
        cells = [chip(kpis[i][0], kpis[i][1], accents[i % 4]) for i in range(n)]
        chips = Table([cells], colWidths=[CONTENT_W / n] * n)
        chips.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                                   ("TOPPADDING", (0, 0), (-1, -1), 0),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        out += [Spacer(1, 6), chips]
    out.append(Spacer(1, 10))
    return out


def on_page(cnv, doc):
    cnv.saveState()
    if doc.page > 1:
        cnv.setFillColor(NAVY)
        cnv.rect(0, PAGE_H - 6 * mm, PAGE_W, 6 * mm, stroke=0, fill=1)
        cnv.setFillColor(colors.HexColor("#9FB0C2"))
        cnv.setFont("Helvetica", 7.5)
        cnv.drawString(MARGIN, PAGE_H - 4.4 * mm, _TITLE[:90])
    cnv.setStrokeColor(LINE)
    cnv.setLineWidth(0.5)
    cnv.line(MARGIN, 1.2 * cm, PAGE_W - MARGIN, 1.2 * cm)
    cnv.setFillColor(SLATE)
    cnv.setFont("Helvetica", 7.5)
    left = f"{_FOOTER}  ·  Confidential"
    if _GEN:
        left += f"  ·  Generated {_GEN}"
    cnv.drawString(MARGIN, 0.85 * cm, left)
    cnv.drawRightString(PAGE_W - MARGIN, 0.85 * cm, f"Page {doc.page}")
    cnv.restoreState()


def build(spec_path, out_path="report.pdf"):
    global _TITLE, _GEN, _FOOTER
    with open(spec_path, encoding="utf-8") as f:
        spec = json.load(f)
    _register_font(spec)
    _TITLE = spec.get("title", _TITLE)
    _GEN = spec.get("generated", "")
    _FOOTER = spec.get("footer", "TrueWatch")
    S = styles()

    doc = BaseDocTemplate(out_path, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                          topMargin=MARGIN, bottomMargin=1.7 * cm, title=_TITLE, author=_FOOTER)
    frame = Frame(MARGIN, 1.5 * cm, CONTENT_W, PAGE_H - MARGIN - 1.5 * cm, id="main")
    doc.addPageTemplates([PageTemplate(id="tpl", frames=[frame], onPage=on_page)])

    E = cover(spec, S)
    for block in (spec.get("blocks") or []):
        btype = block.get("type")
        title = block.get("title") if btype != "cover" else None
        if btype in ("summary", "text"):
            if title:
                E.append(section(title, S))
            if block.get("text"):
                E.append(Paragraph(block["text"], S["body"]))
        elif btype == "bullets":
            if title:
                E.append(section(title, S))
            for it in (block.get("items") or []):
                E.append(Paragraph("• " + str(it), S["bullet"]))
        elif btype == "table":
            if title:
                E.append(section(title, S))
            E.append(render_table(block, S))
            if block.get("note"):
                E.append(Spacer(1, 3))
                E.append(Paragraph(block["note"], S["small"]))
        elif btype == "chart":
            img = render_chart(block)
            if img is not None:
                head = [section(title, S)] if title else []
                E.append(KeepTogether(head + [img]))   # keep heading with chart
            else:
                if title:
                    E.append(section(title, S))
                lbls = block.get("labels") or []
                vals = block.get("values") or []
                if lbls and vals:
                    rows = [[str(a), str(b)] for a, b in zip(lbls, vals)]
                    E.append(render_table({"columns": ["Item", "Value"], "rows": rows,
                                           "right_cols": [1]}, S))

    doc.build(E)
    print("Wrote", out_path)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "report.pdf")
```
