# Pranaam Hospitals — A2UI 1.0 + Macros + MCP Chatbot

An interactive AI Patient Concierge for **[Pranaam Hospitals](https://pranaamhospitals.com/)** built with:

- **Live Website Sync (`server/pranaam_data.py`)**: Pulls the latest doctors (65+), clinical specialties (32+), branches (Madinaguda, Nallagandla, Zaheerabad, Guntur), preventive health checkup packages & prices, and official booking details directly from `pranaamhospitals.com`'s WordPress REST APIs (`/wp-json/wp/v2/doctors`, `/wp-json/wp/v2/services`, `/wp-json/custom/v1/packages`, `/wp-json/custom/v1/locations`, `/wp-json/custom/v1/diagnostics`).
- **A2UI 1.0 Server-Side `@macro` Components (`server/macros.py`)**: Uses the official `a2ui-agent-sdk` (`BasicCatalog("1.0")`, `@macro`, `MacroExpander`, `A2uiRequestProcessor`) so high-level domain macros (`DoctorCard`, `DoctorDirectory`, `AppointmentBookingForm`, `BookingConfirmation`, `BranchDirectory`, `HealthPackagesCard`, `SpecialtyDirectory`, `EmergencyAndHelpCard`) expand server-side into native A2UI v1.0 wire messages.
- **Official A2UI 1.0 React Renderer (`client/`)**: Built with `@a2ui/react`, `@a2ui/web_core/v1_0`, and `@a2ui/markdown-it`, featuring an integrated **A2UI Wire Inspector** (Express `@macro` source vs. expanded A2UI v1.0 JSON), **MCP Tool Runner**, and **Session Bookings Tracker**.
- **MCP-over-HTTP Endpoint (`POST /mcp`)**: Exposes Pranaam search & booking tools returning A2UI v1.0 surfaces over JSON-RPC 2.0 (`tools/list`, `tools/call`).

## Quick Start

```powershell
# Run the full app (backend + built React A2UI client) on http://127.0.0.1:8080
.\start.ps1
```

Or run manually:

```powershell
cd server
.\.venv\Scripts\uvicorn.exe main:app --host 127.0.0.1 --port 8080
```

Then open **http://127.0.0.1:8080**.

### Optional Gemini API Key

The chatbot works out-of-the-box without an API key using the live `pranaamhospitals.com` dataset + A2UI 1.0 `MacroExpander`. To enable free-form Gemini LLM reasoning with A2UI Express generation, either:
- Click **Gemini Key (Optional)** in the top bar (kept in browser memory only), or
- Set `GEMINI_API_KEY` in `server/.env`.
