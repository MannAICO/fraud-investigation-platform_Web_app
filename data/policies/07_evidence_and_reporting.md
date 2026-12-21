# Evidence and Investigation Reports (Synthetic Policy)

## EVR-1 Evidence integrity
EVR-1.1: Every piece of evidence used in an investigation is stored with its source and a SHA-256 hash of its content, so any later change can be detected.

## EVR-2 Report standards
EVR-2.1: Every factual statement in an investigation report must cite the evidence or policy section that supports it.
EVR-2.2: Statements that are not supported by cited evidence are not allowed. Reports that fail this check are regenerated or replaced with a template report built directly from the evidence.
EVR-2.3: The report must list any information still missing from the customer.

## EVR-3 Audit trail
EVR-3.1: The audit log is append-only and hash-chained. Its integrity can be verified at any time by an auditor.
