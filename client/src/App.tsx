import {
  Activity,
  Baby,
  ExternalLink,
  MapPin,
  PhoneCall,
  RotateCcw,
  Send,
  Stethoscope,
} from 'lucide-react';
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import {
  type A2uiActionPayload,
  PranaamA2uiRenderer,
} from './PranaamA2uiRenderer';

interface ActiveView {
  id: string;
  userPrompt?: string;
  replyText: string;
  a2uiMessages: unknown[];
  syncedTime?: string;
  doctorsCount?: number;
}

const PATIENT_QUICK_CHIPS = [
  { label: 'Hospital Locations', prompt: 'Show hospital locations', icon: MapPin },
  { label: 'Book Manish Sir', prompt: 'Book Manish Sir', icon: Stethoscope },
  { label: "Children's Hospital", prompt: 'Children Hospital', icon: Baby },
  { label: 'Health Packages', prompt: 'Show health checkup packages', icon: Activity },
];

const PRANAAM_LOGO = 'https://pranaamhospitals.com/wp-content/themes/Pranaam/images/pranaam-logo.png';

function formatSimpleMarkdown(text: string) {
  const html = text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.+?)\*/g, '<em>$1</em>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\n/g, '<br/>');
  return { __html: html };
}

function formatSyncTime(iso?: string): string {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

export default function App() {
  // Stateless single-screen experience: no scrollback history is maintained
  const [view, setView] = useState<ActiveView | null>(null);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);

  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const resetScrollTop = useCallback(() => {
    requestAnimationFrame(() => {
      if (scrollRef.current) {
        scrollRef.current.scrollTo({ top: 0, behavior: 'smooth' });
      }
    });
  }, []);

  const sendRequest = useCallback(
    async (payload: { message?: string; action?: A2uiActionPayload }, userDisplay?: string) => {
      setPendingPrompt(userDisplay || null);
      setLoading(true);
      try {
        const res = await fetch('/api/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        setView({
          id: `v_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          userPrompt: userDisplay,
          replyText: data.reply_text || '',
          a2uiMessages: data.a2ui_messages || [],
          syncedTime: formatSyncTime(data.sync_stats?.synced_at),
          doctorsCount: data.sync_stats?.doctors_count,
        });
        resetScrollTop();
      } catch {
        setView({
          id: `err_${Date.now()}`,
          userPrompt: userDisplay,
          replyText:
            'Sorry, I had trouble fetching live hospital details right now. Please try again or call **+91 99660 60000**.',
          a2uiMessages: [],
        });
      } finally {
        setPendingPrompt(null);
        setLoading(false);
        requestAnimationFrame(() => inputRef.current?.focus());
      }
    },
    [resetScrollTop],
  );

  // Fresh start on every page load
  useEffect(() => {
    void sendRequest({ message: 'welcome' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const text = input.trim();
    if (!text || loading) return;
    setInput('');
    void sendRequest({ message: text }, text);
  };

  const handleA2uiAction = useCallback(
    (action: A2uiActionPayload) => {
      const ctx = (action.context || {}) as Record<string, unknown>;
      let label: string | undefined;
      if (action.name === 'select_branch') {
        label = `${ctx.branch} Branch`;
      } else if (action.name === 'select_category') {
        label = `${ctx.label || ctx.specialty} · ${ctx.branch}`;
      } else if (action.name === 'show_locations' || action.name === 'show_branches') {
        label = undefined;
      } else if (action.name === 'start_booking') {
        if (ctx.doctorName && ctx.slot) {
          label = `Book ${ctx.slot} · ${ctx.doctorName}`;
        } else if (ctx.doctorName) {
          label = `Book · ${ctx.doctorName}`;
        } else {
          label = `Book Appointment · ${ctx.branch || 'Madinaguda'}`;
        }
      } else if (action.name === 'confirm_booking') {
        label = `Confirmed for ${ctx.patientName || 'Patient'}`;
      } else if (action.name === 'cancel_hms_booking') {
        label = `Cancel · ${ctx.appointmentNo || 'Appointment'}`;
      } else if (action.name === 'filter_specialty') {
        label =
          ctx.specialty === 'Pediatrics'
            ? "Children's Hospital"
            : `${ctx.specialty}`;
      } else if (action.name === 'filter_branch') {
        label = `Doctors · ${ctx.branch}`;
      } else if (action.name === 'start_package_booking') {
        label = `Book ${ctx.packageTitle || 'Health Checkup'}`;
      } else if (action.name === 'show_packages') {
        label = 'Health Checkup Packages';
      } else if (action.name === 'show_emergency') {
        label = '24/7 Emergency & Cashless';
      }
      void sendRequest({ action }, label);
    },
    [sendRequest],
  );

  return (
    <div className="page-backdrop">
      <div className="chat-frame">
        {/* Clean Patient Header */}
        <header className="topbar">
          <div className="brand-group">
            <div className="brand-logo-box">
              <img className="brand-logo" src={PRANAAM_LOGO} alt="Pranaam Hospitals" />
            </div>
            <div>
              <h1 className="brand-title">Pranaam Hospitals</h1>
              <p className="brand-status">
                <span className="online-dot" />
                Live Care Concierge · Fresh Instant Booking
              </p>
            </div>
          </div>

          <div className="topbar-actions">
            <button
              type="button"
              className="fresh-hdr-btn"
              disabled={loading}
              onClick={() => void sendRequest({ message: 'welcome' })}
              title="Start Fresh"
            >
              <RotateCcw size={12} />
              <span>Home</span>
            </button>

            <a className="emergency-pill" href="tel:+919848598285" title="24/7 Emergency Helpline">
              <PhoneCall size={13} />
              <span>Emergency: 98485 98285</span>
            </a>
          </div>
        </header>

        {/* Single Active Interactive Stage (No Scrollback History!) */}
        <div className="messages-scroll" ref={scrollRef}>
          {loading ? (
            <div className="chat-row assistant">
              <div className="assistant-avatar">
                <img src={PRANAAM_LOGO} alt="Pranaam" />
              </div>
              <div className="bubble-col">
                <div className="typing-bubble">
                  <span className="dot-pulse">
                    <span />
                    <span />
                    <span />
                  </span>
                  <span>
                    {pendingPrompt
                      ? `Fetching latest live details for "${pendingPrompt}" from pranaamhospitals.com…`
                      : 'Fetching latest live details from pranaamhospitals.com…'}
                  </span>
                </div>
              </div>
            </div>
          ) : (
            view && (
              <div key={view.id} className="chat-row assistant">
                <div className="assistant-avatar">
                  <img src={PRANAAM_LOGO} alt="Pranaam" />
                </div>
                <div className="bubble-col">
                  <div className="active-header-bar">
                    {view.replyText && (
                      <div
                        className="text-bubble"
                        style={{ flex: 1 }}
                        dangerouslySetInnerHTML={formatSimpleMarkdown(view.replyText)}
                      />
                    )}
                    {view.userPrompt && (
                      <span className="active-step-pill">{view.userPrompt}</span>
                    )}
                  </div>
                  {view.a2uiMessages.length > 0 && (
                    <PranaamA2uiRenderer
                      messages={view.a2uiMessages}
                      onAction={handleA2uiAction}
                    />
                  )}
                </div>
              </div>
            )
          )}
        </div>

        {/* Compact Composer */}
        <div className="composer-area">
          <div className="composer-inner">
            <div className="quick-chips">
              {PATIENT_QUICK_CHIPS.map((q) => {
                const IconComp = q.icon;
                return (
                  <button
                    key={q.label}
                    type="button"
                    className="chip-btn"
                    disabled={loading}
                    onClick={() => void sendRequest({ message: q.prompt }, q.prompt)}
                  >
                    <IconComp size={12} />
                    {q.label}
                  </button>
                );
              })}
            </div>

            <form className="input-form" onSubmit={handleSubmit}>
              <input
                ref={inputRef}
                id="pranaam-chat-input"
                name="message"
                aria-label="Ask Pranaam Hospitals Care Assistant"
                type="text"
                className="chat-input"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder='Type a doctor (e.g. "Book Manish Sir") or tap a hospital card above…'
                autoComplete="off"
              />
              <button className="send-btn" type="submit" disabled={loading || !input.trim()}>
                <Send size={14} />
                Send
              </button>
            </form>

            <div className="helper-footer">
              <span>
                Master Sync: Daily 5 AM IST · Live Slots via Pranaam API · Appointments Desk:{' '}
                <a href="tel:+919966060000" className="main-site-link">
                  +91 99660 60000
                </a>
              </span>
              <a
                href="https://pranaamhospitals.com/"
                target="_blank"
                rel="noreferrer"
                className="main-site-link"
              >
                More info on pranaamhospitals.com <ExternalLink size={11} />
              </a>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
