# Structure and verification by format

Start with the user's required format and any existing template. Keep the
structure and visual style consistent with what the reader already uses.

| Deliverable | Structure | Check after creation or a change |
| --- | --- | --- |
| Report or analysis | Put the answer and its implications first. Use sections for supporting evidence, tables for lookups, and figures for patterns. Keep units, period, and source with the numbers they qualify. | Check changed claims and dependent totals, charts, labels, and conclusions. Open the export and inspect tables, links, figures, and page breaks. |
| Presentation | Follow the existing deck and theme. For a new deck, organize slides around the audience's decision or takeaway. Give each slide a clear job. | Render every touched slide and adjacent slides. Check titles, alignment, legibility, overflow, order, and any speaker notes or animation the change touches. Preserve the editable deck when a review copy uses a different format. |
| Document, guide, or process | Use a clear reading order, stable headings, real step names, and code or examples where the reader needs them. Keep agreed workflows, decisions, and open points in the project source. | Check affected steps in order, and follow referenced links, headings, and examples. Inspect the exported document where the format matters. |
| Spreadsheet or data file | Use the existing sheets and data model. For new work, name sheets and columns, and distinguish inputs, formulas, and results so the reader can trace them. | Recalculate affected formulas and verify dependent totals, references, units, filters, and charts. Inspect the delivered sheet or export with a compatible reader. |
| Screenshot, image, or diagram | For visual feedback on a shipped screen, capture the real interface and frame the area under review with enough context. Keep the layered or vector source when one exists. | Inspect the changed area at its intended display size. Check crop, readability, legends, and the position of existing annotations. |
| Interface or interactive prototype | Follow the interface workflow below. | Test the affected user path in the intended viewer with its real controls and inputs. |

Use the lightest supported review format that preserves the requested outcome.
HTML works for structured, clickable browser review, Markdown for readable or
copyable text, PNG for screenshot pins, and PDF for fixed page layout. Check
`artifacts_cli.py me` for supported types and size limits. If the editable
document uses a format the viewer cannot render, keep it in the project and
share a faithful review export. Use a separate downloadable original only
when requested or needed for the handoff. PDF, SVG, and archives support
whole-file comments. If page- or element-level pins matter, use supported
views and stable page or screen anchors.

For Markdown, keep YAML front matter when the source needs it: the viewer shows
selected metadata (status, ID, owner notes and tests), while downloads preserve
the original block. Square-bracket IDs
beginning `[R-`, `[AC-`, `[D-`, or `[Q-` render as compact labels outside code
blocks. Mermaid fences render offline in the viewer; use its common diagram
types such as flowcharts and sequence diagrams. Mermaid Tiny does not include
architecture or mind map diagrams. The reading page follows the WB.CAD light
and dark theme; wide tables, diagrams, and code blocks scroll within their own
area on phone widths. Mermaid diagrams open fitted to the visible area and have
Fit, zoom out, and zoom in controls. Their palette follows browser theme
changes while open, and the viewport supports keyboard scrolling when zoomed.

## Interface workflow

1. **Read the product references and establish the baseline.** For an
   existing product, open the relevant shipped screens and read its interaction
   contract and design system. Reuse the shipped CSS, components, tokens,
   wording, and behavior. For a new interface, first record the relevant
   colors, type, components, states, and tone in the project. Follow its
   existing documentation layout or use `docs/design/` with `README.md`,
   `tokens.md`, `components.md`, `tone-of-voice.md`, and, where used,
   `icons.md` and `icons/`. Use the same structure in the working folder
   when there is no repository. If the repository has a design checker,
   follow the required document format, including its vocabulary and icon
   definitions.
2. **Define the flow before polishing.** For a new or redesigned flow, show a
   numbered wireframe from the first user action to the result, with actual
   control labels and the transitions between states. Review the flow with
   the person before polishing it. For a contained change, identify the
   entry point, changed state, and exit using the product's existing screens.
3. **Build the smallest faithful preview.** Prefer a preview of the patched
   product for existing interfaces. A visual-only change can use screenshots
   from the running preview. When product code cannot be used, reuse its
   actual styles and components in the interactive mockup and carry over
   the controls, states, and transitions in the affected flow. Label a mockup
   and a running-product preview accurately. Cover realistic content,
   including long input and waiting, failure, retry, Undo, or recovery states
   when the flow provides them. Keep the review page focused on what the
   reviewer should try.
4. **Verify the affected scenario from entry to result.** Run it at a narrow
   and desktop width, in light and dark themes where supported, and with
   default and enlarged text where the product offers that setting. Check
   keyboard focus, touch gestures, visible size and hit target, scrolling,
   and long text. For an expanding editor, measure the input itself and
   verify that the visible area grows, text and caret survive, and save
   controls remain reachable with the on-screen keyboard. For a reversible
   action, perform it and use Undo. For states carried over from a shipped
   interface, compare the rendered controls, labels, and available actions
   with the live component. Exercise each action in the affected state,
   including existing actions adjacent to the change. Repeat previously
   agreed scenarios the patch could affect. Store reusable checks in the
   project where they will run for later revisions. Say which checks used a simulated viewport or
   keyboard and which ran on a real device when that matters.
5. **Review and release.** Show the verified preview before proposing a live
   interface change. Follow the project's approval rules and obtain explicit
   approval before publishing an interface change to the live product.
   Record approved changes to behavior or presentation in the relevant
   design or contract file in the same change as the implementation. Run
   the project's design and browser checks. For Agent Artifacts, run
   `python3 skill/agent-artifacts/scripts/design_check.py .` plus the design
   tests required by the repository. Source guards complement browser
   verification.

## HTML inside Agent Artifacts

- Deliver one self-contained HTML file. Inline CSS and JS, embed images as
  data URLs or inline SVG where appropriate, and use system fonts. The
  sandbox has no network and blocks `fetch`, `eval`, `new Function`,
  string timers, and browser persistence (local/session storage, cookies,
  and IndexedDB). Keep interactive state in JavaScript memory.
- Use stable, readable IDs for sections, controls, and likely pin targets.
  Pins use the ID where possible, or tag/class selectors and positions from
  a nearby ID, plus saved text. Preserve these anchors through revisions.
  If an intentional change detaches a pin, explain it in the thread.
- Give separate screens stable hashes such as `#list` and `#note`. Use a
  `section` with a heading or accessible name for each screen so comments
  can retain the screen context.
- To link within the service, use `/a/{id}` or `/p/{id}` with an optional
  hash of up to 64 letters, digits, or `_.:-`, in the same tab. Queries,
  `/raw`, and `/download` make ordinary links. Use
  `target="_blank" rel="noopener"` for links to other sites.
- Design browser reading for phone width first. Include the viewport meta
  tag, use readable text (aim for at least 15 px on phones) and 44 px tap
  targets, and verify text contrast of at least 4.5:1 for normal text in
  supported themes. Pair color cues with text or shape. Follow the product's
  design tokens and established control-sizing rules when reusing its UI.
