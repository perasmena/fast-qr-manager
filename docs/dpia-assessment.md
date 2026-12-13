# DPIA Assessment — fast-qr-manager v1

**Date:** [date] · **Assessor:** [name]

## Conclusion

A Data Protection Impact Assessment is **not required** for v1 under Art. 35 GDPR.

## Reasoning

- Processing is limited to anonymous, short-lived scan metadata (country, device class, time,
  salted hashes). The raw IP address is never stored.
- No systematic monitoring of identifiable individuals, no large-scale processing, no
  sensitive categories, no innovative technologies (Art. 35(3) criteria not met).
- Retention is capped at 90 days for raw data; the one-time cookie is first-party, short-lived,
  and disclosed.

## Re-assessment triggers

Re-run this assessment before adding any of: login-based per-person tracking, precise
geolocation, integration with advertising platforms, processing of children's data at scale,
or moving hosting outside the EU.
