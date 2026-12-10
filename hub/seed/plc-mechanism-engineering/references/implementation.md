# Implementation plan: selection and offline generation hand-off

## Selection versus implementation

- Use `style_detail`/`style_review` for the exact observation and its gaps. A
  matching name, family, or signal list cannot prove equivalent behavior.
- The controller binding plan carries `contract` (exact family, variant,
  revision) and `style` (a separate exact family, variant, revision, target,
  distinguishing features and typed roles). A reviewed record must match both.
  The runtime uses `bucket-elevator` as its policy family for catalog family
  `noria`. This is a mapping between namespaces, not between variants. Ordinary
  and Z mechanisms are never substituted.
- Check actual start/stop authority, independent stops/protections and healthy
  permits, feedback, polarity and assertion direction, startup/feedback timing,
  reset and fresh-start behavior. For example, a delay's native units, a
  retained demand and a projected feedback bit are not interchangeable with a
  literal delay, an edge-triggered start and real feedback. Do not represent a
  VFD, reversing output, level sequencer, or a protected burner as a single
  generic drive just to get a draft.

## Trusted registry

`ImplementationRegistry(path, expected_sha256)` reads an operator-owned file
with `schema_version: 1` and `records: [...]`. Constructor inputs come only
from the application operator. The raw-byte SHA-256 is pinned out of band; it
ensures integrity **relative to that trust root**. The file is not a signature
scheme, a proof checker, or a way to confer authority on a caller-provided
review. Neither registry records nor private evidence belong in source control.

A record has `project_id`, `instance`, `line`, `cabinet`, `controller`,
`contract_pin`, `style`, `review_reference`, `evidence_sha256`, `bindings_sha256`,
`executable`, `ports`, and `dependencies`. The operator is responsible for the
review reference and separately archived evidence digest. Pin every record to
this application scope, even when reusing the same executable policy. Inspect
known drawing/source conflicts before provisioning, not after draft generation.

- `executable` is an existing runnable `specified_policy` validated by
  `executable_contracts.validate_contract`. Its parameters (including the
  start delay and, where applicable, feedback timeout) are part of the
  implementation, not editable user scalars during selection.
- `ports`: exact `{pin, role, assertion}` for input pins and `{pin, role}` for
  `DriveCommand` and optional `FaultLatched`. For inputs, `assertion` is
  `active` or `inactive` relative to the point's documented active level, not
  the contact's resting NO/NC label. Pin names are `ManualStart`, `AutoStart`,
  `Reset`, optional `Feedback` as required by profile, plus `stops.<id>`,
  `permits.<id>`, `faults.<id>`, and the result pins. No unknown or missing
  mapped role is accepted. `Mode` and `Restart` need explicit offline producer
  configuration by the generator, not fake physical point bindings.
- `bindings_sha256`: SHA-256 of a canonical JSON object keyed by role, with
  values `{binding: <exact plan binding>, point: <exact plan point>}`. Use
  `json.dumps(x, ensure_ascii=True, sort_keys=True, separators=(',', ':'),
  allow_nan=False).encode('ascii')`. This guards against switching to a
  different physical point carrying the same metadata and against address or
  polarity changes after review.
- Each required `dependencies` entry has `{id, kind, relationship,
  target_contract, target_instance}`. The chosen plan must bind the exact
  endpoints with the declared relationship, on the same controller.
  An executable edge additionally needs a trusted `execution` object; without
  one, the relationship is descriptive only. Do not replace coordination with
  unsourced offline booleans.

## Reviewed controller-local running permit

A consumer that implements this lowering explicitly opts in by passing
`dependency_adapter: "running_permit_v1"` in `implementation_plan` (or as a
keyword to `resolve`). Older consumers still get a blocked plan when it has
any dependencies. Each exact reviewed `route` requirement adds:

```json
{
  "kind": "running_permit_v1",
  "consumer_pin": "permits.downstream_healthy",
  "producer_feedback_role": "confirmed_feedback",
  "producer_implementation_sha256": "<canonical digest of exact producer registry record>",
  "evidence_sha256": "<digest present in project-pinned review_evidence>"
}
```

`source` in a binding edge is the consumer and `target` is the prerequisite
producer. The exact reviewed relationship string still has to match; its
text is not interpreted as logic. Project-reviewed execution evidence must
cover the complete Boolean condition, polarity and same-scan order; digest
checking establishes provenance under the operator trust root, not the truth
of a technical assertion. The producer must have an exact bound BOOL
`Feedback` input in a feedback policy. An existing, uniquely targeted
physical BOOL consumer permit must remain in the circuit. No new virtual
physical bindings are introduced.

A successful dependent draft has `dependency_graph: {adapter, edges,
schedules}`. Each edge provides `kind`, `controller`, `requirement`,
`relationship`, `consumer`, `consumer_pin`, `consumer_role`, `producer`,
`producer_result` (`DriveCommand`), `producer_feedback_pin` (`Feedback`),
`producer_feedback_role`, `producer_implementation_sha256`, and `evidence_sha256`.
`schedules` maps exact controller IDs to ordered instance IDs, including
independent instances. Use the order within the same cyclic task, calling
each instance once. Each consumer permit equals its normalized physical
permit AND the producer's logical `DriveCommand` from that scan AND the
producer's normalized `Feedback` from that scan's input image. Do not use the
physical command output as feedback, use a previous-scan command, or bypass
normalization. A loss of any operand drops the consumer in the same scan;
existing policy still requires a fresh start edge. This condition does not
diagnose stale-high/stuck feedback or prove contactor integrity. Consumers
unable to implement it exactly must reject the draft.

Blocked or dependency-free plans have `dependency_graph: null`. Cycles,
cross-controller communication, other edge kinds, multiple writers of one
permit pin, links and resource arbitration are unsupported. Do not infer a
startup sequence, resets, or a process order from this limited permit graph.

## Contract for consumers

Use `Catalog.call('implementation_plan', {'plan': plan, 'targets': targets})`
or `registry.resolve(plan, targets)`. The target list contains one
`{controller, environment, language}` per controller, with exact IDs. The plan
is the PLC binding plan, not an unvalidated intake transcript. Validate the PLC
binding plan first, including physical address range/overlap and module evidence;
then resolve using the same active trust root at both selection and generation.

The result is all-or-nothing. `blocked` returns actionable issue codes and no
implementation rows. `draft_candidate` returns exact `scope`, `style`,
`contract_pin`, `implementation_sha256`, `contract`, `inputs`, `results`,
`role_points`, `source_semantics`, and `binding_semantics` for every instance.
It also records `plan_sha256`, `targets_sha256`, and `registry_sha256`. Do not
accept this result back from a client as an authorization token. Revalidate and
re-resolve the exact plan and targets at write time, pass these exact policy and
role maps forward, and separately require real task and offline-adapter inputs.
Do not run a generic initializer or synthesize replacements when resolution fails.

The supported adapter is currently Machine Expert ST using the existing
single-drive policies. Machine Expert LD and Haiwell Happy LD are unsupported
by this adapter; Haiwell Happy ST is not a supported target. Unknown policy,
ambiguous roles, incomplete wiring evidence, unverified geometry, and unsupported
dependencies remain reasons to withhold generation. Draft candidates are not
qualified or deployment approved. Vendor compilation, actual task schedule,
retention and physical I/O verification remain separate gates.

## Managed project trust root and style choices

Both managed consumers should open the **same** catalog via
`ProjectImplementationCatalogs(map_path, map_sha256).open(authoritative_project_id)`.
The two map parameters come from operator configuration only. Take the project
ID from persisted server project state, never a folder name, a cabinet/config
ID, or a caller's path. An unmapped ID returns `None`; do not substitute another
project, the unscoped evidence catalog, or a default implementation. Use
operator-controlled, immutable artifact paths (publish a new pin for edits).

The map shape is `{schema_version:1, projects:[...]}`. Each project record has:

- `project_id`: exact authoritative ID (case-sensitive; ambiguous IDs rejected).
- `implementation_registry`: `{path, sha256}` for its private registry.
- `review_evidence`: array of `{path, sha256}` for archived project review
  artifacts. The registry's `evidence_sha256` must reference one of these files
  and the current bytes must match the pinned digest. The content's engineering
  validity remains the reviewer's responsibility.
- Optional `{path, sha256}` entries named `inventory`, `scheme_trace`,
  `behavior_evidence`, `family_library`, `deep_evidence_registry`, and
  `source_map`. The outer map and selected input bytes are checked before the
  existing evidence loaders validate their domain schemas, source hashes and
  citations. Unrelated project evidence is not opened. Registry records for
  another project are rejected even when a registry path was pinned by mistake.

For the backend picker, call `implementation_choices` with `{project_id,
instance, line, cabinet, controller, contract_pin, environment, language}`.
It returns `choices_available` and a list of `{style, dependencies,
implementation_sha256}` or no choices plus a reason. Always keep the exact
returned style pin, role list and distinguishing features; bind roles to actual
project signals before `implementation_plan`. Neither choosing a style nor
confirming a dependency by name proves that the configured behavior is
executable. The complete plan is mandatory at candidate review and draft write.

Use the project catalog operation rather than the bare `ImplementationRegistry`
for the managed path. It also refuses known source/contract blockers, missing
required roles and dependencies, and contradictions with the exact observed
style revision. A reviewed registry may fill an evidence gap, not erase a
contradictory constraint.
