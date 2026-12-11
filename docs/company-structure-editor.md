# Company structure editor

The Organization menu opens the new map editor. The legacy /organization entry redirects to /departments?view=map; existing organization mutation routes remain compatible.

## Editing
- Department cards can be repositioned without changing reporting links. Positions persist after reload; Auto restores automatic layout.
- Employee drops distinguish adding another assignment from moving an existing department membership. Moves commit atomically, preserve unrelated memberships and do not implicitly transfer leadership.
- Explicit relationship handles and confirmation dialogs create or replace reporting relationships. Cycles and stale replacements are rejected.
- Search supports people, departments and both. Inspector panels edit composition and leadership, with zoom, pan, branch folding and keyboard alternatives.
- Readable initial zoom, service-style dark/light cards and mobile inspector layouts replace the previous tiny full-chart view.
- Rejected changes display actionable server messages. Failed saves do not present unsaved positions or memberships as saved.

## Verification
875 selected Python tests passed, including 84 organization/backend/browser/navigation tests. Nine additional Node/Chromium tests passed. Synthetic fixtures included 31 employees and 10 departments, persistence/reload, atomic moves, stale write recovery, cycle rejection, reset failure, permissions and desktop/mobile interaction checks.

Production records and Telegram connections were not modified. Production deployment is not verified. Simultaneous independent position saves retain the existing last-write behavior; no position revision protocol was introduced.

## Director hierarchy and frosted cards
The configured active director is the company's only immediate child. Department and reporting branches remain beneath the director, while obsolete links cannot move the director below another node. Without a configured director, the map keeps company-level branches and does not promote anyone automatically. This affects display hierarchy only, not stored memberships or reporting records.

Cards use translucent frosted surfaces, restrained shadows and hairline highlights in both themes. Independent regression: 48 tree/navigation/backend/UI tests and 11 real Chromium integration tests passed, including director hierarchy, drag persistence and failed-save rollback. Previews use synthetic records only.
