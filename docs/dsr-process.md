# Data Subject Request (DSR) Process

**Contact:** [privacy contact email] · **Response SLA:** 30 days (GDPR Art. 12)

## Intake

1. Request arrives by email. Verify the requester's identity only if reasonably necessary
   (we hold no direct identifiers, so usually no verification is needed).
2. Log the request (date, type, requester email) in the DSR log.

## Fulfillment

- **Access:** provide the scan entries matching the requester (searchable by the salted
  hashes/tokens we hold; if the requester can identify their scans, e.g. approximate time and
  country, match on those).
- **Erasure:** delete all `scans` rows matching the requester's hashes/tokens; confirm in
  writing. Aggregates in `scan_daily` are anonymous counts and cannot be attributed, so they
  are retained.
- **Objection / restriction:** stop using the matching entries; note that redirect statistics
  are aggregate-only, so ongoing processing is limited.

## Escalation

Unresolved after 30 days or legally disputed → escalate to [legal contact / DPO if appointed].
