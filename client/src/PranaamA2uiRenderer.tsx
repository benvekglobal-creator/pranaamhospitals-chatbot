/**
 * Bespoke, luxury healthcare React renderer for the A2UI v1.0 wire protocol.
 *
 * Consumes spec-compliant A2UI v1.0 wire messages (`createSurface`, `updateComponents`,
 * `updateDataModel`) produced by `a2ui-agent-sdk` + `MacroExpander`, rendering:
 * - 2x2 interactive Hospital Location Photo Cards (with zoom hover & whole-card click)
 * - 2-column Specialty Category Icon Tiles with live doctor availability badges
 * - Doctor Availability Cards with pulsing green status pills & clickable quick-slot chips
 * - 100% in-chat Booking Forms with inline validation & smooth zero-lag controlled inputs
 * - Smart WhatsApp handoff (Desktop -> WhatsApp Web, Mobile -> WhatsApp App)
 */

import {
  Activity,
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Baby,
  Bone,
  Brain,
  Building2,
  Calendar,
  CalendarCheck,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock,
  ExternalLink,
  FileText,
  Heart,
  HeartPulse,
  MapPin,
  Phone,
  ShieldCheck,
  Sparkles,
  Stethoscope,
  User,
  Video,
} from 'lucide-react';
import React, { memo, useCallback, useMemo, useState } from 'react';

function openExternalUrl(rawUrl: string): void {
  window.open(rawUrl, '_blank', 'noopener,noreferrer');
}

export interface A2uiActionPayload {
  name: string;
  surfaceId?: string;
  sourceComponentId?: string;
  context?: Record<string, unknown>;
}

interface A2uiComponentDef {
  id: string;
  component: string;
  [key: string]: unknown;
}

interface A2uiSurfaceState {
  surfaceId: string;
  components: Map<string, A2uiComponentDef>;
  rootId: string;
  initialDataModel: Record<string, unknown>;
}

function getByPath(obj: Record<string, unknown>, path: string): unknown {
  const parts = path.replace(/^\/+/, '').split('/').filter(Boolean);
  let cur: unknown = obj;
  for (const part of parts) {
    if (cur && typeof cur === 'object' && part in (cur as Record<string, unknown>)) {
      cur = (cur as Record<string, unknown>)[part];
    } else {
      return undefined;
    }
  }
  return cur;
}

function setByPath(
  obj: Record<string, unknown>,
  path: string,
  value: unknown,
): Record<string, unknown> {
  const parts = path.replace(/^\/+/, '').split('/').filter(Boolean);
  if (parts.length === 0) return obj;
  const clone = structuredClone(obj);
  let cur: Record<string, unknown> = clone;
  for (let i = 0; i < parts.length - 1; i++) {
    const key = parts[i];
    if (!cur[key] || typeof cur[key] !== 'object') {
      cur[key] = {};
    }
    cur = cur[key] as Record<string, unknown>;
  }
  cur[parts[parts.length - 1]] = value;
  return clone;
}

function resolveDynamicValue(val: unknown, dataModel: Record<string, unknown>): unknown {
  if (val && typeof val === 'object' && !Array.isArray(val)) {
    const rec = val as Record<string, unknown>;
    if (typeof rec['@path'] === 'string') return getByPath(dataModel, rec['@path']);
    if (typeof rec.path === 'string') return getByPath(dataModel, rec.path);
  }
  return val;
}

function getBindingPath(val: unknown): string | null {
  if (val && typeof val === 'object' && !Array.isArray(val)) {
    const rec = val as Record<string, unknown>;
    if (typeof rec['@path'] === 'string') return rec['@path'];
    if (typeof rec.path === 'string') return rec.path;
  }
  return null;
}

function parseSurfaces(messages: unknown[]): A2uiSurfaceState[] {
  const map = new Map<string, A2uiSurfaceState>();
  for (const raw of messages) {
    if (!raw || typeof raw !== 'object') continue;
    const msg = raw as Record<string, unknown>;
    if (msg.createSurface && typeof msg.createSurface === 'object') {
      const cs = msg.createSurface as Record<string, unknown>;
      const surfaceId = String(cs.surfaceId || 'main');
      const comps = new Map<string, A2uiComponentDef>();
      const list = Array.isArray(cs.components) ? (cs.components as A2uiComponentDef[]) : [];
      for (const c of list) {
        if (c && c.id) comps.set(c.id, c);
      }
      const rootId = comps.has('root') ? 'root' : list[list.length - 1]?.id || 'root';
      map.set(surfaceId, {
        surfaceId,
        components: comps,
        rootId,
        initialDataModel:
          cs.dataModel && typeof cs.dataModel === 'object'
            ? (cs.dataModel as Record<string, unknown>)
            : {},
      });
    } else if (msg.updateComponents && typeof msg.updateComponents === 'object') {
      const uc = msg.updateComponents as Record<string, unknown>;
      const surfaceId = String(uc.surfaceId || 'main');
      const existing = map.get(surfaceId) || {
        surfaceId,
        components: new Map<string, A2uiComponentDef>(),
        rootId: 'root',
        initialDataModel: {},
      };
      const list = Array.isArray(uc.components) ? (uc.components as A2uiComponentDef[]) : [];
      for (const c of list) {
        if (c && c.id) existing.components.set(c.id, c);
      }
      if (existing.components.has('root')) existing.rootId = 'root';
      map.set(surfaceId, existing);
    }
  }
  return Array.from(map.values());
}

function renderInlineMarkdown(text: string): React.ReactNode {
  const lines = text.split('\n');
  return lines.map((line, li) => {
    const parts: React.ReactNode[] = [];
    const regex = /\*\*(.+?)\*\*|\*(.+?)\*|`([^`]+)`/g;
    let last = 0;
    let match: RegExpExecArray | null;
    let idx = 0;
    while ((match = regex.exec(line)) !== null) {
      if (match.index > last) parts.push(line.slice(last, match.index));
      if (match[1]) parts.push(<strong key={`b_${li}_${idx++}`}>{match[1]}</strong>);
      else if (match[2]) parts.push(<em key={`i_${li}_${idx++}`}>{match[2]}</em>);
      else if (match[3]) parts.push(<code key={`c_${li}_${idx++}`}>{match[3]}</code>);
      last = regex.lastIndex;
    }
    if (last < line.length) parts.push(line.slice(last));
    return (
      <React.Fragment key={`l_${li}`}>
        {parts}
        {li < lines.length - 1 && <br />}
      </React.Fragment>
    );
  });
}

function getCategoryVisual(label: string): { icon: React.ReactNode; theme: string } {
  const l = label.toLowerCase();
  if (l.includes('child') || l.includes('pediat'))
    return { icon: <Baby size={20} />, theme: 'cat-sky' };
  if (l.includes('women') || l.includes('matern') || l.includes('gynaec'))
    return { icon: <Heart size={20} />, theme: 'cat-pink' };
  if (l.includes('cardio') || l.includes('heart'))
    return { icon: <HeartPulse size={20} />, theme: 'cat-rose' };
  if (l.includes('ortho') || l.includes('bone'))
    return { icon: <Bone size={20} />, theme: 'cat-amber' };
  if (l.includes('neuro') || l.includes('brain'))
    return { icon: <Brain size={20} />, theme: 'cat-violet' };
  if (l.includes('fertil') || l.includes('ivf'))
    return { icon: <Sparkles size={20} />, theme: 'cat-fuchsia' };
  if (l.includes('health') || l.includes('package') || l.includes('checkup'))
    return { icon: <Activity size={20} />, theme: 'cat-emerald' };
  return { icon: <Stethoscope size={20} />, theme: 'cat-teal' };
}

function pickButtonIcon(label: string) {
  const l = label.toLowerCase();
  if (l.startsWith('←')) return <ArrowLeft size={14} />;
  if (l.includes('confirm')) return <CheckCircle2 size={15} />;
  if (l.includes('book')) return <CalendarCheck size={15} />;
  if (l.includes('child') || l.includes('pediat')) return <Baby size={15} />;
  if (l.includes('cardio') || l.includes('heart')) return <HeartPulse size={15} />;
  if (l.includes('women') || l.includes('matern') || l.includes('doctor'))
    return <Stethoscope size={15} />;
  if (l.includes('package') || l.includes('health')) return <Activity size={15} />;
  if (l.includes('branch') || l.includes('location')) return <Building2 size={15} />;
  if (l.includes('↗')) return <ExternalLink size={14} />;
  return null;
}

function pickOptionIcon(label: string, groupLabel: string) {
  const l = label.toLowerCase();
  const g = groupLabel.toLowerCase();
  if (l.includes('video')) return <Video size={14} />;
  if (l.includes('hospital') || l.includes('home')) return <Building2 size={14} />;
  if (g.includes('branch')) return <MapPin size={13} />;
  if (g.includes('time') || g.includes('slot')) return <Clock size={13} />;
  return null;
}

interface LocationCardData {
  id: string;
  imageUrl: string;
  title: string;
  address: string;
  badge: string;
  ctaLabel: string;
  action?: Record<string, unknown>;
  buttonId: string;
}

function extractLocationCard(
  cardNode: A2uiComponentDef,
  comps: Map<string, A2uiComponentDef>,
  dataModel: Record<string, unknown>,
): LocationCardData | null {
  if (cardNode.component !== 'Card' || typeof cardNode.child !== 'string') return null;
  const col = comps.get(cardNode.child);
  if (!col || col.component !== 'Column' || !Array.isArray(col.children)) return null;

  let imageUrl = '';
  let title = '';
  let address = '';
  let badge = '';
  let ctaLabel = '';
  let action: Record<string, unknown> | undefined;
  let buttonId = '';

  for (const cid of col.children as string[]) {
    const child = comps.get(cid);
    if (!child) continue;
    if (child.component === 'Image' && child.variant === 'mediumFeature') {
      imageUrl = String(resolveDynamicValue(child.url, dataModel) || '');
    } else if (child.component === 'Text') {
      const txt = String(resolveDynamicValue(child.text, dataModel) || '');
      if (txt.startsWith('#### ')) title = txt.slice(5);
      else if (txt.startsWith('🟢 ')) badge = txt.slice(2).trim();
      else if (!address) address = txt;
    } else if (child.component === 'Button') {
      const act = child.action as Record<string, unknown> | undefined;
      const ev = act?.event as Record<string, unknown> | undefined;
      if (ev?.name && ['select_branch', 'show_packages', 'show_emergency'].includes(String(ev.name))) {
        action = act;
        buttonId = child.id;
        const btnTextNode = typeof child.child === 'string' ? comps.get(child.child) : undefined;
        ctaLabel = btnTextNode
          ? String(resolveDynamicValue(btnTextNode.text, dataModel) || 'Explore')
          : 'Explore';
      }
    }
  }

  if (imageUrl && title && action) {
    return { id: cardNode.id, imageUrl, title, address, badge, ctaLabel, action, buttonId };
  }
  return null;
}

interface SurfaceViewProps {
  surface: A2uiSurfaceState;
  onAction: (action: A2uiActionPayload) => void;
}

const SurfaceView = memo(function SurfaceView({ surface, onAction }: SurfaceViewProps) {
  const [dataModel, setDataModel] = useState<Record<string, unknown>>(
    () => structuredClone(surface.initialDataModel),
  );
  const [brokenImages, setBrokenImages] = useState<Record<string, boolean>>({});
  const [formError, setFormError] = useState<string>('');
  const [liveSlotOptions, setLiveSlotOptions] = useState<string[] | null>(null);
  const [slotsLoading, setSlotsLoading] = useState(false);

  // Live Pranaam HMS OTP verification state (inline inside booking form)
  const [otpStage, setOtpStage] = useState<'idle' | 'sending' | 'sent' | 'verifying' | 'verified'>('idle');
  const [otpMode, setOtpMode] = useState<'existing' | 'signup'>('existing');
  const [otpCode, setOtpCode] = useState('');
  const [otpMsg, setOtpMsg] = useState('');
  const [otpErr, setOtpErr] = useState('');
  const [hmsPatients, setHmsPatients] = useState<Array<{ mr_no: string; name: string; age?: string; gender?: string }>>([]);
  const [selectedMrNo, setSelectedMrNo] = useState('');
  const [consultFeeLabel, setConsultFeeLabel] = useState('');

  const fetchConsultFee = useCallback(async (doctorId: string, mrNo: string, branch: string, token: string) => {
    if (!doctorId || !mrNo || mrNo === 'NEW') {
      setConsultFeeLabel('');
      return;
    }
    try {
      const qs = new URLSearchParams({ doctor_id: doctorId, mr_no: mrNo, branch: branch || 'Madinaguda' });
      const res = await fetch(`/api/hms/consultation-price?${qs.toString()}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data.ok && Number(data.consultation_charge) > 0) {
        setConsultFeeLabel(`₹${Math.round(Number(data.consultation_charge)).toLocaleString('en-IN')} · Pay at Hospital`);
      } else {
        setConsultFeeLabel('Pay at Hospital');
      }
    } catch {
      setConsultFeeLabel('');
    }
  }, []);

  const handleSendOtp = useCallback(async () => {
    const rawPhone = String(getByPath(dataModel, '/booking/patientPhone') || '');
    const digits = rawPhone.replace(/\D/g, '').replace(/^91(?=\d{10}$)/, '');
    if (!/^[6-9]\d{9}$/.test(digits)) {
      setOtpErr('Enter a valid 10-digit Indian mobile number first.');
      return;
    }
    setOtpErr('');
    setFormError('');
    setOtpStage('sending');
    try {
      const res = await fetch('/api/hms/send-otp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mobile: digits }),
      });
      const data = await res.json();
      if (data.ok) {
        setOtpMode(data.mode === 'signup' ? 'signup' : 'existing');
        setOtpMsg(data.message || `OTP sent via Pranaam SMS to +91 ${digits}.`);
        setOtpCode('');
        setOtpStage('sent');
      } else {
        setOtpErr(data.error || 'Could not send OTP. Please try again.');
        setOtpStage('idle');
      }
    } catch {
      setOtpErr('Network error sending OTP. Please try again.');
      setOtpStage('idle');
    }
  }, [dataModel]);

  const applyHmsPatient = useCallback(
    (
      patient: { mr_no: string; name: string; age?: string; gender?: string } | null,
      token: string,
    ) => {
      if (!patient) {
        setSelectedMrNo('NEW');
        setConsultFeeLabel('');
        setDataModel((prev) => {
          let next = setByPath(prev, '/booking/hmsPatientId', 'NEW');
          next = setByPath(next, '/booking/patientName', '');
          return next;
        });
        return;
      }
      setSelectedMrNo(patient.mr_no);
      setDataModel((prev) => {
        let next = setByPath(prev, '/booking/hmsPatientId', patient.mr_no);
        next = setByPath(next, '/booking/patientName', patient.name);
        if (patient.age) next = setByPath(next, '/booking/patientAge', patient.age);
        if (patient.gender) {
          const g = patient.gender.toUpperCase().startsWith('F')
            ? 'Female'
            : patient.gender.toUpperCase().startsWith('M')
              ? 'Male'
              : 'Child / Other';
          next = setByPath(next, '/booking/gender', [g]);
        }
        const docId = String(getByPath(next, '/booking/doctorId') || '').trim();
        const bRaw = getByPath(next, '/booking/branch');
        const bName = Array.isArray(bRaw) ? String(bRaw[0] || 'Madinaguda') : String(bRaw || 'Madinaguda');
        if (docId) {
          void fetchConsultFee(docId, patient.mr_no, bName, token);
        }
        return next;
      });
    },
    [fetchConsultFee],
  );

  const handleVerifyOtp = useCallback(async () => {
    const rawPhone = String(getByPath(dataModel, '/booking/patientPhone') || '');
    const digits = rawPhone.replace(/\D/g, '').replace(/^91(?=\d{10}$)/, '');
    const cleanOtp = otpCode.replace(/\D/g, '');
    if (cleanOtp.length < 4) {
      setOtpErr('Enter the OTP received on your mobile SMS.');
      return;
    }
    setOtpErr('');
    setFormError('');
    setOtpStage('verifying');
    try {
      const res = await fetch('/api/hms/verify-otp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mobile: digits, otp: cleanOtp, mode: otpMode }),
      });
      const data = await res.json();
      if (!data.ok) {
        setOtpErr(data.error || 'Invalid OTP. Please check and try again.');
        setOtpStage('sent');
        return;
      }
      const token = String(data.access_token || '');
      const userId = String(data.user_id || '');
      const patients: Array<{ mr_no: string; name: string; age?: string; gender?: string }> =
        Array.isArray(data.patients) ? data.patients : [];

      setHmsPatients(patients);
      setOtpStage('verified');
      setOtpMsg(data.message || 'Mobile verified via Pranaam HMS!');

      setDataModel((prev) => {
        let next = setByPath(prev, '/booking/hmsAccessToken', token);
        next = setByPath(next, '/booking/hmsUserId', userId);
        next = setByPath(next, '/booking/hmsMode', data.mode || otpMode);
        next = setByPath(next, '/booking/hmsOtpVerified', 'true');
        return next;
      });

      if (patients.length > 0) {
        applyHmsPatient(patients[0], token);
      } else {
        setSelectedMrNo('');
      }
    } catch {
      setOtpErr('Network error verifying OTP. Please try again.');
      setOtpStage('sent');
    }
  }, [applyHmsPatient, dataModel, otpCode, otpMode]);

  const refreshLiveSlots = useCallback(
    async (doctorId: string, branch: string, targetDate: string) => {
      if (!doctorId) return;
      setSlotsLoading(true);
      try {
        const params = new URLSearchParams({
          doctor_id: doctorId,
          branch: branch || 'Madinaguda',
          date: targetDate,
        });
        const res = await fetch(`/api/live-slots?${params.toString()}`);
        if (!res.ok) return;
        const data = await res.json();
        const openSlots: string[] = Array.isArray(data.open_slots) ? data.open_slots : [];
        setLiveSlotOptions(openSlots);
        setDataModel((prev) => setByPath(prev, '/booking/slot', openSlots.length > 0 ? [openSlots[0]] : []));
      } catch {
        // Keep existing slot options on transient network issue
      } finally {
        setSlotsLoading(false);
      }
    },
    [],
  );

  const updatePath = useCallback(
    (path: string, value: unknown) => {
      setFormError('');
      if (path === '/booking/patientPhone') {
        setOtpStage('idle');
        setOtpCode('');
        setOtpErr('');
        setOtpMsg('');
        setHmsPatients([]);
        setSelectedMrNo('');
        setConsultFeeLabel('');
      }
      setDataModel((prev) => {
        let next = setByPath(prev, path, value);
        if (path === '/booking/patientPhone') {
          next = setByPath(next, '/booking/hmsOtpVerified', '');
          next = setByPath(next, '/booking/hmsAccessToken', '');
          next = setByPath(next, '/booking/hmsPatientId', '');
        }
        if (path === '/booking/date' || path === '/booking/branch') {
          const docId = String(getByPath(next, '/booking/doctorId') || '').trim();
          const bRaw = getByPath(next, '/booking/branch');
          const bName = Array.isArray(bRaw) ? String(bRaw[0] || 'Madinaguda') : String(bRaw || 'Madinaguda');
          const dStr = String(getByPath(next, '/booking/date') || '').trim();
          if (docId && dStr) {
            void refreshLiveSlots(docId, bName, dStr);
          }
        }
        return next;
      });
    },
    [refreshLiveSlots],
  );

  const triggerAction = useCallback(
    (actionObj: Record<string, unknown> | undefined, sourceComponentId: string) => {
      if (!actionObj) return;
      const fnCall = (actionObj.functionCall || actionObj.function_call) as
        | Record<string, unknown>
        | undefined;
      if (fnCall) {
        const callName = String(fnCall.call || '');
        const args = (fnCall.args || {}) as Record<string, unknown>;
        const url = String(args.url || fnCall.url || '');
        if ((callName === 'openUrl' || url) && url) {
          openExternalUrl(url);
          return;
        }
      }
      const ev = actionObj.event as Record<string, unknown> | undefined;
      if (ev && typeof ev.name === 'string') {
        const rawCtx = (ev.context || {}) as Record<string, unknown>;
        const resolvedCtx: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(rawCtx)) {
          resolvedCtx[k] = resolveDynamicValue(v, dataModel);
        }

        if (ev.name === 'confirm_booking') {
          const pname = String(resolvedCtx.patientName || '').trim();
          const phoneRaw = String(resolvedCtx.patientPhone || '').trim();
          const digits = phoneRaw.replace(/\D/g, '').replace(/^91(?=\d{10}$)/, '');
          const docIdVal = String(resolvedCtx.doctorId || '').trim();
          const bKind = String(resolvedCtx.bookingKind || 'appointment');
          const isHmsDoctorAppt = bKind === 'appointment' && docIdVal !== '' && docIdVal !== 'general';
          const otpOk = String(resolvedCtx.hmsOtpVerified || '').toLowerCase() === 'true';

          if (!/^[6-9]\d{9}$/.test(digits)) {
            setFormError('Please enter a valid 10-digit Indian mobile number to receive Pranaam SMS confirmation.');
            return;
          }
          if (isHmsDoctorAppt && !otpOk) {
            setFormError('Please tap "Send OTP" on your mobile number and verify the SMS OTP to confirm your live HMS booking.');
            return;
          }
          if (pname.length < 2) {
            setFormError("Please enter the patient's full name to confirm.");
            return;
          }
          setFormError('');
        }

        onAction({
          name: ev.name,
          surfaceId: surface.surfaceId,
          sourceComponentId,
          context: resolvedCtx,
        });
      }
    },
    [dataModel, onAction, surface.surfaceId],
  );

  const renderNode = (id: string, index = 0): React.ReactNode => {
    const node = surface.components.get(id);
    if (!node) return null;

    switch (node.component) {
      case 'Column': {
        const children = Array.isArray(node.children) ? (node.children as string[]) : [];

        // Detect Step 1: 2x2 Hospital Location Photo Card Grid
        const locationCards = children
          .map((cid) => {
            const child = surface.components.get(cid);
            return child ? extractLocationCard(child, surface.components, dataModel) : null;
          })
          .filter((x): x is LocationCardData => x !== null);

        if (locationCards.length >= 2 && locationCards.length === children.length) {
          return (
            <div key={id} className="ph-location-grid">
              {locationCards.map((loc, idx) => (
                <button
                  key={loc.id}
                  type="button"
                  className="ph-location-card"
                  style={{ animationDelay: `${idx * 60}ms` }}
                  onClick={() => triggerAction(loc.action, loc.buttonId)}
                >
                  <div className="ph-location-img-wrap">
                    {!brokenImages[loc.id] ? (
                      <img
                        src={loc.imageUrl}
                        alt={loc.title}
                        onError={() => setBrokenImages((p) => ({ ...p, [loc.id]: true }))}
                      />
                    ) : (
                      <div className="ph-location-img-fallback">
                        <Building2 size={28} />
                      </div>
                    )}
                    <div className="ph-location-scrim" />
                    <span className="ph-location-live-pill">
                      <span className="ph-pulse-dot" />
                      Open 24/7
                    </span>
                    <div className="ph-location-img-title">
                      <MapPin size={11} />
                      <span>{loc.title}</span>
                    </div>
                  </div>
                  <div className="ph-location-body">
                    <div className="ph-location-footer">
                      <span className="ph-location-meta">{loc.badge.replace('· Open 24/7', '').trim()}</span>
                      <span className="ph-location-cta">
                        <ArrowRight size={11} />
                      </span>
                    </div>
                  </div>
                </button>
              ))}
            </div>
          );
        }

        // Detect multi-Card collections (DoctorDirectory / HealthPackagesCard) -> render 3-column tabular grid
        const cardChildren = children.filter((cid) => surface.components.get(cid)?.component === 'Card');
        const nonCardChildren = children.filter((cid) => surface.components.get(cid)?.component !== 'Card');
        if (cardChildren.length >= 2) {
          return (
            <div key={id} className="ph-column">
              <div className="ph-cards-grid-3">
                {cardChildren.map((cid, i) => renderNode(cid, i))}
              </div>
              {nonCardChildren.map((cid, i) => renderNode(cid, i))}
            </div>
          );
        }

        // Group consecutive TextField / DateTimeInput controls into crisp 2-column form rows to avoid whitespace
        const renderedChildren: React.ReactNode[] = [];
        let i = 0;
        while (i < children.length) {
          const cur = surface.components.get(children[i]);
          const next = i + 1 < children.length ? surface.components.get(children[i + 1]) : undefined;
          const isFormInput = (c?: A2uiComponentDef) =>
            c && (c.component === 'TextField' || c.component === 'DateTimeInput');
          if (isFormInput(cur) && isFormInput(next)) {
            renderedChildren.push(
              <div key={`pair_${children[i]}`} className="ph-form-grid-2">
                {renderNode(children[i], i)}
                {renderNode(children[i + 1], i + 1)}
              </div>,
            );
            i += 2;
          } else {
            renderedChildren.push(renderNode(children[i], i));
            i += 1;
          }
        }

        return (
          <div key={id} className="ph-column">
            {renderedChildren}
          </div>
        );
      }

      case 'Card': {
        const childId = typeof node.child === 'string' ? node.child : '';
        return (
          <div
            key={id}
            className="ph-card"
            style={{ animationDelay: `${Math.min(index, 5) * 55}ms` }}
          >
            {childId ? renderNode(childId) : null}
          </div>
        );
      }

      case 'Row': {
        const children = Array.isArray(node.children) ? (node.children as string[]) : [];

        // Detect Step 2: Visual Specialty Category Tile Grid (`Label | Badge`)
        const categoryItems = children
          .map((cid) => {
            const btn = surface.components.get(cid);
            if (!btn || btn.component !== 'Button') return null;
            const txtNode = typeof btn.child === 'string' ? surface.components.get(btn.child) : undefined;
            const raw = txtNode ? String(resolveDynamicValue(txtNode.text, dataModel) || '') : '';
            if (!raw.includes(' | ')) return null;
            const [label, badge] = raw.split(' | ');
            return { id: btn.id, label: label.trim(), badge: badge.trim(), action: btn.action as Record<string, unknown> };
          })
          .filter((x): x is { id: string; label: string; badge: string; action: Record<string, unknown> } => x !== null);

        if (categoryItems.length >= 2 && categoryItems.length === children.length) {
          return (
            <div key={id} className="ph-category-grid">
              {categoryItems.map((cat, idx) => {
                const visual = getCategoryVisual(cat.label);
                return (
                  <button
                    key={cat.id}
                    type="button"
                    className="ph-category-tile"
                    style={{ animationDelay: `${idx * 45}ms` }}
                    onClick={() => triggerAction(cat.action, cat.id)}
                  >
                    <div className={`ph-cat-icon ${visual.theme}`}>{visual.icon}</div>
                    <div className="ph-cat-text">
                      <div className="ph-cat-title">{cat.label}</div>
                      <div className="ph-cat-sub">{cat.badge}</div>
                    </div>
                    <ChevronRight size={16} className="ph-cat-arrow" />
                  </button>
                );
              })}
            </div>
          );
        }

        // Detect Booking Top Header Row (Doctor on Left + Preferred Date & Slot on Right)
        if (children.length === 2 && String(node.justify || '') === 'spaceBetween') {
          const rightNode = surface.components.get(children[1]);
          const rightChildren = Array.isArray(rightNode?.children)
            ? (rightNode.children as string[])
            : [];
          const hasDateOrSlot = rightChildren.some((rc) => {
            const c = surface.components.get(rc)?.component;
            return c === 'DateTimeInput' || c === 'ChoicePicker';
          });
          if (hasDateOrSlot) {
            return (
              <div key={id} className="ph-booking-header-row">
                <div className="ph-booking-doctor-side">{renderNode(children[0], 0)}</div>
                <div className="ph-booking-schedule-side">{renderNode(children[1], 1)}</div>
              </div>
            );
          }
        }

        // Detect side-by-side ChoicePickers (Consultation Type + Hospital Branch)
        if (
          children.length === 2 &&
          children.every((cid) => surface.components.get(cid)?.component === 'ChoicePicker')
        ) {
          return (
            <div key={id} className="ph-form-grid-2">
              {renderNode(children[0], 0)}
              {renderNode(children[1], 1)}
            </div>
          );
        }

        const align = String(node.align || 'center');
        return (
          <div key={id} className={`ph-row ph-align-${align}`}>
            {children.map((cid, i) => renderNode(cid, i))}
          </div>
        );
      }

      case 'Divider':
        return <hr key={id} className="ph-divider" />;

      case 'Image': {
        const url = String(resolveDynamicValue(node.url, dataModel) || '');
        const desc = String(resolveDynamicValue(node.description, dataModel) || '');
        const variant = String(node.variant || 'mediumFeature');

        if (variant === 'avatar') {
          if (brokenImages[id] || !url) {
            return (
              <div key={id} className="ph-avatar-fallback" aria-label={desc}>
                <Stethoscope size={20} />
              </div>
            );
          }
          return (
            <div key={id} className="ph-avatar-frame" tabIndex={0} aria-label={desc}>
              <img
                className="ph-avatar-thumb"
                src={url}
                alt={desc}
                onError={() => setBrokenImages((p) => ({ ...p, [id]: true }))}
              />
              <div className="ph-avatar-zoom-pop" aria-hidden="true">
                <img src={url} alt={desc} />
                {desc && <div className="ph-avatar-zoom-name">{desc}</div>}
              </div>
            </div>
          );
        }

        return (
          <div key={id} className="ph-branch-thumb">
            {!brokenImages[id] && url ? (
              <img
                src={url}
                alt={desc}
                onError={() => setBrokenImages((p) => ({ ...p, [id]: true }))}
              />
            ) : (
              <div className="ph-branch-thumb-fallback">
                <Building2 size={24} />
              </div>
            )}
          </div>
        );
      }

      case 'Text': {
        const rawText = String(resolveDynamicValue(node.text, dataModel) || '');
        const variant = String(node.variant || 'body');

        if (rawText.startsWith('### ')) {
          const heading = rawText.slice(4);
          const isConfirmed = heading.includes('Confirmed') || heading.startsWith('✓');
          return (
            <h3 key={id} className={`ph-h3 ${isConfirmed ? 'ph-h3-success' : ''}`}>
              {renderInlineMarkdown(heading.replace(/^✓\s*/, ''))}
            </h3>
          );
        }
        if (rawText.startsWith('#### ')) {
          return (
            <h4 key={id} className="ph-h4">
              {renderInlineMarkdown(rawText.slice(5))}
            </h4>
          );
        }
        if (rawText.startsWith('🟢 ')) {
          return (
            <div key={id} className="ph-avail-row">
              <span className="ph-avail-pill">
                <span className="ph-pulse-dot" />
                {rawText.slice(2).trim()}
              </span>
            </div>
          );
        }
        return (
          <p key={id} className={variant === 'caption' ? 'ph-caption' : 'ph-body'}>
            {renderInlineMarkdown(rawText)}
          </p>
        );
      }

      case 'Button': {
        const childId = typeof node.child === 'string' ? node.child : '';
        const childNode = childId ? surface.components.get(childId) : undefined;
        const label =
          childNode && childNode.component === 'Text'
            ? String(resolveDynamicValue(childNode.text, dataModel) || '')
            : '';

        // Quick-tap time slot chip directly on doctor cards (`🕒 10:30 AM`)
        if (label.startsWith('🕒 ')) {
          const timeText = label.slice(2).trim();
          return (
            <button
              key={id}
              type="button"
              className="ph-quick-slot-btn"
              onClick={() => triggerAction(node.action as Record<string, unknown>, id)}
            >
              <Clock size={13} />
              <span>{timeText}</span>
            </button>
          );
        }

        const variant = String(node.variant || 'default');
        const icon = pickButtonIcon(label);
        const cleanLabel = label.replace(/^←\s*/, '').replace(/\s*↗$/, '');

        return (
          <button
            key={id}
            type="button"
            className={`ph-btn ph-btn-${variant}`}
            onClick={() => triggerAction(node.action as Record<string, unknown>, id)}
          >
            {icon}
            <span>{cleanLabel}</span>
          </button>
        );
      }

      case 'ChoicePicker': {
        const label = String(resolveDynamicValue(node.label, dataModel) || '');
        const rawOptions = Array.isArray(node.options)
          ? (node.options as Array<{ label: unknown; value: string }>)
          : [];
        const path = getBindingPath(node.value);
        const isLiveSlotPicker = path === '/booking/slot';
        const options =
          isLiveSlotPicker && liveSlotOptions !== null
            ? liveSlotOptions.map((s) => ({ label: s, value: s }))
            : rawOptions;
        const currentRaw = resolveDynamicValue(node.value, dataModel);
        const selectedValues: string[] = Array.isArray(currentRaw)
          ? currentRaw.map(String)
          : currentRaw
            ? [String(currentRaw)]
            : [];

        return (
          <div key={id} className="ph-field">
            {label && (
              <label className="ph-field-label">
                {label}
                {isLiveSlotPicker && slotsLoading ? ' (Checking live slots…)' : ''}
              </label>
            )}
            <div className="ph-chip-group">
              {isLiveSlotPicker && !slotsLoading && options.length === 0 ? (
                <span className="ph-caption">No open slots on this date — try another date.</span>
              ) : (
                options.map((opt) => {
                  const optLabel = String(resolveDynamicValue(opt.label, dataModel) || opt.value);
                  const active = selectedValues.includes(opt.value);
                  const optIcon = pickOptionIcon(optLabel, label);
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      className={`ph-choice-chip ${active ? 'active' : ''}`}
                      onClick={() => {
                        if (path) updatePath(path, [opt.value]);
                      }}
                    >
                      {active ? <Check size={13} /> : optIcon}
                      <span>{optLabel}</span>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        );
      }

      case 'DateTimeInput': {
        const label = String(resolveDynamicValue(node.label, dataModel) || '');
        const path = getBindingPath(node.value);
        const val = String(resolveDynamicValue(node.value, dataModel) || '');
        const min = node.min ? String(node.min) : undefined;
        const fieldId = `${surface.surfaceId}_${id}`;
        return (
          <div key={id} className="ph-field">
            {label && (
              <label className="ph-field-label" htmlFor={fieldId}>
                {label}
              </label>
            )}
            <div className="ph-input-wrap">
              <Calendar size={16} className="ph-input-icon" />
              <input
                id={fieldId}
                name={fieldId}
                type="date"
                className="ph-input"
                value={val}
                min={min}
                onChange={(e) => {
                  if (path) updatePath(path, e.target.value);
                }}
              />
            </div>
          </div>
        );
      }

      case 'TextField': {
        const label = String(resolveDynamicValue(node.label, dataModel) || '');
        const placeholder = String(resolveDynamicValue(node.placeholder, dataModel) || '');
        const path = getBindingPath(node.value);
        const val = String(resolveDynamicValue(node.value, dataModel) || '');
        const lowerLabel = label.toLowerCase();
        const isPhone = lowerLabel.includes('mobile') || lowerLabel.includes('phone');
        const isNotes = lowerLabel.includes('symptom') || lowerLabel.includes('reason');
        const inputType = isPhone ? 'tel' : 'text';
        const fieldId = `${surface.surfaceId}_${id}`;
        const hasDoctorId = Boolean(String(getByPath(dataModel, '/booking/doctorId') || '').trim());
        const enableLiveOtp = isPhone && path === '/booking/patientPhone' && hasDoctorId;
        const phoneDigits = val.replace(/\D/g, '').replace(/^91(?=\d{10}$)/, '');
        const hmsToken = String(getByPath(dataModel, '/booking/hmsAccessToken') || '');

        return (
          <div key={id} className="ph-field">
            {label && (
              <label className="ph-field-label" htmlFor={fieldId}>
                {label}
              </label>
            )}
            <div className={enableLiveOtp ? 'ph-phone-otp-row' : ''}>
              <div className="ph-input-wrap" style={{ flex: 1 }}>
                {isPhone ? (
                  <Phone size={16} className="ph-input-icon" />
                ) : isNotes ? (
                  <FileText size={16} className="ph-input-icon" />
                ) : (
                  <User size={16} className="ph-input-icon" />
                )}
                <input
                  id={fieldId}
                  name={fieldId}
                  type={inputType}
                  className="ph-input"
                  value={val}
                  placeholder={placeholder}
                  onChange={(e) => {
                    if (path) updatePath(path, e.target.value);
                  }}
                />
              </div>

              {enableLiveOtp && otpStage !== 'verified' && (
                <button
                  type="button"
                  className="ph-otp-send-btn"
                  disabled={otpStage === 'sending' || phoneDigits.length < 10}
                  onClick={() => void handleSendOtp()}
                >
                  {otpStage === 'sending'
                    ? 'Sending…'
                    : otpStage === 'sent' || otpStage === 'verifying'
                      ? 'Resend OTP'
                      : 'Send OTP'}
                </button>
              )}

              {enableLiveOtp && otpStage === 'verified' && (
                <span className="ph-otp-verified-pill">
                  <ShieldCheck size={13} />
                  <span>Verified</span>
                </span>
              )}
            </div>

            {enableLiveOtp && (otpStage === 'sent' || otpStage === 'verifying') && (
              <div className="ph-otp-strip">
                <div className="ph-otp-strip-row">
                  <input
                    type="text"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    className="ph-otp-input"
                    placeholder="Enter SMS OTP"
                    value={otpCode}
                    onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        void handleVerifyOtp();
                      }
                    }}
                  />
                  <button
                    type="button"
                    className="ph-otp-verify-btn"
                    disabled={otpStage === 'verifying' || otpCode.length < 4}
                    onClick={() => void handleVerifyOtp()}
                  >
                    {otpStage === 'verifying' ? 'Verifying…' : 'Verify OTP'}
                  </button>
                </div>
                {otpMsg && <span className="ph-otp-hint">{otpMsg}</span>}
              </div>
            )}

            {enableLiveOtp && otpStage === 'verified' && (
              <div className="ph-otp-verified-box">
                <div className="ph-otp-verified-top">
                  <span className="ph-otp-ok-text">
                    <CheckCircle2 size={12} />
                    Live Pranaam HMS SMS Active
                  </span>
                  {consultFeeLabel && <span className="ph-fee-pill">{consultFeeLabel}</span>}
                </div>
                {hmsPatients.length > 0 && (
                  <div className="ph-hms-patient-chips">
                    {hmsPatients.map((p) => (
                      <button
                        key={p.mr_no}
                        type="button"
                        className={`ph-choice-chip ${selectedMrNo === p.mr_no ? 'active' : ''}`}
                        onClick={() => applyHmsPatient(p, hmsToken)}
                      >
                        {selectedMrNo === p.mr_no && <Check size={11} />}
                        <span>{p.name}</span>
                      </button>
                    ))}
                    <button
                      type="button"
                      className={`ph-choice-chip ${selectedMrNo === 'NEW' ? 'active' : ''}`}
                      onClick={() => applyHmsPatient(null, hmsToken)}
                    >
                      <span>+ New Patient</span>
                    </button>
                  </div>
                )}
              </div>
            )}

            {enableLiveOtp && otpErr && (
              <span className="ph-otp-error-text">{otpErr}</span>
            )}
          </div>
        );
      }

      default:
        return null;
    }
  };

  return (
    <div className="ph-surface">
      {renderNode(surface.rootId)}
      {formError && (
        <div className="ph-form-error" role="alert">
          <AlertCircle size={15} />
          <span>{formError}</span>
        </div>
      )}
    </div>
  );
});

export interface A2uiSurfaceRendererProps {
  messages: unknown[];
  onAction: (action: A2uiActionPayload) => void;
}

export const PranaamA2uiRenderer = memo(function PranaamA2uiRenderer({
  messages,
  onAction,
}: A2uiSurfaceRendererProps) {
  const surfaces = useMemo(() => parseSurfaces(messages), [messages]);
  if (surfaces.length === 0) return null;

  return (
    <div className="ph-surface-stack">
      {surfaces.map((s) => (
        <SurfaceView key={s.surfaceId} surface={s} onAction={onAction} />
      ))}
    </div>
  );
});
