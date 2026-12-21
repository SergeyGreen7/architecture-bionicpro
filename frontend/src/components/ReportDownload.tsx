import React, { useState } from 'react';
import SessionHeader from './SessionHeader';

const DAY = 86_400_000;
const utcDate = (time: number) => new Date(time).toISOString().slice(0, 10);

type Props = { onSessionExpired: () => void };

export default function ReportDownload({ onSessionExpired }: Props) {
  const [start, setStart] = useState(() => utcDate(Date.now() - 30 * DAY));
  const [end, setEnd] = useState(() => utcDate(Date.now() - DAY));
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const yesterday = utcDate(Date.now() - DAY);

  const download = async (event: React.FormEvent) => {
    event.preventDefault();
    if (loading) return;
    setError('');
    setNotice('');
    // The form includes both dates. The API excludes the upper bound.
    const until = Date.parse(end) + DAY;
    if (start > end || end > yesterday || until - Date.parse(start) > 366 * DAY) {
      setError('Choose up to 366 days ending yesterday or earlier.');
      return;
    }

    setLoading(true);
    try {
      const params = new URLSearchParams({ start, end: utcDate(until) });
      const response = await fetch(`/api/reports?${params}`, {
        method: 'POST',
        credentials: 'same-origin',
      });
      if (response.status === 503) {
        const failure = await response.json();
        if (failure.code === 'report_not_ready') {
          const dates: string[] = failure.missing_dates;
          const summary = dates.length > 3 ? `${dates[0]} and ${dates.length - 1} other days` : dates.join(', ');
          setError(`Report data is not ready for ${summary}. Choose other dates or try again later.`);
          return;
        }
      }
      if (response.status === 401 || response.status === 503) {
        onSessionExpired();
        return;
      }
      if (response.status === 403) {
        setError('This account does not have permission to download reports.');
        return;
      }
      if (response.status === 400) {
        setError('Check the report dates and try again.');
        return;
      }
      if (!response.ok) {
        setError('The report service is unavailable. Try again later.');
        return;
      }

      const { url } = await response.json();
      const linkUrl = new URL(url, window.location.origin);
      if (linkUrl.origin !== window.location.origin || !linkUrl.pathname.startsWith('/cdn/reports/')) {
        throw new Error('Unexpected report URL');
      }
      const downloadResponse = await fetch(linkUrl.href, {
        credentials: 'same-origin', redirect: 'error', cache: 'no-store',
      });
      if (downloadResponse.status === 401) {
        onSessionExpired();
        return;
      }
      if (!downloadResponse.ok) {
        setError('The report is unavailable or has changed. Request it again.');
        return;
      }
      const report = await downloadResponse.json();
      if (!Array.isArray(report.rows)) {
        setError('The report could not be read. Try again.');
        return;
      }
      if (report.rows.length === 0) {
        setNotice('No activity for these dates. Try another date range.');
        return;
      }

      const file = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' });
      const link = document.createElement('a');
      link.href = URL.createObjectURL(file);
      link.download = 'report.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      setNotice('Your report download has started.');
    } catch {
      setError('Could not download the report. Try again.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="flex items-center justify-center min-h-screen bg-gray-100 p-4">
      <section className="w-full max-w-lg rounded-xl bg-white p-6 shadow-md sm:p-8">
        <SessionHeader busy={loading} />
        <h1 className="text-2xl font-bold text-gray-900">Usage report</h1>
        <p className="mt-2 text-gray-600">
          Download daily movement and error counts for your prostheses.
        </p>
        <form onSubmit={download} onChange={() => { setNotice(''); setError(''); }}>
          <fieldset disabled={loading} className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="text-sm font-medium text-gray-800">
              From
              <input type="date" required min="1970-01-01" max={yesterday} value={start}
                onChange={event => setStart(event.target.value)}
                className="mt-1 block w-full min-w-0 rounded-md border border-gray-300 p-2 text-base" />
            </label>
            <label className="text-sm font-medium text-gray-800">
              Through
              <input type="date" required min={start} max={yesterday} value={end}
                onChange={event => setEnd(event.target.value)}
                className="mt-1 block w-full min-w-0 rounded-md border border-gray-300 p-2 text-base" />
            </label>
          </fieldset>
          <p className="mt-2 text-sm text-gray-500">Both dates are included. Days follow UTC.</p>
          <button type="submit" disabled={loading}
            className="mt-6 flex w-full items-center justify-center gap-2 rounded-md bg-blue-600 px-4 py-3 font-semibold text-white hover:bg-blue-700 disabled:opacity-60">
            <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4" />
            </svg>
            {loading ? 'Preparing report…' : 'Download Report'}
          </button>
          <p className="mt-2 text-center text-sm text-gray-500">JSON file</p>
          {error && <p role="alert" className="mt-4 text-sm text-red-700">{error}</p>}
          {notice && <p role="status" className="mt-4 text-sm text-gray-700">{notice}</p>}
        </form>
      </section>
    </main>
  );
}
