# Multi-window workspaces

The **Workspaces** panel can save a named layout, open a copy in a new window,
open a saved layout in another window, and delete saved layouts. An optional
group can link the order-flow venue, symbol and interval between windows on the same
origin. Drag tabs to reorder them, or use the left/right tab buttons. Click **Save this
workspace** after changing the name, label, tab order or Order Flow controls.
The active tab and Order Flow filter/study controls are saved. Other dashboard
controls, uploaded files, fetched snapshots, calculations, drawings, window
size and monitor position are not saved or synchronized. Re-upload a CSV or
manually reload the selected venue in each window.

**Open copy in new window** saves a separate workspace with a new ID, so edits
to its settings do not alter the original. **Open saved in new window** opens
the same saved workspace ID; if multiple windows save that ID, the last save
wins. Windows do not automatically synchronize data. To link settings, enter
the same case-sensitive group in each window, check **Link venue, symbol & interval**
and click **Share to group** (or change one of those settings). A receiving linked
window updates those controls and clears its old snapshot; manually reload the
data. The link is opt-in, same-origin and only active while windows are open;
it does not share files, snapshots, filters, sessions or other settings, and is
not a reliable network transport. Save each workspace to retain its link choice.

Use normal operating-system window controls to move a window to another monitor.
Cross-window drag-and-drop tabs, split panes, synchronized live feeds and
automatic window/monitor layout restore are not implemented.

In the desktop launcher, the button requests another local pywebview window.
In a normal browser it opens a browser window; pop-up blocking may require
permission. Saved settings are JSON files in `data/workspaces` for the normal
web app, `%LOCALAPPDATA%\AstroTrade\workspaces` for the Windows launcher, and
`~/Library/Application Support/AstroTrade/workspaces` on macOS. Desktop
settings survive changes in the launcher's random local port. A web server
exposed to other users has no per-user workspace isolation; don't save secrets
in workspace settings. The desktop server remains bound to localhost and uses
its existing session protection.

The backend and desktop bridge have automated tests; the browser UI was checked
in a simulated DOM. Native multi-window behavior and monitor movement still need testing on actual Windows
and macOS builds; the Windows build was previously blocked by GitHub billing.
