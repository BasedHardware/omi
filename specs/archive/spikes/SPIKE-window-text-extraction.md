# Spike: selected-window text extraction

## Question

Can selected windows yield speaker names and content text through window metadata and accessibility traversal, without Screen Recording permission or persisted screenshots?

## Result

Partially answered. Accessibility exposed text from Chrome, Warp, and Obsidian in this host session without Screen Recording permission. Notion exposed no text-like nodes. Meeting speaker detection was not tested because no meeting application was available in the observed window inventory.

## Findings

- The computer window inventory returned application identities and window IDs, but empty titles for most applications. Screen Recording permission was denied earlier in this session. A picker cannot assume inventory titles are available.
- Chrome exposed 801 AX-tree lines, including 258 text-like lines. Observed roles included textfield, webarea, statictext, and heading.
- Warp exposed 6 AX-tree lines, including a textarea containing terminal output. Terminal text can be available without OCR.
- Obsidian exposed 801 AX-tree lines, including 253 text-like lines. The result includes sidebar text, so collecting all text is not equivalent to identifying relevant document content.
- Notion exposed 13 AX-tree lines and no text-like lines in this probe. This observation does not establish that all Notion windows lack accessible text.
- The 801-line Chrome and Obsidian results must not be treated as complete inventories. Large accessibility trees need bounded traversal and explicit coverage reporting.
- No screenshots were captured or retained by this experiment. No inference request was made. These are host-tool observations, not proof that the coach bundle has equivalent accessibility permission.

## Evidence

Read-only computer helpers executed on 2026-12-01:

```javascript
const windows = await computer.windows();
const win = await computer.window({app: 'Google Chrome'});
const tree = await win.ax({all: true, maxDepth: 40});
```

The same traversal was performed for Notion, Warp, and Obsidian. Counts are counts of returned formatted lines, not API-level object totals or performance measurements.

| Application | Returned tree lines | Text-like lines |
|---|---:|---:|
| Notion | 13 | 0 |
| Google Chrome | 801 | 258 |
| Warp | 6 | 1 |
| Obsidian | 801 | 253 |

Text-like roles were selected with `/statictext|textarea|textfield|webarea|heading/i`. Private window content is intentionally omitted from this report.

## Implications for the plan

- Use accessibility as the first feasibility path for text-bearing windows. Window metadata alone does not establish readable content or active-speaker identity.
- Distinguish unsupported or inaccessible windows from windows that are genuinely empty. Show a visible capture status rather than pretending context is available.
- A fallback based on OCR still needs an in-memory pixel capture and Screen Recording permission. Text-only persistence does not eliminate that permission requirement.
- The picker must distinguish multiple windows from the same application even when titles are unavailable, without capturing unselected window content.
- Speaker hints require a separate meeting-app experiment. Participant names in a tree do not prove which participant is speaking or how observations align with transcript turns.
- Local-only inference remains a separate requirement. Successful AX extraction says nothing about model quality or a user-managed loopback server's downstream behavior.

## What was NOT explored

- Meeting applications, active-speaker indicators, or speaker/transcript time alignment.
- Coach-bundle accessibility permission and direct native AX API integration.
- OCR, transient screenshot capture, or Screen Recording permission recovery.
- Window closure, ID reuse, selection changes, pause/stop races, or background polling cost.
- Redaction, relevance classification, prompt injection resistance, persona learning, or suggestion quality.

## Recommendation

Proceed to task slicing with AX extraction as a candidate, not a universal solution. Before implementing speaker attribution, validate a supported meeting application using synthetic participants and explicit capture selection. Treat inaccessible windows as visible unsupported states until a permission-backed OCR path is separately verified. Do not ship a claim of universal screen understanding from this probe.

## Prototype cleanup

The probe used transient read-only eval expressions. No standalone prototype script or production code was created.
