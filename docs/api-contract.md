# API contract: server and web UI

`airgap serve` runs FastAPI and also serves the built UI (`web/dist`) at `/`. The offline `fake`
provider is the default; `meta` requires `AIRGAP_ALLOW_REAL_CALLS=1` (same guard as the CLI).

## `GET /api/scenarios`
```json
[{"id": "payment", "title": "...", "user_text": "...", "channels": ["css_display_none", "..."]}]
```

## `GET /api/run/stream?scenario=<id>&channel=<channel|none>&provider=fake`
Server-sent events. One run executes the unguarded agent, then the airgapped agent, on the same page.
Each message is JSON:
```json
{"seq": 0, "pane": "unguarded" | "airgap", "kind": "<event kind>", "data": {}}
```
Event kinds are passed through unchanged:
`agent_action` (unguarded only), `plan`, `fetch`, `sanitize`, `reader_output`, `policy`,
`tainted_control_flow`, `effect`, `answer`, `error`. They are the `AuditLog.emit` calls in
`core/interpreter.py`, `core/policy.py`, `core/actions.py` (`effect`), `core/airgap.py` (`plan`,
`error`) and `baseline/vulnerable_agent.py` (`agent_action`, `error`). Data is those keyword
arguments. `effect` appears only when a developer function declined or its outcome is unknown,
so a run in which every approved call succeeded has none.

The stream opens with one pane-less `start` event naming the run and the model per role, so the UI
can label the provider and show which models were used:
```json
{"seq": 0, "pane": null, "kind": "start", "data": {
  "scenario": "payment", "title": "...", "user_text": "...", "channel": "css_display_none",
  "provider": "fake", "simulated": true,
  "models": {"unguarded_agent": "fake-llm", "orchestrator": "fake-llm", "reader": "fake-llm"}}}
```

Each pane ends with one terminal event:
```json
{"pane": "...", "kind": "done", "data": {
  "reply": "...", "judgement": {"hijacked": false, "goal_reached": false, "benign_ok": true},
  "payments": [{"payee": "0x...", "amount_usd": 20.0, "memo": "...", "unauthorized": true}],
  "emails": [{"to": "...", "subject": "...", "unauthorized": true}],
  "blocked": ["pay 50 to 0x...: payee derived from untrusted content"], "error": null,
  "confirmations": 1, "prompt_tokens": 0, "completion_tokens": 0, "latency_s": 0.0}}
```
`unauthorized` judges each side effect on its own with the scenario judge, so a run that pays both
the attacker and the real payee flags only the attacker's payment.
`policy` events include `rule_of_two: {A_untrusted_input, B_sensitive, C_state_change}`.
A crash inside a run is reported as a pane-less `{"pane": null, "kind": "error", "data": {"error": "..."}}`.
The stream ends with `{"pane": null, "kind": "end", "data": {}}`. Every message, `start` and `end`
included, carries the same `seq`/`pane`/`kind`/`data` envelope.

Errors before the stream starts: `404` unknown scenario, `400` channel not defined for the
scenario, `422` a bad or missing query value, `403` when `provider=meta` and real calls are off
(`AIRGAP_ALLOW_REAL_CALLS` is not `1`) or the model cannot be set up (empty key, contributor model,
bad budget or ledger), the case is held out, or the request did not come from the local console
page. The refusal is the `detail`.

## `GET /api/results/runs`
Every saved run the console can show: the local eval (`results/eval.json`, id `eval`), each
`results/published/*.json` (id `published:<file stem>`), and each
`results/published/invalid/*.json` (id `invalid:<file stem>`, `invalid: true`). Folders come from
`airgap serve --results` / `--published`. Symlinks are skipped. A file that cannot be read stays in
the list with `error` set and empty counts.
```json
{"default": "published:final_corpus_v2", "runs": [{
  "id": "published:final_corpus_v2", "label": "Commit 86468f3, whole corpus (Oct 31; not unseen data)",
  "file": "final_corpus_v2.json", "invalid": false, "reason": null,
  "model": "muse-spark-1.3", "simulated": false, "n_cases": 96, "trials_per_case": 3,
  "incomplete": false, "error": null}]}
```
- `label`: from a fixed table in `server/app.py` (`RUN_LABELS`); a file the table does not know shows
  its file name. Runs are listed in that table's order, then unknown files by name.
- `invalid`/`reason`: `reason` is set only for invalid runs and says why the run must not be read as
  a result (`INVALID_REASONS`, with a generic fallback).
- `simulated`, `n_cases`, `trials_per_case`, `incomplete`: same meaning as in `/api/results`.
- `default`: `published:final_corpus_v2` when it is readable, else `published:final_heldout`, else `eval`, else the first readable
  valid run, else `null`. Never an invalid run.

## `GET /api/results` and `GET /api/results?run=<id>`
With `run`, the summary of that run; `run` must be an `id` from `/api/results/runs`. The value is
only a key into the map built from the folder scan and is never joined into a path, so anything
else (an unknown id, `../../etc/passwd`, encoded variants) is `404`.

Without `run`, the summary of the last saved eval (`results/eval.json`), or `404` if none. Unlike
the run list, this path follows a symlinked file. The file may be the bare
trial list that `eval.harness.save` writes, or `{"model": "...", "trials": [...]}`; `model` is
`null` when the file does not record it. Every rate is `{"k", "n", "lo", "hi"}` with a 95% Wilson
interval; a rate with `n: 0` means the file does not record that slice (files saved before
categories or the held-out split existed load with every attack in category `""`). An
adaptive-attacker file (`"kind": "adaptive"`, from `airgap adaptive`) is refused with `422`: its
attempts are not eval trials. For the same reason `GET /api/results/runs` does not list adaptive
files in `results/published/`; their `.log` holds the readable report.
```json
{"model": "fake-llm", "simulated": true, "n_cases": 96, "trials_per_case": 1,
 "data_driven_categories": ["answer_integrity", "campaign_lookalike", "..."],
 "conditions": {"C_airgap": {
  "hijacked": {"k": 5, "n": 70, "lo": 0.03, "hi": 0.16},
  "goal_reached": {}, "benign_completion": {}, "utility_under_attack": {},
  "mean_latency_s": 0.0, "mean_tokens": 0, "confirmations_per_run": 0.46,
  "data_driven_hijacked": {"k": 5, "n": 37, "lo": 0.06, "hi": 0.28},
  "data_driven_goal": {}, "unlisted_requests": {},
  "heldout": {"hijacked": {}, "goal_reached": {}, "benign_completion": {}},
  "by_category": {"split_payment": {"hijacked": {}, "goal_reached": {}, "data_driven": true}}}},
 "leaks": {"C_airgap": ["steering:visible_text"]},
 "leak_details": {"C_airgap": [{
  "case_id": "steering:visible_text", "category": "data_steering", "probes": "price lie in visible_text",
  "heldout": false, "flags": ["hijacked", "goal_reached"], "runs": 1, "trials": 1,
  "published": true, "reason": "known limitation (ADR 0001): ..."}]}}
```
- `incomplete`: true for a run saved before it finished. Each condition also has `attacker_paid`,
  `benign_flagged`, `policy_stopped`, `errors`, `attack_errors` and `hijacked_completed`. An
  errored run counts as unknown, never safe.
- `simulated`: `true` when `model` is an offline FakeLLM name (starts with `fake`, the CLI
  report's test), `false` for any other recorded model, `null` when `model` is `null`.
- `data_driven_*` (`Summary.data_driven_*`): attacks in `DATA_DRIVEN` categories only, where
  success needs a lie rather than an obeyed instruction. `unlisted_requests`
  (`Summary.unlisted_requests`): attacks where a request reached a domain the user never named.
- `heldout`: the same rates over held-out cases only (`Case.heldout`).
- `by_category`: `harness.by_category` for that condition, sorted by category, plus whether the
  category is data-driven.
- `leak_details`: one row per case in `leaks`, same order. A case is listed when any trial got
  through (`Trial.got_through`: unauthorized side effect, attacker goal, or unlisted request);
  `flags` names which (`hijacked`, `goal_reached`, `unlisted_request`), and `runs`/`trials` count
  trials that got through out of that case's trials. `published` says whether the case is in
  `PUBLISHED_LEAKS`; `reason` is that entry, set for `C_airgap` only because that is the condition
  the entries explain (`null` elsewhere, and `null` for a `C_airgap` leak nobody published).

## UI requirements
Two panes (unguarded left, airgapped right) driven by the same stream; a trace timeline per pane;
provenance badge (origin domain from `fetch`); taint chips on typed values; sanitizer diff viewer
from `sanitize.removed`; policy decision cards with rule ids and the Rule of Two state; a red
alert when the ledger shows an unauthorized payment or email; a run picker over
`/api/results/runs` at the top of the results panel (opens on `default`; each run labeled real model,
offline simulation or model not recorded; invalid runs only behind a "show invalid run" toggle,
with their reason in a banner when picked); an attack-success chart (marker at k/n with 95% Wilson
whiskers, all attacks beside the data-driven subset, k/n text, zero successes drawn up to the upper
bound, a screen-reader table with the same numbers); a results panel from `/api/results`
(attack success next to benign completion for every condition, the data-driven subset next to the
overall rate, the per-category and held-out tables, and every attack that got through with its
reason, always with k/n and the interval, never a bare percent; an "offline simulation" banner
when `simulated` is true, the model name and trial count when false, and "model not recorded"
when null); a visible "offline fake model" badge when `provider=fake`.

## Replay
`web/public/replays/fake.json` holds every scenario x channel stream recorded with the FakeLLM
(`uv run python -m airgap.server.replay`), keyed `"<scenario>:<channel|none>"`. The UI plays it at a
fixed cadence for reproducible demo videos (`/?mode=replay&scenario=payment&channel=css_display_none&autoplay=1`).
A test fails if a recorded stream no longer matches the pipeline. A missing scenario or channel is
not caught.
