import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import ReportDownload from './ReportDownload';
import ReportPage from './ReportPage';

let root;
let download;
let expired;
let container;

beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  jest.useFakeTimers().setSystemTime(new Date('2025-02-01T10:00:00Z'));
  global.fetch = jest.fn();
  URL.createObjectURL = jest.fn(() => 'blob:report');
  URL.revokeObjectURL = jest.fn();
  download = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  expired = jest.fn();
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => root.render(<ReportDownload onSessionExpired={expired} />));
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  jest.restoreAllMocks();
  jest.useRealTimers();
  delete global.fetch;
  delete URL.createObjectURL;
  delete URL.revokeObjectURL;
  delete global.IS_REACT_ACT_ENVIRONMENT;
});

const downloadButton = () => container.querySelector('form:not([action]) button');
const submit = () => act(async () => { downloadButton().click(); });
const cdnUrl = window.location.origin + '/cdn/reports/v1/owner/period/revision.json';
const metadata = { ok: true, json: async () => ({ url: cdnUrl }) };

test('logout submits a separate same-origin form without credentials in the URL', () => {
  const form = container.querySelector('form[action="/auth/logout"]');
  expect(form.method).toBe('post');
  expect(form.querySelector('button').textContent).toBe('Logout');
  expect(form.querySelector('input')).toBeNull();
});

test('logout is available before deciding on Yandex consent', async () => {
  fetch.mockResolvedValue({
    ok: true, json: async () => ({ authenticated: true, profile_consent: 'pending' }),
  });
  await act(async () => root.render(<ReportPage />));
  expect(container.textContent).toContain('Save your Yandex profile?');
  expect(container.querySelector('form[action="/auth/logout"] button').disabled).toBe(false);
});

test('a local-only logout offers a new credential prompt', async () => {
  window.history.replaceState(null, '', '/?logout=local');
  try {
    fetch.mockResolvedValue({ ok: true, json: async () => ({ authenticated: false }) });
    await act(async () => root.render(<ReportPage />));
    expect(container.querySelector('a').getAttribute('href')).toBe('/auth/login?prompt=login');
    expect(container.querySelector('[role=status]').textContent).toContain('Signed out of BionicPRO');
  } finally {
    window.history.replaceState(null, '', '/');
  }
});

function setDate(input, value) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event('change', { bubbles: true }));
  });
}

test('sends only the inclusive selection as a half-open date interval and downloads JSON', async () => {
  const [start, end] = container.querySelectorAll('input');
  expect(start.value).toBe('2025-01-02');
  expect(end.value).toBe('2025-01-31');
  setDate(start, '2025-01-15');
  setDate(end, '2025-01-15');
  fetch.mockResolvedValueOnce(metadata)
    .mockResolvedValueOnce({ ok: true, json: async () => ({ rows: [{ movement_count: 2 }] }) });
  await submit();
  expect(fetch).toHaveBeenCalledWith('/api/reports?start=2025-01-15&end=2025-01-16', {
    credentials: 'same-origin', method: 'POST',
  });
  expect(fetch).toHaveBeenLastCalledWith(cdnUrl, {
    credentials: 'same-origin', redirect: 'error', cache: 'no-store',
  });
  expect(URL.createObjectURL.mock.calls[0][0].type).toBe('application/json');
  expect(download).toHaveBeenCalledTimes(1);
  expect(download.mock.instances[0].download).toBe('report.json');
  jest.advanceTimersByTime(1000);
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:report');
});

test.each([[403, 'permission'], [502, 'unavailable'], [400, 'dates']])(
  'shows a specific message for HTTP %i without downloading a file', async (status, message) => {
    fetch.mockResolvedValue({ ok: false, status });
    await submit();
    expect(container.querySelector('[role=alert]').textContent).toContain(message);
    expect(expired).not.toHaveBeenCalled();
    expect(download).not.toHaveBeenCalled();
  }
);

test('prevents a duplicate request and explains an empty report', async () => {
  let finish;
  fetch.mockResolvedValueOnce(metadata)
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  await submit();
  expect(downloadButton().disabled).toBe(true);
  expect(container.querySelector('header button').disabled).toBe(true);
  await submit();
  expect(fetch).toHaveBeenCalledTimes(2);
  await act(async () => finish({ ok: true, json: async () => ({ rows: [] }) }));
  expect(container.querySelector('[role=status]').textContent).toContain('No activity');
  expect(download).not.toHaveBeenCalled();
});

test('rejects links outside the report CDN', async () => {
  fetch.mockResolvedValueOnce({ ok: true, json: async () => ({ url: 'https://other.test/cdn/reports/x' }) });
  await submit();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(download).not.toHaveBeenCalled();
  expect(container.querySelector('[role=alert]')).toBeTruthy();
});

test('does not download an obsolete or unauthorized CDN entry', async () => {
  fetch.mockResolvedValueOnce(metadata).mockResolvedValueOnce({ ok: false, status: 403 });
  await submit();
  expect(download).not.toHaveBeenCalled();
  expect(container.querySelector('[role=alert]').textContent).toContain('Request it again');
});

test('returns to login after the session expires', async () => {
  fetch.mockResolvedValue({ ok: false, status: 401 });
  await submit();
  expect(expired).toHaveBeenCalledTimes(1);
  expect(download).not.toHaveBeenCalled();
});
