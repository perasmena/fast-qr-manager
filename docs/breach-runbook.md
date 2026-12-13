# Personal Data Breach Runbook

**Regulatory deadline:** notify the supervisory authority within **72 hours** of becoming
aware (Art. 33 GDPR).

## 1. Detect and contain (hour 0–4)

- Confirm the breach and its scope (what data, how many records, since when).
- Contain: revoke compromised credentials, rotate `SECRET_KEY` and `IP_HASH_SALT`, block the
  attack vector, take affected services offline if needed.

## 2. Assess (hour 4–24)

- What personal data is affected? (Scan metadata is pseudonymous: salted hashes, country,
  device class, timestamps. Raw IPs are never stored — verify this in the DB.)
- Risk to individuals: typically low (no direct identifiers), but assess re-identification
  risk via the salted hashes if the salt leaked.

## 3. Notify authority (within 72 h)

- Notify [supervisory authority] with: nature of breach, categories/approximate number of
  records, likely consequences, measures taken, DPO/contact.

## 4. Notify individuals (if high risk)

- If the risk to individuals is high, inform affected users without undue delay.

## 5. Post-incident

- Document root cause and fixes in the audit log / incident file; update
  `docs/security-checklist.md`; re-run DPIA if processing changed.
