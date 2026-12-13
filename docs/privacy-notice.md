# Privacy Notice — fast-qr-manager

**Controller:** [publisher/operator name], [address], [contact email] — fill in before going live.
**Last updated:** [date]

## What happens when someone scans a QR code

The QR codes printed in the book point to a short link on our domain (`[qr-domain]`). When a
reader scans one, their phone contacts our server, which records a small, anonymous scan entry
and immediately redirects them to the linked page.

## What we collect

For each scan we store, for **90 days only**:

- date and time of the scan (UTC)
- country derived from the IP address (the IP address itself is **never stored**)
- device class (mobile / tablet / desktop / other), derived from the browser's user-agent
- whether the scan was redirected or shown the "expired" fallback page
- a salted hash used only to estimate the number of unique devices

For codes marked "one-time per user", a random token is stored in a first-party cookie on the
QR domain (`qrt_<code>`) for up to 90 days, so repeat scans from the same device are recognized.
Only a hash of the token is stored on the server.

We do **not** collect names, email addresses, precise locations, or advertising identifiers, and
we do not build profiles or share scan data with third parties.

## Legal basis

Legitimate interest (Art. 6(1)(f) GDPR): anonymous, short-lived statistics needed to know
whether the printed codes are used and to keep the links working.

## Retention

Raw scan entries are deleted automatically after 90 days. Daily aggregates (counts only) may be
kept longer. The hashing salt is rotated whenever raw entries are deleted.

## Your rights

You can request access to, correction of, or deletion of your scan data, or object to
processing, by emailing [privacy contact email]. We respond within 30 days. Because we store
only hashes and country-level data, most requests can be fulfilled by deleting the matching
scan entries. You also have the right to lodge a complaint with your national data protection
authority ([authority name/URL]).

## Hosting and transfers

The service is self-hosted on servers located in the European Union. No personal data is
transferred outside the EU. The only sub-processor is the hosting provider ([provider]), under
a data processing agreement.

## Security

HTTPS everywhere, encrypted disk on the server, access-controlled admin area with an audit log,
and rate limiting on the redirect endpoint.

---

## One-line notice for the book

> Scanning this code opens a link managed by [publisher]. Anonymous scan statistics are
> collected for 90 days; see [privacy URL] for details.
