import React, { useEffect, useState } from 'react';

type ProfileConsent = 'pending' | 'accepted' | 'declined' | null;

const ReportPage: React.FC = () => {
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  const [consent, setConsent] = useState<ProfileConsent>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetch('/auth/session', { credentials: 'same-origin', signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error('Could not check the session');
        }
        const session = await response.json();
        setConsent(session.profile_consent);
        setAuthenticated(session.authenticated === true);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setError('Could not check the session');
          setAuthenticated(false);
        }
      });
    return () => controller.abort();
  }, []);

  const decideConsent = async (allow: boolean) => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch('/auth/profile/consent', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ allow }),
      });
      if (response.status === 401 || response.status === 503) {
        setAuthenticated(false);
        setError('Sign in again to continue');
        return;
      }
      if (!response.ok) {
        throw new Error();
      }
      setConsent((await response.json()).profile_consent);
    } catch {
      setError('Could not confirm your choice. Try again or continue without saving.');
    } finally {
      setLoading(false);
    }
  };

  const downloadReport = async () => {
    try {
      setLoading(true);
      setError(null);

      const response = await fetch('/api/reports', {
        method: 'POST',
        credentials: 'same-origin',
      });
      if (response.status === 401 || response.status === 503) {
        setAuthenticated(false);
        setError('Sign in again to continue');
        return;
      }
      if (!response.ok) {
        throw new Error(response.status === 403
          ? 'You do not have access to this report'
          : 'Could not download the report');
      }

      const report = await response.blob();
      const url = URL.createObjectURL(report);
      const link = document.createElement('a');
      link.href = url;
      const extension = report.type.includes('pdf') ? '.pdf' :
        report.type.includes('json') ? '.json' : '';
      link.download = `report${extension}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'An error occurred');
    } finally {
      setLoading(false);
    }
  };

  if (authenticated === null) {
    return <div>Loading...</div>;
  }

  if (!authenticated) {
    return (
      <div className="flex flex-col items-center justify-center min-h-screen bg-gray-100">
        {error && <p role="alert" className="mb-4 text-red-700">{error}</p>}
        <a
          href="/auth/login"
          className="px-4 py-2 bg-blue-500 text-white rounded hover:bg-blue-600"
        >
          Login
        </a>
      </div>
    );
  }

  if (consent === 'pending') {
    return (
      <main className="flex items-center justify-center min-h-screen bg-gray-100 p-4">
        <section className="max-w-md p-8 bg-white rounded-lg shadow-md">
          <p className="text-sm font-semibold text-blue-700 mb-2">BionicPRO</p>
          <h1 className="text-2xl font-bold mb-4">Save your Yandex profile?</h1>
          <p className="text-gray-700 mb-6">
            With your permission, BionicPRO will request your Yandex ID, username and
            email address from Yandex and save them in your account. You can continue
            without saving. Your report permissions will stay the same.
          </p>
          <div className="flex flex-col gap-3">
            <button type="button" disabled={loading} onClick={() => decideConsent(true)}
              className="px-4 py-2 bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-50">
              Allow and save
            </button>
            <button type="button" disabled={loading} onClick={() => decideConsent(false)}
              className="px-4 py-2 border border-gray-400 rounded hover:bg-gray-100 disabled:opacity-50">
              Continue without saving
            </button>
          </div>
          {error && <p role="alert" className="mt-4 text-red-700">{error}</p>}
        </section>
      </main>
    );
  }

  return (
    <div className="flex flex-col items-center justify-center min-h-screen bg-gray-100">
      <div className="p-8 bg-white rounded-lg shadow-md">
        <h1 className="text-2xl font-bold mb-6">Usage Reports</h1>
        <button
          onClick={downloadReport}
          disabled={loading}
          className={`px-4 py-2 bg-blue-500 text-white rounded hover:bg-blue-600 ${
            loading ? 'opacity-50 cursor-not-allowed' : ''
          }`}
        >
          {loading ? 'Generating Report...' : 'Download Report'}
        </button>

        {error && (
          <div className="mt-4 p-4 bg-red-100 text-red-700 rounded">
            {error}
          </div>
        )}
      </div>
    </div>
  );
};

export default ReportPage;
