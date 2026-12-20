# Components

The shipped viewer (`/a/{id}`), project page (`/p/{id}`), and invitation,
key and message pages. Sizes are before [Text scaling](tokens.md#text-size).
Use [tokens.md](tokens.md) for shared dimensions and colours,
[tone-of-voice.md](tone-of-voice.md) for copy, and
[contract.md](../contract.md#the-viewer-page) for service behaviour.

## Header

One row over the content, hairline `--line` at the bottom, zoomed by text
size. Hidden in full screen.

| Part | Viewer | Project page |
| --- | --- | --- |
| Title (h1, 14 bold, one line, ellipsis) | file title | project title |
| Second line (12, muted; deadline wraps as needed) | "12.3 KB · goes to the archive Nov 24, 2026 at 10:00 UTC+03:00", or "12.3 KB · kept until deleted" for a file in Google Drive, or "12.3 KB · in the archive since Dec 17"; in a project: the project title button | "3 files · kept until deleted", or "3 files · in the archive since Dec 17" |
| Buttons, right, gap 12 | Comments (desktop only), Full screen, ≡ | Full screen, ≡ |

**Square button** (`.actions .sq`): 32 × 32, radius 9, `--surface` fill, no border,
icon 19. Pressed: scale 0.95. Focus: 2 px `--blue` outline.

| Button | States |
| --- | --- |
| Comments | Opens and closes comments (`aria-expanded`): the panel, the pins and placing new ones. Carries the [count](#the-count). |
| Full screen | one state |
| ≡ | menu open: `--line` fill, `aria-expanded="true"` |

**Project title button** (`.pmeta`, file in a project): 12/600 in `--blue`,
then the 10 px chevron; the title is cut, the chevron stays. Its touch area
reaches up over the file title (44 px). Tap: the [file list](#file-list-drop-down).

**Archive bar** (`.archive-bar`), under the header of a file or a project in the
archive: "In the archive: read only" on `--surface`, min h 44, 14 px, with
**Restore** (the [banner](#banner)'s blue pill) at the right for its owner, who
stays on the page. A file whose project is in the archive says "Its project is in
the archive: read only" and has no button. Full screen hides it with the header.
In such a viewer comments open and close as elsewhere, but are there to read: a tap
places nothing, no reply field, no actions under a comment or a draft, no review step.
Drafts stay listed and wait.

## Menu (≡)

A column of items fanned out from its button over a scrim
`--scrim`. Each item: a dark label pill (`--ink`, white
14 px, radius 10, padding 7 11) and a 40 × 40 square (`--raised`, radius 12,
icon 20), 44 high, 10 apart. Opened from the header it drops down, right
aligned; from the floating ≡ it opens up or down, whichever has room, on the
side the button keeps to (label on the right when the button is on the left).
It scrolls only when it does not fit. At ≥900 px the viewer uses a compact
raised list: 44 px rows with an icon on the left, a 28 px icon box, a plain label,
and `--surface` on hover or keyboard focus. The list is kept within the viewport;
the project page keeps the fan.

| Order | Item | Viewer | Viewer, full screen | Project page | Project, full screen |
| --- | --- | --- | --- | --- | --- |
| 1 | Show comments / Hide comments | yes | yes | — | — |
| 2 | Full screen / Exit full screen | Full screen on desktop | Exit full screen | — | Exit full screen |
| 3 | Project files | file in a project | file in a project | — | — |
| 4 | Open separately | when the raw origin is set | same | — | — |
| 5 | Share… | yes | yes | yes | yes |
| 6 | Settings… | yes | yes | yes | yes |
| 7 | Account | when accounts are enabled | same | same | same |

**Account** opens the account page in a new tab. The original file or
project stays open, including any text being typed in the comments panel.

Show comments opens comments, with their pins and placing. The desktop menu
shows C (comments) and F (full screen). Latin C and Cyrillic С work, also from a
focused page.

### The count

A number badge (`data-need`) on what opens comments: how many are in **Need
you**, not all comments or this person's drafts; above 99 it reads "99+". No
badge at zero. 11/700, at least 18 × 18, fully round, with a 2 px ring in the
colour behind it, [`--count`](tokens.md#the-dot) with `--count-text`; it overhangs
the top right corner by 7 px. The button's accessible name or description says
"N need you".

| Where | Shown |
| --- | --- |
| Comments button in the header (≥900 px) | always |
| Show comments in the menu | while comments are closed |
| floating ≡ | while comments and the menu are closed |

On a phone the header has no Comments button: the [strip](#strip) says it in words.

## Floating ≡ (full screen)

44 × 44, radius 12, `--glass` with a 12 px blur, white 22 px icon.
In the desktop viewer it only opens or closes the menu. In the narrow viewer
and on the project page it can be dragged and snaps to the nearer side edge,
8 px in.

| State | Look |
| --- | --- |
| rest | translucent ≡; in the narrow viewer and project page, the `corners` icon hints that a double tap leaves full screen |
| dragged | scale 1.08, `--ink` |
| menu open | `--ink`, ✕ icon, no corners; the [count](#the-count) is on Show comments instead |
| comments and menu closed, some need you | the [count](#the-count) at the top right |
| touch long press 500 ms | opens or closes comments; the button then keeps clear of the sheet |
| double tap or double click (second press within 300 ms and 20 px of the first) | closes the menu the first tap opened and leaves full screen |

**Tip** (`.float-tip`, `role="status"`): on entering full screen, beside the
button, above it when there is room, else under it, its edge in line with the
button's side, 8 px from it and from the window's edges. Toast colours
(`--ink`, white), 15 px, radius 14, max w 300, padding 10 10 10 14. Two
lines: "Hold — comments" (viewer only) and "Double-tap — exit full
screen"; under them **Hide** (plain, transparent) and **OK** (`--blue-fill`,
600), h 32 with a 44 px touch area. OK closes it; it shows on three entries
in all. Hide closes it for good in this browser. Escape, a long press, opening the
menu or leaving full screen close it too.

**Unsent drafts.** Full screen has no strip, so closing comments there with
drafts shows the [toast](#toast) "1 draft, not sent yet" with **Review drafts**,
which opens comments on the review screen. Opening comments takes it away, and it
does not replace a toast with another action.

## Dialogs

A card (`.modal`): max 380 wide, padding 16, radius 16, `--raised`, shadow
`0 12px 40px` `--shadow-1`, over `--scrim`. Share and Settings are centred;
Name opens near the top to leave room for the keyboard. Title 16/600. Buttons
at the bottom right, gap 8. Fields and plain buttons use `--field`. A tap on the
scrim or Escape closes. Use the [shared action and field styles](#buttons).

| Dialog | Content | Buttons |
| --- | --- | --- |
| Share | read-only link field + **Copy link** (primary, h 40); status line ("Link copied." or the failure); **Download file** row button with icon, 44 high (viewer only) | Done (plain) |
| Settings | rows: label (muted 14, 4.4em) + control. Name (text field, placeholder "No name"); Theme: Auto / Light / Dark; Text: Normal / Large / Larger; Pins: Normal / Large; Mine / others: Color / Color + shape; Dot: Red / Green / Yellow (the colour of every notification dot, [tokens.md](tokens.md#the-dot)); pin preview, the agent's pin with the dot; "Saved in this browser." | Done (primary) |
| Name | near the top (padding-top 60, so the keyboard leaves it in sight): "What should we call you?", field "Name" | No name (plain), Done (primary) |

Settings controls apply at once; there is no Cancel.

The lower left corner, across from **Done**,
shows the service version in muted secondary text (e.g. `Service v0.2.0`).

## Toast

One per page, white text on `--ink`, radius 20, min h 36, max w 440, blur 20.
Ordinary messages use at most two lines; errors are not clamped. In the narrow
viewer it sits 8 px above the sheet, or under the header when the sheet is full.
In the desktop viewer it sits at the bottom left, beside the panel.

| State | Look | Time |
| --- | --- | --- |
| info | as above | 2.6 s (2.5 s from the menu and the project page) |
| with Undo | **Undo** at the right, 600, `--blue` lightened (60% with white) | at least 5 s |
| error | `--red-fill` background; Undo is white when offered | Most feedback errors: 8 s; menu and project: 10 s; refused name: 6 s |
| waiting | as info, with a spinner like the busy review button's before the text | from 1 s into the first comments load (or a Retry) until it lands |
| slow | as info, with **Retry** in the Undo place | from 10 s into a comments load, or when its retries run out, until it lands or Retry |
| Workspace session | orange text on `--ink`, with an underlined **Sign in** or **Reload page** action | until navigation |

A slow or briefly failing server is not shown as an error: the viewer asks
again quietly (network failure, 408, 5xx) for up to 10 s, which a file kept
in Google Drive may need. Only a refusal (404, a limit, a changed sign-in)
is a red error. Reloading comments already shown waits without the spinner.
Neither state covers another message: the spinner is left out, and **Retry**
waits until that message has gone. When a later poll gets an answer, the
comments load and the slow toast goes.

The session notice reuses the toast action's visible size, touch target and
keyboard focus. When the current form has unsent text, the action opens a
new tab and the notice asks the person to copy that text.

In the account, what was done uses the same toast box, pinned at the top centre
in both layouts without covering the heading on arrival: "Archived · Launch
notes" with **Undo** for ten seconds, "Restored · Launch notes", "File deleted".
What the message is about comes first, then the title. On arrival focus its
**Undo**; when the message goes, move focus only if it had it. A reload does not
show it again.

Inside an open dialog the dialog's own status line speaks instead, because the
toast sits under the scrim.

## Banner

"The file was updated" + **Show** (`--blue-fill` pill, white 600, radius 16). Toast
colours, radius 14, centred just under the header; `role="status"`.
When the file kind is unchanged, **Show** swaps the file in place and leaves
the comments panel, draft review and editor text available. A pin on another
version has its own muted note in the draft row. An agent reply after a draft
acceptance shows **Agent replied again** on the thread, with the original
acceptance alongside the answer it referred to.
After **Show**, temporary viewer request failures keep this banner and
retry in the background without a toast.

## Buttons

| Kind | Class | Look | Used for |
| --- | --- | --- | --- |
| Primary | `.btn.pri` | Plain button size; `--pri` with `--on-color`, weight 600 | Finish review, Accept, Save, Done, Copy link |
| Plain | `.btn` | `--surface` (in dialogs `--field`), 14, h 32, radius 10, padding 0 12 | Back, Edit, Delete, Cancel, Reject, No name, General comment… |
| Big | `.btn.big` | h 36, padding 0 16 | Finish review in the Finish review view |
| Pill | `.all-pill` | `--blue` on `--tint`, 13/600, h 28, radius 14 | "✓ All · N" in the Need you title |
| Link | `.all-link`, `.undo`, `.drop-foot a` | `--blue`, no fill | "Accept all · N", Undo on a decision, "Project page ›" |
| Round icon | `.chev` | 32, radius 16, muted, `--surface` when pressed | ‹ › and fold |
| Send | `.send` | 30 circle, white arrow on `--blue-fill`; disabled `--line` | inside comment and reply fields |
| Site button | `button` | `--surface` with a `--line` border, radius 6 | invite and key pages |

See [control sizes](tokens.md#control-sizes) for visible and touch dimensions.
Plain sheet and dialog controls have a 2 px `--blue` keyboard focus outline;
pressed buttons shrink to 0.97. A disabled sheet button uses opacity 0.35.
Use the existing variant before adding another. Accept and Finish review can
share a sheet because one acts on the current comment and the other publishes
the review.

### Text fields

Reuse the plain dialog field for a short value: minimum height 40, padding
10 × 12, radius 10, 16/20 text, no border. It uses `--field`, changing to `--bg`
with a hairline and 4 px `--tint-2` ring on focus. Comment and reply fields use
the [compose variants](#compose), not a separate input family.

The agent name field of **Create key** and **Connect an agent?**
(`account-agent-name.html`) shows the server's answer about the name as a
**field note** under it (`.field-note`): 4 px below the field and as wide (at
most 320), `--tint` with `--fg` text, radius 10, padding 8 × 12, 14/20 text
(15 at ≤640 px), no border or icon; Text scales it with the page. It is a
calm note: not grey, so it does not read as a second field, and not the red
error toast. It is tied to the field with `aria-describedby`; a refused name
is marked `aria-invalid="true"` and stays in the field as checked, and the
field gets focus back. The field's `pattern` and a `title` that states the
rule let the browser check it first. The code fields (**Connection code**,
**Recovery code**, **Setup code**) do not use the note yet: their answers stay
in the notice at the top of the page or in the panel's status line.

## Segmented control

| Where | Track | Option | Selected |
| --- | --- | --- | --- |
| Finish review: Send to agent / Only publish | `--surface`, padding 2, radius 10 | h 36, 15 px, radius 8 | `--seg-on`, 600, `--shadow-1` |
| Settings | `--field` | radio buttons drawn as segments, h 40, 14 px | same |

## Comments sheet (phone) and panel (computer)

Under 900 px a bottom sheet under the content; from 900 px a panel at the
right with a hairline on its left and a [resize handle](#desktop-panel-handle).
Sizes: see [tokens.md](tokens.md#layout). The narrow sheet: grip (36 × 5 bar,
22 high), body
(scrolls; its title line sticks to the top and is a drag handle), footer.
Every title line ends with the fold button (⌄).

Comments are closed or open, with no mode for adding them. Closed: no pins, the
file works as usual. Open: pins, and a tap on the file places a new comment,
but for one open comment, which a tap closes.

| View | Holds | Footer (phone) |
| --- | --- | --- |
| strip | one line, see below | — |
| list | title "Comments · N", under it "Tap a spot to comment." (13, muted); with nothing to list the title itself is "Tap a spot to comment"; groups; Workspace review notes status and verified link | Finish review… where eligible; Review drafts · N with drafts, General comment… without |
| item | navigation, one comment as a chat or one draft, then "Others" with the rest when pulled to full | reply field where available; Finish review… where eligible; Review drafts · N with drafts, General comment… without in Workspace reviews |
| compose | caption "New draft", field with send | the field itself, so it stays above the keyboard |
| draft preview | title "Review drafts · N" ("General comment" without drafts), Not decided yet, In this review, general comment field | Send to agent / Only publish, Back, Send comments / Publish comments |
| finish | title "Finish review", open comments, drafts to publish, optional final note | Back, Finish review |

There is no button for adding a comment. The hint says "Click" for a mouse and
"Tap" for touch, and follows the pointer in use. It is left out where a tap places nothing.
With drafts, **Review drafts** is the primary action at the bottom right of
the list or thread on both layouts; without, once the drafts have loaded, the
list has a plain **General comment…** there (**Reopen review** when that is
the owner's next step). It is primary when the file takes no pins and has nothing
to list. **Discard** in a new draft offers Undo.

### Desktop panel handle

An 18 × 54 px vertical tab centred on the boundary, with a muted 4 × 24 px
grip and a blue focus outline. Click, Enter or Space opens or closes the panel.
Left and Right resize while the open handle has focus. Drag to the right edge
to fold. The tab stays there and restores the previous width. Closing does not
discard typed text.

### Strip

One line, 14 px, words only, parts joined by " · ", zeros left out. Tap: the
list at middle height; drag: the sheet follows the finger.

| Part | Shown when |
| --- | --- |
| **N need you** (bold) | the [Need you group](#groups-in-the-list) is nonempty |
| N drafts | the person has drafts; **Finish review** (primary) at the right |
| N in progress | sent to the agent and not answered, and no drafts |
| N comments | none of the above |
| N drafts · Tap a spot to add more. | on a phone right after **Add**, with **Done** (plain) at the right: comments are still open with the sheet out of the way. May wrap to two lines. Done closes comments, and the strip is back to its other parts |
| Add a comment | a phone, no comments, outside the archive |
| No comments yet | no comments otherwise: the panel, the archive, a review being finished |
| › | at the end on a phone when there is no Finish review |

The server's comment count stays visible while comments load. Adding a draft
returns to the list and pulses the strip once. On a narrow screen it also folds
the sheet to the strip.

### Groups in the list

Each group starts with a section title "Title · N" (13/600, uppercase, muted).
Empty groups are left out. ‹ › in the item view follow this order.

| Group | Holds | Start | Title extra |
| --- | --- | --- | --- |
| Need you | finished work first, then the agent's questions, then other items that need a decision or attention: proposals, colleagues’ comments awaiting approval and unread replies on own comments | open | "✓ All · N" pill when two or more can be accepted |
| Your drafts | new comments, and comments with this person's decision or reply draft | open | — |
| In progress | `waiting`, `working` | open | — |
| Discussion | published, nothing waits for this person | folded | title is a button with › / ⌄, min h 44 |
| Closed | rejected, unless moved to Your drafts by a personal draft | folded | same |

On your comment, an unread colleague reply leads with “New reply” in Need you.
Local drafts and Closed take precedence; existing agent ordering is unchanged.
Opening the thread marks the current replies read; a reply arriving later stays
new until the thread is opened again.

A folded group opens while one of its items is selected, and all fold again
when the sheet folds to the strip.

### Comment row

A button, min h 44, padding 8 6, radius 10, hairline below (none after the
last).

| Part | Look |
| --- | --- |
| Pin | list pin 28 px, see [pins.md](pins.md) |
| First line | text, 16, one line with ellipsis; "About the whole file: " before it when there is no spot |
| Second line | 14 muted: lead word in colour and bold, " · ", then author, "you" when mine, "N replies" or the time, where the pin is when it is not shown |

| State | Look |
| --- | --- |
| pressed, selected | `--surface` |
| draft (not in Finish review) | `--tint`, no hairline; status in `--muted` like other rows: when, and where if its pin is not on what is shown (the group says it is a draft); selected `--tint-2` |
| spot not found | status in `--red` |
| on another screen | status muted, not bold |

### Item view

| Part | Look |
| --- | --- |
| Navigation | "‹ All" (computer only), "N of M · where" (13 muted, tap: the list at middle height), ‹ ›, fold (phone) |
| Comment | pin, author 14/600 + time 13 muted, text 16; notes ("written before the file was replaced", "picture changed: the spot may have moved", where the spot is; they wrap here, unlike a row's status); on a picture, when the file was replaced since or the pin is not shown, the spot as it was: 96 px square, radius 8, `--hair` edge, a white-and-`--blue-fill` ring at the point, "Under the pin then" beside it (13 muted); "✓ Approved by X", "✕ Rejected by X" or "Awaiting approval · not sent to the agent" (13 muted) |
| Replies | avatar 28 (agent: white star on `--purple-fill`; person: initial on `--orange`, `--blue-fill` when mine), "Agent", "You" or the name |
| Decision | one line under the thread: "✕ Rejected" / "✓ Accepted" (600, `--blue`; Rejected muted), "goes with your review" or "closes with your review", **Undo** at the right |
| Unsent reply | `--tint`, ↩ avatar, "Your reply", Edit / Delete |
| Actions | awaiting approval: **✓ Accept** (primary), **✕ Reject** for a colleague's comment; agent done: **✓ Accept** (primary) |
| Own draft | `--tint`, "Your draft" + time, text, Edit / Delete; editing: field, Save (primary), Cancel |
| Reply field | pill field in the footer: "Reply to the agent…", "Add a reply…" or "Reply to {name}…"; not shown on a rejected comment or with an accept draft |

On a phone, editing a saved comment or reply draft puts the editor across the sheet,
below its author line. The middle sheet caps the field and scrolls long text
inside it. Pull the sheet fully open to give the field the remaining height,
with **Save** and **Cancel** below it. The same field keeps its text and
selection when the sheet changes height.

Published comments and replies render basic Markdown in the item view.
Links use the message's size and wrap with the text; underline them in
`--blue`, reuse the sheet's focus outline and open them in a new tab to
keep the discussion in place. List rows and unsubmitted drafts stay plain
text; a row is a button, not a group of links. Keep the same compose field.

An agent-authored proposal says "Awaiting approval" and offers only **✓ Accept**
when it can be approved. Approval keeps the thread and its pin. It does not
send work to the agent unless the same review sends a reply.

The phone grip expands the active new draft, reply, saved draft edit, general
comment, or final note. While composing a reply or editing a saved reply in
the full sheet, the thread gives its space to the editor. Pull the sheet back
down to read the thread. The field uses the available width and height,
and actions remain reachable above the keyboard. Resizing keeps focus,
selection, and text.

### Compose

On a narrow screen the 16 px field is a pill (radius 20) with the round send
arrow inside. A draft always has a spot. What is about the whole file goes in
the one general comment on the review screen: without drafts the list's
**General comment…** opens it for a note by itself; on a file that takes
no pins (PDF, SVG, archives) that is the only way to write. In the open sheet it grows up to 15% of the available viewport
height, but is at least 40 px before Text scaling. With a hardware keyboard,
Enter sends and Shift+Enter inserts a newline; on touch, Enter inserts a newline
and the arrow sends.

At ≥900 px the field uses radius 10 and a separate adjacent arrow. The field
scrolls internally at its height limit. In a new comment on a computer,
Enter does what the arrow does: save a draft without publishing it.
Shift+Enter, Ctrl+Enter and Meta+Enter insert a newline; plain Enter on a touch
screen also inserts a newline. Put the save and new-line hints together in one
muted note below the field on desktop with a fine pointer. The placeholder is
always "Comment". The note stays visible while typing, wraps if needed and is
not shown in the narrow or touch composer.
Replies and edits still save with Ctrl/Meta+Enter. The item header and reply
stay visible while the thread scrolls. Text limit: 2,000 characters. An empty
field disables send. Focus matches the [plain field](#text-fields).

### Review drafts and finish review

| Part | Look |
| --- | --- |
| Title | "Review drafts · N", or "General comment" without drafts; link to the exact reviewed version when available |
| Not decided yet · N | section title with the "Accept all · N" link at the right when two or more; rows of what waits for a yes |
| In this review | section title (only after Not decided yet); new drafts with where they are, then decided and replied comments, accepted last |
| General comment | field, min h 60, placeholder "General comment"; on a narrow screen, growing the focused field preserves the reading position and keeps a newly wrapped line at the end in view |
| Footer | Send to agent / Only publish; Back and primary Send comments / Publish comments, disabled with nothing to send |

The linked owner of an eligible open Workspace review has a separate
**Finish review…** action even without drafts. In the list and the selected
comment or draft, it uses the left slot of the footer action row. **Review
drafts** uses the right slot. Finish review opens in the same panel with an
optional final note and counts for open comments and
unpublished drafts. **Finish review** publishes those drafts without
requesting edits. Back restores the opener, note and recipient choice. The
close toast offers **Undo** for ten seconds. After publishing, **Reopen
review** uses the right slot, or the left slot when there are new drafts to
review. Reopening retains the earlier exact version links and notes.
The discussion shows **Read review notes** after the first verified write;
a pending update or outcome does not hide the verified link. Long review
notes scroll within the field in the middle sheet. Pulling the grip up grows
the field with the sheet and retains the cursor.

The main list and both confirmation views share two fixed footer slots. The
visible action boxes are 48 CSS px high at every Text size, on phone and
computer. An empty slot or changed label does not move the other slot.
While typing the general comment the recipient control is out of the way.
The name dialog appears at the first publication, not when starting placement
or saving drafts. Dismissing it publishes nothing.

### Read-only history

For a versioned Drive file, the clock icon opens **Versions** in the viewer's
panel on a computer or sheet on a phone. It is to the left of **Comments**
on a computer and **Full screen** on a phone. The current version number is
muted header metadata, abbreviated to “v2” at very narrow widths to leave
room for the project name. The list shares the panel's scroll area and uses the
standard row and selected state. Use the same panel divider on desktop and
the same sheet grip on a phone. Opening the list uses the versions already
included with the file while any known update is checked in the background.
Each row shows the version number and its date and time in the browser's
time zone. The latest row shows **Latest**. The filename is used for
downloading the revision. Missing dates start loading with the viewer and
are filled in as they arrive. A temporary failure is retried in the background.

Choosing an older version highlights its row immediately and shows
**Loading…** at the right. Repeating the same selection during that request
keeps it in progress. The file and the version number in the header change
when the selected file loads, and **Comments** shows the recorded threads in
the same space. If loading fails, restore the displayed version's selection
and offer **Retry**. The comment area shows the capture's scope and a
muted empty state when there are no threads. A thread and its replies use
separate `.msg` rows. **Open latest** returns to the live discussion and its
drafts. **Show on file** reveals the saved pin in its historical content.
The viewer menu includes **Open in Google Drive** for files stored there.
It uses the external-link icon and opens the Drive file in a new tab.
Exact links keep their own read-only viewer for references and downloads.

## Project page

The project's files in its order, on `--bg`, zoomed by text size.

| Part | Look |
| --- | --- |
| Section heading | as a group title, margin 16 0 4 |
| Row (`.pf`) | link, min h 60, padding 8 6, gap 14, radius 10, hairline below; pressed or hovered `--surface`; focus 2 px inset outline |
| Type square | 40 × 40, radius 9, `--surface`, muted 11/700 type ("HTML", "MD", "PNG"…) |
| Title | 16, one line, ellipsis |
| Detail | muted metadata (12 px, 15 px at ≤640 px), "12.3 KB · 2 h ago" |
| Dot, right | 12 × 12 circle in `--dot`, no number, no icon, vertically centred, 4 from the right edge of the row's padding; title and `aria-label` "Needs you" (`role="img"`, so the link reads "… Needs you"). Shown when a comment on the file waits for this person's decision or they have drafts there, their review not finished; nothing else on the row |
| Current file (in the drop-down) | `--surface` (`aria-current="page"`) |

Dots follow the summary while the project page or file list is visible and
update without reloading. There are none before the first answer. A failed
refresh keeps the last result. 12 px zoomed by the default Large text is
about the pin badge's 14.

## File list drop-down

In a file of a project: the project page's rows in a sheet hanging from under
the header, over `--scrim`; max h 80%, bottom radius 16,
full width on a phone, 440 px from 641 px. The current file is marked and
scrolled into view. At the bottom right "Project page ›" (16/600, `--blue`,
44 high). Closes on the scrim, Escape or the title again.

## Empty states

| Where | Text |
| --- | --- |
| Strip, no comments | "Add a comment ›" on a phone; "No comments yet" in the panel and the archive |
| List, no comments | title "Tap a spot to comment" for touch or "Click a spot to comment" for a mouse; "No comments yet" where a tap places nothing |
| Project, no files | "No files yet" |
| Archive in the viewer | "Archive: download it to see the contents." |
| No storage | "This browser keeps nothing: your drafts last only while this page is open." |

Outside full screen the narrow strip stays visible, even with no comments.
Entering full screen closes comments and hides the strip at both widths.

## Invite, key and message pages

A single column (`.join`), max 560, padding 24 × 16, title 20. Use the plain
site button: 15 px text, padding 8 × 16, radius 6, `--surface` with a `--line`
border. The desktop height fits the label and padding. At ≤640 px the button
is at least 44 × 44 before [Text scaling](tokens.md#text-size). The read-only
key field uses the same surface, border and radius, with monospaced text.
Theme follows the shared palette. Text scales `.join` only at ≤640 px; it does
not scale message pages.

The company sign-in page uses the same column and site button. It names the
allowed domain and has one action, **Sign in with Google**. A failed sign-in
keeps that action and explains how to retry. At the home page after sign-in,
show the signed-in email and **Sign out**; this is not a file list or account
settings page.

On a Workspace installation with Drive enabled, **Sign in with Google** asks
for sign-in and Drive access together. An existing session that needs Drive
permission sees **Google Drive access needed** in the same column, with one
primary action, **Continue with Google**. Explain the Google scope and the
configured folder in the page text. Keep the return link and use the account
button's keyboard focus and hit area. Do not add a permanent second sign-in
button to the account page.

## Account and device connection

When account pages are enabled, the signed-in landing becomes **Your
account**. Both entry modes use the same account page. With files or
projects, **Projects** and **Files without a project** come first, with real
links to the work. **Where files are saved** (with files in Google Drive),
**Agent keys** and **Devices** follow in reading and keyboard order; from 900 px they sit in a narrower column to the right.
An empty account stays in one column, starts with agent setup and doesn't
reserve a column for an empty file list.

The lists reuse the [project page](#project-page) row: the type square,
the title, and the size and time under it, in the text colour, not as
underlined links. A project's row has its title in 600 and its file count.
Projects start folded: the square before the title is a button
(**Files in …**, `aria-expanded`) with the `down` chevron, turned right while
folded, that shows the files in place, indented to the title (20 px on a
phone); the title still opens the project page. Opening never moves the row
pressed; 12 px follow an open project's files. Open projects are kept in the
tab (`sessionStorage`), so the reload after Archive, Delete or Undo keeps them.
Within an open project, section headings use the project page's group title
style and files follow the same order as on the project page.
Without scripts, or for an empty project, the square holds the `files` icon
and the files stay listed. On a phone a title takes up to two lines. From
900 px rows are denser, as the service is on a computer: 44 px rows, 28 px
squares, one line per file with its size and time at the right, 15 px
titles and 14 px controls. The row, not the link, carries the hairline and
the hover, so both reach under the actions. Section titles (**Projects**, **Files
without a project**, **Agent keys**, **Devices**) are
[group titles](#groups-in-the-list) without a count. An agent or a device is
a line of 16 px text with a muted status under it ("Key revoked",
"Connected Dec 2, 15:05" in the browser's time zone) and its action at the
right. **This device** stays in sight; the others fold under **Other devices
· N**, a folded group title, however many there are. Their **Sign out**
reads "Sign out device" to a screen reader. **Add an agent**, **Show setup text** and **Account recovery** unfold
in place: 16/600 `--blue`, min h 44, a chevron turned right while folded.

**Where files are saved** lists the **Shared folder** and the person's own one,
**My folder**, as lines with **Open**, which opens the folder in Google Drive.
Without an own folder there is no choice to make: **Add my folder** unfolds
**Create a folder in my Drive** (primary) and a link row for a folder the person
has. With one, **Save new files to** is a [segmented control](#segmented-control) of
**Shared**, **My folder** and **Ask me**, kept at once, with a muted line under
it; **Change my folder** unfolds another link row and **Stop using my folder**,
or, while something is in the folder, says to move or delete it first. What was
done, or why a link was refused, is a [field note](#text-fields) in this
section: a message that tells who can open the files must not disappear like a
toast. A project of the own folder, and a file of it outside a project, has
"My folder · " before its count or size. Never write who has access: the service
does not know it, Google Drive does.

Each project or file has a three-dot **Actions for …** button (32 visual,
44 × 44 touch): the round icon button of the sheet, muted and without a fill
until it is hovered, pressed or open. **Share…**, the move between the two folders,
**Archive** and **Delete…** are 44 px rows. They open in a popover next to the button from
900 px, as wide as its longest row; on a phone use a bottom sheet. Opening
or dismissing actions does not move the list; Escape returns focus to the
trigger. Without the menu script the actions remain in the row.
**Share…** reuses the Share dialog, returns focus to the trigger and copies
the existing link. Show whether sign-in is required. For a project or file of
the own folder, its owner reads "This is in your folder. You set who can open it
in Google Drive." instead, over **Manage access in Google Drive**,
a 44 px row to the folder or the file there. The Share dialog of the viewer and
of the project page says the same to the owner, and nothing to other people.
Somebody who opens a link that Google Drive does not open for them gets **You do
not have access**, whom to ask, and **Try again**, without any title and without
a word about whose folder it is.
A person with an own folder has **Move to my folder** or **Move to the shared
folder…** on a project and on a file outside one; a file of a project goes with
it and has no such row. A move that lets more people in asks first, in a dialog
of the Share kind: "Move “Salary review” to the shared folder?", one sentence on
who will be able to open what, **Cancel** and **Move**; without scripts the same
words are on a page. A move to the own folder happens at once and has a top-centred
[Undo toast](#toast) for ten seconds. Google Drive takes a second or two: the
pressed button says "Moving…" and is disabled. When people were given access to
the item itself, a sentence above the list says that they can still open it and
leads to its access in Google Drive; unlike the toast it stays until the page is
loaded again. After a move to the shared folder the toast has no Undo and goes
after four seconds.
**Archive** acts at once, with the top-centred [Undo toast](#toast). **Delete…**
asks first, in a dialog of the Share kind: "Delete “Launch notes” for good?", for
a project "Delete “Product launch” with its 10 files for good?", what is erased,
that nobody can bring it back, **Cancel** and **Delete** (`.btn.pri`). Google
Drive is named only when something of the item is there. Without scripts, and
when the project changed since the question, the same words are on a page.
What is in the archive is at the end of the lists, under **Archive · N**, a
folded blue line like **Add an agent**, kept open in the tab; none when the
archive is empty. Under it "Read only. Links still open for the people who have
access.", then the same rows: projects first, then files, the newest first, with
"Archived Dec 10" before the count or the size, and "from Landing redesign" for a
file of a project. **Restore** is a button of the row, on a phone a row of the
menu. The menu keeps **Share…** and **Delete…**. A file of an archived
project has no **Restore**, the one put away before it too: the project returns
first.
Without scripts the actions are buttons, under the name when the row gets too
narrow.
Use the `.join` column for other account forms, the compact `.btn` from the
sheet and the existing short dialog field. Keep the same pre-Text dimensions
in both entry modes and the account at narrow and desktop widths. A larger tap target is not a larger
drawn button. The key setup text is the shared read-only multi-line field.
With Google, use the company sign-in screen above. Without Google,
**Connect another device** follows the list of devices, and **Connect a
device** shows the code field when a connection code is active, or explains
how to get one. Keep the setup-code confirmation separate from the short
connection code. In **Devices**, label this session **This device** and sign
out one session at a time. Without Google, **Account recovery** explains
why to save the separate recovery code; the code display reuses the read-only
field and Copy control. The recovery form names what will be signed out before
the person presses **Restore account**.

Under **Agent keys**, show the agent label, not its credential. **Add an
agent** opens one panel; it is already open in an account with no agents. The
**New agent** and **Existing agent** choices stay in place as the fields
change. Above the name, **New agent** says "The agent will be able to read,
change and delete every file and project of the account." Prefill a free name that the person can edit; spaces in it, with any
hyphens next to them, become one hyphen. A refused or taken name is the
[field note](#text-fields) under the name. A full account is said in the
panel's status line, or at the top of the page without scripts. Refusals of
**Issue new key** are at the top of the page. **Create key** shows
**Copy setup** in the same panel, with **Show setup text** for a manual copy.
**Key issued** is not a claim that the agent has used the key.

A link from an existing agent opens the code form directly. Check a complete
code in place; **Continue** is only the form fallback when the script is not
available. **Link agent** confirms the named agent, the account and the files
and projects that will join it, and says that the linked agent and the
account's other agents get full access to each other's files and projects. Editing the code clears the preview; a failed
request can be retried. No second sign-in or new key is part of this path.

**Connect an agent?** is where an agent's helper on the person's computer
asks for a key. It uses the `.join` column of the revoke page: the signed-in
email, the **Agent name** field prefilled as in **Create key**, the primary
**Connect agent** and a **Cancel** link. Say that the agent will be able to
read, change and delete every file and project of the account, that the key
goes to the agent and is not shown, and where to revoke it. The page has one field and one
action, so every answer of the server (a refused or taken name, a changed
request, too many waiting connections, a full account) is the
[field note](#text-fields) under the name, which keeps the name as checked and
gets focus back; only a refused or taken name is marked invalid. The key is
never on the page.

**Connect the extension?** is the same page for the browser extension's
redirect (`chromiumapp.org` or `extensions.allizom.org`) instead of a helper's
loopback address. It has no name field: the text names the browser, says it
"asks to publish screenshots for" the signed-in email (or "this account") on
the server, and says that the
extension gets its own key, not an agent's. The primary action is **Connect
extension**, then a **Cancel** link; answers sit as a line above the button.

**Extensions** follows **Agent keys** in the same column, a
[group title](#groups-in-the-list) over the same rows: "Agent Artifacts for
Chrome" (or "Firefox") in 16 px text, "Connected Dec 2, 15:05" muted under it
and **Disconnect** at the right, read as "Disconnect Agent Artifacts for
Chrome". It acts at once, without a confirmation, and the top-centred toast
(without Undo, 2.6 s) says "Extension disconnected." With none, the section
shows "No extensions connected." When the installation sets
`AA_EXTENSION_URL`, **Set up the extension** follows the list or that line: a
fold like **Add an agent**, open while no extension is connected and folded
otherwise. Inside, an ordered list of three steps in the 16 px text, not rows
(no hairline, no row height): **Get the extension** (the page's plain link,
opening in a new tab) "for Chrome or Firefox", with how to install it in a
muted 13 px caption; "Open it from the browser toolbar on this page: it fills
in this server. Press Connect." with the muted 13 px caption "Opened on another
page, it needs this server:" over the Share dialog's link row (a read-only 40 px field with
this server, **Copy** at the right, its check mark after a copy), read as
"Copy server"; "Sign in if asked and press Connect extension."
With neither keys nor the setting the section is not shown.

Confirm **Revoke key** because the old credential cannot be restored. After
revocation offer **Issue new key** without changing the files or projects.
The muted **GitHub** footer appears on the account and device entry pages.

## Browser extension popup

The popup is built from the product's own styles: `build.py` copies `site.css`
into the package, and `popup.css` adds only what a small window needs. It uses
the [invite and key pages](#invite-key-and-message-pages) column (`.join`),
the [fields](#text-fields) and their notes, the [buttons](#buttons) and the
[toast](#toast). It is 360 px wide and scrolls inside 600 px.

The toolbar icon is `extension/icons/icon.svg`: a `--blue` (`#0a64d8`) rounded
square with white viewfinder corners and the agent star from the
[icons](icons.md), one mark for light and dark toolbars. The 16, 32, 48 and
128 px PNGs in the same folder are rendered from it.

Views, one at a time: **Connect to a server** (the Server field and
**Connect**), **Connecting…**, **This server has no accounts**, **Connect
again** (access revoked), **Settings** (server, **Disconnect**), **Publish
screenshot**, **Published** (the link, **Open**, **Copy link**) and, while a
series has frames, **Series · N frames**.

On **Publish screenshot**, the [segmented control](#segmented-control)
**Visible area** / **Full page** sits above a short preview, then **Agent**,
**Project**, **Title** and the primary **Publish**. **Project** lists the
projects of every agent of the account, another agent's as "TITLE · AGENT", and
**No project**, whose field note gives the server's lifetime: "Without a project
the file is kept 48 hours.", or "… kept until deleted." when uploads go to Google
Drive. For a person with an own folder the list starts with **No project · my
folder** and **No project · shared folder**, the account's default first and
selected, and a project in the own folder has "· my folder" after its name. With
**Ask me** nothing is selected but "Choose a project or a folder", the note says
"Your account asks each time where to save a file." and **Publish** waits for the
choice; the project used last is still selected. When the own folder was removed
in the account meanwhile, the red line says that without a project the file now
goes to the shared folder, and nothing is sent until **Publish** is pressed again.
**Published** names the agent that owns the file: the
project's. In Chrome **Full page** is
disabled and a caption below the control says why. In Firefox, until the
extension has access to all sites, the caption says that **Full page** asks for
it once; the first **Full page** asks the browser, and a refusal keeps
**Visible area**. A failure is one red
(`--red`) line in place of the answer, and **Retry** replaces **Publish**; a
refusal that a Retry would only repeat says what to do next and leaves
**Publish**. The picture and the choices stay. After a change of
**Agent**, **Project** and **Publish** are disabled until that agent's projects
are there; if the server cannot be reached, the red line says so and only **No
project** is left. Under the preview a plain **Add to series**
starts a series with that visible area.

**Series · N frames** (the settings button on the right) shows the frames as
72 × 48 thumbnails in a row that scrolls sideways, each with its number on
`--ink`; then plain **Add frame** and **In 3 s** (`aria-label` "Add frame in 3
seconds", which closes the popup so the page is free for a menu), the primary
**Review and publish** across the width, 16 px below them so the hit areas do
not meet, and the caption "Kept in this browser until published. N frames ·
SIZE", the published file's estimated size. A frame added by the shortcut or
the menu shows at once.

The toolbar badge counts the frames in `--fg` of the light theme and turns
`--blue` for 0.4 s when one is added. **In 3 s** counts 3-2-1 on it in
`--blue`; "!" in `--red` for 1.5 s says nothing was added (a page the browser
does not capture, or 100 frames). The same three items, **Add to series**,
**Add to series in 3 s** and **Open series**, are in the page's context menu
under **Agent Artifacts**; Alt+Shift+S adds a frame.

## Browser extension series tab

The extension's own page (`series.html`), opened by **Review and publish** or
**Open series**. The [header](#header) says "Series" with "N frames · SIZE ·
kept in this browser until published" under it and stays on top. Below, a
1180 px column: the frames on the left and a 320 px panel on the right that
stays in view; below 760 px one column with the panel first, as it is in the
page and in the Tab order. Both parts are zoomed by Text size like the account
pages (`.account-page`).

Each frame: a row with its number (28 px circle, `--surface`, 14/600), the
caption in the [plain field](#text-fields) ("Caption (optional)", `aria-label`
"Caption of frame N"), and plain buttons 38 px wide with the `down` icon (up is
the same icon turned), `down` and `close`: "Move frame N up", "Move frame N
down", "Remove frame N". The first frame's up and the last frame's down are
disabled; after a move, focus stays on the moved frame's arrow. When the column
is too narrow for both, the buttons go under the caption, at the right. Then
the picture, full width with a `--hair` border and radius 10, which can be
dragged onto another frame: a 3 px `--blue` line shows whether it lands before
or after. Under it the tab's title and address as published, 14 `--muted`;
under the last frame the hint "Drag a frame to reorder. Captions show above
each frame on the published page." A caption is saved 0.3 s after typing stops,
and when the field is left.

The panel: **Title** (the first page's title to begin with), **Agent**,
**Project** with its field note, the primary **Publish series** across the
width, the size line ("N frames · SIZE of LIMIT", `.cap`) and a plain **Clear
series**. Over the server's file limit the size line starts with "Over the
LIMIT limit for one file: remove frames to publish." in `--red` and **Publish
series** is disabled. A failure on the way is the popup's red line, and
**Retry** replaces **Publish series** until the series or a choice changes; a refusal that a Retry would only repeat
(the agent's space or the server full, the agent or the project gone) is the
red line with its own next step and no **Retry**. A change of **Agent** waits for
its projects as in the popup; while the account is read, **Agent** waits too.
While publishing, the frames
cannot be moved, captioned or removed, and an **Undo** still on screen goes.
✕ and **Clear series** act at once, with the [toast](#toast)'s **Undo**
("Frame N removed", "Series cleared · N frames"). After ✕ focus goes to the
next frame's ✕, or the previous one's, and to **Undo** when none is left; after
**Clear series** to **Undo**; after **Undo** to the frame's ✕ or to **Clear
series**, and to the "Series" heading when **Undo** leaves with focus on it.
Without a connection the panel says to open the extension from the toolbar and
connect; the series is kept. A connection made, ended or moved to another server
in another window shows at once.

**Published** stands alone in the middle (at most 420 px): the agent that owns
the file and the project, the link, **Open** and **Copy link**, and "The agent was not notified.
It sees the file in its project. The series was cleared from this browser:
frames you add start a new one." Publishing removes only the frames it sent:
frames added meanwhile stay, under the frames' column, with the form below
**Published** (after a `--hair` line; **Open** is then plain, so **Publish
series** is the one primary) and "The published frames were cleared from this browser; N
frames added while publishing stay for a new series."; the next frame added
replaces **Published** with the form. With no frames the page says "No frames
yet" and names the shortcut and the menus.

The published file is the person's, not the service's interface: its title,
"N frames · DATE", then each frame under "Frame N" or "N. Caption" with the
title and address (13, muted), the picture with a hairline border, radius 8,
and a recorded press as a 28 px ring in `--dot-red`.
