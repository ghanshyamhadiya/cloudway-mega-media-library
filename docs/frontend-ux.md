# Frontend UX and wireframes

## Principles

Build a mobile-first accessible Next.js/React/TypeScript responsive web app. Use provider capability data to hide/disable unsupported actions; show account, freshness, sync/download progress and actionable normalized errors. Never display provider secrets or generic provider username/password forms. Desktop is information-dense, not merely stretched mobile. Controls meet touch-target, keyboard, focus, contrast, reduced-motion and screen-reader requirements.

## Information architecture

Desktop: top search/status bar; sidebar for Dashboard, Cloud Accounts, All Files, Recent, Favorites, Downloads, Settings; main area with account filters, breadcrumbs, list/grid and details panel.

Mobile tabs: Home, Files, Accounts, Downloads, Settings. Use compact top bar, full-screen browser, bottom sheets for filters/actions, sticky active-download status, and touch-friendly list/grid control.

## Mobile wireframe description

```text
┌──────────────────────────────┐
│ My Cloud       Search   Menu │  compact, sticky top bar
├──────────────────────────────┤
│ Accounts: 3 selected   Edit  │  opens account/filter bottom sheet
│ Syncing TeraBox… 18,420 files│  status is descriptive, not spinner-only
├──────────────────────────────┤
│ All files         List | Grid│
│ Personal / Movies           >│  breadcrumb becomes horizontal/compact
│ ┌──────────────────────────┐ │
│ │ movie.mp4               ⋮│ │  row: name, provider/account, size, date
│ │ TeraBox · Personal 2.4 GB│ │
│ └──────────────────────────┘ │
│ ┌──────────────────────────┐ │
│ │ photos                  >│ │
│ │ MEGA · Main · Folder     │ │
│ └──────────────────────────┘ │
│                              │
│ Downloading 48%        View  │  sticky only while active
├──────────────────────────────┤
│ Home Files Accounts Down Set │  labeled bottom navigation
└──────────────────────────────┘
```

Selecting a row opens file details/action bottom sheet. Filters are checkboxes grouped by provider/account and include clear/apply. Search is debounced and reports selected account scope. Preserve navigation/filter state on back.

## Connection UX

`Connect Cloud Storage` shows provider-specific cards. TeraBox says “Continue to TeraBox” and launches official authorization after backend creates state; show Connecting, Connected/Syncing, denied, expired and reconnect outcomes. MEGA wording and form remain provisional until the official-tool POC chooses a safe mechanism. If credentials are required, use a dedicated secure form with no persistence/autofill ambiguity, clear transient-use copy and never redisplay password.

Account cards show friendly name, masked account identity, normalized status, enabled switch, storage only when verified, last check/sync, indexed counts, and Browse/Sync/Reconnect/Disable/Remove actions. Removal requires confirmation describing metadata/credential cleanup.

## State and error patterns

Represent Loading, Refreshing, Syncing, Downloading, Paused, Completed, Retrying, Rate limited, Authentication required and Provider unavailable. Skeleton existing layouts; allow browsing indexed data during sync. If total is unknown, show counts/phase rather than false percentage. Example: “TeraBox authorization may have expired. Reconnect to resume syncing.” Preserve raw details only in safe support correlation IDs.

Empty states distinguish no accounts, no indexed files yet, filters with no result and provider unavailable. Offline/stale views show last indexed time. Mutating buttons use pending state and idempotency protection.

## Desktop adaptation

At wide breakpoints keep persistent sidebar, table columns, resizable details pane and multi-select account filter. Search remains global; breadcrumbs and sort are visible. At narrow widths collapse secondary metadata and actions into the bottom sheet/overflow. Do not rely on hover.

## Validation

Prototype at 320px through desktop widths; keyboard-only and screen-reader passes; automated accessibility checks; zoom/reflow; touch device tests; slow network and 100k-result pagination; status/error comprehension usability tests. Playwright eventually covers auth, account connect result, filtering, search, folder navigation, download status, disconnect and reconnect, but no Phase 1 code is part of this deliverable.
