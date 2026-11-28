"""A2UI 1.0 Agent Engine powered by Pranaam Hospitals' live HMS `/apis/web/*` endpoints."""

from __future__ import annotations

import json
import logging
import os
import random
import re
import string
from datetime import date, timedelta
from typing import Any

from a2ui.core.basic_catalog import BasicCatalog
from a2ui.parser import A2uiPart, TextPart
from a2ui.processor import A2uiRequestProcessor
from a2ui.transformers.macros import MacroExpander

import macros as macros_mod
from macros import ALL_MACROS
from pranaam_data import SYMPTOM_TO_SPECIALTY, kb

logger = logging.getLogger("pranaam.agent")

BOOKINGS: list[dict[str, Any]] = []


def _escape_express(value: str) -> str:
    return json.dumps(str(value or ""))


def _new_surface_id(prefix: str = "pranaam") -> str:
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    return f"{prefix}_{suffix}"


def _new_booking_ref() -> str:
    return "PRN-" + "".join(random.choices(string.digits, k=6))


def _create_pipeline() -> tuple[MacroExpander, A2uiRequestProcessor]:
    expander = MacroExpander(ALL_MACROS, on_error="raise")
    inference_catalog = expander.transform_to_inference_catalog(BasicCatalog("1.0"))
    processor = A2uiRequestProcessor(catalogs=[inference_catalog])
    return expander, processor


def compile_express_to_a2ui(
    express_output: str,
    surface_id: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    expander, processor = _create_pipeline()
    parts = processor.parse_response(express_output)

    text_chunks: list[str] = []
    transport_messages = []

    for part in parts:
        if isinstance(part, TextPart):
            cleaned = part.text.strip()
            if cleaned:
                text_chunks.append(cleaned)
        elif isinstance(part, A2uiPart):
            expanded = expander.transform_to_transport(part.a2ui)
            transport_messages.extend(expanded)

    wire_payload = [
        msg.model_dump(by_alias=True, exclude_none=True)
        for msg in transport_messages
    ]

    if surface_id:
        for msg in wire_payload:
            for key in ("createSurface", "updateComponents", "updateDataModel", "deleteSurface"):
                if key in msg and isinstance(msg[key], dict):
                    msg[key]["surfaceId"] = surface_id

    return "\n\n".join(text_chunks), wire_payload


def get_macro_metadata() -> list[dict[str, str]]:
    items = []
    for fn in ALL_MACROS:
        doc = (fn.__doc__ or "").strip().splitlines()
        items.append({"name": fn.__name__, "summary": doc[0] if doc else "", "module": "server/macros.py"})
    return items


def _detect_branch(text: str) -> str:
    lower = text.lower()
    for b in kb.branches:
        if b["short_name"].lower() in lower or b["id"].lower() in lower:
            return b["short_name"]
    if "miyapur" in lower or "mythri" in lower:
        return "Madinaguda"
    if "gachibowli" in lower or "serilingampally" in lower:
        return "Nallagandla"
    return ""


def _detect_specialty(text: str) -> str:
    lower = text.lower()
    phrase_aliases = [
        (("children", "childrens", "children's", "child care", "child hospital", "kids", "kid", "baby", "babies", "newborn", "infant", "nicu", "picu", "pediatrician", "paediatrician", "pediatric", "paediatric", "child"), "Paediatrics"),
        (("fertility", "infertility", "ivf", "iui"), "Fertility & IVF"),
        (("maternity", "pregnancy", "pregnant", "delivery", "women", "womens", "women's", "gynecologist", "gynaecologist", "gynaecology", "gynecology", "gynec", "gynaec", "obg", "obgyn", "lady doctor"), "Obstetrics & Gynaecology"),
        (("cardiologist", "cardiology", "cardiac", "heart", "ecg", "chest pain"), "Cardiology"),
        (("orthopedic", "orthopaedic", "orthopedics", "orthopaedics", "ortho", "bone", "joint", "knee", "fracture"), "Orthopaedics"),
        (("neurologist", "neurology", "neurosurgeon", "neuro surgery", "neuro", "brain", "stroke", "migraine"), "Neurology"),
        (("dermatologist", "dermatology", "skin", "hair", "rash", "acne"), "Dermatology"),
        (("gastroenterologist", "gastroenterology", "gastro", "stomach", "liver", "acidity"), "Gastroenterology"),
        (("endocrinologist", "endocrinology", "diabetes", "diabetic", "sugar", "thyroid"), "Endocrinology"),
        (("urologist", "urology", "kidney stone", "urine"), "Urology"),
        (("nephrologist", "nephrology", "kidney", "dialysis"), "Nephrology"),
        (("pulmonologist", "pulmonology", "lung", "asthma", "breathing"), "Pulmonology"),
        (("dentist", "dentistry", "dental", "tooth", "teeth"), "Dental"),
        (("ophthalmologist", "ophthalmology", "eye", "vision"), "Ophthalmology"),
        (("ent", "ear", "nose", "throat", "sinus"), "ENT"),
        (("physiotherapist", "physiotherapy", "physio"), "Physiotherapy"),
        (("general surgeon", "general surgery", "laparoscopic", "surgery", "surgeon", "hernia", "appendix"), "General Surgery"),
        (("general medicine", "general doctor", "physician", "fever", "cold", "cough"), "General Medicine"),
    ]
    for keywords, spec in phrase_aliases:
        for kw in keywords:
            if " " in kw:
                if kw in lower:
                    return spec
            elif re.search(rf"\b{re.escape(kw)}s?\b", lower):
                return spec

    for svc in kb.services:
        sname = svc["name"].lower()
        if sname in lower:
            return svc["name"]

    for kw, specs in SYMPTOM_TO_SPECIALTY.items():
        if kw in lower:
            return specs[0]
    return ""


async def _build_local_express_for_text(user_text: str) -> str:
    lower = user_text.lower().strip()
    branch = _detect_branch(user_text)
    specialty = _detect_specialty(user_text)
    today_iso = date.today().isoformat()

    # 0. Welcome -> Step 1: Balanced 3x2 Hospital Photo Cards with exact live branch doctor counts
    if lower in ("", "welcome", "hi", "hello", "hey", "start", "menu", "help"):
        return (
            "Welcome to **Pranaam Hospitals**! Select a **hospital location** below to browse live specialties & doctors — "
            "or type your doctor's name directly (e.g., *\"Book Manish Sir\"*).\n"
            "<a2ui>\n"
            "root = WelcomeLocationsGrid()\n"
            "</a2ui>"
        )

    # 1. Returning-patient direct doctor match (e.g. "Book Manish Sir", "Praggya mam", "Kola Praveen")
    direct_doc = kb.match_doctor_in_text(user_text)
    if direct_doc:
        doc_branch = branch or (direct_doc.get("locations") or ["Madinaguda"])[0]
        live_slots = await kb.fetch_live_doctor_slots(direct_doc["id"], doc_branch)
        macros_mod.CURRENT_LIVE_SLOTS = {direct_doc["id"]: live_slots}
        next_date = live_slots.get("next_date") or today_iso
        default_slot = (live_slots.get("open_slots") or ["10:30 AM"])[0]

        if any(k in lower for k in ("book", "appointment", "slot", "schedule", "visit", "consult", "video")):
            consult_default = "Video Consultation" if "video" in lower or "online" in lower else "Hospital Visit"
            return (
                f"Sure! Let's book your **{consult_default}** with **{direct_doc['name']}** ({doc_branch} Branch) using live available slots:\n"
                "<a2ui>\n"
                f'$/booking/doctorId = {_escape_express(direct_doc["id"])}\n'
                f'$/booking/consultType = [{_escape_express(consult_default)}]\n'
                f'$/booking/branch = [{_escape_express(doc_branch)}]\n'
                f'$/booking/date = {_escape_express(next_date)}\n'
                f'$/booking/slot = [{_escape_express(default_slot)}]\n'
                '$/booking/patientName = ""\n'
                '$/booking/patientPhone = ""\n'
                '$/booking/patientAge = ""\n'
                '$/booking/gender = ["Female"]\n'
                '$/booking/notes = ""\n'
                '$/booking/hmsAccessToken = ""\n'
                '$/booking/hmsPatientId = ""\n'
                '$/booking/hmsUserId = ""\n'
                '$/booking/hmsMode = ""\n'
                '$/booking/hmsOtpVerified = ""\n'
                f"root = AppointmentBookingForm({_escape_express(direct_doc['id'])}, {_escape_express(doc_branch)})\n"
                "</a2ui>"
            )
        return (
            f"Here is **{direct_doc['name']}** ({doc_branch} Branch) with real-time live slots — tap any time or **Book Now**:\n"
            "<a2ui>\n"
            f"root = DoctorCard({_escape_express(direct_doc['id'])}, {_escape_express(doc_branch)})\n"
            "</a2ui>"
        )

    # 2. Emergency / Cashless
    if any(k in lower for k in ("emergency", "ambulance", "helpline", "nehs", "cghs", "cashless", "insurance", "contact", "phone", "whatsapp")):
        return (
            "Here are Pranaam Hospitals' 24/7 emergency, appointment, and cashless helplines:\n"
            "<a2ui>\n"
            "root = EmergencyAndHelpCard()\n"
            "</a2ui>"
        )

    # 3. Health checkup packages
    if any(k in lower for k in ("package", "checkup", "check-up", "preventive", "health test", "diagnostic", "lab", "blood test", "scan", "price", "cost")):
        return (
            f"Here are our live Preventive Health Checkup packages"
            + (f" at **{branch} Branch**" if branch else "")
            + " — tap **Book This Package** to confirm in chat:\n"
            "<a2ui>\n"
            f"root = HealthPackagesCard({_escape_express(branch)})\n"
            "</a2ui>"
        )

    # 4. Branch / Location finder
    if any(k in lower for k in ("branch", "branches", "location", "locations", "address", "where", "directions", "timings", "hours")) and not specialty and "book" not in lower:
        if branch:
            return await _branch_selection_express(branch)
        return (
            "Choose a **Pranaam Hospitals location** below to see exact branch doctors and real-time slots:\n"
            "<a2ui>\n"
            "root = WelcomeLocationsGrid()\n"
            "</a2ui>"
        )

    # 5. Pure branch name typed (e.g. "Guntur", "Zaheerabad", "Nallagandla", "Madinaguda")
    if branch and not specialty and not any(k in lower for k in ("book", "appointment", "doctor")):
        return await _branch_selection_express(branch)

    # 6. Explicit general booking request without a specific specialty
    if any(k in lower for k in ("book", "appointment", "schedule", "slot", "video consultation", "hospital visit")) and not specialty:
        chosen_branch = branch or "Madinaguda"
        consult_default = "Video Consultation" if "video" in lower or "online" in lower else "Hospital Visit"
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        return (
            f"Let's book your **{consult_default}** right here in chat:\n"
            "<a2ui>\n"
            f'$/booking/consultType = [{_escape_express(consult_default)}]\n'
            f'$/booking/branch = [{_escape_express(chosen_branch)}]\n'
            f'$/booking/date = {_escape_express(tomorrow)}\n'
            '$/booking/slot = ["10:30 AM"]\n'
            '$/booking/patientName = ""\n'
            '$/booking/patientPhone = ""\n'
            '$/booking/patientAge = ""\n'
            '$/booking/gender = ["Female"]\n'
            '$/booking/notes = ""\n'
            '$/booking/hmsAccessToken = ""\n'
            '$/booking/hmsPatientId = ""\n'
            '$/booking/hmsUserId = ""\n'
            '$/booking/hmsMode = ""\n'
            '$/booking/hmsOtpVerified = ""\n'
            f'root = AppointmentBookingForm("", {_escape_express(chosen_branch)})\n'
            "</a2ui>"
        )

    # 7. Specialty / symptom / branch doctor search -> fetch REAL live slots for matched doctors!
    if specialty or branch or any(k in lower for k in ("doctor", "specialist", "consult", "pain", "fever", "check", "surgeon", "physician", "care")):
        matches = kb.search_doctors(query=user_text, specialty=specialty, branch=branch, limit=3)
        if matches:
            macros_mod.CURRENT_LIVE_SLOTS = await kb.fetch_slots_for_doctors(matches, branch)
            if specialty == "Paediatrics":
                intro = (
                    "Pranaam Hospitals has a dedicated **24/7 Children's Care centre** "
                    "(Paediatrics, Neonatology, Level-3 NICU & PICU). Tap any live slot or **Book Now**:"
                )
            elif specialty == "Obstetrics & Gynaecology":
                intro = (
                    "Pranaam Hospitals offers **24/7 Women & Maternity Care**. "
                    "Tap any live slot or **Book Now**:"
                )
            else:
                label_bits = [b for b in [specialty, f"{branch} Branch" if branch else ""] if b]
                scope = " · ".join(label_bits)
                intro = f"Here are our live **{scope}** specialists with real-time slots:" if scope else "Here are matching specialists with live slots:"
            return (
                f"{intro}\n"
                "<a2ui>\n"
                f"root = DoctorDirectory({_escape_express(user_text)}, {_escape_express(specialty)}, {_escape_express(branch)}, 3)\n"
                "</a2ui>"
            )

    return (
        "Choose a **Pranaam Hospitals location** below to browse live branch specialties & doctors, "
        "or type your doctor's name directly (e.g., *\"Book Manish Sir\"*):\n"
        "<a2ui>\n"
        "root = WelcomeLocationsGrid()\n"
        "</a2ui>"
    )


async def _branch_selection_express(branch: str) -> str:
    """For small branches (<=3 doctors like Guntur or Zaheerabad), show their exact live doctors immediately!
    For larger branches (Madinaguda, Nallagandla), show their exact live specialty categories."""
    b_docs = kb.branch_doctors.get(branch, [])
    if 0 < len(b_docs) <= 3:
        macros_mod.CURRENT_LIVE_SLOTS = await kb.fetch_slots_for_doctors(b_docs, branch)
        noun = "doctor" if len(b_docs) == 1 else "doctors"
        return (
            f"**Pranaam Hospitals – {branch} Branch** currently has **{len(b_docs)} live {noun}** available for booking — tap any live slot or **Book Now**:\n"
            "<a2ui>\n"
            f'root = DoctorDirectory("", "", {_escape_express(branch)}, 3)\n'
            "</a2ui>"
        )
    return (
        f"Choose a **specialty** available at **Pranaam Hospitals – {branch} Branch** ({len(b_docs)} live doctors):\n"
        "<a2ui>\n"
        f"root = BranchCategoriesGrid({_escape_express(branch)})\n"
        "</a2ui>"
    )


async def _handle_action_to_express(action: dict[str, Any]) -> str:
    name = action.get("name") or ""
    ctx = action.get("context") or {}
    today_iso = date.today().isoformat()

    if name in ("show_locations", "show_branches"):
        return (
            "Select a **Pranaam Hospitals location** below to view live branch doctors and real-time slots:\n"
            "<a2ui>\n"
            "root = WelcomeLocationsGrid()\n"
            "</a2ui>"
        )

    if name == "select_branch":
        branch = str(ctx.get("branch") or "Madinaguda")
        return await _branch_selection_express(branch)

    if name == "select_category":
        branch = str(ctx.get("branch") or "Madinaguda")
        specialty = str(ctx.get("specialty") or "")
        label = str(ctx.get("label") or specialty)
        docs = kb.search_doctors(specialty=specialty, branch=branch, limit=3)
        macros_mod.CURRENT_LIVE_SLOTS = await kb.fetch_slots_for_doctors(docs, branch)
        return (
            f"Live **{label}** doctors at **{branch} Branch** with real-time slots — tap any time or **Book Now**:\n"
            "<a2ui>\n"
            f'root = DoctorDirectory("", {_escape_express(specialty)}, {_escape_express(branch)}, 3)\n'
            "</a2ui>"
        )

    if name == "filter_branch":
        branch = str(ctx.get("branch") or "Madinaguda")
        docs = kb.search_doctors(branch=branch, limit=6)
        macros_mod.CURRENT_LIVE_SLOTS = await kb.fetch_slots_for_doctors(docs[:6], branch)
        return (
            f"Showing live doctors at **Pranaam Hospitals – {branch} Branch** with real-time availability:\n"
            "<a2ui>\n"
            f'root = DoctorDirectory("", "", {_escape_express(branch)}, 6)\n'
            "</a2ui>"
        )

    if name == "filter_specialty":
        specialty = str(ctx.get("specialty") or "")
        docs = kb.search_doctors(specialty=specialty, limit=3)
        macros_mod.CURRENT_LIVE_SLOTS = await kb.fetch_slots_for_doctors(docs, "")
        return (
            f"Live **{specialty}** specialists with real-time slots — tap any time or **Book Now**:\n"
            "<a2ui>\n"
            f'root = DoctorDirectory("", {_escape_express(specialty)}, "", 3)\n'
            "</a2ui>"
        )

    if name == "start_booking":
        doc_id = str(ctx.get("doctorId") or "")
        branch = str(ctx.get("branch") or "Madinaguda")
        doc = kb.get_doctor(doc_id) if doc_id else None
        if doc:
            doc_branch = branch if branch in doc.get("locations", []) else (doc.get("locations") or [branch])[0]
            live_slots = await kb.fetch_live_doctor_slots(doc["id"], doc_branch)
            macros_mod.CURRENT_LIVE_SLOTS = {doc["id"]: live_slots}
            chosen_date = str(ctx.get("date") or live_slots.get("next_date") or today_iso)
            open_list = live_slots.get("open_slots") or ["10:30 AM"]
            chosen_slot = str(ctx.get("slot") or open_list[0])
            branch = doc_branch
            intro = f"Confirm your **{chosen_slot}** slot with **{doc['name']}** ({branch} Branch) right here:"
        else:
            chosen_date = str(ctx.get("date") or (date.today() + timedelta(days=1)).isoformat())
            chosen_slot = str(ctx.get("slot") or "10:30 AM")
            intro = f"Complete your appointment at **{branch} Branch** right here in chat:"

        return (
            f"{intro}\n"
            "<a2ui>\n"
            f'$/booking/doctorId = {_escape_express(doc["id"] if doc else "")}\n'
            '$/booking/consultType = ["Hospital Visit"]\n'
            f'$/booking/branch = [{_escape_express(branch)}]\n'
            f'$/booking/date = {_escape_express(chosen_date)}\n'
            f'$/booking/slot = [{_escape_express(chosen_slot)}]\n'
            '$/booking/patientName = ""\n'
            '$/booking/patientPhone = ""\n'
            '$/booking/patientAge = ""\n'
            '$/booking/gender = ["Female"]\n'
            '$/booking/notes = ""\n'
            '$/booking/hmsAccessToken = ""\n'
            '$/booking/hmsPatientId = ""\n'
            '$/booking/hmsUserId = ""\n'
            '$/booking/hmsMode = ""\n'
            '$/booking/hmsOtpVerified = ""\n'
            f"root = AppointmentBookingForm({_escape_express(doc_id)}, {_escape_express(branch)})\n"
            "</a2ui>"
        )

    if name == "start_package_booking":
        pkg_id = str(ctx.get("packageId") or "")
        branch = str(ctx.get("branch") or "Madinaguda")
        pkg = kb.get_package(pkg_id) if pkg_id else (kb.packages[0] if kb.packages else None)
        title = pkg["title"] if pkg else str(ctx.get("packageTitle") or "Health Checkup Package")
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        return (
            f"Complete your **{title}** booking right here — instant confirmation & SMS to your phone:\n"
            "<a2ui>\n"
            '$/booking/consultType = ["Hospital Visit"]\n'
            f'$/booking/branch = [{_escape_express(branch)}]\n'
            f'$/booking/date = {_escape_express(tomorrow)}\n'
            '$/booking/slot = ["07:30 AM (Fasting)"]\n'
            '$/booking/patientName = ""\n'
            '$/booking/patientPhone = ""\n'
            f"root = PackageBookingForm({_escape_express(pkg_id)}, {_escape_express(branch)})\n"
            "</a2ui>"
        )

    if name == "confirm_booking":
        def _first(val: Any, fallback: str) -> str:
            if isinstance(val, list):
                return str(val[0]) if val else fallback
            return str(val).strip() if val else fallback

        doc_id = _first(ctx.get("doctorId"), "general")
        booking_kind = _first(ctx.get("bookingKind"), "appointment")
        doc = kb.get_doctor(doc_id) if (booking_kind == "appointment" and doc_id != "general") else None
        doctor_name = doc["name"] if doc else _first(ctx.get("doctorName"), "Assigned Specialist")
        branch = _first(ctx.get("branch"), "Madinaguda")
        consult_type = _first(ctx.get("consultType"), "Hospital Visit")
        appt_date = _first(ctx.get("date"), today_iso)
        slot = _first(ctx.get("slot"), "10:30 AM")
        patient_name = _first(ctx.get("patientName"), "Patient")
        patient_phone = _first(ctx.get("patientPhone"), "")
        patient_age = _first(ctx.get("patientAge"), "")
        gender = _first(ctx.get("gender"), "Male")
        notes = _first(ctx.get("notes"), "")

        hms_access_token = _first(ctx.get("hmsAccessToken"), "")
        hms_patient_id = _first(ctx.get("hmsPatientId"), "")
        hms_user_id = _first(ctx.get("hmsUserId"), "")
        hms_mode = _first(ctx.get("hmsMode"), "existing")
        hms_verified = _first(ctx.get("hmsOtpVerified"), "").lower() in ("true", "1", "yes")

        # Live Pranaam HMS booking (creates real OPD appointment + triggers official Pranaam SMS!)
        if booking_kind == "appointment" and doc and hms_verified:
            hms_res = await kb.hms_create_appointment(
                doctor_id=doc["id"],
                doctor_name=doctor_name,
                branch_name=branch,
                consult_type=consult_type,
                appt_date=appt_date,
                slot_label=slot,
                patient_name=patient_name,
                patient_phone=patient_phone,
                patient_age=patient_age,
                gender=gender,
                access_token=hms_access_token,
                mr_no=hms_patient_id,
                user_id=hms_user_id,
                hms_mode=hms_mode,
            )
            if hms_res.get("ok"):
                ref_id = str(hms_res.get("appointment_no") or _new_booking_ref())
                mr_no = str(hms_res.get("mr_no") or hms_patient_id)
                amt = hms_res.get("amount") or 0
                fee_label = f"₹{int(amt):,} · Pay at Hospital" if amt else "Pay at Hospital"
                final_token = str(hms_res.get("access_token") or hms_access_token)
                BOOKINGS.append(
                    {
                        "ref_id": ref_id,
                        "hms_live": True,
                        "mr_no": mr_no,
                        "booking_kind": booking_kind,
                        "doctor_id": doc_id,
                        "doctor_name": doctor_name,
                        "branch": branch,
                        "consult_type": consult_type,
                        "date": appt_date,
                        "slot": slot,
                        "patient_name": patient_name,
                        "patient_phone": patient_phone,
                        "patient_age": patient_age,
                        "notes": notes,
                    }
                )
                return (
                    f"All done! Your live Pranaam HMS appointment **{ref_id}** is confirmed and an official SMS has been sent to **{patient_phone}**.\n"
                    "<a2ui>\n"
                    f"root = BookingConfirmation("
                    f"{_escape_express(ref_id)}, "
                    f"{_escape_express(doctor_name)}, "
                    f"{_escape_express(branch)}, "
                    f"{_escape_express(consult_type)}, "
                    f"{_escape_express(appt_date)}, "
                    f"{_escape_express(slot)}, "
                    f"{_escape_express(patient_name)}, "
                    f"{_escape_express(patient_phone)}, "
                    f"{_escape_express(patient_age)}, "
                    f"{_escape_express(notes)}, "
                    f"{_escape_express(mr_no)}, "
                    f"{_escape_express(fee_label)}, "
                    f"true, "
                    f"{_escape_express(final_token)}, "
                    f'""'
                    f")\n"
                    "</a2ui>"
                )
            else:
                err_msg = str(hms_res.get("error") or "Pranaam HMS could not complete this booking right now.")
                return (
                    f"We could not finalize your live HMS booking yet: **{err_msg}**\n"
                    "<a2ui>\n"
                    f"root = BookingConfirmation("
                    f'"HMS-RETRY", '
                    f"{_escape_express(doctor_name)}, "
                    f"{_escape_express(branch)}, "
                    f"{_escape_express(consult_type)}, "
                    f"{_escape_express(appt_date)}, "
                    f"{_escape_express(slot)}, "
                    f"{_escape_express(patient_name)}, "
                    f"{_escape_express(patient_phone)}, "
                    f"{_escape_express(patient_age)}, "
                    f"{_escape_express(notes)}, "
                    f"{_escape_express(hms_patient_id)}, "
                    f'"Not Charged", '
                    f"false, "
                    f'"", '
                    f"{_escape_express(f'⚠️ Live HMS booking did not complete ({err_msg}). No SMS was sent. Please try another slot or call +91 99660 60000.')}"
                    f")\n"
                    "</a2ui>"
                )

        # Health Checkup Package or general booking request (non-OTP desk callback — honest messaging, never fake SMS)
        ref_id = _new_booking_ref()
        BOOKINGS.append(
            {
                "ref_id": ref_id,
                "hms_live": False,
                "booking_kind": booking_kind,
                "doctor_id": doc_id,
                "doctor_name": doctor_name,
                "branch": branch,
                "consult_type": consult_type,
                "date": appt_date,
                "slot": slot,
                "patient_name": patient_name,
                "patient_phone": patient_phone,
                "patient_age": patient_age,
                "notes": notes,
            }
        )

        return (
            f"Your booking request **{ref_id}** has been logged for **{patient_name}** ({patient_phone}).\n"
            "<a2ui>\n"
            f"root = BookingConfirmation("
            f"{_escape_express(ref_id)}, "
            f"{_escape_express(doctor_name)}, "
            f"{_escape_express(branch)}, "
            f"{_escape_express(consult_type)}, "
            f"{_escape_express(appt_date)}, "
            f"{_escape_express(slot)}, "
            f"{_escape_express(patient_name)}, "
            f"{_escape_express(patient_phone)}, "
            f"{_escape_express(patient_age)}, "
            f"{_escape_express(notes)}, "
            f'"", "", false, "", '
            f'"📞 Our Pranaam appointments desk will confirm this booking on your mobile — or call +91 99660 60000 directly."'
            f")\n"
            "</a2ui>"
        )

    if name == "cancel_hms_booking":
        appt_no = str(ctx.get("appointmentNo") or "")
        mr_no = str(ctx.get("mrNo") or "")
        access_token = str(ctx.get("accessToken") or "")
        doc_name = str(ctx.get("doctorName") or "your doctor")
        branch = str(ctx.get("branch") or "Pranaam Hospitals")
        res = await kb.hms_cancel_offline_appointment(appt_no, mr_no, access_token)
        if res.get("ok"):
            return (
                f"Your live HMS appointment **{appt_no}** with **{doc_name}** ({branch}) has been **cancelled** and the slot is released.\n"
                "<a2ui>\n"
                "root = WelcomeLocationsGrid()\n"
                "</a2ui>"
            )
        return (
            f"Could not cancel **{appt_no}** automatically ({res.get('error', 'HMS error')}). Please call **+91 99660 60000** for immediate assistance.\n"
            "<a2ui>\n"
            "root = WelcomeLocationsGrid()\n"
            "</a2ui>"
        )

    if name == "show_packages":
        branch = str(ctx.get("branch") or "")
        return (
            f"Here are our live Preventive Health Checkup packages"
            + (f" at **{branch} Branch**" if branch else "")
            + ":\n"
            "<a2ui>\n"
            f"root = HealthPackagesCard({_escape_express(branch)})\n"
            "</a2ui>"
        )

    if name == "show_emergency":
        return (
            "Here are Pranaam Hospitals' 24/7 emergency, appointment, and cashless helplines:\n"
            "<a2ui>\n"
            "root = EmergencyAndHelpCard()\n"
            "</a2ui>"
        )

    return await _build_local_express_for_text(str(ctx or name))


async def handle_turn(
    user_text: str | None = None,
    action: dict[str, Any] | None = None,
    gemini_api_key: str | None = None,
) -> dict[str, Any]:
    """Stateless turn handler:
    - Master Data (Hospitals, Doctors, Specialties, Packages): served instantaneously from daily 5:00 AM IST sync.
    - Booking Availability (Dates & Time Slots): ALWAYS queried LIVE from Pranaam HMS REST APIs on every booking/doctor interaction.
    """
    await kb.ensure_master_data_ready()

    macros_mod.CURRENT_LIVE_SLOTS = {}

    if action:
        express_source = await _handle_action_to_express(action)
        mode = "a2ui_live_hms_action"
    else:
        express_source = await _build_local_express_for_text((user_text or "").strip())
        mode = "a2ui_live_hms"

    surface_id = _new_surface_id()
    reply_text, wire_messages = compile_express_to_a2ui(express_source, surface_id=surface_id)
    return {
        "reply_text": reply_text,
        "express_source": express_source,
        "a2ui_messages": wire_messages,
        "surface_id": surface_id,
        "mode": mode,
        "sync_stats": kb.stats(),
        "bookings": BOOKINGS[-10:],
    }
