import React from 'react';

export default function SessionHeader({ busy }: { busy: boolean }) {
  return (
    <header className="mb-3 flex items-center justify-between gap-4">
      <p className="text-sm font-semibold text-blue-700">BionicPRO</p>
      <form method="post" action="/auth/logout">
        <button type="submit" disabled={busy}
          className="flex items-center gap-2 rounded-md border border-gray-300 px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50">
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none"
            stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M10 4H4v16h6M9 12h12m-5-5 5 5-5 5" />
          </svg>
          Logout
        </button>
      </form>
    </header>
  );
}
