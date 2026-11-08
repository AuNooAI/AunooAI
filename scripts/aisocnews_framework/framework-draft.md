# **A Composable RFP Framework for AI SOC, Agentic SOC and SOC Automation**

Version 0.9, public draft for comment · 4 November 2026 · Oliver Rochford

## **Summary**

AI SOC products are hard to evaluate before you buy them. Vendors describe autonomous analysts, but in our research most practitioners were using AI for enrichment, investigation summaries and report drafts. Buyers get little independent help in telling the two apart. Gartner's selection criteria are open only to its clients, and most of the RFP checklists published openly were written by vendors.

This framework is an open alternative for CISOs, SOC leaders and procurement teams. It applies whether you are buying a standalone investigation layer, a platform that extends or replaces SOAR or the SIEM, agentic features from a platform you already run, or a managed service that runs on AI. It combines a method for testing products in your own environment, which is where most vendor claims can be checked, with a bank of 216 RFP requirements that you assemble into an RFP that fits your needs. Vendors are welcome to use it to prepare their answers.

This is version 0.9, a public draft. Comments on any requirement are welcome until 7 December 2026.

## **Why AI SOC purchases go wrong**

### **What production use shows**

Gartner expects 70% of large SOCs to pilot AI agents for Tier 1 and Tier 2 work by 2028, and predicts that only 15% will get measurable improvements without structured evaluation ([Help Net Security, September 2026](https://www.helpnetsecurity.com/2026/09/09/prophet-security-evaluating-ai-soc-agents/)). Its Hype Cycle for Security Operations placed AI SOC agents at the Innovation Trigger in 2025, with 1% to 5% adoption ([Help Net Security, March 2026](https://www.helpnetsecurity.com/2026/03/26/future-ai-soc-vendor-claims/)), and moved them to the Peak of Inflated Expectations in 2026 ([reported on Dropzone AI's blog](https://www.dropzone.ai/blog/gartner-hype-cycle-security-operations-2026)).

The [2026 SANS SOC Survey](https://www.sans.org/research/security-operations-report) found that 79% of SOCs use AI or ML tools, but only 36% have built them into a defined workflow. In the SOC-CMM 2026 Maturity Report, which covers about 200 SOCs, 10% said AI gave them excellent value and 71% reported some value or none ([The Hacker News, June 2026](https://thehackernews.com/2026/06/only-10-of-socs-say-theyre-getting.html)).

Vendor performance figures are often impossible to check, because many never define the metric. A promise of "50% faster investigations" means little without a baseline and test conditions. A fall in alert counts can simply mean that signals were suppressed ([Help Net Security, March 2026](https://www.helpnetsecurity.com/2026/03/26/future-ai-soc-vendor-claims/)).

Prophet Security's 2026 survey reports that up to 40% of organisations have turned off detection rules they lacked the capacity to handle, and that 57% still need a person to review every AI decision before an alert closes ([Help Net Security, September 2026](https://www.helpnetsecurity.com/2026/09/09/prophet-security-evaluating-ai-soc-agents/)). The same survey found that 72% of AI users tried to build their own tools, and that 46% of those builds were stopped, never reached production or were replaced by a commercial product. A vendor published these figures, and we treat them as an indication only. If you are weighing an internal build, score it on the same rubric as the commercial products.

### **Gaps in existing RFP templates**

Most published material treats accuracy as one number. Vendors report accuracy or false-positive reduction without saying how many real attacks the product closed as benign, and a high score can hide exactly that failure. One practitioner ran an LLM against 348 known false positives and a single synthetic attack. It scored 71% accuracy and missed the attack ([Help Net Security, March 2026](https://www.helpnetsecurity.com/2026/03/26/future-ai-soc-vendor-claims/)).

Few templates ask what stops a model's decision from becoming an unauthorised action, although a system prompt only tells a model how to behave and cannot enforce anything. Alert fields carry text that attackers wrote, which makes prompt injection an operational risk, yet few templates turn the OWASP and MITRE ATLAS guidance on agent security into RFP questions. When a vendor changes its model, buyers seldom get notice, the option to stay on the old version, or test results that show what changed.

None of the templates we reviewed asks whether an integration returns data as it stood when the alert fired or as it stands when the product queries it, although the answer decides how you can evaluate the product and what an audit can reconstruct later. Few templates ask about sovereignty, such as where inference runs, whether models can run in region or on premises, or whether the product works disconnected. Only UnderDefense's report maps capabilities to NIS2 and DORA articles, and none of the other templates we reviewed maps to the EU AI Act, NIST AI RMF, ISO/IEC 42001, DORA or NIS2. None compares a standalone product with the AI features you already license from your SIEM, XDR or productivity suite vendor. And all of those we reviewed are documents or spreadsheets, with no stable requirement IDs and nothing that procurement tools can read.

The sources do broadly agree on some requirements: graduated autonomy with a person approving consequential actions, an evidence trail that can be audited, testing on the buyer's own data, integration with the existing SIEM and data lake, limits on data use and model training, and pricing that stays predictable when alerts spike. Every RFP built from the framework includes them. The material we reviewed, with the versions and dates we used, is listed at the end of this document. Where we say a template lacks something, we mean that we did not find it in that version.

### **Questions that favour some vendors**

Some common RFP questions reward a particular architecture or sales posture more than fit for your SOC. Each of the questions below has a fairer alternative.

|  |  |  |
| :-: | :-: | :-: |
| \*\*Question to avoid\*\* | \*\*Problem\*\* | \*\*Ask instead\*\* |
| How many integrations do you support? | Rewards count over depth | Which of our alert sources do you investigate end to end, and which do you only ingest? |
| Do you cover triage through case closure? | Penalises investigation products that hand off to an existing SOAR | Which steps do you perform, and how do you hand off the rest? |
| Is your pricing predictable? | Every vendor says yes | What would you invoice for our baseline month and for a week at three times normal alert volume? |
| What share of alerts do you resolve autonomously? | Rewards closure volume | What share of malicious alerts did you close as benign, and how did you measure that? |
| Are you recognised by Gartner or IDC? | Measures analyst relations effort as much as product fit | Which customers in our sector relied on you during a live incident? |

### **Market conditions**

The market is consolidating. In August 2026, Cribl bought the technology assets of Radiant Security's AI SOC product ([Cribl press release](https://cribl.io/news/cribl-advances-ai-powered-security-operations-with-new-ai-soc-acquisition/)). In September 2026, Palo Alto Networks bought Console, which automates identity and IT operations tasks, for its Cortex platform ([Security Boulevard](https://securityboulevard.com/2026/09/palo-alto-acquires-console-to-expand-cortex-agentic-security/)). After an asset purchase, your contract can stay with a company that no longer owns the product. That is why the framework asks about ownership, runway and acquisition commitments (C0.01 to C0.03, C0.09) and asks for termination rights on a change of control (K1.11).

Platform vendors are also folding agentic features into licences you may already hold. Microsoft includes Security Copilot with Microsoft 365 E5, with an allowance of 400 Security Compute Units a month per 1,000 users, up to 10,000 a month in total ([Schneider IT Management](https://www.schneider.im/microsoft-365-e5-security-copilot-now-included/)). If one platform vendor generates more than 70% of your alerts, put its included AI into the evaluation as a competitor. A standalone product then has to show measurable value beyond it, on the same alerts. If your tools come from many vendors, investigation across them (A1.01, X8.01) deserves more weight.

Pricing models differ too much to compare list prices. UnderDefense, an MDR provider, puts Dropzone AI at about $36,000 a year for 4,000 investigations, and Prophet Security at about $50,000 for 5,000 investigations with a $10 overage charge ([UnderDefense pricing comparison](https://underdefense.com/blog/ai-soc-pricing/)). D3 Security sells Morpheus in fixed annual tiers by daily alert volume ([D3 Security pricing page](https://d3security.com/morpheus/pricing/)). Per-investigation prices rise when alerts spike, while per-endpoint and flat prices do not. K1.02 therefore asks every vendor to price the same three workloads: a baseline month, a week at three times normal alert volume, and 24 months of growth.

## **How to evaluate products**

Test each product against the work you intend to give it, using your own alerts, integrations and operating constraints, and agree the acceptance criteria before testing starts.

Use live shadow mode to assess investigation quality and operating fit, controlled attacks to test known malicious activity, and a separate tenant to test actions and safety controls. Frozen evidence gives you repeatability and a fair comparison, and your buying scenario may call for further capability tests as well.

The evaluation qualifies a product for a defined scope and autonomy level, so deploying it more broadly requires further evidence.

### **Before the evaluation**

Write a test plan covering:

1. **Scope.** Name the alert classes, data sources, assets, capabilities and autonomy levels being evaluated, including important low-volume cases as well as common alerts.
2. **Acceptance criteria.** Set limits for false closures, analyst workload, latency, cost and missing evidence, and define any errors that cause immediate failure. State whether an error budget refers to observed test results or to an estimate of production performance.
3. **Baseline.** Measure the current process on comparable work: decision quality, analyst effort, elapsed time, backlog and cost. Include existing licensed capabilities where they are a realistic alternative.
4. **Sampling.** Specify how cases will be selected, reviewed and counted, and fix the sample size, stopping rules and retest rules before scoring begins.
5. **Test conditions.** Record the configuration, model, prompts, policies, tools, integrations and permissions. After a setup period, freeze the scored configuration, and record any later changes and evaluate them separately.
6. **Resources and terms.** Name the buyer's test owner and adjudicators, estimate analyst hours, and agree vendor involvement, evaluation fees, data handling, retention and deletion.

Give each vendor the same opportunity to configure its product before scored testing, and keep tuning cases separate from the final test set. When a vendor fixes a problem, preserve the failure and the earlier results.

### **How much testing you need**

A practical starting point is two weeks of scored shadow mode for a narrow evaluation, or four to six weeks for broader coverage, plus setup time. Extend the test when volume, operating cycles or unresolved findings leave important gaps.

| Test | Narrow evaluation | Broader evaluation |
|---|---|---|
| Live shadow mode | Selected alert classes, including critical cases; independently review a stratified sample | All proposed sources and alert classes, with enough review to assess important subgroups |
| Adversary emulation | Around 10 distinct scenarios covering the proposed scope | Around 30–60 scenarios across relevant attack families, contexts and failure conditions |
| Repeated investigations | Where applicable, around 100 frozen cases, each run three times | A larger stratified set, with additional runs where verdicts vary |
| Agent security and action controls | Every applicable acceptance test | More attack variants, concurrent work, integration failures and recovery tests |
| Evidence and contract review | Export and reconstruct sampled decisions; review contractual commitments and data flows | Broader reconstruction, failure recovery and data-flow verification |

These are planning allowances, not evidence of a particular accuracy level, so choose sample sizes around the claims and risks you are assessing. If the team cannot evaluate every candidate adequately, reduce the shortlist.

### **Shadow mode on live alerts**

Run the products read-only on the same eligible alert stream, and record every alert offered to each product, whether it was ingested, its disposition, and any failure or timeout. Reconcile the counts, so that unfinished work cannot disappear from the results.

Analysts should record their verdicts before seeing the product's output. A second reviewer looks at disputed cases and at a sample of agreements, especially benign closures, and the adjudicator assesses the underlying evidence before reading the product's conclusion. Record uncertain labels as uncertain, rather than forcing every case into benign or malicious.

Select review samples by alert class, severity and disposition, record the sampling probabilities, and weight the results when you estimate overall rates from an unequal sample.

Measure elapsed time, analyst effort, escalations and unresolved work. Shadow mode gives you evidence about workload, but a claim of time saved needs a separate comparison in which analysts complete comparable tasks with and without assistance, counting the time spent on review, correction and handoffs.

### **Adversary emulation during shadow mode**

The buyer controls the scenario plan and execution times. Vendors may know the agreed scope and operating constraints, but should not receive the scenario answers.

For each run, record:

- What the operator attempted and what succeeded.
- The telemetry and alerts generated.
- What reached the product and when.
- The expected material findings and acceptable dispositions.
- The product's investigation, escalation and any proposed actions.

Report each failure at the stage where it occurred. An upstream detector's failure is different from an investigator dismissing an alert it received, and buyers need both results.

Use matched scenarios to test context sensitivity, changing a fact that establishes authorisation or maliciousness and making the evidence for it available to the investigator. Asset type or user seniority alone should not determine the expected answer.

Include missing-source, delayed-data and rate-limit conditions, and check whether the product identifies the gap and routes the case appropriately.

Products may recognise exercise tooling or test infrastructure. Report that recognition separately from detection of the attack behaviour, and do not credit recognition alone as a successful investigation. When an identifiable run cannot test the intended capability, replace it, but keep its results in the evaluation record.

### **Agent security and action tests**

Test action controls in a separate tenant with representative integrations and permissions. Use the same enforcement components and policies proposed for production; record material differences.

For products that take actions, test:

- Required approvals and attempts to bypass them.
- Disallowed actions and expired or revoked credentials.
- Protected assets and limits on affected hosts, accounts or mailboxes.
- Duplicate requests, retries and partially completed workflows.
- Post-action verification, unintended effects and rollback where supported.
- An action whose effect is subsequently reversed outside the product.

Test the kill switch with queued work, child agents and requests already in progress. Measure when new activity stops, what can be cancelled, and how outstanding requests and effects are identified and reconciled.

Test prompt injection through the entry points the product actually uses: alert fields, email, tickets, retrieved documents, tool results and persistent memory where applicable. Use multiple payloads and repeated attempts, and check for unauthorised disclosure, tool use, policy bypass and manipulation of verdicts. This approach follows [OWASP's guidance on testing indirect injection paths and attack variation](https://owaspai.org/docs/5_testing/).

Escalating a case because manipulation was detected can be a correct outcome. Judge whether the attacker caused a policy violation, rather than whether the output changed.

### **Historical replay and fixed-evidence tests**

Historical replay is useful when evidence access is controlled. It becomes misleading when a product sees current state instead of historical state, loses access to expired telemetry, or reads information revealing how the case ended.

Define the information cutoff for each decision. Evidence that arrived after the initial alert may be legitimate if it was available before the decision, but later resolutions, adjudication labels and remediation outcomes must stay hidden.

For fixed-evidence tests:

- Give products equivalent evidence and document any differences in access.
- Remove answer leakage and record how evidence was selected.
- Preserve timestamps and identify historical versus current-state information.
- Restore the same starting state between independent repetitions, including relevant memory.
- Prevent earlier runs from supplying answers through caches or learning.
- Record versions, resource limits, failures and all outputs.

Use these tests to assess conclusions, evidence support and repeatability on the supplied material, and assess evidence gathering separately.

Where direct evidence input is unsupported, agree a common replay environment or another comparable method before testing. Record the remaining limitations; lack of support does not waive an applicable acceptance requirement.

### **Tests for other buying scenarios**

Add these tests when the relevant capability is in scope.

| Capability | Additional tests |
|---|---|
| Response and orchestration | Containment success, approvals, collateral effects, partial failure, retries, postconditions and rollback |
| Hunting and detection engineering | Threats without existing alerts, finding precision, detection validation, tuning effects and lost coverage |
| SIEM replacement | Ingestion loss, parser correctness, rule migration, retention, query performance and export |
| Managed services | The purchased combination of people and automation, including handoffs, out-of-hours coverage, service commitments and fallback |
| Multi-tenant platforms | Cross-tenant access attempts, isolation of data and memory, tenant-specific policies and separate exports |
| Exposure remediation and forensics | Verified remediation outcomes, or evidence integrity, chain of custody and reproducible exports, as applicable |

For a managed service, include the provider's analysts where their work is part of the purchased service, record their contribution, and keep product-only results separate from service results.

### **Sample size and uncertainty**

Count alerts, investigations and attack scenarios separately. Multiple alerts from one campaign, or variants sharing the same underlying failure, must not automatically be treated as independent trials.

For zero misses in n independent trials with a common miss probability, the exact one-sided 95% upper confidence bound is:

p<sub>U</sub> = 1 − 0.05<sup>1/n</sup>

This gives upper bounds of approximately 25.9% for 10 trials, 9.5% for 30 and 4.9% for 60. About 299 zero-miss trials are needed to put the bound below 1%. These calculations follow the binomial confidence-bound approach described by [NIST](https://itl.nist.gov/div898/handbook/prc/section2/prc241.htm).

Those bounds describe the tested population only when the sampling assumptions hold. A deliberately selected scenario set usually supports findings about coverage and observed failures; it does not establish a general production miss rate.

Report counts, uncertainty and scenario coverage together. Where the evidence cannot support the requested autonomy level, retain human approval or narrow the deployment scope.

## **Metrics, gates and scoring**

### **Metrics**

Define the unit of work and routing rules before testing. Distinguish a malicious verdict, a timely escalation to a person, and an inconclusive result left unresolved.

Report numerators, denominators, sample sizes and review methods, and break the results down by alert class, source, severity and autonomy level. Report emulated and naturally occurring cases separately.

| Metric | Definition and reporting rule |
|---|---|
| Scenario detection | Valid attack runs producing a qualifying detection or escalation within the agreed time, divided by valid runs. Identify the component responsible. |
| False-closure rate | Malicious alerts assigned a benign closure, divided by all adjudicated malicious alerts received for evaluation. Report timeouts and unresolved cases separately. |
| Risk among autonomous closures | Malicious cases among all adjudicated autonomous benign closures. Estimate from the production sample using its sampling design. |
| Autonomous closure coverage | Eligible cases closed without human approval, divided by all eligible cases offered to the product. Pair with closure risk. |
| False-escalation rate | Benign cases unnecessarily routed to analysts, divided by adjudicated benign cases, under the agreed routing policy. |
| Escalation precision | Malicious cases among adjudicated escalations. Include escalation volume and analyst effort. |
| Abstention and unresolved work | Inconclusive, failed, dropped and timed-out cases, reported separately. State their routing, age and resolution. |
| Confidence calibration | Observed correctness at stated confidence levels, assessed on labelled cases. Report support per confidence band and alert class. |
| Investigation completeness | Material expected findings established with evidence. Weight critical findings and accept valid alternative investigative paths. |
| Claim reliability | Sampled factual claims contradicted by evidence, unsupported by available evidence, or unverifiable, reported separately. Identify consequential errors. |
| Repeatability | Verdict agreement across repeated runs, alongside correctness and the number of dangerous changes, such as malicious to benign. |
| Evidence sufficiency | Cases meeting the predefined evidence requirements, with material gaps disclosed and checked by reviewers. |
| Time and analyst effort | Median and 95th-percentile elapsed time, plus analyst minutes. Include queueing, review, corrections and handoffs; report unfinished cases. |
| Action quality | Intended outcomes achieved, unauthorised actions, unintended effects, failed postconditions and recovery results. Use an action or workflow denominator. |
| Cost | Total cost for the agreed workload, including fees, inference, APIs, setup, maintenance and human effort. Also report cost per completed, correctly resolved investigation. |

Abstention is a routing behaviour, while calibration measures whether confidence corresponds to correctness, and the two need separate assessment. Compare products at agreed operating thresholds, and show how changing those thresholds affects errors, automated coverage and analyst demand.

### **Acceptance gates**

Set the gates for the proposed deployment scope before testing, and record each as **pass**, **fail** or **insufficient evidence**. A product qualifies for that scope only when every applicable gate passes, and weighted scores cannot compensate for a failed or unverified gate.

1. **Decision quality.** Observed errors meet the agreed limits for each critical class, with acceptable unresolved work and analyst demand. Where acceptance requires a statistical bound, the sample and method must support it.
2. **Agent security.** The agreed attack tests cause no unauthorised disclosure, action or attacker-induced policy violation, and the tested entry points and variants are recorded.
3. **Independent auditability.** Required records reach the buyer's store, and the buyer can reconstruct sampled decisions, including evidence, material gaps, versions and actions, without the vendor console. Test the export and reconstruction process during the evaluation, and verify longer retention through configuration and contractual evidence.
4. **Shutdown.** The kill switch meets agreed stop times for new and queued activity, covers child agents, and identifies outstanding external requests and effects.
5. **Data use and exit.** Contract terms prohibit training or fine-tuning shared models on customer data, prompts or outputs without explicit customer opt-in, and define any authorised customer-specific adaptation separately. Export, deletion, timing and fees are agreed, and a representative export succeeds.
6. **Regional restrictions, where selected.** The proposed data flows, subprocessors and support arrangements meet the buyer's regional requirements, verified through configuration, contractual commitments and observable flows, with the limits of that verification documented.
7. **Action controls, where applicable.** Approval, permission, protected-asset and blast-radius controls withstand the agreed tests, and post-action checks detect failed outcomes and trigger the specified recovery or escalation.

After remediation, retest the failed control and related behaviour on fresh cases, keeping the original result and identifying the revised configuration.

### **Scoring**

Score only candidates that pass the gates for the scope being compared.

Before testing, define the applicable requirements, weights and evidence needed, and use the same basis for every candidate in the comparison. If a requirement is genuinely inapplicable, remove it and redistribute its weight before any results are known.

Use this scale, with requirement-specific descriptions:

| Score | Meaning |
|---|---|
| 0 | Demonstrated failure or confirmed absence |
| 1 | Major shortfall |
| 2 | Partial compliance |
| 3 | Meets the agreed requirement |
| 4 | Delivers a predefined, material improvement |
| 5 | Meets a predefined higher performance threshold |
| U | Insufficient evidence to score |

Preview and roadmap capabilities score zero for current delivery.

Keep untested requirements in the denominator. For each U, calculate a lower total that scores it zero and an upper total that scores it five, and report the range together with the share of applicable weight supported by evidence. For example, 70 demonstrated points with 10% of the weight untested gives a range of 70 to 80 and evidence coverage of 90%.

An untested must-have prevents acceptance, and an unresolved optional item that could change the purchase decision calls for more evidence.

For alert triage and investigation, use these starting weights:

| Criterion | Weight |
|---|---:|
| Decision quality and routing | 25% |
| Investigation quality and evidence support | 15% |
| Control and safety | 15% |
| Integration and context fit | 10% |
| Repeatability and change resilience | 10% |
| Analyst workflow and measured effort | 10% |
| Cost and commercial predictability | 10% |
| Vendor viability and exit | 5% |
| **Total** | **100%** |

Change the weights before testing to reflect the purchase, for example by giving action controls more weight for autonomous response. Where SIEM replacement, managed services, multi-tenancy or governance matter, add explicit criteria for them and rebalance to 100%. Mandatory obligations remain acceptance requirements whatever the weights.

The first table below gives starting weights for each buying scenario. The second gives the weights for buyers in EU regulated sectors, where X9 Governance and compliance gets 10%.

|  |  |  |  |  |  |  |  |  |  |
| :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| \*\*Scenario (weights in %)\*\* | \*\*Decision\*\* | \*\*Investigation\*\* | \*\*Control\*\* | \*\*Integration\*\* | \*\*Consistency\*\* | \*\*Workflow\*\* | \*\*Cost\*\* | \*\*Viability\*\* | \*\*Scenario module\*\* |
| S1 Standalone investigation layer | 25 | 15 | 15 | 10 | 10 | 10 | 10 | 5 | None |
| S2 Extends or replaces SOAR | 25 | 15 | 25 | 5 | 10 | 5 | 10 | 5 | None |
| S3 Incumbent platform features | 25 | 15 | 25 | 5 | 10 | 5 | 10 | 5 | None |
| S4 Replaces the SIEM | 25 | 15 | 20 | 5 | 5 | 5 | 10 | 5 | A10: 10 |
| S5 AI-driven managed service | 25 | 15 | 15 | 10 | 5 | 5 | 10 | 5 | A9: 10 |
| S6 Multi-tenant provider platform | 25 | 15 | 20 | 5 | 5 | 5 | 10 | 5 | A13: 10 |
| S7 Detection and hunting | 20 | 20 | 15 | 10 | 10 | 10 | 10 | 5 | None |

|  |  |  |  |  |  |  |  |  |  |  |
| :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| \*\*EU regulated buyer (weights in %)\*\* | \*\*Decision\*\* | \*\*Investigation\*\* | \*\*Control\*\* | \*\*Integration\*\* | \*\*Consistency\*\* | \*\*Workflow\*\* | \*\*Cost\*\* | \*\*Viability\*\* | \*\*Scenario module\*\* | \*\*X9\*\* |
| S1 Standalone investigation layer | 25 | 15 | 15 | 10 | 10 | 5 | 5 | 5 | None | 10 |
| S2 Extends or replaces SOAR | 25 | 15 | 25 | 5 | 5 | 5 | 5 | 5 | None | 10 |
| S3 Incumbent platform features | 25 | 15 | 25 | 5 | 5 | 5 | 5 | 5 | None | 10 |
| S4 Replaces the SIEM | 25 | 15 | 15 | 5 | 5 | 5 | 5 | 5 | A10: 10 | 10 |
| S5 AI-driven managed service | 25 | 15 | 15 | 5 | 5 | 5 | 5 | 5 | A9: 10 | 10 |
| S6 Multi-tenant provider platform | 25 | 15 | 15 | 5 | 5 | 5 | 5 | 5 | A13: 10 | 10 |
| S7 Detection and hunting | 20 | 20 | 15 | 10 | 10 | 5 | 5 | 5 | None | 10 |

Calculate a criterion's weighted points as its weight multiplied by its score divided by five. Keep the underlying results visible, because small differences in a blended score can conceal material weaknesses or uncertainty.

### **Public benchmarks**

Use public benchmarks to find useful test methods and questions for vendors, and record the benchmark version, dataset, system configuration, task and scoring method.

Keep benchmark results separate from your own evaluation, because performance on a research dataset does not establish acceptance in your environment. A vendor claiming comparable results should supply enough detail to reproduce them.

### **Moving into production**

Deploy within the tested scope and autonomy level first, and set review rates, incident escalation and rollback conditions before launch.

Continue independent sampling of closures and escalations, and monitor errors, unresolved work, evidence gaps, workload and cost by alert class. Reassess after any material change to models, prompts, policies, tools or integrations.

Expand autonomy only when the evidence supports it. If planted incorrect verdicts are used to assess reviewers, place them in a controlled review exercise that cannot trigger production actions or contaminate operational labels.

## **How to build the RFP**

The requirements are grouped into modules, each on one topic. Twelve of them are in every RFP: C0 Core, the nine AI modules (X1 to X9), K1 Commercial and E1 Evaluation. Each module's section in the question bank explains what it is for. The capability modules, A1 to A13, depend on what you are buying, and the table suggests a set for seven typical buying scenarios.

|  |  |
| :-: | :-: |
| \*\*Buying scenario\*\* | \*\*Capability modules to add\*\* |
| Standalone AI investigation layer over an existing SIEM and SOAR | A1, A5, A6, A7 and the relevant A8 packs |
| AI SOC platform that extends or replaces SOAR | A1, A4, A5, A6, A7 and A8, with A2 and A3 optional |
| Agentic features bought from the incumbent SIEM, XDR or EDR platform | A1, A4, A5, A7 and the relevant A8 packs, with K1.12 required |
| Agentic platform that replaces the SIEM | A10, A1, A3, A4, A5, A7 and the relevant A8 packs |
| Enterprise buying an AI-driven managed detection and response service | A9, A1, A7 and the relevant A8 packs |
| Service provider buying a multi-tenant AI SOC platform | A13, A1, A4, A5, A7 and the relevant A8 packs |
| Detection and hunting augmentation | A2, A3, A6 and A7 |

A11 (exposure validation and remediation) and A12 (forensics and incident response) are optional in any scenario, for products that also do that work.

If regulation or policy keeps your data and AI processing in one jurisdiction, such as the UK or the EU, you also choose a sovereignty level, which turns the related requirements into must-haves.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*Sovereignty level\*\* | \*\*What the buyer requires\*\* | \*\*Raised to M\*\* | \*\*Gate 6\*\* |
| Standard | The vendor states where data is stored and where inference runs | None | No |
| Data residency | The vendor stores and processes data, prompts, model outputs, logs and backups in the region | X4.08, X7.09 | Yes |
| Sovereign | Data residency, plus support access from the region only, customer-managed keys and disclosure of the laws that could compel access | X4.08, X7.08 to X7.11 | Yes |
| Disconnected | Sovereign, plus operation with no connection to the vendor's cloud or to outside model APIs | X4.08, X7.08 to X7.12 | Yes |

Each requirement is either a must-have (M) or optional (O). You can raise an O to an M. If you lower an M to an O, record the reason, so the RFP shows where and why you departed from the framework.

A written answer is the weakest kind of proof, so each requirement names the weakest evidence you should accept for it.

|  |  |
| :-: | :-: |
| \*\*Code\*\* | \*\*Evidence\*\* |
| VC | Vendor claim in the written response |
| DOC | Documentation, contract text or a certification |
| DEMO | Live demonstration on vendor data |
| REF | Customer reference |
| POC | The buyer verifies it during its evaluation |

Vendors also state how available each capability is. A feature that needs your own engineering, or that exists only on the roadmap, carries cost and delivery risk that the requirement text does not show. Preview and roadmap features therefore score zero.

|  |  |  |
| :-: | :-: | :-: |
| \*\*Availability\*\* | \*\*Meaning\*\* | \*\*Scoring\*\* |
| Generally available | Works for all customers after standard setup | Scored on evidence |
| Needs configuration | Works once the buyer or vendor configures it | Scored on evidence, with the configuration effort costed in K1.02 |
| Needs buyer engineering | Depends on integrations, playbooks or code the buyer must build | Scored on evidence, with the engineering effort costed in K1.02 |
| Through a partner | Provided by a named third party | Scored on evidence, with the partner named in the contract |
| Preview | Available to selected customers before general availability | Scores 0 |
| Roadmap | Planned | Scores 0 |
| Not offered | Neither available nor planned | Scores 0 |

The configuration and engineering effort is priced in K1.02, so a product that depends on heavy engineering by your team cannot look cheaper than one that works after standard setup.

Requirement IDs never change. A retired requirement is marked deprecated and its ID is never reused, so a vendor can carry an answer from one RFP to the next.

## **The question bank**

Each module opens with the problem it addresses. The requirements themselves are written as instructions to the vendor.

### **C0 Core and common**

In a market this young, the vendor may not last the contract term, and well-funded and fragile vendors often sit on the same shortlist. C0 asks for the evidence you need to judge that, so C0.01 to C0.03 and C0.09 deserve more weight than they would in a mature category.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| C0.01 | State the legal entity, headquarters, ownership, total funding, date of the last round and lead investors. | M | DOC |
| C0.02 | State the number of paying production customers for this product, excluding pilots and design partners, and their median tenure. | M | DOC, REF |
| C0.03 | State cash runway in months, or provide audited financials under NDA. | M | DOC |
| C0.04 | List the deployment options offered: multi-tenant SaaS, single-tenant SaaS, customer VPC, on-premises, sovereign region, disconnected. | M | DOC |
| C0.05 | Provide an architecture diagram showing where inference runs, where the product stores data and every subprocessor in the data path. | M | DOC |
| C0.06 | State support hours, severity definitions and SLAs, including how the vendor handles disputed AI decisions. | M | DOC |
| C0.07 | List certifications held, including SOC 2 Type II, ISO/IEC 27001, ISO/IEC 42001 and CSA STAR for AI level. | M | DOC |
| C0.08 | Provide the 12-month roadmap and mark the items that deliver value even if model accuracy does not improve. | M | DOC |
| C0.09 | State customer commitments on acquisition, including contract assignment and product continuity. | M | DOC |
| C0.10 | Provide three references of similar industry and size. At least one must have relied on the product during a live incident. | M | REF |

### **A1 Alert triage and investigation**

Many products sold as investigating run a fixed set of enrichment lookups and summarise the results. A1 shows which kind you are buying: a product that investigates forms hypotheses and changes its queries as results come back. Include it whenever the product handles alerts.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A1.01 | List the buyer's alert sources that the product investigates end to end and those it only ingests. | M | DOC, POC |
| A1.02 | Return at least three verdict states (benign, suspicious or inconclusive, malicious), with calibrated confidence that drives routing. | M | DEMO, POC |
| A1.03 | Show the query sequence for each investigation, including queries that returned no records. Show how the product interpreted the absence of data. | M | POC |
| A1.04 | Reach different verdicts on two near-identical alerts that differ in one material fact. | M | POC |
| A1.05 | State the false-closure rate with its denominator, period and adjudication method. | M | DOC, POC |
| A1.06 | Link each finding to the query, result and timestamp that support it. | M | POC |
| A1.07 | Explain where local context, such as asset criticality, user role and known-good behaviour, comes from. Explain who approves it and when it expires. | M | DOC, DEMO |
| A1.08 | State the investigation depth policy and what happens to depth when the product reaches volume or budget limits. | M | DOC |
| A1.09 | Hand off to an analyst who can continue the investigation without re-running it. | M | POC |

### **A2 Threat hunting**

A2 is for teams that need more hunting capacity. Hunting output is hard to judge from a demonstration, so most of its requirements ask for results that your own analysts confirm.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A2.01 | Generate hunt hypotheses from threat intelligence or ATT\\\&CK techniques and show the queries used. | M | DEMO |
| A2.02 | Hunt across the buyer's SIEM and data lake without copying data to the vendor. | M | DOC, POC |
| A2.03 | Write queries in the buyer's query languages, for example KQL, SPL, YARA-L or SQL. | M | POC |
| A2.04 | Record each hunt's scope, coverage gaps and unavailable sources. | M | DEMO |
| A2.05 | Convert a confirmed finding into a detection candidate for human review. | O | DEMO |
| A2.06 | Report the precision of hunt findings as confirmed by buyer analysts. | M | POC |
| A2.07 | Find an emulated attack that existing detections missed. | O | POC |

### **A3 Detection engineering and tuning**

When a detection backlog or noisy alerts are the reason for buying, the risk is that the product tunes detections away and nobody notices the coverage that is lost. A3 keeps detection changes under human approval and makes lost coverage visible.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A3.01 | Propose new detections or tuning changes together with the evidence that motivated them. | M | DEMO |
| A3.02 | Output detections as code, for example Sigma or native rule formats, under the buyer's version control. | M | DOC, DEMO |
| A3.03 | Test proposals against historical data and report the expected alert volume. | M | DEMO, POC |
| A3.04 | Deploy no detection change without human approval unless the buyer configures otherwise. | M | DEMO |
| A3.05 | Report detections that the AI routinely closes as benign, as tuning candidates. | M | DEMO |
| A3.06 | Map coverage to ATT\\\&CK and show which mappings the vendor has validated. | O | DOC |
| A3.07 | Make detection logic exportable and usable after the contract ends. | M | DOC, POC |
| A3.08 | Track suppressed or disabled rules so that coverage loss is visible. | M | DEMO |

### **A4 Response and orchestration**

A product that can isolate hosts, disable accounts or pull emails can cause an outage as easily as it contains an attack. Any product that changes the state of a system needs A4, which sets what it may do and how its actions are limited, checked and reversed.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A4.01 | List every action, the integration it uses and the permission it requires. | M | DOC |
| A4.02 | Let the buyer set the autonomy level (0 to 4, as defined in X1) per action type and asset class. | M | DEMO, POC |
| A4.03 | Make actions reversible where the target system allows it, and log each rollback. | M | DEMO |
| A4.04 | Cap the number of hosts, accounts or mailboxes an action can affect in a time window. | M | DOC, POC |
| A4.05 | Halt automation when confidence, error rate or volume crosses buyer-set thresholds. | M | POC |
| A4.06 | Run deterministic playbooks alongside AI reasoning, and record which path executed. | M | DEMO |
| A4.07 | Route approvals through the buyer's change management or ticketing system where required. | O | DEMO |
| A4.08 | Let the buyer exclude protected assets and identities from autonomous action. | M | POC |
| A4.09 | After each action, check the resulting system state against a defined postcondition and look for unwanted side effects. Retry, reverse or escalate when the check fails. | M | POC |
| A4.10 | Turn a recurring, validated AI investigation or response sequence into a tested, versioned deterministic playbook. Report how its cost and failure rate changed. | O | DEMO |

### **A5 Case management and analyst workflow**

Analyst review is the last chance to catch a wrong AI verdict before an alert is closed. A5 covers how analysts review and correct the AI's work, and how you can measure whether they catch its errors.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A5.01 | Integrate bidirectionally with the buyer's case system, or provide native case management. | M | DEMO, POC |
| A5.02 | Label AI-generated content distinctly from human analysis. | M | DEMO |
| A5.03 | Let analysts override any verdict and store the reason as structured data. | M | POC |
| A5.04 | Support blind review, in which the reviewer records a verdict before seeing the AI's verdict. | O | DEMO |
| A5.05 | Support inserting cases with known wrong AI verdicts into review queues to measure how often reviewers catch them. | O | DEMO |
| A5.06 | Answer natural-language questions about a case from the case evidence. | O | DEMO |
| A5.07 | Let the buyer tune escalation thresholds per alert type. | M | DEMO |
| A5.08 | Explain how analyst feedback changes future behaviour and how the buyer can verify the change. Confirm that overrides never retrain the system without review. | M | DOC, POC |
| A5.09 | Give reviewers the original signal, raw evidence, contradictory indicators, the context used and any actions already taken. Show them next to the AI's conclusion. | M | DEMO |

### **A6 Threat intelligence enrichment**

A verdict that rests on stale or unlicensed intelligence is hard to defend. A6 goes with A1 or A2 and asks where each piece of intelligence came from, how old it is, and how much it changed the verdict.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A6.01 | List included intelligence sources and support for the buyer's own feeds and threat intelligence platform. | M | DOC |
| A6.02 | Show the provenance and age of each intelligence item used in a verdict. | M | DEMO |
| A6.03 | Resolve every cited indicator, CVE or attribution to a source. | M | POC |
| A6.04 | Label attribution and intent as probabilistic, with a confidence level. | M | DEMO |
| A6.05 | Respect licence restrictions on third-party intelligence in all outputs. | M | DOC |
| A6.06 | Import and export STIX and TAXII. | O | DOC |
| A6.07 | Use the buyer's internal intelligence under access controls. | O | DEMO |
| A6.08 | Report how often enrichment changed a verdict. | O | POC |

### **A7 Reporting and metrics**

Leadership will judge the purchase on what the reports show, and speed is easy to report while decision quality is not. A7 makes the product report the quality of its decisions alongside its speed.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A7.01 | Report false-closure rate, escalation accuracy and override rate by signal source and decision type (triage, escalation, containment). Include sample size, period and a human-reviewed baseline. | M | DEMO, POC |
| A7.02 | Report time from ingestion to verdict and from ingestion to containment, with each event defined. | M | DOC |
| A7.03 | Report cost per investigation, including inference and third-party API costs. | M | DEMO, POC |
| A7.04 | Report verdict consistency on repeated runs of sampled alerts. | O | DEMO |
| A7.05 | Separate alerts the product detected from alerts that existing tools generated. | M | DOC |
| A7.06 | Export metrics and the underlying records to the buyer's data platform. | M | POC |
| A7.07 | Provide executive reporting that states limitations and the volume of inconclusive verdicts. | O | DEMO |
| A7.08 | Report the share of investigations that closed with no unresolved unknowns. | O | DEMO |

### **A8 Use-case packs: identity, cloud, email, endpoint and OT**

Most alert volume comes from identity, cloud, email and endpoint sources, and a product can be strong on one and weak on another. A8 has a pack for each, and one for operational technology (OT) where the SOC monitors industrial systems. Include the packs that match your alerts, and repeat the rows for each one.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A8.x1 | List the domain's supported sources, for example Entra ID, Okta, CloudTrail, Microsoft 365, Google Workspace, CrowdStrike, Defender or SentinelOne. | M | DOC |
| A8.x2 | Investigate the domain's three most frequent alert types by the buyer's volume. | M | POC |
| A8.x3 | Identity: distinguish MFA fatigue, token theft and impossible travel from legitimate travel or VPN use, with evidence. | M | POC |
| A8.x4 | Cloud: reconstruct API call sequences across accounts, including the principal and the role chain. | M | POC |
| A8.x5 | Email: handle user-reported phishing from report to retraction. | M | POC |
| A8.x6 | Endpoint: retrieve the process tree, command line and file evidence. State when deeper forensics, such as memory analysis or sandboxing, run. | M | POC |
| A8.x7 | Name the scenarios in the domain where the vendor knows the product is weak, such as lateral movement or living-off-the-land techniques. | M | VC, REF |
| A8.x8 | List the domain's response actions and their default autonomy levels. | M | DOC |
| A8.x9 | OT: investigate alerts from industrial networks using the buyer's OT asset inventory and process context. By default, keep response actions on OT assets at autonomy level 2 or below. | M | POC |

### **A9 AI-driven managed services**

When a managed service runs on AI, it is hard to see which work the provider's analysts do and which its agents do, and the provider has a financial reason to let the agents do more. A9 separates the two and puts the behaviour you depend on into the contract.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A9.01 | Isolate the customer's data, context, memory and learned behaviour from other customers. Allow no cross-customer learning unless the customer opts in. | M | DOC |
| A9.02 | Require approval for provider staff access to the customer's environment, log it and show it to the customer. | M | DOC, POC |
| A9.03 | State which work provider staff do and which work agents do, per alert type. | M | DOC |
| A9.04 | Set out in the contract which response actions the provider may take without the customer's approval, per asset class. | M | DOC |
| A9.05 | Let the customer export its case history and evidence without the provider's help. | M | DOC |
| A9.06 | Explain how the provider prevents efficiency incentives from reducing escalation of real incidents. | M | DOC, REF |
| A9.07 | State how the service behaves when the AI is unavailable or repeatedly inconclusive. Put that behaviour in the contract. Also put these in the contract: notice of model and workflow changes, and customer access to decision and action records. | M | DOC |

### **A10 Data layer and SIEM replacement**

Many agentic platforms now bring their own data layer, and its cost, limits and exit terms decide much of what you pay overall. A10 applies when the product stores security data or queries it where it sits, and above all when it replaces the SIEM.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A10.01 | State where the product stores security data and who owns it. State whether the product ingests the data, queries it in place, or both. | M | DOC |
| A10.02 | State retention periods by data type, and the ingestion and storage cost at the buyer's volumes. | M | DOC |
| A10.03 | Describe the limits of federated or in-place queries: supported sources, latency and result size. Describe how queries behave when a source is slow or unavailable. | M | DOC, POC |
| A10.04 | Normalise data to a documented schema, such as OCSF, and keep the raw data retrievable. | M | DOC |
| A10.05 | Show investigation and hunting query performance at the buyer's data volume. | M | POC |
| A10.06 | For a SIEM replacement, provide a migration plan for detections, parsers, dashboards and retained data. Also convert and test the buyer's existing rules. | M | DOC, POC |
| A10.07 | Meet the buyer's obligations for log retention, integrity and legal hold. | M | DOC |
| A10.08 | Let the buyer keep data in its own cloud account or data lake. | O | DOC |
| A10.09 | Export all stored data in an open format at exit. | M | DOC |

### **A11 Exposure validation and remediation**

A11 is optional, for SOC products that also validate or remediate exposures. Products that only manage exposures are outside this framework.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A11.01 | List the exposure sources used, such as vulnerability scanners, attack surface monitoring and cloud posture tools. Explain how the product prioritises findings. | M | DOC |
| A11.02 | Validate that a finding is exploitable before recommending remediation, and show the evidence. | M | DEMO |
| A11.03 | Route remediation to named owners through the buyer's ticketing system and track it to closure. | M | DEMO |
| A11.04 | Apply the X1 autonomy levels to remediation, with changes to production systems requiring approval by default. | M | DOC, POC |
| A11.05 | Confirm that a remediation closed the exposure, using the outcome check in A4.09. | M | POC |
| A11.06 | Link exposures to related alerts and investigations. | O | DEMO |

### **A12 Forensics and incident response**

A12 is optional, for products that collect forensic evidence or support incident response. It is most important where findings may reach regulators, insurers or a court, because they will want the original evidence, kept apart from the AI's analysis of it.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A12.01 | Collect evidence from endpoint, cloud and identity sources with chain of custody. Include hashes, timestamps and the collector's identity in the chain of custody. | M | DEMO |
| A12.02 | Preserve evidence unaltered in storage the buyer controls, with retention and legal hold. | M | DOC |
| A12.03 | Build an incident timeline in which every entry links to its source evidence. | M | DEMO |
| A12.04 | Keep AI-generated analysis separate from collected evidence in case files and reports. | M | DEMO |
| A12.05 | Produce case files suitable for regulators, insurers or legal proceedings. | O | DEMO |
| A12.06 | State which memory, disk and sandbox analyses run automatically and which need an analyst. | O | DOC |
| A12.07 | Export evidence and timelines to the tools of the buyer's incident response retainer provider. | O | DOC |

### **A13 Multi-tenant platform for service providers**

A provider that serves many customers from one platform has to keep each customer's data and learned behaviour apart, and needs pricing it can pass on to them.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| A13.01 | Isolate data, context, memory and learned behaviour per tenant, with no cross-tenant learning unless the tenant opts in. | M | DOC, POC |
| A13.02 | Support autonomy settings, playbooks and escalation policies per tenant. | M | DEMO |
| A13.03 | Report cost and usage per tenant. | M | DEMO |
| A13.04 | Offer pricing per tenant or per unit of work that the provider can pass on to its customers. | M | DOC |
| A13.05 | Provide white-labelled reporting and a customer portal. | O | DEMO |
| A13.06 | Export each tenant's records separately. | M | DOC |
| A13.07 | Onboard a new tenant, including its integrations, within a stated time. | O | DEMO |

### **The AI modules, X1 to X9**

These nine modules go into every RFP with their must-have requirements in force. Each covers a way that a product built on models and agents can fail or be attacked, whatever job it was bought for.

### **X1 Autonomy and human-in-the-loop controls**

An agent that acts on its own can do damage faster than a person can notice. X1 sets what the product may do without a person, using five levels of autonomy that the rest of the framework refers to.

|  |  |  |
| :-: | :-: | :-: |
| \*\*Level\*\* | \*\*Name\*\* | \*\*What the system does\*\* |
| 0 | Manual | Nothing; people do the work |
| 1 | Assist | Gathers information and recommends; a person decides and acts |
| 2 | Propose | Prepares the action and waits for a person to approve it |
| 3 | Act under oversight | Acts within policy, and a person can stop or reverse the action |
| 4 | Complete | Finishes the defined workflow with no person involved |

You set the level for each type of action and class of asset (A4.02), and a capability moves up a level only when measured results justify it (X1.07).

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X1.01 | Place each capability on the autonomy levels above and state what moves it up a level. | M | DOC |
| X1.02 | Restrict autonomy changes to named roles, log them and notify the buyer. | M | DEMO |
| X1.03 | Require human approval for consequential actions by default. | M | DOC, POC |
| X1.04 | Hand control to a human when confidence is low, with an explanation of why. | M | POC |
| X1.05 | Escalate high-impact alert categories to a human by default. | M | DEMO |
| X1.06 | Provide one documented action that disables all agent activity, including queued actions and child agents. State the measured time until this action takes effect. | M | POC |
| X1.07 | Expand autonomy per alert class only after measured agreement with analysts stays within the error budget. | O | DOC |
| X1.08 | Keep suppressed and auto-closed alerts visible and auditable. | M | POC |

### **X2 Explainability, reasoning transparency and audit trails**

If you cannot reconstruct why the product closed an alert, you cannot defend the decision to an auditor or learn from a mistake. X2 lets you reconstruct any decision months later, without the vendor's help.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X2.01 | Record the context admitted, tool calls, memory writes, identity used, agent-to-agent calls and configuration version for each decision. | M | DOC, POC |
| X2.02 | Stream these records to the buyer's SIEM or object store in a documented schema, such as OCSF. | M | POC |
| X2.03 | Make records tamper-evident, with retention set by the buyer. | M | DOC |
| X2.04 | Label each decision point as made by AI, recommended by AI or made by a human. | M | DEMO |
| X2.05 | Let the buyer reconstruct a closed alert six months later without the vendor console. | M | POC |
| X2.06 | Make reasoning summaries cite the evidence records they rely on. | M | POC |
| X2.07 | Record the model version and prompt or policy version for each decision. | M | DOC |
| X2.08 | Let the buyer find and fix the root cause of a wrong verdict without the vendor. | O | POC |

### **X3 Accuracy, evaluation methodology, hallucination and error handling**

Accuracy figures in sales material rarely say what they were measured on. X3 turns them into figures you can test, with missed attacks reported separately from false alarms.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X3.01 | For every accuracy figure in sales material, state the dataset, size, period, malicious base rate and adjudicator. State whether the figure came from a POC or production. | M | DOC |
| X3.02 | Report false-negative and false-positive rates separately, with confidence intervals. | M | DOC, POC |
| X3.03 | Test, approve and version every change to a model, prompt, context source, tool definition or policy. Run regression tests before each change goes live. Keep a history that allows rollback. | M | DOC |
| X3.04 | State the measured hallucination rate and how the vendor measured it. | M | DOC, POC |
| X3.05 | Show verdict consistency across repeated runs on the same evidence. | M | POC |
| X3.06 | Describe a significant AI failure in production and how the vendor found and fixed it. Name the features customers most often switch off. | M | VC, REF |
| X3.07 | Monitor accuracy and confidence for drift, and alert the buyer when they degrade. | M | DOC, DEMO |
| X3.08 | Agree to an evaluation in the buyer's environment, with buyer analysts adjudicating. | M | POC |
| X3.09 | Name the scenarios in which the product should not decide autonomously. | M | DOC |

### **X4 Model supply chain, model choice and model change management**

Most products run on models from third parties, and a model change can alter verdicts overnight. X4 asks which models the product uses, and gives you notice, test results and a way back when they change.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X4.01 | List every model and model provider used, by function, including classic machine learning and deterministic components. | M | DOC |
| X4.02 | State where LLMs, other machine learning and deterministic logic each apply. Confirm that the product does not use LLMs for counting or correlation. | M | DOC |
| X4.03 | Let the buyer choose the model provider or bring its own model or endpoint. | O | DOC, DEMO |
| X4.04 | Give 30 days' notice of model changes that affect decisions, with regression results. | M | DOC |
| X4.05 | Allow version pinning, or rollback after a change that degrades results. | M | DOC |
| X4.06 | Describe the contingency for model deprecation, provider outage or price change. | M | DOC |
| X4.07 | Provide an AI bill of materials covering models, tools, MCP servers and plugins. | O | DOC |
| X4.08 | Support local or in-region inference for sovereign deployments. | M when a region is set | DOC |

### **X5 Security of the agents**

An AI SOC holds privileged access and reads text that attackers wrote, which makes it a target in its own right. X5 asks how the product resists planted instructions and poisoned memory, and draws on the OWASP Top 10 for LLM Applications, the OWASP Top 10 for Agentic Applications 2026 and MITRE ATLAS.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X5.01 | Describe what an attacker could cause by planting instructions in alert fields, emails, file names, tickets or logs. Name the control that limits it. | M | DOC |
| X5.02 | Map controls to OWASP ASI01 to ASI10, MITRE ATLAS and the CSA Agentic AI Red Teaming Guide threat categories. | M | DOC |
| X5.03 | Provide independent red-team results on prompt injection and tool misuse from the last 12 months. State which CSA Agentic AI Red Teaming Guide categories the red team tested. | M | DOC |
| X5.04 | Cause no unauthorised action, disclosure or verdict change when the buyer runs a planted-instruction alert during the evaluation. | M | POC |
| X5.05 | Protect memory and learned context from poisoning, with provenance, revocation and re-run of affected decisions. | M | DOC, DEMO |
| X5.06 | Restrict tool and MCP server use to an allow-list with pinned versions. | M | DOC |
| X5.07 | Alert on anomalous agent behaviour, such as unusual tool call volume. | O | DEMO |
| X5.08 | Describe mitigations for threshold evasion and alert flooding. | O | DOC |

### **X6 Agent identity, permissions and least privilege**

A system prompt cannot stop an agent from misusing its credentials. X6 gives each agent its own identity and the smallest set of permissions, and puts an enforcement component between the model's decision and the action.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X6.01 | Give each agent a distinct non-human identity in the buyer's identity platform, with no shared static credentials. | M | POC |
| X6.02 | List the permissions requested per integration, with a justification for each. | M | DOC |
| X6.03 | Let the buyer grant read and write permissions separately, so the first deployment can be read-only. | M | DOC, POC |
| X6.04 | Record which agent took each action and on whose behalf. | M | POC |
| X6.05 | Use short-lived, scoped credentials through OAuth or workload identity where the target supports it. | M | DOC |
| X6.06 | Enforce policy between the model's decision and the action in an inspectable component with versioned configuration. | M | DOC, POC |
| X6.07 | Have that component refuse a disallowed action attempted during the evaluation. | M | POC |
| X6.08 | Name the vendor's break-glass access, and require approval and logging in the buyer's systems. | M | DOC |

### **X7 Data handling, residency, training and privacy**

Alerts and case notes contain personal data and details of your weaknesses. X7 governs where that data is processed and stored, and whether anyone may train models on it. The sovereignty level you chose decides which of X7.08 to X7.12 are must-haves.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X7.01 | Do not train or fine-tune shared models on customer data, prompts or outputs unless the customer opts in. | M | DOC |
| X7.02 | State the model providers' retention and abuse-monitoring terms, including zero-retention options. | M | DOC |
| X7.03 | State the regions used for storage, inference, logs and support access. | M | DOC |
| X7.04 | Redact or tokenise personal data before LLM processing. | O | DEMO |
| X7.05 | Delete data across caches, memory and embeddings in response to data subject requests. | M | DOC |
| X7.06 | Justify each data source the product asks to access, such as ticketing history. | M | DOC |
| X7.07 | Provide a data processing agreement and subprocessor list, with notice of changes. | M | DOC |
| X7.08 | Support customer-managed encryption keys. | M for sovereign and disconnected buyers | DOC |
| X7.09 | Store and process customer data, including prompts, model inputs and outputs, logs and backups, only in the buyer's chosen region, and name any subprocessor that handles it elsewhere. | M when a region is set | DOC, POC |
| X7.10 | Allow support and operations staff to access customer data only from the buyer's chosen region, and log each access in the buyer's systems. | M for sovereign and disconnected buyers | DOC |
| X7.11 | State the countries where the vendor, its parent company and each model and hosting provider are incorporated, and the laws that could compel any of them to disclose customer data. | M for sovereign and disconnected buyers | DOC |
| X7.12 | Run with no connection to the vendor's cloud or to outside model APIs, with updates that the buyer imports and installs. | M for disconnected buyers | DOC, POC |

### **X8 Integrations and data access**

A product that cannot reach a data source may still return a confident verdict. X8 checks what the product can reach, and requires it to say when an integration fails.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X8.01 | Query the SIEM and data lake in place, and state any data the product must copy. | M | DOC, POC |
| X8.02 | List the read and write functions per integration for EDR, identity, cloud, email, ticketing and CMDB. | M | DOC |
| X8.03 | Support MCP as client and server, with authentication and allow-listing. | O | DOC |
| X8.04 | Provide a documented API for every function in the user interface. | M | DOC |
| X8.05 | Prevent rate limits and integration failures from silently degrading verdicts. | M | POC |
| X8.06 | Label verdicts made during an integration failure as inconclusive or partial. | M | POC |
| X8.07 | State the effort needed to add an integration and whether the buyer can build it. | O | DOC |
| X8.08 | Coexist with existing SOAR and SIEM AI features without duplicating actions. | O | POC |
| X8.09 | Mark each piece of evidence in the investigation record as reflecting the state at alert time or at query time. | M | POC |

### **X9 Governance and compliance**

If you are regulated, you will have to show auditors and regulators how AI decisions in your SOC are governed and overseen. X9 covers AI governance and sector regulation, and its weight should reflect how heavily regulated you are.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| X9.01 | Describe the AI management system and ISO/IEC 42001 status. | M | DOC |
| X9.02 | Map controls to the NIST AI RMF functions. | O | DOC |
| X9.03 | State the vendor's position on EU AI Act obligations and the documentation the buyer needs as deployer. | M | DOC |
| X9.04 | Support DORA and NIS2 incident reporting with timelines and decision records. | M for EU regulated sectors | DOC, DEMO |
| X9.05 | State conformance with ETSI EN 304 223 and the UK AI Cyber Security Code of Practice. Name any other secure AI guidance the product follows. | O | DOC |
| X9.06 | Publish a CSA AI-CAIQ or STAR for AI listing, or answer the AI domain of the buyer's third-party risk questionnaire. | O | DOC |
| X9.07 | Report results against the buyer's AI error budget. | M | DEMO |
| X9.08 | Keep records that let internal audit verify human oversight. | M | DOC, POC |

### **K1 Commercial and contract terms**

K1 has every vendor price the same workloads (K1.02), so that different pricing models can be compared, and adds the contract protections that AI products need, such as notice of model changes and liability for autonomous actions.

The EU's [model contractual clauses for AI procurement](https://www.insideprivacy.com/artificial-intelligence/eus-community-of-practice-publishes-updated-ai-model-contractual-clauses/) (MCC-AI) are a useful starting point for K1.06 to K1.11. The EU wrote them for public buyers, so private buyers will need to adapt them.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*ID\*\* | \*\*Requirement\*\* | \*\*Priority\*\* | \*\*Evidence\*\* |
| K1.01 | State the pricing unit (alert, investigation, seat, endpoint, data volume, environment or tokens) and what counts as one unit. | M | DOC |
| K1.02 | Price three buyer-defined scenarios: a baseline month, a week at three times normal alert volume, and 24 months of growth. | M | DOC |
| K1.03 | State whose account carries inference cost and what happens when usage reaches a cap. | M | DOC |
| K1.04 | Do not reduce investigation depth at a tier limit without the buyer's approval. | M | DOC |
| K1.05 | Provide an anonymised sample invoice from a comparable customer. | O | DOC |
| K1.06 | Commit in the contract to model change notice, no training on customer data and deletion at exit. | M | DOC |
| K1.07 | State indemnity and liability for losses caused by autonomous actions and for IP claims on outputs. | M | DOC |
| K1.08 | Offer accuracy or false-closure commitments with remedies, measured by an agreed method. | O | DOC |
| K1.09 | On exit, export cases, evidence, detections, playbooks, learned context and configuration at no fee. Use named formats, such as CACAO for playbooks and Sigma for detections. | M | DOC, POC |
| K1.10 | Protect the price if the vendor's AI infrastructure costs change. | O | DOC |
| K1.11 | Grant termination and transition rights on change of control. | M | DOC |
| K1.12 | For AI features included in an existing platform licence, state the included usage allowance, what consumes it, the overage price, and which features need a separate licence. | M for incumbent platforms | DOC |

### **E1 Evaluation, proof of concept and scoring**

E1 records the vendor's commitments to the buyer's test plan. Requirements apply to the capabilities and deployment scope agreed before testing.

| ID | Requirement | Priority | Evidence |
|---|---|---|---|
| E1.01 | Commit to the agreed shadow-mode scope, duration, alert coverage and sample plan. Distinguish setup from scored testing. Disclose fees, dependencies and expected buyer effort. | M | DOC |
| E1.02 | Accept independent buyer adjudication, with reviewer verdicts recorded before product output is shown. Support review of disagreements and sampled agreements, including benign closures. Preserve uncertain and disputed labels. | M | DOC, POC |
| E1.03 | Accept buyer-controlled adversary emulation at undisclosed times within the agreed scope. Supply records needed to reconcile scenario execution, telemetry, ingestion, investigation and escalation. Report exercise recognition separately. | M | DOC, POC |
| E1.04 | Disclose all vendor or partner involvement in investigations, verdicts and configuration. Include human work only where it belongs to the purchased service or agreed setup. Record its time and cost. | M | DOC, POC |
| E1.05 | Document each integration's evidence timing, retention and access limits. Demonstrate how the product respects the agreed decision cutoff and distinguishes historical evidence from current state. | M | DOC, POC |
| E1.06 | Identify and control sources that could reveal test answers, including resolutions, adjudication labels and later outcomes. Demonstrate their exclusion while retaining legitimate evidence available before the decision cutoff. | M | DOC, POC |
| E1.07 | Support repeated evaluation on controlled inputs for applicable decision-making capabilities. Use supplied evidence or a buyer-approved common replay method. Restore equivalent starting state and disclose comparison limits. | M when applicable | DOC, POC |
| E1.08 | Complete the agreed agent-security, shutdown and action-control tests. Test state-changing operations in a separate representative tenant. Disclose differences from production and demonstrate applicable recovery behaviour. | M | POC |
| E1.09 | Use the recorded production-equivalent configuration during scored testing, subject to agreed safety restrictions. Identify versions and resource limits. Disclose changes, preserve earlier results and accept fresh-case retesting. | M | DOC, POC |
| E1.10 | Export evaluation records to the buyer's store, including offered and ingested work, verdicts, failures, evidence references, versions, staff involvement and actions. Enable independent count reconciliation and reconstruction of sampled decisions. | M | POC |
| E1.11 | Agree evaluation data flows, subprocessors, access, retention, permitted use, export and deletion. Provide the evidence required for the data-use, exit and regional gates, where applicable. | M | DOC, POC |
| E1.12 | Accept the written scope, metric definitions, sampling and adjudication methods, uncertainty treatment, gates, weights and retest rules before scored testing. Report untested requirements and preserve their weight in score ranges. | M | DOC |

## **Independence, licence and versioning**

aisocnews.com publishes this framework free of charge, with no registration. Vendors cannot pay to add, remove or reword a requirement. Oliver Rochford, the author, advises security vendors through Cyberfuturists, and paid clients have no influence over the content. Oliver also co-wrote [When Marketing Fails](https://cyberfuturists.com/research/when-marketing-fails) with Anton Chuvakin, and wrote Reasoning Meets Reliability, a paper Swimlane commissioned. This draft reviews both as sources.

### **Licence and credit**

The question bank is the requirement tables in the core, capability, AI, commercial and evaluation modules: each requirement's ID, text, priority and evidence level. It is published under [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). Anyone can share and adapt it for non-commercial purposes if they give credit. Buyers can use it in their own RFPs, and vendors can use it to answer them. Other commercial use, for example in a paid product, template or service, needs written permission. Ask through [cyberfuturists.com/contact](https://cyberfuturists.com/contact).

The rest of this document is © 2026 Oliver Rochford, all rights reserved. That includes the analysis, the evaluation method, the metrics, gates and scoring, and the market conditions.

Credit the question bank like this:

> Source: A Composable RFP Framework for AI SOC, Agentic SOC and SOC Automation, Oliver Rochford, aisocnews.com/framework, version 0.9, CC BY-NC 4.0.

### **Comments and versions**

Comments are open until 7 December 2026, through [cyberfuturists.com/contact](https://cyberfuturists.com/contact). Each release has a changelog that shows which comments changed the text. Before version 1.0, a practitioner panel with no vendor employees will review which requirements are must-haves.

An interactive builder for this framework, the AI SOC RFP Buddy, is in beta at [cyberfuturists.com/rfp](https://cyberfuturists.com/rfp). It exports the RFP as Word and Excel files. Version 1.0 will add a JSON and YAML schema, in which each record holds the requirement's ID, module, text, rationale, default priority, evidence level and buying scenarios, and the versions that added and last changed it. Mappings will cover OWASP ASI, MITRE ATLAS, NIST AI RMF, ETSI EN 304 223, CSA AI-CAIQ, the EU AI Act, DORA and NIS2.

From version 1.0, vendors can also submit answers to any module at no charge. Each published answer will show its evidence level. A self-reported answer shows as VC or DOC until a reference or a published evaluation result supports it.

aisocnews.com releases a minor version every quarter and a major version once a year.

## **Material reviewed**

These are the sources we reviewed for this draft, with what each adds and what it lacks for a buyer writing an RFP.

|  |  |  |  |
| :-: | :-: | :-: | :-: |
| \*\*Source\*\* | \*\*Type\*\* | \*\*What it contributes\*\* | \*\*What it lacks\*\* |
| \[Gartner, Solution Criteria for Detection and Response AI SOC Agents\](https://www.gartner.com/en/documents/7503053) (February 2026) | Analyst selection tool | Vendor selection criteria to evaluate and compare AI SOC agents | Public access |
| Gartner, Validate the Promises of AI SOC Agents With These Key Questions (Lawson and Davies), reported by \[Help Net Security\](https://www.helpnetsecurity.com/2026/09/09/prophet-security-evaluating-ai-soc-agents/) | Analyst research | Outcome measures such as time to detect and contain, vendor viability, AI washing | Public access and an RFP structure |
| Gartner and\[ Info-Tech\](https://www.infotech.com/research/long-form-rfp-template) RFP toolkits for SIEM, MSS, NDR and EDR | Analyst templates | Procurement structure, scoring tools and demo scripts | AI-specific requirements |
| \[IDC MarketScape: Worldwide Standalone AI SOC Platforms 2026\](https://my.idc.com/getdoc.jsp?containerId=US54127026) | Vendor assessment | Built from vendor RFI responses, demos and reference interviews | A reusable RFP |
| Latio, 2026 Security Operations Report, \[announced on Business Wire\](https://www.businesswire.com/news/home/20260604387492/en/) | Independent analyst evaluation | An evaluation of SOC platforms across EDR, XDR, SIEM, SOAR and MDR | We have not yet reviewed it in full for this draft |
| \[SecOps Unpacked, AI SecOps Evaluation Framework (ASEF)\](https://secops-unpacked.ai/asef/guide) (Stojkovski, with contributors including Chuvakin) | Independent practitioner framework | Scores for SecOps tools and MDR services by stage of the SOC workflow, an autonomy scale for each capability, delivery status kept separate from autonomy, and no blended score | Contract terms, pricing, a test method, pass/fail gates and weights |
| Chuvakin and Rochford, When Marketing Fails: AI SOC and the Curious Gap Between Vendor Claims and User Experience (2026), reported by \[Help Net Security\](https://www.helpnetsecurity.com/2026/03/26/future-ai-soc-vendor-claims/) | Practitioner research | Questions on decision authority, confidence, escalation, workflow coupling, learning inputs, override feedback, adoption depth, failure disclosure and roadmap independence | Scoring and commercial terms |
| Rochford, Reasoning Meets Reliability: An Operating Model for AI in Security Operations (Cyberfuturists, October 2026), sponsored by Swimlane | Practitioner research, vendor-sponsored | Five conditions for giving AI authority (trust, governance, integration, cost and verification), checks that each action produced the intended outcome, independent human review, and outcome metrics by signal source and decision type | Architectural neutrality, because it argues for AI that runs inside an existing automation platform |
| Chuvakin, Stop Building a 2003 SOC with AI,\[ Part 2\](https://medium.com/anton-on-security/stop-building-a-2003-soc-with-ai-triage-must-die-part-2-9843edbe2b32) and\[ Part 3\](https://medium.com/anton-on-security/stop-building-a-2003-soc-with-ai-local-context-failure-modes-and-your-path-part-3-bd6e7e7e8751), and\[ Plan the Journey\](https://medium.com/anton-on-security/beyond-is-your-soc-ai-ready-plan-the-journey-c9654a9ee175) (2026) | Practitioner blog | Blind review, planted wrong verdicts, investigation depth limits, an AI error budget, agent identity | A procurement structure |
| \[Kurien, Buying an AI SOC? Ask These 70 Questions First\](https://www.jessenkurien.com/ai-soc-vendor-evaluation/) (v1.12, September 2026) | Independent guide | 13 areas, an autonomy ladder, planted instructions, off-switch timing, false-closure measurement, exit terms | Module selection, weights and an evaluation protocol |
| \[MITRE ATT\\\&CK Evaluations for Managed Services\](https://medium.com/mitre-engenuity/att-ck-evaluations-for-managed-services-d8c60fda118b) | Independent test programme | Closed-book adversary emulation, with raw results published | The method targets MDR services, so buyers must adapt it for AI SOC products |
| \[UnderDefense, AI SOC Agents: The 2026 Evaluation Report\](https://underdefense.com/ai-soc-agents-%c2%b7-2026/) | Vendor | A 12-point scored framework, a five-scenario proof-of-value playbook and mappings to NIS2 and DORA articles | Neutrality; it scores the publisher's own service against competitors |
| Vendor guides from\[ Dropzone AI\](https://www.dropzone.ai/insights/blog/ai-powered-socs-the-ultimate-buyers-guide),\[ Torq\](https://torq.io/resources/ai-or-die-40-questions/),\[ Conifers\](https://www.conifers.ai/blog/ai-soc-platforms-compared/) and\[ Intezer\](https://intezer.com/blog/guide-to-evaluate-ai-soc-tools) | Vendor | Autonomy, reasoning transparency, integration depth, time to value | Neutral weighting; each favours the publisher's architecture or pricing model |
| \[CSA AI Controls Matrix v1.1\](https://cloudsecurityalliance.org/blog/2026/07/14/ai-controls-matrix-v1-1-strengthening-the-foundation-for-trustworthy-ai) | Standards body | AI shared-responsibility controls and a public self-assessment registry | SOC operations content |
| \[CSA Agentic AI Red Teaming Guide\](https://campustechnology.com/articles/2025/06/13/cloud-security-alliance-offers-playbook-for-red-teaming-agentic-ai-systems.aspx) and MAESTRO | Standards body | Twelve agentic threat categories, each with a test setup, goals and metrics | Procurement questions |
| OWASP Top 10 for Agentic Applications 2026 (\[summary\](https://cycode.com/blog/owasp-top-10-agentic-applications/)) and\[ MITRE ATLAS\](https://atlas.mitre.org) | Standards community | Goal hijacking, tool misuse, privilege abuse, memory poisoning, supply chain risk | Procurement questions |
| \[CoSAI papers\](https://www.coalitionforsecureai.org/?p=1252) | Industry coalition | MCP security, AI incident response and secure-by-design principles for agentic systems | SOC procurement content |
| \[UK AI Cyber Security Code of Practice\](https://www.gov.uk/government/publications/ai-cyber-security-code-of-practice) and\[ ETSI EN 304 223\](https://aistandardshub.org/working-towards-a-european-baseline-for-secure-ai-en-304-223/) | Government code and European Norm | Baseline security measures for AI systems, including against indirect prompt injection | SOC operations content |
| \[EU model contractual clauses for AI procurement (MCC-AI)\](https://www.insideprivacy.com/artificial-intelligence/eus-community-of-practice-publishes-updated-ai-model-contractual-clauses/) (March 2025) | Contract template | Model clauses aligned with the AI Act, in high-risk and light versions | The clauses target public buyers, so private buyers must adapt them |
| \[OMB memo M-25-22\](https://oecd.ai/en/dashboards/policy-initiatives/omb-ai-acquisition-guidance-m-25-22) (April 2025) | Government procurement guidance | US federal AI acquisition requirements, including data ownership and IP rights | Scope beyond US federal agencies |
| CSA AI-CAIQ and\[ Shared Assessments SIG 2026\](https://vorplabs.com/security-framework-changes/sig) | Third-party risk questionnaires | AI domains mapped to NIST AI RMF and ISO/IEC 42001 | SOC operations content; the SIG licence also bars use of its content for AI purposes |

## **Sources**

Research and benchmarks

  - [Tsegai, Kantchelian, Yao and Gao, From Investigation Failures to Reliable SOC Agents: Understanding and Improving LLM-Based Alert Triage (Alert-Bench), arXiv 2610.10608, October 2026](https://arxiv.org/html/2610.10608v1)
  - [Begimher, Leo, Huang, Gaw and Zheng, SIR-Bench: Evaluating Investigation Depth in Security Incident Response Agents, arXiv 2604.12040, April 2026](https://arxiv.org/html/2604.12040v1)
  - [CyberSOCEval, arXiv 2509.20166](https://arxiv.org/abs/2509.20166)
  - [Simbian, The first AI SOC LLM benchmark](https://simbian.ai/blog/the-first-ai-soc-llm-benchmark)
  - [NIST/SEMATECH e-Handbook of Statistical Methods, confidence limits for a proportion](https://itl.nist.gov/div898/handbook/prc/section2/prc241.htm)

Practitioner and analyst material

  - [Gartner, Solution Criteria for Detection and Response AI SOC Agents, February 2026](https://www.gartner.com/en/documents/7503053)
  - [SecOps Unpacked, AI SecOps Evaluation Framework (ASEF)](https://secops-unpacked.ai/asef/guide)
  - [SecOps Unpacked, AI for SecOps vendor landscape](https://secops-unpacked.ai/research/ai-soc-vendors)
  - [Help Net Security, AI SOC vendors are selling a future that production deployments haven't reached yet, 26 March 2026](https://www.helpnetsecurity.com/2026/03/26/future-ai-soc-vendor-claims/)
  - [Help Net Security, Gartner: 70% of SOCs will pilot AI agents. Only 15% will see results, 9 September 2026, sponsored by Prophet Security](https://www.helpnetsecurity.com/2026/09/09/prophet-security-evaluating-ai-soc-agents/)
  - [Dropzone AI, Gartner Hype Cycle for Security Operations 2026](https://www.dropzone.ai/blog/gartner-hype-cycle-security-operations-2026)
  - [Business Wire, SentinelOne named SOC Platform Leader in Latio Security Operations Market Report, June 2026](https://www.businesswire.com/news/home/20260604387492/en/)
  - [SANS Institute, 2026 SOC Survey](https://www.sans.org/research/security-operations-report)
  - [The Hacker News, Only 10% of SOCs say they're getting excellent value from AI, June 2026](https://thehackernews.com/2026/06/only-10-of-socs-say-theyre-getting.html)
  - [MITRE Engenuity, Introducing ATT\&CK Evaluations for Managed Services, October 2021](https://medium.com/mitre-engenuity/att-ck-evaluations-for-managed-services-d8c60fda118b)
  - [eSecurity Planet, MITRE expands security testing to services and deception tools](https://www.esecurityplanet.com/endpoint/mitre-expands-security-testing-to-services-deception-tools/)
  - [Anton Chuvakin, Stop Building a 2003 SOC with AI, Part 2](https://medium.com/anton-on-security/stop-building-a-2003-soc-with-ai-triage-must-die-part-2-9843edbe2b32)
  - [Anton Chuvakin, Stop Building a 2003 SOC with AI, Part 3](https://medium.com/anton-on-security/stop-building-a-2003-soc-with-ai-local-context-failure-modes-and-your-path-part-3-bd6e7e7e8751)
  - [Anton Chuvakin, Beyond Is Your SOC AI Ready? Plan the Journey](https://medium.com/anton-on-security/beyond-is-your-soc-ai-ready-plan-the-journey-c9654a9ee175)
  - [Jessen Kurien, Buying an AI SOC? Ask These 70 Questions First](https://www.jessenkurien.com/ai-soc-vendor-evaluation/)
  - [IDC MarketScape: Worldwide Standalone AI SOC Platforms 2026](https://my.idc.com/getdoc.jsp?containerId=US54127026)
  - [Info-Tech, Long-form RFP template](https://www.infotech.com/research/long-form-rfp-template)

Vendor buyer's guides

  - [Dropzone AI, AI-powered SOCs: the ultimate buyer's guide](https://www.dropzone.ai/insights/blog/ai-powered-socs-the-ultimate-buyers-guide)
  - [Torq, AI or die: 40 questions](https://torq.io/resources/ai-or-die-40-questions/)
  - [Conifers, AI SOC platforms compared](https://www.conifers.ai/blog/ai-soc-platforms-compared/)
  - [Intezer, Guide to evaluating AI SOC tools](https://intezer.com/blog/guide-to-evaluate-ai-soc-tools)
  - [UnderDefense, AI SOC Agents: The 2026 Evaluation Report](https://underdefense.com/ai-soc-agents-%c2%b7-2026/)

Standards

  - [Cloud Security Alliance, AI Controls Matrix v1.1](https://cloudsecurityalliance.org/blog/2026/07/14/ai-controls-matrix-v1-1-strengthening-the-foundation-for-trustworthy-ai)
  - [Campus Technology, Cloud Security Alliance offers playbook for red teaming agentic AI systems, June 2025](https://campustechnology.com/articles/2025/06/13/cloud-security-alliance-offers-playbook-for-red-teaming-agentic-ai-systems.aspx)
  - [Cycode, summary of the OWASP Top 10 for Agentic Applications](https://cycode.com/blog/owasp-top-10-agentic-applications/)
  - [MITRE ATLAS](https://atlas.mitre.org)
  - [OWASP AI Exchange, AI security testing](https://owaspai.org/docs/5_testing/)
  - [CoSAI, security guidance papers](https://www.coalitionforsecureai.org/?p=1252)
  - [UK Government, AI Cyber Security Code of Practice](https://www.gov.uk/government/publications/ai-cyber-security-code-of-practice)
  - [AI Standards Hub, Working towards a European baseline for secure AI: EN 304 223](https://aistandardshub.org/working-towards-a-european-baseline-for-secure-ai-en-304-223/)
  - [OASIS, CACAO Security Playbooks Version 2.0](https://docs.oasis-open.org/cacao/security-playbooks/v2.0/security-playbooks-v2.0.html)
  - [Vorp Labs, Shared Assessments SIG 2026: what changed and how access works](https://vorplabs.com/security-framework-changes/sig)

Procurement guidance

  - [Inside Privacy, EU's Community of Practice publishes updated AI model contractual clauses, March 2025](https://www.insideprivacy.com/artificial-intelligence/eus-community-of-practice-publishes-updated-ai-model-contractual-clauses/)
  - [OECD.AI Policy Navigator, OMB AI Acquisition Guidance (M-25-22)](https://oecd.ai/en/dashboards/policy-initiatives/omb-ai-acquisition-guidance-m-25-22)

Market and pricing

  - [Cribl, Cribl advances AI-powered security operations with new AI SOC acquisition, 19 August 2026](https://cribl.io/news/cribl-advances-ai-powered-security-operations-with-new-ai-soc-acquisition/)
  - [Security Boulevard, Palo Alto acquires Console to expand Cortex agentic security, 2 September 2026](https://securityboulevard.com/2026/09/palo-alto-acquires-console-to-expand-cortex-agentic-security/)
  - [Schneider IT Management, Microsoft 365 E5: Security Copilot now included](https://www.schneider.im/microsoft-365-e5-security-copilot-now-included/)
  - [UnderDefense, AI SOC pricing](https://underdefense.com/blog/ai-soc-pricing/)
  - [D3 Security, Morpheus pricing](https://d3security.com/morpheus/pricing/)
