const API = 'http://localhost:8000';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(API + path, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

export const api = {
  dashboard: () => request<any>('/api/dashboard'),
  events: () => request<any[]>('/api/events'),
  tasks: () => request<any[]>('/api/tasks'),
  draft: (transcript: string) =>
    request<any>('/api/drafts', { method: 'POST', body: JSON.stringify({ transcript }) }),
  extract: (id: string) => request<any>(`/api/drafts/${id}/extract`, { method: 'POST' }),
  confirm: (id: string, data: any) =>
    request<any>(`/api/drafts/${id}/confirm`, { method: 'POST', body: JSON.stringify(data) }),
  complete: (id: string, completed: boolean) =>
    request<any>(`/api/tasks/${id}`, { method: 'PATCH', body: JSON.stringify({ completed }) }),
  rescheduleTask: (id: string, new_due_date: string, reason?: string) =>
    request<any>(`/api/tasks/${id}/reschedule`, {
      method: 'POST',
      body: JSON.stringify({ new_due_date, reason }),
    }),
  report: () => request<any>('/api/reports/daily'),
  briefing: () => request<any>('/api/briefing'),
  command: (utterance: string, context?: any) =>
    request<any>('/api/assistant/command', {
      method: 'POST',
      body: JSON.stringify({ utterance, context }),
    }),
  reminders: (status?: string) =>
    request<any>(status ? `/api/reminders?status=${encodeURIComponent(status)}` : '/api/reminders'),
  reminderAction: (id: string, payload: any) =>
    request<any>(`/api/reminders/${id}/action`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  notificationCapabilities: () => request<any>('/api/notifications/capabilities'),
};
