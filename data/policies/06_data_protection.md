# Customer Data Protection (Synthetic Policy)

## PII-1 Masking
PII-1.1: Card numbers, email addresses, phone numbers and customer names must be masked before customer text is sent to any AI model or written to logs.
PII-1.2: Only the masked version of a complaint may be stored with the dispute.

## PII-2 Card number storage
PII-2.1: Full card numbers are never stored. Systems keep only the last four digits and a keyed hash token.

## PII-3 Access
PII-3.1: Investigation records may be viewed only by signed-in analysts, auditors and administrators. Only analysts and administrators may approve outcomes.
