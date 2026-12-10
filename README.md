# Lost & Found Detective

**Live demo:** https://lost-and-found-detective-woad-chi.vercel.app


An AI-powered campus Lost & Found platform that matches lost and found items using images, descriptions, timestamps, and campus locations, then autonomously verifies ownership and coordinates physical recovery through a 4-agent workflow.

## Key Features
- **5-Agent Autonomous Pipeline**: `IntakeAgent`, `MatcherAgent`, `VisionVerifierAgent` ("Detective"), `VerificationAgent`, and `CoordinatorAgent` with a live polling **Agent Activity Log**.
- **Privacy-First Server Serialization**: Found items expose only category, generic campus zone, date, and a Gaussian-blurred thumbnail until ownership verification succeeds. Emails are never exposed between owner and finder.
- **Image Security & Visual Verification**: Validates true image headers (JPG/PNG/WEBP <= 5 MB), strips EXIF/GPS metadata, resizes to max 1280px under random UUID filenames, and gates same-object visual comparison (`ImageComparator`) at pre-score >= 45.
- **Smart Verification**: Mixes multiple-choice and free-text ownership questions with a hidden **trap question**, duplicate report detection (`409`), suspicious claimant flagging, and 3-attempt / high-risk 24-hour lockout for Security review.
- **Natural-Language Search & Live Preview**: Parses queries like `"black wallet near library last night"` into removable filter chips and previews public found candidates live while drafting a Lost report.
- **Campus Insights & Handover Receipt**: Interactive 10-location hotspot heatmap, top categories, peak loss hours, vertical match timeline, and printable handover receipts.
- **Zero-Key MOCK Mode**: Runs end-to-end offline with deterministic rule-based + Pillow AI, and automatically falls back to MOCK per call if Gemini fails at runtime.

## Architecture

```mermaid
flowchart LR
    UI["Plain HTML/CSS/JS Dashboard"] -->|REST + Multipart| API["FastAPI Backend"]
    API -->|BackgroundTasks| Intake["1. IntakeAgent\n(Vision/Text + Embeddings)"]
    Intake --> Matcher["2. MatcherAgent\n(Text 40% + Image 25% + Time 20% + Loc 15%)"]
    Matcher -->|"pre-score >= 45"| ImgCmp["ImageComparator"]
    Matcher -->|"On-demand / Vision Check"| Detective["3. VisionVerifierAgent\n(Detective Report + Photo Questions)"]
    Detective --> Verify["4. VerificationAgent\n(MCQ + Free-text + Trap Check)"]
    Matcher -->|"score >= 60"| Verify
    Verify -->|Pass| Coord["5. CoordinatorAgent\n(Handover + 6-Digit Code + Outbox)"]
    Verify -->|"3 Fails / High Risk"| Lock["Locked -> Security Review"]
    API --> DB[("SQLite + ./uploads")]
```

## Setup in 5 Steps

1. **Create & activate a virtual environment**
   ```bash
   python -m venv venv
   # Linux/macOS: source venv/bin/activate
   # Windows PowerShell: .\venv\Scripts\Activate.ps1
   ```
2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```
3. **Configure environment**
   ```bash
   cp .env.example .env
   # Leave GEMINI_API_KEY blank for deterministic MOCK AI mode, or add your Gemini API key.
   ```
4. **Seed demo data (optional — auto-seeds on empty startup)**
   ```bash
   python scripts/seed.py
   ```
   > On server startup, if the SQLite database has no items yet, the app automatically runs the seed script so the dashboard immediately shows realistic demo data without any manual step.
5. **Run the server**
   ```bash
   uvicorn backend.main:app --reload
   # Or use ./run.sh (Linux/macOS) or run.bat (Windows)
   ```
   Open `http://127.0.0.1:8000` (append `?demo=1` to show the Reset Demo button) and `http://127.0.0.1:8000/docs` for Swagger UI.

## How the Agents & Scoring Work

| Agent | Role | Output |
|---|---|---|
| `IntakeAgent` | Extracts `category`, `color`, `brand`, `condition`, `distinguishing_features[]`, `private_details[]`, `normalized_summary`, and text embeddings. Retries once on bad Gemini JSON, falls back to text-only, then MOCK. | Structured attributes + embeddings |
| `MatcherAgent` | Compares each new report against active opposite-type items (skipping `Recovered` and `Rejected`), keeping top 3 matches using the weighted formula below. | Match candidates + signal breakdown |
| `VisionVerifierAgent` | "Detective" agent invoked via `POST /api/matches/{id}/vision-check`: inspects both photos (falling back cleanly if missing), produces a redacted Detective Report (`verdict`, `confidence`, features unlocked post-verification), and merges tricky photo-based + trap questions (`max 5`). | Detective Report + photo questions |
| `VerificationAgent` | Serves non-leaking MCQ, free-text, and trap questions; grades attempts with risk scoring (`low`/`medium`/`high`); locks after 3 failures or high-risk trap failure. | Pass/fail grade + risk lock |
| `CoordinatorAgent` | Proposes a public handover location (`Library desk` or `Security office`) 24–48h out, issues a 6-digit owner code, writes outbox notifications, and advances status to `Recovered`. | Handover schedule + receipt |

### Matching Formula
$$\text{confidence} = 100 \times (0.40 \cdot \text{text} + 0.25 \cdot \text{image} + 0.20 \cdot \text{time} + 0.15 \cdot \text{location})$$
- **Text (40%)**: Cosine similarity of Gemini embeddings (MOCK: synonym-normalized token overlap + brand/color boost).
- **Image (25%)**: Attribute overlap + Pillow histogram/dHash similarity; when pre-score $\ge 45$, replaced by `ImageComparator` (`compare_images`).
- **Time (20%)**: Requires $\text{found\_time} \ge \text{lost\_time}$ (else $0$); decays via $\exp(-\Delta\text{hours} / 72)$.
- **Location (15%)**: $1.0$ same building, $0.6$ adjacent via campus adjacency map, $0.2$ same zone, $0.0$ otherwise.
- **Category Cap**: Differing categories are capped at `25.0`.

## Privacy & Security Model
- **Server-Enforced Redaction**: `FoundItemPublic` and `serialize_match` strip `description`, `brand`, `private_details`, exact `location`, `held_at`, `contact_name`, `contact_email`, detailed `image_compare` features, and original photos prior to verification.
- **Zero Email Exposure**: Owner and finder emails are never returned in any API response; all notifications route through the simulated platform outbox.
- **Upload & Abuse Controls**: Magic-header Pillow verification, EXIF/GPS stripping, UUID renaming, max 5 MB / 1280px cap, sliding-window IP rate limiting (10 submissions/hr, 20 verifications/hr), duplicate suppression (`409`), and XSS-safe DOM rendering (`textContent`).

## Demo Walkthrough (Lost to Recovered)
1. Open `http://127.0.0.1:8000/?demo=1` and inspect the **Items**, **Matches**, and **Insights** tabs populated by `seed.py`.
2. Go to **Report -> Report Lost Item**, type `"Black Dell XPS laptop with mountain sticker"` at `Library` to watch live public candidates appear in `"Is one of these yours?"`.
3. Submit the Lost report (or check an existing seeded match in **Matches**) and observe the 4-agent pipeline progress in **Agent Activity Log**.
4. Click **Verify ownership** on the Dell laptop match, answer the private detail questions accurately, and choose `"None of these / not applicable"` on the trap question.
5. Inspect the unlocked found item details, the 6-digit handover code, and open the printable **Handover Receipt** (`/api/matches/{id}/receipt`).
6. Enter the 6-digit code in **Confirm Recovery** and watch the status stepper and vertical timeline advance to **Recovered**.

## MOCK vs Gemini Mode
- **MOCK Mode** (`GEMINI_API_KEY` empty): Deterministic, offline-ready using SHA-256 seeded rules, Pillow histograms/dHash, and keyword grading. Header badge displays `MOCK AI`.
- **Gemini Mode** (`GEMINI_API_KEY` set in `.env`): Uses `google-genai` with `GEMINI_MODEL` (default `gemini-2.0-flash`) and `GEMINI_EMBED_MODEL` (default `text-embedding-004`). Header badge displays `GEMINI`. Any runtime quota/network/JSON failure automatically falls back to MOCK for that call and logs `"fallback"` in the Activity Log.

## API Summary
- `POST /api/items`, `GET /api/items`, `GET /api/items/{id}`, `POST /api/items/preview-matches`
- `POST /api/search/parse`
- `GET /api/matches`, `GET /api/matches/{id}`, `POST /api/matches/{id}/vision-check`, `GET /api/matches/{id}/questions`, `POST /api/matches/{id}/verify`, `POST /api/matches/{id}/reject`, `POST /api/matches/{id}/confirm-recovery`, `GET /api/matches/{id}/timeline`, `GET /api/matches/{id}/receipt`
- `GET /api/notifications`, `GET /api/activity-log`, `GET /api/stats`, `GET /api/stats/hotspots`, `GET /api/security/reviews`, `POST /api/demo/reset`, `GET /api/health`

## Project Structure
```text
├── backend/
│   ├── main.py, config.py, db.py, schemas.py, security.py
│   ├── ai/         (base.py, gemini_client.py, mock_client.py)
│   ├── agents/     (intake.py, matcher.py, verification.py, coordinator.py)
│   ├── services/   (activity_log.py, status_machine.py, pipeline.py, stats.py)
│   └── routers/    (items.py, matches.py, system.py)
├── frontend/       (index.html, styles.css, app.js)
├── scripts/        (seed.py)
├── tests/          (test_matcher.py, test_privacy.py, test_status.py, test_verification.py, test_api.py)
└── uploads/
```

## Limitations & Future Work
- **Real Email / SMS Delivery**: Replace the simulated `outbox` table with SMTP, SendGrid, or campus SMS push notifications.
- **QR / Campus ID Handover**: Add desk-scanner verification tied to university SSO / student ID cards.
- **CCTV / Lost-Zone Ingestion**: Integrate security-desk camera keyframes for automated found-item intake.
- **Multi-Campus Support**: Partition campus locations, zones, and security desks by campus tenant.

## Troubleshooting
- **Port 8000 already in use**: Run `uvicorn backend.main:app --port 8001`.
- **Database schema mismatch after updates**: Delete `lost_and_found.db` and re-run `python scripts/seed.py`.
- **Gemini quota or invalid key**: Check the Activity Log for `"fallback"` entries; unset `GEMINI_API_KEY` to force pure MOCK mode.

## Problem Statement Alignment

| Requirement | Where it is implemented |
|---|---|
| Match using images, descriptions, timestamps, locations | `backend/agents/matcher.py`: 0.40 text, 0.25 image, 0.20 time, 0.15 location, with a per-signal breakdown and plain-English explanation |
| Autonomously identify potential matches | Matching runs automatically on every new report |
| Verify ownership through relevant questions | `backend/agents/verification.py`: private-detail questions, a trap question, 3 attempts, lockout |
| Notify users | `backend/agents/coordinator.py`: in-app notifications and a simulated email outbox |
| Facilitate recovery with an agentic workflow | 4 agents (Intake, Matcher, Verification, Coordinator), handover place/time/code, status flow Reported to Matched to Verified to Recovered |
| Transparency | Live Agent Activity Log with reasoning for every action |
| Safety | See SECURITY.md. Run `pytest` for the test suite. CI runs on every push |
