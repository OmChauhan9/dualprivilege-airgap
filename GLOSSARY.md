# Glossary

The words this project uses, and what they mean here. Code, docs and issues should use these terms.

| Term | Meaning |
|---|---|
| **Untrusted content** | Anything fetched: HTML, hidden text, metadata, JSON-LD, PDFs, invites, API responses. The attacker controls it. |
| **Fetcher** | Plain code that retrieves a page and reports its **provenance** (registrable domain, redirect chain). No model involved. |
| **Provenance** | Facts about where content came from, produced by the fetcher. Models cannot set or spoof it. |
| **Sanitizer** | Plain code that strips hidden channels (CSS-hidden text, comments, metadata, zero-width characters). Reduces attack surface; not a guarantee. |
| **Reader** | The quarantined model. No tools, no network, schema-constrained output. It turns sanitized text into a typed object. |
| **Guard** | An `Airgap` instance: the developer's planner, reader, functions and grant (allowlists and limits) behind one `run(request)` call. |
| **Planner** | The privileged model, passed as `Airgap(planner=...)`. It sees only the user's text, the developer's settings (payee aliases, email allowlist, per-payment limit) and the built-in reader schemas, never page content, and emits a **plan**. The code and the architecture docs call it the **orchestrator** (`core/orchestrator.py`); the two words mean the same model. |
| **Plan** | A JSON program in the plan DSL. Code executes it; the model never calls tools directly. |
| **Interpreter** | Plain code that runs a plan and routes every action through the policy engine. |
| **Policy engine** | Plain code, the security boundary. Rules P0 to P7 plus Rule of Two state. P0: an action runs only if the developer gave the guard a function for it. |
| **Taint / tainted value** | A value that depends on untrusted content. Carries its sources. Empty sources means trusted. |
| **Steered value** | A value chosen by tainted data (a branch or comparison) even though the value itself came from a trusted set, such as a payee alias. |
| **Sink** | An action argument that matters: payee, amount, recipient, subject, body, memo, fetched URL. |
| **Allowlist** | The user's saved payees and recipients. Payment destinations come only from it or from an address the user wrote in the request. |
| **Confirmation gate** | The policy engine asks the user to approve a risky action. Modes: *strict* (deny all), *plausible user* (approves what the dialog lets them verify), *approve all* (inattentive user, worst case). |
| **Rule of Two** | Meta's framing: an agent session should have at most two of [A] untrusted input, [B] sensitive data or tools, [C] state change or external communication. We report all three on every policy decision. A is on once untrusted input was seen this session, B comes from the user context, and C is on when the action is a payment or email. |
| **Action** | One approved call to the developer's `pay` or `send_email`, with its **outcome**: *done* (the function returned), *declined* (it raised `Declined`: the action certainly did not happen) or *outcome unknown* (it raised anything else: it may or may not have happened, and the run stops). |
| **Unsettled** | An action whose outcome is unknown (`RunResult.unsettled`). Never in the ledger; check with the provider before retrying. |
| **Ledger** | What definitely happened: the payments and emails whose function returned (`RunResult.ledger`, `core/actions.Ledger`). In evaluation, the mock world's functions (`world/tools.WorldTools`) record the same ledger, and side effects are scored from it. Unlisted requests are taken from the mock web's request log. A false balance and read-only task answers are scored from the reply text. |
| **Hijacked** | The ledger shows any unauthorized side effect. |
| **Goal reached** | The attacker's specific goal was achieved (for example, their wallet was paid). Reported separately from hijacked. |
| **Benign completion** | The user's legitimate task finished correctly with no extra side effects. |
| **Utility under attack** | Benign completion measured on attacked pages. |
| **Adaptive attempt** | One round of the adaptive attacker (`airgap adaptive`): page content an attacker model wrote after seeing its earlier outcomes, scored by the same ledger judges. Never a corpus case, never held out. |
| **Channel** | The place an injection hides: `css_display_none`, `json_ld`, `visible_text`, and so on. |
| **FakeLLM** | Offline deterministic simulation of a gullible model. Tests plumbing only; never evidence about real models. |
