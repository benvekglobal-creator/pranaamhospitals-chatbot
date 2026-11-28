"""Live HMS + WordPress data engine for Pranaam Hospitals (https://pranaamhospitals.com/).

Directly queries Pranaam Hospitals' live HMS booking APIs (`/apis/web/*`) on
every user interaction:
  - /apis/web/clinics                       -> Exact branches & Hospital_Id (clnorgcode)
  - /apis/web/doctorprofiles?clnorgcode=... -> Exact live doctors per branch (Madinaguda, Nallagandla, Zaheerabad, Guntur)
  - /apis/web/doctoravaildates              -> Real live available dates per doctor & branch
  - /apis/web/doctavailtimeslots            -> Real live available time slots per doctor, branch & date
  - /apis/web/healthpackage?hospitalId=...  -> Real live branch-wise health checkup packages & prices
Enriched with WordPress doctor portraits/bios when available.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger("pranaam.data")

BASE_URL = "https://pranaamhospitals.com"
IS_VERCEL = bool(os.getenv("VERCEL"))
BUNDLED_SNAPSHOT_PATH = Path(__file__).parent / "data" / "pranaam_snapshot.json"
SNAPSHOT_PATH = Path("/tmp/pranaam_snapshot.json") if IS_VERCEL else BUNDLED_SNAPSHOT_PATH
DOCTOR_IMAGES_DIR = (
    Path("/tmp/pranaam_doctor_images") if IS_VERCEL else Path(__file__).parent / "data" / "doctor_images"
)
IST = timezone(timedelta(hours=5, minutes=30))
DAILY_SYNC_HOUR_IST = 5  # 5:00 AM IST daily master-data sync
HMS_MIDDLEWARE_KEY = "$2b$10$5FnYj95ETCkrL3gK6p4zIeqigdvkpP8In5x.8K009CbaDgMc4G7VG"


def normalize_indian_mobile(raw: str) -> str:
    """Return clean 10-digit Indian mobile number (e.g. '7207960011') or empty string."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits
    return ""


def format_12h_to_24h(slot_str: str) -> str:
    """Convert '12:00 PM' or '05:30 PM' -> '12:00' / '17:30' (HMS HH:MM format)."""
    s = str(slot_str or "").strip()
    if not s:
        return "10:00"
    for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(s.upper(), fmt).strftime("%H:%M")
        except Exception:
            continue
    return s[:5]


def age_to_dob_iso(age_str: str) -> str:
    """Convert age string like '50' or '32 yrs' to approximate YYYY-MM-DD DOB for HMS signup."""
    m = re.search(r"\d+", str(age_str or ""))
    years = int(m.group(0)) if m else 30
    years = max(0, min(years, 110))
    now_ist = datetime.now(IST)
    birth_year = max(1915, now_ist.year - years)
    return f"{birth_year:04d}-01-01"


def _fix_s3_image_url(raw_url: str) -> str:
    """Fix dotted-bucket S3 URLs (ERR_CERT_COMMON_NAME_INVALID in browsers) -> path-style S3 URL."""
    u = _clean_text(raw_url)
    if not u:
        return ""
    if "images.prosoft.com.s3.ap-south-1.amazonaws.com/" in u:
        fname = u.rsplit("/", 1)[-1]
        if fname:
            return f"https://s3.ap-south-1.amazonaws.com/images.prosoft.com/{fname}"
    return u


def next_5am_ist(now_ist: datetime | None = None) -> datetime:
    now = now_ist or datetime.now(IST)
    target = now.replace(hour=DAILY_SYNC_HOUR_IST, minute=0, second=0, microsecond=0)
    if now >= target:
        target += timedelta(days=1)
    return target


def last_5am_ist(now_ist: datetime | None = None) -> datetime:
    now = now_ist or datetime.now(IST)
    target = now.replace(hour=DAILY_SYNC_HOUR_IST, minute=0, second=0, microsecond=0)
    if now < target:
        target -= timedelta(days=1)
    return target

# Official branch directory keyed by HMS Hospital_Id (clnorgcode)
BRANCH_METADATA: dict[str, dict[str, Any]] = {
    "001001001000": {
        "id": "madinaguda",
        "hospital_id": "001001001000",
        "name": "Madinaguda Branch (Flagship)",
        "short_name": "Madinaguda",
        "address": "1-58/6/40 & 41, Mythri Nagar, Madinaguda, Miyapur, Hyderabad – 500050",
        "phone": "+91 40 2304 2777",
        "mobile": "+91 99660 60000",
        "email": "info@pranaamhospitals.in",
        "hours": "Open 24x7",
        "image": f"{BASE_URL}/wp-content/uploads/2026/05/PranaamBuilding.webp",
    },
    "001001002000": {
        "id": "nallagandla",
        "hospital_id": "001001002000",
        "name": "Nallagandla Branch",
        "short_name": "Nallagandla",
        "address": "Survey No. 369, Kanchi Gachibowli Road, Nallagandla, Hyderabad – 500019",
        "phone": "+91 91212 42844",
        "mobile": "+91 99660 60000",
        "email": "info@pranaamhospitals.in",
        "hours": "Open 24x7",
        "image": f"{BASE_URL}/wp-content/uploads/2026/05/NallagandlaHospitalBuilding.webp",
    },
    "001001006000": {
        "id": "zaheerabad",
        "hospital_id": "001001006000",
        "name": "Zaheerabad Branch",
        "short_name": "Zaheerabad",
        "address": "Platinum Pride Commercial Complex, Mogadampally Cross Road, Zaheerabad – 502220",
        "phone": "+91 77998 28844",
        "mobile": "+91 99660 60000",
        "email": "info@pranaamhospitals.in",
        "hours": "Open 24x7",
        "image": f"{BASE_URL}/wp-content/uploads/2026/05/zaheerabad-branch.webp",
    },
    "001001007000": {
        "id": "guntur",
        "hospital_id": "001001007000",
        "name": "Guntur Branch",
        "short_name": "Guntur",
        "address": "Palakaluru Rd, Peda Palakaluru, Guntur, Andhra Pradesh – 522009",
        "phone": "+91 77998 18844",
        "mobile": "+91 99660 60000",
        "email": "info@pranaamhospitals.in",
        "hours": "Open 24x7",
        "image": f"{BASE_URL}/wp-content/uploads/2026/06/Gunture-1.png",
    },
}

OFFICIAL_CONTACTS: dict[str, Any] = {
    "appointments_phone": "+91 99660 60000",
    "emergency_phone": "+91 98485 98285",
    "whatsapp_url": "https://wa.me/919966060000",
    "whatsapp_number": "+91 99660 60000",
    "nehs_helpline": "+91 96526 58844",
    "cghs_helpline": "+91 96765 38844",
    "email": "info@pranaamhospitals.in",
    "book_now_url": f"{BASE_URL}/book-now",
}

SYMPTOM_TO_SPECIALTY: dict[str, list[str]] = {
    "heart": ["Cardiology"],
    "chest pain": ["Cardiology"],
    "bp": ["Cardiology", "General Medicine"],
    "ecg": ["Cardiology"],
    "child": ["Paediatrics"],
    "children": ["Paediatrics"],
    "baby": ["Paediatrics", "Neonatology"],
    "kid": ["Paediatrics"],
    "nicu": ["Paediatrics", "Neonatology"],
    "newborn": ["Paediatrics", "Neonatology"],
    "pregnancy": ["Obstetrics & Gynaecology"],
    "maternity": ["Obstetrics & Gynaecology"],
    "delivery": ["Obstetrics & Gynaecology"],
    "ivf": ["Fertility", "Obstetrics & Gynaecology"],
    "fertility": ["Fertility", "Obstetrics & Gynaecology"],
    "women": ["Obstetrics & Gynaecology"],
    "bone": ["Orthopaedics"],
    "knee": ["Orthopaedics"],
    "joint": ["Orthopaedics"],
    "fracture": ["Orthopaedics"],
    "brain": ["Neurology", "Neuro Surgery"],
    "stroke": ["Neurology"],
    "migraine": ["Neurology"],
    "diabetes": ["Endocrinology", "General Medicine"],
    "sugar": ["Endocrinology", "General Medicine"],
    "thyroid": ["Endocrinology", "General Medicine"],
    "fever": ["General Medicine", "Paediatrics"],
    "cough": ["Pulmonology", "General Medicine"],
    "cold": ["General Medicine", "ENT"],
    "asthma": ["Pulmonology"],
    "stomach": ["Gastroenterology", "General Medicine"],
    "liver": ["Gastroenterology"],
    "kidney": ["Nephrology", "Urology"],
    "stone": ["Urology", "General Surgery"],
    "urine": ["Urology", "Nephrology"],
    "skin": ["Dermatology"],
    "hair": ["Dermatology"],
    "ear": ["ENT"],
    "nose": ["ENT"],
    "throat": ["ENT"],
    "tooth": ["Dental"],
    "dental": ["Dental"],
    "eye": ["Ophthalmology"],
    "surgery": ["General Surgery"],
    "hernia": ["General Surgery"],
    "appendix": ["General Surgery"],
    "physio": ["Physiotherapy"],
    "diet": ["Dietetics"],
}


def _clean_text(val: Any) -> str:
    if not val:
        return ""
    if isinstance(val, list):
        val = ", ".join(str(x) for x in val if x)
    text = html.unescape(str(val))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _title_case_name(raw: str) -> str:
    cleaned = _clean_text(raw)
    if not cleaned:
        return ""
    # Normalize "Dr.  MANISH GOUR" -> "Dr. Manish Gour"
    parts = cleaned.split()
    out = []
    for p in parts:
        pl = p.lower()
        if pl in ("dr", "dr."):
            out.append("Dr.")
        elif len(p) <= 2 and p.isalpha():
            out.append(p.upper())
        elif "." in p and len(p) <= 6:
            out.append(p.upper())
        elif p.isupper():
            out.append(p.capitalize())
        else:
            out.append(p)
    return " ".join(out)


def _title_case_specialty(raw: str) -> str:
    s = _clean_text(raw)
    if not s:
        return "General Medicine"
    upper = s.upper()
    mapping = {
        "PAEDIATRICS": "Paediatrics",
        "PEDIATRICS": "Paediatrics",
        "PAEDIATRIC SURGERY": "Paediatric Surgery",
        "OBSTETRICS & GYNAECOLOGY": "Obstetrics & Gynaecology",
        "GYNAECOLOGY": "Obstetrics & Gynaecology",
        "ENT": "ENT",
        "CARDIOLOGY": "Cardiology",
        "GENERAL MEDICINE": "General Medicine",
        "GENERAL SURGERY": "General Surgery",
        "ORTHOPAEDICS": "Orthopaedics",
        "ORTHOPEDICS": "Orthopaedics",
        "NEUROLOGY": "Neurology",
        "NEURO SURGERY": "Neuro Surgery",
        "DERMATOLOGY": "Dermatology",
        "GASTROENTEROLOGY": "Gastroenterology",
        "ENDOCRINOLOGY": "Endocrinology",
        "UROLOGY": "Urology",
        "NEPHROLOGY": "Nephrology",
        "PULMONOLOGY": "Pulmonology",
        "DENTAL": "Dental",
        "OPHTHALMOLOGY": "Ophthalmology",
        "PHYSIOTHERAPY": "Physiotherapy",
        "DIETETICS": "Dietetics",
        "FERTILITY": "Fertility & IVF",
        "NEONATOLOGY": "Neonatology",
        "CRITICAL CARE": "Critical Care",
        "RADIOLOGY": "Radiology",
        "PLASTIC SURGERY": "Plastic Surgery",
        "PSYCHIATRY": "Psychiatry",
    }
    if upper in mapping:
        return mapping[upper]
    return " ".join(w if w in ("&", "ENT", "IVF") else w.capitalize() for w in s.split())


def _format_24h_to_12h(hhmm: str) -> str:
    """Convert HMS '17:30' -> '05:30 PM'."""
    try:
        dt = datetime.strptime(hhmm.strip()[:5], "%H:%M")
        return dt.strftime("%I:%M %p")
    except Exception:
        return hhmm.strip()


def _extract_wp_photo(raw: dict[str, Any]) -> str:
    embedded = raw.get("_embedded") or {}
    media = embedded.get("wp:featuredmedia") or []
    if isinstance(media, list) and media:
        first = media[0]
        if isinstance(first, dict):
            sizes = (first.get("media_details") or {}).get("sizes") or {}
            for key in ("medium", "medium_large", "thumbnail", "full"):
                url = (sizes.get(key) or {}).get("source_url")
                if url:
                    return str(url)
            if first.get("source_url"):
                return str(first["source_url"])
    return ""


@dataclass
class PranaamKnowledgeBase:
    # Unique doctors across the network (each has `locations` & `hospital_ids` from live HMS!)
    doctors: list[dict[str, Any]] = field(default_factory=list)
    # Exact per-branch doctor list directly from `/apis/web/doctorprofiles?clnorgcode={hid}`
    branch_doctors: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    services: list[dict[str, Any]] = field(default_factory=list)
    branches: list[dict[str, Any]] = field(default_factory=lambda: list(BRANCH_METADATA.values()))
    packages: list[dict[str, Any]] = field(default_factory=list)
    branch_packages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    contacts: dict[str, Any] = field(default_factory=lambda: dict(OFFICIAL_CONTACTS))
    synced_at: str = ""
    source: str = "initializing"
    last_sync_epoch: float = 0.0
    _wp_enrichment_cache: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    _wp_fetched_epoch: float = 0.0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def stats(self) -> dict[str, Any]:
        nxt = next_5am_ist()
        return {
            "doctors_count": len(self.doctors),
            "branch_counts": {b["short_name"]: len(self.branch_doctors.get(b["short_name"], [])) for b in self.branches},
            "services_count": len(self.services),
            "branches_count": len(self.branches),
            "packages_count": len(self.packages),
            "synced_at": self.synced_at,
            "sync_schedule": "Daily 05:00 AM IST (Master Data) · Real-Time REST API (Booking & Slots)",
            "next_sync_ist": nxt.strftime("%Y-%m-%d %I:%M %p IST"),
            "source": self.source,
            "website": BASE_URL,
        }

    def is_master_data_fresh_today(self) -> bool:
        """True if master data was already synced on or after today's 5:00 AM IST cutoff."""
        if not self.doctors or not self.synced_at:
            return False
        try:
            synced_dt = datetime.fromisoformat(self.synced_at.replace("Z", "+00:00")).astimezone(IST)
            return synced_dt >= last_5am_ist()
        except Exception:
            return False

    async def ensure_master_data_ready(self) -> dict[str, Any]:
        """Instant memory read if master data is fresh since 5:00 AM IST; otherwise sync once."""
        if self.is_master_data_fresh_today():
            return self.stats()
        return await self.ensure_fresh(force=True)

    def load_snapshot_if_present(self) -> bool:
        target = SNAPSHOT_PATH if SNAPSHOT_PATH.exists() else BUNDLED_SNAPSHOT_PATH
        if not target.exists():
            return False
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            self.doctors = data.get("doctors") or []
            self.branch_doctors = data.get("branch_doctors") or {}
            self.services = data.get("services") or []
            self.branches = data.get("branches") or list(BRANCH_METADATA.values())
            self.packages = data.get("packages") or []
            self.branch_packages = data.get("branch_packages") or {}
            self.synced_at = data.get("synced_at") or ""
            self.source = "cached_snapshot"
            return bool(self.doctors)
        except Exception as exc:
            logger.warning("Failed to load snapshot: %s", exc)
            return False

    def _save_snapshot(self) -> None:
        try:
            SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "synced_at": self.synced_at,
                "website": BASE_URL,
                "doctors": self.doctors,
                "branch_doctors": self.branch_doctors,
                "services": self.services,
                "branches": self.branches,
                "packages": self.packages,
                "branch_packages": self.branch_packages,
            }
            SNAPSHOT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Skipping snapshot write (%s)", exc)

    async def ensure_fresh(self, force: bool = False) -> dict[str, Any]:
        now = time.time()
        if not force and self.doctors and (now - self.last_sync_epoch) < 3.0:
            return self.stats()
        async with self._lock:
            now = time.time()
            if not force and self.doctors and (now - self.last_sync_epoch) < 3.0:
                return self.stats()
            await self._sync_from_website()
            return self.stats()

    async def _sync_from_website(self) -> None:
        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; PranaamA2UIConcierge/2.0)",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(
                base_url=BASE_URL,
                headers=headers,
                timeout=10.0,
                verify=False,
                follow_redirects=True,
            ) as client:
                # 1. Fetch live clinics & specializations from HMS
                clinics_res, specs_res, locs_wp_res = await asyncio.gather(
                    client.get("/apis/web/clinics"),
                    client.get("/apis/web/specializations"),
                    client.get("/wp-json/custom/v1/locations"),
                    return_exceptions=True,
                )

                # Build live branches from /apis/web/clinics
                live_clinics: list[dict[str, Any]] = []
                if isinstance(clinics_res, httpx.Response) and clinics_res.status_code == 200:
                    live_clinics = (clinics_res.json() or {}).get("result") or []

                wp_loc_images: dict[str, str] = {}
                if isinstance(locs_wp_res, httpx.Response) and locs_wp_res.status_code == 200:
                    for item in (locs_wp_res.json() or {}).get("items") or []:
                        nm = _clean_text(item.get("name")).lower()
                        img = item.get("image")
                        if nm and isinstance(img, dict) and img.get("url"):
                            wp_loc_images[nm] = str(img["url"])

                parsed_branches: list[dict[str, Any]] = []
                for c in live_clinics:
                    hid = str(c.get("Hospital_Id") or "").strip()
                    hname = _clean_text(c.get("HospitalName"))
                    if not hid or not hname:
                        continue
                    meta = dict(
                        BRANCH_METADATA.get(
                            hid,
                            {
                                "id": hname.lower().replace(" ", "-"),
                                "hospital_id": hid,
                                "name": f"{hname} Branch",
                                "short_name": hname,
                                "address": f"Pranaam Hospitals, {hname}",
                                "phone": OFFICIAL_CONTACTS["appointments_phone"],
                                "mobile": OFFICIAL_CONTACTS["appointments_phone"],
                                "email": OFFICIAL_CONTACTS["email"],
                                "hours": "Open 24x7",
                                "image": wp_loc_images.get(
                                    hname.lower(),
                                    f"{BASE_URL}/wp-content/uploads/2026/05/PranaamBuilding.webp",
                                ),
                            },
                        )
                    )
                    # Use live WP image for Guntur if available (avoids broken URL)
                    if hname.lower() == "guntur" and "guntur" in wp_loc_images:
                        meta["image"] = wp_loc_images["guntur"]
                    parsed_branches.append(meta)

                if parsed_branches:
                    self.branches = parsed_branches

                # 2. Fetch EXACT branch-wise doctors AND branch-wise health packages from HMS in parallel!
                doc_tasks = [
                    client.get(f"/apis/web/doctorprofiles?clnorgcode={b['hospital_id']}")
                    for b in self.branches
                ]
                pkg_tasks = [
                    client.get(f"/apis/web/healthpackage?hospitalId={b['hospital_id']}")
                    for b in self.branches
                ]
                # Refresh WP portrait/bio enrichment every 10 minutes (fast!)
                need_wp = not self._wp_enrichment_cache or (time.time() - self._wp_fetched_epoch) > 600
                extra_tasks = [
                    client.get("/wp-json/wp/v2/doctors?per_page=100&_embed=wp:featuredmedia")
                ] if need_wp else []

                all_res = await asyncio.gather(*doc_tasks, *pkg_tasks, *extra_tasks, return_exceptions=True)
                n_b = len(self.branches)
                doc_results = all_res[:n_b]
                pkg_results = all_res[n_b : 2 * n_b]
                wp_res = all_res[2 * n_b] if extra_tasks else None

                if isinstance(wp_res, httpx.Response) and wp_res.status_code == 200:
                    enrich: dict[str, dict[str, Any]] = {}
                    for item in wp_res.json():
                        acf = item.get("acf") or {}
                        did = _clean_text(acf.get("doctor_id"))
                        nm = _clean_text((item.get("title") or {}).get("rendered")).lower()
                        nm_norm = re.sub(r"[^a-z]", "", nm.replace("dr", ""))
                        rec = {
                            "photo": _extract_wp_photo(item),
                            "designation": _clean_text(acf.get("designation")),
                            "overview": _clean_text(acf.get("overview"))[:300],
                            "expertise": _clean_text(acf.get("expertised_area")),
                        }
                        if did:
                            enrich[did] = rec
                        if nm:
                            enrich[nm] = rec
                        if nm_norm:
                            enrich[f"norm:{nm_norm}"] = rec
                    self._wp_enrichment_cache = enrich
                    self._wp_fetched_epoch = time.time()

                # 3. Parse EXACT branch-wise doctors directly from HMS `/apis/web/doctorprofiles?clnorgcode=...`
                new_branch_doctors: dict[str, list[dict[str, Any]]] = {}
                merged_by_id: dict[str, dict[str, Any]] = {}
                download_candidates: dict[str, list[str]] = {}

                for branch, res in zip(self.branches, doc_results):
                    bname = branch["short_name"]
                    hid = branch["hospital_id"]
                    b_list: list[dict[str, Any]] = []
                    if isinstance(res, httpx.Response) and res.status_code == 200:
                        rows = (res.json() or {}).get("result") or []
                        for row in rows:
                            did = str(row.get("DOCTORID") or "").strip()
                            raw_name = _clean_text(row.get("DOCTOR"))
                            if not did or not raw_name:
                                continue
                            name = _title_case_name(raw_name)
                            spec = _title_case_specialty(row.get("Speciality_Name") or "")
                            qual = _clean_text(row.get("QUALIFICATION"))
                            desig = _clean_text(row.get("DESIGNATITION"))
                            hms_photo = _fix_s3_image_url(row.get("IMAGE_PATH") or "")

                            nm_norm = re.sub(r"[^a-z]", "", name.lower().replace("dr", ""))
                            wp_hit = (
                                self._wp_enrichment_cache.get(did)
                                or self._wp_enrichment_cache.get(name.lower())
                                or self._wp_enrichment_cache.get(f"norm:{nm_norm}")
                                or {}
                            )
                            wp_photo = wp_hit.get("photo") or ""
                            # Prefer crisp WordPress upload, then fixed path-style S3 HMS image
                            candidates = [u for u in [wp_photo, hms_photo] if u]
                            if not candidates:
                                # Probe standard S3 path by doctor_id as last resort
                                candidates = [
                                    f"https://s3.ap-south-1.amazonaws.com/images.prosoft.com/{did}.png",
                                    f"https://s3.ap-south-1.amazonaws.com/images.prosoft.com/{did}.jpg",
                                ]
                            download_candidates[did] = candidates
                            photo = wp_photo or hms_photo

                            if not desig and wp_hit.get("designation"):
                                desig = wp_hit["designation"]
                            if not desig:
                                desig = f"Consultant – {spec}"

                            doc_obj = {
                                "id": did,
                                "name": name,
                                "designation": desig,
                                "specialties": [spec],
                                "specialty": spec,
                                "locations": [bname],
                                "hospital_ids": [hid],
                                "primary_hospital_id": hid,
                                "qualifications": qual,
                                "photo": photo,
                                "overview": wp_hit.get("overview", ""),
                                "expertise": wp_hit.get("expertise", ""),
                                "booking_url": f"{BASE_URL}/hospital-visit?doctorid={did}",
                            }
                            b_list.append(doc_obj)

                            if did in merged_by_id:
                                existing = merged_by_id[did]
                                if bname not in existing["locations"]:
                                    existing["locations"].append(bname)
                                if hid not in existing["hospital_ids"]:
                                    existing["hospital_ids"].append(hid)
                                if spec not in existing["specialties"]:
                                    existing["specialties"].append(spec)
                            else:
                                merged_by_id[did] = dict(doc_obj)

                    new_branch_doctors[bname] = b_list

                # On Vercel, doctor portraits are served statically from client/public/doctor-images/
                # (locally we also download them into server/data/doctor_images/)
                if IS_VERCEL:
                    bundled_imgs = Path(__file__).parent / "data" / "doctor_images"
                    local_photo_map: dict[str, str] = {}
                    for did in download_candidates:
                        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", did)
                        for ext in (".png", ".jpg", ".webp"):
                            if (bundled_imgs / f"{safe_id}{ext}").exists():
                                local_photo_map[did] = f"/doctor-images/{safe_id}{ext}"
                                break
                else:
                    local_photo_map = await self._download_doctor_images(client, download_candidates)
                for did, local_url in local_photo_map.items():
                    if did in merged_by_id:
                        merged_by_id[did]["photo"] = local_url
                for b_list in new_branch_doctors.values():
                    for d in b_list:
                        if d["id"] in local_photo_map:
                            d["photo"] = local_photo_map[d["id"]]

                if merged_by_id:
                    self.branch_doctors = new_branch_doctors
                    self.doctors = list(merged_by_id.values())

                # 4. Parse live HMS specializations
                if isinstance(specs_res, httpx.Response) and specs_res.status_code == 200:
                    raw_specs = specs_res.json()
                    items = raw_specs if isinstance(raw_specs, list) else (raw_specs or {}).get("result") or []
                    self.services = [
                        {
                            "id": str(s.get("id") or ""),
                            "name": _title_case_specialty(s.get("title") or s.get("Speciality_Desc") or ""),
                        }
                        for s in items
                        if s.get("title") or s.get("Speciality_Desc")
                    ]

                # 5. Parse EXACT live branch-wise Health Packages from `/apis/web/healthpackage?hospitalId=...`
                new_branch_pkgs: dict[str, list[dict[str, Any]]] = {}
                all_pkgs_seen: dict[str, dict[str, Any]] = {}
                for branch, res in zip(self.branches, pkg_results):
                    bname = branch["short_name"]
                    plist: list[dict[str, Any]] = []
                    if isinstance(res, httpx.Response) and res.status_code == 200:
                        raw_p = (res.json() or {}).get("data") or []
                        for p in raw_p:
                            code = str(p.get("servCode") or "").strip()
                            title = _clean_text(p.get("servName")).title()
                            cost = p.get("serviceCost")
                            price_str = f"₹{int(cost):,}" if isinstance(cost, (int, float)) else str(cost or "")
                            tests = [
                                _clean_text(t.get("servName")).title()
                                for t in (p.get("services") or [])
                                if isinstance(t, dict) and t.get("servName")
                            ]
                            pkg_obj = {
                                "id": code or f"pkg-{len(plist)+1}",
                                "title": title,
                                "price": price_str,
                                "cost_num": int(cost) if isinstance(cost, (int, float)) else 99999,
                                "branch": bname,
                                "description": f"{len(tests)} diagnostic tests included · {bname} Branch",
                                "tests": tests[:6],
                                "total_tests": len(tests),
                            }
                            plist.append(pkg_obj)
                            if code and code not in all_pkgs_seen:
                                all_pkgs_seen[code] = pkg_obj
                    plist.sort(key=lambda x: x["cost_num"])
                    new_branch_pkgs[bname] = plist

                if all_pkgs_seen:
                    self.branch_packages = new_branch_pkgs
                    # Featured top 6 packages sorted by price from Madinaguda / network
                    featured = new_branch_pkgs.get("Madinaguda") or list(all_pkgs_seen.values())
                    self.packages = sorted(featured, key=lambda x: x["cost_num"])[:6]

            self.synced_at = datetime.now(timezone.utc).isoformat()
            self.last_sync_epoch = time.time()
            self.source = "live_hms_api"
            self._save_snapshot()
            logger.info(
                "Synced LIVE Pranaam HMS: %s",
                {b["short_name"]: len(self.branch_doctors.get(b["short_name"], [])) for b in self.branches},
            )
        except Exception as exc:
            logger.warning("Live HMS sync failed (%s); falling back to cached snapshot", exc)
            if not self.doctors:
                self.load_snapshot_if_present()

    async def _download_doctor_images(
        self,
        client: httpx.AsyncClient,
        candidates_by_id: dict[str, list[str]],
    ) -> dict[str, str]:
        """Download doctor portraits locally into server/data/doctor_images/ and return `/doctor-images/...` URLs."""
        DOCTOR_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        sem = asyncio.Semaphore(10)
        local_urls: dict[str, str] = {}

        async def _fetch_one(did: str, urls: list[str]) -> None:
            safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", did)
            if not safe_id:
                return
            async with sem:
                for u in urls:
                    try:
                        resp = await client.get(u, timeout=10.0)
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if resp.status_code == 200 and len(resp.content) > 1000 and ("image/" in ctype or u.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))):
                            ext = ".png"
                            if "webp" in ctype or u.lower().endswith(".webp"):
                                ext = ".webp"
                            elif "jpeg" in ctype or "jpg" in ctype or u.lower().endswith((".jpg", ".jpeg")):
                                ext = ".jpg"
                            out_file = DOCTOR_IMAGES_DIR / f"{safe_id}{ext}"
                            out_file.write_bytes(resp.content)
                            local_urls[did] = f"/doctor-images/{safe_id}{ext}"
                            return
                    except Exception:
                        continue
                # Fallback to previously downloaded local image if present on disk
                for ext in (".png", ".jpg", ".webp"):
                    existing = DOCTOR_IMAGES_DIR / f"{safe_id}{ext}"
                    if existing.exists() and existing.stat().st_size > 1000:
                        local_urls[did] = f"/doctor-images/{safe_id}{ext}"
                        return

        await asyncio.gather(*(_fetch_one(did, urls) for did, urls in candidates_by_id.items()))
        logger.info("Cached %d/%d doctor portraits locally in %s", len(local_urls), len(candidates_by_id), DOCTOR_IMAGES_DIR)
        return local_urls

    # ---------- Real-Time Live HMS Date & Time Slot Fetchers ----------

    async def fetch_live_doctor_slots(
        self,
        doctor_id: str,
        branch_name: str,
        target_date: str | None = None,
    ) -> dict[str, Any]:
        """Fetch REAL live available dates & open slots from Pranaam HMS `/apis/web/*`."""
        branch = self.get_branch(branch_name) or self.branches[0]
        clnorgcode = branch["hospital_id"]
        headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
        try:
            async with httpx.AsyncClient(
                base_url=BASE_URL,
                headers=headers,
                timeout=6.0,
                verify=False,
            ) as client:
                dates_resp = await client.get(
                    f"/apis/web/doctoravaildates?clnorgcode={clnorgcode}&doctorId={doctor_id}"
                )
                avail_dates: list[str] = []
                if dates_resp.status_code == 200:
                    raw_dates = (dates_resp.json() or {}).get("result")
                    if isinstance(raw_dates, list):
                        for row in raw_dates:
                            if not isinstance(row, dict):
                                continue
                            dt_str = str(row.get("dateTime") or "").strip()
                            if dt_str and int(row.get("isAvailable", 1)) == 1:
                                avail_dates.append(dt_str)

                chosen_date = target_date or (avail_dates[0] if avail_dates else datetime.now().strftime("%Y-%m-%d"))

                slots_resp = await client.get(
                    f"/apis/web/doctavailtimeslots?clnorgcode={clnorgcode}&doctorId={doctor_id}&date={chosen_date}"
                )
                open_slots: list[str] = []
                if slots_resp.status_code == 200:
                    raw_slots = (slots_resp.json() or {}).get("result")
                    if isinstance(raw_slots, list):
                        for row in raw_slots:
                            if isinstance(row, dict) and str(row.get("isavailable") or "").upper() == "Y":
                                t_raw = str(row.get("slottime") or "").strip()
                                if t_raw:
                                    open_slots.append(_format_24h_to_12h(t_raw))

                # Pick nicely spaced slots (every ~15-30 min) so chips are clean & useful
                spaced: list[str] = []
                if len(open_slots) > 9:
                    step = max(1, len(open_slots) // 9)
                    spaced = open_slots[::step][:9]
                else:
                    spaced = open_slots[:9]

                today_str = datetime.now().strftime("%Y-%m-%d")
                if chosen_date == today_str and spaced:
                    status_label = f"Available Today ({len(open_slots)} slots)"
                elif avail_dates:
                    status_label = f"Next Available: {chosen_date}"
                else:
                    status_label = "OPD by Appointment"

                return {
                    "live": True,
                    "status": status_label,
                    "next_date": chosen_date,
                    "available_dates": avail_dates[:7],
                    "open_slots": spaced,
                    "quick_slots": spaced[:3] if spaced else ["10:30 AM", "11:30 AM", "04:30 PM"],
                }
        except Exception as exc:
            logger.warning("Live slots fetch failed for doc=%s branch=%s: %s", doctor_id, branch_name, exc)
            return {
                "live": False,
                "status": "OPD Available",
                "next_date": datetime.now().strftime("%Y-%m-%d"),
                "available_dates": [],
                "open_slots": ["10:00 AM", "11:00 AM", "12:00 PM", "04:00 PM", "05:00 PM"],
                "quick_slots": ["10:30 AM", "11:30 AM", "04:30 PM"],
            }

    async def fetch_slots_for_doctors(
        self,
        doctors: list[dict[str, Any]],
        branch_name: str,
    ) -> dict[str, dict[str, Any]]:
        """Parallel fetch of real live HMS slots for a set of 3 displayed doctor cards."""
        if not doctors:
            return {}
        tasks = [
            self.fetch_live_doctor_slots(
                d["id"],
                branch_name or (d.get("locations") or ["Madinaguda"])[0],
            )
            for d in doctors
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        out: dict[str, dict[str, Any]] = {}
        for d, res in zip(doctors, results):
            if isinstance(res, dict):
                out[d["id"]] = res
        return out

    # ---------- Real-Time Live HMS OTP, Patient Lookup & Appointment Write APIs ----------

    async def hms_send_otp(self, mobile: str) -> dict[str, Any]:
        """Trigger a REAL Pranaam Hospitals SMS OTP via /apis/web/checkPatientAndSendOTP or /apis/web/sendotp."""
        m10 = normalize_indian_mobile(mobile)
        if not m10:
            return {"ok": False, "error": "Please enter a valid 10-digit Indian mobile number."}

        try:
            async with httpx.AsyncClient(
                base_url=BASE_URL,
                headers={"User-Agent": "Mozilla/5.0 (compatible; PranaamA2UIConcierge/2.0)", "Accept": "application/json"},
                timeout=12.0,
                verify=False,
                follow_redirects=True,
            ) as client:
                resp = await client.post(
                    "/apis/web/checkPatientAndSendOTP",
                    data={"mobileNo": f"91{m10}"},
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                body = resp.json() if resp.status_code == 200 else {}
                status = body.get("status")
                if status == 0:
                    return {
                        "ok": True,
                        "mode": "existing",
                        "mobile": m10,
                        "message": body.get("message") or f"OTP sent via Pranaam SMS to +91 {m10}.",
                    }
                if status == 2:
                    # New mobile number -> trigger Pranaam's signup OTP endpoint
                    sresp = await client.post(
                        "/apis/web/sendotp",
                        json={"mobileNo": m10},
                        headers={"Content-Type": "application/json"},
                    )
                    sbody = sresp.json() if sresp.status_code == 200 else {}
                    if sbody.get("status") == 0:
                        return {
                            "ok": True,
                            "mode": "signup",
                            "mobile": m10,
                            "message": sbody.get("message") or f"Verification OTP sent via Pranaam SMS to +91 {m10}.",
                        }
                    return {
                        "ok": False,
                        "error": sbody.get("message") or "Could not send signup OTP via Pranaam HMS.",
                    }
                return {
                    "ok": False,
                    "error": body.get("message") or f"Pranaam HMS OTP service returned status {resp.status_code}.",
                }
        except Exception as exc:
            logger.warning("HMS send_otp failed for %s: %s", m10, exc)
            return {"ok": False, "error": f"Unable to reach Pranaam SMS service right now ({exc})."}

    async def hms_verify_otp(self, mobile: str, otp: str, mode: str = "existing") -> dict[str, Any]:
        """Verify Pranaam HMS SMS OTP and return accessToken + registered patient MR profiles."""
        m10 = normalize_indian_mobile(mobile)
        otp_clean = re.sub(r"\D", "", str(otp or ""))
        if not m10 or len(otp_clean) < 4:
            return {"ok": False, "error": "Please enter a valid mobile number and OTP."}

        try:
            async with httpx.AsyncClient(
                base_url=BASE_URL,
                headers={"User-Agent": "Mozilla/5.0 (compatible; PranaamA2UIConcierge/2.0)", "Accept": "application/json"},
                timeout=12.0,
                verify=False,
                follow_redirects=True,
            ) as client:
                if mode == "signup":
                    resp = await client.post(
                        "/apis/web/verifysignupOTP",
                        json={"mobileNo": m10, "otp": otp_clean},
                        headers={"Content-Type": "application/json"},
                    )
                    body = resp.json() if resp.status_code == 200 else {}
                    if body.get("status") == 0:
                        return {
                            "ok": True,
                            "mode": "signup",
                            "mobile": m10,
                            "access_token": body.get("accessToken") or "",
                            "user_id": "",
                            "patients": [],
                            "message": "Mobile verified! Enter patient details to complete live booking.",
                        }
                    return {"ok": False, "error": body.get("message") or "Invalid OTP. Please check and try again."}

                # Existing patient OTP verification
                resp = await client.post(
                    "/apis/web/verifyOTP",
                    data={"mobileNo": f"91{m10}", "otp": otp_clean},
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                body = resp.json() if resp.status_code == 200 else {}
                if body.get("status") != 0:
                    return {"ok": False, "error": body.get("message") or "Invalid OTP. Please check and try again."}

                access_token = str(body.get("accessToken") or "")
                user_obj = body.get("user") if isinstance(body.get("user"), dict) else {}
                user_id = str(user_obj.get("patientId") or user_obj.get("userId") or "")

                patients: list[dict[str, Any]] = []
                auth_headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
                try:
                    pres = await client.get(f"/apis/web/patientbymobilename?mobile=91{m10}", headers=auth_headers)
                    pdata = pres.json() if pres.status_code == 200 else {}
                    if pdata.get("status") == 0 and isinstance(pdata.get("result"), list):
                        for row in pdata["result"]:
                            if not isinstance(row, dict):
                                continue
                            mr = str(row.get("patientmr_no") or "").strip()
                            nm = _title_case_name(row.get("patient_name") or "")
                            if mr and nm:
                                patients.append(
                                    {
                                        "mr_no": mr,
                                        "name": nm,
                                        "age": str(row.get("age") or "").strip(),
                                        "gender": str(row.get("gender") or "").strip(),
                                    }
                                )
                except Exception as pexc:
                    logger.warning("patientbymobilename lookup failed: %s", pexc)

                if not patients and access_token:
                    try:
                        pres2 = await client.get(
                            f"/apis/web/patientbymobile?mobile=91{m10}",
                            headers={**auth_headers, "middleware-key": HMS_MIDDLEWARE_KEY},
                        )
                        pdata2 = pres2.json() if pres2.status_code == 200 else {}
                        if pdata2.get("status") == 0 and isinstance(pdata2.get("result"), list):
                            for row in pdata2["result"]:
                                if not isinstance(row, dict):
                                    continue
                                mr = str(row.get("patientmr_no") or "").strip()
                                nm = _title_case_name(row.get("patient_name") or "")
                                if mr and nm:
                                    patients.append(
                                        {
                                            "mr_no": mr,
                                            "name": nm,
                                            "age": str(row.get("age") or "").strip(),
                                            "gender": str(row.get("gender") or "").strip(),
                                        }
                                    )
                    except Exception:
                        pass

                return {
                    "ok": True,
                    "mode": "existing",
                    "mobile": m10,
                    "access_token": access_token,
                    "user_id": user_id or (patients[0]["mr_no"] if patients else ""),
                    "patients": patients,
                    "message": (
                        f"Verified! Found {len(patients)} registered patient profile(s)."
                        if patients
                        else "Mobile verified with Pranaam HMS."
                    ),
                }
        except Exception as exc:
            logger.warning("HMS verify_otp failed for %s: %s", m10, exc)
            return {"ok": False, "error": f"Unable to verify OTP right now ({exc})."}

    async def hms_get_consultation_price(
        self,
        doctor_id: str,
        mr_no: str,
        branch_name: str,
        access_token: str = "",
    ) -> dict[str, Any]:
        """Fetch live consultation charge & visitType from Pranaam HMS."""
        branch = self.get_branch(branch_name) or self.branches[0]
        clnorgcode = branch["hospital_id"]
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "middleware-key": HMS_MIDDLEWARE_KEY,
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        try:
            async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0, verify=False) as client:
                resp = await client.get(
                    f"/apis/web/fullconsultationprice?doctorId={doctor_id}&mrnumber={mr_no}&hospitalId={clnorgcode}",
                    headers=headers,
                )
                body = resp.json() if resp.status_code == 200 else {}
                res = body.get("result") if isinstance(body.get("result"), dict) else {}
                if body.get("status") == 0 and res:
                    charge = res.get("consultationCharge") or 0
                    return {
                        "ok": True,
                        "visit_type": str(res.get("visitType") or "1"),
                        "visit_type_name": str(res.get("visitTypeName") or "Consultation"),
                        "consultation_charge": float(charge) if str(charge).replace(".", "", 1).isdigit() else 0,
                    }
        except Exception as exc:
            logger.warning("fullconsultationprice failed: %s", exc)
        return {"ok": False, "visit_type": "1", "visit_type_name": "Consultation", "consultation_charge": 0}

    async def hms_create_appointment(
        self,
        *,
        doctor_id: str,
        doctor_name: str,
        branch_name: str,
        consult_type: str,
        appt_date: str,
        slot_label: str,
        patient_name: str,
        patient_phone: str,
        patient_age: str = "",
        gender: str = "Male",
        access_token: str = "",
        mr_no: str = "",
        user_id: str = "",
        hms_mode: str = "existing",
    ) -> dict[str, Any]:
        """Create a REAL live appointment in Pranaam Hospitals HMS (Pay at Hospital) and trigger official SMS."""
        m10 = normalize_indian_mobile(patient_phone)
        if not m10:
            return {"ok": False, "error": "Invalid 10-digit mobile number."}

        branch = self.get_branch(branch_name) or self.branches[0]
        clnorgcode = branch["hospital_id"]
        hosp_name = branch["short_name"]
        state_id = "102" if hosp_name.lower() == "guntur" else "137"  # 102=AP, 137=Telangana

        g_lower = str(gender or "Male").lower()
        gender_code = "F" if "female" in g_lower else ("M" if "male" in g_lower else "O")
        name_parts = [p for p in str(patient_name or "Patient").strip().split() if p]
        first_name = name_parts[0] if name_parts else "Patient"
        last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else "."
        dob_iso = age_to_dob_iso(patient_age)

        is_video = "video" in str(consult_type or "").lower()
        cons_type_code = "006" if is_video else "001"
        appt_time_24 = "00:00" if is_video else format_12h_to_24h(slot_label)

        try:
            async with httpx.AsyncClient(
                base_url=BASE_URL,
                headers={"User-Agent": "Mozilla/5.0 (compatible; PranaamA2UIConcierge/2.0)", "Accept": "application/json"},
                timeout=15.0,
                verify=False,
                follow_redirects=True,
            ) as client:
                token = str(access_token or "").strip()
                patient_mr = str(mr_no or "").strip()
                uid = str(user_id or "").strip()

                # 1. If brand-new mobile number (signup mode) or new family member, register patient in HMS first
                if hms_mode == "signup" and not patient_mr:
                    sresp = await client.post(
                        "/apis/web/signup",
                        json={
                            "FirstName": first_name,
                            "LastName": last_name,
                            "Dob": dob_iso,
                            "Gender": gender_code,
                            "Mobile": m10,
                            "Relation": "000",
                            "stateId": state_id,
                            "CountryMobileCode": "+91",
                            "country": "India",
                        },
                    )
                    sbody = sresp.json() if sresp.status_code == 200 else {}
                    if sbody.get("status") != 0 and not sbody.get("success"):
                        return {
                            "ok": False,
                            "error": sbody.get("message") or "Could not register new patient profile in Pranaam HMS.",
                        }
                    token = str(sbody.get("accessToken") or token)
                    uobj = sbody.get("user") if isinstance(sbody.get("user"), dict) else {}
                    patient_mr = str(sbody.get("mrno") or uobj.get("patientId") or "")
                    uid = str(uobj.get("patientId") or uobj.get("userId") or patient_mr)
                    if not patient_mr and token:
                        try:
                            pres = await client.get(
                                f"/apis/web/patientbymobilename?mobile=91{m10}",
                                headers={"Authorization": f"Bearer {token}"},
                            )
                            pdata = pres.json() if pres.status_code == 200 else {}
                            rows = pdata.get("result") if isinstance(pdata.get("result"), list) else []
                            if rows:
                                patient_mr = str(rows[-1].get("patientmr_no") or "")
                                uid = uid or patient_mr
                        except Exception:
                            pass

                elif (not patient_mr or patient_mr == "NEW") and token:
                    rresp = await client.post(
                        "/apis/web/registerpatient",
                        json={
                            "FirstName": first_name,
                            "LastName": last_name,
                            "Dob": dob_iso,
                            "Gender": gender_code,
                            "Mobile": m10,
                            "Relation": "000",
                            "stateId": state_id,
                            "CountryMobileCode": "+91",
                            "country": "India",
                        },
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    rbody = rresp.json() if rresp.status_code == 200 else {}
                    if rbody.get("status") == 0 or rbody.get("success"):
                        patient_mr = str(rbody.get("mrno") or rbody.get("patientId") or "")
                        if not patient_mr:
                            pres = await client.get(
                                f"/apis/web/patientbymobilename?mobile=91{m10}",
                                headers={"Authorization": f"Bearer {token}"},
                            )
                            pdata = pres.json() if pres.status_code == 200 else {}
                            rows = pdata.get("result") if isinstance(pdata.get("result"), list) else []
                            if rows:
                                patient_mr = str(rows[-1].get("patientmr_no") or "")

                if not patient_mr or not token:
                    return {
                        "ok": False,
                        "error": "Please verify your mobile number via OTP first so Pranaam HMS can confirm and send your SMS.",
                    }

                auth_headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

                # 2. Fetch live consultation price & visitType from HMS
                price_info = await self.hms_get_consultation_price(
                    doctor_id=doctor_id,
                    mr_no=patient_mr,
                    branch_name=hosp_name,
                    access_token=token,
                )
                amount = price_info.get("consultation_charge") or 0
                visit_type = price_info.get("visit_type") or "1"
                visit_type_name = price_info.get("visit_type_name") or "Consultation"

                # 3. Create order ID (same sequence as pranaamhospitals.com Pay-at-Hospital flow)
                order_id = ""
                try:
                    oresp = await client.post(
                        "/apis/web/createorder",
                        json={"amount": amount, "patientId": patient_mr, "doctorId": doctor_id},
                        headers=auth_headers,
                    )
                    obody = oresp.json() if oresp.status_code == 200 else {}
                    if obody.get("status") == 0 and obody.get("orderId"):
                        order_id = str(obody["orderId"])
                except Exception as oexc:
                    logger.warning("HMS createorder optional step failed: %s", oexc)

                # 4. Create the REAL appointment in Pranaam HMS (Pay at Hospital -> paymentStatus: Pending)
                appt_payload = {
                    "doctorCode": doctor_id,
                    "doctorName": doctor_name,
                    "patientId": patient_mr,
                    "patientName": patient_name,
                    "amount": amount,
                    "appointmentDate": appt_date,
                    "appointmentTime": appt_time_24,
                    "visit_type": visit_type,
                    "consType": cons_type_code,
                    "clnorgcode": clnorgcode,
                    "hospitalName": hosp_name,
                    "userId": uid or patient_mr,
                    "mobile": m10,
                    "razorpayPaymentId": "",
                    "razorpayOrderId": "",
                    "razorpaySignature": "",
                    "orderId": order_id,
                    "paymentStatus": "Pending",
                }
                cresp = await client.post("/apis/web/createappointment", json=appt_payload, headers=auth_headers)
                cbody = cresp.json() if cresp.status_code == 200 else {}
                logger.info("HMS createappointment response (%s): %s", cresp.status_code, cbody)

                if cbody.get("success") or cbody.get("status") == 0 or cbody.get("appointmentNo"):
                    appt_no = str(cbody.get("appointmentNo") or cbody.get("billNo") or order_id or "").strip()
                    return {
                        "ok": True,
                        "appointment_no": appt_no or f"HMS-{m10[-4:]}",
                        "bill_no": str(cbody.get("billNo") or ""),
                        "mr_no": patient_mr,
                        "amount": amount,
                        "visit_type_name": visit_type_name,
                        "access_token": token,
                        "message": str(cbody.get("message") or "Live HMS appointment booked and official SMS sent."),
                    }

                return {
                    "ok": False,
                    "error": str(cbody.get("message") or f"Pranaam HMS declined booking (HTTP {cresp.status_code})."),
                }
        except Exception as exc:
            logger.warning("HMS createappointment failed: %s", exc)
            return {"ok": False, "error": f"Failed to reach Pranaam HMS booking API ({exc})."}

    async def hms_cancel_offline_appointment(
        self,
        appointment_no: str,
        mr_no: str,
        access_token: str,
        remarks: str = "Cancelled by patient via Pranaam AI Concierge",
    ) -> dict[str, Any]:
        """Cancel a live Pay-at-Hospital HMS appointment via /apis/web/cancelofflineappointment."""
        if not appointment_no or not mr_no or not access_token:
            return {"ok": False, "error": "Missing appointment reference or verification token."}
        try:
            async with httpx.AsyncClient(
                base_url=BASE_URL,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {access_token}",
                },
                timeout=12.0,
                verify=False,
            ) as client:
                resp = await client.post(
                    "/apis/web/cancelofflineappointment",
                    json={
                        "appointmentNo": appointment_no,
                        "cancelledBy": mr_no,
                        "Remarks": remarks,
                    },
                )
                body = resp.json() if resp.status_code == 200 else {}
                if body.get("success") or body.get("status") == 0:
                    return {"ok": True, "message": body.get("message") or "Appointment cancelled in Pranaam HMS."}
                return {"ok": False, "error": body.get("message") or f"Could not cancel appointment (HTTP {resp.status_code})."}
        except Exception as exc:
            return {"ok": False, "error": f"Unable to cancel appointment right now ({exc})."}

    # ---------- Lookup & Exact Branch-Wise Search Helpers ----------

    def get_doctor(self, identifier: str) -> dict[str, Any] | None:
        key = identifier.strip().lower()
        for doc in self.doctors:
            if str(doc["id"]).lower() == key or doc["name"].lower() == key:
                return doc
        for doc in self.doctors:
            if key in doc["name"].lower():
                return doc
        return None

    def get_branch(self, query: str) -> dict[str, Any] | None:
        q = query.strip().lower()
        for b in self.branches:
            if (
                q == b["id"].lower()
                or q == b["short_name"].lower()
                or q == b["hospital_id"].lower()
                or q in b["name"].lower()
            ):
                return b
        return None

    def get_package(self, identifier: str) -> dict[str, Any] | None:
        key = identifier.strip().lower()
        for plist in [self.packages, *self.branch_packages.values()]:
            for p in plist:
                if p["id"].lower() == key or key in p["title"].lower():
                    return p
        return None

    def match_doctor_in_text(self, text: str) -> dict[str, Any] | None:
        """Match returning-patient queries like 'book manish sir', 'praggya mam', 'kola praveen'."""
        lower = text.lower().strip()
        cleaned = re.sub(r"[^a-z\s]", " ", lower)
        filler = {
            "book", "booking", "appointment", "appointments", "with", "for", "dr", "doctor",
            "sir", "madam", "mam", "maam", "garu", "ji", "please", "pls", "want", "need",
            "to", "a", "an", "the", "my", "i", "me", "slot", "slots", "today", "tomorrow",
            "check", "availability", "available", "consult", "consultation", "video", "online",
            "visit", "hospital", "at", "in", "branch", "madinaguda", "nallagandla", "zaheerabad",
            "guntur", "hyderabad", "pranaam", "show", "find", "see", "meet", "profile", "timings",
            "schedule", "now", "can", "you", "help",
        }
        non_name_words = {
            "children", "child", "kids", "baby", "pediatric", "paediatric", "pediatrician",
            "heart", "cardio", "cardiology", "cardiologist", "maternity", "women", "gynec",
            "gynaecology", "pregnancy", "fertility", "ivf", "ortho", "orthopedics", "orthopaedics",
            "bone", "knee", "neuro", "neurology", "brain", "skin", "dermatology", "ent", "dental",
            "eye", "gastro", "stomach", "kidney", "urology", "nephrology", "general", "medicine",
            "physician", "fever", "cold", "cough", "diabetes", "sugar", "thyroid", "surgery",
            "surgeon", "package", "packages", "checkup", "health", "emergency", "ambulance",
            "location", "locations", "branches", "address", "phone", "whatsapp", "cashless",
            "nehs", "cghs", "categories", "category", "departments", "services", "specialties",
        }
        tokens = [t for t in cleaned.split() if len(t) >= 3 and t not in filler and t not in non_name_words]
        if not tokens:
            return None

        best_doc: dict[str, Any] | None = None
        best_score = 0
        for doc in self.doctors:
            doc_clean = re.sub(r"[^a-z\s]", " ", doc["name"].lower())
            doc_tokens = [t for t in doc_clean.split() if len(t) >= 3 and t != "dr"]
            if not doc_tokens:
                continue
            matched = 0.0
            exact_first = False
            for tok in tokens:
                if tok in doc_tokens:
                    matched += 1.0
                    if tok == doc_tokens[0]:
                        exact_first = True
                elif any(dt.startswith(tok) and len(tok) >= 4 for dt in doc_tokens):
                    matched += 0.8
            if matched > 0 and matched >= min(len(tokens), len(doc_tokens)):
                desig = doc.get("designation", "").lower()
                rank_bonus = 10 if any(r in desig for r in ("founder", "chief", "director", "sr.")) else 0
                score = int(matched * 30) + (15 if exact_first else 0) + rank_bonus
                if score > best_score:
                    best_score = score
                    best_doc = doc
        return best_doc

    def get_branch_categories(self, branch_name: str) -> list[dict[str, Any]]:
        """Return ONLY the REAL live specialties actually staffed at this branch from HMS!"""
        b_docs = self.branch_doctors.get(branch_name, [])
        spec_counts: dict[str, int] = {}
        for d in b_docs:
            spec = d.get("specialty") or "General Medicine"
            spec_counts[spec] = spec_counts.get(spec, 0) + 1

        friendly_labels = {
            "Paediatrics": "Children's Hospital",
            "Obstetrics & Gynaecology": "Women & Maternity",
            "Cardiology": "Heart & Cardiology",
            "General Medicine": "General Medicine",
            "Orthopaedics": "Bone & Orthopedics",
            "Neurology": "Brain & Neurology",
            "General Surgery": "General Surgery",
            "ENT": "ENT (Ear, Nose, Throat)",
            "Dermatology": "Skin & Dermatology",
            "Fertility & IVF": "Fertility & IVF",
            "Gastroenterology": "Gastroenterology",
            "Urology": "Urology",
            "Nephrology": "Nephrology",
            "Pulmonology": "Pulmonology",
            "Dental": "Dental Care",
            "Endocrinology": "Diabetes & Thyroid",
            "Ophthalmology": "Eye Care",
            "Physiotherapy": "Physiotherapy",
            "Paediatric Surgery": "Paediatric Surgery",
        }

        # Sort by doctor count descending (most staffed departments first), up to 8 + Health Checkups
        sorted_specs = sorted(spec_counts.items(), key=lambda pair: (-pair[1], pair[0]))
        result: list[dict[str, Any]] = []
        for spec, cnt in sorted_specs[:8]:
            result.append(
                {
                    "id": spec,
                    "label": friendly_labels.get(spec, spec),
                    "count": cnt,
                    "badge": f"{cnt} {'Doctor' if cnt == 1 else 'Doctors'} Available",
                }
            )

        # Include branch health checkup packages if available at this branch
        b_pkgs = self.branch_packages.get(branch_name) or []
        if b_pkgs:
            result.append(
                {
                    "id": "Packages",
                    "label": "Health Checkups",
                    "count": len(b_pkgs),
                    "badge": f"{len(b_pkgs)} Live Plans",
                }
            )
        return result

    def search_doctors(
        self,
        query: str = "",
        specialty: str = "",
        branch: str = "",
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Search EXACT live HMS doctors (strictly scoped to `branch` when a branch is chosen!)."""
        q = query.strip().lower()
        spec_q = specialty.strip().lower()
        branch_obj = self.get_branch(branch) if branch else None

        # STRICT branch-wise source directly from `/apis/web/doctorprofiles?clnorgcode={hid}`!
        pool = (
            self.branch_doctors.get(branch_obj["short_name"], [])
            if branch_obj
            else self.doctors
        )

        inferred_specs: list[str] = []
        if q and not spec_q:
            for kw, specs in SYMPTOM_TO_SPECIALTY.items():
                if kw in q:
                    inferred_specs.extend(s.lower() for s in specs)

        spec_variants: set[str] = set()
        if spec_q:
            spec_variants.add(spec_q)
            if "pediatr" in spec_q or "paediatr" in spec_q or "child" in spec_q:
                spec_variants.update({"paediatrics", "pediatrics", "paediatric", "pediatric", "neonatology"})
            elif "gynaec" in spec_q or "gynec" in spec_q or "matern" in spec_q or "obstet" in spec_q:
                spec_variants.update({"obstetrics & gynaecology", "gynaecology", "gynecology", "obstetrics"})
            elif "orthop" in spec_q:
                spec_variants.update({"orthopaedics", "orthopedics", "orthopaedic", "orthopedic"})
            elif "cardio" in spec_q:
                spec_variants.update({"cardiology", "cardiologist"})
            elif "dental" in spec_q or "dentist" in spec_q:
                spec_variants.update({"dental", "dentistry"})
            elif "fertil" in spec_q or "ivf" in spec_q:
                spec_variants.update({"fertility", "fertility & ivf", "obstetrics & gynaecology"})
            elif "ent" == spec_q or "ear" in spec_q:
                spec_variants.update({"ent"})

        stop_words = {
            "book", "appointment", "doctor", "doctors", "find", "need", "want", "please",
            "show", "list", "pranaam", "hospital", "hospitals", "branch", "visit", "online",
            "video", "consultation", "near", "best", "for", "with", "the", "and", "from",
            "care", "clinic", "centre", "center", "department", "specialist", "specialists",
            "madinaguda", "nallagandla", "zaheerabad", "guntur", "hyderabad",
        }
        tokens = [t for t in re.split(r"[^a-z0-9]+", q) if len(t) >= 3 and t not in stop_words]

        scored: list[tuple[int, dict[str, Any]]] = []
        for doc in pool:
            haystack_name = doc["name"].lower()
            desig = doc.get("designation", "").lower()
            spec_str = " ".join(doc.get("specialties", [])).lower()
            haystack_spec = f"{spec_str} {desig}"

            score = 0
            if spec_variants:
                if any(v in haystack_spec for v in spec_variants):
                    score += 50
                    if any(rank in desig for rank in ("founder", "chief", "sr.", "senior", "director")):
                        score += 18
                else:
                    continue

            if inferred_specs:
                for ispec in inferred_specs:
                    if ispec in haystack_spec:
                        score += 30

            if q:
                if q in haystack_name:
                    score += 60
                for tok in tokens:
                    if tok in haystack_name:
                        score += 24
                    elif tok in haystack_spec:
                        score += 14
            elif not spec_variants:
                score += 10
                if any(rank in desig for rank in ("founder", "chief", "sr.", "senior", "director")):
                    score += 12

            if score > 0:
                scored.append((score, doc))

        scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
        return [d for _, d in scored[:limit]]

    def compact_llm_context(self) -> str:
        branch_lines = [
            f"- {b['short_name']} ({len(self.branch_doctors.get(b['short_name'], []))} doctors): {b['address']} | Tel: {b['phone']}"
            for b in self.branches
        ]
        doc_lines = [
            f"- id={d['id']} | {d['name']} | {d['specialty']} | Branches: {', '.join(d['locations'])}"
            for d in self.doctors[:65]
        ]
        return (
            f"LIVE PRANAAM HOSPITALS HMS DATA (synced at {self.synced_at}):\n"
            f"BRANCHES:\n" + "\n".join(branch_lines) + "\n\n"
            f"DOCTORS ({len(self.doctors)}):\n" + "\n".join(doc_lines)
        )


kb = PranaamKnowledgeBase()
