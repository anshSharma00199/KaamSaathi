import React, { useEffect, useState } from 'react';
import {
  Activity,
  Bell,
  CalendarDays,
  Check,
  ClipboardList,
  FileText,
  Home,
  Mic,
  Plus,
  RefreshCw,
  Volume2,
  Wifi,
  WifiOff,
} from 'lucide-react';
import { api } from './services/api';

type EventItem = {
  event_id: string;
  event_type: string;
  date: string;
  details: string;
  transcript: string;
  confirmed_at: string;
  priority?: string;
  escalation_info?: string | null;
  participants?: string[];
  tasks: string[];
};

type Task = {
  id: string;
  title: string;
  beneficiary?: string | null;
  description?: string;
  due_date: string | null;
  original_due_date?: string | null;
  rescheduled_count?: number;
  missed_reason?: string | null;
  priority?: string;
  priority_reason?: string;
  status?: string;
  completed: boolean;
  event_id: string;
  event_type?: string;
};

type DraftTask = {
  title: string;
  beneficiary: string;
  description: string;
  due_date: string;
  priority: string;
  priority_reason: string;
  status: string;
};

type SyncQueueItem = {
  client_request_id: string;
  transcript: string;
  status: 'Saved locally' | 'Sync pending' | 'Successfully synced';
  created_at: string;
};

const nav = [
  ['Dashboard', Home],
  ['Capture', Mic],
  ['Events', CalendarDays],
  ['Tasks', ClipboardList],
  ['Reports', FileText],
] as const;

const MISSED_REASONS = [
  'Beneficiary unavailable',
  'Worker unavailable',
  'Transportation problem',
  'Service unavailable',
  'Beneficiary declined',
  'Emergency elsewhere',
  'Other reason',
];

function nextDateOffset(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

function nextWeekdayIso(targetDay: number): string {
  const d = new Date();
  const diff = (targetDay - d.getDay() + 7) % 7 || 7;
  d.setDate(d.getDate() + diff);
  return d.toISOString().slice(0, 10);
}

function speakText(text: string) {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) return;
  try {
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'hi-IN';
    u.rate = 0.95;
    window.speechSynthesis.speak(u);
  } catch {
    // Graceful fallback when speech synthesis is unavailable
  }
}

export default function App() {
  const [page, setPage] = useState('Dashboard');
  const [dash, setDash] = useState<any>({});
  const [briefing, setBriefing] = useState<any>(null);
  const [dueReminders, setDueReminders] = useState<any[]>([]);
  const [events, setEvents] = useState<EventItem[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [transcript, setTranscript] = useState('');
  const [draftId, setDraftId] = useState('');
  const [extracted, setExtracted] = useState<any>();
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [error, setError] = useState('');
  const [infoMsg, setInfoMsg] = useState('');
  const [online, setOnline] = useState(navigator.onLine);
  const [syncQueue, setSyncQueue] = useState<SyncQueueItem[]>([]);
  const [refreshTick, setRefreshTick] = useState(0);
  const [assistantInput, setAssistantInput] = useState('');
  const [assistantReply, setAssistantReply] = useState('');
  const [assistantCtx, setAssistantCtx] = useState<any>(null);
  const [missedPickerReminderId, setMissedPickerReminderId] = useState<string | null>(null);
  const [notifPerm, setNotifPerm] = useState<string>(
    typeof Notification !== 'undefined' ? Notification.permission : 'unsupported'
  );

  const persistQueue = (items: SyncQueueItem[]) => {
    setSyncQueue(items);
    localStorage.setItem('kaamsaathi-sync-queue', JSON.stringify(items));
  };

  const refresh = async () => {
    try {
      const [d, e, t, b, rem] = await Promise.all([
        api.dashboard(),
        api.events(),
        api.tasks(),
        api.briefing().catch(() => null),
        api.reminders('due').catch(() => ({ reminders: [] })),
      ]);
      setDash(d);
      setEvents(e);
      setTasks(t);
      if (b) setBriefing(b);
      setDueReminders(rem?.reminders || []);
      setRefreshTick((n) => n + 1);
      setError('');
    } catch {
      setError('Server se connection nahi ho pa raha. Aapka kaam locally save ho sakta hai.');
    }
  };

  const syncOfflineQueue = async (itemsToSync?: SyncQueueItem[]) => {
    const current = itemsToSync || syncQueue;
    const pending = current.filter((i) => i.status !== 'Successfully synced');
    if (!pending.length) return;
    let updated = [...current];
    for (const item of pending) {
      updated = updated.map((x) =>
        x.client_request_id === item.client_request_id ? { ...x, status: 'Sync pending' } : x
      );
      persistQueue(updated);
      try {
        const d = await api.draft(item.transcript);
        const x = await api.extract(d.draft_id);
        await api.confirm(d.draft_id, {
          extracted: x.extracted,
          transcript: item.transcript,
          client_request_id: item.client_request_id,
        });
        updated = updated.map((row) =>
          row.client_request_id === item.client_request_id
            ? { ...row, status: 'Successfully synced' }
            : row
        );
        persistQueue(updated);
      } catch {
        updated = updated.map((row) =>
          row.client_request_id === item.client_request_id
            ? { ...row, status: 'Saved locally' }
            : row
        );
        persistQueue(updated);
      }
    }
    await refresh();
  };

  useEffect(() => {
    refresh();
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    }
    const storedQueue = localStorage.getItem('kaamsaathi-sync-queue');
    if (storedQueue) {
      try {
        setSyncQueue(JSON.parse(storedQueue));
      } catch {}
    }
    const on = () => {
      setOnline(true);
      syncOfflineQueue();
    };
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    const interval = setInterval(() => {
      api
        .reminders('due')
        .then((rem) => setDueReminders(rem?.reminders || []))
        .catch(() => {});
    }, 30000);
    return () => {
      window.removeEventListener('online', on);
      window.removeEventListener('offline', off);
      clearInterval(interval);
    };
  }, []);

  const saveLocal = (textToSave?: string) => {
    const val = (textToSave ?? transcript).trim();
    if (!val) return;
    const item: SyncQueueItem = {
      client_request_id: `offline-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      transcript: val,
      status: 'Saved locally',
      created_at: new Date().toISOString(),
    };
    persistQueue([item, ...syncQueue]);
    setInfoMsg('Saved locally in this phone. Server par sync baad mein hoga.');
  };

  const startExtract = async (overrideText?: string) => {
    const text = (overrideText ?? transcript).trim();
    if (!text) return;
    setBusy(true);
    setError('');
    setInfoMsg('');
    try {
      const d = await api.draft(text);
      setDraftId(d.draft_id);
      const x = await api.extract(d.draft_id);
      const ext = x.extracted || {};
      const normalizedTasks: DraftTask[] = (ext.tasks || []).map((t: any) => ({
        title: t.title || '',
        beneficiary: t.beneficiary || '',
        description: t.description || '',
        due_date: t.due_date || '',
        priority: (t.priority === 'urgent' ? 'high' : t.priority) || 'medium',
        priority_reason: t.priority_reason || '',
        status: t.status || 'pending',
      }));
      if (!normalizedTasks.length && ext.follow_up) {
        normalizedTasks.push({
          title: ext.follow_up,
          beneficiary: '',
          description: '',
          due_date: ext.follow_up_date || '',
          priority: 'medium',
          status: 'pending',
        });
      }
      setExtracted({ ...ext, tasks: normalizedTasks });
      setPage('Review');
    } catch {
      saveLocal(text);
      setError('Internet ya server uplabdh nahi hai. Transcript locally save kar liya gaya hai.');
    } finally {
      setBusy(false);
    }
  };

  const confirmEvent = async () => {
    if (!draftId || !extracted || busy) return;
    setBusy(true);
    setError('');
    try {
      const cleanedTasks = (extracted.tasks || [])
        .filter((t: DraftTask) => t.title && t.title.trim())
        .map((t: DraftTask) => ({
          title: t.title.trim(),
          beneficiary: t.beneficiary.trim() || null,
          description: t.description.trim(),
          due_date: t.due_date || null,
          priority: (t.priority === 'urgent' ? 'high' : t.priority) || 'medium',
          priority_reason: t.priority_reason || '',
          status: t.status || 'pending',
        }));

      const payloadExtracted = {
        ...extracted,
        tasks: cleanedTasks,
        follow_up: cleanedTasks[0]?.title || null,
        follow_up_date: cleanedTasks[0]?.due_date || null,
      };

      await api.confirm(draftId, {
        extracted: payloadExtracted,
        transcript,
        client_request_id: `confirm-${draftId}`,
      });
      setExtracted(null);
      setTranscript('');
      setDraftId('');
      setInfoMsg('Activity aur follow-up tasks save ho gaye.');
      setPage('Events');
      await refresh();
    } catch {
      saveLocal(transcript);
      setError('Server par save nahi ho paaya. Transcript locally safe hai, baad mein sync karein.');
    } finally {
      setBusy(false);
    }
  };

  const toggleTask = async (t: Task) => {
    try {
      await api.complete(t.id, !t.completed);
      await refresh();
    } catch {
      setError('Task update nahi ho paaya. Dobara koshish karein.');
    }
  };

  const runVoiceCommand = async (utteranceText?: string) => {
    const text = (utteranceText ?? assistantInput).trim();
    if (!text) return;
    setBusy(true);
    setError('');
    try {
      const res = await api.command(text, assistantCtx);
      if (res.intent === 'capture_activity') {
        setTranscript(text);
        await startExtract(text);
        return;
      }
      setAssistantReply(res.reply || '');
      setAssistantCtx(res.context || null);
      if (res.reply) speakText(res.reply);
      setAssistantInput('');
      await refresh();
    } catch {
      setError('Voice command abhi process nahi ho paayi. Kripya dobara koshish karein.');
    } finally {
      setBusy(false);
    }
  };

  const handleReminderAction = async (
    reminderId: string,
    action: string,
    extra: any = {}
  ) => {
    try {
      await api.reminderAction(reminderId, { action, ...extra });
      setMissedPickerReminderId(null);
      await refresh();
    } catch {
      setError('Reminder update nahi ho paaya.');
    }
  };

  const requestNotificationPerm = async () => {
    if (typeof Notification === 'undefined') return;
    const p = await Notification.requestPermission();
    setNotifPerm(p);
  };

  const updateExtractedTask = (index: number, patch: Partial<DraftTask>) => {
    const nextTasks = [...(extracted?.tasks || [])];
    nextTasks[index] = { ...nextTasks[index], ...patch };
    setExtracted({ ...extracted, tasks: nextTasks });
  };

  const removeExtractedTask = (index: number) => {
    const nextTasks = (extracted?.tasks || []).filter((_: any, i: number) => i !== index);
    setExtracted({ ...extracted, tasks: nextTasks });
  };

  const applyClarificationDate = (dateStr: string) => {
    if (!extracted?.tasks) return;
    const nextTasks = extracted.tasks.map((t: DraftTask, i: number) =>
      !t.due_date && i === 0 ? { ...t, due_date: dateStr } : t
    );
    setExtracted({ ...extracted, tasks: nextTasks, clarification_needed: false });
  };

  const startMic = (onResultText: (text: string) => void) => {
    const Speech = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!Speech) {
      setError('Is browser mein voice input uplabdh nahi hai. Aap neeche type kar sakti hain.');
      return;
    }
    const r = new Speech();
    r.lang = 'hi-IN';
    r.interimResults = true;
    setListening(true);
    setError('');
    let finalTxt = '';
    r.onresult = (e: any) => {
      let text = '';
      for (let i = e.resultIndex; i < e.results.length; i++) text += e.results[i][0].transcript;
      finalTxt = text;
      onResultText(text);
    };
    r.onend = () => {
      setListening(false);
    };
    r.onerror = () => {
      setListening(false);
      setError('Aawaz sunne mein dikkat aayi. Dobara bolein ya type karein.');
    };
    r.start();
    void finalTxt;
  };

  const pendingSyncCount = syncQueue.filter((i) => i.status !== 'Successfully synced').length;

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brandicon">K</div>
          <div>
            <strong>KAAMSAATHI</strong>
            <small>Voice-first field assistant</small>
          </div>
        </div>
        <div className="navlabel">WORKSPACE</div>
        {nav.map(([label, Icon]) => (
          <button
            className={'nav ' + (page === label ? 'active' : '')}
            key={label}
            onClick={() => setPage(label)}
          >
            <Icon size={18} />
            {label}
          </button>
        ))}
        <div className="sidebottom">
          <span className={online ? 'online' : 'offline'}>
            {online ? <Wifi size={16} /> : <WifiOff size={16} />}{' '}
            {online ? 'Online' : 'Offline'}
          </span>
          {pendingSyncCount > 0 && (
            <button className="textbutton" onClick={() => syncOfflineQueue()}>
              Sync pending ({pendingSyncCount})
            </button>
          )}
          <small>Asia/Kolkata · Voice-first</small>
        </div>
      </aside>
      <main>
        <header>
          <div>
            <p className="eyebrow">FIELD OPERATIONS</p>
            <h1>{page}</h1>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            {notifPerm === 'default' && (
              <button className="secondary" onClick={requestNotificationPerm}>
                <Bell size={16} /> Enable reminders
              </button>
            )}
            <button className="refresh" onClick={refresh}>
              <RefreshCw size={16} /> Refresh
            </button>
          </div>
        </header>

        {error && (
          <div className="notice">
            {error}{' '}
            <button className="textbutton" onClick={refresh}>
              Retry
            </button>
          </div>
        )}
        {infoMsg && <div className="notice">{infoMsg}</div>}

        {dueReminders.length > 0 && (
          <Card title={`Due reminders (${dueReminders.length})`}>
            <div className="list">
              {dueReminders.map((r) => (
                <div className="task" key={r.id} style={{ flexWrap: 'wrap' }}>
                  <Bell size={18} />
                  <div className="taskinfo">
                    <strong>{r.message || r.task_title}</strong>
                    <small>
                      {r.beneficiary ? `Beneficiary: ${r.beneficiary} · ` : ''}
                      Priority: {r.priority} · Due: {r.due_date || 'Today'}
                    </small>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    <button
                      className="secondary"
                      onClick={() => speakText(r.message || r.task_title)}
                    >
                      <Volume2 size={14} /> Listen
                    </button>
                    <button
                      className="primary"
                      onClick={() => handleReminderAction(r.id, 'complete')}
                    >
                      Complete
                    </button>
                    <button
                      className="secondary"
                      onClick={() =>
                        handleReminderAction(r.id, 'snooze', { snooze_minutes: 30 })
                      }
                    >
                      Remind me later
                    </button>
                    <button
                      className="secondary"
                      onClick={() =>
                        handleReminderAction(r.id, 'reschedule', {
                          new_due_date: nextDateOffset(1),
                        })
                      }
                    >
                      Reschedule (Kal)
                    </button>
                    <button
                      className="textbutton danger"
                      onClick={() =>
                        setMissedPickerReminderId(
                          missedPickerReminderId === r.id ? null : r.id
                        )
                      }
                    >
                      Unable to complete
                    </button>
                  </div>
                  {missedPickerReminderId === r.id && (
                    <div
                      style={{
                        width: '100%',
                        marginTop: 8,
                        display: 'flex',
                        gap: 6,
                        flexWrap: 'wrap',
                      }}
                    >
                      <small className="hint" style={{ width: '100%' }}>
                        Kya hua? Reason chunein (typing zaroori nahi):
                      </small>
                      {MISSED_REASONS.map((reason) => (
                        <button
                          key={reason}
                          className="secondary"
                          onClick={() =>
                            handleReminderAction(r.id, 'unable_to_complete', { reason })
                          }
                        >
                          {reason}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </Card>
        )}

        {page === 'Dashboard' && (
          <>
            <Card title="Boliye ya poochhein (Voice Assistant)">
              <div className="capturetools" style={{ marginTop: 0 }}>
                <button
                  className="primary"
                  style={{ padding: '14px 20px', fontSize: 15 }}
                  onClick={() =>
                    startMic((txt) => {
                      setAssistantInput(txt);
                    })
                  }
                >
                  <Mic size={20} /> {listening ? 'Sun rahi hoon…' : 'Speak / Boliye'}
                </button>
                <input
                  style={{ flex: 1, minWidth: 220 }}
                  placeholder="e.g. Aaj ka kaam batao, Ravi ka task complete kar do, Aaj kitne ghar visit kiye?"
                  value={assistantInput}
                  onChange={(e) => setAssistantInput(e.target.value)}
                />
                <button
                  className="secondary"
                  disabled={!assistantInput.trim() || busy}
                  onClick={() => runVoiceCommand()}
                >
                  Ask
                </button>
              </div>
              {assistantReply && (
                <div className="reportbox" style={{ marginTop: 10 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <strong>KaamSaathi:</strong>
                    <button className="secondary" onClick={() => speakText(assistantReply)}>
                      <Volume2 size={14} /> Listen
                    </button>
                  </div>
                  <p style={{ marginBottom: 0 }}>{assistantReply}</p>
                </div>
              )}
            </Card>

            {briefing && (
              <Card title="Aaj ka kaam (Daily Voice Briefing)">
                <div className="reportbox">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <p className="eyebrow">{briefing.date}</p>
                    <button
                      className="secondary"
                      onClick={() => speakText(briefing.spoken_summary)}
                    >
                      <Volume2 size={15} /> Suniye (Play)
                    </button>
                  </div>
                  <p>{briefing.spoken_summary}</p>
                </div>
              </Card>
            )}

            <section className="stats">
              <Stat title="Visits today" value={dash.events_today ?? '—'} icon={<Activity />} />
              <Stat title="All events" value={dash.events_total ?? '—'} icon={<CalendarDays />} />
              <Stat title="Pending tasks" value={dash.tasks_pending ?? '—'} icon={<ClipboardList />} />
              <Stat title="Completed" value={dash.tasks_completed ?? '—'} icon={<Check />} />
            </section>
            <div className="split">
              <Card title="Recent events">
                <div className="list">
                  {(dash.recent_events || []).map((e: EventItem) => (
                    <EventRow e={e} key={e.event_id} />
                  ))}
                  {!dash.recent_events?.length && <Empty>No confirmed events yet.</Empty>}
                </div>
              </Card>
              <Card title="Upcoming tasks">
                <div className="list">
                  {(dash.upcoming_tasks || []).map((t: any) => (
                    <TaskRow t={t} key={t.id} />
                  ))}
                  {!dash.upcoming_tasks?.length && <Empty>No pending tasks.</Empty>}
                </div>
              </Card>
            </div>
            <button className="primary" onClick={() => setPage('Capture')}>
              <Plus size={17} /> Record field activity
            </button>
          </>
        )}

        {page === 'Capture' && (
          <Card title="Capture field activity">
            <p className="hint">
              Bas boliye — Hindi, Hinglish ya English mein. Typing zaroori nahi hai.
            </p>
            <div className="capturetools">
              <button
                className="primary"
                style={{ padding: '16px 24px', fontSize: 16 }}
                onClick={() => startMic(setTranscript)}
              >
                <Mic size={22} /> {listening ? 'Sun rahi hoon…' : 'Speak (Boliye)'}
              </button>
              <span className="muted">
                {listening
                  ? 'Listening… bolne ke baad Extract event dabayein'
                  : 'Hindi / Hinglish / English voice input'}
              </span>
            </div>
            <textarea
              className="transcript"
              placeholder="Example: Aaj main Rani ke ghar gayi thi. Uske bachche ka vaccination pending hai. Sunday ko dobara jaana hai."
              value={transcript}
              onChange={(e) => setTranscript(e.target.value)}
            />
            <div className="actions">
              <button className="secondary" onClick={() => saveLocal()}>
                Save locally
              </button>
              <button
                className="primary"
                disabled={!transcript.trim() || busy}
                onClick={() => startExtract()}
              >
                {busy ? 'Samajh rahi hoon…' : 'Extract event'} <Activity size={17} />
              </button>
            </div>
            <LocalDrafts
              items={syncQueue}
              onLoad={(txt) => setTranscript(txt)}
              onSync={() => syncOfflineQueue()}
              onRemove={(id) =>
                persistQueue(syncQueue.filter((i) => i.client_request_id !== id))
              }
            />
          </Card>
        )}

        {page === 'Review' && extracted && (
          <Card title="Review extracted event">
            <p className="notice">
              AI ne details aur follow-up tasks bhar diye hain. Confirm karne se pehle check kar lein.
            </p>
            {(extracted.priority === 'urgent' || extracted.escalation_info) && (
              <p className="notice">
                <strong>Urgent Escalation:</strong>{' '}
                {extracted.escalation_info ||
                  'Urgent medical situation. Ensure immediate in-person clinical/hospital care.'}
              </p>
            )}
            {extracted.clarification_needed && extracted.clarification_question && (
              <div className="notice">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span>{extracted.clarification_question}</span>
                  <button
                    className="secondary"
                    onClick={() => speakText(extracted.clarification_question)}
                  >
                    <Volume2 size={14} /> Listen
                  </button>
                </div>
                <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
                  <button
                    className="secondary"
                    onClick={() => applyClarificationDate(nextDateOffset(1))}
                  >
                    Kal ({nextDateOffset(1)})
                  </button>
                  <button
                    className="secondary"
                    onClick={() => applyClarificationDate(nextWeekdayIso(5))}
                  >
                    Friday ({nextWeekdayIso(5)})
                  </button>
                  <button
                    className="secondary"
                    onClick={() => applyClarificationDate(nextWeekdayIso(1))}
                  >
                    Next Monday ({nextWeekdayIso(1)})
                  </button>
                  <button
                    className="textbutton"
                    onClick={() =>
                      setExtracted({ ...extracted, clarification_needed: false })
                    }
                  >
                    No date needed
                  </button>
                </div>
              </div>
            )}

            <label>
              Event type
              <input
                value={extracted.event_type}
                onChange={(e) => setExtracted({ ...extracted, event_type: e.target.value })}
              />
            </label>
            <label>
              Date
              <input
                type="date"
                value={extracted.date}
                onChange={(e) => setExtracted({ ...extracted, date: e.target.value })}
              />
            </label>
            <label>
              Details
              <textarea
                value={extracted.details}
                onChange={(e) => setExtracted({ ...extracted, details: e.target.value })}
              />
            </label>

            <div className="localdrafts">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h3>Follow-up tasks ({(extracted.tasks || []).length})</h3>
              </div>
              {!(extracted.tasks || []).length && (
                <p className="hint">No follow-up required for this event.</p>
              )}
              {(extracted.tasks || []).map((t: DraftTask, idx: number) => (
                <div
                  key={idx}
                  style={{
                    border: '1px solid #e4ebe5',
                    borderRadius: 10,
                    padding: 12,
                    marginTop: 10,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <small className="eyebrow">TASK {idx + 1}</small>
                      <span className={`status prio-${t.priority || 'medium'}`}>
                        {(t.priority || 'medium').toUpperCase()}
                      </span>
                    </div>
                    <button
                      type="button"
                      className="textbutton danger"
                      onClick={() => removeExtractedTask(idx)}
                    >
                      Remove
                    </button>
                  </div>
                  <label>
                    Task title
                    <input
                      value={t.title}
                      onChange={(e) => updateExtractedTask(idx, { title: e.target.value })}
                      placeholder="e.g. Visit Rani and check child vaccination status"
                    />
                  </label>
                  <label>
                    Beneficiary / person (optional)
                    <input
                      value={t.beneficiary}
                      onChange={(e) => updateExtractedTask(idx, { beneficiary: e.target.value })}
                      placeholder="e.g. Rani"
                    />
                  </label>
                  <label>
                    Due date (optional)
                    <input
                      type="date"
                      value={t.due_date}
                      onChange={(e) => updateExtractedTask(idx, { due_date: e.target.value })}
                    />
                  </label>
                  <label>
                    Priority
                    <select
                      value={t.priority}
                      onChange={(e) => updateExtractedTask(idx, { priority: e.target.value })}
                    >
                      <option value="low">Low</option>
                      <option value="medium">Medium</option>
                      <option value="high">High</option>
                    </select>
                  </label>
                  <label>
                    Priority explanation
                    <input
                      value={t.priority_reason}
                      onChange={(e) => updateExtractedTask(idx, { priority_reason: e.target.value })}
                      placeholder="Why this priority was assigned"
                    />
                  </label>
                </div>
              ))}
            </div>

            <div className="actions">
              <button className="secondary" onClick={() => setPage('Capture')}>
                Back
              </button>
              <button className="primary" disabled={busy} onClick={confirmEvent}>
                Confirm event
              </button>
            </div>
          </Card>
        )}

        {page === 'Events' && (
          <Card title="Event history">
            <div className="list">
              {events.map((e) => (
                <EventRow e={e} key={e.event_id} />
              ))}
              {!events.length && <Empty>No events yet. Record your first field activity.</Empty>}
            </div>
          </Card>
        )}

        {page === 'Tasks' && (
          <Card title="Follow-up tasks">
            <div className="list">
              {tasks.map((t) => (
                <div className="task" key={t.id}>
                  <button
                    className={'check ' + (t.completed ? 'checked' : '')}
                    onClick={() => toggleTask(t)}
                  >
                    {t.completed && <Check size={15} />}
                  </button>
                  <div className="taskinfo">
                    <strong>{t.title}</strong>
                    <small>
                      Related event: {t.event_type || t.event_id.slice(0, 8)}
                      {t.beneficiary ? ` · Beneficiary: ${t.beneficiary}` : ''}
                      {' · '}
                      {t.due_date || 'No due date'}
                      {t.priority ? ` · Priority: ${t.priority}` : ''}
                      {t.priority_reason ? ` (${t.priority_reason})` : ''}
                      {t.missed_reason ? ` · Missed: ${t.missed_reason}` : ''}
                    </small>
                  </div>
                  <span
                    className={
                      'status ' +
                      (t.completed ? 'done' : `prio-${t.priority || 'medium'}`)
                    }
                  >
                    {t.completed ? 'Completed' : `${(t.priority || 'medium').toUpperCase()} · Pending`}
                  </span>
                </div>
              ))}
              {!tasks.length && <Empty>No tasks generated yet.</Empty>}
            </div>
          </Card>
        )}

        {page === 'Reports' && <Report refreshTick={refreshTick} />}
      </main>
    </div>
  );
}

function Stat({ title, value, icon }: { title: string; value: any; icon: any }) {
  return (
    <div className="stat">
      <div className="staticon">{icon}</div>
      <small>{title}</small>
      <strong>{value}</strong>
    </div>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      {children}
    </section>
  );
}

function EventRow({ e }: { e: EventItem }) {
  return (
    <div className="eventrow">
      <div className="eventicon">
        <CalendarDays size={18} />
      </div>
      <div className="eventinfo">
        <strong>{e.event_type}</strong>
        <small>
          {e.date} · {e.details?.slice(0, 110) || 'Confirmed event'}
          {e.escalation_info ? ` · ${e.escalation_info}` : ''}
        </small>
      </div>
      <span className={'status ' + (e.priority === 'urgent' ? 'pending' : 'done')}>
        {e.priority === 'urgent' ? 'Urgent' : 'Confirmed'}
      </span>
    </div>
  );
}

function TaskRow({ t }: { t: any }) {
  return (
    <div className="task">
      <span className="dot" />
      <div className="taskinfo">
        <strong>{t.title}</strong>
        <small>
          {t.beneficiary ? `${t.beneficiary} · ` : ''}
          {t.due_date || 'No due date'}
          {t.priority === 'high' ? ' · HIGH PRIORITY' : ''}
        </small>
      </div>
      <span className="status pending">{t.priority === 'high' ? 'High' : 'Pending'}</span>
    </div>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <div className="empty">{children}</div>;
}

function LocalDrafts({
  items,
  onLoad,
  onSync,
  onRemove,
}: {
  items: SyncQueueItem[];
  onLoad: (s: string) => void;
  onSync: () => void;
  onRemove: (id: string) => void;
}) {
  return items.length ? (
    <div className="localdrafts">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h3>Offline / Local drafts ({items.length})</h3>
        <button className="secondary" onClick={onSync}>
          Sync pending
        </button>
      </div>
      {items.map((d) => (
        <div className="draftrow" key={d.client_request_id}>
          <p>{d.transcript}</p>
          <span className={'status ' + (d.status === 'Successfully synced' ? 'done' : 'pending')}>
            {d.status}
          </span>
          <button className="textbutton" onClick={() => onLoad(d.transcript)}>
            Load
          </button>
          <button className="textbutton danger" onClick={() => onRemove(d.client_request_id)}>
            Delete
          </button>
        </div>
      ))}
    </div>
  ) : null;
}

function Report({ refreshTick }: { refreshTick: number }) {
  const [r, setR] = useState<any>();
  useEffect(() => {
    api
      .report()
      .then(setR)
      .catch(() => setR(null));
  }, [refreshTick]);
  return (
    <Card title="Daily report">
      <div className="reportbox">
        <p className="eyebrow">{r?.date || 'Today'}</p>
        <h3>Daily activity summary</h3>
        <p>{r?.summary || 'Report unavailable. Ensure the API is running.'}</p>
        <div className="statsmini">
          <span>
            <b>{r?.events_today ?? '—'}</b> Events today
          </span>
          <span>
            <b>{r?.pending_tasks ?? '—'}</b> Pending tasks
          </span>
          <span>
            <b>{r?.completed_tasks ?? '—'}</b> Completed
          </span>
        </div>
      </div>
    </Card>
  );
}
