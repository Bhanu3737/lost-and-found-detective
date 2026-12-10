# Security Model

- **Server-side privacy**: private fields of FOUND items (description, brand, features, finder contact, original photo) are redacted in API serializers until a match is Verified. Covered by tests/test_privacy.py.
- **Ownership verification**: questions never contain the answers; max 3 attempts, then a 24-hour lockout and manual-review flag; a trap question detects guessing.
- **Upload validation**: image type verified from content (JPEG/PNG/WEBP only), 5 MB limit, resized to max 1280 px, EXIF/GPS stripped, random file names.
- **Rate limiting**: 10 submissions, 20 verification attempts and 30 previews per IP per hour.
- **Secrets**: GEMINI_API_KEY is read from the environment only; `.env` is git-ignored and `.env.example` documents settings.
- **Injection safety**: parameterized SQLAlchemy queries; user text is escaped when rendered.
- **Graceful AI fallback**: if Gemini fails, a deterministic MOCK engine takes over and the fallback is logged.

Report vulnerabilities by opening a GitHub issue.
