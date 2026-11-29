# Unified Library and player redesign

The Library now opens as one paginated collection across all connected accounts. Account shelves and duplicate media shelves have been removed. Account names remain secondary file metadata.

- Grid, Compact, and List views share the same search, sort, filter, and page state. The selected layout is remembered locally.
- All files, Videos, and Audio filters query the complete server index. Sorting offers newest first and name A–Z. Pagination retains access beyond the first 100 files.
- Layout changes use native shared-element transitions where supported, with immediate functional fallback and reduced-motion support.
- The toolbar, search field, empty/error states, result metadata, and loading placeholders have been redesigned for desktop and mobile.
- Videos open in a full-window modal player with smooth entry. Browser picture-in-picture is the smaller playback mode. Speed, subtitles, and diagnostics live in Settings. Keyboard focus, Escape handling, background interaction, and mobile controls were updated with it.

Verification: 58 frontend tests across 9 files pass; ESLint with zero warnings and TypeScript checks pass. Live checks verified all three layouts, saved view after reload, unified search, page 101–106 of 106, and a 320-pixel layout without horizontal overflow. The final browser error log was empty. Earlier player checks verified full-window coverage and native playback; browser picture-in-picture was unavailable in the embedded preview, so its successful enter/return flow is covered by mocked browser API tests.

The existing development services were reused. No production build was run alongside them.
