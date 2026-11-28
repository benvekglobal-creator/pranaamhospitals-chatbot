"""FastAPI + MCP-over-HTTP server for the Pranaam Hospitals A2UI 1.0 Chatbot."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent import BOOKINGS, compile_express_to_a2ui, get_macro_metadata, handle_turn
from pranaam_data import DOCTOR_IMAGES_DIR, IS_VERCEL, IST, kb, next_5am_ist

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("pranaam.server")

CLIENT_DIST = Path(__file__).resolve().parent.parent / "client" / "dist"


async def _daily_5am_ist_sync_loop() -> None:
    """Background scheduler: syncs Master Data (Hospitals, Doctors, Packages) daily at 5:00 AM IST."""
    while True:
        now_ist = datetime.now(IST)
        target = next_5am_ist(now_ist)
        wait_seconds = max(10.0, (target - now_ist).total_seconds())
        logger.info(
            "Next scheduled Master Data sync at %s (in %.1f hours)",
            target.strftime("%Y-%m-%d %I:%M %p IST"),
            wait_seconds / 3600.0,
        )
        try:
            await asyncio.sleep(wait_seconds)
            logger.info("Running scheduled 5:00 AM IST Master Data sync from pranaamhospitals.com...")
            await kb.ensure_fresh(force=True)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Scheduled 5:00 AM sync encountered an error: %s", exc)
            await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    kb.load_snapshot_if_present()
    await kb.ensure_master_data_ready()
    if IS_VERCEL:
        # On Vercel serverless, daily 5:00 AM IST sync is triggered by Vercel Cron (/api/sync)
        yield
        return
    sync_task = asyncio.create_task(_daily_5am_ist_sync_loop())
    try:
        yield
    finally:
        sync_task.cancel()
        try:
            await sync_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Pranaam Hospitals A2UI 1.0 Chatbot Server",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str | None = None
    action: dict[str, Any] | None = None


class HmsSendOtpRequest(BaseModel):
    mobile: str


class HmsVerifyOtpRequest(BaseModel):
    mobile: str
    otp: str
    mode: str = "existing"


class HmsCancelRequest(BaseModel):
    appointment_no: str
    mr_no: str
    access_token: str
    remarks: str = "Cancelled by patient via Pranaam AI Concierge"


class McpRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: int | str | None = 1
    method: str
    params: dict[str, Any] | None = None


MCP_TOOLS = [
    {
        "name": "search_pranaam_doctors",
        "description": "Search live Pranaam Hospitals doctors by name, symptom, specialty, or branch and return an A2UI v1.0 DoctorDirectory surface.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Doctor name, symptom, or keyword"},
                "specialty": {"type": "string", "description": "Specialty name (e.g. Cardiology, Pediatrics)"},
                "branch": {"type": "string", "description": "Branch (Madinaguda, Nallagandla, Zaheerabad, Guntur)"},
            },
        },
    },
    {
        "name": "open_booking_form",
        "description": "Generate an interactive A2UI v1.0 AppointmentBookingForm surface for a doctor or branch at Pranaam Hospitals.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doctor_id": {"type": "string", "description": "Doctor ID, slug, or name"},
                "branch": {"type": "string", "description": "Hospital branch name"},
            },
        },
    },
    {
        "name": "get_pranaam_branches",
        "description": "Return an A2UI v1.0 BranchDirectory surface with live addresses, 24x7 phone numbers, and booking links.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_health_packages",
        "description": "Return an A2UI v1.0 HealthPackagesCard surface with live preventive health checkup packages & prices from pranaamhospitals.com.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_emergency_helplines",
        "description": "Return an A2UI v1.0 EmergencyAndHelpCard with 24/7 Emergency, Appointments, WhatsApp, NEHS, and CGHS numbers.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


@app.get("/api/health")
async def health():
    return {"ok": True, "protocol": "a2ui/1.0", "sync": kb.stats()}


@app.get("/api/status")
async def status():
    await kb.ensure_fresh()
    return {
        "ok": True,
        "protocol": "a2ui/1.0",
        "catalog_id": "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json",
        "sync": kb.stats(),
        "contacts": kb.contacts,
        "macros": get_macro_metadata(),
        "mcp_tools": MCP_TOOLS,
        "bookings_count": len(BOOKINGS),
    }


@app.api_route("/api/sync", methods=["GET", "POST"])
async def sync_website():
    stats = await kb.ensure_fresh(force=True)
    return {"ok": True, "sync": stats}


@app.get("/api/live-slots")
async def get_live_slots(
    doctor_id: str = Query(..., description="Pranaam HMS DOCTORID"),
    branch: str = Query("Madinaguda", description="Branch short name"),
    date: str | None = Query(None, description="Target date YYYY-MM-DD"),
):
    """Real-time proxy to Pranaam HMS /apis/web/doctoravaildates & /apis/web/doctavailtimeslots."""
    await kb.ensure_master_data_ready()
    result = await kb.fetch_live_doctor_slots(doctor_id=doctor_id, branch_name=branch, target_date=date)
    return {"ok": True, "doctor_id": doctor_id, "branch": branch, **result}


@app.post("/api/hms/send-otp")
async def hms_send_otp(req: HmsSendOtpRequest):
    """Trigger a real Pranaam Hospitals SMS OTP to the patient's mobile number."""
    return await kb.hms_send_otp(req.mobile)


@app.post("/api/hms/verify-otp")
async def hms_verify_otp(req: HmsVerifyOtpRequest):
    """Verify the patient's Pranaam HMS SMS OTP and return registered MR profiles."""
    return await kb.hms_verify_otp(req.mobile, req.otp, req.mode)


@app.get("/api/hms/consultation-price")
async def hms_consultation_price(
    doctor_id: str = Query(...),
    mr_no: str = Query(...),
    branch: str = Query("Madinaguda"),
    authorization: str | None = Header(default=None),
):
    """Fetch live consultation charge for a verified patient MR number & doctor."""
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return await kb.hms_get_consultation_price(doctor_id=doctor_id, mr_no=mr_no, branch_name=branch, access_token=token)


@app.post("/api/hms/cancel-appointment")
async def hms_cancel_appointment(req: HmsCancelRequest):
    """Cancel a live Pay-at-Hospital appointment in Pranaam HMS."""
    return await kb.hms_cancel_offline_appointment(
        appointment_no=req.appointment_no,
        mr_no=req.mr_no,
        access_token=req.access_token,
        remarks=req.remarks,
    )


@app.get("/api/bookings")
async def list_bookings():
    return {"bookings": BOOKINGS}


@app.post("/api/chat")
async def chat(
    req: ChatRequest,
    x_gemini_api_key: str | None = Header(default=None),
):
    # Support both A2UI client action envelopes ({action: {name, context}}) and raw text
    action_payload = req.action
    if action_payload and "action" in action_payload and isinstance(action_payload["action"], dict):
        action_payload = action_payload["action"]

    return await handle_turn(
        user_text=req.message,
        action=action_payload,
        gemini_api_key=x_gemini_api_key,
    )


@app.get("/mcp/tools")
async def list_mcp_tools():
    return {"protocol": "mcp+a2ui/1.0", "tools": MCP_TOOLS}


@app.post("/mcp")
async def mcp_jsonrpc(req: McpRequest):
    """MCP JSON-RPC 2.0 endpoint serving A2UI v1.0 surfaces over MCP."""
    await kb.ensure_fresh()
    if req.method == "tools/list":
        return {"jsonrpc": "2.0", "id": req.id, "result": {"tools": MCP_TOOLS}}

    if req.method == "tools/call":
        params = req.params or {}
        tool_name = params.get("name", "")
        args = params.get("arguments") or {}

        if tool_name == "search_pranaam_doctors":
            res = await handle_turn(
                user_text=f"{args.get('query', '')} {args.get('specialty', '')} {args.get('branch', '')}".strip()
                or "show doctors"
            )
        elif tool_name == "open_booking_form":
            res = await handle_turn(
                action={
                    "name": "start_booking",
                    "context": {
                        "doctorId": args.get("doctor_id", ""),
                        "branch": args.get("branch", "Madinaguda"),
                    },
                }
            )
        elif tool_name == "get_pranaam_branches":
            res = await handle_turn(action={"name": "show_branches", "context": {}})
        elif tool_name == "get_health_packages":
            res = await handle_turn(action={"name": "show_packages", "context": {}})
        elif tool_name == "get_emergency_helplines":
            res = await handle_turn(action={"name": "show_emergency", "context": {}})
        else:
            return {
                "jsonrpc": "2.0",
                "id": req.id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }

        return {
            "jsonrpc": "2.0",
            "id": req.id,
            "result": {
                "content": [
                    {"type": "text", "text": res["reply_text"]},
                    {
                        "type": "resource",
                        "resource": {
                            "uri": f"a2ui://surface/{res['surface_id']}",
                            "mimeType": "application/json+a2ui",
                            "text": res["a2ui_messages"],
                        },
                    },
                ],
                "_meta": {"a2uiVersion": "1.0", "expressSource": res["express_source"]},
            },
        }

    return {
        "jsonrpc": "2.0",
        "id": req.id,
        "error": {"code": -32601, "message": f"Unsupported method: {req.method}"},
    }


BUNDLED_DOCTOR_IMAGES = Path(__file__).resolve().parent / "data" / "doctor_images"
IMAGES_SERVE_DIR = BUNDLED_DOCTOR_IMAGES if IS_VERCEL else DOCTOR_IMAGES_DIR
if not IS_VERCEL:
    IMAGES_SERVE_DIR.mkdir(parents=True, exist_ok=True)
if IMAGES_SERVE_DIR.exists():
    app.mount("/doctor-images", StaticFiles(directory=IMAGES_SERVE_DIR), name="doctor-images")

if CLIENT_DIST.exists():
    if (CLIENT_DIST / "assets").exists():
        app.mount("/assets", StaticFiles(directory=CLIENT_DIST / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        target = CLIENT_DIST / full_path
        if full_path and target.exists() and target.is_file():
            return FileResponse(target)
        return FileResponse(CLIENT_DIST / "index.html")
