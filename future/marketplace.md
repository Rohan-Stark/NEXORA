# Marketplace (deferred)

**Goal:** owners offer spare capacity and others consume it under agreed terms.

**Needs eventually:** node listing and pricing or credit model, trust and reputation, stronger isolation
for untrusted workloads, metering and settlement, abuse controls.

**Constraints now:**

- The node owner and the task submitter are distinct concepts in the domain model.
- Execution isolation is designed for hostile workloads from the start (execution skill), not trusted code.
- Resource usage is measured per execution so metering is possible later.

**Not built:** listings, pricing, payments, reputation.
