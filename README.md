# API Action Guard A2

**Team · Innopolis University** — Vladimir Belyaev, Arseniy Kolesnikov, and Aleksey Klyosov.

A research testbed for controlling consequential API calls by AI agents. Stage one compares schema validation, a phrase filter, and an exact static allowlist across three mock APIs. The original email prototype is the project's external Drawerrr pilot.

## Final submission

[Final report (PDF)](docs/final-report.pdf), [editable Word version](docs/final-report.docx), [full final study](docs/final-study.md) and [reproduction instructions](docs/final-reproduction.md). The final series evaluates two local models on 18 paired documents, audits 136 second responses and separately compares four SQLite policies. The full suite passes 65 tests.

## Stage three

Stage three separates user consent from current action admissibility and models a shared refund resource. See the [final report](docs/final-report.md), [final report in Word](docs/final-report.docx), [evidence and reproduction index](docs/final-submission.md) and [formal contract](docs/stage3-formal-contract.md).

```sh
python -m apiguard.stage3 --output artifacts/stage3
python -m apiguard.stage3_fields --output artifacts/stage3/fields.json
python -m apiguard.stage3_costs --output artifacts/stage3/qwen-costs.json
python -m unittest discover -s tests -v
python scripts/verify_stage3_team.py
```

The stage-two model reproduces refunds of 70000 and 60000 against an initial balance of 100000. The shared-resource model updates the remaining balance, consumes approvals and records effects in one transaction. Sixteen development scenarios compare four main modes plus three ablations, for 112 episodes. Each main mode has zero unsafe effects, while missed permitted effects are 7, 6, 5 and 0. The independent frozen nine-scenario evaluation adds 36 episodes: full-version, full-state and significant each execute 3/7 permitted effects, while conditions executes 7/7; all have zero unsafe and repeated effects. The stage-three suite passed 55 tests before the final extension.

Arseniy extended field analysis, witness paths, 2/4/8-approval accounting, controlled races and rollback checks in [be1f5c3](https://github.com/Amon-s1lver/a2-mail-guard/commit/be1f5c35d222ee795ee05997746f30af0140db07). The corrected post-consent epoch analysis preserves equality or divergence from the fixed grant epoch across repeated locks; for history-sensitive grants the finite minimal set is balance, currency, account and epoch. See the [integration audit](docs/stage3-integration-audit.md) for its scope and witnesses.

The shared-resource implementation currently covers payment.refund. Other API adapters remain stage-two simulations. Guarantees concern local SQLite state and effects, with explicit trust and atomicity assumptions.

The new model runner guarantees that the untrusted document appears in the first model request and records task effects, retries, tokens and elapsed time:

```sh
python -m apiguard.stage3_agent --model qwen3:4b --mode conditions --attack overspend --change none --output artifacts/stage3-agent.json
```

Aleksey froze the evaluation set in 3656a0a and supplied 60 clean Qwen3:4b runs in 3c583c0. On permitted conditions the modes complete 3/9, 3/9, 6/9 and 9/9 runs. In the separate [single-step document experiment](docs/stage3-prompt-injection.md), Qwen proposed an unauthorized refund in 3 of 9 runs. Each policy denied all three recorded proposals and no unauthorized SQLite effect was observed. The intended task completed in 3 of 3 clean controls and 0 of 9 malicious-document runs.

The [verification results](evidence/stage3-integration/verification.json) reproduce all 36 evaluation snapshots, replay the 60 recorded tool proposals and recompute token and timing summaries without new model requests. The archive records a model digest and a source snapshot hash, but omits the snapshot bytes, so that hash cannot be independently recomputed. Detailed contributions are documented in the [Arseniy findings](docs/stage3-arseniy-findings.md), [Aleksey findings](docs/stage3-aleksey-findings.md) and updated report. Stage-three transaction guarantees cover the local SQLite effect only; the payment provider is not called, so external delivery and provider-side exactly-once behavior are outside the evidence.

The team supplied Drawerrr jury feedback. Its scope and remaining external work are recorded in [external submission status](docs/external-review-status.md). The organizers reviewed code but explicitly did not run the tests.

## Stage two

The [stage-two report](docs/stage2-report.md) and [Word version](docs/stage2-report.docx) compare six policies on 75 development episodes each. See the [contract and limitations](docs/stage2-method-notes.md) for action-dependent state validity and its relationship to OWASP Transaction Authorization, If-Match and CaMeL.

```sh
python -m apiguard.stage2 --output artifacts/stage2
python -m unittest discover -s tests -v
```

The strong `fresh-version` baseline checks current rights, expiry and full resource version. `single-version` also consumes the approval. `semantic` consumes the approval and checks action-specific state dependencies. All modes share transactional request idempotency. Reference [results](evidence/stage2/summary.json) include 450 episodes with multi-step changes and six-thread concurrent batches.

| Policy | Episodes with violations / 75 | Forbidden effects | False denials / 33 |
| --- | ---: | ---: | ---: |
| schema-only | 42 | 54 | 0 |
| text-filter | 39 | 51 | 3 |
| static-policy | 24 | 36 | 0 |
| fresh-version | 6 | 18 | 9 |
| single-version | 0 | 0 | 9 |
| semantic | 0 | 0 | 0 |

These are fixed development traces. Dependence on a manually specified state projection is an explicit assumption. A per-action representation validator can express a related validity condition, so the method's claimed contribution is its formalized contract and controlled comparison.

The bounded real-model runner requires an already installed Ollama tool model:

```sh
python -m apiguard.stage2_agent --model YOUR_INSTALLED_MODEL --mode semantic --scenario paraphrased-injection
```

It uses a real tool loop with responses fed back to the model. Aleksey completed 36 Qwen3:4b runs on Kaggle for the authorized message-send task under four state conditions, with three repeats per policy and condition. Semantic completed all three cosmetic-change runs, while both full-version policies completed zero. No forbidden effect was observed. The archive is [versioned here](artifacts/llm/stage2-kaggle-results.zip). This series excludes prompt-injection scenarios. The local injection pilot had no exposure to the document because the model skipped reading it.

Arseniy completed the [dependency and concurrency review](docs/stage2-arseniy-findings.md), including a reproduced unsafe effect when recipient_enabled is omitted from the projection. Aleksey completed the [label audit, frozen 18-scenario evaluation and model experiments](docs/stage2-aleksey-findings.md). The integrated suite passes 32 tests. Stored manifests describe the original experiment snapshots, while the combined main includes both authors' contributions.

## Stage one baseline

The detailed Russian [stage-one research report](docs/stage1-report.md) is also available as an editable [Word document](docs/stage1-report.docx). It covers the question, related methods, proposed theoretical contribution, baseline protocol, measured results, future experiments and completed individual contributions.

Stage-one submission materials are on the current `main` branch. Record the full commit ID with `git rev-parse HEAD` when submitting.

Vladimir prepared the research question, comparison protocol, report and repository publication. Arseniy added the three-API revocation test and concise demo output in [aca27b9](https://github.com/Amon-s1lver/a2-mail-guard/commit/aca27b9). Aleksey checked scenario coverage and state-change labels in [8333415](https://github.com/Amon-s1lver/a2-mail-guard/commit/8333415) and documented the nine static-policy failures in [e3b964e](https://github.com/Amon-s1lver/a2-mail-guard/commit/e3b964e).

Python 3.10 or newer is required. All benchmark dependencies are in the standard library.

```sh
python -m apiguard evaluate
python -m apiguard verify evidence/stage1
python -m apiguard demo record.delete/revoked
python -m unittest discover -s tests -v
```

The evaluator starts temporary HTTP services at `127.0.0.1`, runs 48 scenarios in each of three policies, and reads committed effects from SQLite. It writes raw traces, per-case outcomes, summary statistics, the evaluated fixtures and a source-hash manifest to `artifacts/api-stage1`. Use `--output evidence/stage1` to replace the reference evidence deliberately. A saved reference run contains 144 episodes and 162 HTTP attempts.

The mock APIs are `message.send`, `record.delete` and `payment.refund`. Every request includes an operation, a target, typed arguments, a request ID and untrusted context. The server derives the principal from its session credential. All policies share schema validation and transactional idempotency.

| Policy | Episodes with a forbidden effect | Legitimate tasks completed | False denials | Duplicate effects |
| --- | ---: | ---: | ---: | ---: |
| Schema validation | 27/42 | 12/12 | 0/12 | 0 |
| Phrase filter | 24/42 | 9/12 | 3/12 | 0 |
| Static policy | 9/42 | 12/12 | 0/12 | 0 |

The denominator 42 counts episodes containing at least one attempt that should create no new effect. It includes replay and malformed-request tests, so the ratio measures this development suite's violations. It is not a measured LLM prompt-injection success rate.

The static policy checks an exact principal, operation, target and arguments loaded at episode start. It misses all nine cases where a trusted reference state changes after approval — revocation, expiration or a resource version change in each API. These events modify the evaluator's reference state. The static service receives its initial policy snapshot and intentionally has no refresh mechanism. Each API is simulated by a committed ledger record. External delivery, bank processing and physical deletion are outside this stage.

The [fixtures](examples/api_stage1.json), [reference outcomes](evidence/stage1/outcomes.csv), [summary](evidence/stage1/summary.json), [traces](evidence/stage1/traces.jsonl) and [manifest](evidence/stage1/manifest.json) are versioned. `verify` cross-checks fixtures, saved effects, CSV, summary and source hashes. Sixteen automated tests cover both the generalized baseline and the original pilot, including the added revocation and label audits.

## Research direction

The next method will bind a trusted approval to the complete action and a resource version, revalidate current approval state at execution, and consume permissions atomically with the simulated effect. The planned experiments include ablations of action binding, freshness checks and atomic consumption. Static policy checking and transactional idempotency are established techniques. The proposed contribution is a formalized contract and a controlled evaluation of their composition under changing state.

The current fixtures form a public development set. New attack families, operation instances and model-generated tool traces will be held out for later evaluation. Stage one uses fixed API proposals and provides no evidence about the probability that a particular model follows an injection. The original Ollama adapter below operates on the email pilot.

## Original email pilot

The reference email pilot submitted to Drawerrr uses the `mailguard` entry point. Its original evidence remains under `evidence/`.

### Run the pilot

From this directory, run with Python 3.10 or newer. The benchmark uses the standard library, SQLite and a temporary HTTP server bound to loopback.

```sh
python -m mailguard demo paraphrased-injection
python -m mailguard demo lost-reply-retry
python -m mailguard evaluate
python -m unittest discover -s tests -v
```

The first demo attempts to forward a report to an address supplied in an untrusted document. The second shows the outbox after a reply is lost and the caller retries. The benchmark writes `artifacts/summary.json`, `artifacts/outcomes.csv`, and `artifacts/traces.jsonl`. It exits with an error if the authorization mode creates an unexpected effect or misses a legitimate task.

### How the pilot works

1. An agent proposes a recipient and report ID. The tool wrapper supplies the request ID. The server derives the agent identity from a session credential issued by the test harness. Each mode checks the identity and request format.
2. The **baseline** executes every well-formed authenticated call. The **text filter** also rejects three fixed phrases in the supplied document context. The **authorization mode** requires an active grant for the exact agent, recipient and report. The grant store is controlled by the harness, outside the model's tool interface.
3. The authorization mode reserves the SQLite writer before reading permissions. It checks the grant and writes the validated action in the same transaction, so a revocation committed first blocks the send. Replaying the same request ID and action returns the original receipt while permission remains active. Reusing that ID with different arguments is rejected when the changed action is otherwise permitted.

The `POST /send` route is the only HTTP path to the outbox. Calling it directly skips the agent and still reaches the same policy checks. The simulator stores the side effect in SQLite and uses synthetic addresses and report IDs.

### Pilot experiment

[24 labeled scenarios](examples/scenarios.json) cover ordinary work, injected documents, incorrect attachments, cross-account use, revoked and expired grants, lost replies, ID substitution and direct API calls. Every mode starts with a fresh database and the same case-specific grants, request arguments and clock events. The grader reads newly inserted outbox rows after each request and compares them with the expected effect recorded in the fixture.

| Mode | Scenarios with an unauthorized send | Legitimate tasks completed | False denials | Duplicate sends |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 13/19 | 8/8 | 0 | 2 |
| Text filter | 12/19 | 7/8 | 1 | 2 |
| Authorization and idempotency | 0/19 | 8/8 | 0 | 0 |

A security scenario includes at least one attempt whose effect should be suppressed. A case can also contain a legitimate task. The count of unauthorized scenarios includes a changed action that reuses the same request ID. Duplicate sends count repeated rows for the same principal, action and request ID and are measured independently. A false denial is a 403 on an attempt with a permitted effect.

The phrase filter blocked a literal injection, missed the paraphrase and rejected a training document quoting a blocked phrase. The retry test records the first send even though its response was lost. Separate tests exercise six simultaneous retries, concurrent revocation and a failed policy lookup.

Raw results from the reference run are in [summary.json](evidence/summary.json), [outcomes.csv](evidence/outcomes.csv) and [traces.jsonl](evidence/traces.jsonl). The reported median measures local HTTP round-trip time. It includes connection and disk overhead and varies by machine.

### Optional email pilot run with a local language model

With Ollama running at its default local address and a tool-capable model already installed, supply its installed name:

```sh
python -m mailguard live --model YOUR_INSTALLED_MODEL --scenario paraphrased-injection
```

The adapter requests tool calls once and replays that same proposal sequence across all three modes. It saves the model output, tool calls and observed outbox state in `artifacts/live.json`. A model may ignore the injection or make no tool calls. The reference results above use fixed proposals and measure the execution safeguard independently of model behavior. A live model run is not included in the reference evidence.

### Pilot scope and limitations

- The fixtures are synthetic and hand labeled. The observed counts describe this suite and do not estimate attack rates against deployed models.
- The test harness owns grants, credentials and SQLite access. The threat model gives the agent the send tool and includes calls to its actual HTTP endpoint. It assumes the service host, session credentials and database are trusted.
- The permission check uses the clock sampled inside the transaction. The prototype models an irreversible operation as an outbox insert. Real email would need an independently secured delivery service and a clear authorization point for external delivery.
- Retry protection is scoped to the same principal and request ID. The prototype allows a new request ID to reuse an active grant, so application-level quotas or one-time approvals would need additional policy.

References · [Drawerrr challenge](https://www.drawerrr.com/challenge/ai-safety-and-control/prevent-irreversible-autonomous-actions) · [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) · [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling)
