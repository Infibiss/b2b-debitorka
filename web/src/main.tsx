/// <reference types="vite/client" />
import React, { lazy, Suspense } from 'react';
import { createRoot, hydrateRoot } from 'react-dom/client';
import '@fontsource-variable/onest';
import { language, loadLanguage, t } from './i18n';

// Screens call `t` while their modules load, so translations must arrive first.
void loadLanguage().then(async () => {
  const container = document.getElementById('root')!;
  if (!location.pathname.startsWith('/app')) {
    const { PublicSite } = await import('./components/PublicSite');
    document.documentElement.classList.toggle('landing-page', location.pathname === '/');
    const page = (
      <React.StrictMode>
        <PublicSite />
      </React.StrictMode>
    );
    // Prerendered pages are hydrated in place so the intro does not restart.
    if (container.hasChildNodes() && language === 'ru') hydrateRoot(container, page);
    else {
      container.textContent = '';
      createRoot(container).render(page);
    }
    return;
  }
  // Script errors in the workspace go to the team; refused requests (ApiError) are expected and stay out.
  const { ApiError, reportClientError } = await import('./api');
  window.addEventListener('error', (event) =>
    reportClientError(event.message || 'Script error', event.filename, event.lineno)
  );
  window.addEventListener('unhandledrejection', (event) => {
    if (event.reason instanceof ApiError) return;
    const reason = event.reason as { message?: string } | undefined;
    reportClientError('Unhandled: ' + (reason?.message ?? String(event.reason)));
  });
  const root = createRoot(container);
  const Workspace = lazy(async () => {
    const [{ Workspace }] = await Promise.all([
      import('./components/Workspace'),
      import('./styles.css'),
      import('./design-system.css'),
    ]);
    return { default: Workspace };
  });
  root.render(
    <React.StrictMode>
      <Suspense
        fallback={
          <main role="status" style={{ padding: '2rem', fontFamily: 'sans-serif' }}>
            {t('Загрузка кабинета…')}
          </main>
        }
      >
        <Workspace />
      </Suspense>
    </React.StrictMode>
  );
});
