# VeresÖTE Incident Command

VeresÖTE Incident Command (Hungarian: *VeresÖTE Műveletirányítás*) is a web-based coordination interface for search-and-rescue operations using
Zello Work radios. Its UI is Hungarian. The application is developed for a volunteer
firefighting association and tested in field exercises; it has not been used in a live operation yet.

## Features

- Live responder locations, battery and GPS accuracy on a shared map.
- Track history, replay, sectors, team assignments and coverage estimates.
- Alerts for stale reports, low battery and sector exits.
- Radio log with audio, transcripts when available, and coordinator notes.
- GPX, KML and GeoJSON import/export.
- Optional drone live video and flight-track import.
- Multiple concurrent missions and role-based coordinator accounts.
- Search missions can be closed, exported and automatically purged after retention.
- The mock client simulates searchers and radio traffic without external credentials.

## Architecture

- FastAPI backend with a vanilla JavaScript frontend.
- Static frontend assets ship with the repository; no JavaScript build step is required.
- SQLite persistence and SQLAlchemy.
- Leaflet mapping with Geoman and Turf.js.
- Docker Compose deployment behind Caddy for automatic HTTPS.
- Zello Work API integration for locations, radio history and dispatch.
- Optional local Whisper transcription when Zello transcripts are unavailable.
- MediaMTX for optional drone RTMP ingest and authenticated HLS viewing.
- Caddy terminates HTTPS; the application container is not directly exposed in production.
- The mock Compose configuration binds its web port to localhost.

## Quick start

Docker is required. The mock setup runs without Zello credentials:

```bash
git clone https://github.com/akosjuhaszme/veresote-muveletiranyitas.git
cd veresote-muveletiranyitas
docker compose -f docker-compose.mock.yml up
```

Open <http://localhost:8000> and sign in with `admin` / `admin-jelszo`. This demo credential is for
local mock development only; never use it for a public or production deployment.

To stop the local stack, run `docker compose -f docker-compose.mock.yml down`. The mock database is
stored in a Docker volume and remains until that volume is explicitly removed.

For production, configure `.env` from `.env.example`, set strong unique credentials and a domain,
then run `docker compose up -d --build`. See [the Hungarian deployment checklist](deploy/TELEPITES.md).
The public deployment requires inbound TCP ports 80 and 443; keep the application port private.

## Development and tests

Install the development dependencies and run the test suite:

```bash
pip install -r requirements-dev.txt
pytest
```

## Security and privacy

- Coordinator passwords are stored as bcrypt hashes.
- Authentication uses a signed, `HttpOnly`, `SameSite=Strict` session cookie; HTTPS deployments use
  the `Secure` cookie flag.
- State-changing requests require a CSRF header.
- A strict Content Security Policy and security headers, including `X-Robots-Tag: noindex`, protect
  the web interface from indexing and constrain browser content.
- Responses also include no-index metadata and referrer protections; crawler exclusion is not a
  substitute for authentication.
- Location data is collected only for selected participants during active missions. Closed missions
  and their data are automatically deleted after the configured retention period, 90 days by default.
- Operational deployments handle sensitive location data. Each operator is responsible for their
  instance, access controls, retention settings and privacy obligations.

Please report security vulnerabilities privately using GitHub's **Report a vulnerability** feature,
not in public issues. See [SECURITY.md](SECURITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Third-party services and trademarks

The application relies on external services; each requires your own account or key and acceptance of the
provider's terms. This project is not affiliated with or endorsed by any of them.

- **Zello Work** (Zello Inc.) for push-to-talk radio, locations and message history. "Zello" is a trademark of Zello Inc.
- **what3words** (what3words Ltd.) for three-word addresses, with your own API key. "what3words" is a trademark of what3words Ltd.
- **Lechner Knowledge Centre** (*Lechner Tudásközpont*) for Hungarian state orthophotos via WMS, CC BY 4.0 with attribution.
- Base maps and imagery: OpenStreetMap contributors (ODbL), OpenTopoMap (CC BY-SA), Esri World Imagery and
  Clarity (Esri terms), EOX Sentinel-2 cloudless (CC BY-NC-SA 4.0). Attribution is always shown on the map.

## License

AGPL-3.0. See [LICENSE](LICENSE).
