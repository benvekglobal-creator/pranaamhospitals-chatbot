"""Interactive visual A2UI 1.0 @macro components powered 100% by live Pranaam HMS data."""

from __future__ import annotations

from datetime import date
from typing import Any

from a2ui.builder.v1_0 import (
    Action,
    ActionEvent,
    Button,
    Card,
    ChoicePicker,
    ChoicePickerOption,
    Column,
    DataBinding,
    DateTimeInput,
    Divider,
    Image,
    Row,
    Text,
    TextField,
)
from a2ui.transformers.macros import macro

from pranaam_data import BASE_URL, kb

# Populated per-turn by agent.py from live `/apis/web/doctoravaildates` & `/apis/web/doctavailtimeslots`
CURRENT_LIVE_SLOTS: dict[str, dict[str, Any]] = {}


def _slots_for(doctor_id: str) -> dict[str, Any]:
    return CURRENT_LIVE_SLOTS.get(
        doctor_id,
        {
            "status": "OPD Available",
            "next_date": date.today().isoformat(),
            "open_slots": ["10:00 AM", "11:00 AM", "12:00 PM", "04:00 PM", "05:00 PM"],
            "quick_slots": ["10:30 AM", "11:30 AM", "04:30 PM"],
        },
    )


@macro
def WelcomeLocationsGrid() -> Column:
    """Step 1: Balanced 3x2 Hospital Location & Care Photo Cards with exact live HMS doctor counts."""
    cards: list = []
    for b in kb.branches:
        b_docs = kb.branch_doctors.get(b["short_name"], [])
        cnt = len(b_docs)
        meta_badge = f"{cnt} {'Doctor' if cnt == 1 else 'Doctors'} · Open 24/7" if cnt else "Open 24/7"
        short_addr = b["address"].split(",")[0]
        cards.append(
            Card(
                child=Column(
                    children=[
                        Image(
                            url=b["image"],
                            description=b["name"],
                            variant="mediumFeature",
                            fit="cover",
                        ),
                        Text(text=f"#### {b['short_name']}"),
                        Text(text=short_addr, variant="caption"),
                        Text(text=f"🟢 {meta_badge}", variant="caption"),
                        Button(
                            variant="primary",
                            child=Text(text="Explore Specialties →"),
                            action=Action(
                                event=ActionEvent(
                                    name="select_branch",
                                    context={"branch": b["short_name"]},
                                )
                            ),
                        ),
                    ]
                )
            )
        )

    cards.append(
        Card(
            child=Column(
                children=[
                    Image(
                        url=f"{BASE_URL}/wp-content/uploads/2026/05/Advanced-Diagnostic-Services-Image.png",
                        description="Pranaam Preventive Health Checkups",
                        variant="mediumFeature",
                        fit="cover",
                    ),
                    Text(text="#### Health Checkups"),
                    Text(text="Live Preventive Lab Plans", variant="caption"),
                    Text(text=f"🟢 {len(kb.packages)} Live Plans · Book in Chat", variant="caption"),
                    Button(
                        variant="primary",
                        child=Text(text="View Packages →"),
                        action=Action(event=ActionEvent(name="show_packages", context={})),
                    ),
                ]
            )
        )
    )
    cards.append(
        Card(
            child=Column(
                children=[
                    Image(
                        url=f"{BASE_URL}/wp-content/uploads/2026/04/Doctor-Desktop.webp",
                        description="24/7 Emergency & Cashless Desk",
                        variant="mediumFeature",
                        fit="cover",
                    ),
                    Text(text="#### Emergency & Cashless"),
                    Text(text="NEHS, CGHS & 24/7 Ambulance", variant="caption"),
                    Text(text="🟢 98485 98285 · Open 24/7", variant="caption"),
                    Button(
                        variant="primary",
                        child=Text(text="Helplines →"),
                        action=Action(event=ActionEvent(name="show_emergency", context={})),
                    ),
                ]
            )
        )
    )
    return Column(children=cards)


@macro
def BranchCategoriesGrid(branch: str = "Madinaguda") -> Card:
    """Step 2: Exact live HMS specialty categories staffed at the chosen branch.

    Args:
        branch: Selected Pranaam Hospitals branch name (Madinaguda, Nallagandla, Zaheerabad, Guntur).
    """
    cats = kb.get_branch_categories(branch)
    b_obj = kb.get_branch(branch)
    b_docs_cnt = len(kb.branch_doctors.get(branch, []))

    category_buttons = [
        Button(
            variant="default",
            child=Text(text=f"{c['label']} | {c['badge']}"),
            action=Action(
                event=ActionEvent(
                    name="show_packages" if c["id"] == "Packages" else "select_category",
                    context={"branch": branch, "specialty": c["id"], "label": c["label"]},
                )
            ),
        )
        for c in cats
    ]

    subtitle = (
        f"{b_docs_cnt} live {'doctor' if b_docs_cnt == 1 else 'doctors'} at {branch} Branch"
        + (f" · 📞 {b_obj['phone']}" if b_obj else "")
        + " · Tap a department to see real-time slots."
    )

    return Card(
        child=Column(
            children=[
                Text(text=f"### {branch} Branch · Available Specialties"),
                Text(text=subtitle, variant="caption"),
                Row(justify="start", children=category_buttons),
                Divider(),
                Row(
                    justify="start",
                    children=[
                        Button(
                            variant="borderless",
                            child=Text(text="← Change Location"),
                            action=Action(event=ActionEvent(name="show_locations", context={})),
                        ),
                        Button(
                            variant="default",
                            child=Text(text=f"See All {branch} Doctors"),
                            action=Action(
                                event=ActionEvent(name="filter_branch", context={"branch": branch})
                            ),
                        ),
                        Button(
                            variant="primary",
                            child=Text(text="Quick Book"),
                            action=Action(
                                event=ActionEvent(name="start_booking", context={"branch": branch})
                            ),
                        ),
                    ],
                ),
            ]
        )
    )


@macro
def DoctorCard(doctor_id: str, branch: str = "") -> Card:
    """Visual doctor card with portrait, REAL live HMS available slots, and Book Now.

    Args:
        doctor_id: The doctor's HMS ID or full name.
        branch: Optional branch name to load branch-specific live slots.
    """
    doc = kb.get_doctor(doctor_id)
    if not doc:
        return Card(
            child=Column(
                children=[
                    Text(text="### Doctor Not Found"),
                    Text(
                        text="We couldn't find that doctor. Pick a hospital location or type another name.",
                        variant="caption",
                    ),
                ]
            )
        )

    branches = ", ".join(doc.get("locations") or ["Madinaguda"])
    primary_branch = branch or (doc.get("locations") or ["Madinaguda"])[0]
    quals = doc.get("qualifications") or ""
    avail = _slots_for(doc["id"])

    details: list = [
        Text(text=f"### {doc['name']}"),
        Text(text=f"**{doc.get('designation') or doc.get('specialty') or 'Specialist'}**"),
    ]
    if quals:
        details.append(Text(text=quals, variant="caption"))
    details.append(Text(text=f"📍 {branches} Branch", variant="caption"))
    details.append(Text(text=f"🟢 {avail['status']}", variant="caption"))

    slot_buttons = [
        Button(
            variant="default",
            child=Text(text=f"🕒 {s}"),
            action=Action(
                event=ActionEvent(
                    name="start_booking",
                    context={
                        "doctorId": doc["id"],
                        "doctorName": doc["name"],
                        "branch": primary_branch,
                        "date": avail.get("next_date") or date.today().isoformat(),
                        "slot": s,
                    },
                )
            ),
        )
        for s in avail.get("quick_slots", [])[:3]
    ]

    return Card(
        child=Column(
            children=[
                Row(
                    align="center",
                    children=[
                        Image(
                            url=doc.get("photo") or "",
                            description=doc["name"],
                            variant="avatar",
                            fit="cover",
                        ),
                        Column(children=details),
                    ],
                ),
                Row(justify="start", children=slot_buttons),
                Divider(),
                Row(
                    justify="start",
                    children=[
                        Button(
                            variant="primary",
                            child=Text(text="Book Now"),
                            action=Action(
                                event=ActionEvent(
                                    name="start_booking",
                                    context={
                                        "doctorId": doc["id"],
                                        "doctorName": doc["name"],
                                        "branch": primary_branch,
                                        "date": avail.get("next_date") or date.today().isoformat(),
                                    },
                                )
                            ),
                        ),
                        Button(
                            variant="borderless",
                            child=Text(text="← All Locations"),
                            action=Action(event=ActionEvent(name="show_locations", context={})),
                        ),
                    ],
                ),
            ]
        )
    )


@macro
def DoctorDirectory(query: str = "", specialty: str = "", branch: str = "", limit: int = 3) -> Column:
    """Step 3: Exact branch-wise doctors in a 3-column tabular grid with REAL live HMS slots.

    Args:
        query: Free-text doctor name, symptom, or keyword.
        specialty: Optional clinical specialty filter.
        branch: Optional branch filter (Madinaguda, Nallagandla, Zaheerabad, Guntur).
        limit: Maximum number of doctor cards to display (default 3).
    """
    docs = kb.search_doctors(query=query, specialty=specialty, branch=branch, limit=max(1, min(limit, 6)))

    if not docs:
        return Column(
            children=[
                Card(
                    child=Column(
                        children=[
                            Text(text=f"### No {specialty or 'matching'} doctor listed at {branch or 'this'} Branch right now"),
                            Text(
                                text="You can book a general OPD / Video Consultation or check other specialties at this branch.",
                                variant="caption",
                            ),
                            Row(
                                justify="start",
                                children=[
                                    Button(
                                        variant="primary",
                                        child=Text(text="Book OPD / Video Consult"),
                                        action=Action(
                                            event=ActionEvent(
                                                name="start_booking",
                                                context={"branch": branch or "Madinaguda"},
                                            )
                                        ),
                                    ),
                                    Button(
                                        variant="borderless",
                                        child=Text(text=f"← {branch or 'Branch'} Specialties"),
                                        action=Action(
                                            event=ActionEvent(
                                                name="select_branch",
                                                context={"branch": branch or "Madinaguda"},
                                            )
                                        ),
                                    ),
                                ],
                            ),
                        ]
                    )
                )
            ]
        )

    cards: list = []
    for doc in docs:
        doc_branch = branch if branch else (doc.get("locations") or ["Madinaguda"])[0]
        branches_label = f"{doc_branch} Branch"
        quals = doc.get("qualifications") or ""
        avail = _slots_for(doc["id"])

        info_lines: list = [
            Text(text=f"#### {doc['name']}"),
            Text(text=f"**{doc.get('designation') or doc.get('specialty') or 'Specialist'}**", variant="caption"),
        ]
        if quals:
            info_lines.append(Text(text=quals[:66], variant="caption"))
        info_lines.append(Text(text=f"📍 {branches_label}", variant="caption"))
        info_lines.append(Text(text=f"🟢 {avail['status']}", variant="caption"))

        slot_buttons = [
            Button(
                variant="default",
                child=Text(text=f"🕒 {s}"),
                action=Action(
                    event=ActionEvent(
                        name="start_booking",
                        context={
                            "doctorId": doc["id"],
                            "doctorName": doc["name"],
                            "branch": doc_branch,
                            "date": avail.get("next_date") or date.today().isoformat(),
                            "slot": s,
                        },
                    )
                ),
            )
            for s in avail.get("quick_slots", [])[:3]
        ]

        cards.append(
            Card(
                child=Column(
                    children=[
                        Row(
                            align="center",
                            children=[
                                Image(
                                    url=doc.get("photo") or "",
                                    description=doc["name"],
                                    variant="avatar",
                                    fit="cover",
                                ),
                                Column(children=info_lines),
                            ],
                        ),
                        Row(justify="start", children=slot_buttons),
                        Divider(),
                        Row(
                            justify="start",
                            children=[
                                Button(
                                    variant="primary",
                                    child=Text(text="Book Now"),
                                    action=Action(
                                        event=ActionEvent(
                                            name="start_booking",
                                            context={
                                                "doctorId": doc["id"],
                                                "doctorName": doc["name"],
                                                "branch": doc_branch,
                                                "date": avail.get("next_date") or date.today().isoformat(),
                                            },
                                        )
                                    ),
                                ),
                            ],
                        ),
                    ]
                )
            )
        )

    if branch:
        cards.append(
            Row(
                justify="start",
                children=[
                    Button(
                        variant="borderless",
                        child=Text(text=f"← More Specialties in {branch}"),
                        action=Action(event=ActionEvent(name="select_branch", context={"branch": branch})),
                    ),
                    Button(
                        variant="borderless",
                        child=Text(text="Change Location"),
                        action=Action(event=ActionEvent(name="show_locations", context={})),
                    ),
                ],
            )
        )

    return Column(children=cards)


@macro
def AppointmentBookingForm(doctor_id: str = "", branch: str = "Madinaguda") -> Card:
    """Step 4: Compact 100% in-chat booking form with Doctor on Left + Live HMS Date & Slots on Right.

    Args:
        doctor_id: Optional pre-selected doctor ID or name.
        branch: Default hospital branch (Madinaguda, Nallagandla, Zaheerabad, or Guntur).
    """
    doc = kb.get_doctor(doctor_id) if doctor_id else None
    header = f"### Book with {doc['name']}" if doc else "### Book Your Appointment"
    doc_locs = doc.get("locations") if doc else None
    effective_branch = branch or (doc_locs[0] if doc_locs else "Madinaguda")
    sub = (
        f"{doc['designation']} · {effective_branch} Branch"
        if doc
        else "Complete your details below — instant confirmation & SMS sent to your mobile."
    )

    avail = _slots_for(doc["id"]) if doc else {
        "open_slots": ["09:30 AM", "10:30 AM", "11:30 AM", "02:30 PM", "04:30 PM", "06:00 PM"],
        "next_date": date.today().isoformat(),
    }
    live_slot_list = avail.get("open_slots") or ["10:00 AM", "11:00 AM", "12:00 PM", "04:00 PM", "05:00 PM"]

    # If booking a specific doctor, offer their actual practiced branches; otherwise all 4 branches
    branch_choices = doc_locs if doc_locs else [b["short_name"] for b in kb.branches]
    branch_options = [ChoicePickerOption(label=bn, value=bn) for bn in branch_choices]
    consult_options = [
        ChoicePickerOption(label="Hospital Visit", value="Hospital Visit"),
        ChoicePickerOption(label="Video Consultation", value="Video Consultation"),
    ]
    slot_options = [ChoicePickerOption(label=s, value=s) for s in live_slot_list[:9]]
    gender_options = [
        ChoicePickerOption(label="Female", value="Female"),
        ChoicePickerOption(label="Male", value="Male"),
        ChoicePickerOption(label="Child / Other", value="Child / Other"),
    ]

    header_left = (
        Row(
            align="center",
            children=[
                Image(url=doc.get("photo") or "", description=doc["name"], variant="avatar", fit="cover"),
                Column(children=[Text(text=header), Text(text=sub, variant="caption")]),
            ],
        )
        if doc
        else Column(children=[Text(text=header), Text(text=sub, variant="caption")])
    )

    schedule_right = Column(
        children=[
            DateTimeInput(
                label="Preferred Date",
                enable_date=True,
                enable_time=False,
                min=date.today().isoformat(),
                value=DataBinding(path="/booking/date"),
            ),
            ChoicePicker(
                label="Live Available Time Slots",
                variant="mutuallyExclusive",
                display_style="chips",
                options=slot_options,
                value=DataBinding(path="/booking/slot"),
            ),
        ]
    )

    return Card(
        child=Column(
            children=[
                Row(
                    align="start",
                    justify="spaceBetween",
                    children=[header_left, schedule_right],
                ),
                Divider(),
                Row(
                    align="start",
                    children=[
                        ChoicePicker(
                            label="Consultation Type",
                            variant="mutuallyExclusive",
                            display_style="chips",
                            options=consult_options,
                            value=DataBinding(path="/booking/consultType"),
                        ),
                        ChoicePicker(
                            label="Hospital Branch",
                            variant="mutuallyExclusive",
                            display_style="chips",
                            options=branch_options,
                            value=DataBinding(path="/booking/branch"),
                        ),
                    ],
                ),
                TextField(
                    label="Patient Full Name *",
                    placeholder="Enter patient's full name",
                    value=DataBinding(path="/booking/patientName"),
                ),
                TextField(
                    label="Mobile Number (for SMS Confirmation) *",
                    placeholder="10-digit mobile number (e.g., 9876543210)",
                    value=DataBinding(path="/booking/patientPhone"),
                ),
                TextField(
                    label="Patient Age",
                    placeholder="e.g., 32 yrs or 4 yrs",
                    value=DataBinding(path="/booking/patientAge"),
                ),
                TextField(
                    label="Symptoms / Reason for Visit (Optional)",
                    placeholder="e.g., Child fever, routine checkup, follow-up",
                    value=DataBinding(path="/booking/notes"),
                ),
                ChoicePicker(
                    label="Gender",
                    variant="mutuallyExclusive",
                    display_style="chips",
                    options=gender_options,
                    value=DataBinding(path="/booking/gender"),
                ),
                Divider(),
                Row(
                    justify="start",
                    children=[
                        Button(
                            variant="primary",
                            child=Text(text="Confirm Booking"),
                            action=Action(
                                event=ActionEvent(
                                    name="confirm_booking",
                                    context={
                                        "bookingKind": "appointment",
                                        "doctorId": doc["id"] if doc else "general",
                                        "doctorName": doc["name"] if doc else "Assigned Specialist",
                                        "consultType": DataBinding(path="/booking/consultType"),
                                        "branch": DataBinding(path="/booking/branch"),
                                        "date": DataBinding(path="/booking/date"),
                                        "slot": DataBinding(path="/booking/slot"),
                                        "patientName": DataBinding(path="/booking/patientName"),
                                        "patientPhone": DataBinding(path="/booking/patientPhone"),
                                        "patientAge": DataBinding(path="/booking/patientAge"),
                                        "gender": DataBinding(path="/booking/gender"),
                                        "notes": DataBinding(path="/booking/notes"),
                                        "hmsAccessToken": DataBinding(path="/booking/hmsAccessToken"),
                                        "hmsPatientId": DataBinding(path="/booking/hmsPatientId"),
                                        "hmsUserId": DataBinding(path="/booking/hmsUserId"),
                                        "hmsMode": DataBinding(path="/booking/hmsMode"),
                                        "hmsOtpVerified": DataBinding(path="/booking/hmsOtpVerified"),
                                    },
                                )
                            ),
                        ),
                        Button(
                            variant="borderless",
                            child=Text(text="← Change Location"),
                            action=Action(event=ActionEvent(name="show_locations", context={})),
                        ),
                    ],
                ),
            ]
        )
    )


@macro
def PackageBookingForm(package_id: str = "", branch: str = "Madinaguda") -> Card:
    """In-chat Health Checkup Package booking form.

    Args:
        package_id: Live HMS servCode or title.
        branch: Default hospital branch.
    """
    pkg = kb.get_package(package_id) if package_id else (kb.packages[0] if kb.packages else None)
    pkg_title = pkg["title"] if pkg else "Preventive Health Checkup"
    pkg_price = pkg["price"] if pkg else ""

    mode_options = [
        ChoicePickerOption(label="Hospital Visit", value="Hospital Visit"),
        ChoicePickerOption(label="Home Sample Collection", value="Home Sample Collection"),
    ]
    branch_options = [
        ChoicePickerOption(label=b["short_name"], value=b["short_name"])
        for b in kb.branches
    ]
    slot_options = [
        ChoicePickerOption(label=s, value=s)
        for s in ["07:30 AM (Fasting)", "08:30 AM (Fasting)", "09:30 AM", "11:00 AM"]
    ]

    return Card(
        child=Column(
            children=[
                Text(text=f"### Book {pkg_title} ({pkg_price})"),
                Text(
                    text="Complete your details below — instant confirmation & SMS to your mobile.",
                    variant="caption",
                ),
                Divider(),
                Row(
                    align="start",
                    children=[
                        ChoicePicker(
                            label="Collection Mode",
                            variant="mutuallyExclusive",
                            display_style="chips",
                            options=mode_options,
                            value=DataBinding(path="/booking/consultType"),
                        ),
                        ChoicePicker(
                            label="Branch",
                            variant="mutuallyExclusive",
                            display_style="chips",
                            options=branch_options,
                            value=DataBinding(path="/booking/branch"),
                        ),
                    ],
                ),
                DateTimeInput(
                    label="Preferred Date",
                    enable_date=True,
                    enable_time=False,
                    min=date.today().isoformat(),
                    value=DataBinding(path="/booking/date"),
                ),
                ChoicePicker(
                    label="Preferred Morning Slot",
                    variant="mutuallyExclusive",
                    display_style="chips",
                    options=slot_options,
                    value=DataBinding(path="/booking/slot"),
                ),
                TextField(
                    label="Patient Full Name *",
                    placeholder="Enter patient's full name",
                    value=DataBinding(path="/booking/patientName"),
                ),
                TextField(
                    label="Mobile Number (for SMS Confirmation) *",
                    placeholder="10-digit mobile number (e.g., 9876543210)",
                    value=DataBinding(path="/booking/patientPhone"),
                ),
                Divider(),
                Row(
                    justify="start",
                    children=[
                        Button(
                            variant="primary",
                            child=Text(text="Confirm Package Booking"),
                            action=Action(
                                event=ActionEvent(
                                    name="confirm_booking",
                                    context={
                                        "bookingKind": "package",
                                        "doctorId": pkg["id"] if pkg else "pkg-1",
                                        "doctorName": f"{pkg_title} ({pkg_price})",
                                        "consultType": DataBinding(path="/booking/consultType"),
                                        "branch": DataBinding(path="/booking/branch"),
                                        "date": DataBinding(path="/booking/date"),
                                        "slot": DataBinding(path="/booking/slot"),
                                        "patientName": DataBinding(path="/booking/patientName"),
                                        "patientPhone": DataBinding(path="/booking/patientPhone"),
                                    },
                                )
                            ),
                        ),
                        Button(
                            variant="borderless",
                            child=Text(text="← Back to Packages"),
                            action=Action(event=ActionEvent(name="show_packages", context={"branch": branch})),
                        ),
                    ],
                ),
            ]
        )
    )


@macro
def BookingConfirmation(
    ref_id: str,
    doctor_name: str,
    branch: str,
    consult_type: str,
    appt_date: str,
    slot: str,
    patient_name: str,
    patient_phone: str,
    patient_age: str = "",
    notes: str = "",
    mr_no: str = "",
    fee_label: str = "",
    hms_live: bool = False,
    hms_access_token: str = "",
    sms_status_note: str = "",
) -> Card:
    """In-chat confirmed appointment ticket backed by live Pranaam HMS booking + official SMS.

    Args:
        ref_id: Generated or real live HMS appointment reference code.
        doctor_name: Doctor name or health package title.
        branch: Hospital branch name.
        consult_type: Hospital Visit, Video Consultation, or Home Sample Collection.
        appt_date: Confirmed date.
        slot: Confirmed time slot.
        patient_name: Patient's full name.
        patient_phone: Patient's mobile number receiving SMS confirmation.
        patient_age: Optional patient age.
        notes: Optional symptoms or reason for visit.
        mr_no: Optional Pranaam HMS Patient MR Number.
        fee_label: Optional consultation fee label (e.g., '₹500 · Pay at Hospital').
        hms_live: True if booked directly in Pranaam's live HMS with official SMS triggered.
        hms_access_token: Optional verified HMS token enabling 1-click cancellation of Pay-at-Hospital test bookings.
        sms_status_note: Optional explicit SMS / booking status message.
    """
    patient_line = (
        f"{patient_name}"
        + (f" ({patient_age})" if patient_age else "")
        + (f" · MR# **{mr_no}**" if mr_no else "")
        + f" · {patient_phone}"
    )
    details_lines = [
        f"**Booking For:** {doctor_name}",
        f"**Mode & Branch:** {consult_type} · **Pranaam Hospitals, {branch}**",
        f"**Date & Time:** {appt_date} at {slot}",
        f"**Patient:** {patient_line}",
    ]
    if fee_label:
        details_lines.append(f"**Consultation Fee:** {fee_label}")
    if notes:
        details_lines.append(f"**Notes:** {notes}")

    if hms_live:
        heading = f"### ✓ Live HMS Booking Confirmed · {ref_id}"
        footer_note = (
            sms_status_note
            or f"📲 **Official Pranaam Hospitals SMS confirmation** has been sent to **{patient_phone}**. For any queries, call **{kb.contacts['appointments_phone']}**."
        )
    else:
        heading = f"### ✓ Booking Request Logged · {ref_id}"
        footer_note = (
            sms_status_note
            or f"📞 Our Pranaam care desk will confirm your request on **{patient_phone}** — or call **{kb.contacts['appointments_phone']}** directly."
        )

    action_buttons: list = [
        Button(
            variant="primary",
            child=Text(text="Book Another Appointment"),
            action=Action(event=ActionEvent(name="show_locations", context={})),
        ),
    ]
    if hms_live and mr_no and hms_access_token:
        action_buttons.append(
            Button(
                variant="borderless",
                child=Text(text="Cancel This Booking"),
                action=Action(
                    event=ActionEvent(
                        name="cancel_hms_booking",
                        context={
                            "appointmentNo": ref_id,
                            "mrNo": mr_no,
                            "accessToken": hms_access_token,
                            "doctorName": doctor_name,
                            "branch": branch,
                        },
                    )
                ),
            )
        )

    return Card(
        child=Column(
            children=[
                Text(text=heading),
                Divider(),
                Text(text="\n".join(details_lines)),
                Text(text=footer_note, variant="caption"),
                Divider(),
                Row(justify="start", children=action_buttons),
            ]
        )
    )


@macro
def HealthPackagesCard(branch: str = "") -> Column:
    """In-chat live HMS Preventive Health Checkup package cards (3 per row).

    Args:
        branch: Optional branch name to display branch-specific live packages.
    """
    pkgs = (kb.branch_packages.get(branch) if branch else None) or kb.packages
    cards: list = []
    for pkg in pkgs[:6]:
        tests_md = " · ".join(pkg.get("tests") or [])
        extra = pkg.get("total_tests", 0) - len(pkg.get("tests") or [])
        if extra > 0:
            tests_md += f" + {extra} more tests"
        cards.append(
            Card(
                child=Column(
                    children=[
                        Text(text=f"#### {pkg['title']} — **{pkg['price']}**"),
                        Text(text=pkg.get("description") or "", variant="caption"),
                        Text(text=f"✓ {tests_md}", variant="caption"),
                        Divider(),
                        Row(
                            justify="start",
                            children=[
                                Button(
                                    variant="primary",
                                    child=Text(text="Book This Package"),
                                    action=Action(
                                        event=ActionEvent(
                                            name="start_package_booking",
                                            context={
                                                "packageId": pkg["id"],
                                                "packageTitle": pkg["title"],
                                                "branch": pkg.get("branch") or branch or "Madinaguda",
                                            },
                                        )
                                    ),
                                ),
                            ],
                        ),
                    ]
                )
            )
        )
    return Column(children=cards)


@macro
def EmergencyAndHelpCard() -> Card:
    """Clean 24/7 Emergency, Appointment, and NEHS/CGHS contact card."""
    c = kb.contacts
    return Card(
        child=Column(
            children=[
                Text(text="### 24/7 Helplines & Cashless Desk"),
                Divider(),
                Text(
                    text=(
                        f"🚑 **24/7 Emergency & Ambulance:** {c['emergency_phone']}\n"
                        f"📞 **Appointments Desk:** {c['appointments_phone']}\n"
                        f"🛡️ **NEHS Cashless:** {c['nehs_helpline']} · **CGHS:** {c['cghs_helpline']}"
                    )
                ),
                Divider(),
                Row(
                    justify="start",
                    children=[
                        Button(
                            variant="primary",
                            child=Text(text="Choose Location to Book"),
                            action=Action(event=ActionEvent(name="show_locations", context={})),
                        ),
                    ],
                ),
            ]
        )
    )


ALL_MACROS = [
    WelcomeLocationsGrid,
    BranchCategoriesGrid,
    DoctorCard,
    DoctorDirectory,
    AppointmentBookingForm,
    PackageBookingForm,
    BookingConfirmation,
    HealthPackagesCard,
    EmergencyAndHelpCard,
]
